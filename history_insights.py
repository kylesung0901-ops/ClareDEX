"""v70 — '즉시 열리는 잠금 보상' 두 가지가 쓰는 실제 과거 사례 계산.

1) 파생지표 센터 하단 — 지금 공포탐욕 구간과 같은 과거 날들의 이후 7일 BTC 변동.
   · 공포탐욕 일별 값: Alternative.me 공개 기록(앱이 이미 쓰는 출처)
   · BTC 일봉: 업비트 KRW-BTC(앱의 기준 시세) → 실패하면 Yahoo BTC-USD
2) 개별 글(/p/<id>) — 같은 자산·유형의 과거 공시·속보 뒤 1일·3일 실제 흐름.
   · 동전: 업비트 일봉, 미국·국내 주식·지수: Yahoo Finance 일봉
   · 그 자산의 시세를 구할 수 없으면 '시장 대표(BTC)'로 표시하고 그 사실을 화면에 적는다.

원칙
- 값을 모르면 지어내지 않는다. 표본이 3건 미만이면 통계를 만들지 않고 None 을 돌려준다.
- 계산 결과만 캐시한다(6시간). 외부 API 는 캐시가 비었을 때만 부른다.
- 방향 단정(오를 것·내릴 것)·수익률 보장 표현은 쓰지 않는다. 과거 사실만 적는다.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

import config

KST = ZoneInfo("Asia/Seoul")

FNG_URL = "https://api.alternative.me/fng/?limit=400&format=json"
UPBIT_URL = "https://api.upbit.com/v1/candles/days?market={market}&count=200"
YAHOO_URL = ("https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
             "?range=2y&interval=1d")

INSIGHT_TTL_SECONDS = 6 * 3600          # 공포탐욕·일봉은 하루 한 번 갱신되면 충분하다
CLOSES_TTL_SECONDS = 30 * 60

HISTORY_NOTE = "과거 사례이며 미래를 예측하지 않습니다"

# 공포탐욕 구간 — collector._fng_bucket 과 같은 경계를 쓴다(화면·수집이 같은 '구간'을 말하게).
FNG_BANDS: tuple[tuple[float, float, str], ...] = (
    (-1, 10, "극단적 공포"),
    (11, 25, "공포"),
    (26, 45, "공포"),
    (46, 55, "중립"),
    (56, 75, "탐욕"),
    (76, 101, "극단적 탐욕"),
)

# 화면에 내려보낼 시세 계열 — 자산 이름 → (시장, 심볼)
CASE_SERIES: dict[str, tuple[str, str]] = {
    "BTC": ("upbit", "KRW-BTC"), "비트코인": ("upbit", "KRW-BTC"),
    "ETH": ("upbit", "KRW-ETH"), "이더리움": ("upbit", "KRW-ETH"),
    "XRP": ("upbit", "KRW-XRP"), "리플": ("upbit", "KRW-XRP"),
    "SOL": ("upbit", "KRW-SOL"), "솔라나": ("upbit", "KRW-SOL"),
    "DOGE": ("upbit", "KRW-DOGE"), "도지코인": ("upbit", "KRW-DOGE"),
    "AAPL": ("yahoo", "AAPL"), "애플": ("yahoo", "AAPL"),
    "NVDA": ("yahoo", "NVDA"), "엔비디아": ("yahoo", "NVDA"),
    "TSLA": ("yahoo", "TSLA"), "테슬라": ("yahoo", "TSLA"),
    "MSFT": ("yahoo", "MSFT"), "마이크로소프트": ("yahoo", "MSFT"),
    "AMZN": ("yahoo", "AMZN"), "아마존": ("yahoo", "AMZN"),
    "삼성전자": ("yahoo", "005930.KS"), "SK하이닉스": ("yahoo", "000660.KS"),
    "현대차": ("yahoo", "005380.KS"), "NAVER": ("yahoo", "035420.KS"),
    "카카오": ("yahoo", "035720.KS"),
    "나스닥": ("yahoo", "^NDX"), "NASDAQ": ("yahoo", "^NDX"),
    "코스피": ("yahoo", "^KS11"), "KOSPI": ("yahoo", "^KS11"),
}

SERIES_LABEL = {"upbit": "업비트 일봉 종가", "yahoo": "Yahoo Finance 일봉 종가"}

_lock = threading.Lock()
_insight_cache: dict[str, Any] = {"at": 0.0, "value": None}
_closes_cache: dict[str, tuple[float, dict[str, float]]] = {}


# ---------------------------------------------------------------- 환경·캐시


def _fetch_disabled() -> bool:
    """테스트·오프라인 빌드에서 외부 호출을 끊는다(캐시 파일은 그대로 읽는다)."""
    return str(os.environ.get("CLAREDEX_HISTORY_INSIGHTS", "1")).strip().lower() in (
        "0", "false", "no", "off")


def _cache_path() -> Path:
    raw = str(os.environ.get("CLAREDEX_HISTORY_CACHE") or "").strip()
    return Path(raw) if raw else (config.DATA_DIR / "history_insights.json")


def _http_json(url: str, timeout: float = 8.0) -> Any:
    request = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (compatible; ClareDEX/1.0)",
                      "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (공개 API)
        return json.loads(response.read().decode("utf-8", "replace"))


# ---------------------------------------------------------------- 공포탐욕 구간


def fng_band(value: float) -> tuple[int, int, str]:
    """공포탐욕 값 → (하한, 상한, 구간 이름). collector._fng_bucket 과 같은 경계."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return (0, 100, "구간 확인 중")
    for low, high, label in FNG_BANDS:
        if low <= number <= high:
            return (int(max(low, 0)), int(min(high, 100)), label)
    return (0, 100, "구간 확인 중")


