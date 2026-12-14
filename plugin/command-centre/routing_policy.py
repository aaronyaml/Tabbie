"""Routing policy (TB-HO-3): which provider, model and effort runs a request, and why.

Pure and deterministic (no model calls, no I/O beyond what the caller passes in), so the same decision is
shown on the route line, used for the run, and replayed by the benchmark (bench/tb_ho_3).

Order, first match wins:
  1. per-run override   a leading "@sonnet", "@sol:high", "@sol-6.2", "@model=<id>" on the message (this message only)
                        a family alone runs its newest model; "-<version>" pins that exact one
  2. chat pin           the model picked in the composer for this chat (never changed by a rule or profile)
  3. task-class rule    config/router.yaml rules: {frontend: {model: opus-latest}, routine: {model: gpt-6.2-sol}}
                        "<family>-latest" follows the newest model; a full id pins that version
  4. profile            best-value | balanced | claude-first | claude-only | openai-only
                        best-value: the cheapest model that is capable enough for the task, from any signed-in
                        subscription (model_value); balanced: the chat's default model
                        Frontier models (Fable, Astra) are never an automatic pick (model_value guardrails)
Then the lightest permitted mode: writing-only requests drop to the mid / fast model (never up), effort is low
for chores and questions, medium otherwise, high only when the user asks for it or a rule says so.

Entitlements: a rule or profile that names a provider which is not signed in / enabled, or a model the login does
not expose, is skipped and the reason says so. Nothing here ever changes the billing source: linked pay-per-use
providers are only used when the chat is pinned to one.

Limits: single-provider profiles (claude-only, openai-only) never hand a run to the other provider (limit
takeover, busy fallback, hand-offs): the run pauses and says when the limit resets. Other profiles follow the
user's Takeover setting.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .model_latest import canonical

PROFILES = ("best-value", "balanced", "claude-first", "claude-only", "openai-only")
CLASSES = ("chat", "note", "doc", "routine", "frontend", "coding", "hard", "long", "ambiguous")
EFFORTS = ("low", "medium", "high")
TIER_RANK = {"fast": 0, "mid": 1, "top": 2}
SINGLE = {"claude-only": "anthropic", "openai-only": "openai"}
PREFERRED = {"claude-first": "anthropic", **SINGLE}
NAME = {"anthropic": "Claude", "openai": "ChatGPT"}

# Per-run override: "@<family>[-<version>][:<effort>]" or "@model=<id>[:<effort>]" as the first word.
# "@astra" stays the planner override (router.py), so GPT Astra is "@gpt-astra" here.
FAMILY_ALIAS = {"opus": "opus", "fable": "fable", "sonnet": "sonnet", "haiku": "haiku",
                "sol": "sol", "terra": "terra", "luna": "luna", "gpt-astra": "astra"}
_OVERRIDE_RX = re.compile(r"^\s*@(?:(model)=([\w.\-]+)|(" + "|".join(map(re.escape, FAMILY_ALIAS)) + r")"
                          r"(?:-(\d+(?:\.\d+)?|latest))?)(?::(low|medium|high))?(?=\s|$)\s*", re.I)
_CLAUDE_ID = re.compile(r"^claude-([a-z]+)-(?:\d+-\d+(?:-\d{8})?|latest)$")
_GPT_ID = re.compile(r"^gpt-(?:\d+(?:\.\d+)?-([a-z]+)|([a-z]+)-latest)$")
ANTHROPIC_FAMILIES = ("opus", "fable", "sonnet", "haiku")
OPENAI_FAMILIES = ("astra", "sol", "terra", "luna")


@dataclass
class Route:
    provider: str
    model: str
    effort: str | None
    task_class: str
    source: str                       # override | pin | rule | profile | default
    reason: str                       # one short line, shown to the user
    cross_provider: bool = True       # may a limit / busy fallback or hand-off use the other provider?
    writing: str | None = None        # note | doc when the writing downshift applied
    skipped: list[str] = field(default_factory=list)  # rules / profile steps refused (entitlements)

    def as_dict(self) -> dict:
        return asdict(self)


def provider_of(model_id: str | None) -> str | None:
    m = str(model_id or "")
    if _CLAUDE_ID.match(m):
        return "anthropic"
    if _GPT_ID.match(m):
        return "openai"
    return None


def family_of(model_id: str | None) -> str | None:
    m = _CLAUDE_ID.match(str(model_id or "")) or _GPT_ID.match(str(model_id or ""))
    return next((g for g in m.groups() if g), None) if m else None


def version_id(family: str, version: str) -> str:
    """"sol", "6.2" -> gpt-6.2-sol; "opus", "5.5" -> claude-opus-5-5."""
    if family in ANTHROPIC_FAMILIES:
        major, _, minor = version.partition(".")
        return f"claude-{family}-{major}-{minor or 0}"
    return f"gpt-{version}-{family}"


def parse_override(text: str) -> tuple[dict | None, str]:
    """({"family"|"model", "effort"}, text without the token) or (None, text)."""
    m = _OVERRIDE_RX.match(text or "")
    if not m:
        return None, text
    ov = {"effort": (m.group(5) or "").lower() or None}
    if m.group(1):
        ov["model"] = canonical(m.group(2)) or m.group(2)
    else:
        fam, ver = FAMILY_ALIAS[m.group(3).lower()], (m.group(4) or "").lower()
        if ver and ver != "latest":
            ov["model"] = version_id(fam, ver)
        else:
            ov["family"] = fam
    return ov, text[m.end():]


# ---- task classes -----------------------------------------------------------------------------------------

_FRONTEND = re.compile(
    r"\b(ui|ux|css|scss|tailwind|layout|styl(e|es|ing)|component|button|navbar|modal|page|screen|landing|hero|"
    r"responsive|mobile view|dark mode|animation|font|colou?r|spacing|padding|margin|front-?end|react|svelte|vue)\b"
    r"|\.(tsx|jsx|css|scss|html|vue|svelte)\b", re.I)
_CODE = re.compile(
    r"\b(fix|bug|implement|refactor|function|endpoint|api|test(s)?|build|compile|typecheck|migration|schema|"
    r"database|query|script|class|module|package|deploy|error|exception|traceback|crash)\b"
    r"|[\w./-]+\.(py|ts|js|go|rs|swift|kt|rb|java|c|cpp|sh|sql)\b", re.I)
_HARD = re.compile(
    r"\b(race condition|deadlock|concurren(t|cy)|memory leak|architecture|re-?architect|migrat(e|ion)|"
    r"security (review|audit|hole)|performance (regression|issue)|intermittent|flaky|root cause|"
    r"distributed|from scratch|end[- ]to[- ]end|across (the )?(repo|codebase|services))\b", re.I)
_ASK_HIGH = re.compile(
    r"\b(ultrathink|think (really |very )?(hard|deeply|carefully)|deep(ly)? (think|reason)|"
    r"(max|maximum|high|highest) effort|reason (it )?(through )?carefully|as thoroughly as (you|possible)|"
    r"exhaustive(ly)?)\b", re.I)
_ROUTINE = re.compile(
    r"^(please\s+)?(rename|bump|commit|push|pull|undo|revert|(re-?)?run (the )?(tests?|lint|build|typecheck)|"
    r"restart|format|lint|fix (the |a |this )?typo|update the (version|changelog|date))\b", re.I)
_QUESTION = re.compile(
    r"^(what|why|how|who|when|where|which|is|are|do|does|did|can|could|would|should|will|explain|tell me|"
    r"hi|hey|hello|thanks|thank you)\b", re.I)
_VAGUE = re.compile(r"^(fix|improve|make|do|change|sort|clean)( it| this| that)?( up| better| work| out)?[.!]*$"
                    r"|^(make it|this is) (better|nicer|work|broken)[.!]*$|^(it'?s|still) (broken|not working)[.!]*$",
                    re.I)
LONG_CHARS = 20000


def task_class(text: str, *, writing: str | None = None) -> tuple[str, str]:
    """(class, why) for what the user typed. writing: router.writing_task's verdict (note | doc | None)."""
    t = " ".join(str(text or "").split())
    if len(t) >= LONG_CHARS:
        return "long", "long document"
    if not t or _VAGUE.match(t):
        return "ambiguous", "unclear ask"
    if writing in ("note", "doc"):
        return writing, "notes or a summary" if writing == "note" else "a document"
    if _HARD.search(t) or _ASK_HIGH.search(t):
        return "hard", "hard task"
    words = len(t.split())
    if words <= 15 and _ROUTINE.search(t):
        return "routine", "routine chore"
    if _FRONTEND.search(t):
        return "frontend", "front-end work"
    if _CODE.search(t):
        return "coding", "coding"
    if (_QUESTION.match(t) or t.endswith("?")) and words <= 40:
        return "chat", "a question"
    return "coding" if words > 40 else "chat", "general task" if words > 40 else "a quick ask"


