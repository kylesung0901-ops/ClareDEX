"""v93 — 「내 종목 10초 무료 진단」 엔진 (서버 측 생성기).

가입 화면의 진단 퍼널이 쓰는 값을 **실제 posts DB** 에서 만든다.
  · 종목/코인 이름으로 최근 관련 공식 원문(공시·속보)을 찾고, 없으면 시장 전체 최신 원문을 맥락으로 쓴다.
  · 입력한 수익률 구간(pnl_band) + 지금 고민(concern)에 맞춰 **확인 순서 4단계**를 만든다.
  · 1단계만 번호 없이 공개하고, 2~4단계(대응 시나리오)·과거 사례는 회원 세션이 있을 때만 내려 준다.

법적 안전선(2026-12-12)
  매수/매도 권유 · 목표가 · 수익 보장 · '호재/악재' 단정 표현을 쓰지 않는다.
  모든 단계는 **원문 숫자·접수 시각·과거 변동폭·본인 기준선과의 비교**라는 객관적 확인 항목이다.
  생성 문장은 마지막에 `banned_hits` 로 한 번 더 검사하고, 걸리면 그 문장을 사실 문장으로 바꾼다.

v93(2026-12-12) — 1단계 문장을 '공시 나열'에서 '지금 확인하지 않으면 무엇을 놓치는지'로 바꿨다.
  · 제목·요약·1단계 본문은 (내 구간 × 지금 고민) 9조합마다 다른 손실 회피 문장으로 시작한다.
  · 뒤에는 실제 원문 숫자·접수 시각·최근 30일 건수만 붙인다(숫자를 만들지 않는다).
  · 권유·단정·보장은 그대로 금지 — 문장은 '확인하지 않으면 ~하게 됩니다'라는 위험 서술까지만 쓴다.

v94(2026-12-14) — 1단계 본문을 '기계적 DB 복붙'에서 읽히는 해석으로 바꿨다.
  · 라벨이 같은 숫자를 두 번 쓰지 않는다("원문 금액 20.84조원 · 원문 금액 19.02조원" 제거).
    같은 라벨이 두 값이면 한 번만 쓰고 두 값을 이어 붙이며, 원문 칸을 구분해 봐야 한다고 적는다.
  · 제목 키워드로 원문 유형(취득결정·유상증자·CB·공급계약·실적·소송·입출금 등)을 판별해
    '이 원문이 무엇을 밝혔고 어떤 숫자를 어떻게 읽어야 하는지' 한 문장을 먼저 붙인다.
  · 이어서 (내 구간 × 지금 고민)에 맞춘 확인 각도 한 문장 — 권유가 아니라 확인 항목이다.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from typing import Any

import config
import db

# 수익률 구간 — 화면 버튼과 서버가 같은 키를 쓴다.
PNL_BANDS: dict[str, dict[str, str]] = {
    "loss_15_plus": {"label": "-15% 이상 물림", "short": "물림"},
    "flat": {"label": "본전·보합권", "short": "보합"},
    "profit_15_plus": {"label": "+15% 이상 수익", "short": "수익"},
}

# 지금 고민 — 텔레그램·어드민에는 짧은 라벨을 쓴다(운영자가 전화할 때 바로 읽는 이름).
CONCERNS: dict[str, dict[str, str]] = {
    "average_down": {"label": "추가 매수 여부", "short": "추가 매수"},
    "stop_or_trim": {"label": "손절·비중 축소", "short": "비중 축소"},
    "disclosure_risk": {"label": "공시·급변 리스크", "short": "공시 리스크"},
}

TICKER_MAX = 24
RECENT_DAYS = 30
RECENT_WINDOW_DAYS = 7

# 인기 칩 6종과 검색어 별칭. 별칭은 '제목·태그·영향 자산·요약' 어디에 있어도 걸리게 한다.
ALIASES: dict[str, tuple[str, ...]] = {
    "삼성전자": ("삼성전자", "005930"),
    "samsung": ("삼성전자", "005930"),
    "sk하이닉스": ("SK하이닉스", "000660", "하이닉스"),
    "하이닉스": ("SK하이닉스", "000660", "하이닉스"),
    "btc": ("BTC", "비트코인", "bitcoin"),
    "비트코인": ("BTC", "비트코인", "bitcoin"),
    "eth": ("ETH", "이더리움", "ethereum"),
    "이더리움": ("ETH", "이더리움", "ethereum"),
    "엔비디아": ("NVDA", "엔비디아", "nvidia"),
    "nvidia": ("NVDA", "엔비디아", "nvidia"),
    "nvda": ("NVDA", "엔비디아", "nvidia"),
    "테슬라": ("TSLA", "테슬라", "tesla"),
    "tesla": ("TSLA", "테슬라", "tesla"),
    "tsla": ("TSLA", "테슬라", "tesla"),
}

# 생성 문장에 남으면 안 되는 표현 — 권유·단정·보장 (라벨 자체는 사용자가 고른 분류라 검사에서 뺀다).
BANNED_PHRASES = ("매수하", "매도하", "사라", "팔아라", "진입하세요", "손절하세요",
                  "확실", "보장", "무조건", "목표가", "호재", "악재", "수익 보장", "풀매수", "전량매도")


class DiagnoseError(ValueError):
    """입력이 잘못됐다 — 엔드포인트는 400 + code 로 돌려준다."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def normalize_ticker(raw: Any) -> str:
    """종목/코인 이름 — 공백 정리 · 제어문자 제거 · 길이 제한. 빈 값은 거절한다."""
    text = " ".join(str(raw or "").replace("\u200b", " ").split())
    text = "".join(ch for ch in text if ch.isprintable()).strip()
    if not text:
        raise DiagnoseError("ticker_required", "진단할 종목이나 코인 이름을 적어 주세요. 예) 삼성전자, BTC")
    if len(text) > TICKER_MAX:
        raise DiagnoseError("ticker_too_long", f"종목 이름은 {TICKER_MAX}자 이내로 적어 주세요.")
    return text


