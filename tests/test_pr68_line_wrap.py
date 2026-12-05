"""PR #68 — 한글 줄바꿈·가독성 전수 수정의 구조 계약.

- 전역 조판: 어절 안에서 끊지 않는다(`word-break: keep-all`) + 넘칠 때만 끊는다
  (`overflow-wrap: break-word`), 제목은 줄 길이를 고르게(`text-wrap: balance`),
  문단은 마지막 줄에 한 단어만 남기지 않는다(`text-wrap: pretty`).
- 히어로 카피: `몇 %` 처럼 숫자와 단위가 줄 사이로 찢어지지 않는다.
- 좁은 지표 칸: 값(`71.4%`, `-0.0019%`)과 라벨(`공포탐욕`)이 한 덩어리로 남는다.
- 단계 배지(`STEP 2 · 번호 없이 가입`)는 두 줄로 쪼개지 않는다.
- 에셋 캐시 쿼리는 v58 — CSS 를 바꿨으니 브라우저가 새 파일을 받는다.
"""
from __future__ import annotations

import re
import unittest

import config
import server

V = "20261205v58"


def _css() -> str:
    return (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")


def _rule(selector: str, css: str) -> str:
    """단순 선택자 블록 본문을 꺼낸다(중괄호 중첩 없음)."""
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return m.group(1) if m else ""


class GlobalTypographyTest(unittest.TestCase):
    """전역 한글 조판 — 모든 페이지가 같은 규칙을 물려받는다."""

    def setUp(self) -> None:
        self.css = _css()

    def test_body_breaks_words_not_syllables(self) -> None:
        body = _rule("body", self.css)
        self.assertIn("word-break: keep-all", body)
        self.assertIn("overflow-wrap: break-word", body)

    def test_headings_balance_and_paragraphs_pretty(self) -> None:
        self.assertRegex(self.css, r"h1,\s*h2,\s*h3[^{]*\{[^}]*text-wrap:\s*balance")
        self.assertRegex(self.css, r"\bp,\s*li,[^{]*\{[^}]*text-wrap:\s*pretty")

    def test_nowrap_utility_exists(self) -> None:
        self.assertRegex(self.css, r"\.nowrap,\s*\.nw\s*\{[^}]*white-space:\s*nowrap")


class HeroCopyTest(unittest.TestCase):
    """히어로 — 사용자가 지적한 `몇 / %,` 분리."""

    def setUp(self) -> None:
        raw = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        start = raw.index("<!--ssr:hero-main-->")
        end = raw.index("<!--/ssr:hero-main-->", start)
        self.hero = raw[start:end]

    def test_hero_has_no_space_before_percent(self) -> None:
        self.assertNotIn("몇 %", self.hero)
        self.assertNotIn("% ,", self.hero)

    def test_hero_percent_is_attached(self) -> None:
        self.assertIn("매출 대비 몇%, 희석 몇%", self.hero)

    def test_server_default_matches_markup(self) -> None:
        self.assertIn("매출 대비 몇%, 희석 몇%", server.HERO_DEFAULT_MAIN)
        self.assertNotIn("몇 %", server.HERO_DEFAULT_MAIN)


class NarrowTileTest(unittest.TestCase):
    """좁은 지표 칸 — 긴 값이 이웃 칸을 밀어 숫자·단위를 찢지 않는다."""

    def setUp(self) -> None:
        self.css = _css()

    def test_metric_value_and_label_stay_on_one_line(self) -> None:
        self.assertIn("white-space: nowrap", _rule(".alt-now b", self.css))
        self.assertIn("white-space: nowrap", _rule(".alt-now span", self.css))

    def test_metric_tiles_wrap_two_by_two_on_phones(self) -> None:
        blocks = re.findall(r"@media \(max-width: 480px\) \{(.*?)\n\}", self.css, re.S)
        self.assertTrue(any(".alt-now li" in b and "calc(50% - 3px)" in b for b in blocks))

    def test_step_badge_never_splits(self) -> None:
        self.assertIn("white-space: nowrap", _rule(".vf-badge", self.css))
        self.assertIn("flex-wrap: wrap", _rule(".vf-step-head", self.css))


class AssetVersionTest(unittest.TestCase):
    """캐시 쿼리 — CSS·JS 가 같은 버전으로 갱신된다."""

    def test_every_page_uses_current_version(self) -> None:
        public = config.PUBLIC_DIR
        for name in ("index.html", "signup.html", "briefing.html", "post.html"):
            html = (public / name).read_text(encoding="utf-8")
            self.assertIn(f"style.css?v={V}", html, name)
            stale = re.findall(r"style\.css\?v=(?!%s)[0-9a-z]+" % V, html)
            self.assertEqual(stale, [], f"{name}: 오래된 캐시 쿼리 {stale}")

    def test_admin_pages_use_current_version(self) -> None:
        for name in ("index.html", "console.html"):
            html = (config.PUBLIC_DIR / "admin" / name).read_text(encoding="utf-8")
            self.assertIn(f"admin.css?v={V}", html, name)


if __name__ == "__main__":
    unittest.main()
