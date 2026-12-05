"""모닝 브리핑 · 주간 리포트 · 과거 반응 통계 · 발표 후 복기 (PR #44).

이 모듈이 만드는 것은 모두 '확인된 사실'의 정리다.

- 브리핑: 밤사이 확인된 공식 공시 + 오늘 일정 D-day + 김프·공포탐욕·펀딩비 + 내 관심자산 요약.
  모든 회원에게 같은 형식으로 보여 주며, 개별 조언이나 매매 제안은 넣지 않는다.
- 주간 리포트: 이번 주 확인된 공시 건수 · 일정 · 다음 주 일정. 수익률은 계산하지도 표시하지도 않는다.
- 과거 반응 통계: 공식 발표 이력(CPI·FOMC·고용보고서) 뒤 BTC 1시간·24시간 변동의
  중앙값·범위·상승/하락 횟수를 공개 캔들로 계산한다. 방향을 예측하는 문구는 넣지 않는다.
- 발표 후 복기: 발표 시각 기준 T+10분·1시간·24시간에 실제로 기록한 값만 보여 준다.
  기록을 놓쳤으면 '미기록'으로 남기고 값을 지어내지 않는다.

캔들 원문(공개 API):
  · 바이낸스 공개 데이터 미러 https://data-api.binance.vision/api/v3/klines (1m · 1h)
  · OKX 공개 캔들 https://www.okx.com/api/v5/market/history-candles (폴백)
  · 업비트 공개 캔들 https://api.upbit.com/v1/candles (폴백 · KRW)
지역 제한(451) 등으로 모두 실패하면 그 발표는 '미집계'로 남기고 값을 만들지 않는다.
"""
from __future__ import annotations

import json
import os
import statistics
import threading
from datetime import datetime, timedelta
from pathlib import Path

import config

DATA_DIR = config.DATA_DIR
# 공식 발표 이력은 저장소에 함께 두는 데이터(calendar.json 과 같은 자리).
# 캐시는 실행 중에 만들어지는 값이라 data/ 에 둔다.
RELEASE_HISTORY_PATH = config.BASE_DIR / "release_history.json"
LEGACY_RELEASE_HISTORY_PATH = DATA_DIR / "release_history.json"
REACTION_CACHE_PATH = DATA_DIR / "reaction_stats_cache.json"
STATS_SAMPLE_PER_KIND = 8
STATS_CACHE_TTL_HOURS = 6

MIRROR = "https://data-api.binance.vision/api/v3/klines"
OKX_CANDLES = "https://www.okx.com/api/v5/market/history-candles"
UPBIT_MINUTE = "https://api.upbit.com/v1/candles/minutes/{unit}"

RECAP_OFFSETS = (0, 10, 60, 1440)
RECAP_OFFSET_LABELS = {0: "발표 직후", 10: "10분", 60: "1시간", 1440: "24시간"}

BRIEFING_DISCLAIMER = ("모든 회원에게 같은 형식으로 보내는 정보 요약입니다. "
                       "개별 종목 조언·매수·매도 제안이 아닙니다.")
STATS_DISCLAIMER = "과거 사례이며 미래를 예측하지 않습니다."
STATS_EXCLUDED = "주식 지수(나스닥·S&P 500)는 데이터 라이선스 문제로 제외했습니다."
REPORT_DISCLAIMER = "수익률·성과 수치는 표시하지 않습니다. 확인된 공식 원문 건수와 일정만 정리합니다."

_cache_lock = threading.Lock()


# ---------------------------------------------------------------- 공식 발표 이력

def load_release_history() -> dict:
    data = None
    for path in (RELEASE_HISTORY_PATH, LEGACY_RELEASE_HISTORY_PATH):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            break
        except Exception:  # noqa: BLE001 — 파일이 없으면 다음 경로
            continue
    if not isinstance(data, dict):
        return {"ok": False, "releases": [], "kinds": {}}
    releases = []
    for raw in data.get("releases") or []:
        if not isinstance(raw, dict):
            continue
        try:
            when = config.parse_kst(str(raw.get("datetime_kst") or ""))
        except Exception:
            continue
        releases.append({
            "id": str(raw.get("id") or f"{raw.get('kind')}-{when.isoformat()}"),
            "kind": str(raw.get("kind") or ""),
            "title": str(raw.get("title") or ""),
            "datetime_kst": config.iso_kst(when),
            "source_url": str(raw.get("source_url") or ""),
            "_when": when,
        })
    releases.sort(key=lambda r: r["_when"])
    data["releases"] = releases
    return data


def release_kind_labels() -> dict:
    return {
        "cpi": "미 CPI",
        "employment": "미 고용보고서",
        "fomc": "FOMC",
    }


# ---------------------------------------------------------------- 공개 캔들

