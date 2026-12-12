"""TB-HO-3 routing policy: per-run override > chat pin > task-class rule > profile, the lightest permitted mode,
entitlements respected, and single-provider profiles that never hand work to the other provider.

The end-to-end tests drive the real request path (_route_turn / _execute) with the worker CLIs stubbed: no model
call, no quota. tests named test_gate_* are the benchmark's hard gates (bench/tb_ho_3/bench.py runs them)."""
from __future__ import annotations

import pytest

from cc_helpers import cc, ec, gate, request, st, wire
from command_centre import routing_policy as rp

CAT = {p: {"models": list(ec.CATALOG[p]["models"])} for p in ec.CATALOG}
BOTH = ["anthropic", "openai"]
LEO = {"profile": "balanced", "rules": {"frontend": {"model": "claude-opus-5-5"},
                                         "routine": {"model": "gpt-6.1-sol", "effort": "low"},
                                         "hard": {"model": "gpt-6-astra", "effort": "high"}}}


def _choice(provider="anthropic", model="claude-opus-5-5", effort=None, default=True):
    return {"provider": provider, "model": model, "effort": effort, "default": default}


def _resolve(text, choice=None, policy=None, enabled=BOTH, usable=None, override=None, writing=None):
    if override is None:
        override, text = rp.parse_override(text)
    return rp.resolve(text, choice or _choice(), policy=policy, enabled=enabled, catalog=CAT, usable=usable,
                      override=override, writing=writing, peers=ec.PEER)


# ---- task classes --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,cls", [
    ("make the navbar sticky on mobile and fix the button padding", "frontend"),
    ("rename utils.py to helpers.py", "routine"),
    ("run the tests", "routine"),
    ("there's an intermittent race condition in the job queue, find the root cause", "hard"),
    ("add a retry to fetch_user in api/client.py and a test for it", "coding"),
    ("what does the limits gate do?", "chat"),
    ("make it better", "ambiguous"),
    ("Move on to TB-HO-3", "chat"),
    ("x" * 21000, "long"),
])
def test_task_class(text, cls):
    assert rp.task_class(text)[0] == cls


def test_move_on_is_not_a_routine_chore_so_effort_is_not_lowered():
    assert rp.auto_effort("chat", "Move on to TB-HO-3 and build the benchmark harness for routing") == "medium"


# ---- resolution order ----------------------------------------------------------------------------------------

def test_balanced_default_keeps_the_chats_model_and_shows_the_reason():
    r = _resolve("add a retry to fetch_user in api/client.py and a test for it")
    assert (r.provider, r.model, r.effort, r.source, r.task_class) == ("anthropic", "claude-opus-5-5", "medium",
                                                                      "default", "coding")
    assert r.reason == "coding" and r.cross_provider


def test_leo_rules_by_task_class():
    fe = _resolve("restyle the landing page hero", policy=LEO)
    assert (fe.model, fe.source) == ("claude-opus-5-5", "rule") and "front-end" in fe.reason
    rt = _resolve("bump the version", policy=LEO)
    assert (rt.provider, rt.model, rt.effort) == ("openai", "gpt-6.1-sol", "low")
    hard = _resolve("find the root cause of the flaky deadlock in the worker pool", policy=LEO)
    assert (hard.model, hard.effort, hard.source) == ("gpt-6-astra", "high", "rule")


def test_pin_is_never_changed_by_rules_or_profiles():
    pinned = _choice("anthropic", "claude-sonnet-5-5", "low", default=False)
    for pol in (LEO, {"profile": "openai-only"}, {"profile": "claude-first"}):
        r = _resolve("bump the version", pinned, policy=pol)
        assert (r.provider, r.model, r.effort, r.source) == ("anthropic", "claude-sonnet-5-5", "low", "pin")
    # writing never downshifts a pinned chat either
    assert _resolve("summarise this PDF", pinned, writing="note").model == "claude-sonnet-5-5"


