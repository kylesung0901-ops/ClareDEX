"""PR #37 — 3단계: 글 품질 엔진 · Admin 리드/CTA 보드 · 카피 편집기 테스트.

- 템플릿 상용구 금지 · 원문 미확인 글은 초안(draft) 보류
- 품질 점수(quality_score) · 경고 사유(quality_flags)
- CTA 성과 보드(cta_id 별 클릭 → 가입 시작 → 인증 완료 → 푸시 허용 → 문의)
- 리드 상태·메모 변경 API
- 히어로 카피·오늘의 한 장 편집기 → 첫 HTML 반영
- 네이버 초안 문맥 검사(텔레그램/인사이트 안내 · 문장 중복)

실행:
    python3 -m pytest tests/test_quality_editorial_leads.py -q      (레포 루트에서)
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
import content  # noqa: E402
import db  # noqa: E402
import naver_drafts  # noqa: E402
import server  # noqa: E402

VERIFIED = "2026-12-01T20:00:00+09:00"
ADMIN_PASSWORD = "claredex-admin-v37"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _request(url: str, method: str = "GET", body: dict | None = None, *, cookie: str = "",
             timeout: float = 10.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "*/*", "User-Agent": "ClareDEX test"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")


def _json(raw: str) -> dict:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}


def _bok_item() -> dict:
    return {
        "source": "bok",
        "title": "통화정책방향(2026.12.01)",
        "link": "https://www.bok.or.kr/portal/bbs/P0000559/view.do?nttId=11069999",
        "published_kst": config.parse_kst("2026-12-01T10:00:00+09:00"),
    }


# --------------------------------------------------------------------- 품질 엔진
class QualityEngineTest(unittest.TestCase):
    def test_summary_has_no_source_boilerplate(self) -> None:
        post = content.rss_post("bok", _bok_item(), VERIFIED)
        text = " ".join(post["summary_lines"])
        self.assertEqual(content.boilerplate_hits(text), [])
        self.assertNotIn("세부 내용은 원문", text)
        self.assertNotIn("확인할 항목입니다", text)
        self.assertTrue(post["summary_lines"][0].startswith("한국은행이"))
        self.assertTrue(post["summary_lines"][-1].startswith("영향 자산:"))
        self.assertEqual(post["affected_assets"][:1], ["원화 환율"])

    def test_unreadable_source_is_held_as_draft(self) -> None:
        post = content.rss_post("bok", _bok_item(), VERIFIED,
                                source_text="*자세한 내용은 붙임파일을 참고하시기 바랍니다.")
        self.assertEqual(post["source_state"], "no_numbers")
        self.assertEqual(content.quality_gate(post), "draft")
        report = content.evaluate_quality(post)
        self.assertIn("no_source_numbers", report["flags"])
        self.assertLess(report["score"], 100)

    def test_numbers_from_source_make_conclusion_and_pass(self) -> None:
        body = ("The Consumer Financial Protection Bureau today announced that the 2027 threshold "
                "will increase from $34,200 to $35,500. The threshold amount will be effective "
                "January 1, 2027.")
        post = content.fed_post({
            "title": "Agencies announce dollar thresholds for appraisal requirements",
            "link": "https://www.federalreserve.gov/newsevents/pressreleases/bcreg20261201a.htm",
            "published_kst": config.parse_kst("2026-12-01T09:00:00+09:00"),
        }, VERIFIED, source_text=body)
        self.assertEqual(post["source_state"], "ok")
        self.assertTrue(post["key_numbers"])
        self.assertIn("34,200", " ".join(post["key_numbers"]))
        self.assertEqual(content.quality_gate(post), "published")
        self.assertGreaterEqual(content.evaluate_quality(post)["score"], 90)

    def test_media_contacts_are_not_key_numbers(self) -> None:
        body = ("The Board released its minutes. For media inquiries, please call 202-452-2955 "
                "or email [email protected]")
        post = content.fed_post({
            "title": "Minutes of the Board's discount rate meetings",
            "link": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261201a.htm",
            "published_kst": config.parse_kst("2026-12-01T09:00:00+09:00"),
        }, VERIFIED, source_text=body)
        joined = " ".join(post["key_numbers"])
        self.assertNotIn("202-452-2955", joined)
        self.assertNotIn("@", joined)

    def test_quality_score_deducts_template_and_repeats(self) -> None:
        clean = {"summary_lines": ["미 연준이 기준 금액을 35,500달러로 올렸습니다.", "영향 자산: 모기지"],
                 "conclusion": "미 연준이 기준 금액을 35,500달러로 올렸습니다.",
                 "key_numbers": ["기존 34,200달러 → 35,500달러"],
                 "published_at": "2026-12-01T09:00:00+09:00"}
        self.assertEqual(content.evaluate_quality(clean)["score"], 100)

        templated = dict(clean, summary_lines=[
            "미 연준이 공식 보도자료를 공개했습니다.",
            "한국은행 보도자료는 기준금리·물가·금융안정에 대한 공식 판단과 통계를 담습니다.",
        ])
        report = content.evaluate_quality(templated)
        self.assertIn("template_boilerplate", report["flags"])
        self.assertLess(report["score"], 100)
        self.assertEqual(content.quality_gate(dict(templated, quality_flags=report["flags"])), "draft")

    def test_sentence_repeat_counts(self) -> None:
        shared = "미 연준이 2026-12-01 09:00 KST에 공식 보도자료를 공개했습니다."
        posts = [
            {"summary_lines": [shared, "영향 자산: 달러"], "market_impact": "달러에 영향을 줄 수 있습니다."},
            {"summary_lines": [shared, "영향 자산: 나스닥"], "market_impact": "나스닥에 영향을 줄 수 있습니다."},
        ]
        counts = content.sentence_repeat_counts(posts)
        self.assertEqual(counts[content.normalize_sentence(shared)], 2)

    def test_market_shock_has_observed_numbers(self) -> None:
        signal = {"rule": {"id": "btc_drop", "kind": "price", "item": "btc_krw", "field": "delta",
                           "op": "<=", "threshold": -3.0, "symbol": "BTC", "move": "급락"},
                  "item": {"key": "btc_krw", "value": 120_000_000, "delta": -4.2,
                           "display": "120,000,000원", "source": "업비트", "source_url": "https://upbit.com",
                           "as_of": "2026-12-01T20:00:00+09:00"},
                  "observed": -4.2}
        post = content.market_shock_post(signal, VERIFIED)
        self.assertTrue(post["key_numbers"])
        self.assertIn("BTC/KRW", post["affected_assets"])
        self.assertEqual(content.quality_gate(post), "published")


# --------------------------------------------------------------------- DB 계층
class SettingsAndLeadsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.db_path = Path("/tmp") / f"claredex-v37-{id(self)}.db"
        self.patch = mock.patch.object(config, "DB_PATH", self.db_path)
        self.patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self.patch.stop()
        try:
            self.db_path.unlink()
        except OSError:
            pass

    def test_settings_roundtrip_and_reset(self) -> None:
        with db.session() as conn:
            db.set_settings(conn, {"hero_main": "뉴스로 보면 늦습니다", "today_title": "오늘의 카드"})
            stored = db.get_settings(conn)
            self.assertEqual(stored["hero_main"], "뉴스로 보면 늦습니다")
            db.set_settings(conn, {"hero_main": ""})
            self.assertNotIn("hero_main", db.get_settings(conn))

    def test_lead_status_and_note_update(self) -> None:
        with db.session() as conn:
            lead = db.add_lead(conn, kind="inquiry", contact="@someone", interest="국내주식")
            updated = db.update_lead(conn, lead["id"], status="replied", note="답변 보냄")
            self.assertEqual(updated["status"], "replied")
            self.assertEqual(updated["note"], "답변 보냄")
            self.assertEqual(db.lead_counts(conn)["by_status"]["replied"], 1)
            with self.assertRaises(ValueError):
                db.update_lead(conn, lead["id"], status="done!!")
            self.assertIsNone(db.update_lead(conn, 99999, status="done"))
            filtered = db.list_leads(conn, status="replied", q="someone")
            self.assertEqual(len(filtered), 1)

    def test_draft_posts_never_show_publicly(self) -> None:
        with db.session() as conn:
            base = dict(title="원문 미확인 글", category="macro", source_name="한국은행",
                        source_grade="1차 공식", source_url="https://www.bok.or.kr/x",
                        source_hash="hash-draft-1", verified_at=VERIFIED,
                        summary_lines=["한국은행이 보도자료를 공개했습니다.", "영향 자산: 원화 환율"],
                        market_impact="원화에 영향을 줄 수 있습니다.", tags=["경제"],
                        created_at=VERIFIED, published_at=VERIFIED, topic="kr-macro",
                        status="draft", conclusion="한국은행이 보도자료를 공개했습니다.",
                        key_numbers=[], affected_assets=["원화 환율"], quality_score=70,
                        quality_flags=["no_source_numbers"])
            post_id, created = db.insert_post(conn, base)
            self.assertTrue(created)
            self.assertEqual(db.list_posts(conn, limit=10), [])
            self.assertEqual(len(db.list_posts(conn, limit=10, include_hidden=True, status="draft")), 1)
            self.assertEqual(db.post_stats(conn)["draft"], 1)

    def test_cta_funnel_counts_by_button(self) -> None:
        day = "2026-12-01"
        with db.session() as conn:
            for sid, stages in (("sA1a", ["signup_view", "signup_complete"]), ("sB1b", ["signup_view"])):
                db.record_visitor_event(conn, visitor_id="v" + sid.lower(), session_id=sid,
                                        stage="hero_cta_click", detail_title="hero_signup",
                                        when=f"{day}T10:00:00+09:00")
                for stage in stages:
                    db.record_visitor_event(conn, visitor_id="v" + sid.lower(), session_id=sid,
                                            stage=stage, when=f"{day}T10:01:00+09:00")
            # 문장 라벨(버튼 이름 아님)은 '기타' 행으로 표를 덮지 않는다.
            db.record_visitor_event(conn, visitor_id="vc1c", session_id="sC1c", stage="hero_cta_click",
                                    detail_title="상단 체험 버튼", when=f"{day}T10:02:00+09:00")
            payload = db.visitor_analytics(conn, days=7, today=day)
        rows = {row["cta_id"]: row for row in payload["cta_funnel"]}
        self.assertIn("hero_signup", rows)
        self.assertEqual(rows["hero_signup"]["clicks"], 2)
        self.assertEqual(rows["hero_signup"]["signup_view"], 2)
        self.assertEqual(rows["hero_signup"]["signup_complete"], 1)
        self.assertNotIn("cta_other", rows)


class NaverDraftContextTest(unittest.TestCase):
    def test_structure_warnings_for_old_style_draft(self) -> None:
        draft = {"id": 1, "body_html": "<p>본문</p>", "body_text": "본문", "telegram_cta": "a", "web_cta": "b"}
        issues = naver_drafts.context_issues(draft, index={}, others=[])
        codes = {issue["code"] for issue in issues}
        self.assertIn("image_telegram_link", codes)
        self.assertIn("mid_telegram", codes)
        self.assertIn("insight_link", codes)

    def test_repeated_sentence_is_flagged(self) -> None:
        sentence = "미 연방준비제도가 2026-12-01 09:00 KST에 공식 보도자료를 공개했습니다."
        drafts = [
            {"id": 1, "body_text": sentence, "body_html": "x", "telegram_cta": "a", "web_cta": "b"},
            {"id": 2, "body_text": sentence, "body_html": "x", "telegram_cta": "c", "web_cta": "d"},
        ]
        issues = naver_drafts.review_drafts(drafts)
        self.assertTrue(any(i["code"] == "repeated_sentence" for i in issues[2]))

    def test_generated_draft_passes_structure_checks(self) -> None:
        post = content.rss_post("bok", _bok_item(), VERIFIED,
                                source_text="한국은행은 2026년 12월 1일 기준금리를 2.50%로 동결했습니다.")
        draft = naver_drafts.build_draft(dict(post, id=1), [])
        draft["id"] = 1
        issues = naver_drafts.context_issues(draft, index=naver_drafts.build_sentence_index([draft]), others=[])
        codes = {issue["code"] for issue in issues}
        self.assertNotIn("image_telegram_link", codes)
        self.assertNotIn("mid_telegram", codes)
        self.assertNotIn("bottom_telegram", codes)
        self.assertNotIn("insight_link", codes)


# --------------------------------------------------------------------- HTTP API
class AdminApiTest(unittest.TestCase):
    """임시 DB + 임시 비밀번호로 실제 서버를 띄워 새 어드민 API 를 검사한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.dir = Path("/tmp") / f"claredex-v37-api-{id(cls)}"
        cls.dir.mkdir(exist_ok=True)
        cls.db_path = cls.dir / "api.db"
        saved = config.DB_PATH
        config.DB_PATH = cls.db_path
        try:
            db.init_db()
            with db.session() as conn:
                conn.execute(
                    "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                    " source_hash, verified_at, summary_lines, market_impact, tags, created_at,"
                    " status, importance, conclusion, key_numbers, affected_assets, quality_score,"
                    " quality_flags) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("연준, 감정평가 면제 기준 발표", "macro", "미 연방준비제도(Fed)", "1차 공식",
                     "https://www.federalreserve.gov/x", "api-hash-1", VERIFIED,
                     json.dumps(["미 연준이 기준 금액을 35,500달러로 올렸습니다.", "영향 자산: 모기지"],
                                ensure_ascii=False),
                     "모기지에 영향을 줄 수 있습니다.", json.dumps(["경제"], ensure_ascii=False),
                     VERIFIED, "published", "S",
                     "미 연준이 기준 금액을 35,500달러로 올렸습니다.",
                     json.dumps(["기존 34,200달러 → 35,500달러"], ensure_ascii=False),
                     json.dumps(["모기지"], ensure_ascii=False), 100, json.dumps([])),
                )
                conn.commit()
        finally:
            config.DB_PATH = saved

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ, CLAREDEX_DB_PATH=str(cls.db_path), ADMIN_PASSWORD=ADMIN_PASSWORD,
                   CLAREDEX_ADMIN_AUTH_FILE=str(cls.dir / "admin_auth.json"),
                   CLAREDEX_ADMIN_AUDIT_FILE=str(cls.dir / "audit.jsonl"),
                   CLAREDEX_FETCH_ARTICLE="0", SNS_INSIGHTS_ENABLED="0", SNS_AUTOPILOT_ENABLED="0")
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
        cls.cookie = ""
        if cls.ready:
            status, headers, _ = _request(cls.base + "/api/admin/login", "POST",
                                          {"password": ADMIN_PASSWORD})
            if status == 200:
                cls.cookie = (headers.get("Set-Cookie") or "").split(";")[0]

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            pass
        for path in cls.dir.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            cls.dir.rmdir()
        except OSError:
            pass

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("서버가 준비되지 않았습니다")
        # 테스트가 직접 DB 에 쓰는 값도 임시 DB 로만 가게 한다(개발 DB 를 건드리지 않는다).
        self._db_patch = mock.patch.object(config, "DB_PATH", type(self).db_path)
        self._db_patch.start()

    def tearDown(self) -> None:
        self._db_patch.stop()

    def test_admin_endpoints_require_session(self) -> None:
        for path in ("/api/admin/quality", "/api/admin/leads", "/api/admin/editorial"):
            status, _, _ = _request(self.base + path)
            self.assertEqual(status, 401, path)

    def test_quality_warnings_shape(self) -> None:
        status, _, raw = _request(self.base + "/api/admin/quality", cookie=self.cookie)
        self.assertEqual(status, 200)
        data = _json(raw)
        keys = {w["key"] for w in data["warnings"]}
        for key in ("template", "drafts", "kr_stock", "collector", "preload"):
            self.assertIn(key, keys)
        self.assertTrue(any(w["severity"] == "ok" for w in data["warnings"]))

    def test_lead_patch_updates_status(self) -> None:
        with db.session() as conn:
            lead = db.add_lead(conn, kind="pro_waitlist", phone="010-2222-3333",
                               interest="국내주식", source_title="연준 발표")
        status, _, raw = _request(self.base + "/api/admin/leads", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertGreaterEqual(_json(raw)["count"], 1)

        status, _, raw = _request(self.base + f"/api/admin/leads/{lead['id']}", "PATCH",
                                  {"status": "replied", "note": "전화 완료"}, cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(_json(raw)["lead"]["status"], "replied")

        status, _, _ = _request(self.base + f"/api/admin/leads/{lead['id']}", "PATCH",
                                {"status": "nope"}, cookie=self.cookie)
        self.assertEqual(status, 400)
        status, _, _ = _request(self.base + "/api/admin/leads/99999", "PATCH",
                                {"status": "done"}, cookie=self.cookie)
        self.assertEqual(status, 404)

    def test_editorial_patch_reaches_first_html(self) -> None:
        status, _, raw = _request(self.base + "/api/admin/editorial", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(_json(raw)["hero"]["default_main"])

        hero = {"main": "테스트용 히어로 카피", "sub": "테스트용 서브 카피"}
        today = {"enabled": True, "title": "테스트 오늘의 한 장",
                 "conclusion": "시험용 3초 결론입니다.", "source": "테스트 출처",
                 "verified_at": "12.01 20:00", "assets": "테스트 자산"}
        status, _, raw = _request(self.base + "/api/admin/editorial", "PATCH",
                                  {"hero": hero, "today": today}, cookie=self.cookie)
        self.assertEqual(status, 200)
        saved = _json(raw)
        self.assertEqual(saved["hero"]["main"], "테스트용 히어로 카피")
        self.assertTrue(saved["today"]["enabled"])

        status, _, html = _request(self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn("테스트용 히어로 카피", html)
        self.assertIn("테스트용 서브 카피", html)
        self.assertIn("테스트 오늘의 한 장", html)
        self.assertIn("시험용 3초 결론입니다.", html)
        self.assertNotIn("<!--ssr:hero-main-->", html)

        # 되돌리기 — 빈 값은 기본 문구로 복귀한다(다른 검사가 쓰는 DB 를 남기지 않는다).
        _request(self.base + "/api/admin/editorial", "PATCH",
                 {"hero": {"main": "", "sub": ""},
                  "today": {"enabled": False, "title": "", "conclusion": "", "source": "",
                            "verified_at": "", "assets": ""}}, cookie=self.cookie)
        status, _, html = _request(self.base + "/")
        self.assertEqual(html.count('class="hero-line"'), 2)
        for line in server.hero_main_lines():
            self.assertIn(line.replace("'", "&#39;"), html)

    def test_analytics_includes_cta_funnel(self) -> None:
        day = config.now_kst().date().isoformat()
        with db.session() as conn:
            db.record_visitor_event(conn, visitor_id="vfunnel", session_id="sfunnel",
                                    stage="hero_cta_click", detail_title="hero_signup",
                                    when=f"{day}T09:00:00+09:00")
            db.record_visitor_event(conn, visitor_id="vfunnel", session_id="sfunnel",
                                    stage="signup_view", when=f"{day}T09:02:00+09:00")
        status, _, raw = _request(self.base + "/api/admin/analytics?days=14", cookie=self.cookie)
        self.assertEqual(status, 200)
        rows = {row["cta_id"]: row for row in _json(raw)["cta_funnel"]}
        self.assertIn("hero_signup", rows)
        self.assertEqual(rows["hero_signup"]["signup_view"], 1)

    def test_naver_drafts_carry_context_issues(self) -> None:
        status, _, raw = _request(self.base + "/api/naver-drafts", cookie=self.cookie)
        self.assertEqual(status, 200)
        for draft in _json(raw)["drafts"]:
            self.assertIn("context_issues", draft)
            self.assertIn("context_score", draft)


if __name__ == "__main__":
    unittest.main()
