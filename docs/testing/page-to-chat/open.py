"""Acceptance test: from More and every page under it, open the sidebar and tap a chat: that chat is what you see.

The throwaway WebUI of sent-notes. As an iPhone 15 Pro Max the tap is touch events only (upstream handles a tap itself, so no
click follows, which is what left the pages on top); on desktop it is a real click.
Run:  docs/testing/headless-chrome && python3 docs/testing/page-to-chat/open.py [shots_dir]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sent-notes"))
import notes  # noqa: E402

HEAD = notes.DRIVER.split("def run(tag, sid):")[0]
BODY = r'''
SIDS = list(IDS.values())
ROW = "document.querySelector('#sessionList .session-item[data-sid=\"%s\"]')"
OPEN = {"more": "hxMore.open()", "connections": "hxConnections.open()", "projects": "hxProjects.open()", "motion": "hxStudio.open()",
        "connections from More": "hxMore.open();[...document.querySelectorAll('#hxMore [data-more=tile]')].find(b=>/Connections|Apps/i.test(b.textContent)).click()",
        **{p: "switchPanel('%s')" % p for p in ("settings", "tasks", "skills", "memory", "workspaces", "profiles", "logs", "todos", "insights")}}
SEEN = """const m=document.querySelector('#mainChat'),r=m.getBoundingClientRect(),at=(x,y)=>{const e=document.elementFromPoint(x,y);return !!(e&&m.contains(e))};
 const x=Math.max(r.left,0)+Math.min(r.width,innerWidth)/2;return {chat:at(x,innerHeight*.4)&&at(x,innerHeight*.6),sid:S.session&&S.session.session_id,panel:_currentPanel,drawer:!!document.querySelector('.sidebar.mobile-open'),cls:document.documentElement.className.match(/hx-(more|conn|proj|studio)-open|hx-side-page|hx-il-on/g)}"""
def good(sid): return wait("(()=>{const v=(()=>{%s})();return v.chat&&v.sid==='%s'&&!(innerWidth<641&&v.drawer)})()" % (SEEN, sid), 15)
def each(phone):
    tag = "phone" if phone else "desktop"
    for n, (name, code) in enumerate(OPEN.items()):
        if not phone and name in ("projects", "motion", "settings", "insights"): continue  # full-width there: no chat list beside them
        sid = SIDS[1 + n % 2]
        js(code + ";return 1"); time.sleep(1.2)
        before = js(SEEN)
        if phone:
            js("if(!document.querySelector('.sidebar.mobile-open'))toggleMobileSidebar();return 1")
            wait("(()=>{const r=%s;if(!r)return 0;const b=r.getBoundingClientRect();return r.contains(document.elementFromPoint(b.left+80,b.top+b.height/2))})()" % (ROW % sid), 15)
            js("const r=%s,b=r.getBoundingClientRect(),el=document.elementFromPoint(b.left+80,b.top+b.height/2);for(const t of ['touchstart','touchend']){const p=new Touch({identifier:1,target:el,clientX:b.left+80,clientY:b.top+b.height/2}),on=t==='touchend'?[]:[p];el.dispatchEvent(new TouchEvent(t,{bubbles:true,cancelable:true,touches:on,targetTouches:on,changedTouches:[p]}))}return 1" % (ROW % sid))
        else:
            r = js("const b=%s.getBoundingClientRect();return {x:b.left+80,y:b.top+b.height/2}" % (ROW % sid))
            for k in ("mousePressed", "mouseReleased"): cdp("Input.dispatchMouseEvent", _response_timeout=45, type=k, x=r["x"], y=r["y"], button="left", clickCount=1)
        check(not before["chat"] and good(sid), f"{tag}: {name}, then a chat: the chat shows", [before, js(SEEN)])
NOBLUR = "const s=document.createElement('style');s.textContent='*,*::before,*::after{backdrop-filter:none!important;-webkit-backdrop-filter:none!important}';document.head.append(s);return 1"
new_tab("about:blank"); cdp("Page.enable"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB); iphone(); go(BASE + "/session/" + SIDS[0]); later(); js(NOBLUR)
each(True)
e = [x for x in errs() if "JS " in x or "PROMISE" in x]; check(not e, "phone: no page errors", e)
cdp("Page.close"); STANDALONE = False
new_tab("about:blank"); cdp("Page.enable"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB)
cdp("Emulation.setDeviceMetricsOverride", width=1360, height=860, deviceScaleFactor=1, mobile=False); go(BASE + "/session/" + SIDS[0]); later(); js(NOBLUR)
each(False)
cdp("Page.close")
print("RESULT", "FAILED: " + "; ".join(fails) if fails else "ALL PASSED")
'''

if __name__ == "__main__":
    notes.main(HEAD + BODY)
