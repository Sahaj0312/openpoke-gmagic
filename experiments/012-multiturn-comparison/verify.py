"""Verify the saved comparison and print counts without contacting any model."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("multiturn_comparison", HERE / "run.py")
experiment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(experiment)
CASES, REPEATS, REVISIONS = experiment.CASES, experiment.REPEATS, experiment.REVISIONS
bench, score = experiment.bench, experiment.score


def verify(report):
    assert not report["errors"] and report["revisions"] == REVISIONS and report["model"] == bench.MODEL
    for filename, digest in report["sha256"].items():
        assert sha256((HERE / filename).read_bytes()).hexdigest() == digest, filename
    trials = report["trials"]
    keys = Counter((r["arm"], r["case"], r["repeat"]) for r in trials)
    assert keys == Counter((a, c, i + 1) for a in REVISIONS for c in CASES["conversations"] for i in range(REPEATS))
    assert len({r["fixture"] for r in trials}) == 1
    for case in CASES["conversations"]:
        for arm in REVISIONS:
            assert {r["order"] for r in trials if (r["case"], r["arm"]) == (case, arm)} == {1, 2}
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
    audit = json.loads((HERE / "answer-audit.json").read_text())
    assert audit["report_sha256"] == sha256((HERE / "openai.json").read_bytes()).hexdigest()
    usd = 0
    for arm in REVISIONS:
        subset = [r for r in trials if r["arm"] == arm]
        rows = [t for r in subset for t in r["turns"]]
        counts = {k: sum(t["checks"][k] for t in rows) for k in ("worker", "action", "state", "reply")}
        counts["complete_turns"] = sum(all(t["checks"].values()) for t in rows)
        counts["complete_conversations"] = sum(all(all(t["checks"].values()) for t in r["turns"]) for r in subset)
        counts["audited_correct_answers"] = counts["audited_complete_turns"] = 0
        for trial in subset:
            answers = audit["cases"][trial["case"]][arm][trial["repeat"] - 1]
            assert len(answers) == len(trial["turns"])
            counts["audited_correct_answers"] += sum(answers)
            for answer, row in zip(answers, trial["turns"]):
                counts["audited_complete_turns"] += answer and all(row["checks"][k] for k in ("worker", "action", "state"))
        usage = [u for t in rows for u in t["usage"]]
        counts["calls"] = len(usage)
        counts.update({k: sum(u[k] for u in usage) for k in ("input", "cached", "output", "usd")})
        usd += counts["usd"]
        print(arm, json.dumps(counts))
    assert abs(usd - report["spent_or_reserved_usd"]) < 0.000001


if __name__ == "__main__":
    verify(json.loads((HERE / "openai.json").read_text()))
