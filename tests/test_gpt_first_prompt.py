"""TB-HO-8: a user who picks ChatGPT in setup gets GPT on the first prompt, and a GPT limit can't
spend Claude quota unless takeover was switched on. Synthetic: no CLI runs, no real accounts."""
from __future__ import annotations
import importlib.util, sys, tempfile
from importlib import import_module
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "plugin" / "command-centre"
if "command_centre" not in sys.modules:
    spec = importlib.util.spec_from_file_location("command_centre", PKG / "__init__.py",
                                                  submodule_search_locations=[str(PKG)])
    _m = importlib.util.module_from_spec(spec); sys.modules["command_centre"] = _m
    spec.loader.exec_module(_m)
cc = sys.modules["command_centre"]
ec = import_module("command_centre.executor_choice")
hs = import_module("command_centre.hub_setup")
st = import_module("command_centre.state")


def _fresh(monkeypatch, hub: str | None):
    d = Path(tempfile.mkdtemp())
    st.REQUESTS_DIR, st.SESSIONS_DIR = d / "req", d / "ses"
    monkeypatch.setenv("TABBIE_NEW_CHAT_FILE", str(d / "new-chat.json"))
    monkeypatch.setattr(ec, "providers_on", lambda: ["anthropic", "openai"])
    monkeypatch.setattr(ec, "hub_login", lambda: hub)
    return d


def test_gpt_picked_in_setup_first_prompt_is_gpt(monkeypatch):
    _fresh(monkeypatch, "openai")
    ch = ec.get_choice("brand-new-chat")
    assert ch["provider"] == "openai" and ch["agent"] == "codex" and ch["model"].startswith("gpt-")
    assert ec.new_chat_choice()["provider"] == "openai"


def test_claude_picked_in_setup_and_no_setup_stay_claude(monkeypatch):
    _fresh(monkeypatch, "anthropic")
    assert ec.get_choice("x")["provider"] == "anthropic"
    _fresh(monkeypatch, None)
    assert ec.get_choice("y")["model"] == "claude-opus-latest"


def test_explicit_claude_pick_and_resumed_chats_keep_their_model(monkeypatch):
    _fresh(monkeypatch, "openai")
    ec.set_choice("claude-chat", "anthropic", "claude-sonnet-5-5")
    assert ec.get_choice("claude-chat")["provider"] == "anthropic"
    st.save_session_state("gpt-chat", {"executor_choice": {"provider": "openai", "model": "gpt-6.1-sol"}})
    assert ec.get_choice("gpt-chat")["provider"] == "openai"  # resumed GPT chat stays GPT


def test_setup_pick_overrides_a_stale_claude_default(monkeypatch):
    _fresh(monkeypatch, "openai")
    ec.set_default("anthropic", "claude-opus-5-5")
    hs._new_chats_follow("openai-codex")
    assert ec.saved_default()["provider"] == "openai" and ec.get_choice("n")["provider"] == "openai"
    hs._new_chats_follow("openai-codex")  # same subscription already saved: left alone
    assert ec.saved_default()["provider"] == "openai"


def test_takeover_is_opt_in(tmp_path, monkeypatch):
    from hmem import agents as agents_mod
    monkeypatch.setattr(cc, "agents", lambda: agents_mod)
    monkeypatch.setattr(agents_mod, "path", lambda: tmp_path / "agents.yaml")
    assert not cc._handover_on()  # fresh install: a GPT limit never moves to Claude by itself
    (tmp_path / "agents.yaml").write_text("enabled: [claude, codex]\n", encoding="utf-8")
    assert not cc._handover_on()
    agents_mod.save(takeover=True)
    assert cc._handover_on()
