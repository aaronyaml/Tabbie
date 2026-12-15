"""Run control while workers run, and recovery after an interruption (TB-HO-5).

Four things the user can do while a run is going, kept apart on purpose:
  Ask    a question about progress, evidence or next steps. Answered here from the run's own records
         (agents.json, checkpoint.json, events.jsonl): no model call, nothing sent to a worker, so the
         workers are never paused, restarted or handed extra context.
  Steer  an instruction for the running work (providers.LiveInput): read at its next step, acknowledged.
  Pause  freeze the worker at a safe point (while a tool runs, never mid model call) and Resume it as is.
  Cancel the existing Stop.

Durable per-request files (state/requests/<id>/):
  events.jsonl     ordered run updates, {seq, at, kind, text, ...}. The phone's cursor (last seq it saw)
                   replays what it missed after a disconnect or on another device (GET /run/replay).
  checkpoint.json  the worker's Claude session id, its model calls so far, and every tool call with its
                   state (started / done / failed). After a crash the run resumes that session (same
                   request, same agents, same pictures) and the worker is told which actions are uncertain.
  paused.json, pause-request.json   Pause state (sidecar asks, the hub pauses at the next tool start).

Import-safe from both the plugin (relative package) and the sidecar (cc_sidecar_pkg).
"""

from __future__ import annotations

import json
import os
import re
import signal
import time
import uuid
from pathlib import Path

from . import common
from .flockcompat import fcntl
from .procutil import procutil

EVENTS = "events.jsonl"
CHECKPOINT = "checkpoint.json"
PAUSED = "paused.json"
PAUSE_REQUEST = "pause-request.json"
EVENTS_MAX = 3000            # per request; later updates still change the checkpoint
REPLAY_MAX = 60              # events returned per replay call
TEXT_MAX = 240

# Tools that only read: started but never finished, they are safe to run again.
READ_ONLY = {"Read", "Grep", "Glob", "LS", "WebSearch", "WebFetch", "TodoWrite", "ToolSearch", "NotebookRead",
             "BashOutput", "ListMcpResourcesTool", "ReadMcpResourceTool", "Monitor"}
_READ_ONLY_MCP = re.compile(r"(^|_)(get|list|read|search|query|fetch|show|whoami|describe|status|explore)(_|$)", re.I)


def _dir(rid: str) -> Path:
    return common.REQUESTS_DIR / rid


def _short(s, n: int = TEXT_MAX) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def read_only_tool(name: str) -> bool:
    if name in READ_ONLY:
        return True
    if name.startswith("mcp__"):
        return bool(_READ_ONLY_MCP.search(name.split("__")[-1]))
    return False


# ----------------------------------------------------------------------------------- events log
def log_event(rid: str, kind: str, text: str = "", **extra) -> int:
    """Append one ordered update. Returns its seq (0 if not written). Locked: the hub and the sidecar
    both write. Never raises: a log must not break a run."""
    d = _dir(rid)
    try:
        if not d.is_dir():
            return 0
        with open(d / "events.lock", "w", encoding="utf-8") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            seq_file = d / "events.seq"
            try:
                seq = int(seq_file.read_text(encoding="utf-8").strip() or 0)
            except (OSError, ValueError):
                seq = 0
            if seq >= EVENTS_MAX:
                return 0
            seq += 1
            row = {"seq": seq, "at": round(time.time(), 3), "kind": kind, "text": _short(text), **extra}
            with open(d / EVENTS, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            seq_file.write_text(str(seq), encoding="utf-8")
            return seq
    except Exception:  # noqa: BLE001
        return 0


def events_after(rid: str, after: int = 0, limit: int = REPLAY_MAX) -> tuple[list[dict], int]:
    """Updates with seq > after, oldest first (at most `limit`, the newest ones), and the last seq."""
    rows = []
    try:
        for line in (_dir(rid) / EVENTS).read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(r, dict) and isinstance(r.get("seq"), int):
                rows.append(r)
    except OSError:
        pass
    last = rows[-1]["seq"] if rows else 0
    newer = [r for r in rows if r["seq"] > after]
    return newer[-limit:], last


class request_lock:
    """Cross-process lock on one request (claiming a resume exactly once)."""

    def __init__(self, rid: str):
        self.path = _dir(rid) / "claim.lock"

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "w", encoding="utf-8")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        try:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
        finally:
            self.fh.close()


