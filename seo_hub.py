"""v96 — 날짜·시각 고정 SEO 요약 스니펫과 공시 유형별 검색 허브.

검색엔진(구글·네이버)이 스니펫으로 가져갈 수 있도록 주요 페이지의 **첫 문단**에
실제 DB 값으로 만든 날짜·시각 고정 요약을 서버가 직접 렌더링한다(JS 없이 curl 로도 보인다).

원칙
  · 숫자는 DB에 있는 값만 쓴다 — 0건이면 0건이라고 쓴다(지어낸 수치 금지).
  · 매수·매도 권유, 수익 보장, 과장 표현은 쓰지 않는다(사실·원문·시각만).
  · 공시 유형은 원문 공시명(content.kr_filing_type)과 카드 유형(card.type)만으로 나눈다.

라우트
  GET /disclosure/<slug>   유형별 허브 6종 — rights · contract · buyback · earnings · control · risk
  GET /disclosures/<slug>  같은 화면(별칭). canonical 은 /disclosure/<slug>.

스니펫 블록
  페이지 HTML 의 `<!--ssr:seo-snippet--> … <!--/ssr:seo-snippet-->` 안을 이 모듈이 채운다.
  (index · briefing · calculator). 글 페이지(/p/<id>)는 build_post_snippet() 을 쓴다.
"""
from __future__ import annotations

import html
import json
import re
import time
from datetime import datetime, timedelta
from typing import Any, Iterable

import config

# ---------------------------------------------------------------- 공시 유형 6종
# brief 의 순서(유상증자·CB → 수주·공급계약 → 자사주 → 실적 → 지배구조·M&A → 상장·감사 리스크)
HUB_ORDER: tuple[str, ...] = ("rights", "contract", "buyback", "earnings", "control", "risk")
HUB_PATH_PREFIX = "/disclosure/"
SNIPPET_OPEN, SNIPPET_CLOSE = "<!--ssr:seo-snippet-->", "<!--/ssr:seo-snippet-->"
SNIPPET_RE = re.compile(re.escape(SNIPPET_OPEN) + r".*?" + re.escape(SNIPPET_CLOSE), re.DOTALL)

