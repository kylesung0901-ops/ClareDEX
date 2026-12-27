"""v102 — 단방향 정보 제공(유사투자자문업 제출 기준) 회귀 테스트.

이 파일이 지키는 계약
  1) 기본 설정(ONE_WAY_MODE=True)에서 한 줄 광장 · 댓글 · 관점 투표 · 1:1 문의가
     프런트엔드와 공개 API 양쪽에서 모두 차단된다(HTTP 403 · error=one_way_mode).
  2) 공개 HTML(index.html · post.html · 렌더링된 / · /p/<id>)에는 활성 #plaza,
     댓글 작성 폼·댓글 목록, 관점 투표 UI, 1:1 문의 트리거가 없다.
  3) /terms 는 단방향 정보 제공 · 수익 보장 불가 · 손실 보전 불가 · 1:1 상담 불가 ·
     유료 서비스 청약철회·환불(7일 전액 환불, 일할 공제 + 위약금 최대 10%)을 담고,
     사업자 정보(웨일파트너스 · 724-44-01394 · whalepartners38@gmail.com)를 유지한다.
  4) 포지션 진단 · Pro 대기 · 전자책 요청 · 반응(도움됨 등)은 그대로 동작한다.

실행:
    python3 -m pytest tests/test_oneway_compliance.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests" / "security") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests" / "security"))

import config  # noqa: E402
import harness  # noqa: E402


def _static(name: str) -> str:
    return (config.PUBLIC_DIR / name).read_text(encoding="utf-8")


def _text(html: str) -> str:
    body = re.sub(r"<script\b.*?</script>", " ", html, flags=re.S | re.I)
    body = re.sub(r"<style\b.*?</style>", " ", body, flags=re.S | re.I)
    body = re.sub(r"<[^>]+>", " ", body)
    body = body.replace("&nbsp;", " ").replace("&amp;", "&")
    return re.sub(r"\s+", " ", body)


def _seed_post(db_path: Path, title: str = "v102 단방향 테스트 속보") -> int:
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.execute(
            """INSERT INTO posts (title, category, source_name, source_grade, source_url,
                                  source_hash, verified_at, summary_lines, market_impact,
                                  tags, created_at, importance, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (title, "us-stock", "미 SEC EDGAR", "전자공시", "https://example.com/v102",
             f"hash-v102-{title}", "2026-12-27T09:00:00+09:00",
             json.dumps(["요약 1", "요약 2"], ensure_ascii=False),
             "확인 포인트", json.dumps(["NVDA"]), "2026-12-27T09:00:00+09:00",
             "A", "published"),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


class StaticFrontEndTest(unittest.TestCase):
    """정적 공개 화면에 양방향 UI 와 1:1 문의 트리거가 남아 있지 않다."""

    def test_home_and_post_have_no_two_way_ui(self) -> None:
        for name in ("index.html", "post.html"):
            html = _static(name)
            for needle in (
                'id="plaza"', "plazaShell", "plazaForm",
                'id="commentForm"', 'id="commentList"', "comment-submit",
                'id="detailVote"', 'id="postVote"', "vote-block", "vote-option",
                'id="postComments"', 'id="commentCount"',
                "t.me/claredex_kr", 'data-cta="hero_inquiry"', 'data-cta="detail_inquiry"',
                "1:1 문의",
            ):
                self.assertNotIn(needle, html, f"{name} 에 '{needle}' 가 남아 있습니다")

    def test_signup_and_briefing_have_no_inquiry_trigger(self) -> None:
        for name in ("signup.html", "briefing.html", "calculator.html", "chart.html"):
            html = _static(name)
            for needle in (
                "t.me/claredex_kr", "inquiryForm", "sg-inquiry", "data-step=\"inquiry\"",
                'data-cta="signup_inquiry"', "1:1 문의",
            ):
                self.assertNotIn(needle, html, f"{name} 에 '{needle}' 가 남아 있습니다")

    def test_social_asset_is_disabled_stub(self) -> None:
        js = (config.PUBLIC_DIR / "assets" / "social.js").read_text(encoding="utf-8")
        self.assertIn("noop", js)
        self.assertNotIn("/api/plaza", js)
        self.assertNotIn("/votes", js)
        self.assertNotIn("/comments", js)
        index = _static("index.html")
        self.assertIn("social.js?v=20261227v102", index)

    def test_plans_show_confirmed_pro_pricing_and_refund_summary(self) -> None:
        html = _static("index.html")
        start = html.index('id="plans"')
        end = html.index("</section>", start)
        plans = html[start:end]
        for phrase in (
            "월 9,900원", "연 99,000원", "부가세 포함", "2개월 무료",
            "Pro 대기 신청", 'id="heroPro"',
            "결제일로부터 7일 이내 전액 환불", "일할 공제", "위약금 최대 10%",
            "유사투자자문업 신고 완료", "지표 알림 조건 무제한", "관심종목 10개",
            "데이터 내려받기 (CSV 월 1회)", "같은 유형 과거 기록(12개월) 전체",
        ):
            self.assertIn(phrase, plans, f"#plans 에 '{phrase}' 가 없습니다")
        # Pro 대기 버튼은 pro_waitlist 로 접수하고, inquiry(1:1 문의)로 보내지 않는다.
        self.assertIn('openLead("pro_waitlist", "hero_pro")', html)
        self.assertNotIn('openLead("inquiry"', html)
        # Pro 혜택 목록에는 금지 문구가 들어가지 않는다.
        benefit_items = re.findall(r"<li>(.*?)</li>", plans, re.S)
        self.assertTrue(benefit_items)
        for item in benefit_items:
            for banned in ("수익률", "적중률", "목표가", "매수/매도 타이밍",
                           "포지션 진단", "1:1 상담", "댓글", "투표", "광장"):
                self.assertNotIn(banned, item, f"Pro 혜택에 '{banned}' 가 들어 있습니다: {item}")


class TermsTest(unittest.TestCase):
    """/terms 가 유사투자자문업 제출 체크리스트와 일치한다."""

    def setUp(self) -> None:
        self.html = _static("terms.html")
        self.text = _text(self.html)

    def test_submission_disclosures(self) -> None:
        for phrase in ("7일", "전액 환불", "일할", "10%", "수익", "손실 보전",
                       "1:1", "단방향", "유사투자자문업", "청약철회", "환불", "중도해지",
                       "9,900원", "99,000원", "부가세 포함", "2개월 무료"):
            self.assertIn(phrase, self.text, f"이용약관에 '{phrase}' 가 없습니다")
        self.assertIn("단방향·불특정 다수 대상 정보 제공 서비스", self.text)
        self.assertIn("개별 포지션 진단", self.text)

    def test_article_12_5_prorated_refund_wording(self) -> None:
        """제12조 5항 — 중도해지 시 '이용한 기간'을 일할 공제하고 남은 금액에서 위약금을 공제한다."""
        self.assertIn("이용한 기간에 해당하는 금액을 일할 공제", self.text)
        self.assertNotIn("이용하지 않은 기간에 해당하는 금액을 일할 공제", self.text)
        self.assertIn("남은 금액에서 관계 법령상 허용되는 범위 내", self.text)
        self.assertIn("위약금 최대 10%", self.text)
        self.assertIn("공제한 뒤 환불합니다", self.text)

    def test_community_is_disabled_not_advertised(self) -> None:
        self.assertIn("비활성화", self.text)
        self.assertIn("한 줄 광장", self.text)
        self.assertNotIn("회원이 작성한 댓글·한 줄 의견", self.text)
        self.assertNotIn("문의 응대", self.text)
        self.assertNotIn("회원 커뮤니티 — 글별 관점 투표, 댓글, 종목 한 줄 광장", self.text)

    def test_business_info_and_effective_date(self) -> None:
        for phrase in ("웨일파트너스", "724-44-01394", "whalepartners38@gmail.com",
                       "2026년 12월 27일", "서울특별시 강남구 도산대로 419"):
            self.assertIn(phrase, self.text, f"이용약관에 '{phrase}' 가 없습니다")
        self.assertNotIn("2026년 12월 9일", self.text)

    def test_toc_anchors_match_sections(self) -> None:
        ids = re.findall(r'<section id="([^"]+)"', self.html)
        toc = re.findall(r'href="#(s\d+|biz)"', self.html)
        self.assertEqual(toc, ids)


class ServerOneWayTest(unittest.TestCase):
    """실제 서버 프로세스에서 공개 API 와 렌더링 HTML 을 검증한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = harness.start_server({"ADMIN_PASSWORD": "v102-oneway-password"})
        cls.post_id = _seed_post(cls.srv.workdir / "claredex.db")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()

    def _req(self, path: str, method: str = "GET", body: dict | None = None):
        status, headers, raw = harness.http(self.srv.base + path, method, body)
        return status, headers, raw

    def _json(self, path: str, method: str = "GET", body: dict | None = None):
        status, _, raw = self._req(path, method, body)
        return status, harness.json_body(raw)

    def _assert_one_way(self, status: int, data: dict, label: str) -> None:
        self.assertEqual(status, 403, f"{label}: HTTP {status} · {data}")
        self.assertFalse(data.get("ok"), label)
        self.assertEqual(data.get("error"), "one_way_mode", label)
        self.assertTrue(str(data.get("message") or "").strip(), label)

    def test_plaza_get_post_blocked(self) -> None:
        status, data = self._json("/api/plaza?symbol=BTC")
        self._assert_one_way(status, data, "GET /api/plaza")
        self.assertIn("한 줄 광장", data.get("message", ""))
        status, data = self._json("/api/plaza", "POST", {"symbol": "BTC", "body": "한 줄 의견"})
        self._assert_one_way(status, data, "POST /api/plaza")
        self.assertIn("한 줄 광장", data.get("message", ""))

    def test_comment_routes_blocked(self) -> None:
        for method, path, body in (
            ("POST", f"/api/posts/{self.post_id}/comments", {"body": "댓글"}),
            ("GET", f"/api/posts/{self.post_id}/comments", None),
            ("GET", f"/api/posts/{self.post_id}/engagement", None),
        ):
            status, data = self._json(path, method, body)
            self._assert_one_way(status, data, f"{method} {path}")

    def test_vote_routes_blocked(self) -> None:
        for method, path, body in (
            ("POST", f"/api/posts/{self.post_id}/votes", {"choice": "positive"}),
            ("GET", f"/api/posts/{self.post_id}/votes", None),
        ):
            status, data = self._json(path, method, body)
            self._assert_one_way(status, data, f"{method} {path}")

    def test_inquiry_lead_blocked_with_admin_email_notice(self) -> None:
        status, data = self._json("/api/leads", "POST",
                                  {"kind": "inquiry", "contact": "test@example.com",
                                   "note": "투자 상담 문의"})
        self._assert_one_way(status, data, "POST /api/leads kind=inquiry")
        msg = data.get("message", "")
        self.assertIn("1:1 문의는 운영하지 않습니다", msg)
        self.assertIn("whalepartners38@gmail.com", msg)

    def test_allowed_flows_still_work(self) -> None:
        # Pro 대기 신청 — 계속 접수되고, 응답에 1:1 문의 링크(inquiry_telegram)는 노출하지 않는다.
        status, data = self._json("/api/leads", "POST",
                                  {"kind": "pro_waitlist", "phone": "010-1234-5678",
                                   "interest": "국내주식(DART)"})
        self.assertEqual(status, 201, data)
        self.assertTrue(data.get("ok"))
        self.assertNotIn("inquiry_telegram", data)

        # 전자책 요청 — 계속 접수
        status, data = self._json("/api/leads", "POST",
                                  {"kind": "ebook_request", "phone": "010-1234-5679"})
        self.assertEqual(status, 201, data)
        self.assertTrue(data.get("ok"))

        # 반응(도움됨) — 계속 동작하고 단방향 모드에서도 반응 집계만 읽을 수 있다.
        status, data = self._json(f"/api/posts/{self.post_id}/reactions", "POST",
                                  {"kind": "like", "delta": 1})
        self.assertEqual(status, 200, data)
        self.assertEqual(int((data.get("reactions") or {}).get("like") or 0), 1)
        status, data = self._json(f"/api/posts/{self.post_id}/reactions")
        self.assertEqual(status, 200, data)
        self.assertEqual(int((data.get("reactions") or {}).get("like") or 0), 1)

        # 포지션 진단 공개 집계 — 그대로 200
        status, data = self._json("/api/position/today")
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"))

    def test_public_api_posts_hide_counts_and_discussion(self) -> None:
        status, data = self._json("/api/posts")
        self.assertEqual(status, 200, data)
        posts = data.get("posts") or []
        self.assertTrue(posts)
        for post in posts[:5]:
            self.assertEqual(int(post.get("comment_count") or 0), 0)
            self.assertEqual(int(post.get("vote_count") or 0), 0)
            self.assertNotIn("discussion_question", post)

        status, data = self._json(f"/api/posts/{self.post_id}")
        self.assertEqual(status, 200, data)
        post = data.get("post") or {}
        self.assertEqual(int(post.get("comment_count") or 0), 0)
        self.assertEqual(int(post.get("vote_count") or 0), 0)
        self.assertNotIn("discussion_question", post)

    def test_home_rendered_html_is_one_way(self) -> None:
        status, _, raw = self._req("/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8", "replace")
        for needle in ('id="plaza"', "plazaShell", "plazaForm",
                       'id="detailVote"', 'id="commentForm"', "comment-submit",
                       "t.me/claredex_kr", "hero_inquiry", "detail_inquiry"):
            self.assertNotIn(needle, html, f"/ 에 '{needle}' 가 남아 있습니다")
        for phrase in ("월 9,900원", "연 99,000원", "부가세 포함", "Pro 대기 신청"):
            self.assertIn(phrase, html, f"/ 에 '{phrase}' 가 없습니다")
        # 첫 응답 프리로드에도 광장 데이터가 비어 있다.
        match = re.search(r"window\.__CLAREDEX_PRELOAD__\s*=\s*(\{.*?\});</script>", html, re.S)
        self.assertIsNotNone(match, "preload 스크립트가 없습니다")
        preload = json.loads(match.group(1))
        self.assertEqual(preload.get("plaza") or {}, {})

    def test_post_rendered_html_is_one_way(self) -> None:
        status, _, raw = self._req(f"/p/{self.post_id}")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8", "replace")
        self.assertIn("v102 단방향 테스트 속보", html)
        for needle in ('id="postVote"', "vote-block", "vote-option",
                       'id="postComments"', 'id="commentForm"', "comment-submit",
                       "comment-gate", "discussion_question", "discuss-banner",
                       "t.me/claredex_kr", "1:1 문의"):
            self.assertNotIn(needle, html, f"/p/{self.post_id} 에 '{needle}' 가 남아 있습니다")

    def test_terms_route_includes_checklist(self) -> None:
        for path in ("/terms", "/terms.html"):
            status, _, raw = self._req(path)
            self.assertEqual(status, 200, path)
            text = _text(raw.decode("utf-8", "replace"))
            for phrase in ("7일", "전액 환불", "일할", "10%", "수익", "손실 보전",
                           "1:1", "단방향", "웨일파트너스", "724-44-01394",
                           "whalepartners38@gmail.com", "9,900원", "99,000원"):
                self.assertIn(phrase, text, f"{path} 에 '{phrase}' 가 없습니다")


if __name__ == "__main__":
    unittest.main()
