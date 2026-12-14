"""Each model family resolves to its newest version: Fable 5.1 -> 5.2 once 5.2 is known."""
from __future__ import annotations
import importlib.util, json, sys
from importlib import import_module
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "plugin" / "command-centre"
if "command_centre" not in sys.modules:
    spec = importlib.util.spec_from_file_location("command_centre", PKG / "__init__.py",
                                                  submodule_search_locations=[str(PKG)])
    _m = importlib.util.module_from_spec(spec); sys.modules["command_centre"] = _m
    spec.loader.exec_module(_m)
ml = import_module("command_centre.model_latest")
ec = import_module("command_centre.executor_choice")


def _setup(tmp_path, monkeypatch, anthropic=None, codex=None):
    monkeypatch.setattr(ml, "CACHE", tmp_path / "ml.json")
    monkeypatch.setattr(ml, "CODEX_CACHE", tmp_path / "codex.json")
    ml._mem.update(data=None, mtime=0.0)
    (tmp_path / "ml.json").write_text(json.dumps({"checked_at": 9e12, "anthropic": anthropic or {}}))
    if codex is not None:
        (tmp_path / "codex.json").write_text(json.dumps({"models": codex}))


def test_parse_and_names():
    assert ml.parse("claude-fable-5-2") == ("anthropic", "fable", (5, 2))
    assert ml.parse("gpt-6.1-sol") == ("openai", "sol", (6, 1))
    assert ml.parse("gpt-6-astra") == ("openai", "astra", (6,))
    assert ml.parse("deepseek-v4") is None
    assert ml.display_name("claude-fable-5-2") == "Fable 5.2"
    assert ml.display_name("gpt-6.1-terra") == "GPT-6.1 Terra"


def test_upgrade_never_downgrades(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, anthropic={"fable": {"id": "claude-fable-5-2", "name": "Fable 5.2"}})
    assert ml.upgrade("claude-fable-5-1") == "claude-fable-5-2"
    assert ml.upgrade("claude-fable-5-3") == "claude-fable-5-3"
    assert ml.upgrade("claude-opus-5-5") == "claude-opus-5-5"  # family not resolved yet: unchanged
    assert ml.upgrade("kimi-k2") == "kimi-k2"


def test_codex_newest_listed_per_family(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, codex=[
        {"slug": "gpt-6.1-sol", "visibility": "list"}, {"slug": "gpt-6-sol", "visibility": "list"},
        {"slug": "gpt-6.2-astra", "visibility": "hide"}, {"slug": "gpt-6-astra", "visibility": "list"},
        {"slug": "gpt-7-luna", "visibility": "list"}, {"slug": "codex-auto-review", "visibility": "hide"}])
    f = ml.families()["openai"]
    assert f["sol"]["id"] == "gpt-6.1-sol" and f["astra"]["id"] == "gpt-6-astra" and f["luna"]["id"] == "gpt-7-luna"


def test_latest_rows_follow_the_newest_and_versions_stay_pinned(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, anthropic={"fable": {"id": "claude-fable-5-2", "name": "Fable 5.2"}})
    rows = {m["id"]: m for m in ec._models("anthropic")}
    assert rows["claude-fable-latest"]["name"] == "Fable Latest" and rows["claude-fable-latest"]["resolves"] == "claude-fable-5-2"
    assert "Now" not in rows["claude-fable-latest"]["desc"] and "5.2" not in rows["claude-fable-latest"]["desc"]
    assert rows["claude-fable-5-2"]["pinned"] and list(rows)[:4] == [
        "claude-opus-latest", "claude-fable-latest", "claude-sonnet-latest", "claude-haiku-latest"]
    assert ec.claude_args("claude-fable-latest", None) == ["--model", "claude-fable-5-2"]
    assert ec.claude_args("fable-latest", None) == ["--model", "claude-fable-5-2"]   # short alias works too
    assert ec.claude_args("claude-fable-5-1", None) == ["--model", "claude-fable-5-1"]  # a pin is never upgraded
    assert ec.peer_model("openai", "gpt-6-astra")["model"] == "claude-opus-latest"  # frontier steps down


