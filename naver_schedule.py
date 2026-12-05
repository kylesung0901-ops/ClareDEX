"""네이버 블로그 발행 시각 — 하루 두 번, 날짜마다 다른 랜덤 슬롯.

왜 필요한가
  · 2026-12-05까지 실제 발행은 매일 04:10·16:11(KST)에 고정돼 있었다. 사람이 손으로 쓴 글처럼
    보이지 않고, 같은 시각에 몰려 실패·차단 위험도 커진다.
  · 그래서 날짜를 씨앗으로 한 **결정적 랜덤** 두 슬롯(오전·오후)을 정한다. 같은 날짜면 어느
    프로세스가 계산해도 같은 시각이 나오고, 날짜가 바뀌면 시각도 바뀐다.

규칙
  · 오전 슬롯: 05:00~09:59, 오후 슬롯: 15:00~20:59 (KST) — 두 슬롯 간격 6시간 이상.
  · 하루 최대 2회. 슬롯 시각이 지나면 4시간 안에 한 번만 발행하고, 성공하면 그 슬롯은 소진된다.
  · 실패(세션 없음 등)하면 슬롯 창 안에서 다음 실행이 다시 시도한다.
"""
from __future__ import annotations

import json
import os
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path

import config

STATE_PATH = Path(os.environ.get("CLAREDEX_NAVER_SCHEDULE_STATE")
                  or (config.DATA_DIR / "naver_schedule_state.json"))

MORNING_WINDOW = (5 * 60, 9 * 60 + 59)      # 05:00~09:59
EVENING_WINDOW = (15 * 60, 20 * 60 + 59)    # 15:00~20:59
MIN_GAP_MINUTES = 6 * 60
SLOT_GRACE_MINUTES = 4 * 60                 # 슬롯이 지난 뒤 이 시간 안에만 발행
MAX_PER_DAY = 2
SLOT_LABELS = {"morning": "오전", "evening": "오후"}


def _minutes_to_hhmm(value: int) -> str:
    return f"{value // 60:02d}:{value % 60:02d}"


def _rng(day: date) -> random.Random:
    # 날짜 + 블로그 id 로 씨앗을 만든다 — 같은 날짜면 모든 실행이 같은 시각을 계산한다.
    blog = (os.environ.get("NAVER_BLOG_ID") or "cryptobrothers").strip()
    return random.Random(f"claredex-naver-{blog}-{day.isoformat()}")


def daily_slots(day: date | None = None) -> list[dict]:
    """그 날짜의 두 슬롯(오전·오후). 같은 날짜에는 항상 같은 값."""
    day = day or config.now_kst().date()
    rng = _rng(day)
    morning = rng.randint(*MORNING_WINDOW)
    earliest_evening = max(EVENING_WINDOW[0], morning + MIN_GAP_MINUTES)
    if earliest_evening > EVENING_WINDOW[1]:     # 이론상 불가능하지만 안전하게
        earliest_evening = EVENING_WINDOW[1]
    evening = rng.randint(earliest_evening, EVENING_WINDOW[1])
    slots = []
    for slot_id, minutes in (("morning", morning), ("evening", evening)):
        at = datetime.combine(day, time(minutes // 60, minutes % 60), tzinfo=config.KST)
        slots.append({"id": slot_id, "label": SLOT_LABELS[slot_id],
                      "at": _minutes_to_hhmm(minutes), "at_iso": at.isoformat()})
    return slots


def _load_state() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_state(state: dict) -> None:
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def used_slots(day: date | None = None) -> list[str]:
    day = day or config.now_kst().date()
    state = _load_state()
    if str(state.get("date")) != day.isoformat():
        return []
    return [str(s) for s in (state.get("used") or [])]


def mark_used(slot_id: str, when: datetime | None = None) -> None:
    when = when or config.now_kst()
    day = when.date().isoformat()
    state = _load_state()
    used = [] if str(state.get("date")) != day else [str(s) for s in (state.get("used") or [])]
    if slot_id not in used:
        used.append(slot_id)
    _save_state({"date": day, "used": used, "last_slot": slot_id,
                 "last_published_at": config.iso_kst(when)})


def due_slot(now: datetime | None = None, slots: list[dict] | None = None) -> dict | None:
    """지금 발행해야 할 슬롯 — 없으면 None. 창을 벗어난 슬롯은 발행하지 않는다."""
    now = now or config.now_kst()
    slots = slots or daily_slots(now.date())
    used = set(used_slots(now.date()))
    if len(used) >= MAX_PER_DAY:
        return None
    for slot in slots:
        if slot["id"] in used:
            continue
        at = datetime.fromisoformat(slot["at_iso"])
        if at > now:
            continue
        if now - at > timedelta(minutes=SLOT_GRACE_MINUTES):
            continue
        return slot
    return None


def status(now: datetime | None = None) -> dict:
    """어드민·상태 파일에 남길 오늘의 슬롯 상황."""
    now = now or config.now_kst()
    slots = daily_slots(now.date())
    used = used_slots(now.date())
    nxt = next((s for s in slots if s["id"] not in used and datetime.fromisoformat(s["at_iso"]) > now), None)
    return {
        "date": now.date().isoformat(),
        "slots": slots,
        "used": used,
        "next": nxt,
        "max_per_day": MAX_PER_DAY,
        "timezone": "Asia/Seoul",
        "note": "날짜별 결정적 랜덤 2슬롯(오전 05:00~09:59 · 오후 15:00~20:59, 간격 6시간 이상).",
    }
