"""Best value: the cheapest model that is still capable enough for the job, among the models this user can run.

Used for planning (planner.model: auto) and execution (routing profile best-value). Nothing here is tied to a
provider: Claude and GPT models compete on the same two numbers.

  capability  a rank per family: frontier (Fable, GPT Astra) > top (Opus, Sol) > mid (Sonnet, Terra) > fast
              (Haiku, Luna), the same tiers the model picker shows, with the deepest-reasoning families above top.
  price       API list price (usage_insights.RATES, the one price table), blended over a typical agent run.

Each job needs a minimum rank (NEED). The pick is the cheapest model at or above it; a tie goes to the more
capable model, then to the order the candidates came in. Only the user's own subscriptions take part (linked
pay-per-use providers never do), only providers that are switched on and signed in, and for GPT only the models
this Codex login exposes.

Guardrails against burning usage on the frontier models (Fable, GPT Astra; router.yaml `model_guard`):
  - automatic picks never choose them: best value, the planner, limit switches, busy fallbacks, takeovers and
    hand-offs stay on Opus / Sol (a frontier pick steps down to its family's top-tier model, STEP_DOWN)
  - they run only when the user asks: "@fable" / "@gpt-astra" on a message, a chat pinned to one, or a rule
  - a Claude worker on Fable runs its own subagents on Opus
  - a chat pinned to a frontier model gets at most frontier_max_runs of them in frontier_window_hours across
    all chats; after that the chat's work steps down to Opus / Sol until the window frees up ("@fable" on a
    message still runs it)
"""

from __future__ import annotations

import time

RANK = {"fast": 1, "mid": 2, "top": 3, "frontier": 4}
FRONTIER = RANK["frontier"]
STEP_DOWN = {"fable": "claude-opus-latest", "astra": "gpt-sol-latest"}
GUARD_DEFAULTS = {"auto_frontier": False, "frontier_max_runs": 6, "frontier_window_hours": 5,
                  "frontier_subagents": False}
FAMILY_RANK = {"fable": 4, "astra": 4, "opus": 3, "sol": 3, "sonnet": 2, "terra": 2, "haiku": 1, "luna": 1}

# Share of a typical agent run's tokens by kind (uncached input, output, cache read): agent runs re-read their
# context every step, so cache reads dominate. Only the ratio between models matters, not the absolute number.
MIX = (0.10, 0.05, 0.85)

# Minimum capability per job. Planning and real work stay on top-tier models ("cheap but high level");
# only writing-only notes and documents may go lower, and only when "Cheaper model for writing" is on.
NEED = {"plan": "top", "note": "fast", "doc": "mid", "routine": "top", "chat": "top", "frontend": "top",
        "coding": "top", "hard": "top", "long": "top", "ambiguous": "top"}

SUBSCRIPTIONS = ("anthropic", "openai")


def rank_of(model_id: str | None, tier: str | None = None) -> int:
    from .routing_policy import family_of
    fam = family_of(model_id)
    return FAMILY_RANK.get(fam or "", RANK.get(tier or "", 0))


def blended_price(model_id: str) -> tuple[float | None, bool]:
    """(US$ per million tokens over MIX, is_estimate); (None, False) for a model with no list price."""
    from .usage_insights import price_for
    row, est = price_for(model_id)
    if row is None:
        return None, False
    return round(MIX[0] * row[0] + MIX[1] * row[1] + MIX[2] * row[2], 4), est


def candidates(enabled: list[str], catalog: dict, usable: dict[str, list[str]] | None = None) -> list[dict]:
    """Every model the user can run on their subscriptions, by family ("latest" rows: the newest of each).
    {provider, model (what to pick), runs (concrete id), rank, price, estimate}."""
    out: list[dict] = []
    for prov in SUBSCRIPTIONS:
        if prov not in enabled:
            continue
        allowed = (usable or {}).get(prov) or []
        rows = (catalog.get(prov) or {}).get("models", [])
        latest = [m for m in rows if m.get("latest") or str(m["id"]).endswith("-latest")] or rows
        seen = set()
        for m in latest:
            runs = m.get("resolves") or m["id"]
            if runs in seen or (allowed and runs not in allowed):
                continue
            seen.add(runs)
            price, est = blended_price(runs)
            out.append({"provider": prov, "model": m["id"], "runs": runs, "rank": rank_of(runs, m.get("tier")),
                        "price": price, "estimate": est})
    return out


