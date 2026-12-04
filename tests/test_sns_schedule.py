"""sns_schedule 테스트 — 하루 랜덤 2슬롯 · 20시 마감 · 지표 중복 차단 · 긴급속보 3채널.

사용자 요구(2026-12-04)
  · 12:02 에 인사이트와 오토파일럿이 동시에 나갔다 → 한 사이클에 한 건만.
  · 저녁 8시 이후 같은 지표가 또 나갔다 → 20:00 이후 일반 발행 금지.
  · "52000달러 떨어졌다" 같은 큰 급변은 그때 바로 텔레그램+쓰레드+릴스.

실행:
    python3 -m pytest -q tests/test_sns_schedule.py
"""
from __future__ import annotations

import contextlib
import json
import os
import random
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import sns_schedule as sc  # noqa: E402

ENV_KEYS = ("SNS_SCHEDULE_STATE_FILE", "SNS_AUTOPILOT_STATE_FILE", "INSIGHTS_SEEN_FILE",
            "SNS_SLOT_START_HOUR", "SNS_SLOT_END_HOUR", "SNS_SLOTS_PER_DAY",
            "SNS_SLOT_MIN_GAP_HOURS", "SNS_SLOT_GRACE_MINUTES", "SNS_BREAKING_MOVE_PCT",
            "SNS_PUBLISH_COOLDOWN_HOURS", "SNS_INSIGHTS_ENABLED", "SNS_AUTOPILOT_ENABLED")

DAY = date(2026, 12, 4)


@contextlib.contextmanager
def env(tmp: Path, **values):
    saved = {key: os.environ.get(key) for key in ENV_KEYS}
    try:
        for key in ENV_KEYS:
            os.environ.pop(key, None)
        os.environ["SNS_SCHEDULE_STATE_FILE"] = str(Path(tmp) / "schedule.json")
        os.environ["SNS_AUTOPILOT_STATE_FILE"] = str(Path(tmp) / "autopilot.json")
        os.environ["INSIGHTS_SEEN_FILE"] = str(Path(tmp) / "seen.json")
        for key, value in values.items():
            os.environ[key] = str(value)
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def at(hour: int, minute: int = 0, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=config.KST)


MARKET = {
    "values": {"btc_krw": 69_100_000.0, "fng": 6, "kimp_pct": 3.4},
    "items": [
        {"key": "btc_krw", "value": 69_100_000.0, "delta": -3.9},
        {"key": "eth_krw", "value": 2_099_000.0, "delta": -4.4},
        {"key": "fear_greed", "value": 6},
        {"key": "kimchi_premium", "value": 3.4},
    ],
}


def crash_market(delta: float = -5.4) -> dict:
    market = json.loads(json.dumps(MARKET))
    market["items"][0]["delta"] = delta
    return market


class SlotPlanTest(unittest.TestCase):
    def test_two_slots_inside_window_with_three_hour_gap(self):
        for offset in range(120):
            day = DAY + timedelta(days=offset)
            slots = sc.random_slots(day, rng=random.Random(offset))
            self.assertEqual(len(slots), 2, slots)
            stamps = sorted(slots)
            self.assertEqual(stamps, slots, "슬롯은 이른 시간부터 정렬된다")
            for value in slots:
                hour, minute = (int(part) for part in value.split(":"))
                self.assertGreaterEqual(hour * 60 + minute, 9 * 60)
                self.assertLessEqual(hour * 60 + minute, 20 * 60)
            first = sc.slot_datetime(day, slots[0])
            second = sc.slot_datetime(day, slots[1])
            self.assertGreaterEqual(second - first, timedelta(hours=3), slots)

    def test_slots_are_stable_for_the_same_day(self):
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = Path(tmp) / "schedule.json"
            first = sc.day_plan(DAY, path=path)["slots"]
            second = sc.day_plan(DAY, path=path)["slots"]
            later = sc.load_state(path)["days"][DAY.isoformat()]["slots"]
        self.assertEqual(first, second)
        self.assertEqual(first, later)

    def test_slots_differ_by_date(self):
        plans = {tuple(sc.random_slots(DAY + timedelta(days=i), rng=random.Random())) for i in range(10)}
        self.assertGreater(len(plans), 3, "날짜마다 슬롯이 달라야 한다")


class GateWindowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "schedule.json"
        plan = sc.day_plan(DAY, path=self.path)
        # 테스트에서 슬롯 시각을 고정한다(랜덤 계획에 기대지 않게).
        state = sc.load_state(self.path)
        state["days"][DAY.isoformat()]["slots"] = ["10:00", "15:00"]
        sc.save_state(state, self.path)
        self.plan = plan

    def tearDown(self):
        self.tmp.cleanup()

    def test_general_publish_only_inside_slot(self):
        inside = sc.evaluate(now=at(10, 5), market=MARKET, path=self.path)
        outside = sc.evaluate(now=at(12, 30), market=MARKET, path=self.path)
        self.assertEqual(inside["mode"], "general")
        self.assertEqual(inside["slot"]["hhmm"], "10:00")
        self.assertEqual(outside["mode"], "wait")
        self.assertEqual(outside["reason"], "no_slot")

    def test_slot_grace_window_ends(self):
        late = sc.evaluate(now=at(11, 30), market=MARKET, path=self.path)
        self.assertEqual(late["reason"], "no_slot")

    def test_no_general_publish_after_eight_pm(self):
        state = sc.load_state(self.path)
        state["days"][DAY.isoformat()]["slots"] = ["19:00", "21:00"]   # 창 밖 슬롯이 들어와도
        sc.save_state(state, self.path)
        gate = sc.evaluate(now=at(20, 30), market=MARKET, path=self.path)
        self.assertEqual(gate["mode"], "wait")
        self.assertEqual(gate["reason"], "after_hours")
        self.assertIn("20:00", gate["summary"])

    def test_no_general_publish_before_nine(self):
        gate = sc.evaluate(now=at(7, 30), market=MARKET, path=self.path)
        self.assertEqual(gate["reason"], "before_hours")

    def test_claim_uses_one_slot_and_second_claim_fails(self):
        first = sc.claim(at(10, 5), owner="insights", path=self.path)
        second = sc.claim(at(10, 6), owner="autopilot", path=self.path)
        self.assertTrue(first["ok"])
        self.assertEqual(first["slot"], 0)
        self.assertFalse(second["ok"])
        self.assertEqual(second["reason"], "no_slot")

    def test_stale_reservation_is_released(self):
        """발행 전에 프로세스가 죽어 남은 예약은 시간이 지나면 풀린다(슬롯이 하루 종일 잠기지 않게)."""
        state = sc.load_state(self.path)
        stale = (at(10, 5) - timedelta(hours=3))
        state["days"][DAY.isoformat()]["used"] = [
            {"at": config.iso_kst(stale), "owner": "insights", "kind": "general", "slot": 0,
             "channels": {}, "reserved": True}]
        sc.save_state(state, self.path)
        plan = sc.day_plan(DAY, path=self.path, now=at(10, 30))
        self.assertEqual(plan["used"], [])
        fresh = sc.claim(at(10, 31), owner="insights", path=self.path)
        self.assertTrue(fresh["ok"], fresh)

    def test_failed_publish_releases_the_slot(self):
        sc.claim(at(10, 5), owner="insights", path=self.path)
        sc.release(at(10, 6), owner="insights", path=self.path)
        again = sc.claim(at(10, 7), owner="autopilot", path=self.path)
        self.assertTrue(again["ok"], again)

    def test_record_counts_one_general_post_and_blocks_cooldown(self):
        sc.claim(at(10, 5), owner="insights", path=self.path)
        sc.record(at(10, 6), owner="insights", kind="general", slot=0, topic="fng",
                  headline="공포탐욕 6", channels={"threads": "published"}, path=self.path)
        gate = sc.evaluate(now=at(10, 30), market=MARKET, path=self.path)
        self.assertEqual(gate["count"], 1)
        self.assertEqual(gate["reason"], "cooldown")
        self.assertIn("fng", gate["topic_used"])

    def test_third_general_post_is_blocked(self):
        state = sc.load_state(self.path)
        state["days"][DAY.isoformat()]["used"] = [
            {"at": config.iso_kst(at(9, 10)), "owner": "insights", "kind": "general", "slot": 0,
             "topic": "kimp", "channels": {"threads": "published"}},
            {"at": config.iso_kst(at(14, 10)), "owner": "autopilot", "kind": "general", "slot": 1,
             "topic": "fng", "channels": {"telegram": "published"}},
        ]
        sc.save_state(state, self.path)
        gate = sc.evaluate(now=at(19, 30), market={}, path=self.path)
        self.assertEqual(gate["reason"], "daily_limit")
        self.assertEqual(gate["count"], 2)


