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


# 메인 페이지의 모든 main > section (모바일/데스크톱 공통으로 좌우 중앙이어야 한다)
# v84 — 실측 속도 위젯(.latency)은 고객 화면에서 걷어냈다. 남은 8개 섹션이 계약이다.
MAIN_SECTIONS = ("hero", "derivatives", "featured", "carousel-block", "latest",
                 "schedule", "brief-teaser", "plans")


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
            "stats": {}, "ticker": {}, "calendar": {},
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


def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _parse_rules(css: str, condition: str | None = None) -> list[tuple[str | None, str, str]]:
    """style.css 를 (조건, 선택자, 선언) 목록으로 편다. @media 본문은 조건을 달고 재귀한다."""
    rules: list[tuple[str | None, str, str]] = []
    i, n = 0, len(css)
    while i < n:
        brace = css.find("{", i)
        if brace == -1:
            break
        depth, k = 1, brace + 1
        while k < n and depth:
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
            k += 1
        header = css[i:brace].strip()
        body = css[brace + 1:k - 1]
        if header.startswith("@"):
            nested = condition + " " + header if condition else header
            rules.extend(_parse_rules(body, nested))
        else:
            rules.append((condition, header, body))
        i = k
    return rules


def _applies_at_1440(condition: str | None) -> bool:
    """1440px 뷰포트에서 매치는지 — max-width: N (N < 1440) 이면 아닌 것으로 본다."""
    if not condition:
        return True
    for limit in re.findall(r"max-width:\s*(\d+)px", condition):
        if int(limit) < 1440:
            return False
    return True


def _margin_sides(body: str) -> dict[str, str]:
    """선언 블록 → {margin-left, margin-right}. shorthand 는 그 자리에서 풀어 쓴다."""
    out: dict[str, str] = {}
    for decl in body.split(";"):
        prop, sep, val = decl.partition(":")
        if not sep:
            continue
        prop = prop.strip().lower()
        parts = val.strip().split()
        if prop == "margin" and parts:
            sides = {"top": parts[0], "right": parts[0], "bottom": parts[0], "left": parts[0]}
            if len(parts) == 2:
                sides.update(right=parts[1], left=parts[1])
            elif len(parts) == 3:
                sides.update(right=parts[1], left=parts[1], bottom=parts[2])
            elif len(parts) >= 4:
                sides.update(right=parts[1], bottom=parts[2], left=parts[3])
            out["margin-left"] = sides["left"]
            out["margin-right"] = sides["right"]
        elif prop in ("margin-left", "margin-right"):
            out[prop] = " ".join(parts)
    return out


def _effective_margins(rules, selector: str) -> dict[str, str]:
    """파일 순서대로 캐스케이드한 margin-left/right (1440px 기준)."""
    result: dict[str, str] = {}
    for condition, header, body in rules:
        if not _applies_at_1440(condition):
            continue
        if selector not in [s.strip() for s in header.split(",")]:
            continue
        result.update(_margin_sides(body))
    return result


class MainSectionCenteringTest(unittest.TestCase):
    """PR #52 — 메인 9개 섹션이 1440px 에서 좌우 중앙에 온다.

    .derivatives / .brief-teaser 의 뒤쪽 `margin: 54px 0 0` 같은 shorthand 가
    `main > section` 의 margin-left/right: auto 를 0 으로 덮어써 왼쪽 벽에 붙던 회귀를 막는다.
    """

    def setUp(self) -> None:
        self.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        self.rules = _parse_rules(_strip_comments(self.css))

    def test_main_sections_are_centered_by_auto_margins(self) -> None:
        margins = _effective_margins(self.rules, "main > section")
        self.assertEqual(margins.get("margin-left"), "auto")
        self.assertEqual(margins.get("margin-right"), "auto")

    def test_no_main_section_overrides_horizontal_margins(self) -> None:
        for cls in MAIN_SECTIONS:
            with self.subTest(section=cls):
                margins = _effective_margins(self.rules, f".{cls}")
                for side in ("margin-left", "margin-right"):
                    if side in margins:
                        self.assertEqual(margins[side], "auto",
                                         f".{cls} {{{side}: {margins[side]}}} 이 중앙 정렬을 덮어쓴다")

    def test_three_left_shifted_sections_keep_auto_sides(self) -> None:
        for cls in ("derivatives", "brief-teaser"):
            with self.subTest(section=cls):
                margins = _effective_margins(self.rules, f".{cls}")
                # 규칙이 실제로 잡혀 있어야 테스트가 비어 있지 않다
                self.assertIn("margin-left", margins, f".{cls} 의 좌우 마진 규칙을 찾지 못했다")
                self.assertEqual(margins["margin-left"], "auto")
                self.assertEqual(margins["margin-right"], "auto")

    def test_zero_horizontal_shorthand_is_gone(self) -> None:
        for cls in ("derivatives", "brief-teaser"):
            for condition, header, body in self.rules:
                if not _applies_at_1440(condition):
                    continue
                if f".{cls}" not in [s.strip() for s in header.split(",")]:
                    continue
                sides = _margin_sides(body)
                for side in ("margin-left", "margin-right"):
                    if side in sides:
                        self.assertNotEqual(sides[side], "0",
                                            f".{cls} {{{side}: 0}} — shorthand 가운데 정렬을 지운다")


class HeroCtaTest(unittest.TestCase):
    """히어로에는 주 CTA 2개만 — 고객지원·Pro는 가입 안내로 내려간다."""

    def setUp(self) -> None:
        self.html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")

    def _hero(self) -> str:
        start = self.html.index('<section class="hero"')
        end = self.html.index("</section>", self.html.index('id="ahaPreview"'))
        return self.html[start:end + len("</section>")]

    def test_hero_has_single_signup_cta(self) -> None:
        # v83 — 텔레그램 이탈 버튼을 걷어내고 가입 CTA 하나로 모은다.
        hero = self._hero()
        self.assertEqual(hero.count('data-cta="hero_signup"'), 1)
        self.assertNotIn('data-cta="hero_telegram"', hero)
        self.assertNotIn('data-cta="hero_inquiry"', hero)
        self.assertNotIn('data-cta="hero_pro"', hero)

    def test_support_and_pro_live_in_plans(self) -> None:
        plans = self.html[self.html.index('id="plans"'):]
        # v102 단방향 정보 제공 — 1:1 문의 링크를 걷어내고 확정 요금과 Pro 대기 버튼을 둔다.
        self.assertNotIn('id="heroInquiry"', plans)
        self.assertNotIn("t.me/claredex_kr", plans)
        self.assertIn('id="heroPro"', plans)
        self.assertIn("월 9,900원", plans)
        self.assertIn("연 99,000원", plans)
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