HUBS: dict[str, dict[str, Any]] = {
    "rights": {
        "label": "유상증자·CB",
        "full": "유상증자·전환사채(CB)",
        "title": "유상증자·전환사채(CB) 공시 실시간 요약 | 오늘 접수 원문 숫자 | 클레어덱스",
        "h1": "유상증자·전환사채(CB) 공시 실시간 요약",
        "lede": "새 주식을 찍어 자금을 받는 공시(유상증자)와 나중에 주식으로 바뀔 수 있는 회사채(CB)를 "
                "한자리에 모았습니다. 발행 규모와 희석률, 발행가액을 원문 숫자로 확인하세요.",
        "definition": "유상증자는 회사가 새 주식을 발행해 자금을 받는 공시입니다. 전환사채(CB)는 "
                      "정해진 기간 안에 주식으로 바꿀 수 있는 회사채로, 전환되면 그때 주식 수가 늘어납니다. "
                      "둘 다 발행 주식 수가 늘어 기존 주주 1주의 지분율이 낮아질 수 있는 공시입니다.",
        "checks": (
            ("발행 금액과 신주 수",
             "얼마를, 몇 주로 받는지. 자금 사용 목적(시설·운영·채무상환)도 원문에 함께 적혀 있습니다."),
            ("기존 주식 대비 희석률",
             "신주 수 ÷ 발행주식총수. CB는 전환 가능 주식 수로 계산합니다. 규모가 클수록 희석 부담도 커집니다."),
            ("발행가액·전환가액",
             "현재 주가와 비교한 할인율, 납입일과 전환청구 기간. 할인율이 크면 발행 조건이 불리한 쪽입니다."),
        ),
        "faq": (
            ("유상증자는 왜 주가에 부담이 되나요?",
             "발행 주식 수가 늘면 기존 주주 1주가 회사 전체에서 차지하는 비율이 낮아지기 때문입니다. "
             "실제 부담은 발행 규모와 발행가액(할인율), 자금 사용 목적으로 판단합니다."),
            ("전환사채(CB)와 유상증자는 무엇이 다른가요?",
             "유상증자는 지금 새 주식을 발행해 자금을 받고, CB는 회사채를 먼저 발행한 뒤 정해진 기간에 "
             "주식으로 전환될 수 있습니다. 전환이 되면 그때 발행 주식 수가 늘어납니다."),
            ("공시에서 희석률은 어떻게 계산하나요?",
             "신주 발행 수량 ÷ 기존 발행주식총수로 계산합니다. CB는 전환 가능 주식 수를 기준으로 봅니다. "
             "클레어덱스는 원문에 적힌 수치만 표시하고 추정치를 만들지 않습니다."),
            ("오늘 접수된 유상증자·CB 공시는 어디서 보나요?",
             "이 페이지 아래 목록에 금감원 DART에 접수된 최신 공시가 표시됩니다. 각 행을 누르면 "
             "접수 시각·출처·핵심 수치 요약으로 이동합니다."),
        ),
        "cta": "내 종목에 유상증자·CB 공시가 뜨면 3초 안에 알림 받기",
        "snippet_tail": "최근 접수분의 발행 규모·희석률·발행가액을 원문 숫자로 확인하세요.",
        "calc_tip": "희석 뒤 평단가가 궁금하다면",
    },
    "contract": {
        "label": "수주·공급계약",
        "full": "수주·공급계약",
        "title": "수주·공급계약 공시 실시간 요약 | 계약 금액과 매출 비중 | 클레어덱스",
        "h1": "수주·공급계약 공시 실시간 요약",
        "lede": "단일판매·공급계약 공시는 계약 하나가 회사 매출에서 차지하는 비중이 클 때 나옵니다. "
                "계약 금액과 최근 매출 대비 비중, 계약 기간을 원문에서 확인하세요.",
        "definition": "단일판매·공급계약 공시는 회사가 특정 고객과 맺은 계약 하나의 금액이 최근 매출액의 "
                      "일정 비율(유가증권시장 5%) 이상일 때 의무적으로 내는 공시입니다. "
                      "계약 금액·기간·발주처와 정정 여부가 핵심입니다.",
        "checks": (
            ("계약 금액",
             "얼마짜리 계약인지. 자기자본 대비·최근 매출액 대비 비율이 원문 표에 함께 적혀 있습니다."),
            ("최근 매출액 대비 비중",
             "5% 이상이면 실적에 의미가 있는 규모로 봅니다. 직전 회계연도 매출액과 비교한 값입니다."),
            ("계약 기간과 발주처",
             "언제부터 언제까지, 누구와 맺은 계약인지. 해지·정정 조건도 함께 확인합니다."),
        ),
        "faq": (
            ("수주 공시가 나오면 실적에 바로 반영되나요?",
             "계약 기간에 걸쳐 매출이 인식되므로 접수 직후 분기부터 나눠 반영되는 경우가 많습니다. "
             "공시에 적힌 계약 기간과 회계 처리 기준을 함께 봐야 합니다."),
            ("'기재정정'이 붙은 계약 공시는 무엇인가요?",
             "이전에 낸 공시의 숫자나 기간이 바뀌었다는 뜻입니다. 정정 전·후 계약 금액을 비교하면 "
             "계약이 늘었는지 줄었는지 확인할 수 있습니다."),
            ("단일판매·공급계약 공시는 언제 의무인가요?",
             "계약 금액이 최근 매출액의 5% 이상이면 공시 의무가 생깁니다(유가증권시장 기준). "
             "5% 미만이어도 회사가 자율 공시로 올리는 경우가 있습니다."),
            ("발주처가 해외 기업이면 환율은 어떻게 보나요?",
             "계약 통화와 환율 적용 기준이 원문에 적혀 있습니다. 원화 환산 금액은 적용 환율에 따라 "
             "달라질 수 있어, 계약 통화로 된 원문 금액을 함께 보는 것이 정확합니다."),
        ),
        "cta": "내 종목에 수주·공급계약 공시가 뜨면 3초 안에 알림 받기",
        "snippet_tail": "계약 금액과 최근 매출 대비 비중, 계약 기간을 원문 숫자로 확인하세요.",
        "calc_tip": "수주 뒤 목표가와 손익비가 궁금하다면",
    },
    "buyback": {
        "label": "자사주",
        "full": "자사주 취득·처분·소각",
        "title": "자사주 취득·처분·소각 공시 실시간 요약 | 클레어덱스",
        "h1": "자사주 취득·처분·소각 공시 실시간 요약",
        "lede": "회사가 자기 주식을 사들이거나(취득), 팔거나(처분), 없애는(소각) 결정을 모았습니다. "
                "주식 수와 금액, 방법과 기간, 소각 여부를 원문에서 확인하세요.",
        "definition": "자사주 취득은 회사가 자기 주식을 사서 보유하는 결정이고, 소각은 그 주식을 없애 "
                      "발행주식총수를 줄이는 결정입니다. 처분은 보유한 자사주를 다시 시장에 내놓는 "
                      "결정으로, 유통 주식 수가 늘어납니다.",
        "checks": (
            ("취득·처분 주식 수와 금액",
             "총 몇 주, 얼마어치인지. 취득 예정 금액과 실제 취득 결과는 별도 공시로 확인합니다."),
            ("방법과 기간",
             "장내 매수인지 시간외·공개매수인지, 언제부터 언제까지 진행하는지."),
            ("소각 여부",
             "취득한 주식을 소각하면 발행주식총수가 실제로 줄어듭니다. 소각 예정일도 함께 봅니다."),
        ),
        "faq": (
            ("자사주 취득은 어떤 의미인가요?",
             "회사가 자기 주식을 사들이면 시장에 남는 주식 수가 줄어듭니다. 다만 실제 매수는 공시된 "
             "기간에 나눠 진행되므로, 기간이 끝난 뒤 취득 결과 공시로 완료 여부를 확인해야 합니다."),
            ("자사주 소각과 취득은 무엇이 다른가요?",
             "취득은 회사가 주식을 보유하는 것이고, 소각은 그 주식을 없애 발행주식총수를 줄이는 것입니다. "
             "주식 수가 실제로 줄어드는 쪽은 소각입니다."),
            ("자사주 처분 공시는 왜 나오나요?",
             "보유한 자사주를 시장에 팔거나 임직원 보상 등에 쓰기로 했을 때 나옵니다. 처분되면 "
             "유통 주식 수가 늘어납니다."),
            ("자사주 공시의 '취득 예정 금액'과 실제 금액은 같나요?",
             "예정 금액은 계획이고, 실제 취득 금액·수량은 기간이 끝난 뒤 별도 공시로 확인합니다. "
             "클레어덱스는 두 공시를 모두 원문 기준으로 표시합니다."),
        ),
        "cta": "내 종목에 자사주 공시가 뜨면 3초 안에 알림 받기",
        "snippet_tail": "취득·처분 주식 수와 금액, 소각 여부를 원문 숫자로 확인하세요.",
        "calc_tip": "자사주 취득 뒤 평단가가 궁금하다면",
    },
    "earnings": {
        "label": "실적",
        "full": "실적(잠정·확정)",
        "title": "실적 공시 실시간 요약 | 매출·영업이익 잠정치 | 클레어덱스",
        "h1": "실적 공시(잠정·확정) 실시간 요약",
        "lede": "매출·영업이익이 잠정 또는 확정으로 공개된 공시를 모았습니다. "
                "매출과 영업이익, 전년 동기 대비 증감, 잠정치 여부를 원문에서 확인하세요.",
        "definition": "실적 공시는 회사의 매출액·영업이익·순이익이 잠정(결산 전 집계) 또는 확정"
                      "(감사·이사회 승인)으로 공개되는 공시입니다. 잠정치는 이후 확정 공시에서 "
                      "숫자가 바뀔 수 있습니다.",
        "checks": (
            ("매출액",
             "얼마인지, 전년 동기·전 분기와 비교해 늘었는지 줄었는지."),
            ("영업이익",
             "흑자인지 적자인지, 영업이익률(영업이익 ÷ 매출)까지 함께 봅니다."),
            ("잠정치인지 확정치인지",
             "잠정이면 확정 공시에서 숫자가 바뀔 수 있습니다. 결산·감사 일정도 함께 확인합니다."),
        ),
        "faq": (
            ("잠정 실적과 확정 실적은 무엇이 다른가요?",
             "잠정은 결산 전 내부 집계로 먼저 내는 숫자이고, 확정은 감사와 이사회 승인을 거친 값입니다. "
             "두 값이 다를 수 있어 확정 공시를 다시 확인해야 합니다."),
            ("실적 공시에서 가장 먼저 볼 숫자는 무엇인가요?",
             "영업이익과 그 추세입니다. 매출이 늘어도 영업이익이 줄면 비용 구조가 나빠졌다는 뜻이므로 "
             "두 값을 같이 봅니다."),
            ("전년 동기 대비와 전 분기 대비 중 무엇을 봐야 하나요?",
             "계절성이 있는 업종은 전년 동기 대비가, 최근 흐름은 전 분기 대비가 잘 보여 줍니다. "
             "원문에 두 값이 함께 적힌 경우가 많습니다."),
            ("실적 발표 뒤 주가는 왜 다르게 움직이나요?",
             "시장 예상치가 이미 반영돼 있으면 발표 숫자 자체보다 예상과의 차이가 중요해질 수 있습니다. "
             "클레어덱스는 원문 숫자만 전하고 예상치를 단정하지 않습니다."),
        ),
        "cta": "내 종목 실적 공시가 뜨면 3초 안에 알림 받기",
        "snippet_tail": "매출·영업이익과 전년 동기 대비 증감을 원문 숫자로 확인하세요.",
        "calc_tip": "실적 발표 전 내 포지션이 버티는지 궁금하다면",
    },
    "control": {
        "label": "지배구조·M&A",
        "full": "지배구조·M&A",
        "title": "지배구조·M&A 공시 실시간 요약 | 최대주주 변경·합병 | 클레어덱스",
        "h1": "지배구조·M&A 공시 실시간 요약",
        "lede": "최대주주 변경, 합병·분할, 영업양수도처럼 회사의 주인이나 구조가 바뀌는 공시를 모았습니다. "
                "지분율 변화와 거래 금액, 일정을 원문에서 확인하세요.",
        "definition": "지배구조·M&A 공시는 최대주주 변경, 합병·회사분할, 영업양수도, 주식교환처럼 "
                      "회사의 지배 구조가 바뀌는 공시입니다. 거래 상대방과 주당 가액, 주주총회·납입 "
                      "일정이 핵심입니다.",
        "checks": (
            ("지분율 변화",
             "최대주주가 누구로 바뀌는지, 몇 %에서 몇 %로 가는지."),
            ("거래 금액과 주당 가액",
             "얼마에 거래되는지, 현재 주가와 비교해 어느 수준인지."),
            ("일정과 조건",
             "계약일·주주총회·납입일, 거래가 무산될 수 있는 선행 조건."),
        ),
        "faq": (
            ("최대주주 변경 공시에서 무엇을 봐야 하나요?",
             "새 최대주주의 지분율과 인수 가액, 인수 목적입니다. 경영권 인수인지 단순 투자인지에 따라 "
             "이후 공시 흐름이 달라집니다."),
            ("합병 공시의 합병 비율은 어떻게 정해지나요?",
             "두 회사의 가치를 기준으로 정한 주식 교환 비율입니다. 원문에 합병 비율과 산정 근거가 "
             "함께 적혀 있습니다."),
            ("M&A 공시가 나오면 거래가 그대로 성사되나요?",
             "아닙니다. 주주총회 승인, 당국 심사, 선행 조건에 따라 무산될 수 있습니다. "
             "공시에 적힌 조건과 일정을 확인해야 합니다."),
            ("지분 변동 공시와 최대주주 변경 공시는 다른가요?",
             "지분 변동은 보유 비율이 바뀌었다는 보고이고, 최대주주 변경은 그 결과 1대 주주가 "
             "바뀐 경우입니다."),
        ),
        "cta": "내 종목에 지배구조·M&A 공시가 뜨면 3초 안에 알림 받기",
        "snippet_tail": "지분율 변화와 거래 금액, 일정을 원문 숫자로 확인하세요.",
        "calc_tip": "인수 가액과 내 평단가를 비교하려면",
    },
    "risk": {
        "label": "상장·감사 리스크",
        "full": "상장·감사 리스크",
        "title": "상장·감사 리스크 공시 실시간 요약 | 관리종목·감사의견 | 클레어덱스",
        "h1": "상장·감사 리스크 공시 실시간 요약",
        "lede": "관리종목 지정, 거래정지, 감사의견 비적정처럼 상장 유지와 직결되는 공시를 모았습니다. "
                "사유와 해소 조건, 기한을 원문에서 확인하세요.",
        "definition": "상장·감사 리스크 공시는 관리종목 지정, 매매거래정지, 감사의견 비적정, 상장폐지 "
                      "사유처럼 상장 유지에 영향을 주는 공시입니다. 사유와 해소 조건, 기한이 핵심입니다.",
        "checks": (
            ("사유",
             "관리종목·거래정지·감사의견 중 무엇 때문인지. 지정 사유가 원문에 그대로 적혀 있습니다."),
            ("기한과 해소 조건",
             "개선 기간이 언제까지인지, 무엇을 해야 사유가 해소되는지."),
            ("다음 심사 일정",
             "상장폐지 심사, 이의신청 기간처럼 다음 단계가 언제인지."),
        ),
        "faq": (
            ("관리종목으로 지정되면 바로 상장폐지되나요?",
             "아닙니다. 관리종목은 일정 기간 개선 기회를 주는 제도이고, 그 기간 안에 사유를 해소하지 "
             "못하면 상장폐지 절차로 넘어갑니다."),
            ("감사의견 '비적정'은 무슨 뜻인가요?",
             "외부 감사인이 재무제표를 적정하다고 확인하지 못했다는 뜻입니다. '한정', '부적정', "
             "'의견거절'로 나뉘고 사유가 함께 공시됩니다."),
            ("거래정지 공시는 언제 풀리나요?",
             "공시에 적힌 사유가 해소되거나 정해진 기간이 지나면 거래가 재개됩니다. 재개 시점은 "
             "별도 공시로 확인합니다."),
            ("이런 공시에서 가장 먼저 볼 것은 무엇인가요?",
             "해소 조건과 기한입니다. 같은 사유라도 기한 안에 해소할 수 있는지가 이후 일정을 가릅니다. "
             "클레어덱스는 원문에 적힌 사유와 기한만 표시합니다."),
        ),
        "cta": "내 종목에 상장·감사 리스크 공시가 뜨면 3초 안에 알림 받기",
        "snippet_tail": "사유와 해소 조건, 기한을 원문에서 확인하세요.",
        "calc_tip": "보유 포지션의 여유폭이 궁금하다면",
    },
}

