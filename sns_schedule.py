"""클레어덱스 SNS 발행 게이트 — 하루 랜덤 2슬롯 · 20시 마감 · 긴급속보 3채널 즉시.

왜 필요한가 (사용자 지적, 2026-12-04)
  · 12:02 에 `insights_collector`(청산·이더리움)와 `sns_autopilot`(공포탐욕 12)이 같은 순간에
    둘 다 나갔다 — 두 모듈이 서로의 쿨다운을 보지 않아 한 사이클에 두 건이 겹쳤다.
  · 저녁 8시가 넘어도 같은 지표가 다시 나갔다.
  · "완전 어제처럼 52000달러 떨어졌다라고 하면 그때 긴급속보로 텔레그램+쓰레드+인스타 릴스
    바로 진행하는거야" — 큰 급변은 슬롯·시간 제한과 무관하게 즉시 3채널.

규칙
  1) 일반 발행(텔레그램+쓰레드)은 09:00~20:00 KST 사이 **날짜별 랜덤 2슬롯**(최소 3시간 간격)에만.
     20:00 이후·09:00 이전에는 일반 발행을 하지 않는다.
  2) 한 슬롯은 한 건. 슬롯을 먼저 잡은 모듈이 발행하고, 같은 사이클의 다른 모듈은 쉰다.
  3) 같은 지표 키(공포탐욕·김프·청산·BTC/ETH 급등락 …)는 하루에 한 번만 — 두 모듈 합산.
  4) 긴급속보(BTC/ETH ±5% 이상, S등급 김프·공포탐욕, 긴급 키워드의 S급 속보)는 슬롯·시간과
     무관하게 즉시 텔레그램+쓰레드+인스타 릴스. 같은 이슈 키의 중복 발행은 그대로 막는다.

상태 파일 `data/sns_schedule.json`
  {"version": 1,
   "days": {"2026-12-04": {"slots": ["09:37", "15:12"],
                          "used": [{"at": …, "owner": "insights", "slot": 0, "kind": "general",
                                    "topic": "fng", "headline": …}]}},
   "last_breaking_at": …}

CLI
    python3 sns_schedule.py status
    python3 sns_schedule.py plan --date 2026-12-04
    python3 sns_schedule.py check
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Sequence

import config

SLOT_START_HOUR_DEFAULT = 9          # 09:00 부터 일반 발행 가능
SLOT_END_HOUR_DEFAULT = 20           # 20:00 부터는 일반 발행 없음
SLOTS_PER_DAY_DEFAULT = 2
MIN_GAP_HOURS_DEFAULT = 3.0
GRACE_MINUTES_DEFAULT = 60           # 슬롯 시각부터 이 시간 안에 집은 실행이 발행한다
BREAKING_MOVE_PCT_DEFAULT = 5.0      # BTC·ETH 전일 종가 대비 ±5% 이상이면 긴급속보
PUBLISH_COOLDOWN_HOURS_DEFAULT = 3.0 # 일반 발행 사이 최소 간격(어느 모듈이든)
DAYS_KEEP = 10
LOCK_STALE_SECONDS = 120

# 긴급속보로 볼 S급 속보 제목 키워드 — 거시·시장을 흔드는 사건만.
URGENT_POST_WORDS = (
    "급락", "급등", "폭락", "폭등", "서킷", "거래정지", "전쟁", "비상", "셧다운",
    "금리 인하", "금리인하", "금리 인상", "금리인상", "파산", "해킹", "디폴트",
    "circuit", "halt", "crash", "plunge", "soar", "bankrupt", "hack",
)

# 같은 지표 반복 차단 — 앞에서부터 먼저 맞는 키 하나를 쓴다(구체 지표 → 가격 순).
TOPIC_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("fng", ("공포탐욕", "공포탐욕지수", "fear&greed", "fear and greed", "fear_greed",
             "fear greed", "extreme fear", "extreme greed", "탐욕지수")),
    ("kimp", ("김프", "김치프리미엄", "김치 프리미엄", "kimchi premium", "역프리미엄")),
    ("liquidation", ("청산", "liquidat", "숏스퀴즈", "숏 스퀴즈", "강제청산", "숏커버")),
    ("stablecoin", ("스테이블코인", "stablecoin", "테더", "usdt", "usdc", "리저브", "reserve")),
    ("etf", ("etf", "상장지수", "블랙록", "blackrock")),
    ("macro", ("fomc", "연준", "금리", "cpi", "고용보고서", "비농업", "한국은행", "금융위",
               "기획재정부", "관세", "환율", "국채")),
    ("whale", ("고래", "whale", "기관", "institution")),
    ("eth_move", ("이더리움", "eth", "이더")),
    ("btc_move", ("비트코인", "btc", "비트")),
)


def _env_float(name: str, default: float) -> float:
    try:
        value = float(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _env_int(name: str, default: int) -> int:
    try:
        value = int(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def slot_start_hour() -> int:
    return _env_int("SNS_SLOT_START_HOUR", SLOT_START_HOUR_DEFAULT)


def slot_end_hour() -> int:
    return _env_int("SNS_SLOT_END_HOUR", SLOT_END_HOUR_DEFAULT)


def slots_per_day() -> int:
    return min(4, _env_int("SNS_SLOTS_PER_DAY", SLOTS_PER_DAY_DEFAULT))


def min_gap_hours() -> float:
    return _env_float("SNS_SLOT_MIN_GAP_HOURS", MIN_GAP_HOURS_DEFAULT)


def grace_minutes() -> int:
    return _env_int("SNS_SLOT_GRACE_MINUTES", GRACE_MINUTES_DEFAULT)


def breaking_move_pct() -> float:
    return _env_float("SNS_BREAKING_MOVE_PCT", BREAKING_MOVE_PCT_DEFAULT)


def publish_cooldown_hours() -> float:
    return _env_float("SNS_PUBLISH_COOLDOWN_HOURS", PUBLISH_COOLDOWN_HOURS_DEFAULT)


def log(message: str) -> None:
    print(f"[schedule] {message}", flush=True)


# ----------------------------------------------------------------------- 상태 파일
def state_path() -> Path:
    return Path(os.environ.get("SNS_SCHEDULE_STATE_FILE") or
                config.DATA_DIR / "sns_schedule.json")


def empty_state() -> dict:
    return {"version": 1, "days": {}, "last_breaking_at": None}


def load_state(path: str | Path | None = None) -> dict:
    target = Path(path) if path else state_path()
    state = empty_state()
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                state.update(raw)
        except (OSError, json.JSONDecodeError):
            pass
    if not isinstance(state.get("days"), dict):
        state["days"] = {}
    for key, plan in list(state["days"].items()):
        if not isinstance(plan, dict):
            state["days"].pop(key, None)
            continue
        if not isinstance(plan.get("slots"), list):
            plan["slots"] = []
        if not isinstance(plan.get("used"), list):
            plan["used"] = []
    return state


def save_state(state: dict, path: str | Path | None = None) -> Path:
    target = Path(path) if path else state_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    days = state.get("days") or {}
    for old in sorted(days)[:-DAYS_KEEP]:
        days.pop(old, None)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target


@contextmanager
def _lock(path: Path) -> Iterator[bool]:
    """읽고-고치고-쓰기 사이에 다른 실행이 끼어들지 않게 하는 짧은 파일 잠금."""
    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    acquired = False
    for _ in range(3):
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(str(os.getpid()))
            acquired = True
            break
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
            except OSError:
                age = 0
            if age > LOCK_STALE_SECONDS:
                try:
                    lock_path.unlink()
                except OSError:
                    pass
                continue
            time.sleep(0.05)
    try:
        yield acquired
    finally:
        if acquired:
            try:
                lock_path.unlink()
            except OSError:
                pass


def _mutate(path: str | Path | None = None) -> tuple[dict, Path]:
    """잠금 안에서 다시 읽은 상태를 돌려준다(호출자가 고친 뒤 save_state)."""
    target = Path(path) if path else state_path()
    return load_state(target), target


# ------------------------------------------------------------------------ 하루 계획
def _hhmm(minutes_of_day: int) -> str:
    minutes_of_day = max(0, min(24 * 60 - 1, int(minutes_of_day)))
    return f"{minutes_of_day // 60:02d}:{minutes_of_day % 60:02d}"


def random_slots(day: date, *, rng: random.Random | None = None,
                 count: int | None = None, start_hour: int | None = None,
                 end_hour: int | None = None, gap_hours: float | None = None) -> list[str]:
    """09:00~20:00 사이 서로 3시간 이상 떨어진 랜덤 시각 2개(분 단위)."""
    rng = rng or random.Random(f"{day.isoformat()}|{os.getpid()}|{time.time()}")
    count = max(1, min(4, count if count is not None else slots_per_day()))
    start = (start_hour if start_hour is not None else slot_start_hour()) * 60
    end = (end_hour if end_hour is not None else slot_end_hour()) * 60
    gap = int(round((gap_hours if gap_hours is not None else min_gap_hours()) * 60))
    if end - start < gap * (count - 1) + 1:      # 창이 너무 좁으면 간격을 줄여 균등 배치
        gap = max(1, (end - start) // max(1, count))
    picks: list[int] = []
    for index in range(count):
        low = start if not picks else picks[-1] + gap
        high = end - gap * (count - index - 1)
        if high <= low:
            high = min(end, low + 1)
        picks.append(rng.randint(low, max(low, high - 1)))
    return [_hhmm(value) for value in sorted(picks)]


def day_plan(day: date, *, state: dict | None = None, path: str | Path | None = None,
             rng: random.Random | None = None, now: datetime | None = None) -> dict:
    """그날의 슬롯 계획 — 없으면 만들어 저장한다(같은 날 다시 불러도 같은 시각).

    `now` 를 주면 오래된 슬롯 예약(발행 전에 프로세스가 죽은 경우)을 풀어 준다 —
    그대로 두면 그 슬롯이 하루 종일 잠긴다.
    """
    target = Path(path) if path else state_path()
    state = state if state is not None else load_state(target)
    key = day.isoformat()
    plan = state["days"].get(key)
    if not isinstance(plan, dict) or not plan.get("slots"):
        plan = {"slots": random_slots(day, rng=rng), "used": []}
        state["days"][key] = plan
        try:
            save_state(state, target)
        except OSError as exc:  # 저장에 실패해도 이번 실행은 계획대로 쓴다
            log(f"슬롯 계획 저장 실패: {exc}")
    plan.setdefault("used", [])
    if now is not None and plan.get("used"):
        max_age = timedelta(minutes=max(30, grace_minutes() * 2))
        kept: list[dict] = []
        for entry in plan["used"]:
            if isinstance(entry, dict) and entry.get("reserved"):
                try:
                    stamp = config.parse_kst(str(entry.get("at")))
                except Exception:  # noqa: BLE001
                    continue
                if now - stamp > max_age:
                    log(f"오래된 슬롯 예약 해제: {entry.get('at')} ({entry.get('owner')})")
                    continue
            kept.append(entry)
        plan["used"] = kept
    return plan


def slot_datetime(day: date, hhmm: str) -> datetime:
    hour, minute = (int(part) for part in str(hhmm).split(":")[:2])
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=config.KST)


def slot_is_used(plan: dict, index: int) -> bool:
    for entry in plan.get("used") or []:
        if not isinstance(entry, dict):
            continue
        try:
            slot = int(entry.get("slot"))
        except (TypeError, ValueError):
            continue          # 긴급속보 기록은 슬롯이 없다
        if slot == index:
            return True
    return False


def active_slot(plan: dict, now: datetime) -> dict | None:
    """지금 열려 있는(아직 안 쓴) 슬롯 — 슬롯 시각 + 유예 시간 안."""
    grace = timedelta(minutes=grace_minutes())
    for index, hhmm in enumerate(plan.get("slots") or []):
        try:
            at = slot_datetime(now.date(), hhmm)
        except (TypeError, ValueError):
            continue
        if at - timedelta(minutes=1) <= now <= at + grace and not slot_is_used(plan, index):
            return {"index": index, "at": config.iso_kst(at), "hhmm": hhmm,
                    "until": config.iso_kst(at + grace)}
    return None


def next_slot(plan: dict, now: datetime) -> datetime | None:
    for index, hhmm in enumerate(plan.get("slots") or []):
        if slot_is_used(plan, index):
            continue
        try:
            at = slot_datetime(now.date(), hhmm)
        except (TypeError, ValueError):
            continue
        if at + timedelta(minutes=grace_minutes()) >= now:
            return at
    return None


def used_today(plan: dict) -> list[dict]:
    return [entry for entry in plan.get("used") or [] if isinstance(entry, dict)]


def general_count(plan: dict) -> int:
    """오늘 실제로 나간 일반 발행 수(예약만 잡아 둔 슬롯은 세지 않는다)."""
    return sum(1 for entry in used_today(plan)
               if entry.get("kind") == "general" and not entry.get("reserved"))


def topics_today(plan: dict) -> list[str]:
    keys: list[str] = []
    for entry in used_today(plan):
        topic = str(entry.get("topic") or "")
        if topic and topic not in keys:
            keys.append(topic)
    return keys


# ------------------------------------------------------------------- 지표 주제 분류
def topic_of(*texts: Any) -> str:
    """글·이슈 문구 → 지표 키. 같은 키는 하루에 한 번만 발행한다."""
    blob = " ".join(str(text or "") for text in texts).lower()
    blob = re.sub(r"\s+", " ", blob)
    if not blob.strip():
        return ""
    for key, words in TOPIC_RULES:
        if any(word.lower() in blob for word in words):
            return key
    return ""


def topic_used(now: datetime | None = None, topic: str = "",
               path: str | Path | None = None) -> bool:
    if not topic:
        return False
    now = now or config.now_kst()
    plan = load_state(path)["days"].get(now.date().isoformat()) or {}
    return topic in topics_today(plan)


# ---------------------------------------------------------------- 최근 발행 시각
def _module_last_publish(now: datetime) -> datetime | None:
    """게이트 도입 전에 나간 발행도 쿨다운에 포함한다(두 모듈 상태 파일)."""
    stamps: list[datetime] = []
    autopilot_path = Path(os.environ.get("SNS_AUTOPILOT_STATE_FILE") or
                          config.DATA_DIR / "sns_autopilot_state.json")
    insights_path = Path(os.environ.get("INSIGHTS_SEEN_FILE") or
                         config.DATA_DIR / "insights_seen.json")
    for path, key in ((autopilot_path, "last_post_at"), (insights_path, "last_publish")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        value = raw.get(key) if isinstance(raw, dict) else None
        if not value:
            continue
        try:
            stamps.append(config.parse_kst(str(value)))
        except Exception:  # noqa: BLE001
            continue
    return max(stamps) if stamps else None


def last_publish_at(now: datetime | None = None, path: str | Path | None = None) -> datetime | None:
    now = now or config.now_kst()
    state = load_state(path)
    stamps: list[datetime] = []
    for plan in (state.get("days") or {}).values():
        for entry in plan.get("used") or []:
            if not isinstance(entry, dict) or entry.get("reserved"):
                continue
            try:
                stamps.append(config.parse_kst(str(entry.get("at"))))
            except Exception:  # noqa: BLE001
                continue
    module_stamp = _module_last_publish(now)
    if module_stamp is not None:
        stamps.append(module_stamp)
    return max(stamps) if stamps else None


def cooldown_left(now: datetime, path: str | Path | None = None,
                  hours: float | None = None) -> int:
    last = last_publish_at(now, path)
    if last is None:
        return 0
    window = timedelta(hours=publish_cooldown_hours() if hours is None else hours)
    return max(0, int(((last + window) - now).total_seconds()))


# ------------------------------------------------------------------ 긴급속보 판정
def _signal_topic(signal: dict) -> str:
    rule = signal.get("rule") or {}
    if rule.get("kind") == "price":
        return "eth_move" if str(rule.get("symbol", "")).upper() == "ETH" else "btc_move"
    if rule.get("kind") == "kimp":
        return "kimp"
    return "fng"


def breaking_signal(market: dict | None, posts: Sequence[dict] | None = None,
                    now: datetime | None = None,
                    move_pct: float | None = None) -> dict | None:
    """지금 긴급속보로 내보낼 만한 사건 하나 — 없으면 None.

    우선순위: BTC/ETH ±5% 급변 → S등급 시장 급변(김프·공포탐욕) → 긴급 키워드의 S급 속보.
    """
    now = now or config.now_kst()
    move = breaking_move_pct() if move_pct is None else float(move_pct)
    market = market or {}
    items = {str(i.get("key")): i for i in market.get("items") or [] if isinstance(i, dict)}
    for key, symbol, move_word in (("btc_krw", "BTC", "btc_move"), ("eth_krw", "ETH", "eth_move")):
        item = items.get(key)
        if not item:
            continue
        delta = item.get("delta")
        if isinstance(delta, bool) or not isinstance(delta, (int, float)):
            continue
        if abs(float(delta)) >= move:
            direction = "급락" if float(delta) < 0 else "급등"
            return {
                "kind": "price", "importance": "S", "topic": move_word,
                "rule_id": f"{move_word}_breaking",
                "key": f"breaking:{move_word}:{now.date().isoformat()}",
                "headline": f"{symbol} {abs(float(delta)):.2f}% {direction}",
                "observed": float(delta), "at": config.iso_kst(now), "item": item,
            }
    try:
        import content

        for signal in content.market_shock_signals(market):
            rule = signal.get("rule") or {}
            observed = float(signal.get("observed") or 0.0)
            if content.shock_importance(rule, observed) != "S":
                continue
            # 가격 ±3% A급·하루 한 번 갱신되는 공포탐욕은 긴급속보가 아니다(슬롯에서 다룬다).
            if rule.get("kind") in ("price", "fng"):
                continue
            topic = _signal_topic(signal)
            headline = f"김프 {observed:+.2f}% — 긴급속보"
            return {"kind": "shock", "importance": "S", "topic": topic,
                    "rule_id": rule.get("id"), "key": f"breaking:{topic}:{now.date().isoformat()}",
                    "headline": headline, "observed": observed,
                    "at": config.iso_kst(now), "item": signal.get("item") or {}}
    except Exception as exc:  # noqa: BLE001 — 판정 실패해도 일반 발행은 계속
        log(f"급변 판정 실패: {exc}")
    for post in posts or []:
        if str(post.get("importance") or "").upper() != "S":
            continue
        title = str(post.get("title") or "")
        if str(post.get("topic") or "") == "market-shock":
            continue                      # 급변 글은 위 신호가 이미 다룬다
        if not any(word.lower() in title.lower() for word in URGENT_POST_WORDS):
            continue
        try:
            stamp = config.parse_kst(str(post.get("published_at") or post.get("verified_at") or ""))
        except Exception:  # noqa: BLE001
            continue
        if (now - stamp) > timedelta(minutes=25) or (now - stamp) < timedelta(minutes=-10):
            continue
        topic = topic_of(title)
        return {"kind": "post", "importance": "S", "topic": topic,
                "key": f"breaking:post:{post.get('source_hash') or post.get('id')}",
                "headline": title[:70], "observed": None, "at": config.iso_kst(stamp),
                "item": post}
    return None


# ------------------------------------------------------------------------- 게이트
def evaluate(now: datetime | None = None, market: dict | None = None,
             posts: Sequence[dict] | None = None, path: str | Path | None = None,
             *, breaking: bool = True) -> dict:
    """지금 무엇을 발행할 수 있는지 — 상태는 바꾸지 않는다."""
    now = now or config.now_kst()
    target = Path(path) if path else state_path()
    state = load_state(target)
    plan = day_plan(now.date(), state=state, path=target, now=now)
    limit = slots_per_day()
    count = general_count(plan)
    cooldown = cooldown_left(now, target)
    slot = active_slot(plan, now)
    upcoming = next_slot(plan, now)
    base = {
        "ok": True, "now": config.iso_kst(now), "date": now.date().isoformat(),
        "state_file": str(target),
        "slots": list(plan.get("slots") or []),
        "slots_detail": [{"index": i, "at": config.iso_kst(slot_datetime(now.date(), hhmm)),
                          "used": slot_is_used(plan, i)}
                         for i, hhmm in enumerate(plan.get("slots") or [])],
        "used": used_today(plan),
        "count": count, "limit": limit,
        "cooldown_left_s": cooldown,
        "topic_used": topics_today(plan),
        "slot": slot,
        "next_slot_at": config.iso_kst(upcoming) if upcoming else None,
        "window": {"start_hour": slot_start_hour(), "end_hour": slot_end_hour(),
                   "grace_minutes": grace_minutes()},
        "mode": "wait", "reason": "", "summary": "", "breaking": None,
    }

    if breaking:
        signal = breaking_signal(market, posts, now)
        if signal is not None:
            if signal.get("topic") and signal["topic"] in topics_today(plan):
                base.update({"reason": "repeat_topic",
                             "summary": f"긴급속보 후보 {signal['headline']} — 오늘 같은 지표를 이미 발행"})
                return base
            base.update({"mode": "breaking", "reason": "breaking_signal",
                         "breaking": signal,
                         "summary": f"긴급속보 {signal['headline']} — 텔레그램·쓰레드·릴스 즉시"})
            log(base["summary"])
            return base

    hour = now.hour
    if hour >= slot_end_hour():
        base.update({"reason": "after_hours",
                     "summary": f"{slot_end_hour()}:00 이후 — 일반 발행하지 않는다"
                                + (" · 내일 첫 슬롯" if upcoming is None else "")})
        return base
    if hour < slot_start_hour():
        base.update({"reason": "before_hours",
                     "summary": f"{slot_start_hour()}:00 이전 — 일반 발행은 슬롯 시각부터"})
        return base
    if count >= limit:
        base.update({"reason": "daily_limit",
                     "summary": f"오늘 일반 발행 {count}/{limit}건 — 더 올리지 않는다"})
        return base
    if cooldown > 0:
        base.update({"reason": "cooldown",
                     "summary": f"쿨다운 {cooldown // 60}분 남음"
                                f" (두 모듈 합산 최소 {publish_cooldown_hours():g}시간 간격)"})
        return base
    if slot is None:
        base.update({"reason": "no_slot",
                     "summary": ("슬롯 대기" + (f" · 다음 {base['next_slot_at'][11:16]}" if upcoming else
                                                " · 오늘 슬롯 없음"))})
        return base
    base.update({"mode": "general", "reason": "slot_open",
                 "summary": f"슬롯 {slot['hhmm']} 열림 — 오늘 {count + 1}/{limit}건"})
    return base


# ------------------------------------------------------------------ 기록·중복 방지
def claim(now: datetime | None = None, owner: str = "", path: str | Path | None = None,
          kind: str = "general") -> dict:
    """열린 슬롯 하나를 이 실행 앞으로 예약한다(같은 슬롯을 두 실행이 쓰지 않게).

    예약은 발행 전에 원장에 먼저 남긴다 — 크론이 겹쳐 두 실행이 같은 슬롯을 동시에
    잡는 일을 막고, 발행에 실패하면 `release()` 로 되돌린다.
    """
    now = now or config.now_kst()
    target = Path(path) if path else state_path()
    if kind == "breaking":
        return {"ok": True, "slot": None, "reason": "breaking"}
    with _lock(target):
        state, target = _mutate(target)
        plan = day_plan(now.date(), state=state, path=target, now=now)
        slot = active_slot(plan, now)
        if slot is None:
            return {"ok": False, "slot": None, "reason": "no_slot",
                    "detail": "지금 열려 있는 슬롯이 없습니다"}
        plan.setdefault("used", []).append({
            "at": config.iso_kst(now), "owner": owner or "", "kind": kind,
            "slot": slot["index"], "topic": "", "headline": "", "channels": {},
            "reserved": True,
        })
        save_state(state, target)
        return {"ok": True, "slot": slot["index"], "hhmm": slot["hhmm"], "at": slot["at"]}


def record(now: datetime | None = None, *, owner: str = "", kind: str = "general",
           slot: int | None = None, topic: str = "", headline: str = "",
           channels: dict | None = None, path: str | Path | None = None) -> dict:
    """발행 1건을 게이트 원장에 남긴다 — 슬롯 사용·지표 키·쿨다운의 근거."""
    now = now or config.now_kst()
    target = Path(path) if path else state_path()
    with _lock(target):
        state, target = _mutate(target)
        plan = day_plan(now.date(), state=state, path=target, now=now)
        # 같은 실행이 잡아 둔 예약은 실제 발행 기록으로 바꾼다(한 슬롯 = 한 건).
        plan["used"] = [item for item in plan.get("used") or []
                        if not (isinstance(item, dict) and item.get("reserved")
                                and (item.get("owner") == (owner or "") or item.get("slot") == slot))]
        entry = {"at": config.iso_kst(now), "owner": owner or "", "kind": kind,
                 "slot": slot, "topic": topic or "", "headline": str(headline or "")[:120],
                 "channels": {k: str(v) for k, v in (channels or {}).items()}}
        plan.setdefault("used", []).append(entry)
        if kind == "breaking":
            state["last_breaking_at"] = entry["at"]
        save_state(state, target)
    log(f"발행 기록: {kind} · {headline or topic or '-'} · {', '.join(entry['channels'].values())}")
    return entry


def release(now: datetime | None = None, *, owner: str = "", path: str | Path | None = None) -> None:
    """발행에 실패했으면 슬롯을 다시 연다(같은 유예 시간 안의 다음 실행이 재시도)."""
    now = now or config.now_kst()
    target = Path(path) if path else state_path()
    with _lock(target):
        state, target = _mutate(target)
        plan = state["days"].get(now.date().isoformat())
        if not plan:
            return
        kept = [entry for entry in plan.get("used") or []
                if not (isinstance(entry, dict) and entry.get("reserved")
                        and entry.get("owner") == owner)]
        if len(kept) != len(plan.get("used") or []):
            plan["used"] = kept
            save_state(state, target)


def topic_blocked(topic: str, now: datetime | None = None,
                  path: str | Path | None = None) -> bool:
    return topic_used(now, topic, path)


# ------------------------------------------------------------------ 한 사이클 실행
def _channel_statuses(channels: dict | None) -> dict:
    """채널 결과를 상태 문자열로 폈다운한다({'status': 'published'} 또는 'published')."""
    out: dict[str, str] = {}
    for name, value in (channels or {}).items():
        if isinstance(value, dict):
            out[str(name)] = str(value.get("status") or "")
        else:
            out[str(name)] = str(value or "")
    return out


def run_cycle(*, market: dict | None = None, posts: Sequence[dict] | None = None,
              now: datetime | None = None, path: str | Path | None = None,
              insights: bool | None = None, autopilot: bool | None = None) -> dict:
    """collector 가 부르는 단일 진입점 — 두 모듈을 게이트 아래에서 한 번만 발행한다.

    · 긴급속보: 인사이트는 건너뛰고 autopilot 이 텔레그램+쓰레드+릴스를 즉시 올린다.
    · 일반 슬롯: 슬롯을 하나 잡고 인사이트가 먼저 시도, 못 올리면 autopilot 이 이어받는다.
    · 그 밖(20시 이후·슬롯 밖·쿨다운·상한): 아무것도 올리지 않는다.
    어떤 실패도 예외로 올리지 않는다 — 수집을 멈추지 않는다.
    """
    now = now or config.now_kst()
    target = Path(path) if path else state_path()
    result: dict[str, Any] = {"ok": True, "published": False, "mode": "", "summary": "",
                              "insights": None, "autopilot": None, "gate": None}
    try:
        gate = evaluate(now=now, market=market, posts=posts, path=target)
        result["gate"] = gate
        result["mode"] = gate["mode"]
        result["summary"] = gate["summary"]
        insights_on = (str(os.environ.get("SNS_INSIGHTS_ENABLED", "1")).strip().lower()
                       not in ("0", "false", "no", "off")) if insights is None else bool(insights)
        autopilot_on = (str(os.environ.get("SNS_AUTOPILOT_ENABLED", "1")).strip().lower()
                        not in ("0", "false", "no", "off")) if autopilot is None else bool(autopilot)

        if gate["mode"] == "breaking":
            if not autopilot_on:
                result["summary"] = "긴급속보 감지 — autopilot 이 꺼져 있어 발행하지 않는다"
                return result
            signal = gate.get("breaking") or {}
            auto = _run_autopilot(now=now, market=market, posts=posts, breaking=True,
                                  gate=gate, path=target)
            result["autopilot"] = auto
            if auto.get("posted"):
                record(now, owner="autopilot", kind="breaking", topic=signal.get("topic") or "",
                       headline=str((auto.get("issue") or {}).get("headline") or signal.get("headline") or ""),
                       channels=_channel_statuses(auto.get("channels")), path=target)
                result["published"] = True
                result["summary"] = f"긴급속보 발행 · {auto.get('summary', '')}"
            else:
                result["summary"] = (f"긴급속보 감지 — {auto.get('summary') or auto.get('reason')}")
            return result

        if gate["mode"] != "general":
            return result

        claimed = claim(now, owner="insights", path=target)
        if not claimed.get("ok"):
            result["summary"] = claimed.get("detail") or "슬롯을 잡지 못했습니다"
            return result
        slot_index = claimed.get("slot")

        insight_result = None
        if insights_on:
            insight_result = _run_insights(now=now, market=market, gate=gate, path=target)
            result["insights"] = insight_result
            if insight_result.get("published"):
                topic = topic_of(insight_result.get("texts", {}).get("title") or "")
                channels = _channel_statuses(insight_result.get("channels"))
                # 같은 슬롯의 릴스 — 인사이트가 글을 가져가도 인스타 영상은 이어서 올린다.
                if autopilot_on:
                    reel = _run_autopilot(now=now, market=market, posts=posts, breaking=False,
                                          gate=gate, path=target, reels_only=True,
                                          insight=insight_result.get("prepared"))
                    result["autopilot"] = reel
                    for name, status in _channel_statuses(reel.get("channels")).items():
                        if status:
                            channels[name] = status
                record(now, owner="insights", kind="general", slot=slot_index, topic=topic,
                       headline=str((insight_result.get("texts") or {}).get("title") or ""),
                       channels=channels, path=target)
                result.update({"published": True,
                               "summary": f"슬롯 {claimed.get('hhmm')} · 인사이트 발행 · "
                                          f"{insight_result.get('summary') or ''}"})
                return result

        if not autopilot_on:
            release(now, owner="insights", path=target)
            result["summary"] = (f"슬롯 {claimed.get('hhmm')} · 인사이트만 켜져 있고 새 소식 없음"
                                 if insights_on else "SNS 발행 모듈이 모두 꺼져 있습니다")
            return result

        auto = _run_autopilot(now=now, market=market, posts=posts, breaking=False,
                              gate={**gate, "slot": {"index": slot_index,
                                                     "hhmm": claimed.get("hhmm")}}, path=target)
        result["autopilot"] = auto
        if auto.get("posted"):
            issue = auto.get("issue") or {}
            record(now, owner="autopilot", kind="general", slot=slot_index,
                   topic=topic_of(issue.get("headline"), issue.get("title")),
                   headline=str(issue.get("headline") or ""),
                   channels=_channel_statuses(auto.get("channels")), path=target)
            result.update({"published": True,
                           "summary": f"슬롯 {claimed.get('hhmm')} · {auto.get('summary', '')}"})
        else:
            release(now, owner="insights", path=target)
            result["summary"] = (f"슬롯 {claimed.get('hhmm')} · 새 소식 없음 · "
                                 f"{auto.get('summary') or auto.get('reason') or ''}")
        return result
    except Exception as exc:  # noqa: BLE001 — 게이트 실패가 수집을 멈추지 않게
        log(f"발행 사이클 예외: {exc}")
        result.update({"ok": False, "summary": f"예외로 중단: {exc}"})
        return result


def _run_insights(*, now: datetime, market: dict | None, gate: dict, path: Path) -> dict:
    try:
        import insights_collector

        return insights_collector.check_and_publish(market=market, now=now, gate=gate)
    except Exception as exc:  # noqa: BLE001
        log(f"인사이트 발행 실패: {exc}")
        return {"ok": False, "published": False, "reason": "exception", "summary": str(exc)}


def _run_autopilot(*, now: datetime, market: dict | None, posts: Sequence[dict] | None,
                   breaking: bool, gate: dict, path: Path, **extra) -> dict:
    try:
        import sns_autopilot

        return sns_autopilot.run(posts=posts, market=market, now=now, breaking=breaking,
                                 gate=gate, **extra)
    except Exception as exc:  # noqa: BLE001
        log(f"오토파일럿 발행 실패: {exc}")
        return {"ok": False, "posted": False, "reason": "exception", "summary": str(exc)}


# -------------------------------------------------------------------------- 상태
def status(now: datetime | None = None, path: str | Path | None = None) -> dict:
    now = now or config.now_kst()
    gate = evaluate(now=now, path=path, breaking=False)
    return {
        "ok": True, "now": gate["now"], "date": gate["date"],
        "slots": gate["slots_detail"], "used": gate["used"],
        "count": gate["count"], "limit": gate["limit"],
        "cooldown_left_s": gate["cooldown_left_s"],
        "cooldown_hours": publish_cooldown_hours(),
        "topics": gate["topic_used"],
        "window": gate["window"],
        "next_slot_at": gate["next_slot_at"],
        "mode": gate["mode"], "reason": gate["reason"], "summary": gate["summary"],
        "state_file": str(Path(path) if path else state_path()),
    }


def _print_status(info: dict) -> None:
    window = info["window"]
    print(f"오늘({info['date']}) 일반 발행 {info['count']}/{info['limit']}건 · "
          f"창 {window['start_hour']:02d}:00~{window['end_hour']:02d}:00 "
          f"(유예 {window['grace_minutes']}분)")
    for slot in info["slots"]:
        mark = "사용" if slot["used"] else "대기"
        print(f"  슬롯 {slot['index'] + 1}: {slot['at'][11:16]} {mark}")
    if info["topics"]:
        print("오늘 쓴 지표: " + ", ".join(info["topics"]))
    if info["cooldown_left_s"]:
        print(f"쿨다운: {info['cooldown_left_s'] // 60}분")
    print(f"판정: {info['mode']} · {info['reason']} — {info['summary']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="클레어덱스 SNS 발행 게이트 (랜덤 2슬롯·20시 마감)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("status", help="오늘 슬롯·발행 횟수·판정")
    plan_parser = sub.add_parser("plan", help="날짜별 슬롯 계획 생성/확인")
    plan_parser.add_argument("--date", default=None, help="YYYY-MM-DD (기본: 오늘)")
    sub.add_parser("check", help="지금 발행 가능한지")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    command = args.command or "status"
    if command == "plan":
        day = date.fromisoformat(args.date) if getattr(args, "date", None) else config.now_kst().date()
        plan = day_plan(day)
        payload = {"date": day.isoformat(), "slots": plan["slots"], "used": plan.get("used") or []}
    else:
        payload = status()
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        if command == "plan":
            print(f"{payload['date']} 슬롯: " + ", ".join(payload["slots"]))
        else:
            _print_status(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
