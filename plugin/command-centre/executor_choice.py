"""Per-conversation executor choice: which worker model runs this conversation's requests.

The WebUI composer's model chip sets it through the sidecar; it lives in the command-centre session
state (state/sessions/<id>.json, key "executor_choice"). No choice = Anthropic, the most capable Opus.

  anthropic -> Claude Code (`claude -p --model <id> [--effort <level>]`, Claude Max OAuth)
  openai    -> Codex (`codex exec -m <id> [-c model_reasoning_effort=...]`, ChatGPT plan OAuth)
  <other>   -> a linked model provider (model_providers: DeepSeek, Kimi, an API key, Ollama...), run in
               Claude Code or Codex pointed at that provider. Listed only once it is linked.

Only models verified to run on the user's subscriptions are listed (tiny `say hi` runs, 2026-10-28).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import model_latest
from .common import STATE_DIR, write_json
from .state import save_session_state, session_state

KEY = "executor_choice"
EFFORTS = ("low", "medium", "high")  # both CLIs accept these; None = the CLI's own default

CATALOG: dict[str, dict] = {
    # One row per family that always runs its newest model ("Opus latest": the CLI's own list says which), then
    # every version the CLIs know, each pinned to exactly that version (_models). Ids: model_latest aliases.
    "anthropic": {
        "name": "Anthropic",
        "worker": "Claude Code",
        "models": [
            {"id": "claude-opus-latest", "family": "opus", "desc": "Complex coding work", "tier": "top"},
            {"id": "claude-fable-latest", "family": "fable", "desc": "Hardest problems, slower", "tier": "top"},
            {"id": "claude-sonnet-latest", "family": "sonnet", "desc": "Fast everyday coding", "tier": "mid"},
            {"id": "claude-haiku-latest", "family": "haiku", "desc": "Quick simple tasks", "tier": "fast"},
        ],
    },
    "openai": {
        "name": "OpenAI",
        "worker": "Codex",
        "models": [
            {"id": "gpt-astra-latest", "family": "astra", "desc": "Hardest problems, research", "tier": "top"},
            {"id": "gpt-sol-latest", "family": "sol", "desc": "Everyday coding, reviews", "tier": "top"},
            {"id": "gpt-terra-latest", "family": "terra", "desc": "Balanced, lighter work", "tier": "mid"},
            {"id": "gpt-luna-latest", "family": "luna", "desc": "Quick simple tasks", "tier": "fast"},
        ],
    },
}

DEFAULT = {"provider": "anthropic", "model": "claude-opus-latest", "effort": None}
AGENT_OF = {"anthropic": "claude", "openai": "codex"}


def _agents():
    import sys
    home = str(Path(__file__).resolve().parents[2])
    if home not in sys.path:
        sys.path.insert(0, home)
    from hmem import agents
    return agents


def _mp():
    from . import model_providers
    return model_providers


WORKER_NAME = {"claude": "Claude Code", "codex": "Codex"}
TIER_DESC = {"top": "Most capable", "mid": "Balanced", "fast": "Quickest"}


def worker_of(provider: str) -> str | None:
    """The CLI that runs this provider's models: claude or codex."""
    if provider in AGENT_OF:
        return AGENT_OF[provider]
    p = _mp().get(provider)
    return p.get("worker", "claude") if p else None


def is_endpoint(provider: str | None) -> bool:
    """A linked model provider (not the Claude / ChatGPT subscription logins)."""
    return bool(provider) and provider not in CATALOG


def endpoints_on() -> list[str]:
    """Linked model providers whose CLI is installed."""
    import shutil
    try:
        ids = _mp().linked_ids()
    except Exception:
        return []
    return [pid for pid in ids if shutil.which(worker_of(pid) or "")]


def providers_on() -> list[str]:
    """Subscriptions the user enabled (config/agents.yaml), then linked model providers."""
    on = _agents().enabled()
    return [p for p in CATALOG if AGENT_OF[p] in on] + endpoints_on()