def http_json(url: str):
    """collector.http_json 을 호출 시점에 가져온다(테스트에서 이 함수만 바꾸면 된다)."""
    import collector

    return collector.http_json(url)


def _bar_ms(bar: str) -> int:
    return 3_600_000 if str(bar).endswith("H") else 60_000


def _mirror_klines(symbol: str, interval: str, start_ms: int, end_ms: int, limit: int = 1000):
    """바이낸스 공개 데이터 미러 — 요청 구간이 limit 보다 길면 페이지를 이어 받는다(최대 3장)."""
    step = _bar_ms("1H" if interval == "1h" else "1m")
    out: list[dict] = []
    cursor = int(start_ms)
    for _page in range(3):
        if cursor > int(end_ms):
            break
        url = (f"{MIRROR}?symbol={symbol}&interval={interval}"
               f"&startTime={cursor}&endTime={int(end_ms)}&limit={int(limit)}")
        rows = http_json(url)
        if not rows:
            break
        for row in rows:
            try:
                out.append({"close_ms": int(row[6]), "close": float(row[4])})
            except (TypeError, ValueError, IndexError):
                continue
        cursor = int(rows[-1][0]) + step
    out.sort(key=lambda c: c["close_ms"])
    return out


def _okx_candles(inst: str, bar: str, start_ms: int, end_ms: int, limit: int = 100):
    url = f"{OKX_CANDLES}?instId={inst}&bar={bar}&after={int(end_ms)}&limit={int(limit)}"
    data = http_json(url)
    out = []
    for row in (data or {}).get("data") or []:
        try:
            close_ms = int(row[0]) + _bar_ms(bar)
            open_ms = int(row[0])
            if open_ms >= start_ms - _bar_ms(bar):
                out.append({"close_ms": close_ms, "close": float(row[4])})
        except (TypeError, ValueError, IndexError):
            continue
    out.sort(key=lambda c: c["close_ms"])
    return out


def _bar_ms(bar: str) -> int:
    return 3_600_000 if bar.endswith("H") else 60_000


def _upbit_candles(market: str, unit: int, to_iso: str, count: int = 200):
    url = f"{UPBIT_MINUTE.format(unit=unit)}?market={market}&count={int(count)}&to={to_iso}"
    rows = http_json(url)
    out = []
    for row in rows or []:
        try:
            close = float(row["trade_price"])
            when = config.parse_kst(str(row["candle_date_time_utc"]).replace("T", " ") + "+00:00")
            out.append({"close_ms": int((when + timedelta(minutes=unit)).timestamp() * 1000),
                        "close": close})
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda c: c["close_ms"])
    return out


def _candles_around(release: datetime, minutes_back: int, minutes_after: int,
                    interval: str = "1m", symbol: str = "BTCUSDT"):
    """발표 시각 앞뒤 구간의 캔들. 소스가 실패하면 다음 소스로 넘어간다."""
    start_ms = int((release - timedelta(minutes=minutes_back)).timestamp() * 1000)
    end_ms = int((release + timedelta(minutes=minutes_after)).timestamp() * 1000)
    errors: list[str] = []
    is_btc = symbol.upper().startswith("BTC")
    for name, loader in (
        ("바이낸스 공개 캔들(data-api.binance.vision)", lambda: _mirror_klines(symbol, interval, start_ms, end_ms)),
        ("OKX 공개 캔들", lambda: _okx_candles("BTC-USDT-SWAP" if is_btc else "ETH-USDT-SWAP",
                                              "1H" if interval == "1h" else "1m",
                                              start_ms, end_ms)),
        ("업비트 공개 캔들", lambda: _upbit_candles("KRW-BTC" if is_btc else "KRW-ETH",
                                                  60 if interval == "1h" else 1,
                                                  config.iso_kst(release + timedelta(minutes=minutes_after)))),
    ):
        try:
            candles = loader()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
            continue
        if candles:
            return name, candles, errors
        errors.append(f"{name}: 빈 응답")
    return None, [], errors