def _band_range_label(lo: int, hi: int) -> str:
    """'10 이하' · '11~25' · '76 이상' — 화면 미리보기 한 줄에 그대로 쓴다."""
    if lo <= 0:
        return f"{hi} 이하"
    if hi >= 100:
        return f"{lo} 이상"
    return f"{lo}~{hi}"


def _read_cache_file() -> dict | None:
    try:
        data = json.loads(_cache_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — 캐시가 없거나 깨졌으면 없는 것으로 본다
        return None
    return data if isinstance(data, dict) else None


def _write_cache_file(payload: dict) -> None:
    try:
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 — 캐시 저장 실패가 화면을 막지 않는다
        print(f"[과거 사례] 캐시 저장 실패: {exc}")


# ---------------------------------------------------------------- 시세(일봉)


def _upbit_closes(market: str) -> dict[str, float]:
    data = _http_json(UPBIT_URL.format(market=market))
    closes: dict[str, float] = {}
    for candle in data if isinstance(data, list) else []:
        day = str(candle.get("candle_date_time_kst") or "")[:10]
        try:
            closes[day] = float(candle["trade_price"])
        except (KeyError, TypeError, ValueError):
            continue
    return closes


def _yahoo_closes(symbol: str) -> dict[str, float]:
    payload = _http_json(YAHOO_URL.format(symbol=urllib.request.quote(symbol, safe="^")))
    result = (((payload or {}).get("chart") or {}).get("result") or [{}])[0]
    meta = result.get("meta") or {}
    tz_name = str(meta.get("exchangeTimezoneName") or "UTC")
    try:
        tz = ZoneInfo(tz_name)
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("UTC")
    timestamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    closes_raw = quote.get("close") or []
    closes: dict[str, float] = {}
    for stamp, value in zip(timestamps, closes_raw):
        if value is None:
            continue
        try:
            day = datetime.fromtimestamp(int(stamp), tz=tz).date().isoformat()
            closes[day] = float(value)
        except (TypeError, ValueError, OSError):
            continue
    return closes


def load_closes(kind: str, symbol: str) -> dict[str, float]:
    """(시장, 심볼) 일봉 종가 — 30분 메모리 캐시. 실패하면 빈 dict."""
    key = f"{kind}:{symbol}"
    now = time.time()
    with _lock:
        hit = _closes_cache.get(key)
        if hit and now - hit[0] < CLOSES_TTL_SECONDS:
            return hit[1]
    if _fetch_disabled():
        return {}
    try:
        closes = _upbit_closes(symbol) if kind == "upbit" else _yahoo_closes(symbol)
    except Exception as exc:  # noqa: BLE001 — 시세가 없으면 그 사례는 건너뛴다
        print(f"[과거 사례] {key} 일봉 실패: {exc}")
        closes = {}
    if closes:
        with _lock:
            _closes_cache[key] = (now, closes)
    return closes


def _btc_closes() -> dict[str, float]:
    """7일 변동 계산용 BTC 일봉 — 업비트 우선, 실패하면 달러 시세."""
    closes = load_closes("upbit", "KRW-BTC")
    return closes or load_closes("yahoo", "BTC-USD")


# ---------------------------------------------------------------- 1) 파생지표 과거 사례


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def compute_market_insight(fng_rows: Iterable[tuple[str, float]],
                           btc_closes: dict[str, float],
                           current: float | None = None,
                           series_label: str = "업비트 BTC/KRW 일봉 종가") -> dict | None:
    """공포탐욕 기록 + BTC 일봉 → 지금 구간 과거 사례 통계(순수 계산, 테스트용)."""
    rows = sorted((str(day)[:10], float(value)) for day, value in fng_rows if day)
    if not rows:
        return None
    latest_day, latest_value = rows[-1]
    value = float(current) if current is not None else latest_value
    low, high, label = fng_band(value)
    days = sorted(btc_closes)
    if not days:
        return None
    index = {day: i for i, day in enumerate(days)}
    samples: list[dict] = []
    for day, fng in rows:
        if not (low <= fng <= high):
            continue
        idx = index.get(day)
        if idx is None or idx + 7 >= len(days):
            continue
        base = float(btc_closes[day])
        if not base:
            continue
        after = float(btc_closes[days[idx + 7]])
        window = [float(btc_closes[days[idx + step]]) for step in range(1, 8)
                  if idx + step < len(days)]
        if len(window) < 7:
            continue
        samples.append({
            "date": day,
            "fng": int(round(fng)),
            "change": (after / base - 1) * 100,
            "recovered": max(window) >= base,
            "peak": (max(window) / base - 1) * 100,
            "low": (min(window) / base - 1) * 100,
        })
    if len(samples) < 3:
        return None
    changes = [s["change"] for s in samples]
    recovered = sum(1 for s in samples if s["recovered"])
    recent = sorted(samples, key=lambda s: s["date"], reverse=True)[:5]
    return {
        "ok": True,
        "as_of": config.iso_kst(),
        "fng": round(value, 1),
        "fng_day": latest_day,
        "band": {"low": low, "high": high, "label": label,
                 "range": _band_range_label(low, high)},
        "n": len(samples),
        "median": round(_median(changes), 2),
        "min": round(min(changes), 2),
        "max": round(max(changes), 2),
        "up": sum(1 for c in changes if c > 0),
        "down": sum(1 for c in changes if c < 0),
        "flat": sum(1 for c in changes if c == 0),
        "recovered": recovered,
        "period": f"{rows[0][0]}~{rows[-1][0]}",
        "series": series_label,
        "cases": [{"date": s["date"], "fng": s["fng"],
                   "change": round(s["change"], 2),
                   "recovered": s["recovered"],
                   "peak": round(s["peak"], 2), "low": round(s["low"], 2)} for s in recent],
        "note": HISTORY_NOTE,
    }


def _compute_from_network() -> dict | None:
    try:
        payload = _http_json(FNG_URL, timeout=10)
    except Exception as exc:  # noqa: BLE001
        print(f"[과거 사례] 공포탐욕 기록 실패: {exc}")
        return None
    rows: list[tuple[str, float]] = []
    for item in (payload or {}).get("data") or []:
        try:
            stamp = int(item["timestamp"])
            day = datetime.fromtimestamp(stamp, tz=ZoneInfo("UTC")).astimezone(KST).date().isoformat()
            rows.append((day, float(item["value"])))
        except (KeyError, TypeError, ValueError):
            continue
    closes = load_closes("upbit", "KRW-BTC")
    label = SERIES_LABEL["upbit"]
    if not closes:
        closes = load_closes("yahoo", "BTC-USD")
        label = SERIES_LABEL["yahoo"]
    if not closes:
        return None
    return compute_market_insight(rows, closes, series_label=label)


def market_insight(force: bool = False) -> dict | None:
    """지금 구간의 과거 사례 통계 — 메모리 → 캐시 파일 → 외부 순서로 찾는다."""
    now = time.time()
    with _lock:
        if not force and _insight_cache["value"] is not None and now - _insight_cache["at"] < INSIGHT_TTL_SECONDS:
            return _insight_cache["value"]
    cached = _read_cache_file()
    if cached and cached.get("ok"):
        try:
            stamp = datetime.fromisoformat(str(cached.get("as_of"))).timestamp()
        except (TypeError, ValueError):
            stamp = 0.0
        if not force and now - stamp < INSIGHT_TTL_SECONDS:
            with _lock:
                _insight_cache.update({"at": stamp, "value": cached})
            return cached
    if _fetch_disabled():
        return cached if cached and cached.get("ok") else None
    fresh = _compute_from_network()
    if fresh:
        _write_cache_file(fresh)
        with _lock:
            _insight_cache.update({"at": time.time(), "value": fresh})
        return fresh
    if cached and cached.get("ok"):
        return cached
    return None


def market_insight_summary(insight: dict | None, current_fng: float | None) -> dict:
    """화면(비회원·회원)이 함께 쓰는 요약 — 비회원에게는 세부 수치가 없다."""
    value = current_fng
    if value is None and insight:
        value = insight.get("fng")
    if value is None:
        return {"ok": False, "locked": True, "teaser": "",
                "band": None, "n": None, "cta": "휴대폰 인증(10초)으로 바로 열기 →"}
    low, high, label = fng_band(float(value))
    count = insight.get("n") if insight else None
    range_label = _band_range_label(low, high)
    if count:
        teaser = (f"공포탐욕 {range_label} 최근 {count}회, 그 뒤 7일 실제 변동폭 · "
                  "출발가 회복 비율 보기")
    else:
        teaser = f"지금과 같은 공포탐욕 {range_label} 구간, 그 뒤 7일 실제 변동폭 · 회복 비율 보기"
    return {
        "ok": True,
        "locked": True,
        "fng": round(float(value), 1),
        "band": {"low": low, "high": high, "label": label, "range": range_label},
        "n": count,
        "teaser": teaser,
        "cta": "휴대폰 인증(10초)으로 바로 열기 →",
    }


# ---------------------------------------------------------------- 2) 글별 과거 사례


def _post_day(post: dict) -> str:
    raw = str(post.get("published_at") or post.get("verified_at") or post.get("created_at") or "")
    return raw[:10]


def _asset_list(post: dict) -> list[str]:
    raw = post.get("affected_assets")
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return [x.strip() for x in raw.split(",") if x.strip()]
        return [str(x) for x in data if str(x).strip()] if isinstance(data, list) else []
    return []


def _resolve_series(assets: list[str]) -> tuple[str, str, str] | None:
    for asset in assets:
        found = CASE_SERIES.get(asset.strip())
        if found:
            return (found[0], found[1], asset.strip())
    return None


def _proxy_series(post: dict) -> tuple[str, str, str]:
    """그 종목의 일봉을 구할 수 없을 때 보여 줄 '같은 시장' 대표 계열.

    국내 공시는 코스닥/코스피, 미국 공시는 나스닥, 그 밖에는 BTC 로 표시하고
    화면에 '시장 대표'라고 밝힌다(개별 종목 주가인 척하지 않는다).
    """
    category = str(post.get("category") or "")
    tags = " ".join(str(t) for t in post.get("tags") or [])
    if category == "kr-stock":
        if "코스닥" in tags:
            return ("yahoo", "^KQ11", "KOSDAQ")
        return ("yahoo", "^KS11", "KOSPI")
    if category == "us-stock":
        return ("yahoo", "^NDX", "나스닥")
    return ("upbit", "KRW-BTC", "BTC")


def _pct(base: float, later: float) -> float | None:
    if not base:
        return None
    return round((later / base - 1) * 100, 2)


def build_cases(post: dict, candidates: list[dict], limit: int = 3,
                close_loader: Callable[[str, str], dict[str, float]] | None = None,
                max_age_days: int = 365) -> list[dict]:
    """같은 자산·유형의 과거 글 → 발표일 종가 대비 1일·3일 실제 변동(최대 limit건)."""
    loader = close_loader or load_closes
    current_id = str(post.get("id") or "")
    current_day = _post_day(post)
    current_assets = set(_asset_list(post))
    current_primary = (_asset_list(post) or [""])[0]
    current_topic = str(post.get("topic") or "")
    current_category = str(post.get("category") or "")
    current_series = _resolve_series(_asset_list(post))
    try:
        anchor = date.fromisoformat(current_day)
    except ValueError:
        anchor = config.now_kst().date()

    scored: list[tuple[int, str, dict]] = []
    for other in candidates:
        oid = str(other.get("id") or "")
        if not oid or oid == current_id:
            continue
        day = _post_day(other)
        try:
            day_date = date.fromisoformat(day)
        except ValueError:
            continue
        if day_date >= anchor or (anchor - day_date).days > max_age_days:
            continue
        score = 0
        other_assets = _asset_list(other)
        overlap = current_assets & set(other_assets)
        if other_assets and current_primary and other_assets[0] == current_primary:
            score += 5
        score += 2 * max(0, len(overlap) - (1 if other_assets and other_assets[0] == current_primary else 0))
        other_series = _resolve_series(other_assets)
        if current_series and other_series and current_series[:2] == other_series[:2]:
            score += 4
        if current_topic and str(other.get("topic") or "") == current_topic:
            score += 2
        if current_category and str(other.get("category") or "") == current_category:
            score += 1
        if score <= 0:
            continue
        scored.append((score, day, other))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)

    cases: list[dict] = []
    used_series: dict[str, dict[str, float]] = {}
    for _score, day, other in scored:
        resolved = _resolve_series(_asset_list(other))
        proxy = False
        if not resolved:
            resolved = _proxy_series(post)
            proxy = True
        kind, symbol, asset = resolved
        key = f"{kind}:{symbol}"
        closes = used_series.get(key)
        if closes is None:
            closes = loader(kind, symbol)
            used_series[key] = closes
        days = sorted(closes)
        if day not in closes:
            continue
        idx = days.index(day)
        if idx + 3 >= len(days):
            continue
        base = closes[day]
        d1 = _pct(base, closes[days[idx + 1]])
        d3 = _pct(base, closes[days[idx + 3]])
        if d1 is None or d3 is None:
            continue
        cases.append({
            "post_id": int(other.get("id")),
            "title": str(other.get("title") or "")[:90],
            "date": day,
            "asset": asset,
            "proxy": proxy,
            "d1": d1,
            "d3": d3,
            "series": SERIES_LABEL[kind],        })
        if len(cases) >= limit:
            break
    return cases


def build_cases_for_post(post: dict, db_list: Callable[..., list[dict]],
                         limit: int = 3) -> list[dict]:
    """DB 글 목록에서 후보를 찾아 과거 사례를 만든다(호출부가 넘긴 목록 함수 사용)."""
    try:
        candidates = db_list(limit=300)
    except Exception as exc:  # noqa: BLE001 — 글 목록이 없어도 글 화면은 뜬다
        print(f"[과거 사례] 후보 글 조회 실패: {exc}")
        return []
    return build_cases(post, candidates, limit=limit)


def format_pct(value: float | None) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "—"
    return f"{value:+.2f}%"