def auto_effort(cls: str, text: str) -> str:
    """The lightest effort that meets the task: high only when asked, low for chores and short questions
    (executor_choice.auto_effort, unchanged), low for routine chores and short notes of any phrasing (the TB-HO-3
    routing replay found notes on medium), else medium."""
    from .executor_choice import auto_effort as by_words
    e = by_words(text)
    return "low" if e == "medium" and cls in ("routine", "note") else e


# ---- resolution -------------------------------------------------------------------------------------------

def _model_ok(model: str, enabled: list[str], usable: dict[str, list[str]] | None) -> tuple[bool, str]:
    prov = provider_of(model)
    if not prov:
        return False, f"{model} isn't a model Tabbie knows"
    if prov not in enabled:
        return False, f"{NAME[prov]} isn't signed in or is switched off"
    allowed = (usable or {}).get(prov)
    pinned = not model.endswith("-latest")
    if allowed and model not in allowed and (pinned or family_of(model) not in {family_of(a) for a in allowed}):
        return False, f"your {NAME[prov]} login doesn't offer {model}"
    return True, ""


def _pick_family(provider: str, family: str, catalog: dict) -> str | None:
    for m in (catalog.get(provider) or {}).get("models", []):
        if family_of(m["id"]) == family:
            return m["id"]
    return None


