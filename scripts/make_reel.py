"""Instagram reels of the live app (1080x1920): an upbeat-music version and a voiceover version
from the same recording. Same style as the QR Dine live reels (scripts in ../qr-dine-demo/scripts).

Needs the app running with real AI and an access code, e.g. on http://localhost:8200, plus:
    pip install playwright edge-tts numpy      (uses installed Microsoft Edge; ffmpeg on PATH)

    set REEL_BASE_URL=http://localhost:8200
    set REEL_ACCESS_CODE=...
    backend\\.venv\\Scripts\\python scripts\\make_reel.py

Output (social-media-posts/instagram-reels/):
    docuflow-live-reel-upbeat.mp4, docuflow-live-reel-voiceover.mp4, live-reel-cover.png
Each run uploads 5 test invoices (real AI, a few cents) - use a fresh database so they aren't duplicates.
"""

import asyncio
import base64
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

import edge_tts
import numpy as np
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BASE = os.environ.get("REEL_BASE_URL", "http://localhost:8200").rstrip("/")
CODE = os.environ.get("REEL_ACCESS_CODE", "")
TEST = ROOT / "test-invoices"
OUT = ROOT / "social-media-posts" / "instagram-reels"
STAGE_DIR = ROOT / "frontend" / "out" / "_reel"   # served by the app itself (same origin as the iframe)
W, H, FPS, SR = 1080, 1920, 30, 44100
APP_W, SCALE = 1280, 976 / 1280   # the app renders at a real desktop width, then the frame is scaled down
FAST = 6            # speed-up while the AI is working
VOICE, RATE = "en-US-AvaNeural", "+4%"
FONT = '<link href="https://fonts.googleapis.com/css2?family=Poppins:wght@400;500;600;700;800&display=swap" rel="stylesheet">'
GRAD = "linear-gradient(135deg,#000000 0%,#1d0010 35%,#3a0021 55%,#730041 100%)"

# (step number or None, on-screen caption, voiceover line)
STEPS = {
    "intro": (None, "", "Meet an AI agent that does invoice data entry for you."),
    "inbox": (1, "Every invoice lands in one inbox", "Every invoice and receipt lands in one inbox, already read by the AI."),
    "drop": (2, "Drop in PDFs or phone photos", "Just drop in PDFs, or phone photos of your bills."),
    "read": (3, "AI reads every field and checks the math", "The AI reads the vendor, dates, items, tax and total, and checks that every number adds up."),
    "auto": (4, "Clean invoices are approved automatically", "Clean invoices are approved automatically. No typing at all."),
    "detail": (5, "The invoice next to the extracted data", "Here's the original invoice, right next to the data the AI extracted."),
    "bad": (6, "Now an invoice with a wrong total", "Now, an invoice whose printed total is wrong."),
    "flag": (7, "Flagged for review, not approved", "The AI double checks it, and flags it for review instead of guessing."),
    "fix": (8, "Fix it in one click and approve", "A quick fix, one click to approve, and the next invoice opens."),
    "dash": (9, "See where the money goes", "And the dashboard shows exactly where your money goes."),
    "end": (None, "", "Want this for your business? DM us, DocuFlow."),
}

INTRO_HTML = ('<div class="k">Live demo</div><h1>AI Invoice<br><span>Processing Agent</span></h1>'
              '<p>Reads invoices · checks the math · fixes its own mistakes</p>')
END_HTML = ('<div class="k">Built by our team</div><h1>Want this for<br><span>your business?</span></h1>'
            '<p>DM us “DOCUFLOW” for the live demo link &amp; access code.</p>')

TRAY = ["test-invoice-1.png", "test-invoice-2.png", "test-invoice-4.png", "test-invoice-5.pdf"]
BAD = "test-invoice-3.png"