# The model new chats start on: the last one picked in the composer, or the one set in Settings →
# Preferences (POST /executor {default: true}). Absent / no longer runnable = the built-in default below.
def _new_chat_file() -> Path:
    return Path(os.environ.get("TABBIE_NEW_CHAT_FILE") or STATE_DIR / "new-chat-choice.json")


def saved_default() -> dict | None:
    try:
        raw = json.loads(_new_chat_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    p, m, e = raw.get("provider"), raw.get("model"), raw.get("effort") or None
    if not (isinstance(p, str) and isinstance(m, str)):
        return None
    m = _stored_model(raw)
    if not valid(p, m, e) or p not in providers_on():
        return None
    return {"provider": p, "model": m, "effort": e}


def _stored_model(raw: dict) -> str:
    """A saved pick's model. Picks saved before versions could be pinned (no "v") always ran their family's
    newest, so they become that family's "latest" alias; newer ones keep exactly what was picked."""
    m = model_latest.canonical(str(raw.get("model") or "")) or ""
    if raw.get("v") != STORE_VERSION and model_latest.parse(m):
        fam = model_latest.family_of(m)
        if fam and fam[0] in CATALOG and any(r["family"] == fam[1] for r in CATALOG[fam[0]]["models"]):
            return model_latest.alias_for(*fam)
    return m


STORE_VERSION = 2  # 2: a concrete model id is a pinned version (before: it followed its family's newest)


def set_default(provider: str, model: str, effort: str | None = None) -> dict:
    effort = (effort or "").strip().lower() or None
    model = model_latest.canonical(model) or model
    if not valid(provider, model, effort) or provider not in providers_on():
        raise ValueError("unknown provider/model/effort")
    write_json(_new_chat_file(), {"provider": provider, "model": model, "effort": effort, "v": STORE_VERSION})
    return new_chat_choice()


HUB_PROVIDER = {"openai-codex": "openai", "anthropic": "anthropic"}


def hub_login() -> str | None:
    """The subscription picked in setup ("Finish setting up Tabbie": hub_setup.use writes Hermes'
    model.provider), as an executor provider: openai / anthropic, or None if unset or unreadable."""
    try:
        from .common import _load_yaml, hermes_home
        cfg = _load_yaml(hermes_home() / "config.yaml").get("model") or {}
    except Exception:
        return None
    return HUB_PROVIDER.get(str(cfg.get("provider") or ""))


def default_choice() -> dict:
    """Saved pick, else the subscription chosen in setup, else the first enabled one. Without the setup
    step a user who picked ChatGPT got Claude (first in CATALOG) on their first prompt (TB-HO-8)."""
    saved = saved_default()
    if saved:
        return saved
    on = providers_on()
    hub = hub_login()
    p = hub if hub in on else (on[0] if on else DEFAULT["provider"])
    if p == DEFAULT["provider"]:
        return dict(DEFAULT)
    ms = _models(p)
    return {"provider": p, "model": ms[0]["id"] if ms else DEFAULT["model"], "effort": None}


def _models(provider: str) -> list[dict]:
    if provider in CATALOG:
        return _subscription_models(provider)
    mp = _mp()
    label = mp.BILLING_LABEL.get((mp.get(provider) or {}).get("billing"), "")
    return [{**m, "desc": m.get("desc") or " · ".join(x for x in (TIER_DESC.get(m.get("tier"), ""), label) if x)}
            for m in mp.models(provider)]


def _subscription_models(provider: str) -> list[dict]:
    """"Opus latest" style rows (each resolves to its family's newest, from the CLI), then each known version,
    newest first, pinned ("Opus 5.5")."""
    model_latest.refresh_soon()
    vers = model_latest.versions(provider)
    latest, pinned = [], []
    for row in CATALOG[provider]["models"]:
        fam = row["family"]
        target = model_latest.resolve(row["id"])
        latest.append({**row, "name": model_latest.display_name(row["id"]), "resolves": target,
                       "desc": row["desc"], "latest": True})
        for mid in vers.get(fam) or [target]:
            pinned.append({"id": mid, "name": model_latest.display_name(mid), "family": fam, "tier": row["tier"],
                           "desc": "This version only" + (" (newest)" if mid == target else ""), "pinned": True})
    return latest + pinned


def run_model(model: str | None) -> str | None:
    """The concrete model a run uses: a "latest" alias resolved, anything else unchanged."""
    return model_latest.resolve(model_latest.canonical(model))


def run_name(provider: str, model: str | None) -> str:
    """"Opus 5.5" for the route line, also when the pick is "Opus latest"."""
    rid = run_model(model)
    if rid and model_latest.parse(rid):
        return model_latest.display_name(rid)
    return (model_info(provider, model or "") or {}).get("name") or str(model or "")


def model_offered(m: dict, available: list[str] | None) -> bool:
    """A picker row this Codex login can run (a latest row by the model it resolves to)."""
    return not available or (m.get("resolves") or m["id"]) in available


def provider_name(provider: str) -> str:
    if provider in CATALOG:
        return CATALOG[provider]["name"]
    return (_mp().get(provider) or {}).get("name") or provider


def model_info(provider: str, model: str) -> dict | None:
    model = model_latest.canonical(model) or model
    for m in _models(provider) if (provider in CATALOG or _mp().get(provider)) else []:
        if m["id"] == model:
            return m
    if is_endpoint(provider) and _mp().get(provider):
        m = _mp().model_info(provider, model)  # typed by the user, not in the fetched list
        return {**m, "desc": TIER_DESC.get(m.get("tier"), "")} if m else None
    return None


def valid(provider: str, model: str, effort: str | None) -> bool:
    return model_info(provider, model) is not None and (effort is None or effort in EFFORTS)


def takes_effort(provider: str) -> bool:
    """Claude / OpenAI models take an effort level; other providers' endpoints may reject it."""
    return not is_endpoint(provider) or bool((_mp().get(provider) or {}).get("official"))


def label(provider: str, name: str) -> str:
    """"DeepSeek V4 Pro", "Kimi K2" ...: the provider name only when the model name lacks it."""
    pn = provider_name(provider)
    return name if name.lower().startswith(pn.lower().split()[0]) else f"{pn} {name}"


def _worker_label(provider: str) -> str:
    w = WORKER_NAME.get(worker_of(provider) or "", "")
    return w if not is_endpoint(provider) else f"{w} → {provider_name(provider)}"


def get_choice(session_id: str) -> dict:
    """The conversation's choice, or the default. Always a complete, valid dict."""
    raw = session_state(session_id).get(KEY) or {}
    p, m, e = raw.get("provider"), raw.get("model"), raw.get("effort") or None
    if isinstance(m, str):
        m = _stored_model(raw)  # a chat picked before pinning existed follows its family's newest
    ok = isinstance(p, str) and isinstance(m, str) and valid(p, m, e)
    on = providers_on()
    if ok and p not in on and len(on) > 0 and not is_endpoint(p):
        p, m = (peer := peer_model(p, m))["provider"], peer["model"]  # agent switched off: its equivalent
    elif not ok or p not in on:
        d = default_choice()
        p, m, e = d["provider"], d["model"], d["effort"]
    info = model_info(p, m) or {"name": m, "desc": ""}
    # name: what runs ("Opus 5.5", for route lines and notes); pick_name: the row picked ("Opus latest")
    return {"provider": p, "model": m, "effort": e, "name": run_name(p, m), "pick_name": info["name"],
            "desc": info.get("desc", ""), "runs": run_model(m),
            "worker": _worker_label(p), "agent": worker_of(p), "endpoint": is_endpoint(p), "default": not raw}


def new_chat_choice() -> dict:
    """What a chat that does not exist yet will run: the default, in get_choice's shape."""
    d = default_choice()
    info = model_info(d["provider"], d["model"]) or {"name": d["model"], "desc": ""}
    return {**d, "name": run_name(d["provider"], d["model"]), "pick_name": info["name"], "desc": info.get("desc", ""),
            "worker": _worker_label(d["provider"]), "runs": run_model(d["model"]),
            "agent": worker_of(d["provider"]), "endpoint": is_endpoint(d["provider"]), "default": True,
            "default_saved": saved_default() is not None}


def set_choice(session_id: str, provider: str, model: str, effort: str | None = None) -> dict:
    effort = (effort or "").strip().lower() or None
    model = model_latest.canonical(model) or model
    if not valid(provider, model, effort) or provider not in providers_on():
        raise ValueError("unknown provider/model/effort")
    st = session_state(session_id)
    st[KEY] = {"provider": provider, "model": model, "effort": effort, "v": STORE_VERSION}
    save_session_state(session_id, st)
    from . import model_value
    try:  # the composer's last pick is what the next new chat starts on (Settings → Preferences shows it). Not
        # Fable / Astra: picking one in a chat is for that chat; only Settings makes it the default for new ones.
        if not model_value.is_frontier(run_model(model)):
            write_json(_new_chat_file(), st[KEY])
    except OSError:
        pass
    return get_choice(session_id)


def public_catalog(available_openai: list[str] | None = None) -> dict:
    """Catalog for the picker: only what this user can run. OpenAI models are trimmed to what this
    Codex login exposes; linked providers carry their billing label (Plan / Pay per use / On this computer)."""
    out = {}
    for pid in providers_on():
        models = _models(pid)
        if pid == "openai" and available_openai:
            models = [m for m in models if model_offered(m, available_openai)]
        entry = {"name": provider_name(pid), "worker": _worker_label(pid), "agent": worker_of(pid), "models": models}
        entry["effort"] = takes_effort(pid)
        if is_endpoint(pid):
            p = _mp().get(pid) or {}
            entry.update(endpoint=True, billing=p.get("billing"), billing_label=_mp().BILLING_LABEL.get(p.get("billing"), ""))
        out[pid] = entry
    return {"providers": out, "efforts": list(EFFORTS), "default": default_choice(),
            "agents": _agents().enabled()}


# Auto effort (the picker's "Auto"): Tabbie picks per request instead of leaving it to each CLI's default
# (Claude Code would inherit the user's own effortLevel, often high, on every run). Medium for nearly
# everything; low for short questions and one-step chores; high only when the user asks for it.
_HIGH_RX = re.compile(r"\b(ultrathink|think (really |very )?(hard|deeply|carefully)|deep(ly)? (think|reason)|"
                      r"(max|maximum|high|highest) effort|reason (it )?(through )?carefully|as thoroughly as (you|possible)|"
                      r"exhaustive(ly)?)\b", re.I)
_LOW_RX = re.compile(r"^(what|which|where|who|when|why|how (many|much|long)|is|are|does|do|did|can|could|show|list|"
                     r"open|run|start|stop|restart|rename|bump|commit|push|pull|undo|revert|fix (the |a |this )?typo)\b",
                     re.I)


def auto_effort(text: str | None) -> str:
    t = " ".join(str(text or "").split())
    if _HIGH_RX.search(t):
        return "high"
    if len(t.split()) <= 15 and _LOW_RX.search(t):
        return "low"
    return "medium"


def claude_args(model: str | None, effort: str | None) -> list[str]:
    model = run_model(model)
    out = ["--model", model] if model else []
    return out + (["--effort", effort] if effort else [])


def codex_effort_args(effort: str | None) -> list[str]:
    return ["-c", f'model_reasoning_effort="{effort}"'] if effort else []


# Same-tier model on the other provider, for hand-offs and limit switches. Override per model in
# router.yaml: dynamic_agents.models: {claude-opus-latest: gpt-astra-latest, claude-opus-5-5: gpt-6.2-sol, ...}.
PEER = {
    "claude-opus-latest": "gpt-sol-latest", "claude-fable-latest": "gpt-astra-latest",
    "claude-sonnet-latest": "gpt-terra-latest", "claude-haiku-latest": "gpt-luna-latest",
    "gpt-sol-latest": "claude-opus-latest", "gpt-astra-latest": "claude-fable-latest",
    "gpt-terra-latest": "claude-sonnet-latest", "gpt-luna-latest": "claude-haiku-latest",
}


# by family, so the pairing survives new versions on either side
PEER_FAMILY = {"opus": "sol", "fable": "astra", "sonnet": "terra", "haiku": "luna"}
PEER_FAMILY.update({v: k for k, v in list(PEER_FAMILY.items())})


def _peer_by_family(model: str | None) -> str | None:
    """The other side's "latest" row for the paired family (a hand-off follows the newest model there)."""
    p = model_latest.family_of(model)
    if not p or p[1] not in PEER_FAMILY:
        return None
    other = "openai" if p[0] == "anthropic" else "anthropic"
    fam = PEER_FAMILY[p[1]]
    for m in _models(other):
        if m.get("family") == fam:
            return m["id"]
    return None


def tier_of(provider: str, model: str | None) -> str:
    m = model_info(provider, model or "") if model else None
    return (m or {}).get("tier") or "top"


def peer_model(provider: str, model: str | None, overrides: dict | None = None,
               available_openai: list[str] | None = None, exclude: list[str] | tuple = ()) -> dict:
    """{provider, model, name} of a same-tier model elsewhere, for hand-offs and limit switches.
    Claude <-> Codex first (the PEER map, router.yaml overrides); when that side is off or excluded, a
    linked model provider at the same tier. An OpenAI peer the Codex login does not expose falls back
    to the first catalog model it does."""
    on = providers_on()
    other = "openai" if provider == "anthropic" else "anthropic"
    if provider not in CATALOG or other not in on or other in exclude:
        tier = tier_of(provider, model)
        for pid in [*[p for p in CATALOG if p in on], *endpoints_on()]:
            if pid == provider or pid in exclude or pid not in on:
                continue
            ms = _models(pid)
            if pid == "openai" and available_openai:
                ms = [m for m in ms if model_offered(m, available_openai)] or ms
            if ms:
                ms = [m for m in ms if m.get("family") not in ("fable", "astra")] or ms  # never an unasked frontier
                pick = next((m for m in ms if m.get("tier") == tier), ms[0])
                return {"provider": pid, "model": pick["id"], "name": run_name(pid, pick["id"]) if pid in CATALOG
                        else pick.get("name") or pick["id"]}
        if provider not in CATALOG:  # nothing else is on: the subscriptions' defaults
            other = "anthropic"
    model = model_latest.canonical(model) or model
    from . import model_value
    pinned = (overrides or {}).get(model or "")  # router.yaml dynamic_agents.models: the user's own pairing
    want = pinned or model_value.tame(PEER.get(model or "") or _peer_by_family(model))
    want = model_latest.canonical(want) or want
    rows = _models(other)
    ids = [m["id"] for m in rows]
    if other == "openai" and available_openai:
        ids = [m["id"] for m in rows if model_offered(m, available_openai)] or ids
    if want not in ids:  # e.g. this login lacks the newest Sol: the newest Sol it has, else the first it can run
        fam = model_latest.family_of(want)
        plain = [i for i in ids if not model_value.is_frontier(i)] or ids  # never fall onto an unasked frontier
        want = next((i for i in ids if fam and model_latest.family_of(i) == fam), plain[0])
    return {"provider": other, "model": want, "name": run_name(other, want)}
