"""The newest model in each family, so Tabbie never offers or runs an outdated one.

Claude Code resolves family aliases (opus, fable, sonnet, haiku) to the newest model on the user's plan;
one tiny `claude -p --model <alias>` run reports which concrete model that is. Codex keeps the server's
model list in ~/.codex/models_cache.json (gpt-<version>-<family>). Both are read at most every 12 hours,
in the background, and cached in state/model-latest.json. Nothing here uses an API key.

    families()          {"anthropic": {"fable": {"id", "name"}, ...}, "openai": {...}}
    upgrade(model_id)   an older id in a known family -> that family's newest id (unknown ids unchanged)
    refresh_soon()      start a background refresh if the cache is stale (cheap to call often)

"Latest" aliases (claude-opus-latest, gpt-sol-latest; short forms opus-latest / sol-latest also accepted) follow
their family's newest model; a concrete id (claude-opus-5-5, gpt-6.2-sol) stays on that exact version.

    canonical(id)       "sol-latest" / "sol latest" -> "gpt-sol-latest"; anything else unchanged
    resolve(id)         an alias -> the concrete newest id; a concrete id unchanged
    versions(provider)  {family: [concrete ids, newest first]} the CLIs know (Codex's list; Claude Code's own)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .procutil import procutil

HOME = Path(__file__).resolve().parents[2]
CACHE = HOME / "state" / "model-latest.json"
LOCK = HOME / "state" / "locks" / "model-latest.lock"
CODEX_CACHE = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "models_cache.json"
MAX_AGE = 12 * 3600
ANTHROPIC_FAMILIES = ("opus", "fable", "sonnet", "haiku")
OPENAI_FAMILIES = ("astra", "sol", "terra", "luna")
# Used only until the CLIs have answered (fresh install, Codex never run): the newest each family had when
# this was written. Never newer than what the CLIs report, so they win as soon as they're known.
BUILTIN = {"anthropic": {"opus": "claude-opus-5-5", "fable": "claude-fable-5-2", "sonnet": "claude-sonnet-5-5",
                         "haiku": "claude-haiku-5-5"},
           "openai": {"astra": "gpt-6-astra", "sol": "gpt-6.1-sol", "terra": "gpt-6.1-terra", "luna": "gpt-6-luna"}}

_CLAUDE_RX = re.compile(r"^claude-([a-z]+)-(\d+)-(\d+)(?:-\d{8})?$")
_ALIAS_RX = re.compile(r"^(?:(claude|gpt)-)?([a-z]+)[- ]latest$")
_CLAUDE_BIN_RX = re.compile(rb"claude-(opus|fable|sonnet|haiku)-(\d{1,2})-(\d{1,2})(?![-\d])")
_GPT_RX = re.compile(r"^gpt-(\d+(?:\.\d+)?)-([a-z]+)$")
_SCRUB = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL",
          "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
          "ANTHROPIC_SMALL_FAST_MODEL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")

_mem: dict = {"data": None, "mtime": 0.0}
_busy = threading.Lock()


def parse(model_id: str) -> tuple[str, str, tuple[int, ...]] | None:
    """('anthropic'|'openai', family, version) for a model id in a known family shape."""
    m = _CLAUDE_RX.match(model_id or "")
    if m:
        return "anthropic", m.group(1), (int(m.group(2)), int(m.group(3)))
    m = _GPT_RX.match(model_id or "")
    if m:
        return "openai", m.group(2), tuple(int(x) for x in m.group(1).split("."))
    return None


def canonical(model_id: str | None) -> str | None:
    """A "latest" alias in its canonical form (claude-<family>-latest / gpt-<family>-latest)."""
    m = _ALIAS_RX.match(str(model_id or "").strip().lower())
    if not m:
        return model_id
    fam = m.group(2)
    if fam in ANTHROPIC_FAMILIES and m.group(1) in (None, "claude"):
        return f"claude-{fam}-latest"
    if fam in OPENAI_FAMILIES and m.group(1) in (None, "gpt"):
        return f"gpt-{fam}-latest"
    return model_id


def alias_for(provider: str, family: str) -> str:
    return f"{'claude' if provider == 'anthropic' else 'gpt'}-{family}-latest"


def alias(model_id: str | None) -> tuple[str, str] | None:
    """(provider, family) when model_id is a "latest" alias, else None."""
    c = canonical(model_id)
    if not c or not c.endswith("-latest"):
        return None
    pre, fam = c.split("-")[0], c.split("-")[1]
    if (pre, fam in ANTHROPIC_FAMILIES) == ("claude", True):
        return "anthropic", fam
    if (pre, fam in OPENAI_FAMILIES) == ("gpt", True):
        return "openai", fam
    return None


def family_of(model_id: str | None) -> tuple[str, str] | None:
    """(provider, family) of an alias or a concrete id in a known family shape."""
    a = alias(model_id)
    if a:
        return a
    p = parse(model_id or "")
    return (p[0], p[1]) if p else None


def resolve(model_id: str | None) -> str | None:
    """An alias -> its family's newest known concrete id (the built-in one until the CLIs have answered);
    concrete / unknown ids unchanged."""
    a = alias(model_id)
    if not a:
        return model_id
    prov, fam = a
    new = (families().get(prov) or {}).get(fam)
    if new:
        return new["id"]
    vs = versions(prov).get(fam) or []
    return vs[0] if vs else BUILTIN.get(prov, {}).get(fam, model_id)


def display_name(model_id: str) -> str:
    a = alias(model_id)
    if a:
        return f"{a[1].capitalize()} Latest" if a[0] == "anthropic" else f"GPT {a[1].capitalize()} Latest"
    p = parse(model_id)
    if not p:
        return model_id
    prov, fam, ver = p
    v = ".".join(str(x) for x in ver)
    return f"{fam.capitalize()} {v}" if prov == "anthropic" else f"GPT-{v} {fam.capitalize()}"


def _read_cache() -> dict:
    try:
        st = CACHE.stat()
    except OSError:
        return {}
    if _mem["data"] is not None and _mem["mtime"] == st.st_mtime:
        return _mem["data"]
    try:
        data = json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    _mem.update(data=data, mtime=st.st_mtime)
    return data


def _codex_latest() -> dict:
    """Newest listed Codex model per family, from Codex's own copy of the server's model list."""
    try:
        models = json.loads(CODEX_CACHE.read_text(encoding="utf-8")).get("models") or []
    except (OSError, ValueError, AttributeError):
        return {}
    best: dict[str, tuple] = {}
    for m in models:
        slug = m.get("slug") or ""
        p = parse(slug)
        if not p or p[0] != "openai" or m.get("visibility") == "hide":
            continue
        fam, ver = p[1], p[2]
        if fam not in best or ver > best[fam][0]:
            best[fam] = (ver, slug)
    return {fam: {"id": slug, "name": display_name(slug)} for fam, (_, slug) in best.items()}


def _codex_fetch() -> None:
    """Ask Codex to re-read the server's model list (`codex debug models` refreshes models_cache.json; no model
    run, no quota), so a newly released model shows up without waiting for the next Codex job."""
    codex = shutil.which("codex") or procutil.local_bin("codex")
    if not Path(codex).exists():
        return
    try:
        with tempfile.TemporaryDirectory() as cwd:
            subprocess.run([codex, "debug", "models"], capture_output=True, timeout=60, cwd=cwd, **procutil.NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        pass


def _codex_versions() -> dict:
    try:
        models = json.loads(CODEX_CACHE.read_text(encoding="utf-8")).get("models") or []
    except (OSError, ValueError, AttributeError):
        return {}
    out: dict[str, list] = {}
    for m in models:
        slug = m.get("slug") or ""
        p = parse(slug)
        if p and p[0] == "openai" and m.get("visibility") != "hide" and slug not in out.setdefault(p[1], []):
            out[p[1]].append(slug)
    return {f: sorted(ids, key=lambda i: parse(i)[2], reverse=True) for f, ids in out.items()}


def _claude_known(claude: str) -> list[str]:
    """Model ids Claude Code itself knows (its /model list ships inside the binary), read in chunks."""
    found: set[str] = set()
    try:
        with open(os.path.realpath(claude), "rb") as fh:
            tail = b""
            while chunk := fh.read(8 << 20):
                buf = tail + chunk
                for m in _CLAUDE_BIN_RX.finditer(buf):
                    found.add(m.group(0).decode())
                tail = buf[-64:]
    except OSError:
        return []
    return sorted(found)


def _claude_versions(data: dict) -> dict:
    """Current-generation Claude versions per family: the ones Claude Code knows in the newest model's major
    version, plus every newest model Tabbie has seen (so Opus 5.5 stays pickable after 5.6 ships)."""
    ids = set(data.get("claude_known") or []) | set(data.get("anthropic_seen") or [])
    latest = {f: parse(v["id"]) for f, v in (data.get("anthropic") or {}).items() if parse(v.get("id", ""))}
    out: dict[str, list] = {}
    for i in ids:
        p = parse(i)
        if not p or p[0] != "anthropic" or p[1] not in ANTHROPIC_FAMILIES:
            continue
        top = latest.get(p[1])
        if i in (data.get("anthropic_seen") or []) or (top and p[2][0] == top[2][0] and p[2] <= top[2]):
            out.setdefault(p[1], []).append(i)
    for f, p in latest.items():
        mid = data["anthropic"][f]["id"]
        if mid not in out.setdefault(f, []):
            out[f].append(mid)
    return {f: sorted(v, key=lambda i: parse(i)[2], reverse=True) for f, v in out.items()}


def versions(provider: str) -> dict:
    """{family: [concrete ids, newest first]} for pinning a version in the picker, rules and @ prefixes."""
    got = _codex_versions() if provider == "openai" else _claude_versions(_read_cache())
    for fam, mid in BUILTIN.get(provider, {}).items():
        got.setdefault(fam, [mid])
    return got


def _claude_resolve(alias: str) -> str | None:
    claude = procutil.local_bin("claude")
    env = {k: v for k, v in os.environ.items() if k not in _SCRUB}
    try:
        with tempfile.TemporaryDirectory() as cwd:
            out = subprocess.run(
                [claude, "-p", "--model", alias, "--output-format", "json", "--max-turns", "1", "--tools", "",
                 "--strict-mcp-config", "--no-session-persistence", "--setting-sources", ""],
                input="Reply with just OK", capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=120, cwd=cwd, env=env, **procutil.NO_WINDOW,
            ).stdout
        usage = (json.loads(out or "{}").get("modelUsage") or {})
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    hits = [k for k in usage if (parse(k) or ("", "", ()))[1] == alias]
    return max(hits, key=lambda k: parse(k)[2]) if hits else None


def _claude_latest(prev: dict) -> dict:
    out = dict(prev)
    threads, found = [], {}

    def run(alias):
        mid = _claude_resolve(alias)
        if mid:
            found[alias] = mid
    for a in ANTHROPIC_FAMILIES:
        t = threading.Thread(target=run, args=(a,), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join(150)
    for fam, mid in found.items():
        out[fam] = {"id": mid, "name": display_name(mid)}
    return out


def refresh(force: bool = False) -> dict:
    """Re-read both lists now (blocking). One process at a time; a lock older than 10 minutes is stale."""
    data = _read_cache()
    if not force and time.time() - data.get("checked_at", 0) < MAX_AGE:
        return data
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    try:
        if LOCK.exists() and time.time() - LOCK.stat().st_mtime > 600:
            LOCK.unlink()
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except OSError:
        return data
    try:
        _codex_fetch()
        has_claude = Path(procutil.local_bin("claude")).exists()
        anth = _claude_latest(data.get("anthropic") or {}) if has_claude else data.get("anthropic") or {}
        seen = sorted(set(data.get("anthropic_seen") or []) | {v["id"] for v in anth.values() if v.get("id")})
        new = {**data, "checked_at": time.time(), "anthropic": anth,
               "openai": _codex_latest() or data.get("openai") or {}, "anthropic_seen": seen}
        new.update(_known_update(new))
        _write(new)
        return new
    finally:
        try:
            LOCK.unlink()
        except OSError:
            pass


def _write(data: dict) -> None:
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(CACHE)
    _mem.update(data=None, mtime=0.0)


def _known_update(data: dict) -> dict:
    """{claude_bin, claude_known} when the installed Claude Code changed since the last scan (local, no quota)."""
    claude = procutil.local_bin("claude")
    if not Path(claude).exists():
        return {}
    real = os.path.realpath(claude)
    if data.get("claude_bin") == real:
        return {}
    known = _claude_known(claude)
    return {"claude_bin": real, "claude_known": known} if known else {}


def scan_soon() -> None:
    """Read Claude Code's own model list in the background when its version changed (no model run)."""
    if os.environ.get("HMEM_NO_LLM") == "1" or not _busy.acquire(blocking=False):
        return

    def go():
        try:
            data = _read_cache()
            upd = _known_update(data)
            if upd:
                _write({**_read_cache(), **upd})
        finally:
            _busy.release()
    threading.Thread(target=go, daemon=True, name="model-known").start()


def refresh_soon() -> None:
    if os.environ.get("HMEM_NO_LLM") == "1":  # tests / offline: never spawn a CLI
        return
    if time.time() - _read_cache().get("checked_at", 0) < MAX_AGE:
        if _read_cache().get("claude_bin") != os.path.realpath(procutil.local_bin("claude")):
            scan_soon()
        return
    if not _busy.acquire(blocking=False):
        return

    def go():
        try:
            refresh()
        finally:
            _busy.release()
    threading.Thread(target=go, daemon=True, name="model-latest").start()


def families() -> dict:
    d = _read_cache()
    oa = _codex_latest() or d.get("openai") or {}  # the Codex file is local and cheap: always current
    return {"anthropic": d.get("anthropic") or {}, "openai": oa}


def upgrade(model_id: str | None) -> str | None:
    """claude-fable-5-1 -> claude-fable-5-2 once 5.2 is known; never downgrades, unknown ids pass through."""
    p = parse(model_id or "")
    if not p:
        return model_id
    new = (families().get(p[0]) or {}).get(p[1])
    if not new:
        return model_id
    np = parse(new["id"])
    return new["id"] if np and np[2] > p[2] else model_id
