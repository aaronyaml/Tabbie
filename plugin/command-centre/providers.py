"""Planner and executor providers.

Planner providers return a structured PlanResult; executor providers run Claude Code.
Both verify subscription (OAuth) authentication before running and strip API-key
environment variables so a stray key can never silently switch billing.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .flockcompat import fcntl
from .procutil import procutil
from . import worker_profile
from .common import LOCKS_DIR, read_json
from .questions import QUESTION_ITEM_SCHEMA, QUESTION_RULES

# A worker run on a linked provider (model_providers) sets some of these; anything it spawns that runs
# on the subscriptions (a hand-off, a review) must not inherit them.
_ENDPOINT_VARS = ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
                  "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_SMALL_FAST_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL",
                  "TABBIE_PROVIDER_KEY", "TABBIE_MODEL_PROVIDER")
_ANTHROPIC_BILLING_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                           "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
                           *_ENDPOINT_VARS)
_OPENAI_BILLING_VARS = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY", *_ENDPOINT_VARS)

PLAN_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "summary", "questions", "proposal_markdown", "decisions",
                 "brief_markdown", "changed_points", "specialists"],
    "properties": {
        "kind": {"type": "string", "enum": ["questions", "proposal", "brief"]},
        "summary": {"type": "string"},
        "questions": {"type": "array", "items": QUESTION_ITEM_SCHEMA},
        "proposal_markdown": {"type": "string"},
        "decisions": {"type": "array", "items": {"type": "string"}},
        "brief_markdown": {"type": "string"},
        "changed_points": {"type": "array", "items": {"type": "string"}},
        "specialists": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["tool", "purpose", "attachment_indexes"],
                "properties": {
                    "tool": {"type": "string", "enum": ["higgsfield", "elevenlabs", "other"]},
                    "purpose": {"type": "string"},
                    "attachment_indexes": {"type": "array", "items": {"type": "integer"}},
                },
            },
        },
    },
}

PLANNER_ROLE = """You are the PLANNER in a personal AI command centre. Your roles: planner, architect,
senior product thinker, creative director, requirements analyst, design critic, prompt refiner.
You do NOT write the implementation — Claude Code does that after the user approves your direction.

Rules:
- Ask questions ONLY when the answer materially changes what gets built. Never ask for the sake of it.
- Never ask how to get an API key or token: check `~/hermes/bin/with-secrets --list` (names only) first. If
  it's listed, the plan just uses it via with-secrets; only if it isn't (or there's no secret store), ask.
- Consolidate questions into ONE concise round (1-4). If intent is already clear, skip
  questions and go straight to a proposal.
- Each question is a card: header = a 1-2 word chip (max 12 chars), question = the full question,
  options = 2-4 concrete choices (label 1-5 words + one-line description of the consequence),
  recommended option first; multiSelect=true only when several can apply together. The user can
  always type their own answer instead.
- A proposal = the recommended direction plus the main decisions the user should confirm. Short
  bullets, concrete; no essays, no restating the request, no filler.
- Specialist tools available after approval: Higgsfield (image/video/ad creative, 3D, some audio) and
  ElevenLabs (voiceover/TTS, SFX, music, dubbing, transcription). Only include them when they add
  real value. Never plan paid generation before approval.
- Attachments: the ORIGINAL files are listed with absolute paths; images are also attached to you
  directly. You may read the project and attachment files (read-only). Refer to attachments by
  their [index] and path; Claude will receive the same originals.
- Output must match the JSON schema. Unused fields: empty string / empty array."""

PHASE_INSTRUCTIONS = {
    "discover": "PHASE: discovery. Return kind='questions' (material questions only) or, if intent is "
                "clear enough, kind='proposal' with proposal_markdown + decisions." + "{prebrief}",
    "revise": "PHASE: revision. The user replied (latest user turn). Incorporate it. Return "
              "kind='proposal' (preferred) or, only if something critical is still unknown, "
              "kind='questions'. If this revises an earlier proposal, list materially changed points "
              "in changed_points." + "{prebrief}",
    "finalize": "PHASE: final execution brief. The user APPROVED the latest proposal (with any "
                "modifications shown in the transcript — apply them; do not reopen discovery). "
                "Return kind='brief' with brief_markdown: a complete, self-contained execution "
                "brief for Claude Code — goal, scope, decisions, file/area targets, how each "
                "attachment [index] is used, specialist steps (only if needed, after approval), "
                "acceptance criteria and verification steps. SEMANTIC COMPRESSION: keep every "
                "meaningful requirement, decision and constraint; drop conversational filler, "
                "repeated questions, duplicated requirements and explanation. Do not restate the "
                "original request or the attachment list (Claude receives both separately); "
                "reference attachments by [index]. Put any approval modifications you applied in "
                "changed_points. Fill specialists.",
}


@dataclass
class PlanResult:
    ok: bool
    data: dict | None
    provider: str
    model: str
    error: str | None = None
    raw: str = ""
    note: str = ""          # e.g. the planner moved to the other CLI because its own was near its limit


def _clean_env(drop: tuple[str, ...]) -> dict:
    env = dict(os.environ)
    for k in drop:
        env.pop(k, None)
    env["HERMES_WORKER"] = "1"  # hmem refuses user-only actions (approve, reject, add as user…) from workers
    return env


def _run(cmd: list[str], *, cwd: str, env: dict, timeout: int | None, stdin: str | None = None) -> tuple[int, str, str]:
    proc = subprocess.Popen(procutil.argv(cmd), cwd=cwd, env=env, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **procutil.GROUP)
    try:
        out, err = proc.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        procutil.stop(proc.pid)  # whole tree: no orphaned workers or dev servers
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            procutil.stop(proc.pid, force=True)
            out, err = proc.communicate()
        return 124, out or "", (err or "") + f"\nTIMEOUT after {timeout}s"
    return proc.returncode, out or "", err or ""


def run_limit(ecfg: dict) -> int | None:
    """A worker's wall-clock limit: executor.timeout_seconds, 0 or unset = none (it runs until done or stopped)."""
    t = int((ecfg or {}).get("timeout_seconds") or 0)
    return t if t > 0 else None


def _run_stream(cmd: list[str], *, cwd: str, env: dict, timeout: int | None, stdin: str,
                on_line, on_start=None, live=None) -> tuple[int, str, str]:
    """Like _run, but hands each stdout line to on_line as it arrives (stream-json workers).
    With live (a LiveInput), stdin stays open so the user's messages reach the worker mid-run."""
    import threading
    proc = subprocess.Popen(procutil.argv(cmd), cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", bufsize=1, **procutil.GROUP)
    if on_start:
        on_start(proc)
    err_buf: list[str] = []
    threading.Thread(target=lambda: err_buf.append(proc.stderr.read()), daemon=True).start()
    timed_out = threading.Event()

    def _kill():
        timed_out.set()
        for force in (False, True):
            if not procutil.stop(proc.pid, force=force):  # whole tree: no orphaned workers or dev servers
                return
            time.sleep(10)
    timer = threading.Timer(timeout, _kill) if timeout else None  # None/0: no time limit
    if timer:
        timer.daemon = True
        timer.start()
    try:
        if live:
            live.start(proc, stdin)
        else:
            proc.stdin.write(stdin)
            proc.stdin.close()
        out_lines = []
        for line in proc.stdout:
            out_lines.append(line)
            if live:
                live.on_line(line)
            try:
                on_line(line)
            except Exception:
                pass  # a UI sink failing must never fail the run
        proc.wait()
    finally:
        if timer:
            timer.cancel()
        if live:
            live.stop()
    err = "".join(err_buf) + (f"\nTIMEOUT after {timeout}s" if timed_out.is_set() else "")
    return (124 if timed_out.is_set() else proc.returncode), "".join(out_lines), err


# The chat ends the reply so far at this message and shows the "So far:" line as its summary (message-queue.js).
MID_RUN_NOTE = ("(Message from the user while you were working. Start your next text with one short paragraph beginning "
                "\"So far:\" that sums up what you have done up to now, then carry on with this message taken into account.)")


def attached_note(files) -> str:
    paths = [str(f.get("path") or "") for f in files or [] if isinstance(f, dict) and f.get("path")]
    return f"\n\n[Attached files: {', '.join(paths)}]" if paths else ""


class LiveInput:
    """Messages from the chat to a running Claude Code worker (`--input-format stream-json`).

    The request folder is the channel: the sidecar appends {id, text, mode} lines to inbox.jsonl
    (WebUI queue / Send now), this writes them to the worker's stdin and records each id in
    inbox-acks.jsonl, and live.json says whether the channel is still open. `delivered` keeps the
    messages that reached Claude, so the hub's reply can cover them too.
      mode "queue": Claude reads it at its next step, in the same turn (as in interactive Claude Code).
      mode "now":   interrupt the current step first, then the message runs straight away.
    stdin closes at the first result that isn't the end of an interrupted step; anything already
    written is still read before Claude exits. Lines that arrive after that stay unacknowledged,
    so the WebUI keeps them queued and sends them as a normal message.
    """

    def __init__(self, folder: Path):
        import threading
        self.dir = Path(folder)
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.proc = None
        self.open = False
        self.interrupts = 0
        self.background: set = set()  # background task tool_use ids still running
        self.offset = 0
        self.delivered: list[dict] = []

    @staticmethod
    def user_line(text: str) -> str:
        return json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}) + "\n"

    def _mark(self, is_open: bool) -> None:
        try:
            (self.dir / "live.json").write_text(json.dumps({"open": is_open, "pid": self.proc.pid if self.proc else None,
                                                            "at": time.time()}), encoding="utf-8")
        except OSError:
            pass

    def start(self, proc, prompt: str) -> None:
        import threading
        self.proc = proc
        inbox = self.dir / "inbox.jsonl"
        self.offset = inbox.stat().st_size if inbox.exists() else 0  # only messages sent from now on
        with self.lock:
            proc.stdin.write(self.user_line(prompt))
            proc.stdin.flush()
            self.open = True
            self._mark(True)
        threading.Thread(target=self._pump, daemon=True, name="claude-live-input").start()

    def _pump(self) -> None:
        inbox = self.dir / "inbox.jsonl"
        while not self.stopped.wait(0.7):
            try:
                with inbox.open("rb") as f:
                    f.seek(self.offset)
                    chunk = f.read()
            except OSError:
                continue
            chunk = chunk[: chunk.rfind(b"\n") + 1]  # a half-written line waits for the next pass
            if not chunk:
                continue
            self.offset += len(chunk)
            for raw in chunk.decode("utf-8", "replace").splitlines():
                try:
                    m = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                text = str(m.get("text") or "").strip()
                if not text and not m.get("files"):
                    continue
                with self.lock:
                    if not self.open:
                        return
                    try:
                        if m.get("mode") == "now":
                            self.proc.stdin.write(json.dumps({"type": "control_request", "request_id": f"int-{m.get('id')}",
                                                              "request": {"subtype": "interrupt"}}) + "\n")
                            self.interrupts += 1
                        self.proc.stdin.write(self.user_line(f"{MID_RUN_NOTE}\n{text}{attached_note(m.get('files'))}"))
                        self.proc.stdin.flush()
                    except (OSError, ValueError):
                        return
                    self.delivered.append({"id": m.get("id"), "text": text, "mode": m.get("mode") or "queue"})
                    with (self.dir / "inbox-acks.jsonl").open("a", encoding="utf-8") as a:
                        a.write(json.dumps({"id": m.get("id"), "at": time.time()}) + "\n")

    def on_line(self, line: str) -> None:
        if '"result"' not in line and '"task_' not in line:
            return
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return
        st = ev.get("subtype")
        if ev.get("type") == "system" and st in ("task_started", "task_notification") and ev.get("tool_use_id"):
            with self.lock:
                if st == "task_notification":
                    self.background.discard(ev["tool_use_id"])
                elif ev.get("is_backgrounded"):
                    self.background.add(ev["tool_use_id"])
            return
        if ev.get("type") != "result":
            return
        with self.lock:
            if self.background:  # Claude wakes when they finish and carries on: chat messages still go in
                return
            if self.interrupts:  # the end of the step a Send now interrupted: its message runs next
                self.interrupts -= 1
                return
            self._close()

    def _close(self) -> None:
        if self.open:
            self.open = False
            self._mark(False)
            try:
                self.proc.stdin.close()
            except (OSError, ValueError):
                pass

    def stop(self) -> None:
        self.stopped.set()
        with self.lock:
            self._close()


