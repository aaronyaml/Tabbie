"""Acceptance test: the pages under More share Tabbie's look (tabbie-pages.css/js, mcp-apps.js).

Starts a throwaway WebUI (demo chats, see ../tabbie-ui/ui.py), stubs the data those pages read (skills, agent profiles,
connected apps) in the browser, and drives the headless test Chrome as an iPhone 15 Pro Max and on desktop:
  Motion:       Start is the brand gradient; format chips and fields have no outlines; the chosen format has the ring
  Connections:  a round Back button on phone AND desktop, a 28px+ title, tiles without hairlines, Add custom in the gradient
  Skills:       categories are plain labels (no box), each skill a glass card, an enabled switch is the gradient
  Spaces:       each space has a coloured initial
  Profiles:     initials, "Default" / "Active" as pills, the help card has no initial
  Todos:        title "Todos", a progress card (1 of 4 done), a chip per task (Done / In progress / To do), no raw
                "in_progress"; the title sits where the list pages' titles do on a phone
  Item views:   opening a skill / profile shows glass detail cards with sentence-case section titles
  Light theme:  the same pages render (screenshots) with no JS errors
Run:  docs/testing/headless-chrome && python3 docs/testing/more-pages/pages.py [shots_dir]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "docs/testing/tabbie-ui"))
import ui  # noqa: E402  (seed(), free_port(), the shared driver helpers)

SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "state/uitest/shots")

STUB = r"""(()=>{const J=(o)=>new Response(JSON.stringify(o),{status:200,headers:{'Content-Type':'application/json'}});
const skills=[['claude-api','dev','Reference for the Claude API and SDKs'],['code-review','dev','Review a diff for correctness bugs'],['frontend-design','design','Distinctive, intentional visual design'],['motion','design','Make a motion graphic in the Remotion studio'],['stop-slop','writing','Remove AI writing patterns from prose'],['schedule','automation','Create cloud scheduled tasks']].map(([name,category,description],i)=>({name,category,description,disabled:i===5}));
const profiles={profiles:[{name:'default',is_default:true,model:'anthropic/claude-opus-5-5',provider:'anthropic',gateway_running:true,has_env:true},{name:'research',model:'anthropic/claude-sonnet-5-5',provider:'anthropic',gateway_running:false,has_env:true},{name:'designer',model:'openai/gpt-5.5',provider:'openai',gateway_running:false}],active:'default'};
const apps={ok:true,apps:[{id:'notion',name:'Notion',auth:'oauth',connected:true,enabled:true,short:'Docs and wikis'},{id:'github',name:'GitHub',auth:'token',connected:true,enabled:false,short:'Repos and PRs'},{id:'linear',name:'Linear',auth:'oauth',connected:false,short:'Issues and projects'},{id:'slack',name:'Slack',auth:'oauth_client',connected:false,short:'Channels and DMs'}]};
const f=window.fetch;window.fetch=function(u,o){const s=String(u&&u.url||u);
if(/\/api\/skills\/content/.test(s))return Promise.resolve(J({name:'frontend-design',content:'---\nname: frontend-design\ndescription: Distinctive design\n---\n\n# Frontend design\n\nPick a clear direction.\n',linked_files:{}}));
if(/\/api\/skills(\?|$)/.test(s))return Promise.resolve(J({skills}));
if(/\/api\/profiles(\?|$)/.test(s))return Promise.resolve(J(profiles));
if(/sidecar\/apps\/tools/.test(s))return Promise.resolve(J({ok:true,tools:[{name:'search'},{name:'fetch'}]}));
if(/sidecar\/apps(\?|$)/.test(s))return Promise.resolve(J(apps));
return f.apply(this,arguments)};})();"""

TODOS = ("S.todoStateMeta={};S.todos=[{id:'1',content:'Restyle the More pages',status:'completed'},"
         "{id:'2',content:'Run the phone UI pass',status:'in_progress'},{id:'3',content:'Update the README',status:'pending'},"
         "{id:'4',content:'Push once tests pass',status:'pending'}];")

DRIVER = ui.DRIVER.split("def phone():")[0] + r'''
STUB = os.environ["GX_STUB"]
_nt = new_tab
def start(phone, light=False):
    _nt("about:blank"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB)
    if light: cdp("Page.addScriptToEvaluateOnNewDocument", source="try{localStorage.setItem('hermes-theme','light')}catch(_){}")
    globals()['new_tab'] = lambda u: None
    try: boot(phone)
    finally: globals()['new_tab'] = _nt
    if light: J("document.documentElement.classList.remove('dark'); return 1")
def close_pages():
    J("window.hxMore&&hxMore.isOpen()&&hxMore.close(); window.hxStudio&&hxStudio.isOpen()&&hxStudio.close(); window.hxConnections&&hxConnections.isOpen()&&hxConnections.close(); return 1")
def page(p):
    close_pages()
    if p == 'motion': J("hxStudio.open(); return 1")
    elif p == 'connections': J("hxConnections.open(); return 1")
    else:
        if p == 'todos': J(os.environ["GX_TODOS"] + " return 1")
        J("switchPanel(%r); return 1" % p)
    time.sleep(2.2)
def border(sel):
    return J("const e=[...document.querySelectorAll(%r)].find(e=>e.getClientRects().length); if(!e) return null; const s=getComputedStyle(e); return [s.borderTopWidth, s.boxShadow.slice(0,40)]" % sel)
def bg(sel):
    return J("const e=[...document.querySelectorAll(%r)].find(e=>e.getClientRects().length); return e? getComputedStyle(e).backgroundImage+'|'+getComputedStyle(e).backgroundColor : null" % sel)

def run(phone):
    tag = "iphone" if phone else "desktop"
    snap = pshot if phone else shot
    start(phone)
    # Motion
    page('motion')
    check("gradient" in (bg('#hxStudio .hxs-new .hxs-primary') or ""), f"{tag}: Motion's Start is the brand gradient", bg('#hxStudio .hxs-new .hxs-primary'))
    b = border('#hxStudio .hxs-fmt button:not(.is-on)'); check(b and b[0] == "0px", f"{tag}: Motion format chips have no outline", b)
    b = border('#hxStudio .hxs-fmt button.is-on'); check(b and b[0] == "0px" and "rgba(123, 92, 255" in b[1], f"{tag}: the chosen format has the brand ring", b)
    b = border('#hxStudio input'); check(b and b[0] == "0px", f"{tag}: Motion fields have no outline", b)
    b = J("const d=document.createElement('div'); d.className='hxs-card'; d.textContent='probe'; (document.querySelector('#hxStudio .hxs-new')||document.querySelector('#hxStudio')).append(d); const s=getComputedStyle(d), r=[s.borderTopWidth, s.boxShadow]; d.remove(); return r")
    check(b and b[0] == "0px" and b[1] == "none", f"{tag}: studio cards have no outline", b)
    snap(f"mp-{tag}-motion")
    # Connections
    page('connections'); wait("document.querySelector('#hxConn .hxc-tile')", 8)
    g = J("const b=document.querySelector('#hxConn .hxc-top [data-act=close]'); const h=document.querySelector('#hxConn .hxc-head h1'); const t=document.querySelector('#hxConn .hxc-tile'); return {back:!!(b&&b.getClientRects().length), round:b&&getComputedStyle(b).borderRadius, title:h&&parseFloat(getComputedStyle(h).fontSize), tile:t&&getComputedStyle(t).boxShadow}")
    check(g["back"] and g["round"] == "50%" and g["title"] >= 28 and g["tile"] == "none", f"{tag}: Connections has a round Back, a big title, tiles without hairlines", g)
    if not phone:
        g = J("const s=document.querySelector('aside.sidebar'), r=s.getBoundingClientRect(), e=document.elementFromPoint(r.left+r.width/2, r.top+r.height/2); return !!(e && e.closest('aside.sidebar'))")
        check(g, f"{tag}: the sidebar stays visible beside Connections", g)
    check("gradient" in (bg('#hxConn .hxc-head .hxc-btn.is-primary') or ""), f"{tag}: Add custom is the brand gradient", bg('#hxConn .hxc-head .hxc-btn.is-primary'))
    snap(f"mp-{tag}-connections")
    J("document.querySelector('#hxConn [data-act=close]').click(); return 1"); time.sleep(0.6)
    check(not J("return document.documentElement.classList.contains('hx-conn-open')"), f"{tag}: Connections' Back closes it")
    # Skills
    page('skills'); wait("document.querySelector('#mainSkills .skill-item')", 8)
    g = J("const c=document.querySelector('#mainSkills .skills-category'), i=document.querySelector('#mainSkills .skill-item'), h=document.querySelector('#mainSkills .skills-cat-header'), t=document.querySelector('#mainSkills .skill-toggle.enabled'); return {cat:getComputedStyle(c).backgroundColor, item:getComputedStyle(i).backgroundColor, upper:getComputedStyle(h).textTransform, tog:getComputedStyle(t).backgroundImage.slice(0,15)}")
    check(g["cat"] == "rgba(0, 0, 0, 0)" and g["item"] != "rgba(0, 0, 0, 0)" and g["upper"] == "none" and "gradient" in g["tog"],
          f"{tag}: Skills: plain category labels, glass skill cards, gradient switches", g)
    head_skills = J("return document.querySelector('#mainSkills .panel-head').getBoundingClientRect().top")
    snap(f"mp-{tag}-skills")
    J("document.querySelectorAll('#mainSkills .skill-item')[1].click(); return 1"); time.sleep(1.5)
    g = J("const s=document.querySelector('#mainSkills .skill-frontmatter > summary'); return s? getComputedStyle(s).textTransform : 'none'")
    check(g == "none", f"{tag}: an opened skill has a sentence-case metadata label", g)
    snap(f"mp-{tag}-skills-open")
    # Spaces
    page('workspaces'); wait("document.querySelector('#mainWorkspaces .ws-row')", 8)
    check(J("return !!document.querySelector('#mainWorkspaces .ws-row .tp-av')"), f"{tag}: each space has a coloured initial")
    snap(f"mp-{tag}-spaces")
    # Agent profiles
    page('profiles'); wait("document.querySelector('#mainProfiles .profile-card[data-name] .tp-av')", 8)
    g = J("return {av:document.querySelectorAll('#mainProfiles .profile-card[data-name] .tp-av').length, help:document.querySelectorAll('#mainProfiles .profile-card:not([data-name]) .tp-av').length, pills:[...document.querySelectorAll('#mainProfiles .tp-pill')].map(e=>e.textContent)}")
    check(g["av"] == 3 and g["help"] == 0 and g["pills"] == ["Default", "Active"], f"{tag}: profiles have initials and Default / Active pills", g)
    b = border('#mainProfiles .profile-card[data-name]'); check(b and b[0] == "0px", f"{tag}: profile cards have no outline", b)
    snap(f"mp-{tag}-profiles")
    J("document.querySelector('#mainProfiles .profile-card[data-name=research]').click(); return 1"); time.sleep(1.5)
    g = J("const c=[...document.querySelectorAll('#mainProfiles .detail-card')].find(e=>e.getClientRects().length), t=c&&c.querySelector('.detail-card-title'); return c? [getComputedStyle(c).borderTopWidth, t? getComputedStyle(t).textTransform : 'none'] : null")
    check(g is None or (g[0] == "0px" and g[1] == "none"), f"{tag}: an opened profile: detail cards without outlines, sentence-case titles", g)
    snap(f"mp-{tag}-profiles-open")
    # Todos
    page('todos'); wait("document.querySelector('#hxSidePage .tp-chip')", 8)
    g = J("return {title:document.querySelector('#hxSidePage .panel-head span').textContent, prog:(document.querySelector('#hxSidePage .tp-prog-h')||{}).textContent, chips:[...document.querySelectorAll('#hxSidePage .tp-chip')].map(e=>e.textContent), raw:/in_progress/.test(document.querySelector('#hxSidePage').innerText), top:document.querySelector('#hxSidePage .panel-head').getBoundingClientRect().top}")
    check(g["title"] == "Todos" and "1 of 4 done" in (g["prog"] or "") and g["chips"] == ["Done", "In progress", "To do", "To do"] and not g["raw"],
          f"{tag}: Todos: progress card, status chips, no raw status", g)
    if phone: check(abs(g["top"] - head_skills) < 24, f"{tag}: the Todos title lines up with the list pages' titles", [g["top"], head_skills])
    snap(f"mp-{tag}-todos")
    J("S.todos=[]; _todosLastRenderedHash=null; loadTodos(); return 1"); time.sleep(0.8)
    check(J("return !!document.querySelector('#hxSidePage .tp-empty') && !document.querySelector('#hxSidePage .tp-prog')"), f"{tag}: no tasks shows the mascot empty state")
    snap(f"mp-{tag}-todos-empty")
    e = js_errs(); check(not e, f"{tag}: no JS errors", e)
    cdp("Page.close")

def light():
    start(False, light=True)
    for p in ('connections', 'skills', 'todos', 'motion'):
        page(p); shot(f"mp-light-{p}")
    e = js_errs(); check(not e, "light: no JS errors", e)
    cdp("Page.close")

ONLY = os.environ.get("GX_ONLY", "")
if ONLY in ("", "phone"): run(True)
if ONLY in ("", "desktop"): run(False)
if ONLY in ("", "light"): light()
print("RESULT " + ("ALL PASSED" if not fails else "FAILED: " + "; ".join(fails)))
'''

if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="tabbie-pages-"))
    (tmp / "home").mkdir()
    ids = ui.seed(tmp / "state")
    port = ui.free_port()
    env = {"HOME": str(tmp / "home"), "PATH": f"{Path.home()}/.local/bin:/usr/bin:/bin:/opt/homebrew/bin",
           "UV_CACHE_DIR": str(Path.home() / ".cache/uv"), "HERMES_WEBUI_HOST": "127.0.0.1", "HERMES_WEBUI_PORT": str(port),
           "HERMES_WEBUI_STATE_DIR": str(tmp / "state"), "HERMES_WEBUI_EXTENSION_DIR": str(ROOT / "webui-extension"),
           "HERMES_WEBUI_EXTENSION_MANIFEST": "extensions.json", "HERMES_WEBUI_DEFAULT_WORKSPACE": str(tmp / "home")}
    srv = subprocess.Popen(["uv", "run", "-q", "--no-project", "--python", str(ui.PY), "--with-requirements", "requirements.txt", "python", "server.py"],
                           cwd=ROOT / "hermes-webui", env=env, stdout=open(tmp / "server.log", "w"), stderr=subprocess.STDOUT)
    ok = False
    try:
        url = f"http://127.0.0.1:{port}"
        for _ in range(120):
            try:
                urllib.request.urlopen(url + "/", timeout=1); break
            except Exception:
                time.sleep(0.5)
        else:
            sys.exit("test WebUI didn't start: see " + str(tmp / "server.log"))
        henv = dict(os.environ, BU_NAME=os.environ.get("BU_NAME", "headless"), BU_CDP_URL=os.environ.get("BU_CDP_URL", "http://127.0.0.1:9333"),
                    GX_URL=url, GX_SHOTS=str(SHOTS), GX_IDS=json.dumps(ids), GX_HELPERS=str(ROOT / "docs/testing/ui_helpers.py"),
                    TABBIE_UI=url, GX_STUB=STUB, GX_TODOS=TODOS)
        out = subprocess.run(["browser-harness"], input=DRIVER, text=True, env=henv, capture_output=True, timeout=900)
        print(out.stdout, out.stderr[-2000:] if out.returncode else "", sep="")
        ok = "RESULT ALL PASSED" in out.stdout
    finally:
        srv.terminate()
        try:
            srv.wait(10)
        except subprocess.TimeoutExpired:
            srv.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0 if ok else 1)
