#!/usr/bin/env python3
"""v103 — 모바일 상단 헤더 잘림 수정 + ☰ 메뉴 드로어 실측·스크린샷.

로컬 서버를 임시 포트로 띄우고, 로그인/로그아웃 두 상태에서
360·390·412·1200px 헤더가 한 줄에 다 들어오는지(가로 넘침·버튼 잘림 0) 재고
스크린샷을 downloads/claredex-mobile-nav-v103/에 남긴다.

사용:
    python3 tools/shoot_mobile_nav_v103.py [base_url]
base_url 없으면 임시 포트로 server.py 를 직접 띄운다.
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
WORKSPACE = ROOT.parent.parent
OUT = WORKSPACE / "downloads" / "claredex-mobile-nav-v103"
ANDROID_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")

MEMBER_INFO = {"name": "테스트회원", "phone": "010-0000-0000"}


def _ld() -> None:
    for cand in ("/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
                 str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu")):
        if Path(cand).is_dir():
            cur = os.environ.get("LD_LIBRARY_PATH") or ""
            os.environ["LD_LIBRARY_PATH"] = ":".join([cand] + ([cur] if cur else []))
            break


def start_server() -> tuple[subprocess.Popen, str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, ADMIN_PASSWORD="shot-pass",
               CLAREDEX_EVENT_REMINDERS="0", CLAREDEX_ALERT_OPS="0",
               CLAREDEX_STATS_FETCH="0", CLAREDEX_ALLOW_PREVIEW_CODE="1")
    proc = subprocess.Popen([sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
                            cwd=str(ROOT), env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    for _ in range(160):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1)
            return proc, base
        except Exception:  # noqa: BLE001
            time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("server did not start")


MEASURE_JS = r"""
() => {
  const de = document.documentElement;
  const vw = de.clientWidth;
  const header = document.querySelector("header.site-header");
  const hb = header ? header.getBoundingClientRect() : null;
  const info = (el) => {
    if (!el) return null;
    const cs = getComputedStyle(el);
    const vis = cs.display !== "none" && cs.visibility !== "hidden" && el.getClientRects().length > 0;
    const r = el.getBoundingClientRect();
    return {
      sel: el.id ? "#" + el.id : (typeof el.className === "string" && el.className ? "." + el.className.split(/\s+/)[0] : el.tagName),
      visible: vis, left: Math.round(r.left), right: Math.round(r.right), top: Math.round(r.top),
      bottom: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height),
      text: (el.innerText || "").replace(/\s+/g, " ").trim().slice(0, 24),
      clippedX: el.scrollWidth > el.clientWidth + 1,
      inViewport: r.left >= -0.5 && r.right <= vw + 0.5,
    };
  };
  const els = [];
  if (header) {
    header.querySelectorAll(".brand, .brand-name, .header-actions > *").forEach(e => els.push(e));
  }
  const items = els.map(info).filter(Boolean);
  const visible = items.filter(x => x.visible);
  const overflowRight = visible.filter(x => x.right > vw + 0.5).map(x => x.sel + ":" + x.right);
  const clipped = visible.filter(x => x.clippedX).map(x => x.sel);
  const outOfRow = hb ? visible.filter(x => x.top < hb.top - 0.5 || x.bottom > hb.bottom + 0.5).map(x => x.sel) : [];
  const rowTops = visible.map(x => x.top);
  const drawer = document.querySelector(".mobile-nav-drawer");
  let drawerInfo = null;
  if (drawer) {
    const r = drawer.getBoundingClientRect();
    const cs = getComputedStyle(drawer);
    drawerInfo = {
      exists: true, visible: cs.display !== "none" && cs.visibility !== "hidden" && !drawer.hidden && r.height > 0,
      top: Math.round(r.top), bottom: Math.round(r.bottom), left: Math.round(r.left), right: Math.round(r.right),
      hiddenAttr: drawer.hidden, ariaHidden: drawer.getAttribute("aria-hidden"),
      links: Array.from(drawer.querySelectorAll("a,button")).map(a => {
        const rr = a.getBoundingClientRect(); const c = getComputedStyle(a);
        return {t: (a.innerText || a.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim().slice(0, 20),
                h: Math.round(rr.height), w: Math.round(rr.width), right: Math.round(rr.right),
                visible: c.display !== "none" && rr.height > 0,
                href: a.getAttribute("href") || null};
      }),
    };
  }
  const toggle = document.querySelector("#navToggle");
  const scrim = document.querySelector(".mobile-nav-scrim");
  return {
    vw, innerWidth: window.innerWidth, innerHeight: window.innerHeight,
    scrollWidth: de.scrollWidth, clientWidth: de.clientWidth,
    bodyScrollWidth: document.body.scrollWidth,
    horizontalOverflow: de.scrollWidth > de.clientWidth,
    headerHeight: hb ? Math.round(hb.height) : null,
    headerBottom: hb ? Math.round(hb.bottom) : null,
    items, overflowRight, clipped, outOfRow,
    toggle: toggle ? info(toggle) : null,
    toggleAria: toggle ? {expanded: toggle.getAttribute("aria-expanded"), label: toggle.getAttribute("aria-label"),
                          controls: toggle.getAttribute("aria-controls")} : null,
    scrimVisible: scrim ? (getComputedStyle(scrim).display !== "none" && !scrim.hidden) : null,
    drawer: drawerInfo,
    mainNavVisible: (() => { const n = document.querySelector(".main-nav"); if (!n) return false;
      const c = getComputedStyle(n); return c.display !== "none" && n.getBoundingClientRect().height > 0; })(),
    bodyLocked: document.body.classList.contains("mobile-nav-open"),
  };
}
"""


def main() -> int:
    _ld()
    from playwright.sync_api import sync_playwright  # noqa: E402

    OUT.mkdir(parents=True, exist_ok=True)
    base = sys.argv[1] if len(sys.argv) > 1 else None
    proc = None
    if not base:
        proc, base = start_server()

    report: dict = {"base": base, "out": str(OUT), "cases": {}}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            def ctx_for(w, h, mobile=True, logged_in=False):
                ctx = browser.new_context(viewport={"width": w, "height": h},
                                          is_mobile=mobile, has_touch=mobile,
                                          user_agent=ANDROID_UA if mobile else None,
                                          device_scale_factor=2)
                if logged_in:
                    script = ("try { localStorage.setItem('claredex_member','1');"
                              "localStorage.setItem('claredex_member_info', JSON.stringify("
                              + json.dumps(MEMBER_INFO) + ")); } catch(e) {}")
                    ctx.add_init_script(script)
                # 외부 요청(폰트·분석) 차단 없이 그대로 두되, /api/me 는 정적 응답을 흉내 낸다
                if logged_in:
                    ctx.route("**/api/me", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"ok": True, "signed_in": True, "member_info": MEMBER_INFO})))
                return ctx

            def visit(ctx, path):
                p = ctx.new_page()
                p.goto(base + path, wait_until="domcontentloaded", timeout=45000)
                p.wait_for_timeout(1500)
                # 실제 화면처럼 알림 종에 새 공시 1건 배지를 보여 준다(가장 넓은 경우)
                p.evaluate("""() => { const c = document.getElementById('cdBellCount');
                    if (c) { c.textContent = '1'; c.hidden = false; }
                    const b = document.getElementById('cdBellBtn');
                    if (b) { b.classList.add('has-new'); b.setAttribute('aria-label', '새 공시 알림 열기 · 새 알림 1건'); } }""")
                return p

            # ---- 1) 필수 스크린샷 + 측정 (홈)
            plan = [
                ("mobile-360-logged-in-closed", 360, 800, True, True, False),
                ("mobile-360-logged-in-open", 360, 800, True, True, True),
                ("mobile-360-logged-out-closed", 360, 800, True, False, False),
                ("mobile-390-logged-in-closed", 390, 844, True, True, False),
                ("mobile-390-logged-out-closed", 390, 844, True, False, False),
                ("mobile-412-logged-in-closed", 412, 915, True, True, False),
                ("mobile-412-logged-out-closed", 412, 915, True, False, False),
                ("mobile-390-logged-in-open", 390, 844, True, True, True),
                ("desktop-1200", 1200, 800, False, False, False),
                ("desktop-1200-logged-in", 1200, 800, False, True, False),
            ]
            for name, w, h, mobile, li, open_menu in plan:
                ctx = ctx_for(w, h, mobile=mobile, logged_in=li)
                p = visit(ctx, "/")
                if open_menu:
                    t = p.locator("#navToggle")
                    if t.count():
                        t.first.click()
                        p.wait_for_timeout(450)
                m = p.evaluate(MEASURE_JS)
                report["cases"][name] = m
                p.screenshot(path=str(OUT / f"{name}.png"))
                # 접힌 상태에서도 가로 넘침이 없는지 열기 전 기준으로 다시 잰다
                if open_menu:
                    p.evaluate("() => { const t = document.querySelector('#navToggle'); if (t) t.click(); }")
                    p.wait_for_timeout(250)
                    report["cases"][name + "-after-close"] = p.evaluate(MEASURE_JS)
                # 드로어 닫힘 확인용
                p.close()
                ctx.close()

            # ---- 2) 경계 너비 (601·640·720·768·900·901·1000) 로그인 상태 — 한 줄 유지 확인
            for w, li in [(320, False), (320, True), (360, True), (360, False), (390, True), (601, True), (640, True), (641, True), (720, True), (768, True), (900, True), (901, False), (1000, False)]:
                ctx = ctx_for(w, 800, mobile=(w <= 900), logged_in=li)
                p = visit(ctx, "/")
                if w <= 900 and li:
                    p.evaluate("() => { const c = document.getElementById('cdBellCount'); if (c) { c.textContent = '9+'; c.hidden = false; } }")
                m = p.evaluate(MEASURE_JS)
                report["cases"][f"boundary-{w}-{'in' if li else 'out'}"] = m
                if w in (640, 768, 900):
                    p.screenshot(path=str(OUT / f"boundary-{w}-logged-in.png"))
                p.close()
                ctx.close()

            # ---- 3) 드로어 동작: Escape · 바깥 탭 · × · 로그인 모달 · 로그아웃 · 데스크톱 전환
            behavior = {}
            ctx = ctx_for(390, 844, mobile=True, logged_in=True)
            p = visit(ctx, "/")
            p.locator("#navToggle").click()
            p.wait_for_timeout(350)
            behavior["open_toggle"] = p.evaluate(MEASURE_JS)
            p.keyboard.press("Escape")
            p.wait_for_timeout(350)
            behavior["after_escape"] = p.evaluate(MEASURE_JS)
            p.locator("#navToggle").click()
            p.wait_for_timeout(350)
            p.mouse.click(195, 700)  # 스크림(헤더·드로어 바깥)
            p.wait_for_timeout(350)
            behavior["after_scrim"] = p.evaluate(MEASURE_JS)
            p.locator("#navToggle").click()
            p.wait_for_timeout(350)
            p.locator("#mobileMenuClose").click()
            p.wait_for_timeout(350)
            behavior["after_close_x"] = p.evaluate(MEASURE_JS)
            # 드로어에서 '내 알림 설정' → 설정 모달
            p.locator("#navToggle").click()
            p.wait_for_timeout(350)
            p.locator("#mnPrefs").click()
            p.wait_for_timeout(500)
            behavior["prefs_modal_open"] = p.evaluate("() => { const m = document.querySelector('#prefsModal'); return m ? {hidden: m.hidden, scrim: !!document.querySelector('.prefs-scrim') && getComputedStyle(document.querySelector('.prefs-scrim')).display !== 'none'} : null; }")
            p.keyboard.press("Escape")
            p.wait_for_timeout(400)
            # 드로어에서 로그아웃 → 헤더·드로어 모두 로그아웃 상태
            p.locator("#navToggle").click()
            p.wait_for_timeout(350)
            p.locator("#mnLogout").click()
            p.wait_for_timeout(600)
            behavior["after_logout"] = p.evaluate(MEASURE_JS)
            p.locator("#navToggle").click()
            p.wait_for_timeout(350)
            behavior["after_logout_open"] = p.evaluate(MEASURE_JS)
            p.screenshot(path=str(OUT / "mobile-390-logged-out-open.png"))
            p.keyboard.press("Escape")
            p.wait_for_timeout(300)
            # 로그아웃 상태 드로어에서 로그인 → 로그인 모달
            p.locator("#navToggle").click()
            p.wait_for_timeout(350)
            p.locator("#mnLogin").click()
            p.wait_for_timeout(700)
            behavior["login_modal_open"] = p.evaluate("() => { const s = document.querySelector('#loginScrim'); return s ? !s.hidden : null; }")
            p.keyboard.press("Escape")
            p.wait_for_timeout(300)
            # 드로어 연 채 데스크톱으로 넓히면 자동 닫힘
            p.locator("#navToggle").click()
            p.wait_for_timeout(350)
            p.set_viewport_size({"width": 1200, "height": 800})
            p.wait_for_timeout(400)
            behavior["after_resize_desktop"] = p.evaluate(MEASURE_JS)
            p.close()
            ctx.close()
            report["behavior"] = behavior

            # ---- 4) 다른 공용 헤더 페이지 (모바일 360, 로그아웃 + 드로어 열기)
            pages = ["/chart", "/calculator.html", "/briefing", "/terms.html", "/privacy.html",
                     "/signup.html", "/disclosure"]
            for path in pages:
                ctx = ctx_for(360, 800, mobile=True, logged_in=False)
                p = visit(ctx, path)
                m = p.evaluate(MEASURE_JS)
                if path == "/signup.html":
                    # 가입 화면은 페이지 안 폼에 집중하도록 배지·로딩을 건드리지 않고 재다
                    p.evaluate("() => { const c = document.getElementById('cdBellCount'); if (c) c.hidden = true; }")
                    m = p.evaluate(MEASURE_JS)
                report["cases"]["page-360" + path.replace("/", "-")] = m
                p.locator("#navToggle").click()
                p.wait_for_timeout(350)
                report["cases"]["page-360" + path.replace("/", "-") + "-open"] = p.evaluate(MEASURE_JS)
                p.screenshot(path=str(OUT / f"page-360{path.replace('/', '-').replace('.html', '')}-open.png"))
                p.close()
                ctx.close()

            browser.close()
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                proc.kill()

    (OUT / "measurements.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # 요약 출력
    for name, m in report["cases"].items():
        vis = [f"{i['sel']}[{i['left']}..{i['right']}]" for i in m["items"] if i and i["visible"]]
        print(f"== {name}: vw={m['vw']} scrollW={m['scrollWidth']} clientW={m['clientWidth']} "
              f"overflow={m['horizontalOverflow']} headerH={m['headerHeight']} navVisible={m['mainNavVisible']}")
        print("   visible:", " ".join(vis))
        print("   overflowRight:", m["overflowRight"], "clipped:", m["clipped"], "outOfRow:", m["outOfRow"],
              "toggle:", (m.get("toggle") or {}).get("visible") if m.get("toggle") else None)
        if m.get("drawer") and m["drawer"].get("visible"):
            print("   drawer visible:", m["drawer"]["top"], m["drawer"]["bottom"],
                  [(l["t"], l["h"], l["visible"]) for l in m["drawer"]["links"]])
    if "behavior" in report:
        print("\n== behavior")
        for k, v in report["behavior"].items():
            if isinstance(v, dict) and "scrollWidth" in v:
                print(f"  {k}: drawerVisible={bool(v.get('drawer') and v['drawer'].get('visible'))} "
                      f"scrim={v.get('scrimVisible')} toggleExpanded={(v.get('toggleAria') or {}).get('expanded')} "
                      f"bodyLocked={v.get('bodyLocked')} mainNav={v.get('mainNavVisible')} overflow={v['horizontalOverflow']}")
            else:
                print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
