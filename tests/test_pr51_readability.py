"""PR #51 — 메인·어드민 가독성 개편의 구조 계약.

- 최신 속보는 첫 응답(SSR)·화면(JS) 모두 5건 + '이전 속보 더 보기'
- 필터/검색 상태가 바뀌면 다시 5건부터
- 어드민은 KPI 먼저, 글 품질 경고는 접힌 <details>
"""
from __future__ import annotations

import re
import unittest

import config
import server


def _post(i: int) -> dict:
    return {
        "id": i,
        "title": f"테스트 속보 {i}",
        "importance": "B",
        "category": "macro",
        "category_label": "경제",
        "source_name": "테스트 출처",
        "verified_at": "2026-12-03T10:00:00+09:00",
        "summary_lines": ["첫 줄", "둘째 줄", "셋째 줄"],
        "market_impact": "시장 영향 한 줄",
    }


class HomeFeedLimitTest(unittest.TestCase):
    """/ 첫 HTML — 5건 + 더 보기 마크업."""

    def setUp(self) -> None:
        self.source = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.html = server.render_home_html(self.source, {
            "posts": [_post(i) for i in range(1, 9)],
            "stats": {}, "ticker": {}, "calendar": {}, "latency": {},
        })

    def test_feed_renders_only_five_items(self) -> None:
        start = self.html.index('id="feed"')
        end = self.html.index("</section>", start)
        self.assertEqual(self.html[start:end].count('<article class="feed-item'), server.FEED_PAGE)

    def test_feed_more_button_counts_rest(self) -> None:
        self.assertIn('data-feed-more="open"', self.html)
        self.assertIn("이전 속보 더 보기", self.html)
        self.assertIn(f"남은 {8 - server.FEED_PAGE}건", self.html)

    def test_no_leftover_ssr_markers(self) -> None:
        self.assertNotIn("<!--ssr:", self.html)

    def test_feed_body_is_two_lines(self) -> None:
        start = self.html.index('id="feed"')
        end = self.html.index("</section>", start)
        block = self.html[start:end]
        self.assertIn('<p class="feed-body">첫 줄 둘째 줄</p>', block)
        self.assertNotIn("첫 줄 둘째 줄 셋째 줄", block)


class HomeFeedScriptTest(unittest.TestCase):
    """index.html 인라인 JS — 기본 5건·펼침·필터 변경 시 초기화."""

    def setUp(self) -> None:
        self.html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")

    def test_page_size_and_more_renderer(self) -> None:
        self.assertIn("const FEED_PAGE = 5;", self.html)
        self.assertIn("function feedMoreHTML(", self.html)
        self.assertIn('data-feed-more="open"', self.html)
        self.assertIn('data-feed-more="close"', self.html)

    def test_filter_change_resets_expansion(self) -> None:
        self.assertIn("if (listKey !== state.feedKey) { state.feedKey = listKey; state.feedExpanded = false; }", self.html)

    def test_click_handler_rerenders_feed(self) -> None:
        self.assertIn('closest("[data-feed-more]")', self.html)
        self.assertIn('state.feedExpanded = open;', self.html)


class AdminPriorityTest(unittest.TestCase):
    """어드민 대시보드 — KPI 먼저, 품질 경고는 접힌 details."""

    def setUp(self) -> None:
        self.html = (config.PUBLIC_DIR / "admin" / "console.html").read_text(encoding="utf-8")
        self.css = (config.PUBLIC_DIR / "admin" / "admin.css").read_text(encoding="utf-8")
        self.js = (config.PUBLIC_DIR / "admin" / "app.js").read_text(encoding="utf-8")

    def test_kpi_grid_before_quality_panel(self) -> None:
        self.assertLess(self.html.index('id="kpiGrid"'), self.html.index('id="qualityPanel"'))
        self.assertIn('kpi-grid kpi-grid-5', self.html)

    def test_quality_panel_is_collapsible(self) -> None:
        block = self.html[self.html.index('id="qualityPanel"') - 60:self.html.index('id="qualityPanel"') + 300]
        self.assertIn("<details", block)
        self.assertIn("<summary", block)
        self.assertIn('id="qualitySummary"', self.html)

    def test_quality_summary_is_rendered(self) -> None:
        self.assertIn('$("#qualitySummary")', self.js)
        self.assertIn("quality-summary-note", self.css)

    def test_big_bold_kpi_numbers(self) -> None:
        self.assertIn("font-weight: 800", self.css)
        self.assertIn("kpi-grid.kpi-grid-5", self.css)


class HeroCtaTest(unittest.TestCase):
    """히어로에는 주 CTA 2개만 — 고객지원·Pro는 가입 안내로 내려간다."""

    def setUp(self) -> None:
        self.html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")

    def _hero(self) -> str:
        start = self.html.index('<section class="hero"')
        end = self.html.index("</section>", self.html.index('id="ahaPreview"'))
        return self.html[start:end + len("</section>")]

    def test_hero_has_two_primary_ctas(self) -> None:
        hero = self._hero()
        self.assertEqual(hero.count('data-cta="hero_signup"'), 1)
        self.assertEqual(hero.count('data-cta="hero_telegram"'), 1)
        self.assertNotIn('data-cta="hero_inquiry"', hero)
        self.assertNotIn('data-cta="hero_pro"', hero)

    def test_support_and_pro_live_in_plans(self) -> None:
        plans = self.html[self.html.index('id="plans"'):]
        self.assertIn('id="heroInquiry"', plans)
        self.assertIn('id="heroPro"', plans)
        self.assertIn('id="heroSchedule"', self.html)

    def test_alert_bar_banner_removed(self) -> None:
        self.assertNotIn('id="alertBar"', self.html)
        self.assertNotIn('class="alert-bar"', self.html)

    def test_hero_has_one_live_phone_preview(self) -> None:
        hero = self._hero()
        self.assertEqual(hero.count('id="ahaPreview"'), 1)
        self.assertNotIn('id="simBell"', hero)


if __name__ == "__main__":
    unittest.main()
