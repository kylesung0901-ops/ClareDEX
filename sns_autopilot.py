"""클레어덱스 SNS 오토파일럿 — 속보·급변에 맞춘 하루 최대 2회 유동 발행.

사용자 요구(2026-11-30): "시간을 딱 정하지 말고, 그 속보에 맞게 유동적으로 하루에 2개"
→ 텔레그램 · 쓰레드 · 인스타 릴스.

동작
  1) `collector.py` 가 새 S/A급 공시·속보를 넣거나 시장 급변(김프 +3%/-0.5%, 공포탐욕 15/75,
     BTC·ETH ±3%)을 감지하면 `run(posts=new_posts, market=market_payload)` 로 들어온다.
  2) `data/sns_autopilot_state.json` 의 오늘 발행 횟수(최대 2) · 마지막 발행 시각(쿨다운 4시간) ·
     이미 쓴 이슈 키(dedupe_key)를 보고 발행 여부를 정한다.
     텔레그램·쓰레드는 `insights_collector` 발행분까지 합산해 하루 2건을 넘기지 않는다 —
     이미 찼으면 두 채널만 skipped(daily_limit) 이고, 인스타 릴스는 자기 상한대로 계속 올린다.
  3) 발행 시 ① 요일 포맷 쓰레드 글 생성(+THREADS_ACCESS_TOKEN 있으면 게시)
     ② TELEGRAM_BOT_TOKEN·TELEGRAM_CHANNEL_ID 있으면 텔레그램 채널 게시
     ③ 공감형 릴스 MP4 생성(+INSTAGRAM_ACCESS_TOKEN·IG_USER_ID 있으면 인스타 릴스 업로드)

토큰이 하나도 없으면 영상 생성·발행 없이 "no_credentials" 로 끝난다(일일 횟수도 소모하지 않음).

CLI
    python3 sns_autopilot.py status
    python3 sns_autopilot.py check
    python3 sns_autopilot.py run --dry-run            # 네트워크·상태 변경 없이 미리보기
    python3 sns_autopilot.py run --force             # 새 이슈가 없어도 1건(상한·쿨다운은 유지)
    python3 sns_autopilot.py run --force --ignore-cooldown
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Sequence

import config
import ig_reels_publish
import sns_studio
import utm

THREADS_GRAPH = "https://graph.threads.net/v1.0"
TELEGRAM_API = "https://api.telegram.org"

DAILY_LIMIT_DEFAULT = 2
COOLDOWN_HOURS_DEFAULT = 4
POST_MAX_AGE_MINUTES = 120      # 새 속보로 인정하는 글 나이(분)
POSTED_KEYS_KEEP = 40
HISTORY_KEEP = 30
THREADS_TEXT_LIMIT = 480        # Threads 본문 상한 500자 — 여유 20자
LOCK_STALE_MINUTES = 45

CHANNEL_ENVS = {
    "threads": ("THREADS_ACCESS_TOKEN",),
    "telegram": ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHANNEL_ID"),
    "instagram": ("INSTAGRAM_ACCESS_TOKEN", "IG_USER_ID"),
}


# ------------------------------------------------------------------- 환경·경로
def _env_int(name: str, default: int) -> int:
    try:
        value = int(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default


def _env_float(name: str, default: float) -> float:
    try:
        value = float(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default


def daily_limit() -> int:
    return _env_int("SNS_AUTOPILOT_DAILY_LIMIT", DAILY_LIMIT_DEFAULT)


def cooldown_hours() -> float:
    return _env_float("SNS_AUTOPILOT_COOLDOWN_HOURS", COOLDOWN_HOURS_DEFAULT)


def state_file() -> Path:
    return Path(os.environ.get("SNS_AUTOPILOT_STATE_FILE") or
                config.DATA_DIR / "sns_autopilot_state.json")


def log(message: str) -> None:
    print(f"[autopilot] {message}", flush=True)


# ------------------------------------------------------------------------ 상태
def empty_state() -> dict:
    return {
        "version": 1,
        "date": "",
        "count": 0,
        "last_post_at": None,
        "posted_keys": [],
        "history": [],
        "last_result": None,
        # 릴스 반복 방지 — 최근 쓴 템플릿 / 정지 밈 / GIPHY 클립 ID / 온체인 인사이트 ID
        "recent_reel_templates": [],
        "recent_meme_assets": [],
        "recent_giphy_ids": [],
        "recent_insight_ids": [],
    }


def load_state(path: str | Path | None = None) -> dict:
    target = Path(path) if path else state_file()
    state = empty_state()
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                state.update(raw)
        except (json.JSONDecodeError, OSError):
            pass
    for key, default in empty_state().items():
        state.setdefault(key, default)
    if not isinstance(state.get("posted_keys"), list):
        state["posted_keys"] = []
    if not isinstance(state.get("history"), list):
        state["history"] = []
    for key in ("recent_reel_templates", "recent_meme_assets", "recent_giphy_ids"):
        if not isinstance(state.get(key), list):
            state[key] = []
    try:
        state["count"] = max(0, int(state.get("count") or 0))
    except (TypeError, ValueError):
        state["count"] = 0
    return state


def save_state(state: dict, path: str | Path | None = None) -> Path:
    target = Path(path) if path else state_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target


def normalize_state(state: dict, now: datetime) -> dict:
    """날짜가 바뀌면 오늘 발행 횟수만 0으로 되돌린다(중복 이슈 키는 유지)."""
    today = now.date().isoformat()
    if state.get("date") != today:
        state["date"] = today
        state["count"] = 0
    return state


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return config.parse_kst(str(value))
    except Exception:  # noqa: BLE001
        return None


def cooldown_remaining(state: dict, now: datetime, hours: float | None = None) -> int:
    """마지막 발행 후 남은 쿨다운(초). 지났으면 0."""
    last = _parse_iso(state.get("last_post_at"))
    if last is None:
        return 0
    window = timedelta(hours=cooldown_hours() if hours is None else hours)
    left = (last + window) - now
    return max(0, int(left.total_seconds()))


def quota_left(state: dict, limit: int | None = None) -> int:
    return max(0, (daily_limit() if limit is None else limit) - int(state.get("count") or 0))


def social_today_count(state: dict, now: datetime) -> int:
    """오늘 텔레그램·쓰레드에 나간 합산 건수 — 우리 발행분 + insights_collector 발행분.

    두 채널에 동시에 올린 묶음은 1건으로 센다(사용자 요구: "하루에 2개 정도만").
    인사이트 쪽 상태를 못 읽어도 기존 발행을 막지 않는다(0건으로 본다).
    """
    own = 0
    day = now.date()
    entries_today = 0
    for entry in state.get("history") or []:
        if not isinstance(entry, dict):
            continue
        stamp = _parse_iso(entry.get("at"))
        if stamp is None or stamp.date() != day:
            continue
        entries_today += 1
        channels = entry.get("channels") or {}
        if channels.get("threads") == "published" or channels.get("telegram") == "published":
            own += 1
    if not entries_today and state.get("date") == day.isoformat():
        own = int(state.get("count") or 0)
    try:
        import insights_collector

        own += len(insights_collector.own_published_today(insights_collector.load_seen(), now))
    except Exception as exc:  # noqa: BLE001 — 인사이트 상태를 못 읽어도 발행은 계속한다
        log(f"인사이트 발행 이력 확인 실패: {exc}")
    return own


def social_quota(state: dict, now: datetime) -> dict:
    """텔레그램·쓰레드 합산 상한 현황(인사이트 발행까지 포함)."""
    limit = daily_limit()
    count = social_today_count(state, now)
    return {"count": count, "limit": limit, "left": max(0, limit - count),
            "allow": count < limit}


def next_eligible_at(state: dict, now: datetime) -> str | None:
    if quota_left(state) <= 0:
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return config.iso_kst(tomorrow)
    last = _parse_iso(state.get("last_post_at"))
    if last is None:
        return None
    return config.iso_kst(last + timedelta(hours=cooldown_hours()))


# ------------------------------------------------------------------ 이슈 감지
def _clean(text: str, limit: int = 70) -> str:
    value = re.sub(r"^\[[^\]]{1,20}\]\s*", "", str(text or "")).strip()
    value = re.sub(r"\s+", " ", value)
    if len(value) > limit:
        value = value[: limit - 1].rstrip() + "…"
    return value


def _post_age_minutes(post: dict, now: datetime) -> float | None:
    stamp = _parse_iso(post.get("published_at") or post.get("created_at") or post.get("verified_at"))
    if stamp is None:
        return None
    return (now - stamp).total_seconds() / 60.0


def _topic_of(*texts: Any) -> str:
    """문구 → 지표 키(공포탐욕·김프·청산·BTC 급등락 …). 게이트가 없으면 빈 값."""
    try:
        import sns_schedule

        return sns_schedule.topic_of(*texts)
    except Exception:  # noqa: BLE001 — 분류 실패가 발행을 막지 않게
        return ""


def _post_permalink(post: dict) -> str:
    """글의 고유 주소(/p/<id>) — 글 번호가 없는 항목은 빈 문자열."""
    post_id = post.get("id")
    try:
        post_id = int(post_id)
    except (TypeError, ValueError):
        return ""
    return f"{config.PUBLIC_BASE_URL.rstrip('/')}/p/{post_id}"


def issues_from_posts(posts: Sequence[dict], now: datetime,
                      max_age_minutes: int | None = None) -> list[dict]:
    """최근 S/A급 속보 글 → 이슈 후보. 시장 급변 글(topic=market-shock)은 따로 세므로 뺀다."""
    limit_age = POST_MAX_AGE_MINUTES if max_age_minutes is None else max_age_minutes
    issues: list[dict] = []
    for post in posts or []:
        importance = str(post.get("importance") or "").upper()
        if importance not in ("S", "A"):
            continue
        if str(post.get("topic") or "") == "market-shock":
            continue
        age = _post_age_minutes(post, now)
        if age is None or age > limit_age or age < -10:
            continue
        headline = _clean(post.get("title"))
        if not headline:
            continue
        identity = post.get("source_hash") or post.get("id")
        # 글 단위 고유 주소(/p/<id>) — 공유·검색이 해시 주소에 묶이지 않게 발행 링크도 이 주소를 쓴다.
        permalink = _post_permalink(post)
        issues.append({
            "key": f"post:{identity}",
            "kind": "post",
            "importance": importance,
            "topic": _topic_of(headline),
            "title": headline,
            "headline": headline,
            "hook_line": f"오늘 속보 · {_clean(headline, 26)}",
            "url": permalink or post.get("source_url") or config.WEB_URL,
            "permalink": permalink,
            "source_url": post.get("source_url") or "",
            "at": config.iso_kst(_parse_iso(post.get("published_at")) or now),
            "age_minutes": round(age, 1),
        })
    return issues


def issues_from_market(market: dict | None, now: datetime) -> list[dict]:
    """시장 급변 신호 → 이슈 후보. dedupe 키는 '규칙 + 날짜'라 같은 날 같은 급변은 한 번만."""
    if not market:
        return []
    try:
        import content

        signals = content.market_shock_signals(market)
    except Exception as exc:  # noqa: BLE001
        log(f"급변 신호 판정 실패: {exc}")
        return []
    day = now.date().isoformat()
    issues: list[dict] = []
    for signal in signals:
        rule = signal.get("rule") or {}
        observed = float(signal.get("observed") or 0.0)
        importance = content.shock_importance(rule, observed)
        kind = rule.get("kind")
        if kind == "price":
            text = f"{rule.get('symbol')} 전일 종가 대비 {observed:+.2f}% {rule.get('move') or '급변'}"
            hook = f"지금 {rule.get('symbol')} {observed:+.2f}%"
        elif kind == "kimp":
            text = f"김치프리미엄 {observed:+.2f}%"
            hook = f"지금 김프 {observed:+.2f}%"
        else:
            text = f"공포탐욕지수 {int(observed)}"
            hook = f"지금 공포탐욕 {int(observed)}"
        issues.append({
            "key": f"shock:{rule.get('id')}:{day}",
            "kind": "shock",
            "importance": importance,
            "topic": {"price": "eth_move" if str(rule.get("symbol", "")).upper() == "ETH" else "btc_move",
                      "kimp": "kimp", "fng": "fng"}.get(str(kind), ""),
            "title": text,
            "headline": _clean(text),
            "hook_line": hook,
            "url": (signal.get("item") or {}).get("source_url") or config.WEB_URL,
            "at": config.iso_kst(now),
            "observed": observed,
            "rule_id": rule.get("id"),
            "age_minutes": 0.0,
        })
    return issues


def collect_issues(posts: Sequence[dict] | None = None, market: dict | None = None,
                   now: datetime | None = None, max_age_minutes: int | None = None) -> list[dict]:
    """급변(최신 시세) → S/A 속보(최근 글) 순으로 정렬한 이슈 후보 목록."""
    now = now or config.now_kst()
    issues = issues_from_market(market, now) + issues_from_posts(posts or [], now, max_age_minutes)
    order = {"S": 0, "A": 1, "B": 2}
    issues.sort(key=lambda item: (order.get(item["importance"], 9),
                                  0 if item["kind"] == "shock" else 1,
                                  -(_parse_iso(item["at"]).timestamp() if _parse_iso(item["at"]) else 0)))
    return issues


def choose_issue(issues: Sequence[dict], state: dict,
                 blocked_topics: Sequence[str] | None = None) -> dict | None:
    """아직 발행하지 않은 이슈 중 가장 급한 하나.

    `blocked_topics`(오늘 이미 쓴 지표 키)는 건너뛴다 — 같은 지표를 하루에 두 번 말하지 않는다.
    """
    used = set(state.get("posted_keys") or [])
    blocked = {str(x) for x in (blocked_topics or []) if x}
    for issue in issues:
        if issue["key"] in used:
            continue
        if blocked and str(issue.get("topic") or "") in blocked:
            continue
        return issue
    return None


def decide(state: dict, *, now: datetime | None = None, force: bool = False,
           ignore_cooldown: bool = False, posts: Sequence[dict] | None = None,
           market: dict | None = None, max_age_minutes: int | None = None,
           bypass_limits: bool = False,
           blocked_topics: Sequence[str] | None = None) -> dict:
    """발행 여부 판정. 상태는 바꾸지 않는다.

    `bypass_limits=True` 는 긴급속보용 — 하루 상한·쿨다운을 건너뛰고 지금 바로 올린다
    (같은 이벤트 키·같은 지표 중복 방지는 그대로 유지).
    """
    now = now or config.now_kst()
    normalize_state(state, now)
    count = int(state.get("count") or 0)
    limit = daily_limit()
    base = {
        "count": count,
        "limit": limit,
        "quota_left": max(0, limit - count),
        "cooldown_left_s": cooldown_remaining(state, now),
        "force": force,
        "issue": None,
        "candidates": [],
    }
    if count >= limit and not bypass_limits:
        return {**base, "ok": True, "publish": False, "reason": "daily_limit",
                "detail": f"오늘 이미 {count}건 발행(상한 {limit}건)"}
    if not ignore_cooldown and not bypass_limits:
        left = base["cooldown_left_s"]
        if left > 0:
            return {**base, "ok": True, "publish": False, "reason": "cooldown",
                    "detail": f"쿨다운 {left // 60}분 남음 (최소 {cooldown_hours():g}시간 간격)"}

    issues = collect_issues(_db_posts(12) if posts is None else posts, market, now, max_age_minutes)
    base["candidates"] = [i["key"] for i in issues[:8]]
    issue = choose_issue(issues, state, blocked_topics)
    if issue is None and force:
        day = now.date().isoformat()
        issue = {
            "key": f"manual:{day}:{now.strftime('%H%M')}",
            "kind": "manual",
            "importance": "A",
            "title": "오늘 시장 요약",
            "headline": _clean("오늘의 클레어덱스 지표 정리"),
            "hook_line": "",
            "url": config.WEB_URL,
            "at": config.iso_kst(now),
            "age_minutes": 0.0,
        }
    if issue is None:
        return {**base, "ok": True, "publish": False, "reason": "no_new_issue",
                "detail": ("새 S/A급 속보·급변이 없습니다" if not blocked_topics
                           else "새 소식이 없거나 오늘 이미 다룬 지표입니다")}
    return {**base, "ok": True, "publish": True, "reason": "ready", "detail": issue["headline"],
            "issue": issue}


# ------------------------------------------------------------------ 텍스트 생성
def _with_site_link(lines: Sequence[str], link: str) -> str:
    """본문 줄 + 맨 마지막 우리 링크 1개 — 예전 헬퍼(호환용)."""
    return utm.one_link(lines, link)


def permalink_path_of(url: str) -> str:
    """`https://www.claredex.com/p/12` → `/p/12` (utm.site_link 가 채널 태그를 붙일 경로)."""
    text = str(url or "").strip()
    marker = text.find("/p/")
    return text[marker:] if marker >= 0 else "/"


def build_content(issue: dict | None, market: dict | None, day) -> dict:
    """쓰레드 글·텔레그램 글·릴스 캡션을 한 번에 만든다(네트워크 없음).

    우리 주소(claredex.com)는 **글당 맨 마지막 한 번만** — 본문에 섞인 주소·브랜드 문구는
    `utm.one_link` 가 걷어낸다(사용자 지적: 본문과 링크에 같은 주소가 여러 번 겹쳤다).
    """
    base = sns_studio.generate_threads_post(day, market)
    body_lines = [line for line in base.get("lines") or []]
    headline = (issue or {}).get("headline") or ""
    lead = [f"속보 · {headline}", ""] if headline else []

    permalink = str((issue or {}).get("permalink") or "")
    # 글 단위 고유 주소가 있으면 그 글(/p/<id>)로 보낸다 — 메인 해시 주소보다 읽는 사람이 바로 결론을 본다.
    threads_link = utm.site_link("threads")
    if permalink:
        threads_link = utm.site_link("threads", path=permalink_path_of(permalink))
    threads_text = utm.one_link(lead + body_lines, threads_link, limit=THREADS_TEXT_LIMIT)

    link = (issue or {}).get("url") or config.WEB_URL
    telegram_link = utm.tag_url(link, "telegram")
    if permalink:
        telegram_link = utm.tag_url(permalink, "telegram")
    telegram_body = ([f"🔴 {headline}"] if headline else []) + [""] + body_lines
    if not utm.is_site_url(link) and not permalink:
        # 원문 출처(외부) 링크는 본문 줄로 남기고, 우리 주소는 맨 마지막에 한 번만 붙는다.
        telegram_body = telegram_body + ["", f"전문 → {link}"]
        telegram_text = utm.one_link(telegram_body, utm.site_link("telegram"))
    else:
        telegram_text = utm.one_link(telegram_body, telegram_link)

    return {
        "threads": {
            "text": threads_text,
            "format_id": base.get("format_id"),
            "format_name": base.get("format_name"),
            "char_count": len(threads_text),
            "banned_hits": sns_studio.check_threads_text(threads_text),
        },
        "telegram": {
            "text": telegram_text,
            "char_count": len(telegram_text),
            "banned_hits": sns_studio.check_threads_text(telegram_text),
        },
        "format": {"id": base.get("format_id"), "name": base.get("format_name"),
                   "weekday": base.get("weekday")},
    }


REEL_TEMPLATE_KEEP = 8
REEL_MEME_KEEP = 24
REEL_INSIGHT_KEEP = 8


def _accepts_kwarg(func: Callable[..., Any], name: str) -> bool:
    """대체 렌더러(테스트·구버전)가 인자를 모르면 넘기지 않는다."""
    import inspect

    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    if name in signature.parameters:
        return True
    return any(param.kind == inspect.Parameter.VAR_KEYWORD for param in signature.parameters.values())


def insight_for_reels(state: dict, *, market: dict | None = None,
                      chart: bool = False) -> dict | None:
    """가장 신선한 온체인 인사이트 한 건 — 릴스 패널·후킹 재료.

    릴스는 정적 카드를 쓰지 않으므로 기본 `chart=False` — 카드 PNG 를 그리는 시간을 아킨다.
    """
    try:
        import insights_collector

        return insights_collector.freshest_for_reels(
            recent_ids=state.get("recent_insight_ids") or [], market=market, chart=chart)
    except Exception as exc:  # noqa: BLE001 — 인사이트가 없어도 기존 릴스는 그대로 만든다
        log(f"온체인 인사이트 재료 없음: {exc}")
        return None


def prepare_reels_script(issue: dict | None, market: dict | None, day, *,
                         recent_templates: Sequence[str] | None = None,
                         recent_memes: Sequence[str] | None = None,
                         recent_giphy: Sequence[str] | None = None,
                         template_id: str | None = None,
                         context: Sequence[str] | None = None,
                         seed: str | None = None,
                         insight: dict | None = None) -> dict:
    """오늘 이슈 한 줄을 얹은 릴스 대본 — 템플릿·밈·GIPHY 클립은 최근 사용분을 피해 고른다.

    `insight`(온체인 인사이트) 가 있으면 그 차트·핵심 숫자를 가운데 컷에 넣는
    하이브리드 대본(밈 2컷 + 차트 1컷)을 먼저 쓴다 — 매일 새 온체인 소식이 릴스에 반영된다.
    """
    if insight:
        kwargs: dict[str, Any] = {"seed": seed}
        builder = sns_studio.build_insight_reels_script
        if _accepts_kwarg(builder, "recent_giphy"):
            kwargs["recent_giphy"] = recent_giphy     # 이미 쓴 GIPHY 클립은 다시 쓰지 않는다
        script = builder(insight, day, market, **kwargs)
        headline = str((issue or {}).get("headline") or "")
        if headline:
            script["caption"] = f"{headline}\n\n{script['caption']}"
        return script
    extra_context = list(context or [])
    title = str((issue or {}).get("headline") or "")
    for tag in ("공포탐욕", "김프", "FOMC", "한국은행", "8-K", "급락", "급등", "숏"):
        if tag in title:
            extra_context.append(tag)
    if (issue or {}).get("kind") == "shock":
        extra_context.append("shock")
    script = sns_studio.build_reels_script(
        day, market, template_id=template_id, recent_templates=recent_templates,
        recent_memes=recent_memes, recent_giphy=recent_giphy, context=extra_context, seed=seed)
    headline = (issue or {}).get("headline") or ""
    hook_line = (issue or {}).get("hook_line") or ""
    if hook_line:
        lines = script["hook"].split("\n")
        if lines and lines[-1].startswith("지금"):
            lines[-1] = hook_line
        else:
            lines.append(hook_line)
        # 같은 지표를 두 번 말하지 않는다 (예: '공포탐욕 12에서 …' + '지금 공포탐욕 12')
        core = re.sub(r"[^0-9A-Za-z가-힣%+-]", "", hook_line).replace("지금", "")
        head = re.sub(r"[^0-9A-Za-z가-힣%+-]", "", " ".join(lines[:-1]))
        if core and core in head:
            lines = lines[:-1]
        script["hook"] = "\n".join(lines)
    if headline:
        script["caption"] = f"{headline}\n\n{script['caption']}"
    return script


def reel_stem(now: datetime) -> str:
    return f"reels_{now.strftime('%Y%m%d_%H%M')}"


def generate_reel(issue: dict | None, market: dict | None, day, *,
                  out_dir: str | Path | None = None, stem: str | None = None,
                  fps: int | None = None, duration: float | None = None,
                  recent_templates: Sequence[str] | None = None,
                  recent_memes: Sequence[str] | None = None,
                  recent_giphy: Sequence[str] | None = None,
                  template_id: str | None = None,
                  insight: dict | None = None) -> dict:
    """공감형 릴스 MP4 를 public/media/reels 에 만든다. 실패해도 예외를 올리지 않는다."""
    out_dir = Path(out_dir) if out_dir else config.REELS_MEDIA_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = stem or reel_stem(config.now_kst())
    out = out_dir / f"{stem}.mp4"
    thumb = config.DATA_DIR / "reels" / "thumbs" / f"{stem}_thumb.png"
    thumb.parent.mkdir(parents=True, exist_ok=True)
    script = prepare_reels_script(issue, market, day, recent_templates=recent_templates,
                                  recent_memes=recent_memes, recent_giphy=recent_giphy,
                                  template_id=template_id, insight=insight)
    kwargs: dict[str, Any] = {}
    if fps:
        kwargs["fps"] = int(fps)
    if duration:
        kwargs["duration"] = float(duration)
    try:
        info = sns_studio.generate_reels_video(out, script=script, market_data=market, date=day,
                                               thumbnail_path=thumb, **kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "error", "reason": "render_failed", "error": str(exc),
                "path": str(out), "caption": script.get("caption", "")}
    return {
        "ok": bool(info.get("ok")),
        "status": "rendered" if info.get("ok") else "error",
        "path": str(out),
        "thumbnail": str(thumb),
        "url": ig_reels_publish.public_video_url(out),
        "caption": script.get("caption", ""),
        "duration": info.get("duration"),
        "size_bytes": info.get("size_bytes"),
        "image_source": info.get("image_source"),
        "image_models": info.get("image_models") or [],
        "image_errors": info.get("image_errors") or [],
        "hook": script.get("hook"),
        "punch_data": script.get("punch_data"),
        "punch_line": script.get("punch_line"),
        "template_id": info.get("template_id") or script.get("template_id"),
        "insight_id": info.get("insight_id") or script.get("insight_id"),
        "giphy_ids": info.get("giphy_ids") or [],
        "meme_ids": info.get("meme_ids") or [],
        "scene_sources": info.get("scene_sources") or [],
        "audio_ok": info.get("audio_ok"),
        "audio_levels": info.get("audio_levels") or {},
    }


# -------------------------------------------------------------------- 채널 게시
def readiness() -> dict:
    """발행에 필요한 환경변수가 준비됐는지(값은 노출하지 않는다)."""
    result = {}
    for channel, names in CHANNEL_ENVS.items():
        missing = [name for name in names if not str(os.environ.get(name, "")).strip()]
        result[channel] = {"ready": not missing, "missing": missing}
    return result


def any_ready(ready: dict | None = None) -> bool:
    ready = ready or readiness()
    return any(info["ready"] for info in ready.values())


def _missing_channels() -> list[str]:
    missing: list[str] = []
    for channel in readiness().values():
        missing.extend(channel["missing"])
    return missing


def publish_threads(text: str, *, token: str | None = None, user_id: str | None = None,
                    opener: ig_reels_publish.Opener | None = None,
                    sleep: Callable[[float], None] = time.sleep,
                    attempts: int = 3, image_url: str | None = None) -> dict:
    """Threads 게시(컨테이너 생성 → 게시). 토큰이 없으면 skipped.

    `image_url`(공개 URL) 을 주면 media_type=IMAGE 로 사진·차트와 글을 함께 올린다.
    """
    token = (token if token is not None else os.environ.get("THREADS_ACCESS_TOKEN", "")).strip()
    if not token:
        return {"ok": False, "status": "skipped", "reason": "missing_credentials",
                "missing": ["THREADS_ACCESS_TOKEN"]}
    opener = opener or ig_reels_publish.default_opener
    try:
        uid = (user_id if user_id is not None else os.environ.get("THREADS_USER_ID", "")).strip()
        if not uid:
            me = opener("GET", f"{THREADS_GRAPH}/me", {"fields": "id", "access_token": token})
            uid = str(me.get("id") or "")
        if not uid:
            return {"ok": False, "status": "error", "reason": "unknown_user_id",
                    "error": "Threads 사용자 ID 를 확인하지 못했습니다"}
        params: dict[str, Any] = {"text": text, "access_token": token}
        if image_url:
            params.update({"media_type": "IMAGE", "image_url": image_url})
        else:
            params["media_type"] = "TEXT"
        creation = opener("POST", f"{THREADS_GRAPH}/{uid}/threads", params)
        creation_id = str(creation.get("id") or "")
        if not creation_id:
            return {"ok": False, "status": "error", "reason": "container_failed",
                    "response": creation}
        last_error = ""
        for attempt in range(1, max(1, attempts) + 1):
            try:
                published = opener("POST", f"{THREADS_GRAPH}/{uid}/threads_publish", {
                    "creation_id": creation_id, "access_token": token})
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
                if attempt < attempts:
                    sleep(5)
                    continue
                return {"ok": False, "status": "error", "reason": "publish_failed",
                        "creation_id": creation_id, "error": last_error, "attempts": attempt}
            post_id = str(published.get("id") or "")
            return {"ok": bool(post_id), "status": "published" if post_id else "error",
                    "reason": "" if post_id else "publish_failed", "creation_id": creation_id,
                    "post_id": post_id or None, "attempts": attempt,
                    "media_type": params["media_type"], "image_url": image_url or None}
        return {"ok": False, "status": "error", "reason": "publish_failed", "error": last_error}
    except Exception as exc:  # noqa: BLE001
        payload = exc.as_dict() if isinstance(exc, ig_reels_publish.GraphError) else {}
        return {"ok": False, "status": "error", "reason": "threads_failed",
                "error": str(exc), **payload}


def publish_telegram(text: str, *, token: str | None = None, chat_id: str | None = None,
                     opener: ig_reels_publish.Opener | None = None,
                     photo_url: str | None = None) -> dict:
    """텔레그램 채널 게시. 토큰·채널 ID 가 없으면 skipped.

    `photo_url`(공개 이미지 URL) 이 있으면 sendPhoto 로 사진+캡션을 한 번에 올린다.
    """
    token = (token if token is not None else os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    chat_id = (chat_id if chat_id is not None else os.environ.get("TELEGRAM_CHANNEL_ID", "")).strip()
    missing = [name for name, value in (("TELEGRAM_BOT_TOKEN", token),
                                        ("TELEGRAM_CHANNEL_ID", chat_id)) if not value]
    if missing:
        return {"ok": False, "status": "skipped", "reason": "missing_credentials", "missing": missing}
    opener = opener or ig_reels_publish.default_opener
    if photo_url:
        method, payload = "sendPhoto", {"chat_id": chat_id, "photo": photo_url, "caption": text}
    else:
        method, payload = "sendMessage", {"chat_id": chat_id, "text": text,
                                         "disable_web_page_preview": "false"}
    try:
        response = opener("POST", f"{TELEGRAM_API}/bot{token}/{method}", payload)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "error", "reason": "telegram_failed", "error": str(exc)}
    if not response.get("ok"):
        description = response.get("description") or "telegram 응답 ok=false"
        return {"ok": False, "status": "error", "reason": "telegram_failed", "error": description,
                "method": method}
    message = response.get("result") or {}
    return {"ok": True, "status": "published", "message_id": message.get("message_id"),
            "chat": (message.get("chat") or {}).get("username") or chat_id,
            "photo": bool(photo_url), "method": method}


# ------------------------------------------------------------------ 시장 묶음
def _db_posts(limit: int = 12) -> list[dict]:
    try:
        import db

        with db.session() as conn:
            return db.list_posts(conn, limit=limit)
    except Exception:  # noqa: BLE001
        return []


def market_bundle(market: dict | None = None, posts: Sequence[dict] | None = None,
                  live: bool = True) -> dict:
    """collector 가 넘긴 시세든, 새로 모은 시세든 쓰레드/릴스가 쓰는 형태로 맞춘다."""
    if not market:
        try:
            bundle = dict(sns_studio.market_snapshot("live" if live else "cache"))
        except Exception as exc:  # noqa: BLE001
            log(f"시세 묶음 생성 실패: {exc}")
            bundle = {}
    else:
        bundle = dict(market)
    if posts is None:
        posts = _db_posts(12)
    bundle.setdefault("posts", list(posts or []))
    if "events" not in bundle:
        try:
            bundle["events"] = config.load_calendar().get("events") or []
        except Exception:  # noqa: BLE001
            bundle["events"] = []
    if "fng_history" not in bundle or "btc_history" not in bundle:
        try:
            fng, btc = sns_studio.history_from_posts(bundle.get("posts") or [])
            bundle.setdefault("fng_history", fng)
            bundle.setdefault("btc_history", btc)
        except Exception:  # noqa: BLE001
            pass
    return bundle


# ----------------------------------------------------------------------- 잠금
class _FileLock:
    """같은 순간 두 실행이 겹쳐 두 번 올리는 것만 막는다(오래된 잠금은 스스로 푼다)."""

    def __init__(self, path: Path | None = None, stale_minutes: int = LOCK_STALE_MINUTES) -> None:
        self.path = Path(path) if path else config.DATA_DIR / "sns_autopilot.lock"
        self.stale_seconds = stale_minutes * 60
        self.acquired = False

    def __enter__(self) -> "_FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"pid": os.getpid(), "at": config.iso_kst()}, ensure_ascii=False)
        for attempt in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                self.acquired = True
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except OSError:
                    age = 0
                if attempt == 0 and age > self.stale_seconds:
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                    continue
                self.acquired = False
                return self
        return self

    def __exit__(self, *exc_info) -> None:
        if self.acquired:
            try:
                self.path.unlink()
            except OSError:
                pass


def _result_brief(result: dict) -> dict:
    keys = ("ok", "status", "reason", "error", "post_id", "message_id", "media_id",
            "permalink", "creation_id", "missing", "video_url", "path", "attempts")
    brief = {k: result.get(k) for k in keys if result.get(k) not in (None, "", [], {})}
    return brief


def _published_any(results: dict) -> bool:
    return any((r or {}).get("ok") and (r or {}).get("status") == "published"
               for r in results.values())


def _summary(results: dict) -> str:
    labels = {"threads": "쓰레드", "telegram": "텔레그램", "instagram": "인스타"}
    parts = []
    for key, label in labels.items():
        res = results.get(key) or {}
        status = res.get("status") or "skipped"
        if res.get("ok") and status == "published":
            parts.append(f"{label} 발행")
        elif status == "skipped":
            parts.append(f"{label} 생략")
        elif res.get("ok"):
            parts.append(f"{label} {status}")
        else:
            parts.append(f"{label} 실패")
    return " · ".join(parts)


# -------------------------------------------------------------------- 실행 본체
def _remember_reel(state: dict, video_meta: dict) -> None:
    """최근 쓴 템플릿·밈·GIPHY 클립·인사이트 ID 를 상태에 남긴다(다음 릴스가 겹치지 않게)."""
    if not video_meta:
        return
    if video_meta.get("template_id"):
        templates = [t for t in (state.get("recent_reel_templates") or [])
                     if t != video_meta["template_id"]]
        templates.append(str(video_meta["template_id"]))
        state["recent_reel_templates"] = templates[-REEL_TEMPLATE_KEEP:]
    memes = list(state.get("recent_meme_assets") or [])
    for mid in video_meta.get("meme_ids") or []:
        if mid and mid in memes:
            memes.remove(mid)
        memes.append(str(mid))
    state["recent_meme_assets"] = [m for m in memes if m][-REEL_MEME_KEEP:]
    giphies = list(state.get("recent_giphy_ids") or [])
    for gid in video_meta.get("giphy_ids") or []:
        if gid and gid in giphies:
            giphies.remove(gid)
        giphies.append(str(gid))
    state["recent_giphy_ids"] = [g for g in giphies if g][-REEL_MEME_KEEP:]
    insights_used = list(state.get("recent_insight_ids") or [])
    if video_meta.get("insight_id"):
        insights_used = [x for x in insights_used if x != video_meta["insight_id"]]
        insights_used.append(str(video_meta["insight_id"]))
    state["recent_insight_ids"] = insights_used[-REEL_INSIGHT_KEEP:]


def _reel_step(*, issue: dict | None, bundle: dict, day, now: datetime, state: dict,
               ready: dict, publishers: dict[str, Callable[..., dict]],
               video_dir: str | Path | None, render_video: Callable[..., dict] | None,
               insight: dict | None, use_insight: bool, want_video: bool,
               fallback_caption: str = "") -> tuple[dict[str, dict], dict | None]:
    """릴스 MP4 렌더 + 인스타 업로드 — 한 사이클의 ③단계. 실패해도 예외를 올리지 않는다."""
    results: dict[str, dict] = {}
    if not want_video:
        results["instagram"] = {"ok": False, "status": "skipped", "reason": "video_disabled"}
        return results, None
    try:  # bind mount 로 빈 public/media/reels 여도 렌더·업로드 전에 만든다
        ig_reels_publish.ensure_media_dir(video_dir or config.REELS_MEDIA_DIR)
    except OSError as exc:  # noqa: BLE001 — 렌더러가 직접 처리하게 남기고 기록만
        log(f"릴스 디렉터리 생성 실패: {exc}")
    # 매일 새 온체인 소식이 릴스에 반영되도록 가장 신선한 인사이트를 먼저 고른다
    reel_insight = insight if insight is not None else (
        insight_for_reels(state, market=bundle) if use_insight else None)
    render = render_video or generate_reel
    render_kwargs: dict[str, Any] = {}
    if reel_insight is not None and _accepts_kwarg(render, "insight"):
        render_kwargs["insight"] = reel_insight
    video = render(
        issue, bundle, day,
        out_dir=video_dir or config.REELS_MEDIA_DIR, stem=reel_stem(now),
        recent_templates=state.get("recent_reel_templates"),
        recent_memes=state.get("recent_meme_assets"),
        recent_giphy=state.get("recent_giphy_ids"),
        **render_kwargs)
    video_meta = {k: video.get(k) for k in ("ok", "status", "path", "url", "error",
                                            "size_bytes", "image_source", "image_models",
                                            "template_id", "giphy_ids", "meme_ids",
                                            "scene_sources", "audio_ok", "audio_levels",
                                            "insight_id", "panels")}
    log(f"릴스 렌더: {video.get('status')} · 이미지 {video.get('image_source') or '?'} "
        f"{'/'.join(video.get('image_models') or []) or ''}".strip())
    if video.get("ok") and ready.get("instagram", {}).get("ready"):
        publish_ig = publishers.get("instagram") or ig_reels_publish.publish_reels_to_instagram
        try:
            staged = ig_reels_publish.stage_video(video["path"], video_dir or config.REELS_MEDIA_DIR)
            results["instagram"] = publish_ig(staged, video.get("caption") or fallback_caption)
        except Exception as exc:  # noqa: BLE001
            results["instagram"] = {"ok": False, "status": "error", "error": str(exc)}
        log(f"인스타: {results['instagram'].get('status')} "
            f"{results['instagram'].get('error') or results['instagram'].get('media_id') or ''}".strip())
    elif video.get("ok"):
        results["instagram"] = {"ok": False, "status": "skipped",
                                "reason": "missing_credentials",
                                "missing": (ready.get("instagram") or {}).get("missing") or [],
                                "video": video.get("path")}
    else:
        results["instagram"] = {"ok": False, "status": "error", "reason": "render_failed",
                                "error": video.get("error")}
    return results, video_meta


def _reels_only_run(*, issue: dict | None, market: dict | None, posts: Sequence[dict] | None,
                    now: datetime, day, state: dict, path: Path,
                    video_dir: str | Path | None, render_video: Callable[..., dict] | None,
                    insight: dict | None, use_insight: bool,
                    publish_map: dict[str, Callable[..., dict]] | None) -> dict:
    """이미 텔레그램·쓰레드로 나간 슬롯의 **릴스만** 올린다 — 한 슬롯 = 한 사건, 세 채널.

    인사이트가 일반 슬롯을 가져갔을 때도 인스타 릴스가 끊기지 않게 하는 경로다.
    하루 텔레그램·쓰레드 횟수는 건드리지 않는다(이미 인사이트가 기록했다).
    """
    ready = readiness()
    bundle = market_bundle(market, posts, live=True)
    reel_results, video_meta = _reel_step(
        issue=issue, bundle=bundle, day=day, now=now, state=state, ready=ready,
        publishers=dict(publish_map or {}), video_dir=video_dir, render_video=render_video,
        insight=insight, use_insight=use_insight, want_video=True,
        fallback_caption=str((issue or {}).get("headline") or (insight or {}).get("title") or ""))
    posted = any((value or {}).get("ok") and (value or {}).get("status") == "published"
                 for value in reel_results.values())
    result = {**empty_run_result(day, now), "reels_only": True,
              "channels": {k: _result_brief(v) for k, v in reel_results.items()},
              "video": video_meta, "posted": posted,
              "status": "published" if posted else "skipped",
              "issue": issue, "summary": _summary(reel_results)}
    if posted:
        state = normalize_state(load_state(path), now)
        _remember_reel(state, video_meta or {})
        entry = {"at": config.iso_kst(now), "key": (issue or {}).get("key"),
                 "headline": (issue or {}).get("headline"),
                 "channels": {k: ((v or {}).get("status") or "") for k, v in reel_results.items()},
                 "video": (video_meta or {}).get("path"), "kind": "reel",
                 "template_id": (video_meta or {}).get("template_id"),
                 "giphy_ids": (video_meta or {}).get("giphy_ids") or [],
                 "insight_id": (video_meta or {}).get("insight_id")}
        state["history"] = (list(state.get("history") or []) + [entry])[-HISTORY_KEEP:]
        state["last_result"] = entry
        state["last_post_at"] = config.iso_kst(now)
        save_state(state, path)
    return result


def empty_run_result(day, now: datetime) -> dict:
    """게이트에서 막혔을 때 돌려줄 최소 결과(스키마는 run 과 같다)."""
    return {"ok": True, "posted": False, "status": "skipped", "reason": "", "detail": "",
            "date": day.isoformat(), "now": config.iso_kst(now), "count": 0,
            "limit": daily_limit(), "quota_left": 0, "cooldown_left_s": 0,
            "issue": None, "candidates": [], "channels": {}, "texts": {},
            "video": None, "dry_run": False, "summary": ""}


def run(*, force: bool = False, dry_run: bool = False, with_video: bool | None = None,
        ignore_cooldown: bool = False, posts: Sequence[dict] | None = None,
        market: dict | None = None, now: datetime | None = None,
        state_path: str | Path | None = None, use_lock: bool = True,
        publish_map: dict[str, Callable[..., dict]] | None = None,
        render_video: Callable[..., dict] | None = None,
        video_dir: str | Path | None = None,
        max_age_minutes: int | None = None,
        insight: dict | None = None,
        use_insight: bool = True,
        breaking: bool = False,
        reels_only: bool = False,
        gate: dict | None = None) -> dict:
    """한 번 판정하고, 조건이 맞으면 쓰레드·텔레그램·릴스(+인스타)를 발행한다.

    `gate`(sns_schedule.evaluate 결과)를 받으면 슬롯·20시 마감·지표 중복을 먼저 따른다.
    `breaking=True`(긴급속보)는 슬롯·하루 상한·쿨다운을 건너뛰고 텔레그램+쓰레드+릴스를
    지금 바로 올린다 — 단, 같은 이슈 키와 오늘 다룬 지표는 다시 올리지 않는다.
    어떤 실패에서도 예외를 올리지 않는다 — collector 안에서 불려도 수집을 멈추지 않는다.
    """
    now = now or config.now_kst()
    day = now.date()
    path = Path(state_path) if state_path else state_file()
    if market is None:
        try:
            market = sns_studio.market_snapshot("live" if not dry_run else "cache")
        except Exception as exc:  # noqa: BLE001
            log(f"시세 확인 실패 — 급변 감지 없이 진행: {exc}")
            market = {}
    blocked_topics = [str(x) for x in ((gate or {}).get("topic_used") or []) if x]
    if gate is not None and not dry_run and not force:
        if gate.get("mode") not in ("general", "breaking", ""):
            return {**empty_run_result(day, now), "status": "skipped",
                    "reason": gate.get("reason") or "gate_closed",
                    "summary": f"발행 게이트: {gate.get('summary') or '지금은 발행 시간이 아닙니다'}",
                    "gate": {"mode": gate.get("mode"), "reason": gate.get("reason")},
                    "dry_run": dry_run}
    state = normalize_state(load_state(path), now)
    if reels_only and not dry_run:
        return _reels_only_run(issue=None, market=market, posts=posts, now=now, day=day,
                              state=state, path=path, video_dir=video_dir,
                              render_video=render_video, insight=insight,
                              use_insight=use_insight, publish_map=publish_map)
    decision = decide(state, now=now, force=force, ignore_cooldown=ignore_cooldown,
                      posts=posts, market=market, max_age_minutes=max_age_minutes,
                      bypass_limits=breaking, blocked_topics=blocked_topics)
    result: dict[str, Any] = {
        "ok": True,
        "posted": False,
        "status": "skipped",
        "reason": decision["reason"],
        "detail": decision.get("detail", ""),
        "date": day.isoformat(),
        "now": config.iso_kst(now),
        "count": decision["count"],
        "limit": decision["limit"],
        "quota_left": decision["quota_left"],
        "cooldown_left_s": decision["cooldown_left_s"],
        "issue": decision.get("issue"),
        "candidates": decision.get("candidates", []),
        "channels": {},
        "texts": {},
        "video": None,
        "dry_run": dry_run,
        "breaking": bool(breaking),
    }
    if not decision["publish"]:
        result["summary"] = decision.get("detail") or decision["reason"]
        return result

    ready = readiness()
    result["channel_readiness"] = ready
    result["social"] = social_quota(state, now)
    if not dry_run and not any_ready(ready):
        result.update({"reason": "no_credentials", "missing": _missing_channels(),
                       "summary": "발행 채널 자격증명 없음",
                       "hint": ("THREADS_ACCESS_TOKEN · TELEGRAM_BOT_TOKEN+TELEGRAM_CHANNEL_ID · "
                                "INSTAGRAM_ACCESS_TOKEN+IG_USER_ID 중 하나를 .env 에 넣으면 자동 발행됩니다.")})
        return result

    if dry_run:
        bundle = market_bundle(market, posts, live=False)
        content = build_content(decision.get("issue"), bundle, day)
        preview_insight = insight if insight is not None else (
            insight_for_reels(state, market=bundle, chart=False) if use_insight else None)
        script = prepare_reels_script(
            decision.get("issue"), bundle, day,
            recent_templates=state.get("recent_reel_templates"),
            recent_memes=state.get("recent_meme_assets"),
            recent_giphy=state.get("recent_giphy_ids"),
            insight=preview_insight)
        result.update({
            "status": "dry_run",
            "texts": content,
            "reels": {"hook": script.get("hook"), "caption": script.get("caption"),
                      "template_id": script.get("template_id"),
                      "template_name": script.get("template_name"),
                      "giphy_queries": script.get("giphy_queries"),
                      "insight_id": script.get("insight_id"),
                      "chart_path": script.get("chart_path"),
                      "punch_data": script.get("punch_data"),
                      "punch_line": script.get("punch_line"),
                      "planned_path": str((Path(video_dir) if video_dir else
                                           config.REELS_MEDIA_DIR) / f"{reel_stem(now)}.mp4")},
            "summary": "dry-run — 네트워크·상태 변경 없음",
        })
        if with_video:
            render = render_video or generate_reel
            kwargs: dict[str, Any] = {}
            if preview_insight is not None and _accepts_kwarg(render, "insight"):
                kwargs["insight"] = preview_insight
            video = render(decision.get("issue"), bundle, day,
                           out_dir=video_dir or config.REELS_MEDIA_DIR, stem=reel_stem(now), **kwargs)
            result["video"] = {k: video.get(k) for k in ("ok", "status", "path", "url", "error",
                                                          "image_source", "image_models")}
        return result

    lock = _FileLock(config.DATA_DIR / "sns_autopilot.lock") if use_lock else None
    if lock is not None:
        lock.__enter__()
        if not lock.acquired:
            result.update({"status": "skipped", "reason": "locked",
                           "summary": "다른 발행 실행이 진행 중입니다"})
            return result
    try:
        # 잠금 뒤 상태를 다시 읽어 다른 실행이 먼저 올렸는지 확인한다.
        state = normalize_state(load_state(path), now)
        decision = decide(state, now=now, force=force, ignore_cooldown=ignore_cooldown,
                          posts=posts, market=market, max_age_minutes=max_age_minutes,
                          bypass_limits=breaking, blocked_topics=blocked_topics)
        if not decision["publish"]:
            result.update({"status": "skipped", "reason": decision["reason"],
                           "detail": decision.get("detail", ""),
                           "summary": decision.get("detail") or decision["reason"]})
            return result
        issue = decision.get("issue")
        result["issue"] = issue

        bundle = market_bundle(market, posts, live=True)
        content = build_content(issue, bundle, day)
        result["texts"] = content
        publishers: dict[str, Callable[..., dict]] = {"threads": publish_threads,
                                                      "telegram": publish_telegram}
        publishers.update(publish_map or {})

        # 텔레그램·쓰레드는 합산 하루 2건(인사이트 발행분 포함) — 넘었으면 두 채널만 건너뛴다.
        # 인스타 릴스는 별도 상한(2건)·쿨다운을 그대로 쓰므로 남아 있으면 오늘도 올린다.
        social = social_quota(state, now)
        result["social"] = social
        social_allow = social["allow"] or breaking      # 긴급속보는 합산 상한도 건너뛴다

        results: dict[str, dict] = {}
        # ① 쓰레드
        if not social_allow and ready["threads"]["ready"]:
            results["threads"] = {"ok": False, "status": "skipped", "reason": "daily_limit",
                                  "detail": (f"텔레그램·쓰레드 합산 {social['count']}/{social['limit']}건"
                                             " — 인사이트 발행 포함")}
        elif ready["threads"]["ready"]:
            try:
                results["threads"] = publishers["threads"](content["threads"]["text"])
            except Exception as exc:  # noqa: BLE001
                results["threads"] = {"ok": False, "status": "error", "error": str(exc)}
            log(f"쓰레드: {(results['threads'].get('status'))} {results['threads'].get('error') or ''}".strip())
        else:
            results["threads"] = {"ok": False, "status": "skipped", "reason": "missing_credentials",
                                  "missing": ready["threads"]["missing"]}

        # ② 텔레그램
        if not social_allow and ready["telegram"]["ready"]:
            results["telegram"] = {"ok": False, "status": "skipped", "reason": "daily_limit",
                                   "detail": (f"텔레그램·쓰레드 합산 {social['count']}/{social['limit']}건"
                                              " — 인사이트 발행 포함")}
        elif ready["telegram"]["ready"]:
            try:
                results["telegram"] = publishers["telegram"](content["telegram"]["text"])
            except Exception as exc:  # noqa: BLE001
                results["telegram"] = {"ok": False, "status": "error", "error": str(exc)}
            log(f"텔레그램: {(results['telegram'].get('status'))} {results['telegram'].get('error') or ''}".strip())
        else:
            results["telegram"] = {"ok": False, "status": "skipped", "reason": "missing_credentials",
                                   "missing": ready["telegram"]["missing"]}

        # ③ 릴스 MP4 + 인스타 업로드 — 긴급속보는 토큰 설정과 무관하게 렌더까지 한다
        want_video = True if breaking else (with_video if with_video is not None else (
            ready["instagram"]["ready"] or
            str(os.environ.get("SNS_AUTOPILOT_VIDEO", "")).lower() in ("1", "true", "always", "yes")))
        reel_results, video_meta = _reel_step(
            issue=issue, bundle=bundle, day=day, now=now, state=state, ready=ready,
            publishers=publishers, video_dir=video_dir, render_video=render_video,
            insight=insight, use_insight=use_insight, want_video=want_video,
            fallback_caption=(content.get("threads") or {}).get("text") or "")
        results.update(reel_results)
        result["video"] = video_meta

        result["channels"] = {k: _result_brief(v) for k, v in results.items()}
        success = _published_any(results)

        if success:
            state = normalize_state(load_state(path), now)
            state["count"] = int(state.get("count") or 0) + 1
            state["last_post_at"] = config.iso_kst(now)
            keys = list(state.get("posted_keys") or [])
            if issue and issue["key"] not in keys:
                keys.append(issue["key"])
            state["posted_keys"] = keys[-POSTED_KEYS_KEEP:]
            entry = {
                "at": config.iso_kst(now),
                "key": issue["key"] if issue else None,
                "headline": issue.get("headline") if issue else None,
                "channels": {k: (v.get("status") or "") for k, v in results.items()},
                "video": (result.get("video") or {}).get("path"),
            }
            video_meta = result.get("video") or {}
            _remember_reel(state, video_meta)
            entry["template_id"] = video_meta.get("template_id")
            entry["giphy_ids"] = video_meta.get("giphy_ids") or []
            entry["insight_id"] = video_meta.get("insight_id")
            state["history"] = (list(state.get("history") or []) + [entry])[-HISTORY_KEEP:]
            state["last_result"] = entry
            save_state(state, path)
            result.update({"posted": True, "status": "published", "count": state["count"],
                           "last_post_at": state["last_post_at"]})
        else:
            reasons = {str((info or {}).get("reason") or "failed") for info in results.values()}
            if not social_allow and reasons <= {"daily_limit", "missing_credentials",
                                                "video_disabled"}:
                result.update({"posted": False, "status": "skipped", "reason": "daily_limit",
                               "detail": (f"텔레그램·쓰레드 합산 {social['count']}/{social['limit']}건"
                                           " — 인스타 릴스도 올라가지 못했습니다")})
            else:
                result.update({"posted": False, "status": "failed",
                               "reason": "all_channels_failed"})
        result["summary"] = _summary(results)
        return result
    except Exception as exc:  # noqa: BLE001 — 자동화가 수집·서버를 멈추지 않게
        log(f"발행 중 예외: {exc}")
        result.update({"ok": False, "posted": False, "status": "failed",
                       "reason": "exception", "error": str(exc),
                       "summary": f"예외로 중단: {exc}"})
        return result
    finally:
        if lock is not None:
            lock.__exit__(None, None, None)


# ------------------------------------------------------------------ 상태 조회
def status(now: datetime | None = None, state_path: str | Path | None = None) -> dict:
    now = now or config.now_kst()
    path = Path(state_path) if state_path else state_file()
    state = normalize_state(load_state(path), now)
    ready = readiness()
    return {
        "ok": True,
        "now": config.iso_kst(now),
        "date": state.get("date"),
        "count": int(state.get("count") or 0),
        "limit": daily_limit(),
        "quota_left": quota_left(state),
        "social": social_quota(state, now),
        "last_post_at": state.get("last_post_at"),
        "cooldown_hours": cooldown_hours(),
        "cooldown_left_s": cooldown_remaining(state, now),
        "next_eligible_at": next_eligible_at(state, now),
        "posted_keys": (state.get("posted_keys") or [])[-8:],
        "history": (state.get("history") or [])[-3:],
        "recent_reel_templates": (state.get("recent_reel_templates") or [])[-8:],
        "recent_giphy_ids": (state.get("recent_giphy_ids") or [])[-8:],
        "recent_meme_assets": (state.get("recent_meme_assets") or [])[-8:],
        "recent_insight_ids": (state.get("recent_insight_ids") or [])[-8:],
        "insights": _insights_status(),
        "schedule": _schedule_status(),
        "channels": ready,
        "instagram": ig_reels_publish.check_setup(),
        "reels_dir": str(config.REELS_MEDIA_DIR),
        "public_base_url": config.PUBLIC_BASE_URL,
        "state_file": str(path),
    }


def _schedule_status() -> dict:
    """발행 게이트 현황(오늘 슬롯·사용 여부) — 실패해도 상태 조회를 막지 않는다."""
    try:
        import sns_schedule

        return sns_schedule.status()
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)[:120]}


def _insights_status() -> dict:
    """온체인 인사이트 수집 현황(관리자 콘솔) — 실패해도 상태 조회를 막지 않는다."""
    try:
        import insights_collector

        state = insights_collector.load_seen()
        cached = insights_collector.load_cache()
        return {
            "seen": len(state.get("ids") or []),
            "last_check": state.get("last_check"),
            "last_publish": state.get("last_publish"),
            "cached": len(cached),
            "latest": ({"title": cached[0].summary.get("title") or cached[0].title[:40],
                        "published_at": cached[0].published_at,
                        "image": bool(cached[0].image_path)} if cached else None),
            "history": (state.get("history") or [])[-2:],
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)[:120]}


def _print_status(info: dict) -> None:
    channels = info.get("channels") or {}
    print(f"오늘({info['date']}) 발행 {info['count']}/{info['limit']}건 · 남은 {info['quota_left']}건")
    social = info.get("social") or {}
    if social:
        print(f"텔레그램·쓰레드 합산: {social.get('count', 0)}/{social.get('limit', 0)}건 "
              f"(인사이트 발행 포함)")
    if info["cooldown_left_s"]:
        print(f"쿨다운 남음: {info['cooldown_left_s'] // 60}분 (최소 {info['cooldown_hours']:g}시간 간격)")
    print(f"마지막 발행: {info.get('last_post_at') or '—'}")
    for channel, label in (("threads", "쓰레드"), ("telegram", "텔레그램"), ("instagram", "인스타")):
        state = channels.get(channel) or {}
        print(f"  {label:<4} " + ("준비됨" if state.get("ready")
                                  else "미설정: " + ", ".join(state.get("missing") or [])))
    ig = info.get("instagram") or {}
    if ig.get("missing"):
        print(f"인스타 안내: {ig.get('hint')}")
    if info.get("posted_keys"):
        print("최근 이슈 키: " + ", ".join(info["posted_keys"][-4:]))


def _print_run(result: dict) -> None:
    print(f"판정: {result.get('status')} · {result.get('reason') or ''} {result.get('detail') or ''}".rstrip())
    texts = result.get("texts") or {}
    if texts.get("threads"):
        print("\n--- 쓰레드 ---")
        print(texts["threads"]["text"])
    if texts.get("telegram") and result.get("status") == "dry_run":
        print("\n--- 텔레그램 ---")
        print(texts["telegram"]["text"])
    reels = result.get("reels") or {}
    if reels:
        print("\n--- 릴스 ---")
        print(f"후킹: {reels.get('hook')}")
        print(f"펀치: {reels.get('punch_data')} / {reels.get('punch_line')}")
        print(f"저장 예정: {reels.get('planned_path')}")
    if result.get("channels"):
        print("\n--- 채널 결과 ---")
        for key, value in result["channels"].items():
            print(f"  {key}: {value}")
    if result.get("summary"):
        print(f"\n요약: {result['summary']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClareDEX SNS 오토파일럿 (하루 최대 2회 유동 발행)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("status", help="오늘 발행 횟수·쿨다운·채널 설정 상태")
    sub.add_parser("check", help="발행 준비 상태만 확인")
    run_parser = sub.add_parser("run", help="속보·급변 판정 후 발행")
    run_parser.add_argument("--force", action="store_true", help="새 이슈가 없어도 1건 발행")
    run_parser.add_argument("--dry-run", action="store_true", help="네트워크·상태 변경 없이 미리보기")
    run_parser.add_argument("--with-video", action="store_true", help="dry-run 에서도 MP4 렌더")
    run_parser.add_argument("--ignore-cooldown", action="store_true", help="쿨다운 무시(수동 테스트)")
    parser.add_argument("--json", action="store_true", help="JSON 으로 출력")
    args = parser.parse_args(argv)

    command = args.command or "status"
    if command in ("status", "check"):
        info = status()
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            _print_status(info)
        return 0 if (command == "status" or any(c.get("ready") for c in info["channels"].values())) else 1

    result = run(force=getattr(args, "force", False), dry_run=getattr(args, "dry_run", False),
                 with_video=(getattr(args, "with_video", False) or None),
                 ignore_cooldown=getattr(args, "ignore_cooldown", False))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        _print_run(result)
    if result.get("status") in ("published", "dry_run"):
        return 0
    return 0 if result.get("status") == "skipped" and result.get("reason") in (
        "daily_limit", "cooldown", "no_new_issue", "no_credentials", "locked") else 1


if __name__ == "__main__":
    raise SystemExit(main())
