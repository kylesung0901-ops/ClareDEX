"""클레어덱스 급속보 — **급변했을 때만**, 링크 없이, 매번 새로 그리는 실시세 차트.

사용자 지시(2026-12-04 17:48, 쓰레드 스크린샷 첨부)
  "이거 지금도 올라오잖아 / 계속 클레어덱스 홈페이지 주소 같이 올리면서
   이런 프레젠테이션 화면같은거 올리지 말라니까? / 개 의미가 없어
   완전 급속보일때만 올리는것이고
   속보일때만 내용을 사람들이 정말 궁금한것만 가독성있게 만들고 이미지도 완전 새롭게 만들어서 올려줘
   이미 툴에 있는거 숫자만 바꿔서 하지 말록"

규칙
  1) 일반·랜덤 슬롯 발행은 없다. 급속보(BTC/ETH ±5%, 김프 급변, S급 긴급 속보)만 나간다.
  2) 쓰레드·텔레그램·릴스 캡션에 홈페이지 주소·브랜드 홍보·해시태그 도배를 넣지 않는다.
     사람들이 궁금한 것(무슨 일·얼마가 움직였나·왜 중요한가)만 3~4줄.
  3) 이미지는 고정 틀에 숫자만 바꾸는 카드가 아니다. 그 속보의 **실제 분봉**(업비트)을
     받아와 움직임이 시작된 구간·저점·현재가를 표시한 새 차트를 매번 그린다.
     GEMINI_API_KEY/GOOGLE_API_KEY 가 있으면 속보 맥락의 배경 이미지를 만들어 차트 밑에
     깔고, 없으면 그라데이션 배경 위에 같은 차트를 그린다.

CLI
    python3 sns_breaking.py check                 # 지금 급속보인지
    python3 sns_breaking.py sample --out tmp      # 샘플 본문 + 이미지 생성(발행 없음)

소재 우선순위(2026-12-14 2차)
  · 코인·거시·미국장/대형주 이슈가 하나라도 있으면 소형 개별주 공시(유상증자·전환사채·
    단일판매계약 등)는 그날의 최대이슈로 뽑히지 않는다 — 사람들이 궁금해하는 순서대로 고른다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

import config
import sns_studio

# --------------------------------------------------------------------------- 상수
MOVE_PCT_DEFAULT = 5.0          # BTC·ETH 24시간 변동률 ±5% 이상이면 급속보
KIMP_SURGE_DEFAULT = 5.0        # 김프 +5% 이상
KIMP_DISCOUNT_DEFAULT = -2.0    # 김프 -2% 이하(역프리미엄)
MIN_GAP_MINUTES_DEFAULT = 30    # 급속보 사이 최소 간격 — 같은 사건을 연달아 올리지 않는다
CANDLE_TTL_MINUTES = 8
POST_WINDOW_MINUTES = 25
VISUAL_SIZE = (1080, 1350)      # 쓰레드·텔레그램 사진(4:5)
SQUARE_SIZE = (1080, 1080)      # 릴스 가운데 컷
MEDIA_SUBDIR = "breaking"

# 긴급속보로 볼 S급 속보 제목 키워드 — 거시·시장을 흔드는 사건만.
URGENT_POST_WORDS = (
    "급락", "급등", "폭락", "폭등", "서킷", "거래정지", "전쟁", "비상", "셧다운",
    "금리 인하", "금리인하", "금리 인상", "금리인상", "파산", "해킹", "디폴트",
    "circuit", "halt", "crash", "plunge", "soar", "bankrupt", "hack",
)

# 2026-12-14 — 매일 '최대이슈'를 고르는 기준. 숫자 ±%보다 시장을 흔든 사건이 먼저다.
#   값이 클수록 그날의 최대이슈·긴급속보 1순위에 가깝다(공시·속보 → 가격 급변 → 김프 순).
MARKET_SHOCK_KEYWORDS: dict[str, float] = {
    "연준": 3.0, "fomc": 3.0, "서킷": 3.0, "기준금리": 3.0, "블랙먼데이": 3.0,
    "금리 인하": 2.8, "금리인하": 2.8, "금리 인상": 2.8, "금리인상": 2.8, "금리": 2.2,
    "cpi": 2.6, "소비자물가": 2.6, "물가": 2.0, "고용지표": 2.4, "비농업": 2.4,
    "고용": 1.8, "실업": 2.0, "관세": 2.4, "무역협상": 2.0, "환율": 1.6,
    "전쟁": 2.6, "전면전": 2.8, "미사일": 2.0, "휴전": 2.0, "제재": 2.0,
    "해킹": 2.6, "상폐": 2.6, "상장폐지": 2.6, "디폴트": 2.8, "파산": 2.6, "셧다운": 2.4,
    "etf": 2.0, "청산": 2.2, "강제청산": 2.4, "유상증자": 1.8, "전환사채": 1.6,
    "공시": 1.6, "감자": 1.8, "무상증자": 1.4, "횡령": 2.2, "배임": 2.2,
    "rate hike": 2.8, "rate cut": 2.8, "tariff": 2.4, "war": 2.6, "halt": 2.6,
    "hack": 2.6, "delist": 2.6, "liquidat": 2.2, "bankrupt": 2.6, "crash": 2.4,
    "plunge": 2.2, "circuit": 3.0, "federal reserve": 2.8,
}
ISSUE_WINDOW_HOURS = 24.0       # 최대이슈는 '오늘' 하루 안의 소재에서 고른다
ISSUE_MIN_SHOCK = 1.4           # A급이라도 이만큼은 시장을 흔든 키워드가 있어야 최대이슈 후보

# 2026-12-14 2차 — 소형 개별주 공시가 코인·거시·대형주 뉴스를 밀어내던 문제.
#   대중이 실제로 검색·클릭하는 소재(코인·거시·미국장·대형주)에는 뚜렷한 가산점을 주고,
#   개별 종목 공시(유상증자·전환사채·단일판매계약 등)는 위 키워드가 없으면 크게 낮춘다.
#   MARKET_SHOCK_KEYWORDS 와 겹치는 단어는 여기에 다시 넣지 않는다(합산 시 이중 계산 방지).
PUBLIC_INTEREST_KEYWORDS: dict[str, float] = {
    # 코인 — 대중이 바로 반응하는 소재(가중치는 ISSUE_KEYWORDS 에서 시장 충격 값이 이긴다)
    "비트코인": 2.4, "이더리움": 2.2, "솔라나": 2.0, "리플": 2.0, "도지코인": 1.6,
    "알트코인": 1.8, "코인": 1.8, "가상자산": 1.8, "업비트": 1.8, "빗썸": 1.6,
    "바이낸스": 2.0, "김프": 1.8, "김치프리미엄": 1.8, "온체인": 1.8, "고래": 1.8,
    "반감기": 2.0, "스테이블코인": 1.6, "스테이킹": 1.4, "btc": 2.2, "eth": 2.0,
    "xrp": 1.8, "bitcoin": 2.2, "crypto": 1.6,
    # 코인·거시에서 시장 충격 키워드와 겹치는 것 — '대중 관심사' 판별에도 쓴다.
    "etf": 2.0, "청산": 2.2, "강제청산": 2.4,
    # 거시 — 금리·물가·고용·환율·정치 변수, 미국장·한국장 지수
    "연준": 3.0, "fomc": 3.0, "금리": 2.2, "cpi": 2.6, "소비자물가": 2.6, "물가": 2.0,
    "pce": 2.4, "고용지표": 2.4, "비농업": 2.4, "고용": 1.8, "실업": 2.0,
    "트럼프": 2.4, "관세": 2.4, "환율": 1.6, "달러": 1.6, "원화": 1.6,
    "나스닥": 2.2, "s&p500": 2.0, "s&p": 2.0, "다우": 1.8,
    "코스피": 2.2, "코스닥 지수": 1.8, "한국은행": 2.2, "국채": 1.8, "경기침체": 2.2,
    "미국장": 2.0, "뉴욕증시": 2.0, "엔캐리": 1.8, "달러인덱스": 1.6, "소비심리": 1.4,
    "inflation": 2.4, "recession": 2.2,
    # 주요 대형주 — 개별 종목이라도 대중이 아는 이름
    "엔비디아": 2.4, "테슬라": 2.2, "애플": 2.0, "마이크로소프트": 2.0, "아마존": 1.8,
    "메타": 1.8, "구글": 1.6, "알파벳": 1.6, "삼성전자": 2.2, "sk하이닉스": 2.2,
    "현대차": 1.6, "브로드컴": 1.6, "팔란티어": 1.6,
    "nvidia": 2.4, "tesla": 2.2, "apple": 2.0,
}

# 개별 종목 공시 표지 — 대중 키워드가 함께 없으면 '소형주 공시'로 보고 크게 낮춘다.
STOCK_DISCLOSURE_MARKERS: tuple[str, ...] = (
    "[기재정정]", "기재정정", "주요사항보고서", "유상증자결정", "유상증자", "전환사채권발행",
    "전환사채", "신주인수권", "단일판매", "공급계약", "무상증자", "감자결정", "최대주주변경",
    "주식양수도", "타법인주식", "소송등의제기", "조회공시", "불성실공시", "코스닥", "코넥스",
)
DISCLOSURE_SHOCK_FACTOR = 0.35     # shock_score 감산 배수 — 소형주 공시는 '시장 충격'이 아니다
DISCLOSURE_ISSUE_FACTOR = 0.45     # max_issue 점수 배수 — 대중 이슈가 하나라도 있으면 밀린다

# 소재 점수를 매길 때 쓰는 전체 키워드 표 — 같은 단어는 시장 충격 가중치를 우선한다.
ISSUE_KEYWORDS: dict[str, float] = {**PUBLIC_INTEREST_KEYWORDS, **MARKET_SHOCK_KEYWORDS}

ASSET_KR = {"BTC": "비트코인", "ETH": "이더리움"}


def _env_float(name: str, default: float) -> float:
    try:
        value = float(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value != 0 else default


def _env_int(name: str, default: int) -> int:
    try:
        value = int(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def move_pct() -> float:
    return abs(_env_float("SNS_BREAKING_MOVE_PCT", MOVE_PCT_DEFAULT))


def min_gap_minutes() -> int:
    return _env_int("SNS_BREAKING_MIN_GAP_MIN", MIN_GAP_MINUTES_DEFAULT)


def log(message: str) -> None:
    print(f"[breaking] {message}", flush=True)


# --------------------------------------------------------------------------- 숫자 표기
def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def won(value: float | None) -> str:
    """79,924,000 → '7,992만원'."""
    if value is None:
        return "-"
    return f"{value / 10_000:,.0f}만원"


def won_full(value: float | None) -> str:
    """79,924,000 → '79,924,000원'."""
    if value is None:
        return "-"
    return f"{value:,.0f}원"


def _hhmm(now: datetime) -> str:
    return config.fmt_kst(now, "%H:%M")


def _mmdd_hhmm(now: datetime) -> str:
    return config.fmt_kst(now, "%m.%d %H:%M")


# ------------------------------------------------------------------ 소재 발굴
def _hits_in(text: Any, table: dict[str, float], limit: int | None = None) -> list[str]:
    """표(table)의 키워드 중 본문에 있는 것 — 긴 키워드 먼저, 포함된 짧은 키워드는 빼고."""
    low = str(text or "").lower()
    if not low.strip():
        return []
    found: list[str] = []
    for word in sorted(table, key=len, reverse=True):
        needle = word.lower()
        if needle in low and not any(needle in kept.lower() for kept in found):
            found.append(word.strip())
            if limit is not None and len(found) >= max(1, int(limit)):
                break
    return found


def _score_in(text: Any, table: dict[str, float]) -> float:
    """표(table)의 키워드 가중치 합 — 같은 단어를 두 번 세지 않는다."""
    low = str(text or "").lower()
    if not low.strip():
        return 0.0
    score = 0.0
    for word in _hits_in(text, table):
        score += float(table[word])
    return round(score, 2)


def shock_keywords(text: Any, limit: int = 3) -> list[str]:
    """제목·본문에서 **시장을 흔든** 키워드만 뽑는다(긴 키워드를 먼저 — '금리 인하' > '금리').

    가격이 움직인 '이유'를 붙일 때 쓰는 목록이라 코인·대형주 이름은 넣지 않는다
    (비트코인이 움직인 이유가 '비트코인'인 것은 아니다 — 대중 소재 판별은 public_interest_keywords).
    앞선 키워드에 포함되는 짧은 키워드('금리')는 두 번 세지 않는다.
    """
    return _hits_in(text, MARKET_SHOCK_KEYWORDS, limit)


def keyword_hits(text: Any, limit: int = 3) -> list[str]:
    """소재 키워드 — 시장 충격 + 코인·거시·대형주를 함께(최대이슈 후보의 원인 줄)."""
    return _hits_in(text, ISSUE_KEYWORDS, limit)


def public_interest_keywords(text: Any, limit: int | None = None) -> list[str]:
    """코인·거시·미국장/대형주처럼 대중이 관심 갖는 키워드만."""
    return _hits_in(text, PUBLIC_INTEREST_KEYWORDS, limit)


def stock_disclosure_hits(text: Any) -> list[str]:
    """개별 종목 공시 표지(유상증자·전환사채·단일판매계약 등)."""
    low = str(text or "").lower()
    if not low.strip():
        return []
    return [marker for marker in STOCK_DISCLOSURE_MARKERS if marker.lower() in low]


def is_small_stock_disclosure(text: Any) -> bool:
    """소형 개별주 공시인가 — 공시 표지는 있는데 코인·거시·대형주 키워드가 하나도 없다."""
    if not stock_disclosure_hits(text):
        return False
    return not public_interest_keywords(text)


def shock_score(text: Any) -> float:
    """시장 충격 점수 — 키워드 가중치 합(긴 키워드 우선, 중복 없음).

    코인·거시·대형주 키워드는 가산점(ISSUE_KEYWORDS)을 받고,
    대중 키워드 없는 소형주 공시는 DISCLOSURE_SHOCK_FACTOR 만큼 깎인다.
    """
    low = str(text or "").lower()
    if not low.strip():
        return 0.0
    score = _score_in(text, ISSUE_KEYWORDS)
    if is_small_stock_disclosure(text):
        score = round(score * DISCLOSURE_SHOCK_FACTOR, 2)
    return round(score, 2)


def _item_text(item: Any) -> str:
    """속보·인사이트 dict 을 한 문장 문자열로 — 제목·요약·핵심 포인트."""
    if not isinstance(item, dict):
        return ""
    parts = [str(item.get("title") or item.get("headline") or "")]
    for raw in item.get("summary_lines") or []:
        parts.append(str(raw or ""))
    for raw in item.get("key_points") or []:
        parts.append(str(raw or ""))
    for key in ("summary", "body", "caption"):
        if item.get(key):
            parts.append(str(item.get(key))[:400])
    return " ".join(part for part in parts if part).strip()


def _recent_issue_posts(posts: Sequence[dict] | None, now: datetime,
                        *, hours: float = ISSUE_WINDOW_HOURS, grades=("S", "A"),
                        limit: int = 12) -> list[dict]:
    """최근 하루 안의 S/A급 공시·속보 — 최신 순."""
    picked: list[tuple[float, dict]] = []
    for post in posts or []:
        if str(post.get("importance") or "").upper() not in {g.upper() for g in grades}:
            continue
        if str(post.get("topic") or "") == "market-shock":
            continue
        try:
            stamp = config.parse_kst(str(post.get("published_at") or post.get("verified_at") or ""))
        except Exception:  # noqa: BLE001
            continue
        age = (now - stamp).total_seconds() / 3600.0
        if age < -1.0 or age > hours:
            continue
        picked.append((age, post))
    picked.sort(key=lambda pair: pair[0])
    return [post for _, post in picked[:limit]]


def issue_cause(signal: dict | None = None, posts: Sequence[dict] | None = None,
                insights: Sequence[dict] | None = None, now: datetime | None = None,
                *, limit: int = 2) -> dict:
    """가격이 움직인 이유 — 그 시각 최신 속보·인사이트에서 원인 키워드를 찾는다.

    반환: {keywords: [...], text: 'FOMC·금리 이슈', source: 'post|insight|headline', item: {...}}
    숫자만 띄우지 않고 '왜'를 붙이기 위한 재료다. 못 찾으면 빈 keywords.
    """
    now = now or config.now_kst()
    signal = signal or {}
    own = _item_text(signal.get("item")) or str(signal.get("headline") or "")
    best = {"keywords": shock_keywords(own, limit=limit), "source": "headline" if own else "",
            "item": None, "score": shock_score(own)}
    if not best["keywords"]:
        best["source"] = ""
    for source, items in (("post", _recent_issue_posts(posts, now)),
                          ("insight", list(insights or []))):
        for item in items:
            text = _item_text(item)
            keywords = shock_keywords(text, limit=limit)
            if not keywords:
                continue
            score = shock_score(text)
            if score <= float(best.get("score") or 0.0):
                continue
            best = {"keywords": keywords, "source": source, "item": item, "score": score}
    best["text"] = (" · ".join(best["keywords"]) + " 이슈") if best["keywords"] else ""
    return best


# --------------------------------------------------------------------------- 급변 감지
def _items(market: dict | None) -> dict[str, dict]:
    return {str(i.get("key")): i for i in (market or {}).get("items") or [] if isinstance(i, dict)}


def _post_signal(post: dict, now: datetime, *, market: dict | None = None,
                 grades: Sequence[str] = ("S",),
                 window_minutes: float = POST_WINDOW_MINUTES,
                 require_shock: bool = False,
                 key_prefix: str = "breaking:post") -> dict | None:
    """공시·속보 글 하나 → 속보 신호. 조건에 안 맞으면 None."""
    importance = str(post.get("importance") or "").upper()
    if importance not in {str(g).upper() for g in grades}:
        return None
    if str(post.get("topic") or "") == "market-shock":
        return None
    title = str(post.get("title") or "").strip()
    if not title:
        return None
    shock = shock_score(f"{title} {_item_text(post)}")
    if require_shock:
        if shock <= 0:
            return None
    elif not any(word.lower() in title.lower() for word in URGENT_POST_WORDS):
        return None
    stamp_raw = post.get("published_at") or post.get("verified_at") or ""
    try:
        stamp = config.parse_kst(str(stamp_raw))
    except Exception:  # noqa: BLE001
        stamp = now
    age = (now - stamp).total_seconds() / 60.0
    if age > float(window_minutes) or age < -10:
        return None
    ident = post.get("source_hash") or post.get("id") or title[:24]
    return {
        "kind": "post", "symbol": "", "topic": str(post.get("topic") or "macro"),
        "importance": importance,
        "rule_id": "urgent_post" if importance == "S" else "top_issue",
        "headline": title[:80], "observed": None, "price": None, "item": post,
        "values": dict((market or {}).get("values") or {}), "at": config.iso_kst(stamp),
        "key": f"{key_prefix}:{ident}",
        "shock_score": shock, "cause_keywords": keyword_hits(f"{title} {_item_text(post)}"),
    }


def detect(market: dict | None = None, posts: Sequence[dict] | None = None,
           now: datetime | None = None, move: float | None = None) -> dict | None:
    """지금 급속보로 내보낼 사건 하나 — 없으면 None.

    우선순위(2026-12-14 개편): 시장을 흔든 S급 공시·속보 → BTC/ETH ±5% 급변 →
    나머지 S급 속보 → 김프 급변. ±5% 에는 그 움직임의 원인 키워드(cause_*)를 붙인다.
    """
    now = now or config.now_kst()
    threshold = move_pct() if move is None else abs(float(move))
    market = market or {}
    items = _items(market)
    scored: list[tuple[float, dict]] = []

    for post in posts or []:
        signal = _post_signal(post, now, market=market)
        if signal is None:
            continue
        scored.append((70.0 + 10.0 * float(signal.get("shock_score") or 0.0), signal))

    for key, symbol in (("btc_krw", "BTC"), ("eth_krw", "ETH")):
        item = items.get(key)
        if not item:
            continue
        delta = _num(item.get("delta"))
        price = _num(item.get("value")) or _num(item.get("price"))
        if delta is None or abs(delta) < threshold:
            continue
        direction = "급락" if delta < 0 else "급등"
        topic = "btc_move" if symbol == "BTC" else "eth_move"
        scored.append((90.0 + min(abs(delta), 20.0), {
            "kind": "price", "symbol": symbol, "topic": topic,
            "importance": "S", "rule_id": f"{topic}_breaking",
            "headline": f"{ASSET_KR.get(symbol, symbol)} {delta:+.2f}% {direction}",
            "observed": float(delta), "price": price,
            "item": item, "values": dict(market.get("values") or {}),
            "at": config.iso_kst(now),
            "key": f"breaking:{topic}:{now.date().isoformat()}",
        }))

    kimp = _num((market.get("values") or {}).get("kimchi_premium"))
    if kimp is None:
        kimp = _num((items.get("kimchi_premium") or {}).get("value"))
    if kimp is not None and (kimp >= KIMP_SURGE_DEFAULT or kimp <= KIMP_DISCOUNT_DEFAULT):
        btc = _num((items.get("btc_krw") or {}).get("value"))
        scored.append((60.0, {
            "kind": "kimp", "symbol": "BTC", "topic": "kimp", "importance": "S",
            "rule_id": "kimp_high" if kimp >= 0 else "kimp_low",
            "headline": (f"김치프리미엄 {kimp:+.2f}%"
                         + (" — 국내가 프리미엄" if kimp >= 0 else " — 국내가 역프리미엄")),
            "observed": float(kimp), "price": btc, "item": items.get("kimchi_premium") or {},
            "values": dict(market.get("values") or {}), "at": config.iso_kst(now),
            "key": f"breaking:kimp:{now.date().isoformat()}",
        }))

    if not scored:
        return None
    scored.sort(key=lambda pair: pair[0], reverse=True)
    signal = scored[0][1]
    if str(signal.get("kind")) == "price":
        # 숫자만 띄우지 않는다 — 그 시각 최신 속보에서 '왜'를 붙인다.
        cause = issue_cause(signal, posts, now=now)
        signal["cause_keywords"] = cause.get("keywords") or []
        signal["cause_line"] = cause.get("text") or ""
        signal["cause_source"] = cause.get("source") or ""
    return signal


def _topic_weight(weights: dict | None, topic: Any) -> float:
    """이슈별 학습 가중치(0.25~1.55) — 없으면 1.0."""
    key = str(topic or "")
    if not key or not isinstance(weights, dict):
        return 1.0
    try:
        value = float(weights.get(key) or 1.0)
    except (TypeError, ValueError):
        return 1.0
    return max(0.2, min(2.0, value))


def max_issue(posts: Sequence[dict] | None = None, market: dict | None = None,
              now: datetime | None = None, *, insights: Sequence[dict] | None = None,
              grades: Sequence[str] = ("S", "A"),
              window_hours: float = ISSUE_WINDOW_HOURS,
              min_shock: float = ISSUE_MIN_SHOCK,
              topic_weights: dict | None = None) -> dict | None:
    """그날 시장에서 가장 큰 이슈 하나 — ±5% 급변이 없어도 릴스 소재로 쓸 수 있다.

    S급 속보는 키워드와 무관하게 후보, A급은 시장 충격 키워드(min_shock 이상)가 있을 때만.
    온체인 인사이트(insights)는 낮은 우선순위로 함께 본다. 하루 중복은 호출부가 key 로 막는다.
    `topic_weights` 는 ig_reels_learn 이 배운 이슈(topic)별 성과 배수 — 잘 나온 이슈가 앞선다.

    우선순위(2026-12-14 2차): **코인·거시·미국장/대형주 이슈가 하나라도 있으면 소형 개별주 공시는
    고르지 않는다.** 대중 관심사 후보가 하나도 없을 때만 공시가 후보가 된다(점수도 크게 깎임).
    """
    now = now or config.now_kst()
    market = market or {}
    rank = {"S": 40.0, "A": 20.0}
    best: tuple[float, dict, bool] | None = None     # (점수, 신호, 대중 관심사 여부)
    candidates: list[tuple[float, dict, bool]] = []

    for post in _recent_issue_posts(posts, now, hours=window_hours, grades=grades, limit=24):
        importance = str(post.get("importance") or "").upper()
        signal = _post_signal(post, now, market=market, grades=(importance,),
                              window_minutes=window_hours * 60.0,
                              require_shock=importance != "S",
                              key_prefix="reels:issue")
        if signal is None:
            continue
        shock = float(signal.get("shock_score") or 0.0)
        if importance != "S" and shock < float(min_shock):
            continue
        if importance != "S" and not signal.get("cause_keywords"):
            continue
        try:
            age = (now - config.parse_kst(str(signal.get("at")))).total_seconds() / 3600.0
        except Exception:  # noqa: BLE001
            age = 0.0
        text = f"{post.get('title') or ''} {_item_text(post)}"
        public = bool(public_interest_keywords(text))
        disclosure = is_small_stock_disclosure(text)
        score = rank.get(importance, 10.0) + 4.0 * shock + max(0.0, 6.0 - age)
        if disclosure:
            score *= DISCLOSURE_ISSUE_FACTOR
        score *= _topic_weight(topic_weights, signal.get("topic"))
        signal["public_interest"] = public
        signal["stock_disclosure"] = disclosure
        candidates.append((score, signal, public))

    if candidates:
        # 대중 관심사(코인·거시·대형주) 후보가 있으면 그중에서만 고른다.
        pool = [row for row in candidates if row[2]] or candidates
        pool.sort(key=lambda row: row[0], reverse=True)
        best = pool[0]

    for insight in insights or []:
        text = _item_text(insight)
        keywords = keyword_hits(text)
        if not keywords:
            continue
        public = bool(public_interest_keywords(text))
        score = (10.0 + 3.0 * shock_score(text)) * _topic_weight(topic_weights, "onchain")
        if best is not None:
            if best[2]:                      # 이미 대중 이슈가 있으면 점수로만 겨룬다
                if score <= best[0]:
                    continue
            elif not public:                 # 양쪽 다 공시성 소재면 점수로만 겨룬다
                if score <= best[0]:
                    continue
            # best 가 공시성 소재이고 이 인사이트가 대중 소재면 인사이트가 이긴다
        ident = insight.get("id") or insight.get("url") or str(insight.get("title") or "")[:24]
        best = (score, {
            "kind": "insight", "symbol": str(insight.get("asset") or ""), "topic": "onchain",
            "importance": "A", "rule_id": "top_insight",
            "headline": str(insight.get("title") or text)[:80], "observed": None,
            "price": None, "item": insight, "values": dict(market.get("values") or {}),
            "at": config.iso_kst(now), "key": f"reels:issue:{ident}",
            "shock_score": shock_score(text), "cause_keywords": keywords,
            "public_interest": public, "stock_disclosure": is_small_stock_disclosure(text),
        }, public)

    if best is None:
        return None
    score, signal, public = best
    signal["reels_only"] = True
    signal["issue_tier"] = "public" if public else "disclosure"
    if signal.get("cause_keywords"):
        signal["cause_line"] = " · ".join(signal["cause_keywords"]) + " 이슈"
    else:
        signal["cause_line"] = ""
    signal["issue_score"] = round(score, 2)
    return signal


# --------------------------------------------------------------------------- 실시세 분봉
def _fetch_upbit(symbol: str, count: int, minutes: int) -> list[dict]:
    url = ("https://api.upbit.com/v1/candles/minutes/"
           f"{max(1, int(minutes))}?market=KRW-{symbol}&count={max(2, int(count))}")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))
    return [{
        "t": str(row.get("candle_date_time_kst") or ""),
        "open": float(row.get("opening_price") or 0),
        "high": float(row.get("high_price") or 0),
        "low": float(row.get("low_price") or 0),
        "close": float(row.get("trade_price") or 0),
    } for row in reversed(payload or []) if isinstance(row, dict)]


def _fetch_bithumb(symbol: str, count: int, minutes: int) -> list[dict]:
    """업비트가 해외 IP 에서 막힐 때(403) 쓰는 두 번째 실시세 경로."""
    unit = {1: "1m", 3: "3m", 5: "5m", 10: "10m", 15: "15m", 30: "30m",
            60: "1h", 240: "4h"}.get(int(minutes), "30m")
    url = f"https://api.bithumb.com/public/candlestick/{symbol}_KRW/{unit}"
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))
    rows = (payload or {}).get("data") or []
    out: list[dict] = []
    for row in rows[-max(2, int(count)):]:          # [ts, open, close, high, low, volume]
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            continue
        out.append({"t": str(row[0]), "open": float(row[1]), "close": float(row[2]),
                    "high": float(row[3]), "low": float(row[4])})
    return out


def candles(symbol: str = "BTC", *, count: int = 48, minutes: int = 30,
            fetch: bool = True, cache_path: str | Path | None = None) -> list[dict]:
    """원화 분봉(오래된 → 최신). 업비트 → 빗썸 → 캐시 순서로 내려간다."""
    symbol = (symbol or "BTC").upper()
    path = Path(cache_path) if cache_path else (sns_studio.ASSETS_DIR / f"breaking_candles_{symbol}.json")
    cached: dict = {}
    try:
        if path.exists():
            cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        cached = {}
    rows = [row for row in cached.get("rows") or [] if isinstance(row, dict)]

    def fresh() -> bool:
        try:
            stamp = config.parse_kst(str(cached.get("at")))
        except Exception:  # noqa: BLE001
            return False
        return bool(rows) and (config.now_kst() - stamp) < timedelta(minutes=CANDLE_TTL_MINUTES)

    if fetch and not fresh():
        fetched: list[dict] = []
        for name, loader in (("upbit", _fetch_upbit), ("bithumb", _fetch_bithumb)):
            try:
                fetched = loader(symbol, count, minutes)
            except Exception as exc:  # noqa: BLE001 — 한 경로가 막혀도 다음 경로
                log(f"분봉 조회 실패({name} {symbol}): {exc}")
                fetched = []
            if len(fetched) >= 3:
                rows = fetched
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps({"at": config.iso_kst(), "source": name,
                                                "rows": rows}, ensure_ascii=False),
                                    encoding="utf-8")
                except OSError:
                    pass
                break
    return rows


def _series_stats(rows: Sequence[dict]) -> dict:
    """분봉에서 사람들이 궁금해하는 사실만 뽑는다(24시간 저점·고점·최근 30분 변화)."""
    if not rows:
        return {}
    closes = [float(row.get("close") or 0) for row in rows]
    highs = [float(row.get("high") or 0) for row in rows]
    lows = [float(row.get("low") or 0) for row in rows]
    last = closes[-1]
    first_open = float(rows[0].get("open") or closes[0])
    stats: dict[str, Any] = {
        "low": min(lows), "high": max(highs), "last": last, "first": first_open,
        "first_close": closes[0], "points": len(rows),
    }
    if len(closes) >= 2 and closes[-2]:
        stats["last_candle_pct"] = (last - closes[-2]) / closes[-2] * 100
    if len(closes) >= 3 and closes[-3]:
        stats["hour_pct"] = (last - closes[-3]) / closes[-3] * 100
    stats["new_low"] = last <= min(closes) + 1e-6
    stats["new_high"] = last >= max(closes) - 1e-6
    if closes[0]:
        stats["delta_pct"] = (last - closes[0]) / closes[0] * 100
    return stats


# --------------------------------------------------------------------------- 본문 (링크 없음)
def _context_terms(values: dict) -> list[str]:
    """같이 봐야 하는 숫자(김프·공포탐욕) — 값이 실제로 있을 때만."""
    parts: list[str] = []
    kimp = _num(values.get("kimchi_premium"))
    if kimp is None:
        kimp = _num(values.get("kimp_pct"))
    if kimp is not None:
        parts.append(f"김치프리미엄 {kimp:+.2f}%")
    fng = _num(values.get("fear_greed"))
    if fng is None:
        fng = _num(values.get("fng"))
    if fng is not None:
        parts.append(f"공포탐욕 {int(fng)}")
    return parts


def build_copy(signal: dict, *, now: datetime | None = None,
               stats: dict | None = None) -> dict:
    """쓰레드·텔레그램·릴스 캡션 공통 본문 — 사실 3~4줄, 주소·해시태그·브랜드 없음.

    문장 순서는 늘 같다: ① 무슨 일 ② 얼마가 움직였나 ③ 지금 어디인가 ④ 같이 볼 숫자.
    """
    now = now or config.now_kst()
    kind = str(signal.get("kind") or "price")
    values = dict(signal.get("values") or {})
    stamp = _hhmm(now)
    lines: list[str] = []

    if kind == "price":
        symbol = str(signal.get("symbol") or "BTC")
        name = ASSET_KR.get(symbol, symbol)
        delta = _num(signal.get("observed")) or 0.0
        move_word = "급락" if delta < 0 else "급등"
        price = _num(signal.get("price"))
        stats = stats or {}
        lines.append(f"{'🔴' if delta < 0 else '🟢'} {name} {delta:+.2f}% {move_word}")
        if price and stats.get("first"):
            lines.append(f"24시간 전 {won(stats['first'])} → 지금 {won(price)} · {stamp}")
        elif price:
            lines.append(f"지금 {won(price)} · {stamp} 기준")
        if stats.get("new_low") and delta < 0:
            lines.append("최근 24시간 최저를 새로 썼습니다")
        elif stats.get("new_high") and delta > 0:
            lines.append("최근 24시간 최고를 새로 썼습니다")
        elif stats.get("low") and stats.get("high"):
            lines.append(f"최근 24시간 범위 {won(stats['low'])} ~ {won(stats['high'])}")
        hour_pct = stats.get("hour_pct")
        if (hour_pct is not None and abs(float(hour_pct)) >= 1.0
                and (float(hour_pct) < 0) == (delta < 0)):
            lines.append(f"1시간 동안 {hour_pct:+.2f}% 움직였습니다")
        context = _context_terms(values)
        if context:
            lines.append(" · ".join(context))
    elif kind == "kimp":
        kimp = _num(signal.get("observed")) or 0.0
        btc = _num(signal.get("price"))
        word = "프리미엄" if kimp >= 0 else "역프리미엄(국내가 싸다)"
        lines.append(f"🔴 김치프리미엄 {kimp:+.2f}% — 국내가 {word}")
        if btc:
            overseas = btc / (1 + kimp / 100) if kimp != -100 else None
            if overseas:
                gap = abs(btc - overseas)
                lines.append(f"업비트 비트코인 {won(btc)} · 해외 환산 {won(overseas)}")
                lines.append(f"같은 시각 국내가가 {won(gap)} 높습니다" if kimp >= 0
                             else f"같은 시각 국내가가 {won(gap)} 낮습니다")
        context = [term for term in _context_terms(values) if "김치" not in term]
        if context:
            lines.append(" · ".join(context))
    else:
        title = str(signal.get("headline") or "").strip()
        lines.append(f"🔴 속보 · {title}")
        item = signal.get("item") or {}
        detail: list[str] = []
        for raw in (item.get("summary_lines") or [])[:2]:
            text = re.sub(r"\s+", " ", str(raw or "")).strip()
            if text and text not in detail and text not in title:
                detail.append(text)
        for raw in (item.get("key_points") or [])[:2]:
            text = re.sub(r"\s+", " ", str(raw or "")).strip()
            if text and text not in detail:
                detail.append(text)
        lines.extend(detail[:2])
        try:
            when = config.fmt_kst(config.parse_kst(str(signal.get("at") or "")), "%H:%M")
        except Exception:  # noqa: BLE001
            when = stamp
        lines.append(f"{when} 발표된 공식 발표 기준")
        context = _context_terms(values)
        if context:
            lines.append(" · ".join(context))

    lines = [line for line in lines if line.strip()][:4]      # 사람들이 궁금한 것 4줄까지
    text = "\n".join(lines)
    return {"lines": lines, "threads": text, "telegram": text, "caption": text,
            "char_count": len(text)}


def check_copy(text: str) -> list[str]:
    """본문에 남으면 안 되는 것 — 주소·브랜드 홍보·해시태그 도배."""
    problems: list[str] = []
    low = str(text or "").lower()
    if "claredex.com" in low or "http://" in low or "https://" in low:
        problems.append("url")
    if "클레어덱스" in text or "claredex" in low:
        problems.append("brand")
    if "#" in text:
        problems.append("hashtag")
    return problems


# --------------------------------------------------------------------------- 이미지 (매번 새로)
def media_dir() -> Path:
    target = Path(os.environ.get("SNS_BREAKING_MEDIA_DIR") or (config.MEDIA_DIR / MEDIA_SUBDIR))
    return target


def public_media_url(path: str | Path) -> str:
    """public/ 아래 파일 → 공개 URL(플랫폼이 사진을 가져갈 수 있게)."""
    target = Path(path).resolve()
    try:
        relative = target.relative_to(config.PUBLIC_DIR.resolve())
    except ValueError:
        return ""
    return f"{config.PUBLIC_BASE_URL}/{relative.as_posix()}"


def _panel_color(name: str) -> tuple[int, int, int]:
    return {
        "bg": (8, 9, 12), "bg2": (2, 3, 5),
        "text": (238, 240, 244), "muted": (142, 148, 160),
        "red": (255, 62, 62), "green": (46, 214, 138), "gold": (255, 206, 84),
    }[name]


def _fit(draw, text_text: str, size: int, max_width: int, min_size: int = 20):
    size = int(size)
    while size > min_size:
        font = sns_studio._font(size)
        if draw.textlength(text_text, font=font) <= max_width:
            return font
        size -= 2
    return sns_studio._font(min_size)


def _backdrop(size: tuple[int, int]):
    """그라데이션 + 옅은 격자 — 어떤 속보든 같은 '무대'만 쓰고, 내용·차트는 매번 새로."""
    from PIL import Image, ImageDraw

    width, height = size
    img = Image.new("RGB", size, _panel_color("bg2"))
    draw = ImageDraw.Draw(img)
    top, bottom = _panel_color("bg"), _panel_color("bg2")
    for y in range(height):
        ratio = y / max(1, height - 1)
        draw.line([(0, y), (width, y)],
                  fill=tuple(int(top[i] + (bottom[i] - top[i]) * ratio) for i in range(3)))
    grid = Image.new("RGBA", size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    step = max(60, width // 9)
    for x in range(step, width, step):
        gd.line([(x, 0), (x, height)], fill=(255, 255, 255, 9), width=1)
    for y in range(step, height, step):
        gd.line([(0, y), (width, y)], fill=(255, 255, 255, 9), width=1)
    img = Image.alpha_composite(img.convert("RGBA"), grid)
    return img, ImageDraw.Draw(img, "RGBA")


def _ai_flow_backdrop(prompt: str, size: tuple[int, int]):
    """속보 맥락의 새 배경 그림(키 있을 때만). 실패하면 None — 차트는 그대로 그린다."""
    key = sns_studio.gemini_api_key() if hasattr(sns_studio, "gemini_api_key") else ""
    if not key or not prompt:
        return None
    try:
        from PIL import Image
        import io

        raw, _model = sns_studio._gemini_image_bytes(prompt, key)  # noqa: SLF001 — 같은 패키지 내부
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        return img.resize(size)
    except Exception as exc:  # noqa: BLE001
        log(f"배경 이미지 생성 실패(차트만 그린다): {exc}")
        return None


def _draw_candles(draw, rows: Sequence[dict], box: tuple[int, int, int, int],
                  scale: float, *, accent: tuple[int, int, int]) -> dict:
    """실제 분봉 캔들 — 고가·저가 꼬리와 시가·종가 몸통, 저점·현재가 표시."""
    x0, y0, x1, y1 = box
    if not rows:
        return {}
    highs = [float(r.get("high") or 0) for r in rows]
    lows = [float(r.get("low") or 0) for r in rows]
    top, bottom = max(highs), min(lows)
    span = max(1.0, top - bottom)
    pad = span * 0.12
    top += pad
    bottom -= pad

    def y(value: float) -> float:
        return y1 - (value - bottom) / (top - bottom) * (y1 - y0)

    slot = (x1 - x0) / max(1, len(rows))
    body_w = max(3.0, slot * 0.62)
    for index, row in enumerate(rows):
        cx = x0 + slot * (index + 0.5)
        open_p = float(row.get("open") or 0)
        close_p = float(row.get("close") or 0)
        high_p = float(row.get("high") or 0)
        low_p = float(row.get("low") or 0)
        color = accent if close_p < open_p else _panel_color("green")
        draw.line([(cx, y(high_p)), (cx, y(low_p))], fill=color, width=max(1, int(1.6 * scale)))
        y_top, y_bottom = y(max(open_p, close_p)), y(min(open_p, close_p))
        if abs(y_bottom - y_top) < 2 * scale:
            y_bottom = y_top + max(2.0, 2 * scale)
        draw.rectangle([cx - body_w / 2, y_top, cx + body_w / 2, y_bottom], fill=color)

    closes = [float(r.get("close") or 0) for r in rows]
    low_index = min(range(len(lows)), key=lambda i: lows[i])
    info = {"y": y, "x0": x0, "x1": x1, "y0": y0, "y1": y1, "slot": slot,
            "low_index": low_index, "low": lows[low_index], "last": closes[-1]}
    return info


def _tag(draw, x: float, y: float, text: str, font, color, pad: int = 6,
         bg: tuple[int, int, int] = (7, 8, 11)) -> tuple[float, float]:
    """차트 위 라벨 — 캔들에 묻히지 않게 어두운 판을 깔고 쓴다."""
    box = draw.textbbox((x, y), text, font=font)
    draw.rectangle([box[0] - pad, box[1] - pad // 2, box[2] + pad, box[3] + pad // 2], fill=bg)
    draw.text((x, y), text, font=font, fill=color)
    return box[2] - box[0], box[3] - box[1]


def _draw_dashed(draw, start: tuple[float, float], end: tuple[float, float],
                 fill, width: int = 2, dash: int = 10, gap: int = 8) -> None:
    (sx, sy), (ex, ey) = start, end
    length = max(1.0, ((ex - sx) ** 2 + (ey - sy) ** 2) ** 0.5)
    step = dash + gap
    offset = 0.0
    while offset < length:
        ratio_a = offset / length
        ratio_b = min(1.0, (offset + dash) / length)
        draw.line([(sx + (ex - sx) * ratio_a, sy + (ey - sy) * ratio_a),
                   (sx + (ex - sx) * ratio_b, sy + (ey - sy) * ratio_b)], fill=fill, width=width)
        offset += step


def render_visual(signal: dict, *, now: datetime | None = None, out_path: str | Path | None = None,
                  size: tuple[int, int] = VISUAL_SIZE, fetch: bool = True,
                  rows: Sequence[dict] | None = None, ai_backdrop: bool | None = None) -> dict:
    """속보 한 건의 새 그래픽 — 큰 숫자 + 실제 분봉 차트 + 움직임 표시.

    고정 카드 템플릿에 숫자만 바꿔 넣지 않는다: 캔들·저점·현재가·구간 표시가 그 속보의
    실제 시세에서 계산된다. 같은 사건이어도 시각·가격이 다르면 그림도 달라진다.
    """
    from PIL import Image, ImageDraw

    now = now or config.now_kst()
    width, height = size
    scale = width / 1080.0
    img, _ = _backdrop((width, height))
    img = img.convert("RGB")
    draw = ImageDraw.Draw(img)

    kind = str(signal.get("kind") or "price")
    symbol = str(signal.get("symbol") or "BTC")
    delta = _num(signal.get("observed"))
    accent = _panel_color("red") if (delta is None or delta < 0) else _panel_color("green")
    if kind == "kimp":
        accent = _panel_color("gold") if (delta or 0) >= 0 else _panel_color("green")

    candle_rows = list(rows or []) if kind != "post" else []
    stats = _series_stats(candle_rows)
    price = _num(signal.get("price")) or stats.get("last")

    # AI 배경(키가 있을 때만) — 차트를 가리지 않게 아주 옅게 깐다.
    want_ai = (ai_backdrop if ai_backdrop is not None
               else str(os.environ.get("SNS_BREAKING_AI_BACKDROP", "1")).lower()
               not in ("0", "false", "no", "off"))
    if want_ai and kind in ("price", "kimp"):
        direction = "crashing red candle chart" if (delta or 0) < 0 else "surging green candle chart"
        prompt = (f"abstract cinematic dark financial background, {direction} glowing in the dark, "
                  "deep black, subtle red glow, no text, no numbers, no logo, wide angle")
        art = _ai_flow_backdrop(prompt, (width, height))
        if art is not None:
            img = Image.blend(img, art, 0.22)
            draw = ImageDraw.Draw(img)

    margin = int(64 * scale)
    footer_font = sns_studio._font(int(21 * scale))
    footer_y = height - int(48 * scale)
    # ---- 헤더: 속보 배지 + 시각
    badge_font = sns_studio._font(int(30 * scale))
    badge_text = "속보"
    badge_w = draw.textlength(badge_text, font=badge_font) + int(44 * scale)
    badge_h = int(58 * scale)
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.rounded_rectangle([margin, int(54 * scale), margin + badge_w, int(54 * scale) + badge_h],
                         radius=int(10 * scale), fill=(*accent, 255))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    draw = ImageDraw.Draw(img)
    draw.text((margin + int(22 * scale), int(66 * scale)), badge_text, font=badge_font,
              fill=(10, 10, 12))
    draw.text((width - margin, int(68 * scale)), _mmdd_hhmm(now) + " KST",
              font=sns_studio._font(int(26 * scale)), fill=_panel_color("muted"), anchor="ra")

    # ---- 무엇이 일어났나 (한 줄)
    title = str(signal.get("headline") or "")
    title_font = _fit(draw, title, int(44 * scale), width - margin * 2, min_size=int(26 * scale))
    draw.text((margin, int(150 * scale)), title, font=title_font, fill=_panel_color("text"))

    # ---- 큰 숫자 (얼마나 움직였나)
    if kind == "price" and delta is not None:
        hero = f"{'▼' if delta < 0 else '▲'} {abs(delta):.2f}%"
    elif kind == "kimp" and delta is not None:
        hero = f"{delta:+.2f}%"
    else:
        hero = "속보"
    hero_size = int(188 * scale * min(1.0, height / 1350.0))
    while hero_size > int(84 * scale):          # 차트 자리를 남기고 폭에 맞춘다
        hero_font = sns_studio._font(hero_size)
        if draw.textlength(hero, font=hero_font) <= width - margin * 2:
            break
        hero_size -= 4
    hero_y = int(206 * scale)
    bbox = draw.textbbox((margin, hero_y), hero, font=hero_font)
    draw.text((margin, hero_y), hero, font=hero_font, fill=accent)
    hero_bottom = bbox[3]

    subtitle = ""
    if kind == "price":
        subtitle = f"{ASSET_KR.get(symbol, symbol)} 지금 {won(price)}"
    elif kind == "kimp":
        subtitle = f"업비트 비트코인 {won(price)}" if price else "국내가 · 해외가 비교"
    sub_font = None
    if subtitle:
        sub_y = hero_bottom + int(18 * scale)
        sub_font = _fit(draw, subtitle, int(52 * scale), width - margin * 2, min_size=int(28 * scale))
        draw.text((margin, sub_y), subtitle, font=sub_font, fill=_panel_color("text"))
        hero_bottom = draw.textbbox((margin, sub_y), subtitle, font=sub_font)[3]

    # ---- 실제 차트 (하단 사실 3개·출처 줄 자리를 먼저 비워 둔다)
    facts_h = int(122 * scale)
    facts_bottom = footer_y - int(22 * scale)
    facts_top = facts_bottom - facts_h
    chart_top = max(hero_bottom + int(40 * scale), int(height * 0.40))
    chart_bottom = facts_top - int(30 * scale)
    if chart_bottom - chart_top < int(150 * scale):     # 자리가 모자라면 큰 숫자를 줄인다
        chart_top = max(hero_bottom + int(16 * scale), facts_top - int(150 * scale))
    chart_box = (margin, int(chart_top), width - margin, int(chart_bottom))
    info: dict = {}
    if candle_rows and chart_box[3] - chart_box[1] > int(120 * scale):
        # 하락·상승이 시작된 구간을 옅게 칠해 "여기서부터"를 보여준다.
        shade = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shade)
        start_index = max(0, len(candle_rows) - 8)
        slot = (chart_box[2] - chart_box[0]) / max(1, len(candle_rows))
        sd.rectangle([chart_box[0] + slot * start_index, chart_box[1],
                      chart_box[2], chart_box[3]], fill=(*accent, 26))
        img = Image.alpha_composite(img.convert("RGBA"), shade).convert("RGB")
        draw = ImageDraw.Draw(img)

        info = _draw_candles(draw, candle_rows, chart_box, scale, accent=accent)
        draw.rectangle([chart_box[0], chart_box[1], chart_box[2], chart_box[3]],
                       outline=(255, 255, 255, 40), width=max(1, int(1.2 * scale)))

        # 24시간 전(첫 봉 시가) 기준선
        first_open = float(candle_rows[0].get("open") or 0)
        if first_open:
            ref_y = info["y"](first_open)
            if chart_box[1] <= ref_y <= chart_box[3]:
                _draw_dashed(draw, (chart_box[0], ref_y), (chart_box[2], ref_y),
                             fill=(255, 255, 255, 80), width=max(1, int(1.4 * scale)))
                ref_font = sns_studio._font(int(21 * scale))
                _tag(draw, chart_box[0] + int(10 * scale), ref_y + int(6 * scale),
                     f"24시간 전 {won(first_open)}", ref_font, _panel_color("muted"),
                     pad=int(5 * scale))
        # 저점·현재가 라벨 — 서로 겹치면 저점 라벨은 생략한다(하단 타일이 이미 보여 준다).
        low_tag = None
        if info.get("low"):
            low_x = chart_box[0] + info["slot"] * (info["low_index"] + 0.5)
            low_y = info["y"](info["low"])
            draw.ellipse([low_x - int(7 * scale), low_y - int(7 * scale),
                          low_x + int(7 * scale), low_y + int(7 * scale)], fill=accent)
            label = f"저점 {won(info['low'])}"
            font = sns_studio._font(int(23 * scale))
            tw = draw.textlength(label, font=font)
            lx = min(max(chart_box[0] + int(6 * scale), low_x - tw / 2),
                     chart_box[2] - tw - int(6 * scale))
            if low_x > chart_box[0] + (chart_box[2] - chart_box[0]) * 0.72:
                lx = max(chart_box[0] + int(6 * scale), low_x - tw - int(26 * scale))
            ly = min(low_y + int(15 * scale),
                     chart_box[3] - int(getattr(font, "size", 20) * 1.6))
            low_tag = {"x": lx, "y": ly, "w": tw,
                       "h": getattr(font, "size", 20) * 1.35, "text": label, "font": font}
        now_tag = None
        if stats.get("last"):
            last_x = chart_box[2] - int(6 * scale)
            last_y = info["y"](stats["last"])
            draw.ellipse([last_x - int(9 * scale), last_y - int(9 * scale),
                          last_x + int(9 * scale), last_y + int(9 * scale)], fill=(255, 255, 255))
            label = f"지금 {won(stats['last'])}"
            font = sns_studio._font(int(23 * scale))
            tw = draw.textlength(label, font=font)
            now_tag = {"x": min(chart_box[2] - tw - int(6 * scale),
                                last_x - tw - int(18 * scale)),
                       "y": max(chart_box[1] + int(6 * scale), last_y - int(38 * scale)),
                       "w": tw, "h": getattr(font, "size", 20) * 1.35,
                       "text": label, "font": font}
        if low_tag and now_tag:
            apart = (low_tag["y"] + low_tag["h"] < now_tag["y"]
                     or now_tag["y"] + now_tag["h"] < low_tag["y"]
                     or low_tag["x"] + low_tag["w"] < now_tag["x"]
                     or now_tag["x"] + now_tag["w"] < low_tag["x"])
            if not apart:
                low_tag = None
        for tag, color in ((low_tag, accent), (now_tag, _panel_color("text"))):
            if tag:
                _tag(draw, tag["x"], tag["y"], tag["text"], tag["font"], color,
                     pad=int(5 * scale))
    else:
        draw.text((margin, chart_box[1] + int(30 * scale)), "실시간 시세 차트",
                  font=sns_studio._font(int(30 * scale)), fill=_panel_color("muted"))
        _draw_dashed(draw, (margin, (chart_box[1] + chart_box[3]) / 2),
                     (width - margin, (chart_box[1] + chart_box[3]) / 2),
                     fill=(255, 255, 255, 50), width=max(1, int(1.5 * scale)))

    # ---- 하단 사실 3개
    facts: list[tuple[str, str]] = []
    if kind == "price":
        if stats.get("low"):
            facts.append(("24시간 저점", won(stats["low"])))
        if stats.get("high"):
            facts.append(("24시간 고점", won(stats["high"])))
    elif kind == "kimp":
        if price:
            overseas = price / (1 + (delta or 0) / 100) if delta not in (None, -100) else None
            if overseas:
                facts.append(("해외 환산", won(overseas)))
                facts.append(("국내가 차이", won(abs(price - overseas))))
    for term in _context_terms(dict(signal.get("values") or {})):
        label, _, value = term.partition(" ")
        if len(facts) < 3:
            facts.append((label, value))
    if kind == "price" and len(facts) < 3 and price:
        facts.insert(0, ("현재가", won(price)))
    if not facts and price:
        facts.append(("현재가", won(price)))
    facts = facts[:3]

    if facts:
        gap = int(18 * scale)
        box_top = facts_top
        box_h = facts_h
        box_w = int((width - margin * 2 - gap * (len(facts) - 1)) / len(facts))
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        boxes = []
        for index in range(len(facts)):
            bx = margin + index * (box_w + gap)
            boxes.append((bx, box_top, bx + box_w, box_top + box_h))
            ld.rounded_rectangle(boxes[-1], radius=int(14 * scale), fill=(255, 255, 255, 14),
                                 outline=(255, 255, 255, 34), width=max(1, int(1.2 * scale)))
        img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
        draw = ImageDraw.Draw(img)
        for (bx, by, bx1, _by1), (label, value) in zip(boxes, facts):
            draw.text((bx + int(20 * scale), by + int(14 * scale)), label,
                      font=sns_studio._font(int(22 * scale)), fill=_panel_color("muted"))
            value_font = _fit(draw, value, int(38 * scale),
                              (bx1 - bx) - int(40 * scale), min_size=int(22 * scale))
            draw.text((bx + int(20 * scale), by + int(48 * scale)), value, font=value_font,
                      fill=_panel_color("text"))

    # ---- 출처 한 줄: 홈페이지 주소가 아니라 '무엇을 근거로 그렸나'
    footer = ("업비트 KRW 30분봉 · " + config.fmt_kst(now, "%m.%d %H:%M") + " 기준"
              if kind != "post" else "공식 발표 기준 · " + config.fmt_kst(now, "%m.%d %H:%M"))
    draw.text((margin, footer_y), footer, font=footer_font, fill=_panel_color("muted"))

    target = Path(out_path) if out_path else (
        media_dir() / f"breaking_{now.strftime('%Y%m%d_%H%M%S')}_{symbol.lower()}.png")
    target.parent.mkdir(parents=True, exist_ok=True)
    img.save(target, "PNG")
    return {"path": str(target), "size": list(size), "public_url": public_media_url(target),
            "stats": stats, "facts": facts, "kind": kind,
            "lang": "ko",          # 그림 라벨·제목이 한국어 — 글로벌(영어) 채널에는 사진으로 못 간다
            "candles": len(candle_rows)}


def sample_package(market: dict | None = None, *, now: datetime | None = None,
                   move: float | None = None, out_dir: str | Path | None = None,
                   fetch: bool = True) -> dict:
    """검증·미리보기용 — 실제 시세로 급속보 한 건을 만들어 본문·이미지를 돌려준다(발행 없음).

    `move` 를 비우면 지금 분봉의 실제 24시간 변동률을 쓴다(본문·차트 숫자가 서로 맞는다).
    """
    now = now or config.now_kst()
    market = market or {}
    values = dict(market.get("values") or {})
    items = _items(market)
    btc = _num((items.get("btc_krw") or {}).get("value")) or _num(values.get("btc_krw"))
    rows = candles("BTC", fetch=fetch)
    stats = _series_stats(rows)
    if move is None:
        move = float(stats.get("delta_pct") or _num((items.get("btc_krw") or {}).get("delta")) or 0.0)
    if rows and stats.get("first"):
        btc = stats["first"] * (1 + float(move) / 100)       # 본문의 출발가와 도착가를 맞춘다
        stats["last"] = btc
    direction = "급락" if move < 0 else "급등"
    signal = {
        "kind": "price", "symbol": "BTC", "topic": "btc_move", "importance": "S",
        "rule_id": "btc_move_breaking",
        "headline": f"비트코인 {float(move):+.2f}% {direction}",
        "observed": float(move), "price": btc, "values": values,
        "at": config.iso_kst(now), "key": f"breaking:btc_move:{now.date().isoformat()}",
        "item": items.get("btc_krw") or {},
    }
    copy = build_copy(signal, now=now, stats=stats)
    folder = Path(out_dir) if out_dir else media_dir()
    stamp = now.strftime("%Y%m%d_%H%M")
    visual = render_visual(signal, now=now, out_path=folder / f"sample_threads_{stamp}.png",
                           rows=rows)
    square = render_visual(signal, now=now, out_path=folder / f"sample_reel_{stamp}.png",
                           size=SQUARE_SIZE, rows=rows, ai_backdrop=False)
    return {"signal": signal, "copy": copy, "visual": visual, "square": square,
            "checks": check_copy(copy["threads"])}


# --------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="클레어덱스 급속보 — 감지·본문·실시세 그래픽")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("check", help="지금 급속보인지 확인")
    sample = sub.add_parser("sample", help="샘플 본문·이미지 생성(발행 없음)")
    sample.add_argument("--out", default=None, help="이미지 저장 폴더")
    sample.add_argument("--move", type=float, default=None, help="샘플 변동률(%%, 기본: 지금 실제 변동률)")
    sample.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    market: dict = {}
    try:
        import sns_studio as studio

        market = studio.market_snapshot("live" if args.command == "sample" else "cache")
    except Exception as exc:  # noqa: BLE001
        log(f"시세 확인 실패: {exc}")

    if args.command == "sample":
        package = sample_package(market, out_dir=args.out, move=args.move)
        if args.json:
            print(json.dumps(package, ensure_ascii=False, indent=2, default=str))
        else:
            print(package["copy"]["threads"])
            print("\n--- 이미지 ---")
            print(package["visual"]["path"])
            print(package["square"]["path"])
            print("금지어:", package["checks"] or "없음")
        return 0

    signal = detect(market, [])
    print(json.dumps(signal or {"breaking": False}, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