def _close_at(candles: list[dict], when: datetime, max_lag_minutes: int = 5) -> tuple[int, float] | None:
    """when 이전(같은 시각 포함)에 마감된 마지막 캔들 (지연 분, 종가).

    지연이 max_lag_minutes 보다 크면 '그 시각의 값'이 아니므로 None(비슷한 값을 대신 쓰지 않는다).
    """
    target = int(when.timestamp() * 1000)
    best = None
    for candle in candles:
        if candle["close_ms"] <= target + 1000:
            best = candle
        else:
            break
    if not best:
        return None
    lag = max(0, (target - best["close_ms"]) // 60000)
    if lag > max_lag_minutes:
        return None
    return int(lag), float(best["close"])


def compute_release_window(release: datetime) -> dict:
    """발표 1건의 BTC 변동 — T+10분·1시간·24시간. 기준은 발표 시각 직전 마감 봉 종가."""
    errors: list[str] = []
    for interval, minutes_after in (("1m", 1442), ("1h", 26 * 60)):
        source, candles, errors = _candles_around(release, 5 if interval == "1m" else 120,
                                                  minutes_after, interval=interval)
        if not candles:
            continue
        base = _close_at(candles, release, max_lag_minutes=5 if interval == "1m" else 65)
        if not base:
            continue
        base_lag, base_price = base
        out: dict = {"basis": "1m" if interval == "1m" else "1h", "source": source,
                     "base_price": round(base_price, 2), "base_lag_minutes": base_lag}
        ok = True
        for label, minutes in (("10m", 10), ("1h", 60), ("24h", 1440)):
            found = _close_at(candles, release + timedelta(minutes=minutes),
                              max_lag_minutes=5 if interval == "1m" else 65)
            if not found:
                out[f"{label}_pct"] = None
                ok = False
                continue
            lag, price = found
            out[f"{label}_pct"] = round((price / base_price - 1) * 100, 2)
            out[f"{label}_lag_minutes"] = lag
        out["status"] = "ok" if ok else "partial"
        return out
    return {"status": "failed", "errors": errors[:3]}


# ---------------------------------------------------------------- 과거 반응 통계 캐시

def _load_cache() -> dict:
    try:
        return json.loads(REACTION_CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"version": 1, "releases": {}}


def _save_cache(cache: dict) -> None:
    try:
        REACTION_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = REACTION_CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(REACTION_CACHE_PATH)
    except Exception:  # noqa: BLE001 — 캐시를 못 써도 응답은 만든다
        pass


def _cache_fresh(item: dict, now: datetime) -> bool:
    try:
        at = config.parse_kst(str(item.get("fetched_at") or ""))
    except Exception:
        return False
    ttl = timedelta(hours=STATS_CACHE_TTL_HOURS)
    if item.get("status") != "ok":
        ttl = timedelta(hours=1)
    return now - at < ttl


def ensure_release_stats(releases: list[dict], now: datetime | None = None,
                         allow_fetch: bool = True) -> dict:
    """발표별 변동을 계산해 캐시 파일에 쌓는다. 이미 계산한 발표는 다시 받지 않는다."""
    now = now or config.now_kst()
    with _cache_lock:
        cache = _load_cache()
        stored = cache.setdefault("releases", {})
        changed = False
        for release in releases:
            key = release["id"]
            item = stored.get(key)
            if item and _cache_fresh(item, now):
                continue
            if not allow_fetch:
                continue
            computed = compute_release_window(release["_when"])
            computed["fetched_at"] = config.iso_kst(now)
            computed["release_at"] = release["datetime_kst"]
            stored[key] = computed
            changed = True
        if changed:
            cache["version"] = 1
            _save_cache(cache)
        return cache


def _stat_block(values: list[float | None]) -> dict:
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return {"n": 0, "median": None, "min": None, "max": None,
                "up": 0, "down": 0, "flat": 0}
    up = sum(1 for v in clean if v > 0)
    down = sum(1 for v in clean if v < 0)
    return {
        "n": len(clean),
        "median": round(statistics.median(clean), 2),
        "min": round(min(clean), 2),
        "max": round(max(clean), 2),
        "up": up, "down": down, "flat": len(clean) - up - down,
    }


def _fetch_enabled() -> bool:
    """외부 캔들 API 호출 허용 여부 — CLAREDEX_STATS_FETCH=0 이면 캐시만 쓴다(테스트·오프라인)."""
    return str(os.environ.get("CLAREDEX_STATS_FETCH", "1")).strip().lower() not in (
        "0", "false", "no", "off")


def reaction_stats(kind: str | None = None, now: datetime | None = None,
                   allow_fetch: bool = True, sample: int = STATS_SAMPLE_PER_KIND) -> dict:
    """공식 발표 뒤 BTC 반응 통계. 방향 예측 없이 과거 값만 요약한다."""
    now = now or config.now_kst()
    allow_fetch = bool(allow_fetch) and _fetch_enabled()
    history = load_release_history()
    releases = [r for r in history.get("releases") or [] if r["_when"] <= now]
    kinds = list(release_kind_labels().items())
    if kind:
        kinds = [(k, label) for k, label in kinds if k == kind]
    selected: list[dict] = []
    for key, _label in kinds:
        selected.extend([r for r in releases if r["kind"] == key][-sample:])
    cache = ensure_release_stats(selected, now=now, allow_fetch=allow_fetch)
    stored = cache.get("releases") or {}

    out_kinds = []
    for key, label in kinds:
        items = [r for r in selected if r["kind"] == key]
        samples = []
        for release in items:
            item = stored.get(release["id"]) or {}
            samples.append({
                "event_id": release["id"],
                "title": release["title"],
                "released_at": release["datetime_kst"],
                "status": item.get("status") or "pending",
                "basis": item.get("basis"),
                "source": item.get("source"),
                "btc_1h_pct": item.get("1h_pct"),
                "btc_24h_pct": item.get("24h_pct"),
            })
        computed = [s for s in samples if s["status"] in ("ok", "partial")]
        h1 = _stat_block([s["btc_1h_pct"] for s in computed])
        h24 = _stat_block([s["btc_24h_pct"] for s in computed])
        out_kinds.append({
            "kind": key,
            "label": label,
            "event_count": len(samples),
            "computed_count": len(computed),
            "uncomputed_count": len(samples) - len(computed),
            "window": {
                "from": samples[0]["released_at"][:10] if samples else None,
                "to": samples[-1]["released_at"][:10] if samples else None,
            },
            "stats": {"h1": h1, "h24": h24},
            "samples": samples,
        })
    return {
        "ok": True,
        "generated_at": config.iso_kst(now),
        "disclaimer": STATS_DISCLAIMER,
        "excluded": STATS_EXCLUDED,
        "formula": (
            "산식 · 발표 시각 직전에 마감된 1분 봉(없으면 1시간 봉)의 종가를 기준으로, "
            "발표 10분·1시간·24시간 뒤에 마감된 봉의 종가까지의 변동률을 계산했습니다. "
            "중앙값은 발표별 변동률의 가운데 값, 범위는 최소~최대, 상승/하락 횟수는 0% 초과/미만입니다."
        ),
        "source": "바이낸스 공개 캔들(data-api.binance.vision) · OKX·업비트 공개 캔들(폴백)",
        "notice": STATS_DISCLAIMER + " 표본 수·기간·산식을 함께 표시합니다.",
        "kinds": out_kinds,
    }


# ---------------------------------------------------------------- 모닝 브리핑

def _post_brief(post: dict) -> dict:
    return {
        "id": post.get("id"),
        "title": post.get("title"),
        "source_name": post.get("source_name"),
        "importance": post.get("importance") or "B",
        "verified_at": post.get("verified_at"),
        "created_at": post.get("created_at"),
        "conclusion": post.get("conclusion"),
        "permalink": f"/p/{post.get('id')}" if post.get("id") is not None else None,
    }


def _posts_between(conn, since: datetime, until: datetime, limit: int = 40) -> list[dict]:
    import db

    since_iso, until_iso = config.iso_kst(since), config.iso_kst(until)
    rows = conn.execute(
        "SELECT * FROM posts WHERE status = 'published'"
        " AND COALESCE(verified_at, created_at) >= ? AND COALESCE(verified_at, created_at) <= ?"
        " ORDER BY COALESCE(verified_at, created_at) DESC LIMIT ?",
        (since_iso, until_iso, int(limit)),
    ).fetchall()
    return [db.row_to_post(r) for r in rows]


def _indicator_block(market: dict | None) -> list[dict]:
    values = (market or {}).get("values") or {}
    items = {i.get("key"): i for i in (market or {}).get("items") or []}
    out = []
    for key, label in (("kimchi_premium", "김치프리미엄"),
                       ("fear_greed", "공포탐욕지수"),
                       ("funding_pct", "BTC 펀딩비")):
        item = items.get(key) or items.get("fng" if key == "fear_greed" else key) or {}
        value = values.get(key)
        if key == "fear_greed" and value is None:
            value = values.get("fng")
        display = item.get("display")
        if display is None and value is not None:
            display = config.fmt_alert_value(key if key != "fear_greed" else "fng", value)
        out.append({
            "key": key,
            "label": label,
            "value": value,
            "display": display or "—",
            "source": item.get("source"),
            "as_of": item.get("as_of"),
            "note": item.get("note"),
        })
    return out


def _today_events(now: datetime) -> list[dict]:
    calendar = config.load_calendar()
    today = now.date()
    events = []
    for event in calendar.get("events") or []:
        try:
            when = config.parse_kst(event["datetime_kst"])
        except Exception:
            continue
        if when.date() != today:
            continue
        events.append({
            "id": event.get("id"),
            "title": event.get("title"),
            "org": event.get("org"),
            "datetime_kst": event.get("datetime_kst"),
            "local_time": event.get("local_time"),
            "importance": event.get("importance"),
            # 오늘 안에서 몇 시간 뒤인지(D-day 는 늘 0, 시각까지 보여 준다)
            "hours_left": round((when - now).total_seconds() / 3600, 1),
            "checklist": event.get("checklist") or [],
            "source_url": event.get("source_url"),
            "note": event.get("note"),
        })
    events.sort(key=lambda e: e["datetime_kst"])
    return events


def _upcoming_events(now: datetime, limit: int = 4) -> list[dict]:
    calendar = config.load_calendar()
    out = []
    for event in calendar.get("events") or []:
        try:
            when = config.parse_kst(event["datetime_kst"])
        except Exception:
            continue
        if when < now:
            continue
        out.append({
            "id": event.get("id"), "title": event.get("title"), "org": event.get("org"),
            "datetime_kst": event.get("datetime_kst"), "importance": event.get("importance"),
            "checklist": event.get("checklist") or [], "source_url": event.get("source_url"),
            "dday": (when.date() - now.date()).days,
        })
        if len(out) >= limit:
            break
    return out


def _watch_block(conn, user: dict | None, market: dict | None, today_posts: list[dict]) -> dict:
    if not user:
        return {"member": False, "assets": [], "note": "로그인하면 내 관심자산만 따로 정리해 보여 드립니다."}
    import db

    watchlist = db.member_preferences(user).get("watchlist") or []
    values = (market or {}).get("values") or {}
    items = {i.get("key"): i for i in (market or {}).get("items") or []}
    assets = []
    for asset in watchlist:
        matches = [p for p in today_posts if db.post_watch_assets(p, [asset])]
        entry = {"asset": asset, "official_posts": len(matches),
                 "latest": [_post_brief(p) for p in matches[:2]]}
        price_key = {"BTC": "btc_krw", "ETH": "eth_krw"}.get(asset)
        if price_key and items.get(price_key):
            item = items[price_key]
            entry["price"] = item.get("display")
            entry["change_pct"] = item.get("delta")
            entry["price_source"] = item.get("source")
        assets.append(entry)
    return {"member": True, "assets": assets,
            "note": "관심자산별로 오늘 확인된 공식 원문 건수만 셉니다. 가격은 업비트 현재가 기준입니다."}


def _streak_badge(streak: int) -> str:
    if streak >= 30:
        return "30일 연속"
    if streak >= 7:
        return f"{streak}일 연속"
    return "시작" if streak == 0 else f"{streak}일"


def _digest_block(conn, now: datetime) -> dict | None:
    """아침 브리핑의 '어제 국내 공시 요약' 칸 — 하루 1장 요약 글(3회차 B-17)이 있을 때만."""
    import db

    post = db.latest_topic_post(conn, "daily-digest", days=2)
    if not post:
        return None
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    numbers = [str(n.get("label") or "") + " " + str(n.get("display") or "")
               for n in (card.get("numbers") or [])[:3] if n.get("label")]
    return {
        "title": str(post.get("title") or ""),
        "conclusion": str(post.get("conclusion") or ""),
        "permalink": f"/p/{int(post['id'])}",
        "numbers": [n.strip() for n in numbers if n.strip()],
        "published_at": post.get("published_at"),
    }


def build_briefing(conn, *, user: dict | None = None, market: dict | None = None,
                   now: datetime | None = None) -> dict:
    """GET /api/briefing — 오늘 확인할 항목. 회원별 내용은 '내 관심자산' 칸에만 들어간다."""
    now = now or config.now_kst()
    overnight_since = now - timedelta(hours=18)
    overnight = _posts_between(conn, overnight_since, now)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_posts = _posts_between(conn, today_start, now, limit=80)
    today_events = _today_events(now)

    checklist = []
    checks: dict[str, bool] = {}
    streak = 0
    if user:
        import db

        checks = db.briefing_checks(conn, int(user["id"]), now.strftime("%Y-%m-%d"))
        streak = db.briefing_streak(conn, int(user["id"]))
    checklist = [
        {"item": "schedule", "label": "오늘의 일정",
         "detail": (f"{today_events[0]['title']} · {today_events[0]['datetime_kst'][11:16]} KST"
                    if today_events else "오늘 예정된 공식 일정이 없습니다"),
         "count": len(today_events), "checked": bool(checks.get("schedule"))},
        {"item": "filings", "label": "내 종목 공시",
         "detail": (f"오늘 확인 {len(today_posts)}건" if today_posts else "오늘 확인된 공식 원문이 아직 없습니다"),
         "count": len(today_posts), "checked": bool(checks.get("filings"))},
        {"item": "indicators", "label": "지표 3칸",
         "detail": "김프 · 공포탐욕 · 펀딩비",
         "count": sum(1 for i in _indicator_block(market) if i.get("value") is not None),
         "checked": bool(checks.get("indicators"))},
    ]

    return {
        "ok": True,
        "generated_at": config.iso_kst(now),
        "date_kst": now.strftime("%Y-%m-%d"),
        "format_title": "오늘 확인할 항목",
        "overnight": {
            "since": config.iso_kst(overnight_since),
            "until": config.iso_kst(now),
            "label": "밤사이 확인된 공식 공시",
            "count": len(overnight),
            "items": [_post_brief(p) for p in overnight[:8]],
        },
        "today_events": today_events,
        "digest": _digest_block(conn, now),
        "upcoming_events": _upcoming_events(now),
        "indicators": _indicator_block(market),
        "watch": _watch_block(conn, user, market, today_posts),
        "checklist": {
            "items": checklist,
            "streak": streak,
            "streak_badge": _streak_badge(streak),
            "note": "확인한 날이 이어지면 배지로만 표시합니다. 포인트·혜택·거래 유도는 없습니다.",
        },
        "notices": [],
        "disclaimer": BRIEFING_DISCLAIMER,
        "briefing_subscribed": bool(user and int(user.get("briefing_subscribed") or 0)),
    }


# ---------------------------------------------------------------- 주간 리포트

def build_weekly_report(conn, now: datetime | None = None) -> dict:
    """GET /api/weekly-report — 이번 주 공시·일정 결과·다음 주 일정. 수익률 없음."""
    import db

    now = now or config.now_kst()
    start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=7)
    next_start, next_end = end, end + timedelta(days=7)

    posts = _posts_between(conn, start, min(now, end), limit=500)
    by_category: dict[str, int] = {}
    by_source: dict[str, int] = {}
    for post in posts:
        cat = str(post.get("category") or "기타")
        by_category[cat] = by_category.get(cat, 0) + 1
        src = str(post.get("source_name") or "기타")
        by_source[src] = by_source.get(src, 0) + 1

    calendar = config.load_calendar()
    week_events, next_events = [], []
    for event in calendar.get("events") or []:
        try:
            when = config.parse_kst(event["datetime_kst"])
        except Exception:
            continue
        row = {"id": event.get("id"), "title": event.get("title"), "org": event.get("org"),
               "datetime_kst": event.get("datetime_kst"), "importance": event.get("importance"),
               "checklist": event.get("checklist") or [], "source_url": event.get("source_url")}
        if start <= when < end:
            recorded = any(s.get("status") in ("recorded",) for s in
                           db.list_recap_snapshots(conn, [str(event.get("id"))]).get(str(event.get("id")), []))
            row["status"] = ("복기 기록 있음" if recorded else
                             ("발표 시각 지남" if when <= now else "발표 예정"))
            week_events.append(row)
        elif next_start <= when < next_end:
            row["dday"] = (when.date() - now.date()).days
            next_events.append(row)

    return {
        "ok": True,
        "generated_at": config.iso_kst(now),
        "week": {"start": start.strftime("%Y-%m-%d"), "end": (end - timedelta(days=1)).strftime("%Y-%m-%d"),
                 "label": f"{start.strftime('%m/%d')}~{(end - timedelta(days=1)).strftime('%m/%d')}"},
        "filings": {
            "total": len(posts),
            "by_category": by_category,
            "by_source": dict(sorted(by_source.items(), key=lambda kv: -kv[1])[:6]),
            "top": [_post_brief(p) for p in posts[:5]],
        },
        "events": week_events,
        "next_week": {"start": next_start.strftime("%Y-%m-%d"),
                      "end": (next_end - timedelta(days=1)).strftime("%Y-%m-%d"),
                      "items": next_events},
        "disclaimer": REPORT_DISCLAIMER,
        "notices": [],
        "track_note": "weekly_report_open",
    }