# 카드 유형(card.type) → 허브 키. DART 파서가 붙인 유형을 가장 먼저 믿는다.
CARD_TYPE_TO_HUB = {
    "dart-rights": "rights",
    "dart-cb": "rights",
    "dart-supply": "contract",
    "dart-buyback": "buyback",
    "dart-manage": "risk",
}


# ---------------------------------------------------------------- 작은 도구
def esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def hub_path(slug: str) -> str:
    return f"{HUB_PATH_PREFIX}{slug}"


def hub_url(slug: str, base: str | None = None) -> str:
    origin = (base or config.PUBLIC_BASE_URL or "").rstrip("/")
    return f"{origin}{hub_path(slug)}"


def date_label(moment: datetime) -> str:
    """'2026년 12월 14일 03시' — 검색 스니펫에 고정으로 박히는 기준 시각."""
    return f"{moment.year}년 {moment.month}월 {moment.day}일 {moment.hour:02d}시"


def clock_label(moment: datetime) -> str:
    return config.fmt_kst(moment, "%Y-%m-%d %H:%M") + " KST"


def _parse_stamp(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=config.KST)
    return moment.astimezone(config.KST)


def post_moment(post: dict) -> datetime | None:
    """글이 가리키는 시각 — 원문 발표(접수) 시각 우선, 없으면 확인 시각."""
    return _parse_stamp(post.get("published_at")) or _parse_stamp(post.get("verified_at"))


