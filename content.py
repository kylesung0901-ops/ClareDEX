"""원문에서 확인한 사실만으로 글의 제목·요약·태그·해석 문구를 만든다.

원칙
- 원문에 없는 숫자·인용·전망을 만들어 넣지 않는다.
- 해석은 "영향을 줄 수 있다" 수준의 조건문으로만 쓰고, 매수·매도 권유를 하지 않는다.
- 한국어 제목을 확신할 수 없으면 원문 제목을 그대로 인용한다.
"""
from __future__ import annotations

import difflib
import hashlib
import html
import json
import re

import card as card_schema
import config

# ---------------------------------------------------------------- 공통


def sha256_url(url: str) -> str:
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()


def _clean(text: str | None) -> str:
    """공백 정리 + HTML 엔티티 해제 — 제목·본문에 `&middot;` `&amp;` 가 그대로 노출되지 않게 한다."""
    return re.sub(r"\s+", " ", html.unescape(text or "")).strip()


def _short(text: str, limit: int) -> str:
    text = _clean(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# ---------------------------------------------------------------- 글 품질 엔진 (PR #37)
# 원칙: 제목 · 3초 결론 1문장 · 핵심 수치 · 영향 자산 · 원문 링크 · 확인 시각(KST).
# 원문에서 실제 사건·수치를 읽지 못했으면 자동 발행하지 않고 draft 로 보류한다.

# 소스별로 굳어 있던 상용구. 요약에 다시 들어가면 감점하고, 새 글은 초안으로 보류한다.
TEMPLATE_BOILERPLATE_PATTERNS: tuple[str, ...] = (
    r"세부 내용(?:과 수치)?은 원문(?:에서| 링크에서)",
    r"원문에서 확인할 항목입니다",
    r"원문에서 확인 (?:필요|해야)",
    r"확인이 필요합니다",
    r"한국은행 보도자료는 기준금리",
    r"연준 보도자료는 은행 규제·조사·지급결제·행사 등",
    r"미 SEC 보도자료는 규제·단속·제도 변경",
    r"BEA 발표는 GDP·개인소득",
    r"미 노동부 발표는 고용·물가",
    r"연준이 공개한 공식 자료로",
)

QUALITY_FLAG_LABELS = {
    "template_boilerplate": "템플릿 상용구",
    "no_source_numbers": "원문 수치 없음",
    "event_unconfirmed": "사건 요약 미확인",
    "source_unreadable": "원문 본문 미확보",
    "missing_published_at": "발표 시각 미확인",
    "repeated_sentence": "문장 반복",
}

# 이 경고가 하나라도 있으면 자동 발행하지 않고 초안(draft)으로 남긴다.
QUALITY_BLOCKING_FLAGS = ("template_boilerplate", "no_source_numbers",
                          "event_unconfirmed", "source_unreadable")

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。])\s+|\n+")


def split_sentences(text: str) -> list[str]:
    """문장 단위로 나눈다(짧은 조각은 버린다)."""
    out: list[str] = []
    for part in SENTENCE_SPLIT_RE.split(_clean(text)):
        piece = part.strip()
        if len(piece) >= 12:
            out.append(piece)
    return out


def normalize_sentence(text: str) -> str:
    """반복 비교용 정규화 — 공백·문장부호 차이를 없앤다."""
    return re.sub(r"[\s\u00a0]+", "", str(text or "")).strip("…·-—,.")


def post_sentences(post: dict) -> list[str]:
    """한 글에서 반복 검사에 쓸 문장들(요약·결론·영향 해석)."""
    parts: list[str] = []
    for line in (post.get("summary_lines") or []):
        parts.extend(split_sentences(str(line)))
    if post.get("conclusion"):
        parts.extend(split_sentences(str(post["conclusion"])))
    if post.get("market_impact"):
        parts.extend(split_sentences(str(post["market_impact"])))
    return parts


def sentence_repeat_counts(posts: list[dict]) -> dict[str, int]:
    """문장(정규화) → 그 문장이 들어 있는 글 수. 2 이상이면 '반복 문장'이다."""
    counts: dict[str, int] = {}
    for post in posts:
        seen: set[str] = set()
        for sentence in post_sentences(post):
            key = normalize_sentence(sentence)
            if len(key) < 20 or key in seen:
                continue
            seen.add(key)
            counts[key] = counts.get(key, 0) + 1
    return counts


def boilerplate_hits(text: str, limit: int = 3) -> list[str]:
    """템플릿 상용구에 걸린 문구를 돌려준다(걸린 표현 그대로)."""
    hits: list[str] = []
    for pattern in TEMPLATE_BOILERPLATE_PATTERNS:
        found = re.search(pattern, text or "")
        if found and found.group(0) not in hits:
            hits.append(found.group(0))
        if len(hits) >= limit:
            break
    return hits


NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:%|퍼센트|bp|포인트|원|달러|건|명|개|배|조|억|만|년|월|일)?")


def extract_numbers(text: str, limit: int = 6) -> list[str]:
    """원문 텍스트에서 수치 표현만 뽑는다(연도·시각만 있는 표현도 수치로 본다)."""
    found: list[str] = []
    for match in NUM_RE.finditer(str(text or "")):
        token = match.group(0).strip()
        if token and token not in found:
            found.append(token)
        if len(found) >= limit:
            break
    return found


# 실제 사건을 보여주는 수치 — 통화·퍼센트·규모 단위가 붙은 값.
HIGH_SIGNAL_NUM_RE = re.compile(
    r"(?:[$₩]\s?\d[\d,]*(?:\.\d+)?"
    r"|\d[\d,]*(?:\.\d+)?\s*(?:%|퍼센트|percent|bp|포인트|billion|million|조|억|만원|원|달러))",
    re.I,
)


def _window_around(text: str, start: int, end: int, room: int = 150) -> str:
    """수치 주변 문장 조각 — 문장부호·단어 경계에서 자른다."""
    left = max(0, start - room)
    right = min(len(text), end + room)
    piece = text[left:right].strip()
    if left > 0:
        for mark in (". ", "? ", "! ", "; "):
            cut = piece.find(mark)
            if 20 < cut < len(piece) - 20:
                piece = piece[cut + len(mark):]
                break
        piece = "…" + piece.lstrip("… ")
    if right < len(text):
        for mark in (". ", "? ", "! "):
            cut = piece.rfind(mark)
            if cut > 40:
                piece = piece[:cut + 1]
                break
        else:
            piece = piece.rstrip(" ,·-—") + "…"
    return _short(piece.strip(), 200)


# 수치처럼 보이지만 사건과 무관한 값(연락처·이메일·면책 문구).
CONTACT_JUNK_RE = re.compile(
    r"(media inquiries|media relations|press office|@[\w.-]+\.[a-z]{2,}"
    r"|\(\s*\d{3}\s*\)\s*[-. ]?\d{3}[-. ]\d{4}"
    r"|\b\d{3}[-. ]\d{3}[-. ]\d{4}\b)",
    re.I,
)

# SEC 공시 표지·서식 정보 — 사건 내용이 아니라 서류 머리말이다.
FILING_COVER_JUNK_RE = re.compile(
    r"(pursuant to section|commission file number|i\.r\.s\.|exact name of registrant"
    r"|state or other jurisdiction|securities registered pursuant|title of each class"
    r"|trading symbol|par value|former name or former address|date of report \(date of earliest"
    r"|☐|☒|current report pursuant|table of contents"
    r"|(?:^|\s)item\s+\d{1,2}\.\d{2}\b)",
    re.I,
)


def _is_contact_junk(text: str) -> bool:
    return bool(CONTACT_JUNK_RE.search(text or "")) or bool(FILING_COVER_JUNK_RE.search(text or ""))


HANGUL_CHAR_RE = re.compile(r"[가-힣]")
# 영어 원문에서 '표기 그대로' 뽑을 수치 — 통화·퍼센트만. 해석·단위 환산은 하지 않는다.
FIGURE_CURRENCY_RE = re.compile(
    r"(?:[A-Z]{2,3}\s?)?[$₩€£]\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:billion|million|trillion))?", re.I)
FIGURE_PERCENT_RE = re.compile(r"\d+(?:\.\d+)?\s?%")


def english_figure_line(text: str, limit: int = 3) -> str:
    """영어 원문만 있는 본문에서 눈에 보이는 수치만 한국어 머리말로 옮긴다.

    번역·해석은 하지 않는다. 원문에 적힌 통화·퍼센트 표기를 그대로 나열해
    "원문 표기 수치 — …" 한 줄로 만들고, 독자가 원문을 열어 확인하게 한다.
    """
    body = _clean(text)
    if not body:
        return ""
    found: list[str] = []
    for pattern in (FIGURE_CURRENCY_RE, FIGURE_PERCENT_RE):
        for match in pattern.finditer(body):
            token = re.sub(r"\s+", " ", match.group(0)).strip()
            if token and token not in found:
                found.append(token)
            if len(found) >= limit:
                break
        if len(found) >= limit:
            break
    if not found:
        return ""
    return "원문 표기 수치 — " + " · ".join(found[:limit])


def fact_or_figure(text: str, limit: int = 2) -> list[str]:
    """한국어 사실 문장을 우선 쓰고, 원문이 영어뿐이면 '원문 표기 수치' 한 줄로 대신한다."""
    lines = fact_sentences(text, limit)
    if lines:
        return lines
    line = english_figure_line(text)
    return [line] if line else []


def fact_sentences(text: str, limit: int = 2, require_korean: bool = True) -> list[str]:
    """원문 본문에서 '수치가 들어 있는 실제 문장'만 골라 짧게 자른다.

    우선 통화·퍼센트·규모 단위가 붙은 수치를 찾고, 없으면 일반 숫자가 있는 문장을 쓴다.
    (공시 표지의 파일번호·연락처처럼 사건과 무관한 숫자는 걷어 낸다)
    한글이 없는 영어 원문 문장은 넣지 않는다(4회차 B-19) — 3줄 요약은 한국어로 읽히도 된다.
    영어 원문만 있는 문서는 english_figure_line() 으로 수치만 한국어 머리말에 옮긴다.
    """
    body = _clean(text)
    if not body:
        return []
    out: list[str] = []
    seen: set[str] = set()

    def _add(piece: str) -> bool:
        key = normalize_sentence(piece)
        if not piece or key in seen or len(key) < 35:
            return False
        # 원문 영어 문장은 요약 줄로 쓰지 않는다(한국어 사이트의 3초 요약).
        # require_korean=False 는 '본문에 수치가 있는가'만 볼 때 쓴다(발행 판단은 예전 그대로).
        if require_korean and not HANGUL_CHAR_RE.search(piece):
            return False
        # 같은 사실을 조금 다른 위치에서 잘라 낸 조각(수치가 두 개인 문장)은 한 번만 남긴다.
        for prev in seen:
            if difflib.SequenceMatcher(None, key, prev).ratio() > 0.75:
                return False
        if boilerplate_hits(piece) or _is_contact_junk(piece):
            return False
        if re.search(r"\b[A-Z]\.$", piece):  # 이름·약어에서 잘린 조각
            return False
        seen.add(key)
        out.append(piece)
        return len(out) >= limit

    sentences = [s for s in split_sentences(body) if not _is_contact_junk(s)]
    # 1) 통화·퍼센트·규모 수치가 있는 문장
    for sentence in sentences:
        for match in HIGH_SIGNAL_NUM_RE.finditer(sentence):
            piece = sentence if len(sentence) <= 260 else _window_around(sentence, match.start(), match.end())
            if _add(_short(piece, 200) if len(piece) <= 260 else piece):
                return out[:limit]
    # 2) 일반 숫자가 있는 문장(날짜·건수 등) — 표지 서식 문구는 이미 걸러졌다
    for sentence in sentences:
        if len(sentence) > 260:
            continue
        if not extract_numbers(sentence):
            continue
        if _add(_short(sentence, 190)):
            return out[:limit]
    return out[:limit]


def assets_line(assets: list[str] | None) -> str:
    items = [str(a).strip() for a in (assets or []) if str(a).strip()]
    return "영향 자산: " + " · ".join(dict.fromkeys(items)) if items else ""


def evaluate_quality(post: dict, repeat_counts: dict[str, int] | None = None,
                     source_state: str | None = None) -> dict:
    """글 1건의 품질 점수(0~100)와 경고 사유를 계산한다.

    - 템플릿 상용구 반복: 감점(최대 40)
    - 원문 수치 부재: 감점 30
    - 사건 요약 미확인: 감점 35
    - 원문 본문 미확보: 감점 20
    - 발표 시각 미확인: 감점 10
    - 같은 문장이 여러 글에 반복: 문장당 8점(최대 24)
    """
    lines = [str(x) for x in (post.get("summary_lines") or [])]
    text = " ".join(lines + [str(post.get("conclusion") or ""), str(post.get("market_impact") or "")])
    flags: list[str] = []
    score = 100
    details: dict[str, object] = {}

    hits = boilerplate_hits(text)
    if hits:
        flags.append("template_boilerplate")
        score -= min(40, 15 * len(hits))
        details["template_hits"] = hits

    numbers = [str(n) for n in (post.get("key_numbers") or []) if str(n).strip()]
    if not numbers:
        numbers = extract_numbers(text, limit=3)
    if not numbers:
        flags.append("no_source_numbers")
        score -= 30

    conclusion = str(post.get("conclusion") or "").strip()
    if not conclusion or boilerplate_hits(conclusion):
        flags.append("event_unconfirmed")
        score -= 35

    state = source_state if source_state is not None else post.get("source_state")
    if state == "unreadable":
        flags.append("source_unreadable")
        score -= 20
    elif state == "no_numbers":
        if "no_source_numbers" not in flags:
            flags.append("no_source_numbers")
            score -= 30
    elif state == "unconfirmed":
        if "event_unconfirmed" not in flags:
            flags.append("event_unconfirmed")
            score -= 35

    if not str(post.get("published_at") or "").strip():
        flags.append("missing_published_at")
        score -= 10

    repeated = 0
    if repeat_counts:
        seen: set[str] = set()
        for sentence in lines:
            key = normalize_sentence(sentence)
            if len(key) < 20 or key in seen:
                continue
            seen.add(key)
            if int(repeat_counts.get(key, 0)) > 1:
                repeated += 1
        if repeated:
            flags.append("repeated_sentence")
            score -= min(24, 8 * repeated)
            details["repeated_sentences"] = repeated

    return {"score": max(0, min(100, int(round(score)))), "flags": flags, "details": details}


def card_checkpoint_line(card: dict) -> str:
    """시장 영향 대신 '무엇을 확인할지' 한 줄 — 방향 단정 없이 사실만 안내한다."""
    points = [str(c.get("what") or "") for c in (card.get("next_checkpoints") or []) if c.get("what")]
    derived = [str(n.get("derived") or "") for n in (card.get("numbers") or []) if n.get("derived")]
    parts = []
    if derived:
        parts.append(" · ".join(derived[:2]))
    if points:
        parts.append("확인할 것: " + " / ".join(points[:2]))
    text = ". ".join(p.strip().rstrip(". ") for p in parts if p.strip())
    return (text + ".") if text else "원문 표의 숫자와 일정을 그대로 확인했습니다."


def with_card(post: dict, card: dict, level: str | None = None, dedupe: str | None = None) -> dict:
    """글에 정보 카드를 붙이고, 화면·피드가 쓰는 결론·핵심 수치·요약을 카드 기준으로 다시 세운다."""
    post["card"] = card
    post["card_version"] = card.get("version") or card_schema.CARD_VERSION
    post["importance"] = str(level or card.get("importance") or post.get("importance") or "B").upper()
    if dedupe:
        post["dedupe_key"] = dedupe
    post["conclusion"] = str(card.get("one_line") or "").strip()
    display_numbers = []
    for item in card.get("numbers") or []:
        label = str(item.get("label") or "").strip()
        display = str(item.get("display") or "").strip()
        text = f"{label} {display}".strip() if display else label
        if item.get("derived"):
            text = f"{text} · {item['derived']}".strip(" ·")
        if text:
            display_numbers.append(text)
    post["key_numbers"] = display_numbers[:3]
    if card.get("affected"):
        post["affected_assets"] = [a.get("symbol") for a in card["affected"] if a.get("symbol")] or post.get("affected_assets") or []
    post["summary_lines"] = card_schema.summary_lines(card, post.get("affected_assets"))
    post["market_impact"] = card_checkpoint_line(card)
    return post


def finalize_post(post: dict, *, conclusion: str, numbers: list[str], assets: list[str],
                  source_state: str) -> dict:
    """결론·핵심 수치·영향 자산으로 요약을 다시 세우고 품질 입력을 남긴다.

    고정 상용구 줄은 넣지 않는다. 줄이 3개를 넘으면 수치 줄을 먼저 덜어낸다
    (영향 자산 줄은 항상 남긴다 — 독자가 '그래서 내 자산은?'을 바로 본다).
    """
    clean_numbers = [str(x).strip() for x in (numbers or []) if str(x).strip()]
    assets = [str(a).strip() for a in (assets or []) if str(a).strip()]
    lines = [conclusion.strip()] if conclusion.strip() else []
    lines += clean_numbers[:2]
    line = assets_line(assets)
    if line:
        lines.append(line)
    while len(lines) > 3 and len(lines) > 1:
        # 수치 줄이 2개면 하나 줄이고, 그래도 넘치면 결론만 남긴다.
        removable = [i for i, v in enumerate(lines) if i > 0 and not v.startswith("영향 자산:")]
        if not removable:
            break
        lines.pop(removable[-1])

    post["conclusion"] = conclusion.strip()
    post["key_numbers"] = clean_numbers
    post["affected_assets"] = assets
    post["summary_lines"] = [v for v in lines if v]
    post["source_state"] = source_state
    return post


def quality_gate(post: dict) -> str:
    """품질 경고가 발행을 막는지 판단해 status 를 돌려준다(운영자가 초안에서 직접 공개 가능)."""
    state = str(post.get("source_state") or "")
    if state in ("unreadable", "no_numbers", "unconfirmed"):
        return "draft"
    flags = set(post.get("quality_flags") or [])
    return "draft" if flags & set(QUALITY_BLOCKING_FLAGS) else "published"


# ---------------------------------------------------------------- 중요도 등급


def importance_label(level: str) -> str:
    return config.IMPORTANCE_LEVELS.get(level, config.IMPORTANCE_LEVELS[config.IMPORTANCE_DEFAULT])["label"]