def validate(pnl_band: Any, concern: Any) -> tuple[str, str]:
    band = str(pnl_band or "").strip()
    worry = str(concern or "").strip()
    if band not in PNL_BANDS:
        raise DiagnoseError("invalid_pnl_band",
                            "내 구간을 골라 주세요. (" + " / ".join(v["label"] for v in PNL_BANDS.values()) + ")")
    if worry not in CONCERNS:
        raise DiagnoseError("invalid_concern",
                            "지금 고민을 골라 주세요. (" + " / ".join(v["label"] for v in CONCERNS.values()) + ")")
    return band, worry


def labels(pnl_band: str, concern: str) -> tuple[str, str]:
    return (PNL_BANDS.get(pnl_band, {}).get("label", ""),
            CONCERNS.get(concern, {}).get("label", ""))


def keywords_for(ticker: str) -> list[str]:
    """검색어 — 입력값 + 인기 칩 별칭. 중복은 순서를 지켜 지운다."""
    key = ticker.strip().lower()
    words = [ticker] + list(ALIASES.get(key, ()))
    out: list[str] = []
    for word in words:
        word = str(word).strip()
        if word and word.lower() not in [w.lower() for w in out]:
            out.append(word)
    return out


def _like_where(words: list[str]) -> tuple[str, list[str]]:
    chunks: list[str] = []
    params: list[str] = []
    for word in words:
        like = f"%{word}%"
        chunks.append("(title LIKE ? OR COALESCE(tags,'') LIKE ? OR COALESCE(affected_assets,'') LIKE ?"
                      " OR COALESCE(summary_lines,'') LIKE ?)")
        params.extend([like, like, like, like])
    return " OR ".join(chunks), params


def find_related(conn, ticker: str, limit: int = 30) -> list[dict[str, Any]]:
    """공개 글 중 이 종목/키워드가 걸린 최근 글 — 최신순."""
    where, params = _like_where(keywords_for(ticker))
    rows = conn.execute(
        "SELECT * FROM posts WHERE COALESCE(status, 'published') = 'published'"
        f" AND ({where})"
        " ORDER BY COALESCE(published_at, verified_at, created_at) DESC LIMIT ?",
        (*params, max(1, min(int(limit), 60))),
    ).fetchall()
    return [db.row_to_post(row) if hasattr(db, "row_to_post") else dict(row) for row in rows]


def _post_day(post: dict) -> str:
    for key in ("published_at", "verified_at", "created_at"):
        value = str(post.get(key) or "").strip()
        if value:
            return value[:10]
    return ""


def _card_numbers(post: dict, limit: int = 2) -> list[dict[str, str]]:
    card = post.get("card")
    if isinstance(card, str):
        try:
            card = json.loads(card)
        except Exception:  # noqa: BLE001
            card = None
    if not isinstance(card, dict):
        return []
    raw = card.get("numbers")
    if isinstance(raw, dict):
        raw = raw.get("items") or []
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for num in raw:
        if not isinstance(num, dict):
            continue
        display = str(num.get("display") or "").strip()
        label = str(num.get("label") or "").strip()
        if not display or not label:
            continue
        item = {"label": label, "display": display}
        derived = str(num.get("derived") or "").strip()
        if derived:
            item["compare"] = derived
        out.append(item)
        if len(out) >= limit:
            break
    return out