# ----------------------------------------------------------------------------------- checkpoint
class Checkpoint:
    """The worker's durable resume point, fed from Claude Code stream-json events (hub process).
    observe() returns True when it changed; save() writes it atomically."""

    def __init__(self, rid: str, data: dict | None = None):
        self.rid = rid
        self.data = data or {"request_id": rid, "provider": "claude", "session_id": None, "model": None,
                             "model_calls": 0, "tools": {}, "todos": [], "files": [], "runs": 0}
        self._msgs: set = set(self.data.get("_msg_ids") or [])

    @classmethod
    def load(cls, rid: str) -> "Checkpoint":
        return cls(rid, common.read_json(_dir(rid) / CHECKPOINT, None))

    def save(self) -> None:
        self.data["updated"] = time.time()
        self.data["_msg_ids"] = sorted(self._msgs)[-400:]
        try:
            common.write_json(_dir(self.rid) / CHECKPOINT, self.data)
        except OSError:
            pass

    def start(self, *, provider: str = "claude", cwd: str | None = None) -> None:
        self.data["provider"] = provider
        self.data["runs"] = int(self.data.get("runs") or 0) + 1
        if cwd:
            self.data["cwd"] = cwd
        self.save()

    def observe(self, ev: dict, now: float | None = None) -> list[dict]:
        """Apply one event. Returns the run updates it makes (for events.jsonl), [] if none.
        Sub-agent events (parent_tool_use_id) count too: their tools have effects as well."""
        now = time.time() if now is None else now
        t = ev.get("type")
        out: list[dict] = []
        if t == "system" and ev.get("subtype") == "init":
            if ev.get("session_id"):
                self.data["session_id"] = ev["session_id"]
            self.data["model"] = ev.get("model") or self.data.get("model")
            out.append({"kind": "started", "text": "Worker started"})
        elif t == "assistant":
            msg = ev.get("message") or {}
            mid = msg.get("id")
            if mid and mid not in self._msgs:
                self._msgs.add(mid)
                self.data["model_calls"] = int(self.data.get("model_calls") or 0) + 1
            if ev.get("session_id") and not self.data.get("session_id"):
                self.data["session_id"] = ev["session_id"]
            for b in msg.get("content") or []:
                if not isinstance(b, dict) or b.get("type") != "tool_use" or not b.get("id"):
                    continue
                name, inp = str(b.get("name") or "tool"), b.get("input") if isinstance(b.get("input"), dict) else {}
                if b["id"] in self.data["tools"]:
                    continue
                label = tool_label(name, inp)
                self.data["tools"][b["id"]] = {"name": name, "label": label, "state": "started", "at": round(now, 3),
                                               "sub": bool(ev.get("parent_tool_use_id"))}
                if name == "TodoWrite" and isinstance(inp.get("todos"), list):
                    self.data["todos"] = [{"text": _short(x.get("content") or x.get("activeForm"), 120),
                                           "status": x.get("status")} for x in inp["todos"][:20] if isinstance(x, dict)]
                f = inp.get("file_path") or inp.get("notebook_path")
                if name in ("Edit", "MultiEdit", "Write", "NotebookEdit") and f and f not in self.data["files"]:
                    self.data["files"] = (self.data["files"] + [str(f)])[-40:]
                if name not in ("TodoWrite",):
                    out.append({"kind": "tool", "text": label, "tool": name})
        elif t == "user":
            for b in ((ev.get("message") or {}).get("content") or []):
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    rec = self.data["tools"].get(b.get("tool_use_id") or "")
                    if rec and rec["state"] == "started":
                        rec["state"] = "failed" if b.get("is_error") else "done"
                        rec["end"] = round(now, 3)
                        if rec["state"] == "failed":
                            out.append({"kind": "tool_failed", "text": f"Failed: {rec['label']}"})
        elif t == "system" and ev.get("subtype") == "task_started" and ev.get("task_type") == "local_agent":
            out.append({"kind": "subagent", "text": f"Sub-agent started: {_short(ev.get('description'), 100)}"})
        elif t == "result":
            out.append({"kind": "worker_result", "text": "Worker finished" if not ev.get("is_error") else "Worker ended with an error"})
        if out or t in ("assistant", "user", "system"):
            return out or [{}]
        return []

    def open_tools(self) -> list[dict]:
        return [dict(v, id=k) for k, v in self.data["tools"].items() if v.get("state") == "started"]

    def safe_point(self) -> bool:
        """A tool is running and no sub-agent is: the model call that asked for it is over and no other
        model call is in flight, so freezing now never cuts a model reply (which would be paid again)."""
        open_ = self.open_tools()
        return bool(open_) and not any(t.get("name") in ("Agent", "Task") for t in open_)


