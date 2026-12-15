#!/usr/bin/env python3
"""The hub's stand-in when its own model is out of usage: an OpenAI-style endpoint on 127.0.0.1:8796.

Why: the hub runs on one subscription (ChatGPT, shared with Codex). At its limit every chat died with a
429 before the takeover code could run, even with Claude free. Hermes' config.yaml names this endpoint in
`fallback_providers`, so Hermes switches here by itself and goes back to the real model after the reset.

  - Work messages (nearly all of them) need no model: the routing hook already wrote the one tool to call
    ("ACTION: call cc_claude_execute(...)") and what to show. That is done here in code, so it works even
    with every subscription at its limit (the tool then says when each one resets).
  - Anything else the hub answers itself goes to Claude Opus (`claude -p`, the user's subscription, never
    an API key), text only: this mode has no hub tools.

POST /v1/chat/completions (stream or not), GET /v1/models   need the bearer key in state/run/hub-relay.key
GET /health                                                 no data

Started by the sidecar on its own thread. `python hub_relay.py --while-pid N` runs it alone until process N
ends (used to switch it on without restarting the sidecar).
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if __package__:
    from . import limits_gate, providers
    from .common import STATE_DIR, log_decision
    from .procutil import procutil
else:
    import importlib
    import types
    _pkg = types.ModuleType("cc_hub_relay_pkg")
    _pkg.__path__ = [str(Path(__file__).resolve().parent)]  # submodules without the plugin's __init__
    sys.modules["cc_hub_relay_pkg"] = _pkg
    limits_gate = importlib.import_module("cc_hub_relay_pkg.limits_gate")
    providers = importlib.import_module("cc_hub_relay_pkg.providers")
    _common = importlib.import_module("cc_hub_relay_pkg.common")
    STATE_DIR, log_decision = _common.STATE_DIR, _common.log_decision
    procutil = importlib.import_module("cc_hub_relay_pkg.procutil").procutil

HOST, PORT, MODEL = "127.0.0.1", 8796, "tabbie-relay"
KEY_FILE = STATE_DIR / "run" / "hub-relay.key"
MAX_BODY = 64 * 1024 * 1024
CONTEXT = 400_000
CLAUDE_TIMEOUT = 300
TAG = "[command-centre]"
_CALL = re.compile(r"ACTION: call (cc_\w+)\(([^)]*)\)")
_ARG = re.compile(r'(\w+)="([^"]*)"|(\w+)=(true|false)')
_START = re.compile(r"(?:Reply starting with (?:the line )?|^)`(Route: [^`]+)`", re.M)
_ROUTE = re.compile(re.escape(TAG) + r" (Route: [^\n]+)")
_PLAN = re.compile(r"then the line\s+`(\[\[plan:[\w-]+\]\])`")
_EXACT = re.compile(r'Reply with exactly: "([^"]+)"')

CHAT_PROMPT = """You are Tabbie, the user's assistant, standing in while the usual hub model is at its usage limit.
Reply to the user's last message, short and direct. Text marked [command-centre] is Tabbie's own routing note
for this turn: follow it, never quote it. You have no tools in this reply: if the message needs one (reminders,
boards, scheduled tasks, web), say plainly that you can't do that part until the hub model is back, and never
claim you did it. Never use em dashes."""


def key() -> str:
    """The endpoint's own key (random, readable by this user only). Created on first use."""
    try:
        got = KEY_FILE.read_text(encoding="utf-8").strip()
        if got:
            return got
    except OSError:
        pass
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    new = secrets.token_urlsafe(32)
    try:
        fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:  # another process made it a moment ago
        return KEY_FILE.read_text(encoding="utf-8").strip()
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(new)
    return new


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("text"))
    return ""


def split_turn(messages: list[dict]) -> tuple[str, list[dict]]:
    """(this turn's user text with the routing note, everything after it)."""
    at = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    return (text_of(messages[at].get("content")), messages[at + 1:]) if at >= 0 else ("", [])


def directive(text: str) -> str:
    """The routing hook's note: the last one in the message (it is appended after the user's words)."""
    i = text.rfind(TAG)
    return text[i:] if i >= 0 else ""