def _short_title(text: Any, limit: int = 46) -> str:
    raw = " ".join(str(text or "").split())
    return raw if len(raw) <= limit else raw[: limit - 1] + "…"


def _md(iso: Any) -> str:
    """'2026-12-11T09:12:00+09:00' → '12-11 09:12' (KST 기준 값 그대로)."""
    text = str(iso or "").strip()
    if len(text) >= 16 and text[4] == "-" and text[7] == "-":
        return f"{text[5:7]}-{text[8:10]} {text[11:16]}"
    return text[:16] or "시각 미확인"


def _within(post: dict, days: int, now: datetime) -> bool:
    day = _post_day(post)
    try:
        moment = datetime.fromisoformat(day + "T00:00:00").replace(tzinfo=now.tzinfo)
    except ValueError:
        return False
    return (now - moment) <= timedelta(days=days)


def _is_s(post: dict) -> bool:
    return str(post.get("importance") or "").strip().upper() == "S"


def _post_ref(post: dict) -> dict[str, Any]:
    level = str(post.get("importance") or config.IMPORTANCE_DEFAULT).upper()
    return {
        "id": post.get("id"),
        "title": str(post.get("title") or ""),
        "source_name": str(post.get("source_name") or ""),
        "importance": level if level in config.IMPORTANCE_LEVELS else config.IMPORTANCE_DEFAULT,
        "published_at": str(post.get("published_at") or post.get("verified_at") or ""),
        "when": _md(post.get("published_at") or post.get("verified_at")),
        "url": f"/p/{post.get('id')}" if post.get("id") else "",
        "numbers": _card_numbers(post),
    }


def _next_event(ticker: str, now: datetime) -> dict[str, Any] | None:
    """다음 S/A 공식 일정 — 종목과 이름이 걸리면 그 일정, 아니면 시장 전체 다음 S 일정."""
    calendar = config.load_calendar()
    events = [e for e in (calendar.get("events") or []) if e.get("datetime_kst")]
    upcoming = []
    for event in events:
        try:
            moment = config.parse_kst(str(event.get("datetime_kst")))
        except Exception:  # noqa: BLE001
            continue
        if moment <= now:
            continue
        upcoming.append((moment, event))
    upcoming.sort(key=lambda pair: pair[0])
    if not upcoming:
        return None
    words = [w.lower() for w in keywords_for(ticker)]

    def related(event: dict) -> bool:
        hay = " ".join(str(event.get(key) or "") for key in ("title", "watch", "checkpoint", "org")).lower()
        return any(word and word in hay for word in words)

    chosen = next((pair for pair in upcoming if related(pair[1])), None)
    if chosen is None:
        chosen = next((pair for pair in upcoming if str(pair[1].get("importance") or "A").upper() == "S"),
                      upcoming[0])
    moment, event = chosen
    return {
        "title": str(event.get("title") or ""),
        "org": str(event.get("org") or ""),
        "datetime_kst": str(event.get("datetime_kst") or ""),
        "when": moment.strftime("%m-%d %H:%M"),
        "importance": str(event.get("importance") or "A").upper(),
        "identical": related(event),
    }


def _past_case(latest: dict | None, candidates: list[dict]) -> dict[str, Any] | None:
    """같은 자산·유형 과거 원문의 실제 1일·3일 변동(발표일 종가 대비). 없으면 None."""
    if not latest:
        return None
    try:
        import history_insights
        cases = history_insights.build_cases(latest, candidates, limit=1)
    except Exception as exc:  # noqa: BLE001 — 시세를 못 받으면 이 단계는 비운다(숫자를 만들지 않는다)
        print(f"[종목 진단] 과거 사례 계산 실패: {exc}")
        return None
    if not cases:
        return None
    case = cases[0]
    d1, d3 = case.get("d1"), case.get("d3")
    if not isinstance(d1, (int, float)) or isinstance(d1, bool) or not math.isfinite(float(d1)):
        return None
    return {
        "title": _short_title(case.get("title"), 60),
        "date": str(case.get("date") or ""),
        "asset": str(case.get("asset") or ""),
        "d1": round(float(d1), 2),
        "d3": round(float(d3), 2) if isinstance(d3, (int, float)) and not isinstance(d3, bool) else None,
        "series": str(case.get("series") or "발표일 종가"),
        "proxy": bool(case.get("proxy")),
    }


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:+.2f}%"


def _risk(related_7d: int, related_30d: int, s_30d: int) -> tuple[str, str]:
    """데이터에서만 나오는 위험 라벨 — 최근 원문 건수·등급."""
    if s_30d >= 1 or related_7d >= 2:
        return "주의 · 공시 집중", "high"
    if related_30d >= 1:
        return f"확인 · 최근 원문 {related_30d}건", "mid"
    return "관찰 · 관련 원문 미확인", "low"


