"""v71 — 가입 페이지 스토리텔링 랜딩(.sg-* 구조)의 문구·계약·컴플라이언스 검사.

2026-12-07: 미스터마켓형 구조(결핍 훅 → 폰 목업 → 3단 스토리텔링 → Q&A → 무료·반론 FAQ → 최종 CTA)를
클레어덱스의 실제 무기(원문 3초 결론 · 과거 사례 1일·3일 · 포지션 순서도 · S등급 웹 푸시)로 다시 썼다.
v69의 첫 화면 계약(#phone + #sendSmsBtn 0스크롤)과 맥락 진입(from=position/derivatives/post)은 그대로다.

실행: python3 -m pytest tests/test_v71_signup_landing.py -q
"""
from __future__ import annotations

import unittest
from pathlib import Path

import config
import position_diag

ROOT = Path(__file__).resolve().parent.parent


def _read(name: str) -> str:
    return (config.PUBLIC_DIR / name).read_text(encoding="utf-8")


class StoryLandingMarkupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = _read("signup.html")

    # ---- 첫 화면
    def test_deficiency_hook_hero(self) -> None:
        self.assertIn('class="sg-badge" id="signupEyebrow">원문 공시·포지션 진단 · 무료<', self.html)
        self.assertIn('<span class="sg-h1-lead">내 포지션 흔들리는 이유,</span>', self.html)
        self.assertIn('<span class="sg-hl">아직도 기사 나온 뒤에 찾으세요?</span>', self.html)
        # v97 — 번호 옆 안내는 한 줄. 받기로 한 알림만 온다는 사실만 남긴다.
        self.assertIn("휴대폰 인증 10초 · 받기로 한 알림만 · 언제든 해지", self.html)

    def test_form_contract_from_v69(self) -> None:
        phone_at = self.html.find('id="phone"')
        code_at = self.html.find('id="smsCode"')
        setup_at = self.html.find('id="stepSetup"')
        self.assertTrue(0 < phone_at < code_at < setup_at, "번호 → 인증번호 → 2단계 설정 순서")
        for needle in ('id="sendSmsBtn"', 'id="verifySmsBtn"', 'id="marketing"', 'id="requestNote"',
                       "휴대폰 인증 10초 · 받기로 한 알림만 · 언제든 해지"):
            self.assertIn(needle, self.html, needle)

    def test_phone_mockup_is_marked_as_example(self) -> None:
        self.assertIn('class="sg-phone-frame"', self.html)
        self.assertIn("DART 공급계약 공시", self.html)
        self.assertIn("같은 유형 과거 사례 3건", self.html)
        self.assertIn("내 포지션 4단계 순서도", self.html)
        self.assertIn("[예시]", self.html)
        self.assertIn("실제 공시가 아닙니다", self.html)

    # ---- 1단
    def test_four_values_and_closing(self) -> None:
        for title in ("공시 원문 3초 결론", "같은 유형 과거 사례 3건",
                      "내 포지션 핵심포인트·순서도", "잠든 사이 S등급 기습 푸시"):
            self.assertIn(f"<h3>{title}</h3>", self.html, title)
        self.assertIn("기사 뒤지는 시간은 줄고, 판단할 근거만 남습니다", self.html)

    # ---- 2단
    def test_pain_point_three_questions(self) -> None:
        for q, a in (
            ("갑자기 기습 공시(유상증자·수주·8-K)가 뜨면?", "3초 결론 푸시"),
            ("공포탐욕·김프가 극단 구간에 닿으면?", "과거 7일 통계 즉시 열림"),
            ("FOMC·CPI가 새벽에 발표되면?", "잠금화면 3줄 요약"),
        ):
            self.assertIn(q, self.html, q)
            self.assertIn(a, self.html, a)
        self.assertIn("시장은 꼭 내가 안 보고 있을 때 움직이잖아요", self.html)

    # ---- 3단
    def test_faq_removes_objection_with_facts(self) -> None:
        self.assertIn("이거 나중에 유료로 바뀌거나 안내가 계속 오는 거 아니에요?", self.html)
        self.assertIn("기본 속보·포지션 진단·과거 사례 열람은 무료입니다. 보내 드리는 안내는 받기로 하신 전자책·S등급 급변 요약·맞춤 소식뿐이며, "
                      "메시지·메일의 수신 거부 링크나 마이페이지에서 언제든 끌 수 있습니다.", self.html)

    def test_inquiry_block_removed_in_one_way_mode(self) -> None:
        # v102 단방향 정보 제공 — 가입 화면의 1:1 문의 폼·접수 스크립트를 걷어냈다.
        self.assertNotIn("맞춤 알림 연동 · 서비스 제휴 · 의견이 있으신가요?", self.html)
        self.assertNotIn('id="inquiryForm"', self.html)
        self.assertNotIn('id="inquiryContact"', self.html)
        self.assertNotIn('kind: "inquiry"', self.html)
        self.assertNotIn('id="inquirySend"', self.html)
        # 정상 흐름인 전자책 요청(ebook_request)은 유지한다.
        self.assertIn("/api/leads", self.html)

    def test_final_cta_scrolls_to_phone(self) -> None:
        self.assertIn("뒤늦게 기사 보던 습관, 오늘 끝내세요", self.html)
        self.assertIn("지금 내 번호로 10초 만에 열기", self.html)
        self.assertIn('id="finalCta"', self.html)
        self.assertIn("phoneEl.scrollIntoView(", self.html)
        self.assertIn("phoneEl.focus({ preventScroll: true })", self.html)

    # ---- 유지 계약
    def test_entry_contexts_still_switch_headline_and_return(self) -> None:
        for needle in ("POSITION · 10초 인증 · FREE", "DERIVATIVES · 10초 인증 · FREE",
                       "POST · 10초 인증 · FREE", 'id="returnToPost"',
                       "raw.startsWith(\"/\")", "raw.startsWith(\"//\")"):
            self.assertIn(needle, self.html, needle)

    def test_compliance_notices_and_support_label_kept(self) -> None:
        for line in config.LEGAL_NOTICES:
            self.assertIn(line, self.html, line[:20])
        # v102 단방향 — 1:1 문의(고객지원 텔레그램) 대신 행정 문의 이메일만 둔다.
        self.assertNotIn("고객지원(가입·알림 설정·오류 문의 · 투자 상담 불가)", self.html)
        self.assertNotIn("t.me/claredex_kr", self.html)
        self.assertIn("whalepartners38@gmail.com", self.html)

    def test_assets_bumped_to_v72(self) -> None:
        self.assertIn("style.css?v=20261214v97", self.html)
        self.assertIn("track.js?v=20261214v97", self.html)
        self.assertNotIn("20261207v71", self.html)
        self.assertNotIn("20261207v70", self.html)

    def test_display_copy_has_no_banned_words(self) -> None:
        # v91 — 종목 진단의 '지금 고민' 선택지 「물타기 여부」는 **사용자가 고르는 분류 이름**이다
        #   (권유·단정 문구가 아니다). 이 라벨 하나만 빼고 나머지 문면은 그대로 검사한다.
        #   다른 금지어가 새로 들어오면 그대로 잡힌다.
        scrubbed = self.html.replace("<b>물타기 여부</b>", "<b>평단 대응</b>")
        self.assertEqual(position_diag.check_display_copy(scrubbed), [])
        self.assertEqual(position_diag.check_display_copy(self.html), ["물타기"])


