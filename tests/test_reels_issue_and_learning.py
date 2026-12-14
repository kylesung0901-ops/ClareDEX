"""릴스 개편 + 조회수 자동 학습 루프 테스트 (2026-12-14).

- 매일 최대이슈·긴급속보 중심 소재 발굴 (sns_breaking: detect 우선순위·max_issue·issue_cause)
- 터진 릴스 문법 유지 + 이슈 기반 3컷 대본 (sns_autopilot: meme_title·issue_story·prepare_reels_script,
  sns_studio: build_reels_script story·select_scenario 학습 가중치)
- 인스타 인사이트 조회 (ig_reels_publish.fetch_reels_insights / list_recent_media)
- 6h/24h/72h 수집·성과 점수·패턴 학습·요약 (ig_reels_learn)

    python3 -m pytest -q tests/test_reels_issue_and_learning.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import ig_reels_learn as learn  # noqa: E402
import ig_reels_publish as ig  # noqa: E402
import sns_autopilot as sa  # noqa: E402
import sns_breaking as sb  # noqa: E402
import sns_studio  # noqa: E402

DAY = config.now_kst().date()
NOW = datetime(DAY.year, DAY.month, DAY.day, 17, 52, tzinfo=config.KST)
MARKET = {"values": {"btc_krw": 69_045_000.0, "kimchi_premium": 3.2, "fear_greed": 6},
          "items": [{"key": "btc_krw", "value": 69_045_000.0, "delta": -8.53},
                    {"key": "kimchi_premium", "value": 3.2},
                    {"key": "fear_greed", "value": 6}]}
CALM_MARKET = {"values": {"btc_krw": 69_045_000.0, "kimchi_premium": 1.2, "fear_greed": 44},
               "items": [{"key": "btc_krw", "value": 69_045_000.0, "delta": -0.8},
                         {"key": "kimchi_premium", "value": 1.2}]}

FIXED_SUBTITLES = ("장투해야지 ㅇㅈ?", "아까 -8%였는데?", "괜찮아 장기투자니까",
                   "오늘도 같이 맞은 우리", "안 산 사람 손")


def price_signal(delta: float = -8.53, **extra) -> dict:
    base = {"kind": "price", "symbol": "BTC", "topic": "btc_move", "importance": "S",
            "headline": f"비트코인 {abs(delta):.2f}% 급락", "observed": delta,
            "price": 69_045_000.0, "values": MARKET["values"],
            "at": config.iso_kst(NOW), "key": f"breaking:btc_move:{DAY.isoformat()}",
            "item": {"key": "btc_krw", "value": 69_045_000.0, "delta": delta}}
    base.update(extra)
    return base


def post(title: str, *, importance: str = "S", minutes_ago: int = 5, ident: int = 1,
         topic: str = "macro") -> dict:
    return {"id": ident, "title": title, "importance": importance,
            "published_at": config.iso_kst(NOW - timedelta(minutes=minutes_ago)),
            "topic": topic}


# ------------------------------------------------------------------ A. 소재 발굴
class IssueSelectionTest(unittest.TestCase):
    def test_market_shock_post_comes_before_price_move(self) -> None:
        signal = sb.detect(MARKET, [post("연준, 금리 인하 전격 발표")], NOW)
        self.assertEqual(signal["kind"], "post")
        self.assertEqual(signal["headline"], "연준, 금리 인하 전격 발표")

    def test_price_move_still_wins_when_no_market_shock(self) -> None:
        signal = sb.detect(MARKET, [], NOW)
        self.assertEqual(signal["kind"], "price")
        self.assertEqual(signal["topic"], "btc_move")

    def test_price_signal_carries_the_reason_from_latest_posts(self) -> None:
        signal = sb.detect(MARKET, [post("FOMC 금리 동결 결정", importance="A")], NOW)
        self.assertEqual(signal["kind"], "price")
        self.assertIn("fomc", [k.lower() for k in signal["cause_keywords"]])
        self.assertTrue(signal["cause_line"])

    def test_price_signal_without_news_has_empty_cause(self) -> None:
        signal = sb.detect(MARKET, [], NOW)
        self.assertEqual(signal["cause_keywords"], [])
        self.assertEqual(signal["cause_line"], "")

    def test_shock_keywords_and_score(self) -> None:
        self.assertIn("금리 인하", sb.shock_keywords("연준, 금리 인하 전격 발표"))
        self.assertGreater(sb.shock_score("FOMC 금리 인상"), sb.shock_score("ETF 승인"))
        self.assertEqual(sb.shock_score("그냥 평범한 소식"), 0.0)

    def test_max_issue_accepts_a_grade_with_market_shock(self) -> None:
        issue = sb.max_issue([post("연준 FOMC 금리 동결", importance="A")], CALM_MARKET, NOW)
        self.assertIsNotNone(issue)
        self.assertTrue(issue["reels_only"])
        self.assertEqual(issue["importance"], "A")

    def test_max_issue_skips_a_grade_without_market_shock(self) -> None:
        self.assertIsNone(sb.max_issue([post("신제품 출시 안내", importance="A")],
                                       CALM_MARKET, NOW))

    def test_max_issue_takes_a_grade_above_insight(self) -> None:
        issue = sb.max_issue([post("연준 FOMC 금리 동결", importance="A")], CALM_MARKET, NOW,
                             insights=[{"id": "i1", "title": "고래 지갑 ETF 매수 지속",
                                        "published_at": config.iso_kst(NOW)}])
        self.assertEqual(issue["kind"], "post")

    def test_max_issue_can_use_onchain_insight(self) -> None:
        issue = sb.max_issue([], CALM_MARKET, NOW,
                             insights=[{"id": "i2", "title": "ETF 자금 3일 연속 순유입",
                                        "summary": "기관 ETF로 자금이 들어오고 있다"}])
        self.assertIsNotNone(issue)
        self.assertEqual(issue["kind"], "insight")

    def test_daily_issue_works_without_any_price_move(self) -> None:
        issue = sa.daily_issue([post("연준 FOMC 금리 동결", importance="A")], CALM_MARKET, NOW)
        self.assertIsNotNone(issue)
        self.assertTrue(issue.get("reels_only"))
        self.assertEqual(issue["key"], "reels:issue:1")

    def test_daily_issue_prefers_breaking_when_price_moves(self) -> None:
        issue = sa.daily_issue([], MARKET, NOW)
        self.assertEqual(issue["kind"], "price")

    def test_daily_issue_respects_exclude_keys(self) -> None:
        posts = [post("연준 FOMC 금리 동결", importance="A", ident=1),
                 post("ETF 순유입 3일째", importance="A", ident=2)]
        first = sa.daily_issue(posts, CALM_MARKET, NOW)
        second = sa.daily_issue(posts, CALM_MARKET, NOW, exclude_keys=[first["key"]])
        self.assertIsNotNone(second)
        self.assertNotEqual(first["key"], second["key"])

    def test_max_issue_uses_learned_topic_weights(self) -> None:
        posts = [post("연준 FOMC 금리 동결", importance="A", ident=1, topic="macro"),
                 post("ETF 자금 3일 연속 순유입", importance="A", ident=2, topic="onchain")]
        plain = sb.max_issue(posts, CALM_MARKET, NOW)
        weighted = sb.max_issue(posts, CALM_MARKET, NOW,
                                topic_weights={"macro": 0.25, "onchain": 1.55})
        self.assertIsNotNone(plain)
        self.assertEqual(weighted["topic"], "onchain")
        self.assertEqual(weighted["key"], "reels:issue:2")

    # --- 2026-12-14 2차: 소형 개별주 공시보다 코인·거시·대형주를 먼저 고른다 ---------
    def test_public_interest_topic_scores_above_small_cap_disclosure(self) -> None:
        disclosure = sb.shock_score("프리티 유상증자 결정")
        for headline in ("비트코인 1억 돌파", "삼성전자 4분기 실적 발표", "연준 FOMC 금리 동결",
                         "엔비디아 신제품 공개"):
            self.assertGreater(sb.shock_score(headline), disclosure, headline)
        self.assertTrue(sb.is_small_stock_disclosure("프리티, [기재정정] 유상증자 결정"))
        self.assertTrue(sb.is_small_stock_disclosure("○○테크 단일판매·공급계약 체결"))
        # 대형주가 주체면 같은 공시라도 대중 소재다(이름이 있으면 조회수가 붙는 소재).
        self.assertFalse(sb.is_small_stock_disclosure("삼성전자 유상증자 결정"))
        self.assertFalse(sb.is_small_stock_disclosure("연준 FOMC 금리 동결"))

    def test_small_cap_disclosure_loses_to_large_cap_issue(self) -> None:
        posts = [post("프리티, [기재정정] 유상증자 결정", importance="A", ident=1, topic="kr-filing"),
                 post("삼성전자 4분기 실적 발표", importance="A", ident=2, topic="earnings")]
        issue = sb.max_issue(posts, CALM_MARKET, NOW)
        self.assertIsNotNone(issue)
        self.assertEqual(issue["key"], "reels:issue:2")
        self.assertEqual(issue["issue_tier"], "public")

    def test_small_cap_disclosure_loses_to_coin_issue(self) -> None:
        posts = [post("프리티 [기재정정] 주요사항보고서 유상증자결정 전환사채권발행",
                      importance="A", ident=1, topic="kr-filing"),
                 post("비트코인 ETF에 기관 자금 순유입", importance="A", ident=2, topic="onchain")]
        issue = sb.max_issue(posts, CALM_MARKET, NOW)
        self.assertIsNotNone(issue)
        self.assertEqual(issue["key"], "reels:issue:2")
        self.assertTrue(issue["public_interest"])

    def test_small_cap_disclosure_does_not_beat_public_insight(self) -> None:
        issue = sb.max_issue([post("프리티 유상증자 결정에 급락", importance="S", ident=1)],
                             CALM_MARKET, NOW,
                             insights=[{"id": "i3", "title": "고래 지갑 비트코인 매집 지속"}])
        self.assertIsNotNone(issue)
        self.assertEqual(issue["kind"], "insight")
        self.assertEqual(issue["issue_tier"], "public")

    def test_small_cap_disclosure_alone_is_still_allowed(self) -> None:
        issue = sb.max_issue([post("프리티 유상증자 결정에 급락", importance="S", ident=3)],
                             CALM_MARKET, NOW)
        self.assertIsNotNone(issue)
        self.assertEqual(issue["key"], "reels:issue:3")
        self.assertEqual(issue["issue_tier"], "disclosure")

    def test_reels_issue_script_previews_without_publishing(self) -> None:
        preview = sa.reels_issue_script(posts=[post("연준 FOMC 금리 동결", importance="A")],
                                        market=CALM_MARKET, now=NOW, load_insights=False)
        self.assertTrue(preview["ok"])
        self.assertEqual(len(preview["script"]["scenes"]), 3)

    def test_reels_issue_script_reports_empty_day(self) -> None:
        preview = sa.reels_issue_script(posts=[], market=CALM_MARKET, now=NOW,
                                        load_insights=False, use_schedule_gate=False)
        self.assertFalse(preview["ok"])
        self.assertEqual(preview["reason"], "no_issue")

    def test_schedule_gate_skips_issue_already_used_today(self) -> None:
        import sns_schedule

        with tempfile.TemporaryDirectory(prefix="claredex-gate-") as tmp:
            path = Path(tmp) / "schedule.json"
            with mock.patch.dict(os.environ, {"SNS_SCHEDULE_STATE_FILE": str(path)}):
                posts = [post("연준 FOMC 금리 동결", importance="A", ident=7)]
                first = sa.reels_issue_script(posts=posts, market=CALM_MARKET, now=NOW,
                                              load_insights=False)
                self.assertTrue(first["ok"])
                sns_schedule.mark_reels_issue(NOW, key=first["issue"]["key"],
                                              headline="연준 FOMC 금리 동결", topic="macro")
                self.assertTrue(sns_schedule.reels_issue_used(NOW, key=first["issue"]["key"]))
                second = sa.reels_issue_script(posts=posts, market=CALM_MARKET, now=NOW,
                                               load_insights=False)
                self.assertFalse(second["ok"])
                self.assertEqual(second["reason"], "no_issue")


# --------------------------------------------------- B. 릴스 문법 + 이슈 3컷 대본
class ReelsStoryTest(unittest.TestCase):
    def test_meme_title_no_longer_copies_the_fixed_lines(self) -> None:
        down = sa.meme_title(price_signal(-8.53))
        up = sa.meme_title(price_signal(6.2))
        self.assertIn("-8.53", down[0][0])
        self.assertEqual(down[1], "-8.53%")
        self.assertEqual(down[2], "red")
        self.assertIn("+6.20", up[0][0])
        self.assertNotIn(down[0][1], FIXED_SUBTITLES)
        self.assertNotIn(up[0][1], FIXED_SUBTITLES)
        self.assertNotEqual(down[0][1], up[0][1])

    def test_meme_title_uses_the_reason_when_known(self) -> None:
        titles, _, _ = sa.meme_title(price_signal(-8.53, cause_keywords=["FOMC"]))
        self.assertIn("FOMC", titles[1])

    def test_template_story_has_three_issue_cuts(self) -> None:
        issue = sb.max_issue([post("연준 FOMC 금리 동결", importance="A")], CALM_MARKET, NOW)
        story = sa.issue_story(issue, CALM_MARKET, DAY, use_llm=False)
        self.assertEqual(story["source"], "template")
        self.assertEqual(len(story["scenes"]), 3)
        self.assertTrue(all(scene["caption"] for scene in story["scenes"]))
        self.assertTrue(all(len(scene["caption"]) <= 28 for scene in story["scenes"]))
        self.assertTrue(story["hook_style"])
        self.assertNotIn(story["scenes"][0]["caption"], FIXED_SUBTITLES)

    def test_llm_story_is_used_when_injected(self) -> None:
        payload = {"title_lines": ["연준 금리 동결", "내 계좌만 왜"],
                   "scenes": [{"caption": "속보 떴다", "pill": "속보", "query": "news"},
                              {"caption": "호재라며?", "pill": "나", "query": "confused"},
                              {"caption": "내 계좌는 빨간색", "pill": "내 계좌", "query": "crying"}],
                   "hook_style": "news_vs_account"}
        story = sa.issue_story(price_signal(), MARKET, DAY, use_llm=True,
                               llm=lambda prompt: payload)
        self.assertEqual(story["source"], "llm")
        self.assertEqual(story["title_lines"], ["연준 금리 동결", "내 계좌만 왜"])
        self.assertEqual([s["caption"] for s in story["scenes"]],
                         ["속보 떴다", "호재라며?", "내 계좌는 빨간색"])

    def test_llm_failure_falls_back_to_template(self) -> None:
        def boom(prompt):
            raise TimeoutError("timed out")

        story = sa.issue_story(price_signal(), MARKET, DAY, use_llm=True, llm=boom)
        self.assertEqual(story["source"], "template")
        self.assertEqual(len(story["scenes"]), 3)

    def test_llm_garbage_falls_back_to_template(self) -> None:
        story = sa.issue_story(price_signal(), MARKET, DAY, use_llm=True,
                               llm=lambda prompt: "죄송하지만 대본을 만들 수 없습니다")
        self.assertEqual(story["source"], "template")

    def test_llm_story_with_link_is_rejected(self) -> None:
        payload = {"title_lines": ["비트코인 -8.53%", "왜?"],
                   "scenes": [{"caption": "claredex.com 확인", "pill": "속보", "query": "x"},
                              {"caption": "둘째", "pill": "나", "query": "y"},
                              {"caption": "셋째", "pill": "내 계좌", "query": "z"}]}
        story = sa.issue_story(price_signal(), MARKET, DAY, use_llm=True,
                               llm=lambda prompt: payload)
        self.assertEqual(story["source"], "template")

    def test_script_keeps_the_fixed_format_and_clean_caption(self) -> None:
        issue = sb.max_issue([post("연준 FOMC 금리 동결", importance="A")], CALM_MARKET, NOW)
        copy = sa.build_content(issue, sa.market_bundle(CALM_MARKET, [], live=False), DAY)
        script = sa.prepare_reels_script(issue, CALM_MARKET, DAY, copy=copy, use_learning=False)
        self.assertLessEqual(len(script["title_lines"]), 2)
        self.assertEqual(len(script["scenes"]), 3)
        self.assertIn(script["audio_preset"], sns_studio.AUDIO_PRESETS)
        first = script["scenes"][0]
        self.assertTrue(any(label.get("style") == "accent" or label.get("text")
                            for label in first["labels"]))
        for scene in script["scenes"]:
            self.assertTrue(scene["giphy_query"])
            self.assertFalse(scene.get("panel") or scene.get("panel_path"))
        self.assertNotIn("claredex.com", script["caption"])
        self.assertNotIn("#", script["caption"])
        self.assertLessEqual(len([line for line in script["caption"].splitlines()
                                  if line.strip()]), 4)
        self.assertTrue(script["hook_style"])

    def test_two_different_issues_produce_different_captions(self) -> None:
        macro = sb.max_issue([post("연준 FOMC 금리 동결", importance="A")], CALM_MARKET, NOW)
        crypto = sb.max_issue([post("대형 거래소 해킹 피해", importance="A")], CALM_MARKET, NOW)
        a = sa.issue_story(macro, CALM_MARKET, DAY, use_llm=False)
        b = sa.issue_story(crypto, CALM_MARKET, DAY, use_llm=False)
        self.assertNotEqual([s["caption"] for s in a["scenes"]],
                            [s["caption"] for s in b["scenes"]])

    def test_story_cut_pills_turn_into_labels(self) -> None:
        issue = sb.max_issue([post("연준 FOMC 금리 동결", importance="A")], CALM_MARKET, NOW)
        script = sa.prepare_reels_script(issue, CALM_MARKET, DAY, use_learning=False)
        for scene in script["scenes"]:
            self.assertTrue(scene["labels"], scene)

    def test_font_candidates_cover_this_container(self) -> None:
        self.assertTrue(any(str(c).endswith(".ttf") for c in sns_studio.FONT_CANDIDATES))
        ttf = "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf"
        if Path(ttf).exists():
            self.assertIsNotNone(sns_studio._font(40))

    def test_bgm_choice_prefers_the_learned_winner(self) -> None:
        tracks = [track["name"] for track in sns_studio.available_bgm_tracks()]
        if len(tracks) < 2:
            self.skipTest("BGM 라이브러리 없음")
        winner, loser = tracks[0], tracks[1]
        weights = {winner: 1.55, loser: 0.25}
        for seed in ("a", "b", "c"):
            picked = sns_studio.choose_bgm_track("slowed_phonk", recent=[], seed=seed,
                                                 tags=["loss"], weights=weights)
            if picked is None:
                self.skipTest("BGM 라이브러리 없음")
            self.assertNotEqual(picked["name"], loser)
        script = sns_studio.build_reels_script(DAY, CALM_MARKET)
        self.assertIn("bgm_tags", script)

    def test_select_scenario_obeys_learning_weights(self) -> None:
        picked = sns_studio.select_scenario(DAY, CALM_MARKET,
                                            learning_weights={"kimp_question": 9.0})
        self.assertEqual(picked["id"], "kimp_question")
        for scenario_id in sns_studio.scenario_ids():
            if scenario_id == "red_day":
                continue
            weight = {"red_day": 5.0}
            weight.update({sid: 0 for sid in sns_studio.scenario_ids() if sid != "red_day"})
            picked = sns_studio.select_scenario(DAY, CALM_MARKET, learning_weights=weight)
            self.assertEqual(picked["id"], "red_day")
            break
        self.assertTrue(weight)


# ----------------------------------------------------------- C. 인스타 인사이트
class InstagramInsightsTest(unittest.TestCase):
    def test_insights_skip_without_token(self) -> None:
        with mock.patch.dict(os.environ, {"INSTAGRAM_ACCESS_TOKEN": "", "IG_USER_ID": ""}):
            result = ig.fetch_reels_insights("m1")
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "skipped")
        self.assertIn("INSTAGRAM_ACCESS_TOKEN", result["missing"])

    def test_insights_read_graph_metrics(self) -> None:
        captured: dict = {}

        def opener(method, url, params=None):
            captured.update({"method": method, "url": url, "params": params or {}})
            return {"data": [{"name": "views", "values": [{"value": 12500}]},
                             {"name": "reach", "total_value": {"value": 9000}},
                             {"name": "likes", "values": [{"value": 420}]},
                             {"name": "comments", "values": [{"value": 31}]},
                             {"name": "shares", "values": [{"value": 88}]},
                             {"name": "saved", "values": [{"value": 150}]}]}

        result = ig.fetch_reels_insights("m1", token="EAA-test", ig_user_id="1789", opener=opener)
        self.assertTrue(result["ok"])
        self.assertEqual(result["metrics"]["views"], 12500)
        self.assertEqual(result["metrics"]["saved"], 150)
        self.assertIn("/m1/insights", captured["url"])
        self.assertIn("views", captured["params"]["metric"])

    def test_insights_fall_back_to_plays(self) -> None:
        calls: list[str] = []

        def opener(method, url, params=None):
            metric = (params or {}).get("metric", "")
            calls.append(metric)
            if "views" in metric:
                raise ig.GraphError("(#100) views is not valid", code=100)
            return {"data": [{"name": "plays", "values": [{"value": 4321}]},
                             {"name": "likes", "values": [{"value": 12}]}]}

        result = ig.fetch_reels_insights("m2", token="EAA-test", ig_user_id="1789", opener=opener)
        self.assertTrue(result["ok"])
        self.assertEqual(result["metrics"]["views"], 4321)
        self.assertEqual(len(calls), 2)

    def test_media_list_returns_reels(self) -> None:
        def opener(method, url, params=None):
            return {"data": [{"id": "1", "media_product_type": "REELS", "permalink": "p"},
                             {"id": "2", "media_product_type": "FEED"}]}

        result = ig.list_recent_media(token="EAA-test", ig_user_id="1789", opener=opener)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual([i["id"] for i in result["reels"]], ["1"])

    def test_media_list_skips_without_token(self) -> None:
        with mock.patch.dict(os.environ, {"INSTAGRAM_ACCESS_TOKEN": "", "IG_USER_ID": ""}):
            result = ig.list_recent_media()
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["items"], [])


# ------------------------------------------------- D. 수집·점수·학습 루프
class LearningLoopTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="claredex-learn-")
        self.path = Path(self.tmp.name) / "reels_learning.json"
        self._env = {k: os.environ.get(k) for k in (learn.FILE_ENV, learn.ENABLE_ENV)}
        os.environ[learn.FILE_ENV] = str(self.path)
        os.environ.pop(learn.ENABLE_ENV, None)

    def tearDown(self) -> None:
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def record(self, media_id: str, *, hours_ago: float = 1.0, **kwargs) -> dict:
        when = config.iso_kst(config.now_kst() - timedelta(hours=hours_ago))
        return learn.record_published(media_id=media_id, published_at=when, **kwargs)

    def metrics(self, views: float, **extra) -> dict:
        base = {"views": views, "reach": views * 0.8, "likes": views * 0.05,
                "comments": views * 0.01, "shares": views * 0.01, "saved": views * 0.02}
        base.update(extra)
        return base

    def test_record_published_stores_metadata(self) -> None:
        result = self.record("m1", template_id="red_day", hook_style="friend_vs_me",
                             topic="btc_move", title_lines=["비트코인 -8.53%", "왜?"],
                             bgm_track="bgm_phonk_dark", giphy_ids=["g1", "g2", "g3"])
        self.assertTrue(result["ok"])
        state = json.loads(self.path.read_text(encoding="utf-8"))
        entry = state["reels"]["m1"]
        self.assertEqual(entry["template_id"], "red_day")
        self.assertEqual(entry["hook_style"], "friend_vs_me")
        self.assertEqual(len(entry["title_lines"]), 2)
        self.assertEqual(entry["giphy_ids"], ["g1", "g2", "g3"])
        self.assertEqual(entry["score"], 0.0)

    def test_record_requires_media_id(self) -> None:
        self.assertFalse(learn.record_published(media_id="")["ok"])

    def test_due_checkpoints_walk_6h_24h_72h(self) -> None:
        now = config.now_kst()

        def entry(hours: float, done: list[str] | None = None) -> dict:
            return {"published_at": config.iso_kst(now - timedelta(hours=hours)),
                    "checkpoints": list(done or [])}

        self.assertEqual(learn.due_checkpoints(entry(1), now), [])
        self.assertEqual(learn.due_checkpoints(entry(4.0), now), [])
        self.assertEqual(learn.due_checkpoints(entry(7), now), ["6h"])
        self.assertEqual(learn.due_checkpoints(entry(7, ["6h"]), now), [])
        self.assertEqual(learn.due_checkpoints(entry(25), now), ["6h", "24h"])
        self.assertEqual(learn.due_checkpoints(entry(25, ["6h"]), now), ["24h"])
        self.assertEqual(learn.due_checkpoints(entry(73, ["6h", "24h"]), now), ["72h"])
        self.assertEqual(learn.due_checkpoints(entry(73, ["6h", "24h", "72h"]), now), [])
        # 게시 시각을 모르면 확인하지 않는다(엉뚱한 시점에 조회하지 않게).
        self.assertEqual(learn.due_checkpoints({"published_at": ""}, now), [])

    def test_score_weights(self) -> None:
        score = learn.score_metrics({"views": 1000, "likes": 10, "comments": 2,
                                     "shares": 1, "saved": 3})
        self.assertEqual(score, 1000 + 50 + 20 + 15 + 45)

    def test_collect_updates_metrics_and_scores(self) -> None:
        self.record("m1", hours_ago=7, template_id="red_day", hook_style="friend_vs_me")

        def fetch(media_id):
            self.assertEqual(media_id, "m1")
            return {"ok": True, "metrics": self.metrics(2000)}

        result = learn.collect_insights_and_learn(fetch=fetch)
        self.assertTrue(result["ok"])
        self.assertEqual(result["updated"], 1)
        entry = learn.load_learning()["reels"]["m1"]
        self.assertEqual(entry["checkpoints"], ["6h"])
        self.assertEqual(entry["metrics"]["6h"]["views"], 2000)
        self.assertGreater(entry["score"], 2000)

    def test_collect_skips_before_checkpoint(self) -> None:
        self.record("m1", hours_ago=1)
        result = learn.collect_insights_and_learn(fetch=lambda media_id: {"ok": True,
                                                                         "metrics": {}})
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["skipped"], 1)

    def test_collect_survives_fetch_failure(self) -> None:
        self.record("m1", hours_ago=7)
        result = learn.collect_insights_and_learn(
            fetch=lambda media_id: {"ok": False, "reason": "insights_failed"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["updated"], 0)
        self.assertTrue(result["errors"])

    def test_collect_without_token_is_safe(self) -> None:
        self.record("m1", hours_ago=7)
        with mock.patch.dict(os.environ, {"INSTAGRAM_ACCESS_TOKEN": "", "IG_USER_ID": ""}):
            result = learn.collect_insights_and_learn()
        self.assertTrue(result["ok"])
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["errors"][0]["reason"], "missing_credentials")

    def test_safe_collect_swallows_exceptions(self) -> None:
        with mock.patch.object(learn, "collect_insights_and_learn", side_effect=RuntimeError("x")):
            result = learn.safe_collect_insights_and_learn()
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "exception")

    def test_weights_boost_top_pattern_and_penalize_weak(self) -> None:
        for index in range(2):
            self.record(f"weak{index}", hours_ago=30, template_id="red_day",
                        hook_style="number_only", topic="btc_move")
            self.record(f"top{index}", hours_ago=30, template_id="we_are_whales",
                        hook_style="friend_vs_me", topic="macro")

        def fetch(media_id):
            views = 300 if media_id.startswith("weak") else 30_000
            return {"ok": True, "metrics": self.metrics(views)}

        learn.collect_insights_and_learn(fetch=fetch)
        weights = learn.load_learning()["weights"]
        self.assertGreater(weights["hook_style"]["friend_vs_me"], 1.2)
        self.assertLess(weights["hook_style"]["number_only"], 0.8)
        self.assertGreater(weights["template_id"]["we_are_whales"], 1.2)
        self.assertLess(weights["template_id"]["red_day"], 0.8)

    def test_weights_ignore_unmeasured_reels(self) -> None:
        self.record("m1", hours_ago=1, template_id="red_day", hook_style="friend_vs_me")
        weights = learn.compute_weights(list(learn.load_learning()["reels"].values()))
        self.assertEqual(weights["hook_style"], {})

    def test_collect_marks_missed_earlier_checkpoints(self) -> None:
        self.record("m1", hours_ago=30)
        learn.collect_insights_and_learn(fetch=lambda media_id: {"ok": True,
                                                                 "metrics": self.metrics(900)})
        entry = learn.load_learning()["reels"]["m1"]
        self.assertEqual(entry["checkpoints"], ["6h", "24h"])
        self.assertEqual(entry["score_checkpoint"], "24h")
        self.assertEqual(learn.due_checkpoints(entry, config.now_kst()), [])

    def test_learning_summary_reports_top_and_weak_patterns(self) -> None:
        for index in range(2):
            self.record(f"weak{index}", hours_ago=30, template_id="red_day",
                        hook_style="number_only", title_lines=[f"약한 {index}"])
            self.record(f"top{index}", hours_ago=30, template_id="we_are_whales",
                        hook_style="friend_vs_me", title_lines=[f"터진 {index}"])

        def fetch(media_id):
            return {"ok": True, "metrics": self.metrics(500 if media_id.startswith("weak")
                                                        else 40_000)}

        learn.collect_insights_and_learn(fetch=fetch)
        info = learn.learning_summary()
        self.assertEqual(info["measured"], 4)
        self.assertTrue(info["top"])
        self.assertGreater(info["top"][0]["score"], info["worst"][0]["score"])
        self.assertIn("hook_style", info["worst_patterns"])
        lines = learn.summary_lines(info)
        self.assertTrue(any("릴스 학습" in line for line in lines))

    def test_hook_style_picker_prefers_learned_winner(self) -> None:
        weights = {"hook_style": {"friend_vs_me": 1.55, "number_only": 0.25}}
        for seed in ("a", "b", "c"):
            self.assertEqual(learn.pick_hook_style(["number_only", "friend_vs_me"],
                                                   weights=weights, seed=seed),
                             "friend_vs_me")

    def test_learning_can_be_switched_off(self) -> None:
        self.record("m1", hours_ago=7)
        with mock.patch.dict(os.environ, {learn.ENABLE_ENV: "0"}):
            result = learn.collect_insights_and_learn(fetch=lambda media_id: {"ok": True,
                                                                             "metrics": {}})
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "disabled")


# ------------------------------------------- E. 발행 → 학습 기록 자동 연동
class PublishRecordsLearningTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="claredex-publish-learn-")
        self.root = Path(self.tmp.name)
        self.state = self.root / "autopilot.json"
        self.media = self.root / "media"
        self.media.mkdir()
        self.learning = self.root / "learning.json"
        self._env = {k: os.environ.get(k)
                     for k in ("SNS_BREAKING_MEDIA_DIR", learn.FILE_ENV)}
        os.environ["SNS_BREAKING_MEDIA_DIR"] = str(self.root / "breaking")
        os.environ[learn.FILE_ENV] = str(self.learning)

    def tearDown(self) -> None:
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def test_successful_instagram_publish_is_recorded(self) -> None:
        video = self.media / "reels_test.mp4"
        video.write_bytes(b"0" * 2048)

        def render(*args, **kwargs):
            return {"ok": True, "status": "rendered", "path": str(video),
                    "template_id": "red_day", "hook_style": "friend_vs_me",
                    "title_lines": ["비트코인 -8.53%", "FOMC 때문?"],
                    "topic": "btc_move", "bgm_track": "bgm_phonk_dark",
                    "giphy_ids": ["g1", "g2", "g3"], "caption": "속보 3줄"}

        def instagram(path, caption):
            return {"ok": True, "status": "published", "media_id": "ig-media-1"}

        ready = {"threads": {"ready": False, "missing": ["THREADS_ACCESS_TOKEN"]},
                 "telegram": {"ready": False, "missing": ["TELEGRAM_BOT_TOKEN"]},
                 "instagram": {"ready": True, "missing": []}}
        with mock.patch.object(sa, "readiness", return_value=ready):
            result = sa.run(breaking=True, market=MARKET, posts=[], now=NOW,
                            signal=price_signal(), state_path=self.state,
                            publish_map={"instagram": instagram},
                            render_video=render, video_dir=self.media,
                            visual_fetch=False)
        self.assertEqual(result["channels"]["instagram"]["status"], "published")
        state = json.loads(self.learning.read_text(encoding="utf-8"))
        entry = state["reels"]["ig-media-1"]
        self.assertEqual(entry["template_id"], "red_day")
        self.assertEqual(entry["hook_style"], "friend_vs_me")
        self.assertEqual(entry["topic"], "btc_move")
        self.assertEqual(entry["bgm_track"], "bgm_phonk_dark")
        self.assertEqual(entry["giphy_ids"], ["g1", "g2", "g3"])

    def test_render_failure_records_nothing(self) -> None:
        ready = {"threads": {"ready": False, "missing": []},
                 "telegram": {"ready": False, "missing": []},
                 "instagram": {"ready": True, "missing": []}}
        with mock.patch.object(sa, "readiness", return_value=ready):
            sa.run(breaking=True, market=MARKET, posts=[], now=NOW, signal=price_signal(),
                   state_path=self.state, render_video=lambda *a, **k: {"ok": False},
                   video_dir=self.media, visual_fetch=False)
        self.assertFalse(self.learning.exists())

    def test_learning_record_failure_does_not_break_publish(self) -> None:
        result = {"ok": True, "status": "published", "media_id": "ig-media-2"}
        with mock.patch.object(learn, "record_published", side_effect=RuntimeError("disk full")):
            recorded = sa._record_reel_learning(result, {"caption": ""}, {}, issue=price_signal())
        self.assertFalse(recorded["ok"])
        self.assertEqual(recorded["reason"], "exception")


# ------------------------------------------------------ F. 서버 운영 루프 연동
class ServerLoopHookTest(unittest.TestCase):
    def test_registered_function_is_safe_without_token(self) -> None:
        import server

        with mock.patch.dict(os.environ, {"INSTAGRAM_ACCESS_TOKEN": "", "IG_USER_ID": ""}):
            result = server.run_reels_learning_tick()
        self.assertIn("ok", result)

    def test_server_tick_swallows_exceptions(self) -> None:
        import server

        with mock.patch.object(learn, "collect_insights_and_learn",
                               side_effect=RuntimeError("boom")):
            result = server.run_reels_learning_tick()
        self.assertFalse(result["ok"])

    def test_server_tick_interval_is_about_an_hour(self) -> None:
        import server

        self.assertGreaterEqual(server.REELS_LEARNING_TICK_SECONDS, 60.0)


# --------------------------------------------------- G. 기존 릴스 백필(초기 학습)
class ReelsBackfillTest(unittest.TestCase):
    """이미 올라가 있던 릴스를 장부에 편입해 문법을 배우는지 (2026-12-14 2차)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="claredex-backfill-")
        self.path = Path(self.tmp.name) / "reels_learning.json"
        self._env = {key: os.environ.get(key)
                     for key in (learn.FILE_ENV, learn.ENABLE_ENV, ig.TOKEN_ENV, ig.USER_ENV)}
        os.environ[learn.FILE_ENV] = str(self.path)
        os.environ.pop(learn.ENABLE_ENV, None)

    def tearDown(self) -> None:
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def listing(self, limit: int = 30) -> dict:
        """인스타에 이미 올라가 있던 릴스 6편 — 터진 상황극 3편 + 시세 나열 3편."""
        now = config.now_kst()

        def item(media_id: str, caption: str, days: float) -> dict:
            return {"id": media_id, "media_product_type": "REELS", "media_type": "VIDEO",
                    "caption": caption, "permalink": f"https://instagram.com/p/{media_id}",
                    "timestamp": config.iso_kst(now - timedelta(days=days)),
                    "like_count": 1000, "comments_count": 20}

        return {"ok": True, "status": "ok", "items": [
            item("hit1", "억단위 계좌 인증\n친구는 벌고 나는 물렸다", 3.0),
            item("hit2", "코인러 vs 주식러\n서로 안 부러운 척", 2.0),
            item("hit3", "단타 시작한 나\n손절은 내일부터", 1.5),
            item("weak1", "비트코인 -8.53%\n이더리움 -6.20%", 3.0),
            item("weak2", "오늘도 같이 맞은 우리\n안 산 사람 손", 2.0),
            item("weak3", "비트코인 +3.20%", 1.0),
            {"id": "feed1", "media_product_type": "FEED", "media_type": "IMAGE",
             "caption": "공지", "timestamp": config.iso_kst(now)},
        ][:max(1, int(limit))]}

    def fetch(self, media_id: str) -> dict:
        views = 250_000 if media_id.startswith("hit") else 150
        return {"ok": True, "metrics": {"views": views, "reach": views * 0.8,
                                        "likes": views * 0.05, "comments": views * 0.01,
                                        "shares": views * 0.01, "saved": views * 0.02}}

    def backfill(self) -> dict:
        return learn.backfill_recent_reels(limit=30, list_media=self.listing,
                                          fetch=self.fetch, token="EAA-test", ig_user_id="1789")

    def test_backfill_imports_existing_reels_and_scores_them(self) -> None:
        result = self.backfill()
        self.assertTrue(result["ok"])
        self.assertEqual(result["found"], 6)          # FEED(공지)는 릴스가 아니다
        self.assertEqual(len(result["backfilled"]), 6)
        self.assertEqual(result["scored"], 6)
        state = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertTrue(state[learn.BACKFILL_KEY])
        self.assertTrue(state["reels"]["hit1"]["backfilled"])
        self.assertEqual(state["reels"]["hit1"]["hook_style"], "friend_vs_me")
        self.assertEqual(state["reels"]["hit2"]["hook_style"], "stock_vs_coin")
        self.assertEqual(state["reels"]["hit3"]["hook_style"], "scalper_me")
        self.assertEqual(state["reels"]["hit1"]["topic"], "macro")
        self.assertEqual(state["reels"]["hit1"]["title_lines"][0], "억단위 계좌 인증")
        self.assertGreater(state["reels"]["hit1"]["score"], 0)
        # 3일 전 릴스는 72h 구간까지 한 번에 닫는다(다시 조회하지 않게).
        self.assertEqual(state["reels"]["hit1"]["checkpoints"], ["6h", "24h", "72h"])
        self.assertEqual(state["reels"]["hit1"]["score_checkpoint"], "72h")

    def test_backfill_flags_price_repeat_reels_and_learns_they_are_weak(self) -> None:
        self.backfill()
        state = json.loads(self.path.read_text(encoding="utf-8"))
        for media_id in ("weak1", "weak2", "weak3"):
            self.assertEqual(state["reels"][media_id]["hook_style"], "price_repeat", media_id)
            self.assertTrue(state["reels"][media_id]["backfill_inferred"]["price_repeat"])
        weights = state["weights"]
        # 터진 상황극은 올리고, 사연 없이 시세만 나열한 릴스는 사실상 제외 수준으로 내린다.
        for style in ("friend_vs_me", "stock_vs_coin", "scalper_me"):
            self.assertGreaterEqual(weights["hook_style"][style], 1.2, style)
        self.assertLessEqual(weights["hook_style"]["price_repeat"], 0.3)

    def test_backfill_twice_only_adds_new_reels(self) -> None:
        self.backfill()
        again = self.backfill()
        self.assertEqual(again["known"], 6)
        self.assertEqual(len(again["backfilled"]), 0)

    def test_backfill_skips_without_token(self) -> None:
        with mock.patch.dict(os.environ, {ig.TOKEN_ENV: "", ig.USER_ENV: ""}):
            result = learn.backfill_recent_reels(list_media=self.listing, fetch=self.fetch)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "missing_credentials")
        self.assertFalse(self.path.exists())

    def test_collect_backfills_existing_reels_only_once(self) -> None:
        first = learn.collect_insights_and_learn(list_media=self.listing, fetch=self.fetch,
                                                token="EAA-test", ig_user_id="1789")
        self.assertTrue(first["ok"])
        self.assertEqual(first["backfill"]["status"], "done")
        self.assertEqual(first["backfill"]["backfilled"], 6)
        self.assertEqual(len(json.loads(self.path.read_text(encoding="utf-8"))["reels"]), 6)
        second = learn.collect_insights_and_learn(list_media=self.listing, fetch=self.fetch,
                                                 token="EAA-test", ig_user_id="1789")
        self.assertEqual(second["backfill"]["reason"], "already_synced")
        self.assertEqual(second["backfill"]["backfilled"], 0)

    def test_backfill_uses_graph_api_when_opener_given(self) -> None:
        def opener(method, url, params=None):
            if url.endswith("/media"):
                return {"data": [{"id": "g1", "media_product_type": "REELS",
                                  "caption": "코인러 vs 주식러", "permalink": "p",
                                  "timestamp": config.iso_kst(
                                      config.now_kst() - timedelta(days=2))}]}
            if url.endswith("/insights"):
                return {"data": [{"name": "views", "values": [{"value": 1200}]},
                                 {"name": "likes", "values": [{"value": 40}]}]}
            return {}

        result = learn.backfill_recent_reels(opener=opener, token="EAA-test", ig_user_id="1789")
        self.assertTrue(result["ok"])
        self.assertEqual(result["scored"], 1)
        self.assertEqual(result["errors"], [])
        entry = learn.load_learning()["reels"]["g1"]
        self.assertEqual(entry["hook_style"], "stock_vs_coin")
        self.assertEqual(entry["metrics"]["24h"]["views"], 1200)

    def test_backfill_cli_command_is_wired(self) -> None:
        with mock.patch.object(learn, "backfill_recent_reels",
                               return_value={"ok": True}) as patched:
            self.assertEqual(learn.main(["backfill"]), 0)
        self.assertTrue(patched.called)


if __name__ == "__main__":
    unittest.main()