# ---------------------------------------------------------------- 유형 분류
def classify(post: dict) -> str:
    """글 1건 → 허브 키. 어느 유형에도 맞지 않으면 'other'."""
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    key = CARD_TYPE_TO_HUB.get(str(card.get("type") or ""))
    if key:
        return key
    try:
        import content  # 순환 임포트 방지

        key = content.kr_filing_type(str(post.get("title") or ""))
    except Exception:  # noqa: BLE001 — 분류가 실패해도 화면은 떠야 한다
        return "other"
    return key if key in HUB_ORDER else "other"


def classify_many(posts: Iterable[dict]) -> dict[str, list[dict]]:
    buckets: dict[str, list[dict]] = {key: [] for key in HUB_ORDER}
    for post in posts:
        key = classify(post)
        if key in buckets:
            buckets[key].append(post)
    return buckets


# ---------------------------------------------------------------- DB 조회
def _published_posts(limit: int = 400) -> list[dict]:
    """최근 공개 글 — DB 가 없거나 비어 있어도 빈 목록으로 돌려준다."""
    try:
        import db

        with db.session() as conn:
            return db.list_posts(conn, limit=limit)
    except Exception as exc:  # noqa: BLE001 — 스니펫 때문에 페이지가 죽지 않게
        print(f"[seo] 글 조회 실패: {exc}")
        return []


