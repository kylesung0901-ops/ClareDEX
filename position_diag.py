"""내 포지션 시장관점 진단 (5회차).

차트 캡처 한 장(또는 직접 입력)에서 **거래소·종목·롱/숏·진입가·현재가·레버리지·증거금·
미실현 손익·청산가**만 읽어, 지금 시장 지표와 견줘 위험 숫자를 계산한다.

지키는 것
- 매수·매도·손절·물타기 같은 행동 지시를 만들지 않는다. 사실과 계산값, 확인 항목만 적는다.
- 원본 이미지는 메모리에서 분석한 뒤 즉시 버린다(디스크 저장 0바이트). 계좌·UID·잔고·주문번호는
  읽지도, 저장하지도 않는다. 진단 결과는 익명 토큰으로 7일만 보관한다.
- 비가입자 응답에는 체크포인트 본문을 절대 담지 않는다(`public_result`). 로그인 세션에서만
  `checkpoints` 를 만든다.
- 수치는 입력값과 실제 시장 데이터에서만 계산한다(없는 값을 만들지 않는다). 과거 통계가
  표본에 없으면 숨긴다.

vision 모델은 GEMINI_API_KEY(또는 GOOGLE_API_KEY) / OPENAI_API_KEY 가 있을 때만 호출하고,
없거나 실패하면 사용자가 직접 확인·수정하는 폼으로 넘긴다.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import config

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_BODY_BYTES = 12 * 1024 * 1024          # base64 팽창(약 4/3)을 포함한 요청 상한
ALLOWED_MIMES = ("image/jpeg", "image/png", "image/webp")
RETENTION_DAYS = 7

DISCLAIMER = ("본 내용은 시장 정보와 일반적인 관점 제공이며 투자 권유나 개별 투자자문이 아닙니다. "
              "투자 판단과 책임은 본인에게 있습니다.")
PRIVACY_NOTE = ("원본 이미지는 분석 직후 즉시 삭제합니다(보관 0초). 계좌번호·UID·잔고 총액·"
                "주문번호는 읽지 않고 저장하지 않습니다. 진단 결과는 익명 토큰으로 7일 뒤 자동 삭제됩니다.")

# 행동 지시·단정 표현. 고지 문장(부정 문맥)은 별도로 검사하지 않는다.
BANNED_WORDS = ("매수", "매도", "사라", "팔아라", "진입하세요", "손절하세요", "확실", "보장",
                "무조건", "호재", "악재", "물타기", "풀매수", "전량매도")

SIDE_LABEL = {"long": "롱", "short": "숏"}
MARKET_TYPES = ("spot", "futures")
MARKET_LABEL = {"spot": "현물", "futures": "선물"}
EXCHANGES = ("업비트", "빗썸", "바이낸스", "OKX", "바이비트", "기타")
KRW_EXCHANGES = ("업비트", "빗썸")
SYMBOL_ALIASES = {
    "비트코인": "BTC", "이더리움": "ETH", "리플": "XRP", "솔라나": "SOL", "도지": "DOGE",
    "BTCUSDT": "BTC", "BTCUSDT.P": "BTC", "ETHUSDT": "ETH", "KRW-BTC": "BTC", "KRW-ETH": "ETH",
    "BTC/KRW": "BTC", "ETH/KRW": "ETH",
}

NUM_LIMITS = {
    "entry": (1e-8, 1e15), "current": (1e-8, 1e15), "liq": (1e-8, 1e15),
    "leverage": (1.0, 125.0), "margin": (1e-6, 1e15), "pnl": (-1e15, 1e15),
    "size": (0.0, 1e18), "invested": (1e-8, 1e15),
}


class ComplianceError(ValueError):
    """금지 표현이 문장에 들어갔다 — 생성 단계에서 막는다."""


def banned_hits(text: str) -> list[str]:
    """금지어 목록과 겹치는 단어(고지 문장은 호출하지 않는다)."""
    found = []
    for word in BANNED_WORDS:
        if word in str(text or ""):
            found.append(word)
    return found


def ensure_compliant(text: str) -> str:
    hits = banned_hits(text)
    if hits:
        raise ComplianceError("금지 표현: " + ", ".join(hits))
    return text


def _is_allowed_negation(text: str, word: str) -> bool:
    """'매수·매도 추천이 아닙니다'처럼 부정 문맥의 인용은 허용한다(화면 고지용)."""
    start = 0
    while True:
        idx = text.find(word, start)
        if idx < 0:
            return True
        window = text[max(0, idx - 20): idx + len(word) + 24]
        if "아닙니다" not in window and "권유" not in window and "금지" not in window:
            return False
        start = idx + len(word)


def check_display_copy(text: str) -> list[str]:
    """화면 고지 문장 포함 검사 — 부정 문맥('…아닙니다')만 통과시킨다."""
    return [w for w in BANNED_WORDS if w in text and not _is_allowed_negation(text, w)]


# ------------------------------------------------------------------ 마스킹
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?82[-\s]?)?0?1[016789][-\s]?\d{3,4}[-\s]?\d{4}(?!\d)")
_LONGNUM_RE = re.compile(r"(?<!\d)\d{10,}(?!\d)")
_UID_RE = re.compile(r"(?i)\b(uid|account|계좌|주문번호|order\s*id)\b[^\n]{0,40}")


def mask_pii(text: str) -> tuple[str, int]:
    """개인 식별로 이어지는 문자열을 지운다. (마스킹된 문자열, 바꾼 개수)."""
    if not text:
        return "", 0
    count = 0
    out = str(text)
    for pattern in (_EMAIL_RE, _PHONE_RE, _LONGNUM_RE):
        out, n = pattern.subn("[삭제]", out)
        count += n
    out, n = _UID_RE.subn("[삭제]", out)
    count += n
    return out, count


def _num(value: Any, kind: str) -> float | None:
    if value in (None, "", "-"):
        return None
    try:
        number = float(str(value).replace(",", "").replace("원", "").replace("USDT", "")
                       .replace("$", "").strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    low, high = NUM_LIMITS[kind]
    if number < low or number > high:
        return None
    return number


def normalize_market_type(raw: Any, fields: dict | None = None) -> str:
    """'spot' | 'futures'. 값이 없으면 추출된 숫자로 판단한다.

    레버리지(>1)·청산가·롱/숏이 보이면 선물이다. 아무 신호도 없으면 화면 기본값과 같은 선물로 둔다.
    """
    value = str(raw or "").strip().lower()
    if value in MARKET_TYPES:
        return value
    fields = fields or {}
    leverage = fields.get("leverage")
    if (leverage and float(leverage) > 1) or fields.get("liq") or fields.get("side"):
        return "futures"
    return "futures"


def market_label(market_type: str | None, side: str | None = None) -> str:
    """화면·카드에 쓰는 시장 구분 — '현물' 또는 '선물 롱/숏'."""
    if str(market_type or "futures") == "spot":
        return "현물"
    return "선물 " + SIDE_LABEL.get(str(side or "long"), "롱")


def ready_for_analysis(fields: dict) -> bool:
    """이미지에서 읽은 값만으로 바로 진단할 수 있는가."""
    if not fields.get("symbol") or not fields.get("current"):
        return False
    if (fields.get("market_type") or "futures") == "spot":
        return bool(fields.get("entry"))
    return bool(fields.get("leverage") or fields.get("margin") or (fields.get("entry") and fields.get("liq")))


def missing_fields(fields: dict) -> list[str]:
    """진단에 꼭 필요한 값 중 비어 있는 것 — 현물/선물에 따라 다르다."""
    missing = []
    if not fields.get("symbol"):
        missing.append("symbol")
    if not fields.get("current"):
        missing.append("current")
    if (fields.get("market_type") or "futures") == "spot":
        if not fields.get("entry"):
            missing.append("entry")
        return missing
    if not fields.get("side"):
        missing.append("side")
    if not fields.get("leverage") and not fields.get("margin"):
        missing.append("leverage")
    return missing


def normalize_symbol(raw: Any) -> str:
    text = re.sub(r"[^A-Za-z0-9./-]", "", str(raw or "")).strip().upper()
    text = SYMBOL_ALIASES.get(text, text)
    if text.startswith("KRW-"):
        text = text[4:]
    if "/" in text:
        text = text.split("/", 1)[0]
    if "." in text:
        text = text.split(".", 1)[0]
    return text[:12]


def clean_extraction(raw: dict | None) -> tuple[dict, int]:
    """비전/직접 입력을 화이트리스트 스키마로 좁힌다.

    계좌·UID·잔고 총액·주문번호 같은 키는 **버린다**. 남는 텍스트는 마스킹 후 길이를 자른다.
    """
    raw = raw if isinstance(raw, dict) else {}
    masked = 0
    fields: dict[str, Any] = {}
    exchange = str(raw.get("exchange") or "").strip()[:20]
    if exchange:
        exchange, n = mask_pii(exchange)
        masked += n
        fields["exchange"] = exchange if exchange in EXCHANGES else "기타"
    symbol = normalize_symbol(raw.get("symbol"))
    if symbol:
        fields["symbol"] = symbol
    side = str(raw.get("side") or "").strip().lower()
    side = {"long": "long", "롱": "long", "buy": "long", "숏": "short", "short": "short",
            "sell": "short"}.get(side, "")
    if side:
        fields["side"] = side
    for kind in ("entry", "current", "liq", "leverage", "margin", "pnl", "size", "invested"):
        number = _num(raw.get(kind), kind)
        if number is not None:
            fields[kind] = number
    market_type = normalize_market_type(raw.get("market_type"), fields)
    if market_type == "spot":
        # 현물에는 롱/숏·레버리지·청산가·증거금이 없다 — 읽혀도 계산에 쓰지 않는다.
        for key in ("liq", "leverage", "margin", "side"):
            fields.pop(key, None)
    fields["market_type"] = market_type
    return fields, masked


# ------------------------------------------------------------------ 비전 모델
def vision_provider() -> str:
    """설정된 비전 모델 — 'gemini' | 'openai' | ''."""
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        if str(os.environ.get(name) or "").strip():
            return "gemini"
    if str(os.environ.get("OPENAI_API_KEY") or "").strip():
        return "openai"
    return ""


VISION_PROMPT = (
    "You read a cryptocurrency position screenshot. Return ONLY a JSON object with these "
    "keys: market_type, exchange, symbol, side (long or short), entry, current, leverage, "
    "margin, pnl, liq, size, invested. "
    "market_type is 'futures' when the screen shows leverage (>1x), Long/Short, a liquidation "
    "price (Liq. Price), or words like Futures, Perp, Cross, Isolated. It is 'spot' when it is a "
    "spot holding screen (Spot, Spot wallet, no leverage and no liquidation price). "
    "Numbers must be raw numbers without commas or units. Use the exchange name if visible "
    "(업비트, 빗썸, 바이낸스, OKX, 바이비트). symbol is the base asset ticker (BTC, ETH, ...). "
    "entry is the average entry price (for spot: average buy price). margin is the position "
    "margin in the quote currency; pnl is unrealized PnL in the quote currency (negative if "
    "shown in red). liq is the liquidation price (futures only). size is the held quantity; "
    "invested is the invested amount (spot). "
    "Never include or transcribe account IDs, UIDs, e-mail, phone numbers, total account balance, "
    "order numbers, or names. If a field is not visible, omit it. Reply with JSON only."
)


def _http_json(url: str, payload: dict, headers: dict[str, str], timeout: float = 30.0) -> dict:
    import urllib.request

    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers}, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — 고정 https 주소
        return json.loads(response.read().decode("utf-8"))


def extract_with_vision(image_bytes: bytes, mime: str) -> dict:
    """비전 모델 1회 호출. 설정이 없으면 available=False, 실패하면 error 를 남긴다(예외 없음)."""
    provider = vision_provider()
    result: dict = {"available": bool(provider), "provider": provider, "fields": {}, "error": ""}
    if not provider:
        result["error"] = "vision_key_missing"
        return result
    b64 = base64.b64encode(image_bytes).decode("ascii")
    try:
        if provider == "gemini":
            key = str(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")).strip()
            url = ("https://generativelanguage.googleapis.com/v1beta/models/"
                   f"gemini-2.5-flash:generateContent?key={key}")
            payload = {
                "contents": [{"parts": [{"text": VISION_PROMPT},
                                        {"inline_data": {"mime_type": mime, "data": b64}}]}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
            }
            data = _http_json(url, payload, {})
            text = ""
            for part in ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []:
                text += str(part.get("text") or "")
        else:
            key = str(os.environ.get("OPENAI_API_KEY") or "").strip()
            payload = {
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": VISION_PROMPT},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ]}],
                "temperature": 0,
                "response_format": {"type": "json_object"},
            }
            data = _http_json("https://api.openai.com/v1/chat/completions", payload,
                              {"Authorization": f"Bearer {key}"})
            text = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
        parsed = json.loads(text) if text else {}
        result["fields"] = parsed if isinstance(parsed, dict) else {}
    except Exception as exc:  # noqa: BLE001 — 추출 실패는 직접 입력 폼으로 넘긴다
        result["error"] = type(exc).__name__
    return result


def privacy_prepare_image(image_bytes: bytes, mime: str) -> tuple[bytes, str]:
    """비전 모델로 보내기 전에 다시 그린다 — EXIF(촬영 기기·위치)·앱 메타데이터를 지우고
    긴 변 1600px 이하로 줄인다. 원본 바이트는 호출자가 즉시 버린다."""
    import io

    from PIL import Image

    Image.MAX_IMAGE_PIXELS = 40_000_000
    with Image.open(io.BytesIO(image_bytes)) as img:
        width, height = img.size
        if width * height > 40_000_000 or width < 40 or height < 40:
            raise ValueError("invalid_image_size")
        img = img.convert("RGB")
        if max(width, height) > 1600:
            scale = 1600 / max(width, height)
            img = img.resize((max(1, int(width * scale)), max(1, int(height * scale))))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85, optimize=True)
    return out.getvalue(), "image/jpeg"


def sniff_mime(image_bytes: bytes) -> str:
    """파일 앞 바이트로 실제 형식을 확인한다(브라우저가 준 Content-Type 은 믿지 않는다)."""
    if image_bytes[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if image_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return ""


# ------------------------------------------------------------------ 계산
def _fmt_num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "—"
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    if abs(value) >= 10:
        return f"{value:,.{min(digits, 1)}f}"
    return f"{value:,.{digits}f}"


def _currency(symbol: str, exchange: str) -> str:
    if symbol in ("BTC", "ETH", "XRP", "SOL", "DOGE") and exchange in ("업비트", "빗썸"):
        return "원"
    return "USDT" if exchange in ("바이낸스", "OKX", "바이비트") else "원"


def _market_row(market: dict | None, key: str) -> dict:
    for item in (market or {}).get("items") or []:
        if item.get("key") == key:
            return item
    return {}


def _long_pct(market: dict | None) -> float | None:
    """롱 계정 비율(%). 값이 없으면 표시 문자열('70 : 30')에서 앞 숫자를 읽는다."""
    value = ((market or {}).get("values") or {}).get("long_pct")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(0.0, min(100.0, float(value)))
    match = re.match(r"\s*(\d+(?:\.\d+)?)\s*[:/]",
                     str(_market_row(market, "long_short").get("display") or ""))
    if match:
        return max(0.0, min(100.0, float(match.group(1))))
    return None


def _won(value: float | None, unit: str, digits: int = 0) -> str:
    """가격 표기 — 원/USDT 단위를 붙인다."""
    if value is None:
        return "—"
    return f"{_fmt_num(float(value), digits)}{unit}"


def market_snapshot(symbol: str, market: dict | None) -> dict:
    """종목의 24시간 값·파생지표·김프를 실제 응답에서 꺼낸다. 없으면 None 으로 둔다."""
    values = (market or {}).get("values") or {}
    snap: dict[str, Any] = {"symbol": symbol, "rows": [], "range_pct": None, "high": None,
                            "low": None, "price": None, "delta_pct": None, "source_as_of": None}
    price_key = {"BTC": "btc_krw", "ETH": "eth_krw"}.get(symbol)
    if price_key:
        item = _market_row(market, price_key)
        if item:
            snap["price"] = item.get("value")
            snap["delta_pct"] = item.get("delta")
            snap["source_as_of"] = item.get("as_of")
            snap["rows"].append({"label": f"{symbol}/KRW 현재가", "display": item.get("display"),
                                 "source": item.get("source"), "source_url": item.get("source_url"),
                                 "as_of": item.get("as_of")})
    high = values.get(f"{symbol.lower()}_high_24h") if price_key else None
    low = values.get(f"{symbol.lower()}_low_24h") if price_key else None
    if high and low and snap.get("price"):
        snap["high"], snap["low"] = float(high), float(low)
        snap["range_pct"] = (float(high) - float(low)) / float(snap["price"]) * 100
        snap["rows"].append({
            "label": "24시간 고가·저가", "display": f"{_fmt_num(float(high), 0)} · {_fmt_num(float(low), 0)}",
            "source": "업비트", "source_url": "https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH",
            "as_of": snap.get("source_as_of")})
    if symbol == "BTC":
        for key, label in (("funding_rate", "펀딩비"), ("open_interest", "미결제약정"),
                           ("long_short", "롱/숏 계정 비율"), ("kimchi_premium", "김치프리미엄")):
            item = _market_row(market, key)
            if not item:
                continue
            snap["rows"].append({"label": label, "display": item.get("display"),
                                 "source": item.get("source"), "source_url": item.get("source_url"),
                                 "as_of": item.get("as_of"), "note": item.get("note")})
        snap["funding_pct"] = values.get("funding_pct")
        if snap["funding_pct"] is None:
            snap["funding_pct"] = _market_row(market, "funding_rate").get("value")
        snap["next_funding_at"] = _market_row(market, "funding_rate").get("next_at")
        snap["open_interest"] = values.get("open_interest_btc")
        snap["long_pct"] = _long_pct(market)
        kimchi = values.get("kimchi_premium")
        if kimchi is None:
            kimchi = _market_row(market, "kimchi_premium").get("value")
        snap["kimchi_pct"] = kimchi if isinstance(kimchi, (int, float)) else None
    elif symbol == "ETH":
        item = _market_row(market, "kimchi_premium")
        if item:
            snap["rows"].append({"label": "김치프리미엄", "display": item.get("display"),
                                 "source": item.get("source"), "source_url": item.get("source_url"),
                                 "as_of": item.get("as_of")})
    return snap


def compute_risk(fields: dict, snap: dict) -> dict:
    """포지션 위험 숫자 — 입력값·시장값으로만 계산한다. 현물은 청산이 없고 레버리지가 1.00배다."""
    entry = fields.get("entry")
    current = fields.get("current") or snap.get("price")
    leverage = fields.get("leverage")
    margin = fields.get("margin")
    market_type = str(fields.get("market_type") or "futures")
    if market_type not in MARKET_TYPES:
        market_type = "futures"
    spot = market_type == "spot"
    side = None if spot else (fields.get("side") or "long")
    direction = 1 if (spot or side == "long") else -1
    risk: dict[str, Any] = {"market_type": market_type,
                            "market_label": market_label(market_type, side),
                            "side": side,
                            "side_label": "현물" if spot else SIDE_LABEL.get(str(side), str(side)),
                            "current_source": ("실시간 시세(자동)" if fields.get("current_source") == "auto"
                                               else ("직접 입력" if fields.get("current") else "시장 데이터"))}
    risk["current"] = current
    risk["entry"] = entry
    risk["leverage"] = leverage
    risk["margin"] = margin
    notional = None
    if spot:
        if fields.get("size") and entry:
            notional = float(fields["size"]) * float(entry)
        elif fields.get("invested"):
            notional = float(fields["invested"])
        elif margin:
            notional = float(margin)
    elif fields.get("size") and entry:
        notional = fields["size"] * entry
    elif margin and leverage:
        notional = margin * leverage
    risk["notional"] = notional
    risk["qty"] = (notional / entry) if notional and entry else None
    risk["invested"] = notional if spot else None
    risk["evaluated_value"] = (risk["qty"] * current) if risk["qty"] and current else None
    if spot:
        # 현물은 빌린 돈이 없다 — 배수는 1.00배이고 청산선이 없다.
        risk["effective_leverage"] = 1.0
    elif notional and margin:
        risk["effective_leverage"] = notional / margin
    elif leverage:
        risk["effective_leverage"] = leverage

    if spot:
        liq = None
        liq_source = None
    else:
        liq = fields.get("liq")
        liq_source = "입력값"
        if not liq and entry and leverage and leverage > 1:
            liq = entry * (1 - direction / leverage)
            liq_source = "계산값(수수료·유지증거금 제외)"
    risk["liq"] = liq
    risk["liq_source"] = liq_source if liq else None
    if liq and current:
        distance = (current - liq) / current * 100 * direction
        risk["liq_distance_pct"] = distance
        risk["liq_side_mismatch"] = distance <= 0
    else:
        risk["liq_distance_pct"] = None
        risk["liq_side_mismatch"] = False

    high, low = snap.get("high"), snap.get("low")
    if current and high and low and float(high) > float(low):
        risk["range_position_pct"] = max(0.0, min(100.0, (float(current) - float(low)) / (float(high) - float(low)) * 100))
    else:
        risk["range_position_pct"] = None

    pnl_pct = None
    if spot:
        if entry and current:
            pnl_pct = (current - entry) / entry * 100
            risk["pnl_source"] = "평균단가 대비 가격 변동(수수료 제외)"
        risk["pnl_pct"] = pnl_pct
        risk["pnl_abs"] = (fields.get("pnl") if fields.get("pnl") is not None
                           else ((risk["qty"] * (float(current) - float(entry)))
                                 if risk.get("qty") and current and entry else None))
        risk["range_pct_24h"] = snap.get("range_pct")
        risk["liq_vs_range"] = None
        return risk
    if fields.get("pnl") is not None and margin:
        pnl_pct = fields["pnl"] / margin * 100
        risk["pnl_source"] = "입력 손익 ÷ 증거금"
    elif entry and current and leverage:
        pnl_pct = (current - entry) / entry * 100 * direction * leverage
        risk["pnl_source"] = "가격 변동 × 레버리지(수수료 제외)"
    risk["pnl_pct"] = pnl_pct
    risk["pnl_abs"] = fields.get("pnl")

    range_pct = snap.get("range_pct")
    risk["range_pct_24h"] = range_pct
    if range_pct and risk.get("liq_distance_pct"):
        risk["liq_vs_range"] = abs(risk["liq_distance_pct"]) / range_pct if range_pct > 0 else None
    else:
        risk["liq_vs_range"] = None
    return risk


def _snap_time(snap: dict) -> str:
    """시장 응답의 확인 시각을 'MM/DD HH:MM' 로. 없으면 빈 문자열."""
    raw = str(snap.get("source_as_of") or "")
    if not raw:
        return ""
    try:
        return config.fmt_kst(config.parse_kst(raw), "%m/%d %H:%M")
    except Exception:  # noqa: BLE001 — 시각 표기 하나 때문에 지도를 숨기지 않는다
        return ""


def build_market_map(fields: dict, risk: dict, snap: dict) -> dict | None:
    """무료 '내 포지션 기준 시장 지도' — 위험 숫자와 시장 지표를 내 포지션에 연결한 3줄.

    방향을 단정하거나 행동을 지시하지 않는다. 입력값·시장값으로만 문장을 만들고,
    없는 값은 그 줄을 다른 사실로 바꾸거나 숨긴다(0을 만들지 않는다).
    """
    if (risk.get("market_type") or "futures") == "spot":
        return _build_spot_market_map(fields, risk, snap)
    symbol = str(fields.get("symbol") or "")
    unit = "원" if _currency(symbol, str(fields.get("exchange") or "")) == "원" else " USDT"
    cur, entry = risk.get("current"), risk.get("entry")
    eff = risk.get("effective_leverage")
    liq, dist = risk.get("liq"), risk.get("liq_distance_pct")
    notional, pnl = risk.get("notional"), risk.get("pnl_pct")
    rng, high, low = snap.get("range_pct"), snap.get("high"), snap.get("low")
    long_pct, kimchi = snap.get("long_pct"), snap.get("kimchi_pct")
    funding = snap.get("funding_pct")
    side = risk.get("side")

    lines: list[dict] = []

    # ① 오늘의 폭 ↔ 내 청산선
    if rng is not None and dist is not None and abs(dist) > 0:
        ratio = float(rng) / abs(float(dist))
        head = f"내 {eff:.2f}배 포지션에서 " if eff else ""
        text = (f"{head}오늘 24시간 변동폭은 {rng:.2f}%({_won(low, unit)}~{_won(high, unit)})로, "
                f"내 청산선까지 거리 {abs(dist):.2f}%의 {ratio:.1f}배입니다. "
                + ("오늘 하루 움직인 폭이 청산선에 닿을 만큼 큰 날이었습니다." if ratio >= 1
                   else "오늘 폭 안에서는 청산선에 닿지 않는 거리입니다."))
        lines.append({"label": "오늘 폭 ↔ 내 청산선", "text": text})
    elif rng is not None:
        lines.append({"label": "오늘 폭", "text":
                      f"오늘 24시간 변동폭은 {rng:.2f}%({_won(low, unit)}~{_won(high, unit)}). "
                      "청산가가 입력되지 않아 내 청산선과는 견주지 못했습니다."})
    elif eff:
        lines.append({"label": "내 배수", "text":
                      f"실효 레버리지 {eff:.2f}배 · 명목가치 {_won(notional, unit)}. "
                      "24시간 고가·저가가 확인되지 않아 오늘 폭과는 견주지 못했습니다."})

    # ② 시장 쏠림·가격·비용 (내 포지션 방향과 연결)
    facts = []
    if long_pct is not None:
        facts.append(f"롱 계정 {long_pct:.0f}% : 숏 {100 - long_pct:.0f}%")
    if kimchi is not None:
        facts.append(f"김프 {kimchi:+.2f}%")
    if funding is not None:
        facts.append(f"펀딩비 {funding:+.4f}%")
    if facts:
        said = []
        if long_pct is not None:
            said.append("롱이 몰린 쪽입니다" if long_pct >= 65
                        else ("숏이 몰린 쪽입니다" if long_pct <= 35 else "롱·숏이 비슷한 구간입니다"))
        if kimchi is not None and abs(kimchi) >= 1.5:
            said.append(f"국내 가격이 해외보다 {abs(kimchi):.2f}% " + ("높습니다" if kimchi > 0 else "낮습니다"))
        if funding is not None and abs(funding) > 0.0000001:
            payer = "롱" if funding > 0 else "숏"
            clause = f"펀딩비는 {payer}이 내는 쪽입니다"
            if side in ("long", "short"):
                mine = SIDE_LABEL.get(str(side), side)
                clause += f" — 내 {mine} 포지션은 {'내는' if payer == mine else '받는'} 쪽입니다"
            said.append(clause)
        sentences = " ".join(clause if clause.endswith(".") else clause + "." for clause in said)
        lines.append({"label": "쏠림 · 가격 · 비용", "text":
                      " · ".join(facts) + (f" — {sentences}" if sentences else ".")})
    elif (not lines or lines[-1]["label"] != "내 배수") and (notional or pnl is not None):
        bits = []
        if eff:
            bits.append(f"실효 레버리지 {eff:.2f}배")
        if notional:
            bits.append(f"명목가치 {_won(notional, unit)}")
        if pnl is not None:
            bits.append(f"미실현 손익률 {pnl:+.2f}%")
        lines.append({"label": "내 배수와 손익", "text": ". ".join(bits)
                      + ". 이 종목의 롱/숏·김프·펀딩비는 확인되지 않았습니다."})

    # ③ 시장 범위 안에서 내 자리
    if cur and high and low and float(high) > float(low):
        position_pct = (float(cur) - float(low)) / (float(high) - float(low)) * 100
        to_low = (float(low) - float(cur)) / float(cur) * 100
        to_high = (float(high) - float(cur)) / float(cur) * 100
        text = (f"현재가 {_won(cur, unit)}은 오늘 범위({_won(low, unit)}~{_won(high, unit)})의 "
                f"{position_pct:.0f}% 지점 — 저점까지 {to_low:+.2f}%, 고점까지 {to_high:+.2f}% 남은 자리입니다.")
        if liq is not None and dist is not None:
            text += f" 청산가 {_won(liq, unit)}까지 {abs(dist):.2f}%."
        lines.append({"label": "지금 내 자리", "text": text})
    elif cur and entry:
        change = (float(cur) - float(entry)) / float(entry) * 100
        text = (f"진입가 {_won(entry, unit)} 대비 현재가 {_won(cur, unit)}는 {change:+.2f}% 자리입니다.")
        if liq is not None and dist is not None:
            text += f" 청산가 {_won(liq, unit)}까지 {abs(dist):.2f}%."
        lines.append({"label": "지금 내 자리", "text": text})

    if len(lines) < 2:
        return None
    foot = "입력값과 시장값만 연결했고, 방향을 단정하지 않습니다."
    stamp = _snap_time(snap)
    if stamp:
        foot = f"시장 데이터 확인 {stamp} KST · " + foot
    payload = {
        "title": "내 포지션 기준 시장 지도",
        "sub": f"{symbol} {SIDE_LABEL.get(str(side), side or '')} · 내 숫자로 본 3줄".strip(),
        "lines": [dict(line, no=f"0{index + 1}") for index, line in enumerate(lines[:3])],
        "foot": foot,
    }
    ensure_compliant("\n".join(line["text"] for line in payload["lines"]))
    return payload


def _build_spot_market_map(fields: dict, risk: dict, snap: dict) -> dict | None:
    """현물용 무료 3줄 — 청산선 대신 평균단가·24시간 밴드 안 위치·김프를 연결한다."""
    symbol = str(fields.get("symbol") or "")
    unit = "원" if _currency(symbol, str(fields.get("exchange") or "")) == "원" else " USDT"
    cur, entry = risk.get("current"), risk.get("entry")
    pnl = risk.get("pnl_pct")
    notional, evaluated = risk.get("notional"), risk.get("evaluated_value")
    qty = risk.get("qty")
    rng, high, low = snap.get("range_pct"), snap.get("high"), snap.get("low")
    pos_pct = risk.get("range_position_pct")
    long_pct, kimchi, funding = snap.get("long_pct"), snap.get("kimchi_pct"), snap.get("funding_pct")
    lines: list[dict] = []

    if cur and high and low and float(high) > float(low):
        to_low = (float(low) - float(cur)) / float(cur) * 100
        to_high = (float(high) - float(cur)) / float(cur) * 100
        text = (f"현재가 {_won(cur, unit)}은 오늘 범위({_won(low, unit)}~{_won(high, unit)})의 "
                f"{pos_pct:.0f}% 지점 — 저점까지 {to_low:+.2f}%, 고점까지 {to_high:+.2f}% 남았습니다.")
        lines.append({"label": "오늘 범위 안 내 자리", "text": text})

    if entry and cur and pnl is not None:
        text = (f"평균단가 {_won(entry, unit)} 대비 현재가 {_won(cur, unit)}는 {pnl:+.2f}% 자리입니다.")
        if evaluated is not None:
            text += f" 보유 평가금액 {_won(evaluated, unit)}"
            if notional:
                text += f" (투자금 {_won(notional, unit)})"
            text += "."
        elif qty:
            text += f" 보유 수량 {_fmt_num(qty, 4)}."
        lines.append({"label": "평균단가 대비 지금", "text": text})

    facts = []
    if kimchi is not None:
        facts.append(f"김프 {kimchi:+.2f}%")
    if long_pct is not None:
        facts.append(f"선물 롱 계정 {long_pct:.0f}% : 숏 {100 - long_pct:.0f}%")
    if funding is not None:
        facts.append(f"BTC 펀딩비 {funding:+.4f}%")
    if facts:
        said = []
        if kimchi is not None:
            said.append("국내 가격이 해외보다 " + (f"{abs(kimchi):.2f}% 높은 구간입니다" if kimchi > 0
                                              else f"{abs(kimchi):.2f}% 낮은 구간입니다") if abs(kimchi) >= 0.5
                        else "국내외 가격 차이가 거의 없는 구간입니다")
        if long_pct is not None:
            said.append("선물 쪽은 롱이 몰린 구간입니다" if long_pct >= 65
                        else ("선물 쪽은 숏이 몰린 구간입니다" if long_pct <= 35 else "선물 쪽 롱·숏이 비슷한 구간입니다"))
        lines.append({"label": "김프 · 선물 수급(참고)", "text": " · ".join(facts) + " — " + " ".join(said)})
    elif len(lines) < 2 and notional:
        lines.append({"label": "내 보유 숫자", "text":
                      f"투자금 {_won(notional, unit)} · 수량 {_fmt_num(qty, 4) if qty else '—'}. "
                      "이 종목의 김프·선물 수급은 확인되지 않았습니다."})

    if len(lines) < 2:
        return None
    foot = "입력값과 시장값만 연결했고, 방향을 단정하지 않습니다. 현물은 청산이 없습니다."
    stamp = _snap_time(snap)
    if stamp:
        foot = f"시장 데이터 확인 {stamp} KST · " + foot
    payload = {
        "title": "내 포지션 기준 시장 지도",
        "sub": f"{symbol} 현물 · 내 숫자로 본 3줄",
        "lines": [dict(line, no=f"0{index + 1}") for index, line in enumerate(lines[:3])],
        "foot": foot,
    }
    ensure_compliant("\n".join(line["text"] for line in payload["lines"]))
    return payload


def build_checkpoint_teaser(fields: dict, risk: dict, snap: dict,
                            events: list[dict] | None = None) -> dict:
    """잠금 위에 얹는 FOMO 예고 3줄 — 무료 결과에 이미 있는 숫자와 일정만 인용한다.

    체크포인트 본문(시나리오·통계·점검 문장)은 절대 넣지 않는다. 무엇이 열리는지만 숫자로 예고한다.
    `events` 는 쓰지 않는다(호출자가 같은 종목 글 목록을 넘기기도 한다) — 일정은 달력에서 직접 읽는다.
    """
    symbol = str(fields.get("symbol") or "")
    unit = "원" if _currency(symbol, str(fields.get("exchange") or "")) == "원" else " USDT"
    lev = risk.get("effective_leverage") or risk.get("leverage")
    rng, dist, liq = snap.get("range_pct"), risk.get("liq_distance_pct"), risk.get("liq")
    long_pct, kimchi = snap.get("long_pct"), snap.get("kimchi_pct")
    spot = (risk.get("market_type") or "futures") == "spot"
    lines: list[str] = []

    if spot:
        pnl, entry = risk.get("pnl_pct"), risk.get("entry")
        if entry and pnl is not None:
            lines.append(f"평균단가 {_won(entry, unit)} 대비 {pnl:+.2f}% 구간에서 "
                         "확인할 지표 2개와 24시간 밴드 안 내 위치")
        else:
            lines.append("내 평균단가 대비 지금 자리와 확인할 지표 2개")
        if kimchi is not None and long_pct is not None:
            lines.append(f"김프 {kimchi:+.2f}% · 선물 롱 {long_pct:.0f} : 숏 {100 - long_pct:.0f} 구간에서 "
                         "볼 수급 신호 2개")
        elif kimchi is not None:
            lines.append(f"김프 {kimchi:+.2f}% 구간에서 볼 수급 신호 2개와 "
                         "보유 점검 3개")
        elif long_pct is not None:
            lines.append(f"선물 롱 {long_pct:.0f} : 숏 {100 - long_pct:.0f} 구간에서 볼 "
                         "수급 신호 2개와 보유 점검 3개")
        else:
            lines.append("김프·거래소 수급 신호 2개와 보유 점검 3개")
        first_spot = (_next_events(1) or [{}])[0]
        next_spot = re.sub(r"\s*\([^()]*\)\s*$", "", str(first_spot.get("title") or "")).strip()
        if next_spot:
            when_spot = str(first_spot.get("when_kst") or "").strip()
            lines.append(f"다음 {next_spot}" + (f"({when_spot} KST)" if when_spot else "") +
                         " 전에 확인할 현물 점검 4개")
        else:
            lines.append("현물 점검 4개 — 평균단가 출처 · 수수료·거래세 · 김프 · 24시간 밴드")
        head = "이 3가지를 모르고 버티면, 숫자가 바뀌는 순간 확인할 기준이 없습니다."
        ensure_compliant(head + "\n" + "\n".join(lines))
        return {"head": head, "lines": lines[:3]}

    if rng is not None and lev:
        line = f"오늘 변동폭 {rng:.2f}% 대비 내 {lev:.2f}배 포지션이 닿는 위험 가격 3개"
    elif rng is not None:
        line = f"오늘 변동폭 {rng:.2f}% 안에서 내 포지션이 닿는 위험 가격 3개"
    elif lev:
        line = f"내 {lev:.2f}배 포지션이 닿는 위험 가격 3개"
    else:
        line = "내 포지션이 닿는 위험 가격 3개"
    if liq is not None and dist is not None:
        line += f"(청산가 {_won(liq, unit)} 포함)"
    lines.append(line)

    if long_pct is not None and kimchi is not None:
        lines.append(f"롱 {long_pct:.0f} : 숏 {100 - long_pct:.0f} · 김프 {kimchi:+.2f}% 구간에서 "
                     "확인할 지표 2개와 펀딩비 정산 금액")
    elif long_pct is not None:
        lines.append(f"롱 {long_pct:.0f} : 숏 {100 - long_pct:.0f} 구간에서 확인할 지표 2개와 "
                     "펀딩비 정산 금액")
    elif snap.get("funding_pct") is not None:
        lines.append(f"펀딩비 {float(snap['funding_pct']):+.4f}% 기준 정산 금액과 "
                     "과거 같은 구간 통계")
    else:
        lines.append("레버리지·증거금이 만드는 손익 구간 3개")

    first = (_next_events(1) or [{}])[0]
    next_event = re.sub(r"\s*\([^()]*\)\s*$", "", str(first.get("title") or "")).strip()
    if next_event:
        when = str(first.get("when_kst") or "").strip()
        lines.append(f"다음 {next_event}" + (f"({when} KST)" if when else "") +
                     " 전에 확인할 증거금·펀딩비 체크 4개")
    else:
        lines.append("리스크 점검 4개 — 청산가 출처 · 청산선까지 거리 · 수수료 · 유지증거금")

    head = "이 3가지를 모르고 버티면, 숫자가 바뀌는 순간 확인할 기준이 없습니다."
    ensure_compliant(head + "\n" + "\n".join(lines))
    return {"head": head, "lines": lines[:3]}


def related_events(conn, symbol: str, days: int = 3, limit: int = 3) -> list[dict]:
    """같은 종목의 최근 확인 글 — 제목·영향자산에 심볼이 있는 글만."""
    since = (config.now_kst() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT id, title, verified_at, source_name, category FROM posts"
        " WHERE COALESCE(status,'published') = 'published' AND verified_at >= ?"
        " ORDER BY id DESC LIMIT 200", (since,)).fetchall()
    out = []
    needle = symbol.upper()
    for row in rows:
        title = str(row["title"] or "")
        if needle not in title.upper():
            continue
        out.append({"id": int(row["id"]), "title": title, "verified_at": row["verified_at"],
                    "source": row["source_name"], "path": f"/p/{int(row['id'])}"})
        if len(out) >= limit:
            break
    return out


_PCT_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*%")


def similar_stat(conn, symbol: str, days: int = 90, limit: int = 400) -> dict | None:
    """같은 종목 급변 글의 90일 표본 — '24시간 안에 반대 방향 급변이 이어진 건수'.

    표본이 3건 미만이면 None(숨김). 없는 통계를 만들지 않는다.
    """
    since = (config.now_kst() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT title, verified_at FROM posts WHERE COALESCE(status,'published') = 'published'"
        " AND verified_at >= ? ORDER BY verified_at ASC LIMIT ?", (since, limit)).fetchall()
    events = []
    for row in rows:
        title = str(row["title"] or "")
        if symbol.upper() not in title.upper():
            continue
        match = _PCT_RE.search(title)
        if not match:
            continue
        pct = float(match.group(1))
        if abs(pct) < 3:
            continue
        try:
            when = config.parse_kst(str(row["verified_at"]))
        except Exception:  # noqa: BLE001
            continue
        events.append((when, 1 if pct > 0 else -1, pct))
    if len(events) < 3:
        return None
    follow = 0
    for index, (when, direction, _pct) in enumerate(events):
        for later, later_direction, _later_pct in events[index + 1:]:
            if later - when > timedelta(hours=24):
                break
            if later_direction != direction:
                follow += 1
                break
    return {"sample": len(events), "opposite_within_24h": follow, "days": days,
            "pct": round(follow / len(events) * 100, 1)}


def _next_events(count: int = 3) -> list[dict]:
    try:
        events = config.load_calendar().get("events") or []
    except Exception:  # noqa: BLE001
        return []
    now = config.now_kst()
    upcoming = []
    for event in events:
        try:
            when = config.parse_kst(str(event.get("datetime_kst") or ""))
        except Exception:  # noqa: BLE001
            continue
        if when < now:
            continue
        upcoming.append((when, event))
    upcoming.sort(key=lambda pair: pair[0])
    out = []
    for when, event in upcoming[:count]:
        out.append({"title": event.get("title"), "org": event.get("org"),
                    "when_kst": config.fmt_kst(when, "%m/%d %H:%M"),
                    "checkpoint": (event.get("checklist") or [event.get("checkpoint") or ""])[0]})
    return out


def build_checkpoints(fields: dict, risk: dict, snap: dict, stat: dict | None,
                      events: list[dict]) -> dict:
    """가입자 전용 체크포인트 — 사실·계산값·일정만. 행동 지시 문장은 만들지 않는다."""
    if (risk.get("market_type") or "futures") == "spot":
        return _build_spot_checkpoints(fields, risk, snap, stat, events)
    cur = risk.get("current")
    liq = risk.get("liq")
    dist = risk.get("liq_distance_pct")
    side_label = risk.get("side_label")
    scenarios = []
    if cur and liq and dist is not None:
        move_word = "하락" if risk.get("side") == "long" else "상승"
        scenarios.append({
            "key": "adverse", "label": f"청산가 방향({move_word}) 시나리오",
            "lines": [
                f"현재가 {_fmt_num(cur, 0)}에서 {move_word} {abs(dist):.2f}% 이동하면 청산가 "
                f"{_fmt_num(liq, 0)}에 닿습니다({risk.get('liq_source')}).",
                (f"최근 24시간 변동폭은 {snap.get('range_pct'):.2f}%"
                 f"({_fmt_num(snap.get('low'), 0)}~{_fmt_num(snap.get('high'), 0)})로, "
                 f"청산 거리는 그 폭의 {risk.get('liq_vs_range'):.1f}배입니다.")
                if snap.get("range_pct") and risk.get("liq_vs_range") else
                "24시간 고가·저가가 확인되지 않아 변동폭 대비 거리는 계산하지 않았습니다.",
            ],
        })
    if snap.get("delta_pct") is not None:
        scenarios.append({
            "key": "market", "label": "지금 시장 방향",
            "lines": [
                f"{fields.get('symbol')}는 전일 종가 대비 {snap.get('delta_pct'):+.2f}% 구간입니다"
                f"(확인 {config.fmt_kst(config.parse_kst(snap.get('source_as_of')), '%m/%d %H:%M')} KST).",
                ("24시간 고가까지 " + f"{(snap.get('high') / cur - 1) * 100:+.2f}%"
                 if snap.get("high") and cur else "24시간 고가가 확인되지 않았습니다."),
            ],
        })
    funding_pct = snap.get("funding_pct")
    funding_lines = []
    if funding_pct is not None:
        cost = None
        if risk.get("notional") is not None:
            # 롱은 펀딩비가 +면 내고, 숏은 +면 받는다. 양수 = 받는 쪽.
            direction_sign = -1 if risk.get("side") == "long" else 1
            cost = risk["notional"] * funding_pct / 100 * direction_sign
        funding_lines.append(f"BTC 펀딩비 {funding_pct:+.4f}% (8시간 정산"
                             + (f", 다음 {snap.get('next_funding_at')[11:16]} KST"
                                if snap.get("next_funding_at") else "") + ").")
        if cost is not None:
            funding_lines.append(f"명목가치 {_fmt_num(risk['notional'], 0)} 기준 1회 정산 금액은 약 "
                                 f"{_fmt_num(abs(cost), 0)}"
                                 f"({'받는' if cost > 0 else '내는'} 쪽, 수수료 제외).")
    if snap.get("open_interest"):
        funding_lines.append(f"BTC 미결제약정 {_fmt_num(float(snap['open_interest']), 0)} BTC.")
    if funding_lines:
        scenarios.append({"key": "funding", "label": "비용·포지션 규모", "lines": funding_lines})
    flat_lines = []
    if risk.get("effective_leverage"):
        flat_lines.append(f"실효 레버리지 {risk['effective_leverage']:.2f}배 · 명목가치 "
                          f"{_fmt_num(risk.get('notional'), 0)} · 증거금 {_fmt_num(risk.get('margin'), 0)}.")
    if risk.get("pnl_pct") is not None:
        flat_lines.append(f"미실현 손익률 {risk['pnl_pct']:+.2f}% ({risk.get('pnl_source')} 기반 계산).")
    if not flat_lines:
        flat_lines.append("레버리지·증거금이 입력되지 않아 실효 레버리지를 계산하지 않았습니다.")
    scenarios.append({"key": "position", "label": "포지션 숫자 점검", "lines": flat_lines})

    checklist = [
        f"청산가 출처: {risk.get('liq_source') or '미확인'} — 거래소 화면의 청산가와 같은지 확인",
        ("청산 거리 " + f"{abs(risk['liq_distance_pct']):.2f}%" if risk.get("liq_distance_pct") is not None
         else "청산가가 입력되지 않아 거리를 계산하지 못했습니다."),
        (f"24시간 변동폭 {snap.get('range_pct'):.2f}% 대비 청산 거리 {risk.get('liq_vs_range'):.1f}배"
         if snap.get("range_pct") and risk.get("liq_vs_range") else "24시간 변동폭 대비 거리: 확인 불가"),
        "수수료·유지증거금·펀딩비는 거래소 정산 방식에 따라 달라집니다.",
    ]
    if risk.get("liq_side_mismatch"):
        checklist.insert(0, "입력한 청산가가 현재가 반대편에 있습니다 — 롱/숏과 청산가를 다시 확인하세요.")

    stats = {"sample": None, "line": None}
    if stat:
        stats = {"sample": stat["sample"],
                 "line": (f"최근 {stat['days']}일 {fields.get('symbol')} ±3% 이상 확인 글 "
                          f"{stat['sample']}건 중 {stat['pct']:.0f}%"
                          f"({stat['opposite_within_24h']}건)가 24시간 안에 반대 방향 급변으로 이어졌습니다. "
                          "과거 사례이며 미래를 예측하지 않습니다.")}
        ensure_compliant(stats["line"])

    payload = {
        "title": "지금 이 포지션의 핵심포인트",
        "scenarios": scenarios,
        "stats": stats,
        "risk_checklist": checklist,
        "calendar": [{**event, "line": f"{event.get('when_kst')} {event.get('title')} — {event.get('checkpoint')}"}
                     for event in _next_events(3)],
        "recent_events": events[:3],
        "sources": [{"label": row.get("label"), "source": row.get("source"), "as_of": row.get("as_of")}
                    for row in snap.get("rows") or []],
    }
    texts = []
    for scenario in scenarios:
        texts.extend(scenario.get("lines") or [])
    texts.extend(checklist)
    texts.append(stats.get("line") or "")
    for event in payload["calendar"]:
        texts.append(event.get("line") or "")
    ensure_compliant("\n".join(texts))
    return payload


def _build_spot_checkpoints(fields: dict, risk: dict, snap: dict, stat: dict | None,
                            events: list[dict]) -> dict:
    """현물 가입자 체크포인트 — 청산 대신 평균단가·밴드 안 위치·김프·보유 숫자를 본다."""
    cur, entry = risk.get("current"), risk.get("entry")
    pnl, pnl_abs = risk.get("pnl_pct"), risk.get("pnl_abs")
    qty, notional, evaluated = risk.get("qty"), risk.get("notional"), risk.get("evaluated_value")
    pos_pct, rng = risk.get("range_position_pct"), snap.get("range_pct")
    high, low = snap.get("high"), snap.get("low")
    kimchi, long_pct, funding = snap.get("kimchi_pct"), snap.get("long_pct"), snap.get("funding_pct")
    scenarios = []

    if entry and cur and pnl is not None:
        lines = [f"평균단가 {_fmt_num(entry, 2)} 대비 현재가 {_fmt_num(cur, 2)}는 {pnl:+.2f}% 자리입니다"
                 "(수수료·거래세 제외, 가격 변동만)."]
        if high and low and pos_pct is not None:
            lines.append(f"오늘 범위 {_fmt_num(low, 0)}~{_fmt_num(high, 0)} 안에서 {pos_pct:.0f}% 지점 — "
                         f"저점까지 {(float(low) / float(cur) - 1) * 100:+.2f}%, "
                         f"고점까지 {(float(high) / float(cur) - 1) * 100:+.2f}%.")
        elif rng is not None:
            lines.append(f"최근 24시간 변동폭은 {rng:.2f}%입니다.")
        else:
            lines.append("24시간 고가·저가가 확인되지 않아 밴드 안 위치는 계산하지 않았습니다.")
        scenarios.append({"key": "avg", "label": "평균단가 대비 지금 자리", "lines": lines})

    if snap.get("delta_pct") is not None:
        scenarios.append({
            "key": "market", "label": "지금 시장 방향",
            "lines": [
                f"{fields.get('symbol')}는 전일 종가 대비 {snap.get('delta_pct'):+.2f}% 구간입니다"
                f"(확인 {config.fmt_kst(config.parse_kst(snap.get('source_as_of')), '%m/%d %H:%M')} KST).",
                ("24시간 고가까지 " + f"{(snap.get('high') / cur - 1) * 100:+.2f}%"
                 if snap.get("high") and cur else "24시간 고가가 확인되지 않았습니다."),
            ],
        })

    flow_lines = []
    if kimchi is not None:
        flow_lines.append(f"김치프리미엄 {kimchi:+.2f}% — 국내 가격이 해외보다 "
                          + (f"{abs(kimchi):.2f}% 높습니다." if kimchi > 0 else f"{abs(kimchi):.2f}% 낮습니다."))
    if long_pct is not None:
        flow_lines.append(f"선물 롱 계정 {long_pct:.0f}% : 숏 {100 - long_pct:.0f}% (현물 수급의 참고).")
    if funding is not None:
        flow_lines.append(f"BTC 펀딩비 {funding:+.4f}% — 선물 시장 비용이고 현물 가격은 아닙니다.")
    if flow_lines:
        scenarios.append({"key": "flow", "label": "김프·선물 수급(참고)", "lines": flow_lines})

    own_lines = []
    if qty:
        own_lines.append(f"보유 수량 {_fmt_num(qty, 4)} · 투자금 {_fmt_num(notional, 0)} · "
                         f"평가금액 {_fmt_num(evaluated, 0)}.")
    elif notional:
        own_lines.append(f"투자금 {_fmt_num(notional, 0)} 기준의 보유 금액입니다.")
    if pnl_abs is not None:
        own_lines.append(f"평가 손익 {_fmt_num(pnl_abs, 0)} ({risk.get('pnl_source')}).")
    own_lines.append("현물은 레버리지 1.00배이고 강제청산이 없습니다.")
    scenarios.append({"key": "position", "label": "보유 숫자 점검", "lines": own_lines})

    checklist = [
        "평균단가 출처: 직접 입력 — 거래소 평균단가 화면과 같은지 확인",
        "표시 수익률은 가격 변동만 계산했습니다 — 수수료·거래세는 빠져 있습니다.",
        (f"24시간 밴드 안 위치 {pos_pct:.0f}% — 저점 {_fmt_num(low, 0)} · 고점 {_fmt_num(high, 0)}"
         if pos_pct is not None else "24시간 고가·저가: 확인 불가"),
        (f"김프 {kimchi:+.2f}% — 국내·해외 가격 차이가 벌어졌는지 확인"
         if kimchi is not None else "김프: 이 종목은 확인 불가"),
    ]

    stats = {"sample": None, "line": None}
    if stat:
        stats = {"sample": stat["sample"],
                 "line": (f"최근 {stat['days']}일 {fields.get('symbol')} ±3% 이상 확인 글 "
                          f"{stat['sample']}건 중 {stat['pct']:.0f}%"
                          f"({stat['opposite_within_24h']}건)가 24시간 안에 반대 방향 급변으로 이어졌습니다. "
                          "과거 사례이며 미래를 예측하지 않습니다.")}
        ensure_compliant(stats["line"])

    payload = {
        "title": "지금 이 포지션의 핵심포인트",
        "market_label": "현물",
        "scenarios": scenarios,
        "stats": stats,
        "risk_checklist": checklist,
        "calendar": [{**event, "line": f"{event.get('when_kst')} {event.get('title')} — {event.get('checkpoint')}"}
                     for event in _next_events(3)],
        "recent_events": events[:3],
        "sources": [{"label": row.get("label"), "source": row.get("source"), "as_of": row.get("as_of")}
                    for row in snap.get("rows") or []],
    }
    texts = []
    for scenario in scenarios:
        texts.extend(scenario.get("lines") or [])
    texts.extend(checklist)
    texts.append(stats.get("line") or "")
    for event in payload["calendar"]:
        texts.append(event.get("line") or "")
    ensure_compliant("\n".join(texts))
    return payload


def build_flowchart(fields: dict, risk: dict, snap: dict,
                    events: list[dict] | None = None) -> dict:
    """가입자 전용 「관점 확인 순서도」 — 내 숫자로 만든 4단계.

    지시가 아니라 확인 순서다. 실제 입력값·시장값만 문장에 넣고, 금지어 필터를 통과한 것만 내보낸다.
    """
    symbol = str(fields.get("symbol") or "")
    unit = "원" if _currency(symbol, str(fields.get("exchange") or "")) == "원" else " USDT"
    spot = (risk.get("market_type") or "futures") == "spot"
    cur, entry = risk.get("current"), risk.get("entry")
    pnl, dist, liq = risk.get("pnl_pct"), risk.get("liq_distance_pct"), risk.get("liq")
    rng, high, low = snap.get("range_pct"), snap.get("high"), snap.get("low")
    pos_pct = risk.get("range_position_pct")
    long_pct, kimchi, funding = snap.get("long_pct"), snap.get("kimchi_pct"), snap.get("funding_pct")
    lev = risk.get("effective_leverage")
    steps = []

    values = []
    if cur is not None:
        values.append(f"현재가 {_won(cur, unit)}")
    if rng is not None:
        values.append(f"24시간 변동폭 {rng:.2f}%")
    if pos_pct is not None:
        values.append(f"밴드 내 {pos_pct:.0f}% 지점")
    if not spot and dist is not None:
        values.append(f"청산가까지 {abs(dist):.2f}%")
    if spot:
        body = ("오늘 범위 안에서 내 평균단가가 어디에 있는지 먼저 봅니다. "
                "범위의 끝(저점·고점)까지 남은 거리를 같은 단위로 놓고 봅니다.")
    else:
        body = ("오늘 변동폭과 내 청산선까지 거리를 같은 단위로 놓고 봅니다. "
                "변동폭이 청산 거리보다 크면 하루 안에 닿을 수 있는 자리입니다.")
    steps.append({"no": "01", "label": "현재 위치 · 변동폭", "text": body, "values": values[:4]})

    flow_values = []
    if funding is not None:
        flow_values.append(f"펀딩비 {funding:+.4f}%")
    if long_pct is not None:
        flow_values.append(f"롱 {long_pct:.0f} : 숏 {100 - long_pct:.0f}")
    if kimchi is not None:
        flow_values.append(f"김프 {kimchi:+.2f}%")
    if spot:
        body = ("현물 가격은 국내·해외 차이(김프)와 선물 쪽 쏠림을 참고합니다. "
                "선물 수급은 현물 가격이 아니라 참고 신호로만 봅니다.")
    else:
        body = ("펀딩비 부호와 롱·숏 쏠림을 내 포지션 방향과 함께 봅니다. "
                "내가 내는 쪽인지 받는 쪽인지가 정산 금액을 가릅니다.")
    steps.append({"no": "02", "label": "수급 · 비용", "text": body, "values": flow_values[:3]})

    first = (_next_events(1) or [{}])[0]
    next_title = re.sub(r"\s*\([^()]*\)\s*$", "", str(first.get("title") or "")).strip()
    if next_title:
        when = str(first.get("when_kst") or "").strip()
        body = f"다음 공식 일정은 {next_title}" + (f"({when} KST)" if when else "") + "입니다. 그 전에 확인할 숫자를 정해 둡니다."
        event_values = [f"{next_title}" + (f" {when}" if when else "")]
        if first.get("checkpoint"):
            event_values.append(str(first.get("checkpoint"))[:80])
    else:
        body = "확인된 다음 공식 일정이 없습니다. 새 일정이 잡히면 이 자리에 시각과 점검 항목이 붙습니다."
        event_values = []
    steps.append({"no": "03", "label": "다음 일정 · 확인 지표", "text": body, "values": event_values[:2]})

    if spot:
        up = (f"현재가가 오늘 고점 {_won(high, unit)} 위로 가면 평균단가 대비 수익률과 "
              "김프가 같이 벌어지는지 확인합니다.") if high else "고점이 확인되지 않아 분기 기준을 만들지 않았습니다."
        down = (f"현재가가 오늘 저점 {_won(low, unit)} 아래로 가면 평균단가 대비 손실률과 "
                "김프·거래소 수급 변화를 확인합니다.") if low else "저점이 확인되지 않아 분기 기준을 만들지 않았습니다."
    else:
        side = risk.get("side")
        if dist is not None and liq:
            if side == "short":
                up = (f"상승 시 청산 거리 {abs(dist):.2f}%가 줄어드는 방향 — 청산가 {_won(liq, unit)}와 "
                      "펀딩비 정산 시각을 함께 봅니다.")
                down = (f"하락 시 청산 거리 {abs(dist):.2f}%는 늘어나는 방향 — 청산가 {_won(liq, unit)}와 "
                        "펀딩비 정산 금액을 함께 봅니다.")
            else:
                up = (f"상승 시 청산 거리 {abs(dist):.2f}%는 늘어나는 방향 — 청산가 {_won(liq, unit)}와 "
                      "펀딩비 정산 시각을 함께 봅니다.")
                down = (f"하락 시 청산 거리 {abs(dist):.2f}%가 줄어드는 방향 — 청산가 {_won(liq, unit)}와 "
                        "유지증거금을 함께 봅니다.")
        else:
            up = "청산가가 없어 상승 분기를 계산하지 않았습니다."
            down = "청산가가 없어 하락 분기를 계산하지 않았습니다."
    steps.append({
        "no": "04", "label": "상승 · 하락 분기",
        "text": "같은 숫자도 방향에 따라 확인할 항목이 달라집니다.",
        "values": ([f"실효 레버리지 {lev:.2f}배"] if (lev and not spot) else []),
        "branches": [{"dir": "up", "label": "상승 시", "text": up},
                     {"dir": "down", "label": "하락 시", "text": down}],
    })

    payload = {
        "title": "관점 확인 순서도",
        "sub": f"{symbol} {market_label(risk.get('market_type'), risk.get('side'))} · 지금 숫자로 만든 4단계",
        "market_type": risk.get("market_type") or "futures",
        "steps": steps,
        "foot": "입력값과 시장값만 연결한 확인 순서입니다. 방향을 단정하거나 행동을 지시하지 않습니다.",
    }
    texts = [payload["sub"], payload["foot"]]
    for step in steps:
        texts.append(step["text"])
        texts.extend(step.get("values") or [])
        for branch in step.get("branches") or []:
            texts.append(branch["text"])
    ensure_compliant("\n".join(texts))
    return payload


def public_result(token: str, fields: dict, risk: dict, snap: dict, stat: dict | None,
                  events: list[dict], created_at: str, source: str) -> dict:
    """비가입자 응답 — 핵심포인트 본문은 담지 않는다.

    무료로 보여 주는 것은 위험 숫자·시장 표·**내 포지션 기준 시장 지도 3줄**·과거 통계 1줄까지다.
    잠금 섹션에는 제목과 '무엇이 열리는지' 예고 3줄만 넣고, 시나리오·점검·일정 본문은 넣지 않는다.
    """
    teaser = None
    if stat:
        teaser = (f"최근 {stat['days']}일 같은 종목 ±3% 확인 글 {stat['sample']}건 중 "
                  f"{stat['pct']:.0f}%가 24시간 안에 반대 방향 급변으로 이어졌습니다.")
        ensure_compliant(teaser)
    preview = build_checkpoint_teaser(fields, risk, snap, events)
    return {
        "ok": True,
        "diag_id": token,
        "created_at": created_at,
        "source": source,
        "position": {
            "exchange": fields.get("exchange"), "symbol": fields.get("symbol"),
            "market_type": risk.get("market_type") or "futures",
            "market_label": risk.get("market_label") or market_label(risk.get("market_type"), risk.get("side")),
            "side": risk.get("side"), "side_label": risk.get("side_label"),
            "entry": risk.get("entry"), "current": risk.get("current"),
            "current_source": risk.get("current_source"),
            "leverage": risk.get("leverage"), "margin": risk.get("margin"),
            "liq": risk.get("liq"), "liq_source": risk.get("liq_source"),
            "currency": _currency(fields.get("symbol") or "", fields.get("exchange") or ""),
        },
        "risk": {
            "liq_distance_pct": risk.get("liq_distance_pct"),
            "effective_leverage": risk.get("effective_leverage"),
            "notional": risk.get("notional"),
            "invested": risk.get("invested"),
            "evaluated_value": risk.get("evaluated_value"),
            "qty": risk.get("qty"),
            "pnl_pct": risk.get("pnl_pct"),
            "pnl_abs": risk.get("pnl_abs"),
            "pnl_source": risk.get("pnl_source"),
            "range_pct_24h": snap.get("range_pct"),
            "range_position_pct": risk.get("range_position_pct"),
            "liq_vs_range": risk.get("liq_vs_range"),
            "liq_side_mismatch": risk.get("liq_side_mismatch"),
        },
        "market": {"rows": snap.get("rows") or [], "as_of": snap.get("source_as_of")},
        "market_map": build_market_map(fields, risk, snap),
        "events": events,
        "stat_teaser": teaser,
        "locked": {
            "title": "지금 이 포지션의 핵심포인트",
            "flowchart_title": "관점 확인 순서도",
            "teaser_head": preview["head"],
            "teaser": preview["lines"],
            "sub": "아래 3가지는 가입하면 내 숫자 그대로 열립니다.",
            "cta": "휴대폰 인증(10초)으로 내 포지션 진단 전체 열기",
            "cta_note": "핵심 요약은 위에 무료 · 세부 체크리스트·순서도는 인증 후 — 번호 + 인증번호 6자리면 끝",
        },
        "privacy": PRIVACY_NOTE,
        "disclaimer": DISCLAIMER,
    }


def build_result(fields: dict, market: dict | None, conn=None, events: list[dict] | None = None,
                 stat: dict | None = None) -> dict:
    """free/체크포인트를 함께 만드는 내부 결과(저장용). 호출자가 나눠 내보낸다."""
    snap = market_snapshot(fields.get("symbol") or "", market)
    risk = compute_risk(fields, snap)
    if events is None and conn is not None:
        events = related_events(conn, fields.get("symbol") or "")
    if stat is None and conn is not None:
        stat = similar_stat(conn, fields.get("symbol") or "")
    return {"fields": fields, "snap": snap, "risk": risk, "events": events or [], "stat": stat}


def checkpoints_from(fields: dict, market: dict | None, conn=None) -> dict:
    built = build_result(fields, market, conn)
    return build_checkpoints(built["fields"], built["risk"], built["snap"], built["stat"], built["events"])


def new_token() -> str:
    return secrets.token_urlsafe(18)


def store_diag(conn, token: str, fields: dict, result: dict, variant: str, source: str,
               member: bool) -> str:
    """진단 1건 저장 — 개인 식별 값 없이 익명 토큰으로만."""
    import db

    day = config.now_kst().date().isoformat()
    market_type = str(fields.get("market_type") or "futures")
    side = fields.get("side") or ("spot" if market_type == "spot" else None)
    conn.execute(
        "INSERT OR REPLACE INTO position_diags"
        " (token, day_kst, created_at, symbol, side, variant, source, member, payload)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (token, day, config.iso_kst(), fields.get("symbol"), side,
         variant[:24] if variant else None, source, 1 if member else 0,
         json.dumps({"fields": fields, "risk": result["risk"]}, ensure_ascii=False)),
    )
    conn.commit()
    db.bump_position_total(conn)
    db.purge_position_diags(conn, RETENTION_DAYS)
    return token


# ------------------------------------------------------------------ 공유 카드
def render_share_card(result: dict, out: Path) -> Path:
    """개인정보 마스킹된 공유 카드(1200×630). 숫자는 화면에 보인 계산값만."""
    from PIL import Image, ImageDraw

    import thumbnail

    position = result.get("position") or {}
    risk = result.get("risk") or {}
    img = Image.new("RGB", (thumbnail.W, thumbnail.H), thumbnail.CREAM)
    draw = ImageDraw.Draw(img)
    for x in range(0, thumbnail.W, 48):
        draw.line([(x, 0), (x, thumbnail.H)], fill="#F3EFE5", width=1)
    for y in range(0, thumbnail.H, 48):
        draw.line([(0, y), (thumbnail.W, y)], fill="#F3EFE5", width=1)
    draw.rectangle([0, 0, thumbnail.W, 10], fill=thumbnail.GOLD)

    f_logo = thumbnail._font(27)
    f_small = thumbnail._font(17)
    f_title = thumbnail._font(48)
    f_badge = thumbnail._font(22)
    f_num = thumbnail._font(40)
    f_label = thumbnail._font(18)
    f_body = thumbnail._font(21)

    thumbnail._tracked(draw, (92, 48), "CLAREDEX", f_logo, thumbnail.INK, tracking=4)
    draw.text((300, 52), "포지션 위험 숫자 · 사실만", font=f_small, fill=thumbnail.MUTED)
    draw.text((64, 118), "내 포지션 시장관점 진단", font=f_title, fill=thumbnail.INK)

    symbol = str(position.get("symbol") or "—")
    market_type = str(position.get("market_type") or "futures")
    market = str(position.get("market_label") or market_label(market_type, position.get("side")))
    exchange = str(position.get("exchange") or "")
    badge = f"{symbol} · {market}" + (f" · {exchange}" if exchange else "")
    width = draw.textlength(badge, font=f_badge)
    draw.rounded_rectangle([64, 190, 64 + width + 56, 238], radius=24, fill=thumbnail.GOLD)
    draw.text((92, 200), badge, font=f_badge, fill=thumbnail.CREAM)

    dist = risk.get("liq_distance_pct")
    eff = risk.get("effective_leverage")
    pnl = risk.get("pnl_pct")
    if market_type == "spot":
        rng = risk.get("range_pct_24h")
        pos_pct = risk.get("range_position_pct")
        rows = [
            ("평균단가 대비", f"{pnl:+.2f}%" if pnl is not None else "—"),
            ("24시간 변동폭", f"{rng:.2f}%" if rng is not None else "—"),
            ("24시간 밴드 내", f"{pos_pct:.0f}%" if pos_pct is not None else "—"),
        ]
    else:
        rows = [
            ("청산가까지", f"{abs(dist):.2f}%" if dist is not None else "—"),
            ("실효 레버리지", f"{eff:.2f}배" if eff else "—"),
            ("미실현 손익률", f"{pnl:+.2f}%" if pnl is not None else "—"),
        ]
    x = 64
    for label, value in rows:
        draw.text((x, 286), label, font=f_label, fill=thumbnail.MUTED)
        draw.text((x, 312), _clip_text(draw, value, f_num, 330), font=f_num, fill=thumbnail.INK)
        x += 360

    draw.line([(64, 412), (thumbnail.W - 64, 412)], fill=thumbnail.LINE, width=2)
    draw.text((64, 432), "차트 캡처는 분석 직후 삭제 · 계좌·UID·잔고는 저장하지 않습니다",
              font=f_body, fill=thumbnail.INK_SOFT)
    draw.text((64, 470), ("매수·매도 추천이 아닙니다. 시장 정보와 계산값만 보여드립니다."),
              font=f_small, fill=thumbnail.MUTED)
    draw.text((64, 566), "claredex.com/?utm_source=share&utm_medium=position_card&utm_campaign=position_diag",
              font=f_small, fill=thumbnail.GOLD)
    draw.text((64, 598), "claredex.com · 확인 시각 KST", font=f_small, fill=thumbnail.MUTED)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "PNG", optimize=True)
    return out


def _clip_text(draw, text: str, font, max_width: int) -> str:
    text = str(text)
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text + "…"


# ------------------------------------------------------------------ 실시간 시세(현재가 자동 채움)
# 확인 폼을 열거나 종목·거래소를 바꿀 때 현재가 칸을 채운다. 5초 캐시로 외부 API 를 두드리는 횟수를 줄이고,
# 거래소 API 가 막히면(해외 IP 403·451 등) 시장 캐시의 값으로 **환산**하고 환산임을 표시한다.
QUOTE_TTL = 5.0
_QUOTE_CACHE: dict[str, tuple[float, dict]] = {}
_QUOTE_LOCK = threading.Lock()


def _quote_http(url: str, timeout: float = 4.5) -> Any:
    import urllib.request

    request = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (compatible; ClareDEX/1.0; +https://www.claredex.com)"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — 고정 https 주소
        return json.loads(response.read().decode("utf-8"))


def _quote_upbit(symbol: str) -> dict:
    data = _quote_http(f"https://api.upbit.com/v1/ticker?markets=KRW-{symbol}")
    row = data[0]  # type: ignore[index]
    return {"price": float(row["trade_price"]), "currency": "KRW", "source": "업비트",
            "source_url": f"https://api.upbit.com/v1/ticker?markets=KRW-{symbol}"}


def _quote_bithumb(symbol: str) -> dict:
    data = _quote_http(f"https://api.bithumb.com/public/ticker/{symbol}_KRW")
    row = data["data"]  # type: ignore[index]
    return {"price": float(row["closing_price"]), "currency": "KRW", "source": "빗썸",
            "source_url": f"https://api.bithumb.com/public/ticker/{symbol}_KRW"}


def _quote_binance(symbol: str) -> dict:
    data = _quote_http(f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}USDT")
    return {"price": float(data["price"]), "currency": "USDT", "source": "Binance",  # type: ignore[index]
            "source_url": f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}USDT"}


def _quote_binance_us(symbol: str) -> dict:
    data = _quote_http(f"https://api.binance.us/api/v3/ticker/price?symbol={symbol}USDT")
    return {"price": float(data["price"]), "currency": "USDT", "source": "Binance.US",  # type: ignore[index]
            "source_url": f"https://api.binance.us/api/v3/ticker/price?symbol={symbol}USDT"}


def _quote_okx(symbol: str) -> dict:
    data = _quote_http(f"https://www.okx.com/api/v5/market/ticker?instId={symbol}-USDT")
    row = (data.get("data") or [{}])[0]  # type: ignore[union-attr]
    return {"price": float(row["last"]), "currency": "USDT", "source": "OKX",
            "source_url": f"https://www.okx.com/api/v5/market/ticker?instId={symbol}-USDT"}


def _quote_bybit(symbol: str) -> dict:
    data = _quote_http(f"https://api.bybit.com/v5/market/tickers?category=spot&symbol={symbol}USDT")
    row = ((data.get("result") or {}).get("list") or [{}])[0]  # type: ignore[union-attr]
    return {"price": float(row["lastPrice"]), "currency": "USDT", "source": "Bybit",
            "source_url": f"https://api.bybit.com/v5/market/tickers?category=spot&symbol={symbol}USDT"}


def _quote_sources(exchange: str) -> list:
    if exchange == "업비트":
        return [_quote_upbit]
    if exchange == "빗썸":
        return [_quote_bithumb]
    if exchange == "바이낸스":
        return [_quote_binance, _quote_binance_us, _quote_okx, _quote_bybit]
    if exchange == "OKX":
        return [_quote_okx, _quote_binance, _quote_bybit]
    if exchange == "바이비트":
        return [_quote_bybit, _quote_okx, _quote_binance]
    return [_quote_okx, _quote_binance, _quote_bybit]


def _market_value(market: dict | None, key: str) -> float | None:
    row = _market_row(market, key)
    value = row.get("value")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    values = (market or {}).get("values") or {}
    cached = values.get(key)
    return float(cached) if isinstance(cached, (int, float)) else None


def _quote_from_market(symbol: str, market: dict | None, prefer: str = "KRW") -> dict | None:
    """거래소 API 가 안 될 때 시장 캐시로 만드는 대체값 — 환산임을 숨기지 않는다."""
    key = {"BTC": "btc_krw", "ETH": "eth_krw"}.get(symbol)
    krw = _market_value(market, key) if key else None
    usd = _market_value(market, "btc_usd") if symbol == "BTC" else None
    fx = _market_value(market, "usdkrw")
    if prefer == "USDT":
        if usd:
            return {"price": usd, "currency": "USDT", "source": "BTC/USD 캐시", "source_url": "",
                    "converted": False}
        if krw and fx:
            return {"price": krw / fx, "currency": "USDT", "source": "업비트 원화가 ÷ USD/KRW",
                    "source_url": "", "converted": True}
    if krw:
        return {"price": krw, "currency": "KRW", "source": "업비트 캐시", "source_url": "",
                "converted": False}
    if usd:
        return {"price": usd, "currency": "USDT", "source": "BTC/USD 캐시", "source_url": "",
                "converted": False}
    if krw and fx:
        return {"price": krw / fx, "currency": "USDT", "source": "업비트 원화가 ÷ USD/KRW",
                "source_url": "", "converted": True}
    return None


def quote_price(symbol: str, exchange: str, market_type: str = "futures",
                market: dict | None = None) -> dict:
    """현재가 한 개 — 거래소 API 우선, 실패하면 시장 캐시 환산. 실패하면 ok=False(값을 만들지 않는다)."""
    symbol = normalize_symbol(symbol)
    exchange = exchange if exchange in EXCHANGES else "기타"
    market_type = market_type if market_type in MARKET_TYPES else "futures"
    base = {"ok": False, "symbol": symbol, "exchange": exchange, "market_type": market_type,
            "currency": "KRW" if exchange in KRW_EXCHANGES else "USDT"}
    if not symbol:
        return {**base, "code": "symbol_required", "message": "종목을 먼저 입력해 주세요."}
    cache_key = f"{symbol}|{exchange}|{market_type}"
    now = time.time()
    with _QUOTE_LOCK:
        hit = _QUOTE_CACHE.get(cache_key)
        if hit and now - hit[0] < QUOTE_TTL:
            return hit[1]
    errors = []
    for source in _quote_sources(exchange):
        try:
            quote = source(symbol)
            if quote.get("price") and float(quote["price"]) > 0:
                payload = {**base, "ok": True, "price": float(quote["price"]),
                           "currency": quote.get("currency") or base["currency"],
                           "source": quote.get("source") or exchange,
                           "source_url": quote.get("source_url") or "",
                           "converted": False, "as_of": config.iso_kst(),
                           "note": f"{source.__name__.replace('_quote_', '')} 실시간 시세"}
                with _QUOTE_LOCK:
                    _QUOTE_CACHE[cache_key] = (now, payload)
                return payload
        except Exception as exc:  # noqa: BLE001 — 다음 소스로 넘어간다
            errors.append(f"{source.__name__}:{type(exc).__name__}")
    fallback = _quote_from_market(symbol, market, "KRW" if exchange in KRW_EXCHANGES else "USDT")
    if fallback:
        payload = {**base, "ok": True, "price": fallback["price"],
                   "currency": fallback.get("currency") or base["currency"],
                   "source": fallback.get("source") or "시장 캐시",
                   "source_url": fallback.get("source_url") or "",
                   "converted": bool(fallback.get("converted")), "as_of": config.iso_kst(),
                   "note": "거래소 응답이 없어 시장 캐시에서 환산한 값입니다."}
        with _QUOTE_LOCK:
            _QUOTE_CACHE[cache_key] = (now, payload)
        return payload
    return {**base, "code": "quote_unavailable",
            "message": "시세를 확인하지 못했습니다. 현재가를 직접 입력해 주세요.",
            "reason": ", ".join(errors[-3:])}