def wanted_call(note: str) -> tuple[str, dict] | None:
    m = _CALL.search(note)
    if not m:
        return None
    args = {a or c: (b if a else d == "true") for a, b, c, d in _ARG.findall(m.group(2))}
    return m.group(1), args


def tool_call(name: str, args: dict, tools: list[dict]) -> dict | None:
    """The call in the shape this hub offers: the tool itself, or through Hermes' tool_call bridge."""
    names = {str((t.get("function") or {}).get("name") or "") for t in tools or []}
    if name in names:
        fn, body = name, args
    elif "tool_call" in names:
        fn, body = "tool_call", {"calls": [{"name": name, "arguments": args}]}
    else:
        return None
    return {"id": "call_" + uuid.uuid4().hex[:20], "type": "function",
            "function": {"name": fn, "arguments": json.dumps(body)}}


_KEYS = ("reply", "display", "usage_limit", "error", "message", "note", "action")


def result_of(content) -> dict | None:
    """The command centre's answer inside a tool message (the bridge may wrap it)."""
    def find(x, depth=0):
        if depth > 5:
            return None
        if isinstance(x, str) and x.lstrip()[:1] in "{[":
            try:
                x = json.loads(x)
            except ValueError:
                return None
        if isinstance(x, dict):
            if any(x.get(k) for k in _KEYS) and ("request_id" in x or "ok" in x or "reply" in x):
                return x
            return next((g for v in x.values() if (g := find(v, depth + 1))), None)
        if isinstance(x, list):
            return next((g for v in x if (g := find(v, depth + 1))), None)
        return None
    return find(text_of(content))


def shown(note: str, res: dict | None, raw: str) -> str:
    """What the hub model would have written: the route line, then the worker's reply, word for word."""
    m = _START.search(note) or _ROUTE.search(note)
    route = str((res or {}).get("route") or (m.group(1) if m else "")).strip()
    plan = _PLAN.search(note)
    if res is None:
        body = "Problem: " + (" ".join(raw.split())[:600] or "the worker gave no answer")
    elif res.get("reply") or res.get("display"):
        body = str(res.get("reply") or res["display"])
    elif res.get("usage_limit"):
        body = f"Problem: {res['usage_limit']}"
    elif res.get("ok") is False:
        body = "Problem: " + str(res.get("error") or res.get("message") or res.get("note"))[:1500]
    else:
        body = str(res.get("message") or res.get("note") or "Done.")[:4000]
    return "\n\n".join(x for x in (route, plan.group(1) if plan else "", body) if x)


def ask_claude(messages: list[dict], run=subprocess.run) -> str:
    """One text reply from Claude Opus on the user's subscription. Never raises."""
    both = "GPT is at its usage limit"
    try:
        g = limits_gate.check("claude", "claude-opus-latest", purpose="work")
        if g.blocked:
            c = limits_gate.check("codex", None, purpose="work", refresh=True)
            return f"{g.message}, and {c.message if c.blocked else both}. Nothing can answer until one resets."
    except Exception:  # the gate must never stop an answer
        pass
    rows, left = [], 60_000
    for m in reversed([m for m in messages if m.get("role") in ("user", "assistant")]):
        t = text_of(m.get("content")).strip()[:20_000]
        if not t:
            continue
        if len(t) > left:
            break
        left -= len(t)
        rows.append(f"<{m['role']}>\n{t}\n</{m['role']}>")
    try:
        with tempfile.TemporaryDirectory(prefix="tabbie-relay-") as cwd:
            r = run([procutil.local_bin("claude"), "-p", "--model", "opus", "--tools", "", "--strict-mcp-config",
                     "--no-session-persistence", "--setting-sources", "", "--system-prompt", CHAT_PROMPT],
                    input="\n".join(reversed(rows)), capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=CLAUDE_TIMEOUT, cwd=cwd,
                    env=providers._clean_env(providers._ANTHROPIC_BILLING_VARS))
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
        why = " ".join((r.stdout or r.stderr or "").split())[:300]
    except (OSError, subprocess.SubprocessError) as exc:
        why = type(exc).__name__
    return f"{both}, and Claude couldn't answer instead: {why or 'no reply'}."