# v93 — (내 구간 × 지금 고민) 9조합의 1단계 문장.
#   title  : 결과 카드에서 가장 먼저 읽히는 한 줄 — '안 보면 무엇을 놓치는지'.
#   warn   : 손실 회피 한 문장. 권유가 아니라 '확인하지 않았을 때의 위험'만 서술한다.
#   compare: 실제 원문 숫자와 무엇을 나란히 놓아야 하는지(숫자 자체는 본문이 원문에서 채운다).
FIRST_LEADS: dict[tuple[str, str], dict[str, str]] = {
    ("loss_15_plus", "average_down"): {
        "title": "평단을 낮추기 전, 같은 유형 공시가 또 접수됐을 때를 먼저 보세요",
        "warn": ("과거 유사 원문을 확인하지 않고 평단을 낮추면, 같은 유형 공시가 한 번 더 접수될 때 "
                 "추가 변동을 그대로 받습니다."),
        "compare": "원문의 희석률·전환가액과 내 평단을 같은 표에 놓는 것",
    },
    ("loss_15_plus", "stop_or_trim"): {
        "title": "기준선을 정하기 전에, 지난 같은 유형 공시의 1일·3일 변동부터",
        "warn": ("내 기준선을 정하지 않은 채 버티면, 같은 유형 공시가 반복될 때마다 판단이 늦어집니다."),
        "compare": "내 기준선(예: 평단 대비 -20%·-30%)과 원문 숫자를 나란히 놓는 것",
    },
    ("loss_15_plus", "disclosure_risk"): {
        "title": "이 공시가 반복 유형인지 확인하지 않으면, 다음 접수에서야 원인을 알게 됩니다",
        "warn": ("같은 유형(유상증자·전환사채·소송·단일판매계약)이 반복되는지 보지 않으면, "
                 "다음 원문이 접수될 때까지 이유를 모른 채 남습니다."),
        "compare": "최근 30일 원문 유형을 접수 시각 순으로 늘어놓고 숫자 크기를 비교하는 것",
    },
    ("flat", "average_down"): {
        "title": "보합이라고 넘기면, 원문 숫자가 이미 반영된 뒤에 평단을 올리게 됩니다",
        "warn": ("평단과 현재가가 같다고 원문이 반영되지 않은 것은 아닙니다. "
                 "숫자를 보지 않으면 반영된 뒤에 평단을 올리게 됩니다."),
        "compare": "공시 전후 3거래일 종가 범위와 원문 숫자를 함께 보는 것",
    },
    ("flat", "stop_or_trim"): {
        "title": "보합일수록 손익보다 거래량이 먼저 움직입니다 — 원문 전후 3거래일",
        "warn": "손익만 보고 있으면 거래량·거래대금이 먼저 움직인 사실을 놓칩니다.",
        "compare": "접수 전후 3거래일 거래량 배수와 종가 범위를 같은 표에 놓는 것",
    },
    ("flat", "disclosure_risk"): {
        "title": "공시가 이미 반영됐는지 확인하지 않으면, 같은 유형이 반복될 때 대응이 늦어집니다",
        "warn": ("접수 시각과 당일 종가·거래량을 같이 보지 않으면, "
                 "반영 여부를 나중에 추정하게 됩니다."),
        "compare": "접수 시각·당일 종가·거래량을 원문 숫자와 같은 표에 놓는 것",
    },
    ("profit_15_plus", "average_down"): {
        "title": "수익 중 추가 매입은 평단을 올립니다 — 원문 숫자로 새 평단부터 계산",
        "warn": ("원문 숫자를 확인하지 않고 더 담으면, 되돌림에서 새 평단만큼 더 흔들립니다."),
        "compare": "새 평단(두 가격의 산술평균)과 원문 숫자를 함께 계산하는 것",
    },
    ("profit_15_plus", "stop_or_trim"): {
        "title": "고점 대비 되돌림 폭을 계산하지 않으면, 남은 비중이 어디까지 흔들리는지 모릅니다",
        "warn": "수익 구간일수록 되돌림 폭과 남은 비중을 숫자로 두지 않으면 판단이 늦어집니다.",
        "compare": "최근 고점 대비 되돌림 폭과 남은 비중을 원문 숫자로 계산하는 것",
    },
    ("profit_15_plus", "disclosure_risk"): {
        "title": "수익 중에는 새 원문 한 건이 흐름을 바꿉니다 — 접수 시각과 1일·3일",
        "warn": ("새 원문의 유형과 발표 뒤 1일·3일 변동을 보지 않으면, "
                 "흐름이 바뀐 뒤에 알게 됩니다."),
        "compare": "최근 30일 원문 유형과 발표 뒤 1일·3일 변동을 같은 표로 보는 것",
    },
}

