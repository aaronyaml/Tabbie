"""Best value: planning and execution run on the cheapest capable model the user has signed in, Claude or GPT alike.

Fixed catalogs only (never this Mac's real Claude Code / Codex model lists), so results match on every machine."""
from __future__ import annotations

from importlib import import_module
from pathlib import Path

import pytest

from cc_helpers import cc, ec, prov, st, wire
from command_centre import routing_policy as rp

mv = import_module("command_centre.model_value")

ROWS = {
    "anthropic": [
        {"id": "claude-opus-latest", "resolves": "claude-opus-5-5", "tier": "top", "latest": True},
        {"id": "claude-fable-latest", "resolves": "claude-fable-5-2", "tier": "top", "latest": True},
        {"id": "claude-sonnet-latest", "resolves": "claude-sonnet-5-5", "tier": "mid", "latest": True},
        {"id": "claude-haiku-latest", "resolves": "claude-haiku-5-5", "tier": "fast", "latest": True},
        {"id": "claude-opus-5-5", "tier": "top", "pinned": True},
    ],
    "openai": [
        {"id": "gpt-astra-latest", "resolves": "gpt-6-astra", "tier": "top", "latest": True},
        {"id": "gpt-sol-latest", "resolves": "gpt-6.1-sol", "tier": "top", "latest": True},
        {"id": "gpt-terra-latest", "resolves": "gpt-6.1-terra", "tier": "mid", "latest": True},
        {"id": "gpt-luna-latest", "resolves": "gpt-6-luna", "tier": "fast", "latest": True},
    ],
}
for _rows in ROWS.values():
    for _m in _rows:
        _m.update(name=_m["id"], desc="", family=rp.family_of(_m["id"]))
CAT = {p: {"models": rows} for p, rows in ROWS.items()}
BOTH = ["anthropic", "openai"]
BV = {"profile": "best-value"}


def _route(text, enabled=BOTH, usable=None, writing=None, writing_on=True, choice=None):
    choice = choice or {"provider": "anthropic", "model": "claude-opus-latest", "effort": None, "default": True}
    return rp.resolve(text, choice, policy=BV, enabled=enabled, catalog=CAT, usable=usable, writing=writing,
                      writing_on=writing_on, peers=ec.PEER)


# ---- the picker ------------------------------------------------------------------------------------------------

def test_cheapest_top_tier_model_wins_across_providers():
    pick = mv.best(mv.candidates(BOTH, CAT), "top")
    assert pick["runs"] == "gpt-6.1-sol"  # Sol costs half of Opus per token and is top tier


def test_only_signed_in_providers_take_part():
    assert mv.best(mv.candidates(["anthropic"], CAT), "top")["runs"] == "claude-opus-5-5"
    assert mv.best(mv.candidates(["openai"], CAT), "top")["runs"] == "gpt-6.1-sol"
    assert mv.best(mv.candidates([], CAT), "top") is None


def test_models_this_codex_login_lacks_are_left_out():
    pick = mv.best(mv.candidates(BOTH, CAT, {"openai": ["gpt-6-astra", "gpt-6-luna"]}), "top")
    assert pick["runs"] == "claude-opus-5-5"


def test_never_drops_below_the_capability_the_job_needs():
    cands = mv.candidates(BOTH, CAT)
    assert mv.best(cands, "top")["rank"] >= mv.RANK["top"]
    assert mv.best(cands, "frontier", allow_frontier=True)["runs"] == "claude-fable-5-2"  # cheaper of the two
    assert mv.best(cands, "mid")["runs"] == "gpt-6.1-terra"


def test_unpriced_models_never_beat_priced_ones():
    cands = mv.candidates(BOTH, CAT) + [{"provider": "openai", "model": "x", "runs": "gpt-9-mystery", "rank": 3,
                                         "price": None, "estimate": False}]
    assert mv.best(cands, "top")["runs"] == "gpt-6.1-sol"


# ---- execution (routing profile best-value) --------------------------------------------------------------------

def test_coding_and_questions_run_on_the_best_value_top_model():
    for text in ("add a retry to fetch_user in api/client.py", "what does the limits gate do?", "rename a.py to b.py"):
        r = _route(text)
        assert (r.provider, r.model, r.source) == ("openai", "gpt-sol-latest", "profile")
        assert "best value" in r.reason


def test_claude_only_user_gets_claude():
    r = _route("add a retry to fetch_user in api/client.py", enabled=["anthropic"])
    assert (r.provider, r.model) == ("anthropic", "claude-opus-latest")


def test_writing_may_go_cheaper_only_when_the_writing_setting_is_on():
    note = _route("summarise the meeting", writing="note")
    assert mv.rank_of(note.model) == mv.RANK["fast"] and note.writing == "note"
    doc = _route("write the README", writing="doc")
    assert doc.model == "gpt-terra-latest" and doc.writing == "doc"
    assert _route("write the README", writing="doc", writing_on=False).model == "gpt-sol-latest"


