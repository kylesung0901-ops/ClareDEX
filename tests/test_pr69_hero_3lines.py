"""PR #69 — 히어로 제목 3줄 고정 · 시인성.

사용자가 첫 화면 제목이 모바일·데스크톱 모두 정확히 세 줄로 떨어지고, 가장 긴
2번째 줄(`클레어덱스는 매출 대비 몇%, 희석 몇%,`)이 390px 화면에서도 한 줄에
들어가도록 글자 크기를 맞춰 달라고 했다.

- 기본 문구는 `\n` 두 개로 나뉜 3줄이고, 서버는 줄마다 `<span class="hero-line">`.
- 글자 크기는 히어로 글 컬럼 폭(cqw)에 맞춰 정해진다(모바일 ≈21px / 데스크톱 2단 ≈32px).
- 361px 이상에서는 줄마다 줄바꿈을 막아 정확히 3줄, 그 아래는 넘치지 않게 자연 접힘.
- 어드민 편집기의 줄바꿈(\\n)이 첫 HTML 과 미리보기(`<br>`)에 그대로 반영된다.
- 에셋 캐시 쿼리는 v59.
"""
from __future__ import annotations

import re
import unittest

import config
import db
import server


def _css() -> str:
    return (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")


def _template_hero() -> str:
    raw = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
    start = raw.index("<!--ssr:hero-main-->")
    end = raw.index("<!--/ssr:hero-main-->", start)
    return raw[start:end]


class HeroDefaultLinesTest(unittest.TestCase):
    """기본 문구 · 줄 나누기 — 3줄이 데이터의 기준이다."""

    def test_default_has_three_lines(self) -> None:
        self.assertEqual(server.hero_main_lines(), [
            "뉴스는 '공시했다'에서 끝납니다.",
            "클레어덱스는 매출 대비 몇%, 희석 몇%,",
            "과거엔 어땠는지까지.",
        ])

    def test_default_constant_uses_newlines(self) -> None:
        self.assertEqual(server.HERO_DEFAULT_MAIN.count("\n"), 2)
        self.assertIn("매출 대비 몇%, 희석 몇%", server.HERO_DEFAULT_MAIN)

    def test_longest_line_fits_the_mobile_column(self) -> None:
        """가장 긴 줄은 24자 이내 — 390px(여백 40px)에서 한 줄에 들어가는 상한."""
        longest = max(server.hero_main_lines(), key=len)
        self.assertLessEqual(len(longest), server.HERO_LINE_MAX_CHARS)

    def test_blank_lines_are_dropped_and_empty_falls_back(self) -> None:
        self.assertEqual(server.hero_main_lines("첫 줄\n\n  \n둘째 줄"), ["첫 줄", "둘째 줄"])
        self.assertEqual(server.hero_main_lines("   "), server.hero_main_lines())
        self.assertEqual(server.hero_main_lines("한 줄만"), ["한 줄만"])


class HeroMarkupTest(unittest.TestCase):
    """정적 마크업 · 서버 렌더 — 줄마다 hero-line 하나."""

    def test_template_has_three_line_spans(self) -> None:
        block = _template_hero()
        self.assertEqual(block.count('class="hero-line"'), 3)
        for line in server.hero_main_lines():
            self.assertIn(line, block)

    def test_ssr_wraps_each_line_and_escapes(self) -> None:
        html = server._ssr_hero_main("a < b\n둘째 줄")
        self.assertEqual(html.count('class="hero-line"'), 2)
        self.assertIn("a &lt; b", html)
        self.assertNotIn("\n", html)

    def test_ssr_default_renders_three_spans(self) -> None:
        html = server._ssr_hero_main()
        self.assertEqual(html.count('class="hero-line"'), 3)
        self.assertIn("&#39;공시했다&#39;", html)

    def test_render_home_html_swaps_the_block(self) -> None:
        source = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        html = server.render_home_html(source, server.build_home_preload())
        self.assertNotIn("<!--ssr:hero-main-->", html)
        hero = html.split('id="heroTitle"', 1)[-1].split("</h1>", 1)[0]
        self.assertEqual(hero.count('class="hero-line"'), 3)


class HeroCssTest(unittest.TestCase):
    """CSS — 컬럼 폭 기준 크기 · 3줄 유지 · 넘침 방지."""

    def setUp(self) -> None:
        self.css = _css()

    def test_hero_copy_is_a_size_container(self) -> None:
        self.assertIn(".hero-copy { container-type: inline-size; }", self.css)

    def test_line_size_follows_the_column(self) -> None:
        self.assertIn(".hero h1 > .hero-line {", self.css)
        self.assertIn("min(6.05cqw, 32px)", self.css)
        # 컨테이너 단위를 모르는 브라우저는 vw 기준으로 같은 비율을 쓴다.
        self.assertRegex(self.css, r"font-size: clamp\(17px, 5\.2vw, 29px\)")

    def test_each_line_is_a_block(self) -> None:
        m = re.search(r"\.hero h1 > \.hero-line \{([^}]*)\}", self.css)
        self.assertIsNotNone(m)
        self.assertIn("display: block", m.group(1))

    def test_nowrap_only_above_tiny_phones(self) -> None:
        self.assertIn("@media (min-width: 361px)", self.css)
        self.assertIn(".hero h1:has(.hero-line + .hero-line) > .hero-line { white-space: nowrap; }",
                      self.css)


class EditorialEditorTest(unittest.TestCase):
    """어드민 — 줄바꿈을 그대로 받아 3줄로 내보낸다."""

    def test_hero_main_keeps_line_breaks_in_settings(self) -> None:
        self.assertIn("hero_main", db.MULTILINE_SETTING_KEYS)
        self.assertEqual(db._clean_lines(" 첫 줄 \n\n 둘째  줄\r\n셋째 줄 "), "첫 줄\n둘째 줄\n셋째 줄")
        # 다른 문구는 예전처럼 한 줄로 정리한다.
        self.assertEqual(db._clean_text("첫 줄\n둘째 줄"), "첫 줄 둘째 줄")

    def test_long_line_warning(self) -> None:
        """24자를 넘는 줄은 저장은 되지만 저장 응답이 경고를 준다."""
        short = server.hero_main_lines()
        self.assertIsNone(server._hero_line_warning("\n".join(short)))
        long_line = "가" * (server.HERO_LINE_MAX_CHARS + 1)
        warning = server._hero_line_warning("첫 줄\n" + long_line + "\n셋째 줄", "앞선 경고")
        self.assertIn("2번째 줄", warning)
        self.assertTrue(warning.startswith("앞선 경고 "))

    def test_textarea_takes_three_rows(self) -> None:
        html = (config.PUBLIC_DIR / "admin" / "console.html").read_text(encoding="utf-8")
        self.assertIn('id="heroMainInput" rows="3"', html)
        self.assertIn("줄마다 줄바꿈", html)

    def test_preview_renders_br(self) -> None:
        js = (config.PUBLIC_DIR / "admin" / "app.js").read_text(encoding="utf-8")
        self.assertIn('heroLines.map(esc).join("<br>")', js)


class AssetVersionTest(unittest.TestCase):
    def test_v59(self) -> None:
        index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn("style.css?v=20261205v61", index)


if __name__ == "__main__":
    unittest.main()
