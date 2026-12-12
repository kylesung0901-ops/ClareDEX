"""v90 가입 화면 실측 + 스크린샷 (로컬 서버 대상).

사용:
    PLAYWRIGHT_BROWSERS_PATH=/workspace/.pw-browsers python3 tools/shoot_v90.py [base_url]
결과: downloads/claredex-v90/signup-mobile-top.png · signup-mobile-form.png · signup-desktop.png
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT.parent / "downloads" / "claredex-v90"
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8901"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")


def _ld():
    for cand in ("/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
                 str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu")):
        if Path(cand).is_dir():
            cur = os.environ.get("LD_LIBRARY_PATH") or ""
            os.environ["LD_LIBRARY_PATH"] = ":".join([cand] + ([cur] if cur else []))


def box(page, sel):
    b = page.locator(sel).bounding_box()
    return None if not b else {k: round(v) for k, v in b.items()}


def main() -> int:
    _ld()
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    report: dict = {"base": BASE}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        # ---------------- 모바일 390×844
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                                  has_touch=True, user_agent=ANDROID_UA, device_scale_factor=2)
        page = ctx.new_page()
        page.goto(BASE + "/signup.html", wait_until="load")
        page.wait_for_timeout(1600)
        m = {
            "scrollY": page.evaluate("window.scrollY"),
            "innerWidth": page.evaluate("window.innerWidth"),
            "scrollWidth": page.evaluate("document.documentElement.scrollWidth"),
            "exp": box(page, "#sgExperience"),
            "expTitle": page.locator("#sgLiveTitle").inner_text().strip(),
            "expLine": page.locator("#sgLiveWhy").inner_text().strip(),
            "numbers": page.locator("#sgLiveNumbers").inner_text().strip(),
            "case": page.locator("#sgCaseLine").inner_text().strip(),
            "caseHidden": page.locator("#sgCaseLine").is_hidden(),
            "card": box(page, "#sgFormCard"),
            "phone": box(page, "#phone"),
            "send": box(page, "#sendSmsBtn"),
            "trust": page.locator("#sgTrust").inner_text().strip(),
            "fastNote": page.locator(".fast-note").first.inner_text().strip(),
            "noteLines": page.evaluate(
                """() => { const el = document.querySelector('.fast-note');
                    const lh = parseFloat(getComputedStyle(el).lineHeight) || 16;
                    return Math.round(el.getBoundingClientRect().height / lh); }"""),
        }
        report["mobile"] = m
        page.screenshot(path=str(OUT / "signup-mobile-top.png"))
        # 폼 화면 — 스크롤 1회
        page.evaluate("window.scrollTo({ top: document.querySelector('#sgFormCard').getBoundingClientRect().top + window.scrollY - 12 })")
        page.wait_for_timeout(500)
        report["mobile"]["afterScrollY"] = page.evaluate("window.scrollY")
        page.screenshot(path=str(OUT / "signup-mobile-form.png"))
        # 한 번 스크롤(844px)로 번호 칸이 보이는가
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(300)
        page.mouse.wheel(0, 844)
        page.wait_for_timeout(600)
        report["mobile"]["oneScrollPhone"] = box(page, "#phone")
        ctx.close()

        # ---------------- 데스크톱 1440×900
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.goto(BASE + "/signup.html", wait_until="load")
        page.wait_for_timeout(1600)
        report["desktop"] = {
            "scrollY": page.evaluate("window.scrollY"),
            "exp": box(page, "#sgExperience"),
            "card": box(page, "#sgFormCard"),
            "phone": box(page, "#phone"),
            "send": box(page, "#sendSmsBtn"),
            "scrollWidth": page.evaluate("document.documentElement.scrollWidth"),
            "innerWidth": page.evaluate("window.innerWidth"),
        }
        page.screenshot(path=str(OUT / "signup-desktop.png"))
        # 노트북 높이 회귀(1280×800)
        page.set_viewport_size({"width": 1280, "height": 800})
        page.wait_for_timeout(500)
        report["laptop"] = {"phone": box(page, "#phone"), "send": box(page, "#sendSmsBtn")}
        page.screenshot(path=str(OUT / "signup-laptop.png"))
        ctx.close()

        # ---------------- UTM 랜딩 유지 확인
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                                  has_touch=True, user_agent=ANDROID_UA)
        page = ctx.new_page()
        for key, needle in (("01_정보지체_원문먼저", "기사 뜰 때면 이미 움직인 뒤"),
                            ("07_유상증자_CB공시알림", "DART 접수 순간 내 폰으로")):
            page.goto(f"{BASE}/signup.html?utm_content={key}", wait_until="load")
            page.wait_for_timeout(900)
            title = page.locator("#signupTitle").inner_text().strip()
            report.setdefault("utm", {})[key] = {"title": title, "matched": needle in title}
            if key.startswith("07"):
                page.screenshot(path=str(OUT / "signup-mobile-utm07.png"))
        ctx.close()
        browser.close()

    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