STAGE_HTML = f"""<!doctype html><html><head><meta charset="utf-8">{FONT}<style>
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{width:{W}px;height:{H}px;overflow:hidden}}
body{{font-family:Poppins,sans-serif;color:#fff;background:{GRAD};position:relative}}
.glow{{position:absolute;border-radius:50%;filter:blur(100px);background:#b3005f;opacity:.3;width:640px;height:640px;right:-260px;bottom:-200px}}
.cap{{position:absolute;top:58px;left:0;right:0;text-align:center;font-size:32px;font-weight:700;padding:0 50px;line-height:1.3;transition:opacity .35s}}
.cap .n{{display:inline-grid;place-items:center;width:46px;height:46px;border-radius:14px;background:#ff8fc7;color:#3a0021;margin-right:14px;font-size:24px;vertical-align:middle}}
.lbl{{position:absolute;font-size:17px;font-weight:600;letter-spacing:.14em;text-transform:uppercase;color:#ff8fc7}}
.desk{{position:absolute;left:40px;top:174px;padding:12px;border-radius:22px;background:#0c0008;box-shadow:0 30px 90px rgba(0,0,0,.6),0 0 0 2px rgba(255,255,255,.14)}}
.desk .vp{{width:976px;height:1240px;overflow:hidden;border-radius:10px;background:#121211}}
.desk iframe{{display:block;width:{APP_W}px;height:{round(1240 / SCALE)}px;border:0;transform:scale({SCALE});transform-origin:0 0}}
.tray{{position:absolute;left:40px;right:40px;top:1500px;display:flex;gap:18px;align-items:flex-end}}
.doc{{width:96px;height:124px;border-radius:10px;background:#fff top/100% auto no-repeat;box-shadow:0 10px 30px rgba(0,0,0,.5);transition:opacity .3s}}
.doc.pdf{{display:grid;place-items:center;background:#fff;color:#c4002f;font-weight:800;font-size:26px}}
.doc.gone{{opacity:.15}}
.fly{{position:absolute;z-index:8;border-radius:10px;box-shadow:0 20px 50px rgba(0,0,0,.6);transition:all .9s cubic-bezier(.4,0,.2,1)}}
#cur{{position:absolute;left:540px;top:2100px;width:34px;height:34px;margin:-17px 0 0 -17px;border-radius:50%;background:rgba(255,255,255,.9);
  box-shadow:0 0 0 3px rgba(255,143,199,.9),0 6px 18px rgba(0,0,0,.45);transition:left .55s cubic-bezier(.4,0,.2,1),top .55s cubic-bezier(.4,0,.2,1),transform .12s;z-index:10;pointer-events:none}}
#cur.down{{transform:scale(.72)}}
.rip{{position:absolute;width:34px;height:34px;margin:-17px 0 0 -17px;border-radius:50%;border:3px solid #ff8fc7;z-index:9;pointer-events:none;animation:rip .6s ease-out forwards}}
@keyframes rip{{to{{transform:scale(2.6);opacity:0}}}}
.over{{position:absolute;inset:0;z-index:20;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;background:{GRAD};transition:opacity .7s}}
.over .k{{font-size:26px;font-weight:600;letter-spacing:.16em;text-transform:uppercase;color:#ff8fc7}}
.over h1{{font-size:92px;font-weight:800;line-height:1.08;letter-spacing:-.015em;margin-top:18px}}
.over h1 span{{color:#ff8fc7}}
.over p{{font-size:34px;color:#ecd6e3;margin-top:24px;padding:0 70px;line-height:1.4}}
.hide{{opacity:0;pointer-events:none}}
</style></head><body><div class="glow"></div>
<div class="cap" id="cap"></div>
<div class="lbl" style="left:52px;top:142px" id="l1">DocuFlow AI · Inbox</div>
<div class="desk"><div class="vp"><iframe name="app" src="/"></iframe></div></div>
<div class="lbl" style="left:52px;top:1466px">Your invoices · PDFs &amp; phone photos</div>
<div class="tray" id="tray">
  {"".join(f'<div class="doc{" pdf" if f.endswith(".pdf") else ""}" id="d{i}" style="{"" if f.endswith(".pdf") else f"background-image:url({f})"}">{"PDF" if f.endswith(".pdf") else ""}</div>' for i, f in enumerate(TRAY + [BAD]))}
</div>
<div id="cur"></div>
<div class="over" id="over">{INTRO_HTML}</div>
<script>
function cap(n, t) {{ const c = document.getElementById('cap'); c.style.opacity = 0;
  setTimeout(() => {{ c.innerHTML = n ? `<span class="n">${{n}}</span>${{t}}` : t; c.style.opacity = 1; }}, 300); }}
function moveTo(x, y) {{ const c = document.getElementById('cur'); c.style.left = x + 'px'; c.style.top = y + 'px'; }}
function press(x, y) {{ const c = document.getElementById('cur'); c.classList.add('down'); setTimeout(() => c.classList.remove('down'), 160);
  const r = document.createElement('div'); r.className = 'rip'; r.style.left = x + 'px'; r.style.top = y + 'px';
  document.body.appendChild(r); setTimeout(() => r.remove(), 700); }}
function over(show, html) {{ const o = document.getElementById('over'); if (html) o.innerHTML = html; o.classList.toggle('hide', !show); }}
function fly(ids, x, y) {{  // copies of the tray documents fly into the upload box
  ids.forEach((id, k) => {{ const d = document.getElementById(id), r = d.getBoundingClientRect(), f = d.cloneNode(true);
    f.removeAttribute('id'); f.className += ' fly'; Object.assign(f.style, {{left: r.left + 'px', top: r.top + 'px', width: r.width + 'px', height: r.height + 'px'}});
    document.body.appendChild(f); d.classList.add('gone');
    setTimeout(() => Object.assign(f.style, {{left: (x - 40 + k * 14) + 'px', top: (y - 50 + k * 8) + 'px', width: '80px', height: '104px', opacity: .0}}), 30 + k * 90);
    setTimeout(() => f.remove(), 1300); }}); }}
</script></body></html>"""