def tool_label(name: str, inp: dict) -> str:
    for k in ("command", "file_path", "pattern", "url", "query", "description", "notebook_path", "prompt"):
        v = inp.get(k)
        if isinstance(v, str) and v.strip():
            return _short(f"{name}: {v}", 160)
    return name


def observer(rid: str, *, provider: str = "claude", cwd: str | None = None):
    """on_event hook for run_claude: keeps checkpoint.json and events.jsonl, and pauses at a safe point
    (a tool has just started: the model call that asked for it is over) when Pause was asked."""
    cp = Checkpoint.load(rid)
    cp.start(provider=provider, cwd=cwd)
    clear_pause(rid)  # a pause asked for an earlier run never freezes this one

    def on_event(ev: dict) -> None:
        try:
            ups = cp.observe(ev)
            if not ups:
                return
            cp.save()
            for u in ups:
                if u:
                    log_event(rid, **u)
            if ev.get("type") in ("assistant", "user") and cp.safe_point() and (_dir(rid) / PAUSE_REQUEST).exists():
                pause_now(rid, by="checkpoint")
        except Exception:  # noqa: BLE001  never break the run
            pass
    return on_event


# ----------------------------------------------------------------------------------- pause / resume
def live_pid(rid: str):
    pid = (common.read_json(_dir(rid) / "live.json", {}) or {}).get("pid")
    return pid if isinstance(pid, int) and pid > 1 else None


def _signal_group(pid: int, sig) -> bool:
    if sig is None:  # Windows has no SIGSTOP/SIGCONT: pausing isn't possible there, so report it didn't happen
        return False
    try:
        os.killpg(pid, sig)  # workers run in their own session: the whole tree (tools, sub-processes)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, sig)
            return True
        except OSError:
            return False


def is_paused(rid: str) -> bool:
    return (_dir(rid) / PAUSED).exists()


def pause_now(rid: str, *, pid: int | None = None, by: str = "you") -> bool:
    pid = pid or live_pid(rid)
    if not pid or not _signal_group(pid, getattr(signal, "SIGSTOP", None)):
        return False
    common.write_json(_dir(rid) / PAUSED, {"at": time.time(), "pid": pid, "by": by})
    (_dir(rid) / PAUSE_REQUEST).unlink(missing_ok=True)
    log_event(rid, "paused", "Paused at a safe point (no model call in flight)" if by == "checkpoint" else "Paused")
    return True