def _tier(provider: str, model: str, catalog: dict) -> str:
    for m in (catalog.get(provider) or {}).get("models", []):
        if m["id"] == model or family_of(m["id"]) == family_of(model):
            return m.get("tier") or "top"
    return "top"


def downshift(provider: str, model: str, want: str, catalog: dict, usable: list[str] | None = None) -> dict | None:
    """The provider's model at tier `want` when that is lighter than `model`'s tier, else None. Never up."""
    if TIER_RANK.get(_tier(provider, model, catalog), 2) <= TIER_RANK[want]:
        return None
    return next((m for m in (catalog.get(provider) or {}).get("models", [])
                 if m.get("tier") == want and (not usable or (m.get("resolves") or m["id"]) in usable)), None)


def peer(provider: str, model: str, catalog: dict, peers: dict) -> str | None:
    """Same-tier model on the other subscription (executor_choice.PEER by id, then by tier)."""
    other = "openai" if provider == "anthropic" else "anthropic"
    fam = family_of(model)
    want = peers.get(model) or (peers.get(canonical(f"{fam}-latest") or "") if fam else None)
    if want and provider_of(want) == other:
        return want
    tier = _tier(provider, model, catalog)
    ms = (catalog.get(other) or {}).get("models", [])
    # by tier: never land on a frontier model (Fable / Astra) the user did not pick
    plain = [m for m in ms if family_of(m["id"]) not in ("fable", "astra")] or ms
    pick = next((m for m in plain if m.get("tier") == tier), plain[0] if plain else None)
    return pick["id"] if pick else None