def test_per_run_override_wins_for_that_message_only():
    r = _resolve("@sonnet:low tidy the imports in app.py", _choice(default=False), policy=LEO)
    assert (r.model, r.effort, r.source) == ("claude-sonnet-latest", "low", "override")  # a family = its newest
    r = _resolve("@gpt-astra explain this stack trace")
    assert (r.provider, r.model) == ("openai", "gpt-astra-latest")
    ov, rest = rp.parse_override("@model=gpt-6-luna:high hi there")
    assert ov == {"model": "gpt-6-luna", "effort": "high"} and rest == "hi there"
    assert rp.parse_override("@astra plan it")[0] is None  # @astra stays the planner override
    assert rp.parse_override("email @sonnet")[0] is None    # only as the first word


def test_writing_drops_to_the_lighter_model_never_up():
    assert _resolve("summarise this PDF", writing="note").model == "claude-haiku-latest"
    assert _resolve("write a README for this repo", writing="doc").model == "claude-sonnet-latest"
    on_haiku = _choice("anthropic", "claude-haiku-5-5")
    assert _resolve("write a README for this repo", on_haiku, writing="doc").model == "claude-haiku-5-5"


def test_effort_is_high_only_when_asked():
    assert _resolve("add pagination to the users endpoint").effort == "medium"
    assert _resolve("think hard about the pagination for the users endpoint").effort == "high"
    assert _resolve("what is in config?").effort == "low"
    # short notes are low too, however they're phrased (found by the routing replay)
    assert _resolve("summarise meeting.txt into notes.md as exactly 3 bullet points", writing="note").effort == "low"
    assert _resolve("summarise this, think hard about what matters", writing="note").effort == "high"


# ---- entitlements --------------------------------------------------------------------------------------------

def test_rule_for_a_provider_that_is_off_is_skipped_with_a_reason():
    r = _resolve("bump the version", policy=LEO, enabled=["anthropic"])
    assert r.provider == "anthropic" and r.source == "default"
    assert r.skipped and "ChatGPT isn't signed in" in r.skipped[0]


def test_rule_for_a_model_the_login_lacks_is_skipped():
    r = _resolve("find the root cause of the deadlock", policy=LEO, usable={"openai": ["gpt-6.1-sol", "gpt-6-luna"]})
    assert r.model == "claude-opus-5-5" and "doesn't offer gpt-6-astra" in r.skipped[0]


def test_override_to_an_unavailable_model_falls_back_to_the_chat_model():
    r = _resolve("@sol fix the typo", enabled=["anthropic"])
    assert r.provider == "anthropic" and r.source != "override" and "refused" in r.skipped[0]


# ---- profiles ------------------------------------------------------------------------------------------------

def test_claude_first_moves_a_gpt_default_to_its_claude_equivalent():
    r = _resolve("add a test for parse_date in utils.py", _choice("openai", "gpt-6.1-sol"), {"profile": "claude-first"})
    assert (r.provider, r.model, r.source) == ("anthropic", "claude-opus-latest", "profile") and r.cross_provider


def test_single_provider_profiles():
    r = _resolve("add a test for parse_date in utils.py", policy={"profile": "openai-only"})
    assert (r.provider, r.model, r.cross_provider) == ("openai", "gpt-sol-latest", False)
    c = _resolve("bump the version", policy={**LEO, "profile": "claude-only"})
    assert c.provider == "anthropic" and not c.cross_provider and "claude-only profile" in c.skipped[0]
    o = _resolve("@opus hi", policy={"profile": "openai-only"})
    assert o.provider == "openai" and "refused" in o.skipped[0]


def test_no_route_ever_leaves_the_users_subscriptions():
    """No silent billing-source change: whatever the text, a default chat only lands on anthropic/openai."""
    for text in ("summarise this", "@model=deepseek-v4 hi", "refactor everything", "", "x" * 30000):
        for pol in (None, LEO, {"profile": "claude-only"}, {"profile": "openai-only"}, {"profile": "claude-first"}):
            assert _resolve(text, policy=pol).provider in BOTH


# ---- end to end: the real request path -----------------------------------------------------------------------