# ---------------------------------------------------------------- 발표 후 복기

def _recap_candidates(now: datetime, limit: int = 4) -> list[dict]:
    """복기 카드 대상 — 최근에 지난 S등급 일정 + 공식 발표 이력(CPI·FOMC·고용)."""
    candidates: list[dict] = []
    calendar = config.load_calendar()
    for event in calendar.get("events") or []:
        if str(event.get("importance") or "").upper() != "S":
            continue
        try:
            when = config.parse_kst(event["datetime_kst"])
        except Exception:
            continue
        if when > now or when < now - timedelta(days=30):
            continue
        candidates.append({"event_id": str(event.get("id")), "title": event.get("title"),
                           "org": event.get("org"), "datetime_kst": event["datetime_kst"],
                           "when": when, "source_url": event.get("source_url"), "origin": "calendar"})
    history = load_release_history()
    for release in [r for r in history.get("releases") or [] if r["_when"] <= now][-3:]:
        candidates.append({"event_id": release["id"], "title": release["title"],
                           "org": "미 노동통계국(BLS)" if release["kind"] != "fomc" else "미 연방준비제도(Fed)",
                           "datetime_kst": release["datetime_kst"], "when": release["_when"],
                           "source_url": release["source_url"], "origin": "release_history"})
    candidates.sort(key=lambda c: c["when"], reverse=True)
    return candidates[:limit]


