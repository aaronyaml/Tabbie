"""No worker starts GPT Astra or Claude Fable unless the user asked for it.

The routing guardrails (model_value.py) cover the models Tabbie picks. A worker can also start one itself from its
shell, and `codex exec` with no -m runs Codex's own default, which is the newest Astra: "Sol" reviews ran on Astra
that way. bin/frontier-gate is a PreToolUse hook on Bash and Agent calls (worker_profile.py) that refuses:

  codex exec / codex review   on Astra, or with no model named while Codex's default is not a known non-frontier one
  claude --model fable        or ANTHROPIC_MODEL=...fable...
  Agent(model: "fable")       a subagent on Fable

A family is allowed when the chat itself runs on it (picked, or "@fable" / "@gpt-astra"), when the user's own words
in this request ask for it ("get Astra to review this", also typed while the worker runs), or when router.yaml
model_guard.auto_frontier is on. Standard library only and no package imports: it runs on every shell command.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

FRONTIER = ("astra", "fable")
NAME = {"astra": "GPT Astra", "fable": "Claude Fable"}
ROOT = Path(__file__).resolve().parents[2]

# ---- what the user asked for ---------------------------------------------------------------------------------

_ASK = re.compile(
    r"(?:@(?:gpt-)?|\b(?:use|using|with|via|by|ask|get|have|let|run|try|pick|choose|select|want|switch)\b"
    r"(?:\W+[\w'’.-]+){0,4}?\W+(?:gpt[- ]?)?(?:[\d.]+[- ])?)(astra|fable)\b"
    r"(?!\W+(?:row|picker|usage|option|icon|label|name|button|limit|text)\b)", re.I)
_NOT = re.compile(r"\b(don['’]?t|do not|never|not|no|without|stop|avoid|instead of|rather than|what|what['’]s|who|"
                  r"which|why|something|anything|nothing|if|unless)\b", re.I)
_PASTED = re.compile(r"<pasted_content.*?</pasted_content[^>]*>", re.S | re.I)


def asked_for(text: str) -> set[str]:
    """Frontier families the user's words ask for. "don't use Astra" and "what's using Astra" ask for none."""
    out: set[str] = set()
    for clause in re.split(r"[,;:!?\n]|\.\s", _PASTED.sub(" ", text or "")):
        for m in _ASK.finditer(clause):
            if not _NOT.search(clause[:m.end()]):
                out.add(m.group(1).lower())
    return out


def _user_text(folder: Path) -> str:
    """The user's own words for this request: the message, plus anything typed while the worker runs."""
    parts = []
    try:
        r = json.loads((folder / "request.json").read_text(encoding="utf-8"))
        parts += [str(r.get("raw_message") or ""), str(r.get("original_prompt") or "")]
    except (OSError, ValueError, AttributeError):
        pass
    try:
        for line in (folder / "inbox.jsonl").read_text(encoding="utf-8").splitlines():
            parts.append(str(json.loads(line).get("text") or ""))
    except (OSError, ValueError, AttributeError):
        pass
    return "\n".join(parts)


def family(model: str | None) -> str | None:
    s = str(model or "").lower()
    return next((f for f in FRONTIER if f in s), "fable" if s == "best" else None)


def allowed(env=os.environ) -> set[str]:
    if env.get("TABBIE_FRONTIER_OK") == "all":
        return set(FRONTIER)
    out = {family(env.get("TABBIE_WORKER_MODEL"))} - {None}
    if env.get("TABBIE_REQUEST_DIR"):
        out |= asked_for(_user_text(Path(env["TABBIE_REQUEST_DIR"])))
    return out


# ---- what a command would run --------------------------------------------------------------------------------

_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$", re.S | re.M)
_SKIP = {"command", "env", "nohup", "time", "exec", "rtk", "then", "do", "else", "!", "{", "builtin", "sudo", "caffeinate"}
_ASSIGN = re.compile(r"^\w+=")


