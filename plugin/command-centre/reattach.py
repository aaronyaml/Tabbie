"""Keep a chat hooked up to its running worker.

A worker (Claude Code / Codex) outlives the chat turn that started it: Hermes can drop the turn (its database
stayed locked, the hub model hit a limit or lost its connection) while the worker carries on. This module
notices a chat whose run is still going, or finished without its reply being shown, with no turn left to
show it, and starts a turn that attaches to that run. It runs inside the WebUI process, so it needs no open
browser; an open one picks the new turn up live. The turn's trigger message is a hidden row.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

TICK_S = 10
GRACE_S = 20                              # no turn for this long = it's gone, not just between two turns
BACKOFF_S = (60, 300, 900, 3600, 3600)    # wait after each try; a try that held this long starts the count again
HELD_S = 600
LOST_WINDOW_S = 24 * 3600
PICKED_UP = "_The connection to this run dropped for a moment. Tabbie picked it back up by itself, below._"

_MSG = re.compile(r"^\[command-centre\]-reattach (\d{8}-\d{6}-[0-9a-f]{6})\s*$", re.M)


def message(rid: str) -> str:
    return f"[command-centre]-reattach {rid}"


def parse(text: str) -> str | None:
    m = _MSG.search(text or "")
    return m.group(1) if m else None


class WebUI:
    """The WebUI this plugin is loaded in (its modules are already imported), if it is one."""

    @staticmethod
    def here() -> bool:
        return "api.routes" in sys.modules and "api.background_process" in sys.modules

    @staticmethod
    def active(sid: str) -> bool:
        return bool(sys.modules["api.background_process"]._session_has_active_turn(sid))

    @staticmethod
    def start(sid: str, rid: str) -> str:
        """started | busy (a turn is running, or it can't start right now) | gone (the chat was deleted)"""
        resp = sys.modules["api.routes"].start_session_turn(
            sid, message(rid), source="delegation_wakeup", on_admitted=soften_error) or {}
        if resp.get("stream_id"):
            return "started"
        return "gone" if int(resp.get("_status") or 0) == 404 else "busy"


def soften_error(session, _stream_id=None) -> None:
    """The dropped turn left "No response from provider" at the end of the chat: say what happened instead.
    Edited in place (never removed), so the WebUI's transcript counts stay right."""
    for m in reversed((getattr(session, "messages", None) or [])[-3:]):
        if isinstance(m, dict) and m.get("role") == "assistant" and m.get("_error"):
            m["content"] = PICKED_UP
            m.pop("provider_details", None)
            return


class Keeper:
    """Decides when a chat needs a new turn. runs() -> [(session id, request id)], oldest first."""

    def __init__(self, runs, ui=WebUI, log=lambda **k: None, now=time.time):
        self.runs, self.ui, self.log, self.now = runs, ui, log, now
        self.state: dict[str, dict] = {}
        self.gone: set[str] = set()

    def tick(self) -> None:
        now, seen, sessions = self.now(), set(), set()
        for sid, rid in self.runs():
            if not sid or rid in self.gone:
                continue
            seen.add(rid)
            if sid in sessions:  # one at a time per chat
                continue
            sessions.add(sid)
            st = self.state.setdefault(rid, {"idle": None, "tries": 0, "next": 0.0, "began": None})
            if self.ui.active(sid):
                st["idle"] = None
                if st["began"] and now - st["began"] > HELD_S:
                    st["tries"] = 0
                continue
            if st["idle"] is None:
                st["idle"] = now
            if now - st["idle"] < GRACE_S or now < st["next"] or st["tries"] >= len(BACKOFF_S):
                continue
            res = self.ui.start(sid, rid)
            if res == "started":
                st.update(next=now + BACKOFF_S[st["tries"]], tries=st["tries"] + 1, began=now, idle=None)
            elif res == "gone":
                self.gone.add(rid)
            else:
                st["next"] = now + 30
            self.log(event="reattach", request=rid, session=sid, result=res, tries=st["tries"])
        self.state = {k: v for k, v in self.state.items() if k in seen}


def lost_replies(requests_dir: Path, sessions_dir: Path, now: float | None = None) -> list[dict]:
    """Finished runs whose reply never reached their chat before Tabbie restarted: the chat called the worker
    for them, but neither the tool's answer nor the reply itself is in the transcript."""
    now, out = now or time.time(), []
    for d in sorted(requests_dir.glob("*/"))[-120:] if requests_dir.exists() else []:
        try:
            f = d / "request.json"
            if now - f.stat().st_mtime > LOST_WINDOW_S:
                continue
            req = json.loads(f.read_text(encoding="utf-8"))
            replies = sorted(d.glob("reply-*.md"), key=lambda p: p.stat().st_mtime)
            if req.get("status") not in ("done", "awaiting_answer") or not replies:
                continue
            sid = str(req.get("session_id") or "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", sid):
                continue
            msgs = json.loads((sessions_dir / f"{sid}.json").read_text(encoding="utf-8")).get("messages") or []
            body = replies[-1].read_text(encoding="utf-8").strip()
        except (OSError, ValueError, AttributeError):
            continue
        called = any(d.name in json.dumps([m.get("tool_calls"), m.get("_partial_tool_calls")])
                     for m in msgs if isinstance(m, dict))
        texts = [c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                 for c in (m.get("content") for m in msgs if isinstance(m, dict)) if c]
        head = body[:120]
        if called and head and not any(f"[[cc:reply {d.name}:" in t or head in t for t in texts):
            out.append({"request_id": d.name, "session_id": sid, "token": replies[-1].stem[len("reply-"):]})
    return out