FIRST_LEAD_FALLBACK = {
    "title": "원문 숫자와 접수 시각을 보지 않으면, 다음 원문에서야 이유를 알게 됩니다",
    "warn": "원문 숫자를 확인하지 않으면 다음 원문이 접수될 때까지 이유를 모른 채 남습니다.",
    "compare": "원문 숫자와 내 평단·기준선을 같은 표에 놓는 것",
}



def _first_lead(pnl_band: str, concern: str) -> dict[str, str]:
    return FIRST_LEADS.get((pnl_band, concern), FIRST_LEAD_FALLBACK)


# v94 — 원문 유형 판별. 제목·태그·요약 어디에 있어도 걸리며, 앞에서부터 먼저 맞는 유형 하나를 쓴다.
#   문장은 '이 원문이 무엇을 밝혔고 어떤 숫자를 어떻게 읽는지'만 적는다(권유·단정 없음).
DISCLOSURE_KINDS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("취득결정", ("취득결정", "타법인주식", "출자증권", "지분취득"),
     "다른 회사 주식이나 출자증권을 얼마에, 어디까지 가져가는지 밝히는 결정 공시입니다. "
     "원문 표에는 취득 금액과 취득 뒤 지분율이 따로 적혀 두 숫자를 구분해 읽어야 규모가 잡힙니다."),
    ("처분결정", ("처분결정", "지분처분"),
     "보유 지분을 넘기는 결정을 밝힌 공시입니다. 처분 금액과 처분 뒤 남는 지분율이 핵심 숫자입니다."),
    ("유상증자", ("유상증자", "3자배정", "제3자배정", "주주배정"),
     "새 주식을 발행해 자금을 받는 결정 공시입니다. 발행가액·신주 수·기존 주주 희석률이 지분 계산을 바꿉니다."),
    ("전환사채", ("전환사채", "신주인수권부사채", "cb ", "cb발행", "bw"),
     "나중에 주식으로 바뀔 수 있는 사채를 발행하는 공시입니다. 전환가액과 전환 가능 주식 수가 희석 규모를 정합니다."),
    ("공급계약", ("단일판매", "공급계약", "수주", "납품"),
     "계약 상대와 금액·기간을 밝히는 공시입니다. 계약 금액이 최근 매출과 견줘 어느 정도인지가 체감 규모를 정합니다."),
    ("실적", ("잠정실적", "영업이익", "매출액", "실적 공시", "분기 실적"),
     "매출·영업이익·순이익이 직전 분기·전년 동기와 얼마나 달라졌는지 숫자로 밝히는 공시입니다."),
    ("소송", ("소송", "가처분", "판결", "제소"),
     "소송·판결 공시입니다. 청구 금액과 진행 단계(제기·1심·확정)가 핵심이고, 자기자본과 견줘 규모를 봅니다."),
    ("최대주주", ("최대주주", "주요주주", "지분변동"),
     "최대주주와 그 지분율이 바뀌는 공시입니다. 변경 전후 지분율과 변경 사유가 핵심 숫자입니다."),
    ("자사주", ("자사주", "자기주식"),
     "회사가 자기 주식을 사거나 넘기는 결정 공시입니다. 수량·금액과 취득 뒤 보유 비율이 핵심입니다."),
    ("합병분할", ("합병", "회사분할", "영업양수", "영업양도", "물적분할"),
     "합병·분할·영업양수도 공시입니다. 합병 비율과 존속·소멸 구조가 핵심이고, 비율 숫자를 원문 표에서 확인합니다."),
    ("입출금", ("입출금", "입금 중지", "출금 중지", "거래지원", "상장폐지", "유의종목"),
     "거래소가 이 자산의 입출금을 멈추거나 다시 연다는 공지입니다. 중지 사유와 재개 시각이 핵심 정보입니다."),
    ("배당", ("배당", "현금배당", "주당배당"),
     "배당 결정 공시입니다. 주당 배당금·배당 총액과 시가배당률이 핵심 숫자입니다."),
    ("무상증자", ("무상증자",),
     "주식 수만 늘리는 무상증자 공시입니다. 신주 배정 비율(1주당 0.xx주)과 상장 예정일이 핵심입니다."),
    ("감자", ("감자", "자본감소"),
     "자본을 줄이는 감자 공시입니다. 감자 비율과 줄어드는 주식 수, 자본금 변동이 핵심 숫자입니다."),
    ("주총", ("주주총회", "소집"),
     "주주총회 소집 공시입니다. 기준일·개최일과 올라온 안건이 핵심입니다."),
)
GENERIC_KIND_SENTENCE = ("공식 원문이 밝힌 숫자가 먼저입니다. 원문 표의 항목 이름과 값을 그대로 읽고, "
                         "계산값은 원문에 근거가 있을 때만 봅니다.")

