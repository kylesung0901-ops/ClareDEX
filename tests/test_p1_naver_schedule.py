"""P1 — 네이버 블로그 하루 2회 랜덤 시각(고정 04:10·16:11 제거).

검사 항목
- 같은 날짜는 항상 같은 두 슬롯(결정적), 날짜가 바뀌면 시각도 바뀐다.
- 오전 05:00~09:59 · 오후 15:00~20:59, 간격 6시간 이상.
- 슬롯 시각이 지나야 발행하고(due_slot), 성공한 슬롯은 다시 쓰지 않는다.
- 하루 최대 2회, 창을 4시간 넘기면 발행하지 않는다.
- collect.sh · naver_publish.py 가 슬롯을 확인하는 경로가 있다.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import config
import naver_schedule


def _at(day: date, hh: int, mm: int) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=config.KST)


class SlotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._path = naver_schedule.STATE_PATH
        naver_schedule.STATE_PATH = Path(self.tmp.name) / "state.json"

    def tearDown(self) -> None:
        naver_schedule.STATE_PATH = self._path

    def test_two_slots_in_windows_with_six_hour_gap(self) -> None:
        for offset in range(60):
            day = date(2026, 12, 1) + timedelta(days=offset)
            slots = naver_schedule.daily_slots(day)
            self.assertEqual(len(slots), 2)
            morning = datetime.strptime(slots[0]["at"], "%H:%M")
            evening = datetime.strptime(slots[1]["at"], "%H:%M")
            self.assertGreaterEqual(morning.hour * 60 + morning.minute, 5 * 60)
            self.assertLessEqual(morning.hour * 60 + morning.minute, 9 * 60 + 59)
            self.assertGreaterEqual(evening.hour * 60 + evening.minute, 15 * 60)
            self.assertLessEqual(evening.hour * 60 + evening.minute, 20 * 60 + 59)
            gap = (evening - morning).total_seconds() / 60
            self.assertGreaterEqual(gap, 6 * 60)

    def test_same_day_is_deterministic_and_days_differ(self) -> None:
        day = date(2026, 12, 5)
        self.assertEqual(naver_schedule.daily_slots(day), naver_schedule.daily_slots(day))
        times = {tuple(s["at"] for s in naver_schedule.daily_slots(date(2026, 12, 1) + timedelta(days=i)))
                 for i in range(14)}
        self.assertGreater(len(times), 10)   # 매일 같은 시각이 아니다

    def test_not_due_before_slot_and_due_after(self) -> None:
        day = date(2026, 12, 5)
        slots = naver_schedule.daily_slots(day)
        morning = datetime.fromisoformat(slots[0]["at_iso"])
        self.assertIsNone(naver_schedule.due_slot(morning - timedelta(minutes=1), slots))
        self.assertEqual(naver_schedule.due_slot(morning + timedelta(minutes=1), slots)["id"], "morning")
        # 4시간이 지나면 그 슬롯은 놓친 것으로 보고 발행하지 않는다.
        self.assertIsNone(naver_schedule.due_slot(morning + timedelta(hours=4, minutes=1), slots))

    def test_used_slot_is_not_reused_and_daily_cap(self) -> None:
        day = date(2026, 12, 5)
        slots = naver_schedule.daily_slots(day)
        morning = datetime.fromisoformat(slots[0]["at_iso"])
        evening = datetime.fromisoformat(slots[1]["at_iso"])
        naver_schedule.mark_used("morning", morning)
        self.assertIsNone(naver_schedule.due_slot(morning + timedelta(minutes=2), slots))
        self.assertEqual(naver_schedule.due_slot(evening + timedelta(minutes=2), slots)["id"], "evening")
        naver_schedule.mark_used("evening", evening)
        self.assertIsNone(naver_schedule.due_slot(evening + timedelta(minutes=3), slots))
        status = naver_schedule.status(evening + timedelta(minutes=3))
        self.assertEqual(len(status["used"]), 2)

    def test_state_resets_on_new_day(self) -> None:
        day = date(2026, 12, 5)
        naver_schedule.mark_used("morning", datetime.fromisoformat(naver_schedule.daily_slots(day)[0]["at_iso"]))
        self.assertEqual(naver_schedule.used_slots(day), ["morning"])
        self.assertEqual(naver_schedule.used_slots(day + timedelta(days=1)), [])


class ScheduleWiringTests(unittest.TestCase):
    def test_publish_gate_and_docs(self) -> None:
        root = Path(__file__).resolve().parent.parent
        publish = (root / "naver_publish.py").read_text(encoding="utf-8")
        self.assertIn("naver_schedule.due_slot", publish)
        self.assertIn("daily_limit", publish)
        self.assertIn("respect_schedule", publish)
        self.assertIn("--schedule-status", publish)
        collect = (root / "collect.sh").read_text(encoding="utf-8")
        self.assertIn("naver_schedule.due_slot", collect)
        self.assertIn("schedule_wait", collect)
        deploy = (root / "DEPLOY.md").read_text(encoding="utf-8")
        self.assertIn("*/10 * * * *", deploy)
        self.assertNotIn("10 7,19 * * *", deploy)

    def test_publish_run_waits_when_no_slot(self) -> None:
        import naver_publish

        from contextlib import contextmanager

        opened = {"n": 0}

        @contextmanager
        def fake_session():
            opened["n"] += 1
            yield mock.MagicMock()

        with mock.patch.object(naver_publish.db, "init_db", lambda: None), \
                mock.patch.object(naver_publish.db, "session", fake_session), \
                mock.patch.object(naver_publish.naver_schedule, "due_slot", return_value=None), \
                mock.patch.object(naver_publish.naver_schedule, "status",
                                  return_value={"slots": [{"at": "06:11"}, {"at": "18:42"}], "used": []}), \
                mock.patch.object(naver_publish.db, "count_naver_published_today", return_value=0), \
                mock.patch.object(naver_publish, "_save_state", lambda: None):
            result = naver_publish.run(limit=1, respect_schedule=True)
        self.assertEqual(result["status"], "schedule_wait")
        self.assertIn("06:11", result["message"])
        self.assertEqual(opened["n"], 1)   # 슬롯 전에는 오늘 발행 수만 확인하고 초안은 읽지 않는다


if __name__ == "__main__":
    unittest.main()