# 스니펫 문장은 모든 페이지 첫 화면에서 쓰인다 — 30초만 묶어 DB 부담을 줄인다.
#   (DB 경로가 바뀌면 키가 달라져 검증용 임시 DB 와 섞이지 않는다)
_COUNTS_TTL_SECONDS = 30.0
_counts_cache: dict[str, Any] = {"key": None, "at": 0.0, "value": None}


def window_counts(posts: list[dict] | None = None, hours: int = 24,
                  now: datetime | None = None) -> dict[str, Any]:
    """최근 N시간 공식 원문 건수와 유형별 건수(실제 DB 값)."""
    moment = now or config.now_kst()
    cacheable = posts is None and now is None
    cache_key = (str(config.DB_PATH), hours)
    if cacheable:
        cached = _counts_cache.get("value")
        age = time.time() - float(_counts_cache.get("at") or 0.0)
        if cached and _counts_cache.get("key") == cache_key and age < _COUNTS_TTL_SECONDS:
            return cached
    cutoff = moment - timedelta(hours=hours)
    posts = _published_posts() if posts is None else posts
    by_type = {key: 0 for key in HUB_ORDER}
    total = 0
    for post in posts:
        when = post_moment(post)
        if when is None or when < cutoff or when > moment + timedelta(minutes=5):
            continue
        total += 1
        key = classify(post)
        if key in by_type:
            by_type[key] += 1
    counts = {"total": total, "by_type": by_type, "hours": hours, "at": moment}
    if cacheable:
        _counts_cache.update({"key": cache_key, "at": time.time(), "value": counts})
    return counts


def hub_posts(slug: str, posts: list[dict] | None = None, limit: int = 15) -> list[dict]:
    """해당 유형의 최신 공개 글 — 최신순 그대로."""
    posts = _published_posts() if posts is None else posts
    rows = [p for p in posts if classify(p) == slug]
    return rows[:limit]


# ---------------------------------------------------------------- 스니펫 문장
def count_sentence(counts: dict[str, Any]) -> str:
    """'최근 24시간 공식 원문 8건(유상증자·CB 1건, 수주·공급계약 1건, 자사주 0건 등)이 포착됐습니다.'"""
    hours = int(counts.get("hours") or 24)
    by_type = counts.get("by_type") or {}
    picks = [f"{HUBS[key]['label']} {int(by_type.get(key) or 0)}건"
             for key in ("rights", "contract", "buyback")]
    return (f"최근 {hours}시간 공식 원문 {int(counts.get('total') or 0)}건"
            f"({', '.join(picks)} 등)이 포착됐습니다.")


PAGE_TAIL = {
    "home": "주요 자산·공시 3초 결론과 원문 숫자를 무료로 확인하세요.",
    "briefing": "밤사이 접수분을 오늘 일정·지표 3칸과 함께 아침 브리핑에 정리했습니다.",
    "calculator": "내 종목 공시와 평단가·레버리지를 숫자로 바로 확인하세요.",
}

PAGE_DESCRIPTION = {
    "home": "{stamp} 기준 최근 24시간 공식 원문 {total}건(유상증자·CB {rights}건, 수주·공급계약 {contract}건, "
            "자사주 {buyback}건 등). DART·SEC 원문의 3초 결론과 확인 시각, 원문 숫자를 무료로 확인하세요.",
    "briefing": "{stamp} 기준 최근 24시간 공식 원문 {total}건. 밤사이 접수된 공시와 오늘 일정, "
                "김프·공포탐욕·펀딩비를 아침 브리핑 한 장으로 정리했습니다.",
    "calculator": "{stamp} 기준 최근 24시간 공식 원문 {total}건. 물타기·손익비·청산가를 입력 즉시 계산하고 "
                  "내 종목 공시 알림까지 무료로 확인하세요.",
}


