"""SNS·블로그 링크 UTM 부착 테스트 (PR #34).

- utm.tag_url: 우리 사이트 주소에만 utm_source·utm_medium 을 붙이고, 이미 있으면 유지한다.
- 발행 모듈(텔레그램·쓰레드·인스타그램·네이버 블로그)이 실제로 태그된 링크를 내보내는지 확인한다.

실행:
    python3 tests/test_utm.py
    python3 -m pytest tests/test_utm.py -q      (레포 루트에서)
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import insights_collector as ic  # noqa: E402
import naver_drafts  # noqa: E402
import sns_autopilot  # noqa: E402
import sns_studio  # noqa: E402
import utm  # noqa: E402


class TagUrlTest(unittest.TestCase):
    def test_site_url_gets_source_and_medium(self) -> None:
        tagged = utm.tag_url("https://www.claredex.com/", "telegram")
        self.assertIn("utm_source=telegram", tagged)
        self.assertIn("utm_medium=social", tagged)
        self.assertTrue(tagged.startswith("https://www.claredex.com/"))

    def test_existing_query_and_fragment_survive(self) -> None:
        tagged = utm.tag_url("https://claredex.com/?alert=kimp_high#post-3", "threads")
        self.assertIn("alert=kimp_high", tagged)
        self.assertIn("utm_source=threads", tagged)
        self.assertTrue(tagged.endswith("#post-3"))

    def test_existing_utm_source_is_kept(self) -> None:
        original = "https://www.claredex.com/?utm_source=newsletter&utm_campaign=dec"
        self.assertEqual(utm.tag_url(original, "telegram"), original)

    def test_external_and_relative_urls_are_untouched(self) -> None:
        self.assertEqual(utm.tag_url("https://www.sec.gov/Archives/x.htm", "telegram"),
                         "https://www.sec.gov/Archives/x.htm")
        self.assertEqual(utm.tag_url("/signup.html", "threads"), "/signup.html")
        self.assertEqual(utm.tag_url("", "threads"), "")

    def test_medium_can_be_changed_and_is_not_duplicated(self) -> None:
        tagged = utm.tag_url("https://www.claredex.com/a", "naver_blog", medium="blog")
        self.assertIn("utm_medium=blog", tagged)
        self.assertEqual(tagged.count("utm_medium"), 1)

    def test_site_link_builds_absolute_tagged_url(self) -> None:
        link = utm.site_link("instagram", path="/?from=reels")
        self.assertTrue(link.startswith("https://"))
        self.assertIn("claredex.com", link)
        self.assertIn("from=reels", link)
        self.assertIn("utm_source=instagram", link)

    def test_source_for_normalises_channel_names(self) -> None:
        self.assertEqual(utm.source_for("Telegram"), "telegram")
        self.assertEqual(utm.source_for("threads"), "threads")
        self.assertEqual(utm.source_for("naver_blog"), "naver_blog")


class PublisherTaggingTest(unittest.TestCase):
    """2026-12-04 부터 SNS 글에는 우리 주소를 붙이지 않는다(사용자 지시).

    UTM 은 네이버 블로그처럼 주소가 실제로 필요한 곳에만 남는다. 쓰레드·텔레그램·릴스는
    사람들이 궁금해하는 내용만 쓰고 링크를 넣지 않는다.
    """

    def test_sns_autopilot_breaking_copy_has_no_site_link(self) -> None:
        content = sns_autopilot.build_content(
            {"kind": "price", "symbol": "BTC", "observed": -5.42, "price": 75_000_000,
             "headline": "비트코인 5.42% 급락", "values": {}},
            None, None)
        for text in (content["threads"]["text"], content["telegram"]["text"]):
            self.assertNotIn("claredex.com", text)
            self.assertNotIn("http", text)
            self.assertNotIn("#", text)
            self.assertLessEqual(len(text), 500)

    def test_reels_caption_has_no_site_link(self) -> None:
        reels = sns_studio.build_reels_script()
        caption = reels.get("caption") or ""
        self.assertNotIn("claredex.com", caption)
        self.assertNotIn("http", caption)
        self.assertNotIn("#", caption)

    def test_insights_copy_has_no_site_link(self) -> None:
        summary = {"title": "온체인 요약", "lines": ["a", "b"], "takeaway": "결론"}
        for text in (ic.build_threads_text(summary), ic.build_telegram_caption(summary)):
            self.assertNotIn("claredex.com", text)
            self.assertNotIn("http", text)

    def test_naver_draft_links_are_tagged(self) -> None:
        post = {
            "id": 1, "title": "테스트 공시", "category": "coin", "topic": "filing",
            "source_name": "SEC", "source_grade": "S", "source_url": "https://www.sec.gov/x",
            "summary_lines": ["한 줄", "두 줄"], "market_impact": "영향",
            "verified_at": "2026-12-01T09:00:00+09:00", "published_at": None,
            "image_path": "/images/x.png",
        }
        draft = naver_drafts.build_draft(post, [])
        self.assertIn("utm_source=naver_blog", draft["body_html"])
        self.assertIn("utm_source=naver_blog", draft["body_text"])

    def test_wrong_channel_is_not_mixed_in(self) -> None:
        content = sns_autopilot.build_content(
            {"headline": "테스트", "url": config.WEB_URL}, None, None)
        self.assertNotIn("utm_source=instagram", content["threads"]["text"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