# v94 — 내 구간 × 지금 고민에 맞춘 '확인 각도' 한 문장. 권유가 아니라 확인 항목이다.
BAND_ANGLE: dict[tuple[str, str], str] = {
    ("loss_15_plus", "average_down"):
        "지금은 -15% 이상 물린 구간이라, 같은 금액이 한 번 더 나올 때 평단 계산이 어떻게 바뀌는지를 함께 봅니다.",
    ("loss_15_plus", "stop_or_trim"):
        "지금은 -15% 이상 물린 구간이라, 미리 정한 기준선(예: 평단 대비 -20%·-30%)과 이 숫자를 같은 표에 놓고 봅니다.",
    ("loss_15_plus", "disclosure_risk"):
        "지금은 -15% 이상 물린 구간이라, 같은 유형이 최근 30일에 몇 번 접수됐는지를 접수 시각 순으로 먼저 봅니다.",
    ("flat", "average_down"):
        "본전·보합권이라 손익만 보면 놓치기 쉬운데, 이 숫자가 이미 가격에 반영됐는지를 전후 3거래일 종가로 확인합니다.",
    ("flat", "stop_or_trim"):
        "본전·보합권에서는 손익보다 거래량이 먼저 움직이므로, 접수 전후 3거래일 거래량 배수를 같이 봅니다.",
    ("flat", "disclosure_risk"):
        "본전·보합권에서는 접수 시각과 당일 종가·거래량을 같은 표에 놓아 반영 여부를 확인합니다.",
    ("profit_15_plus", "average_down"):
        "수익 구간에서는 같은 수량을 더 담을 때 새 평단이 두 가격의 산술평균이 되므로, 이 숫자와 새 평단을 함께 계산합니다.",
    ("profit_15_plus", "stop_or_trim"):
        "수익 구간에서는 최근 고점 대비 되돌림 폭과 남은 비중을 이 숫자와 함께 계산합니다.",
    ("profit_15_plus", "disclosure_risk"):
        "수익 구간에서는 새 원문 한 건이 흐름을 바꾸므로, 이 유형의 발표 뒤 1일·3일 변동을 함께 봅니다.",
}
BAND_ANGLE_FALLBACK = "원문 숫자와 내 평단·기준선을 같은 표에 놓고 확인합니다."


def _disclosure_kind(post: dict) -> str:
    hay = " ".join(str(post.get(key) or "") for key in ("title", "tags", "summary_lines", "conclusion")).lower()
    for _key, words, sentence in DISCLOSURE_KINDS:
        if any(word.lower() in hay for word in words):
            return sentence
    return GENERIC_KIND_SENTENCE


def _numbers_sentence(numbers: list[dict[str, str]]) -> str:
    """원문 숫자 한 문장 — 라벨이 같은 값을 두 번 쓰지 않는다(v94).

    '원문 금액 20.84조원 · 원문 금액 19.02조원'처럼 라벨을 반복하던 문장을
    '원문 금액 칸에 20.84조원·19.02조원이 함께 적혀 있습니다'로 바꾼다.
    """
    groups: dict[str, list[str]] = {}
    order: list[str] = []
    for item in numbers:
        label = str(item.get("label") or "").strip()
        display = str(item.get("display") or "").strip()
        if not display:
            continue
        if label not in groups:
            groups[label] = []
            order.append(label)
        if display not in groups[label]:
            groups[label].append(display)
    if not order:
        return ""
    repeated = next((label for label in order if len(groups[label]) > 1), None)
    if repeated is not None:
        values = "·".join(groups[repeated])
        count = len(groups[repeated])
        where = f"'{repeated}' 칸" if repeated else "원문 표"
        return (f"원문 표의 {where}에 {values} {count}개 값이 함께 적혀 있습니다. "
                "같은 이름의 숫자가 둘 이상이라, 원문 칸 이름과 함께 어느 쪽이 무엇인지 확인해야 합니다.")
    parts = [f"{label} {groups[label][0]}" if label else groups[label][0] for label in order]
    return f"원문 표의 숫자는 {' · '.join(parts)}입니다."