@pytest.fixture()
def path(tmp_path, monkeypatch):
    cfg = {"executor": {}, "router": {"plan_threshold": 3}, "routing": dict(LEO)}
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
    return cfg, calls, proj


def _blocked(agents_out):
    def check(agent, model=None, **k):
        if agent in agents_out:
            return gate.Gate(agent, "blocked", 97.0, "5h session", 1_800_000_000.0,
                             f"{'Claude' if agent == 'claude' else 'Codex'} is at 97% of its 5-hour window")
        return gate.Gate(agent, "ok", 10.0)
    return check


def _rid(directive):
    return directive.split('request_id="')[1].split('"')[0]


def test_route_line_shows_model_effort_and_reason_and_the_run_uses_it(path):
    cfg, calls, _ = path
    d = cc._route_turn("e1", "restyle the landing page hero")
    rid = _rid(d)
    assert "Route: Claude Opus 5.5 (medium) — scoped implementation · front-end work: your rule for frontend work" in d
    cc._execute(st.Request(rid))
    assert calls["claude"][-1]["model"] == "claude-opus-5-5" and calls["claude"][-1]["effort"] == "medium"
    assert not calls["codex"]


def test_rule_to_gpt_runs_on_codex_with_the_rule_effort(path):
    cfg, calls, _ = path
    rid = _rid(cc._route_turn("e2", "bump the version"))
    assert st.Request(rid)["routing"]["model"] == "gpt-6.1-sol"
    cc._execute(st.Request(rid))
    assert calls["codex"][-1]["model"] == "gpt-6.1-sol" and calls["codex"][-1]["effort"] == "low"
    assert not calls["claude"]


def test_override_token_is_stripped_from_the_prompt(path):
    cfg, calls, _ = path
    rid = _rid(cc._route_turn("e3", "@haiku what is in config.yaml?"))
    r = st.Request(rid)
    assert r["original_prompt"] == "what is in config.yaml?" and r["routing"]["source"] == "override"
    cc._execute(r)
    assert calls["claude"][-1]["model"] == "claude-haiku-latest"


def test_gate_pin_preserved_end_to_end(path):
    cfg, calls, _ = path
    ec.set_choice("e4", "anthropic", "claude-sonnet-5-5", "high")
    rid = _rid(cc._route_turn("e4", "bump the version"))
    cc._execute(st.Request(rid))
    assert calls["claude"][-1]["model"] == "claude-sonnet-5-5" and calls["claude"][-1]["effort"] == "high"
    assert not calls["codex"]


def test_gate_single_provider_profile_pauses_at_the_limit_even_with_takeover_on(path, monkeypatch):
    cfg, calls, proj = path
    cc.agents().save(takeover=True)
    cfg["routing"] = {"profile": "claude-only"}
    monkeypatch.setattr(gate, "check", _blocked({"claude"}))
    rid = _rid(cc._route_turn("e5", "add a test for parse_date in utils.py"))
    out = cc._execute(st.Request(rid))
    assert not calls["claude"] and not calls["codex"]  # paused: no GPT run, no Claude run
    assert out.get("usage_limit") and "Nothing was started" in out["note"]


def test_gate_balanced_profile_follows_the_takeover_setting(path, monkeypatch):
    cfg, calls, _ = path
    monkeypatch.setattr(gate, "check", _blocked({"claude"}))
    rid = _rid(cc._route_turn("e6", "add a test for parse_date in utils.py"))
    out = cc._execute(st.Request(rid))
    assert not calls["codex"] and out.get("usage_limit")  # takeover off (default): pause, no silent switch
    cc.agents().save(takeover=True)
    rid = _rid(cc._route_turn("e7", "add a test for parse_date in utils.py and one for parse_time"))
    out = cc._execute(st.Request(rid))
    assert calls["codex"] and "at its limit" in out["route"]  # policy-approved fallback, reason on the route line