def test_a_chat_pick_and_a_per_message_override_still_win():
    pinned = {"provider": "anthropic", "model": "claude-opus-5-5", "effort": None, "default": False}
    assert _route("add a test", choice=pinned).model == "claude-opus-5-5"
    ov, text = rp.parse_override("@opus add a test")
    r = rp.resolve(text, {"provider": "anthropic", "model": "claude-opus-latest", "effort": None, "default": True},
                   policy=BV, enabled=BOTH, catalog=CAT, override=ov, peers=ec.PEER)
    assert r.source == "override" and r.provider == "anthropic"


def test_a_linked_pay_per_use_default_is_never_swapped():
    r = _route("add a test", choice={"provider": "deepseek", "model": "deepseek-v4", "effort": None, "default": True})
    assert r.provider == "deepseek"


def test_shipped_config_uses_best_value_for_planning_and_execution():
    from ruamel.yaml import YAML
    cfg = YAML(typ="safe").load((Path(__file__).resolve().parents[1] / "config" / "router.yaml").read_text())
    assert cfg["routing"]["profile"] == "best-value"
    assert cfg["planner"]["model"] == "auto"


# ---- planning (planner.model: auto) ----------------------------------------------------------------------------

@pytest.fixture()
def fixed_models(monkeypatch):
    monkeypatch.setattr(ec, "_models", lambda p: ROWS.get(p, []))
    monkeypatch.setattr(prov, "codex_models", lambda: [])


@pytest.mark.parametrize("on,want", [
    (["claude", "codex"], ("codex-cli", "gpt-6.1-sol")),
    (["claude"], ("claude-cli", "claude-opus-5-5")),
    (["codex"], ("codex-cli", "gpt-6.1-sol")),
])
def test_planner_auto_picks_the_best_value_signed_in_model(fixed_models, monkeypatch, on, want):
    from command_centre import common
    monkeypatch.setattr(common, "agents", lambda: type("A", (), {"enabled": staticmethod(lambda: on)}))
    p = prov.planner_config({"planner": {"provider": "auto", "model": "auto", "reasoning_effort": "high"}})
    assert (p["provider"], p["model"]) == want and p["auto"] and p["reasoning_effort"] == "high"


def test_planner_named_model_is_unchanged(fixed_models, monkeypatch):
    from command_centre import common
    monkeypatch.setattr(common, "agents", lambda: type("A", (), {"enabled": staticmethod(lambda: ["claude", "codex"])}))
    p = prov.planner_config({"planner": {"provider": "claude-cli", "model": "claude-opus-5-5"}})
    assert (p["provider"], p["model"]) == ("claude-cli", "claude-opus-5-5") and not p.get("auto")


# ---- end to end: the real request path ---------------------------------------------------------------------------

@pytest.fixture()
def path(tmp_path, monkeypatch, fixed_models):
    cfg = {"executor": {}, "router": {"plan_threshold": 3}, "routing": dict(BV),
           "planner": {"provider": "auto", "model": "auto"}}
    wire(tmp_path, monkeypatch, cfg)
    monkeypatch.setattr(cc, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(cc, "_JOBS", {})
    monkeypatch.setattr(cc, "_codex_models_safe", lambda: [])
    proj = tmp_path / "proj"; proj.mkdir()
    monkeypatch.setattr(cc.projects, "registry_for", lambda *a, **k: None)
    monkeypatch.setattr(cc.projects, "resolve", lambda text, cwd: (str(proj), "workspace"))
    monkeypatch.setattr(cc.projects, "folders_for", lambda p: (p, []))
    monkeypatch.setattr(cc.projects, "expand_with_project", lambda sid, p, x: (p, x))
    monkeypatch.setattr(cc, "_session_cwd", lambda: str(proj))
    monkeypatch.setattr(cc, "_early_start", lambda r, cfg: None)
    monkeypatch.setenv("TABBIE_LINKED", "claude,codex")
    calls = {"claude": [], "codex": []}
    monkeypatch.setattr(cc, "run_claude", lambda prompt, **k: calls["claude"].append(k) or
                        {"ok": True, "result": "Done.", "billing": "subscription"})
    monkeypatch.setattr(cc, "run_astra_executor", lambda prompt, **k: calls["codex"].append(k) or
                        {"ok": True, "result": "Done.", "model": k["model"], "billing": "chatgpt", "thread_id": "t"})
    return calls


def test_a_new_chat_runs_on_the_best_value_model_and_the_route_line_says_why(path):
    d = cc._route_turn("bv1", "add a retry to fetch_user in api/client.py and a test for it")
    rid = d.split('request_id="')[1].split('"')[0]
    assert "best value of your models" in d
    cc._execute(st.Request(rid))
    assert path["codex"] and rp.family_of(path["codex"][-1]["model"]) == "sol" and not path["claude"]


def test_planning_route_line_names_the_planner_model(path):
    assert cc._planner_name() == "GPT-6.1 Sol"
