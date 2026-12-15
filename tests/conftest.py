"""Every test gets a throwaway memory store: nothing a test does may reach ~/hermes/memory."""
from __future__ import annotations
import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix="hmem-tests-")
os.environ["HMEM_ROOT"] = os.path.join(_TMP, "memory")  # import-time safety net
os.environ["HMEM_WEBUI_SESSIONS"] = os.path.join(_TMP, "webui", "sessions")  # never the real WebUI chats
os.environ["HMEM_AUTO_APPROVE"] = "0"  # proposals stay pending unless a test passes its own policy
os.environ["HMEM_NO_LLM"] = "1"  # never a real `claude -p` call; tests stub the LLM where they need it
os.environ["TABBIE_LIMITS_GATE"] = "off"  # never a real usage-endpoint call (tests pass their own rows)
os.environ["TABBIE_LIMITS_FILE"] = os.path.join(_TMP, "limits_view.json")  # never the real last-known limits
os.environ["TABBIE_NEW_CHAT_FILE"] = os.path.join(_TMP, "new-chat-choice.json")  # never the real new-chat model
os.environ["TABBIE_HITS_FILE"] = os.path.join(_TMP, "limits_hits.json")  # never the real refused-run record
os.environ["TABBIE_LIMIT_WAIT"] = "off"  # a job at its limit returns at once (tests of the wait turn it on)
os.environ["TABBIE_LINKED"] = ""  # no `claude auth` / `codex login` subprocess: nothing linked unless a test says so
os.environ["TABBIE_NO_SERVICES"] = "1"  # never install or reload real LaunchAgents
os.environ["TABBIE_SIDECAR_PEER_CHECK"] = "off"  # test clients are not the WebUI process
os.environ["HERMES_WEBUI_STATE_DIR"] = os.path.join(_TMP, "webui-state")  # never the real WebUI folder list
os.environ["TABBIE_APPS_FILE"] = os.path.join(_TMP, "mcp-apps.json")  # never the real connected apps (or Keychain)


@pytest.fixture(autouse=True)
def _isolated_memory(tmp_path, monkeypatch):
    monkeypatch.setenv("HMEM_ROOT", str(tmp_path / "memory"))
    monkeypatch.setenv("HMEM_WEBUI_SESSIONS", str(tmp_path / "webui" / "sessions"))
    monkeypatch.setenv("HMEM_NO_LLM", "1")
    monkeypatch.setenv("HERMES_WEBUI_STATE_DIR", str(tmp_path / "webui-state"))
    import sys
    t = sys.modules.get("hmem.trace")
    if t is not None:
        monkeypatch.setattr(t, "WEBUI_SESSIONS", tmp_path / "webui" / "sessions")


@pytest.fixture(autouse=True)
def _isolated_agents(tmp_path, monkeypatch):
    """config/agents.yaml lives in a temp dir (no file = both agents), never ~/hermes/config."""
    import sys
    from pathlib import Path
    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    from hmem import agents
    monkeypatch.setattr(agents, "path", lambda: tmp_path / "config" / "agents.yaml")


@pytest.fixture(autouse=True)
def _isolated_worker_slots(tmp_path, monkeypatch):
    """Claude worker slot locks in a temp dir: a real job running on this computer must not make a test
    see every slot busy (and fall back to Codex)."""
    import sys
    for name in ("command_centre.providers", "cc.providers"):
        m = sys.modules.get(name)
        if m is not None and hasattr(m, "LOCKS_DIR"):
            monkeypatch.setattr(m, "LOCKS_DIR", tmp_path / "locks")


@pytest.fixture(autouse=True)
def _isolated_model_latest(tmp_path, monkeypatch):
    """No real ~/.codex model list or state/model-latest.json: tests see the built-in catalog."""
    import sys
    for name in ("command_centre.model_latest", "cc.model_latest", "cc_delegate_pkg.model_latest"):
        m = sys.modules.get(name)
        if m is not None:
            monkeypatch.setattr(m, "CACHE", tmp_path / "model-latest.json")
            monkeypatch.setattr(m, "CODEX_CACHE", tmp_path / "codex-models.json")
            m._mem.update(data=None, mtime=0.0)


@pytest.fixture(autouse=True)
def _isolated_new_chat_model(tmp_path, monkeypatch):
    """The new-chat model (executor_choice.set_default / last composer pick) is per test, never ~/hermes/state."""
    monkeypatch.setenv("TABBIE_NEW_CHAT_FILE", str(tmp_path / "new-chat-choice.json"))


@pytest.fixture(autouse=True)
def _isolated_hub_login(monkeypatch):
    """No real Hermes config.yaml: the setup login (executor_choice.hub_login) is unset unless a test sets it."""
    import sys
    for name in ("command_centre.executor_choice", "cc.executor_choice"):
        m = sys.modules.get(name)
        if m is not None:
            monkeypatch.setattr(m, "hub_login", lambda: None)


@pytest.fixture(autouse=True)
def _no_limit_wait(tmp_path, monkeypatch):
    """A job at its limit returns at once (tests of the wait turn it on), and refused runs are per test."""
    import sys
    for name, m in list(sys.modules.items()):
        if m is None:
            continue
        if isinstance(getattr(m, "_WAIT", None), dict) and hasattr(m, "_execute_or_wait"):
            monkeypatch.setitem(m._WAIT, "on", False)
        if name.endswith(".limits_gate") and hasattr(m, "HITS_FILE"):
            monkeypatch.setattr(m, "HITS_FILE", tmp_path / "limits_hits.json")