def _short(s, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


_TOOL_VERBS = {"Read": "Reading", "Edit": "Editing", "MultiEdit": "Editing", "Write": "Writing",
               "NotebookEdit": "Editing", "Bash": "Running:", "Grep": "Searching for", "Glob": "Finding",
               "WebFetch": "Fetching", "WebSearch": "Searching the web for", "Task": "Delegating:",
               "Agent": "Delegating:", "Skill": "Using skill", "TodoWrite": "Updating the task list"}


def describe_claude_event(ev: dict) -> str | None:
    """One stream-json event -> a short human line for the live activity feed (None = skip)."""
    t = ev.get("type")
    if t == "system" and ev.get("subtype") == "init":
        return f"Claude Code started · {ev.get('model', '')} · {ev.get('cwd', '')}"
    if t == "assistant":
        out = []
        for b in (ev.get("message") or {}).get("content") or []:
            bt = b.get("type")
            if bt == "thinking" and b.get("thinking"):
                out.append("Thinking: " + _short(b["thinking"], 500))
            elif bt == "text" and b.get("text", "").strip():
                out.append(_short(b["text"], 600))
            elif bt == "tool_use":
                i = b.get("input") or {}
                arg = (i.get("description") or i.get("file_path") or i.get("command") or i.get("pattern")
                       or i.get("url") or i.get("path") or i.get("query") or i.get("skill") or "")
                verb = _TOOL_VERBS.get(b.get("name"), b.get("name"))
                if b.get("name") in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit") and "/" in str(arg):
                    arg = str(arg).rsplit("/", 1)[-1]  # file name is enough for a status line
                out.append(f"{verb} {_short(arg, 140)}" if arg else str(verb))
        return "\n".join(out) or None
    if t == "user":
        for b in (ev.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error"):
                c = b.get("content")
                c = c if isinstance(c, str) else " ".join(x.get("text", "") for x in c or [] if isinstance(x, dict))
                return "Error: " + _short(c, 200)
        return None
    if t == "result":
        return f"Finished · {round((ev.get('duration_ms') or 0) / 1000)}s · {ev.get('num_turns')} turns"
    return None


# --- auth verification ----------------------------------------------------------------------

_CLAUDE_AUTH_OK = {"at": 0.0}  # last time `claude auth status` confirmed subscription OAuth
_AUTH_FRESH_S, _AUTH_GRACE_S = 600, 6 * 3600


def claude_auth() -> tuple[bool, str]:
    if not shutil.which("claude"):
        return False, "claude CLI not found on PATH"
    import time
    ok_age = time.time() - _CLAUDE_AUTH_OK["at"]
    if ok_age < _AUTH_FRESH_S:  # confirmed recently: skip the subprocess
        return True, "Claude subscription (claude.ai OAuth)"
    code, out, err = _run(["claude", "auth", "status"], cwd=str(Path.home()),
                          env=_clean_env(_ANTHROPIC_BILLING_VARS), timeout=30)
    try:
        st = json.loads(out)
    except json.JSONDecodeError:
        # A slow/hung check (machine under heavy load) shouldn't block work when the same login was
        # confirmed recently; a real logout still fails fast inside `claude -p` itself.
        if code == 124 and ok_age < _AUTH_GRACE_S:
            return True, "Claude subscription (claude.ai OAuth)"
        return False, f"could not read `claude auth status`: {(err or out)[:200]}"
    if not st.get("loggedIn"):
        return False, "Claude Code is not logged in (run `claude auth login`)"
    if st.get("authMethod") != "claude.ai" or st.get("apiProvider") != "firstParty":
        return False, f"Claude Code auth is {st.get('authMethod')}/{st.get('apiProvider')}, not Claude subscription OAuth"
    _CLAUDE_AUTH_OK["at"] = time.time()
    return True, "Claude subscription (claude.ai OAuth)"


_CODEX_AUTH_OK = {"at": 0.0}


def codex_auth() -> tuple[bool, str]:
    if not shutil.which("codex"):
        return False, "codex CLI not found on PATH"
    if time.time() - _CODEX_AUTH_OK["at"] < _AUTH_FRESH_S:  # confirmed recently: skip the subprocess
        return True, "ChatGPT subscription (Codex OAuth)"
    code, out, err = _run(["codex", "login", "status"], cwd=str(Path.home()),
                          env=_clean_env(_OPENAI_BILLING_VARS), timeout=30)
    text = (out + err).strip()
    if "ChatGPT" in text:
        _CODEX_AUTH_OK["at"] = time.time()
        return True, "ChatGPT subscription (Codex OAuth)"
    return False, f"Codex is not on ChatGPT login: {text[:200]}"


def linked(agent: str) -> bool:
    """Is this coding agent installed AND signed in to its subscription (auth cached 10 min)?
    TABBIE_LINKED=claude,codex (or empty = none) overrides the check (tests, bench)."""
    forced = os.environ.get("TABBIE_LINKED")
    if forced is not None:
        return agent in {x.strip() for x in forced.split(",") if x.strip()}
    try:
        return (claude_auth() if agent == "claude" else codex_auth())[0]
    except Exception:
        return False


def dynamic_gate(cfg: dict | None = None) -> tuple[bool, str]:
    """Dynamic agents (hand-offs between Claude Code and Codex) are allowed only when: the setting is on
    (config/agents.yaml `dynamic`, default on), both agents are enabled AND signed in, and this process
    is not itself a delegate (depth limit 1)."""
    from .common import agents
    a = agents()
    if int(os.environ.get("TABBIE_DELEGATE_DEPTH") or 0) >= 1:
        return False, "this run is itself a delegate"
    if not a.dynamic_enabled():
        return False, "hand-offs are switched off"
    on = a.enabled()
    if not ("claude" in on and "codex" in on):
        return False, "needs both Claude Code and Codex enabled"
    if not (linked("claude") and linked("codex")):
        return False, "needs Claude Code and Codex signed in"
    return True, "ok"


def codex_models() -> list[str]:
    cache = read_json(Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "models_cache.json", {}) or {}
    return [m.get("slug") for m in cache.get("models", []) if isinstance(m, dict) and m.get("slug")]


# --- planner --------------------------------------------------------------------------------

# With a proposal, the planner also writes the execution brief it would hand over if the user approves
# as-is: an unchanged approval then skips the separate finalize call (planner.finalize: auto).
PREBRIEF = (" With kind='proposal', ALSO fill brief_markdown with the complete execution brief you would give "
            "Claude Code if the user approves this proposal unchanged (same rules as a final brief: goal, scope, "
            "decisions, file/area targets, attachment [index] use, specialist steps, acceptance criteria, "
            "verification; no conversational filler; do not restate the original request) and fill specialists.")


def phase_instructions(phase: str, prebrief: bool = True) -> str:
    return PHASE_INSTRUCTIONS[phase].replace("{prebrief}", PREBRIEF if prebrief else "")


def _planner_prompt(phase: str, request: dict, manifest_text: str, prebrief: bool = True) -> str:
    transcript = "\n\n".join(f"### {t['role'].upper()}\n{t['content']}" for t in request["planning_transcript"])
    from hmem import agents as agent_set
    writing = ("\n- Writing steps (docs, notes, reports, write-ups) in the brief: tag them \"(writing: cheaper model)\"; "
               "the executor hands those to Sonnet/Haiku or GPT Terra/Luna." if agent_set.writing_model_enabled() else "")
    return (
        f"{PLANNER_ROLE}{writing}\n\n{phase_instructions(phase, prebrief)}\n\n"
        f"PROJECT: {request.get('project') or '(none — not code-bound or not yet chosen)'}\n"
        + (f"ALSO IN THIS WORKSPACE: {', '.join(request.get('extra_dirs') or [])}\n" if request.get('extra_dirs') else "")
        + "\n"
        f"ORIGINAL USER REQUEST (verbatim):\n{request['original_prompt']}\n\n"
        f"{manifest_text}\n\n"
        f"CONVERSATION SO FAR:\n{transcript or '(none)'}\n"
    )


def _json_lines(on_event):
    """stdout line -> parsed JSON event -> on_event (ignores non-JSON lines)."""
    def on_line(line):
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return
        if isinstance(ev, dict):
            on_event(ev)
    return on_line


def planner_config(cfg: dict) -> dict:
    """router.yaml's planner, moved to the other CLI when its own agent is switched off: a Claude-only
    install plans with Claude, a Codex-only one with Codex (planner.claude_model / planner.codex_model)."""
    from .common import agents
    pcfg = dict(cfg.get("planner", {}) or {})
    on = agents().enabled()
    if str(pcfg.get("model") or "").lower() == "auto" or str(pcfg.get("provider") or "").lower() == "auto":
        pick = best_planner(on)
        if pick:
            return {**pcfg, **pick}
        pcfg.update(provider="codex-cli" if "codex" in on else "claude-cli", model=None)
    if pcfg.get("provider", "codex-cli") == "codex-cli" and "codex" not in on:
        pcfg.update(provider="claude-cli", model=pcfg.get("claude_model") or None)
    elif pcfg.get("provider") == "claude-cli" and "claude" not in on:
        pcfg.update(provider="codex-cli", model=pcfg.get("codex_model") or "gpt-sol-latest")
    # router.yaml: "astra-latest" (any family) runs that family's newest model; a full id pins that version
    from . import model_latest
    if pcfg.get("model"):
        new = model_latest.resolve(model_latest.canonical(str(pcfg["model"])))
        if new != pcfg["model"]:
            pcfg.update(model=new, label=model_latest.display_name(new) if model_latest.parse(new) else new)
    return pcfg


def takeover_model(cfg: dict, peer: str | None = None) -> str:
    """The GPT model a takeover runs (Claude is out): router.yaml takeover.model (your explicit choice), else the
    Claude model's GPT peer, else Sol. The peer is automatic, so Astra steps down to Sol unless model_guard allows it."""
    from . import model_value
    return ((cfg.get("takeover", {}) or {}).get("model") or model_value.tame(peer, cfg) or "gpt-sol-latest")


def subagent_env(model: str | None, cfg: dict | None = None) -> dict:
    """A Claude worker on Fable: its own subagents run on Opus (model_guard.frontier_subagents: false), so one
    request does not fan out into several Fable runs."""
    from . import executor_choice, model_value
    g = model_value.guard(cfg)
    if not model_value.is_frontier(executor_choice.run_model(model)) or g.get("frontier_subagents") or g.get("auto_frontier"):
        return {}
    return {"CLAUDE_CODE_SUBAGENT_MODEL": executor_choice.run_model("claude-opus-latest") or "opus"}


def frontier_env(cfg: dict | None, folder: Path | None) -> dict:
    """What bin/frontier-gate needs: where the user's own words are, or that router.yaml allows frontier models."""
    from . import model_value
    return {"TABBIE_REQUEST_DIR": str(folder or ""),
            "TABBIE_FRONTIER_OK": "all" if model_value.guard(cfg).get("auto_frontier") else ""}


PLANNER_CLI = {"anthropic": "claude-cli", "openai": "codex-cli"}
AGENT_PROVIDER = {"claude": "anthropic", "codex": "openai"}


def best_planner(on: list[str], only: str | None = None) -> dict | None:
    """planner.model: auto. The best-value top-tier model on the signed-in agents (model_value), as planner
    settings {provider, model, label}; `only` limits it to one agent (claude / codex). None when nothing runs."""
    from . import executor_choice, model_value
    provs = [AGENT_PROVIDER[a] for a in ("claude", "codex") if a in on and (not only or a == only)]
    catalog = {p: {"models": executor_choice._models(p)} for p in provs}
    try:
        usable = {"openai": codex_models()}
    except Exception:
        usable = {}
    pick = model_value.best(model_value.candidates(provs, catalog, usable), model_value.need_for("plan"),
                            allow_frontier=bool(model_value.guard().get("auto_frontier")))
    if not pick:
        return None
    from . import model_latest
    runs = pick["runs"]
    return {"provider": PLANNER_CLI[pick["provider"]], "model": runs,
            "label": model_latest.display_name(runs) if model_latest.parse(runs) else runs, "auto": True}


def run_planner(phase: str, request: dict, manifest_text: str, images: list[str], cfg: dict,
                work_dir: Path, on_event=None) -> PlanResult:
    pcfg = planner_config(cfg)
    provider = pcfg.get("provider", "codex-cli")
    model = pcfg.get("model")
    timeout = int(pcfg.get("timeout_seconds", 900))
    prompt = _planner_prompt(phase, request, manifest_text,
                             prebrief=str(pcfg.get("finalize", "auto")).lower() != "always")
    cwd = request.get("project") or str(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    if provider == "codex-cli":
        ok, why = codex_auth()
        if not ok:
            return PlanResult(False, None, provider, model, f"planner auth check failed: {why}")
        available = codex_models()
        if model not in available:
            return PlanResult(False, None, provider, model,
                              f"planner model '{model}' is not exposed to this Codex login "
                              f"(available: {', '.join(available) or 'none'}). Not substituting another model.")
        schema_file = work_dir / "plan.schema.json"
        schema_file.write_text(json.dumps(PLAN_SCHEMA), encoding="utf-8")
        out_file = work_dir / f"plan-{phase}-{int(time.time())}.json"
        cmd = ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "-m", model, "-s", "read-only", "-C", cwd,
               "--output-schema", str(schema_file), "-o", str(out_file),
               "-c", f'model_reasoning_effort="{pcfg.get("reasoning_effort", "high")}"']
        if on_event:
            cmd.append("--json")
        for img in images:
            cmd += ["-i", img]
        cmd.append("-")
        if on_event:
            code, out, err = _run_stream(cmd, cwd=cwd, env=_clean_env(_OPENAI_BILLING_VARS), timeout=timeout,
                                         stdin=prompt, on_line=_json_lines(on_event))
        else:
            code, out, err = _run(cmd, cwd=cwd, env=_clean_env(_OPENAI_BILLING_VARS), timeout=timeout, stdin=prompt)
        raw = out_file.read_text(encoding="utf-8") if out_file.exists() else ""
        if code != 0 or not raw:
            return PlanResult(False, None, provider, model, f"codex exec exit {code}: {err[-600:]}", raw)
        try:
            return PlanResult(True, json.loads(raw), provider, model, raw=raw)
        except json.JSONDecodeError as exc:
            return PlanResult(False, None, provider, model, f"planner returned invalid JSON: {exc}", raw)

    if provider == "claude-cli":
        ok, why = claude_auth()
        if not ok:
            return PlanResult(False, None, provider, model, f"planner auth check failed: {why}")
        # Never resumed: --no-session-persistence keeps it out of the WebUI's Claude Code session list.
        cmd = ["claude", "-p", "--output-format", "json", "--permission-mode", "plan", "--no-session-persistence",
               "--json-schema", json.dumps(PLAN_SCHEMA)]
        if model:
            cmd += ["--model", model]
        code, out, err = _run(cmd, cwd=cwd, env=_clean_env(_ANTHROPIC_BILLING_VARS), timeout=timeout,
                              stdin=prompt + "\n(Images, if any, are at the listed paths — read them.)")
        try:
            env = json.loads(out)
            data = env.get("structured_output") or json.loads(env.get("result", ""))
            return PlanResult(True, data, provider, model or env.get("model", "claude default"), raw=out)
        except Exception as exc:
            return PlanResult(False, None, provider, model, f"claude planner failed ({code}): {exc} {err[-400:]}", out)

    return PlanResult(False, None, provider, model, f"unknown planner provider '{provider}'")


# --- executor -------------------------------------------------------------------------------

WORKER_RULES = """You are the execution worker of the user's command centre (dispatched by Hermes).
- Do the job directly. No planning ceremony for small tasks.
- Original attachments are listed with absolute paths. Open the ORIGINAL files (Read handles
  images and PDFs). Derived files are supplementary only. Never modify originals.
- This machine is an 8 GB M1: use at most {max_subagents} parallel subagents and only when they
  clearly help; never spawn agents for trivial edits. Reuse an already-running dev server instead of
  starting another (bind any you start to 127.0.0.1); stop any server/browser you started before finishing.
- If Docker (or the VM behind it: Colima, Docker Desktop, OrbStack...) is not running, the user stopped
  it on purpose. Never start it yourself (`colima start`, `supabase start`, anything that boots it): if
  the job needs it, stop and ask with a hermes-question first (say why and roughly how long it will
  run; options e.g. "Start Docker now" / "Skip the local tests" / "Wait, I'll say when"). If it is
  already running, use it, and leave it running when you finish.
- A short or vague request still gets a complete, high-quality result: infer the most sensible
  reading from the project and conversation, do it fully, and name the assumption in one Note line.
- Specialist tools: Higgsfield via the `higgsfield` CLI / higgsfield-* skills (subscription);
  ElevenLabs via its CLI (`elevenlabs`, OAuth) when audio is needed. Only send an external service
  the specific attachments its job needs. Do not generate paid assets the task did not ask for.
- Subagents get only the context their task needs (relevant requirement, decisions, files,
  acceptance criteria), never the whole conversation.
- GPT Astra and Claude Fable run only when the user asks for them by name. If you start `codex exec` yourself,
  always name a Sol model (`-m gpt-<version>-sol`): with no -m, Codex may run Astra. Never `--model fable`.
- A usage limit never means waiting. If Sol / Codex is at its limit, give that part (a review too) to a
  separate, fresh Opus subagent straight away; if Claude is, use Sol. This holds when the user named the
  model for the job ("get Sol to review"): its equivalent does it, and a Note line says which model did.
  A reviewer stand-in gets the brief and the diff, not your conclusions. Never sleep, poll or schedule
  anything until a reset unless BOTH are at their limits, and then finish everything else first.
- Your run ends when your final message is written. Never end with work still running in the
  background ("I'll check once they report back"): wait for every background subagent and command,
  check their results, then write the final message.
- Reference files/paths instead of pasting large unchanged content. Do not re-read or re-send
  attachments you already have.
- Be exhaustive in execution, minimal in words. Before each major step, write ONE short status line
  (max 12 words, e.g. "Rendering preview frames to check the chart."); the user sees these live.
  No other narration.
- To show the user an image (a UI screenshot, comparison sheet, render), save it in the project or
  the IMAGES FOR THE USER folder given below, and write a line `ATTACH: /absolute/path.png` (png,
  jpg, webp or gif), during the work or in your final message. It appears in the chat straight
  away. Images saved anywhere else are NOT shown. Only images the user should see.
  Any other file for the user (a PDF report, a .md/.txt/.csv, a zip, a build) works the same way:
  `ATTACH: /absolute/path.pdf` in your final message; it shows as a file card they can open (readable
  types view in the browser) and download. Never attach secrets or key files.
- Show, don't just tell. The chat renders these inline, exactly where you put them in your final
  message. Use them on your own judgement whenever they fit; the user should never have to ask:
  - An `ATTACH:` line for a picture in the final message renders it right there, mid-answer: the
    logo or icon a colour came from, the screen you're describing, a render, a before/after.
  - Hex colours (#FDBB1B) automatically show a colour chip; just write the hex.
  - Numbers worth comparing or a trend: a fenced ```chart block holding JSON, drawn as a chart:
    {{"type": "bar|line|area|pie|donut", "title": "…", "labels": ["…"], "series": [{{"name": "…",
    "data": [1, 2]}}], "unit": "%", "prefix": "£", "stacked": false}}. Flows and structure: ```mermaid.
  - Several pictures in a row (ATTACH lines one after another) show as one gallery.
  - If a relevant picture exists (in the project, or one you made or downloaded), ATTACH it. If the
    answer has numbers worth comparing (3+ values) or a trend, add a chart.
  - Facts from the web: ALWAYS cite every source you used, where you state the fact, as a markdown link with the site's short name,
    e.g. "[BBC](https://…)", right after the sentence. Each shows as a source chip and they gather
    into a Sources panel under the answer, so don't add a separate Sources list.
  - A YouTube link alone on its own line plays in the chat as a video card.
  - ALWAYS end the final message with a ```tabbie-followups block: 2-3 short next steps or questions
    the user might want, one per line, written as the user would say them (e.g. "Make the chart
    monthly", "Commit and push"). They show as tappable suggestions. Never skip it.
  - Never use em dashes (the long dash). Use a comma, colon, full stop or brackets instead.
- Secrets (API keys, tokens) live in the user's 1Password secret store, never in files. Whenever a task needs
  one, ALWAYS check the store FIRST, before asking the user anything about it: run
  `~/hermes/bin/with-secrets --list` (variable names only, e.g. RESEND_API_KEY). If the one you need is listed,
  use it: run the command through `~/hermes/bin/with-secrets --only NAME -- <command>` (or `-- <command>` for
  all). Only if --list fails (no secret store set up) or the key isn't listed, ask the user: to add it in
  Settings → Accounts → Secrets (or set up 1Password there first). NEVER print, echo, log, write to a file or
  commit a secret value; never run `op read`, `op item get`, `env`, `printenv` or read .env files or the Keychain.
- Verify your work (tests/build/typecheck/visual check as appropriate) before reporting.
- Final message, short bullets only:
    Done: <what changed>
    Verified: <tests/build/status>
    Note: <only if something important remains; name any specialist used, e.g. "Used Higgsfield: hero video">
  On failure: Problem / Cause / Required action. If nothing to add beyond success: "Done."
  A question or a request for information is answered in full in the final message (the answer
  itself, not "Done.").
  Never claim success you did not verify.
  Every final message, whatever its shape (even "Done."), ends with the ```tabbie-followups block.
""" + QUESTION_RULES.replace("{", "{{").replace("}", "}}")


STEP_COMMIT_RULES = """SMALL COMMITS (on unless this request says otherwise, e.g. "don't commit" or "one commit"):
- In a git repo, commit each self-contained working step as soon as it works (one logical change per
  commit), not one big commit at the end. Stage only the files that step changed (`git add <paths>`,
  never `git add -A` or `git add .`), so the user's own uncommitted edits stay out.
- Message: what changed and why, in plain words. Follow the project's commit conventions if it has them.
- Keep the change small: touch only the files the task needs. No drive-by refactors, renames or
  reformatting. If it really needs many files, say why in one Note line.
- Never push, amend, rebase, reset or force anything unless asked. Not a git repo, or mid-merge/rebase:
  don't commit, and say so in one Note line.
"""

UAT_RULES = """TEST BEFORE DONE (on unless this request says otherwise, e.g. "skip tests"):
- Any job that changes code: before your final message, write acceptance tests for what you changed,
  from the user's point of view (the project's own test framework; for UI, drive the real app in a
  browser), and run them with the project's existing tests. Fix and re-run until they pass. With small
  commits on, the tests go in with the step they cover.
- Verified: name what you ran and the result. A check that can't run here is reported as not run,
  never as passed.
- Jobs that change no code (questions, docs, images) skip this.
"""


WRITING_RULES = {
    "claude": """CHEAPER MODEL FOR WRITING (on unless this request names a model):
- Writing that is a self-contained part of a bigger job (a report, README, doc, notes, summary, email, release
  notes, a write-up of what you found) goes to a subagent (Agent tool) with model "sonnet", or "haiku" for short
  notes and summaries. Brief it with the facts, findings and file paths it needs and where to save the result;
  check what it returns. Code, analysis and decisions stay with you.
- Skip this for a few lines you can write inline, or when the writing needs reasoning only you have done.
""",
    "codex": """CHEAPER MODEL FOR WRITING (on unless this request names a model):
- Writing that is a self-contained part of a bigger job (a report, README, doc, notes, summary, email, release
  notes, a write-up of what you found) goes to a spawn_agent with model "gpt-6.1-terra", or "gpt-6-luna" for
  short notes and summaries (the user has asked for this, so set the model field; if that model isn't offered,
  write it yourself). Brief it with the facts, findings and file paths it needs and where to save the result;
  check what it returns. Code, analysis and decisions stay with you.
- Skip this for a few lines you can write inline, or when the writing needs reasoning only you have done.
""",
}


DYNAMIC_RULES = """DYNAMIC AGENTS — your judgement:
- You choose how to do this job: alone, with your own subagents ({own_subagents}), or by handing a
  self-contained part to {other} through the `delegate` tool (MCP server "tabbie"). None of these is
  the default.
- Hand off only where you judge {other} will clearly do that part better, or where an independent
  implementation or review helps. Never for trivial steps, the whole request, or to avoid work.
- Brief it like a colleague who has seen nothing: goal, acceptance criteria, decisions already made,
  file paths, what to return. (It is given the user's original request and the project folders.)
- mode="write" only for files you will not touch until it returns; otherwise mode="read".
- Check its result; you own the final answer. Name a hand-off in one Note line.
- At {other}'s limit the tool runs the part on a fresh agent of your own kind by itself and says so. If it
  still says unavailable or busy, do that part yourself and add one Note line. Never wait for a reset.
{extra}"""

_DYN = {
    "claude": {"own_subagents": "Agent/Task", "other": "Codex (OpenAI GPT)", "extra": ""},
    "codex": {"own_subagents": "spawn_agent", "other": "Claude Code (Anthropic Claude)",
              "extra": f"- Before spawn_agent, run `{worker_profile.gate_command('codex')}`; if it exits 2, work inline instead.\n"},
}


def worker_rules(provider: str = "claude", *, dynamic: bool = False, max_subagents=2,
                 hints: list[str] | None = None, step_commits: bool | None = None, uat: bool | None = None,
                 writing: bool | None = None) -> str:
    """The worker system rules. A few static variants per provider (dynamic, small commits, test before
    done: each on/off) keep the prompt prefix byte-identical across requests, so it caches.
    hints: router.yaml dynamic_agents.hints. step_commits/uat/writing: None = the agents.yaml setting."""
    from hmem import agents as agent_set
    base = WORKER_RULES.format(max_subagents=max_subagents)
    if agent_set.step_commits_enabled() if step_commits is None else step_commits:
        base += "\n" + STEP_COMMIT_RULES
    if agent_set.uat_enabled() if uat is None else uat:
        base += "\n" + UAT_RULES
    if agent_set.writing_model_enabled() if writing is None else writing:
        base += "\n" + WRITING_RULES["codex" if provider == "codex" else "claude"]
    if not dynamic:
        return base
    extra = "".join(f"- Hint: {str(h).strip()}\n" for h in (hints or []) if str(h).strip())
    d = dict(_DYN["codex" if provider == "codex" else "claude"])
    d["extra"] += extra
    return base + "\n" + DYNAMIC_RULES.format(**d)


def tabbie_apps() -> dict:
    """Tabbie's connected apps for one worker run (mcp_apps.worker_mcp); empty if anything goes wrong."""
    try:
        from . import mcp_apps
        return mcp_apps.worker_mcp()
    except Exception as exc:
        sys.stderr.write(f"tabbie apps: {type(exc).__name__}\n")
        return {"env": {}, "claude": {}, "codex": [], "apps": []}


CODEX_APP_DOWN = "required MCP servers failed to initialize"


def codex_app_args(apps: dict, wait: bool = True) -> list[str]:
    """Codex -c args for Tabbie's apps. wait: Codex holds the turn until every app has started (without it a
    slow app is left out of the turn and GPT runs say they have no such tools). If an app is down that
    fails the run (CODEX_APP_DOWN in stderr): run again with wait=False so the other apps still work."""
    return [*(apps.get("codex") or []), *((apps.get("codex_wait") or []) if wait else [])]


def apps_prompt(prompt: str, apps: dict) -> str:
    """The task plus Tabbie's apps note (connected ones, @tags); the task unchanged if anything goes wrong."""
    try:
        from . import mcp_apps
        return mcp_apps.prompt_note(prompt, apps.get("apps") or [])
    except Exception as exc:
        sys.stderr.write(f"tabbie apps note: {type(exc).__name__}\n")
        return prompt


DELEGATE_SERVER = Path(__file__).resolve().parent / "delegate_mcp.py"
DELEGATE_TIMEOUT_S = 7 * 86400  # hand-offs have no practical limit (Node timers overflow past ~24.8 days in ms)


def delegate_server_spec(env: dict) -> dict:
    """The `tabbie` stdio MCP server (delegate_mcp.py), run by this same Python."""
    import sys
    return {"type": "stdio", "command": sys.executable, "args": [str(DELEGATE_SERVER)], "env": dict(env)}


def codex_mcp_overrides(env: dict) -> list[str]:
    """`codex exec -c` overrides that attach the same `tabbie` server to a Codex worker."""
    import sys
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(Path.home()), **env}  # it runs claude/codex itself
    toml_env = "{" + ", ".join(f"{k} = {json.dumps(str(v))}" for k, v in sorted(env.items())) + "}"
    return ["-c", f"mcp_servers.tabbie.command={json.dumps(sys.executable)}",
            "-c", f"mcp_servers.tabbie.args={json.dumps([str(DELEGATE_SERVER)])}",
            "-c", f"mcp_servers.tabbie.env={toml_env}",
            "-c", f"mcp_servers.tabbie.tool_timeout_sec={DELEGATE_TIMEOUT_S}",
            "-c", "mcp_servers.tabbie.startup_timeout_sec=30"]


def delegate_env(*, request_dir: Path | str, parent_agent: str, parent: str, cwd: str, add_dirs: list[str],
                 model: str | None, effort: str | None, session_id: str = "") -> dict:
    """What the delegate server needs to know about the run that may hand work off."""
    return {"TABBIE_REQUEST_DIR": str(request_dir), "TABBIE_PARENT_AGENT": parent_agent,
            "TABBIE_DELEGATE_FROM": parent, "TABBIE_CWD": cwd, "TABBIE_ADD_DIRS": json.dumps(list(add_dirs)),
            "TABBIE_PARENT_MODEL": model or "", "TABBIE_PARENT_EFFORT": effort or "",
            "TABBIE_SESSION_ID": session_id, "COMMAND_CENTRE_HOME": str(Path(__file__).resolve().parents[2])}


class WorkerSlot:
    """File-lock concurrency shared by every Hermes process on this machine: one job at a time per
    conversation (its own queue), and at most `max_parallel` jobs across all conversations."""

    def __init__(self, max_parallel: int, wait_seconds: int, session_key: str | None = None):
        self.max = max(1, int(max_parallel))
        self.wait = wait_seconds
        self.key = "".join(c if c.isalnum() else "-" for c in (session_key or ""))[:80]
        self.fh = self.session_fh = None

    def _take(self, path: Path, deadline: float | None):
        while True:
            fh = open(path, "w", encoding="utf-8")
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fh
            except BlockingIOError:
                fh.close()
            if deadline is not None and time.time() > deadline:
                return None
            time.sleep(3)

    def __enter__(self):
        LOCKS_DIR.mkdir(parents=True, exist_ok=True)
        if self.key:  # this conversation's own queue: however long its earlier job takes (the lock goes with
            # that process, so a crashed one never holds it)
            self.session_fh = self._take(LOCKS_DIR / f"claude-session-{self.key}.lock", None)
        deadline = time.time() + self.wait
        while True:  # machine-wide cap
            for i in range(self.max):
                fh = open(LOCKS_DIR / f"claude-worker-{i}.lock", "w", encoding="utf-8")
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.fh = fh
                    return self
                except BlockingIOError:
                    fh.close()
            if time.time() > deadline:
                self.__exit__()
                raise TimeoutError(f"all {self.max} Claude worker slots busy")
            time.sleep(3)

    @staticmethod
    def all_busy(max_parallel: int, session_key: str | None = None) -> bool:
        """True when every machine-wide Claude slot is held by OTHER conversations right now (no waiting).
        A conversation whose own earlier job is running is not "busy" here: it queues behind itself."""
        LOCKS_DIR.mkdir(parents=True, exist_ok=True)
        key = "".join(c if c.isalnum() else "-" for c in (session_key or ""))[:80]
        if key:
            fh = open(LOCKS_DIR / f"claude-session-{key}.lock", "w", encoding="utf-8")
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fh, fcntl.LOCK_UN)
            except BlockingIOError:
                return False
            finally:
                fh.close()
        for i in range(max(1, int(max_parallel))):
            fh = open(LOCKS_DIR / f"claude-worker-{i}.lock", "w", encoding="utf-8")
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fh, fcntl.LOCK_UN)
                return False
            except BlockingIOError:
                pass
            finally:
                fh.close()
        return True

    def __exit__(self, *exc):
        for fh in (self.fh, self.session_fh):
            if fh:
                fcntl.flock(fh, fcntl.LOCK_UN)
                fh.close()
        self.fh = self.session_fh = None