def request_pause(rid: str, *, pid: int | None = None, codex: bool = False) -> str:
    """'paused' (frozen now), 'pausing' (at the worker's next tool start) or 'gone'."""
    pid = pid or live_pid(rid)
    if not pid:
        return "gone"
    if is_paused(rid):
        return "paused"
    if codex or Checkpoint.load(rid).safe_point():  # a tool is running (or Codex, which has no checkpoint): no model call in flight
        return "paused" if pause_now(rid, pid=pid, by="you") else "gone"
    common.write_json(_dir(rid) / PAUSE_REQUEST, {"at": time.time()})
    log_event(rid, "pausing", "Pause asked: it pauses at its next safe point")
    return "pausing"


def resume(rid: str) -> bool:
    d = _dir(rid)
    info = common.read_json(d / PAUSED, None)
    had_request = (d / PAUSE_REQUEST).exists()
    (d / PAUSE_REQUEST).unlink(missing_ok=True)
    if not info:
        if had_request:
            log_event(rid, "resumed", "Pause cancelled")
        return had_request
    pid = info.get("pid") if isinstance(info.get("pid"), int) else live_pid(rid)
    if pid:
        _signal_group(pid, getattr(signal, "SIGCONT", None))
    (d / PAUSED).unlink(missing_ok=True)
    log_event(rid, "resumed", "Resumed")
    return True


def clear_pause(rid: str) -> None:
    d = _dir(rid)
    (d / PAUSE_REQUEST).unlink(missing_ok=True)
    (d / PAUSED).unlink(missing_ok=True)


def continue_if_paused(rid: str) -> None:
    """Before a Stop: a frozen process can't act on SIGTERM, so wake it first."""
    info = common.read_json(_dir(rid) / PAUSED, None)
    pid = (info or {}).get("pid") or live_pid(rid)
    if info and pid:
        _signal_group(pid, getattr(signal, "SIGCONT", None))
    clear_pause(rid)


# ----------------------------------------------------------------------------------- Ask / Steer / Pause / Cancel
_ASK_START = re.compile(
    r"^(how(?:'s| is| are|s)?|what(?:'s| is| are|s)?|where|when|which|who|why|is|are|any|did|does|do|has|have|"
    r"status|progress|update|eta|still|anything)\b", re.I)
_ASK_TOPIC = re.compile(
    r"\b(progress|status|going|doing|done|left|remaining|next|eta|long|far|update|updates|evidence|working on|"
    r"stuck|finished|finish|happening|up to|so far|started|running|workers?|agents?|steps?|blocked|proof|changed|"
    r"files|tests?|results?)\b", re.I)
_STEER_WORDS = re.compile(r"\b(also|instead|don'?t|do not|make sure|please|switch|change|use|add|remove|rename|"
                          r"fix|stop doing|skip|try|focus|prioriti[sz]e|rather)\b", re.I)
_CANCEL = re.compile(r"^(cancel|stop|abort|kill)( it| that| this| the (run|job|work|workers?|task))?( now)?( please)?[.!]*$", re.I)
_PAUSE = re.compile(r"^(pause|hold on|hold)( it| that| this| the (run|job|work|workers?|task))?( (for )?a (sec|second|moment|minute))?( please)?[.!]*$", re.I)
_RESUME = re.compile(r"^(resume|unpause|un-pause|continue|carry on|keep going|go on|go ahead)( it| please)?[.!]*$", re.I)
_PREFIX = re.compile(r"^(ask|steer|pause|resume|cancel)\s*:\s*", re.I)


def classify(text: str, *, paused: bool = False) -> tuple[str, str]:
    """(kind, text) for a message sent while a run is going: ask | steer | pause | resume | cancel.
    An explicit "ask: …" / "steer: …" prefix always wins; anything unclear is a steer (today's behaviour)."""
    t = (text or "").strip()
    m = _PREFIX.match(t)
    if m:
        return m.group(1).lower(), t[m.end():].strip() or t
    low = t.lower()
    if _CANCEL.match(low):
        return "cancel", t
    if _PAUSE.match(low):
        return "pause", t
    if _RESUME.match(low):
        return ("resume" if paused else "steer"), t
    if low in ("?", "status", "status?", "progress", "progress?", "update", "update?", "updates?", "eta", "eta?"):
        return "ask", t
    if len(t) <= 200 and "\n" not in t and (t.endswith("?") or _ASK_START.match(low)) and _ASK_TOPIC.search(low) \
            and not re.match(r"^(can|could|would|will) you\b", low) and not _STEER_WORDS.search(low):
        return "ask", t
    return "steer", t


