"""아침 국내 공시 요약 (3회차 B-17).

하루 한 장: **직전 영업일에 금융감독원 전자공시(DART)에 접수된 국내주식 공시**를 유형별로
묶어 건수·회사명·금액을 한 글에 정리한다. tupl.kr 이 '12월 4일 아침 국내 주요 공시' 형식으로
재방문을 만들고 있어, 우리도 같은 데이터(이미 수집 중인 DART 접수 목록)로 같은 자리를 채운다.

지키는 것
- 수치는 DART 접수 목록과 원문 표에 있는 값만 쓴다(없는 회사·금액을 만들지 않는다).
- 해석·전망 문장은 넣지 않는다. 유형별 '뜻풀이'는 제도 설명(사실)만 적는다.
- 접수일 하루에 공시가 MIN_FILINGS 건 미만이면 글을 만들지 않는다(빈 요약 금지).
- 하루 1건: source_hash·dedupe_key 를 그 접수일로 고정해 같은 날 두 번 발행되지 않는다.
- 발행 슬롯: 06:00~11:59 KST 사이에 수집기가 돌 때 한 번(기본 08:00 cron).
- 웹 푸시·SNS 로 내보내지 않는다(급속보가 아니라 요약이다).
"""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta

import config
import content
import db

SLOT_START_HOUR = 6
SLOT_END_HOUR = 12
LOOKBACK_DAYS = 4
MIN_FILINGS = 8
MIN_WINDOW_FILINGS = 1     # 여러 날을 묶은 창(주말·연휴)은 1건부터 — 월요일 아침 공백을 만들지 않는다
MAX_WINDOW_DAYS = 7

TYPE_ORDER = ("supply", "rights", "cb", "buyback", "manage", "risk", "bonus", "earnings",
              "control", "other")

# 한 줄 결론·제목에 쓰는 짧은 이름(카드 폭에 맞춘다)
TYPE_SHORT = {
    "supply": "수주", "rights": "유상증자", "cb": "CB", "buyback": "자사주",
    "manage": "관리종목", "risk": "감사의견·횡령", "bonus": "무상증자", "earnings": "실적",
    "control": "지분", "other": "기타",
}

TYPE_LABELS = {
    "supply": "단일판매·공급계약",
    "rights": "유상증자",
    "cb": "전환사채(CB)",
    "buyback": "자사주 취득·소각",
    "manage": "관리종목·불성실공시",
    "risk": "감사의견·횡령·회생",
    "bonus": "무상증자",
    "earnings": "실적·잠정실적",
    "control": "최대주주·지분 변동",
    "other": "기타 공시",
}

# 유형별 뜻풀이 — 제도·원문 구성에 대한 설명만. 방향·전망 표현은 넣지 않는다.
TYPE_MEANINGS = {
    "supply": "단일판매·공급계약 — 계약 상대, 계약금액, 계약 기간을 원문 표에 적습니다.",
    "rights": "유상증자 — 새 주식을 발행해 자금을 조달합니다. 기존 주주 지분율은 희석됩니다.",
    "cb": "전환사채 — 나중에 주식으로 바꿀 수 있는 사채입니다. 전환가액과 전환 청구기간이 원문 표에 있습니다.",
    "buyback": "자사주 취득·소각 — 회사가 자기 주식을 사들이거나 소각합니다. 소각하면 발행주식 수가 줄어듭니다.",
    "manage": "관리종목·불성실공시 — 상장 유지 요건과 관련된 안내입니다. 지정 사유와 개선 기간, 공시 위반 사유를 원문에 적습니다.",
    "risk": "감사의견·횡령·회생 — 감사의견 종류와 지적 사항, 횡령·배임 금액, 회생 절차 일정을 원문에 적습니다.",
    "bonus": "무상증자 — 이익·자본을 주식으로 나눠 주는 증자입니다. 발행주식 수가 늘어납니다.",
    "earnings": "실적·잠정실적 — 매출·영업이익·순이익을 원문 표에 적습니다.",
    "control": "최대주주·지분 변동 — 최대주주나 지분율이 바뀐 공시입니다. 변동 사유와 지분율을 원문에 적습니다.",
    "other": "기타 공시 — 위 유형에 속하지 않는 공시입니다.",
}


def _post_kind(post: dict) -> str:
    """글 1건의 공시 유형 — 카드가 있으면 카드 type(5유형), 없으면 제목 키워드로 판별한다."""
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    card_type = str(card.get("type") or "")
    if card_type.startswith("dart-"):
        return card_type.split("-", 1)[1]
    return content.dart_type_ext(str(post.get("title") or ""))


