"""v88 — 가입 첫 화면 스크린샷 + 첫 화면 실측(모바일 390×844 · 데스크톱 1440×900).

로컬 서버를 띄우고 Playwright 로
  · 390×844 모바일 첫 화면(스크롤 0) 스크린샷
  · 1440×900 데스크톱 첫 화면 스크린샷
을 저장하고, #phone · #sendSmsBtn 의 위치를 JSON 으로 출력한다.

실행:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 tools/shoot_v88.py <out_dir>
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def prepare_ld() -> None:
    extra = [p for p in LIB_CANDIDATES if Path(p).is_dir()]
    if not extra:
        return
    cur = os.environ.get("LD_LIBRARY_PATH") or ""
    os.environ["LD_LIBRARY_PATH"] = ":".join(extra + ([cur] if cur else []))


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "downloads/claredex-v88")
    out = Path("/workspace") / out if not out.is_absolute() else out
    out.mkdir(parents=True, exist_ok=True)

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ, ADMIN_PASSWORD="v88-shot-password", CLAREDEX_EVENT_REMINDERS="0",
               CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0")
    proc = subprocess.Popen([sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
                            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ready = False
    for _ in range(160):
        if proc.poll() is not None:
            break
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1.5)
            ready = True
            break
        except Exception:  # noqa: BLE001
            time.sleep(0.25)
    if not ready:
        proc.terminate()
        raise SystemExit("server did not start")

    prepare_ld()
    from playwright.sync_api import sync_playwright

    result = {}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for name, (w, h), mobile in (("signup-mobile-first", (390, 844), True),
                                         ("signup-desktop", (1440, 900), False)):
                ctx = browser.new_context(viewport={"width": w, "height": h},
                                          is_mobile=mobile, has_touch=mobile,
                                          device_scale_factor=2 if mobile else 1)
                page = ctx.new_page()
                page.goto(base + "/signup.html", wait_until="load")
                page.wait_for_timeout(1200)
                page.screenshot(path=str(out / f"{name}.png"))
                metrics = page.evaluate(
                    """() => {
                        const box = (sel) => { const el = document.querySelector(sel);
                            if (!el) return null; const r = el.getBoundingClientRect();
                            return {top: Math.round(r.top), bottom: Math.round(r.bottom), h: Math.round(r.height)}; };
                        return {viewport: {w: innerWidth, h: innerHeight}, scrollY: scrollY,
                                phone: box('#phone'), send: box('#sendSmsBtn'),
                                formCard: box('#sgFormCard'), proof: box('#sgProofBox, .sg-proof'),
                                h1: box('#signupTitle'),
                                smsWrapHidden: document.querySelector('#smsCodeWrap').hidden};
                    }"""
                )
                if mobile:
                    page.screenshot(path=str(out / "signup-mobile-full.png"), full_page=True)
                result[name] = metrics
                ctx.close()
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            proc.kill()

    print(json.dumps(result, ensure_ascii=False, indent=2))
    (out / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
