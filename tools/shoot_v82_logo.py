#!/usr/bin/env python3
"""v82 — 원형 로고·OG 이미지가 실제 화면에서 어떻게 보이는지 캡처한다.

로컬 서버를 임시 포트로 띄우고 index(아이보리 헤더)·signup(다크 헤더)의
상단 헤더와 하단 푸터를 데스크톱/모바일로 찍는다. 결과는 downloads/claredex-v82/.
"""
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, ".")
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")
extra = [p for p in ("/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",) if Path(p).is_dir()]
cur = os.environ.get("LD_LIBRARY_PATH") or ""
os.environ["LD_LIBRARY_PATH"] = ":".join(extra + ([cur] if cur else []))

with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
env = dict(os.environ, ADMIN_PASSWORD="shot-pass", CLAREDEX_EVENT_REMINDERS="0",
           CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0")
proc = subprocess.Popen([sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
                        cwd=".", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
base = f"http://127.0.0.1:{port}"
for _ in range(160):
    try:
        urllib.request.urlopen(base + "/api/health", timeout=1)
        break
    except Exception:  # noqa: BLE001
        time.sleep(0.25)

out = Path("../downloads/claredex-v82")
out.mkdir(parents=True, exist_ok=True)

from playwright.sync_api import sync_playwright  # noqa: E402

UA = ("Mozilla/5.0 (Linux; Android 14; SM-S911N) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36")

try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()

        def shoot(ctx, page_path, tag, footer=True):
            p = ctx.new_page()
            p.goto(base + page_path, wait_until="domcontentloaded", timeout=45000)
            p.wait_for_timeout(1500)
            header = p.locator("header.site-header").first
            header.screenshot(path=str(out / f"header-{tag}.png"))
            if footer:
                fb = p.locator("footer .footer-top").first
                fb.scroll_into_view_if_needed()
                p.wait_for_timeout(400)
                fb.screenshot(path=str(out / f"footer-{tag}.png"))
                p.locator("footer .brand").first.screenshot(path=str(out / f"footer-logo-{tag}.png"))
            p.close()

        desktop = b.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        mobile = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                               has_touch=True, user_agent=UA, device_scale_factor=2)
        shoot(desktop, "/", "index-desktop")
        shoot(mobile, "/", "index-mobile")
        shoot(desktop, "/signup.html", "signup-desktop")
        shoot(mobile, "/signup.html", "signup-mobile")
        shoot(desktop, "/terms.html", "terms-desktop")

        # 전체 첫 화면(헤더 위치 감각용)
        p = desktop.new_page()
        p.goto(base + "/", wait_until="domcontentloaded", timeout=45000)
        p.wait_for_timeout(1800)
        p.screenshot(path=str(out / "home-top-desktop.png"))
        p.close()
        b.close()
finally:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except Exception:  # noqa: BLE001
        proc.kill()
print("done")
