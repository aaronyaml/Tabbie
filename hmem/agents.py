"""Which coding agents Tabbie uses on this computer: Claude Code, Codex, or both.

One small file, config/agents.yaml (per machine, git-ignored), written by `bin/setup` and by the
WebUI's model picker (Settings). Everything that would start a `claude` or `codex` process asks here
first, so a Codex-only or Claude-only install never tries the other CLI. Stdlib only.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

AGENTS = ("claude", "codex")
LABEL = {"claude": "Claude Code", "codex": "Codex"}


def path() -> Path:
    home = Path(os.environ.get("COMMAND_CENTRE_HOME", Path.home() / "hermes")).expanduser()
    return home / "config" / "agents.yaml"


def enabled() -> list[str]:
    """Enabled agents in a fixed order. No file (older installs) = both."""
    try:
        text = path().read_text(encoding="utf-8")
    except OSError:
        return list(AGENTS)
    m = re.search(r"^enabled:\s*\[([^\]]*)\]", text, re.M)
    got = [a for a in AGENTS if m and a in {x.strip().strip("'\"").lower() for x in m.group(1).split(",")}]
    return got or list(AGENTS)  # an empty or broken file never leaves Tabbie with no worker


def has(agent: str) -> bool:
    return agent in enabled()


def _flag(key: str, default: bool = True) -> bool:
    """A switch in agents.yaml: absent = `default`; an explicit true/false wins."""
    try:
        text = path().read_text(encoding="utf-8")
    except OSError:
        return default
    m = re.search(rf"^{key}:\s*(\S+)", text, re.M)
    if not m:
        return default
    v = m.group(1).strip().strip("'\"").lower()
    return False if v in ("false", "no", "off", "0") else True if v in ("true", "yes", "on", "1") else default


def dynamic_enabled() -> bool:
    """Dynamic agents (Claude Code and Codex may hand parts of a job to each other). Default ON."""
    return _flag("dynamic")


def takeover_enabled() -> bool:
    """Takeover: a job that hits Claude's or Codex's usage limit carries on in the other one (same task,
    no question). Default OFF: it spends the other subscription's quota, so the user opts in
    (model picker → Agents → Takeover). An install whose agents.yaml says `takeover: true` keeps it."""
    return _flag("takeover", default=False)


def step_commits_enabled() -> bool:
    """Small commits: in a git project a worker commits each working step on its own and keeps the change
    to the files the task needs. Default ON; a request that says otherwise wins for that request."""
    return _flag("step_commits")


def uat_enabled() -> bool:
    """Test before done: a worker writes and runs acceptance tests for any code change before it reports.
    Default ON; a request that says otherwise wins for that request."""
    return _flag("uat")


def writing_model_enabled() -> bool:
    """Cheaper model for writing: documents, notes and write-ups run on Sonnet / GPT Terra (short notes on
    Haiku / GPT Luna) instead of the chat's top model. Default ON; a model picked for the chat, or a request
    that names a model, wins."""
    return _flag("writing_model")


def dynamic_possible(linked: dict | None = None) -> bool:
    """Hand-offs can be used here: both agents are enabled and (when given) both are signed in. The switch
    is offered whenever this is true, whether it's on or off."""
    on = enabled()
    return "claude" in on and "codex" in on and (linked is None or all(linked.get(a) for a in AGENTS))


def dynamic_allowed(linked: dict | None = None) -> bool:
    """The setting is on, both agents are enabled, and (when given) both are signed in."""
    return dynamic_enabled() and dynamic_possible(linked)


def save(agents: list[str] | None = None, dynamic: bool | None = None, takeover: bool | None = None,
         step_commits: bool | None = None, uat: bool | None = None,
         writing_model: bool | None = None) -> list[str]:
    """Write config/agents.yaml. None for any argument keeps its current setting."""
    if agents is None:
        picked = enabled()
    else:
        picked = [a for a in AGENTS if a in {str(x).strip().lower() for x in agents or []}]
    if not picked:
        raise ValueError("pick at least one agent: claude, codex or both")
    dyn = dynamic_enabled() if dynamic is None else bool(dynamic)
    take = takeover_enabled() if takeover is None else bool(takeover)
    steps = step_commits_enabled() if step_commits is None else bool(step_commits)
    test = uat_enabled() if uat is None else bool(uat)
    write = writing_model_enabled() if writing_model is None else bool(writing_model)
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text("# Which coding agents Tabbie uses on this computer: claude, codex, or both.\n"
                   "# Change it in the WebUI (model picker → Agents) or with bin/setup. No restart needed.\n"
                   f"enabled: [{', '.join(picked)}]\n"
                   "# Hand-offs: with both agents signed in, Claude Code and Codex may pass part of a job to each other.\n"
                   f"dynamic: {'true' if dyn else 'false'}\n"
                   "# Takeover: a job that hits one agent's usage limit carries on in the other (same task).\n"
                   f"takeover: {'true' if take else 'false'}\n"
                   "# Small commits: in a git project each working step is its own commit, touching only what the task needs.\n"
                   f"step_commits: {'true' if steps else 'false'}\n"
                   "# Test before done: acceptance tests are written and run for every code change before the reply.\n"
                   f"uat: {'true' if test else 'false'}\n"
                   "# Cheaper model for writing: documents and notes run on Sonnet / GPT Terra (short notes on Haiku / Luna).\n"
                   f"writing_model: {'true' if write else 'false'}\n", encoding="utf-8")
    os.replace(tmp, p)
    return picked