def subject_particle(name: str) -> str:
    """한글 이름 뒤 주격 보조사(은/는)를 받침 여부로 고른다."""
    text = _clean(name)
    if not text:
        return "는"
    last = text[-1]
    if "가" <= last <= "힣":
        return "은" if (ord(last) - 0xAC00) % 28 else "는"
    return "은" if last.isdigit() or last.isalpha() else "는"


def josa_iga(name: str) -> str:
    """한글 이름 뒤 주격 보조사(이/가)를 받침 여부로 고른다."""
    text = _clean(name)
    if not text:
        return "가"
    last = text[-1]
    if "가" <= last <= "힣":
        return "이" if (ord(last) - 0xAC00) % 28 else "가"
    # 한글이 아닌 글자로 끝나면 기관 약어·괄호로 보고 '이'를 쓴다.
    return "이"


def josa_eul(word: str) -> str:
    """목적격 보조사(을/를) — 「제목」을 / 「공시」를 처럼 받침에 맞춰 고른다."""
    text = _clean(word)
    if not text:
        return "를"
    last = text[-1]
    if "가" <= last <= "힣":
        return "을" if (ord(last) - 0xAC00) % 28 else "를"
    return "을" if last.isalnum() else "를"


# 연준 보도자료 URL 의 경로 접두어는 발표 유형을 그대로 보여준다(추측이 아니라 원문 주소 기반).
FED_URL_KINDS = {
    "bcreg": "은행 규제",
    "enforce": "제재·시정조치",
    "monetary": "통화정책",
    "orders": "은행 지주회사 명령",
    "other": "기타 발표",
    "press": "보도자료",
    "bcmin": "은행 규제",
}

# 지엽적 행정·행사성 발표는 B(일반)로 둔다.
NARROW_FED_KEYWORDS = (
    "mortgage", "exemption", "criteria", "fee schedule", "fees for", "dollar thresholds",
    "holiday", "challenge", "award", "winners", "appoint", "names new",
    "obituary", "in memoriam",
)


def fed_kind_from_url(url: str) -> str:
    m = re.search(r"/pressreleases/([a-z]+)\d", url or "")
    if m:
        return FED_URL_KINDS.get(m.group(1), "보도자료")
    return "보도자료"


def fed_importance(topic: str, url: str = "", title: str = "") -> str:
    """FOMC·CPI·고용 같은 시장 전반 이벤트는 S/A, 지엽적 행정 발표는 B."""
    if topic in ("fomc-statement", "fomc-minutes"):
        return "S"
    if topic in ("discount-rate-minutes", "loan-thresholds", "appraisal-exemption"):
        return "B"
    lowered = (title or "").lower()
    if any(k in lowered for k in NARROW_FED_KEYWORDS):
        return "B"
    if topic == "regulation":
        # 자본·스트레스테스트·최종규칙처럼 업권 비용을 바꾸는 규제는 A.
        if any(k in lowered for k in ("capital", "stress test", "final rule")):
            return "A"
        return "B"
    if topic == "enforcement":
        # 개별 기관 제재는 업권 이슈로, 시장 전체 S/A 보다는 B.
        return "B"
    return "B"


def sec_importance(form: str, items: list[str]) -> str:
    """빅테크 실적 공시(8-K 2.02)는 S, 정기보고서·주요 수시공시는 A."""
    if form == "8-K" and "2.02" in items:
        return "S"
    if form in ("10-Q", "10-K"):
        return "A"
    if form == "8-K" and any(code in ("1.01", "2.01", "2.03", "3.01", "4.02", "5.01", "5.02") for code in items):
        return "A"
    return "B"


# ---------------------------------------------------------------- 금감원 DART 국내 공시 (PR #38)
# 시장이 바로 반응하는 공시만 S/A 로 올리고, 나머지(임원 거래계획·IR 개최 등)는 B 로 둔다.
# (등급이 낮은 공시도 수집은 하되, 한 번에 발행하는 글 수에서 뒤로 밀린다)
DART_S_GRADE_KEYWORDS = (
    "상장폐지", "상장 폐지", "관리종목", "불성실공시", "감사의견", "의견거절", "범위제한",
    "횡령", "배임", "회생절차", "파산",
)
DART_A_GRADE_KEYWORDS = (
    "자기주식", "주식소각", "주식 소각", "유상증자", "무상증자", "전환사채", "신주인수권",
    "교환사채", "잠정", "영업양수", "영업양도", "영업양수도", "합병", "분할",
    "주요사항보고서", "타법인주식및출자증권", "소각결정", "최대주주 변경", "최대주주변경",
    "단일판매", "공급계약",
)
# 시장이 보지 않는 반복 공시(최대주주등소유주식변동·임원 거래계획·IR 개최 등)는 B 로 둔다.
DART_ROUTINE_KEYWORDS = (
    "최대주주등소유주식변동", "임원ㆍ주요주주", "임원·주요주주", "기업설명회", "증권발행실적",
    "주식등의대량보유", "의결권대리행사", "주주총회소집",
)
# 기존 이름 유지(다른 모듈·검증 스크립트가 참조한다)
DART_MAJOR_KEYWORDS = DART_S_GRADE_KEYWORDS + DART_A_GRADE_KEYWORDS

# 주요 대기업·관심종목 — 공시 회사명에 이 이름이 들어가면 태그를 붙여 피드에서 바로 찾을 수 있게 한다.
DART_WATCH_COMPANIES: dict[str, tuple[str, ...]] = {
    "삼성전자": ("삼성전자", "005930"),
    "SK하이닉스": ("SK하이닉스", "하이닉스", "000660"),
    "현대차": ("현대자동차", "현대차", "005380"),
    "LG에너지솔루션": ("LG에너지솔루션", "엘지에너지솔루션", "373220"),
    "NAVER": ("NAVER", "네이버", "035420"),
    "카카오": ("카카오", "035720"),
    "셀트리온": ("셀트리온", "068270"),
    "기아": ("기아", "000270"),
    "삼성바이오로직스": ("삼성바이오로직스", "207940"),
    "LG화학": ("LG화학", "051910"),
    "POSCO홀딩스": ("POSCO홀딩스", "포스코홀딩스", "005490"),
    "현대모비스": ("현대모비스", "012330"),
    "삼성SDI": ("삼성SDI", "006400"),
    "KB금융": ("KB금융", "105560"),
    "신한지주": ("신한지주", "055550"),
    "삼성물산": ("삼성물산", "028260"),
    "HD현대중공업": ("HD현대중공업", "329180"),
    "한화에어로스페이스": ("한화에어로스페이스", "012450"),
    "두산에너빌리티": ("두산에너빌리티", "034020"),
    "LG전자": ("LG전자", "066570"),
}

DART_MARKET_LABELS = {
    "유가": "코스피",
    "코스닥": "코스닥",
    "코넥스": "코넥스",
    "기타": "기타법인",
}


def dart_type_of(report_nm: str) -> str | None:
    """공시명 → P1 5유형 키(수집기·테스트에서 같은 판별을 쓴다)."""
    return card_schema.dart_type(report_nm)


def dart_importance(report: str) -> str:
    """공시명으로 S/A/B 를 정한다 — 상장폐지·감사의견·횡령은 S, 자본·지배구조·실적은 A."""
    text = _clean(report)
    if any(k in text for k in DART_ROUTINE_KEYWORDS):
        return "B"
    if any(k in text for k in DART_S_GRADE_KEYWORDS):
        return "S"
    if any(k in text for k in DART_A_GRADE_KEYWORDS):
        return "A"
    return "B"


def dart_is_major(report: str) -> bool:
    """시장이 바로 볼 공시인지(본문까지 읽어 볼 가치가 있는지)."""
    return dart_importance(report) != "B"


def dart_company_tags(corp: str) -> list[str]:
    """주요 대기업·관심종목이면 그 이름을 태그로 돌려준다(아니면 빈 목록)."""
    name = _clean(corp)
    out: list[str] = []
    for label, aliases in DART_WATCH_COMPANIES.items():
        if any(alias and alias in name for alias in aliases):
            out.append(label)
    return out


# ---------------------------------------------------------------- 확인 항목 (3회차)
# '영향을 줄 수 있습니다' 같은 전망 문장 대신, 원문에서 확인할 항목만 적는다.
# (사용자 기준: 사실·수치는 원문에서만, 해석·전망은 쓰지 않는다)

DART_EXT_LABELS = {
    "risk": "감사의견·횡령·회생",
    "manage": "관리종목·거래정지",
    "supply": "단일판매·공급계약",
    "rights": "유상증자",
    "cb": "전환사채·신주인수권",
    "buyback": "자기주식",
    "bonus": "무상증자",
    "earnings": "실적·잠정실적",
    "control": "최대주주·주식등의 대량보유",
    "other": "공시",
}

DART_EXT_CHECK = {
    "risk": "감사의견 종류·지적 사항, 횡령·배임 금액, 회생 절차 일정(원문 표)",
    "manage": "지정 사유·개선 기간·지정일(원문 표)",
    "supply": "계약금액·계약 기간·최근 매출액 대비 비율(원문 표)",
    "rights": "신주 수·발행가액·납입일·상장 예정일(원문 표)",
    "cb": "권면총액·전환가액·전환 청구기간·납입일(원문 표)",
    "buyback": "취득·소각 수량, 취득 기간, 소각 예정일(원문 표)",
    "bonus": "신주 수·발행 기준일·상장 예정일(원문 표)",
    "earnings": "매출·영업이익·순이익과 직전 분기·전년 동기 비교(원문 표)",
    "control": "지분율·변동 사유·거래 일정(원문 표)",
    "other": "공시 유형·접수 시각·첨부 서류(원문)",
}


def dart_type_ext(report: str) -> str:
    """공시명 → 확인 항목·요약 카드에 쓰는 유형 키(5유형 + 무상증자·실적·지분·기타)."""
    text = _clean(report)
    if any(k in text for k in ("감사의견", "횡령", "배임", "회생절차", "파산")):
        return "risk"
    if any(k in text for k in ("관리종목", "거래정지", "불성실공시", "상장폐지", "매매거래정지")):
        return "manage"
    if any(k in text for k in ("단일판매", "공급계약")):
        return "supply"
    if "무상증자" in text:
        return "bonus"
    if "유상증자" in text:
        return "rights"
    if any(k in text for k in ("전환사채", "신주인수권부사채", "교환사채")):
        return "cb"
    if any(k in text for k in ("자기주식", "자사주", "주식소각", "주식 소각")):
        return "buyback"
    if any(k in text for k in ("잠정실적", "영업(잠정)", "실적공시")):
        return "earnings"
    if any(k in text for k in ("최대주주", "주식등의대량보유", "주식등의 대량보유",
                               "합병", "분할", "영업양수", "영업양도")):
        return "control"
    return "other"


def dart_impact_line(corp: str, report: str, market_label: str) -> str:
    """공시 유형별 '원문에서 확인할 항목' 한 줄 — 전망·영향 표현 없이 사실만 적는다."""
    who = f"{corp}({market_label})" if market_label else corp
    kind = dart_type_ext(report)
    label = DART_EXT_LABELS.get(kind, "")
    check = DART_EXT_CHECK.get(kind) or DART_EXT_CHECK["other"]
    head = f"{who} {label} 공시" if label and label != "공시" else f"{who} 공시"
    return f"{head}. 확인할 것 — {check}."


def impact_check_line(post: dict) -> str | None:
    """이미 저장된 글의 '영향을 줄 수 있습니다' 문장을 사실 확인 항목으로 바꾼다.

    원문 본문은 저장돼 있지 않으므로 제목·출처·접수 시각처럼 글에 남은 값만 쓴다
    (없는 수치를 만들지 않는다). 카드가 있는 글은 카드의 확인 항목을 그대로 쓴다.
    """
    source = _clean(post.get("source_name"))
    title = _clean(post.get("title"))
    topic = _clean(post.get("topic"))
    card = post.get("card") if isinstance(post.get("card"), dict) else None
    if card and (card.get("next_checkpoints") or card.get("numbers")):
        return card_checkpoint_line(card)

    tags = [str(t) for t in (post.get("tags") or []) if str(t).strip()]
    corp = _clean((post.get("affected_assets") or [None])[0]) or (tags[0] if tags else "")

    if "DART" in source:
        market_label = ""
        for candidate in ("코스피", "코스닥", "코넥스"):
            if candidate in tags:
                market_label = candidate
                break
        return dart_impact_line(corp or title, title, market_label)

    if topic == "market-shock":
        if "공포탐욕" in title or "공포탐욕" in source:
            return ("Alternative.me 공포탐욕지수 원문. 확인할 것 — 지수 산정 항목별 값, "
                    "최근 7일 추세, 김치프리미엄 변화.")
        if "김치프리미엄" in title:
            return ("김치프리미엄은 업비트 BTC 원화가 ÷ (BTC/USD × USD/KRW) − 1로 계산한 값. "
                    "확인할 것 — 거래소 간 가격 차, USD/KRW, 역송금 물량.")
        return ("업비트·Binance 시세 관측값. 확인할 것 — 전일 종가 대비 변동, "
                "저가·고가 대비 현재가, 다음 ±5% 단계.")

    if "SEC" in source:
        form = "8-K"
        for candidate in ("10-K", "10-Q", "8-K"):
            if candidate in title.upper():
                form = candidate
                break
        return f"미 SEC {form} 제출. 확인할 것 — {SEC_CHECK.get(form, SEC_CHECK['default'])}."

    if "연방준비제도" in source or "Fed" in source or "연준" in source:
        return f"연준 공식 자료. 확인할 것 — {FED_CHECK['general-macro']}."

    if source in EXCHANGE_NAMES.values() or any(k in source for k in ("빗썸", "업비트", "바이낸스")):
        kind = exchange_notice_kind(title, "") or "general"
        label = EXCHANGE_KIND_LABELS.get(kind, "거래소 공지")
        check = EXCHANGE_CHECK.get(kind) or EXCHANGE_CHECK["general"]
        return f"{source} {label}. 확인할 것 — {check}."

    for keyword, check in MACRO_CHECK:
        if keyword in source:
            return f"{source} 발표. 확인할 것 — {check}."

    time_label = _clean(post.get("published_at"))[:16].replace("T", " ")
    check = "원문 수치와 기준 시각"
    if time_label:
        check += f"(접수 {time_label} KST)"
    return f"{source or '공식 원문'} 발표. 확인할 것 — {check}."


# 공시 원문 표에서 사건을 보여 주는 값 — 큰 금액·주식수·비율.
DART_AMOUNT_RE = re.compile(r"\d{1,3}(?:,\d{3}){2,}(?:\.\d+)?")
DART_UNIT_RE = re.compile(r"(?:원|주|비율|금액|가액|수량|주식수|%)")


