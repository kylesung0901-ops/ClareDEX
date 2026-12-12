"""P2 — 게이팅 · 개인화 · 운영 점검의 계산 레이어.

이 모듈은 화면·API가 함께 쓰는 순수 계산을 모은다. DB 쓰기는 db.py, HTTP는 server.py 가 맡는다.

1) 게이팅: 카드(card.py)의 필드를 비회원 / 무료 회원 / Pro 노출 규칙으로 잘라 준다.
   - 속보 지연 장벽은 쓰지 않는다. 결론·출처·확인 시각은 누구나 본다.
   - 비회원: 숫자는 첫 1개만, 과거 기록은 표본 수만, 다음 확인 시점은 1개만, 복기는 T+10분만.
2) 개인화: 관심종목 알림 규칙 · 아침 8시 맞춤 브리핑 · 내 종목 캘린더(ICS).
3) 운영 점검: 놓친 사건 탐지 · 컴플라이언스 점검.

값을 모르면 비워 두고 지어내지 않는다. 방향 단정(호재·악재·매수·매도·목표가)은 쓰지 않는다.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

import config

GUEST = "guest"
MEMBER = "member"
PRO = "pro"          # 출시 준비 중 — 지금은 member 와 같은 노출 + 확장 안내만 다르다.

BRIEFING_HOUR = 8    # 사용자 결정(2026-12-05): 아침 브리핑은 08:00 KST 하나로 통일한다.

GRADE_SCOPES = ("S_only", "S_and_A")
GRADE_SCOPE_LABELS = {"S_only": "S등급만", "S_and_A": "S+A등급"}
DELIVERY_MODES = ("instant", "daily_digest")
DELIVERY_MODE_LABELS = {"instant": "실시간", "daily_digest": "아침 8시 요약"}


def tier_of(user: dict | None) -> str:
    """로그인 세션 → 노출 등급. Pro 는 아직 판매 전이므로 member 와 같게 본다."""
    return MEMBER if user else GUEST


# ---------------------------------------------------------------- 관심종목 카탈로그

# 종목 검색용 기본 카탈로그 — DART corp_code·티커·코인 심볼을 같은 키로 묶는다.
# 실제 공시가 들어오면 DB 글의 affected_assets(회사명)가 검색 결과에 함께 붙는다.
ASSET_CATALOG: tuple[dict, ...] = (
    {"symbol": "BTC", "name": "비트코인", "market": "코인", "kind": "coin", "aliases": ("BTC", "비트코인", "비트")},
    {"symbol": "ETH", "name": "이더리움", "market": "코인", "kind": "coin", "aliases": ("ETH", "이더리움")},
    {"symbol": "XRP", "name": "리플", "market": "코인", "kind": "coin", "aliases": ("XRP", "리플")},
    {"symbol": "SOL", "name": "솔라나", "market": "코인", "kind": "coin", "aliases": ("SOL", "솔라나")},
    {"symbol": "DOGE", "name": "도지코인", "market": "코인", "kind": "coin", "aliases": ("DOGE", "도지")},
    {"symbol": "AAPL", "name": "애플", "market": "미국", "kind": "stock", "aliases": ("AAPL", "애플")},
    {"symbol": "NVDA", "name": "엔비디아", "market": "미국", "kind": "stock", "aliases": ("NVDA", "엔비디아")},
    {"symbol": "TSLA", "name": "테슬라", "market": "미국", "kind": "stock", "aliases": ("TSLA", "테슬라")},
    {"symbol": "MSFT", "name": "마이크로소프트", "market": "미국", "kind": "stock", "aliases": ("MSFT", "마이크로소프트")},
    {"symbol": "AMZN", "name": "아마존", "market": "미국", "kind": "stock", "aliases": ("AMZN", "아마존")},
    {"symbol": "삼성전자", "name": "삼성전자", "market": "국내", "kind": "stock",
     "corp_code": "00126380", "aliases": ("삼성전자", "005930")},
    {"symbol": "SK하이닉스", "name": "SK하이닉스", "market": "국내", "kind": "stock",
     "corp_code": "00164779", "aliases": ("SK하이닉스", "000660")},
    {"symbol": "현대차", "name": "현대차", "market": "국내", "kind": "stock",
     "corp_code": "00164742", "aliases": ("현대차", "005380")},
    {"symbol": "NAVER", "name": "NAVER", "market": "국내", "kind": "stock",
     "corp_code": "00266961", "aliases": ("NAVER", "네이버", "035420")},
    {"symbol": "카카오", "name": "카카오", "market": "국내", "kind": "stock",
     "corp_code": "00258801", "aliases": ("카카오", "035720")},
    {"symbol": "연준·금리", "name": "연준·금리", "market": "매크로", "kind": "macro",
     "aliases": ("연준", "FOMC", "CPI", "금리", "고용보고서")},
    {"symbol": "코스피", "name": "코스피", "market": "국내", "kind": "index", "aliases": ("코스피", "KOSPI")},
    {"symbol": "나스닥", "name": "나스닥", "market": "미국", "kind": "index", "aliases": ("나스닥", "NASDAQ")},
)

# 시총 상위 종목 — 공시가 났는데 우리 글이 없으면 '놓친 사건'으로 알린다.
TOP_CAP_WATCH = ("삼성전자", "SK하이닉스", "현대차", "NAVER", "카카오")


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().upper()


def search_assets(query: str, extra: Iterable[str] = ()) -> list[dict]:
    """이름 · 티커 · corp_code 로 종목을 찾는다. DB에만 있는 회사명도 결과에 붙인다."""
    q = _norm(query)
    hits: list[dict] = []
    seen: set[str] = set()
    if not q:
        return [dict(a) for a in ASSET_CATALOG]
    for asset in ASSET_CATALOG:
        hay = [_norm(asset["symbol"]), _norm(asset["name"]), _norm(asset.get("corp_code"))]
        hay += [_norm(x) for x in asset.get("aliases") or ()]
        if any(q in h for h in hay if h):
            entry = {k: v for k, v in asset.items() if k != "aliases"}
            hits.append(entry)
            seen.add(asset["symbol"])
    for name in extra:
        label = str(name or "").strip()
        if not label or label in seen:
            continue
        if q in _norm(label):
            hits.append({"symbol": label, "name": label, "market": "국내", "kind": "stock"})
            seen.add(label)
    return hits[:20]


def asset_label(symbol: str, extra: Iterable[str] = ()) -> dict:
    """심볼 → 화면용 이름/시장. 카탈로그에 없으면 DB 회사명 그대로."""
    for asset in ASSET_CATALOG:
        if asset["symbol"] == symbol:
            return {k: v for k, v in asset.items() if k != "aliases"}
    for name in extra:
        if str(name) == symbol:
            return {"symbol": symbol, "name": symbol, "market": "국내", "kind": "stock"}
    return {"symbol": symbol, "name": symbol, "market": "", "kind": "stock"}


# ---------------------------------------------------------------- 게이팅

def _num_display(num: dict) -> str:
    import card as card_schema

    return str(num.get("display") or card_schema.fmt_num(num.get("actual"), num.get("unit")) or "")


def _compare_line(num: dict) -> str:
    import card as card_schema

    parts = []
    if num.get("consensus") is not None:
        parts.append("예상 " + card_schema.fmt_num(num.get("consensus"), num.get("unit")))
    if num.get("previous") is not None:
        parts.append("직전 " + card_schema.fmt_num(num.get("previous"), num.get("unit")))
    return " · ".join(parts)


def numbers_view(card: dict | None, tier: str = GUEST) -> dict:
    """핵심 숫자 — 비회원은 첫 1개만 열고 나머지는 흐린 자리표시자로 남긴다."""
    numbers = [n for n in (card or {}).get("numbers") or [] if isinstance(n, dict)]
    if not numbers:
        return {"items": [], "locked_count": 0, "teaser": "", "cta": ""}
    open_count = len(numbers) if tier != GUEST else 1
    items = []
    for idx, num in enumerate(numbers):
        locked = idx >= open_count
        items.append({
            "label": str(num.get("label") or ""),
            "display": "" if locked else _num_display(num),
            "compare": "" if locked else _compare_line(num),
            "derived": "" if locked else str(num.get("derived") or ""),
            "source_field": str(num.get("source_field") or ""),
            "locked": locked,
            "placeholder": "•••" if locked else "",
        })
    locked_count = len(numbers) - open_count
    history_n = ((card or {}).get("history") or {}).get("n")
    teaser = ""
    cta = ""
    if locked_count:
        tail = f" 과거 {history_n}회 기록이 더 있습니다." if history_n else ""
        teaser = (f"나머지 숫자 {locked_count}개와{tail or ' 계산 근거가 더 있습니다.'} "
                  "휴대폰 인증 한 번이면 계속 무료로 열립니다.").replace("와 과거", "와 과거")
        cta = "무료로 전체 보기"
    return {"items": items, "locked_count": locked_count, "teaser": teaser, "cta": cta}


def history_view(card: dict | None, tier: str = GUEST) -> dict | None:
    """과거 기록 — 비회원은 표본 수만, 회원은 중앙값·범위·산식까지."""
    history = (card or {}).get("history")
    if not isinstance(history, dict) or history.get("median") is None:
        return None
    n = history.get("n")
    if tier == GUEST:
        return {
            "locked": True,
            "n": n,
            "period": history.get("period"),
            "teaser": f"과거 {n}회 기록 있음" if n else "과거 기록 있음",
            "cta": "전체 기록 보기",
            "disclaimer": "과거 사례이며 미래를 예측하지 않습니다",
        }
    return {
        "locked": False,
        "basis": history.get("basis"),
        "n": n,
        "period": history.get("period"),
        "metric": history.get("metric"),
        "median": history.get("median"),
        "min": history.get("min"),
        "max": history.get("max"),
        "up": history.get("up"),
        "down": history.get("down"),
        "formula": history.get("formula"),
        "disclaimer": history.get("disclaimer") or "과거 사례이며 미래를 예측하지 않습니다",
    }


def checkpoints_view(card: dict | None, tier: str = GUEST) -> dict:
    """다음 확인 시점 — 비회원 1개, 회원 전체 + 캘린더 추가."""
    points = [p for p in (card or {}).get("next_checkpoints") or [] if isinstance(p, dict) and p.get("what")]
    open_count = len(points) if tier != GUEST else min(1, len(points))
    items = []
    for idx, point in enumerate(points):
        items.append({
            "when_kst": point.get("when_kst"),
            "what": point.get("what"),
            "source_url": point.get("source_url"),
            "locked": idx >= open_count,
        })
    return {
        "items": items,
        "locked_count": len(points) - open_count,
        "calendar_cta": "내 캘린더에 추가" if tier != GUEST else "",
        "teaser": (f"다음 확인 시점 {len(points) - open_count}개가 더 있습니다." if len(points) > open_count else ""),
    }


def recap_view(recap: Any, tier: str = GUEST) -> dict:
    """발표 후 복기 — 비회원 T+10분, 회원 T+1시간·24시간까지."""
    rows = recap if isinstance(recap, list) else []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        offset = int(row.get("offset_minutes") or 0)
        if tier == GUEST and offset > 10:
            continue
        out.append(row)
    hidden = max(0, len([r for r in rows if isinstance(r, dict)]) - len(out))
    return {"items": out, "hidden_count": hidden,
            "teaser": "1시간·24시간 복기는 무료 회원에게 열립니다." if hidden else ""}


def gated_card(card: dict | None, tier: str = GUEST) -> dict:
    """화면·SSR·API 공통 — 등급별로 잘라 낸 카드 묶음."""
    if not isinstance(card, dict):
        return {"numbers": numbers_view(None, tier), "history": None,
                "next_checkpoints": checkpoints_view(None, tier), "context": [],
                "affected": [], "confidence": None}
    return {
        "one_line": card.get("one_line"),
        "what_happened": card.get("what_happened"),
        "numbers": numbers_view(card, tier),
        "history": history_view(card, tier),
        "next_checkpoints": checkpoints_view(card, tier),
        "context": [str(c) for c in card.get("context") or [] if str(c).strip()] if tier != GUEST
                   else [str(c) for c in (card.get("context") or [])[:1] if str(c).strip()],
        "affected": [a for a in card.get("affected") or [] if isinstance(a, dict)],
        "confidence": card.get("confidence"),
        "importance": card.get("importance"),
        "importance_reason": card.get("importance_reason"),
        "type": card.get("type"),
        "source": card.get("source"),
        "timeline": card.get("timeline") or [],
        "disclaimer_set": card.get("disclaimer_set"),
        "tier": tier,
    }


def watch_upsell(symbol: str, name: str | None = None) -> dict:
    """관심종목 별표 클릭(비회원) 문구 — 결핍형."""
    label = name or symbol
    return {
        "symbol": symbol,
        "headline": f"{label}에 새 공시가 뜨면 바로 알려 드릴까요?",
        "body": "밤사이 공시는 아침 8시에 한 장으로 모아 드립니다.",
        "cta": "이 종목 알림 켜기",
    }


def change_upsell(change_pct: float | None, symbol: str = "BTC") -> dict:
    """급변 글(비회원) 문구 — 지금 값과 함께 무엇이 더 보이는지."""
    pct = f"{change_pct:+.2f}%" if isinstance(change_pct, (int, float)) else "지금"
    return {
        "symbol": symbol,
        "headline": f"지금 {pct}.",
        "body": "펀딩비·미결제약정·김프가 같이 어떻게 바뀌었는지 한 화면에.",
        "cta": "실시간 지표 알림 켜기",
    }


def event_upsell(event: dict, history_n: int | None = None) -> dict:
    """일정 D-1 카드 문구 — 지난 발표 뒤 기록이 있다는 사실만 말한다."""
    when = str(event.get("datetime_kst") or "")[11:16]
    title = event.get("title") or "공식 발표"
    sample = f"지난 {history_n}번 발표 뒤" if history_n else "지난 발표 뒤"
    return {
        "headline": f"{'내일 ' if event.get('d_day') == 'D-1' else ''}{when} {title}.",
        "body": f"{sample} BTC가 1시간 동안 어떻게 움직였는지 기록이 있습니다(과거 사례).",
        "cta": "발표 10분 전 알림 + 기록 보기",
    }


# ---------------------------------------------------------------- 관심종목 알림 규칙

def normalize_rule(raw: dict | None) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    scope = str(raw.get("grade_scope") or "S_and_A")
    if scope not in GRADE_SCOPES:
        scope = "S_and_A"
    mode = str(raw.get("delivery_mode") or "instant")
    if mode not in DELIVERY_MODES:
        mode = "instant"
    types = raw.get("types")
    if isinstance(types, str):
        types = [types]
    types = [str(t).strip() for t in (types or []) if str(t).strip()][:8]
    quiet_start = _hhmm(raw.get("quiet_start"), "22:00")
    quiet_end = _hhmm(raw.get("quiet_end"), "07:00")
    return {"grade_scope": scope, "grade_scope_label": GRADE_SCOPE_LABELS[scope],
            "types": types, "delivery_mode": mode,
            "delivery_mode_label": DELIVERY_MODE_LABELS[mode],
            "quiet_start": quiet_start, "quiet_end": quiet_end}


def _hhmm(value: Any, default: str) -> str:
    text = str(value or "").strip()
    return text if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", text) else default


def rule_summary(rules: list[dict], watchlist: list[str]) -> dict:
    """회원 화면용 — 종목별 규칙이 없으면 기본 규칙 하나로 보여 준다."""
    by_symbol = {str(r.get("symbol")): r for r in rules if r.get("symbol")}
    return {
        "watchlist": list(watchlist),
        "rules": [by_symbol.get(s, {"symbol": s, **normalize_rule(None)}) for s in watchlist],
        "default": normalize_rule(rules[0] if rules else None),
        "note": "등급·유형·조용 시간은 종목별로 저장할 수 있습니다. 알림은 단방향(푸시·회신 불가)입니다.",
    }


# ---------------------------------------------------------------- 아침 브리핑 (08:00)

REACTION_KIND_BY_WATCH = {"고용보고서": "employment", "CPI": "cpi", "FOMC": "fomc", "연준·금리": "fomc"}


def _post_numbers_line(post: dict, limit: int = 2) -> str:
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    bits = []
    for num in (card.get("numbers") or [])[:limit]:
        if not isinstance(num, dict):
            continue
        value = _num_display(num)
        if value:
            bits.append(f"{num.get('label')} {value}")
    return " · ".join(bits)


def _post_brief(post: dict) -> dict:
    return {
        "id": post.get("id"),
        "title": post.get("title"),
        "one_line": post.get("one_line") or (post.get("card") or {}).get("one_line") or post.get("conclusion"),
        "numbers": _post_numbers_line(post),
        "importance": post.get("importance"),
        "source_name": post.get("source_name"),
        "verified_at": post.get("verified_at"),
        "permalink": f"/p/{post.get('id')}" if post.get("id") else "",
    }


def personal_briefing(conn, user: dict, *, market: dict | None = None,
                      now: datetime | None = None, posts: list[dict] | None = None,
                      reaction: dict | None = None) -> dict:
    """회원 한 명의 아침 8시 브리핑.

    ① 밤사이 내 종목 공시(숫자 카드) ② 오늘 일정 D-day·과거 기록
    ③ 코인 3칸 변화 ④ 어제 발표 복기 한 줄.
    """
    import briefing
    import db

    now = now or config.now_kst()
    # 발송 대상 목록은 가벼운 행(관심종목 없음)일 수 있다 — 회원 전체 행을 다시 읽는다.
    if not user.get("watchlist") and user.get("id"):
        full = db.get_user_by_id(conn, int(user["id"]))
        if full:
            user = full
    prefs = db.member_preferences(user)
    watchlist = prefs.get("watchlist") or []
    if posts is None:
        posts = db.list_posts(conn, limit=200)
    base = briefing.build_briefing(conn, user=user, market=market, now=now)
    since = now - timedelta(hours=18)
    overnight = []
    for post in posts:
        try:
            when = config.parse_kst(str(post.get("published_at") or post.get("verified_at") or ""))
        except Exception:  # noqa: BLE001
            continue
        if when < since or when > now:
            continue
        hits = db.post_watch_assets(post, watchlist)
        if not hits:
            continue
        entry = _post_brief(post)
        entry["assets"] = hits
        overnight.append(entry)
    overnight.sort(key=lambda p: str(p.get("verified_at") or ""), reverse=True)

    events = []
    for event in (base.get("today_events") or []) + (base.get("upcoming_events") or []):
        watch_key = str(event.get("watch") or "")
        if watchlist and watch_key and not any(
                watch_key in a or a in watch_key for a in watchlist):
            continue
        item = dict(event)
        kind = REACTION_KIND_BY_WATCH.get(watch_key)
        n = None
        if reaction:
            for kind_item in reaction.get("kinds") or []:
                if kind_item.get("kind") == kind:
                    n = kind_item.get("computed_count") or kind_item.get("event_count")
        item["history_n"] = n
        events.append(item)

    items = {i.get("key"): i for i in (market or {}).get("items") or []}
    values = (market or {}).get("values") or {}
    coins = []
    for key, symbol, label in (("btc_krw", "BTC", "BTC"), ("eth_krw", "ETH", "ETH")):
        item = items.get(key) or {}
        if item:
            coins.append({"symbol": symbol, "label": label, "price": item.get("display"),
                          "change_pct": item.get("delta"), "source": item.get("source"),
                          "as_of": item.get("as_of")})
    kimp = values.get("kimp_pct")
    if kimp is not None:
        coins.append({"symbol": "김프", "label": "김치프리미엄",
                      "price": f"{float(kimp):+.2f}pp", "change_pct": None, "source": "업비트·바이낸스"})

    recap_line = "어제 기록된 발표 복기가 아직 없습니다."
    try:
        recap = briefing.build_recap(conn, now=now, allow_fetch=False)
    except Exception:  # noqa: BLE001
        recap = {"cards": []}
    for card in recap.get("cards") or []:
        released = str(card.get("released_at") or "")
        if not released or released[:10] != (now - timedelta(days=1)).strftime("%Y-%m-%d"):
            continue
        entry = next((o for o in card.get("offsets") or []
                      if o.get("offset_minutes") == 60 and o.get("btc_pct") is not None), None)
        if entry:
            recap_line = (f"{card.get('title')} 발표 뒤 1시간 BTC {entry['btc_pct']:+.2f}% "
                          "— 같은 시간대 기록입니다(과거 사례, 원인 단정 아님).")
            break
        recap_line = f"{card.get('title')} 발표 복기는 기록 중입니다."
        break

    personal = {
        "ok": True,
        "member": True,
        "time_kst": f"{BRIEFING_HOUR:02d}:00",
        "format_title": base.get("format_title") or "오늘 확인할 항목",
        "date_kst": base.get("date_kst"),
        "title": f"아침 {BRIEFING_HOUR}시 · 내 종목 한 장",
        "generated_at": config.iso_kst(now),
        "watchlist": watchlist,
        "overnight": {
            "label": "밤사이 내 종목 공시",
            "count": len(overnight),
            "items": overnight[:5],
            "empty": "밤사이 내 관심종목에 새 공시가 없었습니다." if not overnight else "",
        },
        "events": events[:4],
        "coins": coins,
        "recap_line": recap_line,
        "delivery": {
            "mode": prefs.get("delivery_mode") or "instant",
            "mode_label": DELIVERY_MODE_LABELS.get(prefs.get("delivery_mode") or "instant"),
            "quiet_hours": prefs.get("quiet_hours"),
            "note": f"아침 브리핑은 매일 {BRIEFING_HOUR:02d}:00 KST에 한 번, 내 종목만 모아 보냅니다.",
        },
        "disclaimer": "개별 종목 조언·매수·매도 제안이 아닙니다. 과거 사례는 미래를 예측하지 않습니다.",
    }
    personal["briefing_lines"] = _personal_lines(personal)
    return personal


def _personal_lines(payload: dict) -> list[str]:
    """텔레그램·푸시에 그대로 넣는 4줄 — 값이 없으면 그 줄을 비우지 않고 '없음'을 말한다."""
    lines: list[str] = []
    overnight = payload.get("overnight") or {}
    if overnight.get("items"):
        lines.append(f"① 밤사이 내 종목 {overnight.get('count')}건")
        for item in overnight["items"][:3]:
            tail = f" — {item['numbers']}" if item.get("numbers") else ""
            lines.append(f"· {item.get('title')}{tail}")
    else:
        lines.append("① " + (overnight.get("empty") or "밤사이 새 공시가 없습니다."))
    if payload.get("events"):
        event = payload["events"][0]
        when = str(event.get("datetime_kst") or "")[11:16]
        lines.append(f"② 오늘 {when} {event.get('title')}")
    else:
        lines.append("② 오늘 예정된 내 종목 일정이 없습니다.")
    if payload.get("coins"):
        lines.append("③ " + " · ".join(f"{c['label']} {c.get('price')}" for c in payload["coins"][:3]))
    lines.append("④ " + str(payload.get("recap_line") or ""))
    return lines


def briefing_text(payload: dict) -> str:
    """텔레그램·푸시용 아침 브리핑 4줄 요약."""
    lines = [f"클레어덱스 · {payload.get('title')} ({payload.get('time_kst')})"]
    overnight = payload.get("overnight") or {}
    if overnight.get("items"):
        lines.append(f"① 밤사이 내 종목 {overnight.get('count')}건")
        for item in overnight["items"][:3]:
            tail = f" — {item['numbers']}" if item.get("numbers") else ""
            lines.append(f"· {item.get('title')}{tail}")
    else:
        lines.append("① " + (overnight.get("empty") or "밤사이 새 공시가 없습니다."))
    if payload.get("events"):
        event = payload["events"][0]
        when = str(event.get("datetime_kst") or "")[11:16]
        lines.append(f"② 오늘 {when} {event.get('title')}")
    else:
        lines.append("② 오늘 예정된 내 종목 일정이 없습니다.")
    if payload.get("coins"):
        lines.append("③ " + " · ".join(f"{c['label']} {c.get('price')}" for c in payload["coins"][:3]))
    lines.append("④ " + str(payload.get("recap_line") or ""))
    lines.append("자세히: /briefing")
    lines.append("개별 투자 상담 불가 · 과거 사례는 미래를 예측하지 않습니다.")
    return "\n".join(lines)


# ---------------------------------------------------------------- 내 종목 캘린더

_DATE_RE = re.compile(r"(20\d{2})[.\-/년\s]*(\d{1,2})[.\-/월\s]*(\d{1,2})")


def parse_checkpoint_date(text: Any) -> str | None:
    """카드의 when_kst('2027년 03월 02일' 등) → YYYY-MM-DD. 못 읽으면 None."""
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        return config.parse_kst(raw).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        pass
    match = _DATE_RE.search(raw)
    if not match:
        return None
    y, m, d = (int(x) for x in match.groups())
    try:
        return datetime(y, m, d).strftime("%Y-%m-%d")
    except ValueError:
        return None


def my_calendar(conn, user: dict, *, now: datetime | None = None,
                posts: list[dict] | None = None, calendar: dict | None = None) -> dict:
    """내 관심종목의 다음 확인 시점(납입일·전환청구 시작일·거래정지 해제 등)을 일정으로 모은다."""
    import db

    now = now or config.now_kst()
    watchlist = db.member_preferences(user).get("watchlist") or []
    if posts is None:
        posts = db.list_posts(conn, limit=300)
    calendar = calendar if isinstance(calendar, dict) else config.load_calendar()
    events: list[dict] = []
    seen: set[str] = set()

    for post in posts:
        card = post.get("card") if isinstance(post.get("card"), dict) else {}
        if not card:
            continue
        hits = db.post_watch_assets(post, watchlist)
        if not hits:
            continue
        for point in card.get("next_checkpoints") or []:
            if not isinstance(point, dict) or not point.get("what"):
                continue
            day = parse_checkpoint_date(point.get("when_kst"))
            if not day or day < now.strftime("%Y-%m-%d"):
                continue
            key = f"{day}|{point.get('what')}"
            if key in seen:
                continue
            seen.add(key)
            events.append({
                "date_kst": day,
                "time_kst": str(point.get("when_kst") or "")[11:16] or "종일",
                "title": str(point.get("what")),
                "asset": hits[0],
                "kind": "checkpoint",
                "source_url": point.get("source_url") or post.get("source_url"),
                "post_id": post.get("id"),
            })

    for event in calendar.get("events") or []:
        watch_key = str(event.get("watch") or "")
        if watchlist and not any(watch_key and (watch_key in a or a in watch_key) for a in watchlist):
            continue
        day = str(event.get("datetime_kst") or "")[:10]
        if not day or day < now.strftime("%Y-%m-%d"):
            continue
        key = f"{day}|{event.get('title')}"
        if key in seen:
            continue
        seen.add(key)
        events.append({
            "date_kst": day,
            "time_kst": str(event.get("datetime_kst") or "")[11:16] or "종일",
            "title": str(event.get("title") or "공식 일정"),
            "asset": watch_key or "공식 일정",
            "kind": "official",
            "source_url": event.get("source_url"),
            "event_id": event.get("id"),
        })

    events.sort(key=lambda e: (e["date_kst"], e["time_kst"]))
    token = db.ensure_calendar_token(conn, int(user["id"]))
    return {
        "ok": True,
        "generated_at": config.iso_kst(now),
        "watchlist": watchlist,
        "count": len(events),
        "events": events[:100],
        "subscribe_url": f"/api/me/calendar.ics?token={token}&v=1" if token else "",
        "note": ("관심종목의 공시 카드에 적힌 다음 확인 시점과 공식 일정만 모읍니다. "
                 "시각이 원문에 없으면 날짜만 표시합니다."),
    }


def _ics_escape(text: Any) -> str:
    raw = str(text if text is not None else "")
    raw = raw.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return raw.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def _ics_fold(line: str) -> str:
    if len(line.encode("utf-8")) <= 73:
        return line
    out, chunk = [], ""
    for ch in line:
        if chunk and len((chunk + ch).encode("utf-8")) > 73:
            out.append(chunk)
            chunk = " " + ch
        else:
            chunk += ch
    out.append(chunk)
    return "\r\n".join(out)


def calendar_ics(events: list[dict], name: str = "클레어덱스 내 종목 일정 (KST)") -> str:
    stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0",
        "PRODID:-//ClareDEX//My Watchlist Calendar//KO", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        _ics_fold("X-WR-CALNAME:" + _ics_escape(name)),
        "X-WR-TIMEZONE:Asia/Seoul",
        _ics_fold("X-WR-CALDESC:" + _ics_escape(
            "내 관심종목 공시 카드의 다음 확인 시점과 공식 일정만 담았습니다. 투자 권유가 아닙니다.")),
    ]
    for event in events:
        day = str(event.get("date_kst") or "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        time_part = str(event.get("time_kst") or "")
        if re.fullmatch(r"\d{2}:\d{2}", time_part):
            try:
                start_dt = datetime.strptime(f"{day} {time_part}", "%Y-%m-%d %H:%M").replace(
                    tzinfo=config.KST)
                dtstart = "DTSTART:" + start_dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            except ValueError:
                dtstart = "DTSTART;VALUE=DATE:" + day.replace("-", "")
        else:
            dtstart = "DTSTART;VALUE=DATE:" + day.replace("-", "")
        lines += [
            "BEGIN:VEVENT",
            _ics_fold("UID:" + _ics_escape(f"{day}-{event.get('title')}@claredex.com")),
            "DTSTAMP:" + stamp,
            dtstart,
            _ics_fold("SUMMARY:" + _ics_escape(event.get("title") or "내 종목 일정")),
            _ics_fold("DESCRIPTION:" + _ics_escape(
                f"관심종목 {event.get('asset') or ''} · 클레어덱스 공시 카드에서 확인한 다음 확인 시점. "
                + (f"원문 {event.get('source_url')}" if event.get("source_url") else ""))),
            "STATUS:CONFIRMED", "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


# ---------------------------------------------------------------- 놓친 사건 탐지

MISSED_THRESHOLDS = (5.0, 10.0)


def _finding(kind: str, severity: str, title: str, detail: str, ref: str,
             source_url: str = "") -> dict:
    return {"kind": kind, "severity": severity, "title": title, "detail": detail,
            "ref": ref, "source_url": source_url}


def coin_cover(posts: list[dict]) -> dict[tuple[str, str, str], int]:
    """최근 글의 코인 급변 카드에서 (심볼, 날짜, 방향) → 도달한 최대 단계를 뽑는다.

    급변 글은 단계가 올라갈 때 새 글을 만들지 않고 기존 글을 갱신한다(±5% → ±7%).
    그래서 제목의 숫자만 보면 '±5% 단계 글이 없다'는 오탐이 생긴다. 카드의 stage 가
    기준값 이상이면 그 단계는 이미 다룬 것으로 본다.
    """
    cover: dict[tuple[str, str, str], int] = {}
    for post in posts:
        card = post.get("card")
        if not isinstance(card, dict):
            continue
        try:
            stage = int(card.get("stage") or 0)
        except (TypeError, ValueError):
            stage = 0
        if stage <= 0:
            continue
        direction = str(card.get("direction") or "")
        if not direction:
            one_line = str(card.get("one_line") or "")
            direction = "drop" if "하락" in one_line else "rise" if "상승" in one_line else ""
        if not direction:
            continue
        symbol = ""
        for asset in card.get("affected") or []:
            mark = str((asset or {}).get("symbol") or "")
            if mark.endswith("/KRW"):
                symbol = mark[:-4]
                break
        if not symbol:
            continue
        try:
            day = config.parse_kst(str(post.get("published_at") or post.get("verified_at") or ""))
        except Exception:  # noqa: BLE001
            continue
        key = (symbol, day.strftime("%Y-%m-%d"), direction)
        cover[key] = max(cover.get(key, 0), stage)
    return cover


def detect_missed_events(*, posts: list[dict], calendar: dict | None, market: dict | None,
                         now: datetime | None = None, dart_rows: list[dict] | None = None) -> list[dict]:
    """30분 주기 점검 — 큰 사건이 우리 글에 없으면 경고를 만든다.

    · BTC/ETH 일중 ±5%·±10%인데 같은 방향·같은 단계 급변 글이 없음
    · 일정 발표 15분 뒤에도 결과 글(event_id 연결)이 없음
    · 시총 상위 종목 공시가 DART 에 났는데 우리 글이 없음 (dart_rows 를 받았을 때만)
    """
    now = now or config.now_kst()
    findings: list[dict] = []
    items = {str(i.get("key")): i for i in (market or {}).get("items") or []}
    recent = [p for p in posts if _recent(p, now, hours=26)]
    cover = coin_cover(recent)
    day = now.strftime("%Y-%m-%d")

    for key, symbol in (("btc_krw", "BTC"), ("eth_krw", "ETH")):
        item = items.get(key) or {}
        change = item.get("delta")
        if not isinstance(change, (int, float)):
            continue
        level = max((t for t in MISSED_THRESHOLDS if abs(float(change)) >= t), default=None)
        if level is None:
            continue
        direction = "상승" if change > 0 else "하락"
        direction_key = "rise" if change > 0 else "drop"
        # 카드 stage 가 기준 단계 이상이면(예: ±10% 글이 ±5% 를 덮는다) 이미 다룬 것으로 본다.
        if cover.get((symbol, day, direction_key), 0) >= level:
            continue
        has_post = any(
            symbol in str(p.get("title") or "") and "급변" in str(p.get("title") or "")
            and abs(float(p.get("_delta") or 0)) >= level
            for p in recent
        )
        # 제목에 단계(-5% 등)가 없어도 같은 시간대 급변 글이 있으면 놓친 것으로 보지 않는다.
        if not has_post:
            def _mentions_level(item_post: dict) -> bool:
                title = str(item_post.get("title") or "")
                return symbol in title and (f"±{int(level)}" in title or f"{int(level)}%" in title)

            has_post = any(_mentions_level(item_post) for item_post in recent)
        if not has_post:
            findings.append(_finding(
                "coin_move", "S" if level >= 10 else "A",
                f"{symbol} 일중 {direction} {change:+.2f}% — 단계 글 없음",
                f"{symbol} 전일 종가 대비 {change:+.2f}%입니다. {int(level)}% 단계 급변 글이 아직 없습니다.",
                f"{symbol}:{day}:{int(level)}", item.get("source_url") or ""))

    for event in (calendar or {}).get("events") or []:
        try:
            when = config.parse_kst(str(event.get("datetime_kst") or ""))
        except Exception:  # noqa: BLE001
            continue
        if when > now - timedelta(minutes=15) or when < now - timedelta(hours=6):
            continue
        event_id = str(event.get("id") or "")
        title = str(event.get("title") or "")
        linked = any(str(p.get("event_id") or "") == event_id for p in posts)
        titled = any(title[:12] and title[:12] in str(p.get("title") or "") for p in posts)
        if not linked and not titled:
            findings.append(_finding(
                "event_result_missing", "S",
                f"발표 결과 글 없음 — {title}",
                f"{when.strftime('%m-%d %H:%M')} KST 발표 뒤 15분이 지났지만 결과 글이 없습니다.",
                f"event:{event_id or title}", str(event.get("source_url") or "")))

    if dart_rows:
        import content  # 순환 임포트 방지 — 공시 중요도 판별은 content 한 곳에서만 정의한다

        cutoff = now - timedelta(hours=3)
        seen_corp: set[str] = set()
        for row in dart_rows:
            corp = str(row.get("corp_name") or "").strip()
            if corp not in TOP_CAP_WATCH:
                continue
            report_nm = str(row.get("report_nm") or "")
            # v89: 수집기가 글로 만들지 않는 B등급 정형 공시(소유상황·임원 보고 등)까지
            #   '미수집'으로 경고하면, 우리가 원래 내지 않는 공시로 경고 목록이 계속 쌓인다.
            if not content.dart_is_major(report_nm):
                continue
            # 한 회사·하루에 여러 건이 접수되어도 경고는 1건만 — 같은 사건을 여러 줄로 만들지 않는다.
            corp_key = f"{corp}:{day}"
            if corp in seen_corp:
                continue
            seen_corp.add(corp)
            raw_date = str(row.get("rcept_dt") or "").strip()
            try:
                if re.fullmatch(r"\d{8}", raw_date):
                    accepted = config.parse_kst(
                        f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}T23:59:00+09:00")
                else:
                    accepted = config.parse_kst(raw_date)
            except Exception:  # noqa: BLE001 — 날짜를 못 읽으면 '지금 접수'로 보고 놓치지 않는다
                accepted = now
            if accepted < cutoff:
                continue
            if any(corp in str(p.get("title") or "") for p in recent):
                continue
            findings.append(_finding(
                "top_cap_filing_missing", "A",
                f"시총 상위 공시 미수집 — {corp}",
                f"{corp} {report_nm or '공시'}가 DART 에 접수됐지만 우리 글에 없습니다.",
                # 회사·날짜 단위 키 — 접수번호마다 새 경고를 만들지 않는다(업데이트만 된다).
                f"dart:{corp_key}", "https://dart.fss.or.kr/"))

    return findings


def _recent(post: dict, now: datetime, hours: int = 26) -> bool:
    try:
        when = config.parse_kst(str(post.get("published_at") or post.get("verified_at") or ""))
    except Exception:  # noqa: BLE001
        return False
    return now - timedelta(hours=hours) <= when <= now + timedelta(minutes=5)


# ---------------------------------------------------------------- 컴플라이언스 점검

BANNED_PATTERNS: tuple[tuple[str, re.Pattern], ...] = (
    ("매수·매도 권유", re.compile(r"(?<!불)(?<!미)(?<!동)매수\s*(?:하|권유|추천|타이밍|시점|신호)"
                            r"|매도\s*(?:하|권유|추천|타이밍|시점|신호)")),
    ("목표가", re.compile(r"목표\s*가(?:격)?")),
    ("호재·악재", re.compile(r"호재|악재")),
    ("확실·보장", re.compile(r"(?<!불)확실(?:한|히|합니다)|(?<!불)보장(?:합니다|된다|된|해)")),
    ("수익률 수치", re.compile(r"수익률\s*[-+]?\d")),
    ("방향 단정", re.compile(r"오를\s*것|상승할\s*것|하락할\s*것|급등\s*기대|급락\s*기대|수급\s*개선\s*기대"
                            r"|(?<![가-힣])사라(?=$|[\s.,!?])"
                            r"|진입\s*타이밍")),
)
NOTICE_KEYS: tuple[tuple[str, str], ...] = (
    ("유사투자자문업", "유사투자자문업자로 정식 금융투자업자가 아닙니다"),
    ("개별 투자 상담", "개별 투자 상담과 자금 운용을 하지 않습니다"),
    ("원금 손실", "투자 원금 손실이 발생할 수 있으며 손실은 투자자에게 귀속됩니다"),
)
PAST_STATS_NOTICE = "과거 사례이며 미래를 예측하지 않습니다"


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?。])\s+|\n+", str(text or "")) if s.strip()]


def _negative_context(sentence: str) -> bool:
    """고지·부정 문장은 금지어 검사에서 제외한다('매수·매도 권유 없음')."""
    return any(token in sentence for token in
               ("권유", "하지 않", "아닙니다", "금지", "없습니다", "불가", "아니라"))


def scan_text(text: str) -> list[dict]:
    findings: list[dict] = []
    for sentence in _sentences(text):
        if _negative_context(sentence):
            continue
        for label, pattern in BANNED_PATTERNS:
            match = pattern.search(sentence)
            if match:
                findings.append({"word": match.group(0), "label": label,
                                 "excerpt": sentence[:120]})
    return findings


def scan_post(post: dict) -> dict:
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    pieces = [
        str(post.get("title") or ""),
        str(post.get("market_impact") or ""),
        str(post.get("conclusion") or ""),
        " ".join(str(x) for x in post.get("summary_lines") or []),
        str(card.get("one_line") or ""),
        str(card.get("what_happened") or ""),
        " ".join(str(x) for x in card.get("context") or []),
        " ".join(str(n.get("derived") or "") for n in card.get("numbers") or [] if isinstance(n, dict)),
    ]
    found: list[dict] = []
    for piece in pieces:
        found.extend(scan_text(piece))
    seen = set()
    unique = []
    for item in found:
        key = (item["label"], item["excerpt"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    # card.history 는 카드 스키마에 따라 목록(사건 타임라인)이거나 고지 dict 다.
    #   목록일 때 .get() 을 부르면 AttributeError 로 점검 API 전체가 500 이 된다(v89 수정).
    history = card.get("history")
    history_disclaimer = ""
    if isinstance(history, dict):
        history_disclaimer = str(history.get("disclaimer") or "").strip()
    history_notice = bool(history) and (
        PAST_STATS_NOTICE in json.dumps(card, ensure_ascii=False)
        or history_disclaimer == PAST_STATS_NOTICE)
    return {
        "ok": not unique,
        "post_id": post.get("id"),
        "title": post.get("title"),
        "findings": unique,
        "history_notice": history_notice,
        "blocked": bool(unique),
    }


def scan_editorial(settings: dict) -> dict:
    hero = settings.get("hero") if isinstance(settings.get("hero"), dict) else {}
    text = " ".join(str(hero.get(k) or "") for k in ("main", "sub"))
    findings = scan_text(text)
    return {"ok": not findings, "scope": "editorial", "findings": findings,
            "checked_text": text[:300], "blocked": bool(findings)}


def scan_notices(html_by_page: dict[str, str]) -> dict:
    """3종 고지·과거 통계 고지가 각 공개 화면에 있는지 — 경고용(발행 차단 아님)."""
    pages = {}
    missing_total = 0
    for page, html in html_by_page.items():
        # 글 상세는 템플릿의 {{COMPLIANCE}} 자리에 서버가 3종 고지를 넣는다 — 템플릿만 보고 누락이라 하지 않는다.
        injected = "{{COMPLIANCE}}" in html
        missing = [label for key, label in NOTICE_KEYS if key not in html and not injected]
        pages[page] = {"missing": missing, "ok": not missing}
        missing_total += len(missing)
    return {"ok": missing_total == 0, "pages": pages,
            "past_stats_notice": PAST_STATS_NOTICE}