# ---------- voice ----------
def decode(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(raw, np.int16).astype(float) / 32768
    nz = np.flatnonzero(np.abs(x) > 0.01)                  # trim the TTS lead-in/out silence
    return x[nz[0]:nz[-1] + 1] if len(nz) else x


def synth_lines(work: Path) -> dict[str, np.ndarray]:
    clips = {}
    for key, (_, _, text) in STEPS.items():
        mp3 = work / f"vo-{key}.mp3"
        asyncio.run(edge_tts.Communicate(text, VOICE, rate=RATE).save(str(mp3)))
        clips[key] = decode(mp3)
    return clips


# ---------- record ----------
class Clock:
    """Maps real time to video time: stretches of AI waiting are played FAST x quicker."""

    def __init__(self):
        self.fast: list[list[float]] = []

    def start_fast(self):
        self.fast.append([time.time(), None])

    def end_fast(self):
        self.fast[-1][1] = time.time()

    def video(self, t: float) -> float:
        out = t
        for a, b in self.fast:
            b = b if b is not None else time.time()
            out -= max(0.0, min(t, b) - a) * (1 - 1 / FAST)
        return out


def api(path: str):
    with urllib.request.urlopen(BASE + path, timeout=30) as r:
        return json.loads(r.read())


def record(work: Path, vo_len: dict[str, float]):
    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    (STAGE_DIR / "index.html").write_text(STAGE_HTML, encoding="utf-8")
    for f in TRAY + [BAD]:
        if not f.endswith(".pdf"):
            shutil.copy(TEST / f, STAGE_DIR / f)
    frames, cue = [], {}
    clock = Clock()
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=2, color_scheme="dark")
        ctx.add_init_script(f"try {{ localStorage.setItem('docuflow.accessCode', {json.dumps(CODE)}); }} catch (e) {{}}")
        page = ctx.new_page()
        page.goto(BASE + "/_reel/")
        page.wait_for_load_state("networkidle")
        app = page.frame(name="app")
        zoom = lambda: None   # not needed: the iframe itself is scaled
        app.wait_for_load_state("networkidle")
        zoom()
        app.get_by_text("Drop invoices here").wait_for()
        page.wait_for_timeout(1500)

        cdp = ctx.new_cdp_session(page)

        def on_frame(ev):
            path = work / f"f{len(frames):05d}.jpg"
            path.write_bytes(base64.b64decode(ev["data"]))
            frames.append((ev["metadata"]["timestamp"], path))
            cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
        cdp.on("Page.screencastFrame", on_frame)
        cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 92, "maxWidth": W, "maxHeight": H})

        wait = page.wait_for_timeout

        def step(key):
            n, text, _ = STEPS[key]
            cue[key] = time.time()
            if text:
                page.evaluate("([n,t]) => cap(n,t)", [n, text])

        def hold(key, extra=0.5):
            """Stay on this step until its voiceover line has finished (in video time)."""
            need = clock.video(cue[key]) + 0.35 + vo_len[key] + extra
            left = need - clock.video(time.time())
            if left > 0:
                wait(int(left * 1000))

        frame_box = lambda: page.locator("iframe[name=app]").bounding_box()

        def center(loc):
            r = loc.evaluate("e => { const b = e.getBoundingClientRect(); return [b.x, b.y, b.width, b.height]; }")
            f = frame_box()
            return f["x"] + (r[0] + r[2] / 2) * SCALE, f["y"] + (r[1] + r[3] / 2) * SCALE

        def point(loc, press=False):
            loc.scroll_into_view_if_needed()
            wait(250)
            x, y = center(loc)
            page.evaluate("([x,y]) => moveTo(x,y)", [x, y])
            wait(650)
            if press:
                page.evaluate("([x,y]) => press(x,y)", [x, y])
            return x, y

        def tap(loc, after=700):
            point(loc, press=True)
            loc.click()
            wait(after)

        def scroll(dy, ms=1100):
            app.evaluate(f"window.scrollBy({{top:{dy},behavior:'smooth'}})")
            wait(ms)

        def upload(names, tray_ids):
            x, y = point(page.locator(f"#{tray_ids[0]}"), press=True)
            dx, dy = center(app.get_by_text("Drop invoices here"))
            page.evaluate("([ids,x,y]) => fly(ids,x,y)", [tray_ids, dx, dy])
            page.evaluate("([x,y]) => moveTo(x,y)", [dx, dy])
            wait(1000)
            page.evaluate("([x,y]) => press(x,y)", [dx, dy])
            app.locator('input[type="file"]').set_input_files([str(TEST / f) for f in names])

        def wait_done(names, timeout=180):
            deadline = time.time() + timeout
            while time.time() < deadline:
                docs = {d["filename"]: d for d in api("/api/documents?limit=200") if d["filename"] in names}
                if len(docs) == len(names) and all(d["status"] not in ("queued", "processing") for d in docs.values()):
                    return docs
                wait(1200)
            raise SystemExit(f"timed out waiting for {names}")

        # 0. intro card
        step("intro")
        wait(1200)
        hold("intro", 0.6)
        page.evaluate("over(false)")
        wait(900)

        # 1. inbox
        step("inbox")
        wait(1200)
        point(app.locator("tbody tr").nth(2))
        scroll(360, 1300)
        scroll(-360, 1100)
        hold("inbox")

        # 2-3. upload four invoices, AI reads them (sped up)
        step("drop")
        upload(TRAY, [f"d{i}" for i in range(len(TRAY))])
        wait(600)
        hold("drop", 0.2)
        step("read")
        page.evaluate(f"moveTo({W // 2}, {H + 150})")
        clock.start_fast()
        wait_done(TRAY)
        wait(3300)                       # the inbox refreshes every 3 s
        clock.end_fast()
        hold("read", 0.3)

        # 4. approved
        step("auto")
        point(app.get_by_role("link", name="test-invoice-1.png"))
        wait(1200)
        hold("auto")

        # 5. one invoice in detail
        step("detail")
        page.evaluate("document.getElementById('l1').textContent = 'DocuFlow AI · Review'")
        tap(app.get_by_role("link", name="test-invoice-1.png"), 300)
        app.get_by_text("Extracted data").wait_for()
        zoom()
        wait(900)
        point(app.get_by_text("Vendor", exact=True))
        scroll(520, 1400)
        point(app.get_by_text("Line items", exact=True))
        hold("detail")

        # 6. invoice with a wrong total -> flagged
        step("bad")
        tap(app.get_by_role("link", name="← Inbox"), 300)
        page.evaluate("document.getElementById('l1').textContent = 'DocuFlow AI · Inbox'")
        app.get_by_text("Drop invoices here").wait_for()
        zoom()
        wait(500)
        upload([BAD], [f"d{len(TRAY)}"])
        wait(500)
        hold("bad", 0.1)
        page.evaluate(f"moveTo({W // 2}, {H + 150})")
        clock.start_fast()
        docs = wait_done([BAD])
        wait(3300)
        clock.end_fast()
        step("flag")
        point(app.get_by_role("link", name=BAD))
        wait(500)
        tap(app.get_by_role("link", name=BAD), 300)
        page.evaluate("document.getElementById('l1').textContent = 'DocuFlow AI · Review'")
        app.get_by_text("Checks that need attention").wait_for()
        zoom()
        wait(900)
        point(app.get_by_text("Checks that need attention"))
        hold("flag", 0.3)

        # 7. fix the total and approve
        step("fix")
        data = (api(f"/api/documents/{docs[BAD]['id']}").get("extraction") or {}).get("data") or {}
        expected = round((data.get("subtotal") or 0) + (data.get("tax") or 0), 2)
        total = app.locator("input.font-semibold").first
        total.scroll_into_view_if_needed()
        wait(400)
        point(total, press=True)
        total.click(click_count=3)
        total.press_sequentially(f"{expected:.2f}", delay=90)
        wait(900)
        tap(app.get_by_role("button", name="Approve"), 1800)
        zoom()
        hold("fix", 0.2)

        # 8. dashboard
        step("dash")
        page.evaluate("document.getElementById('l1').textContent = 'DocuFlow AI · Dashboard'")
        tap(app.get_by_role("link", name="Dashboard"), 300)
        app.locator(".recharts-wrapper").first.wait_for()
        zoom()
        wait(1200)
        page.evaluate(f"moveTo({W // 2}, {H + 150})")
        scroll(500, 1600)
        hold("dash", 0.3)

        # 9. end card
        page.evaluate("([h]) => over(true, h)", [END_HTML])
        wait(700)
        step("end")
        hold("end", 1.4)
        stop_ts = time.time()
        cdp.send("Page.stopScreencast")
        wait(300)
        browser.close()
    return frames, cue, clock, stop_ts


