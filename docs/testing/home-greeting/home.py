"""Acceptance test: the new-chat greeting ("What are you up to?") sits right under the greeting, which stays
put; and the sidebar never shows a scrollbar.

The throwaway WebUI of sent-notes, as an iPhone 15 Pro Max and on desktop.
Run:  docs/testing/headless-chrome && python3 docs/testing/home-greeting/home.py [shots_dir]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sent-notes"))
import notes  # noqa: E402

HEAD = notes.DRIVER.split("def run(tag, sid):")[0]
BODY = r'''
POS = "const b=s=>{const e=document.querySelector(s),r=e.getBoundingClientRect();return {t:Math.round(r.top),b:Math.round(r.bottom)}};const top=document.querySelector('#mainChat').getBoundingClientRect();return {h:innerHeight,logo:b('#emptyState .empty-logo'),hi:b('#emptyState h2'),sub:b('#emptyState .gx-sub'),box:b('#composerBox'),main:Math.round(top.top)}"
def home(tag):
    go(BASE + "/"); later(); js("newSession();return 1"); wait("document.querySelector('#emptyState .gx-sub')&&document.querySelector('#emptyState .gx-sub').getClientRects().length"); time.sleep(1.5); later()
    v = js(POS); print(tag, json.dumps(v)); pshot("hg-" + tag); return v
new_tab("about:blank"); cdp("Page.enable"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB); iphone()
v = home("phone")
CHECK_PHONE
cdp("Page.close")
STANDALONE = False
new_tab("about:blank"); cdp("Page.enable"); cdp("Page.addScriptToEvaluateOnNewDocument", source=STUB)
cdp("Emulation.setDeviceMetricsOverride", width=1360, height=860, deviceScaleFactor=1, mobile=False)
v = home("desktop")
CHECK_DESKTOP
cdp("Page.close")
print("RESULT", "FAILED: " + "; ".join(fails) if fails else "ALL PASSED")
'''
PHONE = '''check(abs(v["logo"]["t"] - 384) <= 2 and abs(v["hi"]["t"] - 480) <= 2, "phone: mascot and greeting stay where they were", v)
check(-4 <= v["sub"]["t"] - v["hi"]["b"] <= 2, "phone: the second line is right under the greeting", v)'''
DESKTOP = '''check(abs(v["logo"]["t"] - 134) <= 2 and abs(v["hi"]["t"] - 210) <= 2, "desktop: mascot and greeting stay where they were", v)
check(-4 <= v["sub"]["t"] - v["hi"]["b"] <= 2, "desktop: the second line is right under the greeting", v)
BARS = "const l=document.getElementById('sessionList');l.style.maxHeight='120px';const o=[document.querySelector('aside.sidebar'),...document.querySelectorAll('aside.sidebar *')].filter(e=>e.scrollHeight>e.clientHeight+1&&/auto|scroll/.test(getComputedStyle(e).overflowY)).map(e=>[e.id||e.className,getComputedStyle(e).scrollbarWidth,e.offsetWidth-e.clientWidth-parseFloat(getComputedStyle(e).borderLeftWidth)-parseFloat(getComputedStyle(e).borderRightWidth)]);l.scrollTop=40;const ok=l.scrollTop>0;l.style.maxHeight='';return {o,ok}"
b = js(BARS)
check(b["ok"] and b["o"] and all(x[1] == "none" and x[2] <= 0 for x in b["o"]), "the sidebar scrolls without a scrollbar", b)'''

if __name__ == "__main__":
    notes.main(HEAD + BODY.replace("CHECK_PHONE", PHONE).replace("CHECK_DESKTOP", DESKTOP))