def _ago(s: float) -> str:
    s = max(0, int(s))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60:02d}s"
    return f"{s // 3600}h {(s % 3600) // 60:02d}m"


def running_requests(session_id: str, view: dict) -> list[dict]:
    return [r for r in view.get("requests") or [] if r.get("status") in ("executing", "planning")]


def status_answer(session_id: str, view: dict, *, now: float | None = None) -> str:
    """The supervisor's answer to an Ask: built from the run records only (no model call, no worker)."""
    now = time.time() if now is None else now
    runs = running_requests(session_id, view)
    if not runs:
        last = (view.get("requests") or [None])[-1]
        if not last:
            return "Nothing is running in this chat."
        return f"Nothing is running in this chat. The last run ({_short(last.get('prompt'), 60)}) is {last.get('status')}."
    out = []
    for r in runs:
        rid = r["id"]
        d = _dir(rid)
        cp = Checkpoint.load(rid).data
        ag = common.read_json(d / "agents.json", {}) or {}
        rows = r.get("agents_list") or ag.get("agents") or []
        real = [a for a in rows if a.get("kind") != "background"]
        live = [a for a in real if a.get("status") == "running"]
        started = min([a.get("started") or now for a in real] or [now])
        head = "Paused" if is_paused(rid) else ("Pausing at its next safe point" if (d / PAUSE_REQUEST).exists() else "Working")
        calls = int(cp.get("model_calls") or 0)
        out.append(f"**{head}** on \"{_short(r.get('prompt'), 70)}\" for {_ago(now - started)}"
                   + (f", {calls} model call{'s' if calls != 1 else ''} so far." if calls else "."))
        for a in live[:6]:
            who = a.get("name") or "Worker"
            if a.get("kind") == "subagent" and a.get("description"):
                who = f"Sub-agent \"{_short(a['description'], 40)}\""
            out.append(f"- {who}: {_short(a.get('step') or 'working', 80)} ({_ago(now - (a.get('started') or now))})")
        done = [a for a in real if a.get("status") == "done" and a.get("parent")]
        if done:
            out.append(f"- {len(done)} sub-agent{'s' if len(done) != 1 else ''} finished")
        tools = cp.get("tools") or {}
        if tools:
            fin = sum(1 for v in tools.values() if v.get("state") == "done")
            out.append(f"- Steps: {fin} done" + (f", now: {_short(next((v['label'] for v in reversed(list(tools.values())) if v.get('state') == 'started'), ''), 70)}"
                                                 if any(v.get("state") == "started" for v in tools.values()) else ""))
        narr = [n.get("text") for n in (ag.get("narration") or []) if isinstance(n, dict) and n.get("text")]
        if narr:
            out.append(f"Latest: \"{_short(narr[-1], 160)}\"")
        todos = [x for x in cp.get("todos") or [] if x.get("status") != "completed"]
        if todos:
            out.append("Next: " + " · ".join(_short(x["text"], 50) for x in todos[:4]))
        ev = []
        if cp.get("files"):
            ev.append(f"{len(cp['files'])} file{'s' if len(cp['files']) != 1 else ''} changed "
                      f"({', '.join(Path(f).name for f in cp['files'][-3:])})")
        shots = ag.get("images") or []
        if shots:
            ev.append(f"{len(shots)} picture{'s' if len(shots) != 1 else ''} attached")
        if ev:
            out.append("Evidence so far: " + "; ".join(ev))
        if r.get("waiting") or r.get("question"):
            out.append("It is waiting for your answer to its question.")
    out.append("_Answered from the run records: the workers were not interrupted._")
    return "\n".join(out)