# ---------- video ----------
def build_video(frames, clock: Clock, stop_ts: float, work: Path, dest: Path) -> tuple[float, float]:
    t0 = clock.video(frames[0][0])
    times = [clock.video(ts) - t0 for ts, _ in frames]
    end = max(times[-1] + 0.5, clock.video(stop_ts) - t0)
    lines = []
    for i, (_, path) in enumerate(frames):
        nxt = times[i + 1] if i + 1 < len(frames) else end
        lines.append(f"file '{path.as_posix()}'\nduration {max(nxt - times[i], 0.001):.4f}")
    lines.append(f"file '{frames[-1][1].as_posix()}'")
    lst = work / "frames.txt"
    lst.write_text("\n".join(lines), encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-vf", f"fps={FPS},scale={W}:{H},format=yuv420p", "-c:v", "libx264", "-preset", "slow", "-crf", "18",
                    str(dest)], check=True)
    return t0, end


# ---------- music: upbeat 112 BPM, generated (same recipe as QR Dine's remix_music.py) ----------
BPM = 112
BEAT = 60 / BPM
_rng = np.random.default_rng(7)
_hz = lambda m: 440 * 2 ** ((m - 69) / 12)


def _add(buf, sig, t):
    s = int(t * SR)
    if s >= len(buf):
        return
    e = min(s + len(sig), len(buf))
    buf[s:e] += sig[:e - s]


