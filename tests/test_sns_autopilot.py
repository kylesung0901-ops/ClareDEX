"""sns_autopilot·ig_reels_publish 테스트 — 하루 2회 상한 · 쿨다운 · 중복 이슈 방지 · dry-run/모킹.

실행:
    python3 tests/test_sns_autopilot.py
    python3 -m unittest tests.test_sns_autopilot -v      (레포 루트에서)

네트워크·ffmpeg 없이 돈다(릴스 렌더는 가짜 render_video 로 대체).
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import ig_reels_publish as ig  # noqa: E402
import sns_studio  # noqa: E402
import sns_autopilot as sa  # noqa: E402
from unittest import mock  # noqa: E402

DAY = date(2026, 11, 30)  # 월요일 — fact_reversal 포맷
NOW = datetime(2026, 11, 30, 10, 15, tzinfo=config.KST)

MARKET = {
    "generated_at": "2026-11-30T10:10:00+09:00",
    "values": {"btc_krw": 79_924_000.0, "usdkrw": 1334.0, "kimp_pct": 4.21,
               "fng": 12.0, "long_pct": 71.0},
    "items": [
        {"key": "kimchi_premium", "value": 4.21, "display": "+4.21%",
         "source_url": "https://www.claredex.com/#kimp"},
        {"key": "fear_greed", "value": 12, "display": "12 · Extreme Fear",
         "source_url": "https://api.alternative.me/fng/"},
        {"key": "btc_krw", "value": 79_924_000, "delta": -3.52,
         "source_url": "https://www.upbit.com/"},
    ],
    "events": [],
    "posts": [],
}

ENV_KEYS = ("THREADS_ACCESS_TOKEN", "THREADS_USER_ID", "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_CHANNEL_ID", "INSTAGRAM_ACCESS_TOKEN", "IG_USER_ID",
            "SNS_AUTOPILOT_STATE_FILE", "SNS_AUTOPILOT_DAILY_LIMIT",
            "SNS_AUTOPILOT_COOLDOWN_HOURS", "SNS_AUTOPILOT_VIDEO",
            "IG_GRAPH_BASE", "CLAREDEX_PUBLIC_BASE_URL",
            "INSIGHTS_SEEN_FILE", "INSIGHTS_CACHE_FILE", "INSIGHTS_MEDIA_DIR")


@contextlib.contextmanager
def env(**values):
    """테스트용 환경변수 — 끝나면 원래 값으로 되돌린다."""
    saved = {key: os.environ.get(key) for key in ENV_KEYS}
    try:
        for key in ENV_KEYS:
            os.environ.pop(key, None)
        for key, value in values.items():
            os.environ[key] = str(value)
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def state(count=0, last=None, keys=None, day="2026-11-30"):
    data = sa.empty_state()
    data.update({"date": day, "count": count,
                 "last_post_at": config.iso_kst(last) if last else None,
                 "posted_keys": list(keys or [])})
    return data


def recent_post(importance="S", minutes=20, title="마이크로스트래티지, 8-K 수시공시 제출",
                topic="filing", identity="hash-1"):
    return {
        "id": abs(hash(identity)) % 10_000,
        "title": title,
        "importance": importance,
        "topic": topic,
        "source_hash": identity,
        "source_url": "https://www.sec.gov/example",
        "published_at": config.iso_kst(NOW - timedelta(minutes=minutes)),
    }


class StateAndLimitTest(unittest.TestCase):
    def test_daily_limit_blocks_third_post(self):
        decision = sa.decide(state(count=2), now=NOW, market=MARKET)
        self.assertFalse(decision["publish"])
        self.assertEqual(decision["reason"], "daily_limit")
        self.assertEqual(decision["quota_left"], 0)

    def test_daily_limit_is_configurable(self):
        with env(SNS_AUTOPILOT_DAILY_LIMIT="1"):
            decision = sa.decide(state(count=1), now=NOW, market=MARKET)
        self.assertEqual(decision["reason"], "daily_limit")

    def test_cooldown_blocks_four_hours(self):
        decision = sa.decide(state(count=1, last=NOW - timedelta(hours=1)), now=NOW, market=MARKET)
        self.assertFalse(decision["publish"])
        self.assertEqual(decision["reason"], "cooldown")
        self.assertAlmostEqual(decision["cooldown_left_s"], 3 * 3600, delta=5)

    def test_cooldown_passes_and_issue_ready(self):
        decision = sa.decide(state(count=1, last=NOW - timedelta(hours=4, minutes=1)),
                             now=NOW, market=MARKET)
        self.assertTrue(decision["publish"])
        self.assertEqual(decision["reason"], "ready")
        self.assertEqual(decision["issue"]["kind"], "shock")

    def test_ignore_cooldown_for_manual_testing(self):
        decision = sa.decide(state(count=1, last=NOW - timedelta(minutes=10)), now=NOW,
                             market=MARKET, ignore_cooldown=True)
        self.assertTrue(decision["publish"])

    def test_date_rollover_resets_count_but_keeps_keys(self):
        data = state(count=2, keys=["shock:kimp_high:2026-11-30"])
        sa.normalize_state(data, NOW + timedelta(days=1))
        self.assertEqual(data["count"], 0)
        self.assertEqual(data["date"], "2026-12-01")
        self.assertIn("shock:kimp_high:2026-11-30", data["posted_keys"])

    def test_same_issue_is_not_posted_twice(self):
        keys = [issue["key"] for issue in sa.issues_from_market(MARKET, NOW)]
        decision = sa.decide(state(count=0, keys=keys), now=NOW, market=MARKET)
        self.assertFalse(decision["publish"])
        self.assertEqual(decision["reason"], "no_new_issue")

    def test_force_posts_when_no_issue_but_respects_cap(self):
        decision = sa.decide(state(count=0), now=NOW, force=True, market={})
        self.assertTrue(decision["publish"])
        self.assertEqual(decision["issue"]["key"], "manual:2026-11-30:1015")
        blocked = sa.decide(state(count=2), now=NOW, force=True, market={})
        self.assertEqual(blocked["reason"], "daily_limit")

    def test_status_reports_quota_and_channels(self):
        with env(), tempfile.TemporaryDirectory() as tmp:
            info = sa.status(now=NOW, state_path=Path(tmp) / "state.json")
        self.assertEqual(info["limit"], 2)
        self.assertEqual(info["quota_left"], 2)
        self.assertFalse(info["channels"]["instagram"]["ready"])
        self.assertIn("INSTAGRAM_ACCESS_TOKEN", info["instagram"]["missing"])


class IssueDetectionTest(unittest.TestCase):
    def test_market_shocks_produce_deduped_issues(self):
        issues = sa.issues_from_market(MARKET, NOW)
        kinds = {issue["rule_id"] for issue in issues}
        self.assertEqual(kinds, {"kimp_high", "fng_fear", "btc_drop"})
        for issue in issues:
            self.assertEqual(issue["key"], f"shock:{issue['rule_id']}:2026-11-30")
            self.assertIn(issue["importance"], ("S", "A"))
        kimp = next(i for i in issues if i["rule_id"] == "kimp_high")
        self.assertEqual(kimp["headline"], "김치프리미엄 +4.21%")
        self.assertEqual(kimp["hook_line"], "지금 김프 +4.21%")
        self.assertEqual(kimp["importance"], "A")
        fng = next(i for i in issues if i["rule_id"] == "fng_fear")
        self.assertEqual(fng["importance"], "A")   # 10 이하일 때만 S — 12 는 A

    def test_fng_extreme_is_s_grade(self):
        market = json.loads(json.dumps(MARKET))
        market["items"][1]["value"] = 8
        fng = next(i for i in sa.issues_from_market(market, NOW) if i["rule_id"] == "fng_fear")
        self.assertEqual(fng["importance"], "S")

    def test_posts_only_recent_s_a_grade(self):
        posts = [
            recent_post("S", 10, identity="new-s"),
            recent_post("A", 60, title="한국은행 보도자료", identity="new-a"),
            recent_post("B", 5, title="일반 소식", identity="b-grade"),
            recent_post("S", 600, title="오래된 속보", identity="old-s"),
            recent_post("S", 5, title="시장 급변 글", topic="market-shock", identity="shock-post"),
        ]
        issues = sa.issues_from_posts(posts, NOW)
        keys = [issue["key"] for issue in issues]
        self.assertEqual(keys, ["post:new-s", "post:new-a"])
        self.assertEqual(issues[0]["importance"], "S")
        self.assertLessEqual(len(issues[0]["headline"]), 70)

    def test_shock_issues_sort_before_posts(self):
        market = {"items": [{"key": "fear_greed", "value": 8}], "values": {}}
        issues = sa.collect_issues([recent_post("A", 1)], market, NOW)
        self.assertEqual(issues[0]["kind"], "shock")   # 같은 S 등급이면 급변이 먼저
        self.assertEqual(issues[0]["importance"], "S")
        self.assertEqual([i["kind"] for i in issues].count("post"), 1)

    def test_higher_importance_wins_over_kind(self):
        issues = sa.collect_issues([recent_post("S", 1)], MARKET, NOW)
        self.assertEqual(issues[0]["importance"], "S")
        self.assertEqual(issues[0]["kind"], "post")   # S 속보 > A 급변

    def test_choose_issue_skips_used_keys(self):
        issues = [{"key": "a"}, {"key": "b"}]
        self.assertEqual(sa.choose_issue(issues, {"posted_keys": ["a"]})["key"], "b")
        self.assertIsNone(sa.choose_issue(issues, {"posted_keys": ["a", "b"]}))


class ContentTest(unittest.TestCase):
    def test_build_content_has_no_banned_phrases_and_fits_threads(self):
        issue = sa.issues_from_market(MARKET, NOW)[0]
        content = sa.build_content(issue, MARKET, DAY)
        threads = content["threads"]
        self.assertLessEqual(threads["char_count"], sa.THREADS_TEXT_LIMIT)
        self.assertEqual(threads["banned_hits"], [])
        self.assertTrue(threads["text"].startswith("속보 · "))
        self.assertIn(issue["headline"], threads["text"])
        self.assertEqual(content["telegram"]["banned_hits"], [])
        self.assertIn("claredex.com", content["telegram"]["text"])

    def test_reels_script_uses_today_issue_in_hook_and_caption(self):
        issue = sa.issues_from_market({"items": [{"key": "btc_krw", "value": 1, "delta": -4.2}],
                                       "values": {}}, NOW)[0]
        script = sa.prepare_reels_script(issue, MARKET, DAY)
        self.assertIn(issue["hook_line"], script["hook"])
        self.assertFalse(script["hook"].startswith("지금"))   # 기존 가격 줄을 교체했지 추가하지 않음
        self.assertTrue(script["caption"].startswith(issue["headline"]))
        self.assertIn("claredex.com", script["caption"])

    def test_consecutive_reels_never_repeat_template_or_clip(self):
        """같은 날 두 번 돌려도 템플릿·밈·GIPHY 클립이 겹치지 않는다."""
        first = sa.prepare_reels_script(None, MARKET, DAY)
        second = sa.prepare_reels_script(None, MARKET, DAY,
                                        recent_templates=[first["template_id"]],
                                        recent_memes=first["memes"],
                                        recent_giphy=["clip-1", "clip-2"])
        third = sa.prepare_reels_script(
            None, MARKET, DAY,
            recent_templates=[first["template_id"], second["template_id"]],
            recent_memes=first["memes"] + second["memes"],
            recent_giphy=["clip-1", "clip-2"])
        ids = [first["template_id"], second["template_id"], third["template_id"]]
        self.assertEqual(len(set(ids)), 3, ids)
        self.assertEqual(len({s["hook"] for s in (first, second, third)}), 3)
        self.assertEqual(len(first["giphy_queries"]), 3)
        self.assertEqual([bool(q) for q in first["giphy_queries"]], [True, False, True],
                         "가운데 컷은 지표 패널이라 GIPHY 를 쓰지 않는다")

    def test_threads_text_is_trimmed_on_line_boundary(self):
        long_issue = {"headline": "가" * 200, "hook_line": "", "url": ""}
        content = sa.build_content(long_issue, MARKET, DAY)
        text = content["threads"]["text"]
        self.assertLessEqual(len(text), sa.THREADS_TEXT_LIMIT)
        self.assertFalse(text.endswith("\n"))


class SiteMentionTest(unittest.TestCase):
    """사용자 지적: 본문과 링크에 claredex.com 이 여러 번 겹쳐 나왔다 — 글당 맨 마지막 1회만."""

    def test_body_mentions_are_stripped_and_one_link_stays_last(self):
        issue = sa.issues_from_market(MARKET, NOW)[0]
        noisy = ["김프 +4.21%까지 왔습니다", "숫자는 claredex.com에서 3초마다 갱신됩니다",
                 "https://www.claredex.com/?utm_source=threads", "",
                 "자세한 지표는 claredex.com", "#클레어덱스 #비트코인"]
        with mock.patch.object(sns_studio, "generate_threads_post",
                               return_value={"lines": noisy, "format_id": "fact_reversal",
                                             "format_name": "팩트체크", "weekday": "금"}):
            content = sa.build_content(issue, MARKET, DAY)
        for key in ("threads", "telegram"):
            text = content[key]["text"]
            self.assertEqual(text.count("claredex.com"), 1, text)
            self.assertTrue(text.splitlines()[-1].startswith("https://www.claredex.com/"),
                            "우리 링크는 맨 마지막 한 줄")
            self.assertNotIn("숫자는", text.splitlines()[-1])
            self.assertIn("#클레어덱스", text, "해시태그 브랜드는 남긴다")

    def test_permalink_issue_links_the_post_itself(self):
        issue = {"key": "post:1", "headline": "8-K 수시공시", "hook_line": "",
                 "url": "https://www.sec.gov/x", "permalink": "https://www.claredex.com/p/12"}
        content = sa.build_content(issue, MARKET, DAY)
        self.assertIn("/p/12", content["threads"]["text"].splitlines()[-1])
        self.assertIn("utm_source=telegram", content["telegram"]["text"].splitlines()[-1])
        self.assertEqual(content["threads"]["text"].count("claredex.com"), 1)

    def test_external_source_link_kept_in_body(self):
        issue = {"key": "post:2", "headline": "연준 성명", "hook_line": "",
                 "url": "https://www.federalreserve.gov/x"}
        content = sa.build_content(issue, MARKET, DAY)
        text = content["telegram"]["text"]
        self.assertIn("federalreserve.gov", text)
        self.assertEqual(text.count("claredex.com"), 1)


class BreakingDecideTest(unittest.TestCase):
    def test_bypass_limits_publishes_immediately(self):
        blocked = sa.decide(state(count=2, last=NOW), now=NOW, market=MARKET)
        forced = sa.decide(state(count=2, last=NOW), now=NOW, market=MARKET, bypass_limits=True)
        self.assertEqual(blocked["reason"], "daily_limit")
        self.assertTrue(forced["publish"], forced)

    def test_blocked_topics_skip_the_indicator(self):
        decision = sa.decide(state(count=0, last=NOW - timedelta(hours=6)), now=NOW,
                             market=MARKET, blocked_topics=["fng", "kimp"])
        self.assertTrue(decision["publish"])
        self.assertEqual(decision["issue"]["topic"], "btc_move")
        none_left = sa.decide(state(count=0, last=NOW - timedelta(hours=6)), now=NOW,
                              market=MARKET, blocked_topics=["fng", "kimp", "btc_move"])
        self.assertFalse(none_left["publish"])
        self.assertEqual(none_left["reason"], "no_new_issue")

    def test_gate_closed_skips_without_network(self):
        with env(), tempfile.TemporaryDirectory() as tmp:
            result = sa.run(market=MARKET, posts=[], now=NOW,
                            state_path=Path(tmp) / "state.json", use_lock=False,
                            gate={"mode": "wait", "reason": "after_hours",
                                  "summary": "20:00 이후 — 일반 발행하지 않는다"})
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "after_hours")
        self.assertFalse(result["posted"])

    def test_breaking_forces_video_and_three_channels(self):
        calls = {}

        def fake_threads(text):
            calls["threads"] = text
            return {"ok": True, "status": "published", "post_id": "th-1"}

        def fake_telegram(text):
            calls["telegram"] = text
            return {"ok": True, "status": "published", "message_id": 7}

        def fake_instagram(path, caption, **kw):
            calls["instagram"] = caption
            return {"ok": True, "status": "published", "media_id": "ig-1"}

        def fake_video(issue, market, day, **kw):
            calls["video"] = True
            path = Path(kw.get("out_dir") or tmp) / "reel.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"0" * 4096)
            return {"ok": True, "status": "rendered", "path": str(path), "caption": "캡션",
                    "url": ig.public_video_url(path), "template_id": "insight_hybrid"}

        crash = {"values": {"btc_krw": 65_000_000.0, "fng": 6},
                 "items": [{"key": "btc_krw", "value": 65_000_000.0, "delta": -5.4},
                           {"key": "fear_greed", "value": 6}]}
        with env(THREADS_ACCESS_TOKEN="t", TELEGRAM_BOT_TOKEN="b", TELEGRAM_CHANNEL_ID="-100",
                 INSTAGRAM_ACCESS_TOKEN="i", IG_USER_ID="178"), \
                tempfile.TemporaryDirectory() as tmp:
            result = sa.run(market=crash, posts=[], now=NOW, breaking=True,
                            state_path=Path(tmp) / "state.json", use_lock=False, use_insight=False,
                            gate={"mode": "breaking", "reason": "breaking_signal", "topic_used": [],
                                  "breaking": {"headline": "BTC 5.40% 급락", "topic": "btc_move"}},
                            publish_map={"threads": fake_threads, "telegram": fake_telegram,
                                         "instagram": fake_instagram},
                            render_video=fake_video, video_dir=Path(tmp) / "media")
        self.assertTrue(result["posted"], result)
        self.assertEqual(set(calls) >= {"threads", "telegram", "instagram", "video"}, True)
        self.assertEqual(result["channels"]["instagram"]["status"], "published")


class ReelsOnlyTest(unittest.TestCase):
    """인사이트가 슬롯을 가져간 날에도 인스타 릴스는 이어서 올라간다(글은 두 번 나가지 않는다)."""

    def test_reels_only_publishes_instagram_and_skips_text(self):
        calls = {}

        def fake_video(issue, market, day, **kw):
            path = Path(tmp) / "reel.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"0" * 4096)
            return {"ok": True, "status": "rendered", "path": str(path), "caption": "캡션",
                    "url": ig.public_video_url(path), "template_id": "insight_hybrid",
                    "giphy_ids": ["g-1"], "insight_id": "n-1"}

        def fake_instagram(path, caption, **kw):
            calls["instagram"] = (str(path), caption)
            return {"ok": True, "status": "published", "media_id": "ig-9"}

        with env(THREADS_ACCESS_TOKEN="t", TELEGRAM_BOT_TOKEN="b", TELEGRAM_CHANNEL_ID="-100",
                 INSTAGRAM_ACCESS_TOKEN="i", IG_USER_ID="178"), \
                tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            state = sa.empty_state()
            state["date"] = NOW.date().isoformat()
            sa.save_state(state, state_path)
            result = sa.run(market=MARKET, posts=[], now=NOW, state_path=state_path,
                            use_lock=False, reels_only=True,
                            insight={"id": "n-1", "title": "고래 예치금 감소",
                                     "summary": {"title": "고래 예치금 감소", "lines": ["9월 이후 68.6% 감소"],
                                                 "takeaway": "방향이 먼저", "hook_lines": ["고래가 빼고 있다"]}},
                            publish_map={"threads": lambda text: calls.setdefault("threads", text),
                                         "telegram": lambda text: calls.setdefault("telegram", text),
                                         "instagram": fake_instagram},
                            render_video=fake_video, video_dir=Path(tmp) / "media")
            saved = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertTrue(result["posted"], result)
        self.assertTrue(result.get("reels_only"))
        self.assertIn("instagram", calls)
        self.assertNotIn("threads", calls, "릴스만 올리는 경로는 글을 다시 쓰지 않는다")
        self.assertNotIn("telegram", calls)
        self.assertEqual(saved["count"], 0, "텔레그램·쓰레드 횟수는 인사이트가 이미 셌다")
        self.assertEqual(saved["recent_giphy_ids"], ["g-1"])
        self.assertEqual(saved["history"][-1]["kind"], "reel")


class DryRunTest(unittest.TestCase):
    def test_dry_run_touches_no_network_and_no_state(self):
        with env(), tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            result = sa.run(force=True, dry_run=True, market=MARKET, posts=[], now=NOW,
                            state_path=state_path)
            self.assertEqual(result["status"], "dry_run")
            self.assertFalse(result["posted"])
            self.assertTrue(result["texts"]["threads"]["text"])
            self.assertIn("hook", result["reels"])
            self.assertFalse(state_path.exists())

    def test_dry_run_preview_missing_credentials_hint(self):
        with env(), tempfile.TemporaryDirectory() as tmp:
            result = sa.run(force=True, dry_run=True, market=MARKET, posts=[], now=NOW,
                            state_path=Path(tmp) / "state.json")
        self.assertTrue(result["texts"]["telegram"]["text"])
        self.assertEqual(result["count"], 0)


class RunWithFakePublishersTest(unittest.TestCase):
    def _run(self, tmp, **kwargs):
        calls = {}

        def fake_threads(text):
            calls["threads"] = text
            return {"ok": True, "status": "published", "post_id": "th-1"}

        def fake_telegram(text):
            calls["telegram"] = text
            return {"ok": True, "status": "published", "message_id": 7}

        def fake_video(issue, market, day, **kw):
            path = Path(kw.get("out_dir") or tmp) / "reels_fake.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"0" * 4096)
            return {"ok": True, "status": "rendered", "path": str(path),
                    "caption": "캡션 #클레어덱스", "url": ig.public_video_url(path),
                    "template_id": "bathroom_3sec",
                    "giphy_ids": ["giphy-a", "giphy-b", "giphy-c"],
                    "meme_ids": ["this_is_fine"]}

        def fake_instagram(path, caption, **kw):
            calls["instagram"] = (str(path), caption)
            return {"ok": True, "status": "published", "media_id": "ig-1",
                    "permalink": "https://instagram.com/p/x"}

        result = sa.run(market=MARKET, posts=[recent_post("S", 1)], now=kwargs.pop("now"),
                        state_path=Path(tmp) / "state.json", use_lock=False,
                        publish_map={"threads": fake_threads, "telegram": fake_telegram,
                                     "instagram": fake_instagram},
                        render_video=fake_video, video_dir=Path(tmp) / "media",
                        **kwargs)
        return result, calls

    def test_publishes_all_channels_and_records_state(self):
        with env(THREADS_ACCESS_TOKEN="t", TELEGRAM_BOT_TOKEN="b", TELEGRAM_CHANNEL_ID="-100",
                 INSTAGRAM_ACCESS_TOKEN="i", IG_USER_ID="178"), tempfile.TemporaryDirectory() as tmp:
            result, calls = self._run(tmp, now=NOW)
            self.assertTrue(result["posted"])
            self.assertEqual(result["status"], "published")
            self.assertEqual(result["count"], 1)
            self.assertIn("threads", calls)
            self.assertIn("telegram", calls)
            self.assertTrue(calls["instagram"][0].endswith("reels_fake.mp4"))
            saved = json.loads((Path(tmp) / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["count"], 1)
            self.assertEqual(saved["date"], "2026-11-30")
            self.assertTrue(any(key.startswith("shock:") or key.startswith("post:")
                                for key in saved["posted_keys"]))
            self.assertEqual(saved["recent_reel_templates"], ["bathroom_3sec"])
            self.assertEqual(saved["recent_giphy_ids"], ["giphy-a", "giphy-b", "giphy-c"])
            self.assertEqual(saved["recent_meme_assets"], ["this_is_fine"])
            self.assertEqual(saved["history"][-1]["channels"]["instagram"], "published")

            # 같은 조건으로 바로 다시 실행 → 쿨다운
            again, _ = self._run(tmp, now=NOW + timedelta(minutes=30))
            self.assertEqual(again["reason"], "cooldown")
            self.assertEqual(again["count"], 1)

    def test_second_post_after_cooldown_and_third_blocked(self):
        with env(THREADS_ACCESS_TOKEN="t", INSTAGRAM_ACCESS_TOKEN="i", IG_USER_ID="178"), \
                tempfile.TemporaryDirectory() as tmp:
            first, _ = self._run(tmp, now=NOW)
            self.assertEqual(first["count"], 1)
            second, _ = self._run(tmp, now=NOW + timedelta(hours=5),
                                  ignore_cooldown=True)
            self.assertEqual(second["count"], 2)
            third, _ = self._run(tmp, now=NOW + timedelta(hours=10), ignore_cooldown=True)
            self.assertEqual(third["reason"], "daily_limit")
            self.assertEqual(third["count"], 2)

    def test_no_credentials_skips_without_consuming_quota(self):
        with env(), tempfile.TemporaryDirectory() as tmp:
            result = sa.run(market=MARKET, posts=[recent_post("S", 1)], now=NOW,
                            state_path=Path(tmp) / "state.json", use_lock=False)
            self.assertEqual(result["reason"], "no_credentials")
            self.assertFalse(result["posted"])
            self.assertIn("INSTAGRAM_ACCESS_TOKEN", result["missing"])
            self.assertFalse((Path(tmp) / "state.json").exists())

    def test_lock_prevents_double_publish(self):
        with env(THREADS_ACCESS_TOKEN="t"), tempfile.TemporaryDirectory() as tmp:
            lock = sa.config.DATA_DIR / "sns_autopilot.lock"
            lock.parent.mkdir(parents=True, exist_ok=True)
            lock.write_text("{}", encoding="utf-8")
            try:
                result = sa.run(market=MARKET, posts=[recent_post("S", 1)], now=NOW,
                                state_path=Path(tmp) / "state.json")
            finally:
                lock.unlink(missing_ok=True)
        self.assertEqual(result["reason"], "locked")

    def test_failed_channels_do_not_consume_quota(self):
        with env(THREADS_ACCESS_TOKEN="t"), tempfile.TemporaryDirectory() as tmp:
            result = sa.run(market=MARKET, posts=[recent_post("S", 1)], now=NOW,
                            state_path=Path(tmp) / "state.json", use_lock=False,
                            publish_map={"threads": lambda text: {"ok": False, "status": "error",
                                                                  "error": "boom"}})
            self.assertEqual(result["status"], "failed")
            self.assertFalse((Path(tmp) / "state.json").exists())
            self.assertEqual(result["channels"]["threads"]["error"], "boom")


class SocialQuotaTest(unittest.TestCase):
    """텔레그램·쓰레드는 인사이트 발행분과 합산해 하루 2건 — 인스타 릴스는 별도 2건/4시간."""

    FULL = ("THREADS_ACCESS_TOKEN", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHANNEL_ID",
            "INSTAGRAM_ACCESS_TOKEN", "IG_USER_ID")

    def _insights_state(self, tmp, stamps):
        path = Path(tmp) / "insights_seen.json"
        path.write_text(json.dumps({
            "version": 1, "ids": [], "last_publish": stamps[-1] if stamps else None,
            "history": [{"at": stamp, "id": f"q-{i}", "title": "t",
                         "channels": {"telegram": "published", "threads": "published"}}
                        for i, stamp in enumerate(stamps)]}, ensure_ascii=False), encoding="utf-8")
        return path

    def _run(self, tmp, *, now=None, **kwargs):
        calls = {}

        def fake_threads(text):
            calls["threads"] = text
            return {"ok": True, "status": "published", "post_id": "th-1"}

        def fake_telegram(text):
            calls["telegram"] = text
            return {"ok": True, "status": "published", "message_id": 7}

        def fake_video(issue, market, day, **kw):
            path = Path(kw.get("out_dir") or tmp) / "reels_fake.mp4"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"0" * 4096)
            return {"ok": True, "status": "rendered", "path": str(path), "caption": "캡션",
                    "url": ig.public_video_url(path), "template_id": "bathroom_3sec",
                    "giphy_ids": ["giphy-a", "giphy-b"]}

        def fake_instagram(path, caption, **kw):
            calls["instagram"] = str(path)
            return {"ok": True, "status": "published", "media_id": "ig-1"}

        result = sa.run(market=MARKET, posts=[recent_post("S", 1)], now=now or NOW,
                        state_path=Path(tmp) / "state.json", use_lock=False, use_insight=False,
                        publish_map={"threads": fake_threads, "telegram": fake_telegram,
                                     "instagram": fake_instagram},
                        render_video=fake_video, video_dir=Path(tmp) / "media", **kwargs)
        return result, calls

    def test_social_quota_counts_one_batch_once(self):
        with env(), tempfile.TemporaryDirectory() as tmp:
            data = state(count=1)
            data["history"] = [{"at": config.iso_kst(NOW - timedelta(hours=1)),
                                "channels": {"threads": "published", "telegram": "published",
                                             "instagram": "published"}}]
            quota = sa.social_quota(data, NOW)
        self.assertEqual(quota, {"count": 1, "limit": 2, "left": 1, "allow": True})

    def test_two_insight_posts_block_threads_and_telegram(self):
        with env(THREADS_ACCESS_TOKEN="t", TELEGRAM_BOT_TOKEN="b", TELEGRAM_CHANNEL_ID="-100",
                 INSTAGRAM_ACCESS_TOKEN="i", IG_USER_ID="178"), \
                tempfile.TemporaryDirectory() as tmp:
            os.environ["INSIGHTS_SEEN_FILE"] = str(self._insights_state(
                tmp, [config.iso_kst(NOW - timedelta(hours=9)),
                      config.iso_kst(NOW - timedelta(hours=5))]))
            result, calls = self._run(tmp)
            self.assertEqual(result["social"], {"count": 2, "limit": 2, "left": 0, "allow": False})
            self.assertEqual(result["channels"]["threads"]["reason"], "daily_limit")
            self.assertEqual(result["channels"]["telegram"]["reason"], "daily_limit")
            self.assertNotIn("threads", calls)          # 텔레그램·쓰레드는 올리지 않는다
            # 인스타 릴스는 별도 상한(2건)이므로 오늘도 올라간다
            self.assertEqual(result["channels"]["instagram"]["status"], "published")
            self.assertTrue(result["posted"])
            self.assertEqual(result["count"], 1)

    def test_one_insight_post_leaves_a_slot_for_us(self):
        with env(THREADS_ACCESS_TOKEN="t", TELEGRAM_BOT_TOKEN="b", TELEGRAM_CHANNEL_ID="-100",
                 INSTAGRAM_ACCESS_TOKEN="i", IG_USER_ID="178"), \
                tempfile.TemporaryDirectory() as tmp:
            os.environ["INSIGHTS_SEEN_FILE"] = str(self._insights_state(
                tmp, [config.iso_kst(NOW - timedelta(hours=5))]))
            result, calls = self._run(tmp)
            self.assertEqual(result["social"]["count"], 1)
            self.assertIn("threads", calls)
            self.assertIn("telegram", calls)
            self.assertEqual(result["channels"]["threads"]["status"], "published")

    def test_blocked_social_without_video_reports_daily_limit(self):
        with env(THREADS_ACCESS_TOKEN="t"), tempfile.TemporaryDirectory() as tmp:
            os.environ["INSIGHTS_SEEN_FILE"] = str(self._insights_state(
                tmp, [config.iso_kst(NOW - timedelta(hours=9)),
                      config.iso_kst(NOW - timedelta(hours=5))]))
            result, calls = self._run(tmp)
            self.assertFalse(result["posted"])
            self.assertEqual(result["status"], "skipped")
            self.assertEqual(result["reason"], "daily_limit")
            self.assertNotIn("threads", calls)
            self.assertFalse((Path(tmp) / "state.json").exists())

    def test_reel_quota_is_separate_from_the_social_two(self):
        with env(THREADS_ACCESS_TOKEN="t", INSTAGRAM_ACCESS_TOKEN="i", IG_USER_ID="178"), \
                tempfile.TemporaryDirectory() as tmp:
            os.environ["INSIGHTS_SEEN_FILE"] = str(self._insights_state(
                tmp, [config.iso_kst(NOW - timedelta(hours=9)),
                      config.iso_kst(NOW - timedelta(hours=5))]))
            first, _ = self._run(tmp)
            self.assertEqual(first["count"], 1)
            second, _ = self._run(tmp, now=NOW + timedelta(hours=5), ignore_cooldown=True)
            self.assertEqual(second["channels"]["instagram"]["status"], "published")
            self.assertEqual(second["count"], 2)
            third, _ = self._run(tmp, now=NOW + timedelta(hours=10), ignore_cooldown=True)
            self.assertEqual(third["reason"], "daily_limit")     # 릴스도 하루 2건

    def test_status_shows_social_quota(self):
        with env(), tempfile.TemporaryDirectory() as tmp:
            info = sa.status(now=NOW, state_path=Path(tmp) / "state.json")
        self.assertEqual(info["social"]["limit"], 2)
        self.assertEqual(info["social"]["left"], 2)


class GraphBaseTest(unittest.TestCase):
    """Graph API base URL 자동 선택 — IG 로 시작하는 토큰은 graph.instagram.com."""

    IG_TOKEN = "IGAAOZexample-token-1234"
    FB_TOKEN = "EAAexample-token-5678"

    def test_instagram_login_token_uses_graph_instagram(self):
        with env(INSTAGRAM_ACCESS_TOKEN=self.IG_TOKEN):
            self.assertEqual(ig.graph_base(), "https://graph.instagram.com/v21.0")
            self.assertEqual(ig.graph_base(self.IG_TOKEN), "https://graph.instagram.com/v21.0")
        self.assertEqual(ig.graph_base(self.IG_TOKEN), "https://graph.instagram.com/v21.0")

    def test_facebook_login_token_uses_graph_facebook(self):
        with env(INSTAGRAM_ACCESS_TOKEN=self.FB_TOKEN):
            self.assertEqual(ig.graph_base(), "https://graph.facebook.com/v21.0")
        self.assertEqual(ig.graph_base(self.FB_TOKEN), "https://graph.facebook.com/v21.0")

    def test_missing_token_falls_back_to_graph_facebook(self):
        with env():
            self.assertEqual(ig.graph_base(), "https://graph.facebook.com/v21.0")

    def test_env_override_wins_and_strips_trailing_slash(self):
        with env(INSTAGRAM_ACCESS_TOKEN=self.IG_TOKEN,
                 IG_GRAPH_BASE="https://graph.example.com/v20.0/"):
            self.assertEqual(ig.graph_base(), "https://graph.example.com/v20.0")
            self.assertEqual(ig.graph_base(self.FB_TOKEN), "https://graph.example.com/v20.0")

    def test_blank_env_override_is_ignored(self):
        with env(INSTAGRAM_ACCESS_TOKEN=self.IG_TOKEN, IG_GRAPH_BASE="   "):
            self.assertEqual(ig.graph_base(), "https://graph.instagram.com/v21.0")

    def test_check_setup_reports_selected_base(self):
        with env(INSTAGRAM_ACCESS_TOKEN=self.IG_TOKEN, IG_USER_ID="178"):
            info = ig.check_setup()
            alias = ig.check_config()
        self.assertEqual(info["graph_base"], "https://graph.instagram.com/v21.0")
        self.assertEqual(info["graph_base"], alias["graph_base"])
        self.assertEqual(info["token_prefix"], "IGAAOZ…")

    def test_check_setup_creates_missing_media_dir(self):
        with env(), tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "public" / "media" / "reels"
            self.assertFalse(missing.exists())
            saved, config.REELS_MEDIA_DIR = config.REELS_MEDIA_DIR, missing
            try:
                info = ig.check_setup()
            finally:
                config.REELS_MEDIA_DIR = saved
        self.assertTrue(info["media_dir_exists"], info)
        self.assertEqual(info["media_dir_error"], "")

    def test_publish_uses_instagram_host_for_ig_token(self):
        calls = []

        def opener(method, url, params):
            calls.append(url)
            if url.endswith("/media"):
                return {"id": "c1"}
            if "/c1" in url:
                return {"status_code": "FINISHED"}
            if url.endswith("/media_publish"):
                return {"id": "m1"}
            return {"permalink": "https://www.instagram.com/reel/x/"}

        with env(INSTAGRAM_ACCESS_TOKEN=self.IG_TOKEN, IG_USER_ID="178"), \
                tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"0" * 5000)
            result = ig.publish_reels_to_instagram(video, "캡션", opener=opener,
                                                   sleep=lambda _: None, clock=lambda: 0.0)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["graph_base"], "https://graph.instagram.com/v21.0")
        self.assertTrue(calls)
        for url in calls:
            self.assertTrue(url.startswith("https://graph.instagram.com/v21.0/"), url)
        self.assertEqual(calls[0], "https://graph.instagram.com/v21.0/178/media")


class InstagramUploadTest(unittest.TestCase):
    def _video(self, tmp):
        path = Path(tmp) / "clip.mp4"
        path.write_bytes(b"0" * 5000)
        return path

    def test_missing_credentials_returns_dry_run(self):
        with env(), tempfile.TemporaryDirectory() as tmp:
            result = ig.publish_reels_to_instagram(self._video(tmp), "캡션 #코인")
        self.assertFalse(result["ok"])
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "missing_credentials")
        self.assertIn("INSTAGRAM_ACCESS_TOKEN", result["missing"])
        self.assertTrue(result["hint"])

    def test_publish_flow_polls_then_publishes(self):
        calls = []
        statuses = ["IN_PROGRESS", "FINISHED"]

        def opener(method, url, params):
            calls.append((method, url, dict(params)))
            if url.endswith("/media"):
                return {"id": "creation-1"}
            if "/creation-1" in url:
                return {"status_code": statuses.pop(0)}
            if url.endswith("/media_publish"):
                return {"id": "media-99"}
            if "/media-99" in url:
                return {"permalink": "https://www.instagram.com/reel/abc/"}
            raise AssertionError(url)

        with env(INSTAGRAM_ACCESS_TOKEN="tok", IG_USER_ID="178"), tempfile.TemporaryDirectory() as tmp:
            result = ig.publish_reels_to_instagram(
                self._video(tmp), "캡션", share_to_feed=True, opener=opener,
                sleep=lambda _: None, clock=lambda: 0.0, max_wait=60)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "published")
        self.assertEqual(result["media_id"], "media-99")
        self.assertEqual(result["creation_id"], "creation-1")
        self.assertIn("/media", calls[0][1])
        container_params = calls[0][2]
        self.assertEqual(container_params["media_type"], "REELS")
        self.assertEqual(container_params["share_to_feed"], "true")
        self.assertEqual(container_params["video_url"],
                         "https://www.claredex.com/media/reels/clip.mp4")
        self.assertEqual(container_params["access_token"], "tok")
        self.assertEqual(len([c for c in calls if "/creation-1" in c[1]]), 2)
        self.assertEqual(result["permalink"], "https://www.instagram.com/reel/abc/")
        self.assertEqual(result["graph_base"], ig.GRAPH_BASE, "EAA 토큰은 기존 facebook base 유지")
        self.assertEqual(ig.GRAPH_BASE, "https://graph.facebook.com/v21.0")

    def test_container_error_status_stops(self):
        def opener(method, url, params):
            if url.endswith("/media"):
                return {"id": "c1"}
            return {"status_code": "ERROR", "status": "FAILED"}

        with env(INSTAGRAM_ACCESS_TOKEN="tok", IG_USER_ID="178"), tempfile.TemporaryDirectory() as tmp:
            result = ig.publish_reels_to_instagram(self._video(tmp), "캡션", opener=opener,
                                                   sleep=lambda _: None, clock=lambda: 0.0)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "container_error")

    def test_timeout_is_reported_not_raised(self):
        ticks = iter(range(1000))
        def opener(method, url, params):
            if url.endswith("/media"):
                return {"id": "c1"}
            return {"status_code": "IN_PROGRESS"}

        with env(INSTAGRAM_ACCESS_TOKEN="tok", IG_USER_ID="178"), tempfile.TemporaryDirectory() as tmp:
            result = ig.publish_reels_to_instagram(self._video(tmp), "캡션", opener=opener,
                                                   sleep=lambda _: None, clock=lambda: next(ticks),
                                                   max_wait=3, poll_interval=1)
        self.assertEqual(result["reason"], "container_timeout")

    def test_non_public_base_url_is_rejected(self):
        with env(INSTAGRAM_ACCESS_TOKEN="tok", IG_USER_ID="178",
                 CLAREDEX_PUBLIC_BASE_URL="http://localhost:8000"), tempfile.TemporaryDirectory() as tmp:
            result = ig.publish_reels_to_instagram(self._video(tmp), "캡션")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "not_public_base_url")

    def test_graph_http_error_is_returned_as_dict(self):
        def opener(method, url, params):
            raise ig.GraphError("Invalid OAuth access token", code=190, status=400)

        with env(INSTAGRAM_ACCESS_TOKEN="tok", IG_USER_ID="178"), tempfile.TemporaryDirectory() as tmp:
            result = ig.publish_reels_to_instagram(self._video(tmp), "캡션", opener=opener)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "container_failed")
        self.assertEqual(result["code"], 190)

    def test_missing_video_file(self):
        with env(INSTAGRAM_ACCESS_TOKEN="tok", IG_USER_ID="178"), tempfile.TemporaryDirectory() as tmp:
            result = ig.publish_reels_to_instagram(Path(tmp) / "nope.mp4", "캡션")
        self.assertEqual(result["reason"], "missing_video")

    def test_stage_video_copies_into_media_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = self._video(tmp)
            dest_dir = Path(tmp) / "media" / "reels"
            staged = ig.stage_video(src, dest_dir)
            self.assertTrue(staged.exists())
            self.assertEqual(staged.parent.resolve(), dest_dir.resolve())
            self.assertEqual(staged.read_bytes(), src.read_bytes())
            self.assertEqual(ig.stage_video(staged, dest_dir), staged)

    def test_caption_limits(self):
        caption = "본문 " + " ".join(f"#tag{i}" for i in range(40))
        fixed = ig.sanitize_caption(caption)
        self.assertLessEqual(len([w for w in fixed.split() if w.startswith("#")]), ig.HASHTAG_MAX)
        self.assertLessEqual(len(ig.sanitize_caption("가" * 5000)), ig.CAPTION_MAX)

    def test_public_url_and_host_check(self):
        self.assertEqual(ig.public_video_url("reels_20261130_1015.mp4"),
                         "https://www.claredex.com/media/reels/reels_20261130_1015.mp4")
        self.assertTrue(ig.is_public_base_url())
        self.assertFalse(ig.is_public_base_url("http://127.0.0.1:8000"))


class ThreadsTelegramTest(unittest.TestCase):
    def test_threads_publish_two_step(self):
        calls = []

        def opener(method, url, params):
            calls.append((method, url, dict(params)))
            if url.endswith("/me"):
                return {"id": "threads-user"}
            if url.endswith("/threads"):
                return {"id": "c-1"}
            return {"id": "post-77"}

        with env():
            result = sa.publish_threads("본문", token="tt", opener=opener, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(result["post_id"], "post-77")
        self.assertEqual(calls[0][1], "https://graph.threads.net/v1.0/me")
        self.assertEqual(calls[1][2]["media_type"], "TEXT")
        self.assertEqual(calls[2][1], "https://graph.threads.net/v1.0/threads-user/threads_publish")

    def test_threads_without_token_is_skipped(self):
        with env():
            result = sa.publish_threads("본문")
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "missing_credentials")

    def test_telegram_success_and_failure(self):
        def ok_opener(method, url, params):
            self.assertIn("/botTOKEN/sendMessage", url)
            self.assertEqual(params["chat_id"], "-100123")
            return {"ok": True, "result": {"message_id": 5, "chat": {"username": "Clare_PerpDEX"}}}

        with env():
            good = sa.publish_telegram("글", token="TOKEN", chat_id="-100123", opener=ok_opener)
            bad = sa.publish_telegram("글", token="TOKEN", chat_id="-100123",
                                      opener=lambda *a: {"ok": False, "description": "chat not found"})
        self.assertTrue(good["ok"])
        self.assertEqual(good["message_id"], 5)
        self.assertEqual(bad["status"], "error")
        self.assertIn("chat not found", bad["error"])

    def test_telegram_missing_env(self):
        with env(TELEGRAM_BOT_TOKEN="only-token"):
            result = sa.publish_telegram("글")
        self.assertEqual(result["missing"], ["TELEGRAM_CHANNEL_ID"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
