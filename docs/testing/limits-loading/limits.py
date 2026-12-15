"""Acceptance test: the / command list and loading placeholders wear Tabbie's look, and /limit shows numbers at once.

The throwaway WebUI of sent-notes, as an iPhone 15 Pro Max and on desktop. /limit's answer is held back in the page to stand
in for slow accounts: the first time a skeleton shows, after that the last numbers, then the fresh ones in their place.
Run:  docs/testing/headless-chrome && python3 docs/testing/limits-loading/limits.py [shots_dir]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sent-notes"))
import notes  # noqa: E402

HEAD = notes.DRIVER.split("def run(tag, sid):")[0]
BODY = r'''
S1 = list(IDS.values())[0]
LIM = r"""(()=>{const f=window.fetch;window.__lim={n:0,hold:[],pct:20,age:0};window.fetch=async function(u,o){const s=String(u&&u.url||u);
 if(s.includes('/api/commands/exec')){const cmd=JSON.parse(o.body).command;window.__lim.n++;window.__lim.last=cmd;await new Promise(r=>window.__lim.hold.push(r));
  const rows=[['Claude Max 20x','5h session',window.__lim.pct],['Claude Max 20x','7d all models',41],['Higgsfield Pro','credits',null]].map(([service,w,pct])=>({service,window:w,pct,used:null,limit:null,resets_at:new Date(Date.now()+36e5).toISOString(),note:pct==null?'243 credits left':'',stale_seconds:null}));
  const age=/refresh/.test(cmd)?0:window.__lim.age;
  return new Response(JSON.stringify({output:'```tabbie-limits\n'+JSON.stringify({v:1,as_of:Date.now()/1000-age,rows})+'\n```\n\n**Usage limits**'}),{headers:{'Content-Type':'application/json'}})}
 return f.apply(this,arguments)};})()"""
ASK = "window.__t=performance.now();window.__seen=0;window.__p=executeAgentPluginCommand('/limit',{name:'limit'}).then(o=>{window.__out=o});(function f(){const e=document.querySelector('.hx-lim-skel');if(e){window.__seen=performance.now()-window.__t;return}requestAnimationFrame(f)})();return 1"
def run(tag):
    # the / list
    js("const m=document.getElementById('msg');m.focus();m.value='/';m.dispatchEvent(new Event('input',{bubbles:true}));return 1")
    check(wait("document.querySelectorAll('#cmdDropdown.open .cmd-item').length>3", 15), f"{tag}: / opens the command list")
    time.sleep(0.6)
    v = js("const d=document.getElementById('cmdDropdown'),s=getComputedStyle(d),i=d.querySelector('.cmd-item.selected'),q=getComputedStyle(i),r=d.getBoundingClientRect(),c=document.getElementById('composerBox').getBoundingClientRect();return {border:s.borderTopWidth,radius:parseFloat(s.borderRadius),bar:d.offsetWidth-d.clientWidth,outline:q.outlineStyle,sel:q.backgroundColor,row:i.getBoundingClientRect().height,over:r.bottom<=c.top+1,fits:r.left>=0&&r.right<=innerWidth,bg:s.backgroundColor}")
    check(v["border"] == "0px" and v["radius"] >= 20 and v["bar"] == 0 and v["outline"] == "none" and v["sel"] != "rgba(0, 0, 0, 0)" and v["row"] >= 44 and v["over"] and v["fits"], f"{tag}: it has Tabbie's look (rounded, no lines, no scrollbar, soft highlight)", v)
    pshot(f"ll-{tag}-1-slash")
    js("navigateCmdDropdown(1);return 1"); check(js("return [...document.querySelectorAll('#cmdDropdown .cmd-item')].findIndex(e=>e.classList.contains('selected'))") == 1, f"{tag}: the arrow keys still move through it")
    js("hideCmdDropdown();const m=document.getElementById('msg');m.value='';m.blur();return 1")
    # /limit the first time: a skeleton at once
    js("localStorage.removeItem('hx-limits-last-v1');" + LIM + ";return 1"); js(ASK)
    check(wait("document.querySelector('.hx-lim-skel .hx-sk')", 5), f"{tag}: /limit the first time shows placeholders at once")
    v = js("const s=getComputedStyle(document.querySelector('.hx-lim-skel .hx-sk'));return {img:s.backgroundImage,anim:s.animationName}")
    check("123, 92, 255" in v["img"] and v["anim"] == "hx-sk-sheen", f"{tag}: in Tabbie's colours", v)
    pshot(f"ll-{tag}-2-skeleton")
    js("window.__lim.hold.shift()();return 1"); wait("window.__out", 10)
    js("localStorage.setItem('hx-limits-last-v1',JSON.stringify({asOf:Date.now()-6e5,rows:[{service:'Claude Max 20x',window:'5h session',pct:12,used:null,limit:null,resetsAt:Date.now()+36e5,note:'',stale:null}]}));return 1")
    js("window.__out=null;window.__lim.age=600;" + ASK)
    check(wait("document.querySelector('.hx-lim-skel.has-last')", 5), f"{tag}: after that the last numbers show at once, not placeholders")
    v = js("const e=document.querySelector('.hx-lim-skel');return {t:e.innerText,busy:!!e.querySelector('.hx-lim-refresh.is-busy'),ms:window.__seen}")
    check("12%" in v["t"] and v["busy"], f"{tag}: marked as being checked", v); print("  shown after", round(v["ms"]), "ms")
    pshot(f"ll-{tag}-3-last")
    # the reply lands with numbers that are 10 minutes old: the card fetches fresh ones itself, once
    js("window.__lim.hold.shift()();return 1"); wait("window.__out", 10)
    js("window.__lim.pct=64;const seg=document.createElement('div');seg.className='msg-row';seg.innerHTML='<div class=\"assistant-segment\"><div class=\"msg-body\"></div></div>';seg.firstChild.setAttribute('data-raw-text',window.__out);document.getElementById('msgInner').appendChild(seg);return 1")
    check(wait("window.__lim.last==='/limit refresh'&&window.__lim.hold.length===1", 10), f"{tag}: old numbers refresh by themselves")
    js("window.__lim.hold.shift()();return 1")
    check(wait("/64%/.test((document.querySelector('.msg-row .hx-lim')||{}).innerText)", 10), f"{tag}: and change in place")
    time.sleep(1); n = js("return window.__lim.n"); check(n == 3, f"{tag}: asked once, not in a loop", n)
    # every other placeholder
    v = js("const out={};for(const h of ['<div class=\"hx-list-loading\"><i></i></div>','<div class=\"hx-skel\"><i></i></div>','<div class=\"hx-st-skel\"><i></i></div>','<span class=\"hx-csk-l\"></span>','<div class=\"skeleton-row\"><span class=\"skeleton-bar\"></span></div>']){const d=document.createElement('div');d.innerHTML=h;document.body.append(d);const e=d.querySelector('i,.hx-csk-l,.skeleton-bar');out[h.slice(12,28)]=getComputedStyle(e).animationName;d.remove()}return out")
    check(set(v.values()) == {"hx-sk-sheen"}, f"{tag}: every loading placeholder is the same", v)
    e = [x for x in errs() if "JS " in x or "PROMISE" in x]; check(not e, f"{tag}: no page errors", e)
new_tab("about:blank"); cdp("Page.enable"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB); iphone(); go(BASE + "/session/" + S1); later(); run("phone")
cdp("Page.close"); STANDALONE = False
new_tab("about:blank"); cdp("Page.enable"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB)
cdp("Emulation.setDeviceMetricsOverride", width=1360, height=860, deviceScaleFactor=1, mobile=False); go(BASE + "/session/" + S1); later(); run("desktop")
cdp("Page.close")
print("RESULT", "FAILED: " + "; ".join(fails) if fails else "ALL PASSED")
'''

if __name__ == "__main__":
    notes.main(HEAD + BODY)