def _env(n, a, d):
    t = np.arange(n) / SR
    return np.minimum(1, t / a) * np.exp(-t / d), t


def _kick():
    e, t = _env(int(.3 * SR), .002, .09)
    return np.sin(2 * np.pi * np.cumsum(45 + 75 * np.exp(-t / .04)) / SR) * e


def _clap():
    n = int(.18 * SR)
    e, _ = _env(n, .001, .045)
    return np.convolve(_rng.standard_normal(n), [1, -0.6], mode="same") * e * 0.35


def _hat():
    n = int(.05 * SR)
    e, _ = _env(n, .001, .012)
    return np.diff(_rng.standard_normal(n + 1)) * e * 0.12


def _tone(m, dur, a, d, harm):
    e, t = _env(int(dur * SR), a, d)
    f = _hz(m)
    return sum(w * np.sin(2 * np.pi * f * (k + 1) * t) for k, w in enumerate(harm)) * e


def _pad(ms, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    e = np.minimum(1, t / .6) * np.minimum(1, (dur - t) / .6)
    return sum(np.sin(2 * np.pi * _hz(m) * t) + .4 * np.sin(2 * np.pi * _hz(m) * 1.004 * t) for m in ms) * e


def music(seconds: float) -> np.ndarray:
    n = int(seconds * SR)
    drums, bas, mel, pads = (np.zeros(n) for _ in range(4))
    prog = [(48, [60, 64, 67]), (43, [59, 62, 67]), (45, [60, 64, 69]), (41, [60, 65, 69])]   # C G Am F
    bar = 4 * BEAT
    k, c, h = _kick(), _clap(), _hat()
    b = 0
    while b * bar < seconds:
        t0 = b * bar
        root, ch = prog[b % 4]
        _add(pads, _pad(ch, bar), t0)
        for i in range(8):
            t = t0 + i * BEAT / 2
            if b >= 2:
                if i % 2 == 0:
                    _add(drums, k, t)
                if i in (2, 6):
                    _add(drums, c, t)
                _add(drums, h * (1.0 if i % 2 else .55), t)
            if b >= 1:
                _add(bas, _tone(root - 12 if i % 2 == 0 else root, BEAT / 2, .005, .18, [1, .25]), t)
            arp = [ch[0] + 12, ch[1] + 12, ch[2] + 12, ch[1] + 12, ch[0] + 24, ch[2] + 12, ch[1] + 12, ch[2] + 12][i]
            _add(mel, _tone(arp, .5, .003, .16, [1, .35, .12]), t)
        b += 1
    mix = drums * .55 + bas * .22 + mel * .09 + pads * .03
    t = np.arange(n) / SR
    mix *= np.clip(np.minimum(t / 1.5, (seconds - t) / 3.0), 0, 1)
    mix = np.tanh(mix / (np.abs(mix).max() or 1) * 1.6) / np.tanh(1.6)
    return mix * 0.2


def write_wav(x: np.ndarray, dest: Path):
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(dest), "wb") as w:
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes(np.repeat(pcm[:, None], 2, axis=1).tobytes())