def _tidy_fact(text: str) -> str:
    """표에서 잘라 낸 수치 문장의 꼬리(행 번호 `3.`, 끝 구두점)를 덜어 낸다."""
    cleaned = re.sub(r"\s+\d{1,2}\.\s*$", "", str(text or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" …·-—,.")
    return cleaned


def dart_key_numbers(text: str, limit: int = 2) -> list[str]:
    """공시 본문에서 사건을 보여 주는 문장을 고른다(큰 금액·주식수·비율이 있는 문장 우선).

    `176조의 2` 처럼 사건과 무관한 법령 번호에 점수를 주지 않도록, 세 자리 쉼표가 들어간
    금액 표기와 단위(원·주·비율·%)를 기준으로 고른다.
    """
    body = _clean(text)
    if not body:
        return []
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()
    for sentence in split_sentences(body):
        if len(sentence) > 400:
            continue
        if _is_contact_junk(sentence) or boilerplate_hits(sentence):
            continue
        key = normalize_sentence(sentence)
        if not key or key in seen:
            continue
        score = (3 * len(DART_AMOUNT_RE.findall(sentence))
                 + 2 * len(re.findall(r"\d+(?:\.\d+)?\s*%", sentence))
                 + len(DART_UNIT_RE.findall(sentence)))
        if score <= 0:
            continue
        seen.add(key)
        scored.append((score, sentence))
    if not scored:
        return fact_sentences(text, limit)
    scored.sort(key=lambda pair: -pair[0])
    out: list[str] = []
    for _, sentence in scored[:limit]:
        # 표가 한 문장으로 붙어 있으면 숫자 주변만 잘라 낸다(예: "계약금액 총액(원) 7,096,800,000 최근 매출액(원) …").
        amount = DART_AMOUNT_RE.search(sentence) or re.search(r"\d+(?:\.\d+)?\s*%", sentence)
        if amount and len(sentence) > 80:
            piece = _window_around(sentence, amount.start(), amount.end(), room=45)
        else:
            piece = _short(sentence, 150)
        piece = _tidy_fact(piece)
        if piece and piece not in out:
            out.append(piece)
    return out


def classify_post_importance(post: dict) -> str:
    """이미 저장된 글(제목·주제·요약)에서 등급을 다시 계산한다(마이그레이션·백필용)."""
    topic = str(post.get("topic") or "")
    title = str(post.get("title") or "")
    source = str(post.get("source_name") or "")
    if topic in ("fomc-statement", "fomc-minutes") or "연준" in source:
        return fed_importance(topic, str(post.get("source_url") or ""), title)
    if "SEC" in source:
        form = ""
        for candidate in ("10-K", "10-Q", "8-K"):
            if candidate in title:
                form = candidate
                break
        items: list[str] = []
        for line in post.get("summary_lines") or []:
            if "신고 항목" in line:
                labels = [part.strip() for part in line.split("신고 항목:", 1)[-1].split(",")]
                reverse = {label: code for code, label in FORM8K_ITEMS.items()}
                items = [reverse[label] for label in labels if label in reverse]
        return sec_importance(form, items)
    if "DART" in source:
        return dart_importance(title)
    if topic == "exchange-notice":
        return exchange_notice_importance(exchange_notice_kind(title) or "general", title)
    return config.IMPORTANCE_DEFAULT


# ---------------------------------------------------------------- 연준 RSS

FED_RULES: list[tuple[str, list[str], str, str]] = [
    # (topic, keywords, 한국어 요지, 화면용 주제키)
    ("fomc-minutes", ["minutes of the federal open market committee"], "연준, FOMC 의사록 공개", "fomc-minutes"),
    ("discount-rate-minutes", ["discount rate meetings"], "연준, 지역연준 할인율 회의 의사록 공개", "discount-rate-minutes"),
    ("loan-thresholds", ["truth in lending", "consumer leasing"], "연준, 소비자금융 규제 기준 금액 발표", "loan-thresholds"),
    ("appraisal-exemption", ["smaller loan exemption", "appraisal requirements"], "연준, 소액 대출 감정평가 면제 기준 발표", "appraisal-exemption"),
    ("loan-thresholds", ["dollar thresholds"], "연준, 소액 대출 면제 기준 금액 발표", "loan-thresholds"),
    ("fomc-statement", ["fomc statement", "statement on monetary policy"], "연준, FOMC 성명 발표", "fomc-statement"),
    ("enforcement", ["enforcement action"], "연준, 금융기관 제재·시정조치 발표", "enforcement"),
    ("survey", ["survey"], "연준, 금융기관 대상 조사 결과 공개", "survey"),
    ("payments", ["pricing", "payment services", "check services"], "연준, 지급결제 서비스 요금·제도 발표", "payments"),
    ("award", ["challenge winners", "award"], "연준, College Fed Challenge 수상자 발표", "general-macro"),
    ("regulation", ["guidance", "proposal", "comment period", "final rule", "regulation", "capital", "stress test"],
     "연준, 금융규제 관련 발표", "regulation"),
    ("speech", ["speech", "remarks"], "연준 인사 연설·발언 공개", "general-macro"),
    ("appointment", ["appoint", "names new"], "연준, 인사 발표", "general-macro"),
]

FED_CHECK = {
    "fomc-minutes": "위원별 금리 전망 표현, 정책금리 경로 문구",
    "fomc-statement": "정책금리 결정, 향후 경로 문구",
    "enforcement": "제재 대상 기관, 사유, 부과된 조치",
    "survey": "응답 항목별 수치, 조사 기준 분기",
    "payments": "적용 시점, 대상 기관, 수수료 항목",
    "regulation": "적용 대상, 시행 시점, 최종규칙·제안 단계 구분",
    "general-macro": "발표 유형, 원문 수치, 기준 시각",
    "discount-rate-minutes": "지역연준별 권고 할인율과 표결",
    "loan-thresholds": "기준 금액, 적용 시점",
    "appraisal-exemption": "면제 기준 금액, 적용 시점",
}

FED_IMPACT = FED_CHECK  # 이전 이름 유지(다른 모듈 참조용) — 값은 확인 항목이다

# 요약 3번째 줄: 문서 유형별로 '원문에서 무엇을 확인해야 하는지'를 구체적으로 적는다.
# ("세부 내용과 수치는 원문에서 확인하세요" 같은 반복 안내문은 쓰지 않는다)
FED_DETAIL = {
    "fomc-minutes": (
        "의사록은 회의에서 논의된 정책금리 경로와 경기 판단을 담는 문서입니다. "
        "금리 인하·동결·인상 논의의 강도와 위원별 전망 표현이 원문에서 확인할 항목입니다."
    ),
    "fomc-statement": (
        "성명서는 정책금리 결정과 함께 향후 금리 경로에 대한 위원회 문구를 담습니다. "
        "직전 회의 성명과 달라진 문장이 원문에서 확인할 항목입니다."
    ),
    "enforcement": (
        "제재·시정조치 발표는 대상 기관, 사유, 부과된 조치를 담습니다. "
        "해당 기관명과 조치 내용이 원문에서 확인할 항목입니다."
    ),
    "survey": (
        "조사 결과는 은행의 유동성·자금 관리 행태에 대한 응답을 담습니다. "
        "조사 대상과 응답 항목이 원문에서 확인할 항목입니다."
    ),
    "payments": (
        "지급결제 관련 발표는 수수료·서비스 제도와 적용 시점을 담습니다. "
        "적용 대상과 시행 일자가 원문에서 확인할 항목입니다."
    ),
    "regulation": (
        "금융규제 발표는 규제 내용과 적용 범위, 최종규칙·제안 단계 여부를 담습니다. "
        "의견수렴 기간과 시행 시점이 원문에서 확인할 항목입니다."
    ),
    "general-macro": (
        "연준 보도자료는 은행 규제·조사·지급결제·행사 등 여러 유형이 있습니다. "
        "원문 주소의 발표 유형과 제목에 적힌 주제가 확인할 항목입니다."
    ),
    "discount-rate-minutes": (
        "의사록은 각 지역연준이 권고한 할인율과 그 배경을 담습니다. "
        "지역별 권고 수준과 반대 의견 여부가 원문에서 확인할 항목입니다."
    ),
    "loan-thresholds": (
        "발표는 소비자신용·리스 거래에 규제가 적용되는 기준 금액과 시행 시점을 담습니다. "
        "기준 금액과 시행일이 원문에서 확인할 항목입니다."
    ),
    "appraisal-exemption": (
        "발표는 고가 주택담보대출의 감정평가 요건을 면제하는 소액 대출 기준 금액과 적용 시점을 담습니다. "
        "기준 금액과 시행일이 원문에서 확인할 항목입니다."
    ),
}


def classify_fed(title: str) -> tuple[str, str]:
    lowered = title.lower()
    for topic, keywords, gist, key in FED_RULES:
        if any(k in lowered for k in keywords):
            return gist, key
    return "연준 공식 보도자료", "general-macro"


# 영향 자산 — 발표 유형별로 '어디에 닿는지'를 구조화해 둔다(문장 템플릿이 아니라 자산 목록).
FED_ASSETS = {
    "fomc-minutes": ["달러", "미 국채 10년물", "나스닥", "비트코인"],
    "fomc-statement": ["달러", "미 국채금리", "나스닥", "비트코인"],
    "enforcement": ["미국 은행주", "금융지주", "회사채"],
    "survey": ["단기 자금시장(SOFR)", "미 국채", "은행주"],
    "payments": ["은행", "핀테크", "결제대행"],
    "regulation": ["미국 은행주", "핀테크", "회사채"],
    "general-macro": ["달러", "미 국채금리", "위험자산"],
    "discount-rate-minutes": ["단기 자금시장", "은행 조달 비용"],
    "loan-thresholds": ["모기지", "카드·캐피탈"],
    "appraisal-exemption": ["모기지", "주택담보대출"],
}


def fed_post(item: dict, verified_at: str, source_text: str = "") -> dict:
    """연준 보도자료 1건 → 글. 요약은 원문 제목·발표 시각·본문 수치로만 만든다."""
    title = _clean(item.get("title"))
    gist, topic = classify_fed(title)
    published = item.get("published_kst")  # datetime
    published_iso = config.iso_kst(published) if published else None
    published_label = config.fmt_kst(published, "%Y-%m-%d %H:%M") if published else "확인 불가"

    extra = ""
    if topic in ("fomc-minutes", "fomc-statement"):
        m = re.search(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})(?:-(\d{1,2}))?,?\s*(\d{4})", title)
        if m:
            month = MONTH_KO.get(m.group(1))
            span = m.group(2) + ("~" + m.group(3) if m.group(3) else "")
            extra = f" ({month}월 {span}일 회의, {m.group(4)})"

    assets = list(FED_ASSETS.get(topic, FED_ASSETS["general-macro"]))
    numbers = fact_or_figure(source_text, 2)
    # 표시 줄은 한국어만 쓰지만, '원문에 수치가 있었는가'로 하는 발행 판단은 예전 기준을 유지한다.
    has_source_numbers = bool(fact_sentences(source_text, 1, require_korean=False))
    if not source_text.strip():
        conclusion = (f"미 연준이 「{_short(title, 110)}」 보도자료를 공개했습니다"
                      "(발표 시각과 본문은 원문에서 확인하지 못했습니다).")
        source_state = "unreadable"
    elif published:
        conclusion = f"미 연준이 {published_label} KST에 「{_short(title, 110)}」 보도자료를 공개했습니다."
        source_state = "ok" if (numbers or has_source_numbers) else "no_numbers"
    else:
        conclusion = f"미 연준이 「{_short(title, 110)}」 보도자료를 공개했습니다(발표 시각 미확인)."
        source_state = "ok" if (numbers or has_source_numbers) else "no_numbers"

    post = {
        "title": f"{gist}{extra}",
        "category": "macro",
        "source_name": "미 연방준비제도(Fed)",
        "source_grade": config.SOURCE_GRADES["primary"],
        "source_url": item["link"],
        "source_hash": sha256_url(item["link"]),
        "verified_at": verified_at,
        "market_impact": (
            f"{' · '.join(assets)} 관련 연준 발표. "
            + f"확인할 것 — {FED_CHECK.get(topic, FED_CHECK['general-macro'])}."
        ),
        "tags": _fed_tags(topic),
        "published_at": published_iso,
        "topic": topic,
        "importance": fed_importance(topic, item["link"], title),
    }
    return finalize_post(post, conclusion=conclusion, numbers=numbers, assets=assets,
                         source_state=source_state)


def _fed_tags(topic: str) -> list[str]:
    base = ["경제", "연준", "금리"]
    if topic in ("fomc-minutes", "fomc-statement"):
        base += ["FOMC", "나스닥", "BTC"]
    elif topic == "enforcement":
        base += ["은행", "규제"]
    elif topic == "regulation":
        base += ["규제", "금융주"]
    elif topic == "payments":
        base += ["은행", "핀테크"]
    elif topic == "discount-rate-minutes":
        base += ["은행", "유동성"]
    elif topic == "loan-thresholds":
        base += ["규제", "은행"]
    elif topic == "appraisal-exemption":
        base += ["규제", "모기지"]
    elif topic == "survey":
        base += ["은행"]
    return list(dict.fromkeys(base))


# ---------------------------------------------------------------- SEC EDGAR

# 감시 종목 — CIK·회사명은 2026-11-27 에 아래 두 원문을 실제로 조회해 확인했다.
#   https://www.sec.gov/files/company_tickers.json (ticker → CIK)
#   https://data.sec.gov/submissions/CIK{cik}.json (name·tickers·최근 제출 서식)
# name 은 SEC 가 돌려주는 표기 그대로 둔다(사명 변경 포함: MSTR = Strategy Inc).
SEC_COMPANIES = [
    {"cik": "0000320193", "name": "Apple Inc.", "name_ko": "애플", "ticker": "AAPL", "exchange": "Nasdaq", "sector": "미국주식"},
    {"cik": "0001045810", "name": "NVIDIA CORP", "name_ko": "엔비디아", "ticker": "NVDA", "exchange": "Nasdaq", "sector": "반도체"},
    {"cik": "0001318605", "name": "Tesla, Inc.", "name_ko": "테슬라", "ticker": "TSLA", "exchange": "Nasdaq", "sector": "미국주식"},
    {"cik": "0000789019", "name": "MICROSOFT CORP", "name_ko": "마이크로소프트", "ticker": "MSFT", "exchange": "Nasdaq", "sector": "미국주식"},
    {"cik": "0001018724", "name": "AMAZON COM INC", "name_ko": "아마존", "ticker": "AMZN", "exchange": "Nasdaq", "sector": "미국주식"},
    {"cik": "0001652044", "name": "Alphabet Inc.", "name_ko": "알파벳", "ticker": "GOOGL", "exchange": "Nasdaq", "sector": "미국주식"},
    {"cik": "0001326801", "name": "Meta Platforms, Inc.", "name_ko": "메타", "ticker": "META", "exchange": "Nasdaq", "sector": "미국주식"},
    {"cik": "0000002488", "name": "ADVANCED MICRO DEVICES INC", "name_ko": "AMD", "ticker": "AMD", "exchange": "Nasdaq", "sector": "반도체"},
    {"cik": "0001679788", "name": "Coinbase Global, Inc.", "name_ko": "코인베이스", "ticker": "COIN", "exchange": "Nasdaq", "sector": "크립토"},
    {"cik": "0001050446", "name": "Strategy Inc", "name_ko": "마이크로스트래티지", "ticker": "MSTR", "exchange": "Nasdaq", "sector": "크립토"},
]

MONTH_KO = {
    "January": 1, "February": 2, "March": 3, "April": 4, "May": 5, "June": 6,
    "July": 7, "August": 8, "September": 9, "October": 10, "November": 11, "December": 12,
}

FORM_META = {
    "8-K": ("수시공시", "기업의 주요 사건을 확인되는 즉시 공시하는 서식입니다."),
    "10-Q": ("분기 보고서", "분기 재무제표와 경영진 논의(MD&A)를 담은 정기 보고서입니다."),
    "10-K": ("연간 보고서", "연간 재무제표와 사업 구조·위험 요인을 담은 정기 보고서입니다."),
}

FORM8K_ITEMS = {
    "1.01": "주요 계약 체결",
    "1.05": "사이버 보안 사고",
    "2.01": "자산 취득·처분 완료",
    "2.02": "실적 및 재무 상태",
    "2.03": "직접 금융채무 발생",
    "2.04": "우발채무 발생",
    "2.05": "구조조정 비용",
    "3.01": "상장 유지 요건 미충족 통지",
    "3.02": "미등록 증권 판매",
    "4.02": "이전 재무제표 신뢰 불가",
    "5.01": "통제권 변경",
    "5.02": "임원·이사 선임 또는 사임",
    "5.03": "정관·회계연도 변경",
    "5.07": "주주총회 표결 결과",
    "7.01": "Regulation FD 공개",
    "8.01": "기타 주요 사건",
    "9.01": "재무제표 및 첨부서류",
}

# SEC 서식·8-K 항목별 '원문에서 확인할 항목' — 전망 문장 없이 사실만.
SEC_CHECK = {
    "2.02": "실적 자료의 매출·이익 수치와 직전 분기·전년 동기 비교",
    "1.01": "계약 상대·계약 기간·계약 금액",
    "2.01": "거래 대상·거래 금액·손익 반영 시점",
    "2.03": "조달 금액·금리·만기",
    "3.01": "통지 사유·시정 기간",
    "4.02": "재작성 대상 기간·사유",
    "5.01": "새 최대주주·지분율",
    "5.02": "선임·사임 인물과 사유",
    "7.01": "공개 경로·공개 내용",
    "8.01": "사건의 성격·규모",
    "9.01": "첨부된 재무제표·전시자료",
    "10-Q": "매출·영업이익·현금흐름의 직전 분기 대비 변화",
    "10-K": "부문별 매출과 위험 요인 문구의 전년 대비 변화",
    "default": "신고 항목·첨부 서류·접수 시각",
}

# 이전 이름은 다른 모듈·검증 스크립트가 참조할 수 있어 남긴다(값은 확인 항목으로 교체).
SEC_IMPACT = SEC_CHECK

# 요약 3번째 줄: 서식·항목별로 '원문에서 무엇을 확인해야 하는지'를 구체적으로 적는다.
SEC_DETAIL = {
    "2.02": "2.02(실적 및 재무 상태) 항목은 매출·이익 등 실적과 재무 상태를 다루는 공시입니다. 첨부된 실적 자료의 수치가 직전 분기와 비교할 대상입니다.",
    "1.01": "1.01(주요 계약 체결) 항목은 계약 상대·기간·금액을 담습니다. 계약 규모와 매출 인식 시점이 원문에서 확인할 항목입니다.",
    "2.01": "2.01(자산 취득·처분 완료) 항목은 거래 대상과 규모를 담습니다. 거래 금액과 손익 반영 시점이 원문에서 확인할 항목입니다.",
    "2.03": "2.03(직접 금융채무 발생) 항목은 조달 금액과 조건을 담습니다. 금리·만기가 재무비용 해석의 기준입니다.",
    "3.01": "3.01(상장 유지 요건 미충족 통지) 항목은 통지 사유와 시정 기간을 담습니다. 거래 정지·상장폐지 가능성이 확인할 항목입니다.",
    "4.02": "4.02(이전 재무제표 신뢰 불가) 항목은 재작성 대상 기간과 사유를 담습니다. 회계 처리 변경 범위가 확인할 항목입니다.",
    "5.01": "5.01(통제권 변경) 항목은 새 최대주주와 지분율을 담습니다. 경영진 교체 여부가 확인할 항목입니다.",
    "5.02": "5.02(임원·이사 선임 또는 사임) 항목은 인사와 사유를 담습니다. 후임·권한 변화가 확인할 항목입니다.",
    "7.01": "7.01(Regulation FD) 항목은 기업이 선택 공개한 정보를 담습니다. 공개 경로와 내용이 확인할 항목입니다.",
    "8.01": "8.01(기타 주요 사건) 항목은 위 항목에 속하지 않는 주요 사항을 담습니다. 사건의 성격과 규모가 확인할 항목입니다.",
    "10-Q": "10-Q는 분기 재무제표와 경영진 논의(MD&A)를 담습니다. 매출·영업이익·현금흐름의 직전 분기 대비 변화가 확인할 항목입니다.",
    "10-K": "10-K는 연간 재무제표와 사업 구조·위험 요인을 담습니다. 부문별 매출과 위험 요인 문구의 전년 대비 변화가 확인할 항목입니다.",
    "8-K": "8-K는 주요 사건을 수시로 공시하는 서식입니다. 신고 항목과 첨부 서류가 원문에서 확인할 항목입니다.",
}


def sec_index_url(cik: str, accession: str) -> str:
    cik_int = str(int(cik))
    nodash = accession.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{nodash}/{accession}-index.htm"


def company_label(company: dict) -> str:
    """제목용 표기 — 한글명이 티커와 같으면(AMD) 괄호를 두 번 쓰지 않는다."""
    name_ko = company.get("name_ko") or company["name"]
    ticker = company.get("ticker") or ""
    return name_ko if name_ko.strip().upper() == ticker.upper() else f"{name_ko}({ticker})"


