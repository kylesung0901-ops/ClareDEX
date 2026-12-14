"""인스타그램 릴스 조회수 자동 수집 · 학습 루프.

사용자 지시(2026-12-13~14)
  "터진 릴스(51만·41만·25만) 문법대로 계속 만들되, 뭐가 터지는지 스스로 배우게 해 줘"
  "매일 최대이슈·긴급속보 중심으로 올리고, 조회수는 자동으로 모아서 다음 편에 반영"

동작
  1) `record_published(...)` — 인스타 업로드가 성공해 `media_id` 가 나온 릴스의 메타데이터
     (시나리오 template_id · 훅 스타일 · 이슈 topic · 제목 · BGM · GIPHY 밈)를
     `data/reels_learning.json` 에 남긴다 (`IG_REELS_LEARNING_FILE` 로 경로 대체 가능).
  2) `collect_insights_and_learn(...)` — 게시 후 6h / 24h / 72h 구간 인사이트(조회·도달·좋아요·
     댓글·공유·저장)를 Graph API 로 받아 갱신하고, 성과 점수
     `views + likes*5 + comments*10 + shares*15 + saved*15` 를 계산한다.
  3) 최근 릴스의 패턴별(시나리오·훅 스타일·이슈·BGM) 평균 성과로 가중치 맵(`weights`)을 학습한다.
     평균보다 현저히 낮은 패턴(단순 ±% 숫자 나열형 등)은 가중치를 0.25 로 낮춰 사실상 제외하고,
     상위 패턴은 1.55 까지 올려 다음 릴스에서 먼저 선택되게 한다.
  4) `backfill_recent_reels(...)` — 학습 장부가 비어 있을 때(또는 처음 `collect` 가 돌 때)
     `list_recent_media` 로 **이미 계정에 올라가 있는 릴스**를 최대 30편까지 장부에 자동 편입하고,
     캡션에서 훅 스타일·이슈를 추론한 뒤 인사이트(조회·좋아요·공유·저장)를 바로 받아 점수화한다.
     그동안 계정에 이미 있던 '터진 릴스'가 학습에 반영되지 않던 구멍을 메운다.
  5) `learning_summary()` — 어떤 훅·소재가 잘 나왔는지 어드민·텔레그램에서 확인하는 요약.

어떤 실패에서도 예외를 올리지 않는다 — 서버 운영 루프·발행 경로 안에서 조용히 건너뛴다.

CLI
    python3 ig_reels_learn.py summary
    python3 ig_reels_learn.py collect            # 6h/24h/72h 인사이트 수집 + 학습 갱신
    python3 ig_reels_learn.py backfill           # 이미 올라간 릴스 1회 편입 + 성과 수집
    python3 ig_reels_learn.py record --media-id 123 --template red_day --hook number_only
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import config
import ig_reels_publish

FILE_ENV = "IG_REELS_LEARNING_FILE"
ENABLE_ENV = "IG_REELS_LEARNING"          # 0·off 면 수집·학습을 하지 않는다(테스트·수동 정지)

# 게시 후 인사이트를 다시 받는 구간 — 이 시간이 지나면 한 번씩 갱신한다.
CHECKPOINTS: tuple[tuple[str, float], ...] = (("6h", 6.0), ("24h", 24.0), ("72h", 72.0))
CHECKPOINT_GRACE_HOURS = 0.5              # 6h 구간을 5시간 40분에 받아 놓치지 않게
REELS_KEEP = 120                          # 학습에 남기는 최근 릴스 수

# 성과 점수 가중치 (조회 1 · 좋아요 5 · 댓글 10 · 공유 15 · 저장 15)
SCORE_WEIGHTS: dict[str, float] = {"views": 1.0, "likes": 5.0, "comments": 10.0,
                                   "shares": 15.0, "saved": 15.0}

# 학습 차원 — sns_studio.select_scenario / sns_autopilot 이 그대로 읽는다.
DIMENSIONS = ("template_id", "hook_style", "topic", "bgm_track")
DIMENSION_LABELS = {"template_id": "시나리오", "hook_style": "훅 스타일",
                    "topic": "이슈", "bgm_track": "BGM"}

# 가중치 밴드 — 평균 대비 성과 비율
W_TOP = 1.55          # 평균의 1.25배 이상
W_GOOD = 1.20         # 1.05 ~ 1.25배
W_FLAT = 1.00
W_WEAK = 0.60         # 0.6 ~ 0.8배
W_POOR = 0.25         # 0.6배 미만 — 사실상 제외
MIN_SAMPLES_FOR_EXCLUDE = 2   # 한 편만 나쁘다고 지우지 않는다

# ---------------------------------------------------------------- 백필(초기 동기화)
# 2026-12-14 2차 — 지금까지 올라간 릴스(터진 51만·41만·25만 포함)까지 학습에 넣는다.
#   "터진 릴스 문법대로 계속 만들되 뭐가 터지는지 스스로 배우게" — 새로 올린 것만 배우면
#   이미 계정에 있던 성과 좋은 소재를 모른 채 시작하게 된다.
BACKFILL_MAX = 30             # 한 번에 편입하는 최근 릴스 수
BACKFILL_KEY = "last_backfill"  # 처음 동기화 시각 — 있으면 자동 백필을 다시 하지 않는다
BACKFILL_CHECKPOINT = "backfill"  # 게시 6시간이 안 된 릴스의 임시 구간 이름(6h 부터는 실제 구간)

# 캡션에서 훅 스타일을 추론하는 표지 — 위에서부터 먼저 맞는 것을 쓴다.
HOOK_STYLE_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("stock_vs_coin", ("코인러", "주식러", "코인 vs 주식", "주식 vs 코인")),
    ("scalper_me", ("단타", "스캘핑", "익절", "손절")),
    ("friend_vs_me", ("억단위", "친구", "우리", "같이 맞은", "물렸")),
    ("fomo_me", ("못 산", "안 산", "존버", "지금이라도")),
    ("news_vs_account", ("뉴스", "기사", "속보")),
)
# 서사 없는 단순 시세 나열형 — 100~200대 조회수였던 패턴. 학습에서 가중치가 내려간다.
PRICE_REPEAT_MARKERS = ("오늘도 같이 맞은 우리", "안 산 사람 손", "장투해야지", "아까 -")
PRICE_PATTERN = re.compile(
    r"(비트코인|이더리움|솔라나|리플|도지코인|btc|eth)\s*(?:가|는|이|가격)?\s*[+\-−]?\s*\d+(?:\.\d+)?\s*%",
    re.IGNORECASE)
# 캡션에서 이슈(topic)를 추론하는 표지 — sns_breaking.max_issue 가 쓰는 이름과 맞춘다.
TOPIC_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("kimp", ("김프", "김치프리미엄", "역프리미엄")),
    ("btc_move", ("비트코인", "btc")),
    ("eth_move", ("이더리움", "eth")),
    ("onchain", ("고래", "온체인", "etf")),
    ("macro", ("연준", "fomc", "금리", "cpi", "나스닥", "코스피", "트럼프", "관세")),
)

LOG_PREFIX = "[reels-learn]"


def log(message: str) -> None:
    print(f"{LOG_PREFIX} {message}", flush=True)


# ------------------------------------------------------------------- 설정·경로
def enabled() -> bool:
    raw = os.environ.get(ENABLE_ENV)
    if raw is None:
        return True
    return str(raw).strip().lower() not in ("0", "false", "off", "no")


def learning_file() -> Path:
    override = (os.environ.get(FILE_ENV) or "").strip()
    return Path(override) if override else config.DATA_DIR / "reels_learning.json"


def empty_state() -> dict:
    return {"version": 1, "reels": {}, "weights": {dim: {} for dim in DIMENSIONS},
            "updated_at": None, "last_collect": None, "last_collect_result": None}


def load_learning(path: str | Path | None = None) -> dict:
    target = Path(path) if path else learning_file()
    state = empty_state()
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                state.update(raw)
        except (json.JSONDecodeError, OSError):
            pass
    if not isinstance(state.get("reels"), dict):
        state["reels"] = {}
    weights = state.get("weights")
    if not isinstance(weights, dict):
        weights = {}
    for dim in DIMENSIONS:
        if not isinstance(weights.get(dim), dict):
            weights[dim] = {}
    state["weights"] = weights
    return state


def save_learning(state: dict, path: str | Path | None = None) -> Path:
    target = Path(path) if path else learning_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target


# ----------------------------------------------------------------------- 점수
def _num(value: Any) -> float:
    try:
        if isinstance(value, bool):
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def score_metrics(metrics: dict | None) -> float:
    """성과 점수 — 조회 1 · 좋아요 5 · 댓글 10 · 공유 15 · 저장 15."""
    metrics = metrics or {}
    return round(sum(_num(metrics.get(key)) * weight for key, weight in SCORE_WEIGHTS.items()), 2)


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return config.parse_kst(text)
    except Exception:  # noqa: BLE001
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=config.KST)
    return parsed


def elapsed_hours(published_at: Any, now: datetime | None = None) -> float:
    now = now or config.now_kst()
    stamp = _parse_time(published_at)
    if stamp is None:
        return -1.0
    return (now - stamp).total_seconds() / 3600.0


# ------------------------------------------------------------------ 게시 기록
def record_published(*, media_id: str, published_at: Any = None,
                     template_id: str = "", hook_style: str = "", topic: str = "",
                     title_lines: Sequence[str] | None = None, bgm_track: str = "",
                     giphy_ids: Sequence[str] | None = None, caption: str = "",
                     permalink: str = "", path: str | Path | None = None) -> dict:
    """발행된 릴스 1편을 학습 장부에 남긴다 — 같은 media_id 는 메타만 갱신한다."""
    media_id = str(media_id or "").strip()
    if not media_id:
        return {"ok": False, "reason": "missing_media_id"}
    now = config.now_kst()
    state = load_learning(path)
    entry = state["reels"].get(media_id) if isinstance(state["reels"].get(media_id), dict) else {}
    entry.update({
        "media_id": media_id,
        "published_at": (entry.get("published_at")
                         or config.iso_kst(_parse_time(published_at) or now)),
        "template_id": str(template_id or entry.get("template_id") or ""),
        "hook_style": str(hook_style or entry.get("hook_style") or ""),
        "topic": str(topic or entry.get("topic") or ""),
        "title_lines": [str(x) for x in (title_lines if title_lines is not None
                                         else entry.get("title_lines") or []) if str(x).strip()][:2],
        "bgm_track": str(bgm_track or entry.get("bgm_track") or ""),
        "giphy_ids": [str(x) for x in (giphy_ids if giphy_ids is not None
                                       else entry.get("giphy_ids") or []) if str(x)][:3],
        "caption": str(caption or entry.get("caption") or "")[:400],
        "permalink": str(permalink or entry.get("permalink") or ""),
        "recorded_at": config.iso_kst(now),
    })
    entry.setdefault("metrics", {})
    entry.setdefault("checkpoints", [])
    entry.setdefault("score", 0.0)
    state["reels"][media_id] = entry
    state["reels"] = _trim_reels(state["reels"])
    state["updated_at"] = config.iso_kst(now)
    try:
        save_learning(state, path)
    except OSError as exc:
        return {"ok": False, "reason": "write_failed", "error": str(exc), "media_id": media_id}
    log(f"기록: {media_id} · {entry['template_id'] or '-'} · {entry['hook_style'] or '-'}"
        f" · {entry['topic'] or '-'}")
    return {"ok": True, "media_id": media_id, "entry": entry}


def _trim_reels(reels: dict) -> dict:
    if len(reels) <= REELS_KEEP:
        return reels
    ordered = sorted(reels.items(),
                     key=lambda pair: _parse_time(pair[1].get("published_at")) or datetime.min.replace(
                         tzinfo=config.KST), reverse=True)
    return dict(ordered[:REELS_KEEP])


# --------------------------------------------------- 기존 릴스 추론(백필)
def _caption_lines(caption: str) -> list[str]:
    """캡션 → 제목 줄 후보(해시태그·빈 줄 제외)."""
    text = str(caption or "")
    lines: list[str] = []
    for chunk in text.split("\n"):
        line = chunk.strip()
        if not line:
            continue
        if line.startswith("#"):          # 해시태그만 있는 줄은 제목이 아니다
            continue
        lines.append(line)
    return lines


def classify_backfill_entry(caption: str = "", *, permalink: str = "") -> dict:
    """기존 릴스 캡션 → {hook_style, topic, title_lines, price_repeat}.

    · `"오늘도 같이 맞은 우리"` `"안 산 사람 손"` 또는 `비트코인 -8.53%`·`이더리움 -6.20%`
      나열형처럼 사연 없이 시세만 보여준 릴스는 `price_repeat`(조회수 100~200대 실적의 패턴).
    · `"억단위"` `"코인러"` `"주식러"` `"단타"` `"친구"` 같은 공감 상황극 키워드는
      각각 friend_vs_me · stock_vs_coin · scalper_me 등으로 나눈다.
    """
    raw = " ".join(part for part in (str(caption or ""), str(permalink or "")) if part)
    low = raw.lower()
    lines = _caption_lines(caption)
    price_hits = len(PRICE_PATTERN.findall(raw))
    marker = any(fixed.lower() in low for fixed in PRICE_REPEAT_MARKERS)
    style = ""
    if not marker:
        for name, markers in HOOK_STYLE_MARKERS:
            if any(word.lower() in low for word in markers):
                style = name
                break
    price_repeat = bool(marker or price_hits >= 2 or (price_hits and not style))
    if price_repeat:
        style = "price_repeat"
    topic = "macro"
    for name, markers in TOPIC_MARKERS:
        if any(word.lower() in low for word in markers):
            topic = name
            break
    titles = [line[:40] for line in lines[:2]]
    return {"hook_style": style, "topic": topic, "title_lines": titles,
            "price_repeat": price_repeat, "price_hits": price_hits}


def _is_reel_item(item: dict) -> bool:
    """Graph 미디어 항목이 릴스(또는 옛 버전의 VIDEO)인지."""
    if not isinstance(item, dict):
        return False
    product = str(item.get("media_product_type") or "").upper()
    media_type = str(item.get("media_type") or "").upper()
    return product == "REELS" or media_type in ("REELS", "VIDEO")


# --------------------------------------------------------------- 인사이트 수집
def due_checkpoints(entry: dict, now: datetime | None = None) -> list[str]:
    """아직 받지 않았고 시간이 지난 구간 — 예: ['6h'] 또는 ['24h', '72h']."""
    now = now or config.now_kst()
    hours = elapsed_hours(entry.get("published_at"), now)
    if hours < 0:
        return []
    done = {str(x) for x in entry.get("checkpoints") or []}
    return [label for label, at in CHECKPOINTS
            if hours >= at - CHECKPOINT_GRACE_HOURS and label not in done]


def latest_checkpoint(entry: dict) -> str:
    done = [str(x) for x in entry.get("checkpoints") or []]
    for label, _ in reversed(CHECKPOINTS):
        if label in done:
            return label
    # 백필로 6시간 전에 편입한 릴스는 BACKFILL_CHECKPOINT 로만 든다.
    return BACKFILL_CHECKPOINT if BACKFILL_CHECKPOINT in done else ""


def update_metrics(entry: dict, metrics: dict, *, checkpoint: str,
                   now: datetime | None = None) -> dict:
    """구간 인사이트를 장부에 넣고 점수를 다시 계산한다(최신 구간 값이 곧 현재 성과)."""
    now = now or config.now_kst()
    pending = entry.setdefault("metrics", {})
    if not isinstance(pending, dict):
        pending = {}
        entry["metrics"] = pending
    pending[checkpoint] = {key: _num(metrics.get(key)) for key in
                           (list(SCORE_WEIGHTS) + ["reach"]) if metrics.get(key) is not None}
    pending[checkpoint]["at"] = config.iso_kst(now)
    marks = [str(x) for x in entry.get("checkpoints") or []]
    if checkpoint not in marks:
        marks.append(checkpoint)
        marks.sort(key=lambda name: {label: at for label, at in CHECKPOINTS}.get(name, 0.0))
    entry["checkpoints"] = marks
    entry["score"] = score_metrics(pending[checkpoint])
    entry["score_checkpoint"] = checkpoint
    return entry


def _insight_fetch(media_id: str, *, token: str | None = None, opener: Callable | None = None,
                   fetch: Callable | None = None,
                   ig_user_id: str | None = None) -> dict:
    """인사이트 조회 — 테스트·수동 주입용 `fetch` 가 있으면 그것을 쓴다."""
    if fetch is not None:
        try:
            result = fetch(media_id)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "error", "reason": "fetch_failed", "error": str(exc)}
        return result if isinstance(result, dict) else {"ok": False, "reason": "bad_result"}
    kwargs: dict[str, Any] = {}
    if token:
        kwargs["token"] = token
    if ig_user_id is not None:
        kwargs["ig_user_id"] = ig_user_id
    if opener is not None:
        kwargs["opener"] = opener
    return ig_reels_publish.fetch_reels_insights(media_id, **kwargs)


# ---------------------------------------------------------------- 가중치 재계산
def recompute_weights(*, path: str | Path | None = None, now: datetime | None = None) -> dict:
    """장부에 쌓인 성과로 가중치를 다시 계산해 저장한다 — 백필·수동 재계산 공용."""
    now = now or config.now_kst()
    state = load_learning(path)
    weights = compute_weights(list((state.get("reels") or {}).values()))
    state["weights"] = weights
    state["updated_at"] = config.iso_kst(now)
    try:
        save_learning(state, path)
    except OSError as exc:
        return {"ok": False, "reason": "write_failed", "error": str(exc), "weights": weights}
    return {"ok": True, "weights": weights}


# ------------------------------------------------------- 기존 릴스 백필(초기 학습)
def backfill_recent_reels(*, limit: int = BACKFILL_MAX, now: datetime | None = None,
                          path: str | Path | None = None,
                          fetch: Callable[[str], dict] | None = None,
                          opener: Callable | None = None,
                          list_media: Callable[..., dict] | None = None,
                          token: str | None = None, ig_user_id: str | None = None,
                          collect_insights: bool = True) -> dict:
    """이미 계정에 올라가 있는 릴스를 학습 장부에 편입하고 성과까지 즉시 받아 둔다.

    토큰이 없거나 목록을 못 받아오면 크래시 없이 skipped — `last_backfill` 도 남기지 않아
    다음 `collect` 에서 다시 시도한다(처음 동기화를 놓치지 않게).
    편입한 릴스는 `due_checkpoints` 로 6h/24h/72h 중 맞는 구간에 넣고,
    6시간이 안 된 릴스만 `backfill` 임시 구간으로 잡아 둔다(정상 루프가 6h에 다시 받는다).
    """
    now = now or config.now_kst()
    wanted = max(1, min(int(limit or BACKFILL_MAX), BACKFILL_MAX))
    result: dict[str, Any] = {"ok": False, "status": "skipped", "reason": "", "found": 0,
                              "known": 0, "scored": 0, "backfilled": [], "errors": [],
                              "weights": {}, "at": config.iso_kst(now)}
    if not enabled():
        return {**result, "reason": "disabled",
                "summary": "릴스 학습이 꺼져 있습니다(IG_REELS_LEARNING=0)"}

    token = (token if token is not None else os.environ.get(ig_reels_publish.TOKEN_ENV, "")).strip()
    missing = ig_reels_publish.missing_credentials(token, ig_user_id)
    if missing:
        return {**result, "reason": "missing_credentials", "missing": missing,
                "summary": "인스타 토큰이 없어 기존 릴스 백필을 건너뜁니다"}

    try:
        if list_media is not None:
            listing = list_media(limit=wanted)
        else:
            kwargs: dict[str, Any] = {"limit": wanted}
            if token:
                kwargs["token"] = token
            if ig_user_id is not None:
                kwargs["ig_user_id"] = ig_user_id
            if opener is not None:
                kwargs["opener"] = opener
            listing = ig_reels_publish.list_recent_media(**kwargs)
    except Exception as exc:  # noqa: BLE001
        return {**result, "reason": "media_list_failed", "error": str(exc)[:200]}
    if not isinstance(listing, dict) or not listing.get("ok"):
        reason = (listing or {}).get("reason") if isinstance(listing, dict) else "media_list_failed"
        return {**result, "reason": str(reason or "media_list_failed"),
                "error": str((listing or {}).get("error") or "")[:200]}

    items = [item for item in (listing.get("items") or []) if _is_reel_item(item)]
    if not items and listing.get("reels"):
        items = [item for item in listing.get("reels") or [] if _is_reel_item(item)]
    result["found"] = len(items[:wanted])
    state = load_learning(path)

    for item in items[:wanted]:
        media_id = str(item.get("id") or "").strip()
        if not media_id:
            continue
        if media_id in (state.get("reels") or {}):
            result["known"] += 1
            continue
        caption = str(item.get("caption") or "")
        permalink = str(item.get("permalink") or "")
        info = classify_backfill_entry(caption, permalink=permalink)
        recorded = record_published(media_id=media_id, published_at=item.get("timestamp"),
                                    template_id="", hook_style=info["hook_style"],
                                    topic=info["topic"], title_lines=info["title_lines"],
                                    caption=caption, permalink=permalink, path=path)
        if not recorded.get("ok"):
            result["errors"].append({"media_id": media_id,
                                     "reason": recorded.get("reason") or "record_failed"})
            continue
        entry = recorded["entry"]
        state = load_learning(path)
        entry = state["reels"].get(media_id) or entry
        entry["backfilled"] = True
        entry["backfill_inferred"] = {"hook_style": info["hook_style"], "topic": info["topic"],
                                      "price_repeat": info["price_repeat"],
                                      "price_hits": info["price_hits"]}
        result["backfilled"].append({"media_id": media_id, "published_at": entry.get("published_at"),
                                     "hook_style": info["hook_style"], "topic": info["topic"],
                                     "price_repeat": info["price_repeat"],
                                     "title": " / ".join(info["title_lines"])})
        if collect_insights:
            due = due_checkpoints(entry, now)
            got = _insight_fetch(media_id, token=token, opener=opener, fetch=fetch,
                                 ig_user_id=ig_user_id)
            if got.get("ok"):
                checkpoint = due[-1] if due else BACKFILL_CHECKPOINT
                update_metrics(entry, got.get("metrics") or {}, checkpoint=checkpoint, now=now)
                if due:      # 이미 지난 구간(6h·24h·72h)은 이 값이 모두 포함한다
                    entry["checkpoints"] = sorted(
                        set(entry.get("checkpoints") or []).union(due),
                        key=lambda name: {label: at for label, at in CHECKPOINTS}.get(name, 0.0))
                entry["insights_backfilled_at"] = config.iso_kst(now)
                result["scored"] += 1
                log(f"백필 인사이트 {media_id} · {checkpoint} · 점수 {entry.get('score')}")
            else:
                result["errors"].append({"media_id": media_id,
                                         "reason": got.get("reason") or "insights_failed",
                                         "error": str(got.get("error") or "")[:160]})
        state["reels"][media_id] = entry
        try:
            save_learning(state, path)
        except OSError as exc:
            result["errors"].append({"media_id": media_id, "reason": "write_failed",
                                     "error": str(exc)[:160]})

    state = load_learning(path)
    state[BACKFILL_KEY] = config.iso_kst(now)          # 처음 동기화 완료 — 자동 재실행 없음
    state["last_backfill_result"] = {"found": result["found"], "known": result["known"],
                                     "backfilled": len(result["backfilled"]),
                                     "scored": result["scored"]}
    state["updated_at"] = config.iso_kst(now)
    try:
        save_learning(state, path)
    except OSError as exc:
        result["errors"].append({"reason": "write_failed", "error": str(exc)[:160]})
    weights = recompute_weights(path=path, now=now)    # 백필로 들어온 성과까지 가중치에 반영
    result.update({"ok": True, "status": "done",
                   "weights": weights.get("weights") or {},
                   "last_backfill": state.get(BACKFILL_KEY),
                   "summary": (f"기존 릴스 {result['found']}편 중 {len(result['backfilled'])}편 편입"
                              f" · 성과 수집 {result['scored']}편 · 이미 있던 {result['known']}편")})
    return result


def safe_backfill_recent_reels(**kwargs) -> dict:
    """서버·CLI 용 — 어떤 예외도 밖으로 내보내지 않는다."""
    try:
        return backfill_recent_reels(**kwargs)
    except Exception as exc:  # noqa: BLE001
        log(f"백필 실패: {exc}")
        return {"ok": False, "reason": "exception", "error": str(exc)}


def collect_insights_and_learn(*, now: datetime | None = None, path: str | Path | None = None,
                               fetch: Callable[[str], dict] | None = None,
                               opener: Callable | None = None, token: str | None = None,
                               ig_user_id: str | None = None,
                               list_media: Callable[..., dict] | None = None,
                               limit: int = 20, skip_network: bool = False,
                               backfill_limit: int = BACKFILL_MAX) -> dict:
    """6h/24h/72h 인사이트를 받아 장부를 갱신하고 가중치를 다시 학습한다.

    첫 실행이거나 장부가 비어 있으면(그리고 `last_backfill` 이 없으면) 이미 올라가 있는
    릴스를 1회 자동 백필한다(토큰이 없으면 조용히 건너뜀).
    실패해도 예외를 올리지 않는다 — 어떤 릴스 하나의 조회 실패가 나머지를 막지 않는다.
    """
    now = now or config.now_kst()
    state = load_learning(path)
    reels = state.get("reels") or {}
    result: dict[str, Any] = {"ok": True, "checked": 0, "updated": 0, "skipped": 0,
                              "errors": [], "checkpoints": {}, "weights": state.get("weights"),
                              "at": config.iso_kst(now)}
    if not enabled():
        return {**result, "ok": False, "reason": "disabled",
                "summary": "릴스 학습이 꺼져 있습니다(IG_REELS_LEARNING=0)"}

    # 처음 동기화 — 장부가 비었거나 아직 백필한 적이 없으면 이미 올라간 릴스를 편입한다.
    backfill: dict[str, Any] = {"status": "skipped", "reason": "already_synced"}
    needs_backfill = not reels or not state.get(BACKFILL_KEY)
    if needs_backfill and not skip_network:
        backfill = backfill_recent_reels(limit=backfill_limit, now=now, path=path, fetch=fetch,
                                        opener=opener, list_media=list_media, token=token,
                                        ig_user_id=ig_user_id)
        if backfill.get("ok"):
            state = load_learning(path)
            reels = state.get("reels") or {}
    elif needs_backfill:
        backfill = {"status": "skipped", "reason": "skip_network"}
    result["backfill"] = {key: backfill.get(key) for key in
                          ("status", "reason", "found", "known", "scored")}
    result["backfill"]["backfilled"] = len(backfill.get("backfilled") or [])
    if not reels:
        return {**result, "reason": "no_reels", "summary": "학습할 릴스가 아직 없습니다"}

    ordered = sorted(reels.values(), key=lambda item: _parse_time(item.get("published_at"))
                     or datetime.min.replace(tzinfo=config.KST), reverse=True)[:max(1, int(limit))]
    for entry in ordered:
        due = due_checkpoints(entry, now)
        if not due:
            result["skipped"] += 1
            continue
        result["checked"] += 1
        if skip_network:
            continue
        checkpoint = due[-1]          # 가장 최근 구간 값을 대표로 받는다
        got = _insight_fetch(str(entry.get("media_id") or ""), token=token, opener=opener,
                             fetch=fetch, ig_user_id=ig_user_id)
        if not got.get("ok"):
            result["errors"].append({"media_id": entry.get("media_id"),
                                     "reason": got.get("reason") or "fetch_failed",
                                     "error": str(got.get("error") or "")[:160]})
            for label in due:      # 받지 못한 구간은 다음 차례에 다시 시도한다
                entry.setdefault("failed_checkpoints", []).append(label)
            continue
        metrics = got.get("metrics") or {}
        update_metrics(entry, metrics, checkpoint=checkpoint, now=now)
        # 이전 구간(예: 6h)을 놓치고 한 번에 받으면 최신 구간 값이 그 성과를 포함한다 —
        # 다시 받을 필요가 없도록 지나간 구간을 함께 닫아 둔다(무한 재시도 방지).
        older = [label for label in due if label != checkpoint]
        if older:
            entry["checkpoints"] = sorted(set(entry.get("checkpoints") or []).union(older),
                                         key=lambda name: {label: at for label, at in CHECKPOINTS}
                                         .get(name, 0.0))
            entry.setdefault("superseded_checkpoints", []).extend(older)
        result["updated"] += 1
        result["checkpoints"][str(entry.get("media_id"))] = checkpoint
        log(f"인사이트 {entry.get('media_id')} · {checkpoint} · 점수 {entry.get('score')}")

    weights = compute_weights(list(reels.values()))
    state["weights"] = weights
    state["updated_at"] = config.iso_kst(now)
    state["last_collect"] = config.iso_kst(now)
    state["last_collect_result"] = {k: result[k] for k in ("checked", "updated", "skipped")}
    try:
        save_learning(state, path)
    except OSError as exc:
        result["errors"].append({"reason": "write_failed", "error": str(exc)})
    result["weights"] = weights
    result["summary"] = (f"확인 {result['checked']}편 · 갱신 {result['updated']}편"
                         f" · 건너뜀 {result['skipped']}편")
    return result


def safe_collect_insights_and_learn(**kwargs) -> dict:
    """서버 운영 루프용 — 어떤 예외도 밖으로 내보내지 않는다."""
    try:
        return collect_insights_and_learn(**kwargs)
    except Exception as exc:  # noqa: BLE001
        log(f"학습 주기 실패: {exc}")
        return {"ok": False, "reason": "exception", "error": str(exc)}


# ------------------------------------------------------------------ 가중치 학습
def _band(ratio: float) -> float:
    if ratio >= 1.25:
        return W_TOP
    if ratio >= 1.05:
        return W_GOOD
    if ratio >= 0.8:
        return W_FLAT
    if ratio >= 0.6:
        return W_WEAK
    return W_POOR


def compute_weights(reels: Iterable[dict] | None = None,
                    *, min_samples: int = MIN_SAMPLES_FOR_EXCLUDE) -> dict:
    """패턴별 평균 성과 → 가중치. 측정된 릴스가 없으면 빈 맵(모두 동일 가중치)."""
    measured = [dict(item) for item in (reels or [])
                if _num(item.get("score")) > 0 and (item.get("checkpoints") or [])]
    weights: dict[str, dict[str, float]] = {dim: {} for dim in DIMENSIONS}
    if not measured:
        return weights
    overall = sum(_num(item.get("score")) for item in measured) / len(measured)
    if overall <= 0:
        return weights
    for dim in DIMENSIONS:
        buckets: dict[str, list[float]] = {}
        for item in measured:
            key = str(item.get(dim) or "").strip()
            if not key:
                continue
            buckets.setdefault(key, []).append(_num(item.get("score")))
        for key, scores in buckets.items():
            mean = sum(scores) / len(scores)
            ratio = mean / overall
            if ratio < 0.6 and len(scores) < min_samples:
                # 표본이 한 편뿐이면 제외하지 않고 조금만 낮춘다 — 우연을 학습하지 않는다.
                weights[dim][key] = 0.85
                continue
            weights[dim][key] = _band(ratio)
    return weights


def weight_for(weights: dict | None, dimension: str, key: str, default: float = 1.0) -> float:
    try:
        return float(((weights or {}).get(dimension) or {}).get(str(key)) or default)
    except (TypeError, ValueError):
        return default


def pattern_weights(path: str | Path | None = None) -> dict:
    """저장된 가중치 맵 — 없거나 읽기 실패면 빈 맵."""
    try:
        return load_learning(path).get("weights") or {}
    except Exception:  # noqa: BLE001
        return {}


def template_weights(path: str | Path | None = None) -> dict[str, float]:
    return dict(pattern_weights(path).get("template_id") or {})


def hook_weights(path: str | Path | None = None) -> dict[str, float]:
    return dict(pattern_weights(path).get("hook_style") or {})


def pick_hook_style(styles: Sequence[str], *, weights: dict | None = None,
                    seed: str = "") -> str:
    """훅 스타일 후보 중 학습 가중치가 가장 높은 것 — 같으면 시드로 돌린다."""
    options = [str(x) for x in styles if str(x).strip()]
    if not options:
        return ""
    weights = weights if weights is not None else pattern_weights()
    best = max(weight_for(weights, "hook_style", style) for style in options)
    top = [style for style in options if weight_for(weights, "hook_style", style) >= best - 0.05]
    digest = 0
    for char in f"{seed}|{','.join(sorted(options))}":
        digest = (digest * 131 + ord(char)) % 100003
    return top[digest % len(top)]


# -------------------------------------------------------------------- 요약 리포트
def learning_summary(path: str | Path | None = None, *, limit: int = 5) -> dict:
    """어드민·텔레그램에서 '무엇이 잘 나왔나'를 한눈에 보는 요약."""
    state = load_learning(path)
    reels = list((state.get("reels") or {}).values())
    measured = [item for item in reels if _num(item.get("score")) > 0
                and (item.get("checkpoints") or [])]
    measured.sort(key=lambda item: _num(item.get("score")), reverse=True)
    avg = round(sum(_num(item.get("score")) for item in measured) / len(measured), 1) \
        if measured else 0.0

    def brief(item: dict) -> dict:
        return {"media_id": item.get("media_id"), "score": _num(item.get("score")),
                "views": _num((item.get("metrics") or {}).get(latest_checkpoint(item), {})
                              .get("views")),
                "template_id": item.get("template_id") or "",
                "hook_style": item.get("hook_style") or "",
                "topic": item.get("topic") or "",
                "title": " / ".join(item.get("title_lines") or []),
                "published_at": item.get("published_at")}

    weights = state.get("weights") or {}
    best_patterns: dict[str, str] = {}
    worst_patterns: dict[str, str] = {}
    for dim in DIMENSIONS:
        items = (weights.get(dim) or {}).items()
        if not items:
            continue
        best = max(items, key=lambda pair: pair[1])
        worst = min(items, key=lambda pair: pair[1])
        if best[1] > 1.0:
            best_patterns[dim] = f"{best[0]} ({best[1]:.2f})"
        if worst[1] < 1.0:
            worst_patterns[dim] = f"{worst[0]} ({worst[1]:.2f})"
    return {
        "total": len(reels),
        "measured": len(measured),
        "average_score": avg,
        "top": [brief(item) for item in measured[:limit]],
        "worst": [brief(item) for item in measured[-limit:]][::-1] if measured else [],
        "weights": weights,
        "best_patterns": best_patterns,
        "worst_patterns": worst_patterns,
        "updated_at": state.get("updated_at"),
        "last_collect": state.get("last_collect"),
        "file": str(path or learning_file()),
    }


def summary_lines(summary: dict | None = None, *, path: str | Path | None = None) -> list[str]:
    """텔레그램·어드민에 그대로 붙일 짧은 줄들."""
    info = summary if summary is not None else learning_summary(path)
    lines = [f"릴스 학습 · 측정 {info['measured']}/{info['total']}편 · 평균 점수 {info['average_score']}"]
    for item in info.get("top") or []:
        lines.append(f"▲ {item['score']:.0f} · {item['hook_style'] or item['template_id'] or '-'}"
                     f" · {item['title'] or item['media_id']}")
    for dim, label in info.get("worst_patterns", {}).items():
        lines.append(f"▽ 낮은 {DIMENSION_LABELS.get(dim, dim)}: {label}")
    return lines


# ------------------------------------------------------------------------- CLI
def _split(value: str) -> list[str]:
    return [part.strip() for part in str(value or "").split("|") if part.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="인스타 릴스 인사이트 수집·학습")
    sub = parser.add_subparsers(dest="command")

    collect = sub.add_parser("collect", help="6h/24h/72h 인사이트 수집 + 가중치 갱신")
    collect.add_argument("--limit", type=int, default=20)
    collect.add_argument("--offline", action="store_true", help="네트워크 없이 학습만 다시 계산")

    backfill = sub.add_parser("backfill", help="이미 올라간 릴스 1회 편입 + 성과 수집")
    backfill.add_argument("--limit", type=int, default=BACKFILL_MAX)
    backfill.add_argument("--no-insights", action="store_true", help="성과 수집 없이 장부 편입만")

    summary = sub.add_parser("summary", help="학습 요약")
    summary.add_argument("--limit", type=int, default=5)

    record = sub.add_parser("record", help="발행 릴스 수동 기록")
    record.add_argument("--media-id", required=True)
    record.add_argument("--template", default="")
    record.add_argument("--hook", default="")
    record.add_argument("--topic", default="")
    record.add_argument("--titles", default="", help="제목 줄을 | 로 구분")
    record.add_argument("--bgm", default="")

    args = parser.parse_args(argv)
    if args.command == "collect":
        result = collect_insights_and_learn(limit=args.limit, skip_network=args.offline)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    if args.command == "backfill":
        result = backfill_recent_reels(limit=args.limit,
                                      collect_insights=not args.no_insights)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    if args.command == "summary":
        info = learning_summary(limit=args.limit)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    if args.command == "record":
        result = record_published(media_id=args.media_id, template_id=args.template,
                                  hook_style=args.hook, topic=args.topic,
                                  title_lines=_split(args.titles), bgm_track=args.bgm)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
