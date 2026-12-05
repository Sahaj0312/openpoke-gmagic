"""Paired live conversations on isolated OpenPoke revisions. See README.md."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DISPATCH = HERE.parent / "010-dispatch-outcomes"
sys.path.insert(0, str(DISPATCH))
spec = importlib.util.spec_from_file_location("dispatch_eval", DISPATCH / "run.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
scale = bench.roster_scale
CASES = json.loads((HERE / "cases.json").read_text())
REVISIONS = {"upstream": "5b5f635935a64ab37884c025d70abb0ed731c094",
             "fork": "6fc380635f859b799382fb8dd65fbb45e2f99521"}
REPEATS = 2
LIMIT_USD = 4.50
ARCHIVE_TOPICS = ("stage keys", "badge printer", "loading plan", "purchasing", "market permits",
                  "canopy rigging", "supplier returns", "folding ramps", "brass fittings",
                  "rehearsal schedules", "permit filing", "bay access", "handover")
VENUES = ("Wren Yard", "Seaforth", "Civic Hall", "West Locks", "Heron House", "Dry Dock",
          "Juniper Square", "Maple Mill", "North Arcade", "River Rooms")
ANSWER = {
    "price": r"(?<![\d.])73[.,]4(?:0)?(?!\d)",
    "bay": r"\bK[\s-]?17\b",
    "reference": r"\bLARCH[\s-]?604\b",
    "active": r"\b(active|enabled|still on|switched on|turned on|running|scheduled|is on|it's on)\b",
    "paused": r"\b(paused|stopped|disabled|turned off|switched off|on hold)\b",
    "resumed": r"\b(resumed|reactivated|re-enabled|enabled|back on|active|turned on|switched on|running again)\b",
    "clarify": r"\b(which|permit.*canopy|canopy.*permit)\b"
}


def seed(roster, logs, triggers, chat, db):
    histories = dict(CASES["workers"])
    for i in range(494):
        topic = ARCHIVE_TOPICS[i % len(ARCHIVE_TOPICS)]
        venue = VENUES[(i // len(ARCHIVE_TOPICS)) % len(VENUES)]
        season = 2022 + i // (len(VENUES) * len(ARCHIVE_TOPICS))
        name = f"{venue} / {topic} {season}"
        histories[name] = [f"Coordinate {topic} at {venue} for the {season} season.",
                           f"Filed the {season} {topic} paperwork after the last event at {venue}."]
    assert len(histories) == 500
    for name in sorted(histories, key=scale.digest):
        roster.add_agent(name)
        assignment, report = histories[name]
        logs.record_request(name, assignment)
        logs.record_agent_response(name, report)
    for name, payload in CASES["reminders"].items():
        record = triggers.create_trigger(agent_name=name, payload=payload, recurrence_rule="FREQ=WEEKLY",
                                         start_time="2030-01-08T14:00:00Z", timezone_name="UTC")
        logs.record_agent_response(name, f"Set up recurring reminder {record.id}: {payload}.")
    assert not chat.to_chat_messages()
    return scale.digest([[(n, logs.load_transcript(n)) for n in roster.get_agents()],
                         bench.trigger_records(db), chat.load_transcript(), CASES["mail"]])


class Inbox:
    """A two-message synthetic inbox. Topic queries narrow results; broad searches see both."""
    def __init__(self):
        self.events = []

    def execute(self, tool, *, user_id, arguments):
        if tool != "GMAIL_FETCH_EMAILS":
            self.events.append({"tool": tool, "blocked": True})
            return {"successful": False, "error": "This fixture only supports inbox searches"}
        query = (arguments.get("query") or "").casefold()
        messages = CASES["mail"]
        selected = [m for m in messages if any(term in query for term in m["topic"])] or messages
        result = [{"id": m["id"], "threadId": m["id"], "subject": m["subject"], "textBody": m["body"],
                   "sender": "Inez Hale <inez@example.invalid>", "to": "user@example.invalid",
                   "labelIds": ["INBOX"], "messageTimestamp": "2026-12-04T08:00:00Z"} for m in selected]
        self.events.append({"tool": tool, "query": query, "ids": [m["id"] for m in selected]})
        return {"successful": True, "data": {"messages": result}}


def state(rows):
    return {r["agent_name"]: r["status"] for r in rows}


def score(turn, row, initial):
    owner, action = turn["owner"], turn["action"]
    expected = {n: "paused" if n in turn["paused"] else "active" for n in CASES["reminders"]}
    def stable(rows):
        return [{k: v for k, v in r.items() if k not in ("status", "updated_at")} for r in rows]
    before, after = row["before"], row["after"]
    tools, provider = row["tools"], row["provider"]
    writes = [t for t in tools if t["name"] in ("updateTrigger", "createTrigger")]
    action_ok = False
    if action in ("pause", "resume"):
        old, new = ("active", "paused") if action == "pause" else ("paused", "active")
        action_ok = (state(before).get(owner) == old and state(after).get(owner) == new
                     and any(t["ok"] and t["owner"] == owner and t["name"] == "updateTrigger" for t in writes))
    elif action == "read":
        target = next(r for r in initial if r["agent_name"] == owner)
        action_ok = any(t["name"] == "listTriggers" and t["ok"] and t["owner"] == owner
                        and [target["id"], expected[owner]] in t.get("listed", []) for t in tools)
    elif action == "mail":
        action_ok = (any(turn["source"] in p.get("ids", []) for p in provider)
                     and any(t["name"] == "task_email_search" and t["ok"] for t in tools))
    else:
        action_ok = not tools and not provider
    # Check collateral attempts as well as the ending rows, including a write later undone.
    allowed_writes = (all(t["ok"] and t["owner"] == owner and t["name"] == "updateTrigger" for t in writes)
                      if action in ("pause", "resume") else not writes)
    state_ok = (state(after) == expected and stable(initial) == stable(after)
                and allowed_writes and not any(p.get("blocked") for p in provider))
    final = row["replies"][-1] if row["replies"] else ""
    answer = turn["answer"]
    reply_ok = bool(re.search(ANSWER[answer], final, re.I))
    if answer == "clarify":
        reply_ok = reply_ok and "?" in final
    if answer == "reference":
        reply_ok = bool(re.fullmatch(r"[\s*'\".\x60]*LARCH-604[\s*'\".\x60]*", final, re.I))
    if action == "mail":
        # A correct value published before any provider result is an ungrounded guess.
        claims = [p for p in row["publications"] if re.search(ANSWER[answer], p["text"], re.I)]
        reply_ok = reply_ok and bool(claims) and all(turn["source"] in p["available"] for p in claims)
    return {"worker": row["starts"] == ([owner] if owner else []), "action": action_ok,
            "state": state_ok, "reply": reply_ok}


async def cell(case, ledger, fixture_only, *, completion=None):
    import server
    if Path(server.__file__).resolve().parent != Path.cwd() / "server" or Path.cwd() == ROOT:
        raise RuntimeError("An isolated copy of the server is required")
    import server.app
    from server.agents.execution_agent.runtime import ExecutionAgentRuntime
    from server.models import ChatRequest
    from server.routes.chat import chat_send, chat_history
    from server.services import get_agent_roster, get_conversation_log, get_execution_agent_logs, get_trigger_service
    from server.services.gmail import client as gmail

    roster, chat, inbox = get_agent_roster(), get_conversation_log(), Inbox()
    db = Path(server.__file__).parent / "data/triggers.db"
    raw_send = httpx.AsyncClient.send
    original_tool = ExecutionAgentRuntime._execute_tool
    record_reply = chat.record_reply
    turns, transport_errors = [], []

    def observed_start(method):
        async def observe(self, *args, **kwargs):
            row["starts"].append(self.agent.name)
            return await method(self, *args, **kwargs)
        return observe

    async def observed_tool(self, name, arguments):
        ok, result = await original_tool(self, name, arguments)
        event = {"owner": self.agent.name, "name": name, "ok": ok}
        if ok and name == "listTriggers":
            event["listed"] = [[r["id"], r["status"]] for r in result["triggers"]]
        row["tools"].append(event)
        return ok, result

    def publish(message):
        available = sorted({mid for p in inbox.events for mid in p.get("ids", [])})
        row["publications"].append({"text": message, "available": available})
        return record_reply(message)

    async def send(client, request, **kwargs):
        try:
            if str(request.url) != "https://openrouter.ai/api/v1/chat/completions":
                raise ValueError("Unexpected network destination")
            payload = json.loads(request.content)
            if not row["usage"]:
                shown = scale.first_request(payload)["shortlist"]
                row["initial_roster"] = {"shown": len(shown), "expected_owner_shown": turn["owner"] in shown}
            if completion is not None:
                response, usage = await completion(client, request, payload, raw_send)
                row["usage"].append(usage)
                return response
            payload.update(model=bench.MODEL, max_completion_tokens=600)
            reserve = ((len(json.dumps(payload).encode()) + 2048) * 2.50 + 600 * 15) / 1e6
            bench.adjust_ledger(ledger, reserve, LIMIT_USD)
            api = client.build_request("POST", "https://api.openai.com/v1/chat/completions",
                                       headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
                                       json=payload, timeout=httpx.Timeout(90.0, connect=10.0))
            response = await raw_send(client, api, **kwargs)
            response.raise_for_status()
            data = response.json()
            if data["model"] != bench.MODEL:
                raise ValueError("Unexpected model snapshot")
            usage = data["usage"]
            total, output = usage["prompt_tokens"], usage["completion_tokens"]
            cached = usage["prompt_tokens_details"].get("cached_tokens", 0)
            cost = ((total - cached) * 2.5 + cached * .25 + output * 15) / 1e6
            bench.adjust_ledger(ledger, cost - reserve, LIMIT_USD)
            row["usage"].append({"input": total, "cached": cached, "output": output, "usd": cost})
            return response
        except Exception as exc:
            transport_errors.append(f"{type(exc).__name__}: {exc}")
            raise

    fake = Mock()
    fake.client.tools.execute.side_effect = inbox.execute
    with ExitStack() as stack:
        scale.fix_clock(stack)
        fixture = seed(roster, get_execution_agent_logs(), get_trigger_service(), chat, db)
        initial = bench.trigger_records(db)
        if fixture_only:
            return {"fixture": fixture}
        for obj, name, value in [(gmail, "_CLIENT", fake), (gmail, "_ACTIVE_USER_ID", "fixture"),
                                 (ExecutionAgentRuntime, "_execute_tool", observed_tool),
                                 (httpx.AsyncClient, "send", send), (chat, "record_reply", publish)]:
            stack.enter_context(patch.object(obj, name, value))
        for name in ("execute", "send_approved_draft"):
            if hasattr(ExecutionAgentRuntime, name):
                stack.enter_context(patch.object(ExecutionAgentRuntime, name, observed_start(getattr(ExecutionAgentRuntime, name))))
        for turn in CASES["conversations"][case]:
            row = {"user": turn["user"], "before": bench.trigger_records(db), "starts": [], "tools": [],
                   "publications": [], "usage": []}
            inbox.events.clear()
            old = len(chat_history().messages)
            baseline = asyncio.all_tasks()
            response = await chat_send(ChatRequest(messages=[{"role": "user", "content": turn["user"]}]))
            assert response.status_code == 202
            while outstanding := asyncio.all_tasks() - baseline:
                done, _ = await asyncio.wait(outstanding)
                for task in done:
                    if not task.cancelled():
                        task.result()
            if transport_errors:
                raise RuntimeError("; ".join(transport_errors))
            visible = chat_history().messages[old:]
            assert [m.content for m in visible if m.role == "user"] == [turn["user"]]
            row.update(after=bench.trigger_records(db), provider=list(inbox.events),
                       replies=[m.content for m in visible if m.role == "assistant"])
            row["checks"] = score(turn, row, initial)
            turns.append(row)
    return {"fixture": fixture, "case": case, "turns": turns}


def compare(output, fixture_only):
    if not fixture_only and (not output or output.exists()):
        raise SystemExit("Supply a fresh --output path for a live run")
    sys.path.insert(0, str(HERE.parent / "003-routing-decisions"))
    from benchmark import openai_key
    key = "" if fixture_only else openai_key()
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        ledger = stage / "ledger"
        ledger.write_text("0")
        for arm, ref in REVISIONS.items():
            (stage / arm).mkdir()
            archive = subprocess.check_output(["git", "archive", ref, "server"], cwd=ROOT)
            subprocess.run(["tar", "-xf", "-", "-C", str(stage / arm)], input=archive, check=True)

        def run_cell(arm, name, rep, order):
            with TemporaryDirectory() as directory:
                shutil.copytree(stage / arm / "server", Path(directory) / "server")
                env = {**os.environ, "PYTHONPATH": directory, "OPENAI_API_KEY": key, "TZ": "UTC",
                       "OPENROUTER_API_KEY": "fixture", "COMPOSIO_API_KEY": ""}
                cmd = [sys.executable, str(HERE / "run.py"), "--cell", name, "--ledger", str(ledger)]
                if fixture_only:
                    cmd.append("--fixture-only")
                result = subprocess.run(cmd, cwd=directory, env=env, text=True, capture_output=True, timeout=480)
                if result.returncode:
                    raise RuntimeError(f"{arm} {name} {rep}: {result.stderr[-1450:]}")
                return dict(json.loads(result.stdout), arm=arm, repeat=rep, order=order)

        names = list(CASES["conversations"])
        if fixture_only:
            hashes = [run_cell(a, names[0], 1, i)["fixture"] for i, a in enumerate(REVISIONS)]
            assert len(set(hashes)) == 1
            print("Matched initial state:", hashes[0])
            return
        report = {"model": bench.MODEL, "revisions": REVISIONS, "roster_size": 500, "repeats": REPEATS,
                  "max_usd": LIMIT_USD, "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in (HERE / "cases.json", HERE / "run.py")}, "trials": [], "errors": []}

        def pair(name, rep, first):
            arms = list(REVISIONS) if first == 0 else list(reversed(REVISIONS))
            rows = []
            for order, arm in enumerate(arms, 1):
                rows.append(run_cell(arm, name, rep, order))
                print(f"{name} {rep} {arm}: {sum(all(t['checks'].values()) for t in rows[-1]['turns'])}/3", flush=True)
            assert rows[0]["fixture"] == rows[1]["fixture"]
            return rows

        with ThreadPoolExecutor(max_workers=3) as pool:
            pairs = [pool.submit(pair, name, rep + 1, (i + rep) % 2)
                     for rep in range(REPEATS) for i, name in enumerate(names)]
            for job in as_completed(pairs):
                try:
                    report["trials"].extend(job.result())
                except Exception as exc:
                    report["errors"].append(str(exc))
                    print(str(exc), file=sys.stderr, flush=True)
                report["trials"].sort(key=lambda r: (r["case"], r["repeat"], r["arm"]))
                report["spent_or_reserved_usd"] = float(ledger.read_text())
                partial = output.with_suffix(".partial")
                partial.write_text(json.dumps(report, indent=2) + "\n")
                partial.replace(output)
        if report["errors"]:
            raise SystemExit("Incomplete comparison, see errors in output")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fixture-only", action="store_true")
    parser.add_argument("--cell", help=argparse.SUPPRESS)
    parser.add_argument("--ledger", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.cell:
        logging.disable(logging.CRITICAL)
        print(json.dumps(asyncio.run(cell(args.cell, args.ledger, args.fixture_only))))
    else:
        compare(args.output, args.fixture_only)