def test_gate_single_provider_profile_never_falls_back_when_busy_or_hands_off(path, monkeypatch):
    cfg, calls, _ = path
    cfg["routing"] = {"profile": "claude-only"}
    monkeypatch.setattr(cc.providers.WorkerSlot, "all_busy", staticmethod(lambda *a, **k: True))
    rid = _rid(cc._route_turn("e8", "add a test for parse_date in utils.py"))
    r = st.Request(rid)
    cc._apply_route(r, ec.get_choice("e8"))
    assert cc._cross_ok(r) is False and cc._delegate_env(r, None, parent="claude", cwd=".", add_dirs=[],
                                                         model=None, effort=None) is None


def test_routing_is_decided_once_and_kept(path, monkeypatch):
    cfg, calls, _ = path
    rid = _rid(cc._route_turn("e9", "bump the version"))
    cfg["routing"] = {"profile": "claude-only"}  # a config change after the route line was shown
    cc._execute(st.Request(rid))
    assert calls["codex"] and not calls["claude"]  # the run uses the route the user was shown


def test_gate_no_duplicate_paid_call_when_the_same_message_is_retried(path, monkeypatch):
    cfg, calls, _ = path
    a = _rid(cc._route_turn("e10", "add a test for parse_date in utils.py"))
    b = _rid(cc._route_turn("e10", "add a test for parse_date in utils.py"))  # gateway / user resend while open
    assert a == b
    cc._execute(st.Request(a))
    assert len(calls["claude"]) == 1


def test_gate_no_work_before_approval_on_the_planning_route(path, monkeypatch):
    cfg, calls, _ = path
    ran = []
    monkeypatch.setattr(cc, "_execute", lambda r, feed=None, force=None: ran.append(r.id) or {"ok": True})
    d = cc._route_turn("e11", "@plan redesign the whole onboarding flow")
    assert "cc_astra_plan" in d and not ran and not calls["claude"] and not calls["codex"]
    r = st.Request(_rid(d))
    r["status"] = "awaiting_approval"; r.save()
    d2 = cc._route_turn("e11", "what would it cost?")  # a question is not approval: back to the planner
    assert "cc_astra_plan" in d2 and "execution waits for the user's approval" in d2
    assert st.Request(r.id)["status"] == "planning" and not ran and not calls["claude"]


# ---- "latest" aliases and pinned versions --------------------------------------------------------------------

def test_version_prefix_pins_that_exact_model():
    ov, rest = rp.parse_override("@sol-6.1:high fix it")
    assert ov == {"effort": "high", "model": "gpt-6.1-sol"} and rest == "fix it"
    assert rp.parse_override("@opus-5.5 hi")[0] == {"effort": None, "model": "claude-opus-5-5"}
    assert rp.parse_override("@gpt-astra-6.3 go")[0]["model"] == "gpt-6.3-astra"
    assert rp.parse_override("@sol-latest go")[0] == {"effort": None, "family": "sol"}
    assert rp.parse_override("@model=sol-latest go")[0]["model"] == "gpt-sol-latest"
    r = _resolve("@sol-6.1 fix the typo", usable={"openai": ["gpt-6.2-sol", "gpt-6.1-sol"]})
    assert (r.provider, r.model, r.source) == ("openai", "gpt-6.1-sol", "override")


def test_pinned_version_the_login_lacks_is_refused_but_latest_is_not():
    usable = {"openai": ["gpt-6.2-sol"]}
    r = _resolve("@sol-6.0 fix the typo", usable=usable)
    assert r.source != "override" and "doesn't offer gpt-6.0-sol" in r.skipped[0]
    assert _resolve("@sol fix the typo", usable=usable).model == "gpt-sol-latest"


def test_rule_accepts_short_latest_alias_and_full_ids():
    pol = {"rules": {"coding": {"model": "sol-latest"}, "frontend": {"model": "claude-opus-5-5"}}}
    assert _resolve("fix the bug in parser.py", policy=pol).model == "gpt-sol-latest"
    assert _resolve("restyle the navbar component", policy=pol).model == "claude-opus-5-5"
    assert rp.provider_of("gpt-sol-latest") == "openai" and rp.family_of("claude-opus-latest") == "opus"
