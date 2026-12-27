"""PR #36 — 1~2단계 그로스·보안·전환 개편 테스트.

- /api/health 운영 숫자 비공개
- /admin/ 로그인 전 콘솔 마크업 비공개 (로그인 화면만 · 콘솔은 세션 있을 때만)
- / 첫 HTML 프리로드 (SSR · window.__CLAREDEX_PRELOAD__)
- 히어로 CTA 4종 · [예시] 배지 · 국내주식 준비 중 안내
- POST /api/leads (Pro 대기 · 1:1 문의) + 레이트리밋
- 새 화면 이벤트(cta_click · inquiry_click …) 수집

실행:
    python3 -m pytest tests/test_growth_preload_cta.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import db  # noqa: E402
import server  # noqa: E402

HUMAN_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/140.0.0.0 Mobile Safari/537.36")
ADMIN_PASSWORD = "claredex-admin-2026"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _request(url: str, method: str = "GET", body: dict | None = None, *,
             user_agent: str = HUMAN_UA, cookie: str = "", xff: str = "",
             follow: bool = True, timeout: float = 10.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "*/*", "User-Agent": user_agent}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    if xff:
        headers["X-Forwarded-For"] = xff
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, dict(resp.headers), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        return exc.code, dict(exc.headers), raw


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def _json(raw: str) -> dict:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"raw": raw[:200], "length": len(raw)}


# --------------------------------------------------------------------------- db 계층
class LeadDbTest(unittest.TestCase):
    """leads 테이블 · 저장 · 집계 (임시 DB)."""

    def setUp(self) -> None:
        self.db_path = Path("/tmp") / f"claredex-leads-{id(self)}.db"
        self.tmp = mock.patch.object(config, "DB_PATH", self.db_path)
        self.tmp.start()
        db.init_db()

    def tearDown(self) -> None:
        self.tmp.stop()
        # 패치가 끝난 뒤에는 config.DB_PATH 가 실제 DB 를 가리키므로, 지우는 대상은 미리 잡아 둔 임시 파일뿐이다.
        try:
            self.db_path.unlink()
        except OSError:
            pass

    def test_schema_has_all_columns(self) -> None:
        with db.session() as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(leads)")}
        for name in ("id", "kind", "phone", "contact", "interest", "source_post_id", "source_title",
                     "utm_source", "cta_id", "status", "note", "created_at"):
            self.assertIn(name, cols)

    def test_add_lead_keeps_context(self) -> None:
        with db.session() as conn:
            lead = db.add_lead(conn, kind="pro_waitlist", phone="010-1234-5678", interest="국내주식",
                               source_post_id=7, source_title="연준 FOMC 성명", utm_source="instagram",
                               cta_id="hero_pro")
            self.assertEqual(lead["kind"], "pro_waitlist")
            self.assertEqual(lead["status"], "waiting")
            self.assertEqual(lead["phone"], "010-1234-5678")
            self.assertEqual(lead["source_post_id"], 7)
            self.assertEqual(lead["cta_id"], "hero_pro")
            self.assertEqual(db.count_leads(conn), 1)
            self.assertEqual(db.count_leads(conn, "inquiry"), 0)
            listed = db.list_leads(conn, "pro_waitlist")
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["kind_label"], "Pro 대기 신청")

    def test_unknown_kind_is_rejected(self) -> None:
        with db.session() as conn:
            with self.assertRaises(ValueError):
                db.add_lead(conn, kind="spam", phone="010-1234-5678")


class StageTest(unittest.TestCase):
    """PR #36 새 화면 이벤트가 퍼널 이름 검증을 통과하는가."""

    def test_new_events_are_valid_stages(self) -> None:
        for stage in ("inquiry_click", "pro_waitlist_submit", "cta_click", "hero_cta_click",
                      "alarm_preview_tap", "push_permission_allow", "detail_modal_open",
                      "source_link_click"):
            self.assertTrue(db.is_valid_stage(stage), stage)
            self.assertTrue(db.stage_label(stage))
            self.assertTrue(db.stage_short(stage))

    def test_inquiry_ranks_above_detail_but_is_not_signup(self) -> None:
        self.assertEqual(db.stage_rank("detail_modal_open"), db.STAGE_RANK["detail_modal"])
        self.assertEqual(db.stage_rank("inquiry_click"), db.STAGE_RANK["signup_view"])
        self.assertLess(db.stage_rank("hero_cta_click"), db.STAGE_RANK["signup_view"])