class TopicDedupeTest(unittest.TestCase):
    def test_topic_key_classification(self):
        self.assertEqual(sc.topic_of("공포탐욕지수 12"), "fng")
        self.assertEqual(sc.topic_of("김치프리미엄 +4.2%"), "kimp")
        self.assertEqual(sc.topic_of("숏 청산 4.3억 달러"), "liquidation")
        self.assertEqual(sc.topic_of("BTC 전일 대비 -5.2% 급락"), "btc_move")
        self.assertEqual(sc.topic_of("이더리움 급등"), "eth_move")
        self.assertEqual(sc.topic_of("오늘의 잡담"), "")

    def test_same_indicator_is_blocked_twice_a_day(self):
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = Path(tmp) / "schedule.json"
            sc.day_plan(DAY, path=path)
            sc.record(at(10, 10), owner="insights", kind="general", slot=0, topic="fng",
                      headline="공포탐욕 6", channels={"threads": "published"}, path=path)
            self.assertTrue(sc.topic_used(at(15, 0), "fng", path))
            self.assertFalse(sc.topic_used(at(15, 0), "kimp", path))

    def test_topic_dedupe_is_per_day(self):
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = Path(tmp) / "schedule.json"
            sc.record(at(10, 10), owner="insights", kind="general", slot=0, topic="kimp",
                      channels={"threads": "published"}, path=path)
            self.assertTrue(sc.topic_used(at(15, 0), "kimp", path))
            self.assertFalse(sc.topic_used(at(10, 0, DAY + timedelta(days=1)), "kimp", path))


class BreakingTest(unittest.TestCase):
    def test_price_move_of_five_percent_is_breaking(self):
        signal = sc.breaking_signal(crash_market(-5.4), [], at(23, 10))
        self.assertIsNotNone(signal)
        self.assertEqual(signal["topic"], "btc_move")
        self.assertIn("BTC", signal["headline"])
        self.assertIn("급락", signal["headline"])

    def test_three_point_move_is_not_breaking(self):
        self.assertIsNone(sc.breaking_signal(crash_market(-3.9), [], at(12, 0)))

    def test_eth_surge_is_breaking(self):
        market = json.loads(json.dumps(MARKET))
        market["items"][1]["delta"] = 6.2
        signal = sc.breaking_signal(market, [], at(3, 0))
        self.assertEqual(signal["topic"], "eth_move")
        self.assertIn("급등", signal["headline"])

    def test_breaking_ignores_slot_and_evening_rule(self):
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = Path(tmp) / "schedule.json"
            sc.day_plan(DAY, path=path)
            gate = sc.evaluate(now=at(23, 10), market=crash_market(-5.2), path=path)
        self.assertEqual(gate["mode"], "breaking")
        self.assertEqual(gate["breaking"]["topic"], "btc_move")

    def test_same_breaking_event_is_not_repeated(self):
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = Path(tmp) / "schedule.json"
            sc.day_plan(DAY, path=path)
            sc.record(at(23, 10), owner="autopilot", kind="breaking", slot=None, topic="btc_move",
                      headline="BTC 5.2% 급락", channels={"telegram": "published",
                                                          "threads": "published",
                                                          "instagram": "published"}, path=path)
            gate = sc.evaluate(now=at(23, 40), market=crash_market(-5.6), path=path)
        self.assertEqual(gate["mode"], "wait")
        self.assertEqual(gate["reason"], "repeat_topic")

    def test_slow_fear_greed_is_not_breaking(self):
        """공포탐욕은 하루 한 번 갱신되는 지표 — 한밤중 긴급속보로 내보내지 않는다."""
        self.assertIsNone(sc.breaking_signal(MARKET, [], at(2, 0)))


class RunCycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "schedule.json"
        state = sc.load_state(self.path)
        state["days"][DAY.isoformat()] = {"slots": ["10:00", "15:00"], "used": []}
        sc.save_state(state, self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def _cycle(self, now, market=None, posts=None, insights=None, autopilot=None):
        return sc.run_cycle(market=market if market is not None else MARKET, posts=posts or [],
                            now=now, path=self.path, insights=insights, autopilot=autopilot)

    def test_one_cycle_publishes_only_once(self):
        """12:02 처럼 인사이트와 오토파일럿이 겹쳐도 한 슬롯에는 글 한 건만 나간다."""
        calls = []
        reel_calls: list[dict] = []

        def fake_insights(**kwargs):
            calls.append("insights")
            return {"ok": True, "published": True, "status": "published",
                    "texts": {"title": "공포탐욕 6 — 극단적 공포"},
                    "channels": {"threads": "published", "telegram": "published"},
                    "prepared": {"id": "n-1", "title": "공포탐욕 6"}}

        def fake_autopilot(**kwargs):
            calls.append("autopilot")
            reel_calls.append(kwargs)
            return {"ok": True, "posted": True, "reels_only": True,
                    "channels": {"instagram": {"ok": True, "status": "published"}},
                    "summary": "인스타 발행"}

        with mock.patch.object(sc, "_run_insights", side_effect=fake_insights), \
                mock.patch.object(sc, "_run_autopilot", side_effect=fake_autopilot):
            result = self._cycle(at(10, 3))
        self.assertTrue(result["published"])
        self.assertEqual(calls, ["insights", "autopilot"])
        self.assertTrue(reel_calls and reel_calls[0].get("reels_only"),
                        "두 번째 호출은 글 없이 릴스만 — 한 슬롯에 글 두 건이 겹치지 않는다")
        self.assertTrue(sc.topic_used(at(10, 5), "fng", self.path))
        entries = sc.load_state(self.path)["days"][DAY.isoformat()]["used"]
        self.assertEqual(sc.general_count({"used": entries}), 1, entries)
        self.assertEqual(entries[-1]["channels"].get("instagram"), "published")

    def test_autopilot_takes_the_slot_when_insights_has_nothing(self):
        calls = []

        def fake_insights(**kwargs):
            calls.append("insights")
            return {"ok": True, "published": False, "reason": "no_new_insight"}

        def fake_autopilot(**kwargs):
            calls.append("autopilot")
            return {"ok": True, "posted": True, "issue": {"headline": "김치프리미엄 +3.4%"},
                    "channels": {"telegram": "published", "threads": "published",
                                 "instagram": "published"}, "summary": "3채널 발행"}

        with mock.patch.object(sc, "_run_insights", side_effect=fake_insights), \
                mock.patch.object(sc, "_run_autopilot", side_effect=fake_autopilot):
            result = self._cycle(at(10, 3))
        self.assertTrue(result["published"])
        self.assertEqual(calls, ["insights", "autopilot"])
        self.assertEqual(sc.general_count(sc.load_state(self.path)["days"][DAY.isoformat()]), 1)

    def test_cycle_does_nothing_outside_slot(self):
        with mock.patch.object(sc, "_run_insights") as insights, \
                mock.patch.object(sc, "_run_autopilot") as autopilot:
            result = self._cycle(at(21, 0))
        insights.assert_not_called()
        autopilot.assert_not_called()
        self.assertFalse(result["published"])

    def test_breaking_cycle_runs_autopilot_with_breaking_flag(self):
        seen = {}

        def fake_autopilot(**kwargs):
            seen.update(kwargs)
            return {"ok": True, "posted": True, "issue": {"headline": "BTC 5.2% 급락"},
                    "channels": {"telegram": "published", "threads": "published",
                                 "instagram": "published"}, "summary": "긴급속보 3채널"}

        with mock.patch.object(sc, "_run_insights") as insights, \
                mock.patch.object(sc, "_run_autopilot", side_effect=fake_autopilot):
            result = self._cycle(at(23, 10), market=crash_market(-5.2))
        insights.assert_not_called()
        self.assertTrue(seen.get("breaking"))
        self.assertEqual(seen["gate"]["mode"], "breaking")
        self.assertTrue(result["published"])
        entries = sc.load_state(self.path)["days"][DAY.isoformat()]["used"]
        self.assertEqual(entries[-1]["kind"], "breaking")
        self.assertEqual(set(entries[-1]["channels"]), {"telegram", "threads", "instagram"})


class StatusTest(unittest.TestCase):
    def test_status_reports_slots_and_judgement(self):
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            info = sc.status(now=at(10, 3), path=Path(tmp) / "schedule.json")
        self.assertEqual(len(info["slots"]), 2)
        self.assertEqual(info["limit"], 2)
        self.assertEqual(info["window"]["end_hour"], 20)
        self.assertIn(info["mode"], ("general", "wait"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