# ----------------------------------------------------------------------------------- recovery
def _jsonl(path) -> list[dict]:
    out = []
    try:
        for ln in path.read_text(encoding="utf-8").splitlines():
            try:
                m = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if isinstance(m, dict):
                out.append(m)
    except OSError:
        pass
    return out


def ack_inbox(rid: str, mids: list[str], *, requeued: bool = False) -> None:
    """Record that these chat messages reached the worker, or (requeued) went back to the chat's queue."""
    with (_dir(rid) / "inbox-acks.jsonl").open("a", encoding="utf-8") as f:
        for mid in mids:
            f.write(json.dumps({"id": mid, "at": time.time(), **({"requeued": True} if requeued else {})}) + "\n")


def inbox_messages(rid: str) -> list[dict]:
    """Every chat message sent into this run, oldest first, each with its state:
    delivered  the worker has it
    waiting    written for it, not read yet (or the run was cut off and can still resume with it)
    missed     the run ended first: the chat puts it back in its queue (claim_missed)
    Ones already put back are left out. This file-based list is the record the chat shows, so a message
    sent mid-run survives a page reload, another device and a restart."""
    d = _dir(rid)
    rows = [m for m in _jsonl(d / "inbox.jsonl") if m.get("id") and (str(m.get("text") or "").strip() or m.get("files"))]
    if not rows:
        return []
    acks = {a.get("id"): a for a in _jsonl(d / "inbox-acks.jsonl")}
    live = common.read_json(d / "live.json", {}) or {}
    req = common.read_json(d / "request.json", {}) or {}
    rec = req.get("recovery") or {}
    resumable = req.get("status") == "failed" and rec.get("resumable") and not rec.get("resumed_at")
    pid, now, out = live.get("pid"), time.time(), []
    reading = bool(live.get("open")) and isinstance(pid, int) and pid > 1 and procutil.alive(pid)
    for m in rows:
        ack, age = acks.get(m["id"]), now - float(m.get("at") or 0)
        if ack and ack.get("requeued"):
            continue
        if ack:
            state = "delivered"
        elif reading or resumable or req.get("status") == "resuming" or age < 3:
            state = "waiting"
        elif live.get("open") and req.get("status") in ("executing", "planning") and age < 600:
            state = "waiting"  # worker gone without closing (a restart): recovery decides within minutes
        else:
            state = "missed"
        out.append({**m, "state": state, **({"read_at": ack.get("at")} if ack else {})})
    return out


def is_continue(text: str) -> bool:
    return bool(_RESUME.match((text or "").strip()))


