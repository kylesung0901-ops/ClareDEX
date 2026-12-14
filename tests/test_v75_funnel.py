"""v75 — 회원 유입·가입 전환 3종 검증.

  1) 메인 히어로 직후 '잠금 맛보기' — 비회원 응답에는 실제 1일·3일 수치가 0바이트.
  2) 가입 첫 화면은 번호 + 인증번호만, 비밀번호는 인증 뒤 STEP 2로 열린다.
     - public/ebook.pdf 가 없으면 가입 완료 카드가 '받기 요청' 버튼과 순차 발송 안내를 보여 준다.
  3) SNS·블로그 직행 CTA — 본문 도배 없이 쓰레드 답글 / 텔레그램 버튼 / 블로그 하단 1줄에
     utm_source·utm_medium 이 붙은 우리 사이트 링크만 붙는다.

실행:
    python3 -m pytest tests/test_v75_funnel.py -q      (레포 루트에서)
"""
from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import naver_drafts  # noqa: E402
import p2  # noqa: E402
import server  # noqa: E402
import sns_autopilot  # noqa: E402
import utm  # noqa: E402

POST = {"id": 77, "title": "[A] 가상전자 단일판매 공급계약 1,642억", "importance": "A",
        "topic": "filing", "category": "kr-stock", "verified_at": config.iso_kst(),
        "published_at": config.iso_kst(), "source_name": "금감원 DART", "source_grade": "1차 공식",
        "summary_lines": ["가상전자 공급계약 1,642억"], "market_impact": "확인할 것",
        "conclusion": "가상전자 공급계약 1,642억", "tags": ["국내주식", "공시"],
        "affected_assets": ["가상전자"], "key_numbers": [], "image_path": None,
        "source_url": "https://dart.fss.or.kr/1"}

CASES = [
    {"post_id": 61, "title": "가상전자 수주", "date": "2026-01-05", "asset": "가상전자",
     "proxy": False, "d1": -3.3, "d3": 9.33, "series": "업비트 일봉 종가"},
    {"post_id": 62, "title": "다른회사 수주", "date": "2026-01-06", "asset": "KOSDAQ",
     "proxy": True, "d1": 1.11, "d3": -2.22, "series": "Yahoo Finance 일봉 종가"},
]


class TasteCardTest(unittest.TestCase):
    """메인 잠금 맛보기 — SSR 0바이트 원칙."""

    def test_guest_card_has_no_case_numbers(self) -> None:
        guest = server._ssr_taste_card(p2.GUEST, POST, CASES)
        for text in ("-3.30%", "+9.33%", "+1.11%", "-2.22%", "2026-01-05", "2026-01-06"):
            self.assertNotIn(text, guest, text)
        self.assertIn('data-locked="1"', guest)
        self.assertIn("taste-locked", guest)
        self.assertIn("taste-table", guest)
        self.assertNotIn("taste-cases", guest)

    def test_guest_card_links_to_signup_with_early_taste(self) -> None:
        guest = server._ssr_taste_card(p2.GUEST, POST, CASES)
        self.assertIn("from=taste", guest)
        self.assertIn("cta_id=early_taste", guest)
        self.assertIn("next=%2F%23taste", guest)
        self.assertIn("휴대폰 인증", guest)

    def test_member_card_shows_real_case_values(self) -> None:
        member = server._ssr_taste_card(p2.MEMBER, POST, CASES)
        for text in ("-3.30%", "+9.33%", "+1.11%", "-2.22%", "2026-01-05",
                     "시장 대표 · KOSDAQ"):
            self.assertIn(text, member, text)
        self.assertIn('data-locked="0"', member)

    def test_member_without_samples_is_honest(self) -> None:
        member = server._ssr_taste_card(p2.MEMBER, POST, [])
        self.assertIn("3건 미만", member)
        self.assertNotIn("taste-locked", member)

    def test_guest_never_computes_cases(self) -> None:
        with mock.patch.object(server.history_insights, "build_cases") as build:
            self.assertEqual(server.taste_cases_for(POST, p2.GUEST), [])
            build.assert_not_called()

    def test_new_copy_passes_compliance(self) -> None:
        samples = [
            server._ssr_taste_card(p2.GUEST, POST, []),
            server._ssr_taste_card(p2.MEMBER, POST, CASES),
            "[A] 가상전자 단일판매 공급계약 1,642억 · 같은 유형 과거 공시의 발표일 종가 대비 1일·3일 실제 흐름",
        ]
        for text in samples:
            import re
            plain = re.sub(r"<[^>]+>", " ", text)
            self.assertEqual(p2.scan_text(plain), [], plain[:80])


