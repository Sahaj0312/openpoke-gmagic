"""Replay the frozen multi-turn cases through OpenRouter's Claude Sonnet 4.6."""
import argparse
import asyncio
from functools import partial
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


multi = load("multiturn", HERE / "run.py")
router = load("sonnet_validation", HERE.parent / "011-sonnet-validation/run.py")
CAP_USD = 6.50


async def cell(args):
    cancelled = []
    completion = partial(router.openrouter_completion, args, cancelled)
    row = await multi.cell(args.cell, args.ledger, False, completion=completion)
    if cancelled:
        raise RuntimeError("OpenRouter generation cancelled in flight")
    return row


def compare(output, resume, max_usd=None):
    output = output.resolve()
    ledger = output.with_suffix(".ledger")
    if output.exists() != resume or ledger.exists() != resume:
        raise ValueError("Use a fresh output path, or --resume with the partial report and its ledger")
    baseline = json.loads((HERE / "openai.json").read_text())
    assert baseline["revisions"] == multi.REVISIONS and baseline["repeats"] == multi.REPEATS
    fixtures = {r["fixture"] for r in baseline["trials"]}
    assert len(fixtures) == 1
    files = ("cases.json", "run.py", "sonnet.py", "../011-sonnet-validation/run.py")
    digests = {name: hashlib.sha256((HERE / name).read_bytes()).hexdigest() for name in files}
    assert digests["cases.json"] == baseline["sha256"]["cases.json"]
    settings = {"model": router.MODEL, "revisions": multi.REVISIONS, "roster_size": 500,
                "repeats": multi.REPEATS}
    key = router.live_key(multi.ROOT)
    if resume:
        report = json.loads(output.read_text())
        assert all(report[k] == v for k, v in settings.items())
        assert all(report["sha256"][k] == v for k, v in digests.items() if k != "sonnet.py")
        limit = report["max_usd"] if max_usd is None else max_usd
        if limit < float(ledger.read_text()):
            raise ValueError("The spend cap must cover costs already recorded in the ledger")
        if report["sha256"] != digests or limit != report["max_usd"]:
            report.setdefault("checkpoints", []).append({
                "report_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                "sha256": report["sha256"], "max_usd": report["max_usd"],
                "completed_trials": len(report["trials"]), "interrupted_attempts": len(report["errors"]),
                "spent_or_reserved_usd": report["spent_or_reserved_usd"],
            })
    else:
        limit = CAP_USD if max_usd is None else max_usd
        report = dict(settings, trials=[], errors=[])
        with ledger.open("x") as f:
            f.write("0")

    report.update(max_usd=limit, sha256=digests)

    def save():
        report["spent_or_reserved_usd"] = float(ledger.read_text())
        pending = output.with_suffix(".partial")
        pending.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        pending.replace(output)

    save()
    done = {(r["case"], r["repeat"], r["arm"]) for r in report["trials"]}
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        # Run comparisons sequentially so the shared account rate limiter does not
        # use up another conversation's worker deadline.
        for rep in range(1, multi.REPEATS + 1):
            for i, name in enumerate(multi.CASES["conversations"]):
                arms = list(multi.REVISIONS)
                if (i + rep - 1) % 2:
                    arms.reverse()
                for order, arm in enumerate(arms, 1):
                    if (name, rep, arm) in done:
                        continue
                    print(f"Starting {name}, repeat {rep}, {arm}", flush=True)
                    with TemporaryDirectory() as directory:
                        archive = subprocess.check_output(["git", "archive", multi.REVISIONS[arm], "server"], cwd=multi.ROOT)
                        subprocess.run(["tar", "-xf", "-"], cwd=directory, input=archive, check=True)
                        calls = Path(directory) / "generation-usage.jsonl"
                        cmd = [sys.executable, str(HERE / "sonnet.py"), "--cell", name, "--clock", str(stage / "clock"),
                               "--calls", str(calls), "--ledger", str(ledger), "--max-usd", str(limit)]
                        env = {**os.environ, "PYTHONPATH": directory, "TZ": "UTC", "OPENAI_API_KEY": "",
                               "OPENROUTER_API_KEY": key, "COMPOSIO_API_KEY": ""}
                        result = subprocess.run(cmd, cwd=directory, env=env, text=True, capture_output=True)
                        billed = [json.loads(s) for s in calls.read_text().splitlines()] if calls.exists() else []
                    if result.returncode:
                        error = result.stderr.strip().splitlines()[-1]
                        report["errors"].append(dict(case=name, repeat=rep, arm=arm, error=error, usage=billed))
                        save()
                        raise SystemExit(f"Interrupted on {name}, repeat {rep}, {arm}: {error}")
                    row = json.loads(result.stdout)
                    assert {row["fixture"]} == fixtures
                    assert sorted(u["id"] for t in row["turns"] for u in t["usage"]) == sorted(u["id"] for u in billed)
                    assert all(u["model"] == router.MODEL and u["id"] for u in billed)
                    report["trials"].append(dict(row, arm=arm, repeat=rep, order=order))
                    save()
                    print(f"{name}, repeat {rep}, {arm}: {sum(all(t['checks'].values()) for t in row['turns'])}/3", flush=True)
    assert len(report["trials"]) == 2 * multi.REPEATS * len(multi.CASES["conversations"])
    ledger.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-usd", type=float, help="Cumulative spending cap, including interrupted attempts")
    parser.add_argument("--cell", help=argparse.SUPPRESS)
    parser.add_argument("--clock", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--calls", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--ledger", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.max_usd is not None and not 0 < args.max_usd < float("inf"):
        parser.error("--max-usd must be positive and finite")
    if args.cell:
        logging.disable(logging.CRITICAL)
        print(json.dumps(asyncio.run(cell(args))))
    elif args.output:
        compare(args.output, args.resume, args.max_usd)
    else:
        parser.error("Supply --output for a live comparison")
