"""TB-HO-9 (remaining status bugs): the hub model doesn't show an older id next to the newest one, so
every tab settles on the same model. Synthetic: no Hermes CLI runs, no real config is touched."""
from __future__ import annotations
import importlib.util, sys
from importlib import import_module
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "plugin" / "command-centre"
if "command_centre" not in sys.modules:
    spec = importlib.util.spec_from_file_location("command_centre", PKG / "__init__.py",
                                                  submodule_search_locations=[str(PKG)])
    _m = importlib.util.module_from_spec(spec); sys.modules["command_centre"] = _m
    spec.loader.exec_module(_m)
hs = import_module("command_centre.hub_setup")
ml = import_module("command_centre.model_latest")

FAMS = {"anthropic": {"sonnet": {"id": "claude-sonnet-5-5", "name": "Sonnet 5.5"}},
        "openai": {"sol": {"id": "gpt-6.2-sol", "name": "GPT-6.2 Sol"}}}


def _hub(monkeypatch, tmp_path, model):
    cfg = {"model": {"provider": "openai-codex", "default": model}}
    saved = []
    monkeypatch.setattr(ml, "families", lambda: FAMS)
    monkeypatch.setattr(hs, "hermes_home", lambda: tmp_path)
    monkeypatch.setattr(hs, "_load_yaml", lambda p: cfg)
    monkeypatch.setattr(hs, "ROOT", tmp_path)

    def fake_hermes(*args, timeout=20):
        if args[:2] == ("config", "set"):
            saved.append(args[2:])
            k = args[2].split(".")[1]
            cfg["model"][k] = args[3]
        return 0, ""
    monkeypatch.setattr(hs, "_hermes", fake_hermes)
    return cfg, saved


def test_hub_saved_on_older_model_moves_to_newest_once(monkeypatch, tmp_path):
    cfg, saved = _hub(monkeypatch, tmp_path, "gpt-6.1-sol")
    o = hs.options()
    assert o["current"] == {"provider": "openai-codex", "model": "gpt-6.2-sol"}
    assert any(r["id"] == "gpt-6.2-sol" for r in o["models"]["openai-codex"])
    assert ("model.default", "gpt-6.2-sol") in saved and cfg["model"]["default"] == "gpt-6.2-sol"
    saved.clear()
    assert hs.options()["current"]["model"] == "gpt-6.2-sol" and saved == []  # second tab: same answer, no write


def test_hub_on_newest_or_unknown_model_is_left_alone(monkeypatch, tmp_path):
    _cfg, saved = _hub(monkeypatch, tmp_path, "gpt-6.2-sol")
    assert hs.options()["current"]["model"] == "gpt-6.2-sol" and saved == []
    _cfg, saved = _hub(monkeypatch, tmp_path, "some-custom-model")
    assert hs.options()["current"]["model"] == "some-custom-model" and saved == []


def test_hub_upgrade_failure_keeps_showing_what_is_saved(monkeypatch, tmp_path):
    _hub(monkeypatch, tmp_path, "gpt-6.1-sol")
    monkeypatch.setattr(hs, "_hermes", lambda *a, **k: (1, "boom"))
    assert hs.options()["current"]["model"] == "gpt-6.1-sol"