class HomePreloadTest(unittest.TestCase):
    """첫 HTML 프리로드 — 첫 응답 자체에 글·시세·통계·일정이 들어 있는가 (임시 DB)."""

    def setUp(self) -> None:
        self.dir = Path("/tmp") / f"claredex-preload-{id(self)}"
        self.dir.mkdir(exist_ok=True)
        self.patch = mock.patch.object(config, "DB_PATH", self.dir / "preload.db")
        self.patch.start()
        db.init_db()
        with db.session() as conn:
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                " verified_at, summary_lines, market_impact, tags, created_at, status, importance)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("프리로드 확인용 S등급 공시", "us-stock", "미 SEC EDGAR", "1차 공식",
                 "https://www.sec.gov/example", "preload-hash-1", config.iso_kst(),
                 json.dumps(["첫 줄 요약", "둘째 줄 요약", "셋째 줄 요약"], ensure_ascii=False),
                 "수급에 영향", json.dumps(["NVDA"], ensure_ascii=False),
                 config.iso_kst(), "published", "S"),
            )
            conn.commit()

    def tearDown(self) -> None:
        self.patch.stop()
        for path in self.dir.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            self.dir.rmdir()
        except OSError:
            pass

    def test_preload_payload_has_posts_stats_ticker_calendar(self) -> None:
        preload = server.build_home_preload()
        self.assertLessEqual(len(preload["posts"]), server.PRELOAD_POST_LIMIT)
        self.assertEqual(preload["posts"][0]["title"], "프리로드 확인용 S등급 공시")
        self.assertNotIn("flow", preload["posts"][0])       # 첫 응답을 무겁게 하지 않는다
        self.assertEqual(preload["stats"]["total"], 1)
        self.assertIn("today", preload["stats"])
        self.assertIn("items", preload["ticker"])
        self.assertIn("events", preload["calendar"])

    def test_rendered_html_has_no_loading_placeholders(self) -> None:
        source = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        html = server.render_home_html(source, server.build_home_preload())
        self.assertIn("프리로드 확인용 S등급 공시", html)                  # 피드·오늘의 한 장
        self.assertIn("window.__CLAREDEX_PRELOAD__", html)                 # JS 인라인 주입
        self.assertIn('class="feed-item', html)
        self.assertIn("오늘 확인 <strong>1</strong>건", html)               # 오늘 = 1건
        self.assertIn("11월 고용보고서", html)                              # 공식 일정
        self.assertNotIn("<!--ssr:", html)                                 # 주석 마커는 남기지 않는다
        self.assertNotIn("공식 일정을 불러오는 중입니다", html)
        self.assertNotIn("주요 속보를 불러오고 있습니다", html)
        self.assertNotIn('<span class="tick tick-skeleton" role="listitem"><b>BTC/KRW</b> 불러오는 중', html)

    def test_recent_s_post_becomes_featured(self) -> None:
        preload = server.build_home_preload()
        source = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        html = server.render_home_html(source, preload)
        featured = html.split('id="featuredTitle"', 1)[1][:200]
        self.assertIn("프리로드 확인용 S등급 공시", featured)


