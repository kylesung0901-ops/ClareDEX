"""PR #69 — 히어로 3줄 고정 검증 + 스크린샷.

실제 브라우저(Playwright)로 390px 모바일 / 1440px 데스크톱을 촬영하고,
줄마다 getClientRects().length == 1 (한 줄) · 좌우 넘침 0px 인지 DOM 으로 확인한다.

    python tools/shoot_hero_3lines.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8874
SHOTS = Path(os.environ.get("HERO_SHOT_DIR", str(ROOT.parent / "claredex-samples" / "line-wrap-fix")))

VIEWPORTS = [
    ("mobile-390", 390, 844, True),
    ("mobile-360", 360, 800, True),
    ("mobile-414", 414, 896, True),
    ("tablet-768", 768, 1024, True),
    ("laptop-961", 961, 700, False),
    ("desktop-1280", 1280, 800, False),
    ("desktop-1440", 1440, 900, False),
]

PROBE = """() => {
  const h1 = document.querySelector('#heroTitle');
  const lines = Array.from(h1.querySelectorAll('.hero-line'));
  const h1r = h1.getBoundingClientRect();
  const box = document.querySelector('.hero-copy').getBoundingClientRect();
  const doc = document.documentElement;
  const textWidths = lines.map((el) => {
    const range = document.createRange();
    range.selectNodeContents(el);
    const r = range.getBoundingClientRect();
    return { w: Math.round(r.width), left: Math.round(r.left), right: Math.round(r.right) };
  });
  // block 요소의 getClientRects 는 한 개만 나온다 — 글자가 실제 몇 줄로 깔렸는지는
  // Range 사각형과 높이÷줄높이로 따로 본다.
  const rangeRects = lines.map((el) => {
    const range = document.createRange();
    range.selectNodeContents(el);
    return range.getClientRects().length;
  });
  const lineBoxes = lines.map((el) => {
    const cs = getComputedStyle(el);
    return Math.round(el.getBoundingClientRect().height / parseFloat(cs.lineHeight));
  });
  return {
    fontSize: getComputedStyle(lines[0] || h1).fontSize,
    lineCount: lines.length,
    rects: lines.map((el) => el.getClientRects().length),
    rangeRects,
    lineBoxes,
    tops: lines.map((el) => Math.round(el.getBoundingClientRect().top)),
    textWidths,
    slack: textWidths.map((t) => Math.round(box.right - t.right)),
    text: lines.map((el) => el.textContent),
    columnWidth: Math.round(box.width),
    titleWidth: Math.round(h1r.width),
    overflowX: Math.max(0, Math.round(doc.scrollWidth - doc.clientWidth)),
    nowrap: getComputedStyle(lines[0] || h1).whiteSpace,
    font: getComputedStyle(lines[0] || h1).fontFamily,
    notoLoaded: document.fonts ? document.fonts.check('800 21px "Noto Sans KR"') : null,
  };
}"""


def main() -> int:
    env = dict(os.environ, CLAREDEX_EVENT_REMINDERS="0", CLAREDEX_ALERT_OPS="0")
    env.pop("LD_LIBRARY_PATH", None)
    server = subprocess.Popen([sys.executable, "server.py", "--port", str(PORT), "--host", "127.0.0.1"],
                              cwd=str(ROOT), env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{PORT}"
    results = {}
    try:
        for _ in range(80):
            try:
                urllib.request.urlopen(base + "/api/health", timeout=1)
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        os.environ["LD_LIBRARY_PATH"] = ("/workspace/.pw-deps/usr/lib/x86_64-linux-gnu:"
                                         "/workspace/.libs/usr/lib/x86_64-linux-gnu")
        from playwright.sync_api import sync_playwright

        SHOTS.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for name, width, height, mobile in VIEWPORTS:
                ctx = browser.new_context(viewport={"width": width, "height": height},
                                          device_scale_factor=2, is_mobile=mobile, has_touch=mobile,
                                          user_agent=("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
                                                      "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36"
                                                      if mobile else None))
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="networkidle", timeout=60000)
                page.wait_for_timeout(900)
                info = page.evaluate(PROBE)
                info["pageErrors"] = errors[:3]
                info["ok"] = (info["lineCount"] == 3 and all(r == 1 for r in info["rects"])
                              and all(r == 1 for r in info["rangeRects"])
                              and all(b == 1 for b in info["lineBoxes"])
                              and info["overflowX"] == 0 and len(set(info["tops"])) == 3)
                results[name] = info
                page.locator("#heroTitle").scroll_into_view_if_needed()
                page.wait_for_timeout(200)
                page.locator(".hero-copy").screenshot(path=str(SHOTS / f"hero-3lines-{name}.png"))
                if name == "mobile-390":
                    page.screenshot(path=str(SHOTS / "hero-3lines-mobile.png"))
                if name == "desktop-1440":
                    page.screenshot(path=str(SHOTS / "hero-3lines-desktop.png"))
                ctx.close()
            browser.close()
    finally:
        server.terminate()
    print(json.dumps(results, ensure_ascii=False, indent=1))
    print("\n전체:", "PASS" if all(r["ok"] for r in results.values()) else "FAIL")
    return 0 if all(r["ok"] for r in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
