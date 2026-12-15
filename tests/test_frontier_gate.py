"""Workers never start GPT Astra or Fable from their own shell unless the user asked (bin/frontier-gate)."""
from __future__ import annotations

import json
import subprocess
import sys
from importlib import import_module
from pathlib import Path

import pytest

from cc_helpers import ec, prov, wire, wp

fg = import_module("command_centre.frontier_gate")
GATE = Path(__file__).resolve().parents[1] / "bin" / "frontier-gate"
# the command that ran "Sol" reviews on Astra
REVIEW = ("cd /tmp/r; (codex exec -s read-only --skip-git-repo-check -C ~/app -c model_reasoning_effort='\"high\"' "
          "-o sol.md - < b.md > sol.log 2>&1); tail -3 sol.md")


@pytest.fixture()
def env(tmp_path):
    (tmp_path / "codex").mkdir()
    (tmp_path / "req").mkdir()
    return {"CODEX_HOME": str(tmp_path / "codex"), "TABBIE_REQUEST_DIR": str(tmp_path / "req"),
            "TABBIE_WORKER_MODEL": "claude-opus-latest"}


def says(env, text, live=None):
    d = Path(env["TABBIE_REQUEST_DIR"])
    (d / "request.json").write_text(json.dumps({"raw_message": text}), encoding="utf-8")
    if live:
        (d / "inbox.jsonl").write_text(json.dumps({"text": live}) + "\n", encoding="utf-8")


def bash(cmd, env):
    return fg.check({"tool_name": "Bash", "tool_input": {"command": cmd}}, env)


def test_codex_with_no_model_is_refused_and_told_to_use_sol(env):
    says(env, "get Sol to review the email box change")
    why = bash(REVIEW, env)
    assert "GPT Astra" in why and "codex exec -m gpt-" in why and "sol" in why


def test_codex_with_no_model_is_fine_once_its_default_is_sol(env):
    cfg = Path(env["CODEX_HOME"]) / "config.toml"
    cfg.write_text('model = "gpt-6.2-sol"\n[tui]\nx = 1\n')
    assert bash(REVIEW, env) is None
    cfg.write_text('[profiles.a]\nmodel = "gpt-6.2-sol"\n')  # a profile's model is not the default
    assert bash(REVIEW, env)


@pytest.mark.parametrize("cmd", [
    "codex exec -m gpt-6.3-astra 'review'", "codex exec --model=gpt-6.3-astra x", "codex -m gpt-6.3-astra exec x",
    "codex exec -c 'model=\"gpt-6.3-astra\"' x", "timeout 540 codex exec -m gpt-6.3-astra x", "cd a && codex review",
    "M=gpt-6.3-astra; codex exec -m $M x", "bash -lc 'codex exec -m gpt-6.3-astra x'", "nohup rtk codex e hi &",
    "cat <<'EOF' > b.md\nit's a brief\nEOF\ncodex exec - < b.md", "# don't\ncodex exec x",
    "claude -p --model fable hi", "claude --model claude-fable-5-2 -p hi", "ANTHROPIC_MODEL=fable claude -p hi"])
def test_frontier_commands_are_refused(env, cmd):
    says(env, "review this")
    assert bash(cmd, env)


@pytest.mark.parametrize("cmd", [
    "codex exec -m gpt-6.2-sol 'compare with astra'", "codex --version", "codex exec --help", "codex login status",
    "ps aux | grep 'codex exec'", "rg -n 'codex exec -m gpt-6.3-astra' .", "claude -p --model opus hi", "claude -p hi",
    "git commit -m 'codex exec no longer runs astra'", "cat <<'EOF' > n.md\ncodex exec -m gpt-6.3-astra\nEOF\nls",
    "ls ~/.codex/sessions"])
def test_everything_else_runs(env, cmd):
    says(env, "review this")
    assert bash(cmd, env) is None


@pytest.mark.parametrize("text,fams", [
    ("get Astra to review this", {"astra"}), ("use GPT-6.3 Astra for the review", {"astra"}),
    ("review it with gpt-astra and fable", {"astra"}), ("@fable fix it", {"fable"}), ("ask fable what it thinks", {"fable"}),
    ("see what’s using Astra, something is using it and i never gave permission", set()),
    ("Astra and Fable only be used if the user actually says to use them", set()),
    ("don't use Astra", set()), ("review it without fable", set()), ("use sol, not astra", set()),
    ("get Sol to review", set()), ("make it use the Astra icon", set()),
    ('look <pasted_content id="1">use astra</pasted_content id="1">', set())])
def test_only_the_users_own_request_counts_as_asking(text, fams):
    assert fg.asked_for(text) == fams


def test_asking_allows_it_also_mid_run(env):
    cmd = "codex exec -m gpt-6.3-astra x"
    says(env, "get Astra to review this")
    assert bash(cmd, env) is None and bash("claude --model fable -p x", env)  # Astra only, not Fable
    says(env, "review this", live="use astra for it")
    assert bash(cmd, env) is None


def test_picked_chat_model_and_config_switch_allow_it(env):
    says(env, "review this")
    agent = {"tool_name": "Agent", "tool_input": {"model": "fable", "prompt": "x"}}
    assert fg.check(agent, env) and fg.check({"tool_name": "Agent", "tool_input": {"prompt": "fable"}}, env) is None
    assert fg.check(agent, {**env, "TABBIE_WORKER_MODEL": "claude-fable-latest"}) is None
    assert bash(REVIEW, {**env, "TABBIE_FRONTIER_OK": "all"}) is None
    assert prov.frontier_env({"model_guard": {"auto_frontier": True}}, Path("/r")) == {
        "TABBIE_REQUEST_DIR": str(Path("/r")), "TABBIE_FRONTIER_OK": "all"}
    assert prov.frontier_env({}, None) == {"TABBIE_REQUEST_DIR": "", "TABBIE_FRONTIER_OK": ""}


def test_hook_script_exit_codes(env):
    import os
    says(env, "review this")
    run = lambda data: subprocess.run([sys.executable, str(GATE)], input=data, text=True, capture_output=True,
                                      env={**os.environ, **env})
    bad = run(json.dumps({"tool_name": "Bash", "tool_input": {"command": REVIEW}}))
    assert bad.returncode == 2 and "GPT Astra" in bad.stderr
    assert run(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})).returncode == 0
    assert run("not json").returncode == 0  # a broken gate never blocks work


@pytest.mark.parametrize("profile", ["lean", "full"])
def test_both_worker_profiles_carry_the_hook(tmp_path, monkeypatch, profile):
    wire(tmp_path, monkeypatch)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    cmd = prov.build_claude_cmd({"worker_profile": profile}, add_dirs=[], resume_session=None, stream=True)
    pre = json.loads(Path(cmd[cmd.index("--settings") + 1]).read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert any("frontier-gate" in h["command"] and "Bash" in e["matcher"] for e in pre for h in e["hooks"])


def test_picking_a_frontier_model_in_one_chat_does_not_change_new_chats(tmp_path, monkeypatch):
    wire(tmp_path, monkeypatch)
    monkeypatch.setenv("TABBIE_NEW_CHAT_FILE", str(tmp_path / "nc.json"))
    ec.set_choice("a", "openai", "gpt-sol-latest")
    ec.set_choice("b", "openai", "gpt-astra-latest")
    assert ec.get_choice("b")["model"] == "gpt-astra-latest"
    assert ec.new_chat_choice()["model"] == "gpt-sol-latest"
    ec.set_default("anthropic", "claude-fable-latest")  # Settings: an explicit choice for every new chat
    assert ec.new_chat_choice()["model"] == "claude-fable-latest"