# --------------------------------------------------------------------------- HTTP 계층
class GrowthHttpTest(unittest.TestCase):
    """/api/health · /admin/ 게이트 · /api/leads · 첫 HTML 을 실제 서버로 확인한다."""

    @classmethod
    def setUpClass(cls) -> None:
        db.init_db()
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='claredex-admin-2026'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(120):
            if cls.proc.poll() is not None:
                break
            try:
                status, _, _ = _request(cls.base + "/api/health", timeout=1.5)
                if status == 200:
                    cls.ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        cls.admin_cookie = ""
        if cls.ready:
            status, headers, _ = _request(cls.base + "/api/admin/login", "POST",
                                          {"password": ADMIN_PASSWORD})
            if status == 200:
                raw_cookie = headers.get("Set-Cookie") or ""
                cls.admin_cookie = raw_cookie.split(";")[0]

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        try:
            with db.session() as conn:
                conn.execute("DELETE FROM leads WHERE cta_id LIKE 'test_%' OR phone LIKE '010-0000-%'")
                conn.execute("DELETE FROM visitor_events WHERE session_id LIKE 'testcta%'")
                conn.execute("DELETE FROM visitor_sessions WHERE session_id LIKE 'testcta%'")
                conn.commit()
        except Exception:  # noqa: BLE001
            pass

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("테스트 서버가 뜨지 않았습니다")

    # --- 보안: /api/health
    def test_health_hides_operating_numbers(self) -> None:
        status, _, raw = _request(self.base + "/api/health")
        data = _json(raw)
        self.assertEqual(status, 200)
        self.assertTrue(data.get("ok"))
        self.assertIn("time", data)
        for hidden in ("users", "posts", "drafts"):
            self.assertNotIn(hidden, data)

    # --- 보안: /admin/ 로그인 전 콘솔 마크업
    def test_admin_gate_hides_console_markup(self) -> None:
        status, headers, raw = _request(self.base + "/admin/")
        html = raw
        self.assertEqual(status, 200)
        self.assertIn("운영자 로그인", html)
        self.assertIn('name="robots" content="noindex, nofollow"', html)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        for console_only in ("방문자 · 유입경로", "회원 관리", "수집기 · 시스템", "nav.side-nav",
                             'id="view-overview"', "admin/overview"):
            self.assertNotIn(console_only, html, console_only)

    def test_console_fragment_requires_session(self) -> None:
        status, headers, _ = _request(self.base + "/admin/console.html", follow=False)
        self.assertEqual(status, 302)
        self.assertTrue((headers.get("Location") or "").startswith("/admin/"))

    def test_console_fragment_served_with_session(self) -> None:
        if not self.admin_cookie:
            self.skipTest("운영자 로그인 실패")
        status, _, raw = _request(self.base + "/admin/console.html", cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertIn("방문자 · 유입경로", raw)
        self.assertIn('id="appView"', raw)
        status, _, raw = _request(self.base + "/admin/", cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertIn("회원 관리", raw)          # 세션이 있으면 /admin/ 이 콘솔을 내려준다
        self.assertNotIn("운영자 로그인", raw)

    # --- 첫 HTML 프리로드
    def test_home_html_ships_first_paint_data(self) -> None:
        status, headers, raw = _request(self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("window.__CLAREDEX_PRELOAD__", raw)
        self.assertIn('id="feed"', raw)
        self.assertNotIn("공식 원문을 확인하는 중입니다", raw)
        with db.session() as conn:
            newest = conn.execute(
                "SELECT title FROM posts WHERE COALESCE(status,'published')='published'"
                " ORDER BY COALESCE(published_at, verified_at) DESC, id DESC LIMIT 1"
            ).fetchone()
        if newest:
            needle = db.decode_entities(newest[0])
            self.assertIn(needle[:24], raw, "첫 HTML 에 최신 글이 들어 있어야 한다")

    def test_index_html_route_is_preloaded_too(self) -> None:
        status, _, raw = _request(self.base + "/index.html")
        self.assertEqual(status, 200)
        self.assertIn("window.__CLAREDEX_PRELOAD__", raw)

    # --- 히어로 · CTA · 예시 배지 · 국내주식
    def test_hero_copy_and_four_ctas(self) -> None:
        _, _, raw = _request(self.base + "/")
        # PR #42 — 히어로 카피가 '발표 전 체크리스트 → 발표 후 3초 결론'으로 바뀌었다.
        self.assertIn("남들이 기사로 읽을 때 이미 늦습니다.", raw)
        self.assertIn("공식 원문 · 확인 시각 · 계산 근거 공개. 매수·매도 권유 없음.", raw)
        self.assertIn('data-cta="hero_signup"', raw)
        self.assertIn("signup.html?cta_id=hero_signup", raw)
        # v83 — 히어로의 텔레그램 이탈 CTA는 제거, 채널 링크는 푸터에만 남긴다.
        self.assertNotIn('data-cta="hero_telegram"', raw)
        self.assertIn("https://t.me/Clare_PerpDEX", raw)
        # v102 단방향 정보 제공 — 1:1 문의(텔레그램 개인 창구) CTA 는 노출하지 않는다.
        self.assertNotIn('data-cta="hero_inquiry"', raw)
        self.assertNotIn("https://t.me/claredex_kr", raw)
        self.assertIn('data-cta="hero_pro"', raw)
        self.assertIn('id="proScrim"', raw)                  # Pro 대기 모달
        self.assertIn("/api/leads", (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8"))

    def test_example_badge_is_marked(self) -> None:
        _, _, raw = _request(self.base + "/")
        self.assertIn('id="ahaSampleBadge"', raw)
        self.assertIn("[예시]", raw)

    def test_kr_stock_tab_shows_honest_empty_state(self) -> None:
        source = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn("DART 국내주식 공시 연동 준비 중입니다", source)
        self.assertIn("[출시 알림·종목 요청하기]", source)

    def test_detail_modal_fixed_ctas(self) -> None:
        source = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="detailCtaRow"', source)
        # v102 — 상세 모달 하단에서 1:1 문의(고객지원 텔레그램) 링크를 걷어내고 가입 CTA 만 남긴다.
        self.assertNotIn("고객지원(가입·알림 설정·오류 문의 · 투자 상담 불가)", source)
        self.assertNotIn('id="detailInquiry"', source)
        self.assertIn('id="detailSignup"', source)

    def test_track_js_supports_cta_events(self) -> None:
        source = (config.PUBLIC_DIR / "assets" / "track.js").read_text(encoding="utf-8")
        for event in ("inquiry_click", "pro_waitlist_submit", "cta_click", "hero_cta_click",
                      "alarm_preview_tap", "push_permission_allow", "detail_modal_open",
                      "source_link_click"):
            self.assertIn(event, source, event)

    def test_signup_page_tracks_cta_id(self) -> None:
        source = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        self.assertIn("cta_id", source)
        self.assertIn("최근 7일 확정 공시가 없습니다", source)
        self.assertIn('id="nextSteps"', source)
        # v102 — 가입 화면의 1:1 문의(텔레그램·문의 폼)를 제거했다.
        self.assertNotIn("t.me/claredex_kr", source)
        self.assertNotIn('id="inquiryForm"', source)

    # --- POST /api/leads
    def test_leads_accepts_pro_waitlist(self) -> None:
        body = {"kind": "pro_waitlist", "phone": "010-0000-1111", "interest": "국내주식(DART)",
                "note": "삼성전자 공시만", "cta_id": "test_hero_pro", "utm_source": "instagram",
                "source_post_id": 3, "source_title": "연준 FOMC 성명"}
        status, _, raw = _request(self.base + "/api/leads", "POST", body,
                                  xff="203.0.113.31")
        data = _json(raw)
        self.assertEqual(status, 201)
        self.assertTrue(data.get("ok"))
        self.assertEqual(data["lead"]["kind"], "pro_waitlist")
        self.assertEqual(data["lead"]["status"], "waiting")
        # v102 — 응답에도 1:1 문의 텔레그램 링크를 싣지 않는다.
        self.assertNotIn("inquiry_telegram", data)
        with db.session() as conn:
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (data["lead"]["id"],)).fetchone()
        self.assertEqual(row["phone"], "010-0000-1111")
        self.assertEqual(row["cta_id"], "test_hero_pro")
        self.assertEqual(row["utm_source"], "instagram")
        self.assertEqual(row["source_post_id"], 3)
        self.assertEqual(row["interest"], "국내주식(DART)")

    def test_leads_blocks_inquiry_in_one_way_mode(self) -> None:
        # v102 단방향 정보 제공 — 1:1 문의 접수는 403 one_way_mode 로 차단.
        status, _, raw = _request(self.base + "/api/leads", "POST",
                                  {"kind": "inquiry", "contact": "@claredex_user",
                                   "interest": "국내주식", "cta_id": "test_inquiry"},
                                  xff="203.0.113.32")
        self.assertEqual(status, 403)
        data = _json(raw)
        self.assertEqual(data.get("error"), "one_way_mode")
        self.assertIn("whalepartners38@gmail.com", data.get("message") or "")

    def test_leads_rejects_bad_input(self) -> None:
        status, _, raw = _request(self.base + "/api/leads", "POST", {"kind": "spam"},
                                  xff="203.0.113.33")
        self.assertEqual(status, 400)
        self.assertEqual(_json(raw)["code"], "invalid_kind")
        status, _, raw = _request(self.base + "/api/leads", "POST", {"kind": "pro_waitlist"},
                                  xff="203.0.113.34")
        self.assertEqual(status, 400)
        self.assertEqual(_json(raw)["code"], "phone_required")
        status, _, raw = _request(self.base + "/api/leads", "POST",
                                  {"kind": "pro_waitlist", "phone": "1234"}, xff="203.0.113.35")
        self.assertEqual(status, 400)
        self.assertEqual(_json(raw)["code"], "invalid_phone")
        status, _, raw = _request(self.base + "/api/leads", "POST", {"kind": "inquiry"},
                                  xff="203.0.113.36")
        self.assertEqual(status, 403)
        self.assertEqual(_json(raw).get("error"), "one_way_mode")

    def test_leads_rate_limited_per_ip(self) -> None:
        # v102 — 차단된 inquiry 대신 정상 흐름인 pro_waitlist 로 IP당 10분 5건 제한을 확인한다.
        ip = "203.0.113.99"
        codes = []
        for i in range(7):
            status, _, _ = _request(self.base + "/api/leads", "POST",
                                    {"kind": "pro_waitlist", "phone": f"010-0000-{1000 + i}",
                                     "interest": "리밋", "cta_id": "test_rate"},
                                    xff=ip)
            codes.append(status)
        self.assertIn(429, codes, codes)
        self.assertEqual(codes.count(201), 5, codes)

    # --- /api/track 새 이벤트
    def test_track_records_cta_events(self) -> None:
        for stage, rank in (("hero_cta_click", 1), ("inquiry_click", 5), ("detail_modal_open", 3)):
            session = "testcta-" + stage
            status, _, raw = _request(self.base + "/api/track", "POST", {
                "visitor_id": "testcta01", "session_id": session, "stage": stage,
                "path": "/", "detail_title": "hero_signup", "screen_w": 390,
                "utm_source": "instagram", "webdriver": False,
            }, xff="203.0.113.51")
            data = _json(raw)
            self.assertEqual(status, 200, stage)
            self.assertTrue(data.get("recorded"), stage)
            # 새 세션의 첫 이벤트가 세부 단계면 계단은 1(메인)에서 시작한다 — 단계 자체는 해당 rank 로 남는다.
            self.assertEqual(data.get("rank"), rank, stage)
            self.assertEqual(data.get("stage"), stage)


if __name__ == "__main__":
    unittest.main(verbosity=2)
