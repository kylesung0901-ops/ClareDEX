"""클레어덱스 SNS 발행 게이트 — **긴급속보만** 내보낸다.

사용자 지시(2026-12-04 17:48)
  "개 의미가 없어 / 완전 급속보일때만 올리는것이고" — 일반 글·랜덤 슬롯 발행은 없앤다.
  온체인 인사이트(`insights_collector`)도 SNS 에 올리지 않는다.
  같은 지표·같은 사건은 하루에 한 번, 급속보끼리도 최소 간격을 둔다.

규칙
  1) 긴급속보 한 종류만 나간다 — BTC/ETH 24시간 ±5% 급변, 김프 ±(5%/-2%) 급변,
     S등급 긴급 키워드 속보(금리·전쟁·서킷·해킹 등).
  2) 나가는 곳은 텔레그램 + 쓰레드 + 인스타그램 릴스 세 채널 동시.
  3) 같은 지표 키(btc_move·eth_move·kimp·macro)는 하루 한 번 — 아무리 더 움직여도 반복하지 않는다.
  4) 급속보 사이 최소 간격(`SNS_BREAKING_MIN_GAP_MIN`, 기본 30분).
  5) 본문에 홈페이지 주소·해시태그·브랜드 홍보를 넣지 않는다(`sns_breaking.build_copy`).

상태 파일 `data/sns_schedule.json`
  {"version": 2,
   "days": {"2026-12-04": {"used": [{"at": …, "owner": "autopilot", "kind": "breaking",
                                     "topic": "btc_move", "headline": …, "channels": {…}}]}},
   "last_breaking_at": …}

CLI
    python3 sns_schedule.py status
    python3 sns_schedule.py check        # 지금 급속보인지(발행 없음)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Sequence

import config
import sns_breaking

DAYS_KEEP = 10
LOCK_STALE_SECONDS = 120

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


def min_gap_minutes() -> int:
    return sns_breaking.min_gap_minutes()


def log(message: str) -> None:
    print(f"[schedule] {message}", flush=True)


# ----------------------------------------------------------------------- 상태 파일
def state_path() -> Path:
    return Path(os.environ.get("SNS_SCHEDULE_STATE_FILE") or
                config.DATA_DIR / "sns_schedule.json")


def empty_state() -> dict:
    return {"version": 2, "days": {}, "last_breaking_at": None}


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
        if not isinstance(plan.get("used"), list):
            plan["used"] = []
        plan.pop("slots", None)          # 예전 랜덤 슬롯 기록은 더 쓰지 않는다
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


def used_today(plan: dict) -> list[dict]:
    return [entry for entry in plan.get("used") or [] if isinstance(entry, dict)]


def topics_today(plan: dict) -> list[str]:
    keys: list[str] = []
    for entry in used_today(plan):
        topic = str(entry.get("topic") or "")
        if topic and topic not in keys:
            keys.append(topic)
    return keys


def topic_used(now: datetime | None = None, topic: str = "",
               path: str | Path | None = None) -> bool:
    if not topic:
        return False
    now = now or config.now_kst()
    plan = load_state(path)["days"].get(now.date().isoformat()) or {}
    return topic in topics_today(plan)


# ------------------------------------------------ 릴스 전용 최대이슈 (2026-12-14)
# ±5% 급변이 없는 날에도 하루 한 편은 올린다 — 같은 날 같은 이슈로 두 번 올리지 않는 게이트.
def reels_issue_keys(now: datetime | None = None, path: str | Path | None = None) -> list[str]:
    """오늘 '릴스 전용 최대이슈'로 이미 쓴 사건 key 목록."""
    now = now or config.now_kst()
    plan = load_state(path)["days"].get(now.date().isoformat()) or {}
    keys: list[str] = []
    for entry in used_today(plan):
        if str(entry.get("kind") or "") != "reels_issue":
            continue
        key = str(entry.get("key") or "")
        if key and key not in keys:
            keys.append(key)
    return keys


def reels_issue_used(now: datetime | None = None, path: str | Path | None = None,
                     key: str = "") -> bool:
    """그 이슈를 오늘 이미 릴스로 썼는가 — key 가 비면 오늘 한 편이라도 썼는지만 본다."""
    used = reels_issue_keys(now, path)
    return bool(used) if not key else key in used


def mark_reels_issue(now: datetime | None = None, *, key: str = "", headline: str = "",
                     topic: str = "", channels: dict | None = None,
                     path: str | Path | None = None) -> dict:
    """릴스 전용 최대이슈 발행을 게이트 원장에 남긴다(하루 중복 방지)."""
    return record(now, owner="autopilot", kind="reels_issue", topic=topic or "reels_issue",
                  headline=headline, channels=channels or {"instagram": "published"},
                  key=key, path=path)


def last_publish_at(now: datetime | None = None, path: str | Path | None = None) -> datetime | None:
    now = now or config.now_kst()
    state = load_state(path)
    stamps: list[datetime] = []
    for plan in (state.get("days") or {}).values():
        for entry in plan.get("used") or []:
            if not isinstance(entry, dict):
                continue
            # 릴스 전용 최대이슈는 급속보가 아니다 — 급속보 최소 간격을 잡아먹지 않는다.
            if str(entry.get("kind") or "") == "reels_issue":
                continue
            try:
                stamps.append(config.parse_kst(str(entry.get("at"))))
            except Exception:  # noqa: BLE001
                continue
    try:
        if state.get("last_breaking_at"):
            stamps.append(config.parse_kst(str(state["last_breaking_at"])))
    except Exception:  # noqa: BLE001
        pass
    return max(stamps) if stamps else None


def gap_left(now: datetime, path: str | Path | None = None,
             minutes: int | None = None) -> int:
    last = last_publish_at(now, path)
    if last is None:
        return 0
    window = timedelta(minutes=min_gap_minutes() if minutes is None else minutes)
    return max(0, int(((last + window) - now).total_seconds()))


# ------------------------------------------------------------------ 긴급속보 판정
def breaking_signal(market: dict | None, posts: Sequence[dict] | None = None,
                    now: datetime | None = None, move_pct: float | None = None) -> dict | None:
    """지금 급속보로 내보낼 만한 사건 하나 — 없으면 None (`sns_breaking.detect`)."""
    return sns_breaking.detect(market, posts, now, move=move_pct)


# ------------------------------------------------------------------------- 게이트
def evaluate(now: datetime | None = None, market: dict | None = None,
             posts: Sequence[dict] | None = None, path: str | Path | None = None,
             *, breaking: bool = True) -> dict:
    """지금 무엇을 발행할 수 있는지 — 상태는 바꾸지 않는다. 일반 발행 모드는 없다."""
    now = now or config.now_kst()
    target = Path(path) if path else state_path()
    plan = load_state(target)["days"].get(now.date().isoformat()) or {}
    base = {
        "ok": True, "now": config.iso_kst(now), "date": now.date().isoformat(),
        "state_file": str(target), "used": used_today(plan),
        "topic_used": topics_today(plan), "last_publish_at": None,
        "min_gap_minutes": min_gap_minutes(), "gap_left_s": 0,
        "mode": "idle", "reason": "", "summary": "", "breaking": None,
    }
    last = last_publish_at(now, target)
    base["last_publish_at"] = config.iso_kst(last) if last else None
    base["gap_left_s"] = gap_left(now, target)
    if not breaking:
        base.update({"reason": "breaking_only",
                     "summary": "급속보 전용 — 일반 발행은 하지 않는다"})
        return base

    signal = breaking_signal(market, posts, now)
    if signal is None:
        base.update({"reason": "no_breaking_signal",
                     "summary": "급속보 아님 — 아무것도 올리지 않는다"})
        return base
    topic = str(signal.get("topic") or "")
    if topic and topic in topics_today(plan):
        base.update({"reason": "repeat_topic",
                     "summary": f"급속보 후보 {signal['headline']} — 오늘 같은 지표를 이미 발행"})
        return base
    if base["gap_left_s"] > 0:
        base.update({"reason": "gap",
                     "summary": (f"급속보 {signal['headline']} — 직전 발행에서 "
                                 f"{base['gap_left_s'] // 60}분 남음(최소 {min_gap_minutes()}분 간격)")})
        return base
    base.update({"mode": "breaking", "reason": "breaking_signal", "breaking": signal,
                 "summary": f"급속보 {signal['headline']} — 텔레그램·쓰레드·릴스 즉시"})
    log(base["summary"])
    return base


# ------------------------------------------------------------------ 기록·중복 방지
def record(now: datetime | None = None, *, owner: str = "", kind: str = "breaking",
           topic: str = "", headline: str = "", channels: dict | None = None,
           key: str = "", path: str | Path | None = None) -> dict:
    """발행 1건을 게이트 원장에 남긴다 — 지표 키·최소 간격의 근거."""
    now = now or config.now_kst()
    target = Path(path) if path else state_path()
    with _lock(target):
        state = load_state(target)
        plan = state["days"].setdefault(now.date().isoformat(), {"used": []})
        plan.setdefault("used", [])
        entry = {"at": config.iso_kst(now), "owner": owner or "", "kind": kind or "breaking",
                 "topic": topic or "", "headline": str(headline or "")[:120],
                 "channels": {k: str(v) for k, v in (channels or {}).items()},
                 "key": key or ""}
        plan["used"].append(entry)
        state["last_breaking_at"] = entry["at"]
        save_state(state, target)
    log(f"발행 기록: {kind} · {headline or topic or '-'} · "
        f"{', '.join(entry['channels'].values())}")
    return entry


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
              autopilot: bool | None = None) -> dict:
    """collector 가 부르는 단일 진입점 — **급속보일 때만** 세 채널로 한 번 발행한다.

    그 밖(급속보 아님·오늘 같은 지표·최소 간격): 아무것도 올리지 않는다.
    어떤 실패도 예외로 올리지 않는다 — 수집을 멈추지 않는다.
    """
    now = now or config.now_kst()
    target = Path(path) if path else state_path()
    result: dict[str, Any] = {"ok": True, "published": False, "mode": "idle", "summary": "",
                              "autopilot": None, "gate": None}
    try:
        gate = evaluate(now=now, market=market, posts=posts, path=target)
        result["gate"] = gate
        result["mode"] = gate["mode"]
        result["summary"] = gate["summary"]
        autopilot_on = (str(os.environ.get("SNS_AUTOPILOT_ENABLED", "1")).strip().lower()
                        not in ("0", "false", "no", "off")) if autopilot is None else bool(autopilot)
        if gate["mode"] != "breaking":
            return result
        if not autopilot_on:
            result["summary"] = "급속보 감지 — autopilot 이 꺼져 있어 발행하지 않는다"
            return result

        signal = gate.get("breaking") or {}
        auto = _run_autopilot(now=now, market=market, posts=posts, breaking=True,
                              gate=gate, signal=signal, path=target)
        result["autopilot"] = auto
        if auto.get("posted"):
            record(now, owner="autopilot", kind="breaking", topic=signal.get("topic") or "",
                   headline=str((auto.get("issue") or {}).get("headline")
                                or signal.get("headline") or ""),
                   channels=_channel_statuses(auto.get("channels")),
                   key=str(signal.get("key") or ""), path=target)
            result["published"] = True
            result["summary"] = f"급속보 발행 · {auto.get('summary', '')}"
        else:
            result["summary"] = f"급속보 감지 — {auto.get('summary') or auto.get('reason')}"
        return result
    except Exception as exc:  # noqa: BLE001 — 게이트 실패가 수집을 멈추지 않게
        log(f"발행 사이클 예외: {exc}")
        result.update({"ok": False, "summary": f"예외로 중단: {exc}"})
        return result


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
        "used": gate["used"], "topics": gate["topic_used"],
        "last_publish_at": gate["last_publish_at"],
        "min_gap_minutes": gate["min_gap_minutes"],
        "mode": gate["mode"], "reason": gate["reason"], "summary": gate["summary"],
        "policy": "급속보 전용 — 일반·랜덤 발행 없음",
        "state_file": str(Path(path) if path else state_path()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="클레어덱스 SNS 게이트 (급속보 전용)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("status", help="오늘 발행 기록·판정")
    sub.add_parser("check", help="지금 급속보인지")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "check":
        market: dict = {}
        try:
            import sns_studio

            market = sns_studio.market_snapshot("cache")
        except Exception as exc:  # noqa: BLE001
            log(f"시세 확인 실패: {exc}")
        payload = evaluate(market=market, posts=[])
    else:
        payload = status()
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"{payload['mode']} · {payload['reason']} — {payload['summary']}")
        for entry in payload.get("used") or []:
            print(f"  {entry.get('at')} · {entry.get('topic') or '-'} · {entry.get('headline') or ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
