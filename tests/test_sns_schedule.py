"""sns_schedule 테스트 — **급속보 전용** 게이트 (2026-12-04 사용자 지시).

일반·랜덤 슬롯 발행은 없어졌다. 급속보(BTC/ETH ±5%, 김프 급변, S급 긴급 속보)만
텔레그램+쓰레드+릴스로 나가고, 같은 지표는 하루 한 번, 급속보끼리도 최소 간격을 둔다.

    python3 -m pytest -q tests/test_sns_schedule.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import sns_breaking  # noqa: E402
import sns_schedule as sc  # noqa: E402

DAY = config.now_kst().date()


def kst(hour: int, minute: int = 0) -> datetime:
    return datetime(DAY.year, DAY.month, DAY.day, hour, minute, tzinfo=config.KST)


def market(btc_delta: float = -0.5, eth_delta: float = 0.4, kimp: float | None = None,
           fng: int | None = 40) -> dict:
    values = {"btc_krw": 79_924_000.0}
    items = [{"key": "btc_krw", "value": 79_924_000.0, "delta": btc_delta},
             {"key": "eth_krw", "value": 5_100_000.0, "delta": eth_delta}]
    if kimp is not None:
        values["kimchi_premium"] = kimp
        items.append({"key": "kimchi_premium", "value": kimp, "delta": kimp})
    if fng is not None:
        values["fear_greed"] = fng
        items.append({"key": "fear_greed", "value": fng})
    return {"values": values, "items": items}


class GateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="claredex-gate-")
        self.path = Path(self.tmp.name) / "schedule.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_no_general_publishing_exists(self) -> None:
        """일반·랜덤 슬롯 발행 경로 자체가 없다 (사용자: '완전 급속보일때만')."""
        for name in ("random_slots", "claim", "active_slot", "day_plan"):
            self.assertFalse(hasattr(sc, name), name)
        gate = sc.evaluate(now=kst(10, 5), market=market(), path=self.path)
        self.assertEqual(gate["mode"], "idle")
        self.assertEqual(gate["reason"], "no_breaking_signal")
        self.assertNotEqual(gate["mode"], "general")

    def test_quiet_market_publishes_nothing_any_hour(self) -> None:
        for hour in (9, 12, 15, 19, 20, 23):
            gate = sc.evaluate(now=kst(hour), market=market(btc_delta=-1.0), path=self.path)
            self.assertEqual(gate["mode"], "idle", hour)

    def test_five_percent_drop_is_breaking_even_at_midnight(self) -> None:
        gate = sc.evaluate(now=kst(23, 40), market=market(btc_delta=-5.42), path=self.path)
        self.assertEqual(gate["mode"], "breaking")
        self.assertEqual(gate["breaking"]["topic"], "btc_move")
        self.assertIn("5.42%", gate["breaking"]["headline"])

    def test_three_percent_is_not_breaking(self) -> None:
        self.assertIsNone(sns_breaking.detect(market(btc_delta=-3.0), [], kst(12)))
        self.assertIsNone(sc.evaluate(now=kst(12), market=market(btc_delta=-3.0),
                                      path=self.path)["breaking"])

    def test_eth_surge_is_breaking(self) -> None:
        gate = sc.evaluate(now=kst(8, 10), market=market(eth_delta=6.1), path=self.path)
        self.assertEqual(gate["mode"], "breaking")
        self.assertEqual(gate["breaking"]["symbol"], "ETH")
        self.assertIn("급등", gate["breaking"]["headline"])

    def test_kimp_surge_is_breaking(self) -> None:
        gate = sc.evaluate(now=kst(11), market=market(kimp=5.4), path=self.path)
        self.assertEqual(gate["mode"], "breaking")
        self.assertEqual(gate["breaking"]["topic"], "kimp")
        calm = sc.evaluate(now=kst(11), market=market(kimp=3.2), path=self.path)
        self.assertEqual(calm["mode"], "idle")

    def test_same_indicator_once_a_day(self) -> None:
        first = sc.evaluate(now=kst(9, 10), market=market(btc_delta=-5.2), path=self.path)
        self.assertEqual(first["mode"], "breaking")
        sc.record(kst(9, 11), owner="autopilot", topic="btc_move", headline="BTC -5.2%",
                  channels={"threads": "published"}, path=self.path)
        second = sc.evaluate(now=kst(18, 0), market=market(btc_delta=-7.7), path=self.path)
        self.assertEqual(second["mode"], "idle")
        self.assertEqual(second["reason"], "repeat_topic")

    def test_breaking_posts_keep_a_minimum_gap(self) -> None:
        sc.record(kst(9, 0), owner="autopilot", topic="btc_move", headline="BTC -5.2%",
                  channels={"threads": "published"}, path=self.path)
        soon = sc.evaluate(now=kst(9, 10), market=market(eth_delta=-6.0), path=self.path)
        self.assertEqual(soon["reason"], "gap")
        later = sc.evaluate(now=kst(9, 40), market=market(eth_delta=-6.0), path=self.path)
        self.assertEqual(later["mode"], "breaking")

    def test_topic_dedupe_is_per_day(self) -> None:
        sc.record(kst(9, 0), owner="autopilot", topic="kimp", headline="김프 +5.1%",
                  channels={"telegram": "published"}, path=self.path)
        self.assertTrue(sc.topic_used(kst(20), "kimp", self.path))
        tomorrow = kst(9) + timedelta(days=1)
        self.assertFalse(sc.topic_used(tomorrow, "kimp", self.path))

    def test_urgent_s_grade_post_is_breaking(self) -> None:
        post = {"id": 7, "title": "연준, 금리 인하 전격 발표", "importance": "S",
                "published_at": config.iso_kst(kst(10, 0)), "topic": "macro"}
        gate = sc.evaluate(now=kst(10, 5), posts=[post], market=market(), path=self.path)
        self.assertEqual(gate["mode"], "breaking")
        self.assertEqual(gate["breaking"]["kind"], "post")

    def test_old_or_low_grade_post_is_not_breaking(self) -> None:
        old = {"id": 8, "title": "연준, 금리 인하 전격 발표", "importance": "S",
               "published_at": config.iso_kst(kst(6, 0))}
        self.assertIsNone(sns_breaking.detect(market(), [old], kst(10)))
        low = {"id": 9, "title": "연준, 금리 인하 전격 발표", "importance": "A",
               "published_at": config.iso_kst(kst(10, 0))}
        self.assertIsNone(sns_breaking.detect(market(), [low], kst(10, 5)))


class RunCycleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="claredex-cycle-")
        self.path = Path(self.tmp.name) / "schedule.json"
        self.calls: list[str] = []
        self.original = sc._run_autopilot

    def tearDown(self) -> None:
        sc._run_autopilot = self.original
        self.tmp.cleanup()

    def fake(self, **kwargs):
        self.calls.append(kwargs.get("breaking") and "breaking" or "general")
        return {"ok": True, "posted": True, "issue": {"headline": "BTC 5.40% 급락"},
                "channels": {"telegram": "published", "threads": "published",
                             "instagram": "published"}, "summary": "3채널 발행"}

    def test_breaking_cycle_runs_autopilot_once_with_three_channels(self) -> None:
        sc._run_autopilot = self.fake
        result = sc.run_cycle(market=market(btc_delta=-5.4), posts=[], now=kst(23, 10),
                              path=self.path)
        self.assertTrue(result["published"])
        self.assertEqual(self.calls, ["breaking"])
        entries = sc.load_state(self.path)["days"][DAY.isoformat()]["used"]
        self.assertEqual(set(entries[-1]["channels"]), {"telegram", "threads", "instagram"})
        self.assertEqual(entries[-1]["topic"], "btc_move")

    def test_quiet_cycle_never_calls_autopilot(self) -> None:
        sc._run_autopilot = self.fake
        result = sc.run_cycle(market=market(), posts=[], now=kst(12), path=self.path)
        self.assertFalse(result["published"])
        self.assertEqual(self.calls, [])
        self.assertEqual(result["mode"], "idle")

    def test_cycle_never_calls_insights(self) -> None:
        """온체인 인사이트는 SNS 로 나가지 않는다 — 게이트에 인사이트 경로가 없다."""
        self.assertFalse(hasattr(sc, "_run_insights"))
        source = Path(sc.__file__).read_text(encoding="utf-8")
        self.assertNotIn("import insights_collector", source)

    def test_status_reports_breaking_only_policy(self) -> None:
        info = sc.status(now=kst(12), path=self.path)
        self.assertEqual(info["policy"], "급속보 전용 — 일반·랜덤 발행 없음")
        self.assertIn("topics", info)
        self.assertEqual(info["used"], [])


if __name__ == "__main__":
    unittest.main()
