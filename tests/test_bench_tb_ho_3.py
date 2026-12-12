"""The TB-HO-3 benchmark harness itself: fixtures discriminate, routing replay passes its gates, live runs refuse
without approval or over budget, and a live run on stub CLIs (no model call) parses tokens and scores correctness."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("tbho3_bench", ROOT / "bench" / "tb_ho_3" / "bench.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


@pytest.mark.skipif(sys.platform == "win32", reason="the benchmark runs on a Mac: stub CLIs and checks are shell scripts")
def test_selftest_every_check_fails_before_work_and_passes_with_the_reference_solution(capsys):
    assert bench.main(["selftest"]) == 0


def test_routing_replay_has_no_gate_failures(tmp_path):
    assert bench.main(["routing", "--out", str(tmp_path)]) == 0
    rows = [json.loads(x) for x in (tmp_path / "routing-traces.jsonl").read_text().splitlines()]
    assert len(rows) == len(bench.fixtures()["cases"]) * len(bench.ROUTING_SETUPS)
    by = {(r["setup"], r["case"]): r["route"] for r in rows}
    assert by[("openai-only", "simple-code")]["provider"] == "openai"
    assert by[("claude-only", "routine")]["provider"] == "anthropic"           # Leo's GPT rule refused there
    assert by[("tabbie-rules", "routine")]["model"] == "gpt-6.1-sol"
    assert by[("tabbie-balanced", "notes")]["model"] == "claude-haiku-latest"  # lightest permitted (newest Haiku)
    assert by[("tabbie-rules", "unavailable-model")]["skipped"]                # entitlement respected
    assert all(r["route"]["reason"] for r in rows)


def test_live_refuses_without_approval_and_over_budget(tmp_path, capsys):
    assert bench.main(["live", "--out", str(tmp_path)]) == 2
    assert "--approve-spend" in capsys.readouterr().err
    assert bench.main(["live", "--approve-spend", "--runs", "5", "--max-runs", "3", "--out", str(tmp_path)]) == 2
    assert not (tmp_path / "ledger.jsonl").exists()


def _stub(d: Path, name: str, body: str):
    p = d / name
    p.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


@pytest.mark.skipif(sys.platform == "win32", reason="the benchmark runs on a Mac: stub CLIs and checks are shell scripts")
def test_live_on_stub_clis_parses_tokens_and_scores(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"; bin_.mkdir()
    calls = tmp_path / "calls.log"
    _stub(bin_, "claude", f'echo claude >> {calls}\necho 418 > answer.txt\n'
          'echo \'{"type":"result","is_error":false,"session_id":"s1","num_turns":2,"total_cost_usd":0.01,'
          '"usage":{"input_tokens":100,"output_tokens":20,"cache_read_input_tokens":3000,"cache_creation_input_tokens":500}}\'\n')
    _stub(bin_, "codex", f'echo codex >> {calls}\necho 417 > answer.txt\n'
          'echo \'{"type":"thread.started","thread_id":"t1"}\'\n'
          'echo \'{"type":"turn.completed","usage":{"input_tokens":200,"cached_input_tokens":150,"output_tokens":30,'
          '"reasoning_output_tokens":12}}\'\n')
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(bench, "limits_ok", lambda agent: (True, ""))
    monkeypatch.setattr(bench, "quota", lambda agents: {a: {"pct": 12.0, "window": "5h session"} for a in agents})
    out = tmp_path / "out"
    rc = bench.main(["live", "--approve-spend", "--setups", "claude-only,openai-only", "--cases", "long-doc",
                     "--out", str(out)])
    assert rc == 0
    rows = {r["setup"]: r for r in map(json.loads, (out / "ledger.jsonl").read_text().splitlines())}
    assert rows["claude-only"]["correct"] and not rows["openai-only"]["correct"]  # the check decides, not the CLI
    assert rows["claude-only"]["tokens"] == {"input": 100, "output": 20, "cache_read": 3000, "cache_write": 500,
                                             "reasoning": 0}
    assert rows["openai-only"]["tokens"]["reasoning"] == 12 and rows["openai-only"]["tokens"]["cache_read"] == 150
    assert calls.read_text().split() == ["claude", "codex"]  # one paid call per run, no retries
    assert rows["claude-only"]["quota_before"] == {"claude": {"pct": 12.0, "window": "5h session"}}
    s = json.loads((out / "summary.json").read_text())
    assert s["by_setup"]["claude-only"]["correct_pct"] == 100.0 and s["by_setup"]["openai-only"]["correct_pct"] == 0.0


def test_live_marks_a_blocked_provider_unrun_and_spends_nothing(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"; bin_.mkdir()
    _stub(bin_, "claude", "exit 99\n")
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(bench, "limits_ok", lambda agent: (False, "Claude is at 97% of its 5-hour window"))
    out = tmp_path / "out"
    assert bench.main(["live", "--approve-spend", "--setups", "claude-only", "--cases", "long-doc", "--out", str(out)]) == 0
    row = json.loads((out / "ledger.jsonl").read_text())
    assert row["status"] == "unrun" and "97%" in row["why"]