def _series_for_event(event_when: datetime, symbol: str) -> tuple[str | None, list[dict], str | None]:
    """발표 앞뒤 24시간의 캔들 한 벌 — 1분 봉 우선, 안 되면 1시간 봉."""
    for interval, minutes_after in (("1m", 1445), ("1h", 26 * 60)):
        source, candles, _errors = _candles_around(event_when, 5, minutes_after, interval=interval,
                                                   symbol=symbol)
        if candles:
            return source, candles, interval
    return None, [], None


def _candle_snapshot(candles: list[dict], event_when: datetime, offset_minutes: int) -> dict | None:
    """발표 시각 + offset 에 마감된 봉의 종가(지연 5분 이내일 때만)."""
    found = _close_at(candles, event_when + timedelta(minutes=offset_minutes), max_lag_minutes=5)
    if not found:
        return None
    lag, price = found
    return {"price": price, "lag_minutes": lag}


def _backfill_candle_snapshots(conn, event: dict, now: datetime) -> None:
    """과거 발표의 BTC·ETH 변화를 공개 캔들로 채운다(원달러·김프는 당시 실시간 값이 없어 비운다).

    'missed'(기록 시점을 놓쳤음)로 남은 칸도 공개 캔들로 다시 계산할 수 있으면 실제 값으로 바꾼다.
    """
    import db

    existing = {int(row["offset_minutes"]): str(row.get("status") or "")
                for row in db.list_recap_snapshots(conn, [event["event_id"]]).get(event["event_id"], [])}
    missing = [o for o in RECAP_OFFSETS if (o not in existing or existing.get(o) == "missed")
               and event["when"] + timedelta(minutes=o) <= now]
    if not missing:
        return
    btc_source, btc_candles, btc_basis = _series_for_event(event["when"], "BTCUSDT")
    eth_source, eth_candles, _eth_basis = _series_for_event(event["when"], "ETHUSDT")
    if not btc_candles:
        return
    for offset in missing:
        snap = _candle_snapshot(btc_candles, event["when"], offset)
        if not snap:
            continue
        eth = _candle_snapshot(eth_candles, event["when"], offset) if eth_candles else None
        db.upsert_recap_snapshot(
            conn, event["event_id"], offset,
            captured_at=config.iso_kst(event["when"] + timedelta(minutes=offset)),
            btc_usd=round(snap["price"], 2),
            eth_usd=round(eth["price"], 2) if eth else None,
            source=f"바이낸스 공개 캔들({btc_basis})" if btc_source else None,
            status="recorded",
            note=("공개 캔들로 발표 시각 기준 가격을 다시 계산했습니다. "
                  "원달러·김프는 당시 실시간 값이 없어 표시하지 않습니다."),
        )


