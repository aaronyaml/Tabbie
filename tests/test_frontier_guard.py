"""Guardrails: Tabbie never burns Fable / GPT Astra usage on its own.

Automatic picks, fallbacks and hand-offs stay on Opus / Sol; frontier models run only when the user asks, and a
chat pinned to one is capped per time window. Fixed catalogs only, so results match on every machine."""
from __future__ import annotations

from importlib import import_module

import pytest

from cc_helpers import cc, common, ec, prov, request, wire
from command_centre import routing_policy as rp

mv = import_module("command_centre.model_value")

ROWS = {
    "anthropic": [
        {"id": "claude-opus-latest", "resolves": "claude-opus-5-5", "tier": "top", "latest": True},
        {"id": "claude-fable-latest", "resolves": "claude-fable-5-2", "tier": "top", "latest": True},
        {"id": "claude-sonnet-latest", "resolves": "claude-sonnet-5-5", "tier": "mid", "latest": True},
        {"id": "claude-haiku-latest", "resolves": "claude-haiku-5-5", "tier": "fast", "latest": True},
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
DEFAULT_CHOICE = {"provider": "anthropic", "model": "claude-opus-latest", "effort": None, "default": True}


def _cheap_frontier(cands):
    """Make the frontier models the cheapest, the worst case for a price-only picker."""
    for c in cands:
        if c["rank"] == mv.FRONTIER:
            c["price"] = 0.01
    return cands


# ---- automatic picks never choose a frontier model --------------------------------------------------------------

def test_best_value_skips_frontier_even_when_it_is_cheapest():
    cands = _cheap_frontier(mv.candidates(BOTH, CAT))
    assert mv.best(cands, "top")["runs"] == "gpt-6.1-sol"
    assert not mv.is_frontier(mv.best(cands, "frontier")["runs"])  # asks for frontier: still a top model
    assert mv.best(cands, "top", allow_frontier=True)["rank"] == mv.FRONTIER  # model_guard.auto_frontier: true


def test_only_frontier_models_available_picks_nothing_automatically():
    cands = [c for c in mv.candidates(BOTH, CAT) if c["rank"] == mv.FRONTIER]
    assert mv.best(cands, "top") is None


def test_unpriced_models_pick_the_least_capable_that_qualifies():
    cands = [{"provider": "openai", "model": m, "runs": m, "rank": r, "price": None, "estimate": False}
             for m, r in (("gpt-9-astra", 4), ("gpt-9-sol", 3), ("gpt-9-terra", 2))]
    assert mv.best(cands, "top", allow_frontier=True)["runs"] == "gpt-9-sol"


@pytest.mark.parametrize("text", ["add a retry to fetch_user in api/client.py", "refactor the whole auth layer",
                                  "what does the limits gate do?"])
def test_new_chat_routing_never_lands_on_fable_or_astra(monkeypatch, text):
    monkeypatch.setattr(mv, "blended_price", lambda m: (0.01, False) if mv.is_frontier(m) else (1.0, False))
    r = rp.resolve(text, DEFAULT_CHOICE, policy={"profile": "best-value"}, enabled=BOTH, catalog=CAT,
                   peers=ec.PEER, guard={"auto_frontier": False})
    assert not mv.is_frontier(r.model) and r.source == "profile"
    on = rp.resolve(text, DEFAULT_CHOICE, policy={"profile": "best-value"}, enabled=BOTH, catalog=CAT,
                    peers=ec.PEER, guard={"auto_frontier": True})
    assert mv.is_frontier(on.model)  # the opt-in really opts in


def test_moving_by_tier_to_the_other_provider_skips_astra():
    assert rp.peer("anthropic", "claude-zeta-latest", CAT, {}) == "gpt-sol-latest"


# ---- fallbacks and hand-offs step down ---------------------------------------------------------------------------

@pytest.fixture()
def fixed_models(monkeypatch):
    monkeypatch.setattr(ec, "_models", lambda p: ROWS.get(p, []))
    monkeypatch.setattr(ec, "providers_on", lambda: ["anthropic", "openai"])
    monkeypatch.setattr(common, "load_config", lambda: {})


def test_limit_switch_and_handoff_from_fable_go_to_sol_not_astra(fixed_models):
    assert ec.peer_model("anthropic", "claude-fable-latest")["model"] == "gpt-sol-latest"
    assert ec.peer_model("openai", "gpt-astra-latest")["model"] == "claude-opus-latest"
    assert ec.peer_model("anthropic", "claude-opus-latest")["model"] == "gpt-sol-latest"


def test_your_own_pairing_in_router_yaml_is_kept(fixed_models):
    got = ec.peer_model("anthropic", "claude-fable-latest", {"claude-fable-latest": "gpt-astra-latest"})
    assert got["model"] == "gpt-astra-latest"


def test_a_login_without_the_peer_falls_back_to_a_non_frontier_model(fixed_models):
    got = ec.peer_model("anthropic", "claude-opus-latest", None, ["gpt-6-astra", "gpt-6.1-terra"])
    assert got["model"] == "gpt-terra-latest"


def test_takeover_runs_sol_not_the_planner_model(fixed_models):
    cfg = {"planner": {"model": "auto"}}
    assert prov.takeover_model(cfg) == "gpt-sol-latest"
    assert prov.takeover_model(cfg, "gpt-astra-latest") == "gpt-sol-latest"
    assert prov.takeover_model({"takeover": {"model": "gpt-astra-latest"}}) == "gpt-astra-latest"  # explicit


def test_planner_on_claude_only_install_falls_back_to_sol(monkeypatch, fixed_models):
    monkeypatch.setattr(common, "agents", lambda: type("A", (), {"enabled": staticmethod(lambda: ["codex"])}))
    p = prov.planner_config({"planner": {"provider": "claude-cli", "model": "claude-opus-5-5"}})
    assert p["provider"] == "codex-cli" and rp.family_of(p["model"]) == "sol"


def test_fable_worker_runs_its_subagents_on_opus(fixed_models):
    env = prov.subagent_env("claude-fable-latest", {})
    assert rp.family_of(env["CLAUDE_CODE_SUBAGENT_MODEL"]) == "opus"
    assert prov.subagent_env("claude-opus-latest", {}) == {}
    assert prov.subagent_env("claude-fable-5-2", {"model_guard": {"frontier_subagents": True}}) == {}


# ---- a chat pinned to a frontier model is capped -----------------------------------------------------------------

@pytest.fixture()
def capped_env(tmp_path, monkeypatch, fixed_models):
    cfg = {"executor": {}, "routing": {"profile": "best-value"},
           "model_guard": {"frontier_max_runs": 2, "frontier_window_hours": 5}}
    wire(tmp_path, monkeypatch, cfg)
    monkeypatch.setattr(mv, "_runs_file", lambda: tmp_path / "frontier_runs.json")
    monkeypatch.setattr(cc, "_codex_models_safe", lambda: [])
    return cfg


def _routed(text, choice, override=None):
    r = request(text)
    if override:
        r["run_override"] = override
        r.save()
    return cc._route_for(r, choice)


def test_pinned_fable_steps_down_to_opus_after_the_cap(capped_env):
    pin = {"provider": "anthropic", "model": "claude-fable-latest", "effort": None, "default": False}
    first, second = _routed("add a test", pin), _routed("add another test", pin)
    assert first["model"] == second["model"] == "claude-fable-latest"
    third = _routed("and one more", pin)
    assert third["model"] == "claude-opus-latest" and third["source"] == "guard"
    assert "cap reached" in third["reason"] and "@fable" in third["reason"]
    # the step-down is what actually runs
    assert cc._apply_route(request("x"), pin)["model"] == "claude-opus-latest"


def test_at_fable_on_a_message_always_runs_fable(capped_env):
    pin = {"provider": "anthropic", "model": "claude-fable-latest", "effort": None, "default": False}
    for t in ("a", "b"):
        _routed(t, pin)
    got = _routed("do it", pin, override={"family": "fable"})
    assert got["model"] == "claude-fable-latest" and got["source"] == "override"


def test_runs_outside_the_window_no_longer_count(capped_env, monkeypatch):
    now = 1_000_000.0
    mv.frontier_record("claude-fable-5-2", now=now - 6 * 3600, cfg=capped_env)
    mv.frontier_record("gpt-6-astra", now=now - 6 * 3600, cfg=capped_env)
    assert mv.frontier_capped(now=now, cfg=capped_env)[0] is False
    mv.frontier_record("claude-opus-5-5", now=now, cfg=capped_env)  # not frontier: not counted
    mv.frontier_record("gpt-6-astra", now=now, cfg=capped_env)
    mv.frontier_record("claude-fable-5-2", now=now, cfg=capped_env)
    assert mv.frontier_capped(now=now, cfg=capped_env) == (True, 2, 2)
    assert mv.frontier_capped(now=now, cfg={"model_guard": {"frontier_max_runs": 0}})[0] is False


def test_shipped_config_keeps_frontier_off_automatic_picks():
    from ruamel.yaml import YAML
    from pathlib import Path
    cfg = YAML(typ="safe").load((Path(__file__).resolve().parents[1] / "config" / "router.yaml").read_text())
    g = mv.guard(cfg)
    assert g["auto_frontier"] is False and g["frontier_subagents"] is False and g["frontier_max_runs"] > 0