def _first_checkpoint(latest: dict | None, market: dict | None, related_30d: int, pnl_band: str,
                      concern: str) -> dict[str, str]:
    """무료 공개 1단계 — 원문 유형 해석 + 실제 원문 숫자·접수 시각 + 내 구간의 확인 각도."""
    lead = _first_lead(pnl_band, concern)
    angle = BAND_ANGLE.get((pnl_band, concern), BAND_ANGLE_FALLBACK)
    post = latest or market
    if post is None:
        return {"title": lead["title"],
                "body": ("지금 수집된 공식 원문이 없어 숫자를 만들지 않았습니다. "
                         "원문이 접수되면 원문 숫자·접수 시각 순으로 같은 확인을 할 수 있습니다.")}
    ref = _post_ref(post)
    numbers = ref["numbers"]
    posting = f"{ref['when']} 접수" if latest else "시장 최신 원문"
    title = _short_title(ref["title"], 34)
    kind = _disclosure_kind(post)
    if numbers:
        body = f"{posting} 「{title}」 — {kind} {_numbers_sentence(numbers)} {angle}"
    else:
        body = (f"{posting} 「{title}」 — {kind} 카드 숫자가 없는 원문이라 제목·출처·접수 시각만 "
                f"확인됩니다. {angle}")
    return {"title": lead["title"], "body": body}


def _checkpoint_two(case: dict[str, Any] | None) -> dict[str, Any]:
    if case:
        body = (f"같은 자산·유형 과거 원문 「{case['title']}」({case['date']})에서 발표일 종가 대비 "
                f"1일 {_fmt_pct(case['d1'])} · 3일 {_fmt_pct(case['d3'])}였습니다"
                f"({case['series']}). 한 건의 값이므로 범위로만 읽습니다.")
    else:
        body = ("같은 유형의 과거 원문 표본이 부족해 변동폭을 계산하지 못했습니다. "
                "숫자를 만들지 않고, 원문 유형과 접수 시각만 비교합니다.")
    return {"n": 2, "title": "같은 유형 과거 원문의 실제 1일·3일", "body": body}


def _checkpoint_three(pnl_band: str, concern: str) -> dict[str, Any]:
    band_text = PNL_BANDS[pnl_band]["label"]
    body = {
        ("loss_15_plus", "average_down"): (
            f"{band_text} 구간 — 같은 수량을 한 번 더 담으면 평단은 두 가격의 산술평균이 됩니다. "
            "예: 평단 70,000원에서 60,000원에 같은 수량이면 65,000원(-7.1%). "
            "원문의 희석률·전환가액이 이 계산을 바꾸는지 확인합니다."),
        ("loss_15_plus", "stop_or_trim"): (
            f"{band_text} 구간 — 내가 미리 정한 기준선(예: 평단 대비 -20%, -30%)과 원문 숫자"
            "(수주잔고·계약금액·희석률)를 나란히 놓고, 기준선에 닿았는지만 확인합니다. "
            "실현 여부는 본인이 정합니다."),
        ("loss_15_plus", "disclosure_risk"): (
            f"{band_text} 구간 — 최근 30일 공시 유형(유상증자·전환사채·소송·단일판매계약)을 "
            "접수 시각 순으로 늘어놓고 같은 유형이 반복되는지 봅니다. 반복되면 원문 숫자의 크기를 비교합니다."),
        ("flat", "average_down"): (
            f"{band_text} 구간 — 공시 전후 3거래일 종가 범위와 거래량 변화를 비교합니다. "
            "평단과 현재가가 같아도 원문 숫자가 이미 반영됐는지는 이 범위로만 판단합니다."),
        ("flat", "stop_or_trim"): (
            f"{band_text} 구간 — 보합일 때는 손익보다 거래량·거래대금 변화가 먼저입니다. "
            "공시 접수 전후 3거래일의 거래량 배수와 종가 범위를 확인합니다."),
        ("flat", "disclosure_risk"): (
            f"{band_text} 구간 — 최근 원문이 주가에 반영됐는지 보려면 접수 시각과 당일 종가·거래량을 "
            "같은 표에 놓고 봅니다. 원문 유형이 바뀌는지도 함께 확인합니다."),
        ("profit_15_plus", "average_down"): (
            f"{band_text} 구간 — 수익 중 추가 매입은 평단을 올립니다. 같은 수량을 더 담으면 "
            "평단은 두 가격의 산술평균이 되므로, 원문 숫자와 새 평단을 함께 계산합니다."),
        ("profit_15_plus", "stop_or_trim"): (
            f"{band_text} 구간 — 최근 고점 대비 되돌림 폭(%)과 남은 비중을 계산합니다. "
            "원문의 계약 규모·희석률이 그 폭을 설명하는지 확인합니다."),
        ("profit_15_plus", "disclosure_risk"): (
            f"{band_text} 구간 — 수익 중에는 새 원문이 흐름을 바꿀 수 있습니다. "
            "최근 30일 원문 유형과 접수 시각, 발표 뒤 1일·3일 변동을 같은 표로 봅니다."),
    }.get((pnl_band, concern))
    if not body:
        body = f"{band_text} 구간 — 원문 숫자와 내 평단·기준선을 나란히 놓고 확인합니다."
    return {"n": 3, "title": "내 구간에서 비교할 계산", "body": body}