def sec_post(company: dict, filing: dict, verified_at: str, source_text: str = "",
             exhibit_text: str = "") -> dict:
    """SEC 공시 1건 → 글. 본문(primary document)에서 읽은 수치만 핵심 수치로 쓴다."""
    form = filing["form"]
    form_ko, form_desc = FORM_META.get(form, ("공시", "미 SEC에 제출된 공시 서류입니다."))
    items = [i.strip() for i in (filing.get("items") or "").split(",") if i.strip()]
    item_labels = [FORM8K_ITEMS.get(i, f"항목 {i}") for i in items]
    report_date = filing.get("reportDate") or "-"
    filing_date = filing.get("filingDate") or "-"
    acceptance = filing.get("acceptanceDateTime") or ""
    published = None
    if acceptance:
        from datetime import datetime, timezone

        published = datetime.fromisoformat(acceptance.replace("Z", "+00:00")).astimezone(config.KST)
    published_label = config.fmt_kst(published, "%Y-%m-%d %H:%M") if published else f"{filing_date} (접수일)"

    impact_key = form
    if form == "8-K" and items:
        for code in items:
            if code in SEC_IMPACT:
                impact_key = code
                break
    name_ko = company.get("name_ko") or company["name"]
    sector = company.get("sector") or "미국주식"
    sector_phrase = f"{sector} 업종" if sector != "미국주식" else "미국주식 종목"
    assets = [company["ticker"], sector, "나스닥"] if sector != "미국주식" else [company["ticker"], "미국주식", "나스닥"]

    numbers = fact_or_figure(source_text, 2)
    # 표시 줄은 한국어만 쓰지만, '원문에 수치가 있었는가'로 하는 발행 판단은 예전 기준을 유지한다.
    has_source_numbers = bool(fact_sentences(source_text, 1, require_korean=False))
    what = f"{form}({form_ko})" + (f" · 신고 항목 {', '.join(item_labels)}" if item_labels else "")
    conclusion = (f"{company_label(company)}{josa_iga(company_label(company))} {filing_date} 미 SEC에 "
                  f"{what}를 제출했습니다.")
    if published:
        conclusion += f" 접수 시각 {published_label} KST."
    if not source_text.strip():
        source_state = "unreadable"
    else:
        source_state = "ok" if (numbers or has_source_numbers) else "no_numbers"

    post = {
        "title": f"{company_label(company)}, {form} {form_ko} 제출 ({filing_date})",
        "category": "us-stock",
        "source_name": "미 SEC EDGAR",
        "source_grade": config.SOURCE_GRADES["filing"],
        "source_url": filing.get("index_url") or sec_index_url(company["cik"], filing["accessionNumber"]),
        "source_hash": sha256_url(filing.get("index_url") or sec_index_url(company["cik"], filing["accessionNumber"])),
        "verified_at": verified_at,
        "market_impact": (
            f"{name_ko}({company['ticker']}) {form} 제출. "
            f"확인할 것 — {SEC_CHECK.get(impact_key, SEC_CHECK.get(form, SEC_CHECK['default']))}."
        ),
        "tags": list(dict.fromkeys([company["ticker"], "나스닥", "미국주식", sector, "공시"])),
        "published_at": config.iso_kst(published) if published else None,
        "topic": "earnings" if form == "8-K" and "2.02" in items else "filing",
        "importance": sec_importance(form, items),
    }
    # P1 정보 카드 — Item 번호별 한국어 정리 + 금액·이율·전환 조건 파싱.
    try:
        card, level = card_schema.sec_card(
            company, dict(filing, index_url=post["source_url"]), source_text, exhibit_text, verified_at)
    except Exception:  # noqa: BLE001 — 파싱 실패가 글 생성을 막지 않는다
        card = None
    if card:
        post = with_card(post, card, level)
        post["source_state"] = ("unreadable" if not source_text.strip() else
                                "ok" if any(n.get("actual") is not None for n in card["numbers"]) else "no_numbers")
        return post
    return finalize_post(post, conclusion=conclusion, numbers=numbers, assets=assets,
                         source_state=source_state)


# ---------------------------------------------------------------- 금감원 DART (OpenDART · 오늘의 공시 RSS)

def dart_post(row: dict, verified_at: str, source_text: str = "",
              same_type_12m: int | None = None) -> dict:
    """DART 공시 1건 → 글.

    OpenDART API 행(corp_name·report_nm·rcept_no·rcept_dt)과 '오늘의 공시' RSS 행이 같은 모양으로
    들어온다. 본문(공시 원문 뷰어)에서 읽은 수치만 핵심 수치로 쓰고, 못 읽으면 초안으로 보류한다.
    """
    corp = _clean(row.get("corp_name"))
    report = _clean(row.get("report_nm"))
    rcept_no = _clean(row.get("rcept_no"))
    rcept_dt = _clean(row.get("rcept_dt"))
    market = _clean(row.get("market"))
    market_label = DART_MARKET_LABELS.get(market, "")
    url = _clean(row.get("link")) or f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"

    published = row.get("published_kst")
    if not published and re.fullmatch(r"\d{8}", rcept_dt):
        from datetime import datetime

        published = datetime.strptime(rcept_dt, "%Y%m%d").replace(tzinfo=config.KST)
    published_label = config.fmt_kst(published, "%Y-%m-%d %H:%M") if published else "접수일 미확인"

    major_tags = dart_company_tags(corp)
    assets = [corp, "국내주식"] + ([market_label] if market_label else [])
    numbers = dart_key_numbers(source_text, 2)

    where = f"{market_label} " if market_label else ""
    conclusion = (f"{corp}{josa_iga(corp)} {published_label} KST에 금융감독원 전자공시(DART)에 "
                  f"{where}「{report}」{josa_eul(report)} 공시했습니다.")
    if not source_text.strip():
        source_state = "unreadable"
    else:
        source_state = "ok" if numbers else "no_numbers"

    post = {
        "title": f"{corp} {report}",
        "category": "kr-stock",
        "source_name": "금감원 DART",
        "source_grade": config.SOURCE_GRADES["primary"],
        "source_url": url,
        "source_hash": sha256_url(url),
        "verified_at": verified_at,
        "market_impact": dart_impact_line(corp, report, market_label),
        "tags": list(dict.fromkeys(
            [corp, "국내주식", "공시"] + ([market_label] if market_label else []) + major_tags)),
        "published_at": config.iso_kst(published) if published else None,
        "topic": "kr-filing",
        "importance": dart_importance(report),
    }
    # P1 정보 카드 — 원문 표 파싱 → 숫자·맥락·등급·중복 키. 카드가 없을 때만 옛 경로로 돌아간다.
    card = level = dedupe = None
    try:
        card, level, dedupe = card_schema.dart_card(
            dict(row, link=url, published_kst=published), source_text, verified_at,
            same_type_12m=same_type_12m)
    except Exception as exc:  # noqa: BLE001 — 파싱 실패가 글 생성 자체를 막지는 않는다
        card = None
    if card:
        post = with_card(post, card, level, dedupe)
        if not source_text.strip():
            source_state = "unreadable"
        else:
            source_state = "ok" if any(n.get("actual") is not None for n in card["numbers"]) else "no_numbers"
        post["source_state"] = source_state
        return post
    return finalize_post(post, conclusion=conclusion, numbers=numbers, assets=assets,
                         source_state=source_state)


# ---------------------------------------------------------------- 거래소 공지 (업비트·빗썸·바이낸스, PR #38)
# 거래지원(상장) · 거래지원 종료(상장폐지) · 입출금 중단/재개 · 네트워크 업그레이드처럼
# 시장 영향이 큰 공지만 고른다. 이벤트·에어드랍·점검 완료 안내는 수집 단계에서 버린다.

EXCHANGE_NAMES = {"upbit": "업비트", "bithumb": "빗썸", "binance": "바이낸스"}

EXCHANGE_KIND_LABELS = {
    "listing": "거래지원(상장)",
    "delisting": "거래지원 종료(상장폐지)",
    "deposit_withdrawal": "입출금 중단·재개",
    "network_upgrade": "네트워크 업그레이드",
    "maintenance": "점검·서비스 중단",
    "trading_warning": "거래 유의 종목",
    "general": "거래소 공지",
}

# 거래소 공지 유형별 '원문에서 확인할 항목' — 영향·전망 표현 대신 사실만.
# 공식 거시 발표처별 '원문에서 확인할 항목' — 전망 대신 원문 구성만 적는다.
MACRO_CHECK: tuple[tuple[str, str], ...] = (
    ("한국은행", "기준금리·물가·금융안정 판단 문구, 적용 시점"),
    ("경제분석국", "GDP·PCE 수치, 직전 발표 대비 수정 폭, 기준 기간"),
    ("BEA", "GDP·PCE 수치, 직전 발표 대비 수정 폭, 기준 기간"),
    ("노동통계국", "발표 수치, 직전 발표 대비 변화, 기준 기간"),
    ("노동부", "지표 수치, 직전 발표 대비 변화, 기준 기간"),
    ("증권거래위원회", "적용 대상, 시행 시점, 제안·최종규칙 구분"),
)

EXCHANGE_CHECK = {
    "listing": "상장·거래 개시 시각, 거래 유의 사항",
    "delisting": "거래지원 종료 시각, 출금 마감 시각",
    "deposit_withdrawal": "입출금 중단·재개 시각, 대상 네트워크",
    "network_upgrade": "입출금 중단 시각·재개 시각, 대상 네트워크",
    "maintenance": "점검 시작·정상화 시각",
    "trading_warning": "지정 사유, 지정 기간",
    "general": "공지 시각, 대상 자산, 적용 시점",
}

# 순서가 중요하다 — 상장폐지 → 유의 종목 → 상장 → 네트워크 → 점검 → 입출금 순으로 먼저 맞는 것을 고른다.
# ("네트워크 업그레이드로 인한 입출금 중단"은 네트워크 업그레이드로 분류한다)
EXCHANGE_KIND_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("delisting", ("거래지원 종료", "거래 지원 종료", "상장폐지", "상장 폐지", "delist",
                   "will remove", "removal of spot trading pairs", "remove trading pairs")),
    ("trading_warning", ("유의 종목", "유의 촉구", "investment warning", "monitoring tag")),
    ("listing", ("신규 거래지원", "거래지원 개시", "거래 지원", "디지털 자산 추가", "마켓 추가",
                 "will list", "new cryptocurrency listing", "trading pair")),
    ("network_upgrade", ("네트워크 업그레이드", "network upgrade", "hard fork", "contract swap",
                         "토큰 스왑", "메인넷 전환")),
    ("maintenance", ("시스템 점검", "서버 점검", "정기 점검", "system maintenance",
                     "scheduled upgrade", "order types will be cancelled")),
    ("deposit_withdrawal", ("입출금", "출금 일시", "입금 일시", "deposit", "withdrawal",
                            "wallet maintenance")),
)

# 끝난 점검·종료된 공지는 타임라인에서 제외한다.
EXCHANGE_HARD_SKIP = ("(완료", "완료)", "점검 완료", "종료)", "(종료",
                      "has completed", "(completed", "completed)", "is complete")
# 홍보성 문구 — 시장 이벤트 키워드가 하나도 없을 때만 의미가 있다.
EXCHANGE_SOFT_SKIP = ("이벤트", "에어드랍", "경품", "미션", "챌린지", "프로모션", "수수료 할인",
                      "event", "airdrop", "promotion", "campaign", "quiz", "learn & earn", "reward")


TICKER_PAREN_RE = re.compile(r"\(([A-Z0-9][A-Z0-9]{1,9})\)")
# 자산이 아니라 시간대·기술 약어인 괄호 표기.
EXCHANGE_NON_ASSET_TOKENS = {"UTC", "GMT", "KST", "API", "FAQ", "SEO", "VASP", "IOS", "ANDROID",
                            "BEP20", "BEP2", "ERC20", "TRC20", "SPL"}
TIME_IN_TEXT_RE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}|\d{1,2}/\d{1,2}")
USDT_PAIR_RE = re.compile(r"\b([A-Z0-9]{2,10}USDT)\b")
KR_TIME_RE = re.compile(r"\d{1,2}/\d{1,2}(?:\s*\d{1,2}:\d{2})?")
ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
PCT_RE = re.compile(r"\d+(?:\.\d+)?\s*%")


def exchange_notice_kind(title: str, category: str = "") -> str | None:
    """공지 제목으로 종류를 정한다. 시장 영향이 큰 종류가 아니면 None(=수집하지 않음)."""
    text = _clean(title)
    lowered = text.lower()
    if not text:
        return None
    if any(mark.lower() in lowered for mark in EXCHANGE_HARD_SKIP):
        return None
    if any(word in _clean(category) for word in ("이벤트", "Event")):
        return None
    for kind, keywords in EXCHANGE_KIND_RULES:
        if any(word.lower() in lowered for word in keywords):
            return kind
    return None


def exchange_notice_importance(kind: str, title: str = "") -> str:
    """상장·상폐는 S, 입출금 제한·네트워크·점검·유의 종목은 A."""
    if kind in ("listing", "delisting"):
        return "S"
    if kind in ("deposit_withdrawal", "network_upgrade", "maintenance", "trading_warning"):
        return "A"
    return config.IMPORTANCE_DEFAULT


def exchange_assets(title: str) -> list[str]:
    """공지 제목에서 대상 자산(티커)을 골라 낸다 — 괄호 표기 → USDT 페어 순."""
    text = _clean(title)
    found: list[str] = []
    for match in TICKER_PAREN_RE.finditer(text):
        token = match.group(1).strip()
        if token and token not in found and token not in EXCHANGE_NON_ASSET_TOKENS:
            found.append(token)
    if not found:
        for match in USDT_PAIR_RE.finditer(text):
            token = match.group(1).strip()
            if token not in found and token not in EXCHANGE_NON_ASSET_TOKENS:
                found.append(token)
    return found[:6]


def exchange_key_numbers(title: str, source_text: str = "") -> list[str]:
    """공지 제목의 일시·비율 → 본문 수치 순으로 핵심 수치를 고른다."""
    text = _clean(title)
    found: list[str] = []
    for pattern in (KR_TIME_RE, ISO_DATE_RE, PCT_RE):
        for match in pattern.finditer(text):
            token = match.group(0).strip()
            if token and token not in found:
                found.append(token)
    if not found:
        # 본문에서 일시가 적힌 문장을 먼저 본다(입출금 중단·재개 시각이 사건의 핵심이다).
        for sentence in split_sentences(source_text):
            if TIME_IN_TEXT_RE.search(sentence):
                found.append(_short(sentence, 170))
                break
    if not found:
        found = fact_sentences(source_text, 1)
    return found[:3]


def exchange_notice_post(item: dict, verified_at: str, source_text: str = "") -> dict:
    """거래소 공지 1건 → 코인 글.

    item: exchange(upbit/bithumb/binance) · title · url · published_kst · notice_id · category
    제목·공지 시각은 거래소 공식 피드에서 확인한 값이고, 본문을 읽었으면 그 수치를 핵심 수치로 보탠다.
    """
    exchange = str(item.get("exchange") or "").strip().lower()
    exchange_name = EXCHANGE_NAMES.get(exchange, exchange or "거래소")
    title = _clean(item.get("title"))
    url = _clean(item.get("url"))
    published = item.get("published_kst")
    kind = _clean(item.get("kind")) or exchange_notice_kind(title, _clean(item.get("category"))) or "general"
    label = EXCHANGE_KIND_LABELS.get(kind, "거래소 공지")
    assets = exchange_assets(title) or exchange_assets(source_text[:1200])
    numbers = exchange_key_numbers(title, source_text)
    when = config.fmt_kst(published, "%Y-%m-%d %H:%M") if published else None

    head = (f"{exchange_name}{josa_iga(exchange_name)} {when} KST에 「{title}」{josa_eul(title)} 공지했습니다."
            if when else
            f"{exchange_name}{josa_iga(exchange_name)} 「{title}」{josa_eul(title)} 공지했습니다(공지 시각 미확인).")
    asset_label = " · ".join(assets)
    tails = {
        "listing": (f"{asset_label}의 신규 거래지원(상장) 일정을 알리는 공지입니다." if asset_label
                    else "신규 거래지원(상장) 일정을 알리는 공지입니다."),
        "delisting": (f"{asset_label}의 거래지원 종료(상장폐지) 일정을 알리는 공지입니다." if asset_label
                      else "거래지원 종료(상장폐지) 일정을 알리는 공지입니다."),
        "deposit_withdrawal": (f"{asset_label}의 입출금 중단·재개 일정을 알리는 공지입니다." if asset_label
                               else "입출금 중단·재개 일정을 알리는 공지입니다."),
        "network_upgrade": (f"{asset_label}의 네트워크 업그레이드에 따른 입출금 일정 공지입니다." if asset_label
                            else "네트워크 업그레이드에 따른 입출금 일정 공지입니다."),
        "maintenance": (f"{asset_label}의 점검·서비스 중단 일정 공지입니다." if asset_label
                        else "점검·서비스 중단 일정 공지입니다."),
        "trading_warning": (f"{asset_label}의 거래 유의 종목 지정 공지입니다." if asset_label
                            else "거래 유의 종목 지정 공지입니다."),
        "general": f"{exchange_name}의 {label} 공지입니다.",
    }
    conclusion = f"{head} {tails.get(kind, tails['general'])}"

    subject = f"{asset_label} " if asset_label else ""
    impact = (f"{exchange_name} {subject}{EXCHANGE_KIND_LABELS.get(kind, '공지')}. "
              f"확인할 것 — {EXCHANGE_CHECK.get(kind) or EXCHANGE_CHECK['general']}.")
    if not numbers and when:
        numbers = [f"공지 {config.fmt_kst(published, '%m/%d %H:%M')}"]

    source_state = "ok" if (numbers and (assets or kind != "general")) else "no_numbers"
    tags = list(dict.fromkeys(
        assets + [exchange_name, "거래소 공지", "코인", label]))

    post = {
        "title": (title if title.lower().startswith(exchange_name.lower())
                  else f"{exchange_name} {title}"),
        "category": "coin",
        "source_name": exchange_name,
        "source_grade": config.SOURCE_GRADES["exchange_official"],
        "source_url": url,
        "source_hash": sha256_url(url),
        "verified_at": verified_at,
        "market_impact": impact,
        "tags": tags,
        "published_at": config.iso_kst(published) if published else None,
        "topic": "exchange-notice",
        "importance": exchange_notice_importance(kind, title),
    }
    try:
        card, level = card_schema.exchange_card(dict(item, kind=kind), source_text, verified_at)
    except Exception:  # noqa: BLE001
        card = None
    if card:
        post = with_card(post, card, level)
        # 대상 자산을 못 읽은 공지(점검·네트워크 등)는 카드의 affected 가 비어 있어
        # with_card 가 affected_assets 키를 만들지 않는다 — 여기서 KeyError 로 수집 전체가
        # 멈추던 회귀를 막는다(P1 카드 배포 뒤 빗썸·바이낸스 공지 수집 중단).
        post["affected_assets"] = assets or post.get("affected_assets") or []
        post["source_state"] = "ok" if numbers else "no_numbers"
        return post
    return finalize_post(post, conclusion=conclusion, numbers=numbers, assets=assets,
                         source_state=source_state)


# ---------------------------------------------------------------- 공식 거시·경제 RSS