def _segments(cmd: str) -> list[list[str]]:
    """Simple commands in a shell line, as word lists. Quoted text stays one word, so `grep "codex exec"` is grep."""
    cmd = _HEREDOC.sub(lambda m: m.group(3) + "\n", cmd)
    cmd = re.sub(r"\\\n", " ", cmd)
    cmd = re.sub(r"\d?>&\d|&>", " > ", cmd)
    try:
        lx = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()\n`")
        lx.whitespace, lx.commenters, lx.whitespace_split = " \t\r", "", True
        words = list(lx)
    except ValueError:  # unbalanced quotes (a comment with an apostrophe...): good enough to find the program
        words = re.findall(r"[;&|()\n`]+|[^\s;&|()`]+", cmd)
        words = [w.strip("'\"") or w for w in words]
    out, cur = [], []
    for w in words:
        if w and not w.strip(";&|()\n`"):
            out.append(cur)
            cur = []
        else:
            cur.append(w)
    return [s for s in [*out, cur] if s]


def _program(seg: list[str]) -> tuple[list[str], str, list[str]]:
    """(VAR=value words, program name, arguments) with wrappers such as `timeout 600` and `env` skipped."""
    env, i = [], 0
    while i < len(seg):
        w = seg[i]
        if _ASSIGN.match(w):
            env.append(w)
        elif w in ("timeout", "gtimeout", "nice"):
            while i + 1 < len(seg) and re.match(r"^(-.*|[\d.]+[smhd]?)$", seg[i + 1]):
                i += 1
        elif w not in _SKIP:
            return env, w.rsplit("/", 1)[-1], seg[i + 1:]
        i += 1
    return env, "", []


def _model_arg(args: list[str], program: str) -> str | None:
    got = None
    for i, a in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if a == "--model" or (a == "-m" and program == "codex"):
            got = nxt
        elif a.startswith("--model="):
            got = a[8:]
        elif program == "codex":
            if a.startswith("-m") and not a.startswith("--") and len(a) > 2:
                got = a[2:].lstrip("=")
            kv = nxt if a in ("-c", "--config") else a[9:] if a.startswith("--config=") else ""
            if re.match(r"model\s*=", kv):
                got = kv.split("=", 1)[1]
    return got.strip(" '\"") if got is not None else None


def codex_default(env=os.environ) -> str | None:
    """The top-level model in Codex's own config.toml; None = Codex picks, which means the newest Astra."""
    try:
        text = (Path(env.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml").read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"^model\s*=\s*[\"']([^\"']+)", re.split(r"^\s*\[", text, maxsplit=1, flags=re.M)[0], re.M)
    return m.group(1) if m else None


def command_families(cmd: str, env=os.environ, depth: int = 0) -> set[str]:
    """Frontier families this shell command would start."""
    out: set[str] = set()
    for seg in _segments(cmd):
        assigns, prog, args = _program(seg)
        if prog in ("bash", "sh", "zsh") and depth < 3:
            for i, a in enumerate(args[:-1]):
                if re.match(r"^-\w*c$", a):
                    out |= command_families(args[i + 1], env, depth + 1)
                    break
            continue
        if prog == "eval" and depth < 3:
            out |= command_families(" ".join(args), env, depth + 1)
            continue
        if prog not in ("codex", "claude") or {"--help", "-h", "--version"} & set(args):
            continue
        model = _model_arg(args, prog)
        if model and "$" in model:  # a shell variable: judge by what the command line says
            model = cmd
        if prog == "codex":
            if model is None and {"exec", "e", "review"} & set(args[:6]):
                model = codex_default(env) or "astra"
        elif model is None:
            model = next((a.split("=", 1)[1] for a in assigns if a.startswith("ANTHROPIC_MODEL=")), None)
        out |= {family(model)} - {None}
    return out


def newest_sol() -> str:
    try:
        seen = json.loads((ROOT / "state" / "model-latest.json").read_text(encoding="utf-8"))
        return seen["openai"]["sol"]["id"]
    except (OSError, ValueError, KeyError, TypeError):
        return "gpt-6.2-sol"


def check(call: dict, env=os.environ) -> str | None:
    """Why this tool call may not run, or None."""
    inp = call.get("tool_input") or {}
    if call.get("tool_name") == "Bash":
        cmd = str(inp.get("command") or "")
        wants = command_families(cmd, env) if re.search(r"codex|claude", cmd) else set()
    else:
        wants = {family(inp.get("model"))} - {None}
    if not wants:
        return None
    bad = sorted(wants - allowed(env))
    if not bad:
        return None
    use = {"astra": f"Name a Sol model instead: codex exec -m {newest_sol()} ... (with no -m, Codex runs Astra)",
           "fable": "Use Opus instead: model opus"}
    return (f"{' and '.join(NAME[f] for f in bad)} may run only when the user asks for it by name, which they did "
            f"not here. {'. '.join(use[f] for f in bad)}. Do not work around this.")


def main() -> int:
    try:
        why = check(json.loads(sys.stdin.read() or "{}"))
    except Exception as exc:  # the gate itself failing never blocks work
        print(f"frontier-gate: could not check ({type(exc).__name__}); allowing", file=sys.stderr)
        return 0
    if why:
        print(why, file=sys.stderr)
        return 2
    return 0