def best(cands: list[dict], need: str = "top", providers: tuple[str, ...] | list[str] | None = None,
         allow_frontier: bool = False) -> dict | None:
    """The cheapest candidate at or above `need`; a tie goes to the higher rank. Unpriced models only when no
    priced one qualifies (then the least capable that qualifies). When nothing reaches `need`, the most capable
    one there is. Frontier models never take part unless allow_frontier (callers pass model_guard.auto_frontier)."""
    pool = [c for c in cands if (not providers or c["provider"] in providers)
            and (allow_frontier or c["rank"] < FRONTIER)]
    if not pool:
        return None
    ok = [c for c in pool if c["rank"] >= RANK[need]]
    if not ok:
        return max(pool, key=lambda c: c["rank"])
    order = {id(c): i for i, c in enumerate(ok)}
    priced = [c for c in ok if c["price"] is not None]
    if priced:
        return min(priced, key=lambda c: (c["price"], -c["rank"], order[id(c)]))
    return min(ok, key=lambda c: (c["rank"], order[id(c)]))


def need_for(task_class: str, writing_on: bool = True) -> str:
    n = NEED.get(task_class, "top")
    return n if writing_on or task_class not in ("note", "doc") else "top"


# ---- frontier guardrails ---------------------------------------------------------------------------------------

def guard(cfg: dict | None = None) -> dict:
    """router.yaml model_guard over GUARD_DEFAULTS."""
    if cfg is None:
        try:
            from .common import load_config
            cfg = load_config()
        except Exception:
            cfg = {}
    got = (cfg or {}).get("model_guard") or {}
    return {**GUARD_DEFAULTS, **(got if isinstance(got, dict) else {})}


def is_frontier(model_id: str | None) -> bool:
    return bool(model_id) and rank_of(model_id) >= FRONTIER


def family_name(model_id: str | None) -> str:
    """The "@..." word that runs this family for one message: fable, gpt-astra, opus..."""
    from .routing_policy import family_of
    fam = family_of(model_id) or ""
    return "gpt-astra" if fam == "astra" else fam


def step_down(model_id: str | None) -> str | None:
    """Fable -> claude-opus-latest, Astra -> gpt-sol-latest; None for anything that is not frontier."""
    from .routing_policy import family_of
    return STEP_DOWN.get(family_of(model_id) or "") if is_frontier(model_id) else None


def tame(model_id: str | None, cfg: dict | None = None) -> str | None:
    """The model an automatic choice (fallback, switch, hand-off) may use: frontier steps down unless
    model_guard.auto_frontier is on."""
    if not model_id or guard(cfg).get("auto_frontier"):
        return model_id
    return step_down(model_id) or model_id


def _runs_file():
    from .common import STATE_DIR
    return STATE_DIR / "frontier_runs.json"


def frontier_recent(now: float | None = None, cfg: dict | None = None) -> list[float]:
    from .common import read_json
    now = time.time() if now is None else now
    hours = float(guard(cfg).get("frontier_window_hours") or 5)
    got = read_json(_runs_file(), {}) or {}
    return [t for t in (got.get("runs") or []) if isinstance(t, (int, float)) and now - t < hours * 3600]


def frontier_capped(now: float | None = None, cfg: dict | None = None) -> tuple[bool, int, int]:
    """(capped, runs in the window, cap). cap 0 or less = no cap."""
    cap = int(guard(cfg).get("frontier_max_runs") or 0)
    n = len(frontier_recent(now, cfg))
    return (cap > 0 and n >= cap), n, cap


def frontier_record(model_id: str | None, now: float | None = None, cfg: dict | None = None) -> None:
    """Count one frontier run (any source) toward the rolling window."""
    if not is_frontier(model_id):
        return
    from .common import write_json
    now = time.time() if now is None else now
    runs = frontier_recent(now, cfg) + [now]
    f = _runs_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    write_json(f, {"runs": runs[-200:]})