def mux(video: Path, audio: Path, dest: Path):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(dest)], check=True)


# ---------- cover ----------
def cover(still: Path, work: Path, dest: Path):
    html = f"""<!doctype html><html><head><meta charset="utf-8">{FONT}<style>
*{{box-sizing:border-box;margin:0;padding:0}} html,body{{width:{W}px;height:{H}px;overflow:hidden}}
body{{font-family:Poppins,sans-serif;color:#fff;background:linear-gradient(135deg,#000 0%,#730041 100%);display:flex;flex-direction:column;
align-items:center;justify-content:center;padding:0 80px;gap:50px;text-align:center}}
.k{{font-size:26px;font-weight:600;letter-spacing:.16em;text-transform:uppercase;color:#ff8fc7}}
h1{{font-size:96px;font-weight:800;line-height:1.08;letter-spacing:-.015em;margin:18px 0 26px}} h1 span{{color:#ff8fc7}}
p{{font-size:32px;color:#ecd6e3;line-height:1.45}}
.shot{{position:relative;width:660px;height:1020px;border-radius:26px;overflow:hidden;box-shadow:0 40px 110px rgba(0,0,0,.6),0 0 0 3px rgba(255,255,255,.16)}}
.shot img{{display:block;width:100%;height:100%;object-fit:cover;object-position:top}}
.play{{position:absolute;left:50%;top:50%;width:150px;height:150px;margin:-75px 0 0 -75px;border-radius:50%;background:rgba(255,255,255,.95);
box-shadow:0 20px 60px rgba(0,0,0,.5);display:grid;place-items:center}}
.play:after{{content:"";margin-left:12px;border-left:50px solid #730041;border-top:30px solid transparent;border-bottom:30px solid transparent}}
</style></head><body><div><div class="k">Live demo</div><h1>AI Invoice<br><span>Processing Agent</span></h1>
<p>Watch the AI read invoices, catch a wrong total and fill the dashboard.</p></div>
<div class="shot"><img src="{still.as_uri()}"><div class="play"></div></div></body></html>"""
    f = work / "cover.html"
    f.write_text(html, encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        pg = browser.new_page(viewport={"width": W, "height": H})
        pg.goto(f.as_uri())
        pg.wait_for_load_state("networkidle")
        pg.wait_for_timeout(400)
        pg.screenshot(path=str(dest))
        browser.close()


def main():
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg not found on PATH")
    if not CODE:
        raise SystemExit("Set REEL_ACCESS_CODE")
    OUT.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="docuflow-reel-"))
    clips = synth_lines(work)
    vo_len = {k: len(v) / SR for k, v in clips.items()}
    frames, cue, clock, stop_ts = record(work, vo_len)
    silent = work / "video.mp4"
    t0, secs = build_video(frames, clock, stop_ts, work, silent)
    starts = {k: clock.video(ts) - t0 + 0.35 for k, ts in cue.items()}

    # upbeat: music only
    up_wav = work / "upbeat.wav"
    write_wav(music(secs), up_wav)
    mux(silent, up_wav, OUT / "docuflow-live-reel-upbeat.mp4")

    # voiceover: voice lines at each step, music ducked under the voice
    n = int(secs * SR)
    voice = np.zeros(n)
    keys = list(STEPS)
    for i, key in enumerate(keys):
        s = int(starts[key] * SR)
        clip = clips[key]
        voice[s:s + len(clip)] += clip[:max(0, n - s)]
        nxt = starts[keys[i + 1]] if i + 1 < len(keys) else secs
        end = starts[key] + len(clip) / SR
        print(f"{starts[key]:5.1f}-{end:5.1f}s  {STEPS[key][2]}" + ("   <-- overlaps next line" if end > nxt - 0.1 else ""))
    voice = voice / (np.abs(voice).max() or 1) * 0.85
    talking = np.convolve((np.abs(voice) > 0.02).astype(float), np.ones(int(.25 * SR)), mode="same") > 0
    duck = np.convolve(np.where(talking, 0.35, 1.0), np.ones(4000) / 4000, mode="same")
    vo_wav = work / "voiceover.wav"
    write_wav(music(secs) * duck + voice, vo_wav)
    mux(silent, vo_wav, OUT / "docuflow-live-reel-voiceover.mp4")

    # cover: the wrong total highlighted on the review screen, just before it is fixed
    target = cue["fix"] + 1.0
    still = min(frames, key=lambda f: abs(f[0] - target))[1]
    cover(still, work, OUT / "live-reel-cover.png")
    shutil.rmtree(STAGE_DIR, ignore_errors=True)
    print(f"{secs:.1f}s  ->  {OUT.relative_to(ROOT)}  (frames in {work})")


if __name__ == "__main__":
    main()