def build_claude_cmd(ecfg: dict, *, add_dirs: list[str], resume_session: str | None, stream: bool,
                     model: str | None = None, effort: str | None = None, live: bool = False,
                     profile: str | None = None, mcp_config: str | None = None, dynamic: bool = False,
                     extra_disallowed: list[str] | None = None) -> list[str]:
    """`claude -p` argv. model/effort (the conversation's picker choice) win over executor.model.
    live: the prompt (and later chat messages) arrive as stream-json on stdin (LiveInput).
    profile: lean | full (default executor.worker_profile, else full = the user's whole ~/.claude).
    mcp_config: lean only, the --mcp-config file (empty, or the `tabbie` delegate server).
    dynamic: the worker rules include the hand-off rules (only when the delegate server is attached)."""
    from .executor_choice import claude_args
    profile = (profile or str(ecfg.get("worker_profile", "full"))).lower()
    # partial messages: the reply's text arrives as it's written, so the chat can type it out live
    fmt = ["stream-json", "--verbose", "--include-partial-messages"] if stream else ["json"]
    cmd = ["claude", "-p", "--output-format", *fmt, *(["--input-format", "stream-json"] if live and stream else []),
           "--permission-mode", str(ecfg.get("permission_mode", "auto")),
           "--append-system-prompt", worker_rules("claude", dynamic=dynamic, max_subagents=ecfg.get("max_subagents", 2),
                                                   hints=ecfg.get("_dynamic_hints"))]
    lean_tools: list[str] = []
    if profile == "lean":
        from . import worker_profile
        files = worker_profile.ensure(ecfg)
        cmd += ["--setting-sources", "project,local", "--settings", files["settings"], "--strict-mcp-config",
                "--mcp-config", mcp_config or worker_profile.mcp_config(worker_profile.WORKER_DIR / "mcp-empty.json"),
                "--exclude-dynamic-system-prompt-sections"]
        if files.get("plugin_dir"):
            cmd += ["--plugin-dir", files["plugin_dir"]]
        lean_tools = list(worker_profile.LEAN_DISALLOWED)
    else:
        from . import worker_profile
        cmd += ["--settings", worker_profile.gate_settings()]
        if mcp_config:  # full profile: Tabbie's apps on top of the user's own MCP setup
            cmd += ["--mcp-config", mcp_config]
    # Shared memory changes only through hmem proposals; file tools can't edit the store directly (Bash
    # edits are caught by hmem's integrity check: uncommitted memory files are ignored).
    cmd += ["--disallowedTools", *[f"{t}(~/hermes/memory/**)" for t in ("Edit", "Write", "MultiEdit", "NotebookEdit")],
            "Read(~/.hermes/webui/sidecar-auth/**)",  # sidecar token: a worker must not drive the Projects API
            *lean_tools, *(extra_disallowed or [])]
    for d in add_dirs:
        cmd += ["--add-dir", d]
    cmd += claude_args(model or (str(ecfg["model"]) if ecfg.get("model") else None), effort)
    if resume_session:
        cmd += ["--resume", resume_session]
    return cmd


