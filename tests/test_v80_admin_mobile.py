"""v80 — 어드민 모바일 UI 전면 점검 (360×800 · 390×844) 회귀 테스트.

배경(2026-12-09): 운영자가 폰으로 /admin/ 을 열면
  1) 방문자·유입경로 표가 카드로 쌓이면서 항목 이름(라벨)이 사라지고 숫자만 남았다.
  2) 모든 메뉴에서 글자·블록이 오른쪽에서 잘리거나 가로로 넘쳤다.

고친 방식
  · 항목 이름은 JS가 표의 thead th 글자를 각 td[data-label] 로 옮기고, CSS가
    `td::before { content: attr(data-label) }` 로 그린다 → 열이 늘거나 순서가 바뀌어도
    라벨이 어긋나지 않는다(정적·동적 표 모두).
  · 카드형 행은 `라벨(고정 폭) | 값(td-val)` 2열 그리드. 값 안에 배지·부제·여정 칩이
    여러 개여도 오른쪽 열 안에서만 쌓인다.
  · .wide(1080px)·.compact(380px) 고정 min-width 를 모바일에서 풀고, 긴 URL·UTM·기기명은
    어디서든 줄바꿈한다.

이 테스트가 보는 것
  A) 정적: admin.css/app.js 에 data-label 메커니즘과 760px 카드 규칙이 있고,
     nth-child 로 라벨을 박아 두던 옛 규칙은 사라졌는지 · 에셋 버전은 ?v=20261212v89.
  B) 실측: Playwright 로 390×844 · 360×800 에서 어드민 11개 탭을 모두 열어
     · document.scrollWidth <= innerWidth (가로 스크롤 0)
     · 어떤 요소도 오른쪽으로 화면을 넘지 않는지
     · 표 머리글 글자가 각 칸의 data-label 로 옮겨졌고 ::before 로 그려지는지
     · 긴 URL·UTM·여정 텍스트를 넣어도 카드가 화면 안에 머무는지

실행:
    python3 -m pytest tests/test_v80_admin_mobile.py -q
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSS = ROOT / "public" / "admin" / "admin.css"
APP_JS = ROOT / "public" / "admin" / "app.js"
CONSOLE_HTML = ROOT / "public" / "admin" / "console.html"

ADMIN_PASSWORD = "v80-admin-mobile-test-2026"
VIEWPORTS = {"390x844": (390, 844), "360x800": (360, 800)}
VIEWS = ["overview", "visitors", "members", "posts", "leads", "comments",
         "editorial", "blog", "system", "alerts", "security"]

_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _prepare_ld_path() -> None:
    extra = [p for p in _LIB_CANDIDATES if Path(p).is_dir()]
    if not extra:
        return
    cur = os.environ.get("LD_LIBRARY_PATH") or ""
    os.environ["LD_LIBRARY_PATH"] = ":".join(extra + ([cur] if cur else []))


# 어떤 요소도 자기 상자를 넘어 화면 밖으로 나가지 않는지 + 표 라벨이 그려지는지
MEASURE_JS = r"""
() => {
  const vw = window.innerWidth;
  const doc = document.documentElement;
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || r.width === 0 || r.height === 0) return false;
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      if (n.hidden) return false;
      if (getComputedStyle(n).display === 'none') return false;
    }
    return true;
  };
  const label = (el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
    (typeof el.className === 'string' && el.className ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.') : '');
  const outside = [];
  const internal = [];
  document.querySelectorAll('#appView *').forEach((el) => {
    if (!visible(el)) return;
    // 모바일 서랍(닫힘 상태)은 화면 밖에 대기하는 것이 정상이다
    if (el.closest('#sidebar, #sideScrim')) return;
    const r = el.getBoundingClientRect();
    if (r.right > vw + 1 || r.left < -1) {
      outside.push({ el: label(el), left: Math.round(r.left), right: Math.round(r.right) });
    }
    if (el.scrollWidth > el.clientWidth + 2 && el.clientWidth > 0) {
      const s = getComputedStyle(el);
      const intentional = el.matches('input, textarea, select, .cell-title, .crumb h1, .trail-chip b');
      if (!intentional && s.overflowX !== 'auto' && s.overflowX !== 'scroll') {
        internal.push({ el: label(el), over: el.scrollWidth - el.clientWidth, ox: s.overflowX });
      }
    }
  });
  // 표: 라벨이 data-label 로 옮겨졌고 ::before 로 그려지는가
  const tables = [];
  document.querySelectorAll('#appView table.data, #appView table.table').forEach((t) => {
    const head = t.tHead && t.tHead.rows.length ? t.tHead.rows[t.tHead.rows.length - 1] : null;
    if (!head) return;
    const headers = Array.from(head.cells).map((th) => (th.textContent || '').replace(/\s+/g, ' ').trim());
    const rows = Array.from(t.querySelectorAll('tbody tr')).filter((tr) => visible(tr) &&
      !(tr.cells.length === 1 && tr.cells[0].hasAttribute('colspan')));
    const cells = [];
    rows.forEach((tr) => Array.from(tr.cells).forEach((td, i) => {
      if (td.hasAttribute('colspan')) return;
      cells.push({
        idx: i,
        want: headers[i] || '',
        got: td.getAttribute('data-label'),
        drawn: (getComputedStyle(td, '::before').content || '').replace(/^["']|["']$/g, ''),
        layout: getComputedStyle(td).display,
        cols: getComputedStyle(td).gridTemplateColumns,
        hasVal: !!td.querySelector('.td-val'),
      });
    }));
    tables.push({ id: t.id || '', headers, rowCount: rows.length, cells });
  });
  return {
    innerWidth: vw,
    scrollWidth: doc.scrollWidth,
    bodyScrollWidth: document.body.scrollWidth,
    outside, internal, tables,
  };
}
"""

# 실데이터가 비어 있는 표에 어려운 값을 넣어 카드 레이아웃을 시험한다
INJECT_JS = r"""
() => {
  const long = 'https://www.claredex.com/p/1?utm_source=threads&utm_medium=social&utm_campaign=1207_breaking';
  const journey = '<span class="trail"><span class="trail-chip"><b>파생지표 크립토 파생지표 센터 매우 긴 화면 이름</b></span>' +
    '<span class="trail-arrow">→</span><span class="trail-chip"><b>일정알림</b></span></span>';
  const put = (sel, html) => { const tb = document.querySelector(sel); if (tb) tb.innerHTML = html; };
  put('#channelRows', '<tr><td>스레드 · 인스타그램 · 네이버 블로그 아주 긴 채널 이름</td><td class="num">14</td>' +
    '<td class="num">67</td><td class="num">3</td><td class="num">1.5%</td><td class="num">3 / 11</td><td class="num">27.3%</td></tr>');
  put('#visitorJourneyRows', '<tr><td><b>익명 · VTRA</b><span class="cell-sub">데스크톱</span></td>' +
    '<td><span class="cell-title">직접 접속</span><span class="cell-sub">레퍼러 없음</span></td>' +
    '<td><span class="cell-title">/</span><span class="cell-sub">PV 0 · 체류 —</span></td>' +
    '<td><span class="stage-pill r4">일정 알림 예약</span><span class="cell-sub detail-hit">크립토 파생지표 센터</span></td>' +
    '<td>' + journey + '</td><td><b>6일 전</b><span class="cell-sub">시작 12.02 13:42</span></td></tr>');
  put('#userRows', '<tr><td class="mono">very.long.member.address+claredex@example.co.kr</td><td>홍길동</td>' +
    '<td class="mono">010-9876-5432</td><td><span class="badge ok"><span class="pip"></span>휴대폰</span></td>' +
    '<td><span class="badge muted">미동의</span></td><td><span class="tag-list"><span class="tag">BTC</span><span class="tag">ETH</span></span></td>' +
    '<td>휴대폰</td><td class="cell-sub">' + long + '</td><td>2026.12.09 12:05</td>' +
    '<td><span class="badge ok"><span class="pip"></span>활성</span></td></tr>');
  put('#alertsOpsTable tbody', '<tr><td>2026.12.09 01:38</td><td>web_push</td><td>비상벨</td>' +
    '<td><span class="badge ok">발송</span></td><td class="mono">010-5555-6600</td>' +
    '<td><b>[클레어덱스 비상벨] 김치프리미엄 +3.42% ≥ +3.00% 조건 도달 · 12-09 01:38 KST</b></td></tr>');
  put('#sessionTable tbody', '<tr><td class="mono">203.0.113.77 <span class="badge ok"><span class="pip"></span>현재</span></td>' +
    '<td class="cell-sub">Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15</td>' +
    '<td>2026.12.09 12:17</td><td>2026.12.09 12:17</td><td>2027.01.08 12:17</td>' +
    '<td><button class="btn btn-sm" type="button">취소</button></td></tr>');
  put('#postRows', '<tr><td><span class="cell-title">연준, 금융기관 대상 조사 결과 공개 — 아주 긴 제목이 들어오면 어떻게 되는가</span>' +
    '<span class="cell-sub">#5 · #경제 #연준</span></td><td><span class="badge navy">경제·공시</span></td>' +
    '<td><span class="cell-title">미 연방준비제도(Fed)</span><span class="cell-sub">1차 공식</span></td>' +
    '<td><span class="badge ok">공개</span></td><td>2026.11.26 14:17</td>' +
    '<td><button class="btn btn-sm" type="button">보기</button><button class="btn btn-sm" type="button">숨김</button>' +
    '<button class="btn btn-sm" type="button">삭제</button></td></tr>');
  put('#leadRows', '<tr><td>2026.12.09 03:10<span class="cell-sub">threads / cta_pro_wait</span></td>' +
    '<td><span class="badge navy">pro_wait</span></td><td class="mono">010-9876-5432</td>' +
    '<td>비트코인<br>선물<br>레버리지</td><td class="cell-sub detail-hit">' + long + '</td>' +
    '<td><select class="select select-sm"><option>대기</option></select></td>' +
    '<td><input class="input input-sm" value="고객이 12월 초에 문의한 건 — 답변 대기 중입니다"></td>' +
    '<td><button class="btn btn-sm" type="button">저장</button></td></tr>');
  return true;
}
"""


class AdminMobileStaticTest(unittest.TestCase):
    """CSS/JS/HTML 이 v80 방식을 갖추고 있는지(브라우저 없이도 돈다)."""

    def test_labels_come_from_data_label_not_nth_child(self) -> None:
        css = CSS.read_text(encoding="utf-8")
        self.assertIn("attr(data-label)", css,
                      "모바일 카드형 표가 thead 글자를 data-label 로 그려야 합니다")
        self.assertIn("@media (max-width: 760px)", css)
        self.assertIn("table.data td > .td-val", css,
                      "값 묶음(td-val)이 라벨 옆 오른쪽 열에 놓여야 합니다")
        # 열 순서를 nth-child 로 박아 두던 옛 규칙은 없어야 한다(열이 바뀌면 어긋난다)
        self.assertNotRegex(css, r"#view-members table\.data td:nth-child\(\d+\)::before\s*\{\s*content:\s*\"",
                            "옛 nth-child 라벨 규칙이 남아 있습니다")

    def test_wide_and_compact_tables_lose_fixed_min_width_on_mobile(self) -> None:
        css = CSS.read_text(encoding="utf-8")
        block = css.split("@media (max-width: 760px)")[-1]
        self.assertIn("table.data.wide", block,
                      "1080px 고정 폭(.wide)이 모바일에서 풀려야 합니다(여정 표 우측 잘림 원인)")
        self.assertRegex(block, r"table\.data\.wide[^{]*\{[^}]*min-width:\s*0")

    def test_app_js_moves_headers_into_cells(self) -> None:
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn("decorateTableLabels", js)
        self.assertIn("data-label", js)
        self.assertIn("MutationObserver", js,
                      "페이지·검색·폴링으로 표가 다시 그려질 때도 라벨이 붙어야 합니다")
        self.assertIn("td-val", js)

    def test_asset_version_is_v80(self) -> None:
        html = CONSOLE_HTML.read_text(encoding="utf-8")
        self.assertIn("admin.css?v=20261212v89", html)
        self.assertIn("app.js?v=20261212v89", html)


class AdminMobileBrowserTest(unittest.TestCase):
    """실제 폰 크기에서 11개 탭을 모두 열어 가로 넘침·라벨 누락을 실측한다."""

    @classmethod
    def setUpClass(cls) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            raise unittest.SkipTest(f"playwright 없음: {exc}")

        _prepare_ld_path()
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        import tempfile
        cls.tmp = Path(tempfile.mkdtemp(prefix="claredex-v80-admin-"))
        env = dict(os.environ,
                   ADMIN_PASSWORD=ADMIN_PASSWORD,
                   CLAREDEX_DB_PATH=str(cls.tmp / "claredex.db"),
                   CLAREDEX_ADMIN_AUTH_FILE=str(cls.tmp / "admin_auth.json"),
                   CLAREDEX_ADMIN_AUDIT_FILE=str(cls.tmp / "admin_audit.jsonl"),
                   CLAREDEX_ADMIN_TOTP_FILE=str(cls.tmp / "admin_totp.json"),
                   CLAREDEX_EVENT_REMINDERS="0", CLAREDEX_ALERT_OPS="0", CLAREDEX_STATS_FETCH="0")
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(200):
            if cls.proc.poll() is not None:
                break
            try:
                urllib.request.urlopen(cls.base + "/api/health", timeout=1.5)
                cls.ready = True
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        if not cls.ready:
            cls.tearDownClass()
            raise unittest.SkipTest("검증용 서버가 뜨지 않아 브라우저 실측을 건너뜁니다")

        from playwright.sync_api import sync_playwright
        cls._pw = sync_playwright().start()
        try:
            cls.browser = cls._pw.chromium.launch(args=["--no-sandbox"])
        except Exception as exc:  # noqa: BLE001
            cls._pw.stop()
            cls.tearDownClass()
            raise unittest.SkipTest(f"chromium 실행 실패: {exc}")

    @classmethod
    def tearDownClass(cls) -> None:
        browser = getattr(cls, "browser", None)
        if browser is not None:
            try:
                browser.close()
            except Exception:  # noqa: BLE001
                pass
        pw = getattr(cls, "_pw", None)
        if pw is not None:
            try:
                pw.stop()
            except Exception:  # noqa: BLE001
                pass
        proc = getattr(cls, "proc", None)
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                proc.kill()

    def _login(self, width: int, height: int):
        ctx = self.browser.new_context(viewport={"width": width, "height": height},
                                       is_mobile=True, has_touch=True, device_scale_factor=2)
        page = ctx.new_page()
        page.goto(self.base + "/admin/", wait_until="domcontentloaded")
        page.fill("#password", ADMIN_PASSWORD)
        page.click("#loginBtn")
        page.wait_for_selector("#appView", state="visible", timeout=20000)
        page.wait_for_timeout(900)
        return ctx, page

    def _goto_view(self, page, view: str) -> None:
        """모바일에서는 사이드바가 서랍이라 해시로 바로 이동한다(라우터가 처리)."""
        page.evaluate("(v) => { location.hash = '#' + v; }", view)
        page.wait_for_timeout(900)

    def test_no_horizontal_overflow_and_all_labels_on_every_tab(self) -> None:
        for name, (w, h) in VIEWPORTS.items():
            ctx, page = self._login(w, h)
            try:
                for view in VIEWS:
                    with self.subTest(viewport=name, view=view):
                        self._goto_view(page, view)
                        data = page.evaluate(MEASURE_JS)
                        self.assertLessEqual(
                            data["scrollWidth"], data["innerWidth"] + 1,
                            f"{name} {view}: 페이지가 가로로 넘칩니다 "
                            f"({data['scrollWidth']} > {data['innerWidth']})")
                        self.assertEqual(
                            data["outside"], [],
                            f"{name} {view}: 화면 오른쪽으로 나간 요소 {data['outside'][:6]}")
                        self.assertEqual(
                            data["internal"], [],
                            f"{name} {view}: 자기 칸에서 잘린 요소 {data['internal'][:6]}")
                        for table in data["tables"]:
                            for cell in table["cells"]:
                                self.assertEqual(
                                    cell["got"], cell["want"],
                                    f"{name} {view}: 표 머리글과 칸 라벨이 다릅니다 "
                                    f"(열 {cell['idx'] + 1}) {cell['got']!r} != {cell['want']!r}")
                                if cell["want"]:
                                    self.assertEqual(
                                        cell["drawn"], cell["want"],
                                        f"{name} {view}: 라벨이 화면에 그려지지 않습니다 "
                                        f"(열 {cell['idx'] + 1}) {cell['drawn']!r}")
                                    self.assertIn(cell["layout"], ("grid", "block"),
                                                  f"{name} {view}: 칸이 카드형이 아닙니다")
            finally:
                ctx.close()

    def test_hard_content_stays_inside_the_card(self) -> None:
        """긴 URL·UTM·여정·기기명을 넣어도 카드가 화면 안에 머문다(라벨은 머리글에서 온다)."""
        samples = [
            ("visitors", "#channelRows", 7),
            ("visitors", "#visitorJourneyRows", 6),
            ("members", "#userRows", 10),
            ("alerts", "#alertsOpsTable", 6),
            ("security", "#sessionTable", 6),
            ("posts", "#postRows", 6),
            ("leads", "#leadRows", 8),
        ]
        for name, (w, h) in VIEWPORTS.items():
            ctx, page = self._login(w, h)
            try:
                for view in sorted({s[0] for s in samples}):
                    self._goto_view(page, view)
                    page.evaluate(INJECT_JS)
                    page.wait_for_timeout(500)  # MutationObserver → rAF 라벨 반영
                    data = page.evaluate(MEASURE_JS)
                    with self.subTest(viewport=name, view=view):
                        self.assertLessEqual(data["scrollWidth"], data["innerWidth"] + 1,
                                             f"{name} {view}: 긴 값 때문에 가로로 넘칩니다")
                        self.assertEqual(data["outside"], [],
                                         f"{name} {view}: 화면 밖으로 나간 요소 {data['outside'][:6]}")
                        self.assertEqual(data["internal"], [],
                                         f"{name} {view}: 잘린 요소 {data['internal'][:6]}")
                # 주입한 행은 라벨이 머리글과 같아야 한다(숫자만 남는 원래 증상의 회귀 방지)
                self._goto_view(page, "visitors")
                page.evaluate(INJECT_JS)
                page.wait_for_timeout(500)
                data = page.evaluate(MEASURE_JS)
                channel = next(t for t in data["tables"] if t["headers"][:1] == ["유입 채널"])
                cells = [c for c in channel["cells"] if c["idx"] < 7][:7]
                self.assertTrue(cells, "채널 표를 찾지 못했습니다")
                for cell in cells:
                    self.assertTrue(cell["want"], "머리글 글자가 비어 있습니다")
                    self.assertEqual(cell["got"], cell["want"])
                    self.assertTrue(cell["hasVal"], "값 묶음(.td-val)이 없습니다")
            finally:
                ctx.close()


if __name__ == "__main__":
    unittest.main()
