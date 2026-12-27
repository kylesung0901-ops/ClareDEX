"""ClareDEX v2 공통 설정.

- 경로, 기준 시간대(KST), 브랜드/컴플라이언스 문구
- .env 로더 (외부 패키지 없이)
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PUBLIC_DIR = BASE_DIR / "public"
IMAGE_DIR = PUBLIC_DIR / "images" / "posts"
# 인스타 릴스 MP4 — Meta 가 video_url 로 직접 내려받는 공개 정적 경로(server.py 가 Range 지원)
MEDIA_DIR = PUBLIC_DIR / "media"
REELS_MEDIA_DIR = MEDIA_DIR / "reels"
# 밈 템플릿 자산 (저장소에 커밋) — 파일을 넣으면 릴스가 자동으로 골라 돌려 쓴다
MEMES_DIR = BASE_DIR / "assets" / "memes"
# 운영·검증 도구가 같은 코드로 다른 DB 를 가리킬 수 있게 환경변수를 허용한다
# (컨테이너 안에서는 기본 경로 그대로 — 볼륨 경로를 바꾸지 않는다).
DB_PATH = Path(os.environ.get("CLAREDEX_DB_PATH") or (DATA_DIR / "claredex.db"))
MARKET_CACHE_PATH = DATA_DIR / "market_cache.json"
# 공식 일정은 저장소에 커밋해 버전 관리한다(공식 원문에서 확인한 일정만).
# 예전 배포본이 쓰던 data/calendar.json 은 읽기 폴백으로만 사용한다(운영 DB·볼륨 보존).
CALENDAR_PATH = BASE_DIR / "calendar.json"
LEGACY_CALENDAR_PATH = DATA_DIR / "calendar.json"

KST = ZoneInfo("Asia/Seoul")

BRAND = "클레어덱스"
BRAND_EN = "CLAREDEX"
OPERATOR = "웨일파트너스"
TELEGRAM_URL = "https://t.me/Clare_PerpDEX"
# 1:1 문의 · 설정 요청 · Pro 대기 안내용 운영자 개인 연락 창구 (PR #36 · v102 단방향 모드에서는 공개 화면·API 에서 사용하지 않음)
INQUIRY_TELEGRAM_URL = "https://t.me/claredex_kr"

# v102 (2026-12-27) — 유사투자자문업 제출 기준: 단방향 정보 제공 모드.
#   한 줄 광장 · 댓글 · 관점 투표 · 1:1 문의(개별 상담)를 UI 와 API 에서 모두 차단한다.
#   기본값 True(차단)라서 VPS 환경변수를 바꾸지 않아도 바로 차단된다.
#   부득이하게 해제해야 할 때만 프로세스 환경변수 ONE_WAY_MODE=0 을 준다.
ONE_WAY_MODE = str(os.environ.get("ONE_WAY_MODE", "1")).strip().lower() not in (
    "0", "false", "no", "off", "disabled",
)
COMMUNITY_ENABLED = not ONE_WAY_MODE
WEB_URL = "https://www.claredex.com/"
BLOG_URL = "https://blog.naver.com/cryptobrothers"
PUBLIC_BASE_URL = os.environ.get("CLAREDEX_PUBLIC_BASE_URL", "https://www.claredex.com").rstrip("/")

DISCLAIMER = (
    "본 정보는 투자 판단의 참고 자료이며, 특정 종목·자산의 매수·매도 권유나 "
    "수익 보장이 아닙니다. 투자 판단과 그 결과에 대한 책임은 투자자 본인에게 있습니다."
)

# P0-7(2026-12-05): 홈·가입·글 상세·네이버 초안에 같은 3종 고지를 넣는다.
#   · 신고 상태를 단정하지 않는다 — "신고 완료 후 신고번호 표기"까지만 적는다.
#   · 문구를 바꿀 때는 이 상수만 바꾸면 된다(화면·초안이 같은 값을 쓴다).
#   · 텔레그램(채널 속보·봇 알림·아침 브리핑)에는 붙이지 않는다 — 2026-12-07 사용자 요청으로 제거.
LEGAL_NOTICES = (
    "클레어덱스는 유사투자자문업자로 정식 금융투자업자가 아닙니다(신고 완료 후 신고번호 표기).",
    "개별 투자 상담과 자금 운용을 하지 않습니다.",
    "투자 원금 손실이 발생할 수 있으며 손실은 투자자에게 귀속됩니다.",
)
LEGAL_NOTICE_LINE = " · ".join(LEGAL_NOTICES)

# ---------------------------------------------------------------- 국내 공시 · 거래소 공지 (PR #38)
# OpenDART 키가 있으면 API 를 먼저 쓰고, 없으면 금감원 DART '오늘의 공시' RSS 로 수집한다.
# (모듈 임포트 시점에는 .env 를 아직 읽지 않으므로, 실제 조회는 dart_api_key() 로 한다)
DART_API_KEY = os.environ.get("DART_API_KEY", "").strip()
DART_RSS_URL = "https://dart.fss.or.kr/api/todayRSS.xml"
DART_MAIN_URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"
DART_VIEWER_URL = "https://dart.fss.or.kr/report/viewer.do"
DART_REPORT_URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"
# 거래소 공지 — 실제 응답을 확인한 공식 엔드포인트만 둔다(2026-12-02 확인).
UPBIT_ANNOUNCEMENTS_URL = "https://api-manager.upbit.com/api/v1/announcements"
UPBIT_NOTICE_CATEGORIES = ("trade", "wallet", "maintenance")   # 거래 · 입출금 · 점검
UPBIT_NOTICE_URL = "https://upbit.com/service_center/notice?id={id}"
BITHUMB_NOTICE_API = "https://api.bithumb.com/v1/notices"
BINANCE_ARTICLE_LIST_API = "https://www.binance.com/bapi/composite/v1/public/cms/article/catalog/list/query"
BINANCE_ARTICLE_DETAIL_API = "https://www.binance.com/bapi/composite/v1/public/cms/article/detail/query"
BINANCE_ARTICLE_URL = "https://www.binance.com/en/support/announcement/detail/{code}"
# 시장 영향이 큰 공지만 고르는 카탈로그: 신규 상장 / 상장폐지 / 점검·네트워크
BINANCE_NOTICE_CATALOGS = (48, 161, 157)

SEC_USER_AGENT = "ClareDEX whalepartners38@gmail.com"
HTTP_USER_AGENT = "ClareDEX/1.0 (whalepartners38@gmail.com)"
HTTP_TIMEOUT = 12

# 관심자산 (회원 온보딩 / API 검증)
# TSLA·SK하이닉스는 1단계 휴대폰 가입 퍼널의 대표 칩으로 추가했다. 기존 목록 순서는 그대로 두어
# 이미 저장된 회원의 관심자산이 바뀌지 않는다.
WATCHLIST_ASSETS = ["BTC", "ETH", "나스닥", "코스피", "삼성전자", "SK하이닉스", "NVDA", "AAPL", "TSLA", "연준·금리"]

# 공식 일정 알림 신청(signup.html?watch=FOMC) → 관심자산 매핑.
# 일정은 별도 구독 목록을 만들지 않고, 그 발표를 다루는 관심자산 알림으로 함께 설정한다.
# (public/signup.html 의 EVENT_ALIAS 와 같은 규칙을 유지한다)
EVENT_WATCH_ALIASES = {
    "FOMC": "연준·금리",
    "CPI": "연준·금리",
    "PCE": "연준·금리",
    "GDP": "연준·금리",
    "고용보고서": "연준·금리",
    "무역수지": "연준·금리",
    "한국은행": "코스피",   # 금통위 기준금리·금융안정회의 → 국내 증시(코스피) 알림으로 함께 설정
}

# ---------------------------------------------------------------- 특정 번호 장기 로그인 유지 (v103)
# 허용 목록에 있는 번호만 회원 세션을 길게 유지한다(토큰 TTL 10년 · 브라우저 쿠키 400일 · 하루 1번 슬라이딩 갱신).
# 실제 번호는 저장소·예시 파일·테스트에 적지 않고 VPS .env 의 PERSISTENT_LOGIN_PHONES 에만 쉼표로 구분해 넣는다.
# 비워 두면(기본값) 허용 목록이 비어 아무에게도 적용되지 않는다.
PERSISTENT_LOGIN_DEFAULT_DAYS = 3650          # 10년
PERSISTENT_LOGIN_MIN_DAYS = 1
PERSISTENT_LOGIN_MAX_DAYS = 36500             # 100년
PERSISTENT_LOGIN_COOKIE_MAX_AGE_DEFAULT = 400 * 86400   # 400일 — Chrome·Safari 가 받는 쿠키 Max-Age 상한
PERSISTENT_LOGIN_COOKIE_MAX_AGE_CAP = 400 * 86400
PERSISTENT_LOGIN_RENEW_INTERVAL = 24 * 3600   # 슬라이딩 갱신 최소 간격(하루 1번)


def normalize_phone_digits(value: str | None) -> str:
    """휴대폰 번호 → 숫자만(010XXXXXXXX). +82/82 국가번호도 0 으로 시작하게 맞춘다."""
    raw = re.sub(r"[^0-9+]", "", str(value or "").strip())
    if raw.startswith("+82"):
        raw = "0" + raw[3:]
    elif raw.startswith("82") and len(raw) in (12, 13):
        raw = "0" + raw[2:]
    return re.sub(r"\D", "", raw)


def parse_persistent_login_phones(value: str | None) -> frozenset[str]:
    """쉼표로 구분한 번호 목록 → 정규화한 숫자 문자열 집합. 빈 값이면 빈 집합."""
    phones: set[str] = set()
    for chunk in str(value or "").split(","):
        digits = normalize_phone_digits(chunk)
        if digits:
            phones.add(digits)
    return frozenset(phones)


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    """환경변수 정수 읽기 — 없거나 잘못된 값이면 기본값, 범위를 벗어나면 [lo, hi] 로 자른다."""
    try:
        value = int(str(os.environ.get(name) or "").strip())
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


PERSISTENT_LOGIN_PHONES = parse_persistent_login_phones(os.environ.get("PERSISTENT_LOGIN_PHONES"))
PERSISTENT_LOGIN_DAYS = _env_int("PERSISTENT_LOGIN_DAYS", PERSISTENT_LOGIN_DEFAULT_DAYS,
                                 PERSISTENT_LOGIN_MIN_DAYS, PERSISTENT_LOGIN_MAX_DAYS)
PERSISTENT_LOGIN_TTL = PERSISTENT_LOGIN_DAYS * 86400
PERSISTENT_LOGIN_COOKIE_MAX_AGE = _env_int("PERSISTENT_LOGIN_COOKIE_MAX_AGE",
                                           PERSISTENT_LOGIN_COOKIE_MAX_AGE_DEFAULT,
                                           86400, PERSISTENT_LOGIN_COOKIE_MAX_AGE_CAP)


# ---------------------------------------------------------------- 지표 조건 알림
# 김프·공포탐욕·롱숏이 정한 선을 넘는 순간 1초 안에 문자로 알리는 조건알림.
# metric 키는 collector.collect_market() 의 values 키와 화면·DB 에서 같이 쓴다.
ALERT_METRICS = {
    "kimp_pct": {"label": "김치프리미엄", "unit": "%", "min": -50.0, "max": 50.0, "digits": 2},
    "fng": {"label": "공포탐욕지수", "unit": "", "min": 0.0, "max": 100.0, "digits": 0},
    "long_pct": {"label": "바이낸스 롱 비율", "unit": "%", "min": 0.0, "max": 100.0, "digits": 1},
    # PR #42 — 크립토 파생지표 센터: 펀딩비(8시간 정산)도 회원이 직접 선을 정한다.
    # 단위는 퍼센트(0.01% = 0.0001). 4자리로 표시해 0.0056% 같은 작은 값도 읽힌다.
    "funding_pct": {"label": "바이낸스 펀딩비", "unit": "%", "min": -1.0, "max": 1.0, "digits": 4},
}
ALERT_OPERATORS = (">=", "<=")
ALERT_COOLDOWN_MINUTES = 360          # 기본 쿨다운 6시간 (같은 조건 중복 문자 방지)
ALERT_COOLDOWN_MIN = 30
ALERT_COOLDOWN_MAX = 1440
ALERT_LABEL_MAX = 60

# ---------------------------------------------------------------- 공식 일정 알림 예약 (PR #42)
# 공식 일정 카드의 "발표 10분 전 알림 예약" — 로그인 회원이 일정 단위로 저장한다.
# 발송은 웹 푸시(이 기기 구독)로만 하고, 문자 발송 비용은 쓰지 않는다.
EVENT_REMINDER_LEAD_MINUTES = 10
EVENT_REMINDER_MAX_PER_USER = 20
# cron(1분 주기)이 놓친 구간을 따라잡는 허용 폭. 이보다 오래 지난 예약은 보내지 않고 사유를 남긴다.
EVENT_REMINDER_GRACE_MINUTES = 20

# ---------------------------------------------------------------- S/A등급 속보 문자 (PR #24)
# 관심자산 10종 → 공식 원문 태그. public/signup.html 의 ASSET_TAGS 와 같은 규칙을 쓴다.
# (BTC·비트코인, 엔비디아·NVDA, 하이닉스 같은 별칭까지 같은 글을 가리키도록 맞춘다)
WATCHLIST_ASSET_TAGS = {
    "BTC": ["BTC", "비트코인"],
    "ETH": ["ETH", "이더리움", "이더"],
    "NVDA": ["NVDA", "엔비디아"],
    "AAPL": ["AAPL", "애플"],
    "TSLA": ["TSLA", "테슬라"],
    "삼성전자": ["삼성전자", "005930"],
    "SK하이닉스": ["SK하이닉스", "하이닉스", "000660"],
    "나스닥": ["나스닥", "NASDAQ", "NDX"],
    "코스피": ["코스피", "KOSPI", "KRX"],
    "연준·금리": ["연준", "금리", "FOMC", "CPI", "PCE"],
}
# 속보 등급 표기 — 푸시 제목과 '내 알림' 이력에 쓴다(문자 발송은 없다).
BREAKING_ALERT_API_LABELS = {"S": "S긴급 속보", "A": "A주요 속보"}
BREAKING_ALERT_LEVELS = ("S", "A")


# ---------------------------------------------------------------- 중요도 등급
# S(긴급) · A(주요) · B(일반). 화면에서는 S 를 빨간 배지로 강조한다.
IMPORTANCE_LEVELS = {
    "S": {"label": "긴급", "order": 0, "color": "#B3261E"},
    "A": {"label": "주요", "order": 1, "color": "#8C6B2F"},
    "B": {"label": "일반", "order": 2, "color": "#5D5A50"},
    # C(참고): P1 등급 규칙 — 피드에만 보이고 알림은 보내지 않는다.
    #   [기재정정] 중 금액·일정 변화가 없는 정정, 스팩 관리종목 우려 예고, 단순 첨부 정정.
    "C": {"label": "참고", "order": 3, "color": "#6B6B63"},
}
# 알림을 보내는 등급 — C 는 알림 대상이 아니다.
ALERT_IMPORTANCE = ("S", "A")
IMPORTANCE_DEFAULT = "B"

CATEGORIES = {
    "coin": {"label": "코인", "color": "#B45309"},
    "kr-stock": {"label": "국내주식", "color": "#14532D"},
    "us-stock": {"label": "미국주식", "color": "#1E3A5F"},
    "macro": {"label": "경제·공시", "color": "#8A1C1C"},
    "disclosure": {"label": "공시", "color": "#3F3F46"},
}

SOURCE_GRADES = {
    "primary": "1차 공식",
    "filing": "전자공시",
    "exchange": "거래소",
    "exchange_official": "거래소 공식",
    "market": "시장 데이터",
}


def load_env() -> None:
    """claredex-v2/.env 가 있으면 읽어 환경변수로 올린다 (기존 값 우선)."""
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


def dart_api_key() -> str:
    """.env 까지 반영한 OpenDART 인증키(구 이름 OPENDART_API_KEY 도 계속 인정)."""
    return (os.environ.get("DART_API_KEY") or os.environ.get("OPENDART_API_KEY") or "").strip()


def now_kst() -> datetime:
    return datetime.now(tz=KST)


def iso_kst(dt: datetime | None = None) -> str:
    dt = dt or now_kst()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).replace(microsecond=0).isoformat()


def breaking_alert_label(importance: str | None) -> str:
    """속보 등급 표기 — S 는 'S긴급 속보', A 는 'A주요 속보'(푸시 제목·알림 이력)."""
    return BREAKING_ALERT_API_LABELS.get(str(importance or "").upper(), "속보")


def alert_metric_label(metric: str) -> str:
    return (ALERT_METRICS.get(metric) or {}).get("label", metric)


def fmt_alert_value(metric: str, value: float | int | None) -> str:
    """화면·문자에 쓰는 지표 표기 (김프는 부호 포함, 공포탐욕은 정수)."""
    if value is None:
        return "-"
    meta = ALERT_METRICS.get(metric) or {}
    digits = int(meta.get("digits", 2))
    unit = meta.get("unit", "")
    number = (f"{float(value):+.{digits}f}" if metric in ("kimp_pct", "funding_pct")
              else f"{float(value):.{digits}f}")
    return f"{number}{unit}"


def parse_kst(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def kst_from_utc_string(value: str) -> datetime:
    """RFC822(GMT) 문자열을 KST datetime 으로."""
    from email.utils import parsedate_to_datetime

    dt = parsedate_to_datetime(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(KST)


def fmt_kst(dt: datetime, pattern: str = "%Y-%m-%d %H:%M") -> str:
    return dt.astimezone(KST).strftime(pattern)


def fmt_krw(value: float) -> str:
    return f"{value:,.0f}원"


def ensure_dirs() -> None:
    for path in (DATA_DIR, PUBLIC_DIR, IMAGE_DIR, REELS_MEDIA_DIR):
        path.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------- 공식 일정

def normalize_calendar(data: dict | None) -> dict:
    """calendar.json 을 화면·API 가 그대로 쓸 수 있는 형태로 정리한다.

    · 빈 칸(—·""·None)은 쓰지 않는다. 제목·발표 시각이 없는 일정은 목록에서 빼고,
      부가 문구는 기관 공식 일정 페이지 기준의 기본 문장으로 채운다.
    · importance 는 S/A/B 만 인정한다(그 외 값은 A).
    """
    data = data if isinstance(data, dict) else {}
    events: list[dict] = []
    seen: set[str] = set()
    for raw in data.get("events") or []:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()
        datetime_kst = str(raw.get("datetime_kst") or "").strip()
        org = str(raw.get("org") or "").strip()
        if not title or not org or not datetime_kst:
            continue
        try:
            parse_kst(datetime_kst)
        except Exception:
            continue
        event_id = str(raw.get("id") or f"{org}-{datetime_kst}").strip()
        if event_id in seen:
            continue
        seen.add(event_id)
        level = str(raw.get("importance") or "A").upper()
        if level not in IMPORTANCE_LEVELS:
            level = "A"
        event = {
            "id": event_id,
            "title": title,
            "org": org,
            "datetime_kst": datetime_kst,
            "local_time": str(raw.get("local_time") or "").strip(),
            "note": str(raw.get("note") or "").strip()
                    or f"{org} 공식 일정 페이지에서 확인한 발표 예정 시각입니다.",
            "checkpoint": str(raw.get("checkpoint") or "").strip(),
            "watch": str(raw.get("watch") or "").strip(),
            "source_url": str(raw.get("source_url") or "").strip(),
            "grade": str(raw.get("grade") or SOURCE_GRADES["primary"]).strip(),
            "importance": level,
            "importance_label": IMPORTANCE_LEVELS[level]["label"],
        }
        # 발표 전 확인할 3가지 (PR #42) — 기관 발표문에 담기는 항목만 적는다(권유 아님).
        raw_checklist = raw.get("checklist")
        checklist: list[str] = []
        if isinstance(raw_checklist, list):
            for item in raw_checklist:
                text = str(item or "").strip()
                if text and text not in checklist:
                    checklist.append(text)
                if len(checklist) >= 3:
                    break
        if checklist:
            event["checklist"] = checklist
        events.append(event)
    events.sort(key=lambda e: parse_kst(e["datetime_kst"]))
    out = {k: v for k, v in data.items() if k != "events"}
    out["ok"] = bool(data.get("ok", True))
    out["timezone"] = out.get("timezone") or "Asia/Seoul"
    out["events"] = events
    return out


def load_calendar() -> dict:
    """저장소의 calendar.json → (없으면) data/calendar.json 순서로 읽는다."""
    for path in (CALENDAR_PATH, LEGACY_CALENDAR_PATH):
        try:
            return normalize_calendar(json.loads(path.read_text(encoding="utf-8")))
        except Exception:
            continue
    return normalize_calendar({"events": []})


# 참고: 컨테이너의 UTC 오프셋 확인용 상수 (테스트에서 사용)
KST_OFFSET = timedelta(hours=9)