def _checkpoint_four(event: dict[str, Any] | None) -> dict[str, Any]:
    if event:
        who = "이 종목과 이름이 걸린 일정" if event.get("identical") else "시장 전체 다음 S등급 일정"
        body = (f"{who}: {event['when']} 「{_short_title(event['title'], 40)}」({event['org']}). "
                "공시는 접수 즉시, 일정은 발표 10분 전 알림으로 받습니다.")
    else:
        body = ("등록된 다음 공식 일정이 없습니다. 새 원문이 접수되는 즉시 알림으로 받습니다"
                "(공시는 접수 시각 기준).")
    return {"n": 4, "title": "다음 급변 공시·일정과 알림", "body": body}


def _clean(text: str) -> str:
    """생성 문장의 금지 표현 제거 — 걸리면 표현만 지우고 문장은 남긴다."""
    out = str(text or "")
    for word in BANNED_PHRASES:
        if word in out:
            out = out.replace(word, "")
    return " ".join(out.split())


def build_preview(conn, ticker: Any, pnl_band: Any, concern: Any, *,
                  unlocked: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """POST /api/diagnose-preview 의 본문."""
    name = normalize_ticker(ticker)
    band, worry = validate(pnl_band, concern)
    pnl_label, concern_label = labels(band, worry)
    moment = now or config.now_kst()

    related = find_related(conn, name)
    latest = related[0] if related else None
    related_7d = sum(1 for post in related if _within(post, RECENT_WINDOW_DAYS, moment))
    related_30d = sum(1 for post in related if _within(post, RECENT_DAYS, moment))
    s_30d = sum(1 for post in related if _within(post, RECENT_DAYS, moment) and _is_s(post))

    market = None
    if latest is None:
        try:
            posts = db.list_posts(conn, limit=5)
            market = posts[0] if posts else None
        except Exception:  # noqa: BLE001
            market = None

    risk_label, risk_level = _risk(related_7d, related_30d, s_30d)

    ref_post = latest or market
    ref = _post_ref(ref_post) if ref_post else None
    lead = _first_lead(band, worry)
    if latest:
        summary = (f"{lead['warn']} {name} 관련 원문 {related_30d}건 · 최신 {ref['when']} "
                   f"「{_short_title(ref['title'], 40)}」.")
    elif market:
        summary = (f"{name} 관련 공식 원문은 최근 글에 없습니다. {lead['warn']} "
                   f"시장 최신 원문({ref['when']} 「{_short_title(ref['title'], 36)}」)과 견줘 확인 순서를 만들었습니다.")
    else:
        summary = (f"{name} 관련 공식 원문이 아직 없습니다. {lead['warn']} "
                   "지금 수집된 글이 없어 숫자를 만들지 않고, 원문이 접수되면 볼 순서만 정리했습니다.")

    checkpoint_1 = _first_checkpoint(latest, market, related_30d, band, worry)
    payload: dict[str, Any] = {
        "ok": True,
        "generated_at": config.iso_kst(),
        "ticker": name,
        "pnl_band": band,
        "pnl_label": pnl_label,
        "concern": worry,
        "concern_label": concern_label,
        "risk_label": risk_label,
        "risk_level": risk_level,
        "summary_one_line": _clean(summary),
        "related_count": len(related),
        "related_30d": related_30d,
        "related_7d": related_7d,
        "s_count_30d": s_30d,
        "related_post": ref if latest else None,
        "market_context": ref if (latest is None and market) else None,
        "checkpoint_1": {"title": _clean(checkpoint_1["title"]), "body": _clean(checkpoint_1["body"])},
        "locked_checkpoints_count": 3,
        "disclaimer": "원문 숫자와 접수 시각을 확인하는 순서이며, 매수·매도 권유나 목표가가 아닙니다.",
        "unlocked": False,
    }

    if unlocked:
        try:
            candidates = db.list_posts(conn, limit=300)
        except Exception:  # noqa: BLE001
            candidates = []
        case = _past_case(latest, candidates)
        event = _next_event(name, moment)
        checkpoints = [
            {"n": 1, "title": payload["checkpoint_1"]["title"], "body": payload["checkpoint_1"]["body"]},
            _checkpoint_two(case),
            _checkpoint_three(band, worry),
            _checkpoint_four(event),
        ]
        payload["checkpoints"] = [
            {"n": item["n"], "title": _clean(item["title"]), "body": _clean(item["body"])}
            for item in checkpoints
        ]
        payload["past_case"] = case
        payload["next_event"] = event
        payload["unlocked"] = True
    return payload
