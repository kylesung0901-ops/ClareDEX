"""클레어덱스 전용 정보 카드 v1 (P1).

모든 글을 "공시가 떴습니다"에서 "숫자 해석 → 과거 기록 → 내 자산 연결 → 다음 확인 시점"으로
바꾸는 공통 스키마와 유형별 파서·등급 규칙·품질 게이트를 한 곳에 모은다.

원칙
  · 수치는 공식 원문 표에서 파싱한 값과 그 값으로 계산한 파생값(derived)만 쓴다.
  · 값을 못 구하면 필드를 비우거나 "확인 중"으로 두고, 지어내지 않는다.
  · 방향 단정(호재·악재·매수·매도·목표가) 금지. 과거 통계에는 표본·기간·산식과 고지를 붙인다.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from typing import Any, Iterable

import config

CARD_VERSION = "v1"
DISCLAIMER_SET = "v1"
HISTORY_DISCLAIMER = "과거 사례이며 미래를 예측하지 않습니다"

# 등급표(카드 스키마 뒤 등급 규칙) — 근거를 문장으로 남겨 등급이 정보가 되게 한다.
GRADE_ORDER = {"S": 0, "A": 1, "B": 2, "C": 3}

# 품질 게이트 차단 사유 8종 (스펙 §공통 스키마)
GATE_LABELS = {
    "one_line_equals_what_happened": "한 줄 결론이 사실 문장과 같음",
    "numbers_empty": "핵심 숫자 없음",
    "english_verbatim": "영어 원문 그대로",
    "banned_impact_phrase": "'영향을 줄 수 있습니다'류 상용구",
    "source_name_mismatch": "출처명 불일치",
    "raw_source_chunk": "원문 덩어리(20단어 이상)",
    "directional_claim": "방향 단정어",
    "importance_rule_violation": "등급 규칙 위반",
}

BANNED_IMPACT_RE = re.compile(
    r"영향을\s*줄\s*수\s*있(?:습니다|다|음)|영향을\s*미칠\s*수\s*있(?:습니다|다)"
    r"|수급\s*개선\s*기대|기대(?:됩니다|된다|가\s*됩니다)"
)
DIRECTIONAL_RE = re.compile(
    r"호재|악재|급등\s*기대|급락\s*기대|매수\s*(?:권유|추천|타이밍|시점)|매도\s*(?:권유|추천|타이밍|시점)"
    r"|목표가|목표\s*주가|오를\s*것|상승할\s*것|하락할\s*것|강세\s*전환|약세\s*전환|사라|진입\s*타이밍"
    r"|수익\s*보장|원금\s*보장|확실한\s*수익"
)
LATIN_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]{1,}")
CJK_RE = re.compile(r"[가-힣]")

# ---------------------------------------------------------------- 숫자·문장 도우미


def _clean(value: Any) -> str:
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    text = re.sub(r"&[a-z]+;", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _clip(text: str, limit: int = 70) -> str:
    """한 줄 결론은 40~70자 — 넘치면 단어 경계에서 줄이고 말줄임을 붙인다."""
    clean = _clean(text)
    if len(clean) <= limit:
        return clean
    cut = clean[: limit - 1]
    for sep in (" — ", " · ", ", ", " "):
        idx = cut.rfind(sep)
        if idx >= limit // 2:
            return cut[:idx].rstrip(" ,·—") + "…"
    return cut + "…"


def parse_number(value: Any) -> float | None:
    """'164,283,791,700' · '-10' · '5.0' → float. 숫자가 아니면 None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("−", "-").replace(" ", "")
    if not text or text in ("-", "–", "—", "해당없음", "미해당"):
        return None
    match = re.search(r"-?\d[\d,]*(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return None


def fmt_num(value: float | int | None, unit: str = "", digits: int | None = None) -> str:
    """숫자 표시 — 원 단위는 억/조로 줄여 읽히게 하고, 비율은 소수 2자리."""
    if value is None:
        return ""
    number = float(value)
    if unit == "KRW":       # 코인 현재가처럼 자릿수를 그대로 보여야 하는 금액
        return f"{number:,.0f}원"
    if unit == "원":
        if abs(number) >= 1e12:
            return f"{number / 1e12:,.2f}조원"
        if abs(number) >= 1e8:
            return f"{number / 1e8:,.1f}억원"
        return f"{number:,.0f}원"
    if unit == "USD":
        if abs(number) >= 1e9:
            return f"${number / 1e9:,.2f}B"
        if abs(number) >= 1e6:
            return f"${number / 1e6:,.1f}M"
        if abs(number) < 1000:
            return f"${number:,.2f}"
        return f"${number:,.0f}"
    if unit == "%":
        return f"{number:+.2f}%" if digits == "signed" else f"{number:,.2f}%"
    if unit == "주":
        return f"{number:,.0f}주"
    if unit == "개월":
        return f"{number:,.1f}개월"
    if unit in ("천명", "천건"):
        return f"{number:,.0f}{unit}"
    if digits == "signed":
        return f"{number:+,.2f}{unit}"
    if isinstance(value, int) or (digits is not None and number.is_integer()):
        return f"{number:,.0f}{unit}"
    return f"{number:,.2f}{unit}"


def pct(part: float | None, whole: float | None) -> float | None:
    if part is None or not whole:
        return None
    return part / whole * 100.0


def _months_between(start: str | None, end: str | None) -> float | None:
    try:
        a = datetime.strptime(str(start), "%Y-%m-%d")
        b = datetime.strptime(str(end), "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return round((b - a).days / 30.44, 1)


def _iso_date(text: Any) -> str | None:
    match = re.search(r"(\d{4})[.\-년]\s*(\d{1,2})[.\-월]\s*(\d{1,2})", str(text or ""))
    if not match:
        return None
    return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"


def _latin_ratio(text: str) -> float:
    tokens = [t for t in re.split(r"\s+", text or "") if t]
    if not tokens:
        return 0.0
    latin = sum(1 for t in tokens if LATIN_TOKEN_RE.fullmatch(t))
    return latin / len(tokens)


def looks_english(text: str) -> bool:
    """영어 원문을 그대로 붙여 넣은 문장인지 — 한글 없이 라틴 단어가 다수면 원문으로 본다."""
    clean = _clean(text)
    if len(clean) < 30:
        return False
    if CJK_RE.search(clean):
        # 한글이 섞여 있어도 영어 문장이 15단어 이상 이어지면 원문 덩어리다.
        return bool(re.search(r"(?:[A-Za-z][A-Za-z'’\-]*\s+){15,}", clean))
    return _latin_ratio(clean) >= 0.6


def is_raw_chunk(text: str) -> bool:
    """원문 표를 20단어 이상 그대로 이어 붙인 덩어리인지.

    한국어 표는 짧은 라벨이 쉼표·문장부호 없이 이어진다. 산문과 구분하기 위해
    단어 수 20 이상 + (쉼표·영어 비율이 높거나, 문장 종결 어미가 없음)을 함께 본다.
    """
    clean = _clean(text)
    if len(clean.split()) < 20:
        return False
    if clean.count(",") >= 3 or _latin_ratio(clean) >= 0.3:
        return True
    return not re.search(r"(습니다|입니다|했다|된다|이며|합니다|습니다\.)", clean)


# ---------------------------------------------------------------- 카드 만들기


def _numbers(items: Iterable[dict]) -> list[dict]:
    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        label = _clean(item.get("label"))
        if not label:
            continue
        unit = _clean(item.get("unit"))
        actual = parse_number(item.get("actual"))
        consensus = parse_number(item.get("consensus"))
        previous = parse_number(item.get("previous"))
        derived = _clean(item.get("derived")) or None
        source_field = _clean(item.get("source_field")) or None
        if actual is None and consensus is None and previous is None and not derived:
            continue
        entry = {
            "label": label,
            "actual": actual,
            "consensus": consensus,
            "previous": previous,
            "unit": unit,
            "derived": derived,
            "source_field": source_field,
        }
        display = item.get("display")
        entry["display"] = _clean(display) if display else fmt_num(actual, unit)
        out.append(entry)
    return out


def make_card(
    *,
    card_type: str,
    one_line: str,
    what_happened: str,
    numbers: Iterable[dict],
    context: Iterable[str] = (),
    history: dict | None = None,
    affected: Iterable[dict] = (),
    next_checkpoints: Iterable[dict] = (),
    source: dict | None = None,
    confidence: str = "확인 중",
    confidence_reason: str = "",
    importance: str = "B",
    importance_reason: str = "",
    rule_facts: dict | None = None,
    timeline: Iterable[dict] = (),
    extra: dict | None = None,
) -> dict:
    source = dict(source or {})
    card = {
        "one_line": _clip(one_line),
        "what_happened": _clean(what_happened),
        "numbers": _numbers(numbers),
        "context": [c for c in (_clean(x) for x in context) if c],
        "history": history if isinstance(history, dict) else None,
        "affected": [
            {"symbol": _clean(a.get("symbol")), "name": _clean(a.get("name")),
             "market": _clean(a.get("market")), "why": _clean(a.get("why")),
             "relation": _clean(a.get("relation")) or "직접"}
            for a in affected if isinstance(a, dict) and (a.get("symbol") or a.get("name"))
        ],
        "next_checkpoints": [
            {"when_kst": _clean(n.get("when_kst")) or None, "what": _clean(n.get("what")),
             "source_url": _clean(n.get("source_url")) or None}
            for n in next_checkpoints if isinstance(n, dict) and n.get("what")
        ],
        "source": {
            "name": _clean(source.get("name")),
            "url": _clean(source.get("url")),
            "grade": _clean(source.get("grade")) or "1차 공식",
            "published_at": _clean(source.get("published_at")) or None,
            "verified_at": _clean(source.get("verified_at")) or None,
            "latency_min": parse_number(source.get("latency_min")),
        },
        "confidence": confidence if confidence in ("확정", "일부 확인", "확인 중") else "확인 중",
        "confidence_reason": _clean(confidence_reason),
        "importance": str(importance).upper() if str(importance).upper() in GRADE_ORDER else "B",
        "importance_reason": _clean(importance_reason),
        "tier": tier_for(card_type),
        "disclaimer_set": DISCLAIMER_SET,
        "type": card_type,
        "version": CARD_VERSION,
        "rule_facts": dict(rule_facts or {}),
        "timeline": [
            {"when_kst": _clean(t.get("when_kst")), "what": _clean(t.get("what")),
             "value": t.get("value")}
            for t in timeline if isinstance(t, dict) and t.get("what")
        ],
        "generated_at": config.iso_kst(),
    }
    if extra:
        card.update({k: v for k, v in extra.items() if k not in card})
    return card


def tier_for(card_type: str) -> dict[str, list[str]]:
    """무료·회원·Pro 노출 필드(P2 게이팅의 기준). P1 은 값을 저장만 하고 잠그지 않는다."""
    base = ["one_line", "what_happened", "source", "confidence", "importance"]
    free = base + ["numbers:first", "next_checkpoints:first", "affected"]
    member = base + ["numbers", "context", "history", "next_checkpoints", "recap"]
    pro = member + ["history_expanded", "watchlist_alerts", "download"]
    if card_type.startswith("coin"):
        free = base + ["numbers:first", "numbers:second", "affected"]
    return {"free": free, "member": member, "pro": pro}


# ---------------------------------------------------------------- 품질 게이트


def _card_texts(card: dict) -> list[str]:
    """카드에서 사람이 읽는 문장만 모은다.

    정보 카드 스키마는 두 모양이 섞여 있다 — 초기 카드는 numbers/next_checkpoints 가 목록,
    v1 카드는 {"items": [...]} 로 감싼다. 어느 쪽이 와도 품질 게이트가 죽지 않게 펴서 읽는다.
    """
    def rows(value) -> list:
        if isinstance(value, dict):
            value = value.get("items") or []
        return value if isinstance(value, list) else []

    texts = [str(card.get("one_line") or ""), str(card.get("what_happened") or "")]
    for num in rows(card.get("numbers")):
        if not isinstance(num, dict):
            texts.append(str(num or ""))
            continue
        texts.append(str(num.get("label") or ""))
        texts.append(str(num.get("derived") or ""))
        texts.append(str(num.get("display") or ""))
    texts.extend(str(c) for c in rows(card.get("context")))
    for item in rows(card.get("affected")):
        if not isinstance(item, dict):
            texts.append(str(item or ""))
            continue
        texts.append(str(item.get("name") or ""))
        texts.append(str(item.get("why") or ""))
    for item in rows(card.get("next_checkpoints")):
        if not isinstance(item, dict):
            texts.append(str(item or ""))
            continue
        texts.append(str(item.get("what") or ""))
    history = card.get("history")
    if isinstance(history, dict):
        texts.append(str(history.get("basis") or ""))
    return [t for t in texts if t]


def source_mismatch(card: dict, post: dict | None = None) -> bool:
    """카드 출처명과 글 출처명이 다르거나, 본문이 다른 기관을 가리키면 불일치."""
    post = post or {}
    name = str((card.get("source") or {}).get("name") or "")
    post_name = str(post.get("source_name") or "")
    if name and post_name:
        def norm(v: str) -> str:
            return re.sub(r"[\s·()\[\]{}.,-]", "", v).lower()
        if norm(name) != norm(post_name) and norm(name) not in norm(post_name) \
                and norm(post_name) not in norm(name):
            return True
    joined = " ".join(_card_texts(card))
    names = (name + " " + post_name).lower()
    if ("sec" in names or "edgar" in names or "증권거래위원회" in names) and (
            "연준" in joined and "fomc" not in joined.lower()):
        return True
    if ("dart" in names or "금감원" in names) and ("sec " in joined.lower() or "연준" in joined):
        return True
    return False


def grade_violation(card: dict) -> str | None:
    """카드에 적힌 등급이 규칙이 낸 등급보다 높으면 위반. 이유가 비어도 위반."""
    level = str(card.get("importance") or "").upper()
    if level not in GRADE_ORDER:
        return "등급이 S/A/B/C 가 아닙니다."
    if not str(card.get("importance_reason") or "").strip():
        return "등급 근거(importance_reason)가 비었습니다."
    facts = card.get("rule_facts") or {}
    expected = str(facts.get("expected") or "").upper()
    if expected in GRADE_ORDER and GRADE_ORDER[level] < GRADE_ORDER[expected]:
        return f"규칙 등급은 {expected}인데 {level}로 올렸습니다."
    if facts.get("correction_no_change") and level != "C":
        return "금액·일정 변화가 없는 [기재정정]은 C 여야 합니다."
    return None


def gate(card: dict | None, post: dict | None = None) -> list[dict]:
    """발행 차단 조건 8종을 검사해 위반 목록을 돌려준다(비어 있으면 통과)."""
    violations: list[dict] = []
    if not isinstance(card, dict):
        return [{"code": "numbers_empty", "label": GATE_LABELS["numbers_empty"],
                 "detail": "정보 카드가 없습니다."}]

    def add(code: str, detail: str = "") -> None:
        if not any(v["code"] == code for v in violations):
            violations.append({"code": code, "label": GATE_LABELS[code], "detail": detail})

    one_line = _clean(card.get("one_line"))
    what = _clean(card.get("what_happened"))
    if not one_line or one_line == what:
        add("one_line_equals_what_happened", "한 줄 결론이 사실 문장과 같거나 비었습니다.")

    numbers = card.get("numbers") or []
    card_type = str(card.get("type") or "")
    needs_numbers = not card_type.startswith("fng") and card_type != "macro-pre"
    if needs_numbers and not numbers:
        add("numbers_empty", "원문에서 파싱한 숫자가 없습니다.")

    texts = _card_texts(card)
    if any(looks_english(t) for t in texts):
        add("english_verbatim", "영어 원문이 번역 없이 들어갔습니다.")
    if any(BANNED_IMPACT_RE.search(t) for t in texts):
        add("banned_impact_phrase", "'영향을 줄 수 있습니다'류 문장이 남아 있습니다.")
    if source_mismatch(card, post):
        add("source_name_mismatch", "카드 출처와 글 출처가 다릅니다.")
    if any(is_raw_chunk(t) for t in texts):
        add("raw_source_chunk", "원문 표를 20단어 이상 이어 붙였습니다.")
    if any(DIRECTIONAL_RE.search(t) for t in texts):
        add("directional_claim", "호재·악재·매수·매도 같은 방향 단정 표현이 있습니다.")
    why = grade_violation(card)
    if why:
        add("importance_rule_violation", why)
    return violations


def passes(card: dict | None, post: dict | None = None) -> bool:
    return not gate(card, post)


# ---------------------------------------------------------------- 등급 규칙

def _grade(level: str, reason: str, facts: dict | None = None) -> tuple[str, str, dict]:
    facts = dict(facts or {})
    facts["expected"] = level
    return level, reason, facts


def grade_dart(card_type: str, facts: dict) -> tuple[str, str, dict]:
    """DART 5유형 등급 — 원문에서 계산한 비율로만 올린다(시총 미확정은 보수적으로)."""
    corrected = bool(facts.get("correction"))
    if corrected and not facts.get("corrected_values_changed"):
        return _grade("C", "금액·일정이 바뀌지 않은 [기재정정]이라 참고 등급입니다.",
                      {**facts, "correction_no_change": True})

    if card_type == "dart-manage":
        if facts.get("confirmed_stop"):
            return _grade("S", "거래정지·상장폐지·관리종목 지정이 확정된 공시입니다.")
        if facts.get("spac_warning"):
            return _grade("C", "스팩 관리종목 지정 '우려' 예고로, 지정이 확정되지 않았습니다.")
        return _grade("A", "관리종목·거래정지 관련 안내이지만 지정이 확정되지 않았습니다.")

    if card_type == "dart-supply":
        ratio = facts.get("revenue_pct")
        if ratio is None:
            return _grade("B", "매출액 대비 비율을 원문에서 확인하지 못해 일반 등급으로 둡니다.")
        if ratio >= 50:
            return _grade("S", f"계약금액이 최근 매출액의 {ratio:.2f}%로 50% 이상입니다.")
        if ratio >= 10:
            return _grade("A", f"계약금액이 최근 매출액의 {ratio:.2f}%로 10~50% 구간입니다.")
        return _grade("B", f"계약금액이 최근 매출액의 {ratio:.2f}%로 10% 미만입니다.")

    if card_type in ("dart-rights", "dart-cb"):
        dilution = facts.get("dilution_pct")
        cap_ratio = facts.get("market_cap_pct")
        if cap_ratio is not None and cap_ratio >= 10:
            return _grade("S", f"발행 규모가 시가총액의 {cap_ratio:.2f}%입니다.")
        if dilution is not None and dilution >= 10:
            note = ("시가총액 대비 비율은 라이선스 미확정으로 계산하지 않았습니다. "
                    f"희석률 {dilution:.2f}% 기준으로 주요 등급입니다.")
            return _grade("A", note)
        if dilution is not None:
            return _grade("B", f"희석률 {dilution:.2f}%로 10% 미만입니다.")
        return _grade("B", "희석률을 원문에서 계산하지 못했습니다.")

    if card_type == "dart-buyback":
        cap_ratio = facts.get("market_cap_pct")
        if cap_ratio is not None and cap_ratio >= 1:
            return _grade("A", f"자사주 규모가 시가총액의 {cap_ratio:.2f}%입니다.")
        if facts.get("large_cap"):
            return _grade("A", "대형주 주요사항(자사주 취득·소각·처분)입니다.")
        return _grade("B", "자사주 취득·소각·처분 결정입니다. 시가총액 대비 비율을 확인하지 못해 일반 등급으로 둡니다.")

    return _grade("B", "그 밖의 주요사항 공시입니다.")


def grade_sec(form: str, items: list[str], facts: dict | None = None) -> tuple[str, str, dict]:
    facts = dict(facts or {})
    if form == "8-K" and "2.02" in items:
        return _grade("S", "8-K 2.02(실적) 공시로, 실적 수치가 직접 담깁니다.")
    if form in ("10-Q", "10-K"):
        return _grade("A", f"{form} 정기 보고서로 분기·연간 실적과 재무 상태를 담습니다.")
    major = {"1.01", "2.01", "2.03", "3.01", "4.02", "5.01", "5.02"}
    if form == "8-K" and any(code in major for code in items):
        return _grade("A", "8-K 주요 항목(계약·자금조달·지배구조·회계) 공시입니다.")
    principal = facts.get("principal")
    if principal and principal >= 1e9:
        return _grade("A", f"발행·거래 규모가 {fmt_num(principal, 'USD')}로 10억 달러 이상입니다.")
    return _grade("B", "정기·수시 공시 중 시장 전체에 미치는 범위가 좁습니다.")


def grade_exchange(kind: str, facts: dict | None = None) -> tuple[str, str, dict]:
    facts = dict(facts or {})
    if kind in ("listing", "delisting"):
        label = "신규 상장" if kind == "listing" else "거래지원 종료(상장폐지)"
        return _grade("S", f"거래소 {label} 공지로 거래 가능 여부가 바뀝니다.")
    if kind == "deposit_withdrawal" and facts.get("all_deposits_stopped"):
        return _grade("S", "주요 코인의 입출금이 전면 중단되는 공지입니다.")
    if kind in ("deposit_withdrawal", "network_upgrade", "maintenance", "trading_warning"):
        return _grade("A", "입출금·거래 일정이 바뀌는 거래소 공지입니다.")
    return _grade("B", "그 밖의 거래소 공지입니다.")


def grade_coin(kind: str, observed: float | None, facts: dict | None = None) -> tuple[str, str, dict]:
    facts = dict(facts or {})
    if kind == "price" and observed is not None:
        size = abs(observed)
        if size >= 7:
            return _grade("S", f"BTC 일중 변동이 {observed:+.2f}%로 ±7% 이상입니다.")
        if size >= 3:
            return _grade("A", f"BTC 일중 변동이 {observed:+.2f}%로 ±3~7% 구간입니다.")
        return _grade("B", "일중 변동이 ±3% 미만입니다.")
    if kind == "funding":
        rate = abs(float(facts.get("funding_pct") or 0))
        if rate >= 0.1:
            return _grade("A", f"펀딩비가 {facts.get('funding_pct'):+.4f}%로 극단값입니다.")
        return _grade("B", "펀딩비가 통상 범위입니다.")
    if kind == "fng":
        value = float(facts.get("fng") or 50)
        if value <= 10 or value >= 90:
            return _grade("A", f"공포탐욕지수 {value:.0f}로 극단 구간에 들어갔습니다.")
        return _grade("B", "공포탐욕지수가 중간 구간입니다.")
    return _grade("B", "그 밖의 시장 지표입니다.")


def grade_macro(event: dict | None, facts: dict | None = None) -> tuple[str, str, dict]:
    facts = dict(facts or {})
    event = event or {}
    title = str(event.get("title") or "") + " " + str(event.get("id") or "")
    if any(k in title for k in ("FOMC", "기준금리", "고용보고서", "CPI", "소비자물가")):
        return _grade("S", "CPI·고용·FOMC·기준금리 결과는 시장 전체 가격에 닿는 S 일정입니다.")
    return _grade("A", "공식 지표 발표 결과입니다.")


# ---------------------------------------------------------------- 중복 키

def dedupe_key(corp_code: str | None, report_type: str | None, rcept_dt: str | None,
               amount: float | None) -> str | None:
    """회사·공시 유형·접수일·핵심 금액이 같으면 같은 공시로 본다."""
    report_type = _clean(report_type)
    rcept_dt = _clean(rcept_dt)
    if not report_type or not rcept_dt:
        return None
    corp = _clean(corp_code) or "unknown"
    money = "" if amount is None else f"{int(round(amount))}"
    return f"dart:{corp}:{report_type}:{rcept_dt}:{money}"


# ---------------------------------------------------------------- DART 파서

DART_TYPE_LABELS = {
    "dart-supply": "단일판매·공급계약",
    "dart-rights": "유상증자",
    "dart-cb": "전환사채·신주인수권부사채",
    "dart-buyback": "자사주 취득·처분·소각",
    "dart-manage": "관리종목·거래정지·불성실공시",
}


def dart_type(report_nm: str) -> str | None:
    text = _clean(report_nm)
    if any(k in text for k in ("관리종목", "거래정지", "불성실공시", "상장폐지", "매매거래정지")):
        return "dart-manage"
    if any(k in text for k in ("단일판매", "공급계약")):
        return "dart-supply"
    if "유상증자" in text:
        return "dart-rights"
    if any(k in text for k in ("전환사채", "신주인수권부사채", "교환사채")):
        return "dart-cb"
    if any(k in text for k in ("자기주식", "주식소각", "주식 소각")):
        return "dart-buyback"
    return None


def _plausible(value: Any, lo: float = 0.0, hi: float = 1e15) -> float | None:
    """원문 표에서 읽은 숫자가 말이 되는 범위인지 확인한다(아니면 없는 값으로 본다).

    잘못된 칸을 읽어 '매출 대비 630만 %' 같은 값이 카드에 실리는 일을 막는다.
    """
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if lo <= number <= hi else None


def _last_number(text: str, labels: Iterable[str]) -> float | None:
    for label in labels:
        matches = list(re.finditer(re.escape(label) + r"[^\d\-]{0,24}(-?\d[\d,]*(?:\.\d+)?)", text))
        if matches:
            return parse_number(matches[-1].group(1))
    return None


def _first_number(text: str, labels: Iterable[str]) -> float | None:
    for label in labels:
        match = re.search(re.escape(label) + r"[^\d\-]{0,24}(-?\d[\d,]*(?:\.\d+)?)", text)
        if match:
            return parse_number(match.group(1))
    return None


def _date_after(text: str, label: str) -> str | None:
    match = re.search(re.escape(label) + r"[^\d]{0,12}(\d{4})[.\-년]\s*(\d{1,2})[.\-월]\s*(\d{1,2})", text)
    if not match:
        return None
    return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"


def _correction_values(text: str) -> tuple[float | None, float | None, bool]:
    """[기재정정] '정정항목 정정전 정정후' 표에서 계약금액 전·후를 꺼낸다."""
    match = re.search(r"확정 계약금액\s+([\d,]+)\s+([\d,]+)", text)
    if not match:
        match = re.search(r"계약금액\s+([\d,]+)\s+([\d,]+)", text)
    if not match:
        return None, None, False
    before, after = parse_number(match.group(1)), parse_number(match.group(2))
    changed = before is not None and after is not None and abs(before - after) >= 1
    return before, after, changed


def parse_dart(report_nm: str, text: str, row: dict | None = None) -> dict:
    """DART 공시 원문(표가 펴진 텍스트) → 유형별 사실·숫자."""
    report_nm = _clean(report_nm)
    body = _clean(text)
    row = row or {}
    kind = dart_type(report_nm)
    facts: dict[str, Any] = {"type": kind, "report_nm": report_nm}
    if not body:
        facts["parsed"] = False
        return facts
    facts["parsed"] = True
    correction = "[기재정정]" in report_nm or "정정신고" in body[:200] or "정정사항" in body
    facts["correction"] = correction

    if kind == "dart-supply":
        before, after, changed = _correction_values(body)
        facts["corrected_before"], facts["corrected_after"] = before, after
        facts["corrected_values_changed"] = changed
        amount = _last_number(body, ("계약금액 총액(원)", "확정 계약금액", "계약금액(원)",
                                     "계약금액"))
        # '최근 매출액(원)'은 계약상대방 표에도 나온다 — "계약금액 총액(원)" 뒤, "계약상대방" 앞의
        # 회사 표 값을 쓴다(정정 전·후 표에는 이 칸이 없다).
        # 표기 변형(공백 없음·'계약금액(원)')도 같은 칸으로 읽는다. 2026-12-05 백필 측정에서
        # "최근매출액은 2025년 말..."을 매출액으로 읽어 매출 대비 630만 %가 나온 사례를 막는다.
        revenue = None
        anchor = max(body.rfind("계약금액 총액(원)"), body.rfind("확정 계약금액"),
                     body.rfind("계약금액(원)"))
        if anchor >= 0:
            match = re.search(r"최근\s*매출액\(원\)[^\d\-]{0,24}(-?[\d,]*(?:\.\d+)?)", body[anchor:])
            if match:
                revenue = parse_number(match.group(1))
        if revenue is None:
            revenue = _last_number(body, ("최근 매출액(원)", "최근매출액(원)"))
        amount = _plausible(amount, 1, 1e15)
        revenue = _plausible(revenue, 1, 1e15)
        pct_source = _last_number(body, ("매출액 대비(%)", "매출액대비(%)"))
        ratio_calc = round(pct(amount, revenue), 2) if pct(amount, revenue) is not None else None
        # 말이 되지 않는 비율은 버린다 — 원문 표기(0~5,000%)가 있으면 그 값을 쓴다.
        if pct_source is not None and not (0 < pct_source <= 5000):
            pct_source = None
        if ratio_calc is not None and not (0 < ratio_calc <= 5000):
            ratio_calc = None
        ratio = ratio_calc if ratio_calc is not None else pct_source
        facts.update({
            "amount": amount, "revenue": revenue,
            "revenue_pct_source": pct_source, "revenue_pct": ratio,
            "start": _date_after(body, "계약기간 시작일"),
            "end": _date_after(body, "계약기간 종료일") or _date_after(body, "종료일"),
            "conditional": "조건부 계약여부 미해당" not in body and "조건부 계약여부 해당" in body,
            "period_months": _months_between(_date_after(body, "계약기간 시작일"),
                                            _date_after(body, "계약기간 종료일") or _date_after(body, "종료일")),
        })
        partner = re.search(r"계약상대방\s+([^\s].*?)\s+-\s+최근 매출액", body)
        facts["counterparty"] = _clean(partner.group(1)) if partner else None
        facts["contract_name"] = _contract_name(body)
    elif kind == "dart-rights":
        new_shares = _plausible(_first_number(body, ("신주의 종류와 수 보통주식 (주)", "신주의 종류와 수")), 1, 1e11)
        pre_shares = _plausible(_first_number(body, ("증자전 발행주식총수 (주) 보통주식 (주)", "증자전 발행주식총수")), 1, 1e12)
        issue_price = _plausible(_first_number(body, ("신주 발행가액 보통주식 (원)", "신주 발행가액")), 1, 1e7)
        base_price = _plausible(_first_number(body, ("7. 기준주가 보통주식 (원)", "기준주가 보통주식 (원)")), 1, 1e7)
        discount = _first_number(body, ("기준주가에 대한 할인율 또는 할증율 (%)", "할인율 또는 할증률 (%)"))
        purpose = _first_number(body, ("운영자금 (원)", "시설자금 (원)"))
        dilution = _plausible(
            round(new_shares / pre_shares * 100, 2) if new_shares and pre_shares else None,
            0.01, 1000)
        facts.update({
            "new_shares": new_shares, "pre_shares": pre_shares, "issue_price": issue_price,
            "base_price": base_price, "discount_pct": discount, "purpose_amount": purpose,
            "dilution_pct": dilution,
            "payment_date": _date_after(body, "납입일"),
            "listing_date": _date_after(body, "신주의 상장 예정일"),
            "method": _clean(re.search(r"5\. 증자방식\s+(\S+)", body).group(1)) if re.search(r"5\. 증자방식\s+(\S+)", body) else None,
        })
    elif kind == "dart-cb":
        amount = _plausible(_first_number(body, ("사채의 권면(전자등록)총액 (원)", "사채의 권면총액 (원)", "권면총액")), 1, 1e14)
        coupon = _first_number(body, ("표면이자율 (%)",))
        maturity_rate = _first_number(body, ("만기이자율 (%)",))
        conv_price = _plausible(_first_number(body, ("전환가액 (원/주)", "전환가액")), 1, 1e7)
        conv_shares = _plausible(_first_number(body, ("주식수",)), 1, 1e11)
        ratio = _plausible(_first_number(body, ("주식총수 대비 비율(%)", "주식총수 대비 비율")), 0.01, 1000)
        floor = _plausible(_first_number(body, ("최저 조정가액 (원)", "최저 조정가액")), 1, 1e7)
        facts.update({
            "amount": amount, "coupon_pct": coupon, "maturity_rate_pct": maturity_rate,
            "maturity_date": _date_after(body, "사채만기일"),
            "conversion_price": conv_price, "conversion_shares": conv_shares,
            "dilution_pct": ratio,
            "conversion_start": _date_after(body, "전환청구기간 시작일"),
            "refixing_floor": floor,
            "floor_ratio": round(floor / conv_price * 100, 1) if floor and conv_price else None,
            "purpose_amount": _first_number(body, ("운영자금 (원)", "시설자금 (원)")),
        })
    elif kind == "dart-buyback":
        shares = _plausible(_first_number(body, ("처분예정주식(주) 보통주식", "취득예정주식(주) 보통주식",
                                              "소각예정주식(주) 보통주식", "처분예정주식", "취득예정주식")), 1, 1e11)
        price = _plausible(_first_number(body, ("처분 대상 주식가격(원) 보통주식", "취득예정가격(원)",
                                               "처분 대상 주식가격", "주당")), 1, 1e7)
        amount = _first_number(body, ("처분예정금액(원) 보통주식", "취득예정금액(원)",
                                      "처분예정금액", "계약금액(원)"))
        if amount is None:
            amount = _last_number(body, ("계약금액(원)",))
        amount = _plausible(amount, 1, 1e14)
        held_match = re.search(
            r"배당가?능(?:이익 범위 내)?\s*취득\(주\)\s*보통주식\s*([\d,]+)\s*비율\(%\)\s*([\d.]+)", body)
        held_shares = parse_number(held_match.group(1)) if held_match else None
        held_ratio = parse_number(held_match.group(2)) if held_match else None
        facts.update({
            "shares": shares, "price": price, "amount": amount,
            "held_shares": held_shares, "held_ratio": held_ratio,
            "start": _date_after(body, "처분예정기간 시작일") or _date_after(body, "취득예정기간 시작일"),
            "end": _date_after(body, "종료일"),
            "purpose": _purpose_line(body),
            "action": "소각" if "소각" in report_nm else ("처분" if "처분" in report_nm else "취득"),
        })
        if amount is None and shares and price:
            facts["amount"] = shares * price
            facts["amount_derived"] = True
    else:  # 관리종목·거래정지·불성실공시
        facts.update({
            "reason": _reason_line(body),
            "deadline": _date_after(body, "제출기한") or _date_after(body, "지정일(예정)"),
            "stop_date": _date_after(body, "관리종목 지정일(예정)") or _date_after(body, "지정일"),
            "penalty": _first_number(body, ("부과벌점", "누계벌점")),
            "decision_deadline": _date_after(body, "결정시한"),
            "confirmed_stop": "매매거래정지" in report_nm or "상장폐지" in report_nm,
            "spac_warning": "스팩" in report_nm or "기업인수목적" in body,
        })
    return facts


def _fallback_numbers(body: str) -> list[dict]:
    """유형 판별이 어려운 공시라도 원문에 있는 금액·비율은 버리지 않는다(지어내지 않음)."""
    out: list[dict] = []
    amounts = re.findall(r"(?<![\d,])(\d{1,3}(?:,\d{3}){2,})(?![\d,])", body)
    for value in amounts[:2]:
        out.append({"label": "원문 금액", "actual": parse_number(value), "unit": "원",
                    "source_field": "원문 표"})
    percents = re.findall(r"(\d+(?:\.\d+)?)\s*%", body)
    if percents and len(out) < 2:
        out.append({"label": "원문 비율", "actual": parse_number(percents[-1]), "unit": "%",
                    "source_field": "원문 표"})
    return out


def _contract_name(body: str) -> str | None:
    match = re.search(r"판매ㆍ공급계약 내용\s+(.+?)\s+2\. 계약내역", body)
    return _clean(match.group(1)) if match else None


def _purpose_line(body: str) -> str | None:
    match = re.search(r"(처분목적|취득목적|소각목적)\s+(.+?)\s+\d+\.", body)
    return _clean(match.group(2)) if match else None


def _reason_line(body: str) -> str | None:
    for pattern in (r"동사는\s+(.+?)(?:\.|1\.)", r"불성실공시 유형\s+(.+?)\s+원공시일",
                    r"사유\s+(.+?)\s+(?:2\.|지정)"):
        match = re.search(pattern, body)
        if match:
            return _clean(match.group(1))[:160]
    return None


def dart_card(row: dict, text: str, verified_at: str, *,
              same_type_12m: int | None = None,
              market_cap_pct: float | None = None) -> tuple[dict, str, str]:
    """DART 공시 1건 → 카드. (card, importance, dedupe_key) 를 돌려준다."""
    corp = _clean(row.get("corp_name"))
    report = _clean(row.get("report_nm"))
    published = row.get("published_kst")
    published_iso = config.iso_kst(published) if isinstance(published, datetime) else _clean(published) or None
    facts = parse_dart(report, text, row)
    kind = facts.get("type")
    entry = None
    if kind == "dart-supply":
        amount = facts.get("amount")
        revenue = facts.get("revenue")
        ratio = facts.get("revenue_pct")
        pct_src = facts.get("revenue_pct_source")
        amount_txt = fmt_num(amount, "원")
        one_line = (f"{corp}, {facts.get('contract_name') or '공급계약'} "
                    + (f"{amount_txt} 확정" if amount_txt else "계약 내용 확인")
                    + (f" (최근 매출액 대비 {ratio:.2f}%)" if ratio is not None else ""))
        if facts.get("conditional"):
            one_line += " · 조건부 계약"
        what = (f"{corp}의 {report} 공시에서 "
                + (f"계약금액 {amount_txt}" if amount_txt else "계약금액 확인 중")
                + (f", 최근 매출액 {fmt_num(revenue, '원')}" if revenue else "")
                + "을 원문 표에 적었습니다.")
        numbers = [
            {"label": "계약금액", "actual": amount, "unit": "원",
             "derived": (f"최근 매출액 대비 {ratio:.2f}%" if ratio is not None else None),
             "source_field": "계약금액 총액(원)"},
            {"label": "최근 매출액", "actual": revenue, "unit": "원",
             "derived": (f"원문 표기 {pct_src:.2f}% · 재계산 {ratio:.2f}%" if (pct_src is not None and ratio is not None) else None),
             "source_field": "최근 매출액(원)"},
            {"label": "계약기간", "actual": facts.get("period_months"), "unit": "개월",
             "derived": f"{facts.get('start') or '미확인'}~{facts.get('end') or '미확인'}",
             "source_field": "계약기간 시작일·종료일"},
        ]
        context = []
        if ratio is not None and abs(ratio - (pct_src or ratio)) <= 0.2:
            context.append(f"원문 '매출액 대비' 칸 {pct_src:.2f}%와 재계산 {ratio:.2f}%가 일치합니다.")
        elif ratio is not None:
            context.append(f"원문 표기와 재계산 값이 다릅니다(표 {pct_src}, 재계산 {ratio:.2f}%).")
        if same_type_12m:
            context.append(f"이 회사 최근 12개월 공급계약 공시 {same_type_12m}건 중 한 건입니다.")
        if facts.get("corrected_before") and facts.get("corrected_values_changed"):
            context.append(f"[기재정정] 계약금액이 {fmt_num(facts['corrected_before'], '원')}에서 "
                           f"{fmt_num(facts['corrected_after'], '원')}로 바뀌었습니다.")
        affected = [{"symbol": corp, "name": corp, "market": "국내주식", "why": "공시 당사자", "relation": "직접"}]
        checkpoints = [
            {"when_kst": facts.get("end"), "what": "계약 종료일 — 매출 인식 시점 확인"},
            {"when_kst": None, "what": "다음 분기보고서 매출 반영 여부", "source_url": "https://dart.fss.or.kr"},
        ]
        rule_facts = {"revenue_pct": ratio, "correction": facts.get("correction"),
                      "corrected_values_changed": facts.get("corrected_values_changed")}
    elif kind == "dart-rights":
        new_shares = facts.get("new_shares")
        dilution = facts.get("dilution_pct")
        one_line = (f"{corp}, 신주 {fmt_num(new_shares, '주')} 발행 "
                    f"(기존 주식 대비 희석 {dilution:.2f}%)" if dilution is not None
                    else f"{corp}, 유상증자 결정 — 신주 수·희석률 일부 확인")
        what = (f"{corp}의 {report}에서 신주 {fmt_num(new_shares, '주')}, 발행가 "
                f"{fmt_num(facts.get('issue_price'), '원')}으로 적었습니다.")
        numbers = [
            {"label": "신주 발행 수", "actual": new_shares, "unit": "주",
             "derived": (f"기존 {fmt_num(facts.get('pre_shares'), '주')} 대비 희석 {dilution:.2f}%" if dilution is not None else None),
             "source_field": "신주의 종류와 수"},
            {"label": "발행가액", "actual": facts.get("issue_price"), "unit": "원",
             "derived": (f"기준주가 {fmt_num(facts.get('base_price'), '원')} 대비 {facts.get('discount_pct'):+.1f}%"
                         if facts.get("base_price") and facts.get("discount_pct") is not None else None),
             "source_field": "신주 발행가액"},
            {"label": "자금 용도", "actual": facts.get("purpose_amount"), "unit": "원",
             "derived": "운영자금" if "운영자금" in text else "시설자금" if "시설자금" in text else None,
             "source_field": "자금조달의 목적"},
        ]
        context = [f"증자 전 발행주식 {fmt_num(facts.get('pre_shares'), '주')} → 신주 {fmt_num(new_shares, '주')}."]
        if facts.get("payment_date"):
            context.append(f"납입일 {facts['payment_date']} · 상장 예정일 {facts.get('listing_date') or '미확인'}.")
        checkpoints = [{"when_kst": facts.get("payment_date"), "what": "납입일 — 실제 납입 여부 확인"},
                       {"when_kst": facts.get("listing_date"), "what": "신주 상장 예정일 — 유통 물량 반영"}]
        affected = [{"symbol": corp, "name": corp, "market": "국내주식", "why": "신주 발행 당사자", "relation": "직접"}]
        rule_facts = {"dilution_pct": dilution, "market_cap_pct": market_cap_pct}
    elif kind == "dart-cb":
        amount = facts.get("amount")
        dilution = facts.get("dilution_pct")
        amount_txt = fmt_num(amount, "원")
        one_line = (f"{corp}, " + (f"{amount_txt} " if amount_txt else "") + "전환사채 "
                    f"(전환 시 희석 {dilution:.2f}%, 전환가 {fmt_num(facts.get('conversion_price'), '원')})"
                    if dilution is not None else
                    (f"{corp}, " + (f"{amount_txt} " if amount_txt else "") + "전환사채 발행 결정"))
        what = (f"{corp}의 {report}에서 "
                + (f"권면총액 {amount_txt}, " if amount_txt else "")
                + f"전환가액 {fmt_num(facts.get('conversion_price'), '원') or '확인 중'}으로 적었습니다.")
        numbers = [
            {"label": "발행액", "actual": amount, "unit": "원",
             "derived": (f"전환 시 {fmt_num(facts.get('conversion_shares'), '주')} 발행" if facts.get("conversion_shares") else None),
             "source_field": "사채의 권면(전자등록)총액"},
            {"label": "전환가액", "actual": facts.get("conversion_price"), "unit": "원",
             "derived": (f"리픽싱 하한 {fmt_num(facts.get('refixing_floor'), '원')}"
                         f"(최초 전환가의 {facts.get('floor_ratio')}%)"
                         if facts.get("refixing_floor") and facts.get("floor_ratio") else None),
             "source_field": "전환가액"},
            {"label": "희석률", "actual": dilution, "unit": "%",
             "derived": (f"표면이자 {facts.get('coupon_pct'):.2f}% · 만기이자 {facts.get('maturity_rate_pct'):.2f}%"
                         if facts.get("coupon_pct") is not None and facts.get("maturity_rate_pct") is not None else None),
             "source_field": "주식총수 대비 비율(%)"},
        ]
        context = []
        if facts.get("maturity_date"):
            context.append(f"만기일 {facts['maturity_date']} · 전환청구 시작 {facts.get('conversion_start') or '미확인'}.")
        if facts.get("refixing_floor"):
            context.append(f"시가 하락 시 전환가액을 최저 {fmt_num(facts['refixing_floor'], '원')}까지 낮출 수 있습니다.")
        checkpoints = [{"when_kst": facts.get("conversion_start"), "what": "전환청구 시작일 — 잠재 물량 확인"},
                       {"when_kst": facts.get("maturity_date"), "what": "만기일 — 상환·전환 결과"}]
        affected = [{"symbol": corp, "name": corp, "market": "국내주식", "why": "전환사채 발행사", "relation": "직접"}]
        rule_facts = {"dilution_pct": dilution, "market_cap_pct": market_cap_pct}
    elif kind == "dart-buyback":
        action = facts.get("action")
        amount = facts.get("amount")
        shares_txt = fmt_num(facts.get("shares"), "주")
        amount_txt = fmt_num(amount, "원")
        one_line = (f"{corp}, 자기주식 {action}"
                    + (f" {shares_txt}" if shares_txt else "")
                    + (f" ({amount_txt})" if amount_txt else ""))
        what = (f"{corp}의 {report}에서 자기주식 {action}"
                + (f" {shares_txt}" if shares_txt else "")
                + (f", 금액 {amount_txt}" if amount_txt else "")
                + "을 원문에서 확인했습니다.")
        held_part = None
        if facts.get("held_shares") and facts.get("held_ratio") and facts.get("shares"):
            share_of_held = facts["shares"] / facts["held_shares"] * 100
            held_part = (f"보유 자사주 {fmt_num(facts['held_shares'], '주')}({facts['held_ratio']}%) 중 "
                         f"{share_of_held:.2f}%")
        numbers = [
            {"label": f"자사주 {action} 수량", "actual": facts.get("shares"), "unit": "주",
             "derived": held_part, "source_field": "처분(취득)예정주식"},
            {"label": f"{action} 금액", "actual": amount, "unit": "원",
             "derived": (f"주당 {fmt_num(facts.get('price'), '원')}" if facts.get("price") else None),
             "source_field": "처분(취득)예정금액"},
            {"label": f"{action} 기간", "actual": None,
             "derived": f"{facts.get('start') or '미확인'}~{facts.get('end') or '미확인'}",
             "source_field": "처분(취득)예정기간"},
        ]
        context = [f"목적: {facts.get('purpose')}."] if facts.get("purpose") else []
        checkpoints = [{"when_kst": facts.get("end"), "what": f"{action} 종료일 — 실제 실행 수량 확인"}]
        affected = [{"symbol": corp, "name": corp, "market": "국내주식", "why": "자사주 공시 당사자", "relation": "직접"}]
        rule_facts = {"market_cap_pct": market_cap_pct}
    else:
        reason = facts.get("reason") or report
        stop_date = facts.get("stop_date") or facts.get("deadline")
        if "관리종목" in report:
            one_line = (f"{corp}, 관리종목 지정 우려 예고"
                        + (f" — {stop_date} 지정 예정" if stop_date else ""))
        elif "불성실" in report:
            one_line = (f"{corp}, 불성실공시법인 지정 예고"
                        + (f" — 부과벌점 {facts.get('penalty'):.1f}점" if facts.get("penalty") is not None else ""))
        elif "거래정지" in report:
            one_line = f"{corp}, 주권 매매거래정지 — {report[:24]}"
        else:
            one_line = f"{corp}, {report}"
        what = f"{corp}의 {report} 공시입니다. 원문 사유: {reason[:120]}"
        numbers = [
            {"label": "지정·정지 예정일", "actual": None,
             "derived": facts.get("stop_date") or facts.get("deadline"),
             "source_field": "관리종목 지정일(예정)"},
            {"label": "최근 1년 부과벌점", "actual": facts.get("penalty"), "unit": "점",
             "derived": (f"결정시한 {facts.get('decision_deadline')}" if facts.get("decision_deadline") else None),
             "source_field": "최근 1년간 불성실공시법인 부과벌점"},
        ]
        context = [f"해소 조건: {reason[:120]}"] if reason else []
        checkpoints = [{"when_kst": facts.get("decision_deadline") or facts.get("deadline"),
                        "what": "지정·해소 여부 결정 시점"}]
        affected = [{"symbol": corp, "name": corp, "market": "국내주식", "why": "공시 당사자", "relation": "직접"}]
        rule_facts = {"confirmed_stop": facts.get("confirmed_stop"),
                      "spac_warning": facts.get("spac_warning"),
                      "correction": facts.get("correction")}

    if not [n for n in numbers if n.get("actual") is not None or n.get("derived")]:
        numbers.extend(_fallback_numbers(text))
    try:
        import content  # 순환 임포트 방지: 대형주 목록만 빌려 쓴다.

        rule_facts["large_cap"] = bool(content.dart_company_tags(corp))
    except Exception:  # noqa: BLE001
        rule_facts["large_cap"] = False
    level, reason, rule_facts = grade_dart(kind or "dart-other", rule_facts)
    confirmed_parts = len([n for n in numbers if n.get("actual") is not None or n.get("derived")])
    has_event_value = bool(facts.get("penalty") is not None or facts.get("stop_date") or facts.get("deadline"))
    confidence = ("확정" if facts.get("parsed") and (confirmed_parts >= 2 or has_event_value)
                  else ("일부 확인" if facts.get("parsed") else "확인 중"))
    confidence_reason = ("원문 표에서 " + ", ".join(
        str(n.get("source_field")) for n in numbers[:3] if n.get("actual") is not None) + " 칸을 파싱했습니다.") if confidence == "확정" else "일부 칸을 확인하지 못했습니다(원문 확인 필요)."
    card = make_card(
        card_type=kind or "dart-other",
        one_line=one_line,
        what_happened=what,
        numbers=numbers,
        context=context,
        history=None,
        affected=affected,
        next_checkpoints=checkpoints,
        source={"name": "금감원 DART", "url": row.get("link") or "", "grade": "1차 공식",
                "published_at": published_iso, "verified_at": verified_at,
                "latency_min": _latency(published_iso, verified_at)},
        confidence=confidence,
        confidence_reason=confidence_reason,
        importance=level,
        importance_reason=reason,
        rule_facts=rule_facts,
    )
    amount = facts.get("amount") or facts.get("purpose_amount") or facts.get("new_shares")
    key = dedupe_key(row.get("corp_code") or corp, re.sub(r"\[기재정정\]", "", report),
                     str(row.get("rcept_dt") or row.get("rcept_no") or "")[:8], amount)
    return card, level, key


def _latency(published_iso: str | None, verified_iso: str | None) -> float | None:
    try:
        if not published_iso or not verified_iso:
            return None
        return round((config.parse_kst(verified_iso) - config.parse_kst(published_iso)).total_seconds() / 60, 1)
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- SEC 파서

SEC_MONEY_RE = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)\s*(billion|million|trillion)?", re.I)
SEC_ITEM_LABELS = {
    "1.01": "주요 계약 체결", "1.05": "사이버 보안 사고", "2.01": "자산 취득·처분 완료",
    "2.02": "실적 및 재무 상태", "2.03": "직접 금융채무 발생", "2.04": "우발채무 발생",
    "2.05": "구조조정 비용", "3.01": "상장 유지 요건 미충족 통지", "3.02": "미등록 증권 판매",
    "4.02": "이전 재무제표 신뢰 불가", "5.01": "통제권 변경", "5.02": "임원·이사 선임·사임",
    "5.03": "정관·회계연도 변경", "5.07": "주주총회 표결 결과", "7.01": "Regulation FD 공개",
    "8.01": "기타 주요 사건", "9.01": "재무제표 및 첨부서류",
}


def us_session(moment_et: datetime | None) -> str:
    """미국 장 시간대 — 장전(04:00~09:30 ET) / 장중(09:30~16:00) / 시간외(16:00~20:00)."""
    if moment_et is None:
        return "시간대 미확인"
    minutes = moment_et.hour * 60 + moment_et.minute
    if 4 * 60 <= minutes < 9 * 60 + 30:
        return "장전"
    if 9 * 60 + 30 <= minutes < 16 * 60:
        return "장중"
    if 16 * 60 <= minutes < 20 * 60:
        return "시간외"
    return "장외"


def _money(text: str, must: str = "") -> float | None:
    for match in SEC_MONEY_RE.finditer(text or ""):
        tail = text[match.start():match.start() + 160]
        if must and must not in tail:
            continue
        value = parse_number(match.group(1))
        if value is None:
            continue
        scale = (match.group(2) or "").lower()
        if scale == "billion":
            value *= 1e9
        elif scale == "million":
            value *= 1e6
        elif scale == "trillion":
            value *= 1e12
        return value
    return None


def parse_sec(form: str, items: list[str], text: str, exhibit_text: str = "") -> dict:
    """SEC 8-K·10-Q 본문 → 금액·만기·이율·전환 조건. 못 찾으면 None 으로 둔다."""
    body = _clean(text)
    exhibit = _clean(exhibit_text)
    facts: dict[str, Any] = {"form": form, "items": items, "parsed": bool(body)}
    if not body:
        return facts
    principal = None
    for match in SEC_MONEY_RE.finditer(body):
        tail = body[match.start():match.start() + 120]
        if "aggregate principal amount" in tail.lower():
            principal = parse_number(match.group(1))
            scale = (match.group(2) or "").lower()
            if scale == "billion":
                principal *= 1e9
            elif scale == "million":
                principal *= 1e6
            break
    facts["principal"] = principal
    net = None
    match = re.search(r"net proceeds[^$]{0,80}\$\s*([\d,.]+)\s*(billion|million)?", body, re.I)
    if match:
        net = parse_number(match.group(1))
        if (match.group(2) or "").lower() == "billion":
            net *= 1e9
        elif (match.group(2) or "").lower() == "million":
            net *= 1e6
    facts["net_proceeds"] = net
    coupon = None
    match = re.search(r"(\d+(?:\.\d+)?)\s*%\s+convertible senior notes due\s+(\d{4})", body, re.I)
    if match:
        coupon = parse_number(match.group(1))
        facts["coupon_pct"] = coupon
        facts["maturity_year"] = int(match.group(2))
    rate = None
    match = re.search(r"initial conversion rate of\s+([\d.]+)\s+shares", exhibit or body, re.I)
    if match:
        rate = parse_number(match.group(1))
        facts["conversion_rate"] = rate
        if rate:
            facts["conversion_price"] = round(1000.0 / rate, 2)
            if principal:
                facts["conversion_shares"] = round(principal / 1000.0 * rate)
    # 보도자료(제재) — 벌금·합의금
    penalty = None
    match = re.search(r"\$\s*([\d,.]+)\s*(million|billion)?\s*(?:civil penalty|penalty|fine)", body, re.I)
    if match:
        penalty = parse_number(match.group(1))
        if (match.group(2) or "").lower() == "million":
            penalty *= 1e6
        elif (match.group(2) or "").lower() == "billion":
            penalty *= 1e9
    facts["penalty"] = penalty
    return facts


def sec_card(company: dict, filing: dict, text: str, exhibit_text: str,
             verified_at: str) -> tuple[dict, str]:
    """SEC 공시 1건 → 카드(Item 번호별 한국어 정리)."""
    form = str(filing.get("form") or "")
    items = [i.strip() for i in str(filing.get("items") or "").split(",") if i.strip()]
    facts = parse_sec(form, items, text, exhibit_text)
    ticker = str(company.get("ticker") or "")
    name_ko = str(company.get("name_ko") or company.get("name") or ticker)
    label = f"{name_ko}({ticker})" if name_ko.upper() != ticker.upper() else name_ko
    acceptance = str(filing.get("acceptanceDateTime") or "")
    moment = None
    if acceptance:
        try:
            moment = datetime.fromisoformat(acceptance.replace("Z", "+00:00")).astimezone(config.KST)
        except ValueError:
            moment = None
    session = us_session(None)
    if moment is not None:
        # 미국 동부 시간은 고정 오프셋 없이 zoneinfo 로 계산한다(서머타임 반영).
        from zoneinfo import ZoneInfo

        session = us_session(moment.astimezone(ZoneInfo("America/New_York")))

    item_labels = " · ".join(SEC_ITEM_LABELS.get(i, f"항목 {i}") for i in items) or "항목 미기재"
    principal = facts.get("principal")
    coupon = facts.get("coupon_pct")
    maturity_year = facts.get("maturity_year")
    one_line = ""
    what = ""
    numbers: list[dict] = []
    context: list[str] = []
    checkpoints: list[dict] = []
    if principal and coupon and maturity_year:
        one_line = (f"{label}, {fmt_num(principal, 'USD')} 규모 {coupon:.2f}% 전환사채"
                    f"({maturity_year}년 만기) 발행 완료")
        what = (f"{label}의 8-K 8.01 공시에서 {fmt_num(principal, 'USD')} 규모 {coupon:.2f}% 전환사채"
                f"({maturity_year}년 만기) 발행을 완료했다고 밝혔습니다.")
        numbers = [
            {"label": "발행 총액", "actual": principal, "unit": "USD",
             "derived": (f"순조달 약 {fmt_num(facts.get('net_proceeds'), 'USD')}" if facts.get("net_proceeds") else None),
             "source_field": "aggregate principal amount"},
            {"label": "표면이자", "actual": coupon, "unit": "%",
             "derived": f"{maturity_year}년 만기", "source_field": "convertible senior notes due"},
            {"label": "전환가액", "actual": facts.get("conversion_price"), "unit": "USD",
             "derived": (f"전환비율 {facts.get('conversion_rate')}주/$1,000 · 전환 주식수 약 {facts.get('conversion_shares'):,}주"
                         if facts.get("conversion_rate") and facts.get("conversion_shares") else "원문 Exhibit 에서 확인"),
             "source_field": "initial conversion rate"},
        ]
        context.append(f"발행 시각은 미국 동부 기준 {session}. 원문 Exhibit 4.1에 전환 조건이 있습니다.")
        checkpoints = [{"when_kst": None, "what": "전환가액·전환 조건(원문 Exhibit 4.1) 확인",
                        "source_url": str(filing.get("index_url") or "")}]
    elif facts.get("penalty"):
        one_line = f"{label}, {fmt_num(facts['penalty'], 'USD')} 제재 합의 — {form or 'SEC 보도자료'}"
        what = (f"{label} 관련 SEC 보도자료에서 합의금 {fmt_num(facts['penalty'], 'USD')}을 확인했습니다.")
        numbers = [{"label": "합의금·벌금", "actual": facts["penalty"], "unit": "USD",
                    "derived": "SEC 보도자료 원문", "source_field": "civil penalty"}]
    else:
        one_line = f"{label}, {form} 제출 — {item_labels}"
        what = f"{label}의 {form} 제출 공시이며, 신고 항목은 {item_labels}입니다."
        numbers = [{"label": f"{form} 신고 항목", "actual": None, "derived": item_labels,
                    "source_field": "items"}]
    # 실적(2.02) — Exhibit 99.1 의 매출·EPS 표가 있으면 숫자로 넣는다.
    if "2.02" in items:
        revenue = None
        match = re.search(r"net sales[^$]{0,40}\$\s*([\d,.]+)\s*(billion|million)", _clean(exhibit_text or text), re.I)
        if match:
            revenue = parse_number(match.group(1))
            revenue *= 1e9 if (match.group(2) or "").lower() == "billion" else 1e6
        if revenue:
            numbers.insert(0, {"label": "분기 매출", "actual": revenue, "unit": "USD",
                               "derived": "Exhibit 99.1 원문", "source_field": "net sales"})
    level, reason, _ = grade_sec(form, items, facts)
    confidence = "확정" if facts.get("principal") or facts.get("penalty") else ("일부 확인" if text.strip() else "확인 중")
    card = make_card(
        card_type=f"sec-{form.lower().replace('-', '')}" if form else "sec",
        one_line=one_line,
        what_happened=what,
        numbers=numbers,
        context=context,
        history=None,
        affected=[{"symbol": ticker, "name": name_ko, "market": "미국주식", "why": "공시 제출사", "relation": "직접"}],
        next_checkpoints=checkpoints,
        source={"name": "미 SEC EDGAR", "url": str(filing.get("index_url") or ""),
                "grade": "전자공시", "published_at": config.iso_kst(moment) if moment else None,
                "verified_at": verified_at,
                "latency_min": _latency(config.iso_kst(moment) if moment else None, verified_at)},
        confidence=confidence,
        confidence_reason=("원문 본문에서 금액·이율·전환 조건을 파싱했습니다." if confidence == "확정"
                           else "본문 일부만 확인했습니다."),
        importance=level,
        importance_reason=reason,
        rule_facts=facts,
        extra={"us_session": session},
    )
    return card, level


# ---------------------------------------------------------------- 거래소 공지


def exchange_card(item: dict, source_text: str, verified_at: str) -> tuple[dict, str]:
    """거래소 공지 1건 → 카드(유형·대상 코인·시작/종료 시각·과거 동일 유형 분포 자리)."""
    from content import (EXCHANGE_KIND_LABELS, EXCHANGE_NAMES, exchange_assets,
                         exchange_key_numbers, exchange_notice_kind)

    exchange = str(item.get("exchange") or "").lower()
    exchange_name = EXCHANGE_NAMES.get(exchange, exchange or "거래소")
    title = _clean(item.get("title"))
    kind = _clean(item.get("kind")) or exchange_notice_kind(title, _clean(item.get("category"))) or "general"
    label = EXCHANGE_KIND_LABELS.get(kind, "거래소 공지")
    assets = exchange_assets(title) or exchange_assets(source_text[:1200])
    when = item.get("published_kst")
    when_iso = config.iso_kst(when) if isinstance(when, datetime) else None
    raw_numbers = exchange_key_numbers(title, source_text)
    numbers: list[dict] = []
    dates = re.findall(r"\d{2}/\d{2}(?:\s*\d{2}:\d{2})?", " ".join(raw_numbers) + " " + title)
    if dates:
        numbers.append({"label": "공지 시각", "actual": None, "derived": dates[0],
                        "source_field": "공지 제목·본문"})
    if assets:
        numbers.append({"label": "대상 자산", "actual": None, "derived": " · ".join(assets),
                        "source_field": "공지 제목"})
    if not numbers:
        numbers.append({"label": "공지 시각", "actual": None,
                        "derived": config.fmt_kst(when, "%m/%d %H:%M") if isinstance(when, datetime) else None,
                        "source_field": "공지 시각"})
    asset_label = " · ".join(assets) or "대상 자산 미기재"
    one_line = f"{exchange_name} {label}" + (f": {asset_label}" if assets else "") + f" — {title[:24]}"
    what = f"{exchange_name}가 {customer_when(when)}「{title}」을 공지했습니다({label})."
    level, reason, _ = grade_exchange(kind, {"all_deposits_stopped": "전면" in title})
    card = make_card(
        card_type="exchange-notice",
        one_line=one_line,
        what_happened=what,
        numbers=numbers,
        context=[f"분류: {label}" + (f" · 대상 {asset_label}" if assets else "")],
        history=None,
        affected=[{"symbol": a, "name": a, "market": "코인", "why": "공지 대상 자산", "relation": "직접"}
                  for a in assets],
        next_checkpoints=[{"when_kst": None, "what": "거래·입출금 재개 공지 확인",
                           "source_url": _clean(item.get("url"))}],
        source={"name": exchange_name, "url": _clean(item.get("url")), "grade": "거래소 공지",
                "published_at": when_iso, "verified_at": verified_at,
                "latency_min": _latency(when_iso, verified_at)},
        confidence="확정" if assets and when else "일부 확인",
        confidence_reason="공지 제목·시각을 거래소 공식 피드에서 확인했습니다.",
        importance=level,
        importance_reason=reason,
        rule_facts={"kind": kind},
    )
    return card, level


def customer_when(when: Any) -> str:
    return f"{config.fmt_kst(when, '%Y-%m-%d %H:%M')} KST에 " if isinstance(when, datetime) else ""


# ---------------------------------------------------------------- 코인 급변 단계

COIN_STAGES = (3, 5, 7, 10)


def coin_stage(observed: float | None) -> int:
    size = abs(float(observed or 0))
    stage = 0
    for step in COIN_STAGES:
        if size >= step:
            stage = step
    return stage


def next_stage(stage: int) -> int | None:
    for step in COIN_STAGES:
        if step > stage:
            return step
    return None


def coin_shock_card(signal: dict, values: dict | None = None, *,
                    published_iso: str | None = None, verified_at: str | None = None,
                    history: dict | None = None, timeline: list[dict] | None = None,
                    source_url: str | None = None) -> tuple[dict, str, dict]:
    """급변 신호 1건 → 코인 카드. 단계·전일 종가·24시간 고저·파생 지표를 함께 담는다."""
    rule = signal.get("rule") or {}
    item = signal.get("item") or {}
    values = values or signal.get("values") or {}
    observed = float(signal.get("observed") or 0)
    symbol = str(rule.get("symbol") or "BTC")
    direction = "drop" if observed < 0 else "rise"
    stage = coin_stage(observed)
    price = item.get("value")
    display = item.get("display") or fmt_num(price, "KRW")
    prev_close = values.get("btc_prev_close") if symbol == "BTC" else values.get("eth_prev_close")
    high = values.get("btc_high_24h") if symbol == "BTC" else values.get("eth_high_24h")
    low = values.get("btc_low_24h") if symbol == "BTC" else values.get("eth_low_24h")
    word = "하락" if observed < 0 else "상승"
    one_line = f"{symbol} {observed:+.2f}% ({display}) — ±{stage}% {word} 단계"
    what = (f"{symbol}/KRW가 전일 종가 대비 {observed:+.2f}% {word}해 {display}에 "
            f"거래됐습니다(관측 {item.get('as_of') or '시각 미확인'} KST).")
    numbers = [
        {"label": "현재가", "actual": price, "unit": "KRW",
         "derived": (f"전일 종가 {fmt_num(prev_close, 'KRW')} 대비 {observed:+.2f}%" if prev_close else f"전일 종가 대비 {observed:+.2f}%"),
         "source_field": "업비트 ticker trade_price·signed_change_rate"},
        {"label": "24시간 고가·저가", "actual": high, "unit": "KRW",
         "derived": (f"저가 {fmt_num(low, 'KRW')} · 현재가가 저가 대비 {fmt_num((price / low - 1) * 100 if price and low else None, '%', 'signed')}"
                     if high and low else None),
         "source_field": "업비트 ticker high_price·low_price"},
    ]
    if values.get("funding_pct") is not None:
        numbers.append({"label": "BTC 펀딩비", "actual": values.get("funding_pct"), "unit": "%",
                        "derived": "8시간 정산 · 직전 정산 대비 변화는 원문 확인",
                        "source_field": "바이낸스/OKX funding"})
    if values.get("open_interest_btc") is not None:
        numbers.append({"label": "미결제약정", "actual": values.get("open_interest_btc"), "unit": "BTC",
                        "derived": (f"약 {fmt_num(values.get('open_interest_usd'), 'USD')}" if values.get("open_interest_usd") else "BTC 수량 기준"),
                        "source_field": "바이낸스/OKX open interest"})
    if values.get("kimchi_premium") is not None:
        numbers.append({"label": "김치프리미엄", "actual": values.get("kimchi_premium"), "unit": "%",
                        "derived": "업비트 BTC ÷ (BTC/USD × USD/KRW) − 1", "source_field": "김프 계산"})
    if values.get("long_pct") is not None:
        numbers.append({"label": "롱 계정 비율", "actual": values.get("long_pct"), "unit": "%",
                        "derived": f"숏 {100 - float(values['long_pct']):.0f}%", "source_field": "바이낸스 계정 비율"})
    nxt = next_stage(stage)
    checkpoints = [{"when_kst": None, "what": f"다음 단계 ±{nxt}% 도달 여부" if nxt else "±10% 상단 — 추가 단계 없음"}]
    level, reason, _ = grade_coin("price", observed, {})
    card = make_card(
        card_type="coin-shock",
        one_line=one_line,
        what_happened=what,
        numbers=numbers,
        context=[f"전일 종가 기준과 24시간 고저 기준을 함께 표시합니다.",
                 f"급변 알림 단계는 ±3% → ±5% → ±7% → ±10%이며, 이번 글은 ±{stage}% 단계입니다."],
        history=history,
        affected=[{"symbol": f"{symbol}/KRW", "name": symbol, "market": "코인", "why": "가격 급변 자산", "relation": "직접"},
                  {"symbol": "알트코인", "name": "알트코인", "market": "코인", "why": "동반 변동 확인", "relation": "간접"}],
        next_checkpoints=checkpoints,
        source={"name": item.get("source") or "업비트", "url": source_url or item.get("source_url") or "",
                "grade": "시장 데이터", "published_at": published_iso, "verified_at": verified_at,
                "latency_min": _latency(published_iso, verified_at)},
        confidence="확정",
        confidence_reason="거래소 시세 API 응답값으로 계산했습니다.",
        importance=level,
        importance_reason=reason,
        rule_facts={"kind": "price", "observed": observed, "stage": stage},
        timeline=timeline or [],
        extra={"stage": stage, "direction": direction},
    )
    return card, level, {"symbol": symbol, "direction": direction, "stage": stage}


def press_card(*, topic_ko: str, summary_ko: str, source: dict, numbers: list[dict] | None = None,
               published_iso: str | None = None, verified_at: str | None = None,
               assets: list[str] | None = None, importance: str | None = None,
               context: list[str] | None = None) -> tuple[dict, str]:
    """중앙은행·기관 보도자료 → 카드. 영어 원문은 화면에 넣지 않고, 한국어 요약과 숫자만 담는다."""
    numbers = [n for n in (numbers or []) if isinstance(n, dict)]
    one_line = summary_ko
    what = f"{source.get('name') or '공식 발표'}가 {topic_ko} 관련 내용을 공개했습니다."
    level, reason, _ = grade_macro({"title": topic_ko}, {})
    if importance:
        level = importance
        reason = "발표 유형에 따른 운영자 지정 등급입니다."
    card_dict = make_card(
        card_type="macro-press",
        one_line=one_line,
        what_happened=what,
        numbers=numbers,
        context=context or [],
        history=None,
        affected=[{"symbol": a, "name": a, "market": "매크로", "why": "발표 영향 자산", "relation": "간접"}
                  for a in (assets or ["BTC", "나스닥", "원화 환율"])],
        next_checkpoints=[{"when_kst": None, "what": "후속 발표·시행 시점 확인",
                           "source_url": source.get("url")}],
        source={"name": source.get("name") or "공식 발표", "url": source.get("url") or "",
                "grade": "1차 공식", "published_at": published_iso, "verified_at": verified_at,
                "latency_min": _latency(published_iso, verified_at)},
        confidence="일부 확인" if numbers else "확인 중",
        confidence_reason=("원문 본문에서 확인한 숫자를 한국어로 정리했습니다." if numbers
                           else "본문 숫자를 구조화하지 못해 '확인 중'으로 둡니다."),
        importance=level, importance_reason=reason, rule_facts={"expected": level},
    )
    return card_dict, level


def sec_press_card(title: str, text: str, *, source: dict, published_iso: str | None = None,
                   verified_at: str | None = None) -> tuple[dict, str]:
    """SEC 보도자료(제재) → 한국어 카드. 제목·본문 영어는 '원문 보기'로만 둔다."""
    body = _clean(text)
    penalty = _money(body, "penalty") or _money(body, "fine")
    entity_match = re.search(r"SEC Charges (.+?)(?: for | with |,| \(|$)", _clean(title))
    entity_en = _clean(entity_match.group(1)) if entity_match else ""
    entity = _korean_entity(entity_en)
    lowered = (_clean(title) + " " + body[:400]).lower()
    if "fraud" in lowered:
        reason_ko = "사기 혐의 제재"
    elif "failure to comply" in lowered or "listing rule" in lowered:
        reason_ko = "상장 규칙 위반 제재"
    elif "disclosure" in lowered:
        reason_ko = "공시 위반 제재"
    else:
        reason_ko = "제재 발표"
    numbers = []
    if penalty:
        numbers.append({"label": "합의금·벌금", "actual": penalty, "unit": "USD",
                        "derived": "SEC 보도자료 원문", "source_field": "civil penalty"})
    numbers.append({"label": "제재 대상", "actual": None, "derived": entity,
                    "source_field": entity_en or "SEC Charges 문장"})
    one_line = f"미 SEC, {entity} {reason_ko}" + (f" — 합의금 {fmt_num(penalty, 'USD')}" if penalty else "")
    card_dict = make_card(
        card_type="sec-press",
        one_line=one_line,
        what_happened=(f"미 증권거래위원회(SEC)가 {entity} 관련 {reason_ko}를 보도자료로 발표했습니다."
                       + (f" 원문에 합의금 {fmt_num(penalty, 'USD')}이 적혀 있습니다." if penalty else "")),
        numbers=numbers,
        context=["제재 사유·대상·금액은 SEC 보도자료 원문에서 확인했습니다."],
        history=None,
        affected=[{"symbol": entity, "name": entity, "market": "미국주식", "why": "제재 대상", "relation": "직접"}],
        next_checkpoints=[{"when_kst": None, "what": "SEC 명령문·최종 처분 확인",
                           "source_url": source.get("url")}],
        source={"name": source.get("name") or "미 증권거래위원회", "url": source.get("url") or "",
                "grade": "1차 공식", "published_at": published_iso, "verified_at": verified_at,
                "latency_min": _latency(published_iso, verified_at)},
        confidence="확정" if penalty else "일부 확인",
        confidence_reason="보도자료 본문에서 대상·사유·금액을 확인했습니다.",
        importance="B", importance_reason="개별 기관 제재 보도자료로, 시장 전체 가격에 직접 닿는 범위는 좁습니다.",
        rule_facts={"expected": "B"},
    )
    return card_dict, "B"


SEC_ENTITY_KO = {
    "nasdaq": "나스닥",
    "freedom holding corp.": "프리덤 홀딩",
    "freedom holding": "프리덤 홀딩",
}


def _korean_entity(name: str) -> str:
    """SEC 제재 대상 이름 — 아는 이름은 한국어로, 모르면 '해외 상장사'로 두고 원문 이름은 원문 칸에 남긴다."""
    lowered = _clean(name).lower()
    for key, value in SEC_ENTITY_KO.items():
        if lowered.startswith(key):
            return value
    return "해외 상장사"


def kimp_card(signal: dict, values: dict | None = None, *, published_iso: str | None = None,
              verified_at: str | None = None, source_url: str | None = None) -> tuple[dict, str]:
    """김치프리미엄 카드 — 국내가·해외가·환율을 함께 보여 준다."""
    item = signal.get("item") or {}
    values = values or signal.get("values") or {}
    observed = float(signal.get("observed") or 0)
    direction = "국내가 프리미엄" if observed >= 0 else "역프리미엄(국내가 낮음)"
    basis = []
    if values.get("btc_krw"):
        basis.append(f"업비트 BTC {fmt_num(values['btc_krw'], 'KRW')}")
    if values.get("btc_usd"):
        basis.append(f"BTC/USD ${float(values['btc_usd']):,.0f}")
    if values.get("usdkrw"):
        basis.append(f"USD/KRW {float(values['usdkrw']):,.1f}원")
    numbers = [
        {"label": "김치프리미엄", "actual": observed, "unit": "%",
         "derived": " · ".join(basis) or direction,
         "source_field": "업비트 BTC ÷ (BTC/USD × USD/KRW) − 1"},
    ]
    if values.get("btc_krw"):
        numbers.append({"label": "업비트 BTC", "actual": values.get("btc_krw"), "unit": "KRW",
                        "source_field": "업비트 ticker"})
    if values.get("btc_usd"):
        numbers.append({"label": "BTC/USD", "actual": values.get("btc_usd"), "unit": "USD",
                        "source_field": "바이낸스/코인베이스"})
    if values.get("usdkrw"):
        numbers.append({"label": "USD/KRW", "actual": values.get("usdkrw"), "unit": "KRW",
                        "source_field": "환율"})
    level = "S" if (observed >= 5 or observed <= -2) else "A"
    reason = (f"김치프리미엄 {observed:+.2f}%로 " +
              ("+5% 이상" if observed >= 5 else "-2% 이하" if observed <= -2 else "±기준선 도달"))
    card_dict = make_card(
        card_type="coin-kimp",
        one_line=f"김치프리미엄 {observed:+.2f}% — {direction}",
        what_happened=(f"업비트 BTC 원화가와 해외 BTC/USD·USD/KRW로 계산한 김치프리미엄이 "
                       f"{observed:+.2f}%를 기록했습니다."),
        numbers=numbers,
        context=["업비트 BTC 원화가 ÷ (BTC/USD × USD/KRW) − 1 로 계산합니다."],
        history=None,
        affected=[{"symbol": "BTC", "name": "비트코인", "market": "코인", "why": "국내외 가격 차이", "relation": "직접"},
                  {"symbol": "USD/KRW", "name": "원화 환율", "market": "매크로", "why": "계산 입력", "relation": "간접"}],
        next_checkpoints=[{"when_kst": None, "what": "업비트·해외 거래소 가격과 환율 변화"}],
        source={"name": item.get("source") or "업비트·Binance·USD/KRW", "url": source_url or item.get("source_url") or "",
                "grade": "시장 데이터", "published_at": published_iso, "verified_at": verified_at,
                "latency_min": _latency(published_iso, verified_at)},
        confidence="확정",
        confidence_reason="거래소·환율 공개 값으로 계산했습니다.",
        importance=level,
        importance_reason=reason,
        rule_facts={"kind": "kimp", "observed": observed},
    )
    return card_dict, level


def fng_widget_card(item: dict, band_days: int | None, next7: dict | None) -> dict:
    """공포탐욕 위젯 — 값·구간 체류 일수·그 뒤 7일 분포(우리 기록)."""
    value = float(item.get("value") or 50)
    band = _fng_band(value)
    observed_label = None
    try:
        observed_label = config.fmt_kst(config.parse_kst(str(item.get("as_of") or "")), "%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        observed_label = None
    numbers = [{"label": "공포탐욕지수", "actual": value, "unit": "",
                "derived": f"{band} 구간" + (f" · 관측 {observed_label}" if observed_label else ""),
                "source_field": "Alternative.me"}]
    if item.get("prev_value") is not None:
        numbers.append({"label": "직전 값", "actual": item.get("prev_value"), "unit": "",
                        "derived": f"변화 {value - float(item['prev_value']):+.0f}", "source_field": "전일 지수"})
    history = None
    if band_days is not None and next7 and next7.get("n"):
        history = {"basis": f"이 구간({band})에 있었던 과거 일수 {band_days}일 중 이후 7일 BTC 기록",
                   "n": next7["n"], "period": next7.get("period"),
                   "metric": "7일 뒤 BTC 변동", "median": next7.get("median"),
                   "min": next7.get("min"), "max": next7.get("max"),
                   "up": next7.get("up"), "down": next7.get("down"),
                   "formula": "업비트 일봉 종가 기준 7일 뒤 수익률",
                   "disclaimer": HISTORY_DISCLAIMER}
    one_line = (f"공포탐욕지수 {value:.0f} · {band}" if band_days is None
                else f"공포탐욕지수 {value:.0f} · {band} — 이 구간 과거 {band_days}일")
    return make_card(
        card_type="fng-widget",
        one_line=one_line,
        what_happened=f"Alternative.me 공포탐욕지수가 {value:.0f}({band})로 집계됐습니다.",
        numbers=numbers,
        context=["하루 1번 갱신되는 심리 지표입니다. 구간 진입·이탈 때만 글로 발행합니다."],
        history=history,
        affected=[{"symbol": "BTC", "name": "비트코인", "market": "코인", "why": "심리 지표", "relation": "간접"}],
        source={"name": "Alternative.me", "url": str(item.get("source_url") or ""), "grade": "시장 데이터",
                "published_at": item.get("as_of"), "verified_at": config.iso_kst()},
        confidence="확정", confidence_reason="공개 지수 API 값입니다.",
        importance="A" if value <= 10 or value >= 90 else "B",
        importance_reason="극단 구간(≤10·≥90)에 들어간 날만 알림 등급으로 봅니다.",
        rule_facts={"kind": "fng", "fng": value},
    )


def _fng_band(value: float) -> str:
    if value <= 10:
        return "극단 공포(≤10)"
    if value <= 25:
        return "공포(11~25)"
    if value <= 45:
        return "중립 하단(26~45)"
    if value <= 55:
        return "중립(46~55)"
    if value <= 75:
        return "탐욕(56~75)"
    return "극단 탐욕(≥76)"


# ---------------------------------------------------------------- 매크로

def macro_card(event: dict, actual: dict, *, previous: dict | None = None,
               revision: dict | None = None, history: dict | None = None,
               verified_at: str | None = None, source: dict | None = None,
               next_events: list[dict] | None = None) -> tuple[dict, str]:
    """BLS·Fed·한은 결과 → 카드. 중괄호 값은 원문 API/보도자료에서만 채운다."""
    title = _clean(event.get("title"))
    actual = actual or {}
    head = actual.get("headline") or {}
    nums: list[dict] = []
    if head:
        compare = []
        prev_value = (previous or {}).get("headline")
        rev_value = (revision or {}).get("headline")
        if prev_value is not None:
            compare.append("직전 " + fmt_num(prev_value, head.get("unit") or ""))
        if rev_value is not None and rev_value != prev_value:
            compare.append("수정 " + fmt_num(rev_value, head.get("unit") or ""))
        nums.append({"label": head.get("label") or "발표치", "actual": head.get("value"),
                     "consensus": None,
                     "previous": prev_value,
                     "unit": head.get("unit") or "",
                     "derived": " · ".join(compare) or None,
                     "source_field": head.get("source_field") or "공식 발표"})
    for row in actual.get("others") or []:
        nums.append({"label": row.get("label") or "세부 지표", "actual": row.get("value"),
                     "previous": (previous or {}).get(row.get("key")),
                     "unit": row.get("unit") or "",
                     "derived": row.get("derived"), "source_field": row.get("source_field") or "공식 발표"})
    headline_value = head.get("value")
    prev_headline = (previous or {}).get("headline")
    one_line = (f"{title}: {head.get('label')} {fmt_num(headline_value, head.get('unit') or '')}"
                + (f" (직전 {fmt_num(prev_headline, head.get('unit') or '')})"
                   if prev_headline is not None else "")
                + (f" · {actual.get('extra_line')}" if actual.get("extra_line") else ""))
    what = actual.get("what") or f"{title} 공식 발표에서 {head.get('label')} {fmt_num(headline_value, head.get('unit') or '')}을 확인했습니다."
    checkpoints = [{"when_kst": e.get("datetime_kst"), "what": f"{e.get('title')} 발표",
                    "source_url": e.get("source_url")} for e in (next_events or [])[:2]]
    ctx = list(actual.get("context") or [])
    level, reason, _ = grade_macro(event, {})
    card = make_card(
        card_type="macro-result",
        one_line=one_line,
        what_happened=what,
        numbers=nums,
        context=ctx,
        history=history,
        affected=[{"symbol": a, "name": a, "market": "매크로", "why": "발표 영향 자산", "relation": "간접"}
                  for a in (actual.get("assets") or ["BTC", "나스닥", "원화 환율"])],
        next_checkpoints=checkpoints,
        source={"name": (source or {}).get("name") or event.get("org") or "공식 발표",
                "url": (source or {}).get("url") or event.get("source_url") or "",
                "grade": "1차 공식",
                "published_at": (source or {}).get("published_at") or event.get("datetime_kst"),
                "verified_at": verified_at or config.iso_kst(),
                "latency_min": _latency((source or {}).get("published_at") or event.get("datetime_kst"), verified_at)},
        confidence="확정" if head.get("value") is not None else "확인 중",
        confidence_reason=("공식 API/보도자료의 값을 그대로 받았습니다." if head.get("value") is not None
                           else "발표 값을 확인하지 못해 '확인 중'으로 둡니다."),
        importance=level,
        importance_reason=reason,
        rule_facts={"event_id": event.get("id")},
        extra={"event_id": event.get("id")},
    )
    return card, level


def reaction_history(kind: str, stats: dict | None) -> dict | None:
    """기존 /api/calendar/reaction-stats 값을 카드 history 로 옮긴다(표본 8회 미만이면 표시 안 함)."""
    if not stats:
        return None
    block = stats
    kinds = stats.get("kinds")
    if isinstance(kinds, list):
        block = next((k for k in kinds if k.get("kind") == kind), {})
    elif isinstance(kinds, dict):
        block = kinds.get(kind) or {}
    stats_block = block.get("stats") or block
    n = block.get("computed_count") or block.get("n") or block.get("count") or 0
    if not n or int(n) < 8:
        return None
    one_hour = stats_block.get("h1") or stats_block.get("one_hour") or {}
    twenty_four = stats_block.get("h24") or stats_block.get("twenty_four") or {}
    chosen = one_hour if one_hour.get("median") is not None else twenty_four
    if chosen.get("median") is None:
        return None
    window = block.get("window") or {}
    period = block.get("period") or (
        f"{window.get('from')}~{window.get('to')}" if window.get("from") else "최근 표본")
    label = block.get("label") or kind
    return {
        "basis": f"과거 {label} 발표 {n}회 뒤 BTC 변동",
        "n": int(n), "period": period,
        "metric": "BTC 1시간 변동" if chosen is one_hour else "BTC 24시간 변동",
        "median": chosen.get("median"), "min": chosen.get("min"), "max": chosen.get("max"),
        "up": chosen.get("up"), "down": chosen.get("down"),
        "formula": re.sub(r"^\s*산식\s*·\s*", "", str(stats.get("formula") or ""))
                   or "공개 1분봉 종가 기준 발표 전후 변동",
        "disclaimer": HISTORY_DISCLAIMER,
    }


def coin_drop_history(changes: list[float]) -> dict | None:
    """과거 같은 크기 하락일 다음 날 변동 분포 — 표본 10건 미만이면 표시하지 않는다."""
    values = [c for c in changes if isinstance(c, (int, float))]
    if len(values) < 10:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    return {
        "basis": "업비트 일봉에서 같은 크기 이상 하락한 날의 다음 날 종가 변동",
        "n": len(values), "period": "최근 200일",
        "metric": "다음 날 BTC 변동", "median": round(median, 2),
        "min": round(min(values), 2), "max": round(max(values), 2),
        "up": sum(1 for v in values if v > 0), "down": sum(1 for v in values if v < 0),
        "formula": "(다음 날 종가 ÷ 당일 종가 − 1) × 100",
        "disclaimer": HISTORY_DISCLAIMER,
    }


def summary_lines(card: dict, assets: list[str] | None = None, limit: int = 3) -> list[str]:
    """피드·상세 모달용 3줄 — 한 줄 결론 + 숫자 + 영향 자산(자산 줄은 항상 남긴다)."""
    numbers = []
    for num in (card.get("numbers") or [])[:2]:
        if num.get("derived"):
            numbers.append(f"{num['label']}: {num['display'] or fmt_num(num.get('actual'), num.get('unit') or '')}"
                           f" · {num['derived']}")
    asset_line = ("영향 자산: " + " · ".join(dict.fromkeys(assets))) if assets else ""
    lines = [card.get("one_line") or ""] + numbers
    if asset_line:
        lines.append(asset_line)
        while len(lines) > limit and len(numbers) > 0:
            numbers.pop()
            lines = [card.get("one_line") or ""] + numbers + [asset_line]
    return [line for line in lines[:limit] if line]