def snippet_html(kind: str = "home", counts: dict[str, Any] | None = None) -> str:
    """주요 페이지 첫 문단 — 날짜·시각 고정 요약(서버 렌더링)."""
    counts = counts or window_counts()
    stamp = date_label(counts["at"])
    tail = PAGE_TAIL.get(kind, PAGE_TAIL["home"])
    sentence = count_sentence(counts)
    return (f'<p class="seo-brief" id="seoBrief"><b>{esc(stamp)} 기준</b>, {esc(sentence)} '
            f'{esc(tail)}</p>')


def description_for(kind: str, counts: dict[str, Any] | None = None) -> str:
    counts = counts or window_counts()
    by_type = counts.get("by_type") or {}
    template = PAGE_DESCRIPTION.get(kind, PAGE_DESCRIPTION["home"])
    return template.format(stamp=date_label(counts["at"]), total=int(counts.get("total") or 0),
                           rights=int(by_type.get("rights") or 0),
                           contract=int(by_type.get("contract") or 0),
                           buyback=int(by_type.get("buyback") or 0))


# ---------------------------------------------------------------- 페이지 보정(메인·브리핑·계산기)
_META_DESC_RE = re.compile(r'<meta name="description" content="[^"]*">')
_OG_DESC_RE = re.compile(r'<meta property="og:description" content="[^"]*">')
_TW_DESC_RE = re.compile(r'<meta name="twitter:description" content="[^"]*">')


def augment_page(source: str, kind: str, counts: dict[str, Any] | None = None) -> str:
    """스니펫 블록·메타 설명을 날짜 고정 문장으로 바꾼다(블록이 없으면 그대로 둔다)."""
    try:
        counts = counts or window_counts()
        block = snippet_html(kind, counts)
        if SNIPPET_RE.search(source):
            source = SNIPPET_RE.sub(lambda _m: block, source, count=1)
        description = esc(description_for(kind, counts))
        source = _META_DESC_RE.sub(f'<meta name="description" content="{description}">', source, count=1)
        source = _OG_DESC_RE.sub(f'<meta property="og:description" content="{description}">', source, count=1)
        source = _TW_DESC_RE.sub(f'<meta name="twitter:description" content="{description}">', source, count=1)
        return source
    except Exception as exc:  # noqa: BLE001 — 보정이 실패해도 원본 페이지로 내려보낸다
        print(f"[seo] 페이지 보정 실패({kind}): {exc}")
        return source


# ---------------------------------------------------------------- 글 페이지(/p/<id>)
def _first_number_line(post: dict) -> str:
    """카드의 첫 숫자 1개 — 비회원에게 열려 있는 값과 같은 범위만 쓴다(게이팅 유지)."""
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    numbers = [n for n in (card.get("numbers") or []) if isinstance(n, dict)]
    if numbers:
        num = numbers[0]
        try:
            import card as card_schema

            display = str(num.get("display") or card_schema.fmt_num(num.get("actual"), num.get("unit")) or "")
        except Exception:  # noqa: BLE001
            display = str(num.get("display") or "")
        label = str(num.get("label") or "").strip()
        if display:
            return f"{label} {display}".strip()
    for value in (post.get("key_numbers") or []):
        text = str(value or "").strip()
        if text:
            return text
    return ""


def post_snippet_line(post: dict) -> str:
    """'접수 2026-12-14 02:53 KST · 출처 금감원 DART · 신주 발행 1,240만주'"""
    moment = post_moment(post)
    when = clock_label(moment) if moment else "접수 시각 원문 확인"
    source = str(post.get("source_name") or "공식 원문").strip()
    number = _first_number_line(post)
    parts = [f"접수 {when}", f"출처 {source}"]
    if number:
        parts.append(number)
    return " · ".join(parts)


def build_post_snippet(post: dict) -> str:
    return f'<p class="post-snippet" id="postSnippet">{esc(post_snippet_line(post))}</p>'


def post_description(post: dict, fallback: str = "") -> str:
    """meta description — 접수 시각·출처·핵심 수치를 앞세운 한 줄(160자 이내)."""
    line = post_snippet_line(post)
    conclusion = str(post.get("conclusion") or "").strip()
    if not conclusion:
        card = post.get("card") if isinstance(post.get("card"), dict) else {}
        conclusion = str(card.get("one_line") or "").strip()
    merged = f"{line} — {conclusion}" if conclusion else line
    merged = re.sub(r"\s+", " ", merged).strip() or fallback
    return merged if len(merged) <= 160 else merged[:159].rstrip() + "…"


# ---------------------------------------------------------------- 허브 페이지
def _checks_html(hub: dict) -> str:
    items = []
    for index, (title, body) in enumerate(hub["checks"], start=1):
        items.append(
            '<li class="hub-check">'
            f'<span class="hub-check-no" aria-hidden="true">{index}</span>'
            f'<div><b>{esc(title)}</b><p>{esc(body)}</p></div>'
            "</li>")
    return "".join(items)