def _matching_post(conn, event: dict) -> dict | None:
    """발표 직후 올라온 공식 글 — 원문 핵심 수치를 복기 카드에 붙인다."""
    import db

    topics = ("fomc-statement", "us-macro", "kr-macro")
    when = event["when"]
    rows = conn.execute(
        "SELECT * FROM posts WHERE status = 'published' AND topic IN (?, ?, ?)"
        " AND COALESCE(verified_at, created_at) >= ? AND COALESCE(verified_at, created_at) <= ?"
        " ORDER BY COALESCE(verified_at, created_at) ASC LIMIT 1",
        (*topics, config.iso_kst(when - timedelta(minutes=30)),
         config.iso_kst(when + timedelta(hours=6))),
    ).fetchall()
    if not rows:
        return None
    post = db.row_to_post(rows[0])
    return {"id": post.get("id"), "title": post.get("title"),
            "key_numbers": post.get("key_numbers") or [],
            "conclusion": post.get("conclusion"),
            "permalink": f"/p/{post.get('id')}"}


def build_recap(conn, now: datetime | None = None, allow_fetch: bool = True) -> dict:
    """GET /api/recap — 발표 후 T+10분·1시간·24시간 값. 기록된 값만 보여 준다."""
    import db

    now = now or config.now_kst()
    candidates = _recap_candidates(now)
    if allow_fetch and _fetch_enabled():
        for event in candidates:
            if event["origin"] == "release_history":
                try:
                    _backfill_candle_snapshots(conn, event, now)
                except Exception:  # noqa: BLE001 — 백필 실패가 응답을 막지 않는다
                    pass
    stored = db.list_recap_snapshots(conn, [c["event_id"] for c in candidates])
    cards = []
    for event in candidates:
        rows = stored.get(event["event_id"]) or []
        base = next((r for r in rows if int(r["offset_minutes"]) == 0 and r.get("btc_usd")), None)
        offsets = []
        for offset in RECAP_OFFSETS:
            row = next((r for r in rows if int(r["offset_minutes"]) == offset), None)
            entry = {"offset_minutes": offset, "label": RECAP_OFFSET_LABELS[offset]}
            if not row:
                entry.update({"status": "missing", "note": "기록 시점을 놓쳤습니다"})
            else:
                entry.update({
                    "status": row.get("status") or "recorded",
                    "captured_at": row.get("captured_at"),
                    "source": row.get("source"),
                    "btc_usd": row.get("btc_usd"),
                    "eth_usd": row.get("eth_usd"),
                    "usdkrw": row.get("usdkrw"),
                    "kimp_pct": row.get("kimp_pct"),
                    "note": row.get("note"),
                })
                if base and offset != 0 and row.get("btc_usd"):
                    entry["btc_pct"] = round((row["btc_usd"] / base["btc_usd"] - 1) * 100, 2)
                if base and offset != 0 and row.get("eth_usd") and base.get("eth_usd"):
                    entry["eth_pct"] = round((row["eth_usd"] / base["eth_usd"] - 1) * 100, 2)
                if base and offset != 0 and row.get("usdkrw") and base.get("usdkrw"):
                    entry["fx_pct"] = round((row["usdkrw"] / base["usdkrw"] - 1) * 100, 2)
                if offset != 0 and row.get("kimp_pct") is not None and base and base.get("kimp_pct") is not None:
                    entry["kimp_delta_pp"] = round(row["kimp_pct"] - base["kimp_pct"], 2)
            offsets.append(entry)
        recorded = [o for o in offsets if o.get("status") not in ("missing", "missed")]
        cards.append({
            "event_id": event["event_id"],
            "title": event["title"],
            "org": event["org"],
            "released_at": event["datetime_kst"],
            "source_url": event["source_url"],
            "origin": event["origin"],
            "offsets": offsets,
            "recorded_count": len(recorded),
            "status": "recorded" if len(recorded) >= 3 else ("partial" if recorded else "pending"),
            "post": _matching_post(conn, event),
            "note": ("같은 시간대에 이렇게 움직였다는 기록입니다. 원인을 단정하지 않습니다."
                     if recorded else "발표 시각이 지난 뒤 자동으로 기록합니다. 기록을 놓치면 값을 지어내지 않습니다."),
        })
    return {
        "ok": True,
        "generated_at": config.iso_kst(now),
        "disclaimer": "가격 변화는 같은 시간대의 기록이며 발표가 원인이라고 단정하지 않습니다.",
        "count": len(cards),
        "cards": cards,
        "offsets": [{"minutes": o, "label": RECAP_OFFSET_LABELS[o]} for o in RECAP_OFFSETS],
    }