def _company(post: dict) -> str:
    assets = [str(a).strip() for a in (post.get("affected_assets") or []) if str(a).strip()]
    if assets:
        return assets[0]
    tags = [str(t).strip() for t in (post.get("tags") or []) if str(t).strip()]
    if tags:
        return tags[0]
    return str(post.get("title") or "").split(" ")[0]


def _amount(post: dict) -> str | None:
    """카드 첫 수치의 표기(예: 1,642.8억원) — 원문 표에서 파싱된 값만 쓴다.

    카드가 없는 글은 금액을 비워 둔다(핵심 수치 문장에서 숫자만 뽑으면 주가·비율이 섞인다).
    """
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    for number in card.get("numbers") or []:
        display = str(number.get("display") or "").strip()
        if display and any(unit in display for unit in ("원", "주")):
            return display
    return None


def target_day(conn) -> str | None:
    """직전 영업일 — 최근 LOOKBACK_DAYS 안에서 국내주식 공시가 접수된 가장 최근 날짜(오늘 제외)."""
    today = config.now_kst().strftime("%Y-%m-%d")
    since = (config.now_kst() - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    row = conn.execute(
        "SELECT substr(COALESCE(published_at, verified_at), 1, 10) AS day, COUNT(*) AS n"
        "  FROM posts"
        " WHERE category = 'kr-stock' AND COALESCE(status, 'published') = 'published'"
        "   AND COALESCE(topic, '') != 'daily-digest'"
        "   AND substr(COALESCE(published_at, verified_at), 1, 10) >= ?"
        "   AND substr(COALESCE(published_at, verified_at), 1, 10) < ?"
        " GROUP BY day ORDER BY day DESC LIMIT 1",
        (since, today),
    ).fetchone()
    if not row:
        return None
    return str(row["day"])


def _digest_end_day(conn) -> str | None:
    """마지막으로 발행한 공시 요약이 다룬 마지막 접수일 — 없으면 None."""
    row = conn.execute(
        "SELECT dedupe_key FROM posts WHERE topic = 'daily-digest'"
        " ORDER BY id DESC LIMIT 1").fetchone()
    if not row or not row["dedupe_key"]:
        return None
    key = str(row["dedupe_key"]).split(":", 1)[-1]
    tail = key.split("_")[-1]
    if len(tail) == 10 and tail[4] == "-":
        return tail
    return None


def window(conn, now: datetime | None = None) -> tuple[str, str] | None:
    """요약이 다룰 접수일 범위 (시작, 끝).

    끝은 어제(KST) — 월요일 08:00 이면 일요일까지 들어온다.
    시작은 마지막 요약이 다룬 날의 다음 날 — 주말·연휴 접수분이 어느 요약에도
    빠지지 않고 다음 요약에 누적된다. 마지막 요약이 없으면 하루(끝)만 본다.
    """
    now = now or config.now_kst()
    end = (now.date() - timedelta(days=1))
    last_end = _digest_end_day(conn)
    if last_end:
        start = date.fromisoformat(last_end) + timedelta(days=1)
    else:
        start = end
    earliest = end - timedelta(days=MAX_WINDOW_DAYS - 1)
    if start < earliest:
        start = earliest
    if start > end:
        return None
    return start.isoformat(), end.isoformat()


def summarize(conn, day: str, end_day: str | None = None) -> dict:
    """접수일(또는 시작~끝 범위)의 국내주식 공시를 유형별로 묶는다.

    기존 호출 `summarize(conn, 'YYYY-MM-DD')` 는 하루짜리 창으로 동작한다.
    """
    start = day
    end = end_day or day
    posts = db.list_posts(conn, limit=500)
    rows = [p for p in posts
            if str(p.get("category") or "") == "kr-stock"
            and str(p.get("topic") or "") != "daily-digest"
            and start <= str(p.get("published_at") or p.get("verified_at") or "")[:10] <= end]
    groups: dict[str, dict] = {}
    for post in rows:
        kind = _post_kind(post)
        group = groups.setdefault(kind, {"kind": kind, "label": TYPE_LABELS.get(kind, TYPE_LABELS["other"]),
                                         "count": 0, "companies": [], "minute_start": None,
                                         "minute_end": None})
        group["count"] += 1
        company = _company(post)
        amount = _amount(post)
        if company and len(group["companies"]) < 3 and company not in [c[0] for c in group["companies"]]:
            group["companies"].append((company, amount))
        minute = str(post.get("published_at") or "")[11:16]
        if minute:
            group["minute_start"] = min(group["minute_start"] or minute, minute)
            group["minute_end"] = max(group["minute_end"] or minute, minute)
    ordered = []
    for kind in TYPE_ORDER:
        if kind in groups:
            group = groups[kind]
            group["meaning"] = TYPE_MEANINGS.get(kind, TYPE_MEANINGS["other"])
            ordered.append(group)
    return {"day": end, "start": start, "end": end, "days": _window_days(start, end),
            "total": len(rows), "groups": ordered}


def _window_days(start: str, end: str) -> int:
    try:
        return (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    except ValueError:
        return 1


def _day_label(day: str) -> str:
    try:
        when = datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return day
    return f"{when.month}월 {when.day}일"


def _range_label(start: str, end: str) -> str:
    """`12월 5~7일` / 같은 달이 아니면 `12월 30일~1월 2일`."""
    if start == end:
        return _day_label(end)
    try:
        a = datetime.strptime(start, "%Y-%m-%d")
        b = datetime.strptime(end, "%Y-%m-%d")
    except ValueError:
        return f"{start}~{end}"
    if a.year == b.year and a.month == b.month:
        return f"{a.month}월 {a.day}~{b.day}일"
    return f"{a.month}월 {a.day}일~{b.month}월 {b.day}일"


def _company_text(group: dict) -> str:
    names = []
    for name, amount in group.get("companies") or []:
        names.append(f"{name} {amount}" if amount else name)
    return " · ".join(names)


def build_post(summary: dict, verified_at: str) -> dict:
    """요약 → 글 1건. 수치는 요약에 있는 값만 쓰고, 해석·전망 문장은 넣지 않는다."""
    start = summary.get("start") or summary["day"]
    end = summary.get("end") or summary["day"]
    day = end
    total = summary["total"]
    groups = summary["groups"]
    day_label = _range_label(start, end)
    span_text = f"{day_label} " if start == end else f"{day_label} "
    top = [g for g in groups if g["kind"] != "other"][:3] or groups[:3]
    top_text = " · ".join(f"{TYPE_SHORT.get(g['kind'], g['label'])} {g['count']}" for g in top)
    one_line = f"{day_label} 국내 공시 {total}건 — {top_text}"
    what = (f"금융감독원 전자공시(DART)에 {span_text}접수된 국내주식 공시 {total}건을 유형별로 세었습니다. "
            f"건수·회사명·금액은 접수 목록과 원문 표에 적힌 값입니다.")
    type_line = "유형: " + " · ".join(f"{g['label']} {g['count']}" for g in groups)

    numbers = []
    for group in groups[:6]:
        derived = _company_text(group) or None
        numbers.append({
            "label": group["label"], "actual": group["count"], "unit": "건",
            "display": f"{group['count']}건", "derived": derived,
            "source_field": "DART 접수 목록",
        })

    context = []
    for group in groups[:3]:
        text = f"{TYPE_MEANINGS.get(group['kind'], '')} {_company_text(group)}".strip()
        if text:
            context.append(text)
    windows = [g for g in groups if g.get("minute_start")]
    if windows:
        first_minute = min(g["minute_start"] for g in windows)
        last_minute = max(g["minute_end"] or g["minute_start"] for g in windows)
        context.append(f"접수 시각 {day_label} {first_minute}~{last_minute} KST (게시된 접수 시각 기준).")

    card = {
        "one_line": one_line,
        "what_happened": what,
        "numbers": numbers,
        "context": context,
        "history": None,
        "affected": [{"symbol": "국내주식", "name": "국내주식", "market": "코스피·코스닥",
                      "why": "공시를 접수한 기업", "relation": "직접"}],
        "next_checkpoints": [{"when_kst": None,
                              "what": "다음 영업일 접수분 — 같은 유형 건수와 비교"}],
        "source": {"name": "금감원 DART", "url": "https://dart.fss.or.kr/", "grade": "1차 공식",
                   "published_at": f"{start}T00:00:00+09:00", "verified_at": verified_at,
                   "latency_min": None},
        "confidence": "확정",
        "confidence_reason": "DART 접수 목록과 원문 표에서 센 건수입니다.",
        "importance": "A",
        "importance_reason": "하루치 국내 공시를 유형별로 정리한 요약입니다.",
        "rule_facts": {"expected": "A"},
        "type": "dart-digest",
        "tier": {"free": ["one_line", "what_happened", "numbers:first", "affected"],
                 "member": ["one_line", "what_happened", "numbers", "context", "next_checkpoints", "affected"],
                 "pro": ["one_line", "what_happened", "numbers", "context", "next_checkpoints", "affected"]},
        "disclaimer_set": content.card_schema.DISCLAIMER_SET,
        "version": content.card_schema.CARD_VERSION,
        "generated_at": verified_at,
    }

    key_numbers = [f"{g['label']} {g['count']}건" for g in groups[:3]] or [f"국내 공시 {total}건"]
    published = config.now_kst().replace(hour=8, minute=0, second=0, microsecond=0)
    post = {
        "title": f"{day_label} 국내 공시 요약 — {total}건",
        "category": "kr-stock",
        "source_name": "금감원 DART",
        "source_grade": config.SOURCE_GRADES["primary"],
        "source_url": "https://dart.fss.or.kr/",
        "source_hash": hashlib.sha256(f"claredex-digest-{_window_key(start, end)}".encode()).hexdigest(),
        "verified_at": verified_at,
        "summary_lines": [one_line, type_line, "영향 자산: 국내주식 · 코스피 · 코스닥"],
        "market_impact": ("DART 접수 목록 기준. 확인할 것 — 유형별 원문 표의 계약금액·발행 조건·"
                          "지정 사유와 접수 시각."),
        "tags": ["국내주식", "공시", "공시 요약", "DART"],
        "published_at": config.iso_kst(published),
        "topic": "daily-digest",
        "importance": "A",
        "status": "published",
        "conclusion": one_line,
        "key_numbers": key_numbers,
        "affected_assets": ["국내주식"],
        "card": card,
        "card_version": content.card_schema.CARD_VERSION,
        "card_flags": [],
        "dedupe_key": f"dart-digest:{_window_key(start, end)}",
        "source_state": "ok",
    }
    return post


def _window_key(start: str, end: str) -> str:
    """하루짜리는 예전 키 그대로 — 이미 발행한 요약을 다시 만들지 않는다."""
    return start if start == end else f"{start}_{end}"


def existing(conn, day: str, end_day: str | None = None) -> dict | None:
    """그 접수일(또는 범위) 요약 글이 이미 있는지 — 있으면 다시 만들지 않는다."""
    digest_hash = hashlib.sha256(
        f"claredex-digest-{_window_key(day, end_day or day)}".encode()).hexdigest()
    row = conn.execute("SELECT id FROM posts WHERE source_hash = ? LIMIT 1", (digest_hash,)).fetchone()
    if not row:
        return None
    return db.get_post(conn, int(row["id"]))


def due(now: datetime | None = None) -> bool:
    """발행 슬롯(06:00~11:59 KST) 안인지 — 수집기가 10분마다 불러도 하루 1건만 나간다."""
    now = now or config.now_kst()
    return SLOT_START_HOUR <= now.hour < SLOT_END_HOUR


def publish_due(conn, now: datetime | None = None, store=None) -> dict:
    """슬롯이면 직전 영업일 요약을 만들어 공개한다. (store 는 테스트에서 갈아 끼운다)"""
    now = now or config.now_kst()
    result: dict = {"slot": due(now), "day": None, "total": 0, "created": False,
                    "post_id": None, "reason": ""}
    if not result["slot"]:
        result["reason"] = f"slot wait ({SLOT_START_HOUR:02d}~{SLOT_END_HOUR - 1:02d}시)"
        return result
    span = window(conn, now)
    if not span:
        last = conn.execute("SELECT id FROM posts WHERE topic = 'daily-digest'"
                            " ORDER BY id DESC LIMIT 1").fetchone()
        result["post_id"] = int(last["id"]) if last else None
        result["reason"] = "이미 발행됨" if last else "새 접수일 없음"
        return result
    start, end = span
    result["day"] = end
    result["window"] = {"start": start, "end": end}
    found = existing(conn, start, end)
    if found:
        result["post_id"] = int(found["id"])
        result["reason"] = "이미 발행됨"
        return result
    summary = summarize(conn, start, end)
    result["total"] = summary["total"]
    minimum = MIN_FILINGS if start == end else MIN_WINDOW_FILINGS
    if summary["total"] < minimum:
        result["reason"] = f"접수 {summary['total']}건 — 최소 {minimum}건 미만"
        return result
    post = build_post(summary, config.iso_kst(now))
    violations = content.card_schema.gate(post.get("card"), post)
    if violations:
        result["reason"] = "게이트 차단: " + ", ".join(v["code"] for v in violations)
        return result
    if store is None:
        import collector

        store = collector.store_posts
    new_posts, duplicates, _deferred = store(conn, [post], max_new=None)
    if new_posts:
        result["created"] = True
        result["post_id"] = int(new_posts[0]["id"])
        result["reason"] = "발행"
    else:
        result["reason"] = "중복" if duplicates else "저장 안 됨"
    return result


def status(conn, now: datetime | None = None) -> dict:
    """어드민·검증용 상태 — 오늘 만들었는지, 누적 창과 건수, 슬롯 여부."""
    now = now or config.now_kst()
    span = window(conn, now)
    start, end = span if span else (None, None)
    found = existing(conn, start, end) if span else None
    return {"slot": due(now), "target_day": end, "window": {"start": start, "end": end},
            "min_filings": MIN_FILINGS if start == end else MIN_WINDOW_FILINGS,
            "total": summarize(conn, start, end)["total"] if span else 0,
            "post_id": int(found["id"]) if found else None}