def tell(rid: str, text: str, wait: float = 8.0) -> bool:
    """Give a typed chat message to the run that is already going. True = the worker has it. Marked `via: chat`:
    the chat already shows it as a normal message, so it isn't listed again as one sent mid-run."""
    d = _dir(rid)
    live = common.read_json(d / "live.json", {}) or {}
    if not live.get("open") or not live_pid(rid) or not procutil.alive(live_pid(rid)):
        return False
    mid = uuid.uuid4().hex[:12]
    with (d / "inbox.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"id": mid, "text": text, "mode": "queue", "at": time.time(), "via": "chat"}) + "\n")
    log_event(rid, "steer", f"You steered: {text}", mode="queue", message_id=mid)
    if is_paused(rid):
        resume(rid)
    end = time.time() + wait
    while time.time() < end:
        if any(a.get("id") == mid for a in _jsonl(d / "inbox-acks.jsonl")):
            return True
        time.sleep(0.2)
    # not read: it finished meanwhile (take the message back), or it's slow and will still read it
    return claim_missed(rid, mid) is None


def claim_missed(rid: str, mid: str) -> dict | None:
    """Hand a missed message back to the chat's queue, once: the second device to ask gets None."""
    with request_lock(rid):
        m = next((x for x in inbox_messages(rid) if x["id"] == mid and x["state"] == "missed"), None)
        if m:
            ack_inbox(rid, [mid], requeued=True)
        return m


def _inbox_unacked(rid: str) -> list[dict]:
    return [{"id": m["id"], "text": _short(m.get("text"), 4000) + (" [Attached files: " + ", ".join(f["path"] for f in m["files"]) + "]" if m.get("files") else "")} for m in inbox_messages(rid) if m["state"] != "delivered"]


def recovery_plan(rid: str, req: dict | None = None) -> dict:
    """What an interrupted run can safely do next, from its checkpoint.
    resumable: a Claude session to continue (same session, no completed model call or tool repeated).
    done: finished steps (never redone); uncertain: steps with effects that started but never reported
    back (may or may not have happened: check before redoing); safe_to_retry: read-only steps that never
    finished; undelivered: chat messages written for the worker but never acknowledged."""
    req = req if req is not None else (common.read_json(_dir(rid) / "request.json", {}) or {})
    cp = common.read_json(_dir(rid) / CHECKPOINT, None) or {}
    tools = list((cp.get("tools") or {}).values())
    ex = req.get("executor") or {}
    session = cp.get("session_id") or ex.get("session_id")
    provider = cp.get("provider") or ("codex" if str(ex.get("provider") or "").startswith("codex") else "claude")
    started = [t for t in tools if t.get("state") == "started"]
    return {
        "resumable": bool(session) and provider == "claude",
        "provider": provider,
        "session_id": session,
        "model": cp.get("model") or ex.get("model"),
        "model_calls": int(cp.get("model_calls") or 0),
        "done": [t["label"] for t in tools if t.get("state") == "done" and not read_only_tool(t.get("name", ""))][-30:],
        "uncertain": [t["label"] for t in started if not read_only_tool(t.get("name", ""))],
        "safe_to_retry": [t["label"] for t in started if read_only_tool(t.get("name", ""))],
        "undelivered": _inbox_unacked(rid),
        "files": cp.get("files") or [],
        "at": time.time(),
    }


def recovery_prompt(plan: dict) -> str:
    lines = ["Tabbie was restarted while you were working on this request, so your run was cut off. This is the "
             "same request and the same session: everything above happened. Continue from where you stopped.",
             "Rules for this recovery:",
             "- Do not redo steps that already finished (their results are above).",
             "- Do not repeat a model-heavy step or an external action just because its result is missing."]
    if plan.get("uncertain"):
        lines.append("- These actions STARTED but never reported back, so they may or may not have happened. Check their "
                     "effect first (files, git status/log, the service's own state) and only redo one if it clearly "
                     "did not happen. If you can't tell, say so in your reply instead of repeating it:")
        lines += [f"  * {x}" for x in plan["uncertain"][:15]]
    if plan.get("safe_to_retry"):
        lines.append("- These read-only steps never finished and are safe to run again if you still need them:")
        lines += [f"  * {x}" for x in plan["safe_to_retry"][:15]]
    if plan.get("undelivered"):
        lines.append("- The user sent these messages while you worked; it is not certain they reached you. Read them, "
                     "and act on any you have not already handled:")
        lines += [f"  * {m['text']}" for m in plan["undelivered"][:10]]
    lines.append("In your final reply, add one Note line saying the run was resumed after a restart, and list anything "
                 "still uncertain.")
    return "\n".join(lines)


def summary_lines(plan: dict) -> list[str]:
    """Plain lines for the user when exact resume is impossible (or before it starts)."""
    out = []
    if plan.get("done"):
        out.append(f"Finished before the restart: {len(plan['done'])} step(s), e.g. {plan['done'][-1]}")
    if plan.get("uncertain"):
        out.append("Uncertain (started, result unknown): " + "; ".join(plan["uncertain"][:5]))
    if plan.get("safe_to_retry"):
        out.append("Safe to retry (read-only): " + "; ".join(plan["safe_to_retry"][:5]))
    if plan.get("undelivered"):
        out.append(f"{len(plan['undelivered'])} message(s) you sent may not have reached it")
    return out