# 2026-11-27 실측(HTTP 200 + XML 파싱 + 최신 항목 확인)으로 "지금 새 글이 올라오는" 피드만 등록한다.
#  - 접속 실패: 미 재무부(Treasury) RSS — 25초 타임아웃, 바이트 0 응답
#  - 새 항목 없음: 미 노동통계국(BLS) — 개별 보도자료 피드가 전부 0건, bls_latest.rss 는 고정 링크 1건
#  - RSS 미제공: 금융위원회(FSC) — /rss 경로가 404·HTML 오류 페이지
RSS_SOURCES: dict[str, dict] = {
    "bok": {
        "name": "한국은행",
        "url": "https://www.bok.or.kr/portal/bbs/B0000552/news.rss?menuNo=200690",
        "category": "macro",
        "topic": "kr-macro",
        "prefix": "한국은행",
        "verb": "공개했습니다",
        "tags": ["경제", "한국은행", "한국금리", "원화"],
        "assets": ["원화 환율", "국고채 금리", "코스피", "비트코인"],
        "detail": (
            "한국은행 보도자료는 기준금리·물가·금융안정에 대한 공식 판단과 통계를 담습니다. "
            "발표문의 핵심 문장과 수치, 적용 시점이 원문에서 확인할 항목입니다."
        ),
        "impact": (
            "한국은행 공식 발표. 확인할 것 — 기준금리 결정, 물가·금융안정 판단 문구, 적용 시점."
        ),
        "skip": ("채용", "입찰", "공모전", "경제교육", "언론보도해명"),
        "s_grade": ("통화정책방향", "기준금리", "금융통화위원회"),
    },
    "bea": {
        "name": "미 상무부 경제분석국",
        "url": "https://apps.bea.gov/rss/rss.xml",
        "category": "macro",
        "topic": "us-macro",
        "prefix": "미 경제분석국(BEA)",
        "verb": "발표했습니다",
        "tags": ["경제", "미국경제", "GDP", "PCE"],
        "assets": ["달러", "미 국채 10년물", "나스닥", "비트코인"],
        "detail": (
            "BEA 발표는 GDP·개인소득·개인소비지출(PCE) 등 미국 성장과 물가 지표를 담습니다. "
            "직전 발표 대비 수정 폭과 기준 기간이 원문에서 확인할 항목입니다."
        ),
        "impact": (
            "BEA 공식 발표. 확인할 것 — GDP·PCE 수치, 직전 발표 대비 수정 폭, 기준 기간."
        ),
        "skip": ("outdoor recreation", "arts and cultural", "marine economy", "travel and tourism",
                 "multinational enterprises", "direct investment", "international transactions"),
        "s_grade": ("gross domestic product", "gdp", "personal income and outlays",
                    "personal consumption expenditures"),
    },
    "dol": {
        "name": "미 노동부",
        "url": "https://www.dol.gov/rss/releases.xml",
        "category": "macro",
        "topic": "us-macro",
        "prefix": "미 노동부",
        "verb": "발표했습니다",
        "tags": ["경제", "미국경제", "고용", "물가"],
        "assets": ["달러", "미 국채금리", "나스닥", "비트코인"],
        "detail": (
            "미 노동부 발표는 고용·물가·실업수당 청구 등 미국 노동시장 지표를 담습니다. "
            "직전 발표 대비 변화와 기준 기간이 원문에서 확인할 항목입니다."
        ),
        "impact": (
            "미 노동부 공식 발표. 확인할 것 — 지표 수치, 직전 발표 대비 변화, 기준 기간."
        ),
        "skip": (),
        # 노동부 피드는 고용·물가·실업수당 지표만 받는다(나머지는 개별 사업장 단속 보도자료).
        "allow": ("unemployment insurance weekly claims", "consumer price index", "producer price index",
                  "employment situation", "job openings", "real earnings"),
        "s_grade": ("consumer price index", "employment situation"),
    },
    "sec_press": {
        "name": "미 증권거래위원회",
        "url": "https://www.sec.gov/news/pressreleases.rss",
        "category": "us-stock",
        "topic": "regulation",
        "prefix": "미 SEC",
        "verb": "공개했습니다",
        "tags": ["미국주식", "규제", "SEC", "크립토"],
        "assets": ["미국 증시", "가상자산(크립토)", "은행·핀테크"],
        "detail": (
            "미 SEC 보도자료는 규제·단속·제도 변경 발표를 담습니다. "
            "적용 대상과 시행 시점, 제안 단계인지 최종규칙인지가 원문에서 확인할 항목입니다."
        ),
        "impact": (
            "미 SEC 보도자료. 확인할 것 — 적용 대상, 시행 시점, 제안·최종규칙 구분."
        ),
        "skip": ("advisory committee", "sunshine act", "roundtable"),
        "limit": 3,   # 영문 제목 그대로 싣는 피드라 한 번에 많이 올리지 않는다
        "s_grade": ("final rule", "adopts", "approves"),
    },
}

# 원문 제목을 한국어로 확신할 수 있는 반복 지표만 한국어 라벨로 바꾼다(나머지는 원문 제목 유지).
RSS_TITLE_KO: dict[str, tuple[tuple[re.Pattern[str], str], ...]] = {
    "bea": (
        (re.compile(r"gross domestic product|^gdp"), "GDP 발표"),
        (re.compile(r"personal income and outlays"), "개인소득·소비지출(PCE) 발표"),
        (re.compile(r"personal consumption expenditures"), "PCE 물가 발표"),
        (re.compile(r"international trade in goods and services"), "무역수지(국제무역) 발표"),
    ),
    "dol": (
        (re.compile(r"unemployment insurance weekly claims"), "주간 실업수당 청구 건수"),
        (re.compile(r"consumer price index"), "소비자물가지수(CPI)"),
        (re.compile(r"producer price index"), "생산자물가지수(PPI)"),
        (re.compile(r"employment situation"), "고용상황 보고서"),
        (re.compile(r"job openings and labor turnover"), "JOLTS(구인·이직) 보고서"),
        (re.compile(r"real earnings"), "실질임금"),
    ),
}

QUARTER_WORDS = {"first": "1", "second": "2", "third": "3", "fourth": "4"}


def rss_period_ko(title: str) -> str:
    """원문 제목에 적힌 기간(분기·월)을 그대로 한국어 표기로 옮긴다. 없으면 빈 문자열."""
    text = title or ""
    m = re.search(r"(first|second|third|fourth|[1-4](?:st|nd|rd|th))\s+Quarter\s+(\d{4})", text, re.I)
    if m:
        quarter = QUARTER_WORDS.get(m.group(1).lower(), m.group(1)[0])
        return f"{m.group(2)}년 {quarter}분기"
    m = re.search(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})\b", text)
    if m:
        return f"{m.group(2)}년 {MONTH_KO.get(m.group(1))}월"
    return ""


def rss_skip(source_key: str, title: str) -> bool:
    """allow 가 있으면 그것부터 통과해야 하고, skip 에 걸리면 버린다."""
    src = RSS_SOURCES.get(source_key) or {}
    lowered = (title or "").lower()
    allow = src.get("allow") or ()
    if allow and not any(str(keyword).lower() in lowered for keyword in allow):
        return True
    return any(str(keyword).lower() in lowered for keyword in src.get("skip") or ())


def rss_importance(source_key: str, title: str) -> str:
    """금리 결정·CPI·GDP 처럼 시장 전체가 보는 발표만 S, 나머지 공식 발표는 A."""
    src = RSS_SOURCES.get(source_key) or {}
    lowered = (title or "").lower()
    return "S" if any(str(keyword).lower() in lowered for keyword in src.get("s_grade") or ()) else "A"


def rss_title(source_key: str, source: dict, raw_title: str) -> str:
    lowered = (raw_title or "").lower()
    for pattern, label in RSS_TITLE_KO.get(source_key, ()):
        if pattern.search(lowered):
            period = rss_period_ko(raw_title)
            return f"{source['prefix']}, {label}" + (f" ({period})" if period else "")
    text = _clean(raw_title)
    # 원문 제목이 이미 기관명으로 시작하면(SEC …) 그대로 인용한다.
    if source_key == "sec_press" and re.match(r"^sec\b", text, re.I):
        return _short(text, 110)
    if source_key == "dol":
        stripped = re.sub(r"^(the\s+)?(u\.?s\.?\s+)?department of labor\s*[-–—:]?\s*", "", text, flags=re.I)
        text = stripped or text
    return f"{source['prefix']}, {_short(text, 100)}"


def rss_post(source_key: str, item: dict, verified_at: str, source_text: str = "") -> dict:
    """공식 보도자료 RSS 항목 1건 → 글. 제목·시각·링크는 원문 그대로 쓰고 수치는 본문에서만 읽는다."""
    src = RSS_SOURCES[source_key]
    raw_title = _clean(item.get("title"))
    link = (item.get("link") or "").strip()
    published = item.get("published_kst")
    published_iso = config.iso_kst(published) if published else None
    published_label = config.fmt_kst(published, "%Y-%m-%d %H:%M") if published else None
    assets = list(src.get("assets") or src["tags"])
    numbers = fact_or_figure(source_text, 2)
    # 표시 줄은 한국어만 쓰지만, '원문에 수치가 있었는가'로 하는 발행 판단은 예전 기준을 유지한다.
    has_source_numbers = bool(fact_sentences(source_text, 1, require_korean=False))

    if published:
        conclusion = f"{src['name']}{josa_iga(src['name'])} {published_label} KST에 「{_short(raw_title, 110)}」를 {src['verb']}."
    else:
        conclusion = f"{src['name']}{josa_iga(src['name'])} 「{_short(raw_title, 110)}」를 {src['verb']}(발표 시각 미확인)."

    if not source_text.strip():
        source_state = "unreadable"
    else:
        source_state = "ok" if (numbers or has_source_numbers) else "no_numbers"

    post = {
        "title": rss_title(source_key, src, raw_title),
        "category": src["category"],
        "source_name": src["name"],
        "source_grade": config.SOURCE_GRADES["primary"],
        "source_url": link,
        "source_hash": sha256_url(link),
        "verified_at": verified_at,
        "market_impact": ((f"관련 자산: {' · '.join(assets)}. " if assets else "") + src["impact"]),
        "tags": list(dict.fromkeys(src["tags"])),
        "published_at": published_iso,
        "topic": src["topic"],
        "importance": rss_importance(source_key, raw_title),
    }
    result = finalize_post(post, conclusion=conclusion, numbers=numbers, assets=assets,
                           source_state=source_state)
    if not str(source_text or "").strip():
        # P0-4: 본문을 못 읽은 글은 빈 채로 발행하지 않고, 화면·운영 화면에 이유를 그대로 보인다.
        result["body_status"] = "본문 확인 중 — 공식 원문 접근이 막혀 대체 경로를 확인하고 있습니다."
    return result


# ---------------------------------------------------------------- 시장 급변 속보

# collect_market() 이 이미 긁어 온 실시간 수치가 기준선을 넘으면 그 자리에서 속보를 만든다.
# 숫자는 관측값만 쓰고, 같은 날 같은 조건은 1건으로 묶는다(market_shock_key).
SHOCK_PRICE_CHANGE_PCT = 3.0   # BTC·ETH 전일 종가 대비 변동률
SHOCK_KIMP_HIGH = 3.0          # 김치프리미엄 +3.0% 이상
SHOCK_KIMP_LOW = -0.5          # 김치프리미엄 -0.5% 이하(역프리미엄)
SHOCK_FNG_LOW = 15             # 공포탐욕 15 이하
SHOCK_FNG_HIGH = 75            # 공포탐욕 75 이상

SHOCK_RULES: tuple[dict, ...] = (
    {"id": "btc_drop", "kind": "price", "item": "btc_krw", "field": "delta", "op": "<=",
     "threshold": -SHOCK_PRICE_CHANGE_PCT, "symbol": "BTC", "move": "급락"},
    {"id": "btc_surge", "kind": "price", "item": "btc_krw", "field": "delta", "op": ">=",
     "threshold": SHOCK_PRICE_CHANGE_PCT, "symbol": "BTC", "move": "급등"},
    {"id": "eth_drop", "kind": "price", "item": "eth_krw", "field": "delta", "op": "<=",
     "threshold": -SHOCK_PRICE_CHANGE_PCT, "symbol": "ETH", "move": "급락"},
    {"id": "eth_surge", "kind": "price", "item": "eth_krw", "field": "delta", "op": ">=",
     "threshold": SHOCK_PRICE_CHANGE_PCT, "symbol": "ETH", "move": "급등"},
    {"id": "kimp_high", "kind": "kimp", "item": "kimchi_premium", "field": "value", "op": ">=",
     "threshold": SHOCK_KIMP_HIGH},
    {"id": "kimp_low", "kind": "kimp", "item": "kimchi_premium", "field": "value", "op": "<=",
     "threshold": SHOCK_KIMP_LOW},
    {"id": "fng_fear", "kind": "fng", "item": "fear_greed", "field": "value", "op": "<=",
     "threshold": SHOCK_FNG_LOW},
    {"id": "fng_greed", "kind": "fng", "item": "fear_greed", "field": "value", "op": ">=",
     "threshold": SHOCK_FNG_HIGH},
)


def _as_of_label(value: str | None) -> str:
    if not value:
        return "확인 불가"
    try:
        return config.fmt_kst(config.parse_kst(str(value)), "%m-%d %H:%M")
    except Exception:  # noqa: BLE001 — 형식이 낯설면 원문 문자열을 그대로 보여준다
        return str(value)


def market_shock_signals(payload: dict | None) -> list[dict]:
    """collect_market() 결과에서 기준선을 넘은 지표만 골라 돌려준다(관측값·출처·시각 포함)."""
    items = {i.get("key"): i for i in (payload or {}).get("items") or []
             if isinstance(i, dict) and i.get("key")}
    values = (payload or {}).get("values") or {}
    signals: list[dict] = []
    for rule in SHOCK_RULES:
        item = items.get(rule["item"])
        if not item:
            continue
        raw = item.get(rule.get("field", "value"))
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            continue
        observed = float(raw)
        if rule["op"] == ">=" and observed < rule["threshold"]:
            continue
        if rule["op"] == "<=" and observed > rule["threshold"]:
            continue
        signals.append({"rule": rule, "item": item, "observed": observed, "values": values})
    return signals


def daily_index_day(value: str | None) -> str | None:
    """하루 1번 갱신되는 지표의 관측 날짜(KST, YYYY-MM-DD). 15시간 빠른 표기를 막는 기준이다.

    Alternative.me 공포탐욕지수의 timestamp 는 UTC 00:00 이라 KST 로는 09:00 이다.
    자정(KST) 직후 실행하면 아직 전날 지수가 남아 있어, 그대로 발행하면 '어제 09:00' 글이
    오늘 올라온다. 그래서 지수가 가리키는 KST 날짜를 별도로 꺼내 쓴다.
    """
    if not value:
        return None
    try:
        return config.parse_kst(str(value)).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        return None


def market_shock_key(rule_id: str, verified_at: str, item: dict | None = None,
                     kind: str | None = None) -> str:
    """같은 날 같은 조건은 1건만 — 일자·조건으로 만든 고유 키.

    가격·김프처럼 수시로 바뀌는 지표는 '수집한 날' 기준(같은 날 여러 번 와도 1건).
    공포탐욕지수처럼 하루 1번 갱신되는 지표는 '지수가 가리키는 날' 기준이다.
    자정 직후 실행이 전날 지수를 오늘 날짜로 다시 발행하던 중복을 막는다.
    """
    day = daily_index_day((item or {}).get("as_of")) if kind == "fng" else None
    day = day or config.parse_kst(verified_at).strftime("%Y-%m-%d")
    return f"claredex-shock-{day}-{rule_id}"


def shock_importance(rule: dict, observed: float) -> str:
    """기준선을 크게 넘은 경우만 S, 기준선을 막 넘은 경우는 A."""
    if rule["kind"] == "price":
        return "S" if abs(observed) >= 5.0 else "A"
    if rule["kind"] == "kimp":
        return "S" if (observed >= 5.0 or observed <= -2.0) else "A"
    if rule["kind"] == "fng":
        return "S" if (observed <= 10 or observed >= 90) else "A"
    return "A"