def _rows_html(rows: list[dict]) -> str:
    if not rows:
        return ('<tr><td class="hub-empty" colspan="2">최근 접수된 공시가 아직 없습니다. '
                "새 원문이 확인되는 즉시 이 표에 표시됩니다.</td></tr>")
    out = []
    for post in rows:
        moment = post_moment(post)
        day = config.fmt_kst(moment, "%m-%d") if moment else "—"
        time_label = config.fmt_kst(moment, "%H:%M") if moment else "시각 확인 중"
        title = str(post.get("title") or "(제목 없음)")
        source = str(post.get("source_name") or "공식 원문")
        level = str(post.get("importance") or "").strip().upper()
        badge = f'<span class="hub-level">{esc(level)}</span>' if level in ("S", "A", "B") else ""
        out.append(
            "<tr>"
            f'<td class="hub-date">{esc(day)}<span>{esc(time_label)}</span></td>'
            f'<td class="hub-what">{badge}<a href="/p/{int(post.get("id") or 0)}">{esc(title)}</a>'
            f'<span class="hub-src">{esc(source)}</span></td>'
            "</tr>")
    return "".join(out)


def _faq_html(hub: dict) -> str:
    blocks = []
    for question, answer in hub["faq"]:
        blocks.append(
            '<details class="hub-faq-item" open>'
            f"<summary>{esc(question)}</summary><p>{esc(answer)}</p></details>")
    return "".join(blocks)


def faq_jsonld(slug: str) -> dict:
    hub = HUBS[slug]
    return {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "inLanguage": "ko-KR",
        "mainEntity": [
            {"@type": "Question", "name": question,
             "acceptedAnswer": {"@type": "Answer", "text": answer}}
            for question, answer in hub["faq"]
        ],
    }


def hub_jsonld(slug: str, rows: list[dict], base: str | None = None) -> dict:
    hub = HUBS[slug]
    origin = (base or config.PUBLIC_BASE_URL or "").rstrip("/")
    url = f"{origin}{hub_path(slug)}"
    items = [
        {"@type": "ListItem", "position": index,
         "url": f"{origin}/p/{int(post.get('id') or 0)}",
         "name": str(post.get("title") or "")}
        for index, post in enumerate(rows[:15], start=1)
    ]
    return {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "BreadcrumbList",
             "itemListElement": [
                 {"@type": "ListItem", "position": 1, "name": "홈", "item": origin + "/"},
                 {"@type": "ListItem", "position": 2, "name": "공시 유형별 허브",
                  "item": origin + hub_path("rights")},
                 {"@type": "ListItem", "position": 3, "name": hub["full"], "item": url},
             ]},
            {"@type": "CollectionPage", "@id": url + "#page", "url": url,
             "name": hub["h1"], "inLanguage": "ko-KR",
             "isPartOf": {"@type": "WebSite", "url": origin + "/", "name": "클레어덱스"},
             "mainEntity": {"@type": "ItemList", "numberOfItems": len(items),
                            "itemListElement": items}},
        ],
    }


def related_hubs_html(slug: str) -> str:
    links = "".join(
        f'<li><a href="{hub_path(key)}"><b>{esc(HUBS[key]["full"])}</b>'
        f'<span>{esc(HUBS[key]["snippet_tail"])}</span></a></li>'
        for key in HUB_ORDER if key != slug
    )
    return f'<ul class="hub-related-list">{links}</ul>'


def hub_snippet_html(slug: str, counts: dict[str, Any], row_count: int) -> str:
    hub = HUBS[slug]
    stamp = date_label(counts["at"])
    n = int((counts.get("by_type") or {}).get(slug) or 0)
    if n:
        middle = f"최근 24시간 {esc(hub['label'])} 공시 {n}건이 포착됐습니다."
    else:
        middle = f"최근 24시간 접수된 {esc(hub['label'])} 공시는 아직 없습니다. 새 원문이 확인되면 바로 올립니다."
    return (f'<p class="seo-brief hub-snippet" id="hubSnippet"><b>{esc(stamp)} 기준</b>, {middle} '
            f"{esc(hub['snippet_tail'])}</p>")


def hub_description(slug: str, counts: dict[str, Any]) -> str:
    hub = HUBS[slug]
    n = int((counts.get("by_type") or {}).get(slug) or 0)
    return (f"{date_label(counts['at'])} 기준 {hub['full']} 공시 {n}건. "
            f"원문에서 확인할 숫자 3가지와 최신 접수 목록, 자주 묻는 질문을 한 화면에 정리했습니다.")


