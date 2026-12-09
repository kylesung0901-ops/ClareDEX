import os, socket, subprocess, sys, time, urllib.request
from pathlib import Path
sys.path.insert(0, ".")
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")
extra = [p for p in ("/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",) if Path(p).is_dir()]
cur = os.environ.get("LD_LIBRARY_PATH") or ""
os.environ["LD_LIBRARY_PATH"] = ":".join(extra + ([cur] if cur else []))
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
env = dict(os.environ, ADMIN_PASSWORD="shot-pass", CLAREDEX_EVENT_REMINDERS="0",
           CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0")
proc = subprocess.Popen([sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
                        cwd=".", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
base = f"http://127.0.0.1:{port}"
for _ in range(120):
    try:
        urllib.request.urlopen(base + "/api/health", timeout=1); break
    except Exception:
        time.sleep(0.25)
out = Path("../downloads/claredex-v81"); out.mkdir(parents=True, exist_ok=True)
from playwright.sync_api import sync_playwright
UA = ("Mozilla/5.0 (Linux; Android 14; SM-S911N) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36")
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                            has_touch=True, user_agent=UA)
        p = ctx.new_page()
        p.goto(base + "/signup.html", wait_until="domcontentloaded")
        p.click("#viewConsent")
        p.wait_for_selector("#consentModal:not([hidden])")
        p.wait_for_timeout(400)
        p.screenshot(path=str(out / "consent-modal-top-mobile.png"))
        p.evaluate("document.querySelector('#consentModal .modal-body').scrollTop = 99999")
        p.wait_for_timeout(300)
        p.screenshot(path=str(out / "consent-modal-footnote-mobile.png"))
        ctx2 = b.new_context(viewport={"width": 1280, "height": 900})
        p2 = ctx2.new_page()
        p2.goto(base + "/signup.html", wait_until="domcontentloaded")
        p2.click("#viewConsent")
        p2.wait_for_timeout(400)
        p2.evaluate("document.querySelector('#consentModal .modal-body').scrollTop = 99999")
        p2.wait_for_timeout(300)
        p2.screenshot(path=str(out / "consent-modal-footnote-desktop.png"))
        b.close()
finally:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except Exception:
        proc.kill()
print("done")