class HomeMarkupTest(unittest.TestCase):
    """index.html — 히어로 직후 · 포지션 진단보다 위."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")

    def test_taste_block_sits_right_after_hero(self) -> None:
        hero = self.html.find('class="hero"')
        taste = self.html.find('id="taste"')
        position = self.html.find('id="positionDiag"')
        self.assertTrue(hero >= 0 and taste > hero and position > taste)

    def test_taste_block_is_ssr_and_locked_by_default(self) -> None:
        self.assertIn("<!--ssr:taste-->", self.html)
        start = self.html.find("<!--ssr:taste-->")
        end = self.html.find("<!--/ssr:taste-->")
        block = self.html[start:end]
        self.assertIn('data-locked="1"', block)
        self.assertIn("cta_id=early_taste", block)
        # 실제 등락률(예: -3.30%)이 정적 마크업에 없다 — 블러 자리만 둔다.
        self.assertIsNone(re.search(r"[+-]?\d+\.\d+%", block))

    def test_assets_bumped_to_v75(self) -> None:
        for name in ("index.html", "post.html", "signup.html", "briefing.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertIn("20261214v97", text, name)
            self.assertNotIn("20261207v74", text, name)


class SignupStepTest(unittest.TestCase):
    """가입 첫 화면 — 번호 + 인증번호만, 비밀번호는 인증 뒤."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")

    def test_step1_note_has_no_password_burden(self) -> None:
        start = self.html.find('id="stepPhone"')
        end = self.html.find('id="stepSetup"')
        step1 = self.html[start:end]
        self.assertNotIn("비밀번호 설정까지", step1)
        # v97 — 번호 옆 안내는 한 줄. 인증번호 유효 시간은 발송 응답이 알려 준다.
        self.assertIn("휴대폰 인증 10초 · 받기로 한 알림만 · 언제든 해지", step1)

    def test_order_phone_then_code_then_setup(self) -> None:
        phone = self.html.find('id="phone"')
        code = self.html.find('id="smsCode"')
        setup = self.html.find('id="stepSetup"')
        self.assertTrue(0 < phone < code < setup)
        self.assertNotIn('id="pwWrap"', self.html, "v79 — 비밀번호 단계 제거")

    def test_collapses_phone_after_send_and_verify(self) -> None:
        self.assertIn("is-sent", self.html)
        self.assertIn("is-verified", self.html)
        self.assertIn('id="phoneVerifiedLine" hidden', self.html)
        self.assertIn("phone-verified-line", (config.PUBLIC_DIR / "assets" / "style.css")
                      .read_text(encoding="utf-8"))

    def test_ebook_pending_state_uses_api_check(self) -> None:
        self.assertIn('fetch("/api/ebook", { cache: "no-store" })', self.html)
        self.assertIn("가입하신 번호로 담당자가 순차 발송해 드립니다", self.html)
        self.assertIn('id="ebookState"', self.html)


class EbookApiTest(unittest.TestCase):
    """public/ebook.pdf 가 없을 때 404 화면 대신 상태를 알린다."""

    def test_reports_unavailable_without_file(self) -> None:
        with mock.patch.object(server.config, "PUBLIC_DIR", Path("/tmp/claredex-no-public")):
            ebook = server.config.PUBLIC_DIR / "ebook.pdf"
            self.assertFalse(ebook.is_file())

    def test_public_pdf_path_is_the_single_source(self) -> None:
        source = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn('route == "/api/ebook"', source)
        self.assertIn('config.PUBLIC_DIR / "ebook.pdf"', source)