def market_shock_post(signal: dict, verified_at: str) -> dict:
    """급변 신호 1건 → 속보 글. source_url 은 실제 관측 출처에 일자·조건 키를 프래그먼트로 붙인다."""
    rule = signal["rule"]
    item = signal["item"]
    observed = float(signal["observed"])
    key = market_shock_key(rule["id"], verified_at, item=item, kind=rule["kind"])
    base_url = (item.get("source_url") or config.WEB_URL).split("#")[0]
    source_url = f"{base_url}#{key}"
    as_of_label = _as_of_label(item.get("as_of"))
    bound = "이하" if rule["op"] == "<=" else "이상"

    if rule["kind"] == "price":
        symbol = rule["symbol"]
        display = item.get("display") or config.fmt_krw(float(item.get("value") or 0))
        title = f"{symbol}, 전일 종가 대비 {observed:+.2f}% {rule['move']} ({display})"
        conclusion = (f"{symbol}이 전일 종가 대비 {observed:+.2f}% {rule['move']}해 {display}에 거래됐습니다"
                      f" (관측 {as_of_label} KST).")
        numbers = [
            f"업비트 {symbol}/KRW 현재 {display}",
            f"전일 종가 대비 {observed:+.2f}% · 기준 {rule['threshold']:+.1f}% {bound}",
        ]
        assets = [f"{symbol}/KRW", "알트코인", "나스닥 성장주"]
        impact = (
            f"업비트 {symbol}/KRW 시세 관측값. 확인할 것 — 전일 종가 대비 {observed:+.2f}%, "
            "알트코인 낙폭, 김치프리미엄 변화."
        )
        tags = [symbol, rule["move"], "코인", "시세"]
    elif rule["kind"] == "kimp":
        values = signal.get("values") or {}
        display = item.get("display") or f"{observed:+.2f}%"
        basis_parts: list[str] = []
        if isinstance(values.get("btc_krw"), (int, float)):
            basis_parts.append(f"업비트 BTC {config.fmt_krw(float(values['btc_krw']))}")
        if isinstance(values.get("btc_usd"), (int, float)):
            basis_parts.append(f"BTC/USD ${float(values['btc_usd']):,.0f}")
        if isinstance(values.get("usdkrw"), (int, float)):
            basis_parts.append(f"USD/KRW {float(values['usdkrw']):,.1f}원")
        basis = " · ".join(basis_parts)
        note = item.get("note") or "업비트 BTC 원화가 ÷ (BTC/USD × USD/KRW) − 1"
        title = (f"김치프리미엄 {display}" +
                 (" — 국내가가 해외보다 낮은 역프리미엄" if observed < 0 else " — 국내가 프리미엄 확대"))
        conclusion = (f"김치프리미엄이 {display}로 기준선 {rule['threshold']:+.1f}% {bound}에 들어갔습니다"
                      f" (관측 {as_of_label} KST, {note} 기준).")
        numbers = [
            f"김치프리미엄 {display}" + (f" · {basis}" if basis else ""),
            f"기준 {rule['threshold']:+.1f}% {bound} · 관측값 {observed:+.2f}%",
        ]
        assets = ["BTC", "국내 크립토", "원화 수급"]
        impact = (
            "업비트 BTC 원화가 ÷ (BTC/USD × USD/KRW) − 1로 계산한 값. "
            "확인할 것 — 거래소 간 가격 차, USD/KRW, 역송금 물량."
        )
        tags = ["김치프리미엄", "BTC", "코인"] + (["역프리미엄"] if observed < 0 else [])
    else:  # 공포탐욕지수
        display = item.get("display") or str(int(observed))
        # 구간 이동(이탈)은 기준선을 넘은 값이 아니라서 제목·결론 문구를 따로 쓴다.
        suffix = str(rule.get("suffix") or f"{int(rule['threshold'])} {bound} 진입")
        phrase = str(rule.get("conclusion_phrase") or f"{int(rule['threshold'])} {bound} 진입했")
        title = f"공포탐욕지수 {display} — {suffix}"
        conclusion = (f"Alternative.me 공포탐욕지수가 {display}로 {phrase}"
                      f"습니다 (관측 {as_of_label} KST).")
        numbers = [f"공포탐욕지수 {display}", f"기준 {int(rule['threshold'])} {bound} · 관측값 {int(observed)}"]
        assets = ["비트코인", "크립토 심리", "김치프리미엄"]
        impact = (
            "Alternative.me 공포탐욕지수 원문. 확인할 것 — 지수 산정 항목별 값, 최근 7일 추세, "
            "김치프리미엄 변화."
        )
        tags = ["공포탐욕지수", "코인", "심리"]

    published = None
    try:
        # as_of 는 이미 KST(+09:00) 표기다. 시간대가 없는 값도 KST 로 해석한다.
        # (UTC 로 잘못 읽으면 9시간, 자정 직후 지수는 15시간 빠른 시각이 글이 된다)
        published = config.parse_kst(str(item.get("as_of") or ""))
    except Exception:  # noqa: BLE001
        published = None

    post = {
        "title": title,
        "category": "coin",
        "source_name": item.get("source") or "클레어덱스 시세",
        "source_grade": config.SOURCE_GRADES["market"],
        "source_url": source_url,
        "source_hash": sha256_url(source_url),
        "verified_at": verified_at,
        "market_impact": impact,
        "tags": tags,
        "published_at": config.iso_kst(published) if published else verified_at,
        "topic": "market-shock",
        "importance": shock_importance(rule, observed),
    }
    # 시세는 관측값 자체가 수치 근거다(원문 페이지 본문을 읽지 않아도 확인된 값).
    try:
        if rule.get("kind") == "price":
            card, level, stage_info = card_schema.coin_shock_card(
                signal, signal.get("values") or {},
                published_iso=post["published_at"], verified_at=verified_at,
                history=signal.get("history"), timeline=signal.get("timeline") or [],
                source_url=source_url)
            shock_info = stage_info
        elif rule.get("kind") == "kimp":
            card, level = card_schema.kimp_card(
                signal, signal.get("values") or {}, published_iso=post["published_at"],
                verified_at=verified_at, source_url=source_url)
            shock_info = {}
        else:
            card = card_schema.fng_widget_card(
                item, (signal.get("fng_stats") or {}).get("days"),
                (signal.get("fng_stats") or {}).get("next7"))
            level = card.get("importance") or "B"
            shock_info = {}
    except Exception:  # noqa: BLE001
        card = None
        shock_info = {}
    if card:
        post = with_card(post, card, level)
        post["source_state"] = "ok"
        if shock_info:
            post["shock_stage"] = shock_info
            post["shock_symbol"] = shock_info.get("symbol")
            post["shock_direction"] = shock_info.get("direction")
        return post
    return finalize_post(post, conclusion=conclusion, numbers=numbers, assets=assets,
                         source_state="ok" if numbers else "no_numbers")


# ---------------------------------------------------------------- 네이버 초안용

TOPIC_HOOKS = {
    "fomc-minutes": ("금리 경로 3줄 요약", ["연준", "FOMC", "의사록", "미국금리", "금리인하", "나스닥", "비트코인"]),
    "fomc-statement": ("금리 결정 3줄 요약", ["연준", "FOMC", "기준금리", "미국금리", "달러", "나스닥"]),
    "enforcement": ("규제 리스크 체크", ["연준", "제재", "은행주", "규제", "금융기관"]),
    "survey": ("자금시장 참고 지표", ["연준", "은행", "유동성", "자금시장", "지급준비금"]),
    "payments": ("결제 업권 영향", ["연준", "지급결제", "수수료", "핀테크", "은행"]),
    "regulation": ("규제 변화 체크", ["연준", "금융규제", "자본규제", "은행주", "리스크"]),
    "general-macro": ("경제 흐름 참고", ["연준", "경제", "미국경제", "금리", "시장"]),
    "kr-macro": ("한국은행 3줄 요약", ["한국은행", "기준금리", "금융통화위원회", "원화", "코스피", "국고채"]),
    "us-macro": ("미국 지표 3줄 요약", ["미국경제", "GDP", "PCE", "고용지표", "나스닥", "금리"]),
    "market-shock": ("급변 3줄 요약", ["비트코인", "김치프리미엄", "공포탐욕지수", "급등락", "시세", "코인"]),
    "earnings": ("실적 공시 3줄", ["실적", "공시", "미국주식", "SEC", "8-K", "어닝"]),
    "filing": ("공시 원문 3줄", ["공시", "SEC", "미국주식", "기업분석", "원문"]),
}

TAG_KEYWORD_MAP = {
    "BTC": "비트코인",
    "ETH": "이더리움",
    "NVDA": "엔비디아",
    "AAPL": "애플",
    "나스닥": "나스닥",
    "코스피": "코스피",
    "삼성전자": "삼성전자",
    "금리": "미국금리",
    "경제": "경제",
    "공시": "공시",
}


def _smart_cut(text: str, room: int) -> str:
    """문장 중간의 숫자·괄호를 잘라내지 않도록 경계에서 자른다."""
    if len(text) <= room:
        return text
    cut = text[:room]
    if "(" in cut and ")" not in cut[cut.rfind("("):]:
        cut = cut[: cut.rfind("(")]
    for sep in (")", "·", "—", ",", " "):
        idx = cut.rfind(sep)
        if idx >= max(10, room - 14):
            cut = cut[: idx + 1]
            break
    return cut.rstrip(" -—·,(")


def seo_title_for(post: dict) -> str:
    hook, _ = TOPIC_HOOKS.get(post.get("topic", "filing"), ("원문 요약", []))
    base = _clean(post["title"])
    title = f"{base} | {hook}"
    if len(title) > 50:
        title = f"{_smart_cut(base, 50 - len(hook) - 4)} | {hook}"
    return title


def keywords_for(post: dict) -> list[str]:
    _, base = TOPIC_HOOKS.get(post.get("topic", "filing"), ("", []))
    words: list[str] = []
    for tag in post.get("tags", []):
        kw = TAG_KEYWORD_MAP.get(tag)
        if kw:
            words.append(kw)
    words.extend(base)
    words.append("클레어덱스")
    words = list(dict.fromkeys(words))
    return words[:8] if len(words) >= 5 else list(dict.fromkeys(words + ["시장 브리핑", "투자 정보"]))[:8]


# ---------------------------------------------------------------- CTA 라이브러리

TELEGRAM_CTA = {
    "fomc-minutes": [
        "금리 결정의 배경은 회의록에서 더 구체적으로 드러납니다. 원문을 확인한 직후 정리한 3줄 요약과 다음 FOMC 일정은 텔레그램 채널에서 가장 먼저 받아보실 수 있습니다.",
        "이번 의사록에서 연준 위원들의 시각이 얼마나 달라졌는지, 발표 직후 요약해 전해드립니다. 실시간 알림은 텔레그램에서 켜두시면 놓치지 않습니다.",
        "회의록 한 줄이 금리 기대를 바꾸기도 합니다. 클레어덱스 텔레그램에서는 공식 발표를 확인하는 즉시 핵심만 추려 보내드립니다.",
        "FOMC 일정이 다가올수록 시장은 말보다 시간표에 민감해집니다. 발표 직후 요약과 다음 일정 알림을 텔레그램으로 받아보세요.",
        "금리와 유동성 관련 공식 발표는 확인 시각까지 함께 정리해 텔레그램에 올립니다. 필요할 때 바로 꺼내 보실 수 있습니다.",
    ],
    "fomc-statement": [
        "금리 결정문이 나온 직후의 첫 반응은 텔레그램 채널에서 가장 빠르게 전해드립니다.",
        "성명서 문구의 변화는 다음 회의 기대를 바꿉니다. 발표 즉시 요약해 텔레그램으로 보내드립니다.",
        "발표 시각에 맞춰 확인한 원문과 3줄 요약을 텔레그램에서 받아보실 수 있습니다.",
        "금리 발표 당일에는 알림을 켜두는 것이 가장 빠릅니다. 클레어덱스 텔레그램에서 실시간으로 전해드립니다.",
        "정책금리 결정과 함께 나온 문구까지 정리해 텔레그램 채널에 올립니다.",
    ],
    "enforcement": [
        "금융기관 제재는 업권 전체의 규제 온도를 보여줍니다. 이런 공식 발표를 실시간으로 받아보시려면 텔레그램 채널을 이용해 주세요.",
        "제재·시정조치 소식은 보도보다 원문이 빠릅니다. 클레어덱스 텔레그램에서 확인 즉시 알려드립니다.",
        "은행·금융기관 관련 공식 조치는 텔레그램에서 가장 먼저 정리해 전해드립니다.",
        "규제 관련 속보를 놓치지 않으려면 텔레그램 알림을 켜두세요.",
    ],
    "survey": [
        "은행들의 자금 관리 방식은 시장 유동성을 읽는 단서가 됩니다. 이런 자료가 나올 때마다 텔레그램으로 요약해 보내드립니다.",
        "숫자 뒤의 배경까지 확인한 요약은 텔레그램 채널에서 받아보실 수 있습니다.",
        "자금시장 관련 공식 자료를 빠르게 확인하고 싶다면 텔레그램 채널을 구독해 주세요.",
    ],
    "payments": [
        "지급결제 수수료와 제도 변화는 은행·핀테크 수익성에 연결됩니다. 관련 공식 발표는 텔레그램에서 요약해 전해드립니다.",
        "결제 업권 제도 변화 소식을 실시간으로 받아보시려면 텔레그램을 이용해 주세요.",
        "생활 속 금융에 영향을 주는 제도 변경도 원문 기준으로 정리해 텔레그램에 올립니다.",
    ],
    "regulation": [
        "규제 변화는 업권의 비용 구조를 바꿉니다. 공식 발표가 나오는 즉시 텔레그램으로 정리해 보내드립니다.",
        "금융규제 관련 발표는 원문 확인이 먼저입니다. 클레어덱스 텔레그램에서 핵심만 빠르게 받아보세요.",
        "규제·감독 관련 소식을 놓치지 않도록 텔레그램 알림을 활용해 보세요.",
    ],
    "general-macro": [
        "경제 지표 공식 발표는 확인 즉시 3줄로 정리해 텔레그램에 올립니다.",
        "시장에 영향을 줄 수 있는 공식 자료를 빠르게 받아보시려면 텔레그램 채널을 구독해 주세요.",
        "발표 원문과 확인 시각을 함께 담아 텔레그램으로 전해드립니다.",
    ],
    "kr-macro": [
        "한국은행 발표는 원화·국고채·코스피에 바로 닿습니다. 확인 즉시 3줄로 정리해 텔레그램에 올립니다.",
        "기준금리와 물가 판단 문구의 변화는 텔레그램 채널에서 가장 먼저 받아보실 수 있습니다.",
        "국내 경제 지표 발표를 놓치지 않으려면 텔레그램 알림을 켜두세요.",
    ],
    "us-macro": [
        "미국 GDP·물가·고용 지표는 발표 직후 달러와 나스닥을 움직입니다. 핵심만 텔레그램으로 보내드립니다.",
        "발표 시각에 맞춰 원문과 확인 시각을 함께 정리해 텔레그램에 올립니다.",
        "미국 지표 발표일에는 알림을 켜두는 것이 가장 빠릅니다. 클레어덱스 텔레그램에서 받아보세요.",
    ],
    "market-shock": [
        "급등락은 몇 분 안에 끝나는 경우가 많습니다. 기준선을 넘은 순간 텔레그램으로 먼저 알려드립니다.",
        "김프·공포탐욕·시세 급변은 관측 수치와 시각까지 함께 텔레그램에 올립니다.",
        "내가 정한 기준선을 넘으면 문자와 텔레그램으로 알려드립니다. 클레어덱스에서 비상벨을 켜두세요.",
        "시세 급변 속보는 확인 즉시 한 줄로 정리해 텔레그램 채널에 올립니다.",
    ],
    "earnings": [
        "실적 공시는 숫자보다 먼저 확인한 사람이 유리합니다. 원문 확인 직후 핵심을 텔레그램으로 보내드립니다.",
        "분기 실적이 나오는 날에는 알림 속도가 중요합니다. 클레어덱스 텔레그램에서 실시간으로 받아보세요.",
        "실적 발표와 함께 제출된 공시까지 한 번에 정리해 텔레그램에 올립니다.",
        "실적 시즌에는 관심 종목 공시를 놓치기 쉽습니다. 텔레그램 알림으로 챙겨보세요.",
    ],
    "filing": [
        "공시 원문은 길고 어렵습니다. 확인한 내용만 골라 3줄로 정리해 텔레그램에 올립니다.",
        "관심 종목의 공시가 올라오면 바로 알림을 받아보고 싶다면 텔레그램 채널을 이용해 주세요.",
        "SEC·DART 공시 소식을 원문 링크와 함께 텔레그램에서 빠르게 확인하실 수 있습니다.",
        "서류 한 줄이 다음 날 주가를 바꾸기도 합니다. 접수된 공시를 확인하는 즉시 텔레그램으로 알려드립니다.",
        "어려운 공시도 원문에서 확인한 핵심만 3줄로 정리해 텔레그램에 올립니다.",
    ],
}

WEB_CTA = {
    "fomc-minutes": [
        "금리와 유동성 흐름을 더 길게 읽고 싶다면 클레어덱스 인사이트의 경제 해설을 함께 보세요.",
        "원문 링크와 확인 시각까지 남긴 속보 아카이브는 클레어덱스 웹에서 검색하실 수 있습니다.",
        "연준 발표를 시계열로 비교해 보고 싶다면 클레어덱스의 공식 일정 페이지를 확인해 보세요.",
        "이번 회의록이 남긴 질문은 클레어덱스 웹의 심층 인사이트에서 이어서 다룹니다.",
        "관심 자산을 등록해 두면 같은 주제의 속보만 모아서 클레어덱스 웹에서 보실 수 있습니다.",
    ],
    "fomc-statement": [
        "금리 결정의 배경과 다음 일정은 클레어덱스 웹에서 한눈에 정리해 볼 수 있습니다.",
        "발표 이후 시장 해석은 클레어덱스 인사이트에서 더 자세히 다룹니다.",
        "관심 자산을 등록하면 금리 관련 속보만 모아 클레어덱스 웹에서 확인하실 수 있습니다.",
        "성명서 원문과 과거 발표를 함께 비교하려면 클레어덱스 아카이브를 이용해 보세요.",
    ],
    "enforcement": [
        "업권 규제 흐름을 정리한 글은 클레어덱스 웹의 공시·규제 코너에서 보실 수 있습니다.",
        "관심 자산을 등록해 두면 관련 공식 발표만 모아 클레어덱스 웹에서 확인하실 수 있습니다.",
        "제재와 규제 관련 아카이브는 클레어덱스에서 키워드로 검색할 수 있습니다.",
    ],
    "survey": [
        "자금시장 지표를 함께 보고 싶다면 클레어덱스 웹의 시장 지표 위젯을 확인해 보세요.",
        "관련 공식 자료의 원문 링크는 클레어덱스 아카이브에 정리되어 있습니다.",
        "은행·유동성 관련 해설은 클레어덱스 인사이트에서 이어집니다.",
    ],
    "payments": [
        "결제·수수료 구조를 다룬 해설은 클레어덱스 웹에서 확인하실 수 있습니다.",
        "업권별 규제 변화는 클레어덱스의 공시·정책 아카이브에 정리해 두었습니다.",
        "생활 금융 관련 공식 발표는 클레어덱스 웹에서 검색해 보세요.",
    ],
    "regulation": [
        "규제 변화가 업권에 미치는 영향은 클레어덱스 인사이트에서 더 자세히 다룹니다.",
        "관련 공식 문서 원문은 클레어덱스 웹의 자료실에 모아 두었습니다.",
        "관심 자산별 규제 속보는 클레어덱스 웹에서 필터로 확인하실 수 있습니다.",
    ],
    "general-macro": [
        "경제 지표와 공식 일정은 클레어덱스 웹에서 한 화면에 정리해 볼 수 있습니다.",
        "더 깊은 해설과 지난 발표 아카이브는 클레어덱스 인사이트에서 확인하세요.",
        "관심 자산을 등록하면 관련 속보만 모아 클레어덱스 웹에서 받아보실 수 있습니다.",
    ],
    "kr-macro": [
        "한국은행 발표와 국내 금리·물가 지표는 클레어덱스 웹에서 함께 볼 수 있습니다.",
        "관심 자산을 등록하면 원화·코스피 관련 속보만 모아 받아보실 수 있습니다.",
        "지난 한국은행 발표 아카이브는 클레어덱스 웹에서 시계열로 확인하세요.",
    ],
    "us-macro": [
        "미국 지표 발표 일정은 클레어덱스 웹의 공식 일정에서 미리 확인하실 수 있습니다.",
        "지표 발표 뒤 시장 해석은 클레어덱스 인사이트에서 더 자세히 다룹니다.",
        "관심 자산을 등록하면 나스닥·비트코인 관련 지표 속보만 모아 볼 수 있습니다.",
    ],
    "market-shock": [
        "김프·공포탐욕·롱숏 수치는 클레어덱스 웹 상단 지표에서 실시간으로 확인하실 수 있습니다.",
        "내 기준선을 넘을 때 웹 푸시로 받으려면 클레어덱스에서 비상벨을 설정해 보세요.",
        "급등락 이후 흐름은 클레어덱스 웹의 시세·지표 화면에서 이어서 볼 수 있습니다.",
    ],
    "earnings": [
        "실적 발표의 세부 수치와 비교는 클레어덱스 웹의 공시 아카이브에서 확인하실 수 있습니다.",
        "관심 종목을 등록해 두면 실적·공시 속보만 모아 클레어덱스 웹에서 보실 수 있습니다.",
        "실적 시즌 해설은 클레어덱스 인사이트에서 이어서 읽어보세요.",
        "실적 발표 뒤 비교 포인트는 클레어덱스 웹에서 시계열로 확인하실 수 있습니다.",
        "발표된 공시 원문과 함께 업종 해설은 클레어덱스 인사이트에서 이어집니다.",
    ],
    "filing": [
        "공시 원문을 읽는 방법은 클레어덱스의 공시 읽기 가이드에서 확인하실 수 있습니다.",
        "관심 종목을 등록하면 새 공시가 올라올 때 클레어덱스 웹에서 바로 확인하실 수 있습니다.",
        "지난 공시 아카이브는 클레어덱스 웹에서 기업명으로 검색해 보세요.",
        "공시가 나온 뒤 무엇을 먼저 봐야 하는지는 클레어덱스 웹의 공시 읽기 가이드에 정리해 두었습니다.",
        "같은 기업의 과거 공시까지 비교하려면 클레어덱스 아카이브를 이용해 보세요.",
    ],
}