# ---------------------------------------------------------------- 발표 직후 자동 기록

RECAP_CAPTURE_TOLERANCE_MINUTES = {0: 20, 10: 25, 60: 45, 1440: 120}


def capture_recap_snapshots(conn, now: datetime | None = None, market_fn=None) -> dict:
    """서버 루프 — 발표가 지난 S일정의 T+0·10분·1시간·24시간 값을 지금 시세로 기록한다.

    · 기록 창을 놓쳤으면 status='missed' 로 남기고 값을 지어내지 않는다.
    · market_fn() 은 {btc_usd, eth_usd, usdkrw, kimp_pct, source} 를 돌려주는 함수.
    """
    import db

    now = now or config.now_kst()
    result = {"ok": True, "captured": 0, "missed": 0, "checked": 0}
    due: list[tuple[dict, int, datetime]] = []
    for event in _recap_candidates(now, limit=6):
        if event.get("origin") == "release_history":
            # 과거 공식 발표는 요청 때 공개 캔들로 계산한다(지금 시세로 대신 채우지 않는다).
            continue
        recorded = db.recap_recorded_offsets(conn, event["event_id"])
        for offset in RECAP_OFFSETS:
            if offset in recorded:
                continue
            at = event["when"] + timedelta(minutes=offset)
            if at > now:
                continue
            tolerance = RECAP_CAPTURE_TOLERANCE_MINUTES.get(offset, 30)
            if (now - at) > timedelta(minutes=tolerance):
                db.upsert_recap_snapshot(
                    conn, event["event_id"], offset, captured_at=config.iso_kst(now),
                    status="missed",
                    note=f"발표 {RECAP_OFFSET_LABELS[offset]} 시점 기록을 놓쳤습니다(값 없음).")
                result["missed"] += 1
                continue
            due.append((event, offset, at))
    result["checked"] = len(due)
    if not due:
        return result
    if market_fn is None:
        import collector

        market_fn = collector.market_snapshot
    try:
        snap = market_fn() or {}
    except Exception as exc:  # noqa: BLE001 — 시세를 못 받으면 기록하지 않는다
        return {**result, "error": str(exc)}
    if not snap.get("btc_usd"):
        return {**result, "error": "BTC/USD 시세를 확인하지 못했습니다."}
    for event, offset, at in due:
        db.upsert_recap_snapshot(
            conn, event["event_id"], offset, captured_at=config.iso_kst(now),
            btc_usd=snap.get("btc_usd"), eth_usd=snap.get("eth_usd"),
            usdkrw=snap.get("usdkrw"), kimp_pct=snap.get("kimp_pct"),
            source=snap.get("source") or "실시간 시세", status="recorded",
            note=(None if offset else "발표 시각 전후 기준값"),
        )
        result["captured"] += 1
    return result
