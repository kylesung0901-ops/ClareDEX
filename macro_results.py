"""P1 — 매크로(BLS·Fed·한은) 발표 결과 글 자동 생성.

원칙
  · 발표 시각 +0~5분에 공식 원문(BLS 공개 API, Fed 성명, 한은 ECOS)에서 실제 값을 받아 채운다.
  · 예상치(컨센서스)는 라이선스가 확인되지 않아 채우지 않는다 — 직전 값·수정치만 보여 준다.
  · 값을 못 받으면 글을 만들지 않고 다음 실행에서 다시 시도한다(지어낸 값 금지).
  · 일정(calendar.json)의 event_id 와 글을 연결해 /api/recap·반응 통계를 본문에 붙인다.
"""
from __future__ import annotations

import json
import re
import urllib.request
from datetime import datetime, timedelta
from typing import Any

import card
import config

BLS_API = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
BLS_JOBS_URL = "https://www.bls.gov/news.release/empsit.nr0.htm"
BLS_CPI_URL = "https://www.bls.gov/news.release/cpi.nr0.htm"
FED_RSS = "https://www.federalreserve.gov/feeds/press_all.xml"

# BLS 시리즈 — 월간 고용보고서(비농업 고용·실업률·시간당 임금) / CPI(전체·근원)
SERIES = {
    "payrolls": "CES0000000001",        # 비농업 고용자 수(천명)
    "unemployment": "LNS14000000",      # 실업률(%)
    "earnings": "CES0500000003",        # 시간당 평균임금(달러)
    "cpi": "CUUR0000SA0",               # 소비자물가지수(전체)
    "core_cpi": "CUUR0000SA0L1E",       # 근원 CPI
}

# 일정 → 반응 통계 종류(briefing.release_kind_labels 의 키와 같다)
REACTION_KIND = {"고용보고서": "고용보고서", "CPI": "CPI", "FOMC": "FOMC", "기준금리": "FOMC"}

LAST_RUN: dict = {"status": "unknown", "reason": "아직 실행 전"}


def log(message: str) -> None:
    print(message, flush=True)