STOP_MARKER = "stopped_by_user"  # written by the sidecar's POST /worker/stop (Agents block Stop button)
_STOP_CODES = procutil.STOP_CODES


def _user_stopped(folder: Path | None, code: int) -> bool:
    return bool(folder) and code in _STOP_CODES and (Path(folder) / STOP_MARKER).exists()


def _clear_stop(folder: Path | None) -> None:
    if folder:
        (Path(folder) / STOP_MARKER).unlink(missing_ok=True)  # an old Stop never labels a later run


def _stream_session_id(out: str) -> str | None:
    """The Claude session id from a stream that was cut off before its result (init/assistant events)."""
    for line in out.splitlines():
        if '"session_id"' in line:
            try:
                sid = json.loads(line).get("session_id")
            except json.JSONDecodeError:
                continue
            if sid:
                return sid
    return None


def run_claude(prompt: str, *, cwd: str, add_dirs: list[str], cfg: dict, resume_session: str | None,
               on_progress=None, session_key: str | None = None, on_event=None,
               model: str | None = None, effort: str | None = None, inbox: Path | None = None,
               profile: str | None = None, delegate: dict | None = None, timings: dict | None = None,
               endpoint: str | None = None) -> dict:
    """Run Claude Code headless. endpoint: a linked model provider (model_providers id) to point Claude
    Code at instead of the Claude subscription (its key goes in the environment only). With on_progress, streams (stream-json) and calls on_progress(line)
    for each step (thinking, text, tool calls, errors) as it happens. With inbox (the request
    folder), the user's chat messages reach Claude while it works (LiveInput).
    profile: lean | full (see worker_profile). delegate: delegate_env() when dynamic agents are allowed:
    the `tabbie` delegate server is attached and the hand-off rules are added (lean profile only).
    timings: filled with phase timestamps (slot, spawn, init, first_reply, done)."""
    ecfg = cfg.get("executor", {}) or {}
    timings = timings if timings is not None else {}
    endpoint_env: dict = {}
    if endpoint:
        from . import model_providers
        try:
            endpoint_env = model_providers.claude_env(endpoint, model or "")
        except Exception as exc:
            return {"ok": False, "error": str(exc), "billing": None}
        if not shutil.which("claude"):
            return {"ok": False, "error": "claude CLI not found on PATH", "billing": None}
        why = model_providers.billing_text(endpoint)
    else:
        ok, why = claude_auth()
        if not ok:
            return {"ok": False, "error": f"Claude auth check failed: {why}", "billing": None}
    if on_event and not on_progress:
        on_progress = lambda _t: None  # noqa: E731 - events need the stream format
    live = LiveInput(inbox) if (inbox and on_progress) else None
    profile = (profile or str(ecfg.get("worker_profile", "full"))).lower()
    mcp_file = None
    apps = tabbie_apps()  # the apps connected in Tabbie (Connections), whatever the worker
    prompt = apps_prompt(prompt, apps)
    if inbox:  # what the worker is actually sent (apps note included), next to the request
        try:
            (Path(inbox) / "worker_prompt.md").write_text(prompt, encoding="utf-8")
        except OSError:
            pass
    servers = dict(apps["claude"])
    if delegate and profile == "lean":
        servers["tabbie"] = delegate_server_spec(delegate)
    if profile == "lean" or servers:
        from . import worker_profile
        name = f"mcp-{Path(inbox).name}.json" if inbox else f"mcp-{os.getpid()}-{int(time.time())}.json"
        mcp_file = worker_profile.mcp_config(worker_profile.WORKER_DIR / name, servers)
    cmd = build_claude_cmd(ecfg, add_dirs=add_dirs, resume_session=resume_session, stream=bool(on_progress),
                           model=model, effort=effort, live=bool(live), profile=profile, mcp_config=mcp_file,
                           dynamic=bool(delegate and profile == "lean"))
    started = time.time()
    timings.setdefault("run_start", started)
    _clear_stop(inbox)
    try:
        with WorkerSlot(ecfg.get("max_parallel", 1), int(ecfg.get("queue_wait_seconds", 1800)), session_key):
            timings["slot"] = time.time()
            run_env, run_timeout = _clean_env(_ANTHROPIC_BILLING_VARS), run_limit(ecfg)
            run_env["TABBIE_WORKER_MODEL"] = model or str(ecfg.get("model") or "")
            run_env.update(frontier_env(cfg, inbox))
            if not endpoint:
                run_env.update(subagent_env(model or ecfg.get("model")))
            run_env.update(endpoint_env)
            run_env.update(apps["env"])
            if delegate:
                run_env["MCP_TOOL_TIMEOUT"] = str(DELEGATE_TIMEOUT_S * 1000)  # a hand-off may run long
            if on_progress:
                import threading
                last = {"at": time.time(), "step": "the task"}
                stop = threading.Event()

                def on_line(line):
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        return
                    if ev.get("type") == "system" and ev.get("subtype") == "init":
                        timings.setdefault("init", time.time())
                        bad = [f"{m.get('name')}:{m.get('status')}" for m in ev.get("mcp_servers") or []
                               if isinstance(m, dict) and m.get("status") not in ("connected", None)]
                        slow = timings["init"] - timings.get("spawn", timings["init"])
                        if bad or slow > 15:  # which MCP server held up (or failed) the start
                            sys.stderr.write(f"claude init {slow:.1f}s; mcp not connected: {', '.join(bad) or 'none'}\n")
                    elif ev.get("type") == "assistant":
                        timings.setdefault("first_reply", time.time())
                    if on_event:
                        try:
                            on_event(ev)
                        except Exception:
                            pass  # agent tracking must never fail the run
                    msg = describe_claude_event(ev)
                    if msg:
                        last["at"], last["step"] = time.time(), msg.splitlines()[-1]
                        on_progress(msg)

                def heartbeat():  # sign of life when a step runs long with no new output
                    while not stop.wait(15):
                        if time.time() - last["at"] >= 60:
                            last["at"] = time.time()
                            on_progress(f"Still working: {_short(last['step'], 100)}")
                threading.Thread(target=heartbeat, daemon=True).start()
                try:
                    code, out, err = _run_stream(cmd, cwd=cwd, env=run_env, timeout=run_timeout, stdin=prompt,
                                                 on_line=on_line, live=live,
                                                 on_start=lambda _p: timings.setdefault("spawn", time.time()))
                finally:
                    stop.set()
            else:
                timings["spawn"] = time.time()
                code, out, err = _run(cmd, cwd=cwd, env=run_env, timeout=run_timeout, stdin=prompt)
            timings["done"] = time.time()
    except TimeoutError as exc:
        return {"ok": False, "error": str(exc), "billing": why}
    finally:
        if mcp_file:
            Path(mcp_file).unlink(missing_ok=True)
    if _user_stopped(inbox, code):
        return {"ok": False, "error": "stopped by you", "stopped_by_user": True, "result": "",
                "session_id": _stream_session_id(out) or resume_session, "billing": why,
                "duration_s": round(time.time() - started, 1),
                "live_messages": [m["text"] for m in live.delivered] if live else []}
    env = None
    for line in reversed(out.strip().splitlines()):  # json: one object; stream-json: last is the result
        try:
            ev = json.loads(line) if on_progress else json.loads(out)
        except json.JSONDecodeError:
            continue
        if not on_progress or ev.get("type") == "result":
            env = ev
            break
    if env is None:
        return {"ok": False, "error": f"claude exit {code}: {(err or out)[-800:]}", "billing": why}
    return {
        "ok": code == 0 and not env.get("is_error"),
        "result": env.get("result", ""),
        "session_id": env.get("session_id"),
        "num_turns": env.get("num_turns"),
        "duration_s": round(time.time() - started, 1),
        "error": None if code == 0 and not env.get("is_error") else (env.get("result") or err[-800:]),
        "billing": why,
        "permission_denials": env.get("permission_denials") or [],
        "live_messages": [m["text"] for m in live.delivered] if live else [],
        "profile": profile,
        "usage": env.get("usage") or {},
    }