# 블로그 본문 하단 고지: 투자 유의 문구만 남긴다.
# ("웨일파트너스는 유사투자자문업 신고를 준비 중입니다." 같은 신고 상태 문구는 넣지 않는다 — 2026-11-24 사용자 요청으로 영구 삭제)
COMPLIANCE_HTML = (
    f'<p style="font-size:12px;color:#8a877c;line-height:1.7;border-top:1px solid #e6e1d5;padding-top:12px;">'
    + "<br>".join(config.LEGAL_NOTICES)
    + f"<br>{config.DISCLAIMER} 본 콘텐츠의 수치와 인용은 아래 원문 출처에서 확인한 내용만 사용했습니다."
    "</p>"
)


# ---------------------------------------------------------------- 인사이트 순서도 (상세 모달)
# 상세 모달의 네온 '아하!' 순서도는 저장된 글에서 그대로 계산한다.
# DB 스키마를 바꾸지 않으므로 이미 수집된 글과 새로 수집되는 글 모두에 같은 규칙이 적용된다.
# 4단계는 항상 같은 질문에 답한다: 무엇이 발생했나 → 핵심은 무엇인가 → 시장에 어떻게 닿나 → 지금 무엇을 보나

FLOW_LABELS = ("공시·발표 발생", "핵심 포인트", "시장·수급 파급", "지금 확인할 지표")

# 공시 항목별로 '원문에서 지금 확인할 지표'를 구체적으로 적는다.
SEC_FLOW_CHECK = {
    "2.02": "첨부 실적 자료의 매출·EPS, 직전 분기 대비 변화, 시간외 주가 반응",
    "1.01": "계약 상대·기간·금액, 매출 인식 시점, 수주 잔고 변화",
    "2.01": "거래 금액과 손익 반영 시점, 인수 대상의 매출 기여도",
    "2.03": "조달 금액·금리·만기, 이자비용과 부채비율 변화",
    "2.05": "구조조정 비용 규모, 현금 유출 시점, 가이던스 수정 여부",
    "3.01": "통지 사유와 시정 기간, 거래 정지·상장폐지 가능성",
    "4.02": "재작성 대상 기간과 사유, 감사 의견 변화",
    "5.01": "새 최대주주와 지분율, 경영진 교체 여부",
    "5.02": "후임 인사와 권한 변화, 전략 연속성 문구",
    "5.07": "안건별 찬반 비율, 이사 선임 결과",
    "7.01": "공개 경로와 내용, 회사가 밝힌 사업 영향 범위",
    "8.01": "사건의 성격과 규모, 회사가 밝힌 영향 범위",
    "10-Q": "매출·영업이익·현금흐름의 직전 분기 대비 변화, 가이던스 유지 여부",
    "10-K": "부문별 매출과 위험 요인 문구의 전년 대비 변화, 자사주·배당 정책",
    "13F": "신규 편입·축소 종목과 총 운용자산 변화",
}

FED_FLOW_CHECK = {
    "fomc-minutes": "미 10년물 금리 · 달러인덱스 · 나스닥 선물 · BTC 24시간 변동",
    "fomc-statement": "정책금리 결정, 성명 문구 변화, 미 10년물·나스닥 선물 반응",
    "enforcement": "제재 대상 기관 주가, 같은 업권 규제 비용 인식",
    "survey": "SOFR·단기 국채 금리, 은행 조달 비용",
    "payments": "적용 시점과 대상 기관, 결제 업권 수수료 구조",
    "regulation": "최종규칙인지 제안 단계인지, 시행 시점과 은행주 반응",
    "general-macro": "원문 주소의 발표 유형, 달러·금리 반응",
    "discount-rate-minutes": "지역별 권고 할인율, 단기 자금시장 금리",
    "loan-thresholds": "기준 금액, 시행일, 소비자금융 업권 반영 시점",
    "appraisal-exemption": "기준 금액, 적용 시점, 모기지 업권 실무 변화",
}


def _flow_family(post: dict) -> str:
    topic = str(post.get("topic") or "").strip()
    category = str(post.get("category") or "").strip()
    title = str(post.get("title") or "")
    upper = title.upper()
    if topic == "market-shock":
        return "market-shock"
    if "13F" in upper:
        return "sec"
    if topic in ("earnings", "filing"):
        return "dart" if category == "kr-stock" else "sec"
    source_name = str(post.get("source_name") or "")
    fed_source = ("연준" in source_name or "연방준비제도" in source_name
                  or "Federal Reserve" in source_name)
    if topic.startswith("fomc") or "FOMC" in upper or "연방준비제도" in title or "연준" in title:
        # 제목·topic 이 명시적으로 연준이면 연준 순서도 (FOMC·연준 보도자료).
        return "fed"
    if topic == "kr-macro" or "한국은행" in title:
        return "bok"
    if topic == "us-macro":
        return "us-macro"
    # FED_IMPACT 의 topic 키(regulation 등)는 다른 기관(SEC·BEA) 보도자료에도 쓰인다.
    # 출처가 연준일 때만 '연준' 순서도로 보낸다(예: SEC 보도자료가 '미 연준'으로 표시된 오류).
    if topic in FED_IMPACT:
        return "fed" if fed_source else ("sec" if category == "us-stock" else "us-macro")
    if category == "coin":
        return "coin"
    if category == "kr-stock":
        return "kr-stock"
    if category == "macro":
        return "macro"
    return "generic"


def _flow_cut(text: str, limit: int = 120) -> str:
    text = _clean(text)
    if len(text) <= limit:
        return text
    cut = text[:limit].rstrip()
    for sep in (". ", "다. ", "·", ",", " "):
        idx = cut.rfind(sep)
        if idx >= limit * 0.55:
            return cut[: idx + len(sep)].rstrip(" ·,") + ("…" if not cut[: idx + len(sep)].endswith(".") else "")
    return cut + "…"


def _flow_items(post: dict) -> list[str]:
    """요약 줄에서 8-K 신고 항목 코드를 뽑는다.

    수집기가 적는 '신고 항목: 실적 및 재무 상태, 재무제표 및 첨부서류' 같은 한글 라벨과
    '2.02(실적 및 재무 상태) 항목은 …' 같은 상세 줄을 모두 읽어 항목 코드로 되돌린다.
    """
    label_to_code = {label: code for code, label in FORM8K_ITEMS.items()}
    lines = _as_lines(post.get("summary_lines"))
    codes: list[str] = []
    for line in lines:
        if "신고 항목:" not in line:
            continue
        raw = line.split("신고 항목:", 1)[1]
        for chunk in re.split(r",", raw):
            chunk = _clean(chunk)
            if not chunk:
                continue
            if re.match(r"^\d{2}\.\d{2}$", chunk):
                codes.append(chunk)
                continue
            if chunk in label_to_code:
                codes.append(label_to_code[chunk])
                continue
            # 라벨 안에 '·'가 들어가는 경우('임원·이사 선임 또는 사임')가 있어, 통째로 매칭되지 않을 때만 나눈다.
            for part in re.split(r"·", chunk):
                part = _clean(part)
                if part and part in label_to_code:
                    codes.append(label_to_code[part])
    for line in lines:
        match = re.match(r"^(\d{2}\.\d{2})\(", line)
        if match:
            codes.append(match.group(1))
    seen: list[str] = []
    for code in codes:
        if code not in seen:
            seen.append(code)
    return seen


def _as_lines(value) -> list[str]:
    if isinstance(value, list):
        return [_clean(str(v)) for v in value if str(v or "").strip()]
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.startswith("["):
            try:
                loaded = json.loads(text)
            except Exception:  # noqa: BLE001 — 깨진 JSON 은 한 줄로 취급
                return [_clean(text)]
            if isinstance(loaded, list):
                return [_clean(str(v)) for v in loaded if str(v or "").strip()]
        return [_clean(text)]
    return []


def _flow_steps(family: str, post: dict) -> tuple[str, str, list[str]]:
    """family → (배지 문구, 한 줄 '아하' 문장, 4단계 본문)."""
    title = _clean(post.get("title"))
    summary = _as_lines(post.get("summary_lines"))
    impact = _clean(post.get("market_impact"))
    source = _clean(post.get("source_name")) or "공식 원문"
    marquee = next((line for line in summary if line and not line.startswith("원문 제목:")), title)
    topic = str(post.get("topic") or "")

    if family == "sec":
        form_match = re.search(r"\b(8-K|10-K|10-Q|13F(?:-HR)?|S-1|DEF 14A)\b", title.upper())
        form = form_match.group(1) if form_match else "공시"
        form_ko = {"8-K": "수시공시", "10-Q": "분기 보고서", "10-K": "연간 보고서",
                   "13F": "기관 보유내역", "13F-HR": "기관 보유내역", "S-1": "증권신고서",
                   "DEF 14A": "주주총회 위임장"}.get(form, "공시")
        codes = _flow_items(post)
        deduped = [code for code in codes if code != "9.01"] or codes
        check_key = deduped[0] if deduped else form
        filed = ""
        date_match = re.search(r"\((\d{4}-\d{2}-\d{2})\)", title)
        if date_match:
            filed = f" · 접수일 {date_match.group(1)}"
        item_labels = []
        if deduped:
            for code in deduped[:2]:
                item_labels.append(f"{code} {FORM8K_ITEMS.get(code, '기타 사항')}")
        step2 = (
            f"신고 항목 {' · '.join(item_labels)} — 숫자와 조건이 그대로 담기는 지점"
            if item_labels else
            f"{form}({form_ko})가 담은 핵심 항목과 첨부 서류가 판단의 출발점"
        )
        return (
            f"SEC {form} · {form_ko}",
            "공시 원문의 숫자 하나가 시간외 주가와 같은 업종 수급을 먼저 움직입니다.",
            [
                f"{_flow_cut(title.split(',')[0], 40)} · {form}({form_ko}) 미 SEC EDGAR 제출{filed}",
                step2,
                _flow_cut(impact or SEC_IMPACT.get(check_key, SEC_IMPACT.get(form, "")), 130),
                SEC_FLOW_CHECK.get(check_key) or SEC_FLOW_CHECK.get(form)
                or "신고 항목과 첨부 서류, 직전 보고서 대비 변화",
            ],
        )

    if family == "fed":
        kind = topic if topic in FED_IMPACT else "general-macro"
        kind_label = {"fomc-minutes": "FOMC 의사록", "fomc-statement": "FOMC 성명",
                      "enforcement": "제재·시정조치", "survey": "은행 조사",
                      "payments": "지급결제", "regulation": "금융규제",
                      "discount-rate-minutes": "할인율 의사록",
                      "loan-thresholds": "소액 대출 기준",
                      "appraisal-exemption": "감정평가 면제"}.get(kind, "연준 보도자료")
        step2 = {
            "fomc-minutes": "위원별 금리 전망과 '인하·동결·인상' 논의 강도가 다음 회의 기대를 바꿉니다",
            "fomc-statement": "정책금리 결정과 성명 문구 변화 — 직전 회의와 달라진 문장이 핵심",
            "enforcement": "제재 대상 기관과 사유, 부과된 조치의 범위",
            "survey": "은행의 유동성·자금 관리 응답에서 읽히는 단기 자금시장 수요",
            "payments": "수수료·서비스 제도와 적용 시점",
            "regulation": "규제 내용과 적용 범위, 최종규칙·제안 단계 여부",
            "discount-rate-minutes": "지역연준이 권고한 할인율과 반대 의견 여부",
            "loan-thresholds": "규제가 적용되는 기준 금액과 시행일",
            "appraisal-exemption": "감정평가를 면제하는 소액 대출 기준 금액",
            "general-macro": "발표 유형(규제·조사·지급결제·행사)에 따라 파급력이 달라집니다",
        }.get(kind, "발표문의 핵심 문장과 수치, 적용 시점")
        return (
            f"연준 · {kind_label}",
            "연준 문장 하나가 달러·금리·위험자산의 할인율 가정을 한 번에 바꿉니다.",
            [
                f"{source}의 {kind_label} 발표가 공개 — 발표 시각과 원문 유형 확인",
                step2,
                _flow_cut(impact or FED_IMPACT.get(kind, ""), 130),
                FED_FLOW_CHECK.get(kind, "미 10년물 금리 · 달러인덱스 · 나스닥 · BTC 반응"),
            ],
        )

    if family == "bok":
        return (
            "한국은행 · 국내 금리",
            "기준금리와 물가 판단 문구가 원화·국고채·코스피를 같은 방향으로 밀어냅니다.",
            [
                f"한국은행이 공식 보도자료를 공개 — {_flow_cut(marquee, 90)}",
                "기준금리 결정과 물가·금융안정 판단 문구에서 직전 발표와 달라진 문장",
                _flow_cut(impact, 130),
                "국고채 3년·10년 금리, 원/달러 환율, 코스피 외국인 수급",
            ],
        )

    if family == "us-macro":
        return (
            "미 지표 · 매크로",
            "예상치와의 차이가 방향보다 먼저 — 발표 숫자와 컨센서스의 간격이 관건입니다.",
            [
                f"미 공식 기관이 지표를 발표 — {_flow_cut(marquee, 90)}",
                "발표치가 시장 예상치와 얼마나 벌어졌는지, 직전 발표 대비 방향",
                _flow_cut(impact, 130),
                "발표치 vs 예상, 달러인덱스, 미 10년물 금리, 나스닥 선물",
            ],
        )

    if family == "market-shock":
        pct = re.search(r"([+-]\d+(?:\.\d+)?)%", title)
        pct_text = f"{pct.group(1)}%" if pct else "기준선 돌파"
        if "김치프리미엄" in title:
            badge = "김프 · 관측"
            step1 = f"김치프리미엄 {pct_text} 관측 — 국내가와 해외가의 가격 차이"
            step2 = "속보 기준선(+3.0% / -0.5%) 대비 어디에 있는지, 프리미엄이 벌어지는 속도"
            check = "업비트 BTC 가격 · BTC/USD · USD/KRW, 역프리미엄 지속 여부"
            aha = "김프는 국내 수급과 환율이 동시에 만들 — 환율만 움직여도 숫자가 바뀝니다."
        elif "공포탐욕" in title:
            badge = "공포탐욕 · 심리"
            step1 = f"공포탐욕지수 {pct_text} 관측 — 투자 심리 구간"
            step2 = "극단 구간(공포 15 이하·탐욕 75 이상)에 들어섰는지, 지수가 꺾이는지"
            check = "지수 추이, BTC 24시간 거래량, 김프 동반 움직임"
            aha = "심리 지수는 바닥과 꼭대기에서만 의미가 커집니다 — 극단 구간의 지속 시간을 봅니다."
        else:
            badge = "시세 급변 · 관측"
            symbol = "BTC" if "BTC" in title.upper() else ("ETH" if "ETH" in title.upper() else "코인")
            move = "급락" if "급락" in title or pct_text.startswith("-") else "급등"
            step1 = f"{symbol} 전일 종가 대비 {pct_text} {move} 관측 — 업비트 원화 시세"
            step2 = f"속보 기준선 ±3.0%를 넘었는지, {move} 폭이 확대되는지"
            check = "김치프리미엄, 24시간 거래대금, 미결제약정·청산 규모"
            aha = "급등락은 몇 분 안에 끝납니다 — 가격보다 청산과 거래량이 먼저 움직입니다."
        return (
            badge,
            aha,
            [step1, step2, _flow_cut(impact, 130), check],
        )

    if family == "dart":
        return (
            "DART · 국내 공시",
            "국내 공시는 장 마감 후에도 다음 거래일 수급을 먼저 정해 둡니다.",
            [
                f"{source} 공시 접수 — {_flow_cut(marquee, 90)}",
                "보고서 유형(정기·주요사항)에 따라 확인할 항목이 달라집니다 — 금액·일정·사유",
                _flow_cut(impact, 130),
                "매출·영업이익·부채비율, 공시 후 거래량과 외국인 수급",
            ],
        )

    if family == "coin":
        return (
            "코인 · 시세",
            "코인은 같은 뉴스에도 환율과 국내 수급이 겹쳐 가격이 두 번 움직입니다.",
            [
                f"{source} — {_flow_cut(marquee, 90)}",
                "공식 발표·시세 중 무엇이 원인인지, 숫자가 관측값인지 발표값인지",
                _flow_cut(impact, 130) or "국내 크립토 시장과 나스닥 성장주 심리에 함께 닿을 수 있습니다.",
                "BTC 도미넌스, 김치프리미엄, 24시간 거래대금",
            ],
        )

    if family == "kr-stock":
        return (
            "국내주식 · 공시",
            "국내 종목은 공시 하나로 다음 거래일 수급이 다시 정해집니다.",
            [
                f"{source} — {_flow_cut(marquee, 90)}",
                "공시 사유와 금액·일정 — 원문에 적힌 그대로인지",
                _flow_cut(impact, 130),
                "거래량·외국인 수급, 동종 업종 주가 반응",
            ],
        )

    if family == "macro":
        return (
            "경제 · 공식 발표",
            "지표 하나보다 '예상과의 차이'가 금리와 달러를 움직입니다.",
            [
                f"{source} 공식 발표 — {_flow_cut(marquee, 90)}",
                "발표치와 예상치의 간격, 직전 발표 대비 방향",
                _flow_cut(impact, 130),
                "발표치 vs 예상, 금리·달러 반응, 관련 자산 수급",
            ],
        )

    return (
        f"{_clean(post.get('category_label')) or '속보'}",
        "공식 원문에서 확인된 사실만으로 인과를 따라가면 판단이 빨라집니다.",
        [
            f"{source} 공식 발표 확인 — {_flow_cut(marquee, 90)}",
            "원문에 적힌 수치와 조건, 직전 발표와 달라진 부분",
            _flow_cut(impact, 130) or "관련 자산 심리와 수급에 닿을 수 있습니다.",
            "발표치, 직전 대비 변화, 시장 가격 반응",
        ],
    )