def answer(body: dict, claude=ask_claude) -> dict:
    """The assistant message for one request."""
    messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
    text, after = split_turn(messages)
    note = directive(text)
    want = wanted_call(note)
    done = [m for m in after if m.get("role") == "tool"]
    if want:
        if done:
            raw = text_of(done[-1].get("content"))
            res = result_of(raw)
            nxt = wanted_call("ACTION: " + str(res["action"]).removeprefix("ACTION: ")) if res and res.get("action") else None
            if not nxt or len(done) >= 4:  # a result that asks for another step gets it, never in a loop
                return {"role": "assistant", "content": shown(note, res, raw)}
            want = nxt
        call = tool_call(*want, body.get("tools") or [])
        if call:
            return {"role": "assistant", "content": None, "tool_calls": [call]}
        return {"role": "assistant", "content": "Problem: the command centre's tools aren't loaded in this chat."}
    exact = _EXACT.search(note)
    return {"role": "assistant", "content": exact.group(1) if exact else claude(messages)}


def completion(msg: dict, *, stream: bool) -> dict:
    calls = msg.get("tool_calls")
    if stream and calls:
        msg = {**msg, "tool_calls": [{"index": i, **c} for i, c in enumerate(calls)]}
    return {"id": "chatcmpl-" + uuid.uuid4().hex, "created": int(time.time()), "model": MODEL,
            "object": "chat.completion.chunk" if stream else "chat.completion",
            "choices": [{"index": 0, "delta" if stream else "message": msg,
                         "finish_reason": None if stream else ("tool_calls" if calls else "stop")}]}


class Handler(BaseHTTPRequestHandler):
    server_version = "tabbie-hub-relay/1"

    def log_message(self, *a):
        pass

    def _json(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def _allowed(self) -> bool:
        got = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        if hmac.compare_digest(got.encode(), key().encode()):
            return True
        self._json(401, {"error": {"message": "wrong key"}})
        return False

    def do_GET(self):
        if self.path == "/health":
            return self._json(200, {"ok": True, "service": "tabbie-hub-relay"})
        if not self._allowed():
            return None
        row = {"id": MODEL, "object": "model", "owned_by": "tabbie", "context_length": CONTEXT}
        if self.path.rstrip("/") == "/v1/models":
            return self._json(200, {"object": "list", "data": [row]})
        if self.path == f"/v1/models/{MODEL}":
            return self._json(200, row)
        return self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if not self._allowed():
            return None
        if self.path.rstrip("/") != "/v1/chat/completions":
            return self._json(404, {"error": {"message": "not found"}})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= MAX_BODY:
                return self._json(413, {"error": {"message": "bad size"}})
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._json(400, {"error": {"message": "bad json"}})
        try:
            stream = bool(body.get("stream"))
            if stream:  # headers first: Claude can take a while to answer
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.flush()
            msg = answer(body)
            log_decision(event="hub_relay", call=bool(msg.get("tool_calls")))
            usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
            if not stream:
                return self._json(200, {**completion(msg, stream=False), "usage": usage})
            first = completion(msg, stream=True)
            last = {**first, "choices": [{"index": 0, "delta": {}, "finish_reason":
                                          "tool_calls" if msg.get("tool_calls") else "stop"}], "usage": usage}
            for part in (json.dumps(first), json.dumps(last), "[DONE]"):
                self.wfile.write(f"data: {part}\n\n".encode())
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the chat turn was stopped


def serve(host: str = HOST, port: int = PORT) -> ThreadingHTTPServer:
    ThreadingHTTPServer.allow_reuse_address = True
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    return srv


def start_background(retry_s: float = 5.0) -> threading.Thread:
    """On its own thread (the sidecar calls this). Port taken: keeps trying, so it takes over from a
    stand-alone copy when that one ends."""
    def go():
        told = False
        while True:
            try:
                return serve().serve_forever()
            except OSError as exc:
                if not told:
                    sys.stderr.write(f"hub-relay: can't listen on {HOST}:{PORT} yet: {exc}\n")
                    told = True
                time.sleep(retry_s)
    t = threading.Thread(target=go, name="hub-relay", daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    pid = int(sys.argv[2]) if sys.argv[1:2] == ["--while-pid"] else None
    server = serve()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    while pid is None or procutil.alive(pid):
        time.sleep(3)
