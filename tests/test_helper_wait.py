"""TB-HO-9: panels wait for the helper (cc-agents sidecar) while it starts or restarts, instead of showing a
stale "Failed to reach extension sidecar" until a manual refresh. Runs helper-wait.js in node with a fake
page and a fake proxy that fails for a while, then answers."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "webui-extension"

HARNESS = r"""
const fs = require('fs');
const events = {};
const fired = [];
global.window = global;
global.addEventListener = (t, f) => { (events[t] = events[t] || []).push(f); };
global.dispatchEvent = (e) => { fired.push(e.type); (events[e.type] || []).forEach((f) => f(e)); return true; };
global.CustomEvent = class { constructor(t) { this.type = t; } };
global.document = { hidden: false, addEventListener: (t, f) => addEventListener('doc:' + t, f) };
global.setTimeout = (f) => { Promise.resolve().then(f); return 0; };   // no real waiting in tests
let ticks = [];
global.setInterval = (f) => { ticks.push(f); return ticks.length; };
global.clearInterval = (id) => { ticks[id - 1] = null; };
const plan = JSON.parse(process.argv[2]);
let failsLeft = plan.fails; let calls = []; let healthUp = false;
global.fetch = async (url, init) => {
  calls.push(((init && init.method) || 'GET') + ' ' + url);
  if (url.endsWith('/health')) return new Response('{}', { status: healthUp ? 200 : 502 });
  if (failsLeft > 0) { failsLeft--; if (plan.kind === 'network') throw new TypeError('Failed to fetch'); return new Response('{"error":"Failed to reach extension sidecar"}', { status: 502 }); }
  return new Response('{"ok":true}', { status: 200 });
};
eval(fs.readFileSync(process.argv[3], 'utf8'));
(async () => {
  const out = {};
  try { const r = await fetch('api/extensions/cc-agents/sidecar/projects', plan.init || undefined); out.status = r.status; }
  catch (e) { out.threw = String(e); }
  out.upAfterCall = window.hxHelper.up;
  healthUp = true;
  for (const t of ticks) if (t) await t();
  await new Promise((r) => Promise.resolve().then(r));
  out.fired = fired; out.calls = calls.length; out.upAtEnd = window.hxHelper.up;
  out.msg = window.hxHelper.failMsg(502, 'x'); out.msgOther = window.hxHelper.failMsg(404, 'x');
  console.log(JSON.stringify(out));
})();
"""


def run(tmp_path, **plan):
    if not shutil.which("node"):
        pytest.skip("node not installed")
    h = tmp_path / "h.js"
    h.write_text(HARNESS)
    p = subprocess.run(["node", str(h), json.dumps(plan), str(EXT / "helper-wait.js")],
                       capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


def test_helper_restarting_briefly_is_invisible(tmp_path):
    out = run(tmp_path, fails=3)
    assert out["status"] == 200 and out["upAfterCall"] is True and out["fired"] == []


def test_helper_not_answering_at_all_is_retried_too(tmp_path):
    out = run(tmp_path, fails=2, kind="network")
    assert out["status"] == 200


def test_helper_down_longer_reports_then_announces_it_is_back(tmp_path):
    out = run(tmp_path, fails=99)
    assert out["status"] == 502 and out["upAfterCall"] is False
    assert out["fired"] == ["hx:helper-back"] and out["upAtEnd"] is True   # panels reload themselves
    assert "reconnect by itself" in out["msg"] and out["msgOther"] == "x"


def test_posts_are_never_repeated(tmp_path):
    out = run(tmp_path, fails=99, init={"method": "POST"})
    assert out["status"] == 502 and out["calls"] == 1 and out["fired"] == []


def test_loads_first_and_projects_reloads_when_the_helper_is_back():
    manifest = json.loads((EXT / "extensions.json").read_text(encoding="utf-8"))
    assert "helper-wait.js?v=1" in manifest["extensions"][0]["scripts"]
    js = (EXT / "projects.js").read_text(encoding="utf-8")
    assert "hx:helper-back" in js and "hxHelper.message" in js