def build_hub_page(slug: str, rows: list[dict], counts: dict[str, Any] | None = None,
                   base: str | None = None) -> str:
    """공시 유형 허브 HTML — public/disclosure.html 의 {{...}} 를 채운다."""
    hub = HUBS[slug]
    origin = (base or config.PUBLIC_BASE_URL or "").rstrip("/")
    counts = counts or window_counts()
    canonical = f"{origin}{hub_path(slug)}"
    description = hub_description(slug, counts)
    cta_href = "/signup.html?from=disclosure_hub&hub=" + slug + "&cta_id=hub_" + slug
    values = {
        "TITLE": esc(f"{hub['title']}"),
        "DESCRIPTION": esc(description),
        "OG_TITLE": esc(hub["h1"]),
        "CANONICAL": esc(canonical),
        "SLUG": esc(slug),
        "LABEL": esc(f"공시 허브 · {date_label(counts['at'])} 기준"),
        "H1": esc(hub["h1"]),
        "LEDE": esc(hub["lede"]),
        "SNIPPET": hub_snippet_html(slug, counts, len(rows)),
        "DEFINITION": esc(hub["definition"]),
        "CHECKS": _checks_html(hub),
        "ROWS": _rows_html(rows),
        "ROW_COUNT": str(len(rows)),
        "UPDATED": esc(clock_label(counts["at"])),
        "FAQ": _faq_html(hub),
        "CTA": esc(hub["cta"]),
        "CTA_HREF": esc(cta_href),
        "CALC_TIP": esc(hub["calc_tip"]),
        "RELATED": related_hubs_html(slug),
        "JSON_LD": json.dumps(hub_jsonld(slug, rows, base), ensure_ascii=False).replace("<", "\\u003c"),
        "FAQ_JSON_LD": json.dumps(faq_jsonld(slug), ensure_ascii=False).replace("<", "\\u003c"),
        "COMPLIANCE": esc(" · ".join(config.LEGAL_NOTICES) + " " + config.DISCLAIMER
                          + " 이 페이지의 수치·일정은 금감원 DART 등 공식 원문에 적힌 내용만 사용했습니다."),
    }
    template = (config.PUBLIC_DIR / "disclosure.html").read_text(encoding="utf-8")
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    return template


def render_hub(slug: str, base: str | None = None) -> str | None:
    """slug → 허브 HTML. 모르는 slug 면 None(404)."""
    if slug not in HUBS:
        return None
    posts = _published_posts()
    counts = window_counts(posts)
    rows = hub_posts(slug, posts)
    return build_hub_page(slug, rows, counts, base=base)


# ---------------------------------------------------------------- 사이트맵 항목
def sitemap_entries(today: str | None = None) -> list[tuple[str, str, str, str, str]]:
    """sitemap.xml 에 넣을 허브 6종 — (path, lastmod, priority, changefreq, image)."""
    day = today or config.iso_kst()[:10]
    return [("/disclosure", day, "0.6", "daily", "")] + [
        (hub_path(slug), day, "0.7", "hourly", "") for slug in HUB_ORDER]


# ---------------------------------------------------------------- 허브 인덱스(/disclosure)
HUB_INDEX_TITLE = "공시 유형별 실시간 요약 | 유상증자·CB·수주·자사주·실적·M&A | 클레어덱스"


def hub_cards_html(counts: dict[str, Any], posts: list[dict]) -> str:
    cards = []
    for key in HUB_ORDER:
        hub = HUBS[key]
        n = int((counts.get("by_type") or {}).get(key) or 0)
        latest = hub_posts(key, posts, limit=1)
        latest_html = (f'<span class="hub-idx-latest">{esc(latest[0].get("title"))}</span>'
                       if latest else '<span class="hub-idx-latest">최근 접수 없음</span>')
        cards.append(
            f'<li class="hub-idx-card"><a href="{hub_path(key)}">'
            f'<span class="hub-idx-label">{esc(hub["full"])}</span>'
            f'<b class="hub-idx-count">{n}건</b>'
            f'<span class="hub-idx-tail">{esc(hub["snippet_tail"])}</span>'
            f"{latest_html}</a></li>")
    return "".join(cards)


def build_hub_index(counts: dict[str, Any] | None = None, posts: list[dict] | None = None,
                    base: str | None = None) -> str:
    origin = (base or config.PUBLIC_BASE_URL or "").rstrip("/")
    counts = counts or window_counts(posts)
    posts = _published_posts() if posts is None else posts
    canonical = f"{origin}/disclosure"
    description = (f"{date_label(counts['at'])} 기준 최근 24시간 공식 원문 {int(counts.get('total') or 0)}건. "
                   "유상증자·CB, 수주·공급계약, 자사주, 실적, 지배구조·M&A, 상장·감사 리스크 공시를 "
                   "유형별로 원문 숫자와 함께 정리했습니다.")
    json_ld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "url": canonical,
        "name": "공시 유형별 실시간 요약",
        "inLanguage": "ko-KR",
        "isPartOf": {"@type": "WebSite", "url": origin + "/", "name": "클레어덱스"},
        "hasPart": [{"@type": "WebPage", "url": hub_url(key, base), "name": HUBS[key]["h1"]}
                    for key in HUB_ORDER],
    }
    values = {
        "TITLE": esc(HUB_INDEX_TITLE),
        "DESCRIPTION": esc(description),
        "CANONICAL": esc(canonical),
        "LABEL": esc(f"공시 허브 · {date_label(counts['at'])} 기준"),
        "SNIPPET": snippet_html("home", counts),
        "CARDS": hub_cards_html(counts, posts),
        "UPDATED": esc(clock_label(counts["at"])),
        "JSON_LD": json.dumps(json_ld, ensure_ascii=False).replace("<", "\\u003c"),
        "COMPLIANCE": esc(" · ".join(config.LEGAL_NOTICES) + " " + config.DISCLAIMER
                          + " 이 페이지의 수치·일정은 금감원 DART 등 공식 원문에 적힌 내용만 사용했습니다."),
    }
    template = (config.PUBLIC_DIR / "disclosure-index.html").read_text(encoding="utf-8")
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    return template


def render_hub_index(base: str | None = None) -> str:
    posts = _published_posts()
    return build_hub_index(window_counts(posts), posts, base=base)
