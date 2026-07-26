#!/usr/bin/env python3
"""
Golden-task reliability baseline for browser/desktop automation.

Runs a small, fixed set of realistic automation requests against a live
secretary_bridge process and records pass/fail with the actual observed
behavior -- not a simulation. Intended to be re-run over time (after
future fixes, model/provider changes, etc.) to see whether the success
rate is actually moving, rather than judging reliability off one-off
manual spot checks.

Each task runs ONCE per invocation, so a single run is a spot check, not
a statistically rigorous success rate -- LLM-driven automation is
probabilistic, so run this multiple times (or extend RUNS_PER_TASK) to
get a real percentage before trusting a specific number.

Usage:
    python3 scripts/debug/browser_reliability_baseline.py
    python3 scripts/debug/browser_reliability_baseline.py --runs 3

Requires: Docker services up (Postgres/Qdrant/Ollama), .env configured,
a real Safari on macOS. Opens real windows and makes real LLM calls.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# Use the same interpreter running this script (works whether invoked from
# the main checkout or a worktree, since worktrees don't have their own
# .venv -- it's shared/gitignored from the main checkout).
PYTHON = sys.executable
OUTPUT_FILE = "/tmp/browser_reliability_baseline.json"

# Each task: a realistic user request, a timeout budget, and a simple
# pass/fail check run against the final result text. Keep this list small
# -- each task is a real, multi-minute LLM-driven automation run.

# Phrases the automation loop itself uses to signal it did NOT actually
# finish the goal (hit the iteration cap, got stuck, etc). A naive
# keyword-in-reply check can false-positive on these: the failure message
# often still mentions the right topic (e.g. "Reached iteration limit
# without completing the goal" following a partial summary that names
# SpaceX), so checking for topic keywords alone is not sufficient -- this
# caught a real false positive during the first run of this script.
_FAILURE_MARKERS = (
    "reached iteration limit",
    "without completing",
    "stuck:",
    "agent stopped:",
    "error:",
)


def _no_failure_markers(reply: str) -> bool:
    low = reply.lower()
    return not any(m in low for m in _FAILURE_MARKERS)


def _check(reply: str, must_contain_any: tuple = ()) -> bool:
    if not _no_failure_markers(reply):
        return False
    if must_contain_any and not any(k in reply.lower() for k in must_contain_any):
        return False
    return True


TASKS: List[Dict[str, Any]] = [
    {
        "name": "open_app",
        "prompt": "Open TextEdit.",
        "timeout": 60,
        "check": lambda ok, reply: ok and _check(reply),
    },
    {
        "name": "open_url",
        "prompt": "Open Safari and go to https://example.com.",
        "timeout": 90,
        "check": lambda ok, reply: ok and _check(reply),
    },
    {
        "name": "web_search_correct_topic",
        "prompt": "Search the web for the James Webb Space Telescope's latest discovery.",
        "timeout": 240,
        # The specific bug this guards against: searching for a hallucinated
        # unrelated topic instead of the actual request.
        "check": lambda ok, reply: ok and _check(reply, ("webb", "telescope", "jwst")),
    },
    {
        "name": "search_and_read_result",
        "prompt": (
            "Search the web for the latest SpaceX Starship launch news, click on one "
            "of the search results, and tell me a one-sentence summary of what it says."
        ),
        "timeout": 300,
        "check": lambda ok, reply: ok and _check(reply, ("spacex", "starship", "launch")),
    },
]


class BridgeClient:
    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [PYTHON, "-m", "app.gui.secretary_bridge"],
            cwd=str(PROJECT_ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.responses: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.activity: List[str] = []
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except Exception:
                continue
            if payload.get("type") == "response":
                with self.lock:
                    self.responses[payload.get("id")] = payload
            elif payload.get("type") == "event":
                msg = (payload.get("data") or {}).get("message")
                if msg:
                    with self.lock:
                        self.activity.append(msg)

    def _read_stderr(self) -> None:
        for line in self.proc.stderr:
            with self.lock:
                self.activity.append(f"[stderr] {line.rstrip()}")

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 60) -> Dict[str, Any]:
        req_id = f"{method}-{time.time()}"
        try:
            self.proc.stdin.write(json.dumps({"id": req_id, "method": method, "params": params or {}}) + "\n")
            self.proc.stdin.flush()
        except BrokenPipeError:
            return {"ok": False, "error": "broken pipe"}
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                if req_id in self.responses:
                    return self.responses.pop(req_id)
            time.sleep(0.2)
        return {"ok": False, "error": f"timeout after {timeout}s"}

    def shutdown(self) -> None:
        try:
            self.call("shutdown", {}, timeout=15)
        except Exception:
            pass
        try:
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()


def run_task(task: Dict[str, Any]) -> Dict[str, Any]:
    client = BridgeClient()
    t0 = time.time()
    resp = client.call("ask_secretary", {"prompt": task["prompt"], "source": "reliability_baseline"}, timeout=task["timeout"])
    dt = time.time() - t0
    ok = bool(resp.get("ok"))
    result = resp.get("result") if ok else None
    reply = ""
    if isinstance(result, dict):
        reply = str(result.get("reply") or result.get("response") or result.get("result") or "")
    passed = False
    try:
        passed = bool(task["check"](ok, reply))
    except Exception:
        passed = False
    activity_tail = list(client.activity[-15:])
    client.shutdown()
    return {
        "task": task["name"],
        "prompt": task["prompt"],
        "ok": ok,
        "passed": passed,
        "duration_s": round(dt, 1),
        "reply": reply[:500],
        "error": resp.get("error") if not ok else None,
        "activity_tail": activity_tail,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1, help="Times to run each task (default 1 -- a spot check, not a statistic)")
    args = parser.parse_args()

    all_results: List[Dict[str, Any]] = []
    for run_idx in range(args.runs):
        print(f"\n=== Run {run_idx + 1}/{args.runs} ===")
        for task in TASKS:
            print(f"\n--- {task['name']} ---")
            print(f"PROMPT: {task['prompt']}")
            result = run_task(task)
            all_results.append(result)
            status = "PASS" if result["passed"] else "FAIL"
            print(f"[{status}] ok={result['ok']} ({result['duration_s']}s)")
            if result["reply"]:
                print(f"REPLY: {result['reply'][:300]}")
            if result["error"]:
                print(f"ERROR: {result['error']}")

    total = len(all_results)
    passed = sum(1 for r in all_results if r["passed"])
    print(f"\n\n================ BASELINE SUMMARY ================")
    print(f"Total task-runs: {total}  Passed: {passed}  Failed: {total - passed}")
    by_task: Dict[str, List[bool]] = {}
    for r in all_results:
        by_task.setdefault(r["task"], []).append(r["passed"])
    for name, outcomes in by_task.items():
        rate = sum(outcomes) / len(outcomes) * 100
        print(f"  {name}: {sum(outcomes)}/{len(outcomes)} ({rate:.0f}%)")

    with open(OUTPUT_FILE, "w") as f:
        json.dump(all_results, f, indent=2)
    print(f"\nFull results (including activity logs for failures) written to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
