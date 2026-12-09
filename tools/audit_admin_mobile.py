"""어드민 모바일 실측 — 탭별 가로 넘침/우측 잘림/라벨 누락 측정.

사용:
    LD_LIBRARY_PATH=/workspace/.pw-deps/usr/lib/x86_64-linux-gnu python3 tools/audit_admin_mobile.py [--port 8931] [--shot OUTDIR]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PW_DEPS = "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu"
os.environ["LD_LIBRARY_PATH"] = PW_DEPS + ":" + os.environ.get("LD_LIBRARY_PATH", "")

VIEWS = ["overview", "visitors", "members", "posts", "leads", "comments",
         "editorial", "blog", "system", "alerts", "security"]
VIEWPORTS = [(390, 844), (360, 800)]
ADMIN_PASSWORD = "audit-admin-password-2026"

MEASURE_JS = r"""
() => {
  const vw = window.innerWidth;
  const doc = document.documentElement;
  const res = {
    innerWidth: vw,
    scrollWidth: doc.scrollWidth,
    bodyScrollWidth: document.body.scrollWidth,
    overflowing: [],
    clipped: [],
    tdNoLabel: [],
    smallTouch: [],
    internal: [],
  };
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || r.width === 0 || r.height === 0) return false;
    const view = el.closest('.view');
    if (view && getComputedStyle(view).display === 'none') return false;
    if (el.closest('[hidden]')) return false;
    return true;
  };
  const label = (el) => {
    const id = el.id ? '#' + el.id : '';
    const cls = typeof el.className === 'string' && el.className ? '.' + el.className.trim().split(/\s+/).slice(0,2).join('.') : '';
    return el.tagName.toLowerCase() + id + cls;
  };
  // 가로로 화면을 넘는 요소
  document.querySelectorAll('body *').forEach((el) => {
    if (!visible(el)) return;
    const r = el.getBoundingClientRect();
    if (r.right > vw + 1 || r.left < -1) {
      if (r.width > vw + 1) {
        res.overflowing.push({ el: label(el), left: Math.round(r.left), right: Math.round(r.right), w: Math.round(r.width) });
      }
    }
    // 자체 콘텐츠가 잘린 요소(스크롤 가능하지만 표시상 잘림)
    if (el.tagName !== 'TABLE' && el.scrollWidth > el.clientWidth + 2 && getComputedStyle(el).overflowX === 'hidden' && r.width > 0) {
      const txt = (el.textContent || '').trim().slice(0, 40);
      if (txt) res.clipped.push({ el: label(el), scrollW: el.scrollWidth, clientW: el.clientWidth, txt });
    }
    if (el.scrollWidth > el.clientWidth + 2 && r.width > 0 && r.width < vw + 1) {
      res.internal.push({ el: label(el), over: el.scrollWidth - el.clientWidth, ox: getComputedStyle(el).overflowX,
        txt: (el.textContent || '').trim().slice(0, 30) });
    }
  });
  // 모바일 카드형 표: 라벨(::before content) 없는 td
  document.querySelectorAll('.view table.data tbody tr').forEach((tr) => {
    if (!visible(tr)) return;
    const tds = tr.querySelectorAll('td');
    if (!tds.length) return;
    if (tds.length === 1 && tds[0].hasAttribute('colspan')) return;
    tds.forEach((td, i) => {
      const before = getComputedStyle(td, '::before').content || '';
      const txt = (td.textContent || '').trim().slice(0, 24);
      const lbl = before.replace(/^["']|["']$/g, '').trim();
      if (!lbl || lbl === 'none' || lbl === 'normal') {
        res.tdNoLabel.push({ table: (tr.closest('table').id || tr.closest('.panel')?.querySelector('h3')?.textContent?.trim() || 'table'), idx: i + 1, txt });
      }
    });
  });
  // 터치 영역 32px 미만 버튼
  document.querySelectorAll('.view .btn, .view a.nav-item, .view button').forEach((el) => {
    if (!visible(el)) return;
    const r = el.getBoundingClientRect();
    if (r.height > 0 && r.height < 30) res.smallTouch.push({ el: label(el), h: Math.round(r.height), txt: (el.textContent||'').trim().slice(0,20) });
  });
  return res;
}
"""


def wait_ready(base: str) -> bool:
    for _ in range(200):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1)
            return True
        except Exception:  # noqa: BLE001
            time.sleep(0.25)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8931)
    ap.add_argument("--shot", default="")
    ap.add_argument("--views", default="")
    ap.add_argument("--json-out", default="")
    args = ap.parse_args()

    views = [v.strip() for v in args.views.split(",") if v.strip()] or VIEWS
    base = f"http://127.0.0.1:{args.port}"
    env = dict(os.environ)
    env.update(
        ADMIN_PASSWORD=ADMIN_PASSWORD,
        CLAREDEX_STATS_FETCH="0", CLAREDEX_EVENT_REMINDERS="0", CLAREDEX_ALERT_OPS="0",
        CLAREDEX_ADMIN_AUTH_FILE="/tmp/claredex-audit-auth.json",
        CLAREDEX_ADMIN_AUDIT_FILE="/tmp/claredex-audit-audit.jsonl",
        CLAREDEX_ADMIN_TOTP_FILE="/tmp/claredex-audit-totp.json",
    )
    proc = subprocess.Popen([sys.executable, "server.py", "--port", str(args.port), "--host", "127.0.0.1"],
                            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    report: dict = {"views": {}, "server_ready": False}
    try:
        ready = wait_ready(base)
        report["server_ready"] = ready
        if not ready:
            print("server not ready")
            return 2
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox"])
            for (w, h) in VIEWPORTS:
                ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2,
                                          is_mobile=True, has_touch=True,
                                          user_agent=("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                                                      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"))
                page = ctx.new_page()
                page.goto(base + "/admin/", wait_until="domcontentloaded")
                page.fill("#password", ADMIN_PASSWORD)
                page.click("#loginBtn")
                page.wait_for_selector("#appView", state="visible", timeout=15000)
                page.wait_for_timeout(1200)
                key = f"{w}x{h}"
                report["views"][key] = {}
                for view in views:
                    # 모바일: 좌측 서랍을 열어 메뉴를 누른 뒤 닫는다
                    drawer = page.evaluate("() => document.querySelector('.sidebar').classList.contains('open')")
                    if not drawer:
                        page.click("#menuToggle")
                        page.wait_for_timeout(350)
                    page.click(f'.nav-item[data-nav="{view}"]')
                    page.wait_for_timeout(1500)
                    if page.evaluate("() => document.querySelector('.sidebar').classList.contains('open')"):
                        page.click("#sideClose")
                        page.wait_for_timeout(350)
                    data = page.evaluate(MEASURE_JS)
                    report["views"][key][view] = data
                    if args.shot:
                        out = Path(args.shot)
                        out.mkdir(parents=True, exist_ok=True)
                        page.screenshot(path=str(out / f"{key}-{view}.png"), full_page=True)
                    over = len(data["overflowing"])
                    clip = len(data["clipped"])
                    nl = len(data["tdNoLabel"])
                    itn = len(data.get("internal", []))
                    print(f"{key} {view:10s} scrollW={data['scrollWidth']:4d}/{data['innerWidth']}  overflow={over:3d} clipped={clip:3d} internal={itn:3d} tdNoLabel={nl:3d}")
                ctx.close()
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            proc.kill()
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