# --- usage limits + Astra takeover executor --------------------------------------------------

import re as _re

_LIMIT_RX = _re.compile(r"usage limit|limit reached|hit your (usage )?limit|rate[_ ]limit|"
                        r"out of (extra )?usage|5-hour limit|weekly limit|quota exceeded", _re.I)


def usage_limit_info(res: dict) -> str | None:
    """If a Claude run failed on a subscription usage limit, return the limit message (incl. reset time)."""
    if res.get("ok"):
        return None
    text = f"{res.get('error') or ''} {res.get('result') or ''}"
    m = _LIMIT_RX.search(text)
    return text.strip()[:300] if m else None


def claude_transcript_tail(cwd: str, session_id: str | None, max_chars: int = 8000) -> str:
    """Compact tail of a Claude Code session: assistant text + tool calls, newest last."""
    if not session_id:
        return ""
    enc = _re.sub(r"[^A-Za-z0-9]", "-", str(Path(cwd).resolve()))
    f = Path.home() / ".claude" / "projects" / enc / f"{session_id}.jsonl"
    if not f.exists():
        return ""
    lines = []
    for raw in f.read_text(errors="replace", encoding="utf-8").splitlines()[-300:]:
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            continue
        msg = ev.get("message") or {}
        if ev.get("type") != "assistant" or not isinstance(msg.get("content"), list):
            continue
        for block in msg["content"]:
            if block.get("type") == "text" and block.get("text", "").strip():
                lines.append("CLAUDE: " + block["text"].strip()[:600])
            elif block.get("type") == "tool_use":
                inp = json.dumps(block.get("input", {}))[:200]
                lines.append(f"TOOL {block.get('name')}: {inp}")
    out = "\n".join(lines)
    return out[-max_chars:]


