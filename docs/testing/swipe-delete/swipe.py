"""Acceptance test: swipe a chat to delete it, no archive anywhere, and the queue card vs the "while you were away" strip.

The throwaway WebUI and stubs of sent-notes, as an iPhone 15 Pro Max the row follows the finger
without jumping or flicker, nothing rings or tints it, short pulls glide back, a full pull asks and deletes, right swipes
and scrolling do nothing. Then a message waiting in the queue and the strip are both readable, one above the other.
Run:  docs/testing/headless-chrome && python3 docs/testing/swipe-delete/swipe.py [shots_dir]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sent-notes"))
import notes  # noqa: E402

HEAD = notes.DRIVER.split("def run(tag, sid):")[0]
BODY = r'''
S1 = list(IDS.values())[0]
_pshot = pshot
def pshot(name):  # pictures are for looking at: a slow one doesn't stop the checks
    try: _pshot(name)
    except RuntimeError as e: print("  no picture", name, str(e)[:60])
def touch(kind, x=None, y=None): cdp("Input.dispatchTouchEvent", _response_timeout=45, type=kind, touchPoints=[] if x is None else [{"x": x, "y": y}])
ROWS = "document.querySelectorAll('#sessionList .session-item')"
def at(n): return js("const r=%s[%d].getBoundingClientRect();return {x:r.left,y:r.top+r.height/2,w:r.width,n:%s.length}" % (ROWS, n, ROWS))
# The finger is played inside the page, one move per frame: on a busy Mac touches sent from outside land seconds apart, which
# is a long press, not a swipe. Records what each frame draws.
PULL = """const r=%s[%d],b=r.getBoundingClientRect(),x=b.left+b.width*.75,y=b.top+b.height/2,el=document.elementFromPoint(x,y),dxs=%s;
 const fire=(t,dx)=>{const p=new Touch({identifier:1,target:el,clientX:x+dx,clientY:y});const on=t==='touchend'?[]:[p];el.dispatchEvent(new TouchEvent(t,{bubbles:true,cancelable:true,touches:on,targetTouches:on,changedTouches:[p]}))};
 window.__seen=[];window.__done=0;window.__lift=()=>fire('touchend',dxs[dxs.length-1]);const X=()=>Math.round(new DOMMatrix(getComputedStyle(r).transform).m41);
 fire('touchstart',0);let i=0;(function f(){if(i<dxs.length){fire('touchmove',dxs[i++]);requestAnimationFrame(()=>{__seen.push(X());f()})}else{if(!%s)__lift();window.__done=1}})();return 1"""
def pull(n, dxs, hold=False):
    wait("(()=>{const r=%s[%d],b=r.getBoundingClientRect();return r.contains(document.elementFromPoint(b.left+b.width*.75,b.top+b.height/2))})()" % (ROWS, n))  # the drawer has slid in
    js(PULL % (ROWS, n, list(dxs), "true" if hold else "false")); wait("window.__done", 40)
    return js("return window.__seen")
new_tab("about:blank"); cdp("Page.enable"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB); iphone(); go(BASE + "/session/" + S1)
later(); js("toggleMobileSidebar();return 1"); time.sleep(1)
NOBLUR = "const s=document.createElement('style');s.textContent='*,*::before,*::after{backdrop-filter:none!important;-webkit-backdrop-filter:none!important}';document.head.append(s);return 1"
js(NOBLUR)  # drawn without a GPU here, the glass takes ~220 ms a frame: a touch would count as a long press
n0 = at(2)["n"]; sid = js("return %s[2].dataset.sid||%s[2].querySelector('[data-sid]').dataset.sid" % (ROWS, ROWS))
js("window.__row=%s[2];window.__cls=[];new MutationObserver(()=>window.__cls.push(window.__row.className)).observe(window.__row,{attributes:true,attributeFilter:['class']});return 1" % ROWS)
seen = pull(2, range(-8, -104, -6), hold=True)
if not check(seen[-1] < -72 and all(b <= a for a, b in zip(seen, seen[1:])), "the row follows the finger, never backwards", seen): pshot("sd-debug")
check(max(abs(b - a) for a, b in zip(seen, seen[1:])) <= 16, "and never jumps", seen)
st = js("const s=getComputedStyle(window.__row),b=window.__row.querySelector('.hx-swipe-del'),t=window.__row.querySelector('.session-title'),q=getComputedStyle(t),r=b.getBoundingClientRect(),l=document.getElementById('sessionList').getBoundingClientRect();return {shadow:s.boxShadow,outline:s.outlineStyle,bg:s.backgroundColor,border:s.borderStyle,tOutline:q.outlineStyle,tShadow:q.boxShadow,op:+getComputedStyle(b).opacity,inside:r.right<=innerWidth&&r.left<l.right,up:[...document.querySelectorAll('.session-swipe-affordance')].filter(e=>e.getClientRects().length).length,scroll:document.getElementById('sessionList').scrollLeft}")
check(st["shadow"] == "none" and st["outline"] == "none" and st["bg"] == "rgba(0, 0, 0, 0)" and st["tOutline"] == "none" and st["tShadow"] == "none", "no outline or tint on the row or its title", st)
check(st["op"] == 1 and st["inside"] and st["up"] == 0 and st["scroll"] == 0, "the red button is on screen, upstream's is not", st)
js("window.__lift();return 1")
check(wait("document.querySelector('#appDialog, .app-dialog, [role=dialog], [role=alertdialog]') && /delete/i.test([...document.querySelectorAll('[role=dialog],[role=alertdialog],.app-dialog')].filter(e=>e.getClientRects().length).map(e=>e.textContent).join(' '))", 10), "letting go asks first")
pshot("sd-phone-2-ask")
BTN = "[...document.querySelectorAll('[role=dialog] button,[role=alertdialog] button,.app-dialog button')].filter(b=>b.getClientRects().length)"
js(BTN + ".find(b=>/cancel/i.test(b.textContent)).click();return 1"); time.sleep(0.9)
check(js("return window.__row.style.transform===''&&!document.querySelector('.hx-swipe-del')") and at(2)["n"] == n0, "Cancel: the row glides back, chat kept")
pull(2, range(-8, -32, -4))
check(wait("!document.querySelector('.hx-swipe-del,.hx-swiping')", 10) and at(2)["n"] == n0 and not js("return %s.length" % BTN), "a short pull goes back, nothing asked")
r = pull(2, range(8, 120, 8)); time.sleep(0.5)
check(set(r) <= {0} and at(2)["n"] == n0, "a right swipe does nothing to the row", r)
js("if(!document.querySelector('.sidebar.mobile-open'))toggleMobileSidebar();return 1"); time.sleep(0.6)
seen = pull(2, range(-8, -104, -6))
if not check(wait(BTN + ".length", 10), "a second swipe works straight after", [seen, at(2), js("return [document.querySelector('.sidebar').className,document.querySelectorAll('.hx-swipe-del').length]")]): pshot("sd-debug")
js(BTN + ".find(b=>/delete/i.test(b.textContent)).click();return 1")
check(wait(ROWS + ".length===%d" % (n0 - 1), 15), "Delete: the chat goes")
check(js("return fetch('/api/session?session_id=%s').then(r=>r.status)" % sid) == 404, "and is gone on the server")
check(not js("return !!document.querySelector('.hx-swiping,.hx-swipe-del')"), "nothing left behind on the other rows")
# no archive: multi-select bar and the menus
js("if(!document.querySelector('.sidebar.mobile-open'))toggleMobileSidebar();return 1"); time.sleep(0.5)
v = js("_sessionSelectMode=true;_selectedSessions.add(%s[1].dataset.sid||'x');_renderBatchActionBar();const b=[...document.querySelectorAll('#batchActionBar button')].filter(b=>getComputedStyle(b).display!=='none').map(b=>b.textContent);exitSessionSelectMode();return b" % ROWS)
check(v and not any("rchive" in x for x in v) and any("elete" in x for x in v), "multi-select has no Archive", v)
js("window.__m=%s[1].querySelector('.session-actions-trigger, .session-actions button');window.__m.click();return 1" % ROWS); time.sleep(0.6)
v = js("return [...document.querySelectorAll('.session-action-menu *, [role=menu] *')].filter(e=>!e.children.length&&e.getClientRects().length).map(e=>e.textContent).filter(Boolean)")
check(v and not any("rchive" in x for x in v), "the 3 dots menu has no Archive", v)
pshot("sd-phone-3-menu")
js("document.body.click();return 1"); go(BASE + "/session/" + S1); later(); js("toggleMobileSidebar();return 1"); time.sleep(1)
js(NOBLUR)
js("const r=%s[1];window.__ring=[];window.__lp=0;window.__rec=1;(function f(){if(!window.__rec)return;if(r.classList.contains('long-pressing'))window.__lp++;for(const e of [r,...r.querySelectorAll('*')]){const s=getComputedStyle(e);if(s.boxShadow!=='none'||(s.outlineStyle!=='none'&&parseFloat(s.outlineWidth)>0&&s.outlineColor!=='rgba(0, 0, 0, 0)'))window.__ring.push(e.className+' '+s.boxShadow+' '+s.outline)}requestAnimationFrame(f)})();return 1" % ROWS)
wait("(()=>{const r=%s[1],b=r.getBoundingClientRect();return r.contains(document.elementFromPoint(b.left+60,b.top+b.height/2))})()" % ROWS)
r = at(1); touch("touchStart", r["x"] + 60, r["y"]); time.sleep(0.9); touch("touchEnd"); time.sleep(0.5)
v = js("window.__rec=0;return {lp:window.__lp,ring:[...new Set(window.__ring)].slice(0,4)}")
check(v["lp"] > 0 and not v["ring"], "touching and holding a chat never draws an outline, in any frame", v)
v = js("return [...document.querySelectorAll('[class*=hold] button, .session-action-menu button, [role=menuitem]')].filter(e=>e.getClientRects().length).map(e=>e.textContent)")
check(v and not any("rchive" in x for x in v), "the hold menu has no Archive", v)
# a message on a slow line, with the strip up: shown on its way from the first moment, once, and clear of the strip
go(BASE + "/session/" + S1); later(); js(NOBLUR)
SLOW = "const f=window.fetch;window.fetch=async function(u){if(String(u&&u.url||u).endsWith('sidecar/worker/message'))await new Promise(r=>window.__go=r);return f.apply(this,arguments)};"
js(LIVE); js(SLOW + "window.__busy=setInterval(()=>{S.busy=true;S.activeStreamId='x'},5);hxRunReplay.show({request_id:'r1',last_seq:3,status:'executing',events:[1,2,3].map(i=>({seq:i,at:Date.now()/1000,kind:'tool',text:'Step '+i}))},'replay');return 1")
time.sleep(0.6)
js("window.__gap=0;window.__watch=0;const m=document.getElementById('msg');(function f(){const c=document.querySelector('.hxq-sent'),q=document.getElementById('queueCard').classList.contains('visible');if(c||q)window.__watch=1;else if(window.__watch)window.__gap++;requestAnimationFrame(f)})();return 1")
send("and make the student button the middle one")
check(wait("document.querySelector('.hxq-sent.is-waiting')", 10), "a message still being handed over shows as on its way")
time.sleep(1)
BOX = "const b=e=>{const r=e.getBoundingClientRect();return {t:Math.round(r.top),b:Math.round(r.bottom),h:Math.round(r.height)}};const n=[...document.querySelectorAll('.hxq-sent')],s=document.querySelector('.hx-replay-inner');"
v = js(BOX + "const m=document.getElementById('messages');return {n:n.length,note:b(n[0]),s:b(s),c:b(document.getElementById('composerBox')),end:m.scrollHeight-m.scrollTop-m.clientHeight}")
pshot("sd-phone-4-sending-and-strip")
check(v["n"] == 1 and v["note"]["h"] > 10 and v["note"]["b"] <= v["s"]["t"] + 1 and v["s"]["b"] <= v["c"]["t"] + 1, "the message and the strip are both readable", v)
js("window.__go();return 1"); wait("window.__inbox.get().length===1"); time.sleep(0.8)
v = js("return {n:document.querySelectorAll('.hxq-sent').length,gap:window.__gap,q:getQueuedSessionCount(S.session.session_id)}")
check(v == {"n": 1, "gap": 0, "q": 0}, "handed over: still one, and it was never out of sight for a frame", v)
# one that has to stay queued: the card and the strip, one above the other
js("clearInterval(window.__busy);S.busy=false;S.activeStreamId=null;const q=_getSessionQueue(S.session.session_id,true);q.push({text:'then check the footer',files:[],_queued_at:Date.now()});updateQueueBadge(S.session.session_id);window.fetch=(f=>function(u){return String(u&&u.url||u).includes('sidecar/worker')?new Promise(()=>{}):f.apply(this,arguments)})(window.fetch);return 1")
v = js(BOX + "const q=document.getElementById('queueCard');if(!q.classList.contains('visible'))return null;return new Promise(r=>setTimeout(()=>r({q:b(document.getElementById('queueChips')),s:b(s),c:b(document.getElementById('composerBox')),var:document.documentElement.style.cssText,bot:getComputedStyle(document.querySelector('.hx-replay')).bottom,par:b(document.querySelector('.hx-replay').offsetParent),on:q.classList.contains('visible')}),1500))")
pshot("sd-phone-5-queue-and-strip")
check(v and v["on"] and v["s"]["b"] <= v["q"]["t"] - 4, "the strip sits above the queue card", v)
js("hxRunReplay.close(true);return 1"); time.sleep(0.4)
check(js("return getComputedStyle(document.documentElement).getPropertyValue('--hx-replay-h')") == "", "closing the strip gives its room back")
# chats archived before the archive went: one row deletes them, after asking
A = list(IDS.values())[-2:]
for x in A: js("return fetch('/api/session/archive',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:'%s',archived:true})}).then(r=>r.status)" % x)
js("clearInterval(window.__busy);return 1"); go(BASE + "/session/" + S1); later(); js(NOBLUR)
js("if(!document.querySelector('.sidebar.mobile-open'))toggleMobileSidebar();return 1")
check(wait("/^Delete 2 archived chats$/.test((document.querySelector('.hx-old-arch')||{}).textContent)", 20), "old archived chats: one row offers to delete them")
time.sleep(1); pshot("sd-phone-6-old-archive"); total = at(0)["n"]
js("document.querySelector('.hx-old-arch').click();return 1"); wait(BTN + ".length", 10)
js(BTN + ".find(b=>/delete/i.test(b.textContent)).click();return 1")
check(wait("!document.querySelector('.hx-old-arch')", 30), "and the row goes once they're deleted")
check([js("return fetch('/api/session?session_id=%s').then(r=>r.status)" % x) for x in A] == [404, 404] and at(0)["n"] == total, "they are gone, the other chats stay")
js("closeMobileSidebar();return 1"); time.sleep(.6)
e = [x for x in errs() if "JS " in x or "PROMISE" in x]
check(not e, "no page errors", e)
js("clearInterval(window.__busy);toggleMobileSidebar();return 1"); wait(ROWS + "[2].getBoundingClientRect().left>=0"); time.sleep(1.5); js(NOBLUR); pull(2, range(-8, -104, -6), hold=True); pshot("sd-phone-1-swipe")
cdp("Page.close")
print("RESULT", "FAILED: " + "; ".join(fails) if fails else "ALL PASSED")
'''

if __name__ == "__main__":
    notes.main(HEAD + BODY)