def test_alias_names_and_resolution(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, codex=[{"slug": "gpt-6.3-sol", "visibility": "list"},
                                         {"slug": "gpt-6.2-sol", "visibility": "list"}])
    assert ml.canonical("sol-latest") == ml.canonical("Sol latest") == "gpt-sol-latest"
    assert ml.canonical("opus-latest") == "claude-opus-latest" and ml.canonical("claude-sol-latest") == "claude-sol-latest"
    assert ml.alias("claude-sol-latest") is None and ml.alias("gpt-luna-latest") == ("openai", "luna")
    assert ml.resolve("gpt-sol-latest") == "gpt-6.3-sol" and ml.resolve("gpt-6.2-sol") == "gpt-6.2-sol"
    assert ml.resolve("claude-opus-latest") == "claude-opus-5-5"  # CLIs not asked yet: the built-in newest
    assert ml.versions("openai")["sol"] == ["gpt-6.3-sol", "gpt-6.2-sol"]
    assert ml.display_name("gpt-sol-latest") == "GPT Sol Latest" and ml.display_name("claude-opus-latest") == "Opus Latest"


def test_a_new_release_moves_latest_but_not_a_pin(tmp_path, monkeypatch):
    """Sol 6.3 ships: chats on "Sol latest" run it at once, a chat pinned to 6.2 stays on 6.2."""
    codex = [{"slug": "gpt-6.2-sol", "visibility": "list"}]
    _setup(tmp_path, monkeypatch, codex=codex)
    assert ec.run_model("gpt-sol-latest") == "gpt-6.2-sol"
    codex.insert(0, {"slug": "gpt-6.3-sol", "visibility": "list"})
    (tmp_path / "codex.json").write_text(json.dumps({"models": codex}))
    assert ec.run_model("gpt-sol-latest") == "gpt-6.3-sol" and ec.run_model("gpt-6.2-sol") == "gpt-6.2-sol"
    assert ec.run_name("openai", "gpt-sol-latest") == "GPT-6.3 Sol"
    ids = [m["id"] for m in ec._models("openai")]
    assert ids.index("gpt-sol-latest") < ids.index("gpt-6.3-sol") < ids.index("gpt-6.2-sol")


def test_claude_versions_from_the_cli_list_and_history(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, anthropic={"opus": {"id": "claude-opus-5-6", "name": "Opus 5.6"}})
    data = json.loads((tmp_path / "ml.json").read_text())
    data.update(claude_known=["claude-opus-4-8", "claude-opus-5-5", "claude-sonnet-4-6"], anthropic_seen=["claude-opus-5-4"])
    (tmp_path / "ml.json").write_text(json.dumps(data)); ml._mem.update(data=None, mtime=0.0)
    v = ml.versions("anthropic")
    assert v["opus"] == ["claude-opus-5-6", "claude-opus-5-5", "claude-opus-5-4"]  # same generation + seen, newest first
    assert "claude-opus-4-8" not in v["opus"] and v["sonnet"] == ["claude-sonnet-5-5"]  # older generation left out


def test_claude_binary_scan(tmp_path):
    fake = tmp_path / "claude"
    fake.write_bytes(b"\x00claude-opus-5-5\x00claude-opus-4-5-20251101 claude-fable-5-1\"claude-sonnet-4-20250514")
    assert ml._claude_known(str(fake)) == ["claude-fable-5-1", "claude-opus-5-5"]


def test_picks_saved_before_pinning_follow_their_family(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    from command_centre import state as st
    import tempfile
    d = Path(tempfile.mkdtemp()); monkeypatch.setattr(st, "SESSIONS_DIR", d / "ses")
    st.save_session_state("old", {"executor_choice": {"provider": "anthropic", "model": "claude-sonnet-5-5"}})
    assert ec.get_choice("old")["model"] == "claude-sonnet-latest"  # always ran the newest: keeps doing so
    ec.set_choice("new", "anthropic", "claude-sonnet-5-5")
    assert ec.get_choice("new")["model"] == "claude-sonnet-5-5"  # picked as a version: stays pinned
    ec.set_choice("alias", "openai", "sol-latest")
    assert ec.get_choice("alias")["model"] == "gpt-sol-latest"


def test_local_bin_windows_exe(monkeypatch, tmp_path):
    # Windows: a CLI not on PATH falls back to ~/.local/bin/<name>.exe (the Claude Code installer's spot)
    from hmem import procutil
    monkeypatch.setattr(procutil, "WINDOWS", True)
    monkeypatch.setattr(procutil.shutil, "which", lambda n: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert procutil.local_bin("claude") == str(tmp_path / ".local" / "bin" / "claude.exe")
    monkeypatch.setattr(procutil, "WINDOWS", False)
    assert procutil.local_bin("claude") == str(tmp_path / ".local" / "bin" / "claude")