def _http_json(url: str, payload: dict | None = None, timeout: int = 20):
    headers = {"User-Agent": config.HTTP_USER_AGENT, "Content-Type": "application/json"}
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _http_text(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": config.HTTP_USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
    try:
        return raw.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return raw.decode("cp949", "replace")


BLS_CACHE_PATH = config.DATA_DIR / "bls_cache.json"


def _load_bls_cache() -> dict:
    try:
        return json.loads(BLS_CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save_bls_cache(out: dict[str, list[dict]]) -> None:
    """받은 값을 남긴다 — BLS v1 은 일일 호출 한도가 있어, 한도·장애 때 마지막 실제 값을 쓴다."""
    try:
        BLS_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        cache = _load_bls_cache()
        for series_id, rows in out.items():
            if rows:
                cache[series_id] = {"fetched_at": config.iso_kst(), "rows": rows}
        BLS_CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def fetch_bls(series_ids: list[str], start_year: int, end_year: int) -> dict[str, list[dict]]:
    """BLS 공개 API(v1, 키 불필요) — 최근 2년 월별 값. 한도 초과·장애 때 마지막 캐시 값을 쓴다."""
    payload = {"seriesid": series_ids, "startyear": str(start_year), "endyear": str(end_year)}
    try:
        data = _http_json(BLS_API, payload)
        if str(data.get("status")) != "REQUEST_SUCCEEDED":
            raise RuntimeError(f"BLS 응답 {data.get('status')} {data.get('message')}")
    except Exception as exc:  # noqa: BLE001
        cache = _load_bls_cache()
        cached = {sid: (cache.get(sid) or {}).get("rows") or [] for sid in series_ids}
        if any(cached.values()):
            LAST_RUN = {"status": "cache", "reason": f"BLS 호출 실패({str(exc)[:60]}) — 마지막 실제 값 사용"}
            log(f"[macro] BLS 호출 실패 → 캐시 사용: {exc}")
            return cached
        raise
    out: dict[str, list[dict]] = {}
    for series in data.get("Results", {}).get("series", []):
        out[series["seriesID"]] = series.get("data") or []
    _save_bls_cache(out)
    return out


def _ordered(rows: list[dict]) -> list[dict]:
    """최신 → 과거 순. BLS 는 이미 최신순이지만 연·월로 다시 정렬한다(M13 연평균은 제외)."""
    def key(row: dict):
        period = str(row.get("period") or "")
        month = int(period[1:]) if period.startswith("M") and period[1:].isdigit() else 0
        return (int(row.get("year") or 0), month)
    clean = [r for r in rows if str(r.get("period") or "").startswith("M")
             and str(r.get("period"))[1:] != "13"]
    return sorted(clean, key=key, reverse=True)


def _value(row: dict | None) -> float | None:
    if not row:
        return None
    try:
        return float(str(row.get("value")).replace(",", ""))
    except (TypeError, ValueError):
        return None


MONTH_KO = {"January": "1월", "February": "2월", "March": "3월", "April": "4월", "May": "5월",
            "June": "6월", "July": "7월", "August": "8월", "September": "9월", "October": "10월",
            "November": "11월", "December": "12월"}


def _month_label(row: dict | None) -> str:
    if not row:
        return ""
    name = MONTH_KO.get(str(row.get("periodName") or ""), "")
    if not name and str(row.get("period") or "").startswith("M"):
        name = f"{int(str(row['period'])[1:] or 0)}월"
    return f"{row.get('year')}년 {name}".strip()


def build_jobs_result(release_date: str | None = None) -> dict | None:
    """미 고용보고서 — 비농업 고용 증감·실업률·시간당 임금."""
    now = config.now_kst()
    series = fetch_bls([SERIES["payrolls"], SERIES["unemployment"], SERIES["earnings"]],
                       now.year - 1, now.year)
    payrolls = _ordered(series.get(SERIES["payrolls"]) or [])
    jobless = _ordered(series.get(SERIES["unemployment"]) or [])
    earnings = _ordered(series.get(SERIES["earnings"]) or [])
    if len(payrolls) < 3:
        return None
    latest, previous, before = payrolls[0], payrolls[1], payrolls[2]
    level = _value(latest) or 0.0
    prev_level = _value(previous) or 0.0
    change = level - prev_level
    prev_change = prev_level - (_value(before) or prev_level)
    unemployment = _value(jobless[0]) if jobless else None
    prev_unemployment = _value(jobless[1]) if len(jobless) > 1 else None
    earnings_value = _value(earnings[0]) if earnings else None
    earnings_prev = _value(earnings[1]) if len(earnings) > 1 else None
    earnings_mom = ((earnings_value / earnings_prev - 1) * 100
                    if earnings_value and earnings_prev else None)
    month = _month_label(latest)
    others = []
    if unemployment is not None:
        others.append({"key": "unemployment", "label": "실업률", "value": unemployment,
                       "unit": "%", "source_field": "LNS14000000",
                       "derived": (f"직전 {prev_unemployment:.1f}%" if prev_unemployment is not None else None)})
    if earnings_mom is not None:
        others.append({"key": "earnings", "label": "시간당 평균임금(전월 대비)",
                       "value": round(earnings_mom, 2), "unit": "%",
                       "source_field": "CES0500000003",
                       "derived": f"시간당 {earnings_value:,.2f}달러"})
    return {
        "headline": {"label": "비농업 고용(전월 대비)", "value": round(change, 1), "unit": "천명",
                     "source_field": "CES0000000001"},
        "previous": {"headline": round(prev_change, 1), "unemployment": prev_unemployment,
                     "earnings": _value(earnings[1]) if len(earnings) > 1 else None},
        "revision": {"headline": None,
                     "note": (f"직전 달 수치 상태: {previous.get('footnotes', [{}])[0].get('text') or '확정'}"
                              if previous.get("footnotes") else None)},
        "others": others,
        "what": (f"미 노동통계국(BLS) {month} 고용보고서에서 비농업 고용이 전월 대비 "
                 f"{change:+,.0f}천명, 고용 수준 {level:,.0f}천명으로 집계됐습니다."),
        "context": [
            f"고용 수준 {prev_level:,.0f}천명 → {level:,.0f}천명.",
            f"직전 달 증감은 {prev_change:+,.0f}천명이었습니다.",
            "실업률·시간당 임금은 같은 발표문의 별도 표에서 확인했습니다.",
        ],
        "extra_line": (f"실업률 {unemployment:.1f}%" if unemployment is not None else ""),
        "assets": ["BTC", "나스닥", "USD/KRW", "국고채"],
        "source": {"name": "미 노동통계국(BLS)", "url": BLS_JOBS_URL,
                   "published_at": release_date or config.iso_kst(now)},
        "reaction_kind": "고용보고서",
        "month": month,
    }


def build_cpi_result() -> dict | None:
    """미 CPI — 전체·근원 지수에서 전월 대비·전년 동월 대비를 계산한다."""
    now = config.now_kst()
    series = fetch_bls([SERIES["cpi"], SERIES["core_cpi"]], now.year - 2, now.year)
    cpi = _ordered(series.get(SERIES["cpi"]) or [])
    core = _ordered(series.get(SERIES["core_cpi"]) or [])
    if len(cpi) < 2:
        return None
    latest, prev = _value(cpi[0]), _value(cpi[1])
    if not latest or not prev:
        return None
    year_ago = next((_value(r) for r in cpi
                     if r.get("period") == cpi[0].get("period")
                     and int(r.get("year") or 0) == int(cpi[0].get("year") or 0) - 1), None)
    mom = (latest / prev - 1) * 100
    yoy = (latest / year_ago - 1) * 100 if year_ago else None
    others = []
    if len(core) >= 2 and _value(core[0]) and _value(core[1]):
        core_mom = (_value(core[0]) / _value(core[1]) - 1) * 100
        others.append({"key": "core", "label": "근원 CPI(전월 대비)", "value": round(core_mom, 2),
                       "unit": "%", "source_field": "CUUR0000SA0L1E"})
    month = _month_label(cpi[0])
    return {
        "headline": {"label": "CPI(전월 대비)", "value": round(mom, 2), "unit": "%",
                     "source_field": "CUUR0000SA0"},
        "previous": {"headline": None},
        "revision": None,
        "others": others,
        "what": (f"미 노동통계국(BLS) {month} CPI에서 전월 대비 {mom:+.2f}%"
                 + (f", 전년 동월 대비 {yoy:+.2f}%" if yoy is not None else "") + "로 집계됐습니다."),
        "context": [f"지수 {prev:,.3f} → {latest:,.3f}."]
                   + ([f"전년 동월 지수 {year_ago:,.3f}."] if year_ago else []),
        "extra_line": (f"전년 동월 대비 {yoy:+.2f}%" if yoy is not None else ""),
        "assets": ["BTC", "나스닥", "USD/KRW", "금"],
        "source": {"name": "미 노동통계국(BLS)", "url": BLS_CPI_URL, "published_at": config.iso_kst(now)},
        "reaction_kind": "CPI",
        "month": month,
    }


def bls_indicator_result(series_id: str, label: str, unit: str = "",
                         source_url: str = "https://www.bls.gov/") -> dict | None:
    """BLS 단일 시리즈 결과 — JOLTS 구인건수 등 월간 지표의 결과 카드용."""
    now = config.now_kst()
    rows = _ordered(fetch_bls([series_id], now.year - 1, now.year).get(series_id) or [])
    if len(rows) < 2:
        return None
    latest, previous = _value(rows[0]), _value(rows[1])
    if latest is None or previous is None:
        return None
    change = latest - previous
    month = _month_label(rows[0])
    return {
        "headline": {"label": label, "value": latest, "unit": unit, "source_field": series_id},
        "previous": {"headline": previous},
        "revision": ({"headline": previous, "note": str((rows[1].get("footnotes") or [{}])[0].get("text") or "")}
                     if rows[1].get("footnotes") else None),
        "others": [{"key": "change", "label": f"{label}(전월 대비)", "value": round(change, 1),
                     "unit": unit, "source_field": series_id}],
        "what": (f"미 노동통계국(BLS) {month} 발표에서 {label}이 {latest:,.0f}{unit}로 "
                 f"집계됐습니다(직전 {previous:,.0f}{unit})."),
        "context": [f"직전 값 {previous:,.0f}{unit} → {latest:,.0f}{unit}.",
                    "증감은 두 달 값의 차이로 계산했습니다."],
        "extra_line": f"전월 대비 {change:+,.0f}{unit}",
        "assets": ["BTC", "나스닥", "USD/KRW"],
        "source": {"name": "미 노동통계국(BLS)", "url": source_url,
                   "published_at": config.iso_kst(now)},
        "reaction_kind": None,
        "month": month,
    }


def fetch_fed_statement(event: dict) -> tuple[dict, dict] | None:
    """FOMC 성명 — 연준 RSS 에서 회의 결과 성명을 찾아 기준금리 범위·반대표를 파싱한다."""
    try:
        xml = _http_text(FED_RSS)
    except Exception as exc:  # noqa: BLE001
        log(f"[macro] 연준 RSS 실패: {exc}")
        return None
    items = re.findall(r"<item>(.*?)</item>", xml, re.S)
    when = config.parse_kst(event.get("datetime_kst"))
    for raw in items:
        title = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", raw, re.S)
        link = re.search(r"<link>(.*?)</link>", raw, re.S)
        pub = re.search(r"<pubDate>(.*?)</pubDate>", raw, re.S)
        if not title or not link:
            continue
        label = re.sub(r"\s+", " ", title.group(1)).strip()
        if "fomc statement" not in label.lower() and "federal reserve issues fomc" not in label.lower():
            continue
        try:
            published = config.kst_from_utc_string(pub.group(1).strip()) if pub else None
        except Exception:  # noqa: BLE001
            published = None
        if published and published < when - timedelta(hours=2):
            continue
        body = _http_text(link.group(1).strip())
        text = re.sub(r"<[^>]+>", " ", body)
        text = re.sub(r"\s+", " ", text)
        upper = re.search(r"target range for the federal funds rate at ([\d\-.]+) to ([\d\-.]+) percent", text)
        votes = re.search(r"Voting (?:for|against)[^.]{0,400}\.", text)
        data = {
            "headline": ({"label": "기준금리 상단", "value": float(upper.group(2)), "unit": "%",
                          "source_field": "FOMC statement"} if upper else
                         {"label": "FOMC 성명", "value": None, "unit": ""}),
            "previous": {},
            "others": ([{"key": "votes", "label": "표결", "value": None,
                         "derived": votes.group(0)[:120] if votes else None,
                         "source_field": "statement"}]),
            "what": f"연준 FOMC 성명에서 {('기준금리 목표 범위 ' + upper.group(1) + '~' + upper.group(2) + '%') if upper else '금리 결정'}을 확인했습니다.",
            "context": ["성명 문구의 전회 대비 변화는 원문 두 건을 나란히 비교해야 합니다."],
            "assets": ["BTC", "나스닥", "USD/KRW", "미 10년물"],
            "source": {"name": "미 연방준비제도(Fed)", "url": link.group(1).strip(),
                       "published_at": config.iso_kst(published) if published else None},
            "reaction_kind": "FOMC",
        }
        return data, {"published_at": config.iso_kst(published) if published else None,
                      "url": link.group(1).strip()}
    return None


def _event_kind(event: dict) -> str | None:
    text = f"{event.get('title') or ''} {event.get('watch') or ''} {event.get('id') or ''}"
    if "고용보고서" in text or "비농업" in text:
        return "jobs"
    if "CPI" in text or "소비자물가" in text:
        return "cpi"
    if "FOMC" in text:
        return "fed"
    return None


def _next_events(now: datetime, limit: int = 2) -> list[dict]:
    events = []
    for event in config.load_calendar().get("events") or []:
        try:
            when = config.parse_kst(event.get("datetime_kst"))
        except Exception:  # noqa: BLE001
            continue
        if when <= now:
            continue
        events.append(dict(event, _when=when))
    events.sort(key=lambda e: e["_when"])
    s_events = [e for e in events if str(e.get("importance")).upper() == "S"]
    return (s_events or events)[:limit]


def _history_for(kind: str | None, allow_fetch: bool = True) -> dict | None:
    if not kind:
        return None
    try:
        import briefing

        stats = briefing.reaction_stats(kind=kind, allow_fetch=allow_fetch)
        return card.reaction_history(kind, stats)
    except Exception as exc:  # noqa: BLE001
        log(f"[macro] 반응 통계 실패: {exc}")
        return None


def build_result_post(event: dict, data: dict, verified_at: str,
                      history: dict | None = None) -> tuple[dict, str]:
    """결과 데이터 → 글(card 포함). content 모듈이 없어도 단독으로 쓸 수 있게 여기서 조립한다."""
    import content

    next_events = _next_events(config.now_kst())
    source = data.get("source") or {}
    card_dict, level = card.macro_card(
        event, data, previous=data.get("previous"), revision=data.get("revision"),
        history=history, verified_at=verified_at, source=source,
        next_events=next_events)
    head = (data.get("headline") or {})
    title = (f"{event.get('title')} 결과 — {head.get('label')} "
             f"{card.fmt_num(head.get('value'), head.get('unit') or '')}")[:90]
    post = {
        "title": title,
        "category": "macro",
        "source_name": source.get("name") or event.get("org") or "공식 발표",
        "source_grade": config.SOURCE_GRADES["primary"],
        "source_url": source.get("url") or event.get("source_url") or "",
        "source_hash": content.sha256_url(source.get("url") or event.get("source_url") or title),
        "verified_at": verified_at,
        "market_impact": "",
        "tags": list(dict.fromkeys(["매크로", event.get("watch") or "지표", "결과", "공식 발표"])),
        "published_at": event.get("datetime_kst") or verified_at,
        "topic": "macro-result",
        "importance": level,
        "event_id": str(event.get("id") or ""),
        "conclusion": card_dict["one_line"],
        "key_numbers": [],
        "affected_assets": [],
        "summary_lines": [],
        "source_state": "ok" if data.get("headline", {}).get("value") is not None else "no_numbers",
    }
    return content.with_card(post, card_dict, level), level


def collect(conn, verified_at: str | None = None, now: datetime | None = None,
            lookback_hours: int = 26, allow_fetch: bool = True) -> list[dict]:
    """발표가 지난 S 일정의 결과 글을 만든다(이미 있으면 건너뛴다)."""
    global LAST_RUN
    import db

    verified_at = verified_at or config.iso_kst()
    now = now or config.now_kst()
    posts: list[dict] = []
    skipped: list[str] = []
    events = config.load_calendar().get("events") or []
    for event in events:
        if str(event.get("importance") or "").upper() != "S":
            continue
        try:
            when = config.parse_kst(event.get("datetime_kst"))
        except Exception:  # noqa: BLE001
            continue
        if when > now:
            continue
        if now - when > timedelta(hours=lookback_hours):
            continue
        event_id = str(event.get("id") or "")
        if not event_id or db.find_post_by_event(conn, event_id):
            continue
        kind = _event_kind(event)
        if kind is None:
            skipped.append(f"{event_id}(지원하지 않는 지표)")
            continue
        data = None
        history = None
        try:
            if kind == "jobs":
                data = build_jobs_result(event.get("datetime_kst"))
                history = _history_for("employment", allow_fetch)
            elif kind == "cpi":
                data = build_cpi_result()
                history = _history_for("cpi", allow_fetch)
            elif kind == "fed":
                got = fetch_fed_statement(event)
                if got:
                    data, _meta = got
                    history = _history_for("fomc", allow_fetch)
        except Exception as exc:  # noqa: BLE001
            skipped.append(f"{event_id}(원문 실패: {str(exc)[:60]})")
            log(f"[macro] {event_id} 결과 수집 실패: {exc}")
            continue
        if not data:
            skipped.append(f"{event_id}(발표 값 미확인)")
            continue
        post, _level = build_result_post(event, data, verified_at, history=history)
        posts.append(post)
        log(f"[macro] 결과 글 생성: {event_id} {post['title'][:60]}")
    LAST_RUN = {"status": "ok" if posts or not skipped else "none",
                "reason": f"새 결과 글 {len(posts)}건" + (f" · 건너뜀 {', '.join(skipped)}" if skipped else "")}
    return posts