def git_state(cwd: str) -> str:
    try:
        st = subprocess.run(["git", "status", "--short"], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        diff = subprocess.run(["git", "diff", "--stat"], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        return (st.stdout.strip()[:3000] + "\n" + diff.stdout.strip()[:2000]).strip() or "(clean)"
    except Exception:
        return "(not a git repo)"


def build_codex_exec_cmd(*, model: str, effort: str | None, out_file: Path, cwd: str, add_dirs: list[str],
                         resume_thread: str | None = None, sandbox: str = "workspace-write", ephemeral: bool = False,
                         extra: list[str] | None = None) -> list[str]:
    """`codex exec` argv for an executor run (new thread or `exec resume`). sandbox read-only for a
    read-mode delegate; ephemeral (no saved session) for delegates; extra: e.g. codex_mcp_overrides()."""
    from .executor_choice import codex_effort_args, run_model
    model = run_model(model) or model
    common = ["--skip-git-repo-check", "--json", "-m", model, "-o", str(out_file),
              *codex_effort_args(effort), "-c", "sandbox_workspace_write.network_access=true",
              *(["--ephemeral"] if ephemeral else []), *(extra or [])]
    if resume_thread:  # `exec resume` takes no -s/-C/--add-dir: same settings via config overrides
        cmd = ["codex", "exec", "resume", resume_thread, *common, "-c", f'sandbox_mode="{sandbox}"']
        if add_dirs:
            cmd += ["-c", "sandbox_workspace_write.writable_roots=" + json.dumps(list(add_dirs))]
    else:
        cmd = ["codex", "exec", *common, "-s", sandbox, "-C", cwd]
        for d in add_dirs:
            cmd += ["--add-dir", d]
    return cmd + ["-"]


def run_astra_executor(prompt: str, *, cwd: str, add_dirs: list[str], cfg: dict, pid_file: Path,
                       on_event=None, resume_thread: str | None = None,
                       model: str | None = None, effort: str | None = None,
                       stop_marker: Path | None = None, delegate: dict | None = None,
                       timings: dict | None = None, endpoint: str | None = None) -> dict:
    """Codex executing work (ChatGPT subscription): Astra takeover when Claude is unavailable, or the
    OpenAI model the user picked for this conversation (model/effort given; effort None = Codex default).
    resume_thread continues an earlier run (e.g. after the user answered its questions)."""
    pcfg = cfg.get("planner", {}) or {}
    if not model:  # takeover: takeover.model (Sol by default, never an unasked frontier model) at the planner's effort
        model = takeover_model(cfg)
        effort = effort or pcfg.get("reasoning_effort", "medium")
    from . import executor_choice
    model = executor_choice.run_model(model) or model  # "gpt-sol-latest" -> the Sol this login runs
    launch_args, launch_env = [], {}
    if endpoint:  # a linked provider run in Codex (OpenAI API key, or a Responses API endpoint)
        from . import model_providers
        try:
            launch_args, launch_env = model_providers.codex_launch(endpoint)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "billing": None}
        if not shutil.which("codex"):
            return {"ok": False, "error": "codex CLI not found on PATH", "billing": None}
        why = model_providers.billing_text(endpoint)
    else:
        ok, why = codex_auth()
        if not ok:
            return {"ok": False, "error": f"Codex auth check failed: {why}", "billing": None}
        if model not in codex_models():
            return {"ok": False, "error": f"model '{model}' not exposed to this Codex login", "billing": why}
    apps = tabbie_apps()
    prompt = apps_prompt(prompt, apps)
    out_file = pid_file.with_suffix(".last.txt")
    out_file.unlink(missing_ok=True)
    if stop_marker:
        Path(stop_marker).unlink(missing_ok=True)
    def make_cmd(wait: bool) -> list[str]:
        return build_codex_exec_cmd(model=model, effort=effort, out_file=out_file, cwd=cwd, add_dirs=add_dirs,
                                    resume_thread=resume_thread,
                                    extra=[*launch_args, *codex_app_args(apps, wait),
                                           *(codex_mcp_overrides(delegate) if delegate else [])])
    started = time.time()
    timings = timings if timings is not None else {}
    timings.setdefault("run_start", started)
    thread = {"id": resume_thread}
    failed = {"why": ""}
    usage: dict = {}

    def on_ev(ev):
        if ev.get("type") == "thread.started":
            timings.setdefault("init", time.time())
        elif ev.get("type") == "item.completed":
            timings.setdefault("first_reply", time.time())
        if ev.get("type") == "thread.started" and ev.get("thread_id"):
            thread["id"] = ev["thread_id"]
        if ev.get("type") in ("error", "turn.failed"):  # e.g. its usage limit: on stdout, not stderr
            failed["why"] = str(ev.get("message") or (ev.get("error") or {}).get("message") or "")
        if ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
            for k, v in ev["usage"].items():  # one per turn (an answered question resumes): add them up
                if isinstance(v, (int, float)):
                    usage[k] = usage.get(k, 0) + v
        if on_event:
            try:
                on_event(ev)
            except Exception:
                pass

    def on_start(proc):
        timings.setdefault("spawn", time.time())
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(str(proc.pid), encoding="utf-8")
    try:
        for wait in (True, False):
            code, _out, err = _run_stream(make_cmd(wait), cwd=cwd,
                                          env={**_clean_env(_OPENAI_BILLING_VARS), **launch_env, **apps["env"]},
                                          timeout=run_limit(cfg.get("executor", {}) or {}),
                                          stdin=prompt, on_line=_json_lines(on_ev), on_start=on_start)
            if not (wait and code != 0 and CODEX_APP_DOWN in (err or "") and apps.get("codex_wait")):
                break
            sys.stderr.write("codex: a Tabbie app failed to start; running again without waiting for apps\n")
    finally:
        pid_file.unlink(missing_ok=True)
        timings["done"] = time.time()
    result = out_file.read_text(encoding="utf-8") if out_file.exists() else ""
    stopped = code in _STOP_CODES
    by_user = stopped and bool(stop_marker) and Path(stop_marker).exists()
    return {"ok": code == 0 and bool(result), "result": result, "thread_id": thread["id"],
            "error": ("stopped by you" if by_user else "stopped by /takeover") if stopped
            else (None if code == 0 else f"{failed['why']} {(err or '')[-800:]}".strip()),
            **({"stopped_by_user": True} if by_user else {}),
            "billing": why, "model": model, "duration_s": round(time.time() - started, 1), "usage": usage}
