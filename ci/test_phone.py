"""Drives the installed app on a virtual phone: real touches through adb, checks through WebView debugging."""
import json, subprocess, sys, time, urllib.request
import websocket

PKG = "com.fatherman.randomoctavepiano"
TAP = '''const C=window.AudioContext, mk=C.prototype.createWaveShaper;
C.prototype.createWaveShaper=function(){const n=mk.call(this),a=this.createAnalyser();a.fftSize=8192;n.connect(a);
 window.loud=()=>{const d=new Float32Array(a.fftSize);a.getFloatTimeDomainData(d);return Math.sqrt(d.reduce((s,v)=>s+v*v,0)/d.length)};return n};
window.errs=[];addEventListener("error",e=>errs.push(String(e.message)));
addEventListener("unhandledrejection",e=>errs.push(String(e.reason)));
addEventListener("pointerdown",e=>{window.lastDown=[e.clientX,e.clientY]},true);'''
fails = []


def check(ok, text):
    print(("ok   " if ok else "FAIL ") + text, flush=True)
    if not ok:
        fails.append(text)


def adb(*args, out=False):
    run = subprocess.run(["adb", *args], capture_output=True, check=True, timeout=90)
    return run.stdout if out else run.stdout.decode(errors="replace")


class Page:
    def __init__(self):
        for _ in range(30):
            pid = subprocess.run(["adb", "shell", "pidof", PKG], capture_output=True, timeout=30).stdout.decode().strip()
            if pid:
                adb("forward", "tcp:9222", "localabstract:webview_devtools_remote_" + pid)
                try:
                    pages = json.load(urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=5))
                    url = [p for p in pages if "androidplatform" in p.get("url", "")][0]["webSocketDebuggerUrl"]
                    self.ws = websocket.create_connection(url, timeout=60, suppress_origin=True)
                    self.n = 0
                    return
                except Exception as error:
                    print("waiting for page:", error, flush=True)
            time.sleep(2)
        raise SystemExit("the app's page never appeared")

    def send(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            reply = json.loads(self.ws.recv())
            if reply.get("id") == self.n:
                return reply.get("result", {})

    def js(self, code):
        result = self.send("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            raise RuntimeError(code + " -> " + json.dumps(result["exceptionDetails"])[:400])
        return result["result"].get("value")


def start():
    adb("shell", "am", "start", "-W", "-n", PKG + "/.MainActivity")
    time.sleep(5)
    page = Page()
    page.send("Page.enable")
    page.send("Page.addScriptToEvaluateOnNewDocument", source=TAP)
    page.send("Page.reload")
    time.sleep(4)
    page.js("window.pianoReady")
    return page


def turn(sideways):
    """Tilt the virtual phone the way a hand would."""
    adb("emu", "sensor", "set", "acceleration", "9.81:0:0" if sideways else "0:9.81:0")
    time.sleep(4)


def locate(name):
    """Work out where the page sits on the screen, by tapping it and asking what it felt."""
    global off_x, off_y, scale
    width, height, scale = page.js("[innerWidth, innerHeight, devicePixelRatio]")
    png = adb("exec-out", "screencap", "-p", out=True)
    screen_w, screen_h = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    with open(f"out/{name}.png", "wb") as f:
        f.write(png)
    page.js("window.lastDown=null")
    down = None
    for attempt in range(5):
        adb("shell", "input", "tap", str(screen_w // 2), str(screen_h // 2))
        time.sleep(1.5)
        down = page.js("window.lastDown")
        if down:
            break
        print("tap not felt by the page, try", attempt + 1)
    off_x, off_y = screen_w // 2 - down[0] * scale, screen_h // 2 - down[1] * scale
    # Full screen: no status or navigation bar takes height. Upright, the camera strip sits above the page.
    bars = adb("shell", "dumpsys window | grep -E 'InsetsSource id=.*type=(statusBars|navigationBars)'")
    check("visible=true" not in bars and "visible=false" in bars, f"{name}: full screen, phone bars hidden")
    check(width * scale >= screen_w - 4, f"{name}: page {width * scale:.0f} of {screen_w} pixels wide")
    check(height * scale >= screen_h - 4, f"{name}: page {height * scale:.0f} of {screen_h} pixels high")
    fits = page.js("""(()=>[...document.querySelectorAll('header button,[data-note],#out,#inst,#sub,#hz,#title')].every(e=>{
        const r=e.getBoundingClientRect();return r.left>=0&&r.top>=0&&r.right<=innerWidth+1&&r.bottom<=innerHeight+1}))()""")
    check(fits, f"{name}: every button and key is on screen ({width}x{height})")
    top, right, bottom, left = page.js("""['top','right','bottom','left'].map(k=>
        parseFloat(document.documentElement.style.getPropertyValue('--cut-'+k))||0)""")
    check(top + right + bottom + left > 0, f"{name}: page told where the camera is ({top} {right} {bottom} {left})")
    clear = page.js(f"""[...document.querySelectorAll('header button,#title,[data-note]')].filter(e=>e.offsetParent).every(e=>{{
        const r=e.getBoundingClientRect();return r.top>={top}-1&&r.left>={left}-1&&r.right<=innerWidth-{right}+1&&r.bottom<=innerHeight-{bottom}+1}})""")
    check(clear, f"{name}: nothing hides behind the camera")


def point(selector):
    x, y, w, h = page.js(f"(()=>{{const r=document.querySelector('{selector}').getBoundingClientRect();return [r.x,r.y,r.width,r.height]}})()")
    fx, fy = (0.3, 0.85) if "data-note" in selector else (0.5, 0.5)
    return str(int(off_x + (x + w * fx) * scale)), str(int(off_y + (y + h * fy) * scale))


def tap(selector):
    adb("shell", "input", "tap", *point(selector))


def hold(selector, ms):
    x, y = point(selector)
    return subprocess.Popen(["adb", "shell", "input", "swipe", x, y, x, y, str(ms)])


loud = lambda: page.js("window.loud()")

turn(False)
page = start()
check(page.js("innerHeight > innerWidth"), "held upright: opens upright")
locate("upright")


finger = hold('[data-note="G"]', 5000)
time.sleep(2)
check(loud() > 0.005, "upright: a touch on a key makes sound")
finger.wait()
# Upright: keys of normal length at the bottom, sound buttons above them.
key_w, key_h, below = page.js("""(()=>{const k=document.querySelector('.w').getBoundingClientRect();
  return [k.width,k.height,innerHeight-k.bottom]})()""")
check(3.5 <= key_h / key_w <= 6 and below < 24, f"upright: keys {key_h / key_w:.1f} times as long as wide, {below:.0f} px from the bottom")
for button, sound in (("#onlyPure", "pure"), ("#onlyPiano", "piano")):
    tap(button)
    time.sleep(1.5)
    finger = hold('[data-note="A"]', 4000)
    time.sleep(1.5)
    played, level = page.js("window.lastPlayed"), loud()
    check(played["sound"] == sound and level > 0.005, f"upright: {sound} button, then a key, plays {sound} ({level:.3f})")
    named = page.js("document.querySelector('#inst').textContent")
    check(named == {"pure": "Pure tone", "piano": "Piano"}[sound], f"upright: the screen names the instrument ({named})")
    whole = page.js("""(()=>{const b=document.querySelector('.read').getBoundingClientRect();
      return ['out','inst','hz'].every(i=>{const e=document.getElementById(i),r=e.getBoundingClientRect();
        return r.height>0&&r.top>=b.top-1&&r.bottom<=b.bottom+1&&e.scrollWidth<=e.clientWidth+1})})()""")
    size = page.js("parseFloat(getComputedStyle(document.querySelector('#out')).fontSize)")
    check(whole and size > 120, f"upright: the whole note shows, {size:.0f} point letters")
    finger.wait()
    time.sleep(1)
# More sounds: holds the mix picked in settings; Piano and Pure tone never change it.
saved_mix = lambda: page.js("JSON.parse(localStorage.getItem('rop.settings.v1')).loadout")
is_open = lambda: page.js("document.body.classList.contains('open')")
tap("#moreSounds")
time.sleep(1.5)
check(is_open(), "More sounds with no mix yet opens settings")
for box in ("#snd-cello", "#snd-piano"):
    tap(box)
    time.sleep(1)
tap("#close")
time.sleep(1)
tap("#onlyPiano")
time.sleep(1)
check(saved_mix() == ["cello"], f"Piano button keeps the mix {saved_mix()}")
tap("#moreSounds")
time.sleep(1.5)
check(not is_open(), "one tap on More sounds does not open settings")
finger = hold('[data-note="G"]', 3000)
time.sleep(1.5)
check(page.js("window.lastPlayed.sound") == "cello", "one tap on More sounds plays the mix")
check(page.js("document.querySelector('#inst').textContent") == "Cello", "upright: Cello is named on screen")
with open("out/note.png", "wb") as f:
    f.write(adb("exec-out", "screencap", "-p", out=True))
finger.wait()
page.js("(()=>{const b=document.querySelector('#moreSounds');b.click();b.click()})()")
time.sleep(1)
check(is_open(), "double tap on More sounds opens settings")
tap("#close")
time.sleep(1)
tap("#onlyPiano")
time.sleep(1)
before = page.js("window.lastPlayed")
turn(True)
check(page.js("innerWidth > innerHeight"), "turned sideways: the piano turns with it")
check(page.js("window.lastPlayed") == before, "turning does not restart the app")
locate("sideways")

# Every packed sound must load from inside the app and decode on Android.
bad = page.js('''(async()=>{const bad=[];const ctx=new AudioContext();
 for(const id of Object.keys(window.SOUNDS)){try{const pack=await (await fetch("s/"+id+".json")).json();
  for(const b64 of Object.values(pack)){const bytes=Uint8Array.from(atob(b64),c=>c.charCodeAt(0));
   const buf=await ctx.decodeAudioData(bytes.buffer); if(!(buf.duration>0.1)) throw new Error("empty");}}
  catch(e){bad.push(id+": "+e.message)}} await ctx.close(); return bad})()''')
check(bad == [], f"all recorded sounds load and decode {bad}")

finger = hold('[data-note="C"]', 6000)
time.sleep(2)
level = loud()
first = page.js("window.lastPlayed")
check(bool(first) and level > 0.005, f"a real touch on a key makes sound {first} {level:.4f}")
finger.wait()
time.sleep(2)
finger = hold("#replay", 4000)
time.sleep(1.5)
check(loud() > 0.005, "finger held on Replay: the note plays")
finger.wait()
time.sleep(1)
check(loud() < 0.003, "finger lifted from Replay: silent")
tap("#replay")
time.sleep(1)
check(loud() < 0.003, "quick tap on Replay: stops like a key")

tap("#pedal")
time.sleep(0.5)
check(page.js("document.querySelector('#pedal').textContent") == "Pedal on", "tapping Pedal locks it on")
tap("#replay")
time.sleep(4)
check(loud() > 0.01, "locked pedal keeps a tapped Replay ringing")
tap('[data-note="E"]')
time.sleep(5)
check(loud() > 0.01, "locked pedal keeps the note after 5 s")

adb("shell", "input", "keyevent", "KEYCODE_HOME")
time.sleep(3)
check(page.js("document.hidden") is True and loud() < 0.003, "leaving the app stops the sound")
adb("shell", "am", "start", "-W", "-n", PKG + "/.MainActivity")
time.sleep(3)

with open("out/screen.png", "wb") as f:
    f.write(adb("exec-out", "screencap", "-p", out=True))
tap("#gear")
time.sleep(1)
page.js("document.querySelector('#regular').scrollIntoView({block:'center'})")
time.sleep(1)
tap("#regular")
time.sleep(1)
with open("out/settings.png", "wb") as f:
    f.write(adb("exec-out", "screencap", "-p", out=True))
saved = page.js("localStorage.getItem('rop.settings.v1')")
check(bool(saved) and '"hi":7' in saved, f"a setting is saved {saved}")
check(page.js("window.errs") == [], f"no page errors {page.js('window.errs')}")

# Custom background and text bubbles, with real touches.
def show(selector):
    page.js(f"document.querySelector('{selector}').scrollIntoView({{block:'center'}})")
    time.sleep(1)


look = lambda: page.js("JSON.parse(localStorage.getItem('rop.settings.v1')).look")
show("#bgOn")
tap("#bgOn")
time.sleep(1)
check("gradient" in page.js("getComputedStyle(document.body).backgroundImage"), "background switch shows a gradient")
show("#wheel")
first_color = look()["colors"][0]
x, y, w, h = page.js("(()=>{const r=document.querySelector('#wheel').getBoundingClientRect();return [r.x,r.y,r.width,r.height]})()")
adb("shell", "input", "tap", str(int(off_x + (x + w * 0.97) * scale)), str(int(off_y + (y + h * 0.5) * scale)))
time.sleep(1.5)
check(look()["colors"][0] != first_color, f"touching the color wheel picks a color {look()['colors'][0]}")
show("#textOn")
tap("#textOn")
time.sleep(1)
check(page.js("document.body.classList.contains('bubbles')"), "text switch puts bubbles behind the text")
with open("out/colors_settings.png", "wb") as f:
    f.write(adb("exec-out", "screencap", "-p", out=True))
tap("#close")
time.sleep(1)
turn(False)
finger = hold('[data-note="F"]', 3000)
time.sleep(1.5)
check("px" in page.js("document.body.style.backgroundImage"), "upright: all the colors are fitted above the keys")
check(0.3 < (page.js("window.lastTrim") or 0) < 30, f"the note's volume is evened out (x{page.js('window.lastTrim')})")
with open("out/colors.png", "wb") as f:
    f.write(adb("exec-out", "screencap", "-p", out=True))
finger.wait()
saved = page.js("localStorage.getItem('rop.settings.v1')")

time.sleep(8)
turn(False)
time.sleep(1)
adb("shell", "am", "force-stop", PKG)
time.sleep(2)
page = start()
turn(False)
check(page.js("innerHeight > innerWidth"), "turned back upright")
after = page.js("localStorage.getItem('rop.settings.v1')")
check(after == saved and '"loadout":["cello"]' in after, "settings and the More sounds mix survive closing the app")

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