class EbookLeadMagnetTest(unittest.TestCase):
    """가입 리드 마그넷 — 「실전 매매 바로 적용 매매법」 전자책."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = _read("signup.html")
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")

    def test_hero_gift_bait_is_in_first_screen(self) -> None:
        """v90 — 전자책 미끼는 체험 카드(#sgExperience) 안에서 1장 실제 문장으로 보여 준다.

        v91 — 첫 인터랙션이 종목 진단이 되어, 그 카드는 번호 폼 **아래**의 신뢰 근거로 내려왔다.
        """
        self.assertIn("가입 즉시", self.html)
        self.assertIn("「실전 매매 바로 적용 매매법」 전자책", self.html)
        self.assertIn('id="sgEbookPreview"', self.html)
        self.assertIn("무료 체험", self.html)
        self.assertGreater(self.html.find('id="sgEbookPreview"'), self.html.find('id="phone"'))

    def test_cover_image_shipped(self) -> None:
        cover = config.PUBLIC_DIR / "assets" / "ebook-cover.png"
        self.assertTrue(cover.is_file(), "전자책 표지 이미지 누락")
        self.assertGreater(cover.stat().st_size, 50_000, "표지 이미지가 너무 작습니다(저해상도 의심)")
        head = cover.read_bytes()[:8]
        self.assertEqual(head, b"\x89PNG\r\n\x1a\n")
        self.assertIn('ebook-cover.png?v=20261214v97', self.html)

    def test_ebook_story_section(self) -> None:
        self.assertIn('id="ebook"', self.html)
        self.assertIn("가입 즉시 드리는", self.html)
        for chapter in ("공시 원문 숫자로 급등·급락 전조 읽는 법",
                        "김프·펀딩비·공포탐욕 구간별 대응 기준",
                        "현물·선물 포지션 손익비·청산 거리 관리 원칙"):
            self.assertIn(chapter, self.html, chapter)
        self.assertIn("가입 완료 즉시 열람 가능", self.html)

    def test_ebook_delivery_on_step_two(self) -> None:
        self.assertIn('id="ebookCard"', self.html)
        self.assertIn('id="ebookDownload"', self.html)
        self.assertIn("가입하신 번호로 담당자가 순차 발송해 드립니다", self.html)
        self.assertIn('fetch(EBOOK_SRC, { method: "HEAD", cache: "no-store" })', self.html)
        self.assertIn('fetch("/api/ebook", { cache: "no-store" })', self.html)
        # 2단계(가입 완료) 화면 안에 있어야 한다
        setup_at = self.html.find('id="stepSetup"')
        card_at = self.html.find('id="ebookCard"')
        self.assertTrue(setup_at < card_at, "전자책 카드는 2단계 설정 화면 안에 있어야 합니다")

    def test_ebook_copy_passes_compliance(self) -> None:
        start = self.html.find('id="ebook"')
        end = self.html.find('id="pain"')
        section = self.html[start:end]
        self.assertEqual(position_diag.check_display_copy(section), [])
        for banned in ("수익 보장", "매수/매도 추천", "AI 투자 비서", "카톡으로 매일 발송"):
            self.assertNotIn(banned, section, banned)
        self.assertIn("특정 종목 추천이나 수익을 약속하는 자료가 아니라", section)


class StoryLandingStyleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")

    def test_dark_hero_and_gold_highlight(self) -> None:
        for sel in (".sg-hero {", ".sg-form-dark {", ".sg-h1-lead { white-space: nowrap; }",
                    ".sg-hl { color: #f6d06a; }", ".sg-hero-aside {", ".sg-inquiry {"):
            self.assertIn(sel, self.css, sel)
        self.assertIn("@media (min-width: 981px)", self.css)

    def test_story_sections_are_single_column_on_mobile(self) -> None:
        self.assertIn(".sg-value-grid { grid-template-columns: minmax(0, 1fr);", self.css)
        self.assertIn(".sg-pain-row { grid-template-columns: minmax(0, 1fr);", self.css)


if __name__ == "__main__":
    unittest.main(verbosity=2)