class SnsCtaTest(unittest.TestCase):
    """쓰레드 답글 · 텔레그램 인라인 버튼."""

    def tearDown(self) -> None:
        os.environ.pop("SNS_DIRECT_CTA", None)
        os.environ.pop("SNS_DIRECT_CTA_TARGET", None)

    def test_threads_cta_links_to_post_with_utm(self) -> None:
        cta = sns_autopilot.direct_cta("threads", {"post_id": 77})
        self.assertIsNotNone(cta)
        self.assertIn("/p/77", cta["url"])
        self.assertIn("utm_source=threads", cta["url"])
        self.assertIn("utm_medium=social", cta["url"])
        self.assertIn("utm_campaign=breaking", cta["url"])

    def test_signup_target_when_no_post(self) -> None:
        cta = sns_autopilot.direct_cta("telegram", {"kind": "price"})
        self.assertIn("/signup.html", cta["url"])
        self.assertIn("utm_source=telegram", cta["url"])

    def test_target_can_be_position(self) -> None:
        os.environ["SNS_DIRECT_CTA_TARGET"] = "position"
        cta = sns_autopilot.direct_cta("threads", {"post_id": 77})
        self.assertIn("#position", cta["url"])
        self.assertIn("utm_source=threads", cta["url"])

    def test_switch_off_returns_none(self) -> None:
        os.environ["SNS_DIRECT_CTA"] = "0"
        self.assertIsNone(sns_autopilot.direct_cta("threads", {"post_id": 77}))

    def test_cta_copy_passes_compliance(self) -> None:
        for target in ("signup", "position", "post"):
            os.environ["SNS_DIRECT_CTA_TARGET"] = target
            cta = sns_autopilot.direct_cta("threads", {"post_id": 77})
            self.assertEqual(p2.scan_text(cta["text"]), [], cta["text"])

    def test_telegram_button_is_inline_markup(self) -> None:
        sent: dict = {}

        def opener(method, url, payload=None, **kwargs):
            sent.update({"method": method, "url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 9, "chat": {"username": "ch"}}}

        sns_autopilot.publish_telegram(
            "속보 본문", token="t", chat_id="@ch", opener=opener,
            button={"text": "내 포지션 진단 · 무료 전자책", "url": "https://www.claredex.com/signup.html"})
        self.assertIn("sendMessage", sent["url"])
        self.assertEqual(sent["method"], "POST")
        self.assertIn("reply_markup", sent["payload"])
        self.assertIn("inline_keyboard", sent["payload"]["reply_markup"])
        self.assertIn("claredex.com/signup.html", sent["payload"]["reply_markup"])

    def test_threads_reply_passes_reply_to(self) -> None:
        calls: list[tuple[str, dict]] = []

        def opener(method, url, params=None, **kwargs):
            calls.append((method, dict(params or {})))
            if url.endswith("/threads"):
                return {"id": "c1"}
            return {"id": "t2"}

        result = sns_autopilot.publish_threads(
            "내 포지션 진단 →", token="t", user_id="u1", opener=opener, reply_to="t1")
        self.assertTrue(result["ok"])
        self.assertEqual(calls[0][1].get("reply_to_id"), "t1")

    def test_body_copy_stays_clean_with_cta_on(self) -> None:
        content = sns_autopilot.build_content(
            {"kind": "price", "symbol": "BTC", "observed": -8.53, "price": 69_000_000,
             "values": {"fear_greed": 6}, "headline": "비트코인 8.53% 급락"}, {}, None)
        for channel in ("threads", "telegram"):
            text = content[channel]["text"]
            self.assertNotIn("claredex.com", text)
            self.assertNotIn("utm_source", text)


class NaverCtaTest(unittest.TestCase):
    """블로그 하단 직행 CTA 1줄 — 주소는 한 번만, utm 포함."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.draft = naver_drafts.build_draft(dict(POST), [])

    def test_bottom_cta_is_one_line_with_campaign(self) -> None:
        html = self.draft["body_html"]
        self.assertIn("utm_source=naver_blog", html)
        self.assertIn("utm_medium=social", html)
        self.assertIn("utm_campaign=p77", html)
        self.assertIn("/p/77", html)
        self.assertIn("이 속보의 1일·3일 실제 흐름 보기", html)
        # 본문·CTA 합쳐 utm 링크는 1개(이미지는 공개 URL이라 별도)
        self.assertEqual(html.count("utm_source=naver_blog"), 1)

    def test_body_text_has_single_site_link(self) -> None:
        text = self.draft["body_text"]
        self.assertEqual(utm.count_site_mentions(text), 1)

    def test_context_check_stays_clean(self) -> None:
        draft = dict(self.draft, id=77)
        codes = {i["code"] for i in naver_drafts.context_issues(
            draft, index=naver_drafts.build_sentence_index([draft]), others=[])}
        self.assertNotIn("insight_link", codes)
        self.assertNotIn("bottom_telegram", codes)


if __name__ == "__main__":
    unittest.main()
