"""v78 — 사업자 푸터 · 이용약관 · 개인정보처리방침.

  1) 모든 공개 화면(메인·가입·브리핑·글)의 하단 푸터가 같은 사업자 정보를 보여 준다:
     웨일파트너스 · 대표 성민성 · 사업자등록번호 724-44-01394 ·
     사업장 소재지 · 문의 whalepartners38@gmail.com.
     (2026-12-27 일반과세자 개인사업자 등록 — 법인등록번호는 표시하지 않는다.)
     푸터에서 이용약관(/terms.html)과 개인정보처리방침(/privacy.html)로 바로 갈 수 있다.
  2) /terms · /terms.html · /privacy · /privacy.html 이 로그인 없이 열리고, 두 문서가
     실제 서비스 내용(원문 요약·지표/일정·포지션 진단·웹 푸시·전자책·커뮤니티)과
     실제 수집 항목(휴대폰 번호·인증 기록·IP·쿠키/세션·UTM·푸시 구독·문의)에 맞는다.
  3) 옛 문의 주소(AdminContact@claredex.com)는 화면·서버·설정 어디에도 남지 않는다.
  4) 에셋 버전은 ?v=20261214v97.

실행:
    python3 -m pytest tests/test_v78_legal_footer.py -q      (레포 루트에서)
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests" / "security") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests" / "security"))

import config  # noqa: E402

import harness  # noqa: E402  (임시 DB·실제 서버 프로세스)

ASSET_VERSION = "20261214v97"
PUBLIC_PAGES = ("index.html", "signup.html", "briefing.html", "post.html")
LEGAL_PAGES = ("terms.html", "privacy.html")
ALL_PAGES = PUBLIC_PAGES + LEGAL_PAGES

BIZ = {
    "상호": "웨일파트너스",
    "대표": "성민성",
    "사업자등록번호": "724-44-01394",
    "주소": "서울특별시 강남구 도산대로 419, 3층 307호(청담동, 아노블리81)",
    "이메일": "whalepartners38@gmail.com",
}


def _static(name: str) -> str:
    return (config.PUBLIC_DIR / name).read_text(encoding="utf-8")


def _footer(html: str) -> str:
    start = html.find('<footer class="site-footer">')
    end = html.find("</footer>", start)
    return html[start:end] if start >= 0 and end > start else ""


def _text(html: str) -> str:
    """태그를 걷어낸 본문 — 문구 검사는 화면에 실제로 보이는 글자로 한다."""
    body = re.sub(r"<script\b.*?</script>", " ", html, flags=re.S | re.I)
    body = re.sub(r"<style\b.*?</style>", " ", body, flags=re.S | re.I)
    body = re.sub(r"<[^>]+>", " ", body)
    body = body.replace("&nbsp;", " ").replace("&amp;", "&")
    return re.sub(r"\s+", " ", body)


# --------------------------------------------------------------------------- 1) 정적 파일
class LegalPagesExistTest(unittest.TestCase):
    def test_files(self) -> None:
        for name in LEGAL_PAGES:
            path = config.PUBLIC_DIR / name
            self.assertTrue(path.is_file(), f"public/{name} 이 있어야 합니다")
            html = path.read_text(encoding="utf-8")
            self.assertIn('<html lang="ko">', html, name)
            self.assertIn("</html>", html, name)

    def test_titles_and_canonical(self) -> None:
        terms = _static("terms.html")
        privacy = _static("privacy.html")
        self.assertIn("<title>이용약관 | 클레어덱스</title>", terms)
        self.assertIn("<title>개인정보처리방침 | 클레어덱스</title>", privacy)
        self.assertIn('<link rel="canonical" href="https://www.claredex.com/terms.html">', terms)
        self.assertIn('<link rel="canonical" href="https://www.claredex.com/privacy.html">', privacy)
        for html in (terms, privacy):
            self.assertIn('<meta name="robots" content="index, follow">', html)

    def test_pages_load_brand_assets(self) -> None:
        for name in LEGAL_PAGES:
            html = _static(name)
            self.assertIn(f"assets/style.css?v={ASSET_VERSION}", html, name)
            self.assertIn(f"assets/track.js?v={ASSET_VERSION}", html, name)
            # 상단 네비게이션 — 메인·가입·브리핑과 같은 브랜드 헤더
            self.assertIn('<header class="site-header">', html, name)
            self.assertIn('class="brand-name">CLAREDEX', html, name)
            self.assertIn('href="/briefing"', html, name)

    def test_legal_pages_link_each_other(self) -> None:
        self.assertIn('href="/privacy.html"', _static("terms.html"))
        self.assertIn('href="/terms.html"', _static("privacy.html"))


# --------------------------------------------------------------------------- 2) 푸터
class BusinessFooterTest(unittest.TestCase):
    def test_every_public_page_has_the_same_business_info(self) -> None:
        for name in ALL_PAGES:
            footer = _footer(_static(name))
            self.assertTrue(footer, f"{name}: 사업자 푸터가 없습니다")
            text = _text(footer)
            for key, value in BIZ.items():
                self.assertIn(value, text, f"{name} 푸터에 {key}({value})가 없습니다")

    def test_legal_links_in_every_footer(self) -> None:
        for name in ALL_PAGES:
            footer = _footer(_static(name))
            self.assertIn('href="/terms.html"', footer, f"{name}: 이용약관 링크")
            self.assertIn('href="/privacy.html"', footer, f"{name}: 개인정보처리방침 링크")

    def test_footer_keeps_disclaimer_and_brand(self) -> None:
        for name in ("index.html", "signup.html", "briefing.html", "terms.html", "privacy.html"):
            footer = _footer(_static(name))
            self.assertIn("CLAREDEX", footer, name)
            self.assertIn("정보의 출처부터, 판단의 근거까지.", footer, name)
            self.assertIn("매수·매도 권유 또는 수익 보장이 아닙니다", footer, name)

    def test_copyright_is_legal_name(self) -> None:
        for name in ALL_PAGES:
            self.assertIn("© 2026 웨일파트너스 · 클레어덱스", _footer(_static(name)), name)

    def test_footer_is_one_shared_block(self) -> None:
        """푸터 안의 사업자 줄은 페이지마다 같은 모양 — 값이 한 곳씩만 들어간다."""
        for name in ALL_PAGES:
            footer = _footer(_static(name))
            self.assertEqual(footer.count("724-44-01394"), 1, name)
            self.assertEqual(footer.count("mailto:whalepartners38@gmail.com"), 1, name)
            self.assertNotIn("법인등록번호", footer, name)
            self.assertNotIn("주식회사 웨일파트너스", footer, name)

    def test_old_contact_email_is_gone(self) -> None:
        for name in ALL_PAGES:
            self.assertNotIn("AdminContact", _static(name), name)
        for path in (ROOT / "server.py", ROOT / "config.py", ROOT / "push_service.py"):
            self.assertNotIn("AdminContact", path.read_text(encoding="utf-8"), path.name)

    def test_signup_consent_modal_links_policy(self) -> None:
        signup = _static("signup.html")
        self.assertIn("개인정보처리방침 전문 보기", signup)
        self.assertIn('href="/privacy.html"', signup)
        self.assertNotIn("AdminContact", signup)

    def test_signup_removes_duplicate_terms_line(self) -> None:
        """v85 — 가입 버튼 아래 약관 동의 고지는 지웠다(푸터·[보기] 모달과 중복).
        약관·방침으로 가는 길은 푸터와 동의 모달에 그대로 남아 있다."""
        signup = _static("signup.html")
        self.assertNotIn("동의한 것으로 봅니다", signup)
        self.assertNotIn("auth-legal", signup)
        self.assertIn('href="/terms.html"', signup)
        self.assertIn('href="/privacy.html"', signup)
        self.assertIn("개인정보처리방침 전문 보기", signup)


# --------------------------------------------------------------------------- 3) 문서 내용
class TermsContentTest(unittest.TestCase):
    """이용약관이 실제 서비스와 맞는지 — 항목이 빠지면 실패한다."""

    def setUp(self) -> None:
        self.html = _static("terms.html")
        self.text = _text(self.html)

    def test_operator_and_service_names(self) -> None:
        self.assertIn("웨일파트너스", self.text)
        self.assertNotIn("주식회사 웨일파트너스", self.text)
        self.assertNotIn("법인등록번호", self.text)
        self.assertIn("클레어덱스", self.text)
        self.assertIn("ClareDEX", self.text)

    def test_service_scope_matches_the_site(self) -> None:
        # v102 — 단방향 정보 제공: 커뮤니티(댓글·투표·광장)는 비활성화로 기재하고,
        # 행정 문의·환불 기준을 명시한다.
        for phrase in ("DART", "SEC EDGAR", "미 연준", "BLS",
                       "3줄 요약", "공식 발표 일정", "김치프리미엄", "포지션 시장관점 진단",
                       "웹 푸시", "전자책", "행정 문의", "단방향", "비활성화",
                       "전액 환불", "일할", "10%"):
            self.assertIn(phrase, self.text, f"이용약관에 '{phrase}'가 없습니다")

    def test_investment_notice(self) -> None:
        for phrase in ("참고 자료", "투자자문", "투자일임", "종목 추천이 아닙니다",
                       "수익을 보장하지 않으며", "책임은 이용자 본인에게", "과거 사례"):
            self.assertIn(phrase, self.text, f"투자 정보 고지에 '{phrase}'가 없습니다")

    def test_signup_and_member_duties(self) -> None:
        for phrase in ("휴대폰 번호", "인증번호", "만 14세 미만", "금지행위",
                       "지식재산권", "서비스의 변경·중단", "면책", "준거법", "대한민국 법령"):
            self.assertIn(phrase, self.text, f"이용약관에 '{phrase}'가 없습니다")

    def test_effective_date_and_contact(self) -> None:
        self.assertIn("2026년 12월 27일", self.text)
        self.assertIn("whalepartners38@gmail.com", self.text)
        self.assertIn("724-44-01394", self.text)


class PrivacyContentTest(unittest.TestCase):
    def setUp(self) -> None:
        self.html = _static("privacy.html")
        self.text = _text(self.html)

    def test_collected_items_match_the_code(self) -> None:
        for phrase in ("휴대폰 번호", "인증번호 발송·검증 기록", "접속 IP", "쿠키", "세션",
                       "UTM", "웹 푸시 구독 정보", "문의 내용", "관심자산", "마케팅 활용 동의"):
            self.assertIn(phrase, self.text, f"개인정보처리방침에 '{phrase}'가 없습니다")

    def test_purposes(self) -> None:
        for phrase in ("본인확인", "회원 식별", "웹 푸시 알림", "전자책", "문의 응대",
                       "통계 분석", "광고 성과 측정", "메타 픽셀"):
            self.assertIn(phrase, self.text, f"수집·이용 목적에 '{phrase}'가 없습니다")

    def test_retention_and_third_parties(self) -> None:
        for phrase in ("회원 탈퇴", "3개월", "제3자", "위탁", "솔라피", "호스팅", "Meta"):
            self.assertIn(phrase, self.text, f"보유·위탁 항목에 '{phrase}'가 없습니다")

    def test_user_rights_and_cookies(self) -> None:
        for phrase in ("열람", "정정", "삭제", "탈퇴", "동의는", "웹 푸시 알림은 브라우저",
                       "쿠키 저장을 거부"):
            self.assertIn(phrase, self.text, f"이용자 권리·쿠키 안내에 '{phrase}'가 없습니다")

    def test_officer_and_effective_date(self) -> None:
        self.assertIn("개인정보 보호책임자", self.text)
        self.assertIn("성민성", self.text)
        self.assertIn("서울특별시 강남구 도산대로 419", self.text)
        self.assertIn("2026년 12월 27일", self.text)
        self.assertIn("만 14세 미만", self.text)


# --------------------------------------------------------------------------- 4) 실제 서버
class LegalRouteTest(unittest.TestCase):
    """/terms · /privacy 가 로그인 없이 200 으로 열리고, 푸터가 실제 응답에도 실린다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = harness.start_server({"ADMIN_PASSWORD": "v78-legal-password"})

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()

    def _get(self, path: str):
        status, headers, raw = harness.http(self.srv.base + path)
        return status, headers, raw.decode("utf-8", "replace")

    def test_terms_routes(self) -> None:
        for path in ("/terms", "/terms.html"):
            status, headers, html = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertIn("이용약관", html, path)
            self.assertIn("text/html", headers.get("Content-Type", ""), path)
            self.assertIn("웨일파트너스", html, path)

    def test_privacy_routes(self) -> None:
        for path in ("/privacy", "/privacy.html"):
            status, headers, html = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertIn("개인정보처리방침", html, path)
            self.assertIn("text/html", headers.get("Content-Type", ""), path)
            self.assertIn("개인정보 보호책임자", html, path)

    def test_public_pages_serve_business_footer(self) -> None:
        for path in ("/", "/signup.html", "/briefing.html"):
            status, _, html = self._get(path)
            self.assertEqual(status, 200, path)
            footer = _footer(html)
            self.assertIn("724-44-01394", footer, path)
            self.assertIn('href="/terms.html"', footer, path)
            self.assertIn('href="/privacy.html"', footer, path)

    def test_post_page_footer(self) -> None:
        status, _, html = self._get("/p/does-not-exist")
        self.assertIn(status, (404, 302, 410), f"HTTP {status}")
        # 글 화면 템플릿 자체(post.html)가 같은 푸터를 갖는지는 정적 검사에서 확인한다.
        self.assertIn("724-44-01394", _footer(_static("post.html")))

    def test_asset_version(self) -> None:
        status, _, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn(f"style.css?v={ASSET_VERSION}", html)
        self.assertIn(f"app.js?v={ASSET_VERSION}", html)


if __name__ == "__main__":
    unittest.main()
