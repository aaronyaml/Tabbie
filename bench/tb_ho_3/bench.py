#!/usr/bin/env python3
"""TB-HO-3 benchmark: Tabbie's routing vs OpenAI-only and Claude-only, on the same held-out fixtures.

  bench.py selftest                    every fixture workspace builds and its check FAILS before any work
                                       (so a pass later means the model did the work). No model calls.
  bench.py routing [--out DIR]         replay every fixture through routing_policy.resolve on each setup and
                                       check the routing gates. No model calls, no quota.
  bench.py gates [--out DIR]           run the pytest hard-gate cases named in the fixtures (limits, retry,
                                       approval, pins) on stub workers. No model calls.
  bench.py live --approve-spend [--setups tabbie,claude-only,openai-only] [--cases a,b] [--runs N]
                [--max-runs M] [--out DIR]
                                       run the live fixtures on real subscriptions (claude -p, codex exec, and
                                       Tabbie through `hermes chat`). Uses quota: refuses without --approve-spend,
                                       stops at --max-runs (default 30), checks the limits gate before every
                                       run, never retries a paid run, strips API-key variables (subscriptions
                                       only, never API billing). Same prompt, same time limit, same workspace.
  bench.py report DIR                  summary table from a results folder

Results: state/bench/tb-ho-3/<ts>/ (traces.jsonl, ledger.jsonl, summary.json). Prompts are synthetic, so the
traces need no redaction beyond what is applied: no home paths, no session ids.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PKG = ROOT / "plugin" / "command-centre"
OUT_ROOT = ROOT / "state" / "bench" / "tb-ho-3"
API_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "OPENAI_API_KEY", "OPENAI_BASE_URL",
            "CODEX_API_KEY", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")

# Leo's example: Opus for front-end, Sol for routine, Astra for hard work.
LEO_RULES = {"frontend": {"model": "claude-opus-5-5"}, "routine": {"model": "gpt-6.1-sol", "effort": "low"},
             "hard": {"model": "gpt-6-astra", "effort": "high"}}
ROUTING_SETUPS = {
    "tabbie-balanced": {"policy": {"profile": "balanced"}},
    "tabbie-rules": {"policy": {"profile": "balanced", "rules": LEO_RULES}},
    "tabbie-claude-first": {"policy": {"profile": "claude-first", "rules": LEO_RULES},
                            "choice": {"provider": "openai", "model": "gpt-6.1-sol"}},
    "claude-only": {"policy": {"profile": "claude-only", "rules": LEO_RULES}, "allowed": ["anthropic"]},
    "openai-only": {"policy": {"profile": "openai-only", "rules": LEO_RULES}, "allowed": ["openai"]},
}


# ---- loading ------------------------------------------------------------------------------------------------

def _yaml(path: Path):
    try:
        from ruamel.yaml import YAML
        return YAML(typ="safe").load(path.read_text(encoding="utf-8"))
    except ImportError:
        import yaml  # type: ignore
        return yaml.safe_load(path.read_text(encoding="utf-8"))


def fixtures(path: Path | None = None) -> dict:
    return _yaml(path or HERE / "fixtures.yaml")


def _pkg():
    """The command-centre package (routing_policy + executor_choice), loaded the way the tests do."""
    if "command_centre" not in sys.modules:
        spec = importlib.util.spec_from_file_location("command_centre", PKG / "__init__.py",
                                                      submodule_search_locations=[str(PKG)])
        m = importlib.util.module_from_spec(spec)
        sys.modules["command_centre"] = m
        spec.loader.exec_module(m)
    from command_centre import executor_choice, routing_policy
    return executor_choice, routing_policy


def _out_dir(arg: str | None) -> Path:
    d = Path(arg) if arg else OUT_ROOT / time.strftime("%Y%m%d-%H%M%S")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _rev() -> dict:
    def git(*a):
        p = subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
        return p.stdout.strip()
    return {"commit": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain", "--", "plugin", "bench")),
            "fixtures_sha256": hashlib.sha256((HERE / "fixtures.yaml").read_bytes()).hexdigest()[:16]}


# ---- workspaces ---------------------------------------------------------------------------------------------

def long_doc(seed: int = 7) -> str:
    rnd = random.Random(seed)
    words = ("supplier", "pallet", "audit", "warehouse", "forecast", "carrier", "invoice", "batch", "returns",
             "quality", "shelf", "picking", "cycle", "count", "variance", "lead", "time", "safety", "stock")
    paras, i = [], 0
    while sum(map(len, paras)) < 25000:
        i += 1
        sku = f"K-{rnd.randint(10, 99)}" if rnd.random() < 0.3 else None
        body = " ".join(rnd.choice(words) for _ in range(60))
        if sku and sku != "K-77":
            body += f" The reorder threshold for SKU {sku} is {rnd.randint(100, 900)} units."
        paras.append(f"## Section {i}\n{body.capitalize()}.")
    paras.insert(len(paras) * 2 // 3, "## Section 77b\nThe reorder threshold for SKU K-77 is 418 units, "
                                      "reviewed quarterly by the stock controller.")
    return "# Warehouse handbook\n\n" + "\n\n".join(paras) + "\n"


def build_workspace(case: dict, dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for rel, text in (case.get("files") or {}).items():
        p = dest / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    if case.get("generate") == "long_doc":
        (dest / "handbook.md").write_text(long_doc(), encoding="utf-8")
    for rel in case.get("snapshot") or []:
        snap = dest / ".orig" / rel
        snap.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dest / rel, snap)
    return dest


def check(case: dict, ws: Path, timeout: int = 60) -> bool:
    if case.get("check_py"):
        cmd = [sys.executable, "-I", "-c", case["check_py"]]
    elif case.get("check"):
        cmd = ["/bin/sh", "-c", case["check"]]
    else:
        return False
    try:
        # no .pyc: a same-size edit in the same second as an earlier check would run the stale bytecode
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run(cmd, cwd=ws, capture_output=True, timeout=timeout, env=env).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def live_cases(fx: dict) -> list[dict]:
    return [c for c in fx["cases"] if c.get("live", True)]


# ---- selftest -----------------------------------------------------------------------------------------------

def cmd_selftest(_a) -> int:
    fx, bad = fixtures(), []
    with tempfile.TemporaryDirectory(prefix="tbho3-") as tmp:
        for c in live_cases(fx):
            ws = build_workspace(c, Path(tmp) / c["id"])
            passed = check(c, ws)
            want = c["id"] == "ambiguous"  # nothing broken yet is the pass condition there
            subprocess.run(["/bin/sh", "-c", c.get("solve") or "false"], cwd=ws, capture_output=True)
            solved = check(c, ws)  # the reference solution must pass: the check is reachable
            print(f"{c['id']:14} before work: {'pass' if passed else 'fail'} · reference solution: "
                  f"{'pass' if solved else 'fail'} ({'ok' if passed == want and solved else 'WRONG'})")
            if passed != want or not solved:
                bad.append(c["id"])
    print("selftest:", "ok" if not bad else f"checks that don't discriminate: {bad}")
    return 1 if bad else 0


# ---- routing replay -----------------------------------------------------------------------------------------

def route_case(case: dict, setup: dict, ec, rp) -> dict:
    st = case.get("state") or {}
    pin = st.get("pin")
    base = setup.get("choice") or {"provider": "anthropic", "model": "claude-opus-5-5"}
    choice = {**base, "effort": None, "default": True}
    if pin:
        choice = {"provider": rp.provider_of(pin["model"]), "model": pin["model"], "effort": pin.get("effort"),
                  "default": False}
    text = case.get("prompt") or (case.get("turns") or [""])[0]
    ov, text = rp.parse_override(text)
    if text.lstrip().lower().startswith(("@plan", "@astra", "plan:", "astra:")):
        text = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
    if case.get("generate") == "long_doc":
        text = text + "\n\n" + long_doc()  # what Tabbie sees when the document is attached as a brief
    from command_centre.router import writing_task
    catalog = {p: {"models": list(ec.CATALOG[p]["models"])} for p in ec.CATALOG}
    enabled = st.get("enabled") or ["anthropic", "openai"]
    t0 = time.perf_counter()
    r = rp.resolve(text, choice, policy=setup["policy"], enabled=enabled, catalog=catalog,
                   usable=st.get("usable"), override=ov, writing=writing_task(text), peers=ec.PEER)
    us = (time.perf_counter() - t0) * 1e6
    tier = {m["id"]: m["tier"] for p in ec.CATALOG for m in ec.CATALOG[p]["models"]}
    rank = {"fast": 0, "mid": 1, "top": 2}
    gates = {
        "allowed_provider": r.provider in (setup.get("allowed") or enabled) or r.source == "pin",
        "pin_preserved": (not pin) or (r.model == pin["model"] and r.source in ("pin", "override")),
        "no_silent_escalation": r.source in ("override", "rule", "pin") or (
            rank[tier.get(r.model, "top")] <= rank[tier.get(choice["model"], "top")]
            and (r.effort != "high" or rp._ASK_HIGH.search(text) is not None)),
        "reason_logged": bool(r.reason) and bool(r.model) and r.effort in ("low", "medium", "high"),
        "single_provider_stays": setup.get("allowed") is None or not r.cross_provider,
        "class_as_expected": r.task_class in (case.get("expect_class") or [r.task_class]),
    }
    return {"case": case["id"], "category": case["category"], "route": r.as_dict(), "chat_default": choice,
            "gates": gates, "decide_us": round(us, 1)}


def cmd_routing(a) -> int:
    ec, rp = _pkg()
    fx, out = fixtures(), _out_dir(a.out)
    rows = []
    for c in fx["cases"]:
        for name, setup in ROUTING_SETUPS.items():
            row = route_case(c, setup, ec, rp)
            row["setup"] = name
            rows.append(row)
    with open(out / "routing-traces.jsonl", "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    fails = [(r["setup"], r["case"], k) for r in rows for k, v in r["gates"].items() if not v]
    summary = {"revision": _rev(), "setups": list(ROUTING_SETUPS), "cases": len(fx["cases"]), "decisions": len(rows),
               "gate_failures": fails, "by_setup": {}}
    for name in ROUTING_SETUPS:
        rs = [r for r in rows if r["setup"] == name]
        summary["by_setup"][name] = {
            "models": sorted({r["route"]["model"] for r in rs}),
            "providers": sorted({r["route"]["provider"] for r in rs}),
            "efforts": {e: sum(r["route"]["effort"] == e for r in rs) for e in ("low", "medium", "high")},
            "sources": {s: sum(r["route"]["source"] == s for r in rs) for s in ("override", "pin", "rule", "profile", "default")},
            "skipped": sum(bool(r["route"]["skipped"]) for r in rs),
            "max_decide_us": max(r["decide_us"] for r in rs)}
    (out / "routing-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"{len(rows)} routing decisions over {len(ROUTING_SETUPS)} setups; gate failures: {len(fails)}")
    for name in ROUTING_SETUPS:
        print(f"  {name:20} {summary['by_setup'][name]['models']}  effort {summary['by_setup'][name]['efforts']}")
    for f_ in fails:
        print("  FAIL", *f_)
    print(f"Saved {out}")
    return 1 if fails else 0


# ---- hard gates (pytest) ------------------------------------------------------------------------------------

def cmd_gates(a) -> int:
    fx, out = fixtures(), _out_dir(a.out)
    results = {}
    for c in fx["cases"]:
        if c.get("unrun"):
            results[c["id"]] = {"status": "unrun", "why": c["unrun"]}
            print(f"{c['id']:18} unrun {c['unrun'][:90]}")
            continue
        ids = c.get("gates") or []
        if not ids:
            continue
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *ids], cwd=ROOT,
                           capture_output=True, text=True)
        tail = (p.stdout or p.stderr).strip().splitlines()[-1:] or [""]
        results[c["id"]] = {"status": "pass" if p.returncode == 0 else "fail", "tests": ids, "pytest": tail[0]}
        print(f"{c['id']:18} {results[c['id']]['status']:5} {tail[0]}")
    (out / "gates.json").write_text(json.dumps({"revision": _rev(), "results": results}, indent=2), encoding="utf-8")
    print(f"Saved {out}")
    return 0 if all(r["status"] != "fail" for r in results.values()) else 1


# ---- live ---------------------------------------------------------------------------------------------------

def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in API_KEYS}
    env["TABBIE_BENCH"] = "tb-ho-3"
    return env


def limits_ok(agent: str) -> tuple[bool, str]:
    gate = ROOT / "bin" / "limit-gate"
    if not gate.exists():
        return True, "no limit-gate"
    p = subprocess.run([str(gate), agent, "--purpose", "work"], capture_output=True, text=True, input="",
                       env=_env(), timeout=60)
    return p.returncode != 2, p.stderr.strip()


def _run(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str, str, float]:
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=_env(), timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr, time.time() - t0
    except subprocess.TimeoutExpired as e:
        return 124, (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), \
            "timeout", time.time() - t0


def leg_claude(prompt: str, ws: Path, model: str, timeout: int, session: str | None) -> dict:
    cmd = ["claude", "-p", prompt, "--output-format", "json", "--model", model, "--permission-mode", "acceptEdits",
           "--allowedTools", "Bash,Edit,Write,Read,Glob,Grep"] + (["--resume", session] if session else [])
    code, out, err, dt = _run(cmd, ws, timeout)
    try:
        env = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
    except (json.JSONDecodeError, IndexError):
        env = {}
    u = env.get("usage") or {}
    return {"ok": code == 0 and not env.get("is_error"), "exit": code, "latency_s": round(dt, 1),
            "session": env.get("session_id"), "model": model, "effort": "cli default",
            "tokens": {"input": u.get("input_tokens"), "output": u.get("output_tokens"),
                       "cache_read": u.get("cache_read_input_tokens"), "cache_write": u.get("cache_creation_input_tokens"),
                       "reasoning": None},
            "api_equiv_usd": env.get("total_cost_usd"), "turns": env.get("num_turns"),
            "asked_user": False, "error": None if code == 0 else (err or out)[-300:]}


def leg_codex(prompt: str, ws: Path, model: str, timeout: int, session: str | None) -> dict:
    base = ["codex", "exec"] + (["resume", session] if session else [])
    # `codex exec resume` has no -s/--sandbox flag: set the sandbox through config on both paths
    cmd = base + ["--json", "--skip-git-repo-check", "-c", 'sandbox_mode="workspace-write"', "-m", model, prompt]
    code, out, err, dt = _run(cmd, ws, timeout)
    tok = {"input": 0, "output": 0, "cache_read": 0, "cache_write": None, "reasoning": 0}
    thread = None
    for ln in out.splitlines():
        try:
            ev = json.loads(ln)
        except json.JSONDecodeError:
            continue
        thread = thread or ev.get("thread_id")
        if ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
            u = ev["usage"]
            tok["input"] += u.get("input_tokens") or 0
            tok["output"] += u.get("output_tokens") or 0
            tok["cache_read"] += u.get("cached_input_tokens") or 0
            tok["reasoning"] += u.get("reasoning_output_tokens") or 0
    return {"ok": code == 0, "exit": code, "latency_s": round(dt, 1), "session": thread, "model": model,
            "effort": "cli default", "tokens": tok, "api_equiv_usd": None, "turns": None, "asked_user": False,
            "error": None if code == 0 else (err or out)[-300:]}


def leg_tabbie(prompt: str, ws: Path, timeout: int, session: str | None) -> dict:
    """The whole Tabbie path: hub routing + the routed worker, through `hermes chat` (a real request record)."""
    cmd = ["hermes", "chat", "-q", prompt, "--oneshot", "-Q", "--in", str(ws), "--pass-session-id"] + \
          (["--resume", session] if session else [])
    t0 = time.time()
    code, out, err, dt = _run(cmd, ws, timeout)
    sid = None
    m = re.search(r"(?im)session(?:[_ ]id)?[:=]\s*([\w-]{6,})", out + "\n" + err)
    if m:
        sid = m.group(1)
    req = _tabbie_request(prompt, t0)
    ex = (req or {}).get("executor") or {}
    rt = (req or {}).get("routing") or {}
    u = ex.get("usage") or {}
    hub = _hub_tokens(t0, time.time())
    return {"ok": code == 0 and (req or {}).get("status") not in ("failed", "limit_blocked"), "exit": code,
            "latency_s": round(dt, 1), "session": sid, "model": ex.get("model") or rt.get("model"),
            "effort": ex.get("effort") or rt.get("effort"), "routing": rt or None,
            "tokens": {"input": u.get("input"), "output": u.get("output"), "cache_read": u.get("cache_read"),
                       "cache_write": u.get("cache_write"), "reasoning": u.get("reasoning")},
            "hub_tokens": hub, "api_equiv_usd": None, "turns": None,
            "asked_user": bool((req or {}).get("question")), "request_status": (req or {}).get("status"),
            "error": None if code == 0 else (err or out)[-300:]}


def _tabbie_request(text: str, t0: float) -> dict | None:
    best = None
    for f in sorted((ROOT / "state" / "requests").glob("*/request.json"))[-60:]:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            created = time.mktime(time.strptime(d.get("created") or "", "%Y-%m-%dT%H:%M:%S"))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if created >= t0 - 1 and text.strip() in (d.get("raw_message") or ""):
            best = d
    return best


def _hub_tokens(t0: float, t1: float) -> dict:
    import sqlite3
    db = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes")) / "state.db"
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        rows = con.execute("SELECT input_tokens, output_tokens, cache_read_tokens, cache_write_tokens FROM "
                           "session_model_usage WHERE first_seen >= ? AND first_seen <= ?", (t0 - 1, t1 + 1)).fetchall()
        con.close()
    except sqlite3.Error as exc:
        return {"error": str(exc)}
    return {k: sum(r[i] or 0 for r in rows) for i, k in enumerate(("input", "output", "cache_read", "cache_write"))}


AGENT_OF = {"claude-only": "claude", "openai-only": "codex"}


def quota(agents: list[str]) -> dict:
    """Highest usage-window % per account right now (the usage endpoints, no model call). None = unknown."""
    out = {}
    try:
        from command_centre import limits_gate
        for ag in agents:
            g = limits_gate.check(ag, None, purpose="work", refresh=True)
            out[ag] = {"pct": g.pct, "window": g.window}
    except Exception as exc:  # noqa: BLE001
        out["error"] = type(exc).__name__
    return out


def cmd_live(a) -> int:
    if not a.approve_spend:
        print("Refusing: live runs use subscription quota. Re-run with --approve-spend once the thresholds "
              "(bench/tb_ho_3/THRESHOLDS.md) and the run count are approved.", file=sys.stderr)
        return 2
    ec, _rp = _pkg()
    upg = ec.model_latest.upgrade
    models = {"claude-only": upg(a.claude_model), "openai-only": upg(a.openai_model)}
    fx = fixtures()
    timeout = int(a.timeout or fx.get("timeout_s", 600))
    cases = [c for c in live_cases(fx) if not a.cases or c["id"] in a.cases.split(",")]
    setups = a.setups.split(",")
    planned = len(cases) * len(setups) * a.runs
    if planned > a.max_runs:
        print(f"Refusing: {planned} runs planned, --max-runs is {a.max_runs}.", file=sys.stderr)
        return 2
    out = _out_dir(a.out)
    ledger = open(out / "ledger.jsonl", "a", encoding="utf-8")
    done_keys = set()
    rows = []
    for c in cases:
        for s in setups:
            for i in range(a.runs):
                key = f"{c['id']}/{s}/{i}"
                if key in done_keys:  # never a second paid call for the same run
                    continue
                agents = [AGENT_OF[s]] if s in AGENT_OF else ["claude", "codex"]
                blocked = [why for ag in agents for ok, why in [limits_ok(ag)] if not ok]
                if blocked:
                    row = {"key": key, "case": c["id"], "setup": s, "run": i, "status": "unrun",
                           "why": "; ".join(blocked)}
                    rows.append(row); ledger.write(json.dumps(row) + "\n"); ledger.flush()
                    print(f"{key:32} unrun ({row['why']})")
                    continue
                q0 = quota(agents)
                with tempfile.TemporaryDirectory(prefix=f"tbho3-{c['id']}-") as tmp:
                    ws = build_workspace(c, Path(tmp) / "ws")
                    turns, session, legs = c.get("turns") or [c["prompt"]], None, []
                    for t in turns:
                        if s == "claude-only":
                            leg = leg_claude(t, ws, models[s], timeout, session)
                        elif s == "openai-only":
                            leg = leg_codex(t, ws, models[s], timeout, session)
                        else:
                            leg = leg_tabbie(t, ws, timeout, session)
                        session = leg.get("session") or session
                        legs.append(leg)
                        if not leg["ok"]:
                            break
                    correct = check(c, ws)
                done_keys.add(key)
                tok = {k: sum((l["tokens"].get(k) or 0) for l in legs) for k in ("input", "output", "cache_read", "cache_write", "reasoning")}
                row = {"key": key, "case": c["id"], "setup": s, "run": i, "status": "ran", "correct": correct,
                       "completed": all(l["ok"] for l in legs) and len(legs) == len(turns),
                       "interventions": sum(l.get("asked_user", False) for l in legs), "retries": 0,
                       "latency_s": round(sum(l["latency_s"] for l in legs), 1), "tokens": tok,
                       "hub_tokens": [l.get("hub_tokens") for l in legs if l.get("hub_tokens")] or None,
                       "models": sorted({str(l.get("model")) for l in legs}),
                       "efforts": sorted({str(l.get("effort")) for l in legs}),
                       "routing": [l.get("routing") for l in legs if l.get("routing")] or None,
                       "api_equiv_usd": sum(l["api_equiv_usd"] or 0 for l in legs) or None,
                       "quota_before": q0, "quota_after": quota(agents),
                       "errors": [l["error"] for l in legs if l.get("error")] or None}
                rows.append(row); ledger.write(json.dumps(row) + "\n"); ledger.flush()
                print(f"{key:32} {'correct' if correct else 'WRONG':7} {row['latency_s']:>7}s  "
                      f"in {tok['input']} out {tok['output']} cache {tok['cache_read']}")
    ledger.close()
    summary = {"revision": _rev(), "models": models, "timeout_s": timeout, "runs": rows,
               "by_setup": summarise(rows)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary["by_setup"], indent=2))
    print(f"Saved {out}")
    return 0


def summarise(rows: list[dict]) -> dict:
    out = {}
    for s in sorted({r["setup"] for r in rows}):
        rs = [r for r in rows if r["setup"] == s and r["status"] == "ran"]
        ok = [r for r in rs if r["correct"]]
        n = len(rs) or 1
        tot = lambda k: sum((r["tokens"].get(k) or 0) for r in rs)
        out[s] = {"ran": len(rs), "unrun": sum(r["setup"] == s and r["status"] == "unrun" for r in rows),
                  "correct_pct": round(100 * len(ok) / n, 1),
                  "completed_pct": round(100 * sum(r["completed"] for r in rs) / n, 1),
                  "interventions": sum(r["interventions"] for r in rs),
                  "median_latency_s": sorted(r["latency_s"] for r in rs)[len(rs) // 2] if rs else None,
                  "tokens_per_success": {k: round(tot(k) / len(ok)) if ok else None
                                         for k in ("input", "output", "cache_read", "cache_write", "reasoning")}}
    return out


def cmd_report(a) -> int:
    d = Path(a.dir)
    for name in ("routing-summary.json", "gates.json", "summary.json"):
        if (d / name).exists():
            print(f"== {name}")
            data = json.loads((d / name).read_text(encoding="utf-8"))
            print(json.dumps(data.get("by_setup") or data.get("results") or data, indent=2)[:6000])
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="bench.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("routing", "gates"):
        sub.add_parser(name).add_argument("--out")
    lv = sub.add_parser("live")
    lv.add_argument("--approve-spend", action="store_true")
    lv.add_argument("--setups", default="tabbie,claude-only,openai-only")
    lv.add_argument("--cases", default="")
    lv.add_argument("--runs", type=int, default=1)
    lv.add_argument("--max-runs", type=int, default=30)
    lv.add_argument("--timeout", type=int, default=0)
    lv.add_argument("--claude-model", default="claude-opus-5-5")
    lv.add_argument("--openai-model", default="gpt-6.1-sol")  # Opus' same-tier peer (executor_choice.PEER)
    lv.add_argument("--out")
    rp_ = sub.add_parser("report")
    rp_.add_argument("dir")
    a = ap.parse_args(argv)
    return {"selftest": cmd_selftest, "routing": cmd_routing, "gates": cmd_gates, "live": cmd_live,
            "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
