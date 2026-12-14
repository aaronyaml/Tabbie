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
"""

from __future__ import annotations

RANK = {"fast": 1, "mid": 2, "top": 3, "frontier": 4}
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


def best(cands: list[dict], need: str = "top", providers: tuple[str, ...] | list[str] | None = None) -> dict | None:
    """The cheapest candidate at or above `need`; a tie goes to the higher rank. Unpriced models only when no
    priced one qualifies. When nothing reaches `need`, the most capable one there is."""
    pool = [c for c in cands if not providers or c["provider"] in providers]
    if not pool:
        return None
    ok = [c for c in pool if c["rank"] >= RANK[need]]
    if not ok:
        return max(pool, key=lambda c: c["rank"])
    order = {id(c): i for i, c in enumerate(ok)}
    priced = [c for c in ok if c["price"] is not None]
    if priced:
        return min(priced, key=lambda c: (c["price"], -c["rank"], order[id(c)]))
    return max(ok, key=lambda c: c["rank"])


def need_for(task_class: str, writing_on: bool = True) -> str:
    n = NEED.get(task_class, "top")
    return n if writing_on or task_class not in ("note", "doc") else "top"