def resolve(text: str, choice: dict, *, policy: dict | None, enabled: list[str], catalog: dict,
            usable: dict[str, list[str]] | None = None, override: dict | None = None,
            writing: str | None = None, writing_on: bool = True, peers: dict | None = None,
            guard: dict | None = None) -> Route:
    """The route for one request.

    choice   executor_choice.get_choice(): {provider, model, effort, default}; default False = the chat is pinned
    policy   config/routing.yaml: {profile, rules: {class: {model, effort}}}
    enabled  subscriptions this user enabled and signed in to (anthropic / openai; linked endpoints by id)
    usable   models each login exposes ({"openai": codex_models()}); empty = unknown, not checked
    guard    router.yaml model_guard (model_value.guard()); None = the defaults (no automatic frontier picks)
    """
    policy = policy or {}
    profile = str(policy.get("profile") or "balanced").strip().lower()
    skipped: list[str] = []
    if profile not in PROFILES:
        skipped.append(f"unknown profile {profile!r}, using balanced")
        profile = "balanced"
    cross = profile not in SINGLE
    cls, why = task_class(text, writing=writing)
    effort_auto = auto_effort(cls, text)
    prov, model = choice["provider"], choice["model"]
    pinned = not choice.get("default", True)

    def done(p, m, e, source, reason, w=None):
        return Route(p, m, e, cls, source, reason, cross, w, skipped)

    # 1. per-run override
    if override:
        want = override.get("model") or None
        if not want and override.get("family"):
            fam = override["family"]
            want = _pick_family("anthropic" if fam in ANTHROPIC_FAMILIES else "openai", fam, catalog)
        ok, bad = _model_ok(want or "", enabled, usable) if want else (False, "unknown model")
        if ok and (not cross and provider_of(want) != SINGLE[profile]):
            ok, bad = False, f"the {profile} profile allows {NAME[SINGLE[profile]]} only"
        if ok:
            e = override.get("effort") or (choice.get("effort") if pinned and provider_of(want) == prov else None) \
                or effort_auto
            return done(provider_of(want), want, e, "override", "you picked this model for this message")
        skipped.append(f"override {override.get('model') or '@' + str(override.get('family'))} refused: {bad}")

    # 2. chat pin: always kept
    if pinned:
        return done(prov, model, choice.get("effort") or effort_auto, "pin", "your pick for this chat")

    # 3. task-class rule
    rule = (policy.get("rules") or {}).get(cls)
    if isinstance(rule, dict) and (rule.get("model") or rule.get("effort")):
        want = canonical(str(rule.get("model") or model)) or model
        e = str(rule.get("effort") or "").lower() or effort_auto
        ok, bad = _model_ok(want, enabled, usable)
        if ok and not cross and provider_of(want) != SINGLE[profile]:
            ok, bad = False, f"the {profile} profile allows {NAME[SINGLE[profile]]} only"
        if ok and e not in EFFORTS:
            ok, bad = False, f"effort {e!r} isn't low, medium or high"
        if ok:
            return done(provider_of(want), want, e, "rule", f"{why}: your rule for {cls} work")
        skipped.append(f"rule for {cls} skipped: {bad}")

    # 4. profile: the chat default, moved to the preferred provider's same-tier model when the profile says so
    source, reason = "default", why
    if profile == "best-value" and prov in ("anthropic", "openai"):
        from . import model_value
        g = {**model_value.GUARD_DEFAULTS, **(guard or {})}
        pick = model_value.best(model_value.candidates(enabled, catalog, usable), model_value.need_for(cls, writing_on),
                                allow_frontier=bool(g.get("auto_frontier")))
        if pick:
            note = cls if cls in ("note", "doc") and pick["rank"] < model_value.RANK["top"] else None
            return done(pick["provider"], pick["model"], effort_auto, "profile",
                        f"{why}: best value of your models", note)
        skipped.append("best-value found no model it can price, using your default")
    elif profile in PREFERRED and prov in ("anthropic", "openai") and prov != PREFERRED[profile]:
        target = PREFERRED[profile]
        alt = peer(prov, model, catalog, peers or {})
        ok, bad = _model_ok(alt or "", enabled, usable) if alt else (False, "no equivalent model")
        if ok:
            prov, model, source, reason = target, alt, "profile", f"{why} ({profile})"
        else:
            skipped.append(f"{profile} profile could not move to {NAME[target]}: {bad}")
    elif profile != "balanced":
        source, reason = "profile", f"{why} ({profile})"

    # lightest permitted mode: writing drops to the mid / fast model, never up
    if writing_on and cls in ("note", "doc") and prov in ("anthropic", "openai"):
        pick = downshift(prov, model, "fast" if cls == "note" else "mid", catalog, (usable or {}).get(prov))
        if pick:
            return done(prov, pick["id"], effort_auto, source, f"{reason}: a lighter model is enough", cls)
    if cls == "ambiguous":
        reason = "unclear ask: your default model, it may ask what you mean"
    return done(prov, model, effort_auto, source, reason)


def label(route: Route | dict, name: str) -> str:
    """"Claude Opus 5.5 (low)" for the route line."""
    r = route if isinstance(route, dict) else route.as_dict()
    who = f"{'Claude' if r['provider'] == 'anthropic' else 'Codex'} {name}"
    return f"{who} ({r['effort']})" if r.get("effort") else who