def build_flowchart(post: dict) -> dict:
    """글 1건 → 상세 모달용 4단계 순서도.

    반환: {"kind": family, "badge": "SEC 8-K · 수시공시", "aha": "한 줄 통찰",
           "steps": [{"n":1,"label":"공시·발표 발생","text":"..."} × 4]}
    """
    family = _flow_family(post)
    badge, aha, texts = _flow_steps(family, post)
    # P0-7: 1단계는 '어느 출처의 발표인지'로 시작한다 — flow 1단계 출처명 = source_name.
    #   (예: SEC 보도자료인데 '미 연준의 발표'로 시작하던 오표기를 막는다)
    source_name = _clean(post.get("source_name"))
    if source_name and texts and source_name not in _clean(texts[0]):
        texts = [f"{source_name} — {_clean(texts[0])}"] + list(texts[1:])
    steps = []
    for idx, label in enumerate(FLOW_LABELS):
        text = _clean(texts[idx]) if idx < len(texts) else ""
        steps.append({"n": idx + 1, "label": label, "text": text or "원문에서 확인한 내용을 정리 중입니다."})
    return {"kind": family, "badge": _clean(badge), "aha": _clean(aha), "steps": steps}


# ---------------------------------------------------------------- 글 고유 주소 (PR #41)
# 검색·공유가 해시(#post-<id>)에 묶이지 않도록 글마다 서버 렌더링 주소를 준다.
#   · /p/<id>            — 대표(정규) 주소. sitemap·canonical·공유 모두 이 주소를 쓴다.
#   · /p/<id>-<slug>     — 같은 글의 읽기 쉬운 주소(슬러그는 무시하고 같은 글로 연다).
PERMALINK_PREFIX = "/p/"


def permalink_path(post: dict | None) -> str:
    """글의 정규 경로 — `/p/<id>`. 글 번호가 없으면 빈 문자열."""
    try:
        post_id = int((post or {}).get("id"))
    except (TypeError, ValueError):
        return ""
    return f"{PERMALINK_PREFIX}{post_id}"


def permalink_url(post: dict | None) -> str:
    """글의 정규 절대 주소 — 공유·SNS·sitemap 이 같은 값을 쓴다."""
    path = permalink_path(post)
    return f"{config.PUBLIC_BASE_URL}{path}" if path else ""


def permalink_slug(post: dict | None, limit: int = 40) -> str:
    """제목에서 읽기 쉬운 슬러그를 만든다(주소에 붙여도 같은 글로 열린다).

    한글은 그대로 두고 주소에서 의미가 없는 문자만 덜어 낸다.
    """
    title = _clean((post or {}).get("title"))
    slug = re.sub(r"[^0-9A-Za-z가-힣]+", "-", title).strip("-")
    return _short(slug, limit).strip("-")


def post_delay_minutes(post: dict | None) -> float | None:
    """원문 발표 시각 → 게시 시각 지연(분). 두 시각이 모두 확인된 글만 계산한다.

    추측하지 않는다: 한쪽이라도 없거나 시각을 읽지 못하면 None.
    """
    post = post or {}
    published = _parse_iso_any(post.get("published_at"))
    created = _parse_iso_any(post.get("created_at"))
    if not published or not created:
        return None
    return round((created - published).total_seconds() / 60.0, 1)


def _parse_iso_any(value: object):
    from datetime import datetime

    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


# ---------------------------------------------------------------- 국내 공시 유형 (PR #41)
# '오늘 국내 공시 N건' 요약은 공시 제목(원문 공시명)만으로 유형을 나눈다 — 지어내지 않는다.
KR_FILING_TYPES: tuple[tuple[str, str], ...] = (
    ("buyback", "자사주"),
    ("rights", "유상증자·CB"),
    ("contract", "수주·공급계약"),
    ("earnings", "실적"),
    ("control", "지배구조·M&A"),
    ("risk", "상장·감사 리스크"),
    ("other", "기타"),
)
KR_FILING_LABELS = dict(KR_FILING_TYPES)
KR_FILING_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("risk", ("상장폐지", "관리종목", "감사의견", "횡령", "배임", "회생절차", "파산", "부도")),
    ("buyback", ("자기주식", "자사주", "주식소각", "주식 소각", "소각결정")),
    ("rights", ("유상증자", "무상증자", "전환사채", "신주인수권", "교환사채", "제3자배정", "주식발행")),
    ("contract", ("단일판매", "공급계약", "수주", "판매·공급계약")),
    ("earnings", ("잠정", "실적", "영업(잠정)", "매출액또는손익구조")),
    ("control", ("최대주주", "합병", "분할", "영업양수", "영업양도", "주식교환", "지분변동")),
)


def kr_filing_type(title: str | None) -> str:
    """공시 제목 → 유형 키(KR_FILING_TYPES). 어디에도 맞지 않으면 'other'."""
    text = _clean(title)
    if not text:
        return "other"
    for key, keywords in KR_FILING_RULES:
        if any(word in text for word in keywords):
            return key
    return "other"


def kr_filing_type_label(key: str) -> str:
    return KR_FILING_LABELS.get(str(key or ""), KR_FILING_LABELS["other"])


# ---------------------------------------------------------------- 3초 결론 백필 (PR #41)
# 품질 엔진(PR #37) 이전에 쌓인 글은 conclusion 이 비어 있다. 저장된 제목·요약·원문 시각만으로
# 결론·핵심 수치·영향 자산을 다시 세운다. 원문에 없는 사건·수치·전망은 만들지 않는다.

# '확인할 항목' 같은 안내문은 사건 문장이 아니다(결론으로 쓰지 않는다).
_BACKFILL_META_RE = re.compile(
    r"(확인할 항목|원문에서 확인이 필요|원문에서 확인하세요|참고 자료|확인 포인트|비교할 대상)", re.I
)
_KEYWORD_SENTENCE_RE = re.compile(
    r"(발표|공개|공지|안내|제출|결정|체결|진입|이탈|돌파|급락|급등|상승|하락|기록|확정|개시|중단|철회|선정)", re.I
)
# 단위가 없어도 사건을 보여 주는 수치 — 지수·금리·환율 값.
_INDEX_VALUE_RE = re.compile(
    r"(?:지수|지표|금리|환율|김프|김치프리미엄|프리미엄|종가|가격|비율)\s*[:：]?\s*-?\d", re.I
)
# 자산 이름이 아니지만 대문자 약어라 종목처럼 보이는 말.
_TICKER_DENY = {"DART", "SEC", "FOMC", "CPI", "PCE", "GDP", "IPO", "ETF", "SOFR", "BEA", "BLS", "DOL"}


def _backfill_conclusion_sentence(post: dict) -> str:
    """저장된 요약에서 '사건을 말하는 첫 문장'을 고른다. 없으면 빈 문자열."""
    title = _clean(post.get("title"))
    for line in [str(x) for x in (post.get("summary_lines") or [])]:
        text = _clean(line)
        if len(text) < 20 or len(text) > 200:
            continue
        if boilerplate_hits(text) or _BACKFILL_META_RE.search(text):
            continue
        if text.startswith("원문 제목:") or text.startswith("접수번호"):
            continue
        if not (text.endswith(("다.", "다", "습니다.", "입니다.", "습니다", "입니다"))):
            continue
        if HIGH_SIGNAL_NUM_RE.search(text) or _INDEX_VALUE_RE.search(text) or _KEYWORD_SENTENCE_RE.search(text):
            return text if text.endswith((".", "다", "요")) else text + "."
    return ""


def _backfill_source_conclusion(post: dict) -> str:
    """출처 유형(SEC·DART·연준)에서 결론 문장을 다시 세운다 — 제목·발표 시각만 쓴다."""
    title = _clean(post.get("title"))
    source = _clean(post.get("source_name"))
    category = str(post.get("category") or "")
    published = _parse_iso_any(post.get("published_at"))
    published_label = config.fmt_kst(published, "%Y-%m-%d %H:%M") if published else ""
    stamp = f"{published_label} KST에 " if published_label else ""

    if "SEC" in source:
        match = re.match(r"^(?P<who>[^,]+),\s*(?P<rest>.+?)\s*\((?P<date>\d{4}-\d{2}-\d{2})\)\s*$", title)
        if match:
            who = match.group("who").strip()
            rest = re.sub(r"\s*제출$", "", match.group("rest").strip()).strip()
            day = match.group("date")
            if not rest:
                return ""
            return (f"{who}{josa_iga(who)} {day} 미 SEC에 "
                    f"{rest}{josa_eul(rest)} 제출했습니다.")
        return ""
    if category == "kr-stock" or "DART" in source.upper() or "전자공시" in source:
        match = re.match(r"^(?P<who>[^,]+),\s*(?P<report>.+)$", title)
        if match:
            who = match.group("who").strip()
            report = re.sub(r"\s*\(\d{4}-\d{2}-\d{2}\)\s*$", "", match.group("report")).strip()
            if not report:
                return ""
            return (f"{who}{josa_iga(who)} {stamp}금융감독원 전자공시(DART)에 "
                    f"「{report}」 공시를 제출했습니다.")
        return ""
    if "연준" in source or "Fed" in source:
        if not title:
            return ""
        return f"미 연방준비제도(Fed)가 {stamp}「{title}」 보도자료를 공개했습니다."
    return ""


def _backfill_numbers(post: dict, conclusion: str) -> list[str]:
    """요약·제목에서 사건을 보여 주는 수치 문장을 고른다(결론 문장은 뺀다)."""
    picked: list[str] = []
    seen: set[str] = {normalize_sentence(conclusion)}
    for line in [str(x) for x in (post.get("summary_lines") or [])]:
        text = _clean(line)
        if not text or len(text) > 200:
            continue
        if normalize_sentence(text) in seen or boilerplate_hits(text):
            continue
        if _BACKFILL_META_RE.search(text) or text.startswith("원문 제목:") or text.startswith("접수번호"):
            continue
        if not (HIGH_SIGNAL_NUM_RE.search(text) or _INDEX_VALUE_RE.search(text)):
            continue
        seen.add(normalize_sentence(text))
        picked.append(text if text.endswith((".", "다", "요")) else _short(text, 150))
        if len(picked) >= 2:
            return picked
    if picked:
        return picked
    # 문장 단위 수치가 없으면 단위가 붙은 숫자 토큰만 남긴다(연도·날짜·접수번호는 '핵심 수치'가 아니다).
    tokens = [n.strip() for n in extract_numbers(title_and_summary(post), limit=8)]
    comma_amount = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")
    unit_re = re.compile(r"(%|퍼센트|bp|포인트|원|달러|조|억|만|배|건|명|개)")
    keep: list[str] = []
    for token in tokens:
        if re.fullmatch(r"(?:19|20)\d{2}", token):
            continue
        if unit_re.search(token) or comma_amount.fullmatch(token):
            keep.append(token)
    return keep[:3]


def title_and_summary(post: dict) -> str:
    return " ".join([str(post.get("title") or "")] + [str(x) for x in (post.get("summary_lines") or [])])


# 영향 자산을 읽을 때 쓰는 이름 목록 — 사이트가 쓰는 표기 그대로만 인정한다.
ASSET_VOCABULARY: tuple[str, ...] = tuple(dict.fromkeys(
    list(config.WATCHLIST_ASSETS)
    + ["나스닥", "코스피", "코스닥", "달러", "미 국채금리", "미 국채 10년물", "국채",
       "비트코인", "이더리움", "은행주", "미국 은행주", "금융지주", "회사채", "반도체",
       "모기지", "카드·캐피탈", "단기 자금시장(SOFR)", "단기 자금시장", "위험자산"]
))


def _backfill_assets(post: dict) -> list[str]:
    """제목·요약·해석·태그에 실제로 적힌 자산 이름만 모은다(추측 금지)."""
    category = str(post.get("category") or "")
    topic = str(post.get("topic") or "")
    assets: list[str] = []
    source = str(post.get("source_name") or "")
    if topic in FED_ASSETS and ("연준" in source or "연방준비제도" in source or "Fed" in source):
        assets += list(FED_ASSETS[topic])
    tags = [str(t) for t in (post.get("tags") or []) if str(t).strip()]
    for tag in tags:
        if tag in ASSET_VOCABULARY or tag in config.WATCHLIST_ASSETS:
            assets.append(tag)
    text = " ".join([str(post.get("title") or ""), " ".join(str(x) for x in (post.get("summary_lines") or [])),
                     str(post.get("market_impact") or "")])
    for ticker in re.findall(r"\(([A-Z]{2,5})\)", text):
        if ticker not in _TICKER_DENY:
            assets.append(ticker)
    for name in ASSET_VOCABULARY:
        # 한 글자 이름은 다른 낱말(금융·금리)에 섞여 들어가므로 두 글자 이상만 본다.
        if len(name) > 1 and name in text:
            assets.append(name)
    if category == "kr-stock":
        for name in ("삼성전자", "SK하이닉스"):
            if name in text:
                assets.append(name)
    out: list[str] = []
    for asset in assets:
        asset = _clean(asset)
        if not asset or asset in out:
            continue
        # '미 국채'와 '국채'처럼 같은 대상을 두 번 세지 않는다.
        if any(asset in kept or kept in asset for kept in out):
            continue
        out.append(asset)
    return out[:4]


def build_backfill_conclusion(post: dict) -> dict | None:
    """기존 글 1건 → {conclusion, key_numbers, affected_assets} 또는 None.

    실제 사건·수치가 저장된 값에서 확인되지 않으면 None 을 돌려 아무것도 바꾸지 않는다.
    """
    if not isinstance(post, dict):
        return None
    title = _clean(post.get("title"))
    if len(title) < 8:
        return None
    conclusion = _backfill_source_conclusion(post) or _backfill_conclusion_sentence(post)
    if not conclusion:
        return None
    if boilerplate_hits(conclusion):
        return None
    numbers = _backfill_numbers(post, conclusion)
    assets = _backfill_assets(post)
    return {"conclusion": _short(conclusion, 220), "key_numbers": numbers, "affected_assets": assets}


BACKFILL_MARKER_KEY = "migration:conclusion_backfill_v41"


def backfill_existing_posts(conn=None, *, force: bool = False) -> dict:
    """conclusion 이 빈 기존 글을 3초 결론·핵심 수치·영향 자산으로 채운다(멱등).

    - 이미 채워진 글은 건드리지 않는다.
    - 품질 점수·경고는 채운 뒤 같은 엔진(evaluate_quality)으로 다시 계산한다.
    - DB 마다 한 번만 돈다(표식). force=True 면 다시 훑되 채워진 글은 그대로 둔다.
    """
    import db  # 순환 임포트 방지: 호출 시점에만 가져온다

    if conn is None:
        with db.session() as owned:
            return backfill_existing_posts(owned, force=force)

    stats = {"considered": 0, "filled": 0, "skipped": 0, "errors": 0, "ran": False}
    if not force:
        row = conn.execute("SELECT value FROM site_settings WHERE key = ?",
                           (BACKFILL_MARKER_KEY,)).fetchone()
        if row and str(row["value"] or "").strip():
            return stats

    rows = conn.execute(
        "SELECT id, title, category, source_name, source_url, topic, summary_lines, "
        "market_impact, tags, published_at, verified_at, created_at, conclusion, key_numbers, "
        "affected_assets FROM posts WHERE conclusion IS NULL OR TRIM(conclusion) = ''"
    ).fetchall()
    stats["considered"] = len(rows)
    stats["ran"] = True
    filled_ids: list[int] = []
    for row in rows:
        post = dict(row)
        try:
            post["summary_lines"] = json.loads(post.get("summary_lines") or "[]")
            post["tags"] = json.loads(post.get("tags") or "[]")
        except Exception:  # noqa: BLE001 — 깨진 JSON 은 백필 대상에서 뺀다
            stats["skipped"] += 1
            continue
        try:
            built = build_backfill_conclusion(post)
        except Exception:  # noqa: BLE001 — 한 건 실패가 나머지를 막지 않는다
            stats["errors"] += 1
            continue
        if not built:
            stats["skipped"] += 1
            continue
        conn.execute(
            "UPDATE posts SET conclusion = ?, key_numbers = ?, affected_assets = ? WHERE id = ?",
            (built["conclusion"],
             json.dumps(built["key_numbers"], ensure_ascii=False),
             json.dumps(built["affected_assets"], ensure_ascii=False),
             int(post["id"])),
        )
        filled_ids.append(int(post["id"]))
        stats["filled"] += 1

    if filled_ids:
        # 품질 재계산 — 글 전체 문장 빈도를 한 번만 세고 채운 글만 다시 채점한다.
        every = conn.execute(
            "SELECT id, title, summary_lines, market_impact, published_at, key_numbers, conclusion "
            "FROM posts"
        ).fetchall()
        corpus: list[dict] = []
        for row in every:
            item = dict(row)
            for key in ("summary_lines", "key_numbers"):
                try:
                    item[key] = json.loads(item.get(key) or "[]")
                except Exception:  # noqa: BLE001
                    item[key] = []
            corpus.append(item)
        repeat_counts = sentence_repeat_counts(corpus)
        scored = {int(p["id"]): p for p in corpus if int(p["id"]) in set(filled_ids)}
        for post_id, post in scored.items():
            report = evaluate_quality(post, repeat_counts=repeat_counts)
            conn.execute(
                "UPDATE posts SET quality_score = ?, quality_flags = ? WHERE id = ?",
                (report["score"], json.dumps(report["flags"], ensure_ascii=False), post_id),
            )
    # 한 번 돌았다는 표식 — 단, 채울 글 자체가 없었던 실행은 표식을 남기지 않는다
    # (나중에 옛 글이 복구·이전되면 그때 다시 훑을 수 있게).
    if stats["considered"]:
        conn.execute(
            "INSERT INTO site_settings (key, value, updated_at, updated_by) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (BACKFILL_MARKER_KEY, config.iso_kst(), config.iso_kst(), "backfill_v41"),
        )
    conn.commit()
    return stats
