"""ClareDEX v2 웹 서버.

public/ 정적 파일 + JSON API.
  GET  /                     메인
  GET  /signup(.html)        10초 가입 + 관심자산 온보딩
  GET  /admin/, /admin       운영자 전용 관리자 콘솔 — 로그인 전에는 로그인 화면만,
                             세션이 있으면 콘솔 본문(console.html · KPI · 회원 · 콘텐츠 · 수집기 · 보안)
  GET  /sitemap.xml          메인·가입·글 고유 주소(/p/<id>)를 담은 사이트맵 (동적 생성)
  GET  /robots.txt           크롤러 규칙 (/·허용, /admin/·/api/ 차단 + sitemap 위치)
  GET  /manifest.webmanifest  PWA 설치 매니페스트 (이름·아이콘·start_url=?utm_source=pwa)
  GET  /sw.js                Service Worker — 웹 푸시 + 오프라인 껍데기(PWA 설치 조건)
  GET  /p/<id>, /p/<id>-<slug>  글 1건 서버 렌더링 — 3초 결론·핵심 수치·영향 자산·원문 시각·OG·NewsArticle
  GET  /api/ticker           실시간 지표 (실패 시 data/market_cache.json 폴백)
  GET  /api/market           가입 화면용 현재 지표 + 지표 조건 알림 지표(kimp_pct·fng·long_pct)
  GET  /api/posts            ?category= &tag= &q= &importance= &limit=   (공개 글만 · S/A/B)
  GET  /api/posts/<id>       글 1건 공개 JSON — 내부 필드(품질 플래그·원문 해시·품질 점수) 제외
  GET  /api/latency          내부 실측(모니터링·검증용) — 최근 20건의 발표→게시 지연 중앙값·출처별 실측 (v84: 고객 화면 비노출)
  GET  /api/stats            오늘(KST 자정 기준) 확인 건수 · 최근 확인 건수 · 오늘 국내 공시 유형별 건수
  GET  /api/signup-proof     가입 화면 체험 카드 — 최신 공개 글 1건(제목·3초 결론·핵심 숫자) + 같은 유형 과거 사례 1건(실제 1일·3일)
  GET  /api/calendar         KST 공식 일정
  GET  /api/auth/channels    본인인증 발송 채널 상태 (SMTP/Resend/SMS 설정 여부·샌드박스 여부)
  POST /api/auth/send-email-otp   {email}            이메일 인증번호 발송 (가입은 이 API 없이 진행)
  POST /api/auth/verify-email-otp {email, code}      이메일 인증번호 확인
  POST /api/auth/send-sms-otp     {phone, purpose:'signup'|'reset'}  휴대폰 인증번호 발송 (purpose=login 은 차단 · 비밀번호 로그인 안내)
  POST /api/auth/verify-sms-otp   {phone, code, email?}  휴대폰 인증번호 확인
  GET  /api/push/public-key  웹 푸시 VAPID 공개키 (Service Worker + PushManager)
  POST /api/push/subscribe   {endpoint, keys:{p256dh, auth}}  이 기기 푸시 구독 저장 · 로그인 번호 연결
  POST /api/push/test        {endpoint?}  이 기기로 테스트 푸시 1건 즉시 발송
  POST /api/signup           {phone, watchlist, email?, name?, marketing_agreed?, alert_rule?, password?}  (휴대폰 인증번호 필수 · 비밀번호는 선택(v79) · 이메일은 인증번호 없이 형식만 확인해 저장 · 이름은 선택 · 마케팅_agreed 는 신규 가입 시 필수(v81))
  POST /api/leads            {kind:'pro_waitlist'|'inquiry', phone?, contact?, interest?, ...}  Pro 대기 · 1:1 문의 저장 (공개 · IP당 10분 5건)
  POST /api/watchlist        {email|phone, watchlist}
  GET  /api/me/preferences   내 알림 설정 (관심종목·야간 문자·알림 등급·닉네임) · 쿠키 없으면 401
  PATCH /api/me/preferences  {watchlist?, sms_enabled?, alert_threshold?, nickname?}  보낸 항목만 저장 (POST 도 같은 동작)
  GET  /api/me/alerts        내 최근 비상벨·S/A등급 속보 발송 이력 10건 (쿠키 없으면 401) · '내 알림 설정' 모달 하단
  GET  /api/alerts           (세션 전용) 내 지표 알림 조건 · 전화번호는 마스킹 · 비로그인 401
  POST /api/alerts           (세션 전용) {alert_rule:{...}} | {active:false} — phone 파라미터 무시

내 종목 10초 무료 진단 (v91)
  POST /api/diagnose-preview  {ticker, pnl_band, concern, include_locked?}  실제 posts DB 원문으로 확인 순서 4단계
                              (1단계는 누구나 · 2~4단계·과거 사례는 회원 세션에만 — 서버가 잠금을 지킨다)

내 포지션 시장관점 진단 (5회차)
  POST /api/position/analyze {consent:true, image?|manual?, variant?}  차트 캡처 추출(확인 폼) 또는 확인값으로 결과
  GET  /api/market/quote?symbol=BTC&exchange=바이낸스   현재가 자동 채움 — 거래소 시세(실패 시 시장 캐시 환산)
  GET  /api/position/today   오늘 진단 건수 (0이면 화면에서 숨김)
  GET  /api/position/<token> 무료 결과 — 로그인 세션에만 checkpoints 본문 포함
  POST /api/position/<token>/unlock  로그인 세션에서 체크포인트 해제
  GET  /api/position/card/<token>.png  마스킹된 공유 카드

운영자 API (모두 세션 쿠키 필요 · 미로그인 401)
  GET  /api/admin/session            현재 운영자 세션 상태
  GET  /api/admin/overview           KPI · 14일 가입 추이 · 분포 · 최근 가입/글 · 수집기 상태
  GET  /api/admin/users              ?q= &provider= &limit= &offset=   회원 목록
  GET  /api/admin/posts              ?category= &source= &status= &q= &limit= &offset=   글 목록
  GET  /api/admin/posts/duplicates   제목이 같은공개 글 묶음 (오래된 중복 숨김용) · 최신 1건만 남긴다
  GET  /api/admin/collector          수집기 상태 · 최근 실행 결과 · 로그
  GET  /api/admin/security           비밀번호 저장 방식 · 보안 설정 · 최근 감사 로그
  GET  /api/admin/sns-studio         오늘의 쓰레드 글 + 7일 포맷 로테이션 + 인스타 릴스 기획
  GET  /api/naver-drafts             네이버 초안 목록
  POST /api/admin/login              {password} → 세션 쿠키 발급
  POST /api/admin/logout             세션 쿠키 폐기
  GET  /api/admin/leads              ?kind= &status= &q=   전자책 요청·Pro 대기·1:1 문의 목록 + 현황
  PATCH /api/admin/leads/<id>        {status, note}   대기 → 발송완료 등 상태 변경
  GET  /api/admin/push/status        운영자 문의 알림 기기(구독) 수·상태
  POST /api/admin/push/subscribe     {endpoint, keys{p256dh,auth}}  이 기기를 문의 알림 수신 기기로 등록
  POST /api/admin/push/test          등록된 기기로 테스트 알림 1건
  POST /api/admin/posts/status       {id, status}  공개↔숨김
  POST /api/admin/posts/delete       {id}          글 삭제(연결 초안 포함)
  GET  /api/admin/comments           ?q= &limit= &offset=   최근 댓글(스팸 점검용 · 글 제목 포함)
  DELETE /api/admin/comments/<id>    댓글 삭제(대댓글 포함) — /admin/ 댓글 관리 탭에서 호출
  POST /api/admin/collect            {trigger}     collector.py → naver_drafts.py 백그라운드 실행
  POST /api/admin/change-password    {current_password, new_password, confirm_password}
  GET  /api/admin/telegram           신규 가입 텔레그램 알림 연결 상태 (봇 토큰은 마스킹)
  POST /api/admin/telegram           {bot_token, chat_id} | {clear:true}  봇 연결 저장·해제 (/admin/#security)
  POST /api/admin/telegram/test      지금 설정으로 테스트 알림 1통 (실패 사유를 그대로 돌려준다)
  POST /api/admin/telegram/discover  getUpdates 로 내 chat id 후보 조회 (봇에게 /start 후)

공개 참여 API 스팸 방지 (IP 기준 60초 슬라이딩 윈도우)
  POST /api/posts/<id>/comments      댓글 5건/60초 초과 → 429 {code: rate_limited}
  POST /api/posts/<id>/reactions     반응 30회/60초 초과 → 429 {code: rate_limited}

운영자 인증
  · 비밀번호 해시는 data/admin_auth.json (컨테이너 /app/data/admin_auth.json · 마운트 볼륨) 에
    PBKDF2-HMAC-SHA256 + salt 로 저장됩니다. 파일이 있으면 그것이 최우선이고, 없을 때는
    환경변수 ADMIN_PASSWORD (또는 .env)를 쓰며, 둘 다 없으면 기동 때 임의 비밀번호를 만들어
    이 파일에 저장하고 기동 로그에 1회만 표시합니다(하드코딩 기본값 없음).
  · /api/admin/change-password 는 해시 파일을 원자적으로 교체하므로 컨테이너를 재시작해도 유지됩니다.
  · 세션은 무작위 토큰 + HttpOnly·SameSite=Lax 쿠키이고, DB(data/claredex.db · 마운트 볼륨)의
    admin_sessions 테이블에 sha256 지문으로 저장합니다. 30일 유효하며, 사용할 때마다(1시간 간격)
    만료가 30일 뒤로 늘어나는 sliding renewal 이 걸립니다. 컨테이너 재빌드·재시작에도 유지됩니다.
  · 상태를 바꾸는 요청은 같은 출처(Origin)에서 온 것만 받습니다.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from xml.sax.saxutils import escape as xml_escape

import config

config.load_env()

import admin_totp  # noqa: E402
import authflow  # noqa: E402
import briefing  # noqa: E402
import card as card_schema  # noqa: E402
import chart_analysis  # noqa: E402  (v99 /chart 자동 파동 차트 분석)
import collector  # noqa: E402
import content  # noqa: E402
import db  # noqa: E402
import diagnose  # noqa: E402  (v91 내 종목 10초 무료 진단)
import history_insights  # noqa: E402  (v70 잠금 보상 — 실제 과거 사례)
import p2  # noqa: E402
import position_diag  # noqa: E402  (5회차 내 포지션 시장관점 진단)
import push_service  # noqa: E402
import seo_hub  # noqa: E402  (v96 날짜 고정 SEO 스니펫 · 공시 유형 허브)
import sns_studio  # noqa: E402
import telegram_alerts  # noqa: E402

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
PROVIDERS = {"email", "phone", "web", "kakao", "google", "naver"}
# 문자(SMS) 인증번호를 보낼 수 있는 목적 — 가입과 비밀번호 재설정뿐이다(v72).
#   일반 로그인은 번호 + 비밀번호라 문자를 쓰지 않는다(솔라피 비용 0원).
OTP_PURPOSES = {"signup", "reset"}
# 실시간 시세 캐시 — 화면이 3초 주기로 부르므로 2.5초만 묶는다(PR #51).
# 오래된 20초 캐시는 화면 숫자가 멈춰 보이게 했다.
TICKER_TTL = 2.5
_ticker_lock = threading.Lock()
_ticker_cache: dict | None = None
_ticker_cache_at = 0.0
_ticker_saved_at = 0.0
# 실패 폴백 캐시는 30초에 한 번만 디스크에 쓴다(3초마다 JSON 쓰기 방지).
TICKER_SAVE_EVERY = 20.0
# SQLite INTEGER 는 부호 있는 64비트다. 이보다 큰 정수를 그대로 넘기면
#   OverflowError 가 나 /p/<거대한 수> 가 502 로 죽는다(2026-12-08 보안 수정).
SQLITE_INT_MAX = 2 ** 63 - 1

# ---------------------------------------------------------------- 운영자 인증
ADMIN_COOKIE = "claredex_admin"
ADMIN_SESSION_TTL = 30 * 24 * 3600  # 30일 (쿠키 Max-Age 도 같은 값)
# sliding renewal: 세션을 쓰면 만료를 30일 뒤로 다시 민다. 1시간에 한 번만 쓴다(쿠키 재전송 최소화).
ADMIN_SESSION_RENEW_INTERVAL = 3600.0
# last_seen 갱신도 매 요청마다 쓰지 않고 이 간격으로만 (관리자 콘솔 폴링이 DB 를 두드리지 않게).
ADMIN_SESSION_TOUCH_INTERVAL = 60.0
# 하드코딩 기본 비밀번호는 없다. ADMIN_PASSWORD 도 admin_auth.json 도 없으면
# 기동 시 secrets.token_urlsafe(16) 로 임의 비밀번호를 한 번 만들어 해시 파일에 저장한다.
ADMIN_LOGIN_MAX_FAILS = 10  # 같은 IP 기준
ADMIN_LOGIN_WINDOW = 300.0  # 4xx 실패 누적 구간(초)
# IP 를 바꿔 가며 시도하는 무차별 대입은 위 IP 제한을 그대로 통과한다.
#   → IP 와 무관한 전역(계정) 실패 카운터로 일정 횟수를 넘기면 잠시 잠근다(지수 증가).
ADMIN_LOGIN_GLOBAL_MAX_FAILS = 20
ADMIN_LOGIN_GLOBAL_WINDOW = 900.0
ADMIN_LOCK_BASE_SECONDS = 300.0
ADMIN_LOCK_MAX_SECONDS = 3600.0

_admin_lock = threading.Lock()
# P0-6: 세션마다 IP·기기·발급/마지막 사용 시각을 남긴다 — 이제 DB(admin_sessions)에 남긴다.
_admin_known_ips: set[str] = set()  # 새 IP 로그인 알림 판단용(최근 성공 로그인 IP)
_admin_login_fails: dict[str, list[float]] = {}  # client ip → 실패 시각 목록
_admin_login_global_fails: list[float] = []  # IP 무관 실패 시각(계정 잠금용)
_admin_lock_until: float = 0.0
_admin_lock_level: int = 0

# ---------------------------------------------------------------- 신뢰 프록시
# Traefik(운영) · 로컬 검증(127.0.0.1)만 신뢰한다. 클라이언트가 직접 붙은 경우
#   (peer 가 공인 IP)에는 X-Forwarded-For 를 절대 믿지 않는다 — 헤더 회전으로
#   레이트리밋·잠금을 우회하던 구멍을 막는다.
# CLAREDEX_TRUSTED_PROXIES 에 쉼표로 IP/CIDR 을 넣으면 그 목록만 신뢰한다.
# CLAREDEX_TRUSTED_PROXY_HOPS 는 신뢰 프록시가 덧붙인 홉 수(기본 1 · Traefik 한 대).
def _parse_trusted_proxies(raw: str) -> list:
    out = []
    for item in str(raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            out.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
    return out


TRUSTED_PROXIES = _parse_trusted_proxies(os.environ.get("CLAREDEX_TRUSTED_PROXIES", ""))
try:
    TRUSTED_PROXY_HOPS = max(0, int(os.environ.get("CLAREDEX_TRUSTED_PROXY_HOPS") or 1))
except ValueError:
    TRUSTED_PROXY_HOPS = 1


def _ip_or_none(value: str | None):
    try:
        return ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return None


def is_trusted_proxy(peer: str) -> bool:
    """바로 앞에 붙은 peer 가 신뢰하는 리버스 프록시인가."""
    ip = _ip_or_none(peer)
    if ip is None:
        return False
    if TRUSTED_PROXIES:
        return any(ip in net for net in TRUSTED_PROXIES)
    # 기본값: 루프백·사설 대역(도커 브리지 172.16/12 포함)만 프록시로 본다.
    return bool(ip.is_loopback or ip.is_private or ip.is_link_local)


def resolve_client_ip(peer: str, forwarded_for: str | None = None,
                      real_ip: str | None = None, hops: int | None = None) -> str:
    """신뢰 프록시 뒤에서 실제 클라이언트 IP 를 고른다.

    · peer 가 신뢰 프록시가 아니면 peer 그대로(헤더 무시)
    · X-Forwarded-For 는 **오른쪽(프록시가 붙인) 홉**만 본다 — 왼쪽 값은 클라이언트가 넣을 수 있다
    · 형식이 깨진 값은 버리고 peer 로 돌아간다
    """
    peer = str(peer or "").strip()
    limit = TRUSTED_PROXY_HOPS if hops is None else max(0, int(hops))
    if limit <= 0 or not is_trusted_proxy(peer):
        return peer
    chain = [part.strip() for part in str(forwarded_for or "").split(",") if part.strip()]
    if len(chain) >= limit:
        candidate = chain[-limit]
        if _ip_or_none(candidate):
            return candidate
        return peer
    real = _ip_or_none(real_ip)
    if real is not None:
        return str(real)
    return peer

# ---------------------------------------------------------------- 스팸 방지 (댓글·반응)
# IP 기준 슬라이딩 윈도우. 저장까지 끝난 요청만 센다(형식 오류는 세지 않는다).
ENGAGEMENT_RATE_LIMITS: dict[str, tuple[int, float]] = {
    "comments": (5, 60.0),    # 60초에 댓글 5개
    "reactions": (30, 60.0),  # 60초에 반응 30회
    "votes": (30, 60.0),      # 60초에 관점 투표 30회(여러 글을 넘겨 보는 사람을 덮는다)
    "plaza": (3, 60.0),       # 60초에 한줄 의견 3건 — 도배 방지
    "track": (180, 60.0),     # 60초에 화면 이벤트 180건 (사람 1명이 낼 수 있는 양보다 넉넉하다)
    "push_subscribe": (20, 60.0),  # 60초에 푸시 구독 20회 (한 기기 재연결을 넉넉히 덮는다)
    "push_test": (5, 60.0),        # 60초에 테스트 푸시 5회 — 같은 기기를 반복해서 찌르지 않게
    "leads": (5, 600.0),           # 10분에 리드 5건 — Pro 대기·문의 폼 도배를 막는다
    "position": (6, 600.0),        # 10분에 포지션 진단 6건 — 비전 호출 비용·도배를 막는다
    "account_lookup": (20, 300.0),  # 5분에 번호 가입 여부 조회 20회 — 회원 명부 수집(열거)을 늦춘다
    "diagnose": (40, 600.0),       # 10분에 종목 진단 40건 — 여러 종목을 바꿔 보는 사람을 덮는다
}
ENGAGEMENT_RATE_MESSAGE = "잠시 후 다시 시도해 주세요."
_engagement_rate_lock = threading.Lock()
_engagement_rate_hits: dict[str, dict[str, list[float]]] = {}  # 종류 → ip → 요청 시각

# ---------------------------------------------------------------- OTP 발송 상한
# SMS OTP 는 건당 요금이 나간다. 번호를 바꿔 가며 호출하면 대상별 제한(30초·10분 6회)만으로는
#   솔라피 요금이 그대로 청구된다 → IP·전역(10분)·일일 상한을 둔다(2026-12-08 보안 수정).
try:
    OTP_SEND_IP_MAX = max(1, int(os.environ.get("CLAREDEX_OTP_IP_MAX") or 20))
except ValueError:
    OTP_SEND_IP_MAX = 20
try:
    OTP_SEND_GLOBAL_MAX = max(1, int(os.environ.get("CLAREDEX_OTP_GLOBAL_MAX") or 100))
except ValueError:
    OTP_SEND_GLOBAL_MAX = 100
try:
    OTP_SEND_DAILY_MAX = max(1, int(os.environ.get("CLAREDEX_OTP_DAILY_MAX") or 500))
except ValueError:
    OTP_SEND_DAILY_MAX = 500
OTP_SEND_IP_WINDOW = 600.0
_otp_send_lock = threading.Lock()
_otp_send_by_ip: dict[str, list[float]] = {}
_otp_send_global: list[float] = []
_otp_send_day: dict[str, object] = {"date": "", "count": 0}


def otp_send_status(ip: str) -> tuple[bool, int]:
    """(한도 초과 여부, 남은 대기 초) — 아직 기록하지 않는다."""
    now = time.time()
    today = config.iso_kst()[:10]
    with _otp_send_lock:
        hits = [t for t in _otp_send_by_ip.get(ip, []) if now - t < OTP_SEND_IP_WINDOW]
        if hits:
            _otp_send_by_ip[ip] = hits
        else:
            _otp_send_by_ip.pop(ip, None)
        if len(hits) >= OTP_SEND_IP_MAX:
            return True, max(1, int(OTP_SEND_IP_WINDOW - (now - hits[0])))
        recent = [t for t in _otp_send_global if now - t < OTP_SEND_IP_WINDOW]
        _otp_send_global[:] = recent
        if len(recent) >= OTP_SEND_GLOBAL_MAX:
            return True, max(1, int(OTP_SEND_IP_WINDOW - (now - recent[0])))
        if _otp_send_day.get("date") != today:
            _otp_send_day.clear()
            _otp_send_day.update({"date": today, "count": 0})
        if int(_otp_send_day.get("count") or 0) >= OTP_SEND_DAILY_MAX:
            return True, 3600
    return False, 0


def otp_send_record(ip: str) -> None:
    now = time.time()
    today = config.iso_kst()[:10]
    with _otp_send_lock:
        _otp_send_by_ip.setdefault(ip, []).append(now)
        _otp_send_global.append(now)
        if _otp_send_day.get("date") != today:
            _otp_send_day.clear()
            _otp_send_day.update({"date": today, "count": 0})
        _otp_send_day["count"] = int(_otp_send_day.get("count") or 0) + 1


def reset_otp_send_limits() -> None:
    """검증·테스트에서 카운터를 비운다."""
    with _otp_send_lock:
        _otp_send_by_ip.clear()
        _otp_send_global.clear()
        _otp_send_day.clear()


def engagement_rate_status(kind: str, ip: str) -> tuple[bool, int]:
    """(제한 초과 여부, 남은 대기 초). 아직 요청을 기록하지 않는다."""
    limit, window = ENGAGEMENT_RATE_LIMITS[kind]
    now = time.time()
    with _engagement_rate_lock:
        bucket = _engagement_rate_hits.setdefault(kind, {})
        hits = [t for t in bucket.get(ip, []) if now - t < window]
        if hits:
            bucket[ip] = hits
        else:
            bucket.pop(ip, None)
        if len(hits) >= limit:
            retry_after = max(1, int(round(window - (now - hits[0]) + 0.5)))
            return True, retry_after
    return False, 0


def engagement_rate_record(kind: str, ip: str) -> None:
    """저장에 성공한 요청 1건을 기록한다."""
    window = ENGAGEMENT_RATE_LIMITS[kind][1]
    now = time.time()
    with _engagement_rate_lock:
        bucket = _engagement_rate_hits.setdefault(kind, {})
        hits = [t for t in bucket.get(ip, []) if now - t < window]
        hits.append(now)
        bucket[ip] = hits


def reset_engagement_rate_limits() -> None:
    """검증·테스트에서 카운터를 비운다."""
    with _engagement_rate_lock:
        _engagement_rate_hits.clear()


# 비밀번호 해시 파일 (기본: data/admin_auth.json — docker 볼륨으로 마운트되어 재시작에도 유지)
ADMIN_AUTH_PATH = Path(
    os.environ.get("CLAREDEX_ADMIN_AUTH_FILE") or (config.DATA_DIR / "admin_auth.json")
)
ADMIN_AUDIT_PATH = Path(
    os.environ.get("CLAREDEX_ADMIN_AUDIT_FILE") or (config.DATA_DIR / "admin_audit.jsonl")
)
ADMIN_HASH_ALGO = "pbkdf2_sha256"
ADMIN_HASH_ITERATIONS = 240_000
ADMIN_PASSWORD_MIN = 10
ADMIN_PASSWORD_MAX = 200
ADMIN_AUDIT_KEEP = 400

_auth_file_lock = threading.Lock()
_auth_cache: dict | None = None
_auth_cache_mtime: float | None = None
_audit_lock = threading.Lock()


def _fallback_admin_password() -> str:
    """해시 파일이 아직 없을 때 쓰는 초기 비밀번호 — 환경변수뿐이다(하드코딩 기본값 없음)."""
    return (os.environ.get("ADMIN_PASSWORD") or "").strip()


def admin_password() -> str:
    """초기(폴백) 비밀번호. 해시 파일이 있으면 그 값이 우선이므로 인증에는 쓰지 않는다."""
    return _fallback_admin_password()


def admin_password_is_default() -> bool:
    """초기 비밀번호가 환경변수로도 설정되지 않은 상태(인증 불가)."""
    return not bool(_fallback_admin_password())


def bootstrap_admin_password() -> str | None:
    """해시 파일도 ADMIN_PASSWORD 도 없을 때 최초 1회 임의 비밀번호를 만들어 저장한다.

    반환값은 방금 만든 평문 비밀번호(기동 로그 1회 안내용). 이미 자격 증명이 있으면 None.
    운영 데이터(admin_auth.json)가 있으면 절대 건드리지 않는다.
    """
    if _read_admin_auth(force=True) is not None:
        return None
    if _fallback_admin_password():
        return None
    # 테스트 하네스 전용: 임의 값을 쓰면 로그인 재현이 어려우므로 고정값을 허용한다.
    #   운영에서는 이 변수를 설정하지 않는다(.env.example 에도 넣지 않는다).
    test_password = (os.environ.get("CLAREDEX_TEST_ADMIN_PASSWORD") or "").strip()
    password = test_password or secrets.token_urlsafe(16)
    try:
        set_admin_password(password, updated_by="bootstrap")
    except OSError as exc:  # noqa: BLE001 — 파일을 못 쓰면 인증 불가 상태로 두고 알린다
        print(f"[admin] 초기 비밀번호를 저장하지 못했습니다: {exc}")
        return None
    return password if not test_password else None


def _read_admin_auth(force: bool = False) -> dict | None:
    """data/admin_auth.json 을 읽는다. 파일이 없거나 형식이 잘못되면 None."""
    global _auth_cache, _auth_cache_mtime
    with _auth_file_lock:
        try:
            mtime = ADMIN_AUTH_PATH.stat().st_mtime
        except OSError:
            _auth_cache, _auth_cache_mtime = None, None
            return None
        if not force and _auth_cache is not None and _auth_cache_mtime == mtime:
            return _auth_cache
        try:
            raw = json.loads(ADMIN_AUTH_PATH.read_text(encoding="utf-8"))
            if (not isinstance(raw, dict) or raw.get("algorithm") != ADMIN_HASH_ALGO
                    or not raw.get("salt") or not raw.get("hash")):
                return None
            int(raw.get("iterations") or ADMIN_HASH_ITERATIONS)
        except Exception:  # noqa: BLE001
            return None
        _auth_cache, _auth_cache_mtime = raw, mtime
        return raw


def admin_password_source() -> str:
    """file(해시 파일) · env(.env/환경변수) · unset(둘 다 없음 — 로그인 불가)."""
    if _read_admin_auth() is not None:
        return "file"
    return "env" if not admin_password_is_default() else "unset"


def admin_auth_info() -> dict:
    record = _read_admin_auth()
    return {
        "storage": admin_password_source(),
        "path": str(ADMIN_AUTH_PATH),
        "algorithm": ADMIN_HASH_ALGO,
        "iterations": int((record or {}).get("iterations") or ADMIN_HASH_ITERATIONS),
        "updated_at": (record or {}).get("updated_at"),
        "updated_by": (record or {}).get("updated_by"),
        "min_length": ADMIN_PASSWORD_MIN,
    }


def verify_admin_password(password: str) -> bool:
    """해시 파일 우선, 없으면 환경변수와 비교 (타이밍 세이프). 기본값은 없다."""
    if not password:
        return False
    record = _read_admin_auth()
    if record is not None:
        try:
            salt = base64.b64decode(record["salt"])
            expected = base64.b64decode(record["hash"])
            iterations = int(record.get("iterations") or ADMIN_HASH_ITERATIONS)
            digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt,
                                        iterations, dklen=len(expected))
            return hmac.compare_digest(digest, expected)
        except Exception:  # noqa: BLE001
            return False
    fallback = _fallback_admin_password()
    if not fallback:
        return False
    # 비밀번호에 한글이 올 수 있으므로 바이트로 비교한다.
    return hmac.compare_digest(password.encode("utf-8"), fallback.encode("utf-8"))


def _make_auth_record(password: str, updated_by: str) -> dict:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt,
                                 ADMIN_HASH_ITERATIONS, dklen=32)
    return {
        "version": 1,
        "algorithm": ADMIN_HASH_ALGO,
        "iterations": ADMIN_HASH_ITERATIONS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "hash": base64.b64encode(digest).decode("ascii"),
        "updated_at": config.iso_kst(),
        "updated_by": updated_by or "admin",
    }


def set_admin_password(password: str, updated_by: str = "admin") -> dict:
    """해시 파일을 원자적으로 교체하고 메모리 캐시를 즉시 갱신한다."""
    global _auth_cache, _auth_cache_mtime
    record = _make_auth_record(password, updated_by)
    ADMIN_AUTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = ADMIN_AUTH_PATH.with_name(ADMIN_AUTH_PATH.name + ".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, ADMIN_AUTH_PATH)
    with _auth_file_lock:
        _auth_cache = record
        try:
            _auth_cache_mtime = ADMIN_AUTH_PATH.stat().st_mtime
        except OSError:
            _auth_cache_mtime = None
    return record


def audit(action: str, detail: str = "", ip: str = "") -> None:
    """운영자 조치 기록 (data/admin_audit.jsonl · 최근 400줄 유지)."""
    entry = {"at": config.iso_kst(), "action": action, "detail": detail, "ip": ip}
    line = json.dumps(entry, ensure_ascii=False)
    with _audit_lock:
        try:
            ADMIN_AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
            with ADMIN_AUDIT_PATH.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            if ADMIN_AUDIT_PATH.stat().st_size > 400_000:
                lines = ADMIN_AUDIT_PATH.read_text(encoding="utf-8").splitlines()[-ADMIN_AUDIT_KEEP:]
                ADMIN_AUDIT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            print(f"[admin] 감사 로그 기록 실패: {exc}")


def _csv_cell(value: object) -> str:
    """CSV 한 칸 — 쉼표·따옴표·줄바꿈은 RFC 4180 로 감싸고, 수식 인젝션은 무력화한다.

    회원이 이름을 `=HYPERLINK(...)` 로 저장하면 운영자가 Excel 에서 열 때 실행된다.
    `= + - @` 와 탭·캐리지리턴으로 시작하는 값 앞에 작은따옴표를 붙여 글자로 만든다.
    """
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        text = "'" + text
    if any(ch in text for ch in (",", '"', "\n", "\r")):
        return '"' + text.replace('"', '""') + '"'
    return text


def read_audit(n: int = 20) -> list[dict]:
    try:
        lines = ADMIN_AUDIT_PATH.read_text(encoding="utf-8").splitlines()[-int(n):]
    except Exception:  # noqa: BLE001
        return []
    out = []
    for line in lines:
        try:
            item = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(item, dict):
            out.append(item)
    return list(reversed(out))


# ------------------------------------------------------- 수집기 백그라운드 실행
COLLECT_STATE_PATH = config.DATA_DIR / "collector_state.json"
# v89: 실행 중 표시도 파일로 남긴다 — 컨테이너를 재시작하면 메모리(_collect_job)의
#   running=True 가 사라져 '실행 중'이 영원히 남거나, 반대로 '기록 없음'만 보였다.
#   크론(collect.sh)도 같은 파일을 쓰므로 자동 수집이 도는 동안 어드민에 그대로 보인다.
COLLECT_JOB_PATH = config.DATA_DIR / "collector_job.json"
COLLECT_MIN_INTERVAL = 30.0     # 연속 클릭 방지 (초)
COLLECT_STEP_TIMEOUT = 420      # 단계별 최대 실행 시간 (초)
COLLECT_LOG_KEEP = 80
# 3단계 × 420초 + 여유. 이 시간을 넘긴 '실행 중' 은 죽은 실행으로 보고 실행을 풀어 준다.
COLLECT_STALE_SECONDS = 3 * COLLECT_STEP_TIMEOUT + 120

_collect_lock = threading.Lock()
_collect_job: dict = {"running": False, "started_at": None, "trigger": None}

COLLECT_STEPS = (
    ("collector.py",
     "import json, os, collector\n"
     "result = collector.run(max_new=int(os.environ.get('CLAREDEX_MAX_NEW_PER_RUN', '1')))\n"
     "print('__RESULT__' + json.dumps(result, ensure_ascii=False, default=str))\n"),
    ("naver_drafts.py", "import json, naver_drafts; "
                        "print('__RESULT__' + json.dumps(naver_drafts.run(), ensure_ascii=False, default=str))"),
    ("naver_publish.py",
     "import json, os, naver_publish\n"
     "result = naver_publish.run(limit=int(os.environ.get('CLAREDEX_NAVER_PER_RUN', '1')))\n"
     "print('__RESULT__' + json.dumps(result, ensure_ascii=False, default=str))\n"),
)


def collector_last_run() -> dict | None:
    try:
        data = json.loads(COLLECT_STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def write_collect_job(job: dict | None) -> None:
    """실행 중 표시 파일(작은 JSON 한 개) — 실패해도 수집을 막지 않는다."""
    try:
        COLLECT_JOB_PATH.parent.mkdir(parents=True, exist_ok=True)
        if job is None:
            COLLECT_JOB_PATH.unlink(missing_ok=True)
            return
        COLLECT_JOB_PATH.write_text(json.dumps(job, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"[collect] 실행 상태 파일 기록 실패: {exc}")


def read_collect_job() -> dict | None:
    try:
        data = json.loads(COLLECT_JOB_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _job_elapsed(job: dict | None) -> float | None:
    ts = (job or {}).get("started_ts")
    if not isinstance(ts, (int, float)):
        return None
    return max(0.0, time.time() - float(ts))


def collect_job_view() -> dict:
    """어드민에 보여 줄 '지금 실행' 상태 — 메모리 + 파일 + 크론 락을 합쳐 판단한다.

    · 메모리 실행(이 서버가 시작한 작업)이 우선
    · 그 밖에 크론이 남긴 job 파일이나 수집 락이 살아 있으면 '실행 중'으로 본다
    · 시작 시각에서 COLLECT_STALE_SECONDS 를 넘기면 죽은 실행으로 표시(stale=True)
    """
    with _collect_lock:
        memory = dict(_collect_job)
    job = None
    if memory.get("running"):
        job = {**memory, "source": "admin"}
    else:
        filed = read_collect_job()
        if filed and filed.get("running"):
            job = {**filed, "source": filed.get("source") or "cron"}
    if job is None:
        try:
            import collector as _collector_mod

            age = _collector_mod.run_lock_age()
        except Exception:  # noqa: BLE001
            age = None
        if age is not None:
            job = {"running": True, "source": "cron", "started_ts": time.time() - age,
                   "started_at": job_started_at(time.time() - age), "trigger": "cron"}
    if job is None:
        return {"running": False, "source": None, "elapsed_s": None, "stale": False}
    elapsed = _job_elapsed(job)
    stale = bool(elapsed is not None and elapsed > COLLECT_STALE_SECONDS)
    return {"running": not stale, "source": job.get("source"),
            "started_at": job.get("started_at"), "trigger": job.get("trigger"),
            "elapsed_s": round(elapsed) if elapsed is not None else None,
            "stale": stale}


def recover_collect_job() -> None:
    """기동 시 이전 프로세스가 남긴 '실행 중' 파일을 정리한다.

    프로세스가 죽으면 그 스레드도 사라지지만 파일은 남는다 — 그대로 두면 어드민이
    영원히 '실행 중'으로 보이고 새 수집이 '이미 실행 중'으로 거부된다.
    """
    filed = read_collect_job()
    if filed and filed.get("running"):
        write_collect_job({"running": False, "interrupted_at": config.iso_kst(),
                           "started_at": filed.get("started_at"),
                           "trigger": filed.get("trigger")})
        print(f"[collect] 이전 실행({filed.get('started_at') or '?'})이 끝나지 않은 채 종료되어 정리했습니다.")
    try:
        import collector as _collector_mod

        age = _collector_mod.run_lock_age()
        if age is not None and age > _collector_mod.COLLECT_LOCK_STALE_SECONDS:
            _collector_mod.release_run_lock()
    except Exception:  # noqa: BLE001
        pass


def collector_state() -> dict:
    job = collect_job_view()
    last = collector_last_run()
    with db.session() as conn:
        stats = db.post_stats(conn)
        naver = db.naver_publish_stats(conn)
    # P0-5: 이 서버가 보는 네이버 세션 경로와, DB 에 남은 실제 발행 흔적을 나란히 보여 준다.
    try:
        import naver_publish

        session_now = naver_publish.session_info()
    except Exception as exc:  # noqa: BLE001
        session_now = {"available": False, "path": "", "note": str(exc)}
    return {
        "ok": True,
        "running": bool(job.get("running")),
        "job": job,
        "last": last,
        "latest_post_at": stats.get("latest"),
        "naver": naver,
        "naver_runtime": {
            "session": session_now,
            "published_24h": naver.get("published_24h"),
            "last_published_at": naver.get("last_published_at"),
        },
        "naver_channels": {"email": authflow.email_mode(), "sms": authflow.sms_mode()},
        "generated_at": config.iso_kst(),
    }


def _run_collect_job(trigger: str) -> None:
    global _collect_job
    started = time.time()
    steps: list[dict] = []
    log_lines: list[str] = []
    ok = True
    result: dict = {}
    for name, code in COLLECT_STEPS:
        step_started = time.time()
        parsed = None
        try:
            proc = subprocess.run(
                [sys.executable, "-c", code],
                cwd=str(config.BASE_DIR), capture_output=True, text=True,
                timeout=COLLECT_STEP_TIMEOUT, env=dict(os.environ),
            )
            stdout = proc.stdout or ""
            for line in stdout.splitlines():
                if line.startswith("__RESULT__"):
                    try:
                        parsed = json.loads(line[len("__RESULT__"):])
                    except Exception:  # noqa: BLE001
                        parsed = None
                elif line.strip():
                    log_lines.append(f"[{name}] {line}")
            if proc.stderr:
                for line in proc.stderr.splitlines()[-20:]:
                    if line.strip():
                        log_lines.append(f"[{name}!] {line}")
            step = {
                "name": name,
                "ok": proc.returncode == 0,
                "exit_code": proc.returncode,
                "seconds": round(time.time() - step_started, 1),
                "result": parsed,
            }
        except subprocess.TimeoutExpired:
            step = {"name": name, "ok": False, "exit_code": None,
                    "seconds": round(time.time() - step_started, 1), "result": None,
                    "error": f"{COLLECT_STEP_TIMEOUT}초 시간 초과"}
            log_lines.append(f"[{name}] 시간 초과로 중단했습니다.")
        except Exception as exc:  # noqa: BLE001
            step = {"name": name, "ok": False, "exit_code": None,
                    "seconds": round(time.time() - step_started, 1), "result": None,
                    "error": str(exc)}
            log_lines.append(f"[{name}] 실행 실패: {exc}")
        steps.append(step)
        if not step["ok"]:
            ok = False
            break
        if parsed:
            result[name] = parsed

    collector_result = (steps[0].get("result") or {}) if steps else {}
    naver_result = (result.get("naver_publish.py") or {})
    state = {
        "last_run_at": config.iso_kst(),
        "started_at": job_started_at(_collect_job.get("started_ts")),
        "trigger": trigger,
        "ok": ok,
        "duration_s": round(time.time() - started, 1),
        "steps": steps,
        "source_status": (collector_result or {}).get("source_status") or {},
        "new_posts": (collector_result or {}).get("new"),
        "total_posts": (collector_result or {}).get("total"),
        "deferred_posts": (collector_result or {}).get("deferred"),
        "drafts_created": ((result.get("naver_drafts.py") or {}).get("created")),
        "drafts_total": ((result.get("naver_drafts.py") or {}).get("total")),
        "naver": naver_result or None,
        "log": log_lines[-COLLECT_LOG_KEEP:],
    }
    try:
        COLLECT_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        COLLECT_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"[collect] 상태 저장 실패: {exc}")
    with _collect_lock:
        _collect_job = {"running": False, "started_at": _collect_job.get("started_at"),
                        "started_ts": _collect_job.get("started_ts"), "trigger": trigger,
                        "finished_at": state["last_run_at"], "ok": ok}
    write_collect_job(None)
    print(f"[collect] 완료 · ok={ok} · {state['duration_s']}s · 신규 {state['new_posts']}건")


def job_started_at(ts: float | None) -> str | None:
    if not ts:
        return None
    from datetime import datetime
    return datetime.fromtimestamp(ts, tz=config.KST).replace(microsecond=0).isoformat()


def start_collect(trigger: str = "admin") -> tuple[bool, str]:
    global _collect_job
    now = time.time()
    view = collect_job_view()
    if view.get("stale") and view.get("source") == "cron":
        # 크론이 남긴 오래된 락 — 우리가 돌릴 수 있게 회수한다.
        try:
            import collector as _collector_mod

            _collector_mod.release_run_lock()
        except Exception:  # noqa: BLE001
            pass
        view = {**view, "running": False}
    if view.get("running"):
        via = "자동 수집(크론)" if view.get("source") == "cron" else "수집"
        elapsed = view.get("elapsed_s")
        tail = f" ({int(elapsed)}초 경과)" if isinstance(elapsed, (int, float)) else ""
        return False, f"이미 {via}이(가) 실행 중입니다{tail}. 끝난 뒤 다시 시도해 주세요."
    with _collect_lock:
        last = collector_last_run() or {}
        try:
            last_ts = config.parse_kst(last.get("last_run_at")).timestamp() if last.get("last_run_at") else 0
        except Exception:  # noqa: BLE001
            last_ts = 0
        if now - last_ts < COLLECT_MIN_INTERVAL:
            wait = int(COLLECT_MIN_INTERVAL - (now - last_ts))
            return False, f"방금 전 실행했습니다. {wait}초 뒤에 다시 시도해 주세요."
        _collect_job = {"running": True, "started_at": config.iso_kst(), "started_ts": now,
                        "trigger": trigger}
        write_collect_job({"running": True, "started_at": _collect_job["started_at"],
                           "started_ts": now, "trigger": trigger, "source": "admin"})
    threading.Thread(target=_run_collect_job, args=(trigger,), daemon=True).start()
    return True, "수집을 시작했습니다."


def _admin_token_hash(token: str) -> str:
    """쿠키 토큰은 DB 에 원문으로 남기지 않는다 — sha256 지문만 저장한다."""
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def _admin_session_iso(stamp: float | None) -> str | None:
    if not stamp:
        return None
    return config.iso_kst(datetime.fromtimestamp(float(stamp), tz=config.KST))


def create_admin_session(ip: str = "", user_agent: str = "") -> str:
    """새 어드민 세션 — data/ 볼륨의 SQLite(admin_sessions)에 저장한다.

    메모리에 두지 않으므로 `docker compose up -d --build` 로 컨테이너를 새로 만들어도
    브라우저의 쿠키가 그대로 살아 있다.
    """
    token = secrets.token_urlsafe(32)
    now = time.time()
    with _admin_lock, db.session() as conn:
        conn.execute("DELETE FROM admin_sessions WHERE expires_at <= ?", (now,))
        conn.execute(
            "INSERT INTO admin_sessions (token_hash, ip, ua, created_at, last_seen,"
            " last_seen_ts, renewed_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (_admin_token_hash(token), str(ip or "")[:64], str(user_agent or "")[:200],
             config.iso_kst(), config.iso_kst(), now, now, now + ADMIN_SESSION_TTL),
        )
        conn.commit()
    return token


def admin_session_check(token: str) -> dict:
    """토큰 검증 + sliding renewal.

    반환 {"ok": bool, "renewed": bool}. renewed 면 호출한 쪽이 쿠키를 다시 내려보내야 한다
    (브라우저 쿠키 Max-Age 도 함께 30일로 밀린다).
    """
    if not token:
        return {"ok": False, "renewed": False}
    digest = _admin_token_hash(token)
    now = time.time()
    with _admin_lock, db.session() as conn:
        row = conn.execute(
            "SELECT expires_at, last_seen_ts, renewed_at FROM admin_sessions WHERE token_hash = ?",
            (digest,),
        ).fetchone()
        if row is None:
            return {"ok": False, "renewed": False}
        if float(row["expires_at"] or 0) <= now:
            conn.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (digest,))
            conn.commit()
            return {"ok": False, "renewed": False}
        renewed = (now - float(row["renewed_at"] or 0)) >= ADMIN_SESSION_RENEW_INTERVAL
        if renewed:
            conn.execute(
                "UPDATE admin_sessions SET expires_at = ?, renewed_at = ?, last_seen = ?,"
                " last_seen_ts = ? WHERE token_hash = ?",
                (now + ADMIN_SESSION_TTL, now, config.iso_kst(), now, digest),
            )
            conn.commit()
        elif (now - float(row["last_seen_ts"] or 0)) >= ADMIN_SESSION_TOUCH_INTERVAL:
            conn.execute(
                "UPDATE admin_sessions SET last_seen = ?, last_seen_ts = ? WHERE token_hash = ?",
                (config.iso_kst(), now, digest),
            )
            conn.commit()
    return {"ok": True, "renewed": renewed}


def admin_session_valid(token: str) -> bool:
    return admin_session_check(token)["ok"]


def admin_session_list(current_token: str = "") -> list[dict]:
    """활성 세션 목록 — 토큰 원문(과 지문 전체)은 내보내지 않고 짧은 지문(id)만 준다."""
    now = time.time()
    current = _admin_token_hash(current_token) if current_token else ""
    out: list[dict] = []
    with _admin_lock, db.session() as conn:
        conn.execute("DELETE FROM admin_sessions WHERE expires_at <= ?", (now,))
        conn.commit()
        rows = conn.execute(
            "SELECT token_hash, ip, ua, created_at, last_seen, expires_at FROM admin_sessions"
            " ORDER BY renewed_at DESC"
        ).fetchall()
    for row in rows:
        digest = str(row["token_hash"] or "")
        out.append({
            "id": digest[:10],
            "ip": row["ip"] or "",
            "device": row["ua"] or "",
            "created_at": row["created_at"],
            "last_seen": row["last_seen"],
            "expires_at": _admin_session_iso(row["expires_at"]),
            "current": bool(current) and hmac.compare_digest(digest, current),
        })
    out.sort(key=lambda r: (not r["current"], str(r.get("last_seen") or "")), reverse=False)
    return out


def admin_session_count() -> int:
    now = time.time()
    with db.session() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM admin_sessions WHERE expires_at > ?",
                           (now,)).fetchone()
    return int(row["n"] if row else 0)


def revoke_admin_session(session_id: str) -> bool:
    """세션 지문(id)으로 즉시 취소한다. 찾았으면 True."""
    target = str(session_id or "").strip()
    if len(target) < 6:
        return False
    with _admin_lock, db.session() as conn:
        if len(target) >= 64:
            sql, params = "SELECT token_hash FROM admin_sessions WHERE token_hash = ?", (target,)
        else:
            sql, params = ("SELECT token_hash FROM admin_sessions WHERE substr(token_hash, 1, 10) = ?",
                           (target,))
        row = conn.execute(sql, params).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (row["token_hash"],))
        conn.commit()
    return True


def drop_admin_session(token: str) -> None:
    if not token:
        return
    with _admin_lock, db.session() as conn:
        conn.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (_admin_token_hash(token),))
        conn.commit()


def drop_other_admin_sessions(keep_token: str) -> int:
    """비밀번호 변경 시 현재 세션만 남기고 나머지를 폐기한다."""
    keep = _admin_token_hash(keep_token) if keep_token else ""
    with _admin_lock, db.session() as conn:
        if keep:
            cur = conn.execute("DELETE FROM admin_sessions WHERE token_hash != ?", (keep,))
        else:
            cur = conn.execute("DELETE FROM admin_sessions")
        conn.commit()
        return int(cur.rowcount or 0)


def _load_cache_file() -> dict | None:
    try:
        payload = json.loads(config.MARKET_CACHE_PATH.read_text(encoding="utf-8"))
        payload["stale"] = True
        payload["note"] = "실시간 조회가 지연되어 마지막으로 수집한 값을 표시합니다."
        return payload
    except Exception:
        return None


def get_ticker(force: bool = False) -> dict:
    global _ticker_cache, _ticker_cache_at, _ticker_saved_at
    with _ticker_lock:
        now = time.time()
        if not force and _ticker_cache and now - _ticker_cache_at < TICKER_TTL:
            _ticker_cache["served_at"] = config.iso_kst()
            return _ticker_cache
        try:
            payload = collector.collect_market()
            payload["served_from"] = "live"
            payload["served_at"] = config.iso_kst()
            _ticker_cache = payload
            _ticker_cache_at = now
            if now - _ticker_saved_at > TICKER_SAVE_EVERY:
                _ticker_saved_at = now
                try:
                    collector.save_market_cache(payload)
                except Exception:
                    pass
            return payload
        except Exception as exc:  # noqa: BLE001
            cached = _load_cache_file()
            if cached:
                cached["served_from"] = "cache"
                cached["served_at"] = config.iso_kst()
                cached["error"] = str(exc)
                _ticker_cache = cached
                _ticker_cache_at = now - TICKER_TTL + 0.5
                return cached
            return {"ok": False, "served_from": "none", "served_at": config.iso_kst(),
                    "items": [], "error": str(exc)}


def get_market_payload() -> dict:
    """가입 화면·지표 조건 알림용 현재 지표. /api/ticker 와 같은 캐시를 쓰고,
    비상벨 지표(kimp_pct·fng·long_pct)를 항상 같은 키로 정리해 내려준다."""
    payload = dict(get_ticker())
    metrics = collector.alert_metric_values(payload)
    payload["metrics"] = {
        key: {
            "value": metrics.get(key),
            "display": config.fmt_alert_value(key, metrics.get(key)) if metrics.get(key) is not None else None,
            "label": config.alert_metric_label(key),
        }
        for key in config.ALERT_METRICS
    }
    payload.setdefault("values", {})
    return payload


# ---------------------------------------------------------------- v95 상단 실시간 게이지 바
# 첫 화면 상단의 얇은 한 줄 — 공포탐욕·김프·BTC 롱 비율·오늘 포착 건수.
#   값은 서버가 이미 수집한 실제 지표(get_market_payload)와 오늘 확인 건수(DB)뿐이다.
#   수집이 실패한 지표는 None 으로 두고 화면이 '—' 로 그린다 — 임의·랜덤 숫자를 만들지 않는다.
GAUGE_POLL_SECONDS = 20          # 화면 자동 갱신 간격(초) — 15~30초 범위
GAUGE_ALERT_LIMIT = 5            # 알림 종 드롭다운에 보여 줄 최근 S/A등급 건수
GAUGE_ALERT_FRESH_HOURS = 24     # '새 알림' 점 표시 기준


def _gauge_number(value: object) -> float | None:
    """숫자만 통과 — bool 은 숫자로 쓰지 않는다."""
    return (float(value) if isinstance(value, (int, float)) and not isinstance(value, bool)
            else None)


def fng_band_key(value: float) -> tuple[str, str]:
    """공포탐욕 값 → (구간 키, 화면 라벨). 표준 5구간 그대로, 임의 보정 없음."""
    if value <= 24:
        return "extreme-fear", "극단적 공포"
    if value <= 44:
        return "fear", "공포"
    if value <= 55:
        return "neutral", "중립"
    if value <= 75:
        return "greed", "탐욕"
    return "extreme-greed", "극단적 탐욕"


def gauge_items(market: dict | None, stats: dict | None) -> list[dict]:
    """게이지 바 4칸 — 값·표시 문자열·막대 위치를 서버에서 한 번만 계산한다.

    · fng    : 공포·탐욕 지수(0~100)
    · kimp   : 김치 프리미엄(%, 가운데 0 기준)
    · long   : BTC 롱 비율(%, 숏 비율은 100-롱)
    · filings: 오늘 포착한 공시·속보 건수(오늘 확인 건수 + 국내 공시 건수)
    """
    market = market or {}
    values = market.get("values") or {}
    item_map = {i.get("key"): i for i in market.get("items") or [] if isinstance(i, dict)}

    def pick(*keys: str) -> float | None:
        for key in keys:
            got = _gauge_number(values.get(key))
            if got is not None:
                return got
            got = _gauge_number((item_map.get(key) or {}).get("value"))
            if got is not None:
                return got
        return None

    def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
        return max(low, min(high, value))

    items: list[dict] = []

    fng = pick("fear_greed", "fng")
    band_key, band_label = fng_band_key(fng) if fng is not None else ("", "")
    items.append({
        "key": "fng", "label": "공포탐욕", "short": "공포탐욕",
        "value": fng,
        "display": f"{int(round(fng))}" if fng is not None else "—",
        "band": band_label,
        "tone": band_key or "none",
        "pct": clamp(fng) if fng is not None else None,
        "unit": "",
        "title": "공포·탐욕 지수 — 0에 가까울수록 공포, 100에 가까울수록 탐욕",
    })

    kimp = pick("kimchi_premium", "kimp_pct")
    items.append({
        "key": "kimp", "label": "김프", "short": "김프",
        "value": kimp,
        "display": (f"{kimp:+.2f}%" if kimp is not None else "—"),
        "band": "",
        "tone": ("up" if kimp > 0 else "down" if kimp < 0 else "none") if kimp is not None else "none",
        # 가운데(50)가 0% — ±5%를 막대 끝으로 본다. 실제 값이 없으면 막대도 없다.
        "pct": clamp(50 + kimp * 10) if kimp is not None else None,
        "unit": "%",
        "title": "김치 프리미엄 — 국내 시세가 해외보다 높으면 +(업비트·바이낸스 비교)",
    })

    long_pct = pick("long_pct")
    items.append({
        "key": "long", "label": "BTC 롱", "short": "롱",
        "value": long_pct,
        "display": (f"{long_pct:.1f}%" if long_pct is not None else "—"),
        "band": (f"숏 {100 - long_pct:.1f}%" if long_pct is not None else ""),
        "tone": "none",
        "pct": clamp(long_pct) if long_pct is not None else None,
        "short_pct": clamp(100 - long_pct) if long_pct is not None else None,
        "unit": "%",
        "title": "BTC 선물 롱 비율 — 나머지는 숏(바이낸스 선물 계정 비율)",
    })

    stats = stats or {}
    today = stats.get("today") or {}
    kr = stats.get("kr_stock") or {}
    count = today.get("count")
    kr_count = kr.get("total")
    items.append({
        "key": "filings", "label": "오늘 포착", "short": "오늘",
        "value": _gauge_number(count),
        "display": (f"{int(count)}건" if _gauge_number(count) is not None else "—"),
        "band": (f"공시 {int(kr_count)}" if _gauge_number(kr_count) is not None else ""),
        "tone": "none",
        "pct": None,
        "unit": "건",
        "title": "오늘(KST) 확인해 게시한 공시·속보 건수 — 국내 공시(DART) 건수는 옆에 표시",
        "kr_count": _gauge_number(kr_count),
    })
    return items


def _gauge_alert_items(conn, limit: int = GAUGE_ALERT_LIMIT) -> list[dict]:
    """알림 종 드롭다운 — 최근 S/A등급 공개 글 5건. 없는 항목은 만들지 않는다."""
    rows: list[dict] = []
    for level in config.ALERT_IMPORTANCE:
        rows.extend(db.list_posts(conn, limit=limit, importance=level))
    rows.sort(key=lambda p: str(p.get("published_at") or p.get("verified_at") or ""),
              reverse=True)
    out: list[dict] = []
    seen: set[int] = set()
    for post in rows:
        post_id = int(post.get("id") or 0)
        if not post_id or post_id in seen:
            continue
        seen.add(post_id)
        level = str(post.get("importance") or config.IMPORTANCE_DEFAULT).upper()
        at = str(post.get("published_at") or post.get("verified_at") or "")
        out.append({
            "id": post_id,
            "title": str(post.get("title") or ""),
            "grade": level,
            "grade_label": config.BREAKING_ALERT_API_LABELS.get(level, f"{level}등급"),
            "source": str(post.get("source_name") or ""),
            "category": str(post.get("category") or ""),
            "at": at,
            "time": _ssr_mdhm(at),
            "url": f"/p/{post_id}",
        })
        if len(out) >= limit:
            break
    return out


def gauge_payload() -> dict:
    """GET /api/gauge — 상단 게이지 바 + 알림 종 한 번에(가벼운 읽기 전용).

    index·signup·calculator 가 15~30초마다 이 응답만 다시 받아 숫자를 갱신한다.
    """
    try:
        market = get_market_payload()
    except Exception as exc:  # noqa: BLE001 — 지표가 없어도 나머지 칸은 뜬다
        market = {"ok": False, "values": {}, "items": [], "error": str(exc)}
    with db.session() as conn:
        stats = {"today": {"count": db.confirmation_stats(conn)["today"]},
                 "kr_stock": db.kr_filing_stats(conn)}
        alerts = _gauge_alert_items(conn)
    now = config.now_kst()
    fresh = 0
    for alert in alerts:
        try:
            when = config.parse_kst(alert.get("at") or "")
        except Exception:  # noqa: BLE001
            continue
        if (now - when).total_seconds() <= GAUGE_ALERT_FRESH_HOURS * 3600:
            fresh += 1
    return {
        "ok": True,
        "generated_at": config.iso_kst(),
        "poll_seconds": GAUGE_POLL_SECONDS,
        "stale": bool(market.get("stale")),
        "market_as_of": market.get("served_at") or market.get("generated_at") or "",
        "items": gauge_items(market, stats),
        "alerts": alerts,
        "alerts_new": fresh,
    }


# ---------------------------------------------------------------- v99 /chart 자동 파동 차트
# 심볼·타임프레임 화이트리스트 → 바이낸스 비전 공개 klines(캔들) 10초 TTL 캐시.
#   · 업스트림 주소는 CLAREDEX_CHART_KLINE_URL 환경변수로 바꿀 수 있다(테스트 픽스처 모드 → feed='fixture').
#   · 상류가 죽어도 마지막에 받아 둔 캔들이 있으면 stale=True 로 내려주고, 없으면 503.
CHART_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
CHART_SYMBOL_LABELS = {"BTCUSDT": "BTC", "ETHUSDT": "ETH", "SOLUSDT": "SOL"}
CHART_INTERVALS = ("1m", "5m", "15m", "30m", "1h", "4h", "1d")
CHART_LIMIT_MIN = 60
CHART_LIMIT_MAX = 300
CHART_LIMIT_DEFAULT = 200
CHART_KLINE_TTL_SECONDS = 10.0
CHART_POLL_SECONDS = 12
CHART_KLINE_DEFAULT_URL = "https://data-api.binance.vision/api/v3/klines"
_chart_kline_cache: dict[tuple[str, str, int], dict] = {}
_chart_kline_lock = threading.Lock()


def chart_kline_source() -> tuple[str, str]:
    """(업스트림 URL, 피드 이름). 환경변수로 테스트 픽스처를 가리키면 fixture 로 표시한다."""
    override = (os.environ.get("CLAREDEX_CHART_KLINE_URL") or "").strip()
    if override:
        return override, "fixture"
    return CHART_KLINE_DEFAULT_URL, "binance"


def chart_kline_ttl() -> float:
    """캔들 캐시 TTL(초). 기본 10초 — 테스트에서만 CLAREDEX_CHART_KLINE_TTL 로 줄인다."""
    raw = (os.environ.get("CLAREDEX_CHART_KLINE_TTL") or "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return CHART_KLINE_TTL_SECONDS


def chart_limit(raw: object) -> int:
    """limit 은 60~300 범위로 잘라 쓴다. 숫자가 아니면 기본 200."""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return CHART_LIMIT_DEFAULT
    return max(CHART_LIMIT_MIN, min(CHART_LIMIT_MAX, value))


def _fetch_chart_klines(symbol: str, interval: str, limit: int, timeout: float = 6.0) -> list[dict]:
    base, _feed = chart_kline_source()
    query = urllib.parse.urlencode({"symbol": symbol, "interval": interval, "limit": str(limit)})
    req = urllib.request.Request(f"{base}?{query}", headers={
        "Accept": "application/json", "User-Agent": "ClareDEX-Chart/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    if not isinstance(raw, list):
        raise ValueError("캔들 응답 형식이 올바르지 않습니다")
    bars = []
    for row in raw:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        try:
            bars.append({"t": int(row[0]), "ct": int(row[6]) if len(row) > 6 else None,
                         "o": float(row[1]), "h": float(row[2]), "l": float(row[3]),
                         "c": float(row[4]), "v": float(row[5])})
        except (TypeError, ValueError):
            continue
    if not bars:
        raise ValueError("캔들이 비어 있습니다")
    return bars


def _chart_kline_payload(symbol: str, interval: str, limit: int, bars: list[dict],
                         feed: str, stale: bool) -> dict:
    last = bars[-1]
    prev = bars[-2]["c"] if len(bars) >= 2 else last["o"]
    first_open = bars[0]["o"]
    return {
        "ok": True,
        "symbol": symbol,
        "symbol_label": CHART_SYMBOL_LABELS.get(symbol, symbol),
        "interval": interval,
        "limit": limit,
        "count": len(bars),
        "bars": bars,
        "price": round(last["c"], 8),
        "change_pct": round((last["c"] - first_open) / first_open * 100.0, 2) if first_open else 0.0,
        "change_1bar_pct": round((last["c"] - prev) / prev * 100.0, 2) if prev else 0.0,
        "window_high": round(max(b["h"] for b in bars), 8),
        "window_low": round(min(b["l"] for b in bars), 8),
        "as_of": config.iso_kst(),
        "stale": bool(stale),
        "feed": feed,
        "source": ("테스트 픽스처(실시세 아님)" if feed == "fixture"
                   else "Binance Vision 공개 시세(data-api.binance.vision)"),
        "poll_seconds": CHART_POLL_SECONDS,
        "cache_ttl_seconds": chart_kline_ttl(),
    }


def get_chart_klines(symbol: str, interval: str, limit: int = CHART_LIMIT_DEFAULT) -> dict | None:
    """캐시된 캔들 payload(실패 시 stale 캐시, 캐시도 없으면 None)."""
    key = (symbol, interval, limit)
    ttl = chart_kline_ttl()
    now = time.time()
    with _chart_kline_lock:
        cached = _chart_kline_cache.get(key)
        if cached and ttl > 0 and now - cached["at"] < ttl:
            payload = dict(cached["payload"])
            payload["stale"] = False
            payload["served_from"] = "cache"
            payload["cache_age_seconds"] = round(now - cached["at"], 2)
            return payload
    feed = chart_kline_source()[1]
    try:
        bars = _fetch_chart_klines(symbol, interval, limit)
        payload = _chart_kline_payload(symbol, interval, limit, bars, feed, stale=False)
        payload["served_from"] = "live"
        payload["cache_age_seconds"] = 0.0
        with _chart_kline_lock:
            _chart_kline_cache[key] = {"at": time.time(), "payload": payload}
        return dict(payload)
    except Exception as exc:  # noqa: BLE001 — 상류 장애는 stale 캐시로 버틴다
        with _chart_kline_lock:
            cached = _chart_kline_cache.get(key)
        if cached:
            payload = dict(cached["payload"])
            payload["stale"] = True
            payload["served_from"] = "stale_cache"
            payload["cache_age_seconds"] = round(time.time() - cached["at"], 2)
            payload["note"] = "실시간 조회가 지연되어 마지막으로 받아 둔 캔들을 표시합니다."
            payload["upstream_error"] = str(exc)[:160]
            return payload
        print(f"[chart] 캔들 조회 실패({symbol} {interval}): {exc}")
        return None


# ---------------------------------------------------------------- v101 /chart 실시간 시세 2초 폴백 티커
#   · 평소에는 브라우저가 Binance 공개 WebSocket(data-stream.binance.vision)에 직접 붙어 틱을 받는다.
#   · 소켓이 막힌 환경에서만 이 엔드포인트를 2초마다 불러 BTC·ETH·SOL 현재가·24h 등락률을 유지한다(1.5초 TTL 캐시).
#   · 업스트림 주소는 CLAREDEX_CHART_TICKER_URL(테스트 픽스처), TTL 은 CLAREDEX_CHART_TICKER_TTL 로만 바꾼다.
CHART_TICKER_TTL_SECONDS = 1.5
CHART_TICKER_POLL_SECONDS = 2
CHART_TICKER_DEFAULT_URL = "https://data-api.binance.vision/api/v3/ticker/24hr"
_chart_ticker_cache: dict[str, object] = {"at": 0.0, "payload": None}
_chart_ticker_lock = threading.Lock()


def chart_ticker_source() -> tuple[str, str]:
    """(업스트림 URL, 피드 이름). 환경변수로 테스트 픽스처를 가리키면 fixture 로 표시한다."""
    override = (os.environ.get("CLAREDEX_CHART_TICKER_URL") or "").strip()
    if override:
        return override, "fixture"
    return CHART_TICKER_DEFAULT_URL, "binance"


def chart_ticker_ttl() -> float:
    """티커 캐시 TTL(초). 기본 1.5초 — 테스트에서만 CLAREDEX_CHART_TICKER_TTL 로 줄인다."""
    raw = (os.environ.get("CLAREDEX_CHART_TICKER_TTL") or "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return CHART_TICKER_TTL_SECONDS


def _fetch_chart_tickers() -> list[dict]:
    """바이낸스 24hr 티커 한 번 호출로 BTC·ETH·SOL 현재가·24h 등락률을 받는다."""
    base, _feed = chart_ticker_source()
    query = urllib.parse.urlencode({"symbols": json.dumps(list(CHART_SYMBOLS), separators=(",", ":"))})
    req = urllib.request.Request(f"{base}?{query}", headers={
        "Accept": "application/json", "User-Agent": "ClareDEX-Chart/1.0"})
    with urllib.request.urlopen(req, timeout=4.0) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    if not isinstance(raw, list):
        raise ValueError("티커 응답 형식이 올바르지 않습니다")
    out: list[dict] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        sym = str(row.get("symbol") or "").upper()
        if sym not in CHART_SYMBOLS:
            continue
        try:
            price = float(row.get("lastPrice"))
        except (TypeError, ValueError):
            continue
        if not (price > 0):
            continue
        try:
            open_price = float(row.get("openPrice"))
        except (TypeError, ValueError):
            open_price = 0.0
        change_pct = round((price - open_price) / open_price * 100.0, 2) if open_price > 0 else None
        out.append({"symbol": sym, "symbol_label": CHART_SYMBOL_LABELS.get(sym, sym),
                    "price": round(price, 8), "change_pct": change_pct})
    if not out:
        raise ValueError("티커가 비어 있습니다")
    order = {s: i for i, s in enumerate(CHART_SYMBOLS)}
    out.sort(key=lambda t: order.get(str(t["symbol"]), 99))
    return out


def _chart_ticker_payload(tickers: list[dict], feed: str, stale: bool) -> dict:
    return {
        "ok": True,
        "as_of": config.iso_kst(),
        "stale": bool(stale),
        "feed": feed,
        "source": ("테스트 픽스처(실시세 아님)" if feed == "fixture"
                   else "Binance Vision 공개 시세(data-api.binance.vision)"),
        "poll_seconds": CHART_TICKER_POLL_SECONDS,
        "cache_ttl_seconds": chart_ticker_ttl(),
        "tickers": tickers,
    }


def get_chart_tickers() -> dict | None:
    """2초 폴백용 티커 payload(짧은 TTL 캐시 · 상류 장애 시 stale 캐시 · 캐시도 없으면 None)."""
    ttl = chart_ticker_ttl()
    now = time.time()
    with _chart_ticker_lock:
        cached = _chart_ticker_cache.get("payload")
        at = float(_chart_ticker_cache.get("at") or 0.0)
        if cached and ttl > 0 and now - at < ttl:
            payload = dict(cached)
            payload["stale"] = False
            payload["served_from"] = "cache"
            payload["cache_age_seconds"] = round(now - at, 2)
            return payload
    feed = chart_ticker_source()[1]
    try:
        tickers = _fetch_chart_tickers()
        payload = _chart_ticker_payload(tickers, feed, stale=False)
        payload["served_from"] = "live"
        payload["cache_age_seconds"] = 0.0
        with _chart_ticker_lock:
            _chart_ticker_cache["at"] = time.time()
            _chart_ticker_cache["payload"] = payload
        return dict(payload)
    except Exception as exc:  # noqa: BLE001 — 상류 장애는 stale 캐시로 버틴다
        with _chart_ticker_lock:
            cached = _chart_ticker_cache.get("payload")
            at = float(_chart_ticker_cache.get("at") or 0.0)
        if cached:
            payload = dict(cached)
            payload["stale"] = True
            payload["served_from"] = "stale_cache"
            payload["cache_age_seconds"] = round(time.time() - at, 2)
            payload["note"] = "실시간 조회가 지연되어 마지막으로 받아 둔 시세를 표시합니다."
            payload["upstream_error"] = str(exc)[:160]
            return payload
        print(f"[chart] 티커 조회 실패: {exc}")
        return None


# ---------------------------------------------------------------- v100 /chart KST 히트맵
#   · 1h 캔들 최대 1000봉(기본 720봉 ≈ 30일)을 서버 인메모리 캐시(기본 300초 TTL)로 집계한다.
#   · 업스트림 주소는 캔들과 같은 CLAREDEX_CHART_KLINE_URL 픽스처 설정을 따르고,
#     TTL 은 CLAREDEX_CHART_HEATMAP_TTL 로 테스트에서만 줄인다.
CHART_HEATMAP_TTL_SECONDS = 300.0
CHART_HEATMAP_LIMIT_DEFAULT = 720
CHART_HEATMAP_LIMIT_MIN = 168
CHART_HEATMAP_LIMIT_MAX = 1000
_chart_heatmap_cache: dict[tuple[str, int], dict] = {}
_chart_heatmap_lock = threading.Lock()


def chart_heatmap_ttl() -> float:
    """히트맵 캐시 TTL(초). 기본 300초 — 테스트에서만 CLAREDEX_CHART_HEATMAP_TTL 로 줄인다."""
    raw = (os.environ.get("CLAREDEX_CHART_HEATMAP_TTL") or "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return CHART_HEATMAP_TTL_SECONDS


def chart_heatmap_limit(raw: object) -> int:
    """heatmap limit 은 168~1000 범위로 잘라 쓴다. 숫자가 아니면 기본 720."""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return CHART_HEATMAP_LIMIT_DEFAULT
    return max(CHART_HEATMAP_LIMIT_MIN, min(CHART_HEATMAP_LIMIT_MAX, value))


def _chart_heatmap_payload(symbol: str, limit: int, bars: list[dict],
                           feed: str, stale: bool) -> dict:
    computed = chart_analysis.compute_kst_heatmap(bars)
    now = config.now_kst()
    payload = {
        "ok": True,
        "symbol": symbol,
        "symbol_label": CHART_SYMBOL_LABELS.get(symbol, symbol),
        "interval": "1h",
        "limit": limit,
        "count": len(bars),
        "as_of": config.iso_kst(),
        "stale": bool(stale),
        "feed": feed,
        "source": ("테스트 픽스처(실시세 아님)" if feed == "fixture"
                   else "Binance Vision 공개 시세(data-api.binance.vision)"),
        "cache_ttl_seconds": chart_heatmap_ttl(),
        "current_kst": {
            "weekday": now.weekday(),
            "weekday_label": chart_analysis.WEEKDAY_KR[now.weekday()],
            "hour": now.hour,
            "label": f"{chart_analysis.WEEKDAY_KR[now.weekday()]} {now.hour:02d}시",
        },
        "disclaimer": chart_analysis.HEATMAP_DISCLAIMER,
    }
    payload.update(computed)
    return payload


def get_chart_heatmap(symbol: str, limit: int = CHART_HEATMAP_LIMIT_DEFAULT) -> dict | None:
    """캐시된 KST 히트맵 payload(실패 시 stale 캐시, 캐시도 없으면 None)."""
    key = (symbol, limit)
    ttl = chart_heatmap_ttl()
    now = time.time()
    with _chart_heatmap_lock:
        cached = _chart_heatmap_cache.get(key)
        if cached and ttl > 0 and now - cached["at"] < ttl:
            payload = dict(cached["payload"])
            payload["stale"] = False
            payload["served_from"] = "cache"
            payload["cache_age_seconds"] = round(now - cached["at"], 2)
            return payload
    feed = chart_kline_source()[1]
    try:
        bars = _fetch_chart_klines(symbol, "1h", limit)
        payload = _chart_heatmap_payload(symbol, limit, bars, feed, stale=False)
        payload["served_from"] = "live"
        payload["cache_age_seconds"] = 0.0
        with _chart_heatmap_lock:
            _chart_heatmap_cache[key] = {"at": time.time(), "payload": payload}
        return dict(payload)
    except Exception as exc:  # noqa: BLE001 — 상류 장애는 stale 캐시로 버틴다
        with _chart_heatmap_lock:
            cached = _chart_heatmap_cache.get(key)
        if cached:
            payload = dict(cached["payload"])
            payload["stale"] = True
            payload["served_from"] = "stale_cache"
            payload["cache_age_seconds"] = round(time.time() - cached["at"], 2)
            payload["note"] = "실시간 조회가 지연되어 마지막으로 집계해 둔 히트맵을 표시합니다."
            payload["upstream_error"] = str(exc)[:160]
            return payload
        print(f"[chart] 히트맵 조회 실패({symbol} 1h): {exc}")
        return None


def _reels_library_summary() -> dict:
    """릴스 재료(정지 밈 · GIPHY 클립) 현황 — 운영자가 미리보는 값."""
    summary: dict = {}
    try:
        import meme_library

        summary["memes"] = meme_library.library_summary()
    except Exception:  # noqa: BLE001
        summary["memes"] = {"count": 0}
    try:
        import giphy_clips

        summary["giphy"] = giphy_clips.summary()
    except Exception:  # noqa: BLE001
        summary["giphy"] = {"count": 0}
    return summary


def build_sns_studio_payload(day=None) -> dict:
    """SNS 스튜디오 — 오늘의 쓰레드 글, 7일 포맷 로테이션, 인스타 릴스 기획을 한 번에 만든다."""
    today = day or config.now_kst().date()
    market: dict = dict(get_market_payload())
    market["events"] = config.load_calendar().get("events") or []
    try:
        with db.session() as conn:
            posts = db.list_posts(conn, limit=12)
    except Exception:  # noqa: BLE001
        posts = []
    market["posts"] = posts
    market["fng_history"], market["btc_history"] = sns_studio.history_from_posts(posts)

    week = sns_studio.generate_threads_week(today, market)
    # 미리보기도 실제 발행과 같은 로테이션 규칙을 쓴다 (최근 템플릿·밈·GIPHY 클립 회피)
    try:
        import sns_autopilot

        recent = sns_autopilot.load_state()
    except Exception:  # noqa: BLE001 - 상태 파일이 없어도 미리보기는 떠야 한다
        recent = {}
    reels = sns_studio.build_reels_script(
        today, market,
        recent_templates=recent.get("recent_reel_templates"),
        recent_memes=recent.get("recent_meme_assets"),
        recent_giphy=recent.get("recent_giphy_ids"))
    reels.pop("market", None)
    hits = sorted({phrase for post in week for phrase in sns_studio.check_threads_text(post["text"])})
    normalized = sns_studio.normalize_market(market)
    return {
        "ok": True,
        "generated_at": config.iso_kst(),
        "date": today.isoformat(),
        "weekday": week[0]["weekday"] if week else "",
        "market": {k: normalized.get(k) for k in
                   ("btc_krw", "kimp_pct", "fng", "long_pct", "btc_delta_pct", "fng_band", "as_of")},
        "today": week[0] if week else None,
        "week": week,
        "formats": [{"index": i, "weekday": sns_studio.WEEKDAY_KR[i], **fmt}
                    for i, fmt in enumerate(sns_studio.THREAD_FORMATS)],
        "reels": reels,
        "reels_library": _reels_library_summary(),
        "banned_hits": hits,
    }


def _parse_consent_flag(raw: object) -> bool | None:
    """마케팅(전자책·핵심 안내) 수신 동의 값을 안전하게 해석한다.

    None(미전송)은 '이번 요청은 동의를 바꾸지 않음'을 뜻해 그대로 None 으로 돌려준다.
    문자열 "false"·"0" 이 bool("false")=True 로 잘못 읽히지 않도록 명시적으로 해석한다.
    """
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    text = str(raw).strip().lower()
    if text in ("", "false", "0", "no", "n", "off", "none"):
        return False
    if text in ("true", "1", "yes", "y", "on"):
        return True
    return bool(text)


def _parse_alert_rule(raw: object) -> dict:
    """요청으로 받은 alert_rule 을 검증해 DB 저장용 dict 로 만든다. 잘못되면 ValueError."""
    if not isinstance(raw, dict):
        raise ValueError("alert_rule 은 객체여야 합니다.")
    metric = str(raw.get("metric") or "").strip()
    operator = str(raw.get("operator") or "").strip()
    threshold = db.validate_alert_rule(metric, operator, raw.get("threshold"))
    label = raw.get("label")
    label = str(label).strip()[: config.ALERT_LABEL_MAX] if label else None
    cooldown = raw.get("cooldown_minutes")
    if cooldown is not None:
        try:
            cooldown = int(cooldown)
        except (TypeError, ValueError):
            raise ValueError("cooldown_minutes 는 숫자(분)여야 합니다.") from None
    return {"metric": metric, "operator": operator, "threshold": threshold,
            "label": label, "cooldown_minutes": cooldown}


def _alert_rule_json(rule: dict | None) -> dict | None:
    if not rule:
        return None
    out = dict(rule)
    # P0-6: 화면으로 나가는 규칙 요약에도 전체 번호를 싣지 않는다.
    if out.get("phone"):
        out["phone"] = db.mask_phone(out.get("phone"))
    out["metric_label"] = config.alert_metric_label(rule.get("metric", ""))
    out["threshold_display"] = config.fmt_alert_value(rule.get("metric", ""), rule.get("threshold"))
    return out


def _my_alert_json(log: dict) -> dict:
    """alert_logs 행 → '내 알림 설정' 모달의 최근 알림 한 줄.

    지표 조건 알림(지표)과 S/A등급 속보(PR #24 · post_id)를 같은 모양으로 돌려준다.
    속보에는 제목·등급 라벨('S긴급 속보'/'A주요 속보')과 글 바로가기(post_url)를 채운다.
    """
    metric = str(log.get("metric") or "")
    value = log.get("observed_value")
    status = str(log.get("status") or "")
    base = {
        "id": int(log.get("id") or 0),
        "rule_id": log.get("rule_id"),
        "metric": metric,
        "message": (log.get("message") or "").strip(),
        "status": status,
        "status_label": db.ALERT_STATUS_LABELS.get(status, status or "기록"),
        "created_at": log.get("created_at"),
    }
    post_id = log.get("post_id")
    if post_id is not None:
        importance = str(log.get("importance") or "S").upper()
        try:
            post_id = int(post_id)
        except (TypeError, ValueError):
            post_id = None
    if post_id:
        return dict(base,
                    kind="breaking",
                    importance=importance,
                    metric_label=config.breaking_alert_label(importance),
                    observed_value=None,
                    value_display=None,
                    post_id=post_id,
                    post_url=f"/#post-{post_id}")
    return dict(base,
                kind="indicator",
                metric_label=config.alert_metric_label(metric),
                observed_value=value,
                value_display=config.fmt_alert_value(metric, value) if value is not None else None,
                post_id=None,
                post_url=None)


# ---------------------------------------------------------------- 운영자 텔레그램 알림
# 고객이 **가입(=전화번호 등록)을 마치는 순간** 운영자 개인 봇(@kylesungplan_bot)으로 한 통을 보낸다.
# · 연결 우선순위: 어드민 저장값(/admin/#security) → ADMIN_ALERT_TELEGRAM_* → ADMIN_TELEGRAM_*
#   → TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID. 봇 토큰과 chat id 가 **둘 다** 있어야 보낸다.
#   (공개 채널용 TELEGRAM_CHANNEL_ID 는 개인 알림에 쓰지 않는다 — 공개 채널로 잘못 나가지 않게)
# · 발송은 데몬 스레드에서 하고 응답을 기다리지 않는다 — 가입 응답 속도·성공률에 영향을 주지 않는다.
# · 봇 토큰은 화면·API·오류 문구 어디에도 원문으로 나가지 않는다(마스킹).
ADMIN_TELEGRAM_API = "https://api.telegram.org"
ADMIN_TELEGRAM_TIMEOUT = 5.0
ADMIN_TELEGRAM_BOT_USERNAME = "@kylesungplan_bot"
ADMIN_TELEGRAM_ADMIN_URL = "https://www.claredex.com/admin/#members"
# 어드민 '보안·설정'에서 저장하는 키 — VPS 를 다시 빌드하지 않아도 그 자리에서 연결·검증한다.
ADMIN_ALERT_SETTING_TOKEN = "admin_alert_telegram_bot_token"
ADMIN_ALERT_SETTING_CHAT = "admin_alert_telegram_chat_id"
ADMIN_ALERT_ENV_PAIRS = (
    ("ADMIN_ALERT_TELEGRAM_BOT_TOKEN", "ADMIN_ALERT_TELEGRAM_CHAT_ID"),
    ("ADMIN_TELEGRAM_BOT_TOKEN", "ADMIN_TELEGRAM_CHAT_ID"),
    ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"),
)
# `123456789:AAH…` 형태만 받는다 — 오타로 조용히 안 오는 일을 막는다.
TELEGRAM_TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{20,}$")
TELEGRAM_CHAT_RE = re.compile(r"^(-?\d{5,20}|@[A-Za-z][A-Za-z0-9_]{3,31})$")


def _telegram_api_base() -> str:
    """sendMessage/getUpdates 주소 — 테스트는 로컬 스텁을 가리킨다(기본 api.telegram.org)."""
    base = str(os.environ.get("ADMIN_ALERT_TELEGRAM_API_BASE") or "").strip()
    return (base or ADMIN_TELEGRAM_API).rstrip("/")


def admin_alert_saved_settings() -> dict[str, str]:
    """어드민에서 저장한 봇 토큰·chat id — 없거나 DB 를 못 읽으면 빈 값."""
    try:
        with db.session() as conn:
            stored = db.get_settings(conn)
    except Exception as exc:  # noqa: BLE001 — 설정 조회 실패가 알림·가입을 막지 않는다
        print(f"[telegram] 알림 설정 조회 실패: {exc}")
        return {"bot_token": "", "chat_id": ""}
    return {"bot_token": str(stored.get(ADMIN_ALERT_SETTING_TOKEN) or "").strip(),
            "chat_id": str(stored.get(ADMIN_ALERT_SETTING_CHAT) or "").strip()}


def mask_telegram_token(token: str | None) -> str:
    """봇 토큰 마스킹 — 앞 bot id 와 끝 4자만 남긴다. 화면·API 응답에 원문을 싣지 않는다."""
    raw = str(token or "").strip()
    if not raw:
        return ""
    head, sep, tail = raw.partition(":")
    if not sep:
        return "•" * 8
    return f"{head}:{'•' * 8}{tail[-4:] if len(tail) > 4 else ''}"


def admin_telegram_config() -> dict:
    """지금 알림에 쓸 설정 — {token, chat_id, source, keys}. 둘 중 하나라도 비면 source='none'."""
    saved = admin_alert_saved_settings()
    token = saved["bot_token"]
    chat_id = saved["chat_id"]
    keys = [key for key, value in ((ADMIN_ALERT_SETTING_TOKEN, token),
                                   (ADMIN_ALERT_SETTING_CHAT, chat_id)) if value]
    for token_key, chat_key in ADMIN_ALERT_ENV_PAIRS:
        if not token:
            token = str(os.environ.get(token_key) or "").strip()
            if token:
                keys.append(token_key)
        if not chat_id:
            chat_id = str(os.environ.get(chat_key) or "").strip()
            if chat_id:
                keys.append(chat_key)
        if token and chat_id:
            break
    if not token or not chat_id:
        return {"token": token, "chat_id": chat_id, "source": "none", "keys": keys}
    from_saved = bool(saved["bot_token"] and saved["chat_id"]
                      and token == saved["bot_token"] and chat_id == saved["chat_id"])
    return {"token": token, "chat_id": chat_id,
            "source": "settings" if from_saved else "env", "keys": keys}


def admin_telegram_target() -> tuple[str, str] | None:
    """운영자 알림용 (봇 토큰, chat id). 설정이 하나라도 비면 None — 발송하지 않는다."""
    cfg = admin_telegram_config()
    if cfg["source"] == "none":
        return None
    return cfg["token"], cfg["chat_id"]


def _alert_time_label(value: str | None = None) -> str:
    """알림 시각 표기 — `2026-12-09 01:20 KST`. 이미 사람이 읽는 형식이면 그대로 둔다."""
    raw = str(value or "").strip() or config.iso_kst()
    # ISO 8601(`2026-12-09T01:20:00+09:00`)만 손본다 — '2026-12-01 01:00 KST' 처럼
    # 이미 사람이 읽는 값은 KST 글자에 T 가 들어 있다고 잘라내면 안 된다.
    if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", raw):
        return raw
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return raw.replace("T", " ")[:16]
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone(timedelta(hours=9)))
    return moment.strftime("%Y-%m-%d %H:%M") + " KST"


def signup_attribution_text(attribution: dict | None) -> str:
    """유입 출처 한 줄 — utm_source · medium · campaign · content 순서, 없으면 '직접 유입'."""
    data = attribution or {}
    parts = [str(data.get(key) or "").strip()
             for key in ("utm_source", "utm_medium", "utm_campaign", "utm_content")]
    parts = [part for part in parts if part]
    return " · ".join(parts) if parts else "직접 유입"


def _signup_attribution(user: dict | None, fallback: dict | None = None) -> dict:
    """알림에 적을 유입 출처 — DB 에 남은 첫 유입을 우선하고, 없으면 이번 요청 값을 쓴다."""
    keys = ("utm_source", "utm_medium", "utm_campaign", "utm_content")
    stored = {key: str((user or {}).get(key) or "").strip() for key in keys}
    if any(stored.values()):
        return stored
    return {key: str((fallback or {}).get(key) or "").strip() for key in keys}


def signup_alert_kind(existing: dict | None) -> str | None:
    """알림을 보낼 시점인지 — 새 회원('signup') · 번호를 처음 붙이는 회원('phone') · 아니면 None.

    같은 회원의 재로그인·설정 저장(관심자산 변경 등)에는 다시 보내지 않는다.
    """
    if existing is None:
        return "signup"
    if not str((existing or {}).get("phone") or "").strip():
        return "phone"
    return None


def parse_diagnosis_context(raw: object) -> dict | None:
    """가입 요청에 실린 진단 맥락 — 형식이 맞을 때만 받는다(가입을 막지 않는다).

    화면이 보낸 값은 참고용이고, 종목·구간·고민이 모두 우리 키와 맞아야 저장한다.
    맞지 않으면 None — 엉뚱한 문자열이 회원 기록에 남지 않게 한다.
    """
    if not isinstance(raw, dict):
        return None
    try:
        ticker = diagnose.normalize_ticker(raw.get("ticker"))
    except diagnose.DiagnoseError:
        return None
    band = str(raw.get("pnl_band") or "").strip()
    concern = str(raw.get("concern") or "").strip()
    if band not in diagnose.PNL_BANDS or concern not in diagnose.CONCERNS:
        return None
    return {"ticker": ticker, "pnl_band": band, "concern": concern,
            "risk_label": (str(raw.get("risk_label") or "").strip()[:60] or None)}


def diagnosis_alert_line(diagnosis: dict | None) -> str:
    """텔레그램 · 어드민에 나란히 적는 한 줄 — [진단: 삼성전자 · -15% 이상 물림 · 추가 매수 여부]."""
    data = diagnosis or {}
    ticker = str(data.get("ticker") or "").strip()
    if not ticker:
        return "-"
    band_label = diagnose.PNL_BANDS.get(str(data.get("pnl_band") or ""), {}).get("label", "")
    concern_label = diagnose.CONCERNS.get(str(data.get("concern") or ""), {}).get("label", "")
    parts = [ticker, band_label, concern_label]
    return " · ".join(part for part in parts if part)


def admin_signup_text(*, name: str | None = None, phone: str | None = None,
                      email: str | None = None, assets: list | None = None,
                      alert_summary: str | None = None, at: str | None = None,
                      marketing_agreed: bool | None = None,
                      attribution: dict | None = None,
                      diagnosis: dict | None = None,
                      kind: str = "signup") -> str:
    """가입·전화번호 등록 알림 본문 — 값이 없으면 '-' 로 둔다.

    kind: 'signup'(새 회원) · 'phone'(기존 회원이 번호를 처음 붙임)
    v91: 가입 직전에 고른 종목·구간·고민(diagnosis)을 함께 적어, 전화할 때 바로 맥락을 잡는다.
    """
    asset_text = ", ".join(str(a) for a in (assets or []) if str(a or "").strip()) or "-"
    title = ("📱 [클레어덱스 전화번호 등록]" if str(kind or "").strip() == "phone"
             else "🎉 [클레어덱스 신규 가입]")
    diag_text = diagnosis_alert_line(diagnosis)
    diag_line = f"[{diag_text}]" if diag_text and diag_text != "-" else "-"
    return "\n".join([
        title,
        f"· 휴대폰: {phone or '-'}",
        f"· 마케팅 동의: {'동의' if marketing_agreed else '미동의'}",
        f"· 진단: {diag_line}",
        f"· 유입: {signup_attribution_text(attribution)}",
        f"· 시각: {_alert_time_label(at)}",
        f"· 성함/닉네임: {name or '-'}",
        f"· 이메일: {email or '-'}",
        f"· 관심자산: {asset_text}",
        f"· 비상벨: {alert_summary or '-'}",
        f"→ {ADMIN_TELEGRAM_ADMIN_URL}",
    ])


def _redact_telegram(text: str, token: str) -> str:
    """오류 문구에 섞여 나온 봇 토큰을 지운다 — 요청 URL 경로에 토큰이 들어간다."""
    raw = str(text or "")
    if token:
        raw = raw.replace(token, mask_telegram_token(token))
    return raw


def _telegram_api_call(token: str, method: str, payload: dict | None = None, *,
                       http_method: str = "POST",
                       timeout: float = ADMIN_TELEGRAM_TIMEOUT) -> dict:
    """Telegram Bot API 한 번 — 실패해도 예외를 밖으로 던지지 않고 {ok, error} 로 돌려준다."""
    token = str(token or "").strip()
    if not token:
        return {"ok": False, "skipped": True, "reason": "not_configured"}
    url = f"{_telegram_api_base()}/bot{token}/{method}"
    data = None
    headers: dict[str, str] = {}
    if http_method == "POST":
        data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=http_method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = str(json.loads(exc.read().decode("utf-8") or "{}").get("description") or "")
        except Exception:  # noqa: BLE001 — 본문이 JSON 이 아니어도 상태 코드로 알린다
            detail = ""
        return {"ok": False, "status": exc.code,
                "error": _redact_telegram(detail or str(exc), token)[:200]}
    except Exception as exc:  # noqa: BLE001 — 알림 실패는 가입 흐름을 막지 않는다
        return {"ok": False, "error": _redact_telegram(str(exc), token)[:200]}
    if not isinstance(body, dict):
        return {"ok": False, "error": "텔레그램 응답을 이해하지 못했습니다."}
    if not body.get("ok"):
        return {"ok": False,
                "error": _redact_telegram(str(body.get("description") or "telegram error"), token)[:200]}
    result = body.get("result")
    return {"ok": True,
            "message_id": result.get("message_id") if isinstance(result, dict) else None,
            "result": result}


def _send_admin_telegram(text: str) -> dict:
    """Telegram sendMessage 한 번. 실패해도 예외를 밖으로 던지지 않는다."""
    cfg = admin_telegram_config()
    if cfg["source"] == "none":
        return {"ok": False, "skipped": True, "reason": "not_configured"}
    return _telegram_api_call(cfg["token"], "sendMessage",
                              {"chat_id": cfg["chat_id"], "text": text,
                               "disable_web_page_preview": True})


def send_admin_telegram_test() -> dict:
    """어드민 '테스트 알림 보내기' — 지금 설정 그대로 한 통(응답을 기다린다)."""
    cfg = admin_telegram_config()
    if cfg["source"] == "none":
        return {"ok": False, "code": "not_configured",
                "error": "봇 토큰과 채팅 ID를 모두 넣고 저장한 뒤 테스트해 주세요."}
    text = "\n".join([
        "✅ [클레어덱스 운영자 알림 테스트]",
        f"· 이 알림이 오면 신규 가입 알림도 {ADMIN_TELEGRAM_BOT_USERNAME} 로 옵니다.",
        f"· 연결: {'어드민 저장값' if cfg['source'] == 'settings' else '.env 값'}",
        f"· 시각: {_alert_time_label()}",
        f"→ {ADMIN_TELEGRAM_ADMIN_URL}",
    ])
    result = _telegram_api_call(cfg["token"], "sendMessage",
                                {"chat_id": cfg["chat_id"], "text": text,
                                 "disable_web_page_preview": True})
    if not result.get("ok"):
        # 텔레그램이 주는 사유는 영어다 — 화면에서 바로 읽을 수 있게 한국어 머리를 붙인다.
        result["error"] = (f"텔레그램이 보내지 못했습니다: "
                           f"{result.get('error') or '사유를 받지 못했습니다'}")
    return dict(result, source=cfg["source"])


def telegram_chat_candidates(token: str | None = None) -> dict:
    """getUpdates 로 봇과 대화한 chat id 후보를 모은다 — 어드민 '내 채팅 ID 가져오기'."""
    token = str(token or "").strip()
    if not token:
        return {"ok": False, "code": "token_required",
                "error": "봇 토큰을 먼저 넣어 주세요."}
    raw = _telegram_api_call(token, "getUpdates", None, http_method="GET")
    if not raw.get("ok"):
        return {"ok": False, "code": "telegram_error",
                "error": ("텔레그램에 물어보지 못했습니다: "
                          + str(raw.get("error") or "연결 실패"))}
    updates = raw.get("result") or []
    chats: list[dict] = []
    seen: set[str] = set()
    for update in updates if isinstance(updates, list) else []:
        if not isinstance(update, dict):
            continue
        for key in ("message", "edited_message", "channel_post", "my_chat_member"):
            node = update.get(key)
            chat = node.get("chat") if isinstance(node, dict) else None
            if not isinstance(chat, dict) or chat.get("id") is None:
                continue
            chat_id = str(chat.get("id"))
            if chat_id in seen:
                continue
            seen.add(chat_id)
            title = (str(chat.get("title") or "").strip()
                     or " ".join(str(part).strip() for part in (chat.get("first_name"),
                                                                chat.get("last_name"))
                                 if str(part or "").strip())
                     or str(chat.get("username") or "").strip())
            chats.append({"id": chat_id, "type": str(chat.get("type") or ""),
                          "title": title, "username": str(chat.get("username") or "")})
    message = ("찾았습니다. 채팅 ID 칸에 넣고 저장하세요." if chats
               else f"{ADMIN_TELEGRAM_BOT_USERNAME} 에게 /start 를 보낸 뒤 다시 눌러 주세요.")
    return {"ok": True, "chats": chats, "message": message}


def admin_telegram_payload() -> dict:
    """어드민 '보안·설정'의 운영자 텔레그램 칸 — 토큰은 마스킹해서만 내보낸다."""
    cfg = admin_telegram_config()
    return {
        "telegram": {
            "configured": cfg["source"] != "none",
            "source": cfg["source"],
            "keys": cfg["keys"],
            "bot_token_set": bool(cfg["token"]),
            "bot_token_masked": mask_telegram_token(cfg["token"]),
            "chat_id": cfg["chat_id"],
            "bot_username": ADMIN_TELEGRAM_BOT_USERNAME,
            "admin_url": ADMIN_TELEGRAM_ADMIN_URL,
            "timeout_seconds": ADMIN_TELEGRAM_TIMEOUT,
            "env_keys": [key for pair in ADMIN_ALERT_ENV_PAIRS for key in pair],
        }
    }


def notify_admin_new_ip(ip: str, user_agent: str = "") -> threading.Thread | None:
    """P0-6: 처음 보는 IP 의 운영자 로그인을 운영자 텔레그램으로 한 통 보낸다(설정 시)."""
    if not admin_telegram_target():
        return None
    text = ("🔐 [클레어덱스 운영자 로그인]\n"
            f"· 새 IP: {ip or '-'}\n"
            f"· 기기: {(user_agent or '-')[:100]}\n"
            f"· 시각: {config.iso_kst()}\n"
            "본인이 아니면 #security 에서 그 세션을 즉시 취소하세요.")

    def _worker() -> None:
        try:
            _send_admin_telegram(text)
        except Exception:  # noqa: BLE001 — 알림 실패가 로그인을 막지 않는다
            pass

    thread = threading.Thread(target=_worker, name="admin-new-ip", daemon=True)
    thread.start()
    return thread


def notify_admin_signup(**fields) -> threading.Thread | None:
    """가입·전화번호 등록 알림을 백그라운드로 보낸다. 설정이 없으면 스레드도 만들지 않는다."""
    if admin_telegram_target() is None:
        return None
    text = admin_signup_text(**fields)

    def _worker() -> None:
        try:
            _send_admin_telegram(text)
        except Exception:  # noqa: BLE001 — 스레드 안에서도 조용히 끝낸다
            pass

    thread = threading.Thread(target=_worker, name="admin-signup-telegram", daemon=True)
    thread.start()
    return thread


def admin_lead_text(lead: dict) -> str:
    """새 문의·전자책 발송 요청을 운영자 텔레그램 본문으로 만든다(번호는 마스킹)."""
    kind = str((lead or {}).get("kind") or "")
    label = db.LEAD_LABELS.get(kind, kind or "문의")
    phone = str((lead or {}).get("phone") or "").strip()
    contact = str((lead or {}).get("contact") or "").strip()
    lines = [f"📩 [클레어덱스 {label}]"]
    lines.append(f"· 연락처: {db.mask_phone(phone) if phone else (contact or '-')}")
    if (lead or {}).get("interest"):
        lines.append(f"· 내용: {str(lead.get('interest'))[:80]}")
    if (lead or {}).get("utm_source"):
        lines.append(f"· 유입: {str(lead.get('utm_source'))[:60]}")
    if (lead or {}).get("diagnosis"):
        lines.append(f"· 진단: {diagnosis_alert_line(lead.get('diagnosis'))}")
    if (lead or {}).get("source_title"):
        lines.append(f"· 보고 있던 글: {str(lead.get('source_title'))[:60]}")
    lines.append(f"· 시각: {str((lead or {}).get('created_at') or config.iso_kst())}")
    lines.append("→ https://www.claredex.com/admin/#leads")
    return "\n".join(lines)


def notify_admin_new_lead(lead: dict, *, ip: str = "") -> threading.Thread | None:
    """새 리드·문의 1건을 운영자에게 알린다 — 운영자 기기 웹 푸시 + 텔레그램(설정 시).

    접수 응답을 기다리지 않는다(데몬 스레드). 알림이 실패해도 접수 자체는 그대로 성공이다.
    번호는 마스킹해서 보낸다 — 잠금화면에 남는 정보까지 최소로 둔다.
    """
    if not lead:
        return None
    payload = push_service.build_admin_lead_payload(lead)
    text = admin_lead_text(lead)

    def _worker() -> None:
        try:
            with db.session() as conn:
                push_service.send_to_admin_subscriptions(conn, payload)
        except Exception:  # noqa: BLE001 — 알림 실패가 접수를 막지 않는다
            pass
        if admin_telegram_target() is None:
            return
        try:
            _send_admin_telegram(text)
        except Exception:  # noqa: BLE001
            pass

    thread = threading.Thread(target=_worker, name="admin-lead-alert", daemon=True)
    thread.start()
    return thread


def _alert_summary_text(rule: dict | None) -> str | None:
    """가입 알림에 적을 비상벨 조건 한 줌 — 없으면 None."""
    if not rule:
        return None
    label = (rule.get("label") or "").strip()
    if label:
        return label
    metric = config.alert_metric_label(rule.get("metric", "")) or rule.get("metric", "")
    threshold = config.fmt_alert_value(rule.get("metric", ""), rule.get("threshold"))
    return f"{metric} {rule.get('operator', '')} {threshold}".strip()


# ---------------------------------------------------------------- 회원 세션 (30일 유지)
# 번호 + 비밀번호 로그인은 문자를 보내지 않는다. 로그인 후에는 서명된 쿠키로 30일 동안 유지된다.
MEMBER_COOKIE = "claredex_member_session"
MEMBER_SESSION_DAYS = 30
MEMBER_SESSION_TTL = MEMBER_SESSION_DAYS * 24 * 3600
MEMBER_LOGIN_MAX_FAILS = 10


def is_persistent_login_user(user: dict | None) -> bool:
    """장기 로그인 허용 번호(config.PERSISTENT_LOGIN_PHONES)인가. 비어 있으면 항상 False."""
    phones = getattr(config, "PERSISTENT_LOGIN_PHONES", None) or ()
    if not user or not phones:
        return False
    digits = config.normalize_phone_digits(user.get("phone"))
    if not digits:
        return False
    return any(digits == config.normalize_phone_digits(entry) for entry in phones)


def member_session_ttl_for(user: dict | None) -> tuple[int, int]:
    """(토큰 TTL 초, 쿠키 Max-Age 초) — 일반 회원은 기존 30일 그대로, 허용 번호만 장기."""
    if is_persistent_login_user(user):
        return int(config.PERSISTENT_LOGIN_TTL), int(config.PERSISTENT_LOGIN_COOKIE_MAX_AGE)
    return MEMBER_SESSION_TTL, MEMBER_SESSION_TTL

MEMBER_LOGIN_WINDOW = 300
# 계정(전화번호) 기준 잠금 — IP 를 바꿔 가며 남의 번호를 대입하는 것을 막는다.
MEMBER_LOGIN_PHONE_MAX_FAILS = 10
MEMBER_LOGIN_PHONE_WINDOW = 900.0
# 내 알림 설정(PR #21): 관심종목 상한·닉네임 길이
MEMBER_WATCHLIST_MAX = 10
MEMBER_NICKNAME_MAX = 20
_member_login_fails: dict[str, list[float]] = {}
_member_login_phone_fails: dict[str, list[float]] = {}
_member_login_lock = threading.Lock()


def session_secret() -> bytes:
    """서명 키: data/session_secret 파일(볼륨에 보존) — 없으면 만들어서 재사용한다."""
    override = (os.environ.get("CLAREDEX_SESSION_SECRET") or "").strip()
    if override:
        return override.encode("utf-8")
    path = config.DATA_DIR / "session_secret"
    try:
        if path.exists():
            saved = path.read_text(encoding="utf-8").strip()
            if saved:
                return saved.encode("utf-8")
    except OSError:
        pass
    secret = secrets.token_hex(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secret + "\n", encoding="utf-8")
        os.chmod(path, 0o600)
    except OSError:
        pass
    return secret.encode("utf-8")


def make_member_token(user_id: int, ttl: int = MEMBER_SESSION_TTL) -> str:
    expires = int(time.time()) + int(ttl)
    payload = f"{int(user_id)}.{expires}"
    signature = hmac.new(session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:40]
    return f"v1.{payload}.{signature}"


def read_member_token_claims(token: str | None) -> dict | None:
    """쿠키 값 → {'user_id': id, 'expires': 만료 unix초}. 서명·만료가 맞아야만 통과한다."""
    raw = (token or "").strip()
    parts = raw.split(".")
    if len(parts) != 4 or parts[0] != "v1":
        return None
    payload = f"{parts[1]}.{parts[2]}"
    expected = hmac.new(session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:40]
    if not hmac.compare_digest(expected, parts[3]):
        return None
    try:
        user_id = int(parts[1])
        expires = int(parts[2])
    except ValueError:
        return None
    if expires < int(time.time()):
        return None
    return {"user_id": user_id, "expires": expires}


def read_member_token(token: str | None) -> int | None:
    """쿠키 값 → 회원 id. 서명·만료가 맞아야만 통과한다."""
    claims = read_member_token_claims(token)
    return int(claims["user_id"]) if claims else None


def _post_id_from_route(route: str, suffix: str) -> int | None:
    """'/api/posts/12/comments' → 12 (SQLite 범위를 넘으면 None)"""
    match = re.fullmatch(rf"/api/posts/(\d+){re.escape(suffix)}", route)
    if not match:
        return None
    value = int(match.group(1))
    return value if 0 < value <= SQLITE_INT_MAX else None


def _engagement_json(conn, post_id: int) -> dict:
    """(하위 호환) 반응·댓글만 담은 묶음 — 화면은 투표까지 담은 _community_payload 를 쓴다."""
    payload = db.engagement_payload(conn, post_id)
    return {"ok": True, **payload}


# ---------------------------------------------------------------- 커뮤니티 (v74)
# 1초 관점 투표 · 댓글 · 종목별 한줄 광장 · 활동 뱃지.
#   방향을 권하는 문구는 쓰지 않는다(매수·매도·호재·악재) — 관점만 센다.
VOTE_OPTIONS = db.VOTE_CHOICES
VOTE_QUESTION_DEFAULT = db.VOTE_QUESTION_DEFAULT
PLAZA_SYMBOLS = db.PLAZA_SYMBOLS
PLAZA_LIMIT = 30

# v102 (2026-12-27) — 단방향 정보 제공 정책: 양방향 기능 차단 응답.
ONE_WAY_ERROR = "one_way_mode"
ONE_WAY_MESSAGES = {
    "plaza": "단방향 정보 제공 정책에 따라 한 줄 광장 기능이 비활성화되었습니다.",
    "comments": "단방향 정보 제공 정책에 따라 댓글·의견 기능이 비활성화되었습니다.",
    "votes": "단방향 정보 제공 정책에 따라 관점 투표 기능이 비활성화되었습니다.",
    "community": "단방향 정보 제공 정책에 따라 댓글·관점 투표 기능이 비활성화되었습니다.",
    "inquiry": "개별 투자 상담 및 1:1 문의는 운영하지 않습니다. 결제·환불 등 행정 문의는 whalepartners38@gmail.com 으로 연락해 주세요.",
}


def one_way_block_payload(kind: str) -> dict:
    """차단된 양방향 기능의 공통 403 JSON."""
    return {"ok": False, "error": ONE_WAY_ERROR, "message": ONE_WAY_MESSAGES[kind]}


def _public_engagement_counts(counts: dict | None) -> dict:
    """v102 단방향 모드 — 공개 목록·상세 응답에 투표·댓글 수를 싣지 않는다."""
    out = dict(counts or {})
    if config.ONE_WAY_MODE:
        out["comment_count"] = 0
        out["vote_count"] = 0
    return out


# 운영자 '오늘의 토론 질문' 1클릭 프리셋 — 방향·수익을 권하지 않는 관점 질문만.
DISCUSSION_PRESETS: tuple[str, ...] = (
    "이 이슈, 내 종목에는 어떤 영향일까요?",
    "오늘 이 발표에서 가장 먼저 확인해야 할 숫자는 무엇일까요?",
    "이 속보는 어디까지 이미 가격에 반영됐을까요?",
    "지금 시장 반응은 과한 편일까요, 아직 초입일까요?",
    "다음 발표 전까지 무엇을 확인해 두어야 할까요?",
)
# 닉네임을 바꾸지 않은 회원에게는 '투자자·0000' 형태의 고정 익명 이름을 보여 준다.

# 1인 1표 식별 쿠키 — 서버가 발급·서명한다. 본문/쿼리의 token 은 더 이상 신원이 아니다.
VOTER_COOKIE = "claredex_voter"
VOTER_COOKIE_TTL = 365 * 24 * 3600


def make_voter_token(value: str | None = None) -> str:
    """서명된 투표자 쿠키 — 클라이언트가 값을 바꿀 수 없다."""
    raw = (value or "").strip() or secrets.token_hex(16)
    sig = hmac.new(session_secret(), f"voter.{raw}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"v1.{raw}.{sig}"


def read_voter_token(token: str | None) -> str | None:
    """쿠키 값 → 서명이 맞는 내부 값. 아니면 None."""
    parts = str(token or "").strip().split(".")
    if len(parts) != 3 or parts[0] != "v1" or not parts[1]:
        return None
    expected = hmac.new(session_secret(), f"voter.{parts[1]}".encode("utf-8"),
                        hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(expected, parts[2]):
        return None
    return parts[1]


def anonymous_voter_seed(ip: str, user_agent: str | None = None) -> str:
    """쿠키가 없을 때 쓰는 고정 신원(IP + UA + KST 날짜). 쿠키를 지워도 표가 늘지 않는다."""
    raw = f"{ip}|ua:{(user_agent or '')[:120]}|{config.iso_kst()[:10]}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def voter_key_for(ip: str, token: str | None, user_agent: str | None = None) -> str:
    """1인 1표 식별자 — 서버 발급 쿠키(서명 검증) 기준. 원문은 저장하지 않는다.

    쿠키가 없거나 서명이 틀리면 (IP + UA + KST 날짜) 로 고정한다. 예전처럼 요청 본문
    token 을 매번 바꿔 새 표를 만드는 것이 불가능하고, 쿠키를 지우고 다시 받아도
    같은 날·같은 기기에서는 같은 신원이 된다(2026-12-08 보안 수정).
    """
    internal = read_voter_token(token) or anonymous_voter_seed(ip, user_agent)
    return hashlib.sha256(f"voter:{internal}".encode("utf-8")).hexdigest()[:40]


def _decorate_community_items(conn, items: list[dict]) -> list[dict]:
    """댓글·광장 항목에 회원 표시 이름과 실제 활동 뱃지를 붙인다(쿼리 2번)."""
    ids = [int(it["user_id"]) for it in items if it.get("user_id")]
    users = db.users_brief(conn, ids)
    activity = db.member_activity(conn, ids)
    for item in items:
        uid = item.get("user_id")
        user = users.get(int(uid)) if uid else None
        if user:
            item["author_name"] = db.display_name(user)
            item["display_name"] = item["author_name"]
            item["badges"] = list((activity.get(int(uid)) or {}).get("badges") or [])
            item["member"] = True
        else:
            item["display_name"] = item.get("author_name") or "익명"
            item["badges"] = []
            item["member"] = False
    return items


def _community_payload(conn, post_id: int, voter_key: str | None = None) -> dict:
    """engagement 응답 — 투표 포함 + 댓글 작성자 표시 이름·뱃지."""
    payload = db.engagement_payload(conn, post_id, voter_key)
    flat: list[dict] = []
    for comment in payload.get("comments") or []:
        flat.append(comment)
        flat.extend(comment.get("replies") or [])
    _decorate_community_items(conn, flat)
    post = db.get_post(conn, post_id) or {}
    payload["vote"]["question"] = (str(post.get("discussion_question") or "").strip()
                                   or VOTE_QUESTION_DEFAULT)
    payload["vote"]["official"] = bool(str(post.get("discussion_question") or "").strip())
    payload["discussion_question"] = str(post.get("discussion_question") or "").strip()
    return payload


def _badge_html(badges: list[dict] | None) -> str:
    chips = "".join(f'<span class="badge-chip badge-{_ssr_esc(b.get("key"))}">'
                    f'{_ssr_esc(b.get("label"))}</span>' for b in (badges or [])[:2])
    return f'<span class="badge-row">{chips}</span>' if chips else ""


def _discussion_banner_html(post: dict) -> str:
    if config.ONE_WAY_MODE:
        return ""
    question = str(post.get("discussion_question") or "").strip()
    if not question:
        return ""
    return ('<p class="discuss-banner" id="discussBanner">'
            '<span class="discuss-badge">CLAREDEX 공식 질문</span>'
            f'<span class="discuss-text">{_ssr_esc(question)}</span></p>')


def _vote_block_html(post: dict, vote: dict, question: str, official: bool) -> str:
    """1초 관점 투표 — 비회원도 클릭 한 번, 결과는 즉시 비율로."""
    post_id = int(post["id"])
    total = int(vote.get("total") or 0)
    my_choice = vote.get("my_choice") or ""
    buttons = []
    for option in vote.get("options") or []:
        key = option["key"]
        pct = int(option.get("pct") or 0)
        count = int(option.get("count") or 0)
        pressed = "true" if my_choice == key else "false"
        buttons.append(
            f'<button class="vote-option{" is-mine" if my_choice == key else ""}" type="button"'
            f' data-vote="{_ssr_esc(key)}" aria-pressed="{pressed}">'
            f'<span class="vote-label">{_ssr_esc(option["label"])}</span>'
            f'<span class="vote-bar" aria-hidden="true"><span class="vote-fill" style="width:{pct}%"></span></span>'
            f'<span class="vote-pct">{pct}%</span>'
            f'<span class="vote-count">{count}명</span></button>')
    head_badge = ('<span class="vote-official">공식 질문</span>' if official else "")
    return (
        f'<section class="vote-block" id="postVote" data-post-id="{post_id}"'
        f' aria-labelledby="voteQuestion">'
        '<div class="vote-head"><p class="vote-kicker">1초 관점 투표</p>'
        f'<p class="vote-total" id="voteTotal">{total}명 참여</p></div>'
        f'<p class="vote-question" id="voteQuestion">{_ssr_esc(question)}{head_badge}</p>'
        f'<div class="vote-options" role="group" aria-label="관점 선택">{"".join(buttons)}</div>'
        '<p class="vote-note" id="voteNote">클릭 한 번이면 끝 · 1인 1표</p>'
        '</section>')


def _plaza_payload(conn, symbol: str | None, member: dict | None) -> dict:
    """종목별 한줄 광장 — 종목 칩·최근 한줄·작성 가능 여부(휴대폰 인증 회원)."""
    key = db.plaza_symbol(symbol) or db.PLAZA_SYMBOLS[0]
    items = db.plaza_list(conn, key, PLAZA_LIMIT)
    _decorate_community_items(conn, items)
    counts = db.plaza_counts(conn)
    return {
        "symbol": key,
        "symbols": [{"key": s, "count": int(counts.get(s, 0))} for s in PLAZA_SYMBOLS],
        "items": items,
        "count": len(items),
        "total_count": int(counts.get(key, 0)),
        "can_write": bool(member),
        "me": db.display_name(member) if member else None,
        "signup": "/signup.html?from=plaza&next=/%23plaza",
    }


def _comment_node_html(comment: dict, is_reply: bool = False, can_reply: bool = False) -> str:
    name = comment.get("display_name") or comment.get("author_name") or "익명"
    body = _ssr_esc(comment.get("body"))
    when = _ssr_esc(str(comment.get("created_at") or "")[:16].replace("T", " "))
    badges = _badge_html(comment.get("badges"))
    reply_btn = ("" if (is_reply or not can_reply) else
                 f'<div class="comment-actions"><button class="reply-toggle" type="button"'
                 f' data-reply="{int(comment["id"])}" aria-expanded="false">답글</button></div>')
    return (f'<li class="comment{" is-reply" if is_reply else ""}" data-comment-id="{int(comment["id"])}">'
            f'<div class="comment-top"><span class="comment-author">{_ssr_esc(name)}</span>'
            f'{badges}<time class="comment-time" datetime="{_ssr_esc(comment.get("created_at"))}">{when}</time></div>'
            f'<p class="comment-body-text">{body}</p>{reply_btn}</li>')


def _comments_block_html(post: dict, payload: dict, tier: str,
                         member_name: str | None) -> str:
    """글 페이지 댓글·대댓글 — 비회원은 읽기 + 가입 CTA, 회원은 바로 작성."""
    post_id = int(post["id"])
    comments = payload.get("comments") or []
    total = int(payload.get("comment_count") or 0)
    nodes: list[str] = []
    is_member = tier != p2.GUEST and bool(member_name)
    for comment in comments:
        nodes.append(_comment_node_html(comment, can_reply=is_member))
        for reply in comment.get("replies") or []:
            nodes.append(_comment_node_html(reply, is_reply=True))
    if is_member:
        composer = (
            '<form class="comment-form" id="commentForm" autocomplete="off">'
            f'<p class="comment-as">의견은 <b>{_ssr_esc(member_name)}</b> 님 이름으로 남습니다 · '
            '<button class="link-button" id="nicknameEdit" type="button">닉네임 변경</button></p>'
            '<div class="comment-form-row">'
            '<textarea class="comment-body" id="commentBody" maxlength="500" rows="2"'
            ' placeholder="이 속보를 어떻게 읽었는지 남겨 보세요" aria-label="댓글 내용" required></textarea>'
            '<button class="btn btn-gold btn-sm comment-submit" id="commentSubmit" type="submit">등록</button>'
            '</div><p class="comment-msg" id="commentMsg" role="status"></p></form>'
        )
    else:
        composer = (
            '<div class="comment-gate" id="commentGate">'
            '<p class="comment-gate-text">읽기는 누구나. 의견은 휴대폰 인증 한 번이면 남길 수 있습니다.</p>'
            f'<a class="btn btn-gold btn-sm" href="/signup.html?from=comment&amp;next=/p/{post_id}"'
            ' data-cta="comment_signup">10초 휴대폰 인증으로 의견 남기기 →</a></div>'
        )
    empty_hidden = "hidden" if total else ""
    return (
        f'<section class="post-comments" id="postComments" data-post-id="{post_id}"'
        ' aria-labelledby="commentsTitle">'
        f'{_discussion_banner_html(post)}'
        '<div class="comments-head"><h2 class="post-h2" id="commentsTitle">댓글·의견 '
        f'<span id="commentCount">{total}</span></h2>'
        '<p class="comments-note">공식 원문을 읽은 사람들의 관점입니다. 매수·매도 권유가 아닙니다.</p></div>'
        f'<ul class="comment-list" id="commentList">{"".join(nodes)}</ul>'
        f'<p class="comment-empty" id="commentEmpty" {empty_hidden}>첫 의견을 남겨 보세요. '
        '이 속보를 어떻게 읽었는지가 다음 사람에게 도움이 됩니다.</p>'
        f'{composer}'
        '</section>')



def _member_json(user: dict, rule: dict | None) -> dict:
    """로그인한 회원의 화면용 정보(비밀번호 없음 · 헤더 표시와 잠금 해제에 필요한 만큼만)."""
    assets = user.get("watchlist") or []
    if isinstance(assets, str):
        try:
            assets = json.loads(assets)
        except Exception:  # noqa: BLE001
            assets = []
    phone = str(user.get("phone") or "")
    masked = f"{phone[:3]}-****-{phone[-4:]}" if len(phone) >= 8 else phone
    threshold = db.normalize_alert_threshold(user.get("alert_threshold"))
    return {
        "id": user.get("id"),
        "name": user.get("name"),
        # 내 알림 설정에서 정한 이름 — 헤더는 닉네임 → 이름 순으로 보인다.
        "nickname": (user.get("nickname") or None),
        "phone": phone,
        "phone_masked": masked,
        "email": user.get("email"),
        "assets": list(assets),
        "alert_rule": _alert_rule_json(rule),
        "alert_threshold": threshold,
        "alert_threshold_label": db.ALERT_THRESHOLD_LABELS[threshold],
        "sms_enabled": bool(int(user["sms_enabled"])) if user.get("sms_enabled") is not None else True,
        "delivery_mode": db.normalize_delivery_mode(user.get("delivery_mode")),
        "telegram_linked": bool(str(user.get("telegram_chat_id") or "").strip()),
        "briefing_subscribed": bool(int(user.get("briefing_subscribed") or 0)),
    }


# 운영자 회원 목록·리드에서 내보내도 되는 항목만 골라 쓰는 허용 목록.
#   비밀번호 해시(password_hash)·캘린더 토큰(calendar_token)·세션 토큰은 어떤 경우에도 내보내지 않는다.
ADMIN_USER_FIELDS = ("id", "email", "name", "provider", "watchlist", "created_at", "status",
                     "phone", "email_verified", "phone_verified", "marketing_agreed",
                     "marketing_agreed_at", "nickname", "sms_enabled", "alert_threshold",
                     "delivery_mode", "briefing_subscribed", "plan", "alerts_enabled",
                     # v76 — 광고 유입 출처(어느 캠페인으로 가입했는가)
                     "utm_source", "utm_medium", "utm_campaign", "utm_content", "referrer",
                     "attribution_at",
                     # v91 — 가입 직전에 고른 종목·구간·고민(운영자 전화 맥락)
                     "diagnosis_ticker", "diagnosis_pnl_band", "diagnosis_concern",
                     "diagnosis_risk_label", "diagnosis_at")

# 회원 본인에게 돌려줘도 되는 항목만. 비밀번호 해시·캘린더 구독 토큰·텔레그램 chat id·
#   세션 지문은 여기 없다 — 어떤 응답에도 실리지 않는다.
PUBLIC_USER_FIELDS = ("id", "email", "name", "nickname", "provider", "phone", "created_at",
                      "status", "email_verified", "phone_verified", "marketing_agreed",
                      "marketing_agreed_at", "briefing_subscribed")


def _public_user_json(user: dict | None) -> dict:
    """가입·관심종목 응답용 회원 객체 — `SELECT *` 를 그대로 내보내지 않는다."""
    user = user or {}
    out = {key: user.get(key) for key in PUBLIC_USER_FIELDS}
    assets = user.get("watchlist") or []
    if isinstance(assets, str):
        try:
            assets = json.loads(assets)
        except Exception:  # noqa: BLE001
            assets = []
    out["watchlist"] = list(assets)
    return out


def _admin_user_json(user: dict) -> dict:
    """운영자 회원 목록 한 줄 — 허용 목록 항목만(해시·토큰 제외)."""
    out = {key: user.get(key) for key in ADMIN_USER_FIELDS}
    assets = user.get("watchlist") or []
    if isinstance(assets, str):
        try:
            assets = json.loads(assets)
        except Exception:  # noqa: BLE001
            assets = []
    out["watchlist"] = list(assets)
    return out


def _public_card(card: dict | None) -> dict | None:
    """공개 카드 — 등급 규칙 계산 근거(rule_facts)는 운영자만 본다."""
    if not isinstance(card, dict):
        return None
    out = {k: v for k, v in card.items() if k != "rule_facts"}
    return out


def _public_card_slim(card: dict | None) -> dict | None:
    """첫 HTML 프리로드용 — 카드의 무거운 목록(과거 기록·타임라인·맥락)은 /p 페이지에서만 본다."""
    out = _public_card(card)
    if not out:
        return None
    # 정보 카드 numbers 는 목록(초기 카드)과 {"items": [...]}(v1 카드) 두 모양이 섞여 있다.
    # v1 카드의 잠금 수(locked_count)를 잃지 않게 모양은 그대로 두고 항목만 3개로 줄인다.
    numbers = out.get("numbers")
    if isinstance(numbers, dict):
        numbers = {**numbers, "items": list(numbers.get("items") or [])[:3]}
    elif isinstance(numbers, list):
        numbers = numbers[:3]
    else:
        numbers = []
    return {"one_line": out.get("one_line"), "numbers": numbers,
            "importance_reason": out.get("importance_reason"),
            "confidence": out.get("confidence"), "type": out.get("type")}


def _post_json(post: dict) -> dict:
    out = dict(post)
    if out.get("card"):
        out["card"] = _public_card(out["card"])
    out["category_label"] = config.CATEGORIES.get(post["category"], {}).get("label", post["category"])
    out["image_url"] = f"{config.PUBLIC_BASE_URL}{post['image_path']}" if post.get("image_path") else None
    level = str(out.get("importance") or config.IMPORTANCE_DEFAULT).upper()
    if level not in config.IMPORTANCE_LEVELS:
        level = config.IMPORTANCE_DEFAULT
    out["importance"] = level
    out["importance_label"] = config.IMPORTANCE_LEVELS[level]["label"]
    # 상세 모달의 네온 순서도 — 저장된 글에서 그때그때 계산하므로 DB 변경이 필요 없다.
    out["flow"] = content.build_flowchart(out)
    return out


# 공개 응답(GET /api/posts · 첫 HTML 프리로드)에서 빼는 내부 필드.
# 품질 경고·원문 해시는 운영자 화면(/api/admin/*)에서만 쓴다.
PUBLIC_POST_PRIVATE_FIELDS = ("quality_flags", "source_hash", "quality_score")


def _public_post_json(post: dict) -> dict:
    """공개 화면·공개 API 용 글 — 내부 운영 필드(품질 플래그·원문 해시·품질 점수)를 뺀다."""
    out = _post_json(post)
    for key in PUBLIC_POST_PRIVATE_FIELDS:
        out.pop(key, None)
    if config.ONE_WAY_MODE:
        # 단방향 모드: 댓글·투표를 유도하는 토론 질문도 공개 응답에서 뺀다.
        out.pop("discussion_question", None)
        out.pop("discussion_question_at", None)
    return out


def _gated_public_post_json(post: dict, tier: str) -> dict:
    """P2 게이팅 — 비회원 응답에는 잠긴 숫자 값·과거 기록 원값을 싣지 않는다.

    화면은 gated 카드(첫 숫자 1개·과거 표본 수·확인 시점 1개)만 그린다.
    회원 응답은 카드 전체를 그대로 준다.
    """
    out = _public_post_json(post)
    card = out.get("card") if isinstance(out.get("card"), dict) else None
    out["tier"] = tier
    out["member"] = tier != p2.GUEST
    if card:
        out["card"] = p2.gated_card(card, tier)
        if tier == p2.GUEST and out.get("key_numbers"):
            # 원문 덩어리 key_numbers 도 첫 항목만 — 잠긴 값을 우회로 내보내지 않는다.
            out["key_numbers"] = list(out["key_numbers"])[:1]
    return out


def _admin_post_json(post: dict) -> dict:
    out = _post_json(post)
    out["status"] = post.get("status") or "published"
    out["event_id"] = post.get("event_id")
    out["card_flags"] = post.get("card_flags") or []
    if isinstance(post.get("card"), dict):
        out["card"] = post["card"]      # 운영자는 등급 규칙 근거까지 본다
    return out


def admin_card_quality(days: int = 7) -> dict:
    """#posts 품질 게이트 — 최근 N일 글의 카드 통과율과 유형별 실패 사유 Top5."""
    with db.session() as conn:
        rows = db.card_gate_sample(conn, days=days)
    total = len(rows)
    with_card = [r for r in rows if isinstance(r.get("card"), dict)]
    passed = 0
    failures: dict[str, int] = {}
    by_type: dict[str, dict[str, int]] = {}
    for row in with_card:
        violations = card_schema.gate(row["card"], row)
        card_type = str((row["card"] or {}).get("type") or "unknown")
        by_type.setdefault(card_type, {"total": 0, "failed": 0})
        by_type[card_type]["total"] += 1
        if not violations:
            passed += 1
            continue
        by_type[card_type]["failed"] += 1
        for item in violations:
            failures[item["code"]] = failures.get(item["code"], 0) + 1
    top = [{"code": code, "label": card_schema.GATE_LABELS.get(code, code), "count": n}
           for code, n in sorted(failures.items(), key=lambda kv: -kv[1])[:5]]
    dist: dict[str, int] = {}
    for row in rows:
        level = str(row.get("importance") or "B").upper()
        dist[level] = dist.get(level, 0) + 1
    sa = dist.get("S", 0) + dist.get("A", 0)
    return {
        "days": days, "total": total, "with_card": len(with_card),
        "passed": passed, "failed": len(with_card) - passed,
        "pass_rate": round(passed / len(with_card) * 100, 1) if with_card else None,
        "missing_card": total - len(with_card),
        "top_failures": top,
        "by_type": by_type,
        "importance_dist": dist,
        "sa_ratio": round(sa / total * 100, 1) if total else None,
    }


# ---------------------------------------------------------------- 첫 HTML 프리로드 (SSR)
# 첫 응답 자체에 최신 글·시세·통계·일정을 넣어 보낸다.
# 화면의 "불러오는 중"·"0건" 기본값이 실제 값으로 바뀌기 전에 보이지 않게 하고,
# 같은 데이터를 window.__CLAREDEX_PRELOAD__ 로도 넘겨 JS 가 네트워크 왕복 없이 다시 그린다.
PRELOAD_POST_LIMIT = 20
# 최신 속보는 첫 화면에 5건만 보여 주고, 나머지는 '이전 속보 더 보기'로 접는다 (PR #51).
# 화면의 FEED_PAGE 와 같은 값이어야 첫 HTML 과 JS 렌더가 어긋나지 않는다.
FEED_PAGE = 5
_SSR_BLOCK_RE = re.compile(
    r"<!--ssr:(?P<name>[a-z0-9-]+)-->.*?<!--/ssr:(?P=name)-->",
    re.DOTALL,
)


def _preload_posts(tier: str = p2.GUEST) -> list[dict]:
    """최신 공개 글 상위 20건 (첫 화면에 필요한 필드만, flow 는 뺀다).

    P2 — 첫 HTML 에도 비회원 잠금값을 싣지 않는다(프리로드가 게이팅을 우회하지 않게).
    """
    with db.session() as conn:
        posts = db.list_posts(conn, limit=PRELOAD_POST_LIMIT)
        counts = db.engagement_counts(conn, [int(p["id"]) for p in posts])
    items: list[dict] = []
    for post in posts:
        item = _public_post_json(post)
        item.pop("flow", None)          # 상세 모달용 순서도 — 첫 응답을 무겁게 하지 않는다
        card = item.get("card")
        if isinstance(card, dict):
            item["card"] = (p2.gated_card(card, p2.GUEST) if tier == p2.GUEST
                             else _public_card_slim(card))
        if tier == p2.GUEST and item.get("key_numbers"):
            item["key_numbers"] = list(item["key_numbers"])[:1]
        item.update(_public_engagement_counts(
            counts.get(int(post["id"]), {"reaction_count": 0, "comment_count": 0})))
        items.append(item)
    return items


# ---------------------------------------------------------------- 운영 문구 편집기 (PR #37)
# 히어로 카피·오늘의 한 장을 코드 수정 없이 /admin/ 에서 바꾼다.
HERO_DEFAULT_MAIN = ("남들이 기사로 읽을 때 이미 늦습니다.\n"
                     "원문 숫자와 내 종목 연결까지, 단 3초.")
HERO_DEFAULT_SUB = "공식 원문 · 확인 시각 · 계산 근거 공개. 매수·매도 권유 없음."
HERO_LINE_MAX_CHARS = 24  # 360px 모바일에서 한 줄에 들어가는 최대 글자 수(기본 문구 2번째 줄이 23자)
EDITORIAL_FIELDS = {
    "hero_main": ("히어로 메인 카피", 120),
    "hero_sub": ("히어로 서브 카피", 200),
    "today_title": ("오늘의 한 장 제목", 160),
    "today_conclusion": ("3초 결론 한 문장", 220),
    "today_source": ("출처", 80),
    "today_verified_at": ("확인 시각", 40),
    "today_assets": ("영향 자산", 160),
}


def hero_main_lines(text: object = None) -> list[str]:
    """히어로 메인 카피 → 줄 목록 (PR #69 · 5회차 2줄 계약).

    줄바꿈(\n)으로 나눈 줄을 그대로 쓴다 — 첫 화면에서 줄마다 한 줄로 떨어진다.
    빈 줄은 버리고, 값이 비어 있으면 기본 문구 2줄을 돌려준다.
    """
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in raw.split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        lines = [line for line in HERO_DEFAULT_MAIN.split("\n") if line.strip()]
    return lines


def _ssr_hero_main(text: object = None) -> str:
    """히어로 제목 — 줄마다 <span class="hero-line">으로 묶어 줄 수 그대로(기본 2줄)."""
    return "".join(f'<span class="hero-line">{_ssr_esc(line)}</span>'
                   for line in hero_main_lines(text))


def _hero_line_warning(text: object, warning: str | None = None) -> str | None:
    """한 줄이 너무 길면 경고 문구를 덧붙인다 — 저장은 막지 않는다."""
    long_at = [i + 1 for i, line in enumerate(hero_main_lines(text))
               if len(line) > HERO_LINE_MAX_CHARS]
    if not long_at:
        return warning
    return (warning + " " if warning else "") + (
        f"히어로 메인 카피 {long_at[0]}번째 줄이 {HERO_LINE_MAX_CHARS}자를 넘습니다 — "
        f"모바일 360px에서 두 줄을 유지하려면 줄마다 {HERO_LINE_MAX_CHARS}자 이내로 줄여 주세요.")


# ------------------------------------------------------------ v76 메타 광고 전환 추적
# 메타 픽셀은 **운영 설정에 ID가 있을 때만** 공개 페이지에 들어간다(미설정 시 외부 스크립트 0줄).
#   · 우선순위: site_settings.meta_pixel_id → .env META_PIXEL_ID
#   · 숫자 ID만 받는다(15~16자리). 그 밖의 값은 설정에 저장되지 않는다.
META_PIXEL_PAGES = ("index.html", "signup.html", "briefing.html", "post.html")
META_PIXEL_ID_RE = re.compile(r"^\d{5,20}$")
META_PIXEL_MARK = "connect.facebook.net/en_US/fbevents.js"


def meta_pixel_id() -> str:
    """지금 공개 페이지에 넣을 메타 픽셀 ID(없으면 빈 문자열)."""
    stored = ""
    try:
        with db.session() as conn:
            stored = str(db.get_settings(conn).get("meta_pixel_id") or "").strip()
    except Exception as exc:  # noqa: BLE001 — 설정 조회 실패가 페이지를 막지 않는다
        print(f"[pixel] 설정 조회 실패: {exc}")
        stored = ""
    env_value = str(os.environ.get("META_PIXEL_ID") or "").strip()
    value = stored or env_value
    return value if META_PIXEL_ID_RE.match(value) else ""


def meta_pixel_source() -> str:
    """픽셀 ID 출처 — settings(어드민 저장) · env(.env META_PIXEL_ID) · none."""
    try:
        with db.session() as conn:
            stored = str(db.get_settings(conn).get("meta_pixel_id") or "").strip()
    except Exception:  # noqa: BLE001
        stored = ""
    if stored and META_PIXEL_ID_RE.match(stored):
        return "settings"
    if META_PIXEL_ID_RE.match(str(os.environ.get("META_PIXEL_ID") or "").strip()):
        return "env"
    return "none"


def meta_pixel_snippet(pixel_id: str) -> str:
    """메타 픽셀 기본 코드 + PageView. ID는 숫자만 받으므로 그대로 따옴표에 넣는다."""
    pid = str(pixel_id)
    if not META_PIXEL_ID_RE.match(pid):
        return ""
    return (
        "\n<!-- v76 메타 픽셀 (운영 설정에서 자동 주입 · 미설정이면 출력되지 않는다) -->\n"
        "<script>\n"
        "!function(f,b,e,v,n,t,s)\n"
        "{if(f.fbq)return;n=f.fbq=function(){n.callMethod?\n"
        "n.callMethod.apply(n,arguments):n.queue.push(arguments)};\n"
        "if(!f._fbq)f._fbq=n;n.push=n;n.loaded=!0;n.version='2.0';\n"
        "n.queue=[];t=b.createElement(e);t.async=!0;\n"
        "t.src=v;s=b.getElementsByTagName(e)[0];\n"
        "s.parentNode.insertBefore(t,s)}(window,document,'script',\n"
        "'https://connect.facebook.net/en_US/fbevents.js');\n"
        f"fbq('init', '{pid}');\n"
        "fbq('track', 'PageView');\n"
        "</script>\n"
        f'<noscript><img height="1" width="1" style="display:none" alt="" '
        f'src="https://www.facebook.com/tr?id={pid}&amp;ev=PageView&amp;noscript=1"></noscript>\n'
    )


def inject_meta_pixel(html: str, pixel_id: str | None = None) -> str:
    """공개 HTML 한 장에 픽셀을 넣는다 — 이미 있으면 그대로, 설정이 없으면 손대지 않는다."""
    if not html or META_PIXEL_MARK in html:
        return html
    pid = meta_pixel_id() if pixel_id is None else str(pixel_id or "")
    snippet = meta_pixel_snippet(pid)
    if not snippet:
        return html
    idx = html.find("</head>")
    if idx == -1:
        idx = html.find("</HEAD>")
    if idx != -1:
        return html[:idx] + snippet + html[idx:]
    return html + snippet


def _ads_settings_payload() -> dict:
    """어드민 '보안·설정'의 광고 전환 추적 칸 — 실제로 페이지에 들어가는 값 그대로."""
    pid = meta_pixel_id()
    return {
        "ads": {
            "meta_pixel_id": pid,
            "meta_pixel_source": meta_pixel_source(),
            "meta_pixel_enabled": bool(pid),
            "pages": ["/", "/signup.html", "/p/<id>", "/briefing.html"],
            "pages_files": list(META_PIXEL_PAGES),
            "env_fallback": "META_PIXEL_ID",
        }
    }


def _editorial_settings() -> dict:
    """저장된 운영 문구 + 기본값·추천 초안(최신 글)."""
    with db.session() as conn:
        stored = db.get_settings(conn)
        latest = db.list_posts(conn, limit=1)
    suggest = None
    if latest:
        post = latest[0]
        suggest = {
            "post_id": post["id"],
            "title": post["title"],
            "conclusion": (post.get("conclusion")
                           or (post.get("summary_lines") or [""])[0]),
            "source": post.get("source_name") or "",
            "verified_at": (post.get("verified_at") or "")[:16].replace("T", " "),
            "assets": " · ".join(post.get("affected_assets") or []),
        }
    today_enabled = str(stored.get("today_enabled") or "0").strip() in ("1", "true", "yes", "on")
    return {
        "hero": {
            "main": stored.get("hero_main") or HERO_DEFAULT_MAIN,
            "sub": stored.get("hero_sub") or HERO_DEFAULT_SUB,
            "default_main": HERO_DEFAULT_MAIN,
            "default_sub": HERO_DEFAULT_SUB,
            "custom_main": bool(stored.get("hero_main")),
            "custom_sub": bool(stored.get("hero_sub")),
        },
        "today": {
            "enabled": today_enabled,
            "title": stored.get("today_title") or "",
            "conclusion": stored.get("today_conclusion") or "",
            "source": stored.get("today_source") or "",
            "verified_at": stored.get("today_verified_at") or "",
            "assets": stored.get("today_assets") or "",
            "updated_at": stored.get("today_updated_at") or "",
        },
        "suggest": suggest,
        "stored_keys": sorted(stored.keys()),
    }


def _ssr_featured_editorial(today: dict) -> str:
    """운영자가 직접 쓴 오늘의 한 장 — 첫 HTML 프리로드에 그대로 들어간다."""
    title = _ssr_esc(today.get("title") or "")
    bits = ['오늘의 한 장', '<span class="dot" aria-hidden="true">·</span> 운영자 직접 작성']
    if today.get("source"):
        bits.append('<span class="dot" aria-hidden="true">·</span> 출처 '
                    + _ssr_esc(today["source"]))
    if today.get("verified_at"):
        bits.append('<span class="dot" aria-hidden="true">·</span> '
                    + _ssr_esc(today["verified_at"]) + ' KST')
    body_parts = [p for p in (today.get("conclusion"), today.get("assets")) if p]
    body = " ".join(body_parts)
    return (
        f'<p class="featured-label" id="featuredMeta">{" ".join(bits)}</p>'
        f'<h2 id="featuredTitle">{title}</h2>'
        f'<p class="featured-body" id="featuredBody">{_ssr_esc(body)}</p>'
        '<a class="btn btn-gold" id="featuredCta" href="signup.html?cta_id=hero_signup">'
        '내 종목 S등급 푸시 받기 →</a>'
    )


def build_home_preload(tier: str = p2.GUEST) -> dict:
    """첫 화면이 필요로 하는 모든 초기 데이터 (글 · 통계 · 시세 · 공식 일정 · 운영 문구)."""
    with db.session() as conn:
        stats = db.confirmation_stats(conn)
        kr_stats = db.kr_filing_stats(conn)
        position_today = db.position_today_count(conn)
        position_total = db.position_total_count(conn)
    try:
        ticker = get_market_payload()
    except Exception as exc:  # noqa: BLE001 — 시세가 없어도 첫 화면은 뜬다
        ticker = {"ok": False, "items": [], "values": {}, "error": str(exc)}
    try:
        calendar = config.load_calendar()
    except Exception:  # noqa: BLE001
        calendar = {"events": []}
    return {
        "generated_at": config.iso_kst(),
        "tier": tier,
        "posts": _preload_posts(tier),
        "stats": {
            "today": {"date": stats["date"], "count": stats["today"]},
            "recent": {"date": stats["recent_date"], "count": stats["recent_count"]},
            "total": stats["total"],
            "kr_stock": kr_stats,
        },
        "ticker": ticker,
        "calendar": calendar,
        "position": {"today": position_today, "total": position_total,
                     "min": db.POSITION_COUNT_MIN},
        "plaza": {} if config.ONE_WAY_MODE else _plaza_home_payload(tier),
        "editorial": _editorial_preload(),
    }


def _sign(n: float) -> str:
    return "+" if n > 0 else ""


def _pct_span(value: float | None) -> str:
    """과거 변동 — 오르면 초록, 내리면 빨강. '예측'이 아니라 이미 지나간 값이다."""
    if value is None:
        return '<b class="ppc-flat">—</b>'
    cls = "is-up" if value > 0 else ("is-down" if value < 0 else "ppc-flat")
    return f'<b class="{cls}">{_sign(value)}{value:.2f}%</b>'


def _signup_link(params: dict[str, str], label: str, cta_id: str) -> str:
    """가입 화면 링크 — 사이트 안 주소만, next 는 인코딩해서 넘긴다."""
    query = urllib.parse.urlencode({**params, "cta_id": cta_id})
    return (f'<a class="btn btn-gold deriv-reward-cta" href="/signup.html?{query}"'
            f' data-cta="{_ssr_esc(cta_id)}">{_ssr_esc(label)}</a>')


def _bar_rows(count: int = 3) -> str:
    """잠금 카드의 흐림 자리 — 글자·숫자를 넣지 않는다(응답 본문 0바이트 원칙)."""
    widths = ((74, 44), (58, 36), (66, 50))
    rows = []
    for left, right in widths[:count]:
        rows.append(f'<div class="ppc-bar-row"><span class="ppc-bar" style="width:{left}px"></span>'
                    f'<span class="ppc-bar ppc-bar-sm" style="width:{right}px"></span></div>')
    return "".join(rows)


def _ssr_deriv_insight(tier: str, summary: dict, insight: dict | None,
                       kimp: float | None = None) -> str:
    """파생지표 센터 하단 잠금 카드 — 비회원은 미리보기만, 회원은 실제 과거 사례."""
    band = summary.get("band") or {}
    fng_raw = summary.get("fng")
    fng_text = f"{fng_raw:g}" if isinstance(fng_raw, (int, float)) else "—"
    band_line = (f"공포탐욕 {fng_text} · {band.get('range')}({band.get('label')})")
    kimp_line = f" · 김프 {kimp:+.2f}%" if isinstance(kimp, (int, float)) else ""
    if tier != p2.GUEST and insight:
        cases = insight.get("cases") or []
        rows = "".join(
            f'<li><span class="ppc-case-date">{_ssr_esc(str(c.get("date")))}</span>'
            f'<span class="ppc-case-meta">공포탐욕 {int(c.get("fng") or 0)}</span>'
            f'{_pct_span(c.get("change"))}</li>' for c in cases)
        return (
            '<article class="deriv-reward is-open" id="derivReward" data-locked="0">'
            '<div class="deriv-reward-head">'
            '<p class="deriv-reward-kicker"><span class="deriv-open-badge">열림</span>무료 회원 · 잠금 보상</p>'
            f'<h3 class="deriv-reward-title">지금 구간과 같은 과거 사례 <b>{int(insight.get("n") or 0)}회</b></h3>'
            f'<p class="deriv-reward-teaser">{_ssr_esc(band_line)}{_ssr_esc(kimp_line)} — 그 뒤 7일</p>'
            '</div>'
            '<dl class="deriv-reward-stats">'
            f'<div><dt>7일 뒤 중앙값</dt><dd>{_pct_span(insight.get("median"))}</dd></div>'
            f'<div><dt>출발가 회복</dt><dd><b>{int(insight.get("recovered") or 0)} / {int(insight.get("n") or 0)}</b></dd></div>'
            '<div class="deriv-reward-range"><dt>범위</dt><dd>'
            f'{_pct_span(insight.get("min"))} ~ {_pct_span(insight.get("max"))}</dd></div>'
            '</dl>'
            f'<ul class="deriv-reward-cases">{rows}</ul>'
            '<p class="deriv-reward-note">근거: 공포탐욕 일별 기록(Alternative.me) · '
            f'BTC는 {_ssr_esc(str(insight.get("series") or "업비트 일봉 종가"))}, 이후 7일 · '
            f'{_ssr_esc(str(insight.get("period") or ""))} · 과거 사례이며 미래를 예측하지 않습니다.</p>'
            '</article>')
    if tier != p2.GUEST:
        return (
            '<article class="deriv-reward" id="derivReward" data-locked="0">'
            '<div class="deriv-reward-head">'
            '<p class="deriv-reward-kicker"><span class="deriv-open-badge">열림</span>무료 회원 · 잠금 보상</p>'
            '<h3 class="deriv-reward-title">지금 구간과 같은 과거 사례</h3>'
            f'<p class="deriv-reward-teaser">{_ssr_esc(band_line)}{_ssr_esc(kimp_line)}</p>'
            '</div>'
            '<p class="deriv-reward-note">과거 사례 통계를 준비하고 있습니다. 표본이 3회 이상 모이면 '
            '이 자리에 실제 변동폭이 열립니다. 지금은 임의 숫자를 보여 드리지 않습니다.</p>'
            '</article>')
    teaser = str(summary.get("teaser") or "")
    return (
        '<article class="deriv-reward is-locked" id="derivReward" data-locked="1">'
        '<div class="deriv-reward-head">'
        '<p class="deriv-reward-kicker"><span class="deriv-lock-dot" aria-hidden="true"></span>잠금 보상 · 휴대폰 인증 10초</p>'
        '<h3 class="deriv-reward-title">지금 구간과 같은 과거 사례 통계</h3>'
        f'<p class="deriv-reward-teaser">{_ssr_esc(teaser or "지금과 같은 공포탐욕 구간, 그 뒤 7일 실제 변동폭 보기")}</p>'
        '</div>'
        f'<div class="deriv-reward-bars" aria-hidden="true">{_bar_rows(3)}</div>'
        + _signup_link({"from": "derivatives", "next": "/#derivatives"},
                       "휴대폰 인증(10초)으로 바로 열기 →", "deriv_history")
        + '<p class="deriv-reward-note">번호 + 인증번호 6자리면 끝 — 이메일·비밀번호 없이 '
        '바로 열리고, 이 화면으로 돌아옵니다.</p></article>')


# ---------------------------------------------------------------- v75 첫 화면 잠금 맛보기
# 외부 유입자가 메인 피드만 보고 나가는 문제 — 히어로 직후에서 '같은 유형 과거 공시 1일·3일
# 실제 등락'을 잠근 채로 먼저 보여 준다. 비회원 응답에는 수치를 싣지 않는다(0바이트 원칙).
TASTE_CASES_TTL_SECONDS = 1800
_TASTE_CASES_CACHE: dict[str, tuple[float, list[dict]]] = {}


def taste_reference_post(posts: list[dict]) -> dict | None:
    """잠금 맛보기의 기준 글 — 최근 72시간 S/A, 없으면 가장 최근 글."""
    for post in posts:
        if _ssr_importance(post) in ("S", "A") and _ssr_is_recent(post.get("verified_at"), 72):
            return post
    return posts[0] if posts else None


def taste_cases_for(post: dict | None, tier: str) -> list[dict]:
    """회원에게만 과거 사례를 계산한다(30분 캐시). 실패하면 빈 목록."""
    if not post or tier == p2.GUEST:
        return []
    key = str(post.get("id") or "")
    if not key:
        return []
    now = time.time()
    hit = _TASTE_CASES_CACHE.get(key)
    if hit and now - hit[0] < TASTE_CASES_TTL_SECONDS:
        return hit[1]
    try:
        with db.session() as conn:
            candidates = [dict(p) for p in db.list_posts(conn, limit=300)]
        cases = history_insights.build_cases(post, candidates, limit=3)
    except Exception as exc:  # noqa: BLE001 — 사례가 없어도 첫 화면은 뜬다
        print(f"[taste] 과거 사례 계산 실패: {exc}")
        cases = []
    _TASTE_CASES_CACHE[key] = (now, cases)
    return cases


def _taste_share_label(post: dict) -> str:
    """기준 글의 공개 정보만 — 등급 태그와 제목(본문 수치는 넣지 않는다)."""
    grade = _ssr_importance(post)
    title = str(post.get("title") or "").strip()
    if len(title) > 46:
        title = title[:45].rstrip() + "…"
    return f"[{grade}] {title}" if title else "[속보] 오늘 확인된 공식 원문"


def _ssr_taste_card(tier: str, post: dict | None, cases: list[dict]) -> str:
    """히어로 직후 잠금 맛보기 — 비회원은 흐림만, 회원은 실제 1일·3일 등락."""
    title = "방금 뜬 공시, 같은 유형 과거 공시는 1일·3일 뒤 어떻게 움직였나"
    reference = _taste_share_label(post) if post else "오늘 확인된 공식 원문"
    head = (
        '<div class="taste-head">'
        '<p class="deriv-reward-kicker"><span class="deriv-lock-dot" aria-hidden="true"></span>'
        '잠금 맛보기 · 휴대폰 인증 10초</p>'
        f'<h2 class="deriv-reward-title" id="tasteTitle">{_ssr_esc(title)}</h2>'
        f'<p class="deriv-reward-teaser">{_ssr_esc(reference)} · 같은 유형 과거 공시의 '
        '발표일 종가 대비 1일·3일 실제 흐름</p>'
        '</div>'
    )
    if tier != p2.GUEST and cases:
        rows = []
        for case in cases[:3]:
            asset = str(case.get("asset") or "")
            if case.get("proxy"):
                asset = f"시장 대표 · {asset}"
            rows.append(
                '<li>'
                f'<span class="taste-case-what"><span class="ppc-case-date">'
                f'{_ssr_esc(str(case.get("date") or ""))}</span> {_ssr_esc(asset)}</span>'
                f'{_pct_span(case.get("d1"))}{_pct_span(case.get("d3"))}'
                '</li>')
        return (
            '<article class="deriv-reward taste-reward is-open" id="tasteReward" data-locked="0">'
            + head
            + '<div class="taste-table">'
            '<p class="taste-row taste-row-head"><span>과거 사례</span><span>1일</span>'
            '<span>3일</span></p>'
            '<ol class="taste-cases">' + "".join(rows) + '</ol></div>'
            '<a class="btn btn-ghost deriv-reward-cta" href="/#position" data-cta="taste_position">'
            '내 포지션 핵심포인트도 함께 보기 →</a>'
            '<p class="deriv-reward-note">근거: 발표일(KST) 종가 대비 1일·3일 · 주가 일봉이 없는 '
            '종목은 같은 시장 지수로 표시 · 과거 사례이며 미래를 예측하지 않습니다.</p>'
            '</article>')
    if tier != p2.GUEST:
        return (
            '<article class="deriv-reward taste-reward" id="tasteReward" data-locked="0">'
            + head
            + '<p class="deriv-reward-note">같은 유형의 과거 공시가 아직 3건 미만입니다. 쌓이는 대로 '
            '이 자리에 1일·3일 실제 흐름이 열립니다. 임의 사례는 넣지 않습니다.</p>'
            '</article>')
    return (
        '<article class="deriv-reward taste-reward is-locked" id="tasteReward" data-locked="1">'
        + head
        + '<div class="taste-table" aria-hidden="true">'
        '<p class="taste-row taste-row-head"><span>과거 사례</span><span>1일</span><span>3일</span></p>'
        + "".join(
            '<p class="taste-row"><span class="taste-case-what">사례 %d</span>'
            '<span class="taste-locked">•••</span><span class="taste-locked">•••</span></p>' % (i + 1)
            for i in range(3))
        + '</div>'
        + _signup_link({"from": "taste", "next": "/#taste"},
                       "휴대폰 인증(10초)으로 1일·3일 실제 등락 열기 →", "early_taste")
        + '<p class="deriv-reward-note">번호 + 인증번호 6자리면 끝 — 이 화면으로 돌아와 바로 '
        '열립니다. 내 포지션 핵심포인트 8개도 함께 열리고, 과거 사례이며 미래를 예측하지 '
        '않습니다.</p></article>')


def _ssr_post_past_cases(tier: str, post: dict, cases: list[dict]) -> str:
    """글 상세의 '같은 유형 과거 사례' 카드 — 비회원 응답에는 사례 수치가 없다."""
    post_id = int(post.get("id") or 0)
    if tier != p2.GUEST:
        if not cases:
            return ('<section class="post-past-cases" aria-labelledby="postPastCases">'
                    '<p class="ppc-kicker is-open">열림 · 무료 회원</p>'
                    '<h2 class="post-h2" id="postPastCases">같은 유형의 과거 사례</h2>'
                    '<p class="ppc-note">같은 유형의 과거 공시·속보가 아직 3건 미만입니다. '
                    '쌓이는 대로 이 자리에 1일·3일 실제 흐름이 열립니다. 임의 사례는 넣지 않습니다.</p>'
                    '</section>')
        rows = []
        for case in cases:
            asset = str(case.get("asset") or "")
            if case.get("proxy"):
                asset = f"시장 대표 · {asset}"
            rows.append(
                f'<li><a class="ppc-case-title" href="/p/{int(case.get("post_id") or 0)}">'
                f'<span class="ppc-case-date">{_ssr_esc(str(case.get("date")))}</span>'
                f'{_ssr_esc(str(case.get("title")))}</a>'
                f'<p class="ppc-flow"><span class="ppc-asset">{_ssr_esc(asset)}</span>'
                f'<span>1일 {_pct_span(case.get("d1"))}</span>'
                f'<span>3일 {_pct_span(case.get("d3"))}</span></p></li>')
        series = cases[0].get("series") or "일봉 종가"
        return ('<section class="post-past-cases" aria-labelledby="postPastCases" data-unlocked="1">'
                '<p class="ppc-kicker is-open">열림 · 무료 회원</p>'
                f'<h2 class="post-h2" id="postPastCases">같은 유형의 과거 사례 {len(cases)}건</h2>'
                '<p class="ppc-lead">각 사례의 자산이 발표일 종가에서 1일·3일 뒤 어떻게 움직였는지입니다.</p>'
                '<ol class="ppc-list">' + "".join(rows) + '</ol>'
                f'<p class="ppc-note">근거: {_ssr_esc(str(series))} · 발표일(KST) 종가 대비 · '
                '주가 일봉이 없는 종목은 같은 시장 지수로 표시 · 과거 사례이며 미래를 예측하지 않습니다.</p>'
                '</section>')
    return ('<section class="post-past-cases is-locked" aria-labelledby="postPastCases" data-locked="1">'
            '<p class="ppc-kicker"><span class="deriv-lock-dot" aria-hidden="true"></span>잠금 보상 · 휴대폰 인증 10초</p>'
            '<h2 class="post-h2" id="postPastCases">이 속보와 같은 유형의 과거 사례</h2>'
            '<p class="ppc-teaser">같은 유형의 공시·속보가 나온 뒤 발표일 종가에서 1일·3일, 실제로 어떻게 움직였는지 보기</p>'
            f'<div class="ppc-bars" aria-hidden="true">{_bar_rows(3)}</div>'
            f'<a class="btn btn-gold btn-block" href="/signup.html?from=post&next=/p/{post_id}&cta_id=post_cases"'
            ' data-cta="post_cases">휴대폰 인증(10초)으로 과거 사례 열기 →</a>'
            '<p class="ppc-note">번호 + 인증번호 6자리면 끝 — 가입하면 이 속보로 바로 돌아와 열립니다.</p>'
            '</section>')


def _ssr_position_count(preload: dict) -> str:
    """첫 화면의 진단 배지 — 실제 누적 건수가 10건 이상일 때만 보여 준다(임의 숫자 없음)."""
    info = preload.get("position") or {}
    try:
        total = int(info.get("total") or 0)
    except (TypeError, ValueError):
        total = 0
    if total < db.POSITION_COUNT_MIN:
        return ""
    return (f'<span data-position-count="{total}" data-position-total="{total}">'
            f'누적 {total:,}건 진단 완료</span>')


def _editorial_preload() -> dict:
    """첫 HTML 안에 실을 운영 문구(실패해도 기본값으로)."""
    try:
        settings = _editorial_settings()
    except Exception:  # noqa: BLE001 — 문구 설정이 깨져도 첫 화면은 뜬다
        return {"hero": {"main": HERO_DEFAULT_MAIN, "sub": HERO_DEFAULT_SUB},
                "today": {"enabled": False}}
    return {"hero": settings["hero"], "today": settings["today"]}


def _ssr_esc(value: object) -> str:
    text = str(value if value is not None else "")
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace('"', "&quot;").replace("'", "&#39;"))


def _ssr_mdhm(iso: str | None) -> str:
    """2026-11-26T14:17:01+09:00 → 11.26 14:17 (화면의 mdhm 과 같은 표기)."""
    text = str(iso or "")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return text
    return f"{moment.month:02d}.{moment.day:02d} {moment.hour:02d}:{moment.minute:02d}"


def _ssr_importance(post: dict) -> str:
    level = str(post.get("importance") or config.IMPORTANCE_DEFAULT).upper()
    return level if level in config.IMPORTANCE_LEVELS else config.IMPORTANCE_DEFAULT


def _ssr_grade_tag(post: dict) -> str:
    lv = _ssr_importance(post)
    # C(참고)는 P1 에서 추가된 등급 — 피드·상세에서 "C 참고"로 보인다.
    cls = {"S": "badge-s", "A": "badge-a", "B": "badge-b", "C": "badge-c"}.get(lv, "badge-b")
    label = config.IMPORTANCE_LEVELS[lv]["label"]
    return f'<span class="grade-tag badge-imp {cls}">{lv} {_ssr_esc(label)}</span>'


def _ssr_label_line(post: dict) -> str:
    cat = post.get("category_label") or post.get("category") or ""
    badge = ('<span class="topic-badge topic-exchange">거래소 공지</span>'
             if str(post.get("topic") or "") == "exchange-notice" else "")
    return (f'<span class="card-label">{badge}{_ssr_esc(cat)} '
            f'<span class="dot" aria-hidden="true">·</span> {_ssr_grade_tag(post)}</span>')


def _ssr_body(post: dict, lines: int = 3) -> str:
    summary = post.get("summary_lines") or []
    if isinstance(summary, str):
        try:
            summary = json.loads(summary)
        except Exception:  # noqa: BLE001
            summary = [summary]
    clean = [str(s).strip() for s in summary if str(s).strip()][:lines]
    if not clean:
        clean = [str(post.get("title") or "").strip()]
    return " ".join(clean)


def _ssr_engagement_badge(post: dict) -> str:
    """피드 카드의 소형 참여 카운트 — 실제 투표·댓글이 1건 이상일 때만."""
    if config.ONE_WAY_MODE:
        reaction = int(post.get("reaction_count") or 0)
        return f"반응 {reaction}" if reaction > 0 else ""
    parts = []
    votes = int(post.get("vote_count") or 0)
    comments = int(post.get("comment_count") or 0)
    if votes > 0:
        parts.append(f"투표 {votes}명")
    if comments > 0:
        parts.append(f"댓글 {comments}개")
    if not parts and int(post.get("reaction_count") or 0) > 0:
        parts.append(f"반응 {int(post.get('reaction_count') or 0)}")
    return " · ".join(parts)


def _ssr_plaza_item(item: dict) -> str:
    name = item.get("display_name") or item.get("author_name") or "투자자"
    when = str(item.get("created_at") or "")[:16].replace("T", " ")
    return (f'<li class="plaza-item" data-plaza-id="{int(item["id"])}">'
            f'<p class="plaza-text">{_ssr_esc(item.get("body"))}</p>'
            f'<p class="plaza-meta"><span class="plaza-name">{_ssr_esc(name)}</span>'
            f'{_badge_html(item.get("badges"))}'
            f'<time datetime="{_ssr_esc(item.get("created_at"))}">{_ssr_esc(when)}</time></p></li>')


def _ssr_plaza(payload: dict | None, tier: str = p2.GUEST) -> str:
    """종목별 한줄 광장 — 종목 칩 + 최근 한줄 + 작성 자리(회원) / 가입 문(비회원)."""
    payload = payload or {}
    symbol = payload.get("symbol") or db.PLAZA_SYMBOLS[0]
    counts = {s["key"]: int(s.get("count") or 0) for s in payload.get("symbols") or []}
    chips = "".join(
        f'<button class="plaza-chip{" is-active" if key == symbol else ""}" type="button"'
        f' role="tab" aria-selected="{"true" if key == symbol else "false"}"'
        f' data-plaza="{_ssr_esc(key)}">{_ssr_esc(key)}'
        + (f'<span class="plaza-chip-count">{counts.get(key, 0)}</span>' if counts.get(key) else "")
        + '</button>' for key in db.PLAZA_SYMBOLS)
    items = payload.get("items") or []
    list_html = "".join(_ssr_plaza_item(item) for item in items)
    if tier != p2.GUEST:
        composer = (
            '<form class="plaza-form" id="plazaForm" autocomplete="off">'
            '<div class="plaza-form-row">'
            '<input class="plaza-input" id="plazaInput" type="text" maxlength="120"'
            ' placeholder="이 종목, 한 줄로 어떻게 보시나요?" aria-label="한줄 의견">'
            '<button class="btn btn-gold btn-sm" id="plazaSubmit" type="submit">남기기</button>'
            '</div><p class="plaza-msg" id="plazaMsg" role="status"></p></form>')
    else:
        composer = (
            '<div class="plaza-gate" id="plazaGate">'
            '<p>읽기는 누구나. 의견은 휴대폰 인증 한 번이면 남길 수 있습니다.</p>'
            '<a class="btn btn-gold btn-sm" href="/signup.html?from=plaza&amp;next=/%23plaza"'
            ' data-cta="plaza_signup">10초 휴대폰 인증으로 한 줄 남기기 →</a></div>')
    return (
        '<div class="plaza-shell" id="plazaShell" data-symbol="' + _ssr_esc(symbol) + '">'
        f'<div class="plaza-chips" id="plazaChips" role="tablist" aria-label="종목 고르기">{chips}</div>'
        '<div class="plaza-panel" id="plazaPanel">'
        f'<ul class="plaza-list" id="plazaList">{list_html}</ul>'
        f'<p class="plaza-empty" id="plazaEmpty"{" hidden" if items else ""}>'
        '아직 이 종목에 남겨진 한 줄이 없습니다. 첫 한 줄을 남겨 보세요.</p>'
        f'{composer}'
        '</div></div>')


def _plaza_home_payload(tier: str = p2.GUEST) -> dict:
    """첫 화면 프리로드용 광장 묶음(실패해도 메인은 뜨게 빈 값)."""
    try:
        with db.session() as conn:
            return _plaza_payload(conn, db.PLAZA_SYMBOLS[0], None)
    except Exception as exc:  # noqa: BLE001
        print(f"[plaza] 프리로드 건너뜀: {exc}")
        return {"symbol": db.PLAZA_SYMBOLS[0],
                "symbols": [{"key": s, "count": 0} for s in db.PLAZA_SYMBOLS],
                "items": [], "count": 0, "total_count": 0, "can_write": False}


def _ssr_feed_more(hidden: int) -> str:
    """5건 아래 '이전 속보 더 보기 (남은 N건)' — 화면의 feedMoreHTML 과 같은 모양."""
    return (
        '<div class="feed-more">'
        '<button class="feed-more-btn" type="button" data-feed-more="open" '
        'aria-controls="feed" aria-expanded="false">'
        f'이전 속보 더 보기 <b>남은 {hidden}건</b> '
        '<span class="feed-more-arrow" aria-hidden="true">↓</span>'
        '</button></div>'
    )


def _ssr_checkpoint(post: dict, tier: str) -> str:
    """v83 확인 포인트 — 비회원은 첫 낱말만 보이고 나머지는 블러, 회원은 전부.

    JS 가 그리기 전 첫 HTML 에서도 같은 규칙을 써서, 잠긴 글이 잠깐 선명하게 보이는 일을 막는다.
    """
    text = str(post.get("market_impact") or "").strip()
    if not text:
        return ""
    if str(tier) != p2.GUEST:
        return f'<p class="impact-line"><span>확인 포인트</span> {_ssr_esc(text)}</p>'
    words = text.split()
    head = (words[0][:12] if words else "") or text[:8]
    for word in words[1:]:
        if len(head + " " + word) > 12:
            break
        head += " " + word
    rest = text[len(head):]
    pid = _ssr_esc(post.get("id"))
    href = (f"signup.html?from=home_checkpoint&amp;cta_id=home_checkpoint"
            f"&amp;next=%2Fp%2F{pid}")
    return ('<div class="impact-line impact-gate" data-gate="home_checkpoint">'
            '<span>확인 포인트</span> '
            f'<span class="impact-teaser" aria-hidden="true">{_ssr_esc(head)}<i>{_ssr_esc(rest)}</i></span>'
            f'<a class="impact-unlock" href="{href}" data-cta="home_checkpoint">'
            '10초 번호 인증으로 원문 확인 포인트 열기 →</a>'
            '</div>')


def _ssr_feed_item(post: dict, index: int, tier: str = p2.GUEST) -> str:
    pid = _ssr_esc(post.get("id"))
    lv = _ssr_importance(post)
    source = _ssr_esc(post.get("source_name") or "공식 원문")
    when = _ssr_mdhm(post.get("verified_at"))
    impact_html = _ssr_checkpoint(post, tier)
    return (
        f'<article class="feed-item{" is-s" if lv == "S" else ""}" data-importance="{lv}" '
        f'data-post-id="{pid}" style="--i:{index}">'
        f'<p class="feed-label">{_ssr_label_line(post)}</p>'
        f'<h3><button class="post-title-btn" type="button" data-open-post="{pid}">'
        f'{_ssr_esc(post.get("title"))}</button></h3>'
        f'<p class="feed-body">{_ssr_esc(_ssr_body(post, 2))}</p>'
        f'{impact_html}'
        f'<div class="feed-foot">'
        f'<span class="src-meta">출처 <b>{source}</b> <span class="dot" aria-hidden="true">·</span> '
        f'<time datetime="{_ssr_esc(post.get("verified_at"))}">{when} KST</time></span>'
        f'<span class="feed-foot-right"><span class="eng-badge" aria-hidden="true">{_ssr_esc(_ssr_engagement_badge(post))}</span>'
        f'<button class="card-share" type="button" data-share-post="{pid}" aria-label="이 속보 공유 링크 복사" title="공유 링크 복사">공유</button></span>'
        f'</div>'
        f'<div class="card-veil">'
        f'<span class="card-veil-hint">{source} · {when} KST 확인</span>'
        f'<button class="card-more" type="button" data-open-post="{pid}">더 보기</button>'
        f'</div>'
        f'</article>'
    )


def _ssr_featured(post: dict | None) -> str:
    if not post:
        return ("<p class=\"featured-label\" id=\"featuredMeta\">오늘의 한 장 · 확인 중</p>"
                "<h2 id=\"featuredTitle\">지금 가장 먼저 확인된 공식 원문을 불러오고 있습니다.</h2>"
                "<p class=\"featured-body\" id=\"featuredBody\">발표가 확인되는 즉시 3줄 요약과 시장 영향 한 줄로 정리해 드립니다.</p>"
                '<a class="btn btn-gold" id="featuredCta" href="signup.html?from=featured">내 종목 야간 S등급 비상벨 켜기 →</a>')
    meta = (f'오늘의 한 장 <span class="dot" aria-hidden="true">·</span> {_ssr_grade_tag(post)} '
            f'<span class="dot" aria-hidden="true">·</span> 출처 {_ssr_esc(post.get("source_name") or "공식 원문")} '
            f'<span class="dot" aria-hidden="true">·</span> {_ssr_mdhm(post.get("verified_at"))} KST')
    pid = _ssr_esc(post.get("id"))
    return (
        f'<p class="featured-label" id="featuredMeta">{meta}</p>'
        f'<h2 id="featuredTitle" data-open-post="{pid}" role="button" tabindex="0" '
        f'title="3초 요약 · 순서도 · 시장 영향 보기">{_ssr_esc(post.get("title"))}</h2>'
        f'<p class="featured-body" id="featuredBody">{_ssr_esc(_ssr_body(post, 3))}</p>'
        '<a class="btn btn-gold" id="featuredCta" href="signup.html?from=featured">내 종목 야간 S등급 비상벨 켜기 →</a>'
    )


def _ssr_story_card(post: dict, active: bool = False) -> str:
    pid = _ssr_esc(post.get("id"))
    hidden = "" if active else " hidden"
    return (
        f'<article class="story-card{" is-active" if active else ""}"{hidden} '
        f'data-importance="{_ssr_importance(post)}" data-post-id="{pid}">'
        f'<p class="story-label">{_ssr_label_line(post)}</p>'
        f'<h3><button class="post-title-btn" type="button" data-open-post="{pid}">'
        f'{_ssr_esc(post.get("title"))}</button></h3>'
        f'<p class="story-excerpt">{_ssr_esc(_ssr_body(post, 2))}</p>'
        f'<p class="story-time">출처 {_ssr_esc(post.get("source_name") or "공식 원문")} '
        f'<span class="dot" aria-hidden="true">·</span> <time datetime="{_ssr_esc(post.get("verified_at"))}">'
        f'{_ssr_mdhm(post.get("verified_at"))} KST</time></p>'
        f'<div class="card-veil">'
        f'<span class="card-veil-hint">{_ssr_esc(post.get("source_name") or "공식 원문")} · '
        f'{_ssr_mdhm(post.get("verified_at"))} KST 확인</span>'
        f'<button class="card-more" type="button" data-open-post="{pid}">더 보기</button>'
        f'</div>'
        f'</article>'
    )


def _ssr_ticker(ticker: dict) -> str:
    parts = ['<span class="ticker-live" aria-hidden="true"><span class="live-dot"></span>LIVE</span>']
    items = (ticker or {}).get("items") or []
    for item in items[:4]:
        key = _ssr_esc(item.get("key"))
        label = _ssr_esc(item.get("label"))
        display = _ssr_esc(item.get("display"))
        delta = ""
        value = item.get("delta")
        if isinstance(value, (int, float)) and item.get("key") != "kimchi_premium":
            cls = "up" if value > 0 else "down" if value < 0 else ""
            sign = "+" if value > 0 else ""
            delta = f' <em class="{cls}">{sign}{value:.2f}%</em>'
        fg_dot = ""
        fg_value = item.get("value")
        if item.get("key") == "fear_greed" and isinstance(fg_value, (int, float)):
            band = ("extreme-fear" if fg_value <= 25 else "fear" if fg_value < 45
                    else "neutral" if fg_value <= 55 else "greed" if fg_value < 75 else "extreme-greed")
            fg_dot = f'<i class="fg-dot {band}" aria-hidden="true"></i>'
        parts.append(f'<span class="tick" role="listitem" data-key="{key}"><b>{label}</b> {fg_dot}{display}{delta}</span>')
    note = ""
    if ticker:
        prefix = "지연 · " if ticker.get("stale") else ""
        stamp = ticker.get("generated_at") or ""
        note = prefix + (_ssr_mdhm(stamp) + " KST" if stamp else "")
    parts.append(f'<span class="ticker-note" role="listitem">{_ssr_esc(note)}</span>')
    return "".join(parts)


def _ssr_patch_pulse(html: str, ticker: dict) -> str:
    """공포탐욕 게이지·롱숏 비율·지표 바를 첫 응답에서 실제 값으로 칠한다(기본값 '—'/'불러오는 중' 제거)."""
    values = (ticker or {}).get("values") or {}
    items = {i.get("key"): i for i in ((ticker or {}).get("items") or []) if i.get("key")}

    def num(value):
        return value if isinstance(value, (int, float)) else None

    fng = num(values.get("fear_greed"))
    long_pct = num(values.get("long_pct"))
    kimp = num(values.get("kimchi_premium"))

    if fng is not None:
        v = max(0.0, min(100.0, float(fng)))
        band = ("극단적 공포" if v <= 24 else "공포" if v <= 44 else "중립" if v <= 55
                else "탐욕" if v <= 75 else "극단적 탐욕")
        display = str((items.get("fear_greed") or {}).get("display") or "")
        if "·" in display:
            band = display.split("·")[-1].strip() or band
        html = html.replace('id="fgValue">—<', f'id="fgValue">{int(round(v))}<')
        html = html.replace('id="fgBand">공포탐욕지수<', f'id="fgBand">{band}<')
        html = html.replace('id="fgArc" d="M12 62 A48 48 0 0 1 108 62" pathLength="100" stroke-dasharray="0 100"',
                            f'id="fgArc" d="M12 62 A48 48 0 0 1 108 62" pathLength="100" stroke-dasharray="{v:.1f} 100"')
        html = html.replace('<g class="fg-needle-group" id="fgNeedleGroup">',
                            f'<g class="fg-needle-group" id="fgNeedleGroup" transform="rotate({-90 + v * 1.8:.1f} 60 62)">')
        html = html.replace('<section class="market-pulse" id="marketPulse" aria-label="공포탐욕지수와 롱숏 비율">',
                            '<section class="market-pulse" id="marketPulse" data-ready="1" aria-label="공포탐욕지수와 롱숏 비율">')
        band_cls = ("extreme-fear" if v <= 24 else "fear" if v <= 44 else "neutral"
                    if v <= 55 else "greed" if v <= 75 else "extreme-greed")
        html = html.replace('<div class="pulse-gauge-wrap">',
                            f'<div class="pulse-gauge-wrap" data-band="{band_cls}">', 1)

    if long_pct is not None:
        lp = max(0.0, min(100.0, float(long_pct)))
        sp = 100 - lp
        html = html.replace('id="longPct">—<', f'id="longPct">{lp:.1f}%<')
        html = html.replace('id="shortPct">—<', f'id="shortPct">{sp:.1f}%<')
        html = html.replace('<span class="ratio-long" id="ratioLong"></span>',
                            f'<span class="ratio-long" id="ratioLong" style="width:{lp:.1f}%"></span>')
        html = html.replace('<span class="ratio-short" id="ratioShort"></span>',
                            f'<span class="ratio-short" id="ratioShort" style="width:{sp:.1f}%"></span>')
        ls = items.get("long_short") or {}
        bits = ["롱/숏 계정 비율"]
        source = re.sub(r"\s*계정 비율$", "", str(ls.get("source") or ""))
        if source:
            bits.append(source)
        if ls.get("as_of"):
            bits.append(f"{_ssr_mdhm(ls['as_of'])} KST")
        if (ticker or {}).get("stale"):
            bits.append("지연")
        html = html.replace('id="ratioNote">롱/숏 계정 비율 · 불러오는 중<',
                            f'id="ratioNote">{" · ".join(bits)}<')

    now_bits = []
    if kimp is not None:
        now_bits.append(f"김프 {'+' if kimp > 0 else ''}{kimp:.2f}%")
    if fng is not None:
        now_bits.append(f"공포탐욕 {int(round(fng))}")
    if long_pct is not None:
        now_bits.append(f"롱 {long_pct:.1f}%")
    if now_bits:
        html = html.replace('id="alertBarNow">김프 · 공포탐욕 · 롱 비율 현재 수치<',
                            f'id="alertBarNow">지금 {" · ".join(now_bits)}<')

    # 파생지표 3칸(김프·펀딩비·미결제약정)도 첫 HTML 에 실제 값으로 칠한다(3회차 B-08).
    # 위 LIVE 바에 이미 있는 값을 아래 칸에서 '—/불러오는 중'으로 보이게 두지 않는다.
    def stamp(item: dict) -> str:
        as_of = str((item or {}).get("as_of") or "")
        return (f" · {_ssr_mdhm(as_of)} KST" if as_of else "")

    cells = {
        # (지표 키, 기본 설명, 출처를 덧붙일지) — 김프는 기본 설명이 이미 계산식이라 출처를 겹치지 않는다.
        "derivKimp": ("kimchi_premium", "업비트 ÷ 해외 환산", False),
        "derivFunding": ("funding_rate", "8시간 정산", True),
        "derivOi": ("open_interest", "BTC 수량", True),
    }
    for cell_id, (key, base, with_source) in cells.items():
        item = items.get(key) or {}
        display = str(item.get("display") or "").strip()
        if not display:
            continue
        html = html.replace(f'id="{cell_id}">—<', f'id="{cell_id}">{_ssr_esc(display)}<')
        source = str(item.get("source") or "").strip() if with_source else ""
        bits = [base] + ([source] if source else [])
        meta = " · ".join(bits) + stamp(item)
        if (ticker or {}).get("stale"):
            meta += " · 지연"
        html = html.replace(f'id="{cell_id}Meta">{_ssr_esc(base)} · 불러오는 중<',
                            f'id="{cell_id}Meta">{_ssr_esc(meta)}<')
    return html


def _ssr_count_line(stats: dict) -> str:
    today = (stats or {}).get("today") or {}
    recent = (stats or {}).get("recent") or {}
    if int(today.get("count") or 0) > 0:
        return f'오늘 확인 <strong>{int(today["count"])}</strong>건'
    if int(recent.get("count") or 0) > 0:
        date = _ssr_mdhm(str(recent.get("date") or "") + "T00:00:00+09:00")[:5]
        return (f'오늘 확인 <strong>0</strong>건 <span class="recent-note">· 최근 확인 '
                f'{_ssr_esc(date)} {int(recent["count"])}건</span>')
    return "오늘 확인 <strong>0</strong>건"


def _ssr_event_grade(event: dict) -> str:
    lv = str(event.get("importance") or "A").upper()
    if lv not in config.IMPORTANCE_LEVELS:
        lv = "A"
    return f'<span class="grade-tag badge-imp badge-{lv.lower()}" title="{_ssr_esc(event.get("importance_label") or "")}">{lv}</span>'


def _dday_text(datetime_kst: str, now: datetime | None = None) -> str:
    """다음 일정 카운트다운 — 서버가 실제 남은 일·시·분·초를 채운다('D-02 10:08:31').

    첫 HTML 에 'D-00 00:00:00' 자리표시자가 남아 실제 일정과 무관한 0이 보이던 문제를 막는다.
    지난 일정은 '발표 완료' (자리표시자 대신 사실).
    """
    try:
        target = config.parse_kst(str(datetime_kst))
    except Exception:  # noqa: BLE001 — 형식이 낯설면 빈 문자열
        return ""
    now = now or config.now_kst()
    diff = int((target - now).total_seconds())
    if diff <= 0:
        return "발표 완료"
    days, rem = divmod(diff, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"D-{days:02d} {hours:02d}:{minutes:02d}:{seconds:02d}"


def _dday_row_text(datetime_kst: str, now: datetime | None = None) -> str:
    """일정 카드의 D-N — 화면 JS(tickCountdowns)와 같은 형식('D-2 · 10:08:31', 오늘은 시각만)."""
    try:
        target = config.parse_kst(str(datetime_kst))
    except Exception:  # noqa: BLE001
        return "D-—"
    now = now or config.now_kst()
    diff = int((target - now).total_seconds())
    if diff <= 0:
        return "발표 완료"
    days = (target.date() - now.date()).days
    rem = max(0, diff - days * 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    clock = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"D-{days} · {clock}" if days > 0 else clock


def _ssr_event_extras(event: dict) -> str:
    """일정 카드 아래 — 발표 전 확인할 3가지 + 발표 10분 전 알림 예약(PR #42).

    예약 버튼은 로그인 여부를 서버가 모르므로 버튼으로 두고, 클릭 때 JS 가 회원이면 예약을
    저장하고 비회원이면 data-signup 주소(가입 화면)로 보낸다.
    """
    checklist = [str(x).strip() for x in (event.get("checklist") or []) if str(x).strip()][:3]
    items = "".join(f"<li>{_ssr_esc(x)}</li>" for x in checklist)
    checklist_html = (f'<ol class="ev-list" aria-label="발표 전 확인할 3가지">{items}</ol>'
                      if items else "")
    watch = event.get("watch") or event.get("id") or ""
    signup = f"signup.html?watch={urllib.parse.quote(str(watch))}"
    eid = _ssr_esc(event.get("id"))
    eat = _ssr_esc(event.get("datetime_kst"))
    lead = config.EVENT_REMINDER_LEAD_MINUTES
    return (
        f'<div class="ev-extra">{checklist_html}'
        f'<button class="ev-alert ev-remind" type="button" data-remind-event="{eid}" '
        f'data-event-at="{eat}" data-signup="{_ssr_esc(signup)}">'
        f'발표 {lead}분 전 알림 예약</button></div>'
    )


def _ssr_calendar(calendar: dict) -> dict:
    events = [e for e in ((calendar or {}).get("events") or []) if e.get("datetime_kst")]
    events.sort(key=lambda e: str(e.get("datetime_kst")))
    now_dt = config.now_kst()
    now = config.iso_kst()
    upcoming = [e for e in events if str(e.get("datetime_kst")) > now][:6]
    rows = []
    for event in upcoming:
        watch = event.get("watch") or event.get("id") or ""
        note = (f'<span>{_ssr_esc(event.get("checkpoint"))}</span>' if event.get("checkpoint") else "<span></span>")
        rows.append(
            f'<li class="event" data-importance="{_ssr_esc(str(event.get("importance") or "A").upper())}" '
            f'data-event-id="{_ssr_esc(event.get("id"))}">'
            f'<div class="ev-row">'
            f'<span class="ev-cd"><span class="ev-pill" hidden></span>'
            f'<span class="dday" data-countdown="{_ssr_esc(event.get("datetime_kst"))}" '
            f'title="{_ssr_esc(event.get("datetime_kst"))} 발표">{_ssr_esc(_dday_row_text(str(event.get("datetime_kst")), now_dt))}</span></span>'
            f'<span class="ev-main"><b>{_ssr_esc(event.get("title"))}</b> '
            f'<em>{_ssr_esc(event.get("org"))} · {_ssr_esc(event.get("local_time") or "")}</em></span>'
            f'<span class="ev-when">{_ssr_mdhm(event.get("datetime_kst"))}</span>'
            f'{_ssr_event_grade(event)}'
            f'</div>'
            f'<p class="ev-check">{note}</p>'
            f'{_ssr_event_extras(event)}'
            f'</li>'
        )
    nxt = upcoming[0] if upcoming else None
    if nxt:
        check = ((f'<p class="next-check" id="cdCheck"><span id="cdCheckText">{_ssr_esc(nxt["checkpoint"])}</span></p>')
                 if nxt.get("checkpoint") else
                 '<p class="next-check" id="cdCheck" hidden><span id="cdCheckText"></span></p>')
        nxt_checklist = [str(x).strip() for x in (nxt.get("checklist") or []) if str(x).strip()][:3]
        nxt_list = "".join(f"<li>{_ssr_esc(x)}</li>" for x in nxt_checklist)
        nxt_signup = f"signup.html?watch={urllib.parse.quote(str(nxt.get('watch') or nxt.get('id') or ''))}"
        next_html = (
            f'<h3 class="next-title" id="cdTitle">{_ssr_esc(nxt.get("title"))}</h3>'
            f'<div class="next-row">'
            f'<p class="next-org" id="cdOrg">{_ssr_esc(" · ".join([x for x in (nxt.get("org"), nxt.get("local_time")) if x]))}</p>'
            f'<p class="next-clock" id="cdClock">{_ssr_esc(_dday_text(str(nxt.get("datetime_kst")), now_dt))}</p>'
            f'</div>'
            f'{check}'
            f'<ol class="ev-list next-list" id="cdList" aria-label="발표 전 확인할 3가지">{nxt_list}</ol>'
            f'<button class="ev-alert ev-remind next-remind" id="cdRemind" type="button" '
            f'data-remind-event="{_ssr_esc(nxt.get("id"))}" data-event-at="{_ssr_esc(nxt.get("datetime_kst"))}" '
            f'data-signup="{_ssr_esc(nxt_signup)}">발표 {config.EVENT_REMINDER_LEAD_MINUTES}분 전 알림 예약</button>'
            f'<p class="next-sub"><span id="cdNote">{_ssr_esc(nxt.get("note") or "공식 일정 원문에서 확인한 시각입니다.")}</span> '
            f'<a id="cdLink" href="{_ssr_esc(nxt.get("source_url") or "#")}" target="_blank" rel="noopener">공식 일정 ↗</a></p>'
        )
    else:
        next_html = (
            '<h3 class="next-title" id="cdTitle">등록된 공식 일정이 없습니다</h3>'
            '<div class="next-row"><p class="next-org" id="cdOrg">일정이 등록되면 알려드립니다</p>'
            '<p class="next-clock" id="cdClock"></p></div>'
            '<p class="next-check" id="cdCheck" hidden><span id="cdCheckText"></span></p>'
            '<ol class="ev-list next-list" id="cdList" aria-label="발표 전 확인할 3가지"></ol>'
            '<p class="next-sub"><span id="cdNote">공식 일정 원문에서 확인한 시각입니다.</span> '
            '<a id="cdLink" href="#" rel="noopener">공식 일정 ↗</a></p>'
        )
    events_html = "".join(rows) if rows else '<li class="event-empty">예정된 공식 일정이 없습니다.</li>'
    return {"next": next_html, "events": events_html}


def _ics_escape(text: object) -> str:
    """ICS 텍스트 이스케이프 (RFC 5545) — 역슬래시·세미콜론·쉼표·줄바꿈."""
    raw = str(text if text is not None else "")
    raw = raw.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return raw.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def _ics_fold(line: str) -> str:
    """75바이트를 넘는 줄은 다음 줄 첫 칸을 공백으로 접는다(RFC 5545 · 한글 UTF-8 대응).

    `\\n` 처럼 역슬래시로 시작하는 두 글자 이스케이프는 중간에서 끊지 않는다.
    """
    if len(line.encode("utf-8")) <= 73:
        return line
    tokens: list[str] = []
    i = 0
    while i < len(line):
        if line[i] == "\\" and i + 1 < len(line):
            tokens.append(line[i:i + 2])
            i += 2
        else:
            tokens.append(line[i])
            i += 1
    out: list[str] = []
    chunk = ""
    for token in tokens:
        if chunk and len((chunk + token).encode("utf-8")) > 73:
            out.append(chunk)
            chunk = " " + token
        else:
            chunk += token
    out.append(chunk)
    return "\r\n".join(out)


def _ics_dt(value: str) -> str:
    """ISO 시각 → UTC 'YYYYMMDDTHHMMSSZ'. 깨진 값은 빈 문자열."""
    try:
        return config.parse_kst(value).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    except Exception:  # noqa: BLE001
        return ""


def build_calendar_ics(calendar: dict | None = None) -> str:
    """공식 일정을 캘린더 앱 구독용 ICS(text/calendar)로 만든다 (PR #42).

    · 발표 시각은 KST 원문 시각을 UTC 로 바꿔 넣는다(캘린더 앱이 현지 시각으로 보여 준다).
    · 각 일정에 '발표 10분 전'VALARM 을 붙인다.
    · 원문 링크·확인 문구를 DESCRIPTION 에 그대로 넣는다(추측·해석 문구 없음).
    """
    cal = calendar if isinstance(calendar, dict) else config.load_calendar()
    now_stamp = config.now_kst().astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ClareDEX//Official Calendar KR//KO",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:클레어덱스 공식 일정 (KST)",
        "X-WR-TIMEZONE:Asia/Seoul",
        _ics_fold("X-WR-CALDESC:" + _ics_escape(
            "연준·BLS·BEA·한국은행 공식 일정만 담았습니다. 발표 시각은 기관 원문 기준이며 "
            "사정에 따라 바뀔 수 있습니다. 투자 권유가 아닙니다.")),
    ]
    for event in (cal.get("events") or []):
        start = _ics_dt(str(event.get("datetime_kst") or ""))
        if not start:
            continue
        try:
            end_dt = config.parse_kst(str(event.get("datetime_kst"))).astimezone(timezone.utc)
            end = (end_dt.replace(second=0) + timedelta(minutes=30)).strftime("%Y%m%dT%H%M%SZ")
        except Exception:  # noqa: BLE001
            end = start
        desc_bits = [str(event.get("note") or "").strip()]
        if event.get("checkpoint"):
            desc_bits.append("확인 포인트: " + str(event["checkpoint"]))
        checklist = [str(x).strip() for x in (event.get("checklist") or []) if str(x).strip()]
        if checklist:
            desc_bits.append("발표 전 확인할 3가지: " + " / ".join(f"{i + 1}) {x}" for i, x in enumerate(checklist[:3])))
        if event.get("source_url"):
            desc_bits.append("공식 원문: " + str(event["source_url"]))
        desc_bits.append("확인 " + config.iso_kst()[:16].replace("T", " ") + " KST · 확인 시각은 구독 시점 기준")
        lines += [
            "BEGIN:VEVENT",
            _ics_fold("UID:" + _ics_escape(str(event.get("id") or start) + "@claredex.com")),
            "DTSTAMP:" + now_stamp,
            "DTSTART:" + start,
            "DTEND:" + end,
            _ics_fold("SUMMARY:" + _ics_escape(str(event.get("title") or "공식 일정"))),
            _ics_fold("DESCRIPTION:" + _ics_escape("\n".join(x for x in desc_bits if x))),
            _ics_fold("LOCATION:" + _ics_escape(str(event.get("org") or ""))),
        ]
        if event.get("source_url"):
            lines.append(_ics_fold("URL:" + _ics_escape(str(event["source_url"]))))
        lines += [
            "STATUS:CONFIRMED",
            "TRANSP:OPAQUE",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            _ics_fold("DESCRIPTION:" + _ics_escape("10분 뒤 발표: " + str(event.get("title") or "공식 일정"))),
            "TRIGGER:-PT10M",
            "END:VALARM",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _ssr_is_recent(iso: str | None, hours: int) -> bool:
    """주어진 ISO 시각이 지금으로부터 hours 시간 안인가(파싱 실패는 오래된 것으로 본다)."""
    try:
        moment = datetime.fromisoformat(str(iso or ""))
    except ValueError:
        return False
    return (config.now_kst() - moment) <= timedelta(hours=hours)


def _ssr_hero_proof(posts: list[dict]) -> str:
    """첫 화면 히어로의 '오늘 실제 속보 1건' 증거 카드 (PR #42).

    오늘(KST) 확인된 글이 있으면 그 글의 제목·3초 결론 첫 줄·출처·확인 시각을 그대로 넣는다.
    없으면 [예시] 배지를 달고 예시임을 명시한다 — 실제 속보처럼 보이게 두지 않는다.
    """
    today = config.now_kst().date().isoformat()
    todays = [p for p in posts if str(p.get("verified_at") or "")[:10] == today]
    if todays:
        post = next((p for p in todays if _ssr_importance(p) == "S"), todays[0])
        pid = _ssr_esc(post.get("id"))
        source = _ssr_esc(post.get("source_name") or "공식 원문")
        when = _ssr_mdhm(post.get("verified_at"))
        return (
            '<p class="hero-proof-top"><span class="hero-proof-live">'
            '<span class="live-dot" aria-hidden="true"></span>오늘 확인된 속보</span>'
            f'<span class="hero-proof-count">오늘 {len(todays)}건</span></p>'
            f'<h2 class="hero-proof-title">{_ssr_esc(post.get("title"))}</h2>'
            f'<p class="hero-proof-body">{_ssr_esc(_ssr_body(post, 1))}</p>'
            f'<p class="hero-proof-foot"><span>{_ssr_grade_tag(post)} {source}'
            f' <span class="dot" aria-hidden="true">·</span> {when} KST</span>'
            f'<a href="#post-{pid}" data-open-post="{pid}">3초 결론 보기 →</a></p>'
        )
    return (
        '<p class="hero-proof-top"><span class="hero-proof-live">'
        '<span class="live-dot" aria-hidden="true"></span>오늘 확인된 속보</span>'
        '<span class="aha-sample" id="heroProofSample">[예시]</span></p>'
        '<h2 class="hero-proof-title">[예시] 오늘 확인된 속보가 이 자리에 표시됩니다</h2>'
        '<p class="hero-proof-body">원문 출처와 확인 시각(KST)이 확인된 글만 올립니다. '
        '지금은 오늘 확인된 글이 없어 예시로 보여 드립니다.</p>'
        '<p class="hero-proof-foot"><span>출처·확인 시각은 원문 확인 후 표시</span>'
        '<a href="#breaking">최신 속보 보기 →</a></p>'
    )


def _market_value(preload: dict, key: str) -> float | None:
    """프리로드 시세에서 숫자 하나 — 없으면 None(임의 값으로 채우지 않는다)."""
    values = (preload.get("ticker") or {}).get("values") or {}
    raw = values.get(key)
    if isinstance(raw, (int, float)):
        return float(raw)
    for item in (preload.get("ticker") or {}).get("items") or []:
        if item.get("key") == key and isinstance(item.get("value"), (int, float)):
            return float(item["value"])
    return None


def _current_fng(preload: dict) -> float | None:
    return _market_value(preload, "fear_greed")


def _current_kimp(preload: dict) -> float | None:
    return _market_value(preload, "kimchi_premium")


def render_home_html(source: str, preload: dict, insight: dict | None = None,
                     kimp: float | None = None, taste_cases: list[dict] | None = None) -> str:
    """public/index.html 을 첫 데이터로 채워 돌려준다 (블록은 <!--ssr:name--> … <!--/ssr:name-->)."""
    posts = preload.get("posts") or []
    counts = seo_hub.window_counts()
    stats = preload.get("stats") or {}
    ticker = preload.get("ticker") or {}
    calendar = preload.get("calendar") or {}
    featured = None
    for post in posts:
        if _ssr_importance(post) == "S" and _ssr_is_recent(post.get("verified_at"), 72):
            featured = post
            break
    featured = featured or (posts[0] if posts else None)
    slides = [p for p in posts if p is not featured]
    slides = ([p for p in slides if _ssr_importance(p) == "S"] + slides)[:3]
    cal = _ssr_calendar(calendar)
    editorial = preload.get("editorial") or {}
    hero = editorial.get("hero") or {}
    today = editorial.get("today") or {}
    featured_html = (_ssr_featured_editorial(today) if today.get("enabled") and today.get("title")
                     else _ssr_featured(featured))
    blocks = {
        "seo-snippet": seo_hub.snippet_html("home", counts),
        "ticker": _ssr_ticker(ticker),
        "hero-main": _ssr_hero_main(hero.get("main") or HERO_DEFAULT_MAIN),
        "hero-sub": _ssr_esc(hero.get("sub") or HERO_DEFAULT_SUB),
        "hero-proof": _ssr_hero_proof(posts),
        "featured": featured_html,
        "carousel": "".join(_ssr_story_card(p, active=(i == 0)) for i, p in enumerate(slides))
                    or ('<article class="story-card"><p class="story-label">확인 중</p>'
                        '<h3>주요 속보를 이어서 불러옵니다.</h3>'
                        '<p class="story-excerpt">새 공식 원문이 확인되는 즉시 이 자리에 표시됩니다.</p>'
                        '<p class="story-time">—</p></article>'),
        "carousel-dots": "".join(
            f'<button type="button" class="dot-btn{" is-active" if i == 0 else ""}" role="tab" '
            f'aria-selected="{"true" if i == 0 else "false"}" aria-label="{i + 1}번째 주요 속보" data-index="{i}"></button>'
            for i in range(len(slides))
        ),
        "feed": ("".join(_ssr_feed_item(p, i, str(preload.get("tier") or p2.GUEST)) for i, p in enumerate(posts[:FEED_PAGE]))
                 + (_ssr_feed_more(len(posts) - FEED_PAGE) if len(posts) > FEED_PAGE else ""))
                or '<div class="feed-empty">조건에 맞는 속보가 없습니다. 다른 필터를 골라 보세요.</div>',
        "count": _ssr_count_line(stats),
        "plaza": "" if config.ONE_WAY_MODE else _ssr_plaza(
            preload.get("plaza") or {}, str(preload.get("tier") or p2.GUEST)),
        "calendar-next": cal["next"],
        "calendar-list": cal["events"],
        "position-count": _ssr_position_count(preload),
        "deriv-insight": _ssr_deriv_insight(
            str(preload.get("tier") or p2.GUEST),
            history_insights.market_insight_summary(insight, _current_fng(preload)),
            insight, kimp),
        "taste": _ssr_taste_card(str(preload.get("tier") or p2.GUEST),
                                 taste_reference_post(posts), taste_cases or []),
        "preload": ("<script>window.__CLAREDEX_PRELOAD__ = "
                    + _js_json(preload) + ";</script>"),
    }

    def swap(match: re.Match) -> str:
        name = match.group("name")
        if name in blocks:
            return blocks[name]
        return match.group(0)

    return _ssr_patch_pulse(_SSR_BLOCK_RE.sub(swap, source), ticker)


def _js_json(payload: object) -> str:
    """<script> 안에 넣을 수 있는 JSON (</script> 로 닫히지 않게 < 를 이스케이프)."""
    return (json.dumps(payload, ensure_ascii=False)
            .replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))



def build_overview() -> dict:
    """관리자 대시보드 1화면 데이터 (KPI · 추이 · 분포 · 최근 활동 · 수집기)."""
    today = config.now_kst().date().isoformat()
    with db.session() as conn:
        users = db.user_stats(conn, 14)
        posts = db.post_stats(conn)
        cats = db.category_counts(conn)
        sources = db.source_counts(conn, 8)
        recent_users = [_admin_user_json(u) for u in db.recent_users(conn, 5)]
        recent_posts = db.list_posts(conn, limit=5, include_hidden=True)
        drafts_total = db.count_drafts(conn)
        drafts_today = db.count_drafts(conn, since_day=today)
        providers = db.provider_counts(conn)
        posts_today = db.count_posts_since(conn, today)
        comments_total = db.count_comments(conn)
        comments_today = db.count_comments(conn, since_day=today)
        # 봇을 제외한 오늘의 사람 방문 — 대시보드 KPI 카드와 '방문자 · 유입경로' 탭이 같은 값을 본다.
        visitors = db.visitor_today_summary(conn, today)
        leads = db.lead_counts(conn)
    state = collector_state()
    last = state.get("last") or {}
    categories = [
        {"key": c["key"], "count": c["count"],
         "label": config.CATEGORIES.get(c["key"], {}).get("label", c["key"]),
         "color": config.CATEGORIES.get(c["key"], {}).get("color", "#6b6b6b")}
        for c in cats
    ]
    return {
        "ok": True,
        "generated_at": config.iso_kst(),
        "kpis": {
            "users_total": users["total"],
            "users_today": users["today"],
            "users_7d": users["last7"],
            "users_30d": users["last30"],
            "posts_total": posts["total"],
            "posts_published": posts["published"],
            "posts_hidden": posts["hidden"],
            "posts_draft": posts.get("draft", 0),
            "posts_low_quality": posts.get("low_quality", 0),
            "posts_today": posts_today,
            "drafts_total": drafts_total,
            "drafts_today": drafts_today,
            "comments_total": comments_total,
            "comments_today": comments_today,
            "visitors_today": visitors["visitors"],
            "pageviews_today": visitors["pageviews"],
            "bots_blocked_today": visitors["bots_blocked"],
            "visitor_signup_rate": visitors["signup_rate"],
            "collector": {
                "running": bool(state.get("running")),
                "last_run_at": last.get("last_run_at"),
                "ok": last.get("ok"),
                "new_posts": last.get("new_posts"),
                "duration_s": last.get("duration_s"),
                "trigger": last.get("trigger"),
                "latest_post_at": state.get("latest_post_at"),
            },
        },
        "trend": users["series"],
        "visitors": visitors,
        "leads": leads,
        "categories": categories,
        "sources": sources,
        "providers": providers,
        "recent_users": recent_users,  # 허용 목록 항목만(해시·토큰 제외)
        "recent_posts": [_admin_post_json(p) for p in recent_posts],
        "collector": {k: v for k, v in state.items() if k != "ok"},
    }


# ---------------------------------------------------------------- 글 품질 · 운영 경고 (PR #37)
def build_quality_report(days: int = 7) -> dict:
    """운영자 화면 상단의 자동 경고 배지 — 템플릿 반복·초안 보류·국내주식 0건·수집 지연·프리로드."""
    day = config.now_kst().date()
    since = (day - timedelta(days=days - 1)).isoformat()
    with db.session() as conn:
        posts = db.list_posts(conn, limit=300, include_hidden=True)
        stats = db.post_stats(conn)
        confirm = db.confirmation_stats(conn)
        kr_stock = int(conn.execute(
            "SELECT COUNT(*) FROM posts WHERE category = 'kr-stock' "
            "AND COALESCE(status,'published') = 'published' AND substr(verified_at,1,10) >= ?",
            (since,)).fetchone()[0])
    repeat_counts = content.sentence_repeat_counts(posts)
    template_posts = []
    drafts = []
    flagged = []
    for post in posts:
        flags = list(post.get("quality_flags") or [])
        if not flags:
            # 예전 글은 저장된 문장으로 그때그때 다시 본다(화면이 늘 같은 기준을 보게).
            flags = content.evaluate_quality(post, repeat_counts=repeat_counts)["flags"]
            post["quality_flags"] = flags
        if "template_boilerplate" in flags or "repeated_sentence" in flags:
            template_posts.append(post)
        if (post.get("status") or "published") == "draft":
            drafts.append(post)
        score = post.get("quality_score")
        if score is None:
            score = content.evaluate_quality(post, repeat_counts=repeat_counts)["score"]
        if flags or int(score) < 80:
            flagged.append({"id": post["id"], "title": post["title"],
                            "status": post.get("status") or "published",
                            "score": int(score), "flags": flags,
                            "source_name": post.get("source_name"),
                            "verified_at": post.get("verified_at")})

    state = collector_state()
    last = state.get("last") or {}
    last_at = str(last.get("last_run_at") or "")
    delay_hours = None
    if last_at:
        try:
            delay_hours = round((config.now_kst() - config.parse_kst(last_at)).total_seconds() / 3600, 1)
        except Exception:  # noqa: BLE001
            delay_hours = None

    published_count = len([p for p in posts if (p.get("status") or "published") == "published"])
    preload_ok = published_count > 0 and int(confirm.get("total") or 0) > 0
    warnings = [
        {"key": "template", "label": "템플릿 문장 반복",
         "count": len(template_posts), "severity": "warn" if template_posts else "ok",
         "detail": f"최근 {len(posts)}건 중 {len(template_posts)}건에 반복 문장",
         "target": "posts"},
        {"key": "drafts", "label": "원문 미확인 · 초안 보류",
         "count": len(drafts), "severity": "warn" if drafts else "ok",
         "detail": "원문에서 사건·수치를 못 읽어 자동 발행을 멈춘 글",
         "target": "posts"},
        {"key": "kr_stock", "label": "국내주식 글",
         "count": kr_stock, "severity": "bad" if kr_stock == 0 else "ok",
         "detail": f"최근 {days}일 공개 국내주식 글 {kr_stock}건"
                   + (" · DART 연동 대기" if kr_stock == 0 else ""),
         "target": "posts"},
        {"key": "collector", "label": "수집 지연",
         "count": delay_hours if delay_hours is not None else -1,
         "severity": ("bad" if (delay_hours is None or delay_hours > 24)
                      else "warn" if delay_hours > 6 else "ok"),
         "detail": (f"최근 수집 {last_at[:16].replace('T', ' ')} KST · {delay_hours}시간 전"
                    if last_at else "수집 실행 기록이 없습니다"),
         "target": "system"},
        {"key": "preload", "label": "첫 화면 프리로드",
         "count": published_count, "severity": "ok" if preload_ok else "bad",
         "detail": (f"공개 글 {published_count}건 · 누적 확인 {confirm.get('total')}건을 첫 HTML 에 싣습니다"
                    if preload_ok else "첫 화면에 실을 공개 글이 없습니다"),
         "target": "posts"},
    ]
    flagged.sort(key=lambda item: (item["score"], item["id"]))
    return {
        "ok": True,
        "generated_at": config.iso_kst(),
        "days": days,
        "warnings": warnings,
        "stats": {**stats, "kr_stock": kr_stock, "preload_ok": preload_ok,
                  "last_collect_at": last_at or None, "collect_delay_hours": delay_hours},
        "drafts": [{"id": p["id"], "title": p["title"], "score": p.get("quality_score"),
                    "flags": p.get("quality_flags") or [], "verified_at": p.get("verified_at")}
                   for p in drafts[:12]],
        "flagged": flagged[:8],
    }


# ---------------------------------------------------------------- SEO (sitemap · robots)
def _sitemap_base(base: str | None = None) -> str:
    return (base or config.PUBLIC_BASE_URL or "").rstrip("/")


def build_sitemap(base: str | None = None, limit: int = 2000) -> str:
    """GET /sitemap.xml — 메인·가입·브리핑·공개 글 전체의 고유 주소(/p/<id>) 사이트맵.

    공개(published) 글만 넣는다. 숨김 처리한 글은 DB 계층에서 빠진다.
    해시 주소(/#post-ID)는 넣지 않는다 — 검색엔진에는 글마다 하나의 정규 주소만 알린다.
    글마다 og:image(공유 카드)를 image:loc 으로 함께 알려 이미지 검색·미리보기 노출을 돕는다.
    """
    origin = _sitemap_base(base)
    today = config.iso_kst()[:10]
    entries: list[tuple[str, str, str, str, str]] = [
        ("/", today, "1.0", "daily", ""),
        ("/signup.html", today, "0.8", "weekly", ""),
        ("/calculator.html", today, "0.7", "monthly", ""),
        ("/chart", today, "0.7", "daily", ""),
        ("/briefing", today, "0.8", "daily", ""),
    ]
    # v96 — 공시 유형별 검색 허브 6종(rights·contract·buyback·earnings·control·risk).
    #   구조화 데이터(FAQPage·CollectionPage)가 붙은 SSR 페이지라 크롤링을 바로 받게 한다.
    entries.extend(seo_hub.sitemap_entries(today))
    try:
        with db.session() as conn:
            posts = db.list_posts(conn, limit=limit)
    except Exception:  # noqa: BLE001 — DB 가 없어도 기본 항목은 내보낸다
        posts = []
    seen: set[str] = set()
    for post in posts:
        post_id = post.get("id")
        loc = content.permalink_path(post)
        if post_id in (None, "") or not loc or loc in seen:
            continue
        seen.add(loc)
        lastmod = str(post.get("verified_at") or post.get("published_at") or today)[:10]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", lastmod):
            lastmod = today
        image = str(post.get("image_path") or "")
        entries.append((loc, lastmod, "0.6", "monthly", image if image.startswith("/") else ""))

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
        ' xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">',
    ]
    for path, lastmod, priority, freq, image in entries:
        lines.extend([
            "  <url>",
            f"    <loc>{xml_escape(origin + path)}</loc>",
            f"    <lastmod>{lastmod}</lastmod>",
            f"    <changefreq>{freq}</changefreq>",
            f"    <priority>{priority}</priority>",
        ])
        if image:
            lines.extend([
                "    <image:image>",
                f"      <image:loc>{xml_escape(origin + image)}</image:loc>",
                "    </image:image>",
            ])
        lines.append("  </url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def build_robots(base: str | None = None) -> str:
    """GET /robots.txt — 일반 페이지는 열고, 운영자 콘솔(/admin/)·API(/api/)는 닫는다."""
    origin = _sitemap_base(base)
    return "\n".join([
        "User-agent: *",
        "Allow: /",
        # v96 공시 유형별 허브 — 검색 유입 전용 페이지라 크롤러에 열어 둔다.
        "Allow: /disclosure/",
        "Disallow: /admin/",
        "Disallow: /api/",
        "",
        f"Sitemap: {origin}/sitemap.xml",
        "",
    ])


# ---------------------------------------------------------------- 글 단위 고유 주소 (PR #41)
# GET /p/<id> · GET /p/<id>-<slug> — 검색·공유가 해시(#post-<id>)에 묶이지 않게 하는 서버 렌더링 페이지.
# canonical 은 언제나 /p/<id> 이고, 슬러그가 붙은 주소도 같은 글을 연다.
POST_ROUTE_RE = re.compile(r"^/p/(\d+)(?:-[^/]*)?/?$")
POST_PAGE_TEMPLATE = "post.html"
POST_COMPLIANCE = (" · ".join(config.LEGAL_NOTICES) + " " + config.DISCLAIMER
                   + " 이 글의 수치와 인용은 아래 원문 출처에서 확인한 내용만 사용했습니다.")


def post_route_id(route: str) -> int | None:
    """`/p/123` · `/p/123-제목` → 123. 아니면 None (SQLite 범위 밖 정수도 None → 404)."""
    match = POST_ROUTE_RE.match(str(route or ""))
    if not match:
        return None
    value = int(match.group(1))
    return value if 0 < value <= SQLITE_INT_MAX else None


def load_public_post(post_id: int) -> dict | None:
    """공개(published) 글만 돌려준다 — 없거나 비공개·초안이면 None(404)."""
    try:
        post_id = int(post_id)
    except (TypeError, ValueError, OverflowError):
        return None
    if post_id <= 0 or post_id > SQLITE_INT_MAX:
        return None
    with db.session() as conn:
        post = db.get_post(conn, post_id)
        if not post or (post.get("status") or "published") != "published":
            return None
        counts = db.engagement_counts(conn, [post_id])
        recap = db.list_recap_snapshots(conn, [str(post.get("event_id"))]).get(str(post.get("event_id")), []) \
            if post.get("event_id") else []
    post.update(_public_engagement_counts(
        counts.get(post_id, {"reaction_count": 0, "comment_count": 0})))
    post["recap"] = recap
    return post


# ============================================ v90 가입 화면 '체험 먼저' 카드
# 광고로 들어온 방문자에게 번호를 받기 전에 실제 가치 1건을 그대로 보여 준다.
#   · 최신 공개 글의 제목·3초 결론·핵심 숫자 2개(DB 카드 값 그대로)
#   · 같은 유형 과거 사례 1건의 발표일 종가 대비 1일·3일(실제 일봉 · history_insights 캐시)
#   · 오늘 확인한 공식 원문 건수
# 원칙: 값을 모르면 그 줄을 비운다(숫자를 지어내지 않는다). 외부 시세 호출은
#       history_insights 의 30분 캐시를 그대로 쓰고, 이 응답도 10분 캐시한다.
SIGNUP_PROOF_TTL_SECONDS = 600
_signup_proof_cache: dict = {"at": 0.0, "payload": None}


# v94 — 가입 화면 체험 카드는 '대표성'으로 고른다(최신순 하나를 그대로 쓰지 않는다).
#   마이너 알트코인 입출금 공지가 맨 위에 오면 주식 투자자 유입과 결이 맞지 않는다(2026-12-14).
PROOF_MAJOR_ASSETS = ("삼성전자", "005930", "sk하이닉스", "하이닉스", "000660",
                      "비트코인", "btc", "bitcoin", "이더리움", "eth", "ethereum",
                      "엔비디아", "nvidia", "nvda", "테슬라", "tesla", "tsla",
                      "코스피", "kospi", "코스닥", "kosdaq", "나스닥", "nasdaq",
                      "s&p", "s&p500", "다우", "환율", "원달러", "달러", "금리", "fomc", "cpi",
                      "애플", "aapl", "마이크로소프트", "msft", "구글", "알파벳", "메타 플랫폼")
PROOF_MINOR_COIN_WORDS = ("입출금", "입금 중지", "출금 중지", "거래지원", "상장폐지", "유의종목",
                          "유통량", "에어드랍")


def _signup_proof_card(post: dict) -> dict:
    card = post.get("card")
    if isinstance(card, str):
        try:
            card = json.loads(card)
        except Exception:  # noqa: BLE001
            card = None
    return card if isinstance(card, dict) else {}


def _signup_proof_has_numbers(post: dict) -> bool:
    raw = _signup_proof_card(post).get("numbers")
    if isinstance(raw, dict):
        raw = raw.get("items") or []
    return isinstance(raw, list) and any(isinstance(n, dict) and (n.get("display") or n.get("actual")) for n in raw)


def _signup_proof_score(post: dict, index: int) -> float:
    """체험 카드 우선순위 — 국내 대표 공시·주요 자산·높은 등급·숫자가 있는 글을 위로."""
    title = str(post.get("title") or "").lower()
    source = str(post.get("source_name") or "").lower()
    hay = " ".join([title, source, str(post.get("tags") or "").lower(),
                    str(post.get("affected_assets") or "").lower()])
    score = 42.0 - index * 0.6  # 최신 글에 가점, 오래될수록 감점
    if _signup_proof_has_numbers(post):
        score += 30
    if "dart" in hay or "금감원" in hay or "전자공시" in hay:
        score += 34
    level = str(post.get("importance") or "").strip().upper()
    if level == "S":
        score += 26
    elif level == "A":
        score += 10
    if any(word in hay for word in PROOF_MAJOR_ASSETS):
        score += 36
    if any(word in hay for word in PROOF_MINOR_COIN_WORDS):
        score -= 60  # 마이너 알트 입출금·유의종목 공지는 후순위
    return score


def _signup_proof_post(conn) -> dict | None:
    """가입 화면에 보여 줄 글 — 최근 60건을 대표성 점수로 정렬해 한 건을 고른다(v94).

    같은 점수면 최신 글이 이긴다(목록이 최신순이므로 앞선 항목).
    """
    posts = db.list_posts(conn, limit=60)
    if not posts:
        return None
    best = None
    best_score = None
    for index, post in enumerate(posts):
        score = _signup_proof_score(post, index)
        if best_score is None or score > best_score:
            best, best_score = post, score
    return best or posts[0]


def signup_proof_payload(now: float | None = None) -> dict:
    """GET /api/signup-proof — 가입 화면 체험 카드용 실제 데이터(10분 캐시)."""
    moment = time.time() if now is None else now
    cached = _signup_proof_cache.get("payload")
    if cached and (moment - float(_signup_proof_cache.get("at") or 0.0)) < SIGNUP_PROOF_TTL_SECONDS:
        return cached

    payload: dict = {
        "ok": True,
        "generated_at": config.iso_kst(),
        "post": None,
        "case": None,
        "today": 0,
        "note": "가입 전에 보여 드리는 실제 원문 1건 · 과거 사례는 발표일 종가 대비 실제 일봉입니다",
    }
    post: dict | None = None
    candidates: list = []
    try:
        with db.session() as conn:
            payload["today"] = int(db.confirmation_stats(conn).get("today") or 0)
            post = _signup_proof_post(conn)
            candidates = db.list_posts(conn, limit=300)
    except Exception as exc:  # noqa: BLE001 — 글 목록이 없어도 화면은 떠야 한다
        print(f"[가입 체험 카드] 글 조회 실패: {exc}")

    if post:
        card = post.get("card") if isinstance(post.get("card"), dict) else {}
        # 예전 카드는 numbers 가 게이팅 결과(dict: {"items": [...]})로 저장돼 있다 — 둘 다 받아 준다.
        raw_numbers = card.get("numbers")
        if isinstance(raw_numbers, dict):
            raw_numbers = raw_numbers.get("items") or []
        if not isinstance(raw_numbers, list):
            raw_numbers = []
        numbers = []
        for num in raw_numbers[:2]:
            if not isinstance(num, dict):
                continue
            display = p2._num_display(num)
            if not display:
                continue
            numbers.append({"label": str(num.get("label") or ""),
                            "display": display,
                            "compare": p2._compare_line(num) or str(num.get("derived") or "")})
        level = str(post.get("importance") or config.IMPORTANCE_DEFAULT).upper()
        payload["post"] = {
            "id": post.get("id"),
            "title": str(post.get("title") or ""),
            "conclusion": str(card.get("one_line") or post.get("conclusion") or ""),
            "numbers": numbers,
            "importance": level if level in config.IMPORTANCE_LEVELS else config.IMPORTANCE_DEFAULT,
            "source_name": str(post.get("source_name") or ""),
            "verified_at": str(post.get("verified_at") or ""),
            "url": f"/p/{post.get('id')}" if post.get("id") else "",
        }
        try:
            cases = history_insights.build_cases(post, candidates, limit=1)
        except Exception as exc:  # noqa: BLE001 — 시세를 못 받으면 과거 사례 줄만 비운다
            print(f"[가입 체험 카드] 과거 사례 계산 실패: {exc}")
            cases = []
        if cases:
            case = cases[0]
            payload["case"] = {
                "title": str(case.get("title") or ""),
                "date": str(case.get("date") or ""),
                "asset": str(case.get("asset") or ""),
                "d1": case.get("d1"),
                "d3": case.get("d3"),
                "series": str(case.get("series") or "발표일 종가"),
                "proxy": bool(case.get("proxy")),
            }

    _signup_proof_cache["at"] = moment
    _signup_proof_cache["payload"] = payload
    return payload


def _ago_label(minutes: float | None) -> str:
    """발표 → 게시 지연을 사람이 읽는 문장으로. 계산 불가면 숨기지 않고 '확인 불가'."""
    if minutes is None:
        return "원문 발표 시각 미확인"
    if minutes < 1:
        return "1분 이내"
    if minutes < 60:
        return f"{minutes:.0f}분"
    hours = minutes / 60
    if hours < 24:
        return f"{minutes:.0f}분 ({hours:.1f}시간)"
    return f"{minutes:.0f}분 ({hours / 24:.1f}일)"


def _kst_label(value: object, fallback: str = "확인 불가") -> str:
    text = str(value or "").strip()
    if not text:
        return fallback
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return fallback
    return config.fmt_kst(moment, "%Y-%m-%d %H:%M") + " KST"


def _text_short(text: object, limit: int = 160) -> str:
    """meta description 용 한 줄 — 공백 정리 + 짧게 자르기."""
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _card_num(value: object, unit: str | None = None) -> str:
    return card_schema.fmt_num(value if isinstance(value, (int, float)) else None, unit or "")


def _card_numbers_html(card: dict) -> str:
    numbers = card.get("numbers") or []
    if not numbers:
        return ""
    rows = []
    for num in numbers:
        compare = []
        if num.get("consensus") is not None:
            compare.append("예상 " + _card_num(num.get("consensus"), num.get("unit")))
        if num.get("previous") is not None:
            compare.append("직전 " + _card_num(num.get("previous"), num.get("unit")))
        rows.append(
            '<tr><th scope="row">' + _ssr_esc(num.get("label")) + "</th>"
            '<td class="card-actual">' + _ssr_esc(str(num.get("display") or _card_num(num.get("actual"), num.get("unit")))) + "</td>"
            '<td>' + _ssr_esc(" · ".join(compare) or "—") + "</td>"
            '<td class="card-derived">' + _ssr_esc(num.get("derived") or "—") + "</td>"
            '<td class="card-field">' + _ssr_esc(num.get("source_field") or "—") + "</td></tr>")
    return ('<section class="post-card-numbers" aria-labelledby="postCardNumbers" data-post-card="numbers">'
            '<h2 class="post-h2" id="postCardNumbers">숫자 해석</h2>'
            '<p class="post-card-lead">원문 표에서 파싱한 값과 그 값으로 계산한 파생값입니다. 예상치는 출처가 확인된 경우에만 표시합니다.</p>'
            '<table class="post-card-table"><thead><tr><th scope="col">항목</th><th scope="col">실제</th>'
            '<th scope="col">비교</th><th scope="col">계산값</th><th scope="col">원문 칸</th></tr></thead>'
            '<tbody>' + "".join(rows) + "</tbody></table></section>")


def _card_context_html(card: dict) -> str:
    items = [str(c) for c in card.get("context") or [] if str(c).strip()]
    if not items:
        return ""
    return ('<section class="post-card-context" aria-labelledby="postCardContext">'
            '<h2 class="post-h2" id="postCardContext">맥락</h2><ul>' +
            "".join(f"<li>{_ssr_esc(i)}</li>" for i in items) + "</ul></section>")


def _card_history_html(card: dict) -> str:
    history = card.get("history") or None
    if not isinstance(history, dict) or history.get("median") is None:
        return ""
    rows = [
        ("표본", f"{history.get('n')}건"),
        ("기간", history.get("period") or "—"),
        ("지표", history.get("metric") or "—"),
        ("중앙값", f"{history.get('median'):+.2f}%"),
        ("범위", f"{history.get('min'):+.2f}% ~ {history.get('max'):+.2f}%"),
        ("상승/하락", f"{history.get('up')} / {history.get('down')}"),
        ("산식", history.get("formula") or "—"),
    ]
    body = "".join(f"<div><dt>{_ssr_esc(k)}</dt><dd>{_ssr_esc(str(v))}</dd></div>" for k, v in rows)
    return ('<section class="post-card-history" aria-labelledby="postCardHistory" data-post-card="history">'
            '<h2 class="post-h2" id="postCardHistory">과거 기록</h2>'
            f'<p class="post-card-basis">{_ssr_esc(history.get("basis") or "")}</p>'
            f'<dl class="post-card-history-grid">{body}</dl>'
            f'<p class="post-card-disclaimer">{_ssr_esc(history.get("disclaimer") or card_schema.HISTORY_DISCLAIMER)}</p></section>')


def _card_next_html(card: dict) -> str:
    items = card.get("next_checkpoints") or []
    if not items:
        return ""
    rows = []
    for item in items:
        when = item.get("when_kst") or "시점 미정"
        rows.append(f"<li><strong>{_ssr_esc(when)}</strong> {_ssr_esc(item.get('what'))}</li>")
    return ('<section class="post-card-next" aria-labelledby="postCardNext">'
            '<h2 class="post-h2" id="postCardNext">다음 확인 시점</h2><ul>' + "".join(rows) + "</ul></section>")


def _card_meta_html(post: dict) -> str:
    card = post.get("card") or {}
    if not isinstance(card, dict) or not card:
        return ""
    conf = str(card.get("confidence") or "확인 중")
    parts = [f'<span class="post-card-confidence" data-confidence="{_ssr_esc(conf)}">신뢰도 {_ssr_esc(conf)}</span>']
    if card.get("confidence_reason"):
        parts.append(f'<span>{_ssr_esc(card["confidence_reason"])}</span>')
    if card.get("importance_reason"):
        parts.append(f'<span>등급 근거: {_ssr_esc(card["importance_reason"])}</span>')
    session = card.get("us_session")
    if session:
        parts.append(f'<span>미국 장 시간대: {_ssr_esc(session)}</span>')
    return ('<section class="post-card-meta" aria-label="신뢰도와 등급 근거">' +
            " · ".join(parts) + "</section>")


def _recap_html(recap: list[dict] | None, tier: str = p2.MEMBER) -> str:
    view = p2.recap_view(recap or [], tier)
    rows = [r for r in view.get("items") or [] if r.get("status") == "recorded"]
    if not rows:
        return ""
    labels = {0: "발표 직후", 10: "10분", 60: "1시간", 1440: "24시간"}
    cells = []
    for row in sorted(rows, key=lambda r: int(r.get("offset_minutes") or 0)):
        offset = int(row.get("offset_minutes") or 0)
        value = row.get("btc_usd")
        if value is None:
            continue
        cells.append(f"<div><dt>{labels.get(offset, str(offset) + '분')}</dt>"
                     f"<dd>BTC ${float(value):,.0f}</dd></div>")
    if not cells:
        return ""
    gate = _gate_cta_html(str(view.get("teaser") or ""), "무료로 전체 복기 보기", "unlock_recap")
    return ('<section class="post-card-recap" aria-labelledby="postCardRecap">'
            '<h2 class="post-h2" id="postCardRecap">발표 후 복기</h2>'
            '<dl class="post-card-history-grid">' + "".join(cells) + "</dl>" + gate +
            '<p class="post-card-disclaimer">발표 시각 기준 공개 캘들로 기록한 값입니다. 원달러·김프는 기록 시점에 따라 비어 있을 수 있습니다.</p></section>')


def _gate_cta_html(teaser: str, cta: str, cta_id: str) -> str:
    """비회원 결핍형 가입 유도 — 무엇이 더 있는지 먼저 말하고 버튼 하나만 둔다."""
    if not teaser or not cta:
        return ""
    return ('<div class="card-gate" data-gate="' + _ssr_esc(cta_id) + '">'
            f'<p class="card-gate-text">{_ssr_esc(teaser)}</p>'
            f'<a class="btn btn-gold btn-sm card-gate-cta" href="signup.html?cta_id={_ssr_esc(cta_id)}"'
            f' data-cta="{_ssr_esc(cta_id)}">{_ssr_esc(cta)}</a></div>')


def _gated_numbers_html(gated: dict) -> str:
    view = gated.get("numbers") or {}
    items = view.get("items") or []
    if not items:
        return ""
    rows = []
    for num in items:
        if num.get("locked"):
            actual = '<span class="gate-blur" aria-label="무료 회원에게 열립니다">•••</span>'
            compare = "<span class=\"gate-blur\">•••</span>"
            derived = "<span class=\"gate-blur\">•••</span>"
            field = "—"
            row_class = ' class="gate-locked"'
        else:
            actual = _ssr_esc(str(num.get("display") or ""))
            compare = _ssr_esc(str(num.get("compare") or "—"))
            derived = _ssr_esc(str(num.get("derived") or "—"))
            field = _ssr_esc(str(num.get("source_field") or "—"))
            row_class = ""
        rows.append(f'<tr{row_class}><th scope="row">{_ssr_esc(num.get("label"))}</th>'
                    f'<td class="card-actual">{actual}</td><td>{compare}</td>'
                    f'<td class="card-derived">{derived}</td><td class="card-field">{field}</td></tr>')
    gate = _gate_cta_html(view.get("teaser") or "", view.get("cta") or "", "unlock_numbers")
    return ('<section class="post-card-numbers" aria-labelledby="postCardNumbers" data-post-card="numbers">'
            '<h2 class="post-h2" id="postCardNumbers">숫자 해석</h2>'
            '<p class="post-card-lead">원문 표에서 파싱한 값과 그 값으로 계산한 파생값입니다. '
            '예상치는 출처가 확인된 경우에만 표시합니다.</p>'
            '<table class="post-card-table"><thead><tr><th scope="col">항목</th><th scope="col">실제</th>'
            '<th scope="col">비교</th><th scope="col">계산값</th><th scope="col">원문 칸</th></tr></thead>'
            '<tbody>' + "".join(rows) + "</tbody></table>" + gate + '</section>')


def _gated_context_html(gated: dict) -> str:
    items = [str(c) for c in gated.get("context") or [] if str(c).strip()]
    if not items:
        return ""
    return ('<section class="post-card-context" aria-labelledby="postCardContext">'
            '<h2 class="post-h2" id="postCardContext">맥락</h2><ul>'
            + "".join(f"<li>{_ssr_esc(i)}</li>" for i in items) + "</ul></section>")


def _gated_history_html(gated: dict) -> str:
    history = gated.get("history")
    if not isinstance(history, dict):
        return ""
    if history.get("locked"):
        gate = _gate_cta_html(str(history.get("teaser") or "") + " — 과거 사례이며 미래를 예측하지 않습니다.",
                              str(history.get("cta") or ""), "unlock_history")
        return ('<section class="post-card-history is-teaser" aria-labelledby="postCardHistory"'
                ' data-post-card="history">'
                '<h2 class="post-h2" id="postCardHistory">과거 기록</h2>'
                f'<p class="post-card-teaser">{_ssr_esc(history.get("teaser") or "")}</p>'
                + gate + '</section>')
    rows = [
        ("표본", f"{history.get('n')}건"), ("기간", history.get("period") or "—"),
        ("지표", history.get("metric") or "—"),
        ("중앙값", f"{history.get('median'):+.2f}%"),
        ("범위", f"{history.get('min'):+.2f}% ~ {history.get('max'):+.2f}%"),
        ("상승/하락", f"{history.get('up')} / {history.get('down')}"),
        ("산식", history.get("formula") or "—"),
    ]
    body = "".join(f"<div><dt>{_ssr_esc(k)}</dt><dd>{_ssr_esc(str(v))}</dd></div>" for k, v in rows)
    return ('<section class="post-card-history" aria-labelledby="postCardHistory" data-post-card="history">'
            '<h2 class="post-h2" id="postCardHistory">과거 기록</h2>'
            f'<p class="post-card-basis">{_ssr_esc(history.get("basis") or "")}</p>'
            f'<dl class="post-card-history-grid">{body}</dl>'
            f'<p class="post-card-disclaimer">{_ssr_esc(history.get("disclaimer") or card_schema.HISTORY_DISCLAIMER)}</p></section>')


def _gated_next_html(gated: dict) -> str:
    view = gated.get("next_checkpoints") or {}
    items = [i for i in view.get("items") or [] if not i.get("locked")]
    if not items:
        return ""
    rows = []
    for item in items:
        when = item.get("when_kst") or "시점 미정"
        rows.append(f"<li><strong>{_ssr_esc(when)}</strong> {_ssr_esc(item.get('what'))}</li>")
    gate = _gate_cta_html(view.get("teaser") or "", "무료로 전체 보기", "unlock_checkpoints")
    calendar = ("<button class=\"btn btn-quiet btn-sm\" type=\"button\" id=\"addMyCalendar\">"
                "내 캘린더에 추가</button>" if view.get("calendar_cta") else "")
    return ('<section class="post-card-next" aria-labelledby="postCardNext">'
            '<h2 class="post-h2" id="postCardNext">다음 확인 시점</h2><ul>' + "".join(rows) + "</ul>"
            + gate + calendar + '</section>')


def _post_watch_block(post: dict, gated: dict | None, tier: str) -> str:
    """관심종목 별표 + 내 캘린더 — 로그인 전에는 결핍형 가입 문구로 바뀐다."""
    assets = post.get("affected_assets") or []
    if not assets:
        assets = [a.get("symbol") for a in (gated or {}).get("affected") or [] if a.get("symbol")]
    symbol = str(assets[0]) if assets else ""
    if not symbol:
        return ""
    label = p2.asset_label(symbol).get("name") or symbol
    if tier == p2.GUEST:
        upsell = p2.watch_upsell(symbol, label)
        return ('<section class="post-watch-block" aria-label="관심종목 알림">'
                f'<p class="post-watch-head">{_ssr_esc(upsell["headline"])}</p>'
                f'<p class="post-watch-body">{_ssr_esc(upsell["body"])}</p>'
                '<a class="btn btn-gold btn-sm post-watch-btn" data-watch-symbol="'
                f'{_ssr_esc(symbol)}" data-cta="click_watch_star"'
                f' href="signup.html?cta_id=watch_star&watch={_ssr_esc(symbol)}">'
                f'{_ssr_esc(upsell["cta"])}</a></section>')
    return ('<section class="post-watch-block" aria-label="관심종목 알림">'
            f'<button class="btn btn-quiet btn-sm post-watch-btn" type="button"'
            f' data-watch-symbol="{_ssr_esc(symbol)}" aria-pressed="false">'
            f'⭐ {_ssr_esc(label)} 관심종목 알림 켜기</button>'
            '<p class="post-watch-note">새 공시는 바로, 밤사이 공시는 아침 8시 한 장으로 모아 보냅니다.</p></section>')


def build_post_page(post: dict, base: str | None = None, related: list[dict] | None = None,
                    tier: str = p2.GUEST, past_cases: list[dict] | None = None,
                    community: dict | None = None, member_name: str | None = None) -> str:
    """글 1건 → 서버 렌더링 HTML(/p/<id>). OG·canonical·NewsArticle JSON-LD 포함.

    수익을 암시하는 문구는 넣지 않는다 — 사실(원문·시각·수치)과 출처만 보여 준다.
    """
    origin = _sitemap_base(base)
    post_id = int(post["id"])
    canonical = f"{origin}/p/{post_id}"
    title = str(post.get("title") or "")
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    conclusion = str((card.get("one_line") if card else "") or post.get("conclusion") or "").strip()
    summary = [str(x) for x in (post.get("summary_lines") or []) if str(x).strip()]
    numbers = [str(x) for x in (post.get("key_numbers") or []) if str(x).strip()]
    assets = [str(x) for x in (post.get("affected_assets") or []) if str(x).strip()]
    if not conclusion and summary:
        # 결론 필드가 없는 옛 글도 화면이 비지 않게 — 저장된 요약 첫 문장을 그대로 쓴다.
        conclusion = summary[0]
    description = _text_short(seo_hub.post_description(post, conclusion or title), 160)
    level = _ssr_importance(post)
    category = config.CATEGORIES.get(post.get("category"), {}).get("label", post.get("category") or "속보")
    source_name = str(post.get("source_name") or "공식 원문")
    source_url = str(post.get("source_url") or "")
    published_label = _kst_label(post.get("published_at"))
    verified_label = _kst_label(post.get("verified_at"))
    delay = content.post_delay_minutes(post)

    label_line = (f'<span class="post-cat">{_ssr_esc(category)}</span>'
                  f'<span class="dot" aria-hidden="true">·</span>{_ssr_grade_tag(post)}'
                  f'<span class="dot" aria-hidden="true">·</span>출처 {_ssr_esc(source_name)}')

    gated = p2.gated_card(card, tier) if card else None
    numbers_html_search = ""
    if numbers and not card:
        items = "".join(f"<li>{_ssr_esc(n)}</li>" for n in numbers)
        numbers_html_search = (f'<section class="post-numbers" aria-labelledby="postNumbers">'
                               f'<h2 class="post-h2" id="postNumbers">핵심 수치</h2>'
                               f'<ul class="post-number-list">{items}</ul></section>')
    assets_html = ""
    if assets:
        chips = "".join(f'<li class="post-asset">{_ssr_esc(a)}</li>' for a in assets)
        assets_html = (f'<section class="post-assets" aria-labelledby="postAssets">'
                       f'<h2 class="post-h2" id="postAssets">영향 자산</h2>'
                       f'<ul class="post-asset-list">{chips}</ul></section>')
    extra_lines = [line for line in summary
                   if content.normalize_sentence(line) != content.normalize_sentence(conclusion)
                   # 서류 머리말·접수번호는 사건 설명이 아니다(원문 출처 표에 이미 있다).
                   and not line.startswith(("원문 제목:", "접수번호"))]
    summary_html = ""
    if extra_lines and not card:
        items = "".join(f"<li>{_ssr_esc(line)}</li>" for line in extra_lines)
        summary_html = (f'<section class="post-summary" aria-labelledby="postSummary">'
                        f'<h2 class="post-h2" id="postSummary">요약</h2>'
                        f'<ul class="post-summary-list">{items}</ul></section>')
    impact = str(post.get("market_impact") or "").strip()
    impact_html = ""
    if impact:
        impact_html = (f'<section class="post-impact" aria-labelledby="postImpact">'
                       f'<h2 class="post-h2" id="postImpact">시장 영향 한 줄</h2>'
                       f'<p>{_ssr_esc(impact)}</p></section>')

    related = [p for p in (related or []) if int(p.get("id") or 0) != post_id][:4]
    # 커뮤니티(v74): 본문·잠금 보상 아래 1초 관점 투표 → 바로 아래 댓글·대댓글.
    #   투표·댓글 값은 DB 의 실제 기록만 쓴다(지어낸 표·가짜 댓글 없음).
    community = community or {}
    if config.ONE_WAY_MODE:
        # v102 단방향 정보 제공 — 글 페이지에서도 관점 투표·댓글·토론 질문을 내보내지 않는다.
        vote_block = ""
        comments_block = ""
    else:
        vote = community.get("vote") or {"options": [{"key": k, "label": lb, "count": 0, "pct": 0}
                                                      for k, lb in VOTE_OPTIONS],
                                         "total": 0, "my_choice": None}
        vote_question = str(vote.get("question") or VOTE_QUESTION_DEFAULT)
        vote_block = _vote_block_html(post, vote, vote_question, bool(vote.get("official")))
        comments_block = _comments_block_html(post, community, tier, member_name)
    related_html = ""
    if related:
        links = "".join(
            f'<li><a href="/p/{int(p["id"])}">{_ssr_esc(p.get("title"))}</a></li>' for p in related
        )
        related_html = (f'<nav class="post-related" aria-labelledby="postRelated">'
                        f'<h2 class="post-h2" id="postRelated">최근 속보</h2>'
                        f'<ul>{links}</ul></nav>')

    json_ld = {
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": title[:110],
        "url": canonical,
        "mainEntityOfPage": canonical,
        "inLanguage": "ko-KR",
        "description": description,
        "datePublished": str(post.get("published_at") or post.get("verified_at") or ""),
        "dateModified": str(post.get("verified_at") or post.get("published_at") or ""),
        "articleSection": category,
        "isBasedOn": source_url,
        "author": {"@type": "Organization", "name": "클레어덱스", "url": origin + "/",
                   "logo": origin + "/assets/logo-circle.png?v=20261214v97"},
        "publisher": {"@type": "Organization", "name": "웨일파트너스",
                      "alternateName": "클레어덱스", "url": origin + "/",
                      "logo": {"@type": "ImageObject", "url": origin + "/assets/logo-circle.png?v=20261214v97",
                               "width": 512, "height": 512}},
    }
    if assets:
        json_ld["about"] = [{"@type": "Thing", "name": a} for a in assets]

    values = {
        "TITLE": _ssr_esc(f"{title} — 클레어덱스"),
        "TITLE_TEXT": _ssr_esc(title),
        "OG_TITLE": _ssr_esc(title),
        "DESCRIPTION": _ssr_esc(description),
        "SEO_SNIPPET": seo_hub.build_post_snippet(post),
        "CANONICAL": _ssr_esc(canonical),
        "JSON_LD": _js_json(json_ld),
        "POST_ID": str(post_id),
        "TIER": _ssr_esc(tier),
        "WATCH_BLOCK": _post_watch_block(post, gated, tier),
        "LABEL_LINE": label_line,
        "BYLINE": _ssr_esc(f"원문 발표 {published_label} · 확인 {verified_label} · 게시 지연 {_ago_label(delay)}"),
        "CONCLUSION": _ssr_esc(conclusion or title),
        "PAST_CASES": _ssr_post_past_cases(tier, post, past_cases or []),
        "NUMBERS": numbers_html_search,
        "CARD_NUMBERS": _gated_numbers_html(gated) if gated else "",
        "CARD_CONTEXT": _gated_context_html(gated) if gated else "",
        "CARD_HISTORY": _gated_history_html(gated) if gated else "",
        "CARD_NEXT": _gated_next_html(gated) if gated else "",
        "CARD_META": _card_meta_html(post) if card else "",
        "CARD_RECAP": _recap_html(post.get("recap"), tier),
        "OG_IMAGE": _ssr_esc(f"{origin}{post['image_path']}" if post.get("image_path") else f"{origin}/assets/og-claredex.png?v=20261214v97"),
        "ASSETS": assets_html,
        "SUMMARY": summary_html,
        "IMPACT": impact_html,
        "SOURCE_LINE": _ssr_esc(f"{source_name} · {post.get('source_grade') or '공식 원문'} · 확인 {verified_label}"),
        "SOURCE_URL": _ssr_esc(source_url),
        "SOURCE_NAME": _ssr_esc(source_name),
        "PUBLISHED_AT": _ssr_esc(published_label),
        "VERIFIED_AT": _ssr_esc(verified_label),
        "DELAY": _ssr_esc(_ago_label(delay)),
        "RELATED": related_html,
        "DISCUSSION_BANNER": "" if config.ONE_WAY_MODE else _discussion_banner_html(post),
        "VOTE_BLOCK": vote_block,
        "COMMENTS_BLOCK": comments_block,
        "COMPLIANCE": _ssr_esc(POST_COMPLIANCE),
    }
    template_path = config.PUBLIC_DIR / POST_PAGE_TEMPLATE
    source = template_path.read_text(encoding="utf-8")
    for key, value in values.items():
        source = source.replace("{{" + key + "}}", value)
    return source


POST_NOT_FOUND_HTML = """<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, follow"><title>글을 찾을 수 없습니다 — 클레어덱스</title>
<link rel="stylesheet" href="/assets/style.css"></head>
<body class="post-page"><main class="col post-main">
<h1 class="post-title">글을 찾을 수 없습니다</h1>
<p class="post-byline">주소가 바뀌었거나 공개되지 않은 글입니다.</p>
<p><a class="btn btn-gold" href="/">최신 속보 보기</a></p>
</main></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "ClareDEXv2/0.1"
    protocol_version = "HTTP/1.1"

    # 서버 배변에서 파이썬 버전을 밀어낸다(운영 스택 노출 최소화).
    sys_version = ""

    # 응답 헤더 기본값 — 모든 응답(JSON·HTML·정적 파일·리다이렉트)에 붙는다.
    #   CSP 는 인라인 스크립트가 많은 화면을 깨지 않도록 우선 Report-Only 로 관측만 한다.
    CSP_REPORT_ONLY = (
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "script-src 'self' 'unsafe-inline' https://connect.facebook.net; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https:; media-src 'self'; font-src 'self' data:; "
        # v76 메타 픽셀(fbevents.js)이 보내는 이벤트 수집 주소
        "connect-src 'self' https://connect.facebook.net https://www.facebook.com; "
        "form-action 'self'"
    )

    def version_string(self) -> str:
        return self.server_version

    def _security_headers(self) -> list[tuple[str, str]]:
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        headers = [
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "strict-origin-when-cross-origin"),
            ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), "
                                   "usb=(), interest-cohort=()"),
            ("Content-Security-Policy-Report-Only", self.CSP_REPORT_ONLY),
        ]
        if proto == "https":
            headers.append(("Strict-Transport-Security", "max-age=31536000; includeSubDomains"))
        return headers

    def send_header(self, keyword, value) -> None:  # noqa: A003 — 표준 라이브러리 시그니처
        names = getattr(self, "_sent_header_names", None)
        if names is None:
            names = self._sent_header_names = set()
        key = str(keyword).lower()
        # Set-Cookie 는 여러 개를 보내는 것이 정상이다(관리자·회원·투표자 쿠키).
        if key in names and key != "set-cookie":
            return
        names.add(key)
        super().send_header(keyword, value)

    def send_response(self, code, message=None) -> None:  # noqa: A003
        # 요청 단위로 헤더 중복 추적을 새로 시작하고, 공통 보안 헤더를 먼저 넣는다.
        self._sent_header_names = set()
        super().send_response(code, message)
        for name, value in self._security_headers():
            self.send_header(name, value)

    # ------------------------------------------------------------ helpers
    # 응답 압축 (P0 성능): Accept-Encoding: gzip 이면 HTML·JSON·CSS·JS·XML 을 압축해 보낸다.
    # 이미 압축된 자산(이미지·영상)은 건드리지 않고, Range 스트리밍(_send_media)도 그대로 둔다.
    GZIP_TYPES = ("text/", "application/json", "application/javascript",
                  "application/xml", "application/rss+xml", "image/svg+xml")

    def _accepts_gzip(self) -> bool:
        raw = (self.headers.get("Accept-Encoding") or "").lower()
        return "gzip" in raw

    def _encoded_body(self, body: bytes, ctype: str) -> tuple[bytes, bool]:
        """(보낼 본문, gzip 여부). 압축 대상이 아니면 원본 그대로."""
        if not body or not self._accepts_gzip():
            return body, False
        if not ctype or not any(ctype.startswith(kind) for kind in self.GZIP_TYPES):
            return body, False
        return gzip.compress(body, compresslevel=6), True

    def _send_json(self, obj: object, status: int = 200, cookies: list[str] | None = None,
                   headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        ctype = "application/json; charset=utf-8"
        body, encoded = self._encoded_body(raw, ctype)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Accept-Encoding")
        if encoded:
            self.send_header("Content-Encoding", "gzip")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        issued = list(cookies or [])
        refresh = self._admin_refresh_header()
        if refresh and not any(c.startswith(ADMIN_COOKIE + "=") for c in issued):
            issued.append(refresh)
        for cookie in issued:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_redirect(self, location: str, status: int = 302) -> None:
        """상대 경로 자산이 깨지지 않도록 디렉터리 슬래시로 넘긴다 (/admin → /admin/)."""
        self.send_response(status)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.end_headers()

    def _request_headers(self) -> dict[str, str]:
        """헤더를 소문자 키 dict 로 — 봇 판별이 대소문자에 흔들리지 않게."""
        try:
            return {str(k).lower(): str(v) for k, v in self.headers.items()}
        except Exception:  # noqa: BLE001
            return {}

    def _note_bot_hit(self, route: str) -> None:
        """공개 페이지 GET 이 봇이면 오늘 차단 카운터에 남긴다(사람 요청은 아무 것도 하지 않는다)."""
        ua = self.headers.get("User-Agent") or ""
        if not db.is_bot_request(ua, self._request_headers()):
            return
        try:
            with db.session() as conn:
                db.record_bot_hit(conn, ua, route)
        except Exception:  # noqa: BLE001 — 카운터 기록이 페이지 응답을 막지 않는다
            pass

    # ------------------------------------------------ 5회차: 내 포지션 시장관점 진단
    def _position_market(self) -> dict:
        try:
            return get_market_payload()
        except Exception:  # noqa: BLE001 — 시세가 없어도 입력값으로 계산한다
            return {"items": [], "values": {}}

    def _handle_market_quote(self, qs: dict) -> None:
        """GET /api/market/quote — 확인 폼의 현재가 칸을 채울 시세 한 개."""
        symbol = position_diag.normalize_symbol((qs.get("symbol") or [""])[0])
        exchange = str((qs.get("exchange") or ["기타"])[0] or "기타")
        market_type = str((qs.get("market_type") or ["futures"])[0] or "futures")
        if not symbol:
            self._send_json({"ok": False, "code": "symbol_required",
                             "message": "종목을 먼저 입력해 주세요."}, 400)
            return
        quote = position_diag.quote_price(symbol, exchange, market_type, self._position_market())
        self._send_json(quote, 200)

    def _chart_params(self, qs: dict) -> tuple[str, str, int] | None:
        """공통 검증 — 허용 심볼·타임프레임이 아니면 400 을 보내고 None."""
        symbol = str((qs.get("symbol") or ["BTCUSDT"])[0] or "").strip().upper()
        interval = str((qs.get("interval") or ["15m"])[0] or "").strip()
        if symbol not in CHART_SYMBOLS:
            self._send_json({"ok": False, "code": "invalid_symbol",
                             "error": "지원하지 않는 심볼입니다. BTCUSDT·ETHUSDT·SOLUSDT 중 하나를 보내 주세요.",
                             "allowed": list(CHART_SYMBOLS)}, 400)
            return None
        if interval not in CHART_INTERVALS:
            self._send_json({"ok": False, "code": "invalid_interval",
                             "error": "지원하지 않는 타임프레임입니다. 1m·5m·15m·30m·1h·4h·1d 중 하나를 보내 주세요.",
                             "allowed": list(CHART_INTERVALS)}, 400)
            return None
        limit = chart_limit((qs.get("limit") or [str(CHART_LIMIT_DEFAULT)])[0])
        return symbol, interval, limit

    def _handle_chart_klines(self, qs: dict) -> None:
        """GET /api/chart/klines — 화이트리스트 캔들 + 현재가 + as_of + stale."""
        params = self._chart_params(qs)
        if params is None:
            return
        symbol, interval, limit = params
        payload = get_chart_klines(symbol, interval, limit)
        if payload is None:
            self._send_json({"ok": False, "code": "upstream_unavailable",
                             "error": "시세 원본을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.",
                             "symbol": symbol, "interval": interval}, 503)
            return
        self._send_json(payload, 200)

    def _handle_chart_analysis(self, qs: dict) -> None:
        """GET /api/chart/analysis — 캐시된 캔들로 규칙 기반 파동·지지/저항·매물대 계산."""
        params = self._chart_params(qs)
        if params is None:
            return
        symbol, interval, limit = params
        payload = get_chart_klines(symbol, interval, limit)
        if payload is None:
            self._send_json({"ok": False, "code": "upstream_unavailable",
                             "error": "시세 원본을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.",
                             "symbol": symbol, "interval": interval}, 503)
            return
        try:
            analysis = chart_analysis.analyze_chart(payload.get("bars") or [], symbol, interval)
        except Exception as exc:  # noqa: BLE001 — 분석 실패가 500 으로 번지지 않게
            print(f"[chart] 분석 실패({symbol} {interval}): {exc}")
            self._send_json({"ok": False, "code": "analysis_failed",
                             "error": "차트 분석을 계산하지 못했습니다. 잠시 후 다시 시도해 주세요."}, 500)
            return
        out = {
            "ok": True,
            "symbol": symbol,
            "symbol_label": CHART_SYMBOL_LABELS.get(symbol, symbol),
            "interval": interval,
            "limit": limit,
            "as_of": payload.get("as_of"),
            "stale": bool(payload.get("stale")),
            "feed": payload.get("feed"),
            "served_from": payload.get("served_from"),
            "poll_seconds": CHART_POLL_SECONDS,
            "disclaimer": chart_analysis.DISCLAIMER,
        }
        out.update(analysis)
        out["ok"] = True
        self._send_json(out, 200)

    def _handle_chart_tickers(self, qs: dict) -> None:
        """GET /api/chart/tickers — WebSocket 차단 환경 폴백용 BTC·ETH·SOL 현재가·24h 등락률(1.5초 TTL 캐시)."""
        payload = get_chart_tickers()
        if payload is None:
            self._send_json({"ok": False, "code": "upstream_unavailable",
                             "error": "시세 원본을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요."}, 503)
            return
        self._send_json(payload, 200)

    def _handle_chart_heatmap(self, qs: dict) -> None:
        """GET /api/chart/heatmap — 1h 캔들 KST 요일×시각 변동폭·거래량 배수(300초 TTL 캐시)."""
        symbol = str((qs.get("symbol") or ["BTCUSDT"])[0] or "").strip().upper()
        if symbol not in CHART_SYMBOLS:
            self._send_json({"ok": False, "code": "invalid_symbol",
                             "error": "지원하지 않는 심볼입니다. BTCUSDT·ETHUSDT·SOLUSDT 중 하나를 보내 주세요.",
                             "allowed": list(CHART_SYMBOLS)}, 400)
            return
        limit = chart_heatmap_limit((qs.get("limit") or [str(CHART_HEATMAP_LIMIT_DEFAULT)])[0])
        payload = get_chart_heatmap(symbol, limit)
        if payload is None:
            self._send_json({"ok": False, "code": "upstream_unavailable",
                             "error": "시세 원본을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.",
                             "symbol": symbol}, 503)
            return
        self._send_json(payload, 200)

    def _position_result_json(self, row: dict, member: bool, conn=None) -> dict:
        """저장된 진단 1건 → 응답. 체크포인트는 로그인 세션에만 붙는다(비가입자 응답에 본문 없음)."""
        payload = row.get("payload") or {}
        fields = payload.get("fields") or {}
        if conn is None:
            with db.session() as own_conn:
                result = position_diag.build_result(fields, self._position_market(), own_conn)
        else:
            result = position_diag.build_result(fields, self._position_market(), conn)
        public = position_diag.public_result(
            str(row.get("token")), fields, result["risk"], result["snap"], result["stat"],
            result["events"], str(row.get("created_at") or ""), str(row.get("source") or "manual"))
        public["unlocked"] = bool(member)
        if member:
            public["checkpoints"] = position_diag.build_checkpoints(
                fields, result["risk"], result["snap"], result["stat"], result["events"])
            public["flowchart"] = position_diag.build_flowchart(
                fields, result["risk"], result["snap"], result["events"])
        return public

    def _handle_position_analyze(self, body: dict) -> None:
        """POST /api/position/analyze — 1단계: 이미지에서 추출(확인 폼) / 2단계: 확인값으로 결과."""
        limited, retry_after = engagement_rate_status("position", self._client_ip())
        if limited:
            self._send_json({"ok": False, "code": "rate_limited",
                             "error": "잠시 후 다시 시도해 주세요.", "retry_after": retry_after},
                            429, headers={"Retry-After": str(retry_after)})
            return
        if body.get("consent") is not True:
            self._send_json({"ok": False, "code": "consent_required",
                             "error": "이미지 처리·즉시 파기 안내에 동의해야 진단할 수 있습니다."}, 400)
            return
        variant = str(body.get("variant") or "")[:24]
        manual = body.get("manual") if isinstance(body.get("manual"), dict) else None
        image_b64 = body.get("image")
        vision_info: dict = {"provider": position_diag.vision_provider(), "available": False}

        if image_b64 and not manual:
            raw = str(image_b64)
            if raw.startswith("data:"):
                raw = raw.split(",", 1)[-1]
            try:
                image_bytes = base64.b64decode(raw, validate=True)
            except Exception:  # noqa: BLE001
                self._send_json({"ok": False, "code": "invalid_image",
                                 "error": "이미지를 읽지 못했습니다. JPG·PNG·WEBP 파일을 올려 주세요."}, 400)
                return
            if len(image_bytes) > position_diag.MAX_IMAGE_BYTES:
                self._send_json({"ok": False, "code": "image_too_large",
                                 "error": "이미지는 8MB 이하만 올릴 수 있습니다."}, 400)
                return
            mime = position_diag.sniff_mime(image_bytes)
            if mime not in position_diag.ALLOWED_MIMES:
                self._send_json({"ok": False, "code": "unsupported_type",
                                 "error": "JPG·PNG·WEBP 이미지만 올려 주세요."}, 400)
                return
            try:
                prepared, prepared_mime = position_diag.privacy_prepare_image(image_bytes, mime)
            except Exception:  # noqa: BLE001 — 다시 그리지 못하면 분석하지 않는다
                self._send_json({"ok": False, "code": "invalid_image",
                                 "error": "이미지를 읽지 못했습니다. 다른 캡처로 다시 시도해 주세요."}, 400)
                return
            image_bytes = b""  # 원본은 여기서 즉시 버린다(디스크 저장 없음)
            vision = position_diag.extract_with_vision(prepared, prepared_mime)
            prepared = b""      # 개인정보 메타데이터를 지운 사본도 호출 뒤 버린다
            vision_info = {"provider": vision.get("provider"), "available": bool(vision.get("available")),
                           "error": vision.get("error") or "", "privacy_prepared": True}
            fields, masked = position_diag.clean_extraction(vision.get("fields") or {})
            self._send_json({
                "ok": True, "need_manual": True, "image_deleted": True, "pii_masked": masked,
                "extraction": fields, "vision": vision_info,
                "ready": position_diag.ready_for_analysis(fields),
                "missing": position_diag.missing_fields(fields),
                "message": ("이미지는 처리 후 즉시 삭제했습니다. 아래 값이 맞는지 확인하고 고쳐 주세요."
                            if fields else
                            "이미지는 처리 후 즉시 삭제했습니다. 자동으로 읽지 못한 값은 직접 입력해 주세요."),
            }, 200)
            return

        if not manual:
            self._send_json({"ok": False, "code": "no_input",
                             "error": "이미지를 올리거나 값을 직접 입력해 주세요."}, 400)
            return
        fields, masked = position_diag.clean_extraction(manual)
        if manual.get("auto_current") is True:
            fields["current_source"] = "auto"
        missing = position_diag.missing_fields(fields)
        if missing:
            spot = (fields.get("market_type") or "futures") == "spot"
            self._send_json({"ok": False, "code": "missing_fields", "missing": missing,
                             "error": ("종목·평균단가·현재가를 확인해 주세요." if spot else
                                       "종목·롱/숏·현재가·레버리지를 확인해 주세요.")}, 400)
            return
        with db.session() as conn:
            member = self._member_user(conn)
            built = position_diag.build_result(fields, self._position_market(), conn)
            token = position_diag.new_token()
            source = "vision" if vision_info.get("provider") else "manual"
            position_diag.store_diag(conn, token, fields, built, variant, source, bool(member))
        engagement_rate_record("position", self._client_ip())
        public = position_diag.public_result(
            token, fields, built["risk"], built["snap"], built["stat"], built["events"],
            config.iso_kst(), source)
        public["pii_masked"] = masked
        public["unlocked"] = bool(member)
        if member:
            public["checkpoints"] = position_diag.build_checkpoints(
                fields, built["risk"], built["snap"], built["stat"], built["events"])
            public["flowchart"] = position_diag.build_flowchart(
                fields, built["risk"], built["snap"], built["events"])
        self._send_json({"ok": True, "need_manual": False, "result": public}, 200)

    def _handle_position_unlock(self, token: str) -> None:
        """POST /api/position/<token>/unlock — 로그인 세션에서만 체크포인트를 내려준다."""
        with db.session() as conn:
            user = self._member_user(conn)
            if not user:
                self._send_json({"ok": False, "code": "login_required",
                                 "error": "로그인이 필요합니다."}, 401)
                return
            row = db.get_position_diag(conn, token)
            if not row:
                self._send_json({"ok": False, "code": "not_found",
                                 "error": "진단을 찾지 못했습니다. 다시 진단해 주세요."}, 404)
                return
            public = self._position_result_json(row, True, conn)
        self._send_json(public, 200)

    def _send_position_card(self, token: str) -> None:
        """공유 카드 PNG — 계좌·UID·잔고 없이 심볼·방향·위험 숫자만."""
        with db.session() as conn:
            row = db.get_position_diag(conn, token)
            if not row:
                self._send_json({"ok": False, "error": "not found"}, 404)
                return
            path = config.PUBLIC_DIR / "images" / "position" / f"{token}.png"
            if not path.is_file():
                try:
                    result = self._position_result_json(row, False, conn)
                    position_diag.render_share_card(result, path)
                except Exception as exc:  # noqa: BLE001 — 카드 실패가 결과 화면을 막지 않는다
                    print(f"[position] 카드 렌더 실패: {exc}")
                    self._send_json({"ok": False, "error": "카드를 만들지 못했습니다."}, 500)
                    return
        self._send_file(path, no_store=True)

    def _handle_track(self, body: dict) -> None:
        """POST /api/track — 사람 방문의 화면 이벤트 1건.

        봇은 세션으로 남기지 않고 차단 카운터만 올린다(navigator.webdriver 도 봇으로 본다).
        한도 초과는 조용히 버린다(계측이 사용자 화면을 막지 않는다).
        """
        ua = self.headers.get("User-Agent") or ""
        raw_wd = body.get("webdriver")
        webdriver = (raw_wd is True) or str(raw_wd).strip().lower() in ("1", "true", "yes", "on")
        if db.is_bot_request(ua, self._request_headers(), webdriver=webdriver):
            try:
                with db.session() as conn:
                    db.record_bot_hit(conn, ua, str(body.get("path") or ""))
            except Exception:  # noqa: BLE001
                pass
            self._send_json({"ok": True, "recorded": False, "reason": "bot"}, 200)
            return

        limited, retry_after = engagement_rate_status("track", self._client_ip())
        if limited:
            self._send_json({"ok": True, "recorded": False, "reason": "rate_limited",
                             "retry_after": retry_after}, 200)
            return

        stage = str(body.get("stage") or "").strip()
        if not db.is_valid_stage(stage):
            self._send_json({"ok": False, "code": "invalid_stage",
                             "error": "알 수 없는 화면 단계입니다.",
                             "allowed": list(db.STAGE_ORDER) + list(db.MICRO_STAGE_RANK)}, 400)
            return
        try:
            with db.session() as conn:
                result = db.record_visitor_event(
                    conn,
                    visitor_id=str(body.get("visitor_id") or ""),
                    session_id=str(body.get("session_id") or ""),
                    stage=stage,
                    path=str(body.get("path") or ""),
                    detail_title=str(body.get("detail_title") or ""),
                    referrer=str(body.get("referrer") or ""),
                    utm_source=str(body.get("utm_source") or ""),
                    utm_medium=str(body.get("utm_medium") or ""),
                    utm_campaign=str(body.get("utm_campaign") or ""),
                    screen_w=body.get("screen_w"),
                    dwell_ms=body.get("dwell_ms"),
                    cta_id=str(body.get("cta_id") or ""),
                )
        except ValueError as exc:
            self._send_json({"ok": False, "code": "invalid_track", "error": str(exc)}, 400)
            return
        engagement_rate_record("track", self._client_ip())
        self._send_json({"ok": True, **result}, 200)

    def _handle_diagnose(self, body: dict) -> None:
        """POST /api/diagnose-preview — 내 종목·구간·고민으로 만든 4단계 확인 순서(v91).

        1단계(요약 + 체크포인트 1)만 누구나 본다. include_locked=true 는 **회원 세션이 있을 때만**
        적용해 2~4단계·과거 사례를 내려 준다(가입 전에는 서버가 잠금을 지킨다).
        수치는 실제 posts DB 에서만 만들고, 없으면 그 단계를 비운다.
        """
        limited, retry_after = engagement_rate_status("diagnose", self._client_ip())
        if limited:
            self._send_json({"ok": False, "code": "rate_limited",
                             "error": "잠시 후 다시 시도해 주세요.", "retry_after": retry_after},
                            429, headers={"Retry-After": str(retry_after)})
            return
        raw_unlock = body.get("include_locked")
        wants_locked = raw_unlock is True or str(raw_unlock).strip().lower() in ("1", "true", "yes", "on")
        unlocked = False
        if wants_locked:
            try:
                with db.session() as conn:
                    unlocked = self._member_user(conn) is not None
            except Exception as exc:  # noqa: BLE001 — 세션 확인이 실패하면 잠금으로 본다
                print(f"[종목 진단] 회원 세션 확인 실패: {exc}")
                unlocked = False
        try:
            with db.session() as conn:
                payload = diagnose.build_preview(
                    conn, body.get("ticker"), body.get("pnl_band"), body.get("concern"),
                    unlocked=unlocked,
                )
        except diagnose.DiagnoseError as exc:
            self._send_json({"ok": False, "code": exc.code, "error": str(exc),
                             "allowed": {"pnl_band": list(diagnose.PNL_BANDS),
                                         "concern": list(diagnose.CONCERNS)}}, 400)
            return
        engagement_rate_record("diagnose", self._client_ip())
        self._send_json(payload, 200)

    def _handle_lead(self, body: dict) -> None:
        """POST /api/leads — Pro 대기 신청 · 전자책 요청을 DB 에 남긴다.

        공개 API 이므로 IP당 10분 5건으로 막고, 전화번호·연락처는 한 곳에만 남긴다.
        v102 단방향 모드에서는 1:1 문의(kind=inquiry)를 403 one_way_mode 로 차단한다.
        """
        kind = str(body.get("kind") or "").strip()
        if config.ONE_WAY_MODE and kind == "inquiry":
            self._send_json(one_way_block_payload("inquiry"), 403)
            return
        limited, retry_after = engagement_rate_status("leads", self._client_ip())
        if limited:
            self._send_json({"ok": False, "code": "rate_limited",
                             "error": "잠시 후 다시 시도해 주세요.", "retry_after": retry_after},
                            429, headers={"Retry-After": str(retry_after)})
            return

        if kind not in db.LEAD_KINDS:
            self._send_json({"ok": False, "code": "invalid_kind",
                             "error": "신청 종류를 확인해 주세요.",
                             "allowed": list(db.LEAD_KINDS)}, 400)
            return

        raw_phone = str(body.get("phone") or "").strip()
        phone = authflow.normalize_phone(raw_phone) if raw_phone else None
        if raw_phone and not phone:
            self._send_json({"ok": False, "code": "invalid_phone",
                             "error": "휴대폰 번호를 정확히 입력해 주세요."}, 400)
            return
        contact = str(body.get("contact") or "").strip()
        interest = str(body.get("interest") or "").strip()
        if kind == "pro_waitlist" and not phone:
            self._send_json({"ok": False, "code": "phone_required",
                             "error": "Pro 대기 신청은 휴대폰 번호가 필요합니다."}, 400)
            return
        # v77 — 전자책은 번호로 보내 드리므로 번호가 있어야 접수한다(가입 화면이 이미 가진 번호를 그대로 보낸다).
        if kind == "ebook_request" and not phone:
            self._send_json({"ok": False, "code": "phone_required",
                             "error": "전자책을 받으실 휴대폰 번호가 필요합니다."}, 400)
            return
        if kind == "inquiry" and not (phone or contact):
            self._send_json({"ok": False, "code": "contact_required",
                             "error": "답변 받을 휴대폰 번호나 텔레그램·이메일을 남겨 주세요."}, 400)
            return
        if len(contact) > db.LEAD_TEXT_MAX or len(interest) > db.LEAD_TEXT_MAX:
            self._send_json({"ok": False, "code": "too_long",
                             "error": f"연락처·관심분야는 {db.LEAD_TEXT_MAX}자 이내로 적어 주세요."}, 400)
            return

        source_post_id = body.get("source_post_id")
        try:
            source_post_id = int(source_post_id) if source_post_id not in (None, "", 0) else None
        except (TypeError, ValueError):
            source_post_id = None
        duplicate = False
        try:
            with db.session() as conn:
                # v77 — 같은 번호로 전자책 버튼을 여러 번 눌러도 '대기' 리드는 한 건만 만든다.
                existing = (db.find_waiting_lead(conn, kind=kind, phone=phone)
                            if kind == "ebook_request" else None)
                if existing:
                    lead = existing
                    duplicate = True
                else:
                    lead = db.add_lead(
                        conn,
                        kind=kind,
                        phone=phone,
                        contact=contact,
                        interest=interest,
                        source_post_id=source_post_id,
                        source_title=str(body.get("source_title") or ""),
                        utm_source=str(body.get("utm_source") or ""),
                        cta_id=str(body.get("cta_id") or ""),
                        note=str(body.get("note") or ""),
                    )
        except ValueError as exc:
            self._send_json({"ok": False, "code": "invalid_lead", "error": str(exc)}, 400)
            return
        # v91 — 이 번호로 종목 진단을 하고 왔으면 운영자 알림에 맥락을 함께 적는다(진단은 회원에 붙어 있다).
        if phone and not duplicate:
            try:
                with db.session() as conn:
                    found = db.diagnosis_by_phones(conn, [phone]).get(phone)
                if found:
                    lead["diagnosis"] = found
            except Exception as exc:  # noqa: BLE001 — 진단 조회가 리드 접수를 막지 않는다
                print(f"[리드] 진단 맥락 조회 실패: {exc}")
        engagement_rate_record("leads", self._client_ip())
        # v77 — 새 리드·문의는 운영자 기기 푸시 + 텔레그램으로 즉시 알린다(응답을 기다리지 않음).
        if not duplicate:
            notify_admin_new_lead(lead, ip=self._client_ip())
        message = {
            "pro_waitlist": "Pro 대기 명단에 올렸습니다. 출시 준비가 끝나면 이 번호로 먼저 알려드립니다.",
            "ebook_request": "전자책 발송 요청을 접수했습니다. 가입하신 번호로 순차 발송해 드립니다.",
        }.get(kind, "문의를 접수했습니다. 영업일 기준 하루 안에 답변드립니다.")
        payload = {
            "ok": True,
            "lead": {"id": lead.get("id"), "kind": lead.get("kind"), "status": lead.get("status")},
            "duplicate": duplicate,
            "message": message,
            "telegram": config.TELEGRAM_URL,
        }
        if not config.ONE_WAY_MODE:
            payload["inquiry_telegram"] = config.INQUIRY_TELEGRAM_URL
        self._send_json(payload, 201)

    def _engagement_limited(self, kind: str) -> bool:
        """한도 초과면 429 + 한국어 안내를 보내고 True."""
        limited, retry_after = engagement_rate_status(kind, self._client_ip())
        if not limited:
            return False
        self._send_json(
            {"ok": False, "code": "rate_limited", "error": ENGAGEMENT_RATE_MESSAGE,
             "retry_after": retry_after},
            429, headers={"Retry-After": str(retry_after)},
        )
        return True

    def _send_home(self) -> None:
        """GET / — 첫 응답에 최신 글·시세·통계·일정을 담아 보낸다.

        DB·시세·일정 중 하나가 실패해도 화면은 뜨도록, 실패한 항목만 빈 값으로 넘긴다.
        """
        path = config.PUBLIC_DIR / "index.html"
        if not path.is_file():
            self._send_json({"ok": False, "error": "not found"}, 404)
            return
        try:
            with db.session() as conn:
                tier = p2.tier_of(self._member_user(conn))
            preload = build_home_preload(tier)
            insight = history_insights.market_insight()
            taste_post = taste_reference_post(preload.get("posts") or [])
            html = render_home_html(path.read_text(encoding="utf-8"), preload,
                                    insight=insight, kimp=_current_kimp(preload),
                                    taste_cases=taste_cases_for(taste_post, tier))
            # v96 — 첫 문단에 날짜·시각 고정 SEO 요약(실제 DB 건수)을 서버에서 바로 박는다.
            html = seo_hub.augment_page(html, "home")
            # v76 — 운영 설정에 메타 픽셀 ID가 있으면 첫 HTML에 PageView를 심는다.
            html = inject_meta_pixel(html)
        except Exception as exc:  # noqa: BLE001 — 프리로드가 깨져도 원본 HTML 로 내려보낸다
            print(f"[home] 프리로드 실패: {exc}")
            self._send_file(path)
            return
        body = html.encode("utf-8")
        ctype = "text/html; charset=utf-8"
        payload, encoded = self._encoded_body(body, ctype)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Accept-Encoding")
        if encoded:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_post_page(self, route: str) -> None:
        """GET /p/<id> · /p/<id>-<slug> — 글 1건을 서버에서 렌더링해 보낸다.

        비공개·초안·없는 글은 404(같은 404 화면) — 상태를 숨기지 않고 정직하게 알린다.
        """
        post_id = post_route_id(route)
        post = load_public_post(post_id) if post_id else None
        if not post:
            body = POST_NOT_FOUND_HTML.encode("utf-8")
            payload, encoded = self._encoded_body(body, "text/html; charset=utf-8")
            self.send_response(404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Robots-Tag", "noindex, follow")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Vary", "Accept-Encoding")
            if encoded:
                self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)
            return
        try:
            with db.session() as conn:
                related = db.list_posts(conn, limit=5)
                member = self._member_user(conn)
                tier = p2.tier_of(member)
                candidates = db.list_posts(conn, limit=300)
                community = {} if config.ONE_WAY_MODE else _community_payload(conn, post_id)
                member_name = db.display_name(member) if member else None
            past_cases = (history_insights.build_cases(post, [dict(p) for p in candidates])
                          if tier != p2.GUEST else [])
            html = build_post_page(post, related=related, tier=tier, past_cases=past_cases,
                                   community=community, member_name=member_name)
            html = inject_meta_pixel(html)
        except Exception as exc:  # noqa: BLE001 — 템플릿이 깨져도 글 주소가 500 으로 죽지 않게
            print(f"[post] 렌더링 실패: {exc}")
            self._send_json({"ok": False, "error": "글 화면을 만들지 못했습니다."}, 500)
            return
        body = html.encode("utf-8")
        ctype = "text/html; charset=utf-8"
        payload, encoded = self._encoded_body(body, ctype)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Accept-Encoding")
        if encoded:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_ssr_page(self, name: str, kind: str) -> None:
        """정적 HTML 한 장에 v96 날짜·시각 고정 SEO 스니펫을 서버에서 박아 보낸다.

        브리핑·계산기처럼 한 장짜리 페이지도 검색엔진이 JS 없이 첫 문단을 읽을 수 있게 한다.
        보정이 실패하면 원본 파일을 그대로 내려보낸다(화면이 깨지지 않게).
        """
        path = config.PUBLIC_DIR / name
        if not path.is_file():
            self._send_json({"ok": False, "error": "not found"}, 404)
            return
        try:
            html = seo_hub.augment_page(path.read_text(encoding="utf-8"), kind)
        except Exception as exc:  # noqa: BLE001 — 보정 실패 시 원본
            print(f"[seo] {name} 렌더링 실패: {exc}")
            self._send_file(path)
            return
        body = html.encode("utf-8")
        ctype = "text/html; charset=utf-8"
        payload, encoded = self._encoded_body(body, ctype)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Accept-Encoding")
        if encoded:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_hub_index(self) -> None:
        """GET /disclosure — 공시 유형 허브 6종의 목차(내부 링크·검색 유입)."""
        try:
            html = seo_hub.render_hub_index()
        except Exception as exc:  # noqa: BLE001 — 목차가 깨져도 500 을 내지 않는다
            print(f"[seo] 허브 목차 렌더링 실패: {exc}")
            self._send_json({"ok": False, "error": "공시 허브를 만들지 못했습니다."}, 500)
            return
        body = html.encode("utf-8")
        ctype = "text/html; charset=utf-8"
        payload, encoded = self._encoded_body(body, ctype)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Accept-Encoding")
        if encoded:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_hub_page(self, route: str) -> None:
        """GET /disclosure/<slug> · /disclosures/<slug> — 공시 유형별 검색 허브(v96).

        모르는 유형은 404(같은 안내 화면). canonical 은 언제나 /disclosure/<slug>.
        """
        slug = route.rstrip("/").rsplit("/", 1)[-1]
        html = seo_hub.render_hub(slug) if slug in seo_hub.HUBS else None
        if not html:
            body = POST_NOT_FOUND_HTML.encode("utf-8")
            payload, encoded = self._encoded_body(body, "text/html; charset=utf-8")
            self.send_response(404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Robots-Tag", "noindex, follow")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Vary", "Accept-Encoding")
            if encoded:
                self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)
            return
        body = html.encode("utf-8")
        ctype = "text/html; charset=utf-8"
        payload, encoded = self._encoded_body(body, ctype)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Accept-Encoding")
        if encoded:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_file(self, path: Path, no_store: bool = False) -> None:
        if not path.is_file():
            self._send_json({"ok": False, "error": "not found"}, 404)
            return
        import mimetypes

        data = path.read_bytes()
        # v76 — 공개 페이지에만 메타 픽셀을 주입한다(관리자 콘솔·오프라인 껍데기 제외).
        if path.suffix == ".html" and path.name in META_PIXEL_PAGES:
            try:
                data = inject_meta_pixel(data.decode("utf-8")).encode("utf-8")
            except UnicodeDecodeError:
                pass
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        if path.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        if path.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        payload, encoded = self._encoded_body(data, ctype)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Vary", "Accept-Encoding")
        if encoded:
            self.send_header("Content-Encoding", "gzip")
        if no_store:
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
        elif path.suffix in (".html",):
            self.send_header("Cache-Control", "no-cache")
        else:
            self.send_header("Cache-Control", "public, max-age=600")
        refresh = self._admin_refresh_header()
        if refresh:
            self.send_header("Set-Cookie", refresh)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_text(self, text: str, content_type: str = "text/plain; charset=utf-8",
                   cache: str = "public, max-age=600") -> None:
        """sitemap.xml · robots.txt 같은 생성 텍스트."""
        body = text.encode("utf-8")
        payload, encoded = self._encoded_body(body, content_type)
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Accept-Encoding")
        if encoded:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_media(self, path: Path) -> None:
        """영상 정적 파일 — Range 요청(206)까지 지원한다.

        Meta(인스타 릴스)가 video_url 을 내려받을 때와 브라우저 재생(탐색)이 모두 Range 를 쓴다.
        전체를 메모리에 올리지 않고 필요한 구간만 스트리밍한다.
        """
        import mimetypes

        if not path.is_file():
            self._send_json({"ok": False, "error": "not found"}, 404)
            return
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".mp4":
            ctype = "video/mp4"

        start, end = 0, size - 1
        partial = False
        raw_range = (self.headers.get("Range") or "").strip()
        if raw_range.startswith("bytes="):
            spec = raw_range[len("bytes="):].split(",")[0].strip()  # 다중 범위는 첫 구간만
            first, _, second = spec.partition("-")
            try:
                if first == "":  # bytes=-500 → 마지막 500바이트
                    length = int(second)
                    if length > 0:
                        start, end = max(0, size - length), size - 1
                        partial = True
                else:
                    start = int(first)
                    end = int(second) if second else size - 1
                    partial = True
            except ValueError:
                partial = False
        if partial:
            if start >= size or start < 0 or end < start:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            end = min(end, size - 1)
            length = end - start + 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            length = size
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "public, max-age=600")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with path.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    # ----------------------------------------------------------- 운영자 인증
    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == ADMIN_COOKIE:
                return value.strip()
        return ""

    def _admin_refresh_header(self) -> str | None:
        """이번 요청에서 세션이 연장됐으면 내려보낼 Set-Cookie 값."""
        return getattr(self, "_admin_cookie_refresh", None)

    def _is_admin(self) -> bool:
        """어드민 세션 확인 — 30일 sliding renewal 이 걸리면 쿠키를 다시 내려보낸다."""
        token = self._cookie_token()
        result = admin_session_check(token)
        if result["ok"] and result["renewed"]:
            self._admin_cookie_refresh = self._admin_cookie(token)
        return result["ok"]

    def _require_admin(self) -> bool:
        if self._is_admin():
            return True
        self._send_json({"ok": False, "error": "운영자 로그인이 필요합니다.", "login": "/admin/"}, 401)
        return False

    def _cross_origin(self) -> bool:
        """브라우저가 붙인 Origin 이 현재 Host 와 다르면 상태 변경 요청을 거부한다."""
        origin = (self.headers.get("Origin") or "").strip()
        if not origin or origin == "null":
            return bool(origin)
        try:
            return urlparse(origin).netloc != (self.headers.get("Host") or "").strip()
        except Exception:  # noqa: BLE001
            return True

    def _admin_cookie(self, token: str | None) -> str:
        parts = [f"{ADMIN_COOKIE}={token}" if token else f"{ADMIN_COOKIE}=",
                 "Path=/", "HttpOnly", "SameSite=Lax"]
        parts.append(f"Max-Age={ADMIN_SESSION_TTL}" if token else "Max-Age=0")
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        if proto == "https":
            parts.append("Secure")
        return "; ".join(parts)

    def _client_ip(self) -> str:
        """신뢰 프록시 뒤에서 실제 클라이언트 IP — X-Forwarded-For 왼쪽 값은 믿지 않는다."""
        return resolve_client_ip(
            self.client_address[0],
            self.headers.get("X-Forwarded-For"),
            self.headers.get("X-Real-IP"),
        )

    def _member_cookie(self, token: str | None, max_age: int | None = None) -> str:
        """회원 세션 쿠키(HttpOnly · SameSite=Lax). 기본 30일 · 허용 번호는 더 길게(최대 400일)."""
        parts = [f"{MEMBER_COOKIE}={token}" if token else f"{MEMBER_COOKIE}=",
                 "Path=/", "HttpOnly", "SameSite=Lax"]
        if token:
            parts.append(f"Max-Age={int(max_age) if max_age is not None else MEMBER_SESSION_TTL}")
        else:
            parts.append("Max-Age=0")
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        if proto == "https":
            parts.append("Secure")
        return "; ".join(parts)

    def _cookie_value(self, name: str) -> str | None:
        raw = self.headers.get("Cookie") or ""
        for chunk in raw.split(";"):
            key, _, value = chunk.strip().partition("=")
            if key == name:
                return value
        return None

    def _voter_cookie(self, token: str | None) -> str:
        """1인 1표 식별 쿠키 — 서버가 서명해 발급한다(HttpOnly)."""
        parts = [f"{VOTER_COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Lax",
                 f"Max-Age={VOTER_COOKIE_TTL}"]
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        if proto == "https":
            parts.append("Secure")
        return "; ".join(parts)

    def _voter_identity(self) -> tuple[str, str | None]:
        """(투표자 키, 새로 발급할 쿠키 또는 None). 본문 token 은 쓰지 않는다."""
        current = self._cookie_value(VOTER_COOKIE)
        if read_voter_token(current):
            return voter_key_for(self._client_ip(), current, self.headers.get("User-Agent")), None
        # 쿠키가 없으면 (IP+UA+날짜) 고정값을 서명해 발급한다 — 쿠키를 지워도 같은 신원.
        seed = anonymous_voter_seed(self._client_ip(), self.headers.get("User-Agent"))
        issued = make_voter_token(seed)
        return (voter_key_for(self._client_ip(), issued, self.headers.get("User-Agent")),
                self._voter_cookie(issued))

    def _member_user(self, conn):
        """쿠키(서명·30일)로 로그인한 회원을 찾는다. 없으면 None."""
        token = self._cookie_value(MEMBER_COOKIE)
        user_id = read_member_token(token)
        if not user_id:
            return None
        return db.get_user_by_id(conn, user_id)

    def _persistent_member_cookie(self, user: dict | None) -> str | None:
        """장기 로그인 허용 번호의 세션 슬라이딩 갱신 — 새 쿠키 문자열 또는 None.

        · 토큰 발급 시각(=expires - PERSISTENT_LOGIN_TTL)에서 24시간이 지났거나
          남은 TTL 이 PERSISTENT_LOGIN_TTL 의 80% 미만이면 새 토큰·장기 쿠키를 내려준다.
        · 일반 회원(허용 목록 밖)에게는 아무것도 하지 않는다(기존 30일 동작 그대로).
        """
        if not is_persistent_login_user(user):
            return None
        claims = read_member_token_claims(self._cookie_value(MEMBER_COOKIE))
        if not claims or int(claims["user_id"]) != int(user["id"]):
            return None
        ttl, cookie_max_age = member_session_ttl_for(user)
        now = int(time.time())
        expires = int(claims["expires"])
        issued_at = expires - ttl
        remaining = expires - now
        renew_after = int(getattr(config, "PERSISTENT_LOGIN_RENEW_INTERVAL", 24 * 3600) or 0)
        if (now - issued_at) < renew_after and remaining >= int(ttl * 0.8):
            return None
        token = make_member_token(int(user["id"]), ttl=ttl)
        return self._member_cookie(token, max_age=cookie_max_age)

    def _member_blocked(self, phone: str | None = None) -> bool:
        """비밀번호 시도 횟수 제한(IP + 전화번호) — 문자 비용은 없지만 무작위 대입은 막는다."""
        ip = self._client_ip()
        now = time.time()
        key = str(phone or "").strip()
        with _member_login_lock:
            hits = [t for t in _member_login_fails.get(ip, []) if now - t < MEMBER_LOGIN_WINDOW]
            _member_login_fails[ip] = hits
            if len(hits) >= MEMBER_LOGIN_MAX_FAILS:
                return True
            if key:
                phone_hits = [t for t in _member_login_phone_fails.get(key, [])
                              if now - t < MEMBER_LOGIN_PHONE_WINDOW]
                _member_login_phone_fails[key] = phone_hits
                return len(phone_hits) >= MEMBER_LOGIN_PHONE_MAX_FAILS
            return False
    
    def _record_member_fail(self, phone: str | None = None) -> None:
        key = str(phone or "").strip()
        with _member_login_lock:
            ip = self._client_ip()
            _member_login_fails.setdefault(ip, []).append(time.time())
            if key:
                _member_login_phone_fails.setdefault(key, []).append(time.time())
    
    def _clear_member_fails(self, phone: str | None = None) -> None:
        key = str(phone or "").strip()
        with _member_login_lock:
            _member_login_fails.pop(self._client_ip(), None)
            if key:
                _member_login_phone_fails.pop(key, None)

    def _login_blocked(self) -> bool:
        """IP 기준 + 전역(계정) 기준 잠금 — IP 를 회전해도 막힌다."""
        ip = self._client_ip()
        now = time.time()
        with _admin_lock:
            if now < _admin_lock_until:
                return True
            hits = [t for t in _admin_login_fails.get(ip, []) if now - t < ADMIN_LOGIN_WINDOW]
            if hits:
                _admin_login_fails[ip] = hits
            else:
                _admin_login_fails.pop(ip, None)
            return len(hits) >= ADMIN_LOGIN_MAX_FAILS

    def _login_retry_after(self) -> int:
        with _admin_lock:
            return max(0, int(round(_admin_lock_until - time.time()))) if _admin_lock_until else 0

    def _record_login_fail(self) -> None:
        ip = self._client_ip()
        now = time.time()
        global _admin_lock_until, _admin_lock_level
        with _admin_lock:
            hits = [t for t in _admin_login_fails.get(ip, []) if now - t < ADMIN_LOGIN_WINDOW]
            hits.append(now)
            _admin_login_fails[ip] = hits
            # 전역 실패 — 같은 순간 여러 IP 로 퍼붓는 시도도 여기서 누적된다.
            recent = [t for t in _admin_login_global_fails if now - t < ADMIN_LOGIN_GLOBAL_WINDOW]
            recent.append(now)
            _admin_login_global_fails[:] = recent
            if len(recent) >= ADMIN_LOGIN_GLOBAL_MAX_FAILS:
                _admin_lock_level += 1
                wait = min(ADMIN_LOCK_BASE_SECONDS * (2 ** (_admin_lock_level - 1)),
                           ADMIN_LOCK_MAX_SECONDS)
                _admin_lock_until = now + wait
                _admin_login_global_fails.clear()
                _admin_login_fails.clear()
                audit("login_locked", f"전역 잠금 {int(wait)}초 · 레벨 {_admin_lock_level}", ip)

    def _clear_login_fails(self) -> None:
        global _admin_lock_level
        with _admin_lock:
            _admin_login_fails.clear()
            _admin_login_global_fails.clear()
            _admin_lock_level = 0

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        # 5회차 — 진단 토큰은 접근 로그에도 남기지 않는다(토큰만으로 무료 결과 조회 가능).
        text = fmt % args
        text = re.sub(r"/api/position/(?:card/)?[A-Za-z0-9_-]{16,64}",
                      "/api/position/[token]", text)
        # 개인정보·비밀값 마스킹 — token(캘린더 구독)·phone·q(검색어)·email·code.
        text = re.sub(r"([?&])(diag|next)=[^&\s\"]*", r"\1\2=[redacted]", text)
        text = re.sub(r"([?&])(token|phone|q|email|code|signature|sig|key)=[^&\s\"]*",
                      r"\1\2=[redacted]", text)
        print(f"[web] {self.address_string()} {text}")

    def _read_json_body(self, max_bytes: int = 200_000) -> dict | None:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > max_bytes:
            return None
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    def _handle_auth_otp(self, route: str, body: dict) -> None:
        """이메일·휴대폰 인증번호 발송/확인. 발송 채널이 없으면 숨기지 않고 그대로 알린다.

        2026-12-07 v72 — 문자(SMS) 인증번호는 **가입(signup)** 과 **비밀번호 재설정(reset)** 에서만
        보낸다. 일반 로그인은 번호 + 비밀번호라 문자를 보내지 않으므로, purpose="login" 요청은
        솔라피 발송 전에 막고 비밀번호 로그인을 안내한다(문자 비용 0원).
        """
        email = authflow.normalize_email(body.get("email"))
        phone = body.get("phone")
        code = body.get("code")
        if route in ("/api/auth/send-sms-otp", "/api/auth/send-otp"):
            purpose = str(body.get("purpose") or "signup").strip().lower()
            if purpose not in OTP_PURPOSES:
                if purpose == "login":
                    self._send_json({
                        "ok": False, "code": "password_login_required",
                        "error": "로그인은 가입할 때 정한 휴대폰 번호 + 비밀번호로 합니다. 인증번호는 가입과 비밀번호 재설정에만 보냅니다.",
                        "login_url": "/?login=1", "reset_url": "/?reset=1",
                    }, 400)
                    return
                self._send_json({"ok": False, "code": "invalid_purpose",
                                 "error": "인증번호는 가입(signup)과 비밀번호 재설정(reset)에만 보낼 수 있습니다."}, 400)
                return
        if route in ("/api/auth/send-email-otp", "/api/auth/send-sms-otp", "/api/auth/send-otp"):
            # 문자·메일 발송은 요금이 나간다 — IP·전역·일일 상한을 먼저 본다.
            limited, retry_after = otp_send_status(self._client_ip())
            if limited:
                self._send_json({"ok": False, "code": "rate_limited",
                                 "error": "인증번호 요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.",
                                 "retry_after": retry_after}, 429,
                                headers={"Retry-After": str(retry_after)})
                return
            otp_send_record(self._client_ip())
        if route == "/api/auth/send-email-otp":
            result = authflow.issue(authflow.CHANNEL_EMAIL, email)
        elif route == "/api/auth/verify-email-otp":
            result = authflow.verify(authflow.CHANNEL_EMAIL, email, code)
        elif route in ("/api/auth/send-sms-otp", "/api/auth/send-otp"):
            result = authflow.issue(authflow.CHANNEL_SMS, phone, email=email)
            if result.get("ok"):
                result["purpose"] = str(body.get("purpose") or "signup").strip().lower()
        else:
            result = authflow.verify(authflow.CHANNEL_SMS, phone, code, email=email)

        if result.get("ok"):
            if route.endswith("verify-email-otp"):
                with db.session() as conn:
                    result["verification"] = authflow.verification_state(conn, email)
            elif route.endswith("verify-sms-otp"):
                # 휴대폰 인증은 번호 기준 상태를 돌려준다(이메일 없이 가입하는 흐름 포함).
                with db.session() as conn:
                    state = authflow.phone_state(conn, phone)
                    if email:
                        email_state = authflow.verification_state(conn, email)
                        state["email"] = email_state.get("email")
                        state["email_verified"] = email_state.get("email_verified")
                    result["verification"] = state
            self._send_json(result, 200)
            return

        code_name = result.get("code")
        status = 429 if code_name in ("cooldown", "rate_limited", "too_many") else 400
        if code_name == "delivery_failed":
            status = 502
        if code_name == "delivery_unconfigured":
            # 발송 수단이 없으면 성공으로 답하지 않는다(운영 기본값).
            status = 503
        self._send_json(result, status)

    # ------------------------------------------------------------ 내 알림 설정 (PR #21)
    # 로그인한 회원이 자기 알림 설정을 읽고 고친다. 쿠키가 없으면 401 (남의 설정은 건드릴 수 없다).
    def _prefs_member(self, conn, message: str | None = None):
        """쿠키로 로그인한 회원 — 없으면 401 응답을 보내고 None."""
        user = self._member_user(conn)
        if not user:
            self._send_json(
                {"ok": False, "code": "login_required",
                 "error": message or "로그인하면 내 알림 설정을 바꿀 수 있습니다."},
                401,
            )
            return None
        if str(user.get("status") or "active") != "active":
            self._send_json(
                {"ok": False, "code": "inactive_member",
                 "error": "이용이 정지된 계정입니다. 문의: whalepartners38@gmail.com"},
                403,
            )
            return None
        return user

    # ------------------------------------------------------------ 웹 푸시 (PR #35)
    def _handle_push_public_key(self) -> None:
        """브라우저 pushManager.subscribe 에 넘길 VAPID 공개키."""
        try:
            keys = push_service.load_keys()
        except Exception as exc:  # noqa: BLE001 — 키 생성 실패를 화면이 이해할 수 있게 알린다
            self._send_json({"ok": False, "code": "push_unavailable",
                             "error": f"푸시 키를 준비하지 못했습니다: {exc}"}, 503)
            return
        self._send_json({
            "ok": True,
            "public_key": keys["public_key"],
            "subject": keys["subject"],
            "key_source": keys["source"],
        }, 200)

    def _handle_push_subscribe(self, body: dict) -> None:
        """이 기기의 웹 푸시 구독을 저장하고, 로그인한 회원 번호를 연결한다."""
        if self._cross_origin():
            self._send_json({"ok": False, "code": "cross_origin",
                             "error": "cross-origin 요청은 허용하지 않습니다."}, 403)
            return
        endpoint = str(body.get("endpoint") or "").strip()
        keys = body.get("keys") if isinstance(body.get("keys"), dict) else {}
        p256dh = str((keys or {}).get("p256dh") or "").strip()
        auth = str((keys or {}).get("auth") or "").strip()
        if not endpoint.startswith("https://") or len(endpoint) > push_service.MAX_ENDPOINT_LENGTH:
            self._send_json({"ok": False, "code": "invalid_endpoint",
                             "error": "푸시 구독 주소가 올바르지 않습니다."}, 400)
            return
        if self._engagement_limited("push_subscribe"):
            return
        if not (32 <= len(p256dh) <= 300 and 8 <= len(auth) <= 100):
            self._send_json({"ok": False, "code": "invalid_keys",
                             "error": "푸시 구독 키가 올바르지 않습니다."}, 400)
            return
        user_agent = (self.headers.get("User-Agent") or "")[:200]
        with db.session() as conn:
            user = self._member_user(conn)
            phone = str((user or {}).get("phone") or "").strip() or None
            try:
                saved = db.save_push_subscription(
                    conn, endpoint, p256dh, auth, user_phone=phone, user_agent=user_agent,
                )
            except ValueError as exc:
                self._send_json({"ok": False, "code": "invalid_subscription",
                                 "error": str(exc)}, 400)
                return
            active_count = db.count_push_subscriptions(conn, active_only=True)
        engagement_rate_record("push_subscribe", self._client_ip())
        self._send_json({
            "ok": True,
            "subscribed": True,
            "endpoint_tail": endpoint[-12:],
            "phone_linked": bool(saved.get("user_phone")),
            "created_at": saved.get("created_at"),
            "active_subscriptions": active_count,
            "message": "이 기기의 푸시 알림을 켰습니다.",
        }, 200)

    def _handle_push_test(self, body: dict) -> None:
        """이 기기 구독으로 테스트 푸시 1건을 즉시 보낸다."""
        if self._cross_origin():
            self._send_json({"ok": False, "code": "cross_origin",
                             "error": "cross-origin 요청은 허용하지 않습니다."}, 403)
            return
        endpoint = str(body.get("endpoint") or "").strip()
        if self._engagement_limited("push_test"):
            return
        with db.session() as conn:
            user = self._member_user(conn)
            phone = str((user or {}).get("phone") or "").strip() or None
            if not endpoint and not phone:
                self._send_json({"ok": False, "code": "endpoint_required",
                                 "error": "이 기기의 푸시 구독 주소가 필요합니다."}, 400)
                return
            if endpoint:
                row = db.get_push_subscription(conn, endpoint)
                if not row:
                    self._send_json({"ok": False, "code": "not_subscribed",
                                     "error": "이 기기의 푸시 구독을 찾지 못했습니다. 푸시 알림을 먼저 켜 주세요."}, 404)
                    return
                owner = str(row.get("user_phone") or "").strip()
                if owner and phone and owner != phone:
                    self._send_json({"ok": False, "code": "not_owner",
                                     "error": "내 계정으로 연결된 구독이 아닙니다."}, 403)
                    return
            result = push_service.send_test_push(conn, endpoint=endpoint or None, phone=phone)
        engagement_rate_record("push_test", self._client_ip())
        status = 200 if result.get("ok") else 404 if result.get("code") == "not_subscribed" else 502
        self._send_json(result, status)

    def _handle_preferences_get(self) -> None:
        with db.session() as conn:
            user = self._prefs_member(conn)
            if not user:
                return
            prefs = db.member_preferences(user)
        self._send_json({"ok": True, "preferences": prefs, "member": True}, 200)

    def _handle_my_alerts_get(self) -> None:
        """내 알림 이력: 로그인한 회원 번호로 나간 최근 발송 기록 10건 (PR #23 · 속보 PR #24)."""
        with db.session() as conn:
            user = self._prefs_member(conn, message="로그인하면 최근 알림 이력을 볼 수 있습니다.")
            if not user:
                return
            logs = db.list_alert_logs_by_phone(conn, str(user.get("phone") or ""),
                                               limit=db.MY_ALERT_LIMIT)
        alerts = [_my_alert_json(item) for item in logs]
        self._send_json({
            "ok": True, "member": True, "count": len(alerts), "limit": db.MY_ALERT_LIMIT,
            "alerts": alerts, "empty_text": db.ALERT_EMPTY_TEXT,
        }, 200)

    def _handle_preferences_patch(self, body: dict | None = None) -> None:
        if self._cross_origin():
            self._send_json({"ok": False, "code": "cross_origin",
                             "error": "cross-origin 요청은 허용하지 않습니다."}, 403)
            return
        if body is None:
            # PATCH 는 본문을 여기서 읽는다. POST 는 do_POST 가 이미 읽은 본문을 넘긴다(두 번 읽으면 멈춘다).
            body = self._read_json_body()
        if body is None:
            self._send_json({"ok": False, "error": "JSON 본문이 필요합니다."}, 400)
            return
        with db.session() as conn:
            user = self._prefs_member(conn)
            if not user:
                return
            current = db.member_preferences(user)
            # ---- 관심종목: 가입 화면과 같은 목록만, 중복 없이, 최대 10개
            raw_watch = body.get("watchlist")
            watchlist = None
            if raw_watch is not None:
                if not isinstance(raw_watch, list):
                    self._send_json({"ok": False, "code": "invalid_watchlist",
                                     "error": "관심종목은 배열로 보내 주세요."}, 400)
                    return
                cleaned: list[str] = []
                for item in raw_watch:
                    key = str(item or "").strip()
                    if key and key not in cleaned:
                        cleaned.append(key)
                unknown = [a for a in cleaned if a not in config.WATCHLIST_ASSETS]
                if unknown:
                    self._send_json({"ok": False, "code": "invalid_watchlist",
                                     "error": "지원하지 않는 관심종목입니다.",
                                     "unknown": unknown, "allowed": config.WATCHLIST_ASSETS},
                                    400)
                    return
                if len(cleaned) > MEMBER_WATCHLIST_MAX:
                    self._send_json({"ok": False, "code": "too_many_assets",
                                     "error": f"관심종목은 최대 {MEMBER_WATCHLIST_MAX}개까지 고를 수 있습니다."},
                                    400)
                    return
                watchlist = cleaned
            # ---- 알림 등급: S_only / S_and_A
            threshold = None
            raw_threshold = body.get("alert_threshold")
            if raw_threshold is not None:
                candidate = str(raw_threshold or "").strip()
                if candidate not in db.ALERT_THRESHOLDS:
                    self._send_json({"ok": False, "code": "invalid_threshold",
                                     "error": "알림 등급은 S만 또는 S+A 중에서 골라 주세요.",
                                     "allowed": list(db.ALERT_THRESHOLDS)}, 400)
                    return
                threshold = candidate
            # ---- 야간 문자: 켜기/끄기 (문자열 true/false 도 받아 준다)
            sms_enabled = None
            if body.get("sms_enabled") is not None:
                raw_sms = body.get("sms_enabled")
                if isinstance(raw_sms, bool):
                    sms_enabled = raw_sms
                elif str(raw_sms).strip().lower() in ("true", "1", "yes", "on"):
                    sms_enabled = True
                elif str(raw_sms).strip().lower() in ("false", "0", "no", "off"):
                    sms_enabled = False
                else:
                    self._send_json({"ok": False, "code": "invalid_sms_enabled",
                                     "error": "야간 문자 설정은 켜기 또는 끄기 중 하나입니다."}, 400)
                    return
            # ---- 닉네임: 헤더에 보일 이름 (선택 · 20자 이내 · 빈 값은 지우기)
            nickname = None
            if "nickname" in body:
                raw_nick = body.get("nickname")
                nickname = "" if raw_nick is None else str(raw_nick).strip()
                if len(nickname) > MEMBER_NICKNAME_MAX:
                    self._send_json({"ok": False, "code": "nickname_too_long",
                                     "error": f"닉네임은 {MEMBER_NICKNAME_MAX}자 이내로 입력해 주세요."}, 400)
                    return
            # ---- 발송 방식: instant(실시간) / daily_digest(하루 한 번 요약)
            delivery_mode = None
            if body.get("delivery_mode") is not None:
                candidate = str(body.get("delivery_mode") or "").strip()
                if candidate not in db.DELIVERY_MODES:
                    self._send_json({"ok": False, "code": "invalid_delivery_mode",
                                     "error": "발송 방식은 실시간 또는 하루 한 번 요약 중에서 골라 주세요.",
                                     "allowed": list(db.DELIVERY_MODES)}, 400)
                    return
                delivery_mode = candidate
            # ---- 조용 시간: {enabled, start, end} — enabled=false 면 지금처럼 언제나 받는다.
            quiet_start = None
            quiet_end = None
            raw_quiet = body.get("quiet_hours")
            if raw_quiet is not None:
                if not isinstance(raw_quiet, dict):
                    self._send_json({"ok": False, "code": "invalid_quiet_hours",
                                     "error": "조용 시간은 {enabled, start, end} 형식으로 보내 주세요."}, 400)
                    return
                start = str(raw_quiet.get("start") or db.DEFAULT_QUIET_START).strip()
                end = str(raw_quiet.get("end") or db.DEFAULT_QUIET_END).strip()
                if db.normalize_hhmm(start, "") == "" or db.normalize_hhmm(end, "") == "":
                    self._send_json({"ok": False, "code": "invalid_quiet_hours",
                                     "error": "조용 시간은 00:00~23:59 사이 HH:MM 형식이어야 합니다."}, 400)
                    return
                start = db.normalize_hhmm(start, db.DEFAULT_QUIET_START)
                end = db.normalize_hhmm(end, db.DEFAULT_QUIET_END)
                if start == end:
                    self._send_json({"ok": False, "code": "invalid_quiet_hours",
                                     "error": "조용 시간의 시작과 끝이 같으면 구간을 정할 수 없습니다."}, 400)
                    return
                enabled = bool(raw_quiet.get("enabled"))
                quiet_start, quiet_end = start, end
                # 기존 '야간 알림 수신'과 같은 뜻으로 맞춘다(enabled = 야간 수신 끔).
                sms_enabled = not enabled
            if watchlist is None and threshold is None and sms_enabled is None and nickname is None \
                    and delivery_mode is None and quiet_start is None and quiet_end is None:
                self._send_json({"ok": True, "preferences": current, "changed": False,
                                 "message": "바뀐 설정이 없습니다."}, 200)
                return
            prefs = db.update_member_preferences(
                conn, int(user["id"]), watchlist=watchlist, sms_enabled=sms_enabled,
                alert_threshold=threshold, nickname=nickname,
                delivery_mode=delivery_mode, quiet_start=quiet_start, quiet_end=quiet_end,
            )
        self._send_json({"ok": True, "preferences": prefs, "changed": True,
                         "message": "내 알림 설정을 저장했습니다."}, 200)

    # ------------------------------------------------------------ 아침 브리핑 · 단방향 봇 (PR #44)
    def _handle_briefing_member(self, route: str, body: dict | None = None) -> None:
        if self._cross_origin():
            self._send_json({"ok": False, "code": "cross_origin",
                             "error": "cross-origin 요청은 허용하지 않습니다."}, 403)
            return
        body = body if isinstance(body, dict) else {}
        with db.session() as conn:
            user = self._member_user(conn)
            if not user:
                self._send_json({"ok": False, "code": "login_required",
                                 "error": "로그인 후 이용할 수 있습니다.",
                                 "signup_url": "signup.html"}, 401)
                return
            if route == "/api/briefing/checkin":
                item = str(body.get("item") or "").strip()
                if item not in db.BRIEFING_CHECK_ITEMS:
                    self._send_json({"ok": False, "code": "invalid_item",
                                     "error": "확인 항목은 일정·공시·지표 세 가지입니다.",
                                     "allowed": list(db.BRIEFING_CHECK_ITEMS)}, 400)
                    return
                raw_checked = body.get("checked", True)
                if isinstance(raw_checked, bool):
                    checked = raw_checked
                else:
                    checked = str(raw_checked).strip().lower() not in ("false", "0", "no", "off")
                day = config.iso_kst()[:10]
                checks = db.set_briefing_check(conn, int(user["id"]), day, item, checked)
                streak = db.briefing_streak(conn, int(user["id"]))
                self._send_json({"ok": True, "date_kst": day, "checks": checks,
                                 "all_done": all(checks.values()),
                                 "streak": streak,
                                 "streak_badge": briefing._streak_badge(streak),
                                 "message": "오늘 확인을 기록했습니다."}, 200)
                return
            if route == "/api/briefing/subscribe":
                raw = body.get("subscribed", True)
                subscribed = raw if isinstance(raw, bool) else \
                    str(raw).strip().lower() not in ("false", "0", "no", "off")
                updated = db.set_briefing_subscription(conn, int(user["id"]), subscribed)
                linked = bool(str(updated.get("telegram_chat_id") or "").strip())
                self._send_json({
                    "ok": True, "subscribed": subscribed, "telegram_linked": linked,
                    "telegram_configured": telegram_alerts.configured(),
                    "message": ("아침 브리핑을 신청했습니다. 텔레그램을 연결하면 매일 아침 이 대화로 보내 드립니다."
                                if subscribed else "아침 브리핑 신청을 해제했습니다."),
                }, 200)
                return
            # /api/me/telegram-link — 30분·1회용 연결 링크
            if not telegram_alerts.configured():
                self._send_json({"ok": False, "code": "telegram_unconfigured",
                                 "error": "텔레그램 봇이 아직 설정되지 않았습니다. 고객지원으로 알려 주시면 연결해 드립니다.",
                                 "help_url": "https://t.me/claredex_kr"}, 503)
                return
            token = telegram_alerts.new_link_token()
            link = db.create_telegram_link(conn, int(user["id"]), token)
            self._send_json({
                "ok": True,
                "deep_link": telegram_alerts.deep_link(token),
                "expires_at": link["expires_at"],
                "expires_in_minutes": db.TELEGRAM_LINK_TTL_MINUTES,
                "bot_username": telegram_alerts.bot_username(),
                "already_linked": bool(str(user.get("telegram_chat_id") or "").strip()),
            }, 200)

    def _handle_telegram_webhook(self, route: str, body: dict | None = None) -> None:
        secret = telegram_alerts.webhook_secret()
        supplied = route[len("/api/telegram/webhook"):].strip("/")
        if not secret or not hmac.compare_digest(str(supplied), str(secret)):
            self._send_json({"ok": False, "error": "forbidden"}, 403)
            return
        with db.session() as conn:
            result = telegram_alerts.webhook_payload(conn, body if isinstance(body, dict) else {})
        # 텔레그램은 200 을 받아야 재전송을 멈춘다 — 처리 결과는 본문에 남긴다.
        self._send_json({"ok": True, **result}, 200)

    # ------------------------------------------------------------ GET
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        route = unquote(parsed.path)
        qs = parse_qs(parsed.query)

        # 공개 페이지를 긁어 가는 봇은 방문자로 세지 않고, 차단 카운터에만 남긴다.
        if route in ("", "/", "/index.html", "/signup", "/signup/", "/signup.html"):
            self._note_bot_hit(route or "/")

        if route == "/api/ticker":
            self._send_json(get_ticker(), 200)
            return
        if route == "/api/market":
            # 가입 화면이 김프·공포탐욕·롱비율 현재 수치와 지표 프리셋을 그릴 때 쓴다.
            self._send_json(get_market_payload(), 200)
            return
        if route == "/api/gauge":
            # v95 — 상단 실시간 게이지 바 + 알림 종. 15~30초마다 이 응답만 다시 받는다.
            self._send_json(gauge_payload(), 200)
            return
        if route in ("/api/chart/klines", "/api/chart/analysis", "/api/chart/heatmap", "/api/chart/tickers"):
            # v99 — /chart 자동 파동 차트: 캔들 시세와 규칙 기반 분석 결과(10초 TTL 캐시 공유)
            # v100 — /api/chart/heatmap: 1h 캔들 KST 요일×시각 변동폭·거래량 히트맵(300초 TTL)
            # v101 — /api/chart/tickers: WebSocket 차단 환경용 2초 폴백 티커(1.5초 TTL)
            if route == "/api/chart/klines":
                self._handle_chart_klines(qs)
            elif route == "/api/chart/analysis":
                self._handle_chart_analysis(qs)
            elif route == "/api/chart/tickers":
                self._handle_chart_tickers(qs)
            else:
                self._handle_chart_heatmap(qs)
            return
        if route == "/api/market/history-insights":
            # v70 잠금 보상 — 비회원은 미리보기(구간·횟수)만, 회원 세션에만 실제 수치·사례.
            # 잠긴 수치는 비회원 응답 본문에 한 글자도 넣지 않는다.
            with db.session() as conn:
                tier = p2.tier_of(self._member_user(conn))
            insight = history_insights.market_insight()
            summary = history_insights.market_insight_summary(insight, None)
            if tier == p2.GUEST:
                self._send_json({"ok": True, "locked": True, "tier": tier,
                                 "preview": {"fng": summary.get("fng"),
                                             "band": summary.get("band"),
                                             "n": summary.get("n"),
                                             "teaser": summary.get("teaser")}}, 200)
                return
            self._send_json({"ok": True, "locked": False, "tier": tier,
                             "insight": insight}, 200)
            return
        if route == "/api/market/quote":
            # 포지션 확인 폼의 현재가 자동 채움 — 종목·거래소별 실시간 시세(실패 시 캐시 환산).
            self._handle_market_quote(qs)
            return
        if route == "/api/position/today":
            # 5회차 — 실제 진단 누적 건수(10건 미만이면 화면에서 숨김). 익명 집계만 내려준다.
            with db.session() as conn:
                count = db.position_today_count(conn)
                total = db.position_total_count(conn)
            self._send_json({"ok": True, "today": count, "total": total,
                             "min": db.POSITION_COUNT_MIN}, 200)
            return
        position_card = re.fullmatch(r"/api/position/card/([A-Za-z0-9_-]{16,64})\.png", route)
        if position_card:
            self._send_position_card(position_card.group(1))
            return
        position_get = re.fullmatch(r"/api/position/([A-Za-z0-9_-]{16,64})", route)
        if position_get:
            with db.session() as conn:
                user = self._member_user(conn)
                row = db.get_position_diag(conn, position_get.group(1))
            if not row:
                self._send_json({"ok": False, "code": "not_found",
                                 "error": "진단을 찾지 못했습니다. 다시 진단해 주세요."}, 404)
                return
            self._send_json(self._position_result_json(row, bool(user)), 200)
            return
        if route == "/api/alerts":
            # P0-6: 세션 전용. 쿼리 phone 파라미터는 받지 않는다(번호만으로 가입 여부를 알 수 없게).
            #   쿠키가 없으면 가입 여부와 무관하게 같은 401 한 가지만 돌려준다.
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "unauthorized",
                                     "error": "로그인이 필요합니다."}, 401)
                    return
                phone = authflow.normalize_phone(user.get("phone"))
                rule = db.get_active_alert_rule(conn, phone) if phone else None
                history = (db.list_alert_rules_by_phone(conn, phone, include_inactive=True)[:5]
                           if phone else [])
            self._send_json({
                "ok": True, "member": True,
                "phone": db.mask_phone(phone) if phone else None,
                "phone_verified": bool(user.get("phone_verified")),
                "alert_rule": _alert_rule_json(rule),
                "rules": [_alert_rule_json(r) for r in history],
                "metrics": {k: {"label": config.alert_metric_label(k),
                                 "operator_options": list(config.ALERT_OPERATORS),
                                 "min": v["min"], "max": v["max"], "unit": v["unit"]}
                            for k, v in config.ALERT_METRICS.items()},
            }, 200)
            return
        if route == "/api/signup-proof":
            # v90 가입 화면 '체험 먼저' 카드 — 번호를 받기 전에 실제 가치 1건을 그대로 보여 준다.
            self._send_json(signup_proof_payload(), 200)
            return
        if route == "/api/posts":
            category = (qs.get("category") or [None])[0]
            tag = (qs.get("tag") or [None])[0]
            q = (qs.get("q") or [None])[0]
            importance = (qs.get("importance") or [None])[0]
            # 거래소 공지 레이더(PR #42): topic=exchange-notice 로 업비트·빗썸·바이낸스 공지만 모은다.
            topic = (qs.get("topic") or [None])[0]
            if topic and not re.fullmatch(r"[a-z0-9-]{1,40}", str(topic)):
                self._send_json({"ok": False, "error": "topic 형식이 올바르지 않습니다."}, 400)
                return
            try:
                limit = max(1, min(int((qs.get("limit") or ["50"])[0]), 200))
            except ValueError:
                limit = 50
            with db.session() as conn:
                tier = p2.tier_of(self._member_user(conn))
                posts = db.list_posts(conn, category=category, tag=tag, q=q, limit=limit,
                                      importance=importance, topic=topic)
                counts = db.engagement_counts(conn, [int(p["id"]) for p in posts])
            items = []
            for post in posts:
                item = _gated_public_post_json(post, tier)
                item.update(_public_engagement_counts(
                    counts.get(int(post["id"]), {"reaction_count": 0, "comment_count": 0})))
                items.append(item)
            self._send_json({"ok": True, "count": len(items), "tier": tier, "posts": items})
            return
        if route == "/api/plaza":
            # v102 단방향 정보 제공 — 한 줄 광장 읽기·쓰기 모두 차단.
            if config.ONE_WAY_MODE:
                self._send_json(one_way_block_payload("plaza"), 403)
                return
            # 종목별 한줄 광장 — 읽기는 누구나, 쓰기는 휴대폰 인증 회원.
            symbol = (qs.get("symbol") or [db.PLAZA_SYMBOLS[0]])[0]
            with db.session() as conn:
                member = self._member_user(conn)
                payload = _plaza_payload(conn, symbol, member)
            self._send_json({"ok": True, **payload}, 200)
            return
        # v102 단방향 정보 제공 — 댓글·투표의 공개 읽기 경로도 403 one_way_mode.
        if config.ONE_WAY_MODE:
            if _post_id_from_route(route, "/comments") is not None:
                self._send_json(one_way_block_payload("comments"), 403)
                return
            if _post_id_from_route(route, "/votes") is not None:
                self._send_json(one_way_block_payload("votes"), 403)
                return
        engagement_post_id = _post_id_from_route(route, "/engagement")
        if engagement_post_id is not None:
            # v102 단방향 정보 제공 — 댓글·투표가 섞인 engagement 읽기 경로도 차단.
            if config.ONE_WAY_MODE:
                self._send_json(one_way_block_payload("community"), 403)
                return
            # 상세 모달·글 페이지: 반응 집계 + 1초 관점 투표 + 댓글·대댓글 한 번에
            key, voter_cookie = self._voter_identity()
            with db.session() as conn:
                if not db.post_exists(conn, engagement_post_id):
                    self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                    return
                payload = _community_payload(conn, engagement_post_id, key)
            self._send_json({"ok": True, **payload}, 200,
                            cookies=[voter_cookie] if voter_cookie else None)
            return
        # 반응(도움됨·원문 확인함·관심종목) 집계만 읽는 공개 경로 — 단방향 모드에서도 유지.
        reaction_get_id = _post_id_from_route(route, "/reactions")
        if reaction_get_id is not None:
            with db.session() as conn:
                if not db.post_exists(conn, reaction_get_id):
                    self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                    return
                reactions = db.reaction_counts(conn, reaction_get_id)
            self._send_json({"ok": True, "post_id": reaction_get_id,
                             "reactions": reactions}, 200)
            return
        past_cases_route = re.fullmatch(r"/api/posts/(\d{1,12})/past-cases", route)
        if past_cases_route:
            # v70 잠금 보상 — 이 글과 같은 유형의 과거 사례. 비회원은 세부 수치 없이 잠금만.
            post_id = int(past_cases_route.group(1))
            post = load_public_post(post_id)
            if not post:
                self._send_json({"ok": False, "code": "not_found",
                                 "error": "해당 글이 없거나 공개되지 않았습니다."}, 404)
                return
            with db.session() as conn:
                tier = p2.tier_of(self._member_user(conn))
                candidates = db.list_posts(conn, limit=300) if tier != p2.GUEST else []
            if tier == p2.GUEST:
                self._send_json({"ok": True, "locked": True, "tier": tier,
                                 "teaser": "같은 유형의 공시·속보가 나온 뒤 1일·3일 실제 흐름",
                                 "cta": "휴대폰 인증(10초)으로 과거 사례 열기 →",
                                 "signup": f"/signup.html?from=post&next=/p/{post_id}&cta_id=post_cases"}, 200)
                return
            cases = history_insights.build_cases(post, [dict(p) for p in candidates])
            self._send_json({"ok": True, "locked": False, "tier": tier,
                             "count": len(cases), "cases": cases,
                             "note": "과거 사례이며 미래를 예측하지 않습니다"}, 200)
            return
        if re.fullmatch(r"/api/posts/\d+", route):
            # 글 1건 공개 API (PR #41) — 공개 글만, 내부 필드(품질 플래그·원문 해시·품질 점수)는 뺀다.
            post_id = int(route.rsplit("/", 1)[-1])
            post = load_public_post(post_id)
            if not post:
                self._send_json({"ok": False, "code": "not_found",
                                 "error": "해당 글이 없거나 공개되지 않았습니다."}, 404)
                return
            with db.session() as conn:
                tier = p2.tier_of(self._member_user(conn))
            self._send_json({"ok": True, "post": _gated_public_post_json(post, tier),
                             "tier": tier, "permalink": content.permalink_url(post)}, 200)
            return
        if route == "/api/assets/search":
            # P2 관심종목 검색 — DART corp_code·티커·코인 심볼 매핑 + DB에 쌓인 회사명.
            qtext = (qs.get("q") or [""])[0].strip()
            with db.session() as conn:
                rows = conn.execute(
                    "SELECT DISTINCT title, affected_assets FROM posts ORDER BY id DESC LIMIT 400"
                ).fetchall()
            extras: list[str] = []
            for row in rows:
                try:
                    for name in json.loads(row["affected_assets"] or "[]"):
                        if str(name).strip():
                            extras.append(str(name).strip())
                except Exception:  # noqa: BLE001
                    continue
            self._send_json({"ok": True, "query": qtext,
                             "items": p2.search_assets(qtext, extras)}, 200)
            return
        if route == "/api/briefing/mine":
            # P2 아침 8시 맞춤 브리핑 — 로그인한 회원만.
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인이 필요합니다."}, 401)
                    return
                posts = db.list_posts(conn, limit=200)
                payload = p2.personal_briefing(conn, user, market=get_market_payload(), posts=posts)
            self._send_json(payload, 200)
            return
        if route == "/api/me/calendar":
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인이 필요합니다."}, 401)
                    return
                payload = p2.my_calendar(conn, user)
            self._send_json(payload, 200)
            return
        if route == "/api/me/calendar.ics":
            # 캘린더 앱이 쿠키 없이 구독할 수 있게 회원별 토큰을 쓴다(추측 불가한 랜덤 값).
            token = (qs.get("token") or [""])[0]
            with db.session() as conn:
                user = db.get_user_by_calendar_token(conn, token)
                if not user:
                    self._send_json({"ok": False, "error": "구독 주소가 올바르지 않습니다."}, 404)
                    return
                payload = p2.my_calendar(conn, user)
            body = p2.calendar_ics(payload["events"]).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/calendar; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Disposition", 'inline; filename="claredex-my-calendar.ics"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            return
        if route == "/api/me/watch-rules":
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인이 필요합니다."}, 401)
                    return
                watchlist = db.member_preferences(user).get("watchlist") or []
                rules = db.list_watch_rules(conn, int(user["id"]))
            self._send_json({"ok": True, **p2.rule_summary(rules, watchlist),
                             "grade_scopes": [{"key": k, "label": v} for k, v in p2.GRADE_SCOPE_LABELS.items()],
                             "delivery_modes": [{"key": k, "label": v} for k, v in p2.DELIVERY_MODE_LABELS.items()]}, 200)
            return
        if route == "/api/latency":
            # 내부 실측(Latency Ledger) — 최근 공개 글의 발표→게시 지연 실측값만.
            # v84: 고객 화면(홈·가입)에서는 걷어냈다. 모니터링·검증 스크립트가 쓰므로 API는 유지한다.
            with db.session() as conn:
                ledger = db.latency_ledger(conn)
            self._send_json({"ok": True, **ledger}, 200)
            return
        if route == "/api/me/preferences":
            # 내 알림 설정: 로그인한 회원만 (401 = 쿠키 없음)
            self._handle_preferences_get()
            return
        if route == "/api/me/alerts":
            # 최근 비상벨 발송 이력 10건 — '내 알림 설정' 모달 하단 (PR #23)
            self._handle_my_alerts_get()
            return
        if route in ("/api/me", "/api/auth/me"):
            # 헤더·잠금 상태 확인용.
            # · 서명된 30일 쿠키가 있으면 그 회원의 정보를 돌려준다(다른 기기에서도 그대로).
            # · 허용 번호(PERSISTENT_LOGIN_PHONES)는 여기서 세션을 슬라이딩 갱신한다(24시간에 1번).
            # · 쿠키가 없고 번호만 주어지면 가입 여부만 알린다(이름·관심자산은 내려주지 않는다).
            with db.session() as conn:
                user = self._member_user(conn)
                if user:
                    rule = db.get_active_alert_rule(conn, user.get("phone"))
                    refresh = self._persistent_member_cookie(user)
                    token_ttl, _cookie_max_age = member_session_ttl_for(user)
                    self._send_json({"ok": True, "member": True, "signed_in": True,
                                     "session_days": token_ttl // 86400,
                                     "member_info": _member_json(user, rule)}, 200,
                                    cookies=[refresh] if refresh else None)
                    return
            phone = authflow.normalize_phone((qs.get("phone") or [""])[0])
            if not phone:
                self._send_json({"ok": True, "member": False, "signed_in": False,
                                 "member_info": None}, 200)
                return
            # 번호 대입으로 회원 명부를 수집하지 못하게 IP 기준 한도를 둔다.
            if self._engagement_limited("account_lookup"):
                return
            engagement_rate_record("account_lookup", self._client_ip())
            with db.session() as conn:
                exists = bool(db.get_user_by_phone(conn, phone))
            self._send_json({"ok": True, "member": exists, "signed_in": False,
                             "member_info": None}, 200)
            return
        if route == "/api/stats":
            with db.session() as conn:
                stats = db.confirmation_stats(conn)
                kr = db.kr_filing_stats(conn)
            self._send_json({
                "ok": True,
                "generated_at": config.iso_kst(),
                "today": {"date": stats["date"], "count": stats["today"]},
                "recent": {"date": stats["recent_date"], "count": stats["recent_count"]},
                "total": stats["total"],
                # 오늘 국내 공시(DART) — 총 건수와 유형별 건수. 0건이면 0건이라고 그대로 알린다.
                "kr_stock": kr,
            })
            return
        if route == "/api/admin/session":
            authenticated = self._is_admin()
            payload = {"ok": True, "authenticated": authenticated, "expires_in": ADMIN_SESSION_TTL,
                       "persistent": True}
            if authenticated:
                info = admin_auth_info()
                payload["password_source"] = info["storage"]
                payload["password_updated_at"] = info["updated_at"]
            self._send_json(payload, 200)
            return

        # -------------------------------------------------- 운영자 콘솔 API
        if route == "/api/admin/overview":
            if not self._require_admin():
                return
            self._send_json(build_overview())
            return
        if route == "/api/admin/analytics":
            # 사람 방문만 (봇 차단) — 일별 순방문자·유입경로·화면 도달 퍼널·최근 여정
            if not self._require_admin():
                return
            raw_days = (qs.get("days") or ["14"])[0]
            try:
                days = max(1, min(int(raw_days), 90))
            except (TypeError, ValueError):
                days = 14
            with db.session() as conn:
                payload = db.visitor_analytics(conn, days=days)
                payload["position"] = db.position_admin_stats(conn, days=days)
            self._send_json({"ok": True, **payload})
            return
        if route == "/api/admin/leads":
            # 문의 · Pro 대기 리드 — 종류·상태·검색어로 거른 목록과 현황
            if not self._require_admin():
                return
            kind = (qs.get("kind") or [""])[0].strip()
            status = (qs.get("status") or [""])[0].strip()
            q = (qs.get("q") or [""])[0].strip()
            try:
                limit = max(1, min(int((qs.get("limit") or ["100"])[0]), 500))
            except ValueError:
                limit = 100
            with db.session() as conn:
                items = db.list_leads(conn, kind=kind or None, status=status or None,
                                      q=q or None, limit=limit)
                counts = db.lead_counts(conn)
            # PR #70: 운영자 세션에는 신청·문의 연락처를 마스킹 없이 그대로 보여 준다.
            #   (동의받은 연락처를 바로 확인·내려받아 쓰는 것이 목적 · 비로그인은 위 _require_admin 에서 401.)
            for item in items:
                item["phone_masked"] = db.mask_phone(item.get("phone"))
            # v91 — 이 번호로 종목 진단을 하고 남긴 리드면 진단 맥락을 함께 내려 준다.
            with db.session() as conn:
                found = db.diagnosis_by_phones(conn, [str(i.get("phone") or "") for i in items])
            for item in items:
                item["diagnosis"] = found.get(str(item.get("phone") or ""))
            self._send_json({
                "ok": True, "count": len(items), "items": items, "counts": counts,
                "kinds": [{"key": k, "label": v} for k, v in db.LEAD_LABELS.items()],
                "statuses": [{"key": k, "label": db.LEAD_STATUS_LABELS.get(k, k)}
                             for k in db.LEAD_STATUSES],
            })
            return
        if route == "/api/admin/push/status":
            # v77 — 운영자 문의 알림: 이 계정에 등록된 기기 수와 푸시 발송 준비 상태
            if not self._require_admin():
                return
            with db.session() as conn:
                subs = db.list_admin_push_subscriptions(conn, active_only=True)
            self._send_json({
                "ok": True,
                "active": len(subs),
                "configured": push_service.configured(),
                "devices": [{"tail": str(s.get("endpoint") or "")[-12:],
                             "label": s.get("label") or "",
                             "created_at": s.get("created_at"),
                             "last_sent_at": s.get("last_sent_at")} for s in subs],
            })
            return
        if route == "/api/admin/editorial":
            # 히어로 카피 · 오늘의 한 장 편집기 — 저장된 문구 + 최신 글에서 뽑은 초안
            if not self._require_admin():
                return
            self._send_json({"ok": True, **_editorial_settings()})
            return
        if route == "/api/admin/settings":
            # v76 — 광고 전환 추적 설정. 저장된 값이 아니라 **지금 페이지에 실제로 들어가는 값**을 돌려준다.
            if not self._require_admin():
                return
            self._send_json({"ok": True, **_ads_settings_payload()})
            return
        if route == "/api/admin/telegram":
            # v78 — 신규 가입 알림(@kylesungplan_bot) 연결 상태. 봇 토큰은 마스킹해서만 내보낸다.
            if not self._require_admin():
                return
            self._send_json({"ok": True, **admin_telegram_payload()})
            return
        if route == "/api/admin/quality":
            # 글 품질 · 운영 경고 패널
            if not self._require_admin():
                return
            try:
                days = max(1, min(int((qs.get("days") or ["7"])[0]), 30))
            except ValueError:
                days = 7
            self._send_json(build_quality_report(days=days))
            return
        if route == "/api/admin/users":
            if not self._require_admin():
                return
            q = (qs.get("q") or [""])[0].strip()
            provider = (qs.get("provider") or ["all"])[0]
            status = (qs.get("status") or ["all"])[0]
            try:
                limit = max(1, min(int((qs.get("limit") or ["50"])[0]), 500))
                offset = max(0, int((qs.get("offset") or ["0"])[0]))
            except ValueError:
                limit, offset = 50, 0
            with db.session() as conn:
                items = db.list_users(conn, q=q or None, provider=provider, status=status,
                                      limit=limit, offset=offset)
                total = db.count_users(conn, q=q or None, provider=provider, status=status)
                providers = db.provider_counts(conn)
                # 회원별 지표 조건 알림 요약 — 설정이 없으면 alert_rule 은 None
                summaries = db.alert_rule_summaries(conn, [u.get("phone") for u in items])
            # PR #70: 운영자 세션의 회원 목록은 전화번호 전체를 그대로 내려 준다(마스킹 없음).
            #   동의받은 연락처를 화면에서 바로 보고 CSV 로 내려받아 쓰기 위한 요청이다.
            #   · 세션 검사는 위 _require_admin 그대로 · 비로그인은 401.
            #   · 응답의 phone_masked 는 예전 화면과의 호환용(마스킹 사본)이고, 화면은 phone 을 쓴다.
            safe_items = []
            for item in items:
                row = _admin_user_json(item)
                row["alert_rule"] = summaries.get(str(row.get("phone") or ""))
                row["phone_masked"] = db.mask_phone(row.get("phone"))
                safe_items.append(row)
            self._send_json({"ok": True, "total": total, "count": len(safe_items), "limit": limit,
                             "offset": offset, "items": safe_items, "providers": providers,
                             "phone_masked": False})
            return
        if route == "/api/admin/export/members.csv":
            # PR #70: 회원 CSV 내보내기는 서버에서 만든다(운영자 세션 전용).
            #   · 연락처는 마스킹 없이 전체 번호를 담는다 — 동의받은 번호를 내려받아 쓰는 것이 목적.
            #   · 마케팅 동의 여부와 동의 일시를 함께 넣어, 동의한 회원만 골라 쓸 수 있게 한다.
            #   · 세션 토큰·비밀번호 해시는 어떤 경우에도 넣지 않는다(내려받기 감사 로그는 남긴다).
            if not self._require_admin():
                return
            q = (qs.get("q") or [""])[0].strip()
            provider = (qs.get("provider") or ["all"])[0]
            status = (qs.get("status") or ["all"])[0]
            with db.session() as conn:
                rows = db.list_users(conn, q=q or None, provider=provider, status=status,
                                     limit=10000, offset=0)
            headers = ["이메일", "이름", "연락처", "이메일 인증", "휴대폰 인증",
                       "마케팅 동의", "마케팅 동의일시", "가입경로", "관심자산",
                       # v76 — 광고 효율(어느 캠페인이 가입을 만들었나)은 이 세 칸으로 본다.
                       "유입출처(utm_source)", "매체(utm_medium)", "유입캠페인(utm_campaign)",
                       "유입콘텐츠(utm_content)", "첫 유입 주소", "가입일", "상태",
                       # v91 — 전화 돌릴 때 바로 읽는 진단 맥락
                       "진단 종목", "진단 구간", "진단 고민", "진단 시각"]
            lines = [",".join(_csv_cell(h) for h in headers)]
            for u in rows:
                lines.append(",".join(_csv_cell(v) for v in (
                    u.get("email") or "", u.get("name") or "", (u.get("phone") or ""),
                    "인증" if u.get("email_verified") else "미인증",
                    "인증" if u.get("phone_verified") else "미인증",
                    "동의" if u.get("marketing_agreed") else "미동의",
                    (u.get("marketing_agreed_at") or "") if u.get("marketing_agreed") else "",
                    u.get("provider") or "", " ".join(u.get("watchlist") or []),
                    u.get("utm_source") or "", u.get("utm_medium") or "",
                    u.get("utm_campaign") or "", u.get("utm_content") or "",
                    u.get("referrer") or "",
                    u.get("created_at") or "",
                    "정지" if u.get("status") == "paused" else "활성",
                    u.get("diagnosis_ticker") or "",
                    diagnose.PNL_BANDS.get(str(u.get("diagnosis_pnl_band") or ""), {}).get("label", ""),
                    diagnose.CONCERNS.get(str(u.get("diagnosis_concern") or ""), {}).get("label", ""),
                    u.get("diagnosis_at") or "",
                )))
            audit("members_csv", f"{len(rows)}건 · 연락처 전체 포함 · 마케팅 동의/일시 · 유입 출처 포함 · "
                  f"세션토큰·비밀번호 해시 제외", self._client_ip())
            body = ("\ufeff" + "\r\n".join(lines)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition",
                             'attachment; filename="claredex-members.csv"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if route == "/api/admin/posts":
            if not self._require_admin():
                return
            category = (qs.get("category") or ["all"])[0]
            source = (qs.get("source") or [""])[0].strip()
            status = (qs.get("status") or ["all"])[0]
            qtext = (qs.get("q") or [""])[0].strip()
            try:
                limit = max(1, min(int((qs.get("limit") or ["40"])[0]), 200))
                offset = max(0, int((qs.get("offset") or ["0"])[0]))
            except ValueError:
                limit, offset = 40, 0
            status_filter = status if status in db.POST_STATUSES else None
            with db.session() as conn:
                items = db.list_posts(conn, category=category, q=qtext or None, source=source or None,
                                      limit=limit, offset=offset, include_hidden=True, status=status_filter)
                total = db.count_posts_matching(conn, category=category, q=qtext or None,
                                                source=source or None, status=status_filter)
                sources = db.list_sources(conn)
                cats = db.category_counts(conn)
                stats = db.post_stats(conn)
            self._send_json({
                "ok": True, "total": total, "count": len(items), "limit": limit, "offset": offset,
                "items": [_admin_post_json(p) for p in items], "sources": sources,
                "categories": [{"key": c["key"], "count": c["count"],
                                "label": config.CATEGORIES.get(c["key"], {}).get("label", c["key"])}
                               for c in cats],
                "stats": stats,
                "quality": admin_card_quality(7),
            })
            return
        if route == "/api/admin/posts/duplicates":
            # 제목이 같은(날짜·숫자만 다른) 공개 글 묶음 — 오래된 중복 글을 한 번에 숨길 때 (PR #23)
            if not self._require_admin():
                return
            try:
                limit = max(1, min(int((qs.get("limit") or ["20"])[0]), 100))
            except ValueError:
                limit = 20
            with db.session() as conn:
                groups = db.duplicate_post_groups(conn, limit=limit)
            hide_total = sum(len(g["hide_ids"]) for g in groups)
            self._send_json({"ok": True, "count": len(groups), "duplicate_count": hide_total,
                             "groups": groups}, 200)
            return
        if route == "/api/admin/review-queue":
            # P2 수정·승인 큐 — 발행 전 단계 + 보류 글. 원문 옆 숫자 표 편집용 카드 포함.
            if not self._require_admin():
                return
            status = (qs.get("status") or ["pending"])[0]
            try:
                limit = max(1, min(int((qs.get("limit") or ["30"])[0]), 100))
            except ValueError:
                limit = 30
            with db.session() as conn:
                items = db.list_review_queue(conn, status if status in db.REVIEW_STATUSES else None, limit)
                counts = db.review_queue_counts(conn)
                edits = {int(p["id"]): db.list_post_edits(conn, int(p["id"]), 8) for p in items[:10]}
            payload_items = []
            for post in items:
                item = _admin_post_json(post)
                item["review_status"] = db.normalize_review_status(post.get("review_status"), "draft")
                item["review_label"] = db.REVIEW_LABELS.get(item["review_status"], item["review_status"])
                item["can_publish"] = item["review_status"] == "approved"
                item["edits"] = edits.get(int(post["id"]), [])
                payload_items.append(item)
            self._send_json({"ok": True, "counts": counts, "items": payload_items,
                             "labels": db.REVIEW_LABELS,
                             "transitions": {k: sorted(v) for k, v in db.REVIEW_TRANSITIONS.items()}}, 200)
            return
        if route == "/api/admin/grade-distribution":
            if not self._require_admin():
                return
            try:
                days = max(1, min(int((qs.get("days") or ["7"])[0]), 90))
            except ValueError:
                days = 7
            with db.session() as conn:
                dist = db.grade_distribution(conn, days)
            self._send_json({"ok": True, **dist}, 200)
            return
        if route == "/api/admin/missed-events":
            if not self._require_admin():
                return
            with db.session() as conn:
                findings = db.list_findings(conn, status="open", limit=100)
                resolved = db.list_findings(conn, status="resolved", limit=10)
            self._send_json({"ok": True, "count": len(findings), "findings": findings,
                             "recent_resolved": resolved,
                             "note": "30분 주기 점검 결과입니다. BTC/ETH ±5%·±10%, 발표 결과 글 누락, 시총 상위 공시 미수집을 봅니다."}, 200)
            return
        if route == "/api/admin/compliance":
            if not self._require_admin():
                return
            with db.session() as conn:
                scans = db.latest_compliance_scans(conn, 20)
                sample = db.list_posts(conn, limit=120, include_hidden=True)
            post_scans = [p2.scan_post(p) for p in sample if isinstance(p.get("card"), dict)]
            failed = [x for x in post_scans if x["blocked"]]
            pages = {name: (config.PUBLIC_DIR / name).read_text(encoding="utf-8", errors="replace")
                     for name in ("index.html", "post.html", "signup.html", "briefing.html", "chart.html")
                     if (config.PUBLIC_DIR / name).exists()}
            self._send_json({"ok": True, "scans": scans, "checked_posts": len(post_scans),
                             "failed_posts": len(failed), "failures": failed[:10],
                             "notices": p2.scan_notices(pages),
                             "banned_labels": [label for label, _ in p2.BANNED_PATTERNS]}, 200)
            return
        if route == "/api/admin/comments":
            if not self._require_admin():
                return
            qtext = (qs.get("q") or [""])[0].strip()
            try:
                limit = max(1, min(int((qs.get("limit") or ["50"])[0]), 300))
                offset = max(0, int((qs.get("offset") or ["0"])[0]))
            except ValueError:
                limit, offset = 50, 0
            with db.session() as conn:
                items = db.list_recent_comments(conn, q=qtext or None, limit=limit, offset=offset)
                total = db.count_comments(conn, q=qtext or None)
            self._send_json({"ok": True, "total": total, "count": len(items), "limit": limit,
                             "offset": offset, "items": items})
            return
        if route == "/api/admin/discussion-question":
            # '오늘의 토론 질문' — 어느 글에든 운영자가 1클릭으로 띄우는 공식 질문.
            if not self._require_admin():
                return
            try:
                pid = int((qs.get("post_id") or ["0"])[0])
            except ValueError:
                pid = 0
            with db.session() as conn:
                if pid:
                    post = db.get_post(conn, pid)
                    if not post:
                        self._send_json({"ok": False, "code": "not_found",
                                         "error": "해당 글이 없습니다."}, 404)
                        return
                    active = [{"post_id": pid, "title": post.get("title"),
                               "status": post.get("status"),
                               "question": post.get("discussion_question"),
                               "at": post.get("discussion_question_at")}]
                else:
                    active = db.list_discussion_questions(conn, limit=10)
            self._send_json({"ok": True, "items": active,
                             "presets": list(DISCUSSION_PRESETS),
                             "max_len": db.DISCUSSION_QUESTION_MAX}, 200)
            return
        if route == "/api/admin/collector":
            if not self._require_admin():
                return
            self._send_json(collector_state())
            return
        if route == "/api/admin/security":
            if not self._require_admin():
                return
            info = admin_auth_info()
            self._send_json({
                "ok": True,
                "auth": info,
                "session_ttl": ADMIN_SESSION_TTL,
                "session_count": admin_session_count(),
                # P0-6: 활성 세션 목록(IP·기기·발급/마지막 사용 시각) — 토큰 원문은 내보내지 않는다.
                "sessions": admin_session_list(self._cookie_token()),
                "new_ip_login": [a for a in read_audit(50) if a.get("action") == "login_new_ip"][:5],
                "server_time": config.iso_kst(),
                "public_base_url": config.PUBLIC_BASE_URL,
                "audit": read_audit(20),
                "policy": {
                    "login_max_fails": ADMIN_LOGIN_MAX_FAILS,
                    "login_window": ADMIN_LOGIN_WINDOW,
                    "cookie": "HttpOnly · SameSite=Lax" +
                              (" · Secure" if (self.headers.get("X-Forwarded-Proto") or "").startswith("https") else ""),
                    "noindex": True,
                    "api_auth": "모든 /api/admin/* · /api/naver-drafts 는 미로그인 401",
                    "hash": f"{info['algorithm']} · salt · {info['iterations']:,}회",
                },
                # 2단계 인증(RFC 6238 TOTP) — 상태만 내보내고 시크릿 값은 넣지 않는다.
                "two_factor": admin_totp.status(),
            })
            return
        if route == "/api/admin/sns-studio":
            # 쓰레드 7일 포맷 미리보기 + 릴스 기획 (운영자 전용)
            if not self._require_admin():
                return
            day = None
            raw_day = (qs.get("date") or [""])[0].strip()
            if raw_day:
                try:
                    day = datetime.fromisoformat(raw_day).date()
                except ValueError:
                    self._send_json({"ok": False, "error": "date 는 YYYY-MM-DD 형식이어야 합니다."}, 400)
                    return
            self._send_json(build_sns_studio_payload(day))
            return
        if route == "/api/admin/sns-autopilot":
            # 하루 최대 2회 유동 발행 상태 (오늘 횟수·쿨다운·채널 자격증명 준비 여부)
            if not self._require_admin():
                return
            import sns_autopilot

            self._send_json(sns_autopilot.status())
            return
        if route == "/api/admin/alerts-ops":
            # 알림 발송 운영 — 채널·상태별 건수, 아침 묶음 대기, 텔레그램 연결 수(PR #44).
            if not self._require_admin():
                return
            try:
                hours = max(1, min(int((qs.get("hours") or ["24"])[0]), 24 * 30))
            except ValueError:
                hours = 24
            with db.session() as conn:
                payload = db.delivery_ops(conn, hours=hours)
                payload["briefing_subscribers"] = len(db.briefing_subscribers(conn))
            payload["telegram_configured"] = telegram_alerts.configured()
            self._send_json(payload)
            return
        if route == "/api/naver-drafts":
            if not self._is_admin():
                self._send_json({"ok": False, "error": "운영자 로그인이 필요합니다.", "login": "/admin/"}, 401)
                return
            with db.session() as conn:
                drafts = db.list_drafts(conn)
            for d in drafts:
                d["image_url"] = f"{config.PUBLIC_BASE_URL}{d['image_path']}" if d.get("image_path") else None
                d["image_local"] = d.get("image_path")
                d["telegram_url"] = config.TELEGRAM_URL
                d["web_url"] = config.WEB_URL
            # 복사 전 문맥 검사 — 텔레그램/인사이트 안내 누락, 이전 초안과 같은 문장
            import naver_drafts
            issues = naver_drafts.review_drafts(drafts)
            for d in drafts:
                d["context_issues"] = issues.get(int(d.get("id") or 0), [])
                d["context_score"] = max(0, 100 - 20 * len([i for i in d["context_issues"]
                                                           if i.get("severity") == "warn"])
                                         - 35 * len([i for i in d["context_issues"]
                                                     if i.get("severity") == "bad"]))
            self._send_json({"ok": True, "count": len(drafts), "drafts": drafts})
            return
        if route == "/api/calendar.ics":
            # 공식 일정 허브 → 캘린더 앱 구독(PR #42). 구독 앱이 주기적으로 다시 받아 간다.
            self._send_text(build_calendar_ics(), "text/calendar; charset=utf-8",
                            cache="public, max-age=300")
            return
        if route == "/api/calendar":
            self._send_json({"ok": True, **config.load_calendar()})
            return
        if route == "/api/calendar/reaction-stats":
            # 과거 발표 뒤 BTC 반응 — 방향 예측 없이 과거 값만. 기간·표본·산식을 함께 내려 준다.
            kind = (qs.get("kind") or [None])[0]
            if kind and kind not in briefing.release_kind_labels():
                self._send_json({"ok": False, "code": "invalid_kind",
                                 "error": "kind 는 cpi·employment·fomc 중 하나입니다."}, 400)
                return
            payload = briefing.reaction_stats(kind=kind)
            self._send_json(payload, 200)
            return
        if route == "/api/briefing":
            with db.session() as conn:
                user = self._member_user(conn)
                payload = briefing.build_briefing(conn, user=user, market=get_market_payload())
            self._send_json(payload, 200)
            return
        if route == "/api/weekly-report":
            with db.session() as conn:
                payload = briefing.build_weekly_report(conn)
            self._send_json(payload, 200)
            return
        if route == "/api/recap":
            with db.session() as conn:
                payload = briefing.build_recap(conn)
            self._send_json(payload, 200)
            return
        if route == "/api/me/telegram":
            # 단방향 봇 연결 상태 — 봇이 설정되지 않았으면 숨기지 않고 그대로 알린다.
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인 후 텔레그램을 연결할 수 있습니다."}, 401)
                    return
                linked = bool(str(user.get("telegram_chat_id") or "").strip())
            self._send_json({"ok": True, "configured": telegram_alerts.configured(),
                             "bot_username": telegram_alerts.bot_username() or None,
                             "linked": linked,
                             "help_url": "https://t.me/claredex_kr",
                             "reply": telegram_alerts.HELP_REPLY}, 200)
            return
        if route == "/api/event-reminders":
            # 공식 일정 알림 예약 현황 — 로그인 회원 본인 것만(PR #42).
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인 후 알림을 예약할 수 있습니다."}, 401)
                    return
                reminders = db.list_event_reminders(conn, str(user.get("phone") or ""))
            self._send_json({"ok": True, "count": len(reminders), "reminders": reminders,
                             "lead_minutes": config.EVENT_REMINDER_LEAD_MINUTES})
            return
        if route == "/api/auth/channels":
            self._send_json({"ok": True, **authflow.delivery_status()})
            return
        if route == "/api/push/public-key":
            # 웹 푸시(Service Worker + PushManager) — 브라우저가 구독할 때 쓰는 VAPID 공개키
            self._handle_push_public_key()
            return
        if route == "/api/ebook":
            # v75 — 가입 완료 화면이 깨진 404 링크를 내보내지 않게 파일 상태만 알린다.
            ebook = config.PUBLIC_DIR / "ebook.pdf"
            available = ebook.is_file() and ebook.stat().st_size > 0
            # v77 — 파일을 직접 발송하는 동안에도 '대기 중'이 아니라 '요청하면 보내 드린다'로 안내한다.
            payload = {"ok": True, "available": available, "url": "/ebook.pdf" if available else None,
                       "request_url": "/api/leads", "kind": "ebook_request",
                       "note": ("전자책 파일이 등록되었습니다." if available else
                                "가입하신 번호로 담당자가 순차 발송해 드립니다.")}
            if available:
                payload["size"] = ebook.stat().st_size
                payload["updated_at"] = config.fmt_kst(
                    datetime.fromtimestamp(ebook.stat().st_mtime, config.KST), "%Y-%m-%d %H:%M")
            self._send_json(payload, 200)
            return
        if route == "/api/health":
            # 운영 숫자(회원·글·초안 수)는 공개하지 않는다 — 살아 있음만 알린다.
            self._send_json({"ok": True, "time": config.iso_kst()})
            return

        # ---------------------------------------------------- SEO
        if route == "/sitemap.xml":
            self._send_text(build_sitemap(), "application/xml; charset=utf-8")
            return
        if route == "/robots.txt":
            self._send_text(build_robots(), cache="public, max-age=600")
            return

        # v96 — 공시 유형별 검색 허브(/disclosure/<slug>, 별칭 /disclosures/<slug>).
        #   SSR HTML + FAQPage·CollectionPage 구조화 데이터. 모르는 유형은 404.
        if route in ("/disclosure", "/disclosure/", "/disclosures", "/disclosures/"):
            self._send_hub_index()
            return
        if route.startswith(("/disclosure/", "/disclosures/")):
            self._send_hub_page(route)
            return

        # 정적 파일
        if route.startswith("/p/"):
            # 글 단위 고유 주소 — 서버가 3초 결론·수치·원문 시각까지 렌더링한다(OG·JSON-LD 포함).
            self._send_post_page(route)
            return
        if route in ("/", "", "/index.html"):
            # 첫 HTML 에 최신 글·시세·통계·일정을 넣어 보낸다(SSR · 프리로드).
            self._send_home()
            return
        if route in ("/signup", "/signup/"):
            self._send_file(config.PUBLIC_DIR / "signup.html")
            return
        if route in ("/calculator", "/calculator/", "/calculator.html"):
            # v95 — 투자자 실용 계산기(물타기·손익비·청산가). 한 장짜리 페이지(v96 첫 문단 SSR 보정).
            self._send_ssr_page("calculator.html", "calculator")
            return
        if route in ("/briefing", "/briefing/"):
            # 아침 브리핑 · 주간 리포트 · 과거 반응 · 복기 (PR #44) — 로그인 없이도 열린다.
            self._send_ssr_page("briefing.html", "briefing")
            return
        if route in ("/chart", "/chart/", "/chart.html"):
            # v99 — 자동 파동 차트(엘리엇 파동 · 지지/저항 · 매물대) 한 장짜리 페이지. 로그인 없이 열린다.
            self._send_file(config.PUBLIC_DIR / "chart.html")
            return
        if route in ("/terms", "/terms/", "/terms.html"):
            # 이용약관 (v78) — 웨일파트너스 사업자 정보·투자 정보 고지 포함. 로그인 없이 열린다.
            self._send_file(config.PUBLIC_DIR / "terms.html")
            return
        if route in ("/privacy", "/privacy/", "/privacy.html"):
            # 개인정보처리방침 (v78) — 수집 항목·보유 기간·위탁 현황. 로그인 없이 열린다.
            self._send_file(config.PUBLIC_DIR / "privacy.html")
            return
        if route in ("/admin", "/admin/index.html"):
            # 상대 경로(admin.css · app.js)가 /admin.css 로 풀려 빈 화면이 되지 않게 슬래시로 넘긴다.
            query = f"?{parsed.query}" if parsed.query else ""
            self._send_redirect("/admin/" + query)
            return
        if route == "/admin/":
            # 로그인 전에는 로그인 화면만 내려보낸다 — 콘솔 본문 마크업은 세션이 있을 때만.
            if self._is_admin():
                self._send_file(config.PUBLIC_DIR / "admin" / "console.html", no_store=True)
            else:
                self._send_file(config.PUBLIC_DIR / "admin" / "index.html", no_store=True)
            return
        if route.startswith("/admin/"):
            # 관리자 콘솔 전용 CSS/JS (noindex · no-store)
            admin_root = (config.PUBLIC_DIR / "admin").resolve()
            target = (admin_root / route[len("/admin/"):]).resolve()
            try:
                target.relative_to(admin_root)
            except ValueError:
                self._send_json({"ok": False, "error": "forbidden"}, 403)
                return
            if target.is_dir():
                target = target / "index.html"
            # 콘솔 본문(console.html)은 운영자 세션 없이는 내려보내지 않는다.
            if target.name == "console.html" and not self._is_admin():
                self._send_redirect("/admin/")
                return
            self._send_file(target, no_store=True)
            return
        if route.startswith("/media/"):
            # 인스타 릴스 MP4 등 공개 미디어 (Range · video/mp4) — public/media 아래만
            media_root = config.MEDIA_DIR.resolve()
            target = (media_root / route[len("/media/"):]).resolve()
            try:
                target.relative_to(media_root)
            except ValueError:
                self._send_json({"ok": False, "error": "forbidden"}, 403)
                return
            self._send_media(target)
            return
        if route == "/favicon.ico":
            # 브라우저 탭 아이콘 — v82 원형 로고로 만든 ICO (PNG 아이콘은 /assets/logo-circle.png)
            favicon = config.PUBLIC_DIR / "favicon.ico"
            if not favicon.is_file():
                self._send_json({"ok": False, "error": "not found"}, 404)
                return
            self._send_file(favicon)
            return
        if route == "/sw.js":
            # 웹 푸시·오프라인 껍데기 Service Worker — 오래된 워커가 캐시에 남지 않도록 매번 재검증시킨다.
            self._send_file(config.PUBLIC_DIR / "sw.js", no_store=True)
            return
        if route == "/manifest.webmanifest":
            # PWA 설치 조건 — 이름·아이콘·시작 주소는 public/manifest.webmanifest 한 곳에서 관리한다.
            self._send_file(config.PUBLIC_DIR / "manifest.webmanifest")
            return

        target = (config.PUBLIC_DIR / route.lstrip("/")).resolve()
        try:
            target.relative_to(config.PUBLIC_DIR.resolve())
        except ValueError:
            self._send_json({"ok": False, "error": "forbidden"}, 403)
            return
        if target.is_dir():
            target = target / "index.html"
        self._send_file(target)

    # ------------------------------------------------------------ POST
    def do_POST(self) -> None:  # noqa: N802
        route = unquote(urlparse(self.path).path)

        # 본문을 먼저 다 읽는다 — 남은 바디가 keep-alive 소켓에 남아 다음 요청 줄을 깨지 않게(로그아웃·403 포함).
        if route == "/api/admin/logout":
            self._read_json_body()
            drop_admin_session(self._cookie_token())
            self._send_json({"ok": True, "authenticated": False}, 200, cookies=[self._admin_cookie(None)])
            return

        if route.startswith("/api/admin") and self._cross_origin():
            self._read_json_body()
            self._send_json({"ok": False, "error": "cross-origin 요청은 허용하지 않습니다."}, 403)
            return

        # ---------------------------------------------------- 포지션 진단 (이미지 본문 허용)
        if route == "/api/position/analyze":
            body = self._read_json_body(position_diag.MAX_BODY_BYTES)
            if body is None:
                self._send_json({"ok": False, "code": "invalid_body",
                                 "error": "요청 본문이 너무 크거나 형식이 올바르지 않습니다."}, 400)
                return
            self._handle_position_analyze(body)
            return
        position_unlock = re.fullmatch(r"/api/position/([A-Za-z0-9_-]{16,64})/unlock", route)
        if position_unlock:
            self._read_json_body()
            self._handle_position_unlock(position_unlock.group(1))
            return

        body = self._read_json_body()
        if body is None:
            self._send_json({"ok": False, "error": "JSON 본문이 필요합니다."}, 400)
            return

        # ---------------------------------------------------- 방문자 화면 추적 (공개 · 봇 제외)
        if route == "/api/track":
            self._handle_track(body)
            return

        # ---------------------------------------------------- 내 종목 10초 무료 진단 (v91 · 공개)
        if route == "/api/diagnose-preview":
            self._handle_diagnose(body)
            return

        # ---------------------------------------------------- 리드 · 문의 (공개 · 레이트리밋)
        if route == "/api/leads":
            self._handle_lead(body)
            return

        # ---------------------------------------------------- 반응(좋아요·별표·호재·주의)
        reaction_post_id = _post_id_from_route(route, "/reactions")
        if reaction_post_id is not None:
            if self._engagement_limited("reactions"):
                return
            kind = str(body.get("kind") or "").strip()
            if kind not in db.REACTION_KINDS:
                self._send_json({"ok": False, "code": "invalid_kind",
                                 "error": f"반응 종류는 {', '.join(db.REACTION_KINDS)} 중 하나입니다."}, 400)
                return
            try:
                delta = int(body.get("delta", 1))
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "delta 는 정수여야 합니다."}, 400)
                return
            if delta == 0 or abs(delta) > db.REACTION_MAX_DELTA:
                self._send_json({"ok": False, "error": f"delta 는 ±1~{db.REACTION_MAX_DELTA} 사이여야 합니다."}, 400)
                return
            with db.session() as conn:
                if not db.post_exists(conn, reaction_post_id):
                    self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                    return
                counts = db.bump_reaction(conn, reaction_post_id, kind, delta)
            engagement_rate_record("reactions", self._client_ip())
            self._send_json({"ok": True, "post_id": reaction_post_id, "kind": kind,
                             "reactions": counts}, 200)
            return

        # ---------------------------------------------------- 1초 관점 투표 (v74 · v102 단방향 모드에서 차단)
        vote_post_id = _post_id_from_route(route, "/votes")
        if vote_post_id is not None:
            if config.ONE_WAY_MODE:
                self._send_json(one_way_block_payload("votes"), 403)
                return
            if self._engagement_limited("votes"):
                return
            choice = str(body.get("choice") or "").strip()
            if choice not in db.VOTE_CHOICE_LABELS:
                self._send_json({"ok": False, "code": "invalid_choice",
                                 "error": "긍정 요인·신중·관망·단기 변동 중 하나를 골라 주세요."}, 400)
                return
            key, voter_cookie = self._voter_identity()
            with db.session() as conn:
                if not db.post_exists(conn, vote_post_id):
                    self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                    return
                try:
                    result = db.add_vote(conn, vote_post_id, choice, key)
                except ValueError as exc:
                    self._send_json({"ok": False, "code": "invalid_choice", "error": str(exc)}, 400)
                    return
                vote = db.vote_breakdown(conn, vote_post_id, key)
                post = db.get_post(conn, vote_post_id) or {}
            engagement_rate_record("votes", self._client_ip())
            question = (str(post.get("discussion_question") or "").strip() or VOTE_QUESTION_DEFAULT)
            self._send_json({"ok": True, "post_id": vote_post_id, "created": bool(result.get("created")),
                             "changed": result.get("previous") not in (None, choice),
                             "vote": {**vote, "question": question,
                                      "official": bool(str(post.get("discussion_question") or "").strip())}
                             }, 201 if result.get("created") else 200,
                            cookies=[voter_cookie] if voter_cookie else None)
            return

        # ---------------------------------------------------- 종목별 한줄 광장 (v74 · v102 단방향 모드에서 차단)
        if route == "/api/plaza":
            if config.ONE_WAY_MODE:
                self._send_json(one_way_block_payload("plaza"), 403)
                return
            if self._engagement_limited("plaza"):
                return
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "member_required",
                                     "error": "한줄 의견은 휴대폰 인증 회원이 남길 수 있습니다.",
                                     "signup": "/signup.html?from=plaza&next=/%23plaza"}, 401)
                    return
                try:
                    db.add_plaza_post(conn, body.get("symbol"), int(user["id"]), body.get("body"))
                except ValueError as exc:
                    self._send_json({"ok": False, "code": "invalid_plaza", "error": str(exc)}, 400)
                    return
                payload = _plaza_payload(conn, body.get("symbol"), user)
            engagement_rate_record("plaza", self._client_ip())
            self._send_json({"ok": True, **payload}, 201)
            return

        # ---------------------------------------------------- 닉네임 (v74)
        if route == "/api/me/nickname":
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인이 필요합니다."}, 401)
                    return
                try:
                    updated = db.set_nickname(conn, int(user["id"]), body.get("nickname"))
                except ValueError as exc:
                    self._send_json({"ok": False, "code": "invalid_nickname", "error": str(exc)}, 400)
                    return
                rule = db.get_active_alert_rule(conn, user.get("phone"))
            self._send_json({"ok": True, "member": _member_json(updated or user, rule),
                             "nickname": db.display_name(updated or user)}, 200)
            return

        # ---------------------------------------------------- 댓글·대댓글 (v102 단방향 모드에서 차단)
        comment_post_id = _post_id_from_route(route, "/comments")
        if comment_post_id is not None:
            if config.ONE_WAY_MODE:
                self._send_json(one_way_block_payload("comments"), 403)
                return
            if self._engagement_limited("comments"):
                return
            text = body.get("body")
            parent_id = body.get("parent_id")
            with db.session() as conn:
                if not db.post_exists(conn, comment_post_id):
                    self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                    return
                # 로그인 회원이면 이름은 서버가 정한 표시 이름을 쓴다(사칭·입력 변조 방지).
                user = self._member_user(conn)
                author = db.display_name(user) if user else body.get("author_name")
                try:
                    db.add_comment(conn, comment_post_id, author, text, parent_id,
                                   user_id=int(user["id"]) if user else None)
                except ValueError as exc:
                    self._send_json({"ok": False, "code": "invalid_comment", "error": str(exc)}, 400)
                    return
                voter_key, voter_cookie = self._voter_identity()
                payload = _community_payload(conn, comment_post_id, voter_key)
            engagement_rate_record("comments", self._client_ip())
            self._send_json({"ok": True, **payload}, 201,
                            cookies=[voter_cookie] if voter_cookie else None)
            return

        if route == "/api/admin/login":
            if self._login_blocked():
                retry = self._login_retry_after()
                self._send_json({"ok": False,
                                 "error": "로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요.",
                                 "retry_after": retry}, 429,
                                headers={"Retry-After": str(retry or 60)})
                return
            password = str(body.get("password") or "")
            if not password or not verify_admin_password(password):
                self._record_login_fail()
                audit("login_fail", "비밀번호 불일치", self._client_ip())
                self._send_json({"ok": False, "error": "비밀번호가 올바르지 않습니다."}, 401)
                return
            # 2단계 인증(RFC 6238 TOTP) — 켜져 있을 때만 6자리 코드를 더 확인한다.
            # 발급하지 않은 기본 상태(상태 파일 없음)에서는 이 블록을 통째로 건너뛰므로
            # 기존 어드민 로그인과 응답·쿠키가 100% 똑같다.
            two_factor = admin_totp.is_enabled()
            if two_factor:
                code = admin_totp.normalize_code(body.get("totp_code"))
                if not code:
                    audit("login_totp_challenge", "2FA 코드 요구", self._client_ip())
                    self._send_json({"ok": False, "totp_required": True,
                                     "error": "인증 앱의 6자리 코드를 입력해 주세요."}, 401)
                    return
                result = admin_totp.verify_login(code)
                if not result.get("ok"):
                    self._record_login_fail()
                    audit("totp_fail", f"{result.get('code')} · {result.get('error')}",
                          self._client_ip())
                    self._send_json({"ok": False, "totp_required": True,
                                     "code": result.get("code"),
                                     "error": result.get("error") or "2FA 코드가 올바르지 않습니다."},
                                    401)
                    return
            self._clear_login_fails()
            ip = self._client_ip()
            ua = self.headers.get("User-Agent") or ""
            is_new_ip = bool(ip) and ip not in _admin_known_ips
            token = create_admin_session(ip=ip, user_agent=ua)
            _admin_known_ips.add(ip)
            audit("login", f"세션 발급 · {admin_password_source()}" + (" · 2FA" if two_factor else "")
                  + (" · 새 IP" if is_new_ip else ""), ip)
            if is_new_ip:
                # P0-6: 처음 보는 IP 의 운영자 로그인은 따로 남기고(알림 기록) 빌더가 바로 알아본다.
                audit("login_new_ip", f"새 IP 로그인 · {ip}", ip)
                notify_admin_new_ip(ip, ua)
            payload = {"ok": True, "authenticated": True, "expires_in": ADMIN_SESSION_TTL,
                       "persistent": True, "new_ip": is_new_ip}
            if two_factor:
                payload["two_factor"] = True
            self._send_json(payload, 200, cookies=[self._admin_cookie(token)])
            return

        if route == "/api/admin/sessions/revoke":
            # P0-6: 활성 세션 즉시 취소 — 지문(id)으로 찾아 끊는다.
            if not self._require_admin():
                return
            target = str(body.get("id") or "").strip()
            if not target:
                self._send_json({"ok": False, "code": "id_required",
                                 "error": "취소할 세션 id 가 필요합니다."}, 400)
                return
            removed = revoke_admin_session(target)
            audit("session_revoke" if removed else "session_revoke_miss",
                  f"세션 {target}", self._client_ip())
            self._send_json({"ok": True, "revoked": removed}, 200 if removed else 404)
            return

        if route == "/api/admin/change-password":
            if not self._require_admin():
                return
            if self._login_blocked():
                self._send_json({"ok": False, "error": "시도가 너무 많습니다. 잠시 후 다시 시도해 주세요."}, 429)
                return
            current = str(body.get("current_password") or "")
            new = str(body.get("new_password") or "")
            confirm = str(body.get("confirm_password") or "")
            if not current or not new or not confirm:
                self._send_json({"ok": False, "error": "현재 비밀번호·새 비밀번호·확인을 모두 입력해 주세요."}, 400)
                return
            if not verify_admin_password(current):
                self._record_login_fail()
                audit("password_change_fail", "현재 비밀번호 불일치", self._client_ip())
                self._send_json({"ok": False, "error": "현재 비밀번호가 올바르지 않습니다."}, 401)
                return
            if new != confirm:
                self._send_json({"ok": False, "error": "새 비밀번호와 확인이 일치하지 않습니다."}, 400)
                return
            if len(new) < ADMIN_PASSWORD_MIN:
                self._send_json({"ok": False,
                                 "error": f"새 비밀번호는 {ADMIN_PASSWORD_MIN}자 이상이어야 합니다."}, 400)
                return
            if len(new) > ADMIN_PASSWORD_MAX:
                self._send_json({"ok": False,
                                 "error": f"새 비밀번호는 {ADMIN_PASSWORD_MAX}자 이하여야 합니다."}, 400)
                return
            if hmac.compare_digest(new.encode("utf-8"), current.encode("utf-8")):
                self._send_json({"ok": False, "error": "현재 비밀번호와 다른 비밀번호를 입력해 주세요."}, 400)
                return
            try:
                record = set_admin_password(new, updated_by=f"admin@{self._client_ip()}")
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": f"비밀번호를 저장하지 못했습니다: {exc}"}, 500)
                return
            self._clear_login_fails()
            dropped = drop_other_admin_sessions(self._cookie_token())
            audit("password_change", f"해시 파일 갱신 · 다른 세션 {dropped}개 종료", self._client_ip())
            self._send_json({"ok": True, "updated_at": record["updated_at"],
                             "storage": "file", "other_sessions_dropped": dropped,
                             "message": "비밀번호를 변경했습니다. 컨테이너를 재시작해도 유지됩니다."})
            return

        # ------------------------------------------------ v77 운영자 문의 푸시 알림
        if route == "/api/admin/push/subscribe":
            # 이 브라우저(대표님 PC·폰)를 문의 알림 수신 기기로 등록한다.
            if not self._require_admin():
                return
            keys = body.get("keys") if isinstance(body.get("keys"), dict) else {}
            try:
                with db.session() as conn:
                    saved = db.save_admin_push_subscription(
                        conn,
                        endpoint=str(body.get("endpoint") or ""),
                        p256dh=str(keys.get("p256dh") or ""),
                        auth=str(keys.get("auth") or ""),
                        label=str(body.get("label") or ""),
                        user_agent=str(self.headers.get("User-Agent") or ""),
                    )
                    active = db.count_admin_push_subscriptions(conn, active_only=True)
            except ValueError as exc:
                self._send_json({"ok": False, "code": "invalid_subscription", "error": str(exc)}, 400)
                return
            audit("admin_push_subscribe", f"문의 알림 기기 등록 {str(saved.get('endpoint'))[-12:]}",
                  self._client_ip())
            self._send_json({"ok": True, "active": active,
                             "message": "이 기기로 새 문의·전자책 요청 알림을 받습니다."})
            return
        if route == "/api/admin/push/test":
            # 등록된 운영자 기기로 테스트 알림 1건 — "켰는데 안 울린다"를 바로 확인한다.
            if not self._require_admin():
                return
            with db.session() as conn:
                result = push_service.send_to_admin_subscriptions(
                    conn, push_service.build_admin_test_payload())
            if result.get("no_subscription"):
                self._send_json({"ok": False, "code": "not_subscribed",
                                 "error": "등록된 운영자 기기가 없습니다. 먼저 이 기기에서 알림을 켜 주세요."},
                                400)
                return
            self._send_json({"ok": bool(result.get("sent")), "sent": result.get("sent"),
                             "failed": result.get("failed"),
                             "message": ("테스트 알림을 보냈습니다. 잠금화면·알림함을 확인해 주세요."
                                         if result.get("sent") else
                                         "알림을 보내지 못했습니다. 서버 푸시 설정(VAPID)을 확인해 주세요.")})
            return
        # ------------------------------------------------ v76 광고 전환 추적 설정
        if route == "/api/admin/settings":
            if not self._require_admin():
                return
            self._handle_ads_settings_save(body)
            return

        # ------------------------------------------------ v78 신규 가입 텔레그램 알림 연결
        if route == "/api/admin/telegram":
            if not self._require_admin():
                return
            self._handle_admin_telegram_save(body)
            return
        if route == "/api/admin/telegram/test":
            if not self._require_admin():
                return
            self._handle_admin_telegram_test()
            return
        if route == "/api/admin/telegram/discover":
            if not self._require_admin():
                return
            self._handle_admin_telegram_discover(body)
            return

        # ------------------------------------------------ 어드민 2단계 인증 (TOTP · RFC 6238)
        if route == "/api/admin/totp/setup":
            # 시크릿 발급만 한다 — 6자리 코드로 확인(activate)해야 실제로 켜진다.
            if not self._require_admin():
                return
            if admin_totp.is_enabled():
                self._send_json({"ok": False, "code": "already_enabled", "two_factor": True,
                                 "error": "2FA 가 이미 켜져 있습니다. 끄려면 현재 비밀번호와 코드가 필요합니다."}, 409)
                return
            info = None if body.get("restart") else admin_totp.pending_setup()
            if info:
                self._send_json(info)
                return
            info = admin_totp.start_setup(updated_by=f"admin@{self._client_ip()}")
            audit("totp_setup", "2FA 시크릿 발급(활성화 전)", self._client_ip())
            self._send_json(info)
            return

        if route == "/api/admin/totp/activate":
            if not self._require_admin():
                return
            if self._login_blocked():
                self._send_json({"ok": False, "error": "시도가 너무 많습니다. 잠시 후 다시 시도해 주세요."}, 429)
                return
            result = admin_totp.activate(body.get("code"), updated_by=f"admin@{self._client_ip()}")
            if not result.get("ok"):
                if result.get("code") == "invalid_code":
                    self._record_login_fail()
                audit("totp_activate_fail", f"{result.get('code')} · {result.get('error')}",
                      self._client_ip())
                self._send_json(result, 400)
                return
            self._clear_login_fails()
            audit("totp_enable", "2FA 활성화 (6자리 코드 확인)", self._client_ip())
            self._send_json({**result, "two_factor": admin_totp.status()})
            return

        if route == "/api/admin/totp/cancel":
            if not self._require_admin():
                return
            admin_totp.cancel_setup()
            audit("totp_cancel", "2FA 발급 취소(활성화 안 함)", self._client_ip())
            self._send_json({"ok": True, "two_factor": admin_totp.status()})
            return

        if route == "/api/admin/totp/disable":
            # 끄기는 비밀번호 + (켜져 있으면) 현재 6자리 코드를 함께 받는다.
            if not self._require_admin():
                return
            if self._login_blocked():
                self._send_json({"ok": False, "error": "시도가 너무 많습니다. 잠시 후 다시 시도해 주세요."}, 429)
                return
            password = str(body.get("password") or "")
            if not password or not verify_admin_password(password):
                self._record_login_fail()
                audit("totp_disable_fail", "비밀번호 불일치", self._client_ip())
                # 세션은 살아 있으므로 401 대신 400 — 화면이 '세션 만료'로 넘어가지 않게 한다.
                self._send_json({"ok": False, "code": "invalid_password",
                                 "error": "비밀번호가 올바르지 않습니다."}, 400)
                return
            if admin_totp.is_enabled():
                check = admin_totp.verify_login(body.get("code"))
                if not check.get("ok"):
                    self._record_login_fail()
                    audit("totp_disable_fail", f"{check.get('code')} · {check.get('error')}",
                          self._client_ip())
                    self._send_json({"ok": False, "code": check.get("code"),
                                     "error": check.get("error") or "2FA 코드가 올바르지 않습니다."}, 400)
                    return
            admin_totp.disable(updated_by=f"admin@{self._client_ip()}")
            audit("totp_disable", "2FA 끔(비밀번호 확인)", self._client_ip())
            self._send_json({"ok": True, "two_factor": admin_totp.status()})
            return

        if route == "/api/admin/discussion-question":
            # 어느 글에든 '오늘의 토론 질문' 1클릭 등록·수정·내리기.
            if not self._require_admin():
                return
            try:
                post_id = int(body.get("post_id"))
            except (TypeError, ValueError):
                self._send_json({"ok": False, "code": "post_required",
                                 "error": "질문을 띄울 글을 골라 주세요."}, 400)
                return
            question = body.get("question")
            with db.session() as conn:
                try:
                    post = db.set_discussion_question(conn, post_id, question)
                except ValueError as exc:
                    self._send_json({"ok": False, "code": "invalid_question", "error": str(exc)}, 400)
                    return
                if not post:
                    self._send_json({"ok": False, "code": "not_found",
                                     "error": "해당 글이 없습니다."}, 404)
                    return
                active = db.list_discussion_questions(conn, limit=10)
            shown = str(post.get("discussion_question") or "").strip()
            audit("discussion_question" if shown else "discussion_question_clear",
                  f"#{post_id} {shown[:60]}", self._client_ip())
            self._send_json({"ok": True, "post_id": post_id, "question": shown or None,
                             "at": post.get("discussion_question_at"),
                             "permalink": f"/p/{post_id}", "items": active}, 200)
            return

        if route == "/api/admin/posts/status":
            if not self._require_admin():
                return
            try:
                post_id = int(body.get("id"))
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "글 id 가 필요합니다."}, 400)
                return
            status = str(body.get("status") or "").strip()
            if status not in db.POST_STATUSES:
                self._send_json({"ok": False, "error": "status 는 published 또는 hidden 입니다."}, 400)
                return
            with db.session() as conn:
                existing = db.get_post(conn, post_id)
                if not existing:
                    self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                    return
                # P2: '초안 공개'는 검토 완료(승인) 전에는 막는다.
                review = db.normalize_review_status(existing.get("review_status"), "draft")
                if status == "published" and review not in ("approved", "published"):
                    self._send_json({
                        "ok": False, "code": "review_required",
                        "error": "검토 완료(승인) 전에는 공개할 수 없습니다. 수정·승인 큐에서 승인해 주세요.",
                        "review_status": review,
                    }, 409)
                    return
                post = db.set_post_status(conn, post_id, status)
                if post and status == "published":
                    post = db.set_review_status(conn, post_id, "published", actor="operator")
                elif post and status == "draft":
                    post = db.set_review_status(conn, post_id, "held", actor="operator")
            if not post:
                self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                return
            audit("post_status", f"#{post_id} → {status} · {post['title'][:60]}", self._client_ip())
            self._send_json({"ok": True, "post": _admin_post_json(post)})
            return

        if route == "/api/admin/posts/review":
            if not self._require_admin():
                return
            try:
                post_id = int(body.get("id"))
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "글 id 가 필요합니다."}, 400)
                return
            to_status = str(body.get("to") or "").strip()
            note = str(body.get("note") or "").strip()[:300] or None
            if to_status not in db.REVIEW_STATUSES:
                self._send_json({"ok": False, "code": "bad_status",
                                 "error": "draft·review·approved·published·held 중 하나입니다."}, 400)
                return
            try:
                with db.session() as conn:
                    post = db.set_review_status(conn, post_id, to_status, note=note)
            except ValueError as exc:
                self._send_json({"ok": False, "code": "bad_transition", "error": str(exc)}, 409)
                return
            if not post:
                self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                return
            audit("post_review", f"#{post_id} → {to_status} · {post['title'][:50]}", self._client_ip())
            self._send_json({"ok": True, "post": _admin_post_json(post),
                             "review_status": db.normalize_review_status(post.get("review_status"), "draft")})
            return

        if route == "/api/admin/posts/numbers":
            if not self._require_admin():
                return
            try:
                post_id = int(body.get("id"))
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "글 id 가 필요합니다."}, 400)
                return
            numbers = body.get("numbers")
            if not isinstance(numbers, list):
                self._send_json({"ok": False, "error": "numbers 는 배열이어야 합니다."}, 400)
                return
            try:
                with db.session() as conn:
                    post = db.update_card_numbers(conn, post_id, numbers, actor="operator")
                    edits = db.list_post_edits(conn, post_id, 10)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
                return
            if not post:
                self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                return
            audit("post_numbers_edit", f"#{post_id} · 숫자 {len(numbers)}행", self._client_ip())
            self._send_json({"ok": True, "post": _admin_post_json(post), "edits": edits,
                             "card_flags": post.get("card_flags") or []})
            return

        if route == "/api/admin/posts/delete":
            if not self._require_admin():
                return
            try:
                post_id = int(body.get("id"))
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "글 id 가 필요합니다."}, 400)
                return
            with db.session() as conn:
                post = db.get_post(conn, post_id)
                deleted = db.delete_post(conn, post_id)
            if not deleted:
                self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                return
            audit("post_delete", f"#{post_id} · {(post or {}).get('title', '')[:60]}", self._client_ip())
            self._send_json({"ok": True, "deleted": post_id})
            return

        if route == "/api/admin/missed-events/scan":
            if not self._require_admin():
                return
            result = run_missed_event_scan()
            audit("missed_events_scan",
                  f"새 경고 {result.get('added')}건 · 해소 {result.get('resolved')}건",
                  self._client_ip())
            self._send_json({"ok": True, **result}, 200)
            return

        if route == "/api/admin/cards/backfill":
            # 기존 국내 공시 글에 정보 카드를 채운다(P1 카드 백필). 되돌릴 수 있는 추가 작업이다 —
            # 카드가 이미 있는 글은 건드리지 않고, 원문·게이트를 통과한 것만 저장한다.
            if not self._require_admin():
                return
            try:
                limit = int(body.get("limit") or 10)
            except (TypeError, ValueError):
                limit = 10
            limit = max(1, min(limit, 20))
            with db.session() as conn:
                result = collector.backfill_cards(conn, limit=limit)
                coverage = db.card_coverage(conn, days=10)
            audit("cards_backfill", f"채움 {result.get('filled')}건 · 확인 {result.get('checked')}건",
                  self._client_ip())
            self._send_json({"ok": True, **result, "coverage": coverage}, 200)
            return

        if route == "/api/admin/findings/resolve":
            if not self._require_admin():
                return
            try:
                finding_id = int(body.get("id"))
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "경고 id 가 필요합니다."}, 400)
                return
            with db.session() as conn:
                resolved = db.resolve_finding(conn, finding_id)
            if not resolved:
                self._send_json({"ok": False, "error": "해당 경고가 없습니다."}, 404)
                return
            audit("finding_resolve", f"#{finding_id}", self._client_ip())
            self._send_json({"ok": True, "resolved": finding_id}, 200)
            return

        if route == "/api/admin/compliance/scan":
            if not self._require_admin():
                return
            scope = str(body.get("scope") or "posts").strip()
            ref = str(body.get("ref") or "").strip() or None
            with db.session() as conn:
                if scope == "editorial":
                    scan = p2.scan_editorial(_editorial_settings())
                    db.record_compliance_scan(conn, "editorial", ref or "hero", scan["findings"])
                elif scope == "post":
                    try:
                        post = db.get_post(conn, int(ref or 0))
                    except (TypeError, ValueError):
                        post = None
                    if not post:
                        self._send_json({"ok": False, "error": "해당 글이 없습니다."}, 404)
                        return
                    scan = p2.scan_post(post)
                    db.record_compliance_scan(conn, "post", str(post["id"]), scan["findings"])
                else:
                    posts = db.list_posts(conn, limit=120, include_hidden=True)
                    scans = [p2.scan_post(p) for p in posts if isinstance(p.get("card"), dict)]
                    scan = {"ok": not any(s["blocked"] for s in scans), "scope": "posts",
                            "checked": len(scans),
                            "failed": sum(1 for s in scans if s["blocked"]),
                            "failures": [s for s in scans if s["blocked"]][:10]}
                    db.record_compliance_scan(conn, "posts", ref, scan["failures"])
            audit("compliance_scan", f"{scope} · 위반 {scan.get('failed', len(scan.get('findings') or []))}건",
                  self._client_ip())
            self._send_json({"ok": True, **scan}, 200)
            return

        if route == "/api/admin/collect":
            if not self._require_admin():
                return
            trigger = str(body.get("trigger") or "admin")[:40]
            started, message = start_collect(trigger)
            if not started:
                self._send_json({"ok": False, "running": True, "error": message}, 409)
                return
            audit("collect_start", trigger, self._client_ip())
            self._send_json({"ok": True, "running": True, "message": message,
                             "started_at": config.iso_kst()}, 202)
            return

        if route in ("/api/login", "/api/auth/login"):
            # 재방문 로그인: 번호 + 비밀번호 (문자 발송 없이 · 0원)
            phone = authflow.normalize_phone(body.get("phone"))
            password = str(body.get("password") or "")
            keep = body.get("keep_signed_in", True) is not False
            if not phone:
                self._send_json({"ok": False, "code": "phone_required",
                                 "error": "휴대폰 번호를 정확히 입력해 주세요. 예) 010-1234-5678"}, 400)
                return
            if not password or not password.strip():
                self._send_json({"ok": False, "code": "password_required",
                                 "error": "비밀번호를 입력해 주세요."}, 400)
                return
            if self._member_blocked(phone):
                self._send_json({"ok": False, "code": "too_many",
                                 "error": "로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요."}, 429)
                return
            with db.session() as conn:
                user = db.get_user_by_phone(conn, phone)
                rule = db.get_active_alert_rule(conn, phone) if user else None
            if not user:
                self._record_member_fail(phone)
                self._send_json({"ok": False, "code": "not_member",
                                 "error": "가입된 번호가 없습니다. 무료 가입을 먼저 진행해 주세요."}, 404)
                return
            if not db.user_has_password(user):
                # 비밀번호 없이 가입한 회원(v79 기본값) — 문자 1회로 비밀번호를 정하게 안내한다.
                self._send_json({"ok": False, "code": "password_not_set",
                                 "error": "이 번호는 비밀번호 없이 가입되었습니다. 문자 인증 1회로 비밀번호를 정하면 다음부터 번호 + 비밀번호로 로그인합니다.",
                                 "reset_url": "/signup.html?mode=reset",
                                 "member": {"name": user.get("name"), "phone": phone}}, 409)
                return
            if not db.verify_password(password, user.get("password_hash")):
                self._record_member_fail(phone)
                self._send_json({"ok": False, "code": "bad_password",
                                 "error": "비밀번호가 일치하지 않습니다."}, 401)
                return
            self._clear_member_fails(phone)
            token_ttl, cookie_max_age = member_session_ttl_for(user)
            token = make_member_token(int(user["id"]), ttl=token_ttl)
            member = _member_json(user, rule)
            self._send_json({"ok": True, "member": member,
                             "session": {"days": token_ttl // 86400, "keep_signed_in": keep},
                             "next": "/?welcome=1"}, 200,
                            cookies=[self._member_cookie(token, max_age=cookie_max_age)])
            return

        if route == "/api/me/preferences":
            # PATCH 가 막힌 프록시·구형 브라우저를 위해 같은 동작을 POST 로도 받는다.
            self._handle_preferences_patch(body)
            return

        # ---------------------------------------------------- 아침 브리핑 · 단방향 봇 (PR #44)
        if route in ("/api/briefing/checkin", "/api/briefing/subscribe", "/api/me/telegram-link"):
            self._handle_briefing_member(route, body)
            return
        if route.startswith("/api/telegram/webhook"):
            # 텔레그램 봇 웹훅 — secret 경로가 맞을 때만 처리한다.
            self._handle_telegram_webhook(route, body)
            return

        if route in ("/api/logout", "/api/auth/logout"):
            # 명시적 로그아웃은 허용 번호라도 쿠키를 즉시 지운다(Max-Age=0).
            self._send_json({"ok": True, "member": None}, 200, cookies=[self._member_cookie(None)])
            return

        if route == "/api/password-reset":
            # 비밀번호 재설정: 문자 인증번호 1회 확인 후 새 비밀번호 저장 → 그대로 로그인 상태로.
            phone = authflow.normalize_phone(body.get("phone"))
            code = str(body.get("code") or "").strip()
            new_password = str(body.get("new_password") or body.get("password") or "")
            if not phone:
                self._send_json({"ok": False, "code": "phone_required",
                                 "error": "휴대폰 번호를 정확히 입력해 주세요."}, 400)
                return
            if not code:
                self._send_json({"ok": False, "code": "code_required",
                                 "error": "문자로 받은 인증번호 6자리를 입력해 주세요."}, 400)
                return
            if len(new_password) < db.PASSWORD_MIN:
                self._send_json({"ok": False, "code": "password_too_short",
                                 "error": f"새 비밀번호는 {db.PASSWORD_MIN}자 이상으로 정해 주세요."}, 400)
                return
            verified = authflow.verify(authflow.CHANNEL_SMS, phone, code)
            if not verified.get("ok"):
                name = verified.get("code")
                status = 429 if name in ("cooldown", "rate_limited", "too_many") else 400
                self._send_json(verified, status)
                return
            with db.session() as conn:
                user = db.get_user_by_phone(conn, phone)
                if not user:
                    self._send_json({"ok": False, "code": "not_member",
                                     "error": "가입된 번호가 없습니다. 무료 가입을 먼저 진행해 주세요."}, 404)
                    return
                try:
                    db.set_user_password(conn, phone, new_password)
                except ValueError as exc:
                    self._send_json({"ok": False, "code": "invalid_password", "error": str(exc)}, 400)
                    return
                user = db.get_user_by_phone(conn, phone)
                rule = db.get_active_alert_rule(conn, phone)
            token_ttl, cookie_max_age = member_session_ttl_for(user)
            token = make_member_token(int(user["id"]), ttl=token_ttl)
            self._send_json({"ok": True, "member": _member_json(user, rule),
                             "session": {"days": token_ttl // 86400, "keep_signed_in": True},
                             "message": "비밀번호를 새로 설정했습니다. 바로 로그인되었습니다."}, 200,
                            cookies=[self._member_cookie(token, max_age=cookie_max_age)])
            return

        if route in ("/api/auth/send-email-otp", "/api/auth/verify-email-otp",
                     "/api/auth/send-sms-otp", "/api/auth/send-otp", "/api/auth/verify-sms-otp"):
            self._handle_auth_otp(route, body)
            return

        if route == "/api/push/subscribe":
            # 이 기기 푸시 구독 저장 (가입 전엔 번호 없이, 가입 후 다시 부르면 번호가 연결된다)
            self._handle_push_subscribe(body)
            return
        if route == "/api/push/test":
            # 이 기기로 테스트 푸시 1건 — 구독이 실제로 살아 있는지 확인
            self._handle_push_test(body)
            return

        if route == "/api/signup":
            # 휴대폰 1단계 가입(2026-12-06 복구): 휴대폰 번호와 인증번호(OTP) 확인이 **필수**다.
            #   번호 없는 'web' 무인증 가입을 막아 어드민 회원 관리에 연락처 없는 회원이 쌓이지 않게 한다.
            # email·name 은 여전히 선택이다(휴대폰 OTP 하나로 가입 완료).
            # 이메일은 인증번호(OTP)를 요구하지 않고 형식만 확인해 저장한다(무인증 주소).
            email = str(body.get("email", "") or "").strip().lower() or None
            raw_name = body.get("name")
            name = (str(raw_name).strip() if raw_name is not None else "") or None
            phone = authflow.normalize_phone(body.get("phone"))
            raw_provider = body.get("provider")
            provider = ((str(raw_provider).strip().lower() if raw_provider is not None else "")
                        or ("email" if email else "phone"))
            watchlist = body.get("watchlist") or []
            # v76 광고 유입 출처 — 가입 화면이 URL·세션 저장소에서 모아 보낸 값.
            #   DB 에는 **처음 가입한 순간의 유입만** 남긴다(재방문이 캠페인을 덮지 않음 · db.upsert_user).
            attribution = {
                "utm_source": body.get("utm_source"),
                "utm_medium": body.get("utm_medium"),
                "utm_campaign": body.get("utm_campaign"),
                "utm_content": body.get("utm_content"),
                "referrer": body.get("referrer"),
            }
            # 지표 조건 알림(선택): {metric, operator, threshold, label?} — 무료 회원 1인당 활성 1개
            raw_alert = body.get("alert_rule")
            alert_rule = None
            if raw_alert is not None:
                try:
                    alert_rule = _parse_alert_rule(raw_alert)
                except ValueError as exc:
                    self._send_json({"ok": False, "code": "invalid_alert_rule", "error": str(exc)}, 400)
                    return
            # 동의 여부를 보내지 않은 요청(관심자산만 수정 등)은 기존 동의 이력을 지우지 않는다.
            #   v81: 문자열 "false"·0 같은 값이 bool("false")=True 로 새지 않게 값을 해석해 받는다.
            raw_marketing = body.get("marketing_agreed")
            marketing_agreed = _parse_consent_flag(raw_marketing)
            # v91 — 가입 직전의 종목 진단 맥락(선택). 형식이 맞을 때만 회원에 붙인다.
            diagnosis = parse_diagnosis_context(body.get("diagnosis_context"))
            # 재방문 로그인용 비밀번호 — v79(2026-12-09)부터 **선택**이다.
            #   가입은 휴대폰 번호 + 인증번호 6자리로 끝난다. 비밀번호를 보낸 경우에만 해시로 저장하고,
            #   이미 비밀번호가 있는 회원의 설정 저장 요청이 비밀번호를 지우지 않는다(빈 문자열 = 그대로).
            raw_password = body.get("password")
            password = str(raw_password).strip() if raw_password is not None else ""
            if password and not (db.PASSWORD_MIN <= len(password) <= db.PASSWORD_MAX):
                self._send_json({"ok": False, "code": "invalid_password",
                                 "error": f"비밀번호는 {db.PASSWORD_MIN}자 이상 {db.PASSWORD_MAX}자 이하로 정해 주세요."}, 400)
                return
            if email and not EMAIL_RE.match(email):
                self._send_json({"ok": False, "error": "이메일 형식을 확인해 주세요."}, 400)
                return
            if name and len(name) > 40:
                self._send_json({"ok": False, "code": "name_too_long",
                                 "error": "성함 또는 닉네임은 40자 이내로 입력해 주세요."}, 400)
                return
            if not phone:
                # 2026-12-06: 휴대폰 번호는 다시 필수다. 번호 없이(web·이메일만) 만드는 계정은 받지 않는다.
                self._send_json({"ok": False, "code": "phone_required",
                                 "error": "휴대폰 번호를 정확히 입력해 주세요. 예) 010-1234-5678"},
                                400)
                return
            if provider not in PROVIDERS:
                self._send_json({"ok": False, "error": f"지원하지 않는 provider 입니다: {provider}"}, 400)
                return
            if not isinstance(watchlist, list):
                self._send_json({"ok": False, "error": "watchlist 는 배열이어야 합니다."}, 400)
                return
            unknown = [a for a in watchlist if a not in config.WATCHLIST_ASSETS]
            if unknown:
                self._send_json(
                    {"ok": False, "error": "지원하지 않는 관심자산입니다.", "unknown": unknown,
                     "allowed": config.WATCHLIST_ASSETS},
                    400,
                )
                return
            with db.session() as conn:
                # 휴대폰 인증은 번호 기준 기록을 본다(1단계 퍼널).
                pstate = authflow.phone_state(conn, phone)
                # 이메일은 인증을 요구하지 않지만, 예전 '이메일 + 휴대폰' 인증 흐름의
                # 기록이 남아 있으면 그 기록도 휴대폰 인증 근거로 호환한다.
                estate = (authflow.verification_state(conn, email) if email
                          else {"email_verified": False, "phone_verified": False, "phone": None})
                email_user = db.get_user(conn, email) if email else None
                phone_user = db.get_user_by_phone(conn, phone)
            email_ok = bool(estate["email_verified"])
            phone_ok = bool(pstate["phone_verified"]) or bool(
                estate["phone_verified"] and estate.get("phone") == phone
            )
            # 2026-12-06: 휴대폰 인증번호(솔라피 SMS OTP) 확인을 마쳐야만 가입을 만든다.
            # 인증 없이 이메일 보유 여부를 묻지 못하게 인증을 먼저 확인한다.
            if not phone_ok:
                self._send_json({
                    "ok": False,
                    "code": "verification_required",
                    "error": "휴대폰 본인인증을 먼저 마쳐 주세요.",
                    "email_verified": bool(email_ok),
                    "phone_verified": False,
                }, 403)
                return
            # 2026-12-09 v79: 가입은 휴대폰 인증번호 확인만으로 끝난다(비밀번호 단계 제거).
            #   비밀번호 없이 만든 회원은 이 기기에서 30일 세션이 유지되고,
            #   다른 기기에서는 같은 번호로 인증번호를 한 번 더 받아 들어오거나,
            #   로그인 창의 [비밀번호 재설정](문자 1회)에서 비밀번호를 정해 번호+비밀번호로 로그인한다.
            #   이미 비밀번호를 정한 회원의 2단계 설정 저장(관심자산·알림)은 비밀번호를 다시 받지 않는다.
            # 이메일은 OTP 없이 받는다. 이미 다른 회원이 쓰는 이메일·휴대폰이면
            # 남의 계정을 덮어쓰지 않고 409 로 돌려준다.
            if email and email_user and phone_user and int(email_user["id"]) != int(phone_user["id"]):
                self._send_json({
                    "ok": False,
                    "code": "email_in_use",
                    "error": "이 이메일과 휴대폰 번호가 서로 다른 회원으로 등록되어 있습니다. 다른 이메일을 입력하거나 이메일을 비워 주세요.",
                }, 409)
                return
            if email and email_user:
                owner_phone = (email_user.get("phone") or "").strip()
                if owner_phone and authflow.normalize_phone(owner_phone) != phone:
                    self._send_json({
                        "ok": False,
                        "code": "email_in_use",
                        "error": "이미 다른 휴대폰 번호로 가입된 이메일입니다. 다른 이메일을 입력하거나 이메일을 비워 주세요.",
                    }, 409)
                    return
            if email and phone_user:
                owner_email = (phone_user.get("email") or "").strip().lower()
                if owner_email and owner_email != email:
                    self._send_json({
                        "ok": False,
                        "code": "email_in_use",
                        "error": "이미 다른 이메일로 가입된 휴대폰 번호입니다. 등록된 이메일을 쓰시거나 이메일을 비워 주세요.",
                    }, 409)
                    return
            with db.session() as conn:
                existing = (db.get_user(conn, email) if email else None) or db.get_user_by_phone(conn, phone)
                # v81(2026-12-09): 전자책·핵심 안내 수신 동의는 **새로 가입하는 회원의 필수 조건**이다.
                #   이미 있는 회원의 2단계 설정 저장(/api/signup 재호출)은 동의를 다시 요구하지 않는다.
                if existing is None and marketing_agreed is not True:
                    self._send_json({
                        "ok": False,
                        "code": "marketing_consent_required",
                        "error": "전자책 발송 및 핵심 안내 수신 동의(필수)에 체크해 주세요.",
                    }, 400)
                    return
                # 알림은 **처음 만든 계정**(signup)과 **번호를 처음 붙이는 계정**(phone)에서만 한 통 —
                #   같은 회원의 재로그인·설정 저장(관심자산 변경)에는 다시 보내지 않는다.
                alert_kind = signup_alert_kind(existing)
                # 이미 가입한 회원을 다시 진행할 때 빈 목록으로 기존 관심자산을 지우지 않는다.
                effective = watchlist if (watchlist or not existing) else None
                user = db.upsert_user(
                    conn, email=email, name=name, provider=provider, watchlist=effective,
                    phone=phone, email_verified=(True if email_ok else None), phone_verified=True,
                    marketing_agreed=marketing_agreed, attribution=attribution,
                )
                if alert_rule:
                    saved_alert = db.upsert_user_alert_rule(
                        conn, phone=phone, user_id=int(user["id"]),
                        metric=alert_rule["metric"], operator=alert_rule["operator"],
                        threshold=alert_rule["threshold"], label=alert_rule["label"],
                        cooldown_minutes=alert_rule["cooldown_minutes"],
                    )
                else:
                    saved_alert = db.get_active_alert_rule(conn, phone)
                if password:
                    db.set_user_password(conn, phone, password)
                    user = db.get_user_by_phone(conn, phone) or user
                # v91 — 진단 맥락은 회원 행에 마지막 값으로 갱신한다(어드민·텔레그램이 이 값을 읽는다).
                if diagnosis and user:
                    db.save_user_diagnosis(
                        conn, user_id=int(user["id"]), phone=phone,
                        ticker=diagnosis["ticker"], pnl_band=diagnosis["pnl_band"],
                        concern=diagnosis["concern"], risk_label=diagnosis.get("risk_label"),
                    )
                    user = db.get_user_by_id(conn, int(user["id"])) or user
            # 신규 가입·전화번호 등록 알림 — 운영자 텔레그램(설정된 경우에만, 응답을 기다리지 않음)
            if alert_kind:
                notify_admin_signup(
                    kind=alert_kind,
                    name=(user.get("name") if user else None) or name,
                    phone=phone,
                    email=(user.get("email") if user else None) or email,
                    assets=(user.get("watchlist") if user else None) or (watchlist or []),
                    alert_summary=_alert_summary_text(saved_alert),
                    marketing_agreed=bool((user or {}).get("marketing_agreed")),
                    attribution=_signup_attribution(user, attribution),
                    diagnosis=({
                        "ticker": (user or {}).get("diagnosis_ticker"),
                        "pnl_band": (user or {}).get("diagnosis_pnl_band"),
                        "concern": (user or {}).get("diagnosis_concern"),
                    } if (user or {}).get("diagnosis_ticker") else None),
                )
            # 이 기기에서는 30일 동안 로그인 상태 유지 (쿠키 + 화면용 회원 정보) — 허용 번호는 더 길게
            token_ttl, cookie_max_age = member_session_ttl_for(user)
            token = make_member_token(int(user["id"]), ttl=token_ttl)
            self._send_json({"ok": True, "user": _public_user_json(user),
                             "member": _member_json(user, saved_alert),
                             "session": {"days": token_ttl // 86400},
                             "alert_rule": _alert_rule_json(saved_alert),
                             # 휴대폰 인증번호 확인을 마친 회원만 가입되므로 항상 True 다(화면 호환용).
                             "phone_verified": bool(user.get("phone_verified")),
                             # v79 — 비밀번호 없이 가입한 회원에게 화면이 ‘나중에 정할 수 있다’를 안내한다.
                             "password_set": db.user_has_password(user),
                             "next": "/?reserved=1"}, 201,
                            cookies=[self._member_cookie(token, max_age=cookie_max_age)])
            return

        if route == "/api/watchlist":
            # 2026-12-08 보안: 번호만 알면 남의 관심종목을 덮어쓰고 `SELECT *`(해시·토큰 포함)를
            #   돌려주던 경로였다. 이제 본인 세션 쿠키가 있어야만, 본인 목록만 바꿀 수 있다.
            watchlist = body.get("watchlist")
            if not isinstance(watchlist, list):
                self._send_json({"ok": False, "error": "watchlist 는 배열이어야 합니다."}, 400)
                return
            unknown = [a for a in watchlist if a not in config.WATCHLIST_ASSETS]
            if unknown:
                self._send_json({"ok": False, "error": "지원하지 않는 관심자산입니다.", "unknown": unknown}, 400)
                return
            with db.session() as conn:
                member = self._member_user(conn)
                if not member:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인한 회원만 관심자산을 바꿀 수 있습니다.",
                                     "login": "/?login=1"}, 401)
                    return
                user = db.set_watchlist_by_id(conn, int(member["id"]), watchlist)
            self._send_json({"ok": True, "user": _public_user_json(user or member)})
            return

        if route == "/api/me/watchlist/toggle":
            # P2 관심종목 별표 — 글 상세에서 한 번 누를 때마다 추가/해제.
            symbol = str(body.get("symbol") or "").strip()[:40]
            if not symbol:
                self._send_json({"ok": False, "error": "종목을 지정해 주세요."}, 400)
                return
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인이 필요합니다."}, 401)
                    return
                current = list(db.member_preferences(user).get("watchlist") or [])
                if symbol in current:
                    current.remove(symbol)
                    watched = False
                else:
                    if len(current) >= MEMBER_WATCHLIST_MAX:
                        self._send_json({"ok": False, "code": "watchlist_full",
                                         "error": f"관심종목은 최대 {MEMBER_WATCHLIST_MAX}개까지입니다."}, 400)
                        return
                    current.append(symbol)
                    watched = True
                db.set_watchlist_by_id(conn, int(user["id"]), current)
            self._send_json({"ok": True, "watched": watched, "symbol": symbol,
                             "watchlist": current}, 200)
            return

        if route == "/api/me/watch-rules":
            # 종목별 등급·유형·조용 시간·발송 방식 저장(보낸 목록이 최종 상태).
            rules = body.get("rules")
            if not isinstance(rules, list):
                self._send_json({"ok": False, "error": "rules 는 배열이어야 합니다."}, 400)
                return
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인이 필요합니다."}, 401)
                    return
                saved = db.save_watch_rules(conn, int(user["id"]), rules)
                watchlist = db.member_preferences(user).get("watchlist") or []
            self._send_json({"ok": True, **p2.rule_summary(saved, watchlist)}, 200)
            return

        if route == "/api/event-reminders":
            # 공식 일정 '발표 10분 전 알림 예약' 저장 — 로그인 회원만(비로그인은 가입 화면으로).
            event_id = str(body.get("event_id") or "").strip()
            if not event_id:
                self._send_json({"ok": False, "code": "event_required",
                                 "error": "예약할 일정을 골라 주세요."}, 400)
                return
            calendar = config.load_calendar()
            event = next((e for e in (calendar.get("events") or []) if e.get("id") == event_id), None)
            if not event:
                self._send_json({"ok": False, "code": "event_not_found",
                                 "error": "공식 일정에서 찾을 수 없는 일정입니다."}, 404)
                return
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인 후 알림을 예약할 수 있습니다.",
                                     "signup_url": f"signup.html?watch={urllib.parse.quote(str(event.get('watch') or event_id))}"}, 401)
                    return
                phone = str(user.get("phone") or "")
                if (db.count_event_reminders(conn, phone) >= config.EVENT_REMINDER_MAX_PER_USER
                        and not db.get_event_reminder(conn, phone, event_id)):
                    self._send_json({"ok": False, "code": "too_many",
                                     "error": f"일정 알림은 최대 {config.EVENT_REMINDER_MAX_PER_USER}개까지 예약할 수 있습니다."}, 400)
                    return
                reminder = db.upsert_event_reminder(
                    conn, phone=phone, event_id=event_id,
                    event_title=str(event.get("title") or ""),
                    event_at=str(event.get("datetime_kst") or ""),
                    lead_minutes=config.EVENT_REMINDER_LEAD_MINUTES,
                    user_id=int(user["id"]),
                )
                if not reminder:
                    self._send_json({"ok": False, "code": "event_passed",
                                     "error": "이미 발표 시각이 지난 일정입니다."}, 400)
                    return
                has_push = bool(db.list_push_subscriptions(conn, active_only=True, phone=phone))
            self._send_json({
                "ok": True, "reminder": reminder,
                "push_ready": has_push,
                "message": (f"발표 {config.EVENT_REMINDER_LEAD_MINUTES}분 전에 이 기기 푸시로 알려드립니다."
                            if has_push else
                            f"예약을 저장했습니다. 이 기기 푸시를 켜면 발표 {config.EVENT_REMINDER_LEAD_MINUTES}분 전에 알림이 도착합니다."),
            }, 200)
            return

        if route == "/api/alerts":
            # P0-6: 세션 전용. body 의 phone 은 무시하고 쿠키로 찾은 회원의 번호만 쓴다.
            #   {alert_rule: {metric, operator, threshold, label?}} → 설정/교체
            #   {active: false} → 끄기
            with db.session() as conn:
                user = self._member_user(conn)
            if not user:
                # 비로그인·타인 조회 모두 같은 응답(가입 여부 노출 없음).
                self._send_json({"ok": False, "code": "unauthorized",
                                 "error": "로그인이 필요합니다."}, 401)
                return
            phone = authflow.normalize_phone(user.get("phone"))
            raw_active = body.get("active")
            raw_alert = body.get("alert_rule")
            if not phone:
                # 번호 없이 가입한 회원 — 지표 알림은 번호 인증(SMS) 뒤에 켤 수 있다.
                self._send_json({"ok": False, "code": "phone_verification_required",
                                 "error": "지표 알림은 휴대폰 번호 인증 후에 켤 수 있습니다."},
                                409)
                return
            if raw_active is False:
                with db.session() as conn:
                    changed = db.set_alert_rules_active(conn, phone, False)
                self._send_json({"ok": True, "phone": db.mask_phone(phone), "alert_rule": None,
                                 "changed": changed, "message": "지표 알림을 껐습니다."}, 200)
                return
            if raw_alert is None:
                self._send_json({"ok": False, "code": "alert_rule_required",
                                 "error": "설정할 알림 조건(alert_rule) 또는 active:false 가 필요합니다."}, 400)
                return
            try:
                parsed = _parse_alert_rule(raw_alert)
            except ValueError as exc:
                self._send_json({"ok": False, "code": "invalid_alert_rule", "error": str(exc)}, 400)
                return
            with db.session() as conn:
                saved = db.upsert_user_alert_rule(
                    conn, phone=phone, user_id=int(user["id"]), metric=parsed["metric"],
                    operator=parsed["operator"], threshold=parsed["threshold"],
                    label=parsed["label"], cooldown_minutes=parsed["cooldown_minutes"],
                )
            self._send_json({"ok": True, "phone": db.mask_phone(phone),
                             "alert_rule": _alert_rule_json(saved),
                             "message": "지표 알림 조건을 저장했습니다."}, 200)
            return

        self._send_json({"ok": False, "error": "not found"}, 404)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_DELETE(self) -> None:  # noqa: N802
        """운영자 댓글 삭제 — /api/admin/comments/<id> (대댓글 포함)
        회원 일정 알림 예약 취소 — /api/event-reminders/<event_id>"""
        route = unquote(urlparse(self.path).path)
        reminder_match = re.fullmatch(r"/api/event-reminders/([A-Za-z0-9._-]{1,80})", route)
        if reminder_match:
            if self._cross_origin():
                self._send_json({"ok": False, "error": "cross-origin 요청은 허용하지 않습니다."}, 403)
                return
            event_id = reminder_match.group(1)
            with db.session() as conn:
                user = self._member_user(conn)
                if not user:
                    self._send_json({"ok": False, "code": "login_required",
                                     "error": "로그인 후 예약을 취소할 수 있습니다."}, 401)
                    return
                removed = db.delete_event_reminder(conn, str(user.get("phone") or ""), event_id)
            self._send_json({"ok": True, "event_id": event_id, "deleted": removed,
                             "message": "일정 알림 예약을 취소했습니다."}, 200)
            return
        match = re.fullmatch(r"/api/admin/comments/(\d+)", route)
        if not match:
            self._send_json({"ok": False, "error": "method not allowed"}, 405)
            return
        if self._cross_origin():
            self._send_json({"ok": False, "error": "cross-origin 요청은 허용하지 않습니다."}, 403)
            return
        if not self._require_admin():
            return
        comment_id = int(match.group(1))
        with db.session() as conn:
            removed = db.delete_comment(conn, comment_id)
            total = db.count_comments(conn)
        if not removed:
            self._send_json({"ok": False, "error": "해당 댓글이 없습니다."}, 404)
            return
        audit("comment_delete",
              f"#{comment_id} · 글 #{removed.get('post_id')} · {str(removed.get('body') or '')[:60]}",
              self._client_ip())
        self._send_json({"ok": True, "id": comment_id, "post_id": removed.get("post_id"),
                         "deleted": 1 + int(removed.get("replies") or 0), "total": total})

    def do_PATCH(self) -> None:  # noqa: N802
        """회원 알림 설정 · 운영자 리드 상태 · 운영 문구 편집."""
        route = unquote(urlparse(self.path).path)
        if route == "/api/me/preferences":
            self._handle_preferences_patch()
            return

        if route.startswith("/api/admin"):
            if self._cross_origin():
                self._read_json_body()
                self._send_json({"ok": False, "error": "cross-origin 요청은 허용하지 않습니다."}, 403)
                return
            body = self._read_json_body()
            if body is None:
                self._send_json({"ok": False, "error": "JSON 본문이 필요합니다."}, 400)
                return
            if route == "/api/admin/editorial":
                self._handle_editorial_patch(body)
                return
            match = re.fullmatch(r"/api/admin/leads/(\d+)", route)
            if match:
                self._handle_lead_patch(int(match.group(1)), body)
                return
            if not self._require_admin():
                return
            self._send_json({"ok": False, "error": "not found"}, 404)
            return

        self._send_json({"ok": False, "error": "method not allowed"}, 405)

    # ------------------------------------------------ 운영자: 리드 · 문구 편집
    def _handle_lead_patch(self, lead_id: int, body: dict) -> None:
        """PATCH /api/admin/leads/<id> — 상태(waiting/replied/done)·운영자 메모."""
        if not self._require_admin():
            return
        status = body.get("status")
        status = str(status).strip() if status is not None else None
        note = body.get("note")
        note = str(note) if note is not None else None
        if status is None and note is None:
            self._send_json({"ok": False, "error": "바꿀 값(status·note)이 필요합니다."}, 400)
            return
        try:
            with db.session() as conn:
                lead = db.update_lead(conn, lead_id, status=status, note=note)
                counts = db.lead_counts(conn)
        except ValueError as exc:
            self._send_json({"ok": False, "code": "invalid_status", "error": str(exc)}, 400)
            return
        if not lead:
            self._send_json({"ok": False, "error": "해당 리드가 없습니다."}, 404)
            return
        audit("lead_update", f"#{lead_id} · {lead.get('kind')} · {lead.get('status')}"
              + (f" · 메모 {str(lead.get('note') or '')[:40]}" if note is not None else ""),
              self._client_ip())
        self._send_json({"ok": True, "lead": lead, "counts": counts})

    # ------------------------------------------------ v76: 광고 전환 추적 설정
    def _handle_ads_settings_save(self, body: dict) -> None:
        """POST /api/admin/settings — 메타 픽셀 ID 저장(숫자만 · 빈 값은 해제).

        저장 직후 공개 페이지에 반영된다(서버 캐시 없음 — 설정을 읽는 대로 주입).
        """
        if "meta_pixel_id" not in body:
            self._send_json({"ok": False, "error": "저장할 항목(meta_pixel_id)이 필요합니다."}, 400)
            return
        raw = str(body.get("meta_pixel_id") or "").strip()
        if raw and not META_PIXEL_ID_RE.match(raw):
            self._send_json({
                "ok": False, "code": "invalid_pixel_id",
                "error": "메타 픽셀 ID는 숫자만 5~20자리로 넣어 주세요. (예: 1234567890123456)",
            }, 400)
            return
        with db.session() as conn:
            db.set_settings(conn, {"meta_pixel_id": raw},
                            updated_by=f"admin@{self._client_ip()}")
        audit("ads_settings", f"meta_pixel_id={'설정 ' + raw if raw else '해제(빈 값)'}"
              + (" · .env META_PIXEL_ID 로 대체" if not raw else ""), self._client_ip())
        payload = _ads_settings_payload()
        self._send_json({"ok": True,
                         "message": ("메타 픽셀을 켰습니다. 공개 페이지에 바로 반영됩니다."
                                     if payload["ads"]["meta_pixel_enabled"]
                                     else "메타 픽셀을 껐습니다. 공개 페이지에서 스크립트를 빼습니다."),
                         **payload})

    # ------------------------------------------------ v78 신규 가입 텔레그램 알림 연결
    def _handle_admin_telegram_save(self, body: dict) -> None:
        """POST /api/admin/telegram — 봇 토큰·chat id 저장(빈 값은 '연결 해제').

        토큰은 저장 뒤에도 화면·API 에 원문으로 나가지 않는다. 봇 토큰 칸이 비어 있으면
        **이미 저장된 토큰을 그대로 쓰고** 채팅 ID 만 바꿀 수 있다.
        """
        saved = admin_alert_saved_settings()
        if str(body.get("clear") or "").strip().lower() in ("1", "true", "yes", "on"):
            with db.session() as conn:
                db.set_settings(conn, {ADMIN_ALERT_SETTING_TOKEN: "", ADMIN_ALERT_SETTING_CHAT: ""},
                                updated_by=f"admin@{self._client_ip()}")
            audit("telegram_alert_settings", "연결 해제(빈 값)", self._client_ip())
            payload = admin_telegram_payload()
            self._send_json({"ok": True, "message": "저장한 봇 토큰·채팅 ID를 지웠습니다."
                             + (" .env 값이 있으면 그것으로 계속 동작합니다."
                                if payload["telegram"]["configured"] else ""),
                             **payload})
            return

        raw_token = str(body.get("bot_token") or "").strip()
        chat_id = str(body.get("chat_id") or "").strip()
        # 화면에 보이는 마스킹 값을 그대로 저장하지 않는다 — 채팅 ID 만 바꾸는 경우다.
        if "•" in raw_token:
            raw_token = ""
        token = raw_token or saved["bot_token"]
        if not token:
            self._send_json({"ok": False, "code": "token_required",
                             "error": "봇 토큰을 먼저 넣어 주세요. BotFather 에서 받은 값을 그대로 붙이면 됩니다."}, 400)
            return
        if not TELEGRAM_TOKEN_RE.match(token):
            self._send_json({"ok": False, "code": "invalid_token",
                             "error": "봇 토큰 형식이 아닙니다. `123456789:AA…` 처럼 숫자:문자열 전체를 붙여넣어 주세요."}, 400)
            return
        if not chat_id:
            self._send_json({"ok": False, "code": "chat_required",
                             "error": "채팅 ID가 필요합니다. '내 채팅 ID 가져오기'를 누르면 자동으로 찾습니다."}, 400)
            return
        if not TELEGRAM_CHAT_RE.match(chat_id):
            self._send_json({"ok": False, "code": "invalid_chat_id",
                             "error": "채팅 ID는 숫자(예: 123456789 · -1001234567890) 또는 @채널 아이디로 넣어 주세요."}, 400)
            return
        with db.session() as conn:
            db.set_settings(conn, {ADMIN_ALERT_SETTING_TOKEN: token,
                                   ADMIN_ALERT_SETTING_CHAT: chat_id},
                            updated_by=f"admin@{self._client_ip()}")
        audit("telegram_alert_settings",
              f"token={mask_telegram_token(token)} · chat_id={chat_id}", self._client_ip())
        payload = admin_telegram_payload()
        self._send_json({"ok": True,
                         "message": ("저장했습니다. '테스트 알림 보내기'로 확인해 보세요. "
                                     "VPS 를 다시 빌드하지 않아도 바로 동작합니다."),
                         **payload})

    def _handle_admin_telegram_test(self) -> None:
        """POST /api/admin/telegram/test — 지금 설정으로 테스트 알림 한 통(기다려서 결과를 돌려준다)."""
        result = send_admin_telegram_test()
        if result.get("code") == "not_configured":
            self._send_json({"ok": False, "code": "not_configured",
                             "error": result.get("error"), **admin_telegram_payload()}, 400)
            return
        audit("telegram_alert_test",
              "성공" if result.get("ok") else f"실패: {str(result.get('error') or '')[:80]}",
              self._client_ip())
        if not result.get("ok"):
            # 텔레그램이 돌려준 사유(잘못된 토큰·chat id·차단)를 그대로 화면에 보인다.
            self._send_json({"ok": False, "code": "send_failed",
                             "error": result.get("error") or "텔레그램에 보내지 못했습니다.",
                             "source": result.get("source")}, 400)
            return
        self._send_json({"ok": True, "source": result.get("source"),
                         "message": "테스트 알림을 보냈습니다. 텔레그램에서 확인해 주세요."})

    def _handle_admin_telegram_discover(self, body: dict) -> None:
        """POST /api/admin/telegram/discover — getUpdates 로 내 chat id 후보를 찾아 준다."""
        raw_token = str(body.get("bot_token") or "").strip()
        if "•" in raw_token:
            raw_token = ""
        token = raw_token or admin_telegram_config()["token"]
        result = telegram_chat_candidates(token)
        if not result.get("ok"):
            self._send_json({"ok": False, "code": result.get("code") or "discover_failed",
                             "error": result.get("error") or "채팅 ID를 찾지 못했습니다."}, 400)
            return
        self._send_json(result)

    def _handle_editorial_patch(self, body: dict) -> None:
        """PATCH /api/admin/editorial — 히어로 카피·오늘의 한 장 저장(즉시 첫 HTML 반영)."""
        if not self._require_admin():
            return
        values: dict[str, str] = {}
        hero = body.get("hero") if isinstance(body.get("hero"), dict) else {}
        today = body.get("today") if isinstance(body.get("today"), dict) else {}
        pairs = {
            "hero_main": body.get("hero_main", hero.get("main")),
            "hero_sub": body.get("hero_sub", hero.get("sub")),
            "today_title": body.get("today_title", today.get("title")),
            "today_conclusion": body.get("today_conclusion", today.get("conclusion")),
            "today_source": body.get("today_source", today.get("source")),
            "today_verified_at": body.get("today_verified_at", today.get("verified_at")),
            "today_assets": body.get("today_assets", today.get("assets")),
        }
        for key, value in pairs.items():
            if value is None:
                continue
            text = str(value).strip()
            limit = EDITORIAL_FIELDS[key][1]
            if len(text) > limit:
                self._send_json({"ok": False, "code": "too_long",
                                 "error": f"{EDITORIAL_FIELDS[key][0]}는 {limit}자 이내로 적어 주세요."},
                                400)
                return
            values[key] = text

        enabled = body.get("today_enabled", today.get("enabled"))
        if enabled is not None:
            values["today_enabled"] = "1" if str(enabled).strip().lower() in (
                "1", "true", "yes", "on") else "0"
        if values.get("today_title") or values.get("today_enabled") == "1":
            values["today_updated_at"] = config.iso_kst()

        with db.session() as conn:
            stored = db.set_settings(conn, values)
        # '오늘의 한 장'을 켰는데 제목이 없으면 저장 후에도 화면에는 기본 카드가 나간다 — 그대로 알린다.
        warning = None
        if str(stored.get("today_enabled") or "0") == "1" and not stored.get("today_title"):
            warning = "오늘의 한 장을 켰지만 제목이 비어 있어 사이트에는 자동 선정 카드가 나갑니다."
        # 3줄 고정 제목(PR #69) — 한 줄이 너무 길면 모바일에서 그 줄이 넘친다. 저장은 하되 알린다.
        warning = _hero_line_warning(stored.get("hero_main"), warning)
        audit("editorial_update", " · ".join(f"{k}={str(v)[:24]}" for k, v in values.items()),
              self._client_ip())
        settings = _editorial_settings()
        # P2 컴플라이언스 점검기 — 히어로 문구를 저장할 때도 금지어를 스캔해 결과를 돌려준다.
        compliance = p2.scan_editorial(settings)
        with db.session() as conn:
            db.record_compliance_scan(conn, "editorial", "hero", compliance["findings"])
        if compliance["findings"]:
            warning = (warning + " " if warning else "") + "히어로 문구에 금지 표현이 있습니다. 아래 점검 결과를 확인해 주세요."
        self._send_json({"ok": True, "warning": warning, "compliance": compliance, **settings})


# ---------------------------------------------------------------- 일정 알림 발송 루프 (PR #42)
# 공식 일정 '발표 10분 전' 예약은 cron 주기(10~15분)만으로는 제때 보내기 어렵다.
# 서버 프로세스가 45초마다 예약을 확인해 웹 푸시로 보낸다(문자 발송 없음).
# db.claim_due_event_reminders 로 선점하므로 collector.py --alerts-only cron 과 겹쳐도 한 번만 간다.
EVENT_REMINDER_TICK_SECONDS = 45.0


def start_event_reminder_loop(interval: float = EVENT_REMINDER_TICK_SECONDS):
    """예약 발송 데몬 스레드. CLAREDEX_EVENT_REMINDERS=0 이면 켜지 않는다(테스트용)."""
    flag = str(os.environ.get("CLAREDEX_EVENT_REMINDERS", "1")).strip().lower()
    if flag in ("0", "false", "no", "off"):
        return None

    def loop() -> None:
        import collector

        while True:
            try:
                with db.session() as conn:
                    result = collector.dispatch_event_reminders(conn)
                if result.get("sent"):
                    print(f"[일정 알림] {result['sent']}건 발송")
            except Exception as exc:  # noqa: BLE001 — 루프는 어떤 오류에도 멈추지 않는다
                print(f"[일정 알림] 확인 실패: {exc}")
            time.sleep(max(5.0, float(interval)))

    thread = threading.Thread(target=loop, name="claredex-event-reminders", daemon=True)
    thread.start()
    return thread


# ---------------------------------------------------------------- 알림 운영 루프 (PR #44)
# 60초마다: ① 하루 한 번 요약(08:00 KST) 발송 ② 발표 후 복기 스냅샷 기록
#           ③ 07:30 KST 아침 브리핑(텔레그램) ④ 5분마다 봇 폴링(웹훅 미설정 배포)
ALERT_OPS_TICK_SECONDS = 60.0


MISSED_EVENT_SCAN_SECONDS = 1800.0   # 30분 주기

# 2026-12-14 — 인스타 릴스 조회수 수집·학습 (ig_reels_learn). 1시간 주기.
REELS_LEARNING_TICK_SECONDS = 3600.0


def run_reels_learning_tick(now: datetime | None = None) -> dict:
    """인스타 릴스 6h/24h/72h 인사이트 수집 + 가중치 갱신 1회. 어떤 예외도 올리지 않는다.

    토큰이 없거나 학습할 릴스가 없으면 조용히 skipped 를 돌려준다(루프는 계속 돈다).
    """
    flag = str(os.environ.get("CLAREDEX_REELS_LEARNING", "1")).strip().lower()
    if flag in ("0", "false", "no", "off"):
        return {"ok": False, "reason": "disabled"}
    try:
        import ig_reels_learn

        return ig_reels_learn.safe_collect_insights_and_learn(now=now)
    except Exception as exc:  # noqa: BLE001 — 학습 실패가 알림·운영 루프를 멈추지 않는다
        print(f"[릴스 학습] 건너뜀: {exc}")
        return {"ok": False, "reason": "exception", "error": str(exc)}


def _resolve_covered_findings(conn, posts: list[dict], now: datetime) -> int:
    """이미 글이 나온 경고를 자동으로 닫는다 — 목록이 실제 상태와 어긋나지 않게.

    급변 글은 단계가 올라갈 때 기존 글을 갱신하므로, ±5% 경고가 남아 있어도 ±10% 글이
    있으면 해소된 것이다. 카드 stage 와 event_id 로만 판단하고, 근거가 없으면 열어 둔다.
    """
    cover = p2.coin_cover(posts)
    event_ids = {str(p.get("event_id")) for p in posts if p.get("event_id")}
    titles = [str(p.get("title") or "") for p in posts]
    resolved = 0
    for finding in db.list_findings(conn, status="open", limit=200):
        ref = str(finding.get("ref") or "")
        if "|" in ref:
            ref = ref.split("|", 1)[1]
        if finding.get("kind") == "coin_move":
            match = re.fullmatch(r"([A-Z0-9]{2,10}):(\d{4}-\d{2}-\d{2}):(\d+)", ref)
            if not match:
                continue
            signed = re.search(r"대비\s*([+-]?\d+(?:\.\d+)?)\s*%", str(finding.get("detail") or ""))
            direction = "rise" if signed and not signed.group(1).startswith("-") else "drop"
            if cover.get((match.group(1), match.group(2), direction), 0) >= int(match.group(3)):
                if db.resolve_finding(conn, int(finding["id"])):
                    resolved += 1
        elif finding.get("kind") == "event_result_missing":
            key = ref[len("event:"):] if ref.startswith("event:") else ref
            if key in event_ids or (key and any(key[:12] in title for title in titles)):
                if db.resolve_finding(conn, int(finding["id"])):
                    resolved += 1
        elif finding.get("kind") == "top_cap_filing_missing":
            # v89: 공시 미수집 경고는 해소 경로가 없어 한 번 뜨면 손으로 닫기 전까지 계속 남았다.
            #   그 회사 글이 경고 시점 전후로 올라왔으면 이미 다룬 것으로 보고 닫는다.
            corp = ""
            title = str(finding.get("title") or "")
            if "—" in title:
                corp = title.rsplit("—", 1)[-1].strip()
            if not corp and ref.startswith("dart:"):
                corp = ref[len("dart:"):].split(":", 1)[0]
            if not corp:
                continue
            try:
                detected = config.parse_kst(str(finding.get("detected_at") or ""))
            except Exception:  # noqa: BLE001
                detected = None
            for post in posts:
                if corp not in str(post.get("title") or ""):
                    continue
                try:
                    when = config.parse_kst(str(post.get("published_at") or post.get("verified_at") or ""))
                except Exception:  # noqa: BLE001
                    when = None
                if detected is None or when is None or when >= detected - timedelta(hours=6):
                    if db.resolve_finding(conn, int(finding["id"])):
                        resolved += 1
                    break
    return resolved


def run_missed_event_scan(now: datetime | None = None) -> dict:
    """놓친 사건 탐지 1회 — BTC/ETH 단계·발표 결과 글·시총 상위 공시 미수집.

    DART 목록 조회는 실패해도 나머지 점검을 막지 않는다(경고만 남기지 않고 건너뛴다).
    """
    now = now or config.now_kst()
    with db.session() as conn:
        posts = db.list_posts(conn, limit=400, include_hidden=True)
    try:
        market = get_market_payload()
    except Exception as exc:  # noqa: BLE001
        market = {"ok": False, "items": [], "error": str(exc)}
    dart_rows = None
    dart_note = "건너뜀"
    try:
        rows = (collector.fetch_dart_api(limit=20)
                or collector.fetch_dart_rss(limit=40, timeout=8))
        if rows:
            dart_rows = rows
            dart_note = f"{len(rows)}건 확인"
    except Exception as exc:  # noqa: BLE001
        dart_note = f"조회 실패: {str(exc)[:80]}"
    findings = p2.detect_missed_events(
        posts=posts, calendar=config.load_calendar(), market=market, now=now, dart_rows=dart_rows)
    with db.session() as conn:
        added = db.upsert_findings(conn, findings, day=now.strftime("%Y-%m-%d"))
        resolved = _resolve_covered_findings(conn, posts, now)
        open_count = len(db.list_findings(conn, status="open", limit=100))
    return {"scanned_at": config.iso_kst(now), "found": len(findings), "added": added,
            "resolved": resolved, "open": open_count, "dart": dart_note, "findings": findings}


def start_alert_ops_loop(interval: float = ALERT_OPS_TICK_SECONDS):
    """CLAREDEX_ALERT_OPS=0 이면 켜지 않는다(테스트용)."""
    flag = str(os.environ.get("CLAREDEX_ALERT_OPS", "1")).strip().lower()
    if flag in ("0", "false", "no", "off"):
        return None

    state = {"last_telegram_poll": 0.0, "last_missed_scan": 0.0,
             "last_reels_learning": 0.0}

    def loop() -> None:
        while True:
            try:
                now = config.now_kst()
                with db.session() as conn:
                    collector.dispatch_daily_digests(conn, now=now)
                with db.session() as conn:
                    briefing.capture_recap_snapshots(conn, now=now)
                # 사용자 결정(2026-12-05): 아침 브리핑 시각은 08:00 하나로 통일.
                if now.hour == p2.BRIEFING_HOUR and now.minute >= 0:
                    with db.session() as conn:
                        telegram_alerts.broadcast_morning_briefing(
                            conn, now=now, market=get_market_payload())
                # P2 놓친 사건 탐지 — 30분마다 한 번.
                if time.time() - state["last_missed_scan"] > MISSED_EVENT_SCAN_SECONDS:
                    state["last_missed_scan"] = time.time()
                    result = run_missed_event_scan(now=now)
                    if result.get("added"):
                        print(f"[놓친 사건] 새 경고 {result['added']}건")
                if telegram_alerts.configured() and time.time() - state["last_telegram_poll"] > 300:
                    with db.session() as conn:
                        telegram_alerts.poll_updates(conn, now=now)
                    state["last_telegram_poll"] = time.time()
                # 인스타 릴스 인사이트 수집·학습 — 1시간마다. 따로 감싸서 이 실패가 위 작업을 막지 않게.
                if time.time() - state["last_reels_learning"] > REELS_LEARNING_TICK_SECONDS:
                    state["last_reels_learning"] = time.time()
                    try:
                        learned = run_reels_learning_tick(now=now)
                        if learned.get("updated"):
                            print(f"[릴스 학습] 인사이트 갱신 {learned['updated']}편")
                    except Exception as exc:  # noqa: BLE001
                        print(f"[릴스 학습] 확인 실패: {exc}")
            except Exception as exc:  # noqa: BLE001 — 루프는 어떤 오류에도 멈추지 않는다
                print(f"[알림 운영] 확인 실패: {exc}")
            time.sleep(max(10.0, float(interval)))

    thread = threading.Thread(target=loop, name="claredex-alert-ops", daemon=True)
    thread.start()
    return thread


def warm_reaction_stats() -> threading.Thread:
    """과거 반응 통계·복기 카드를 백그라운드에서 미리 계산해 첫 화면이 기다리지 않게 한다."""
    def worker() -> None:
        try:
            briefing.reaction_stats()
        except Exception as exc:  # noqa: BLE001
            print(f"[반응 통계] 미리 계산 건너뜀: {exc}")
        try:
            with db.session() as conn:
                briefing.build_recap(conn)
        except Exception as exc:  # noqa: BLE001
            print(f"[복기 카드] 미리 계산 건너뜀: {exc}")

    thread = threading.Thread(target=worker, name="claredex-reaction-stats", daemon=True)
    thread.start()
    return thread


def warm_history_insights() -> threading.Thread:
    """v70 — 공포탐욕 구간 과거 사례를 백그라운드에서 미리 계산해 첫 화면이 기다리지 않게 한다."""
    def worker() -> None:
        try:
            history_insights.market_insight()
        except Exception as exc:  # noqa: BLE001
            print(f"[과거 사례] 미리 계산 건너뜀: {exc}")

    thread = threading.Thread(target=worker, name="claredex-history-insights", daemon=True)
    thread.start()
    return thread


def serve(port: int = 8000, host: str = "0.0.0.0") -> ThreadingHTTPServer:
    generated = bootstrap_admin_password()
    if generated:
        print("[admin] 최초 기동 — 임의의 관리자 비밀번호를 만들어 "
              f"{ADMIN_AUTH_PATH} 에 해시로 저장했습니다.", flush=True)
        print(f"[admin] 초기 비밀번호: {generated}", flush=True)
        print("[admin] 위 값은 이 기동 로그에만 1회 표시됩니다. 로그인 후 "
              "/admin/ 보안·설정에서 바로 바꾸고 2단차 인증을 켜세요.", flush=True)
    source = admin_password_source()
    if source == "unset":
        print("[admin] ⚠ 관리자 비밀번호가 설정되지 않았습니다 — /admin/ 로그인이 불가능합니다. "
              "ADMIN_PASSWORD 환경변수를 설정하거나 data/admin_auth.json 을 복구하세요.")
    elif source == "env":
        print("[admin] 초기 비밀번호: 환경변수 ADMIN_PASSWORD 사용 중 "
              "(/admin/ 보안 탭에서 변경하면 data/admin_auth.json 해시가 우선합니다)")
    else:
        info = admin_auth_info()
        print(f"[admin] 비밀번호: {ADMIN_AUTH_PATH} 해시 사용 (갱신 {info.get('updated_at') or '—'})")
    db.init_db()
    recover_collect_job()
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    return httpd


def main() -> int:
    parser = argparse.ArgumentParser(description="ClareDEX v2 웹 서버")
    parser.add_argument("--port", type=int, default=int(__import__("os").environ.get("PORT", 8000)))
    parser.add_argument("--host", default="0.0.0.0")
    args = parser.parse_args()
    httpd = serve(port=args.port, host=args.host)
    start_event_reminder_loop()
    start_alert_ops_loop()
    # 2026-12-24 — 글로벌 텔레그램 실시간 미러(@Clare_PerpDEX → @claredex_global 토픽 4).
    # 조건(TELEGRAM_GLOBAL_BOT_TOKEN·TELEGRAM_CHANNEL_ID·dry-run 아님)이 맞을 때만 daemon 스레드 1회 기동.
    # 봇당 단일 폴러는 내부 파일 락(data/telegram_global_relay.lock)으로 보장한다.
    try:
        import telegram_global_relay

        telegram_global_relay.start_background()
    except Exception as exc:  # noqa: BLE001 — 미러 데몬 실패가 웹 서버를 막지 않는다
        print(f"[글로벌 미러] 시작 건너뜜: {exc}")
    warm_reaction_stats()
    warm_history_insights()
    print(f"ClareDEX v2 · http://localhost:{args.port}  (Ctrl+C 로 종료)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n종료합니다.")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
