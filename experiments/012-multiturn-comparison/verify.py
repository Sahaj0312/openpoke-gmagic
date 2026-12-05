"""Verify the saved comparison and print counts without contacting any model."""
import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("multiturn_comparison", HERE / "run.py")
experiment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(experiment)
CASES, REPEATS, REVISIONS = experiment.CASES, experiment.REPEATS, experiment.REVISIONS
bench, score = experiment.bench, experiment.score


def verify(sonnet, partial=False):
    path = HERE / ("sonnet.json" if sonnet else "openai.json")
    report = json.loads(path.read_text())
    expected_model = "anthropic/claude-sonnet-4.6" if sonnet else bench.MODEL
    assert report["revisions"] == REVISIONS and report["model"] == expected_model
    assert report["repeats"] == REPEATS and report["roster_size"] == 500
    for filename, digest in report["sha256"].items():
        source = (HERE / filename).read_bytes()
        if not sonnet and filename == "run.py" and sha256(source).hexdigest() != digest:
            # The GPT report recorded the evaluator before the optional transport argument.
            captured = "675800f17109d226118e3c9d50f208acabf933f4"
            name = (HERE / filename).relative_to(experiment.ROOT)
            source = subprocess.check_output(["git", "show", f"{captured}:{name}"], cwd=experiment.ROOT)
        assert sha256(source).hexdigest() == digest, filename
    trials = report["trials"]
    keys = Counter((r["arm"], r["case"], r["repeat"]) for r in trials)
    expected_keys = Counter((a, c, i + 1) for a in REVISIONS for c in CASES["conversations"] for i in range(REPEATS))
    if partial:
        assert sonnet and keys and not (keys - expected_keys)
    else:
        assert keys == expected_keys, "Incomplete comparison. Use --partial for a paired interim analysis."
    assert len({r["fixture"] for r in trials}) == 1
    if sonnet:
        gpt = json.loads((HERE / "openai.json").read_text())
        assert {r["fixture"] for r in trials} == {r["fixture"] for r in gpt["trials"]}
        assert report["sha256"]["cases.json"] == gpt["sha256"]["cases.json"]
        for i, checkpoint in enumerate(report.get("checkpoints", [])):
            # Rebuild the report as it stood before a runner or spend-cap change.
            earlier = dict(report)
            earlier.update(trials=trials[:checkpoint["completed_trials"]],
                           errors=report["errors"][:checkpoint["interrupted_attempts"]],
                           sha256=checkpoint["sha256"], max_usd=checkpoint["max_usd"],
                           spent_or_reserved_usd=checkpoint["spent_or_reserved_usd"])
            if i:
                earlier["checkpoints"] = report["checkpoints"][:i]
            else:
                del earlier["checkpoints"]
            captured = (json.dumps(earlier, indent=2, ensure_ascii=False) + "\n").encode()
            assert sha256(captured).hexdigest() == checkpoint["report_sha256"], "Checkpoint contents changed"
        calls = [u for r in trials for t in r["turns"] for u in t["usage"]]
        calls.extend(u for attempt in report["errors"] for u in attempt["usage"])
        assert all(u["model"] == expected_model and u["id"] for u in calls)
        assert len({u["id"] for u in calls}) == len(calls)
    for i, case in enumerate(CASES["conversations"]):
        for r in trials:
            if r["case"] == case:
                upstream_first = (i + r["repeat"] - 1) % 2 == 0
                assert r["order"] == (1 if (r["arm"] == "upstream") == upstream_first else 2)
    for trial in trials:
        expected = CASES["conversations"][trial["case"]]
        assert len(trial["turns"]) == len(expected)
        initial = previous = trial["turns"][0]["before"]
        for turn, row in zip(expected, trial["turns"]):
            assert row["user"] == turn["user"] and row["before"] == previous
            assert [p["text"] for p in row["publications"]] == row["replies"]
            assert row["usage"] and row["checks"] == score(turn, row, initial)
            previous = row["after"]
            bad = deepcopy(row)
            bad["starts"].append("unrelated control worker")
            bad["replies"] = []
            bad["after"][0]["payload"] = "wrong reminder"
            checks = score(turn, bad, initial)
            assert not any(checks[k] for k in ("worker", "state", "reply"))
            if turn["action"] == "mail":
                bad = deepcopy(row)
                for publication in bad["publications"]:
                    publication["available"] = []
                assert not score(turn, bad, initial)["reply"]
            if turn["action"] == "resume":
                bad = dict(row, before=row["after"])
                assert not score(turn, bad, initial)["action"]
    audit = json.loads((HERE / ("sonnet-answer-audit.json" if sonnet else "answer-audit.json")).read_text())
    assert audit["report_sha256"] == sha256(path.read_bytes()).hexdigest()
    failed_cost = sum(u["usd"] for attempt in report["errors"] for u in attempt["usage"])
    billed = sum(u["usd"] for r in trials for t in r["turns"] for u in t["usage"])
    assert abs(billed + failed_cost - report["spent_or_reserved_usd"]) < 0.000001
    paired = {(case, rep) for _, case, rep in keys if all((a, case, rep) in keys for a in REVISIONS)}
    print(f"{len(paired)}/{len(CASES['conversations']) * REPEATS} matched conversation pairs; "
          f"{len(report['errors'])} interrupted attempts, billed ${failed_cost:.6f} outside the scores")
    for arm in REVISIONS:
        subset = [r for r in trials if r["arm"] == arm and (r["case"], r["repeat"]) in paired]
        rows = [t for r in subset for t in r["turns"]]
        counts = {k: sum(t["checks"][k] for t in rows) for k in ("worker", "action", "state", "reply")}
        required = [(turn["owner"], row["starts"]) for trial in subset
                    for turn, row in zip(CASES["conversations"][trial["case"]], trial["turns"]) if turn["owner"]]
        counts["turns_requiring_worker"] = len(required)
        counts["only_owner_started_once"] = sum(starts == [owner] for owner, starts in required)
        counts["owner_started_at_least_once"] = sum(owner in starts for owner, starts in required)
        counts["complete_turns"] = sum(all(t["checks"].values()) for t in rows)
        counts["complete_conversations"] = sum(all(all(t["checks"].values()) for t in r["turns"]) for r in subset)
        counts["audited_correct_answers"] = counts["audited_complete_turns"] = counts["audited_complete_conversations"] = 0
        for trial in subset:
            answers = audit["cases"][trial["case"]][arm][trial["repeat"] - 1]
            assert len(answers) == len(trial["turns"])
            counts["audited_correct_answers"] += sum(answers)
            passed = [answer and all(row["checks"][k] for k in ("worker", "action", "state"))
                      for answer, row in zip(answers, trial["turns"])]
            counts["audited_complete_turns"] += sum(passed)
            counts["audited_complete_conversations"] += all(passed)
        usage = [u for t in rows for u in t["usage"]]
        counts["calls"] = len(usage)
        counts.update({k: sum(u[k] for u in usage) for k in ("input", "cached", "output", "usd")})
        print(expected_model, arm, json.dumps(counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sonnet", action="store_true", help="Verify the OpenRouter Sonnet comparison")
    parser.add_argument("--partial", action="store_true", help="Score only completed, matched Sonnet conversation pairs")
    args = parser.parse_args()
    verify(args.sonnet, args.partial)
