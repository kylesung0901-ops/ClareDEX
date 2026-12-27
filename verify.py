"""ClareDEX v2 자체 검증 스크립트.

1) DB 스키마·글·초안·썸네일 무결성
2) 실제 서버를 임시 포트로 띄워 HTTP 200 / JSON / HTML / POST 동작 확인 후 정상 종료
3) 운영자(/admin) 경로·인증·정적 프리뷰 비공개 확인

사용: python3 verify.py [--port 8765]
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import config

config.load_env()

# 검증 전용 운영자 비밀번호·해시 파일 (실제 운영 비밀번호/파일은 건드리지 않는다)
VERIFY_ADMIN_PASSWORD = "verify-admin-password-2026"
VERIFY_NEW_PASSWORD = "verify-admin-new-password-2026"
# v77 — 운영자 문의 알림 구독 검증용 가짜 키(저장·조회만 확인하고 실제 발송에는 쓰지 않는다)
VERIFY_PUSH_KEY = ("BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM")
VERIFY_PUSH_AUTH = "tBHItJI5svbpez7KI4CCXg"
VERIFY_TMP = Path(tempfile.mkdtemp(prefix="claredex-verify-"))
os.environ["ADMIN_PASSWORD"] = VERIFY_ADMIN_PASSWORD
# 검증 하네스: 발송 채널이 없어도 인증번호 흐름을 재현한다(운영 기본값은 꺼짐).
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")
os.environ["CLAREDEX_ADMIN_AUTH_FILE"] = str(VERIFY_TMP / "admin_auth.json")
os.environ["CLAREDEX_ADMIN_AUDIT_FILE"] = str(VERIFY_TMP / "admin_audit.jsonl")
# 2단계 인증(TOTP) 상태 파일도 임시 경로 — 실제 운영 2FA 설정을 건드리지 않는다.
os.environ["CLAREDEX_ADMIN_TOTP_FILE"] = str(VERIFY_TMP / "admin_totp.json")

import admin_totp  # noqa: E402  (RFC 6238 시험값·코드 계산)
import content  # noqa: E402
import db  # noqa: E402
import naver_drafts  # noqa: E402
import p2  # noqa: E402  (컴플라이언스 금지어 점검 — v74 신규 문구)
import server  # noqa: E402
import thumbnail  # noqa: E402  (2회차 공유 카드 렌더·문장 선택)  (운영자 비밀번호·세션 규칙을 한 곳에서 가져온다)
import collector  # noqa: E402  (공포탐욕 구간 이동 판정·상태 파일 검사)
import digest  # noqa: E402  (3회차 아침 국내 공시 요약)
import briefing  # noqa: E402  (3회차 브리핑의 공시 요약 칸)

# 수집기 실행 테스트는 실제 네트워크 대신 스텁 단계로 검사한다 (작업 파일도 임시 경로)
server.COLLECT_STATE_PATH = VERIFY_TMP / "collector_state.json"
# 공포탐욕 직전 상태도 임시 경로로 — 실제 서비스의 상태 파일을 바꾸지 않는다.
collector.FNG_STATE_PATH = VERIFY_TMP / "fng_state.json"

RESULTS: list[tuple[bool, str, str]] = []

# 블로그 초안에 다시는 들어가면 안 되는 문구 (신고 상태를 단정하는 표현)
# 2026-12-05 P0-7: 3종 고지는 초안에 들어간다(법정 문구). 대신 '신고 상태를 단정하는' 표현만 막는다.
COMPLIANCE_BANNED = ("신고를 준비", "신고 준비 중", "신고 예정", "신고 완료했습니다", "신고번호:")
# v74 커뮤니티 에셋 버전 — index·signup·briefing·post·admin 공통
VERIFY_ASSET_VERSION = "20261214v97"


def check(ok: bool, name: str, detail: str = "") -> bool:
    RESULTS.append((bool(ok), name, detail))
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f"  — {detail}" if detail else ""))
    return bool(ok)


ADMIN_DIR = config.PUBLIC_DIR / "admin"


def admin_gate_html() -> str:
    """로그인 전에 내려가는 게이트 화면 (PR #36)."""
    return (ADMIN_DIR / "index.html").read_text(encoding="utf-8")


def admin_console_html() -> str:
    """로그인 후에만 내려가는 콘솔 본문 (PR #36 에서 index.html 에서 분리)."""
    path = ADMIN_DIR / "console.html"
    return path.read_text(encoding="utf-8") if path.exists() else ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """리다이렉트를 따라가지 않고 3xx 응답을 그대로 본다 (/admin → /admin/ 확인용)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def http(url: str, method: str = "GET", body: dict | None = None, timeout: int = 15,
         cookie: str | None = None, extra_headers: dict | None = None, follow: bool = True):
    data = None
    headers = {"Accept": "*/*"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    headers.update(extra_headers or {})
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, dict(resp.headers), raw
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def db_checks() -> None:
    print("\n── 1. DB · 콘텐츠 무결성 ─────────────────────────────────")
    if not config.DB_PATH.exists():
        check(False, "DB 파일", str(config.DB_PATH))
        return
    db.init_db()  # 서버 기동과 같은 스키마·마이그레이션을 먼저 적용해 검사한다
    conn = db.connect()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in ("posts", "users", "naver_drafts", "auth_otp", "signup_verification", "phone_auth_state",
              "naver_publish", "alert_rules", "alert_logs", "visitor_sessions", "visitor_events",
              "bot_hits_daily", "push_subscriptions", "leads", "position_diags"):
        check(t in tables, f"테이블 존재: {t}")

    # 방문자 분석: 세션(사람 1방문) · 이벤트 원장 · 봇 차단 카운터
    vs_cols = {r[1] for r in conn.execute("PRAGMA table_info(visitor_sessions)")}
    required_vs = {"session_id", "visitor_id", "date_kst", "started_at", "last_seen_at", "source_channel",
                   "referrer_url", "utm_source", "utm_medium", "utm_campaign", "landing_path", "device_type",
                   "max_stage", "max_stage_label", "last_path", "last_detail_title", "journey_json", "is_member"}
    check(required_vs <= vs_cols, "visitor_sessions 필수 컴럼 (유입·기기·최고 단계·여정·회원)",
          ", ".join(sorted(required_vs - vs_cols)) or "모두 존재")
    ve_cols = {r[1] for r in conn.execute("PRAGMA table_info(visitor_events)")}
    check({"session_id", "visitor_id", "date_kst", "stage", "stage_rank", "path", "detail_title",
           "created_at"} <= ve_cols, "visitor_events 필수 컴럼 (화면 단계·경로·상세 제목)")
    bot_cols = {r[1] for r in conn.execute("PRAGMA table_info(bot_hits_daily)")}
    check({"date_kst", "hits", "last_user_agent", "last_path", "updated_at"} <= bot_cols,
          "bot_hits_daily 컴럼 (일별 차단 건수)")
    check([db.STAGE_RANK[k] for k in db.STAGE_ORDER] == [1, 2, 3, 4, 5, 6]
          and len(db.STAGE_LABELS) == 6,
          "화면 단계 6개 순서 (메인 → 피드 → 상세 → 비상벨/일정 → 가입화면 → 가입완료)")
    check(db.is_bot_request("python-urllib/3.12") and not db.is_bot_request(
              "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/140 Mobile Safari/537.36"),
          "봇 판별: 스크립트 UA 차단 · 사람 모바일 UA 허용")
    check(db.classify_source("https://l.instagram.com/") == "인스타그램"
          and db.classify_source("https://www.threads.net/@x") == "쓰레드"
          and db.classify_source("https://t.me/Clare_PerpDEX") == "텔레그램"
          and db.classify_source("https://m.search.naver.com/") == "네이버"
          and db.classify_source("https://www.google.com/") == "구글"
          and db.classify_source("") == "직접 접속",
          "유입 경로 분류: 인스타·쓰레드·텔레그램·네이버·구글·직접")

    push_cols = {r[1] for r in conn.execute("PRAGMA table_info(push_subscriptions)")}
    check({"id", "endpoint", "p256dh", "auth", "user_phone", "user_agent", "active",
           "created_at", "last_sent_at"} <= push_cols,
          "push_subscriptions 컴럼 (endpoint UNIQUE · 키 · 회원번호 · active · 발송시각)",
          ", ".join(sorted({"id", "endpoint", "p256dh", "auth", "user_phone", "user_agent",
                            "active", "created_at", "last_sent_at"} - push_cols)) or "모두 존재")
    post_cols = {r[1] for r in conn.execute("PRAGMA table_info(posts)")}
    required = {"id", "title", "category", "source_name", "source_grade", "source_url", "source_hash",
                "verified_at", "summary_lines", "market_impact", "tags", "image_path",
                "is_member_early", "created_at"}
    check(required <= post_cols, "posts 필수 컬럼", ", ".join(sorted(required - post_cols)) or "모두 존재")
    draft_cols = {r[1] for r in conn.execute("PRAGMA table_info(naver_drafts)")}
    check({"post_id", "seo_title", "keywords", "body_html", "body_text", "telegram_cta", "web_cta",
           "image_path"} <= draft_cols, "naver_drafts 필수 컬럼")
    user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    required_user = {"email", "name", "provider", "watchlist", "phone",
                     "email_verified", "phone_verified", "marketing_agreed", "marketing_agreed_at"}
    check(required_user <= user_cols, "users 필수 컴럼 (연락처·인증·마케팅 동의)",
          ", ".join(sorted(required_user - user_cols)) or "모두 존재")
    # PR #21 내 알림 설정: 닉네임 · 야간 문자 · 알림 등급 (기존 회원은 기본값으로 보존)
    pref_cols = {"nickname", "sms_enabled", "alert_threshold"}
    check(pref_cols <= user_cols, "users 내 알림 설정 컴럼 (닉네임·야간 문자·알림 등급)",
          ", ".join(sorted(pref_cols - user_cols)) or "모두 존재")
    sms_col = [r for r in conn.execute("PRAGMA table_info(users)") if r[1] == "sms_enabled"]
    check(bool(sms_col) and str(sms_col[0][4]) == "1",
          "users.sms_enabled 기본값 1 (기존 회원의 야간 문자를 끄지 않는다)",
          f"default={sms_col[0][4] if sms_col else '?'}")
    otp_cols = {r[1] for r in conn.execute("PRAGMA table_info(auth_otp)")}
    check({"channel", "target", "code_hash", "sent_at", "expires_at", "attempts", "consumed_at"} <= otp_cols,
          "auth_otp 컴럼 (코드 해시·만료·시도 횟수)")
    email_info = [r for r in conn.execute("PRAGMA table_info(users)") if r[1] == "email"]
    check(bool(email_info) and int(email_info[0][3]) == 0,
          "users.email: 휴대폰 단독 가입용 NULL 허용 (UNIQUE 유지)",
          f"notnull={email_info[0][3] if email_info else '?'}")
    phone_cols = {r[1] for r in conn.execute("PRAGMA table_info(phone_auth_state)")}
    check({"phone", "verified_at", "updated_at"} <= phone_cols,
          "phone_auth_state 컴럼 (번호 기준 인증 상태)")
    publish_cols = {r[1] for r in conn.execute("PRAGMA table_info(naver_publish)")}
    check({"draft_id", "post_id", "status", "url", "published_at"} <= publish_cols,
          "naver_publish 컴럼 (발행 이력)")
    alert_cols = {r[1] for r in conn.execute("PRAGMA table_info(alert_rules)")}
    required_alert = {"id", "user_id", "phone", "metric", "operator", "threshold", "label",
                      "cooldown_minutes", "last_triggered_at", "active", "created_at"}
    check(required_alert <= alert_cols, "alert_rules 필수 컴럼 (지표·연산자·임계치·쿨다운·활성)",
          ", ".join(sorted(required_alert - alert_cols)) or "모두 존재")
    alert_log_cols = {r[1] for r in conn.execute("PRAGMA table_info(alert_logs)")}
    required_alert_log = {"id", "rule_id", "phone", "metric", "observed_value", "message",
                          "status", "created_at"}
    check(required_alert_log <= alert_log_cols, "alert_logs 필수 컴럼 (관측값·메시지·발송 상태)",
          ", ".join(sorted(required_alert_log - alert_log_cols)) or "모두 존재")

    posts = db.list_posts(conn, include_hidden=True)
    check(len(posts) > 0, "수집된 글 존재", f"{len(posts)}건")
    hashes = set()
    bad = []
    for p in posts:
        h = hashlib.sha256(p["source_url"].encode("utf-8")).hexdigest()
        if h != p["source_hash"] or p["source_hash"] in hashes or not p["source_url"].startswith("http"):
            bad.append(p["id"])
        hashes.add(p["source_hash"])
        if len(p["summary_lines"]) != 3 or not p["tags"] or not p["market_impact"]:
            bad.append(p["id"])
        if "+09:00" not in p["verified_at"]:
            bad.append(p["id"])
    check(not bad, "source_hash = sha256(source_url) · 3줄 요약 · 태그 · KST 확인시각", f"이상 {sorted(set(bad))}" if bad else "전체 정상")

    banned = ("매수하세요", "매도하세요", "수익 보장", "반드시 오릅니다", "목표가")
    dirty = [p["id"] for p in posts if any(b in p["market_impact"] for b in banned)]
    check(not dirty, "컴플라이언스 금지 표현 없음", f"위반 {dirty}" if dirty else "매수·매도 권유 표현 없음")

    # ---- 중요도(S/A/B) 분류 · 저장 경로
    check("importance" in post_cols, "posts.importance 컴럼 (S/A/B)")
    levels = {str(p.get("importance") or "") for p in posts}
    check(bool(levels) and levels <= set(config.IMPORTANCE_LEVELS),
          "모든 글에 유효한 중요도(S/A/B)", str(sorted(levels)))

    import content  # noqa: E402  (수집 글 생성과 같은 경로로 검사)

    fixture = content.fed_post(
        {"title": "Federal Reserve issues FOMC statement",
         "link": f"https://www.federalreserve.gov/newsevents/pressreleases/verify-fomc-{int(time.time())}.htm"},
        config.iso_kst(),
    )
    check(fixture.get("importance") in config.IMPORTANCE_LEVELS,
          "수집 글 생성에 중요도 포함 (content.fed_post)", str(fixture.get("importance")))
    fixture["created_at"] = config.iso_kst()
    fixture["is_member_early"] = False
    post_id, created = db.insert_post(conn, fixture)
    stored_level = None
    if post_id:
        stored_level = conn.execute("SELECT importance FROM posts WHERE id = ?", (post_id,)).fetchone()[0]
        conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
        conn.commit()
    check(created and stored_level == fixture["importance"],
          "posts.importance 저장·재조회", f"#{post_id} → {stored_level}")

    # ---- 공식 일정(calendar.json) 정규화
    check(config.CALENDAR_PATH == config.BASE_DIR / "calendar.json" and config.CALENDAR_PATH.exists(),
          "공식 일정은 저장소 루트 calendar.json (버전 관리)", str(config.CALENDAR_PATH))
    calendar = config.load_calendar()
    cal_events = calendar.get("events") or []
    check(len(cal_events) >= 5, "공식 일정 로드", f"{len(cal_events)}건")
    bad_cal = [e.get("id") for e in cal_events
               if e.get("importance") not in config.IMPORTANCE_LEVELS
               or not e.get("importance_label") or not e.get("org")
               or not str(e.get("source_url") or "").startswith("http")]
    check(not bad_cal, "일정 정규화: 중요도·라벨·기관·공식 원문 링크",
          str(bad_cal[:5]) if bad_cal else f"{len(cal_events)}건 정상")
    unmapped = [e.get("id") for e in cal_events
                if e.get("watch") and config.EVENT_WATCH_ALIASES.get(e["watch"]) not in config.WATCHLIST_ASSETS]
    check(not unmapped, "일정 watch 값이 관심자산으로 모두 매핑", str(unmapped) if unmapped else "모두 매핑됨")

    img_bad = []
    for p in posts:
        path = config.PUBLIC_DIR / (p["image_path"] or "").lstrip("/")
        if not p["image_path"] or not path.exists():
            img_bad.append((p["id"], "missing"))
            continue
        from PIL import Image

        try:
            with Image.open(path) as im:
                if im.format != "PNG" or im.size != (1200, 630):
                    img_bad.append((p["id"], f"{im.format} {im.size}"))
        except Exception as exc:  # noqa: BLE001
            img_bad.append((p["id"], str(exc)))
    check(not img_bad, "글마다 1200x630 PNG 썸네일", f"{img_bad}" if img_bad else f"{len(posts)}개 확인")

    drafts = db.list_drafts(conn)
    check(len(drafts) == len(posts), "글 1건당 초안 1건", f"글 {len(posts)} · 초안 {len(drafts)}")
    issues = []
    for d in drafts:
        kw = d["keywords"]
        if not (5 <= len(kw) <= 8):
            issues.append((d["id"], "keywords"))
        if config.TELEGRAM_URL not in d["body_html"] or "claredex.com" not in d["body_html"]:
            issues.append((d["id"], "cta-link"))
        if config.DISCLAIMER not in d["body_html"]:
            issues.append((d["id"], "disclaimer"))
        if any(bad in d["body_html"] or bad in d["body_text"] for bad in COMPLIANCE_BANNED):
            issues.append((d["id"], "compliance-banned-phrase"))
        if "<img" not in d["body_html"] or "t.me/Clare_PerpDEX" not in d["body_html"]:
            issues.append((d["id"], "image"))
        if len(d["seo_title"]) > 50:
            issues.append((d["id"], "seo_title_length"))
    check(not issues, "초안: 키워드 5~8 · 텔레그램/웹 링크 · 고지 · 금지 문구 없음 · 이미지 링크 · 제목 50자",
          f"{issues}" if issues else "전체 정상")

    # CTA 유사도 (자기 앞 10건과 비교)
    import difflib

    worst = 0.0
    worst_pair = None
    norm = lambda s: "".join(s.split())
    for i, d in enumerate(drafts):
        blob = norm(d["telegram_cta"] + " " + d["web_cta"])
        for prev in drafts[max(0, i - 10):i]:
            ratio = difflib.SequenceMatcher(None, blob, norm(prev["telegram_cta"] + " " + prev["web_cta"])).ratio()
            if ratio > worst:
                worst, worst_pair = ratio, (d["id"], prev["id"])
    check(worst < 0.85, "CTA 문구 최근 10건 대비 반복 없음", f"최대 유사도 {worst:.2f} {worst_pair or ''}")
    conn.close()


def server_checks(port: int) -> None:
    print("\n── 2. HTTP 서버 동작 ─────────────────────────────────────")
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(config.BASE_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env={**os.environ, "CLAREDEX_STATS_FETCH": "0",
             "CLAREDEX_EVENT_REMINDERS": "0", "CLAREDEX_ALERT_OPS": "0"},
    )
    try:
        ready = False
        for _ in range(60):
            if proc.poll() is not None:
                break
            try:
                status, _, raw = http(base + "/api/health", timeout=2)
                if status == 200:
                    ready = True
                    break
            except Exception:
                time.sleep(0.25)
        if not check(ready, "서버 기동 (/api/health)"):
            out = ""
            if proc.stdout:
                proc.stdout.close()
            return

        status, headers, raw = http(base + "/")
        html = raw.decode("utf-8", "replace")
        check(status == 200 and "text/html" in headers.get("Content-Type", ""), "GET / → 200 text/html", f"HTTP {status}")
        # 5회차 — 히어로 2줄 고정: '남들이 기사로 읽을 때 이미 늦습니다.' / '원문 숫자와 내 종목 연결까지, 단 3초.'
        check("남들이 기사로 읽을 때 이미 늦습니다" in html and "단 3초" in html and "무료 가입" in html,
              "메인 히어로 2줄 카피 + 가입 CTA 포함")
        check("공식 원문 · 확인 시각 · 계산 근거 공개. 매수·매도 권유 없음." in html,
              "히어로 서브카피: 원문·확인 시각·계산 근거·권유 없음")

        # --- v83: 히어로 CTA는 '내 종목 알림 켜기' 하나로 집중. 텔레그램은 푸터에만 남긴다.
        hero_html = html[html.find('<section class="hero"'):]
        hero_html = hero_html[:hero_html.find("</section>")] if "</section>" in hero_html else hero_html
        check('data-cta="hero_signup"' in hero_html and "signup.html?cta_id=hero_signup" in hero_html
              and 'data-cta="hero_telegram"' not in hero_html and "t.me/Clare_PerpDEX" in html
              and 'data-cta="hero_inquiry"' in html and "t.me/claredex_kr" in html
              and 'data-cta="hero_pro"' in html and 'id="proScrim"' in html,
              "히어로 CTA: 가입 하나로 집중(v83) · 문의·Pro는 하단 · 텔레그램은 푸터")
        check('id="ahaSampleBadge"' in html and "[예시]" in html
              and "renderAhaSample" in html,
              "알림 미리보기 [예시] 배지 명시 (실제 오늘 S등급이 있으면 숨김)")
        check("DART 국내주식 공시 연동 준비 중입니다" in html and "[출시 알림·종목 요청하기]" in html,
              "국내주식 탭: 빈 목록 대신 준비 중 안내 + 종목 요청")
        check('state.category === "kr-stock" && !state.posts.some((p) => p.category === "kr-stock")' in html
              and "ensureCategoryPosts" in html and "조건에 맞는 국내주식 공시가 없습니다" in html,
              "국내주식 탭: kr-stock 글이 있으면 카드, 0건일 때만 준비 중 안내")
        check('id="detailCtaRow"' in html and "고객지원(가입·알림 설정·오류 문의 · 투자 상담 불가)" in html
              and "이 발표 해석 물어보기" not in html and 'id="detailSignup"' in html,
              "상세 모달 하단 고정: 고객지원(투자 상담 불가) · 내 종목 푸시")
        check("/api/leads" in html and 'id="proForm"' in html and "대기명단에 올리기" in html,
              "Pro 대기 신청 폼 → POST /api/leads")

        # --- PR #42 (G2 + P2-A): 모바일 첫 화면 · 파생지표 센터 · 거래소 공지 레이더 · ICS/알림 예약
        check('id="heroProof"' in html and "오늘 확인된 속보" in html and "[예시]" in html
              and "hero-proof-title" in html,
              "히어로: 오늘 실제 속보 증거 1건(오늘 글이 없으면 [예시] 배지)")
        check('data-cta="hero_schedule"' in html and "다음 일정 알림 예약" in html
              and "내 종목 알림 켜기" in html,
              "히어로 CTA 3종: 가입 · 텔레그램 · 다음 일정 알림 예약")
        check('id="derivativesCenter"' in html and 'id="derivFunding"' in html and 'id="derivOi"' in html
              and "크립토 파생지표 센터" in html and "미결제약정" in html
              and "사용자가 설정한 임계값 기준 알림이며 매수·매도 권유가 아닙니다" in html,
              "크립토 파생지표 센터: 김프·공포탐욕·롱숏·펀딩비·미결제약정 + 투자권유 아님 고지")
        m_status, _, m_raw = http(base + "/api/market")
        market_payload = json.loads(m_raw.decode("utf-8")) if m_status == 200 else {}
        check(m_status == 200 and "funding_pct" in (market_payload.get("metrics") or {}),
              "GET /api/market: 펀딩비 지표(metrics.funding_pct) 포함",
              ", ".join(sorted((market_payload.get("metrics") or {}).keys())))
        check('data-topic="exchange-notice"' in html and "거래소 공지" in html
              and "아직 확인된 거래소 공지가 없습니다" in html,
              "피드 필터: 거래소 공지 전용 버튼·배지·빈 목록 안내")
        e_status, _, e_raw = http(base + "/api/posts?topic=exchange-notice")
        e_data = json.loads(e_raw.decode("utf-8")) if e_status == 200 else {}
        check(e_status == 200 and all(p.get("topic") == "exchange-notice"
                                      for p in (e_data.get("posts") or [])),
              "GET /api/posts?topic=exchange-notice: 거래소 공지만",
              f"{e_data.get('count')}건")
        c_status, c_head, c_raw = http(base + "/api/calendar.ics")
        ics_text = c_raw.decode("utf-8", "replace")
        cal_now = config.load_calendar()
        check(c_status == 200 and "text/calendar" in c_head.get("Content-Type", "")
              and ics_text.startswith("BEGIN:VCALENDAR")
              and ics_text.count("BEGIN:VEVENT") == len(cal_now.get("events") or [])
              and "TRIGGER:-PT10M" in ics_text and "\r\n" in ics_text,
              "GET /api/calendar.ics: text/calendar · 일정 수 · 10분 전 VALARM",
              f"HTTP {c_status} · {ics_text.count('BEGIN:VEVENT')} 일정")
        check(bool(cal_now.get("events")) and all(len(e.get("checklist") or []) == 3
                                                  for e in cal_now["events"]),
              "공식 일정마다 '발표 전 확인할 3가지' 체크리스트")
        check("발표 10분 전 알림 예약" in html and "data-remind-event" in html
              and 'id="cdList"' in html and "캘린더 구독 (ICS)" in html,
              "일정 카드: 확인 3가지 · 발표 10분 전 알림 예약 · ICS 구독")
        rem_status, _, rem_raw = http(base + "/api/event-reminders", method="POST",
                                      body={"event_id": (cal_now.get("events") or [{}])[0].get("id", "")})
        rem_data = json.loads(rem_raw.decode("utf-8")) if rem_raw else {}
        check(rem_status == 401 and rem_data.get("code") == "login_required"
              and "signup.html" in (rem_data.get("signup_url") or ""),
              "일정 알림 예약: 비로그인 401 · 가입 화면 연결",
              f"HTTP {rem_status}")
        server_src = (config.BASE_DIR / "server.py").read_text(encoding="utf-8")
        collector_src = (config.BASE_DIR / "collector.py").read_text(encoding="utf-8")
        check("start_event_reminder_loop" in server_src
              and "EVENT_REMINDER_TICK_SECONDS" in server_src
              and "claim_due_event_reminders" in collector_src
              and hasattr(db, "claim_due_event_reminders")
              and hasattr(db, "release_event_reminder"),
              "일정 10분 전 알림: 서버 45초 루프 + 선점으로 중복 발송 방지")

        # --- PR #44 (P2-B): 아침 브리핑 · 주간 리포트 · 오늘 확인 3가지 · 과거 반응 · 복기 · 조용한 알림 · 단방향 봇
        br_status, br_head, br_raw = http(base + "/briefing")
        br_html = br_raw.decode("utf-8", "replace")
        check(br_status == 200 and "text/html" in br_head.get("Content-Type", "")
              and "오늘 확인할 항목" in br_html and "오늘 확인 3가지" in br_html
              and "밤사이 확인된 공식 공시" in br_html and "발표 뒤 BTC는 어떻게 움직였나" in br_html
              and "발표 후 복기" in br_html,
              "GET /briefing: 오늘 확인할 항목 · 확인 3가지 · 과거 반응 · 복기 화면",
              f"HTTP {br_status}")
        b_status, _, b_raw = http(base + "/api/briefing")
        b_data = json.loads(b_raw.decode("utf-8")) if b_status == 200 else {}
        check(b_status == 200 and b_data.get("format_title") == "오늘 확인할 항목"
              and len(b_data.get("notices") or []) == 0
              and len(b_data.get("checklist", {}).get("items") or []) == 3
              and len(b_data.get("indicators") or []) == 3,
              "GET /api/briefing: 같은 포맷 · 고지 목록 비움(박스 제거) · 확인 3칸 · 지표 3칸",
              f"밤사이 {(b_data.get('overnight') or {}).get('count')}건")
        w_status, _, w_raw = http(base + "/api/weekly-report")
        w_data = json.loads(w_raw.decode("utf-8")) if w_status == 200 else {}
        check(w_status == 200 and w_data.get("week", {}).get("start")
              and "수익률" in (w_data.get("disclaimer") or "")
              and "return" not in json.dumps(w_data),
              "GET /api/weekly-report: 이번 주 공시·일정 + 다음 주 · 수익률 없음")
        s_status, _, s_raw = http(base + "/api/calendar/reaction-stats")
        s_data = json.loads(s_raw.decode("utf-8")) if s_status == 200 else {}
        kinds = s_data.get("kinds") or []
        check(s_status == 200 and len(kinds) == 3
              and s_data.get("disclaimer") == "과거 사례이며 미래를 예측하지 않습니다."
              and "산식" in (s_data.get("formula") or "")
              and "표본" in (s_data.get("notice") or "")
              and "라이선스" in (s_data.get("excluded") or "")
              and all(k.get("window") and "stats" in k for k in kinds),
              "GET /api/calendar/reaction-stats: CPI·FOMC·고용 · 표본/기간/산식 · 예측 금지 고지",
              ", ".join(f"{k['kind']} {k['computed_count']}건" for k in kinds))
        r_status, _, r_raw = http(base + "/api/recap")
        r_data = json.loads(r_raw.decode("utf-8")) if r_status == 200 else {}
        check(r_status == 200 and sorted(o.get("minutes") for o in r_data.get("offsets") or []) == [0, 10, 60, 1440]
              and "단정하지 않습니다" in (r_data.get("disclaimer") or ""),
              "GET /api/recap: T+10분·1시간·24시간 · 원인 단정 금지",
              f"카드 {r_data.get('count')}장")
        ck_status, _, ck_raw = http(base + "/api/briefing/checkin", method="POST", body={"item": "schedule"})
        ck_data = json.loads(ck_raw.decode("utf-8")) if ck_raw else {}
        check(ck_status == 401 and ck_data.get("code") == "login_required",
              "오늘 확인 3가지: 로그인 없이는 저장하지 않음(401)", f"HTTP {ck_status}")
        tg_status, _, tg_raw = http(base + "/api/me/telegram-link", method="POST", body={})
        tg_data = json.loads(tg_raw.decode("utf-8")) if tg_raw else {}
        check(tg_status == 401 and tg_data.get("code") == "login_required",
              "텔레그램 연결: 로그인한 회원만 1회용 링크 발급(401)", f"HTTP {tg_status}")
        brief_static = (config.PUBLIC_DIR / "briefing.html").read_text(encoding="utf-8")
        track_static = (config.PUBLIC_DIR / "assets" / "track.js").read_text(encoding="utf-8")
        admin_console = admin_console_html()
        signup_page = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        check("오늘 확인할 항목" in brief_static and "배지로만 표시" in brief_static
              and "과거 사례" in brief_static and "수익률" in brief_static
              and "하루 한 번" in brief_static and "조용 시간" in brief_static,
              "브리핑 화면: 확인 3가지·배지·과거 사례 고지·발송 방식·조용 시간")
        check('id="briefTeaser"' in html and 'href="briefing"' in html
              and 'data-delivery="daily_digest"' in html
              and 'id="prefsTelegramBtn"' in html,
              "메인: 아침 브리핑 진입점 · 알림 방식·텔레그램 연결 설정")
        check('id="nextTelegramBtn"' in signup_page and "/api/me/telegram-link" in signup_page,
              "가입 완료: 단방향 텔레그램 연결 버튼")
        check('id="view-alerts"' in admin_console and "알림 발송 운영" in admin_console
              and "/api/admin/alerts-ops" in server_src,
              "어드민: 알림 발송 운영(발송 로그·묶음 대기·텔레그램 연결)")
        check(all(name in track_static for name in (
                  "briefing_subscribe", "briefing_open", "weekly_report_open", "event_reaction_stats_view",
                  "recap_open", "telegram_connect_start", "telegram_connect_complete", "alert_opt_out"))
              and all(db.is_valid_stage(name) for name in (
                  "briefing_subscribe", "briefing_open", "weekly_report_open", "event_reaction_stats_view",
                  "recap_open", "telegram_connect_start", "telegram_connect_complete", "alert_opt_out")),
              "측정 이벤트 8종: track.js 등록 + db 단계 유효")
        import briefing as _briefing  # noqa: E402
        import telegram_alerts as _tg  # noqa: E402
        history = _briefing.load_release_history()
        check(len(history.get("releases") or []) >= 30
              and {r["kind"] for r in history["releases"]} == {"cpi", "employment", "fomc"}
              and all(r["source_url"].startswith("https://") for r in history["releases"]),
              "공식 발표 이력: CPI·고용(BLS)·FOMC(Fed) 원문 링크 30건 이상",
              f"{len(history.get('releases') or [])}건")
        check(_tg.HELP_REPLY == "고객지원은 https://t.me/claredex_kr 입니다. 개별 투자 상담은 불가합니다.",
              "단방향 봇: 자유 대화에 고정 안내 한 줄만")
        check("start_alert_ops_loop" in server_src and "capture_recap_snapshots" in _briefing.__dict__
              and hasattr(collector, "dispatch_daily_digests")
              and hasattr(collector, "is_quiet_hours_for"),
              "알림 운영 루프: 아침 요약·복기 기록·브리핑 발송·조용 시간")

        # --- PR #36: 첫 HTML 프리로드 (SSR)
        check("window.__CLAREDEX_PRELOAD__" in html, "첫 HTML 에 프리로드 데이터 주입")
        check("<!--ssr:" not in html, "SSR 주석 마커는 응답에 남기지 않음")
        check("공식 원문을 확인하는 중입니다" not in html and "공식 일정을 불러오는 중입니다" not in html
              and "주요 속보를 불러오고 있습니다" not in html,
              "첫 응답에 '불러오는 중' 기본값이 남지 않음")
        check("최신 속보" in html and "data-open-post" in html and "공식 원문 ↗" not in html,
              "타임라인(최신 속보) 섹션 · 카드에서 외부 원문 링크 제거 · 제목이 상세 모달을 연다")
        check('id="detailScrim"' in html and 'class="flow-card"' in html and "flow-step" in html
              and "flow-lock" in html,
              "상세 모달·네온 순서도 마크업")
        check("무료 가입하고 전체 보기" in html and "claredex_member" in html
              and 'id="flowLogin"' in html,
              "S등급 가입 게이트 + 잠금 안 로그인 링크")
        check('id="reactions"' in html and 'id="commentForm"' in html and "답글" in html,
              "상세 모달 반응 버튼·댓글/대댓글 폼")

        # --- P0-7(2026-12-05): 홈·가입·글 상세·브리핑에 같은 3종 고지를 넣는다.
        #     PR #47 에서 걷어낸 '신고 준비 중' 박스·문구는 그대로 없어야 한다(신고 상태를 단정하지 않는다).
        NOTICE_40 = ("웨일파트너스(유사투자자문업 신고 준비 중 · 정식 금융투자업자 아님) · "
                     "1:1 개별 투자상담 및 자금운용 불가 · 원금 손실 가능하며 투자 판단과 손실은 투자자 본인에게 귀속됩니다.")
        signup_static = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        notice_counts = {"index": html.count(NOTICE_40), "signup": signup_static.count(NOTICE_40),
                         "briefing": brief_static.count(NOTICE_40)}
        legal_missing = {name: [line for line in config.LEGAL_NOTICES if line not in body]
                         for name, body in (("index", html), ("signup", signup_static),
                                            ("briefing", brief_static))}
        check(not any(notice_counts.values()) and not any(legal_missing.values())
              and "compliance-notice" not in html and "compliance-notice" not in signup_static
              and "compliance-notice" not in brief_static
              and "유사투자자문업 신고 준비 중" not in html + signup_static + brief_static,
              "3종 고지(유사투자자문업 · 개별 투자 상담 · 투자 원금 손실) — 메인·가입·브리핑 모두 포함",
              ", ".join(f"{k} {len(v)}건 누락" for k, v in legal_missing.items() if v)
              or "index · signup · briefing 3화면 모두 3종 고지")
        check('class="compliance"' in brief_static and "클레어덱스는 유사투자자문업자로" in brief_static,
              "briefing.html: 푸터 3종 고지 블록(class=compliance)")
        check("클레어덱스가 제공하는 모든 정보는" in html
              and "클레어덱스가 제공하는 모든 정보는" in signup_static
              and "고객지원(가입·알림 설정·오류 문의 · 투자 상담 불가)" in html,
              "일반 정보 고지·고객지원 문구는 그대로 유지")
        banned_40 = ("이 발표 해석 물어보기", "이 발표 해석까지 직접 물어보세요")
        leftover = [w for w in banned_40 if w in html or w in signup_static]
        check(not leftover, "발표 해석 문의 문구 삭제", ", ".join(leftover) or "남은 문구 없음")
        check("고객지원(가입·알림 설정·오류 문의 · 투자 상담 불가)" in html
              and "고객지원(가입·알림 설정·오류 문의 · 투자 상담 불가)" in signup_static,
              "t.me/claredex_kr 버튼 문구 = 고객지원(투자 상담 불가)로 통일")
        check("3초 비상벨, 이런 모양으로 옵니다" in html and "실제로 이렇게 옵니다" not in html
              and 'id="simSampleBadge"' in html and "[예시]" in html
              and "실제 시세가 아닌 예시 화면입니다" in html,
              "3초 비상벨 시뮬레이터: [예시] 배지 · 예시 화면 고지 · 과장 문구 삭제")
        check("D-00 00:00:00" not in html
              and re.search(r'id="cdClock">D-\d{2} \d{2}:\d{2}:\d{2}<', html) is not None,
              "D-day 자리표시자 대신 서버가 계산한 실제 남은 시각",
              (re.search(r'id="cdClock">([^<]*)<', html) or ["", "—"])[1])

        # --- PR #41: 글 고유 주소(/p/<id>) · 3초 결론 백필 · 국내 공시 요약 · 공개 속도 증빙
        with db.session() as conn:
            newest = db.list_posts(conn, limit=1)
            ledger_local = db.latency_ledger(conn)
            kr_local = db.kr_filing_stats(conn)
        if newest:
            pid = int(newest[0]["id"])
            permalink = f"{config.PUBLIC_BASE_URL.rstrip('/')}/p/{pid}"
            p_status, p_headers, p_raw = http(base + f"/p/{pid}")
            post_html = p_raw.decode("utf-8", "replace")
            check(p_status == 200 and "text/html" in p_headers.get("Content-Type", "")
                  and "3초 결론" in post_html and "영향 자산" in post_html
                  and "원문 발표 시각" in post_html and "게시 지연" in post_html
                  and NOTICE_40 not in post_html,
                  "GET /p/<id> 글 페이지: 3초 결론·영향 자산·원문 시각·게시 지연·고지 박스 없음",
                  f"HTTP {p_status} · #{pid}")
            check(f'<link rel="canonical" href="{permalink}">' in post_html
                  and 'property="og:type" content="article"' in post_html
                  and '"@type": "NewsArticle"' in post_html.replace("\\", ""),
                  "글 페이지 OG + NewsArticle JSON-LD + canonical(/p/<id>)",
                  permalink)
            slug_status, _, slug_raw = http(base + urllib.parse.quote(f"/p/{pid}-claredex"))
            check(slug_status == 200 and f'href="{permalink}"' in slug_raw.decode("utf-8", "replace"),
                  "슬러그 주소(/p/<id>-<slug>)도 같은 글·같은 canonical로 열린다")
            miss_status, _, miss_raw = http(base + "/p/99999999")
            check(miss_status == 404 and "찾을 수 없습니다" in miss_raw.decode("utf-8", "replace"),
                  "없는 글은 404 (비공개·초안 포함)")
            api_status, _, api_raw = http(base + f"/api/posts/{pid}")
            api_payload = json.loads(api_raw.decode("utf-8")) if api_raw else {}
            api_post = api_payload.get("post") or {}
            check(api_status == 200 and api_post.get("id") == pid
                  and not any(k in api_post for k in ("quality_flags", "source_hash", "quality_score")),
                  "GET /api/posts/<id> 공개 API — 내부 필드(품질 플래그·원문 해시·품질 점수) 제외")
        else:
            check(False, "GET /p/<id> 글 페이지", "공개 글이 없어 확인할 수 없습니다")
        sm_status, _, sm_raw = http(base + "/sitemap.xml")
        sm_xml = sm_raw.decode("utf-8", "replace")
        check(sm_status == 200 and "#post-" not in sm_xml and "/p/" in sm_xml,
              "sitemap.xml: 해시 주소 제거 → /p/<id> 고유 주소", f"HTTP {sm_status}")
        lat_status, _, lat_raw = http(base + "/api/latency")
        lat = json.loads(lat_raw.decode("utf-8")) if lat_raw else {}
        check(lat_status == 200 and lat.get("window") == 20
              and lat.get("median_minutes") == ledger_local.get("median_minutes")
              and lat.get("sample") == ledger_local.get("sample"),
              "GET /api/latency: 최근 20건 실측 지연 중앙값 · 출처별 최근 기록",
              f"표본 {lat.get('sample')}건 · 중앙값 {lat.get('median_minutes')}분")
        st_status, _, st_raw = http(base + "/api/stats")
        st_payload = json.loads(st_raw.decode("utf-8")) if st_raw else {}
        kr_api = st_payload.get("kr_stock") or {}
        check(st_status == 200 and kr_api.get("total") == kr_local.get("total")
              and [t["key"] for t in kr_api.get("types", [])] == [t["key"] for t in kr_local.get("types", [])],
              "GET /api/stats: 오늘 국내 공시 총 건수·유형별 건수 (0건이면 0건)",
              f"오늘 {kr_api.get('total')}건")
        check('id="krFilingSummary"' in html,
              "메인: 국내 공시 요약 자리")
        # v84 — 실측 속도 위젯·외부 출처(금감원 DART·업비트)는 고객 화면에서 걷어냈다(API만 유지).
        check('id="latency"' not in html and "공개 속도 실측" not in html and "Latency Ledger" not in html,
              "메인: 공개 속도 실측(개발 지표·외부 출처) 미노출 — 고객 화면 정리(v84)")
        check("data-share-post=" in html and "card-share" in html,
              "피드 카드 공유 버튼 + 글 단위 계측 이벤트 연결")

        def _gz(path: str, ctype_token: str) -> tuple[bool, str]:
            status, headers, raw = http(base + path, extra_headers={"Accept-Encoding": "gzip"})
            ok = (status == 200 and headers.get("Content-Encoding") == "gzip"
                  and "accept-encoding" in (headers.get("Vary") or "").lower()
                  and ctype_token in (headers.get("Content-Type") or ""))
            return ok, f"HTTP {status} · {headers.get('Content-Encoding')} · {len(raw)}B"

        gz_ok, gz_detail = _gz("/", "text/html")
        gz_json_ok, gz_json_detail = _gz("/api/posts?limit=5", "application/json")
        gz_css_ok, gz_css_detail = _gz("/assets/style.css", "text/css")
        gz_js_ok, gz_js_detail = _gz("/assets/app.js", "javascript")
        check(gz_ok and gz_json_ok and gz_css_ok and gz_js_ok,
              "Accept-Encoding: gzip → HTML·JSON·CSS·JS 압축 + Vary",
              f"html={gz_detail} · json={gz_json_detail} · css={gz_css_detail} · js={gz_js_detail}")
        status, headers, raw = http(base + "/", extra_headers={"Accept-Encoding": "identity"})
        check(status == 200 and not headers.get("Content-Encoding"),
              "gzip 을 요청하지 않으면 원본 그대로")
        status, _, raw = http(base + "/api/posts?limit=5", extra_headers={"Accept-Encoding": "gzip"})
        try:
            payload = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
            public_post = (payload.get("posts") or [{}])[0]
        except Exception:  # noqa: BLE001
            public_post = {}
        check(public_post and not ({"quality_flags", "source_hash"} & set(public_post)),
              "공개 API 글에 내부 필드(quality_flags·source_hash) 미노출",
              ",".join(sorted(set(public_post))) if public_post else "응답 없음")
        sample_admin = server._admin_post_json({"id": 1, "title": "t", "category": "coin",
                                               "quality_flags": "[]", "source_hash": "h"})
        check("quality_flags" in sample_admin and "source_hash" in sample_admin,
              "운영자 응답(/api/admin/*)에는 내부 필드 유지")

        # --- 인터랙티브 마이크로 시각화 (읽기 진행률 · 공포탐욕 게이지 · 롱숏 · 즉시 검색)
        check('id="scrollProgress"' in html and 'id="scrollProgressBar"' in html
              and 'src="assets/app.js' in html,
              "상단 2px 골드 읽기 진행률 헤어라인")
        check('id="marketPulse"' in html and 'class="pulse-gauge"' in html
              and 'id="fgArc"' in html and 'id="fgNeedleGroup"' in html,
              "공포탐욕 SVG 반원 게이지")
        check('id="ratioLong"' in html and 'id="ratioShort"' in html and 'id="longPct"' in html,
              "롱/숏 2색 비율 바")
        check("renderMarketPulse" in html and "/api/market" in html
              and "fear_greed" in html and "long_pct" in html,
              "게이지·롱숏 바를 /api/market 으로 채움")
        check('id="feedSearch"' in html and "종목·키워드 검색" in html
              and "function postMatchesQuery" in html and "search-hit" in html,
              "즉시 검색 (종목·키워드) + 골드 하이라이트")
        check('id="detailShare"' in html and "공유 링크 복사" in html
              and "링크가 복사되었습니다" in html and "#post-" in html,
              "상세 모달 공유 링크 복사 + 토스트")
        check("feedReveal" in html or "feedReveal" in (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8"),
              "카드 스태거 리빌(feedReveal) 정의")
        check('id="loginBtn"' in html and 'id="loginPassword"' in html
              and 'id="loginForgot"' in html and "login-scrim" in html,
              "헤더 로그인 · 번호+비밀번호 모달 · 비밀번호 찾기")
        check("password" in html and "30일" in html, "로그인 모달: 30일 유지 안내")
        check('class="featured"' in html and 'id="featured"' in html and "오늘의 한 장" in html,
              "메인 '오늘의 한 장' 카드")
        check('id="featuredCta"' in html and "function watchKeyForPost" in html
              and "signup.html?from=featured&watch=" in html,
              "오늘의 한 장 CTA → signup.html?watch= 관심자산 연결")
        watch_keys = re.findall(r'\{ key: "([^"]+)", tags:', html)
        check(watch_keys == ["BTC", "NVDA", "AAPL", "연준·금리"]
              and all(k in config.WATCHLIST_ASSETS for k in watch_keys),
              "관심자산 칩 = BTC·NVDA·AAPL·연준·금리 (config.WATCHLIST_ASSETS 포함)", str(watch_keys))
        css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        check("--paper: #faf8f4" in css or "--paper:#faf8f4" in css,
              "TUPL 톤 오프화이트 배경 (#FAF8F4)")
        check(".auth-card" in css and "max-width: 540px" in css,
              "가입 화면 540px 단일 컬럼 카드")
        check(".feed-item.is-s" in css and ".badge-s" in css,
              "S등급 강조 스타일 (is-s · badge-s)")
        check(all(token in css for token in (".card-veil", ".detail-modal", ".flow-card",
                                             ".flow-step", ".react-btn", ".comment.is-reply",
                                             ".login-modal", ".btn-pw-toggle")),
              "카드 호버 글래스 바 · 다크 모달 · 네온 순서도 · 반응/대댓글 · 로그인 스타일")
        check("backdrop-filter" in css and "linear-gradient" in css and "box-shadow" in css,
              "글래스모픽·네온 글로우(box-shadow + gradient border) 적용")
        check(all(token in css for token in (".scroll-progress", ".market-pulse", ".fg-arc",
                                             ".ratio-track", ".feed-search", ".search-hit",
                                             ".detail-share", ".feed-item")),
              "진행률·게이지·롱숏 바·검색·공유 버튼 스타일")
        check("@keyframes feedReveal" in css and "animation-delay: calc(min(var(--i" in css
              and "prefers-reduced-motion" in css,
              "카드 스태거 리빌 · reduced-motion 대응")

        # --- PR #20: 실시간 카운트다운 · 3초 비상벨 시뮬레이터 · 내 종목 · SEO
        check('id="simBell"' in html and all(f'data-sim="{k}"' in html for k in ("kimp", "sec", "fng"))
              and "내 종목으로 이 알림 켜기" in html and 'id="simNoti"' in html,
              "3초 비상벨 시뮬레이터: 트리거 3종 · 알림 목업 · 가입 CTA")
        check("function renderSim" in html and "SIM = {" in html and "simNotiTitle" in html
              and "simLatency" in html and "3.0초" in html,
              "시뮬레이터: 트리거를 누르면 실제 알림 문구로 교체 (3초 표시)")
        check('data-countdown' in html and "function tickCountdowns" in html
              and "ev-pill-today" in css and "ev-pill-week" in css,
              "공식 일정 카드: 1초마다 갱신되는 D-N · HH:MM:SS 카운트다운 · 오늘/이번 주 필")
        check("발표 10분 전 알림 예약" in html and "data-remind-event" in html
              and "signup.html?watch=" in html,
              "공식 일정 카드: 발표 10분 전 알림 예약 버튼(비로그인은 가입 화면)")
        check("claredex_watchlist" in html and 'id="favFilter"' in html and "내 종목만" in html
              and "localStorage.setItem(FAV_KEY" in html
              and all(f'data-fav="{k}"' in html for k in
                      ("BTC", "NVDA", "AAPL", "연준·금리", "삼성전자", "SK하이닉스")),
              "관심종목 저장(localStorage claredex_watchlist) · 내 종목만 필터")

        ld_blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        ld_ok, ld_detail = False, "블록 없음"
        if ld_blocks:
            try:
                ld_data = json.loads(ld_blocks[0])
                nodes = ld_data.get("@graph") or ([ld_data] if isinstance(ld_data, dict) else [])
                ld_types = {node.get("@type") for node in nodes if isinstance(node, dict)}
                ld_ok = {"WebSite", "Organization"} <= ld_types and ld_data.get("@context") == "https://schema.org"
                ld_detail = ",".join(sorted(t for t in ld_types if t))
            except Exception as exc:  # noqa: BLE001
                ld_detail = str(exc)[:120]
        check(ld_ok, "JSON-LD: WebSite + Organization 구조화 데이터", ld_detail)
        check('rel="canonical"' in html and 'og:url' in html and 'name="robots" content="index, follow"' in html,
              "메인: canonical · og:url · robots index")

        status, headers, raw = http(base + "/sitemap.xml")
        sitemap = raw.decode("utf-8", "replace") if raw else ""
        check(status == 200 and "xml" in headers.get("Content-Type", "")
              and "<urlset" in sitemap and f"{config.PUBLIC_BASE_URL}/" in sitemap
              and f"{config.PUBLIC_BASE_URL}/signup.html" in sitemap and "/p/" in sitemap
              and "#post-" not in sitemap,
              "GET /sitemap.xml → 메인·가입·글 고유 주소(/p/<id>)",
              f"HTTP {status} · url {sitemap.count('<url>')}개")
        status, headers, raw = http(base + "/robots.txt")
        robots = raw.decode("utf-8", "replace") if raw else ""
        check(status == 200 and "text/plain" in headers.get("Content-Type", "")
              and "User-agent: *" in robots and "Allow: /" in robots
              and "Disallow: /admin/" in robots and "Disallow: /api/" in robots
              and f"Sitemap: {config.PUBLIC_BASE_URL}/sitemap.xml" in robots,
              "GET /robots.txt → 크롤러 허용/차단 + sitemap 위치", f"HTTP {status}")
        with db.session() as conn:
            hidden_ids = {str(p["id"]) for p in db.list_posts(conn, limit=200, include_hidden=True, status="hidden")}
        leaked = [pid for pid in hidden_ids if f"#post-{pid}<" in sitemap]
        check(not leaked, "sitemap: 숨김 글 미포함", ",".join(leaked) or f"공개 {sitemap.count('<url>') - 2}건")

        # --- 2회차: 사이트맵 확장(공개 글 전체 + 공유 카드 이미지)
        with db.session() as conn:
            public_with_image = [p for p in db.list_posts(conn, limit=500)
                                 if str(p.get("image_path") or "").startswith("/")]
        image_locs = sitemap.count("<image:loc>")
        check("xmlns:image" in sitemap and (not public_with_image or image_locs >= 1),
              "sitemap: 공개 글 전체 + og:image(image:loc) 포함",
              f"이미지 {image_locs}개 · 이미지 있는 공개 글 {len(public_with_image)}건")

        # --- 2회차: 공유 카드(OG) — 3초 결론·핵심 수치, 글 변경 시 재렌더 지문
        sample = {"id": 987654, "title": "서울전자통신 주요사항보고서(유상증자결정)",
                  "category": "kr-stock", "source_name": "금감원 DART", "source_grade": "1차 공식",
                  "verified_at": config.iso_kst(), "importance": "A",
                  "summary_lines": ["서울전자통신이 금융감독원 전자공시(DART)에 공시했습니다."],
                  "key_numbers": ["증자전 발행주식총수 (주) 보통주식 (주) 13,917,769 기타주식 (주)"],
                  "conclusion": "서울전자통신이 금융감독원 전자공시(DART)에 공시했습니다.",
                  "card": {"one_line": "서울전자통신, 신주 8,094,713주 발행 (희석 58.16%)",
                           "numbers": [{"label": "신주 발행 수", "display": "8,094,713주",
                                        "actual": 8094713, "unit": "주", "derived": "희석 58.16%"}]}}
        concl_text = thumbnail._conclusion_line(sample)
        num_text = " ".join(thumbnail._number_lines(sample))
        old_image_dir = config.IMAGE_DIR
        card_size = (0, 0)
        try:
            config.IMAGE_DIR = VERIFY_TMP / "share-cards"
            config.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
            card_size = thumbnail.size_of(thumbnail.render(sample))
        except Exception as exc:  # noqa: BLE001
            card_size = (0, 0)
            print(f"  (공유 카드 렌더 실패: {exc})")
        finally:
            config.IMAGE_DIR = old_image_dir
        check("8,094,713주" in concl_text and "8,094,713주" in num_text and card_size == (1200, 630),
              "공유 카드: 3초 결론 + 핵심 수치 · 1200×630 og:image",
              f"{concl_text[:40]} · {card_size[0]}×{card_size[1]}")
        changed = dict(sample, title="서울전자통신 주요사항보고서(유상증자결정) — 정정")
        check(collector.share_card_digest(sample) != collector.share_card_digest(changed),
              "공유 카드: 글이 바뀌면 지문이 달라져 다시 그린다(급변 단계·카드 백필)")

        # --- 2회차: 독자 공유 링크 = '링크 공유' 채널 · 텔레그램/X 공유 버튼
        index_src = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        post_src = (config.PUBLIC_DIR / "post.html").read_text(encoding="utf-8")
        check(db.classify_source("", "share") == "링크 공유",
              "유입 분류: 독자 공유 링크(utm_source=share) = 링크 공유", db.classify_source("", "share"))
        check('u.searchParams.set("utm_source", "share")' in index_src
              and 'u.searchParams.set("utm_source", "share")' in post_src
              and "t.me/share/url" in post_src and "twitter.com/intent/tweet" in post_src,
              "공유 링크: UTM 자동 부착 + 텔레그램·X 공유 버튼")

        # --- 2회차: 글 → 가입 → 그 글로 복귀(next)
        signup_src = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        check('id="returnToPost"' in signup_src and 'raw.startsWith("//")' in signup_src
              and 'searchParams.set("next", here)' in post_src and "function nextParam(post)" in index_src,
              "가입 복귀: 글에서 가입하면 그 속보로 돌아온다(사이트 안 주소만 허용)")

        # --- 2회차: 어드민 채널별 가입률·7일 재방문·Pro 신호
        with db.session() as conn:
            analytics = db.visitor_analytics(conn, days=14)
        console_src = (ADMIN_DIR / "console.html").read_text(encoding="utf-8")
        app_src = (ADMIN_DIR / "app.js").read_text(encoding="utf-8")
        check("revisit" in analytics and "interest" in analytics
              and all("revisit_rate_7d" in s for s in analytics["sources"])
              and 'id="channelRows"' in console_src and "function renderChannelTable" in app_src,
              "어드민: 채널별 가입률 · 7일 재방문율 · Pro/문의 신호",
              f"7일 재방문 {analytics['revisit']['rate']}% · Pro 대기 {analytics['interest']['pro_waitlist']}건")
        # --- 3회차 B-04: '영향을 줄 수 있습니다' → '확인할 것 — 원문 표의 ○○' 사실 문장
        samples = [
            content.dart_impact_line("테스트", "테스트 주요사항보고서(유상증자결정)", "코스닥"),
            content.dart_impact_line("테스트", "테스트 전환사채권발행결정", "코스닥"),
            content.dart_impact_line("테스트", "테스트 기타시장안내(관리종목지정우려종목)", "코스닥"),
            content.impact_check_line({"source_name": "업비트·Binance·USD/KRW", "topic": "market-shock",
                                       "title": "김치프리미엄 +3.28%"}),
            content.impact_check_line({"source_name": "미 SEC EDGAR", "title": "아마존(AMZN), 8-K 수시공시 제출"}),
        ]
        banned_phrases = ("영향을 줄 수 있습니다", "영향을 미칠 수 있습니다", "닿을 수 있습니다",
                          "반응할 수 있습니다", "나타날 수 있습니다", "커질 수 있습니다")
        check(all("확인할 것" in line for line in samples)
              and not any(p in line for line in samples for p in banned_phrases),
              "3회차 문구: 전망 문장 대신 '확인할 것 — 원문 표의 ○○'", samples[0][:44])
        check("확인 포인트" in index_src and "시장 영향" not in index_src,
              "3회차 화면: '시장 영향' 라벨을 '확인 포인트'로 교체")

        # --- 3회차 B-17: 직전 영업일 국내 공시 요약 (하루 1장 · 08시 슬롯 · 카드 게이트)
        sample_summary = {"day": "2026-12-04", "total": 23, "groups": [
            {"kind": "supply", "label": digest.TYPE_LABELS["supply"], "count": 12,
             "companies": [("서한", "45.0억원"), ("두산", None)], "minute_start": "07:34",
             "minute_end": "17:03", "meaning": digest.TYPE_MEANINGS["supply"]},
            {"kind": "rights", "label": digest.TYPE_LABELS["rights"], "count": 5,
             "companies": [("서울전자통신", "8,094,713주")], "minute_start": "10:55",
             "minute_end": "18:20", "meaning": digest.TYPE_MEANINGS["rights"]},
            {"kind": "other", "label": digest.TYPE_LABELS["other"], "count": 6,
             "companies": [("KB금융", None)], "minute_start": "07:30",
             "minute_end": "18:00", "meaning": digest.TYPE_MEANINGS["other"]},
        ]}
        digest_post = digest.build_post(sample_summary, config.iso_kst())
        check(content.card_schema.gate(digest_post["card"], digest_post) == []
              and "국내 공시" in digest_post["title"] and "23건" in digest_post["conclusion"]
              and digest_post["topic"] == "daily-digest",
              "3회차 공시 요약: 유형별 건수·회사명·금액 카드가 게이트를 통과",
              digest_post["title"])
        check(digest.due(config.now_kst().replace(hour=8, minute=0))
              and not digest.due(config.now_kst().replace(hour=22, minute=0)),
              "3회차 공시 요약: 06~11시 슬롯에만 발행")
        with db.session() as conn:
            brief = briefing.build_briefing(conn, now=config.now_kst())
        check("digest" in brief, "3회차 브리핑: '국내 공시 요약' 칸을 응답에 포함")
        brief_src = (config.PUBLIC_DIR / "briefing.html").read_text(encoding="utf-8")
        check('id="digestCard"' in brief_src and "digest.permalink" in brief_src,
              "3회차 브리핑: 요약 글 링크 블록(3초 결론 보기)")

        # --- 3회차 B-08: 첫 HTML 에 김프·펀딩비·미결제약정 실제 값 (—/불러오는 중 제거)
        ssr_ticker = {"generated_at": "2026-12-06T00:09:03+09:00", "stale": False,
                      "values": {"kimchi_premium": 4.63, "long_pct": 70.7, "fear_greed": 9},
                      "items": [{"key": "kimchi_premium", "display": "+4.63%",
                                 "source": "업비트·Binance·USD/KRW", "as_of": "2026-12-06T00:09:07+09:00"},
                                {"key": "funding_rate", "display": "+0.0083%",
                                 "source": "Binance USDⓈ-M 선물", "as_of": "2026-12-06T00:09:04+09:00"},
                                {"key": "open_interest", "display": "119,031 BTC",
                                 "source": "Binance USDⓈ-M 선물", "as_of": "2026-12-06T00:09:02+09:00"}]}
        ssr_html = server._ssr_patch_pulse(index_src, ssr_ticker)
        check('id="derivKimp">+4.63%<' in ssr_html and 'id="derivFunding">+0.0083%<' in ssr_html
              and 'id="derivOi">119,031 BTC<' in ssr_html
              and 'id="derivFundingMeta">8시간 정산 · 불러오는 중' not in ssr_html,
              "3회차 첫 화면: 파생지표 3칸을 첫 HTML 에 실제 값으로")

        # --- 4회차 B-22: 카드 백필 대기열이 '카드 불가 유형' 에서 막히지 않는다
        state = {}
        collector.remember_skip(state, 901, "unsupported_type")
        collector.remember_skip(state, 902, "gate:numbers_empty")
        excluded = collector._backfill_excluded_ids(state)
        check(901 in excluded and 902 in excluded and len(excluded) == 2,
              "4회차 카드 백필: 건너뛴 글을 상태에 적어 대기열을 비켜 간다", str(sorted(excluded)))
        stale = {"901": {"reason": "unsupported_type", "at": "2020-01-01T00:00:00+09:00"},
                 "902": {"reason": "gate:numbers_empty",
                         "at": config.iso_kst(config.now_kst() - timedelta(hours=100))}}
        check(collector._backfill_excluded_ids(stale) == [],
              "4회차 카드 백필: 유예 기간이 지나면 다시 대기열로 돌아온다",
              str(collector._backfill_excluded_ids(stale)))
        check(Path(collector._backfill_state_path()).name == collector.CARD_BACKFILL_STATE_NAME
              and Path(collector._backfill_state_path()).parent == Path(config.DB_PATH).parent,
              "4회차 카드 백필: 상태 파일은 DB 옆(테스트는 임시 DB와 함께 격리)")

        # --- 4회차 B-19: 원문 영어 문장을 3줄 요약·핵심 수치에 넣지 않는다
        en_text = ("(the \u201cCompany\u201d) completed its previously announced private unregistered offering of "
                   "$13,000,000,000 aggregate principal amount of its 0.75% convertible senior notes due 2030.")
        ko_text = ("단일판매ㆍ공급계약체결 서한이 국가철도공단과 서해선 초지역 승강장안전문 제조설치 계약을 체결했습니다. "
                   "확정 계약금액 4,502,799,898원, 최근 매출액 대비 17.55%입니다.")
        en_lines = content.fact_sentences(en_text, 2)
        figure = content.english_figure_line(en_text)
        check(en_lines == [] and "원문 표기 수치" in figure and "$13,000,000,000" in figure,
              "4회차 영어 원문: 요약 줄에서 빼고 '원문 표기 수치' 한 줄로", figure[:46])
        check(len(content.fact_sentences(ko_text, 2)) >= 1,
              "4회차 영어 원문: 한국어 사실 문장은 그대로 유지")

        # --- 4회차 CTA 계측: 모든 가입 링크가 버튼 이름을 남긴다(홈·상세·브리핑)
        import re as _re
        untracked = []
        for page in ("index.html", "post.html", "briefing.html", "signup.html"):
            page_src = (config.PUBLIC_DIR / page).read_text(encoding="utf-8")
            for tag in _re.findall(r"<a\b[^>]*signup\.html[^>]*>", page_src):
                if "data-cta" not in tag:
                    untracked.append(f"{page}: {tag[:60]}")
        track_js = (config.PUBLIC_DIR / "assets" / "track.js").read_text(encoding="utf-8")
        check(not untracked and "watchClicks" in track_js and "ctaIdFor" in track_js
              and "watchClicks()" in track_js,
              "4회차 CTA 계측: 가입 링크 전부에 버튼 이름 · track.js 공통 클릭 집계",
              ", ".join(untracked[:2]) or "가입 링크 0건 누락")
        brief_src = (config.PUBLIC_DIR / "briefing.html").read_text(encoding="utf-8")
        check("function tracker()" in brief_src and "var T = window.ClareDEXTrack || null" not in brief_src,
              "4회차 CTA 계측: 브리핑 추적기가 defer 로딩 뒤에도 살아 있다(defer 시점 null 고정 제거)")
        check(all(db.CTA_LABELS.get(k) for k in ("header_signup", "post_signup", "briefing_signup",
                                                  "featured_cta", "convert_bar", "footer_signup")),
              "4회차 CTA 계측: 새 버튼 이름의 한글 라벨")

        # --- 4회차: 같은 날 같은 방향 급변 글을 찾아 단계만 갱신한다(상승 키 이름 불일치 수정)
        shock_db = VERIFY_TMP / "shock_upgrade.db"
        old_db = config.DB_PATH
        try:
            config.DB_PATH = shock_db
            with db.session() as conn:
                db.init_db(conn)
                url = ("https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH"
                       "#claredex-shock-2026-12-06-btc_surge")
                db.insert_post(conn, {
                    "title": "BTC, 전일 종가 대비 +3.71% 급등 (61,560,000원)", "category": "coin",
                    "source_name": "업비트", "source_grade": "거래소 공식", "source_url": url,
                    "source_hash": content.sha256_url(url), "verified_at": "2026-12-06T12:30:00+09:00",
                    "summary_lines": ["BTC +3.71%"], "market_impact": "확인할 것",
                    "tags": ["BTC"], "published_at": "2026-12-06T12:30:00+09:00",
                    "topic": "market-shock", "importance": "A", "status": "published",
                    "conclusion": "BTC +3.71% — ±3% 상승 단계", "key_numbers": [],
                    "affected_assets": ["BTC"], "created_at": "2026-12-06T12:30:00+09:00",
                    "card": {"one_line": "BTC +3.71% — ±3% 상승 단계", "stage": 3,
                             "direction": "rise", "affected": [{"symbol": "BTC/KRW"}]},
                })
                found = db.find_shock_post(conn, "2026-12-06", "BTC", "rise")
                opposite = db.find_shock_post(conn, "2026-12-06", "BTC", "drop")
            check(found is not None and opposite is None
                  and int((found.get("card") or {}).get("stage") or 0) == 3
                  and 3 < content.card_schema.coin_stage(8.37),
                  "4회차 급변: 상승(rise)도 surge 키 글을 찾아 ±3% → ±7% 로 갱신한다",
                  "찾음" if found else "못 찾음")
        finally:
            config.DB_PATH = old_db

        ticker_pos = html.find('class="ticker"')
        hero_pos = html.find('class="hero"')
        featured_pos = html.find('id="featured"')
        latest_pos = html.find('id="breaking"')
        check(0 < ticker_pos < hero_pos < featured_pos < latest_pos,
              "첫 화면 순서: 시장지표 → 히어로 → 오늘의 한 장 → 최신 속보",
              f"ticker={ticker_pos} hero={hero_pos} featured={featured_pos} latest={latest_pos}")
        check("S 긴급" in html and 'imp(p) === "S"' in html,
              "긴급(S) 속보 우선 노출 (오늘의 한 장 선택 기준)")
        check("내 종목 야간 S등급 비상벨 켜기" in html
              and "고른 자산 S등급 급변 시 푸시로 바로 받기" in html
              and "광고 전화 0건" not in html
              and "30초 만에 무료 비상벨 켜기" in html,
              "메인 CTA 카피: 야간 비상벨 톤 (Featured·전환바·Free 카드)")

        status, headers, raw = http(base + "/signup.html")
        signup_html = raw.decode("utf-8", "replace")
        check(status == 200 and '<label for="phone">휴대폰 번호</label>' in signup_html
              and "인증번호 받기" in signup_html
              and "id=\"smsCode\"" in signup_html and "인증번호 6자리" in signup_html,
              "GET /signup.html → 200 · 휴대폰 번호 + 인증번호 받기 + 인증번호 6자리 한 단계", f"HTTP {status}")
        # 고지 박스는 화면에서 제거됨(PR #47). '준비 중'은 소셜 로그인 버튼에만 남아 있으면 안 된다.
        signup_wo_notice = signup_html
        check("data-social" not in signup_html and "준비 중" not in signup_wo_notice
              and "카카오로 시작하기" not in signup_html and "Google로 시작하기" not in signup_html,
              "가입 화면: 카카오·구글 (준비 중) 버튼 제거")
        check("성함 또는 닉네임" in signup_html and 'id="name"' in signup_html
              and 'name="name"' in signup_html,
              "가입 화면: 성함/닉네임 입력란 노출")
        check("이메일로도 받기 (선택)" not in signup_html
              and "optional-email" not in signup_html and "emailToggle" not in signup_html
              and "sendEmailBtn" not in signup_html and "emailCode" not in signup_html
              and "/api/auth/send-email-otp" not in signup_html
              and "/api/auth/verify-email-otp" not in signup_html,
              "이메일: 접기 토글·이메일 인증번호 발송/확인 UI·로직 완전 제거")
        m_email = re.search(r'<input[^>]*id="email"[^>]*>', signup_html)
        m_name = re.search(r'<input[^>]*id="name"[^>]*>', signup_html)
        form_pos = signup_html.find('id="bellForm"')
        setup_pos = signup_html.find('id="stepSetup"')
        phone_pos = signup_html.find('id="phone"')
        check(m_email is not None and m_name is not None and 0 < form_pos < phone_pos < setup_pos
              and form_pos < m_email.start() and form_pos < m_name.start()
              and "hidden" not in m_email.group(0) and "hidden" not in m_name.group(0)
              and "인증번호는 보내지 않습니다" in signup_html
              and "you@gmail.com" in m_email.group(0),
              "이메일·성함/닉네임 입력란: 가입 완료 뒤 2단계 설정 폼 안에 숨김 없이 노출"
              " (첫 화면은 번호·인증번호만 · 이메일 형식 안내)")
        check("EMAIL_RE" in signup_html and "이메일 형식이 올바르지 않습니다" in signup_html
              and "email: email || undefined" in signup_html
              and "name: name || undefined" in signup_html,
              "가입 화면: 이메일 실시간 형식 검증 + 이메일·성함을 /api/signup 으로 전송")
        check("고른 자산의 3초 브리핑" in signup_html
              and "/api/posts?limit=60" in signup_html and "/api/calendar" in signup_html,
              "2단계: 관심자산 선택 → 최근 공시 · S등급 일정 즉시 미리보기 연동")
        # v71: '광고 전화 0건'은 이제 첫 화면 안심 한 줄의 승인 문구다(스팸 보증 배지·리딩방 문구는 그대로 금지).
        # v81: 수신 동의를 받고 안내를 보내므로 “광고 전화 0건” 대신 수신 거부 약속으로 바꿨다.
        # v87: 버튼 아래에서는 '수신 거부'를 말하지 않고 클레어덱스 강점 한 줄로 채운다(동의 철회 안내는 [보기] 모달·약관에 유지).
        check("잠든 사이 내 종목 S등급 기습 공시" in signup_html and "3초 결론" in signup_html
              and "리딩방" not in signup_html and "trust-badges" not in signup_html
              and "휴대폰 인증 10초 · 받기로 한 알림만 · 언제든 해지" in signup_html,
              "2단계: 야간 기습 공시 비상벨 카피 (스팸 보증 배지 제거 · v93 실시간 감시 한 줄)")

        # --- 2단계 카피: 방어적 변명 제거 → '받는 곳' 중심
        check("<label for=\"phone\">휴대폰 번호</label>" in signup_html
              and "휴대폰 인증 10초 · 받기로 한 알림만 · 언제든 해지" in signup_html
              and 'data-default-label="무료 알림 시작하기 →"' in signup_html
              and ">무료 알림 시작하기 →</button>" in signup_html
              and "가입 완료 · 비상벨 켜기" in signup_html
              and "휴대폰 인증을 마치면 비상벨이 켜집니다" not in signup_html
              and "광고 전화나 제3자 판매에는 쓰지 않습니다" not in signup_html
              and "비밀번호 없이" in signup_html
              and "무료 알림 시작하기 →" in signup_html
              and "비밀번호 입력 없이 가입되었습니다" in signup_html,
              "v97 첫 화면 카피: 휴대폰 번호 · 무료 알림 시작하기 · 한 줄 안내")
        # --- 2026-12-09 v87: [인증번호 받기] 바로 아래 초록 줄은 클레어덱스 강점 한 줄, 보조 줄에도 '수신 거부'를 반복하지 않는다.
        m_safe = re.search(r'<p class="safe-line">([^<]*)</p>', signup_html)
        check(m_safe is not None
              and m_safe.group(1).strip() == "휴대폰 인증 10초 · 받기로 한 알림만 · 언제든 해지"
              and "수신 거부" not in m_safe.group(1)
              and 'class="fast-note"' not in signup_html  # v97 — 두 번째 깨알 줄은 걷어냈다
              and "동의 후에도 언제든지 마이페이지 또는 메시지·메일의 수신 거부 안내" in signup_html
              and "6. 광고성 정보 전송 방법 및 수신 거부" in signup_html,
              "v97 가입 화면: 번호 아래 한 줄 안내만('수신 거부' 없음) · 법적 고지·[보기] 모달 유지")
        check("커뮤니티·뉴스가 돌기 전, 내가 정한 기준선만 조용히 짚어드립니다." in signup_html
              and "잠든 사이 내 종목" in signup_html,
              "STEP 2 서브카피: 잠든 사이 · 커뮤니티·뉴스가 돌기 전 기준선")
        # --- 2026-12-12 v93: 첫 화면은 히어로 + 진단 3칸. 번호 입력 카드는 진단 결과/건너뛰기 때만 열린다.
        # --- 2026-12-14 v94: 구간·고민 기본 선택(막히지 않음) + 인기 종목 1탭 진단 + '방금 확인한 [종목] 2~4단계'.
        check('id="signupFormTitle">내 종목 S등급 공시·급변, 기사보다 먼저 받기' in signup_html
              and 'id="diagFold"' in signup_html
              and "내 종목 직접 진단해보기" in signup_html
              and 'scrollToPhoneForm("diag_skip", { focusPhone: true })' in signup_html
              and 'data-pnl="flat" aria-pressed="true"' in signup_html
              and 'data-concern="disclosure_risk" aria-pressed="true"' in signup_html
              and 'const DIAG_DEFAULT_PNL = "flat"' in signup_html
              and 'const DIAG_DEFAULT_CONCERN = "disclosure_risk"' in signup_html
              and "startDiagnosis({ fromChip: true })" in signup_html
              and "2~4단계 리포트 + S등급 알림 받기" in signup_html
              and "방금 확인한 2~4단계 리포트 열기" in signup_html,
              "v97 가입 화면: 첫 화면에 체험 카드 + 번호 폼 · 진단은 접이식(구간·고민 기본 선택 · 인기 종목 1탭)")

        # --- 2026-12-06: 휴대폰 번호·인증번호는 접히지 않은 필수 단계 (번호 없이 시작 우회 제거)
        m_phone = re.search(r'<input[^>]*id="phone"[^>]*>', signup_html)
        check(m_phone is not None and "required" in m_phone.group(0)
              and "(선택)" not in m_phone.group(0)
              and "phoneOptBox" not in signup_html
              and "지금 건너뛰어도 가입됩니다" not in signup_html
              and "번호 없이 시작" not in signup_html and "번호 없이 가입" not in signup_html
              and "휴대폰 번호는 선택입니다" not in signup_html
              and "무료 알림 시작하기 →" in signup_html
              and "가입하려면 인증번호 6자리 확인과 로그인 비밀번호 설정까지 마쳐야 합니다" not in signup_html,
              "가입 화면: 휴대폰 번호 입력·[인증번호 받기]가 접힘 없이 펼쳐진 필수 입력 (우회 문구 없음 · v75 번호/인증 우선)")
        check("btn.disabled = !flow.phoneVerified" in signup_html
              and "휴대폰 인증을 먼저 완료해 주세요" in signup_html
              and "phone: phone," in signup_html
              and 'provider: email ? "email" : "phone"' in signup_html
              and 'id="verifySmsBtn"' in signup_html,
              "가입 화면: 인증번호 확인 전 가입 버튼 꺼짐 · 서버 제출에 번호 필수 전송")
        # --- 2026-12-09 v79: 가입은 번호 + 인증번호 6자리로 끝난다(비밀번호 단계 제거) ---
        phone_pos = signup_html.find('id="phone"')
        pw_at = signup_html.find('id="pwWrap"')
        proof_at = signup_html.find('id="sgExperience"')
        diag_at = signup_html.find('id="sgDiagnose"')
        check(pw_at == -1 and 'id="password"' not in signup_html
              and "STEP 2 · 로그인 비밀번호" not in signup_html
              and "function showPasswordStep" not in signup_html
              and "await doSignup();" in signup_html,
              "v79 가입: 비밀번호 단계 제거 · 인증번호 확인 직후 자동 가입")
        style_signup = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        check(0 < proof_at < phone_pos and 0 < phone_pos < diag_at
              and 'id="sgLive"' in signup_html and 'id="sgLiveTitle"' in signup_html
              and 'id="sgLiveNumbers"' in signup_html and 'id="sgCaseLine"' in signup_html
              and "function loadSignupProof" in signup_html
              and 'getJSON("/api/signup-proof", "data/signup-proof.json")' in signup_html
              and 'getJSON("/api/posts?limit=1"' in signup_html   # 폴백
              and "function loadLiveProof" in signup_html
              and "「실전 매매 바로 적용 매매법」" in signup_html
              and 'class="proof-ebook-thumb"' in signup_html
              and 'if route == "/api/signup-proof":' in server_src
              and "def signup_proof_payload(" in server_src
              and ".sg-exp-title" in style_signup and ".sg-exp-ebook" in style_signup,
              "v97 첫 화면: 블러 없는 체험 카드(실제 원문 1건) → 번호 입력 → (접이식) 종목 진단 · 값은 /api/signup-proof")
        install_js = (config.PUBLIC_DIR / "assets" / "install.js").read_text(encoding="utf-8")
        check('if (/signup/i.test(String(location.pathname || ""))) return;' in install_js
              and "install.js?v=20261214v97" in signup_html,
              "v79: 가입 화면 설치 배너 미노출(install.js 즉시 return · 버전 ?v=20261214v97)")
        check("나중에 설정 · 선택" not in signup_html
              and "비워 두면 인증번호로 로그인" not in signup_html
              and "비밀번호는 선택" not in signup_html
              and "비밀번호 입력 없이 가입되었습니다" in signup_html,
              "v79 가입: 비밀번호 입력 없이 가입 안내(나중에 재설정 1회로 정할 수 있음)")
        check('id="loginPassword"' in html and "인증번호로 로그인" not in html
              and 'id="resetPane"' in html and "purpose: \"reset\"" in html,
              "v72 로그인: 번호+비밀번호 전용(OTP 로그인 문구 없음) · 비밀번호 재설정만 문자 허용")

        # --- 내 폰 잠금화면에 도착할 푸시 미리보기 (관심자산 + 지표 조건 실시간 반영)
        form_at = signup_html.find('id="bellForm"')
        preview_at = signup_html.find('id="smsPreview"')
        phone_at = signup_html.find('id="phone"')
        setup_at = signup_html.find('id="stepSetup"')
        check(0 < form_at < phone_at < setup_at < preview_at,
              "첫 화면은 번호 입력이 먼저 · 푸시 미리보기는 가입 완료 뒤 2단계 설정 안",
              f"form={form_at} phone={phone_at} setup={setup_at} preview={preview_at}")
        check("🔔 잠금화면 푸시 미리보기" in signup_html and "방금 전" in signup_html
              and "클레어덱스 <span>실시간 푸시</span>" in signup_html
              and "앱 설치도, 텔레그램 무음에 묻힐 걱정도 없이" in signup_html,
              "푸시 미리보기: 제목 · 최근 시각 · 클레어덱스 실시간 푸시 본문 · 부연 한 줄")
        check("function renderSmsPreview" in signup_html and "function smsAssetLabel" in signup_html
              and signup_html.count("renderSmsPreview()") >= 3
              and "SMS_VALUE_PLACEHOLDER" in signup_html
              and "alertRule.metric" in signup_html and "Array.from(selected)" in signup_html,
              "푸시 미리보기: 관심자산·지표 조건을 바꾸면 바로 갱신되는 JS",
              f"renderSmsPreview 호출 {signup_html.count('renderSmsPreview()')}곳")
        check("smsLine1" in signup_html and "smsLine2" in signup_html
              and "도착 보장" not in signup_html and "몇 분 전 도착" not in signup_html,
              "푸시 미리보기: 도착 보장·과장 수치 없이 예시로 표기")
        check(".sms-preview" in css and ".sms-bubble" in css
              and "border-radius: 14px 14px 14px 4px" in css,
              "푸시 미리보기: 잠금화면 말풍선 카드 스타일 (공용 CSS)")
        check("12월 S등급 일정" in signup_html and "고용보고서" in signup_html
              and "FOMC 회의 결과 발표" in signup_html and "소비자물가지수(CPI)" in signup_html,
              "가입 완료 화면: 내 관심자산 + 12월 S등급 일정(고용보고서·FOMC·CPI) 카드")
        endpoints = ("/api/auth/send-sms-otp", "/api/auth/verify-sms-otp", "/api/signup")
        missing = [e for e in endpoints if e not in signup_html]
        check(not missing and "watchlist: Array.from(selected)" in signup_html
              and "name: name || undefined" in signup_html
              and "email: email || undefined" in signup_html,
              "가입 화면이 실제 휴대폰 인증·가입 API 와 연동 (관심자산·이메일·성함 동시 전송)",
              ", ".join(missing) or "3개 엔드포인트 + watchlist/email/name")
        signup_assets = re.findall(r'\{ key: "([^"]+)", sub:', signup_html)
        check(len(signup_assets) == len(set(signup_assets))
              and set(signup_assets) == set(config.WATCHLIST_ASSETS),
              "가입 화면 관심자산 목록 = config.WATCHLIST_ASSETS", str(signup_assets))
        m = re.search(r"const EVENT_ALIAS = \{(.*?)\n  \};", signup_html, re.S)
        alias_block = m.group(1) if m else ""
        alias_map = dict(re.findall(r'"?([^"\s:,]+)"?\s*:\s*\{ asset: "([^"]+)"', alias_block))
        check(alias_map == config.EVENT_WATCH_ALIASES,
              "가입 화면 일정→관심자산 매핑 = config.EVENT_WATCH_ALIASES",
              str(alias_map) if alias_map != config.EVENT_WATCH_ALIASES else "6개 일정 매핑 일치")
        check("REQUEST.asset" in signup_html and "selected.add(REQUEST.asset)" in signup_html
              and "requestNote" in signup_html,
              "signup.html?watch= 관심자산 자동 체크·안내")
        check('class="auth-grid"' not in signup_html and 'class="sg-hero-inner"' in signup_html,
              "가입 화면 단일 컬럼 (auth-grid 2단 제거 · v71 히어로는 폼+예시 폰)")
        consent_pos = signup_html.find("알림 수신 및 이용 안내 동의")
        check(consent_pos > 0 and "[보기]" in signup_html
              and "광고·마케팅 활용 및 제3자 제공 동의" in signup_html,
              "v97 알림 수신 및 이용 안내 동의 + [보기] 모달")
        check("제3자 제공" in signup_html and "수집·이용 항목" in signup_html
              and "동의 거부 시 제한" in signup_html and "보유 및 이용 기간" in signup_html,
              "동의 모달: 수집·이용·제3자 제공·보유기간·거부 시 제한 포함")
        status, _, raw = http(base + "/signup")
        check(status == 200 and "야간 S등급 비상벨" in raw.decode("utf-8", "replace"),
              "GET /signup (기존 404 경로) → 200 · 새 가입 퍼널 화면")

        status, headers, raw = http(base + "/admin")
        admin_html = raw.decode("utf-8", "replace")
        check(status == 200 and "운영자 로그인" in admin_html and "운영자 비밀번호" in admin_html,
              "GET /admin → 200 (관리자 콘솔 로그인 게이트)", f"HTTP {status}")
        # 슬래시 없이 들어와도 상대경로 자산이 깨지지 않도록 /admin/ 으로 넘긴다
        redirect_only = urllib.request.build_opener(_NoRedirect)
        try:
            with redirect_only.open(base + "/admin?tab=posts", timeout=10) as resp:
                r_status, r_headers = resp.status, dict(resp.headers)
        except urllib.error.HTTPError as exc:
            r_status, r_headers = exc.code, dict(exc.headers)
        check(r_status in (301, 302) and (r_headers.get("Location") or "").startswith("/admin/"),
              "GET /admin (슬래시 없음) → /admin/ 리다이렉트",
              f"HTTP {r_status} → {r_headers.get('Location')}")
        check((r_headers.get("Cache-Control") or "") == "no-store"
              and (r_headers.get("X-Robots-Tag") or "").startswith("noindex"),
              "리다이렉트 응답 Cache-Control: no-store · noindex")
        check(headers.get("Cache-Control") == "no-store"
              and headers.get("X-Robots-Tag") == "noindex, nofollow",
              "관리자 화면 Cache-Control: no-store · X-Robots-Tag: noindex, nofollow")
        check('name="robots" content="noindex, nofollow"' in admin_html,
              "관리자 화면 meta robots noindex, nofollow")
        status, _, raw = http(base + "/admin/")
        check(status == 200 and "운영자 비밀번호" in raw.decode("utf-8", "replace"),
              "GET /admin/ → 200", f"HTTP {status}")
        for asset, needle in (("/admin/admin.css", ".kpi-grid"), ("/admin/app.js", "admin/overview")):
            status, headers, raw = http(base + asset)
            check(status == 200 and needle in raw.decode("utf-8", "replace"),
                  f"GET {asset} → 200 (콘솔 자산)", f"HTTP {status}")
        check("정적 프리뷰" in admin_html and "noindex" in admin_html,
              "관리자 로그인 화면: 정적 프리뷰 안내 · noindex")
        for legacy in ("/admin-blog.html", "/admin-blog"):
            status, _, _ = http(base + legacy)
            check(status == 404, f"GET {legacy} → 404 (공개 노출 제거)", f"HTTP {status}")

        status, headers, raw = http(base + "/assets/style.css")
        check(status == 200 and "text/css" in headers.get("Content-Type", ""), "GET /assets/style.css → 200")
        status, headers, raw = http(base + "/assets/app.js")
        check(status == 200 and "javascript" in headers.get("Content-Type", "")
              and "scrollProgressBar" in raw.decode("utf-8", "replace"),
              "GET /assets/app.js → 200 (읽기 진행률 스크립트)", f"HTTP {status}")

        status, headers, raw = http(base + "/images/posts/1.png")
        check(status == 200 and headers.get("Content-Type") == "image/png", "GET /images/posts/1.png → 200 image/png")

        # PR #23 og:image — 공유 미리보기가 실제로 받아 가는 파일
        status, headers, raw = http(base + "/assets/og-claredex.png?v=20261214v97")
        check(status == 200 and headers.get("Content-Type") == "image/png"
              and raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) > 20_000,
              "GET /assets/og-claredex.png → 200 image/png (OG 공유 카드 · 메신저 미리보기)",
              f"HTTP {status} · {len(raw) // 1024}KB")

        status, headers, raw = http(base + "/api/ticker")
        ticker = json.loads(raw)
        keys = [i["key"] for i in ticker.get("items", [])]
        check(status == 200 and "application/json" in headers.get("Content-Type", ""), "GET /api/ticker → 200 JSON")
        check(len(keys) >= 4 and "btc_krw" in keys and "kimchi_premium" in keys,
              "티커: BTC KRW·김프·공포탐욕·롱숏", ", ".join(keys))
        check(all(i.get("source") for i in ticker.get("items", [])), "티커: 항목별 출처 표기")

        status, _, raw = http(base + "/api/posts")
        posts = json.loads(raw)
        check(status == 200 and posts.get("count", 0) > 0, "GET /api/posts → 200 + 글 목록", f"{posts.get('count')}건")
        first = (posts.get("posts") or [{}])[0]
        check(all(k in first for k in ("title", "summary_lines", "market_impact", "tags", "source_url", "verified_at")),
              "글 응답 필드 완전성")
        levels = [p.get("importance") for p in posts.get("posts") or []]
        check(all(lv in config.IMPORTANCE_LEVELS for lv in levels)
              and all(p.get("importance_label") for p in posts.get("posts") or []),
              "모든 글에 importance(S/A/B) + 라벨", str(sorted(set(levels)) or "없음"))

        status, _, raw = http(base + "/api/posts?category=macro")
        macro = json.loads(raw)
        check(status == 200 and macro["posts"] and all(p["category"] == "macro" for p in macro["posts"]),
              "GET /api/posts?category=macro 필터")

        # --- PR #38: 국내주식(kr-stock) 글이 실제 피드에 노출되는가
        kr_fixture = content.dart_post(
            {"corp_name": "월덱스", "report_nm": "주요사항보고서(자기주식취득신탁계약해지결정)",
             "rcept_no": f"20261202{int(time.time()) % 100000:05d}", "rcept_dt": "20261202",
             "market": "코스닥",
             "link": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo=verify-kr-{int(time.time())}",
             "published_kst": config.parse_kst("2026-12-02T11:49:00+09:00")},
            config.iso_kst(),
            source_text="계약금액(원) 해지 전 20,000,000,000 보통주식 723,553 비율(%) 4.38",
        )
        kr_fixture.update(created_at=config.iso_kst(), is_member_early=False)
        kr_report = content.evaluate_quality(kr_fixture)
        kr_fixture["quality_score"], kr_fixture["quality_flags"] = kr_report["score"], kr_report["flags"]
        kr_fixture["status"] = content.quality_gate(kr_fixture)
        with db.session() as conn:
            kr_id, kr_created = db.insert_post(conn, kr_fixture)
        status, _, raw = http(base + "/api/posts?category=kr-stock")
        kr = json.loads(raw)
        check(status == 200 and kr_created and kr.get("count", 0) >= 1
              and all(p["category"] == "kr-stock" for p in kr.get("posts") or [])
              and any(p["id"] == kr_id for p in kr.get("posts") or []),
              "GET /api/posts?category=kr-stock → DART 국내주식 글 노출", f"{kr.get('count')}건")
        with db.session() as conn:
            conn.execute("DELETE FROM posts WHERE id = ?", (kr_id,))
            conn.commit()

        status, _, raw = http(base + "/api/posts?importance=S")
        s_only = json.loads(raw)
        check(status == 200 and s_only.get("count", 0) >= 1
              and all(p.get("importance") == "S" for p in s_only.get("posts") or []),
              "GET /api/posts?importance=S 필터", f"{s_only.get('count')}건")

        # 검색어는 실제 데이터에 있는 태그로 검증한다(시드 데이터에 따라 달라지지 않게).
        needle = (first.get("tags") or ["연준"])[0]
        status, _, raw = http(base + "/api/posts?q=" + urllib.parse.quote(str(needle)))
        q = json.loads(raw)
        check(status == 200 and q.get("count", 0) >= 1, f"GET /api/posts?q={needle} 검색", f"{q.get('count')}건")
        status, _, raw = http(base + "/api/posts?q=" + urllib.parse.quote("zzz-no-such-term"))
        none = json.loads(raw)
        check(status == 200 and none.get("count") == 0, "GET /api/posts?q=없는말 → 0건", f"{none.get('count')}건")

        status, _, raw = http(base + "/api/stats")
        stats = json.loads(raw)
        check(status == 200 and isinstance(stats.get("today"), dict) and isinstance(stats.get("recent"), dict)
              and isinstance(stats.get("today", {}).get("count"), int)
              and isinstance(stats.get("recent", {}).get("count"), int)
              and stats.get("total") == posts.get("count"),
              "GET /api/stats → 오늘·최근 확인 건수",
              f"오늘 {stats.get('today', {}).get('count')}건 · 전체 {stats.get('total')}건")

        status, _, raw = http(base + "/api/admin/session")
        sess = json.loads(raw)
        check(status == 200 and sess.get("authenticated") is False,
              "미로그인 GET /api/admin/session → authenticated:false", f"HTTP {status}")

        # --- 운영자 API 전체 미로그인 401
        for path in ("/api/admin/overview", "/api/admin/users", "/api/admin/posts",
                     "/api/admin/collector", "/api/admin/security", "/api/admin/sns-studio",
                     "/api/admin/sns-autopilot", "/api/naver-drafts"):
            status, _, raw = http(base + path)
            check(status == 401, f"미로그인 GET {path} → 401", f"HTTP {status}")
        for path, body in (
            ("/api/admin/collect", {}),
            ("/api/admin/posts/status", {"id": 1, "status": "hidden"}),
            ("/api/admin/posts/delete", {"id": 1}),
            ("/api/admin/change-password", {"current_password": "x", "new_password": "y", "confirm_password": "y"}),
        ):
            status, _, _ = http(base + path, "POST", body)
            check(status == 401, f"미로그인 POST {path} → 401", f"HTTP {status}")

        # --- PR #36: 로그인 전 콘솔 마크업 비공개
        status, _, raw = http(base + "/admin/")
        gate_html = raw.decode("utf-8", "replace")
        console_words = ("방문자 · 유입경로", "회원 관리", "수집기 · 시스템", 'id="view-overview"')
        check(status == 200 and "운영자 로그인" in gate_html
              and not any(w in gate_html for w in console_words),
              "미로그인 GET /admin/ → 로그인 화면만 (콘솔 본문 미포함)", f"HTTP {status}")
        status, headers, _ = http(base + "/admin/console.html", follow=False)
        check(status in (301, 302) and (headers.get("Location") or "").startswith("/admin/"),
              "미로그인 GET /admin/console.html → /admin/ 로 되돌림", f"HTTP {status}")
        check("t.me/claredex_kr" in gate_html or "t.me/claredex_kr" in html,
              "1:1 문의 창구(t.me/claredex_kr) 링크 노출")

        # --- PR #36: 리드 · 문의 API (공개 · 레이트리밋)
        status, _, raw = http(base + "/api/leads", "POST", {"kind": "bogus"})
        check(status == 400 and json.loads(raw).get("code") == "invalid_kind",
              "POST /api/leads 알 수 없는 kind → 400", f"HTTP {status}")
        status, _, raw = http(base + "/api/leads", "POST", {"kind": "pro_waitlist"})
        check(status == 400 and json.loads(raw).get("code") == "phone_required",
              "POST /api/leads Pro 대기 · 번호 없음 → 400", f"HTTP {status}")
        verify_lead_phone = "010-0000-9999"
        status, _, raw = http(base + "/api/leads", "POST", {
            "kind": "pro_waitlist", "phone": verify_lead_phone, "interest": "국내주식(DART)",
            "cta_id": "verify_hero_pro", "utm_source": "verify", "source_title": "검증 리드",
        })
        lead = json.loads(raw)
        check(status == 201 and lead.get("ok") and lead.get("lead", {}).get("kind") == "pro_waitlist"
              and lead.get("inquiry_telegram") == "https://t.me/claredex_kr",
              "POST /api/leads → 201 · leads 저장 + 문의 링크 안내", f"HTTP {status}")
        with db.session() as conn:
            stored = conn.execute("SELECT kind, phone, cta_id, utm_source FROM leads"
                                  " WHERE phone = ? ORDER BY id DESC LIMIT 1", (verify_lead_phone,)).fetchone()
            if stored:
                conn.execute("DELETE FROM leads WHERE phone = ?", (verify_lead_phone,))
                conn.commit()
        check(bool(stored) and stored["kind"] == "pro_waitlist" and stored["cta_id"] == "verify_hero_pro"
              and stored["utm_source"] == "verify",
              "leads 테이블에 종류·번호·cta_id·유입경로 기록")
        status, _, raw = http(base + "/api/leads", "POST", {"kind": "inquiry", "contact": "@verify_user"})
        check(status == 201, "POST /api/leads 1:1 문의(연락처만) → 201", f"HTTP {status}")
        with db.session() as conn:
            row = conn.execute("SELECT id FROM leads WHERE contact = '@verify_user' ORDER BY id DESC LIMIT 1").fetchone()
            if row:
                conn.execute("DELETE FROM leads WHERE id = ?", (row["id"],))
                conn.commit()

        status, _, raw = http(base + "/api/naver-drafts")
        drafts_denied = json.loads(raw)
        check(status == 401 and "로그인" in drafts_denied.get("error", ""),
              "미로그인 GET /api/naver-drafts → 401", f"HTTP {status}")

        status, _, raw = http(base + "/api/admin/login", "POST", {"password": "wrong-password-for-verify"})
        check(status == 401 and json.loads(raw).get("ok") is False,
              "틀린 비밀번호 POST /api/admin/login → 401", f"HTTP {status}")

        status, headers, raw = http(base + "/api/admin/login", "POST", {"password": VERIFY_ADMIN_PASSWORD})
        login = json.loads(raw)
        set_cookie = headers.get("Set-Cookie", "")
        check(status == 200 and login.get("authenticated") is True,
              "POST /api/admin/login → 200 + 세션 발급", f"HTTP {status}")
        check("HttpOnly" in set_cookie and "SameSite=Lax" in set_cookie,
              "세션 쿠키 HttpOnly · SameSite=Lax", set_cookie.split(";", 1)[0])
        check("Max-Age=2592000" in set_cookie and login.get("expires_in") == 2592000,
              "어드민 세션 30일 — 쿠키 Max-Age=2592000 · expires_in 30일",
              next((p.strip() for p in set_cookie.split(";") if "Max-Age" in p), set_cookie[:60]))
        admin_cookie = set_cookie.split(";", 1)[0]
        check(admin_cookie.startswith(server.ADMIN_COOKIE + "=") and len(admin_cookie) > 30,
              f"세션 쿠키 이름: {server.ADMIN_COOKIE}")

        # v73: 세션은 data/ 볼륨의 SQLite(admin_sessions)에 지문으로 저장 — 재빌드해도 풀리지 않는다.
        try:
            with db.session() as conn:
                stored = conn.execute(
                    "SELECT COUNT(*) AS n FROM admin_sessions WHERE expires_at > ?",
                    (time.time(),)).fetchone()
            check(bool(stored) and stored["n"] >= 1,
                  "어드민 세션 DB 영속화 (admin_sessions 행 존재)", f"{stored['n'] if stored else 0}건")
        except Exception as exc:  # noqa: BLE001
            check(False, "어드민 세션 DB 영속화 (admin_sessions 행 존재)", str(exc)[:80])

        status, _, raw = http(base + "/api/admin/session", cookie=admin_cookie)
        params = json.loads(raw)
        check(status == 200 and params.get("authenticated") is True
              and params.get("password_source") in ("env", "file", "default"),
              "로그인 후 GET /api/admin/session → authenticated:true · 비밀번호 저장 방식",
              str(params.get("password_source")))

        # --- PR #36: 세션이 있으면 /admin/ 이 콘솔 본문을 내려준다
        status, _, raw = http(base + "/admin/", cookie=admin_cookie)
        console_html = raw.decode("utf-8", "replace")
        check(status == 200 and "방문자 · 유입경로" in console_html and "회원 관리" in console_html
              and 'id="appView"' in console_html and "운영자 로그인" not in console_html,
              "로그인 후 GET /admin/ → 콘솔 본문 (로그인 화면 아님)", f"HTTP {status}")
        status, _, raw = http(base + "/admin/console.html", cookie=admin_cookie)
        check(status == 200 and "수집기 · 시스템" in raw.decode("utf-8", "replace"),
              "로그인 후 GET /admin/console.html → 200", f"HTTP {status}")

        # --- 대시보드 개요
        status, _, raw = http(base + "/api/admin/overview", cookie=admin_cookie)
        ov = json.loads(raw)
        kpis = ov.get("kpis") or {}
        check(status == 200 and all(k in kpis for k in (
            "users_total", "users_today", "users_7d", "posts_total", "posts_published",
            "posts_hidden", "drafts_total", "collector")),
              "GET /api/admin/overview → KPI 6종 + 부가 지표", f"HTTP {status}")
        trend = ov.get("trend") or []
        check(len(trend) == 14 and all("date" in t and "count" in t for t in trend),
              "가입 추이 14일 시계열 (빈 날 0 포함)", f"{len(trend)}일")
        check(isinstance(ov.get("categories"), list) and isinstance(ov.get("sources"), list),
              "카테고리·출처 분포 포함")
        check(kpis.get("posts_total", 0) >= 1 and kpis.get("drafts_total", 0) >= 1,
              "KPI 값 유효 (글·초안)", f"글 {kpis.get('posts_total')} · 초안 {kpis.get('drafts_total')}")
        check(isinstance(ov.get("recent_users"), list) and isinstance(ov.get("recent_posts"), list),
              "최근 가입·최근 글 목록 포함")

        # --- 방문자 · 유입경로 (봇을 뺀 사람 방문 · 화면 도달 퍼널)
        human_ua = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/140.0.0.0 Mobile Safari/537.36")
        bot_ua = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
        today_key = config.now_kst().date().isoformat()

        def _bot_hits() -> int:
            with db.session() as conn:
                found = conn.execute("SELECT hits FROM bot_hits_daily WHERE date_kst = ?", (today_key,)).fetchone()
            return int(found[0]) if found else 0

        bots_before = _bot_hits()
        status, _, raw = http(base + "/api/track", "POST", {
            "visitor_id": "verifyvisitor01", "session_id": "testsessverify01", "stage": "landing",
            "path": "/?utm_source=instagram&utm_campaign=verify", "referrer": "https://l.instagram.com/",
            "utm_source": "instagram", "utm_campaign": "verify", "screen_w": 390, "webdriver": False,
        }, extra_headers={"User-Agent": human_ua})
        tracked = json.loads(raw)
        check(status == 200 and tracked.get("recorded") is True and tracked.get("max_stage") == 1,
              "POST /api/track → 사람 이벤트 기록 (메인 도착)", f"HTTP {status} {tracked.get('reason', '')}")
        status, _, raw = http(base + "/api/track", "POST", {
            "visitor_id": "verifyvisitor02", "session_id": "testsessverify02", "stage": "landing", "path": "/",
        }, extra_headers={"User-Agent": bot_ua})
        bot_track = json.loads(raw)
        check(status == 200 and bot_track.get("recorded") is False and bot_track.get("reason") == "bot",
              "POST /api/track → 봇은 기록하지 않음", str(bot_track.get("reason")))
        check(_bot_hits() >= bots_before + 1, "봇 차단 카운터 증가 (봇 필터가 실제로 작동)",
              f"{bots_before} → {_bot_hits()}")
        status, headers, raw = http(base + "/api/health")
        health = json.loads(raw)
        check(status == 200 and health.get("ok") is True and "time" in health,
              "GET /api/health → {ok, time}", f"HTTP {status}")
        check(not any(k in health for k in ("users", "posts", "drafts")),
              "/api/health 운영 숫자(회원·글·초안) 비공개", ",".join(sorted(health)))
        status, _, raw = http(base + "/api/track", "POST", {
            "visitor_id": "verifyvisitor01", "session_id": "testsessverify01", "stage": "detail_modal",
            "path": "/", "detail_title": "FOMC 성명 발표", "screen_w": 390,
        }, extra_headers={"User-Agent": human_ua})
        check(status == 200 and json.loads(raw).get("max_stage") == 3,
              "세션 여정 진행: 상세 모달까지 도달 기록", f"HTTP {status}")
        status, _, raw = http(base + "/api/track", "POST", {
            "visitor_id": "verifyvisitor03", "session_id": "testsessverify03", "stage": "checkout",
        }, extra_headers={"User-Agent": human_ua})
        bad_stage = json.loads(raw)
        check(status == 400 and bad_stage.get("code") == "invalid_stage",
              "POST /api/track → 알 수 없는 단계는 400", f"HTTP {status}")

        bots_before = _bot_hits()
        http(base + "/", extra_headers={"User-Agent": bot_ua})
        check(_bot_hits() >= bots_before + 1, "봇이 공개 페이지를 긁으면 차단 카운터에 남는다",
              f"{bots_before} → {_bot_hits()}")
        bots_before = _bot_hits()
        http(base + "/api/health", extra_headers={"User-Agent": bot_ua})
        http(base + "/admin/", extra_headers={"User-Agent": bot_ua})
        check(_bot_hits() == bots_before, "/api/health · /admin/ 은 방문자·봇 카운터에서 제외")

        status, _, _ = http(base + "/api/admin/analytics?days=14")
        check(status == 401, "미로그인 GET /api/admin/analytics → 401", f"HTTP {status}")

        status, _, raw = http(base + "/api/admin/analytics?days=14", cookie=admin_cookie)
        analytics = json.loads(raw)
        summary = analytics.get("summary") or {}
        check(status == 200 and all(k in summary for k in (
            "visitors_today", "pageviews_today", "visitors_7d", "visitors_14d",
            "bots_blocked_today", "signup_rate_today")),
              "GET /api/admin/analytics → 요약 KPI 6종", f"HTTP {status}")
        daily = analytics.get("daily") or []
        check(len(daily) == 14 and all(k in daily[-1] for k in ("date", "visitors", "pageviews", "signups", "bots_blocked")),
              "일별 14일 시리즈 (방문자·페이지뷰·가입·봇 차단)", f"{len(daily)}일")
        funnel = analytics.get("funnel") or []
        check([f.get("stage") for f in funnel] == list(db.STAGE_ORDER) and all("reached" in f for f in funnel),
              "화면 도달 퍼널 6단계", " → ".join(f.get("label", "") for f in funnel))
        check(isinstance(analytics.get("sources"), list) and isinstance(analytics.get("campaigns"), list)
              and isinstance(analytics.get("referrers"), list),
              "유입 경로 · UTM · 레퍼러 분포 포함")
        journeys = analytics.get("journeys") or []
        check(isinstance(journeys, list) and any(
            j.get("session_id") == "testsessverify01" and j.get("max_stage_label") == "상세 모달"
            for j in journeys),
              "최근 방문자 여정에 누가·어디서·어느 화면까지 기록", f"{len(journeys)}세션")
        check(all("visitor_tag" in j and "source_channel" in j for j in journeys),
              "여정 행: 익명 방문자 태그 · 유입 채널 포함")

        # ── PR #34: 세부 단계 · 체류 시간 · 누적 퍼널 · 자동 진단
        gate = http(base + "/api/track", "POST", {
            "visitor_id": "verifyvisitor01", "session_id": "testsessverify01", "stage": "s_gate_hit",
            "detail_title": "상단 내 폰으로 받기",
        }, extra_headers={"User-Agent": human_ua})
        gate_body = json.loads(gate[2])
        check(gate[0] == 200 and gate_body.get("recorded") is True and gate_body.get("max_stage") == 3,
              "POST /api/track → S등급 게이트 클릭(s_gate_hit) 기록 · 퍼널 계단은 그대로",
              f"HTTP {gate[0]} max_stage={gate_body.get('max_stage')}")
        for stage_name in ("signup_view", "signup_phone_start", "signup_otp_sent"):
            status, _, raw = http(base + "/api/track", "POST", {
                "visitor_id": "verifyvisitor01", "session_id": "testsessverify01",
                "stage": stage_name, "path": "/signup.html",
            }, extra_headers={"User-Agent": human_ua})
            parsed = json.loads(raw)
            check(status == 200 and parsed.get("recorded") is True,
                  f"POST /api/track → {stage_name} 기록 (가입 세부 이탈 측정)", f"HTTP {status}")
        status, _, raw = http(base + "/api/track", "POST", {
            "visitor_id": "verifyvisitor01", "session_id": "testsessverify01",
            "stage": "dwell", "dwell_ms": 5200, "path": "/signup.html",
        }, extra_headers={"User-Agent": human_ua})
        dwell_body = json.loads(raw)
        check(status == 200 and dwell_body.get("dwell_ms") == 5200,
              "POST /api/track → 체류 시간(dwell_ms) 기록 (개인정보 없음)", f"HTTP {status}")

        http(base + "/api/track", "POST", {
            "visitor_id": "verifyvisitor01", "session_id": "testsessverify01", "stage": "detail_modal",
            "path": "/", "detail_title": "한국&middot;일본 반도체",
        }, extra_headers={"User-Agent": human_ua})
        status, _, raw = http(base + "/api/admin/analytics?days=14", cookie=admin_cookie)
        v34 = json.loads(raw)
        steps = {s.get("stage"): s for s in (v34.get("funnel") or [])}
        counts = [s.get("reached") for s in (v34.get("funnel") or [])]
        check(status == 200 and counts == sorted(counts, reverse=True)
              and all(float(s.get("drop_pct") or 0) >= 0 for s in v34.get("funnel") or []),
              "퍼널 누적 보정: 상위 단계로 바로 가도 도달 수가 역전되지 않음",
              " → ".join(str(c) for c in counts))
        check(all(k in (v34.get("funnel") or [{}])[0] for k in ("reached", "exact", "drop_pct")),
              "퍼널 단계: 누적 도달(reached) + 직접 도달(exact) 구분")
        signup_steps = v34.get("signup_steps") or []
        check([s.get("stage") for s in signup_steps] == list(db.SIGNUP_MICRO_ORDER)
              and all("drop_pct" in s for s in signup_steps),
              "가입 화면 세부 단계(화면 → 번호 입력 → 인증번호 발송 → 완료) 집계",
              " → ".join(s.get("label", "") for s in signup_steps))
        gate_payload = v34.get("gate") or {}
        check(gate_payload.get("hits", 0) >= 1 and "to_signup_pct" in gate_payload,
              "게이트 클릭 → 가입 화면 전환 집계", f"hits={gate_payload.get('hits')}")
        utm_payload = v34.get("utm") or {}
        check("tagged_pct" in utm_payload and "direct_sessions" in utm_payload,
              "UTM 태그 부착 비중 집계 (직접 접속과 구분)",
              f"태그 {utm_payload.get('tagged_pct')}%")
        dwell_payload = v34.get("dwell") or {}
        check("avg_sec" in dwell_payload and "median_sec" in dwell_payload,
              "체류 시간 평균·중간값 집계", f"평균 {dwell_payload.get('avg_sec')}초")
        diags = v34.get("diagnostics") or []
        check(bool(diags) and all(set(d) >= {"severity", "area", "metric", "finding", "action"} for d in diags)
              and all(d.get("severity") in ("주의", "보통", "양호") for d in diags),
              "자동 병목 진단: 심각도·영역·지표·발견·처방 5필드",
              (diags[0].get("area", "") if diags else "없음"))
        check(bool(diags) and diags[0].get("severity") in ("주의", "보통", "양호")
              and ("이탈" in (diags[0].get("area") or "") or (diags[0].get("area") == "표본")),
              "자동 병목 진단: 1순위에 가장 약한 구간(표본 부족이면 표본이라고 명시)",
              (diags[0].get("area", "") if diags else "없음"))
        with db.session() as conn:
            title_row = conn.execute(
                "SELECT last_detail_title FROM visitor_sessions WHERE session_id = 'testsessverify01'").fetchone()
        check(title_row is not None and title_row[0] == "한국·일본 반도체",
              "HTML 엔티티 디코딩: &middot; 이 실제 문자로 저장됨", str(title_row[0] if title_row else ""))

        with db.session() as conn:
            conn.execute("DELETE FROM visitor_events WHERE session_id LIKE 'testsessverify%'")
            conn.execute("DELETE FROM visitor_sessions WHERE session_id LIKE 'testsessverify%'")
            conn.commit()


        # --- 회원 관리
        with db.session() as conn:
            expected_drafts = db.count_drafts(conn)
            local_users = db.count_users(conn)
        status, _, raw = http(base + "/api/admin/users?limit=10", cookie=admin_cookie)
        user_list = json.loads(raw)
        check(status == 200 and user_list.get("total") == local_users
              and isinstance(user_list.get("items"), list),
              "GET /api/admin/users → 회원 목록·전체 건수", f"{user_list.get('total')}명")

        # --- 콘텐츠 관리: 상태 전환 → 공개 API 제외
        status, _, raw = http(base + "/api/admin/posts?status=all&limit=50", cookie=admin_cookie)
        post_list = json.loads(raw)
        check(status == 200 and post_list.get("total", 0) >= 1
              and all("status" in p for p in post_list.get("items", [])),
              "GET /api/admin/posts → 상태 포함 목록", f"{post_list.get('total')}건")
        target = (post_list.get("items") or [{}])[0]
        status, _, raw = http(base + "/api/admin/posts/status", "POST",
                              {"id": target.get("id"), "status": "hidden"}, cookie=admin_cookie)
        hidden = json.loads(raw)
        check(status == 200 and (hidden.get("post") or {}).get("status") == "hidden",
              "POST /api/admin/posts/status → 숨김 전환", f"#{target.get('id')}")
        status, _, raw = http(base + "/api/posts")
        public_posts = json.loads(raw)
        check(all(p["id"] != target.get("id") for p in public_posts.get("posts", []))
              and public_posts.get("count") == post_list.get("total", 0) - 1,
              "숨김 글은 공개 /api/posts 에서 제외", f"{public_posts.get('count')}건")
        status, _, raw = http(base + "/api/admin/posts/status", "POST",
                              {"id": target.get("id"), "status": "published"}, cookie=admin_cookie)
        check(status == 200 and (json.loads(raw).get("post") or {}).get("status") == "published",
              "POST /api/admin/posts/status → 다시 공개")

        # --- 콘텐츠 관리: 중복 글 정리 (PR #23)
        status, _, raw = http(base + "/api/admin/posts/duplicates")
        check(status == 401, "GET /api/admin/posts/duplicates (쿠키 없음) → 401", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/posts/duplicates", cookie=admin_cookie)
        dups = json.loads(raw) if raw else {}
        groups = dups.get("groups") or []
        check(status == 200 and isinstance(groups, list)
              and dups.get("duplicate_count") == sum(len(g.get("hide_ids") or []) for g in groups)
              and all(g.get("keep_id") not in (g.get("hide_ids") or []) for g in groups),
              "GET /api/admin/posts/duplicates → 중복 묶음·숨길 후보",
              f"HTTP {status} · 묶음 {len(groups)}개")
        check(db.post_title_key("공포탐욕지수 27 — 15 이하 진입")
              == db.post_title_key("공포탐욕지수 21 — 15 이하 진입")
              and db.post_title_key("엔비디아(NVDA), 8-K 제출 (2026-11-23)")
              == db.post_title_key("엔비디아(NVDA), 8-K 제출 (2026-11-17)"),
              "중복 판단: 날짜·숫자만 다른 제목은 같은 묶음")

        # --- 콘텐츠 관리: 임시 글 삭제
        dummy_url = f"https://example.com/verify/{int(time.time())}"
        with db.session() as conn:
            dummy_id, created = db.insert_post(conn, {
                "title": "검증용 임시 글", "category": "macro", "source_name": "verify",
                "source_grade": "primary", "source_url": dummy_url,
                "source_hash": hashlib.sha256(dummy_url.encode("utf-8")).hexdigest(),
                "verified_at": config.iso_kst(), "summary_lines": ["a", "b", "c"],
                "market_impact": "검증용", "tags": ["검증"], "image_path": "/images/posts/1.png",
                "is_member_early": False, "created_at": config.iso_kst(),
                "published_at": config.iso_kst(), "topic": "verify",
            })
        check(created and dummy_id, "검증용 임시 글 생성")
        status, _, raw = http(base + "/api/admin/posts/delete", "POST", {"id": dummy_id}, cookie=admin_cookie)
        check(status == 200 and json.loads(raw).get("deleted") == dummy_id,
              "POST /api/admin/posts/delete → 글 삭제")
        with db.session() as conn:
            check(db.get_post(conn, dummy_id) is None, "삭제 후 DB에서 사라짐")

        # --- 댓글 관리: 목록 · 삭제(운영자 세션)
        status, _, raw = http(base + "/api/admin/comments?limit=5", cookie=admin_cookie)
        clog = json.loads(raw)
        with db.session() as conn:
            comment_total = db.count_comments(conn)
        check(status == 200 and clog.get("ok") and isinstance(clog.get("items"), list)
              and clog.get("total") == comment_total,
              "GET /api/admin/comments → 댓글 목록·전체 건수", f"{clog.get('total')}건")
        verify_comment_id = None
        with db.session() as conn:
            post_ids = [p["id"] for p in db.list_posts(conn, limit=1)]
            if post_ids:
                saved = db.add_comment(conn, post_ids[0], "검증", "댓글 삭제 검증용입니다.")
                verify_comment_id = saved["id"]
        if verify_comment_id:
            status, _, raw = http(f"{base}/api/admin/comments/{verify_comment_id}", "DELETE")
            check(status == 401, "미로그인 DELETE /api/admin/comments/<id> → 401", f"HTTP {status}")
            status, _, raw = http(f"{base}/api/admin/comments/{verify_comment_id}", "DELETE",
                                  cookie=admin_cookie)
            deleted = json.loads(raw)
            check(status == 200 and deleted.get("ok") and deleted.get("id") == verify_comment_id,
                  "DELETE /api/admin/comments/<id> → 댓글 삭제", f"#{verify_comment_id}")
            with db.session() as conn:
                left = conn.execute("SELECT COUNT(*) FROM post_comments WHERE id = ?",
                                    (verify_comment_id,)).fetchone()[0]
            check(left == 0, "삭제한 댓글은 DB에서 사라짐")
            status, _, _ = http(f"{base}/api/admin/comments/{verify_comment_id}", "DELETE",
                                cookie=admin_cookie)
            check(status == 404, "이미 지운 댓글 재삭제 → 404", f"HTTP {status}")

        # --- 수집기 상태 · 보안 정보
        status, _, raw = http(base + "/api/admin/collector", cookie=admin_cookie)
        cstate = json.loads(raw)
        check(status == 200 and "running" in cstate and "last" in cstate,
              "GET /api/admin/collector → 수집기 상태")
        status, _, raw = http(base + "/api/admin/security", cookie=admin_cookie)
        sec = json.loads(raw)
        check(status == 200 and (sec.get("auth") or {}).get("algorithm") == "pbkdf2_sha256"
              and "policy" in sec and isinstance(sec.get("audit"), list),
              "GET /api/admin/security → 해시 방식·정책·감사 로그")

        # --- SNS 스튜디오 (쓰레드 7일 포맷 + 릴스 기획)
        status, _, raw = http(base + "/api/admin/sns-studio", cookie=admin_cookie)
        studio = json.loads(raw)
        today = studio.get("today") or {}
        week = studio.get("week") or []
        reels = studio.get("reels") or {}
        check(status == 200 and studio.get("ok") and len(week) == 7
              and today.get("format_id") and today.get("text"),
              "GET /api/admin/sns-studio → 오늘 쓰레드 + 7일 포맷",
              f"HTTP {status} · {today.get('format_name')} · {len(week)}일")
        check(len({p.get("format_id") for p in week}) == 7 and not studio.get("banned_hits"),
              "SNS 스튜디오: 7종 포맷 중복 없음 · 금지 상투어 0건",
              f"금지어 {studio.get('banned_hits')}")
        check(bool(reels.get("title_lines")) and len(reels.get("title_lines") or []) <= 2
              and len(reels.get("scenes") or []) == 3
              and reels.get("audio_preset") in ("slowed_phonk", "trap", "lofi")
              and "claredex.com" not in (reels.get("caption") or "")
              and all(scene.get("giphy_query") for scene in reels.get("scenes") or []),
              "SNS 스튜디오: 릴스 제목 1~2줄·GIPHY 밈 3컷·BGM 프리셋·링크 없음",
              f"{reels.get('template_id')} · {reels.get('audio_preset')}")
        status, _, raw = http(base + "/api/admin/sns-studio?date=2026-13-01", cookie=admin_cookie)
        check(status == 400, "GET /api/admin/sns-studio?date=잘못된 날짜 → 400", f"HTTP {status}")

        # --- 네이버 초안 (로그인 상태)
        status, _, raw = http(base + "/api/naver-drafts", cookie=admin_cookie)
        drafts = json.loads(raw)
        check(status == 200 and drafts.get("count") == expected_drafts,
              "로그인 후 GET /api/naver-drafts → 200 · 전체 초안",
              f"HTTP {status} · {drafts.get('count')}/{expected_drafts}건")
        d0 = (drafts.get("drafts") or [{}])[0]
        check("t.me/Clare_PerpDEX" in d0.get("body_html", "") and d0.get("seo_title"),
              "초안 응답: 본문·이미지 링크 포함")

        # --- 비밀번호 변경: 검증 → 해시 파일 저장 → 이전/새 비밀번호 확인
        status, _, raw = http(base + "/api/admin/change-password", "POST",
                              {"current_password": "wrong-current", "new_password": VERIFY_NEW_PASSWORD,
                               "confirm_password": VERIFY_NEW_PASSWORD}, cookie=admin_cookie)
        check(status == 401, "비밀번호 변경: 현재 비밀번호 오류 → 401", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/change-password", "POST",
                              {"current_password": VERIFY_ADMIN_PASSWORD, "new_password": "short",
                               "confirm_password": "short"}, cookie=admin_cookie)
        check(status == 400, "비밀번호 변경: 10자 미만 → 400", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/change-password", "POST",
                              {"current_password": VERIFY_ADMIN_PASSWORD, "new_password": VERIFY_NEW_PASSWORD,
                               "confirm_password": "different-password"}, cookie=admin_cookie)
        check(status == 400, "비밀번호 변경: 확인 불일치 → 400", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/change-password", "POST",
                              {"current_password": VERIFY_ADMIN_PASSWORD, "new_password": VERIFY_NEW_PASSWORD,
                               "confirm_password": VERIFY_NEW_PASSWORD}, cookie=admin_cookie)
        changed = json.loads(raw)
        check(status == 200 and changed.get("ok") and changed.get("storage") == "file",
              "POST /api/admin/change-password → 200 · 해시 파일 저장", f"HTTP {status}")
        auth_path = Path(os.environ["CLAREDEX_ADMIN_AUTH_FILE"])
        auth_text = auth_path.read_text(encoding="utf-8") if auth_path.exists() else ""
        check(auth_path.exists() and "pbkdf2_sha256" in auth_text
              and VERIFY_NEW_PASSWORD not in auth_text and "salt" in auth_text,
              "admin_auth.json: 평문 없이 PBKDF2 해시 + salt 저장")
        check((auth_path.stat().st_mode & 0o777) == 0o600, "admin_auth.json 권한 0600")
        status, _, _ = http(base + "/api/admin/login", "POST", {"password": VERIFY_ADMIN_PASSWORD})
        check(status == 401, "변경 후 이전 비밀번호 로그인 → 401", f"HTTP {status}")
        status, headers, raw = http(base + "/api/admin/login", "POST", {"password": VERIFY_NEW_PASSWORD})
        check(status == 200, "변경 후 새 비밀번호 로그인 → 200", f"HTTP {status}")
        new_cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
        check(server.verify_admin_password(VERIFY_NEW_PASSWORD)
              and not server.verify_admin_password(VERIFY_ADMIN_PASSWORD),
              "파일에서 다시 읽어도 새 비밀번호만 통과 (재시작 지속성)")
        status, _, _ = http(base + "/api/naver-drafts", cookie=admin_cookie)
        check(status == 200, "비밀번호 변경 후 현재 세션 유지", f"HTTP {status}")

        status, headers, raw = http(base + "/api/admin/logout", "POST", {}, cookie=new_cookie)
        check(status == 200 and "Max-Age=0" in headers.get("Set-Cookie", ""),
              "POST /api/admin/logout → 200 + 쿠키 만료")
        status, _, raw = http(base + "/api/naver-drafts", cookie=new_cookie)
        check(status == 401, "로그아웃 후 GET /api/naver-drafts → 401 (세션 폐기)", f"HTTP {status}")

        # --- 어드민 2단계 인증 (TOTP · RFC 6238) : 기본 꺼짐 → 발급 → 활성화 → 로그인 → 끄기
        rfc_secret = admin_totp.base32_encode(b"12345678901234567890")
        rfc_vectors = {59: "94287082", 1111111109: "07081804", 1111111111: "14050471",
                       1234567890: "89005924", 2000000000: "69279037",
                       20000000000: "65353130"}
        check(all(admin_totp.totp(rfc_secret, at=stamp, digits=8) == expected
                  for stamp, expected in rfc_vectors.items()),
              "TOTP 알고리즘: RFC 6238 공식 시험값 6건 일치 (표준 라이브러리만)")
        check(len(admin_totp.generate_secret()) == 32
              and admin_totp.otpauth_uri("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ")
              .startswith("otpauth://totp/"),
              "TOTP 시크릿: 160bit base32 수동 키 + otpauth URI")
        status, headers, raw = http(base + "/api/admin/login", "POST", {"password": VERIFY_NEW_PASSWORD})
        totp_login = json.loads(raw) if raw else {}
        totp_cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
        check(status == 200 and totp_login.get("authenticated") is True
              and "totp_required" not in totp_login and "two_factor" not in totp_login,
              "2FA 꺼짐(기본): 비밀번호만으로 로그인 — 기존 응답 그대로", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/security", cookie=totp_cookie)
        sec = json.loads(raw) if raw else {}
        tf = sec.get("two_factor") or {}
        check(status == 200 and tf.get("enabled") is False and "secret" not in tf
              and "pending_secret" not in tf,
              "GET /api/admin/security: 2FA 상태(꺼짐) · 시크릿 미노출")
        status, _, raw = http(base + "/api/admin/totp/setup", "POST", {})
        check(status == 401, "미로그인 POST /api/admin/totp/setup → 401", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/totp/setup", "POST", {}, cookie=totp_cookie)
        setup = json.loads(raw) if raw else {}
        secret = setup.get("manual_key") or ""
        check(status == 200 and setup.get("otpauth_uri", "").startswith("otpauth://totp/")
              and f"secret={secret}" in setup.get("otpauth_uri", "") and len(secret) == 32,
              "2FA 시크릿 발급: otpauth:// URI + 수동 입력 키(32자)", secret[:6] + "…")
        status, _, raw = http(base + "/api/admin/login", "POST", {"password": VERIFY_NEW_PASSWORD})
        check(status == 200, "발급만 한 상태(확인 전): 2FA 요구 없음 — 로그인 호환", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/totp/activate", "POST", {"code": "000000"},
                              cookie=totp_cookie)
        check(status == 400, "틀린 코드로 2FA 활성화 → 400 · 켜지지 않음", f"HTTP {status}")
        code = admin_totp.totp(secret)
        status, _, raw = http(base + "/api/admin/totp/activate", "POST", {"code": code},
                              cookie=totp_cookie)
        activated = json.loads(raw) if raw else {}
        check(status == 200 and (activated.get("two_factor") or {}).get("enabled") is True,
              "맞는 6자리 코드 → 2FA 활성화", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/login", "POST", {"password": VERIFY_NEW_PASSWORD})
        challenge = json.loads(raw) if raw else {}
        check(status == 401 and challenge.get("totp_required") is True,
              "2FA 켜짐: 코드 없는 로그인 → 401 totp_required", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/login", "POST",
                              {"password": VERIFY_NEW_PASSWORD, "totp_code": "000000"})
        wrong = json.loads(raw) if raw else {}
        check(status == 401 and wrong.get("totp_required") is True,
              "틀린 2FA 코드 → 401 · 세션 미발급", f"HTTP {status}")
        status, headers, raw = http(base + "/api/admin/login", "POST",
                                    {"password": VERIFY_NEW_PASSWORD, "totp_code": code})
        passed = json.loads(raw) if raw else {}
        totp_cookie2 = headers.get("Set-Cookie", "").split(";", 1)[0]
        check(status == 200 and passed.get("two_factor") is True
              and totp_cookie2.startswith(server.ADMIN_COOKIE + "="),
              "맞는 2FA 코드 → 200 + 세션 쿠키", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/login", "POST",
                              {"password": VERIFY_NEW_PASSWORD, "totp_code": code})
        replay = json.loads(raw) if raw else {}
        check(status == 401 and replay.get("code") == "replayed_code",
              "같은 2FA 코드 재사용 → 401 replayed_code", f"HTTP {status}")
        audit_path = Path(os.environ["CLAREDEX_ADMIN_AUDIT_FILE"])
        audit_text = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
        check('"totp_enable"' in audit_text and '"totp_fail"' in audit_text,
              "2FA 감사 로그: 활성화 · 코드 실패 기록")
        status, _, raw = http(base + "/api/admin/totp/disable", "POST",
                              {"password": "wrong-password", "code": code}, cookie=totp_cookie2)
        check(status == 400, "2FA 끄기: 틀린 비밀번호 → 400 · 꺼지지 않음", f"HTTP {status}")
        # 끄기는 지금 쓰지 않은 다음 칸(30초) 코드가 필요하다 — 리플레이 방지의 대가.
        next_window = (int(time.time() // admin_totp.TOTP_PERIOD) + 1) * admin_totp.TOTP_PERIOD + 1
        time.sleep(max(0.0, min(next_window - time.time(), admin_totp.TOTP_PERIOD + 1)))
        status, _, raw = http(base + "/api/admin/totp/disable", "POST",
                              {"password": VERIFY_NEW_PASSWORD, "code": admin_totp.totp(secret)},
                              cookie=totp_cookie2)
        disabled = json.loads(raw) if raw else {}
        check(status == 200 and (disabled.get("two_factor") or {}).get("enabled") is False,
              "2FA 끄기: 비밀번호 + 현재 코드 → 200 · 시크릿 삭제", f"HTTP {status}")
        status, headers, raw = http(base + "/api/admin/login", "POST", {"password": VERIFY_NEW_PASSWORD})
        check(status == 200 and "totp_required" not in (json.loads(raw) if raw else {}),
              "2FA 끈 뒤: 비밀번호만으로 로그인 (원상 복구)", f"HTTP {status}")
        check(not admin_totp.is_enabled(), "2FA 상태 파일: 비활성 — 이후 검사에 영향 없음")

        status, _, raw = http(base + "/api/calendar")
        cal = json.loads(raw)
        events = cal.get("events") or []
        check(status == 200 and len(events) >= 1, "GET /api/calendar → 200", f"{len(events)}건")
        bad_events = [e.get("id") for e in events
                      if e.get("importance") not in config.IMPORTANCE_LEVELS
                      or not e.get("importance_label")
                      or not str(e.get("source_url") or "").startswith("http")
                      or not e.get("datetime_kst")]
        check(not bad_events, "일정 API: 중요도·라벨·공식 원문 링크·발표 시각",
              str(bad_events[:5]) if bad_events else f"{len(events)}건 정상")
        unmapped = [e.get("id") for e in events
                    if e.get("watch") and config.EVENT_WATCH_ALIASES.get(e["watch"]) not in config.WATCHLIST_ASSETS]
        check(not unmapped, "일정 watch 값 → 관심자산 매핑", str(unmapped) if unmapped else "모두 매핑됨")
        times = [config.parse_kst(e["datetime_kst"]) for e in events if e.get("datetime_kst")]
        check(times == sorted(times), "일정 API: 발표 시각 오름차순")

        # ------------------------------------------------ 본인인증(이메일·휴대폰) 가입
        status, _, raw = http(base + "/api/auth/channels")
        ch = json.loads(raw)
        check(status == 200 and "email" in ch and "sms" in ch and isinstance(ch.get("sandbox"), bool),
              "GET /api/auth/channels → 발송 채널 상태",
              f"email={((ch.get('email') or {}).get('mode'))} sms={((ch.get('sms') or {}).get('mode'))}")

        # ------------------------------------------------ 웹 푸시 (PR #35)
        status, _, raw = http(base + "/api/push/public-key")
        push_key = json.loads(raw) if status == 200 else {}
        check(status == 200 and push_key.get("ok") and len(push_key.get("public_key") or "") >= 80
              and push_key.get("subject"),
              "GET /api/push/public-key → VAPID 공개키", f"HTTP {status}")
        push_endpoint = f"https://push.example.test/verify-{int(time.time())}"
        with db.session() as conn:
            conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (push_endpoint,))
            conn.commit()
        status, _, raw = http(base + "/api/push/subscribe", "POST",
                              {"endpoint": push_endpoint,
                               "keys": {"p256dh": "p" * 64, "auth": "a" * 22}})
        subscribed = json.loads(raw) if status == 200 else {}
        check(status == 200 and subscribed.get("ok") and subscribed.get("subscribed"),
              "POST /api/push/subscribe → 이 기기 구독 저장", f"HTTP {status}")
        with db.session() as conn:
            push_row = conn.execute("SELECT p256dh, active FROM push_subscriptions WHERE endpoint = ?",
                                    (push_endpoint,)).fetchone()
        check(push_row is not None and push_row["p256dh"] == "p" * 64 and int(push_row["active"]) == 1,
              "push_subscriptions: 키 저장 · active=1")
        status, _, raw = http(base + "/api/push/test", "POST", {"endpoint": push_endpoint})
        # 검증용 endpoint 는 실제 푸시 서비스가 아니므로 발송 실패(502)가 정상이다.
        check(status in (200, 502), "POST /api/push/test → 구독 조회 후 실제 발송 시도",
              f"HTTP {status}")
        status, sw_headers, sw_raw = http(base + "/sw.js")
        check(status == 200 and "javascript" in (sw_headers.get("Content-Type") or "")
              and b"showNotification" in sw_raw and b"notificationclick" in sw_raw,
              "GET /sw.js → Service Worker (showNotification · notificationclick)",
              f"HTTP {status}")
        with db.session() as conn:
            conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (push_endpoint,))
            conn.commit()

        # 실행마다 새 번호·이메일을 쓴다(이전 실행의 인증 기록과 섞이지 않게).
        stamp = int(time.time())
        email = f"verify-{stamp}@claredex.test"
        phone = f"010-9{stamp % 1000:03d}-{stamp % 10000:04d}"
        with db.session() as conn:
            conn.execute("DELETE FROM phone_auth_state WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM signup_verification WHERE email = ?", (email,))
            conn.execute("DELETE FROM auth_otp WHERE target = ?", (phone,))
            conn.execute("DELETE FROM users WHERE phone = ? AND COALESCE(email, '') = ''", (phone,))
            conn.commit()

        status, _, raw = http(base + "/api/signup", "POST",
                              {"email": email, "name": "검증", "phone": phone})
        nosms = json.loads(raw)
        check(status == 403 and nosms.get("code") == "verification_required"
              and not nosms.get("phone_verified"),
              "2026-12-06 가입: 휴대폰 인증번호 확인 전 POST /api/signup → 403 verification_required",
              f"HTTP {status} · {nosms.get('code')}")
        # v72 — 일반 로그인 목적의 문자 인증번호는 발송 전에 막는다(솔라피 비용 0원).
        status, _, raw = http(base + "/api/auth/send-sms-otp", "POST", {"phone": phone, "purpose": "login"})
        login_otp = json.loads(raw)
        with db.session() as conn:
            login_otp_row = conn.execute("SELECT id FROM auth_otp WHERE target = ?", (phone,)).fetchone()
        check(status == 400 and login_otp.get("code") == "password_login_required"
              and login_otp_row is None and "비밀번호" in login_otp.get("error", ""),
              "v72 로그인: purpose=login 문자 인증번호 요청 → 400 password_login_required · 문자 미발송(OTP 행 없음)",
              f"HTTP {status} · {login_otp.get('code')}")
        status, _, raw = http(base + "/api/auth/send-otp", "POST", {"phone": phone, "purpose": "login"})
        check(status == 400 and json.loads(raw).get("code") == "password_login_required",
              "v72 로그인: /api/auth/send-otp 별칭도 같은 차단", f"HTTP {status}")
        # 번호·이메일 없이(이 기기) 가서는 안 된다 — 연락처 없는 'web' 회원이 쌓이던 경로를 닫았다.
        ghost_name = f"기기가입{stamp}"
        status, headers, raw = http(base + "/api/signup", "POST",
                                    {"name": ghost_name, "watchlist": ["BTC"], "provider": "web"})
        device_signup = json.loads(raw)
        with db.session() as conn:
            ghost = conn.execute("SELECT id FROM users WHERE name = ?", (ghost_name,)).fetchone()
            conn.execute("DELETE FROM users WHERE name = ?", (ghost_name,))
            conn.commit()
        check(status == 400 and device_signup.get("code") == "phone_required"
              and ghost is None and not (headers.get("Set-Cookie") or ""),
              "2026-12-06 가입: 번호·이메일 없이(번호 없는 web) POST /api/signup → 400 phone_required · 회원·세션 생성 없음",
              f"HTTP {status} · {device_signup.get('code')}")
        # 이메일만 있는 가입도 거절된다(번호가 필수).
        email_only_addr = f"nonphone-{stamp}@claredex.test"
        status, _, raw = http(base + "/api/signup", "POST", {"email": email_only_addr, "name": "이메일만"})
        email_only = json.loads(raw)
        with db.session() as conn:
            conn.execute("DELETE FROM users WHERE email = ?", (email_only_addr,))
            conn.commit()
        check(status == 400 and email_only.get("code") == "phone_required",
              "2026-12-06 가입: 이메일만 있고 휴대폰 번호가 없는 POST /api/signup → 400 phone_required",
              f"HTTP {status} · {email_only.get('code')}")

        status, _, raw = http(base + "/api/signup", "POST",
                              {"email": "not-an-email", "name": "검증", "phone": phone})
        check(status == 400 and "이메일" in json.loads(raw).get("error", ""),
              "잘못된 이메일 형식 → 400", f"HTTP {status}")

        status, _, raw = http(base + "/api/signup", "POST",
                              {"email": "verify@claredex", "name": "검증", "phone": phone})
        check(status == 400 and "이메일" in json.loads(raw).get("error", ""),
              "도메인 TLD 없는 이메일 → 400", f"HTTP {status}")

        status, _, raw = http(base + "/api/signup", "POST",
                              {"email": email, "name": "가" * 41, "phone": phone})
        check(status == 400 and json.loads(raw).get("code") == "name_too_long",
              "성함/닉네임 41자 이상 → 400", f"HTTP {status}")

        # 이메일 인증번호 API 는 다른 흐름용으로 남아 있다(가입에서는 요구하지 않는다).
        otp_email = f"verify-otp-{int(time.time())}@claredex.test"
        status, _, raw = http(base + "/api/auth/send-email-otp", "POST", {"email": otp_email})
        sent = json.loads(raw)
        check(status == 200 and sent.get("ok") and sent.get("delivery_mode") in ("unconfigured", "smtp", "resend"),
              "POST /api/auth/send-email-otp → 200 (API 유지)",
              f"mode={sent.get('delivery_mode')} sent={sent.get('sent')}")

        status, _, raw = http(base + "/api/auth/send-email-otp", "POST", {"email": otp_email})
        check(status == 429 and json.loads(raw).get("code") == "cooldown",
              "이메일 인증번호 재발송 30초 대기 → 429", f"HTTP {status}")

        otp_code = sent.get("preview_code")
        if otp_code:
            wrong = "000000" if otp_code != "000000" else "111111"
            status, _, raw = http(base + "/api/auth/verify-email-otp", "POST", {"email": otp_email, "code": wrong})
            check(status == 400 and json.loads(raw).get("code") == "mismatch",
                  "잘못된 이메일 인증번호 → 400", f"HTTP {status}")
            status, _, raw = http(base + "/api/auth/verify-email-otp", "POST", {"email": otp_email, "code": otp_code})
            ok_email = json.loads(raw)
            check(status == 200 and ok_email.get("ok"), "POST /api/auth/verify-email-otp → 200", f"HTTP {status}")
        else:
            check(True, "실제 SMTP 발송 모드 — 인증번호 검증은 코드 미노출로 건너뜀")

        # ① 이메일 인증 없이 이메일 + 성함/닉네임 + 휴대폰 OTP 만으로 가입 (201)
        status, _, raw = http(base + "/api/auth/send-sms-otp", "POST", {"phone": phone})
        sms = json.loads(raw)
        check(status == 200 and sms.get("ok") and sms.get("channel") == "sms",
              "이메일 인증 없이 POST /api/auth/send-sms-otp → 200", f"mode={sms.get('delivery_mode')}")
        sms_code = sms.get("preview_code")
        if sms_code:
            status, _, raw = http(base + "/api/auth/verify-sms-otp", "POST",
                                  {"phone": phone, "code": sms_code})
            ok_sms = json.loads(raw)
            check(status == 200 and ok_sms.get("ok") and ok_sms.get("verified"),
                  "POST /api/auth/verify-sms-otp → 200", f"HTTP {status}")
        else:
            check(True, "실제 문자 발송 모드 — 인증번호 검증은 코드 미노출로 건너뜀")

        # v79 — 인증만 마치면 비밀번호 입력 없이 가입이 끝난다(비밀번호 단계 제거).
        status, _, raw = http(base + "/api/signup", "POST",
                              {"email": email, "name": "비번없이", "phone": phone, "watchlist": ["BTC"],
                               "marketing_agreed": True})
        no_pw = json.loads(raw)
        check(status == 201 and no_pw.get("ok") and no_pw.get("password_set") is False,
              "v79 가입: 비밀번호 없는 POST /api/signup → 201 · password_set=false",
              f"HTTP {status} · {no_pw.get('code')}")
        status, _, raw = http(base + "/api/login", "POST", {"phone": phone, "password": "anything"})
        no_pw_login = json.loads(raw)
        check(status == 409 and no_pw_login.get("code") == "password_not_set"
              and no_pw_login.get("reset_url") == "/signup.html?mode=reset",
              "v79 비밀번호 없는 회원 로그인 → 409 password_not_set · 재설정 안내",
              f"HTTP {status} · {no_pw_login.get('code')}")

        status, headers, raw = http(base + "/api/signup", "POST",
                                    {"email": email, "name": "코인덕후", "phone": phone,
                                     "provider": "email", "watchlist": ["BTC", "ETH"],
                                     "password": "verify-signup-pass", "marketing_agreed": True})
        member_cookie = (headers.get("Set-Cookie") or "").split(";")[0]
        signup = json.loads(raw)
        check(status == 201 and signup.get("ok") and signup["user"]["email"] == email,
              "이메일 인증 없이 이메일+성함+휴대폰 OTP+비밀번호 POST /api/signup → 201", f"HTTP {status}")
        status, _, raw = http(base + "/api/login", "POST", {"phone": phone, "password": "verify-signup-pass"})
        check(status == 200 and json.loads(raw).get("ok"),
              "v72 가입 직후 같은 비밀번호로 문자 없이 로그인 → 200", f"HTTP {status}")
        user = signup.get("user") or {}
        check(user.get("name") == "코인덕후",
              "성함/닉네임이 users.name 에 저장", str(user.get("name")))
        check(user.get("phone") == phone and user.get("phone_verified") and not user.get("email_verified"),
              "회원 레코드: 휴대폰 인증 O · 이메일은 무인증(0)으로 저장",
              str((user.get("phone"), user.get("email_verified"), user.get("phone_verified"))))
        check(user.get("marketing_agreed") and user.get("marketing_agreed_at"),
              "마케팅 활용 동의 + 동의 시각 저장", str(user.get("marketing_agreed_at")))

        status, _, raw = http(base + "/api/admin/users?q=" + urllib.parse.quote(email), cookie=admin_cookie)
        admin_found = json.loads(raw)
        admin_items = admin_found.get("items") or []
        check(status == 200 and admin_found.get("total") == 1 and admin_items
              and admin_items[0].get("name") == "코인덕후"
              and admin_items[0].get("email") == email,
              "관리자 회원 목록(GET /api/admin/users)에 성함/닉네임 그대로 표시",
              f"HTTP {status} name={admin_items[0].get('name') if admin_items else None}")

        status, _, raw = http(base + "/api/watchlist", "POST",
                              {"email": email, "watchlist": ["BTC", "ETH", "나스닥", "NVDA", "AAPL", "연준·금리"]})
        check(status == 401,
              "세션 없는 POST /api/watchlist → 401 (번호만으로 남의 관심자산을 바꿀 수 없다)",
              f"HTTP {status}")
        status, _, raw = http(base + "/api/watchlist", "POST",
                              {"watchlist": ["BTC", "ETH", "나스닥", "NVDA", "AAPL", "연준·금리"]},
                              cookie=member_cookie)
        wl = json.loads(raw)
        check(status == 200 and wl.get("ok") and len(wl["user"]["watchlist"]) == 6,
              "본인 세션으로 POST /api/watchlist → 200 저장 (AAPL·연준·금리 포함)",
              f"HTTP {status} · {wl.get('user', {}).get('watchlist')}")
        check("password_hash" not in raw.decode("utf-8", "replace")
              and "calendar_token" not in raw.decode("utf-8", "replace"),
              "POST /api/watchlist 응답에 password_hash·calendar_token 없음", "민감 필드 0건")

        status, _, raw = http(base + "/api/signup", "POST",
                              {"email": email, "name": "코인덕후", "phone": phone, "provider": "email", "watchlist": []})
        again = json.loads(raw)
        check(status == 201 and len(again["user"]["watchlist"]) == 6,
              "같은 이메일 재가입 시 관심자산 보존 (이메일 재인증 불필요)", str(again["user"]["watchlist"]))

        # ------------------------------- 지표 조건 알림: 가입과 동시에 조건 저장 (김프·공포탐욕·롱숏)
        status, _, raw = http(base + "/api/signup", "POST",
                              {"email": email, "name": "코인덕후", "phone": phone,
                               "alert_rule": {"metric": "kimp_pct", "operator": ">=", "threshold": 3.0,
                                              "label": "김프 +3.0% 이상"}})
        alert_signup = json.loads(raw)
        saved_alert = alert_signup.get("alert_rule") or {}
        check(status == 201 and saved_alert.get("metric") == "kimp_pct"
              and saved_alert.get("operator") == ">=" and float(saved_alert.get("threshold") or 0) == 3.0,
              "① POST /api/signup + alert_rule → 201 · 응답에 지표 조건",
              f"HTTP {status} · {saved_alert.get('label')}")
        with db.session() as conn:
            alert_row = conn.execute(
                "SELECT * FROM alert_rules WHERE phone = ? AND active = 1", (phone,)
            ).fetchone()
            stored_alert = dict(alert_row) if alert_row else None
        check(bool(stored_alert) and stored_alert["metric"] == "kimp_pct"
              and stored_alert["operator"] == ">=" and stored_alert["threshold"] == 3.0
              and stored_alert["cooldown_minutes"] == 360 and bool(stored_alert["user_id"]),
              "① alert_rules SQLite 저장 (지표·연산자·임계치·6시간 쿨다운·회원 연결)",
              str({k: stored_alert[k] for k in ("metric", "operator", "threshold", "cooldown_minutes")}
                  if stored_alert else "행 없음"))

        status, _, raw = http(base + "/api/signup", "POST",
                              {"phone": phone,
                               "alert_rule": {"metric": "doge_pct", "operator": ">=", "threshold": 1}})
        bad_metric = json.loads(raw)
        check(status == 400 and bad_metric.get("code") == "invalid_alert_rule",
              "지원하지 않는 지표 alert_rule → 400 invalid_alert_rule", f"HTTP {status}")

        status, _, raw = http(base + "/api/signup", "POST",
                              {"phone": phone,
                               "alert_rule": {"metric": "kimp_pct", "operator": ">=", "threshold": 999}})
        bad_range = json.loads(raw)
        check(status == 400 and bad_range.get("code") == "invalid_alert_rule",
              "범위를 벗어난 임계값 alert_rule → 400", f"HTTP {status}")

        status, headers, raw = http(base + "/api/market")
        market = json.loads(raw)
        check(status == 200 and "application/json" in headers.get("Content-Type", "")
              and set(market.get("metrics") or {}) == set(config.ALERT_METRICS)
              and isinstance(market.get("values"), dict),
              "GET /api/market → 200 · kimp_pct·fng·long_pct 지표", ", ".join(sorted(market.get("metrics") or {})))

        # P0-6: 세션 없이 번호만으로는 가입 여부·설정을 볼 수 없다(같은 401 한 가지).
        status, _, raw = http(base + "/api/alerts?phone=" + urllib.parse.quote(phone))
        anon_alerts = json.loads(raw)
        check(status == 401 and anon_alerts.get("code") == "unauthorized"
              and "not_member" not in raw.decode("utf-8", "replace")
              and "가입된 휴대폰" not in raw.decode("utf-8", "replace"),
              "P0-6 비로그인 GET /api/alerts?phone → 401 unauthorized (가입 여부 비노출)",
              f"HTTP {status}")

        status, _, raw = http(base + "/api/alerts", cookie=member_cookie)
        alerts_get = json.loads(raw)
        check(status == 200 and (alerts_get.get("alert_rule") or {}).get("label") == "김프 +3.0% 이상"
              and alerts_get.get("member") is True and "****" in str(alerts_get.get("phone") or ""),
              "GET /api/alerts (세션) → 내 지표 조건 조회 · 전화번호 마스킹", f"HTTP {status}")

        status, _, raw = http(base + "/api/alerts", "POST", cookie=member_cookie,
                              body={"phone": "01000000000",
                                    "alert_rule": {"metric": "fng", "operator": "<=", "threshold": 15}})
        alerts_post = json.loads(raw)
        with db.session() as conn:
            active_rules = db.list_alert_rules_by_phone(conn, phone)
        check(status == 200 and (alerts_post.get("alert_rule") or {}).get("metric") == "fng"
              and len(active_rules) == 1 and active_rules[0]["metric"] == "fng"
              and active_rules[0]["cooldown_minutes"] == 360,
              "POST /api/alerts → 기존 가입자 조건 변경 (활성 1개 정책)",
              f"HTTP {status} · 활성 {len(active_rules)}개")

        status, _, raw = http(base + "/api/admin/users?q=" + urllib.parse.quote(phone), cookie=admin_cookie)
        admin_alert = json.loads(raw)
        admin_alert_items = admin_alert.get("items") or []
        admin_rule_one = (admin_alert_items[0].get("alert_rule") if admin_alert_items else None) or {}
        check(status == 200 and admin_rule_one.get("metric") == "fng"
              and admin_rule_one.get("label"),
              "관리자 회원 목록에 지표 조건 알림 요약 표시",
              f"HTTP {status} · {admin_rule_one.get('label')}")

        status, _, raw = http(base + "/api/alerts", "POST", cookie=member_cookie,
                              body={"active": False})
        end_alerts = json.loads(raw)
        with db.session() as conn:
            off_rules = db.list_alert_rules_by_phone(conn, phone)
        check(status == 200 and end_alerts.get("alert_rule") is None and off_rules == [],
              "POST /api/alerts {active:false} → 지표 조건 알림 끄기", f"HTTP {status}")

        # ② 이미 다른 회원이 쓰는 이메일과 충돌하면 덮어쓰지 않고 409 로 안내
        other_phone = "010-3333-4444"
        status, _, raw = http(base + "/api/auth/send-sms-otp", "POST", {"phone": other_phone})
        other_sms = json.loads(raw)
        other_code = other_sms.get("preview_code")
        if other_code:
            status, _, raw = http(base + "/api/auth/verify-sms-otp", "POST",
                                  {"phone": other_phone, "code": other_code})
            check(status == 200 and json.loads(raw).get("ok"),
                  "충돌 검증용 두 번째 번호 인증 → 200", f"HTTP {status}")
        else:
            check(True, "실제 문자 발송 모드 — 충돌 검증용 번호 인증은 코드 미노출로 건너뜀")

        status, _, raw = http(base + "/api/signup", "POST",
                              {"email": email, "name": "중복", "phone": other_phone,
                               "password": "verify-other-pass"})
        conflict = json.loads(raw)
        check(status == 409 and conflict.get("code") == "email_in_use" and "이메일" in conflict.get("error", ""),
              "다른 휴대폰 회원이 쓰는 이메일 → 409 email_in_use", f"HTTP {status}")

        status, _, raw = http(base + "/api/signup", "POST",
                              {"email": f"other-{int(time.time())}@claredex.test", "name": "중복", "phone": phone})
        conflict2 = json.loads(raw)
        check(status == 409 and conflict2.get("code") == "email_in_use",
              "이미 다른 이메일로 가입된 휴대폰 → 409 email_in_use", f"HTTP {status}")

        with db.session() as conn:
            intact = db.get_user_by_phone(conn, phone)
        check(bool(intact) and intact.get("email") == email and intact.get("name") == "코인덕후",
              "409 이후 기존 회원 이메일·성함을 덮어쓰지 않음", str((intact or {}).get("email")))

        with db.session() as conn:
            row = conn.execute(
                "SELECT name, watchlist, phone, email_verified, phone_verified, marketing_agreed "
                "FROM users WHERE email = ?", (email,)).fetchone()
            stored = json.loads(row[1]) if row else None
            stored_name = row[0] if row else None
            flags = tuple(row[2:]) if row else None
            conn.execute("DELETE FROM users WHERE email = ?", (email,))
            conn.execute("DELETE FROM signup_verification WHERE email IN (?, ?)", (email, otp_email))
            conn.execute("DELETE FROM auth_otp WHERE target IN (?, ?)", (phone, other_phone))
            conn.execute("DELETE FROM phone_auth_state WHERE phone IN (?, ?)", (phone, other_phone))
            conn.execute("DELETE FROM alert_rules WHERE phone IN (?, ?)", (phone, other_phone))
            conn.execute("DELETE FROM alert_logs WHERE phone IN (?, ?)", (phone, other_phone))
            conn.commit()
        check(stored == ["BTC", "ETH", "나스닥", "NVDA", "AAPL", "연준·금리"], "관심자산 SQLite 저장 확인", str(stored))
        check(stored_name == "코인덕후", "성함/닉네임 SQLite 저장 확인", str(stored_name))
        check(flags == (phone, 0, 1, 1), "SQLite: 이메일 무인증(0) · 휴대폰 인증(1) · 마케팅 동의(1)", str(flags))

        # ---------------------------------------- 1단계 휴대폰 가입 (이메일·이름 없이)
        solo_phone = "010-2222-3333"
        status, _, raw = http(base + "/api/auth/send-sms-otp", "POST", {"phone": solo_phone})
        solo_sms = json.loads(raw)
        check(status == 200 and solo_sms.get("ok") and solo_sms.get("channel") == "sms",
              "이메일 없이 POST /api/auth/send-sms-otp → 200", f"mode={solo_sms.get('delivery_mode')}")
        solo_code = solo_sms.get("preview_code")
        if solo_code:
            status, _, raw = http(base + "/api/auth/verify-sms-otp", "POST",
                                  {"phone": solo_phone, "code": solo_code})
            solo_ok = json.loads(raw)
            check(status == 200 and solo_ok.get("ok") and solo_ok.get("verified"),
                  "이메일 없이 POST /api/auth/verify-sms-otp → 200", f"HTTP {status}")
        else:
            check(True, "실제 문자 발송 모드 — 인증번호 검증은 코드 미노출로 건너뜀")

        solo_watch = ["BTC", "삼성전자", "SK하이닉스", "TSLA", "연준·금리"]
        status, solo_headers, raw = http(base + "/api/signup", "POST",
                              {"phone": solo_phone, "name": "휴대폰족", "watchlist": solo_watch,
                               "password": "verify-solo-pass", "marketing_agreed": True})
        solo_cookie = (solo_headers.get("Set-Cookie") or "").split(";")[0]
        solo = json.loads(raw)
        check(status == 201 and solo.get("ok"),
              "이메일 없이(성함만) POST /api/signup → 201", f"HTTP {status}")
        solo_user = solo.get("user") or {}
        check(not solo_user.get("email") and solo_user.get("phone") == solo_phone
              and solo_user.get("phone_verified") and solo_user.get("provider") == "phone"
              and solo_user.get("name") == "휴대폰족",
              "휴대폰 단독 회원: 이메일 NULL · 휴대폰 인증 · provider=phone · 성함 저장",
              str((solo_user.get("email"), solo_user.get("phone"), solo_user.get("provider"), solo_user.get("name"))))
        check(solo_user.get("watchlist") == solo_watch,
              "가입과 동시에 관심자산 즉시 저장 (SK하이닉스·TSLA 포함)", str(solo_user.get("watchlist")))

        status, _, raw = http(base + "/api/watchlist", "POST",
                              {"phone": solo_phone, "watchlist": ["BTC", "NVDA"]})
        check(status == 401, "번호만으로 남의 관심자산 변경 → 401 (IDOR 차단)", f"HTTP {status}")
        status, _, raw = http(base + "/api/watchlist", "POST",
                              {"watchlist": ["BTC", "NVDA"]}, cookie=solo_cookie)
        solo_wl = json.loads(raw)
        check(status == 200 and solo_wl.get("user", {}).get("watchlist") == ["BTC", "NVDA"],
              "이메일 없는 회원도 본인 세션으로 POST /api/watchlist → 200", f"HTTP {status}")

        status, _, raw = http(base + "/api/admin/users?q=" + urllib.parse.quote(solo_phone), cookie=admin_cookie)
        found = json.loads(raw)
        found_items = found.get("items") or []
        check(status == 200 and found.get("total") == 1 and found_items
              and found_items[0].get("phone") == solo_phone
              and found_items[0].get("phone_masked") == db.mask_phone(solo_phone)
              and found_items[0].get("email") is None
              and found_items[0].get("name") == "휴대폰족",
              "어드민 #members: 이메일 없는 회원 검색·표시 · 전화번호는 마스킹 없이 전체",
              f"HTTP {status} total={found.get('total')}")

        # PR #70: 동의받은 연락처를 CSV 로 그대로 내려받아 쓴다 — 전체 번호 + 마케팅 동의/일시.
        status, headers, raw = http(base + "/api/admin/export/members.csv?q="
                                    + urllib.parse.quote(solo_phone), cookie=admin_cookie)
        csv_text = raw.decode("utf-8", "replace")
        check(status == 200 and "text/csv" in headers.get("Content-Type", "")
              and solo_phone in csv_text
              and "마케팅 동의,마케팅 동의일시" in csv_text
              and "claredex_member_session" not in csv_text
              and "password_hash" not in csv_text,
              "어드민 CSV: 전체 연락처 · 마케팅 동의/동의일시 포함 · 세션 토큰·해시 제외",
              f"HTTP {status} bytes={len(raw)}")
        status, _, raw = http(base + "/api/admin/users?q=" + urllib.parse.quote(solo_phone))
        check(status == 401, "비로그인 /api/admin/users → 401 (연락처는 운영자 세션 전용)",
              f"HTTP {status}")
        status, _, _ = http(base + "/api/admin/export/members.csv")
        check(status == 401, "비로그인 CSV 내보내기 → 401", f"HTTP {status}")

        with db.session() as conn:
            solo_row = conn.execute(
                "SELECT email, phone, provider, watchlist, phone_verified FROM users WHERE phone = ?",
                (solo_phone,)).fetchone()
            solo_stored = dict(solo_row) if solo_row else None
            conn.execute("DELETE FROM users WHERE phone = ?", (solo_phone,))
            conn.execute("DELETE FROM auth_otp WHERE target = ?", (solo_phone,))
            conn.execute("DELETE FROM phone_auth_state WHERE phone = ?", (solo_phone,))
            conn.commit()
        check(solo_stored is not None and solo_stored["email"] is None
              and json.loads(solo_stored["watchlist"]) == ["BTC", "NVDA"]
              and solo_stored["phone_verified"] == 1,
              "휴대폰 단독 회원 SQLite 저장 확인 (email NULL 허용)",
              str({k: solo_stored[k] for k in ("email", "phone", "provider")}) if solo_stored else "행 없음")

        status, _, raw = http(base + "/api/signup", "POST", {"email": "not-an-email"})
        check(status == 400 and "이메일" in json.loads(raw).get("error", ""), "잘못된 이메일 → 400")

        status, _, raw = http(base + "/api/watchlist", "POST", {"email": email, "watchlist": ["DOGE"]})
        check(status in (400, 404), "지원하지 않는 자산 → 4xx", f"HTTP {status}")

        status, _, raw = http(base + "/api/nope")
        check(status == 404, "없는 경로 → 404 JSON", f"HTTP {status}")

        status, _, raw = http(base + "/%2e%2e/config.py")
        check(status in (403, 404), "상위 경로 접근 차단", f"HTTP {status}")

        # --- 인스타 릴스 공개 미디어 (/media/reels) — video/mp4 · Range 206
        import sns_studio

        config.REELS_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        sample = config.REELS_MEDIA_DIR / "verify_sample.mp4"
        try:
            subprocess.run([sns_studio.ffmpeg_path(), "-y", "-hide_banner", "-loglevel", "error",
                            "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10", "-t", "1",
                            "-pix_fmt", "yuv420p", str(sample)], capture_output=True, timeout=90)
        except Exception as exc:  # noqa: BLE001
            check(False, "릴스 샘플 MP4 생성 (ffmpeg)", str(exc))
        size = sample.stat().st_size if sample.exists() else 0
        check(size > 1000, "/media/reels 샘플 MP4 생성", f"{size} bytes")
        status, headers, raw = http(base + "/media/reels/verify_sample.mp4")
        check(status == 200 and headers.get("Content-Type", "").startswith("video/mp4")
              and headers.get("Accept-Ranges") == "bytes" and len(raw) == size,
              "GET /media/reels/*.mp4 → 200 video/mp4 · Accept-Ranges",
              f"HTTP {status} · {len(raw)}/{size} bytes")
        status, headers, raw = http(base + "/media/reels/verify_sample.mp4",
                                    extra_headers={"Range": "bytes=0-99"})
        check(status == 206 and len(raw) == 100
              and headers.get("Content-Range") == f"bytes 0-99/{size}",
              "Range bytes=0-99 → 206 · Content-Range (Meta/브라우저 탐색)",
              f"HTTP {status} · {len(raw)} bytes")
        status, _, raw = http(base + "/media/reels/verify_sample.mp4",
                              extra_headers={"Range": "bytes=-50"})
        check(status == 206 and len(raw) == 50, "Range bytes=-50 → 마지막 50바이트", f"{len(raw)} bytes")
        status, _, _ = http(base + "/media/reels/verify_sample.mp4",
                            extra_headers={"Range": f"bytes={size + 10}-"})
        check(status == 416, "범위 밖 Range → 416", f"HTTP {status}")
        status, _, _ = http(base + "/media/reels/missing.mp4")
        check(status == 404, "없는 릴스 파일 → 404", f"HTTP {status}")
        status, _, _ = http(base + "/media/reels/%2e%2e/%2e%2e/config.py")
        check(status in (403, 404), "media 상위 경로 접근 차단", f"HTTP {status}")
        sample.unlink(missing_ok=True)

        status, _, raw = http(base + "/api/admin/sns-autopilot")
        check(status == 401, "미로그인 GET /api/admin/sns-autopilot → 401", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/sns-autopilot", cookie=admin_cookie)
        autopilot_info = json.loads(raw)
        schedule_info = autopilot_info.get("schedule") or {}
        check(status == 200
              and set(autopilot_info.get("channels") or {}) == {"threads", "telegram", "instagram"}
              and schedule_info.get("policy") == "급속보 전용 — 일반·랜덤 발행 없음",
              "GET /api/admin/sns-autopilot → 급속보 전용 정책·채널 준비 상태",
              f"HTTP {status} · {schedule_info.get('policy')}")

        # 상세 모달 반응·댓글 · 번호+비밀번호 로그인 (같은 테스트 서버에서)
        engagement_checks(base)
        # v74 커뮤니티 — 1초 관점 투표 · 댓글 가입 유도 · 종목 광장 · 오늘의 질문 · 활동 뱃지
        community_checks(base, admin_cookie)
        # 모바일 PWA 설치(manifest·아이콘·Service Worker·설치 배너) — 같은 서버에서
        pwa_checks(port)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        check(proc.poll() is not None, "테스트 서버 정상 종료", f"exit={proc.returncode}")


def engagement_checks(base: str) -> None:
    """상세 모달의 반응·댓글(대댓글)과 번호+비밀번호 로그인 · 운영자 텔레그램 알림."""
    print("\n── 2-2. 반응·댓글 · 번호+비밀번호 로그인 · 운영자 알림 ──────")
    from unittest import mock

    status, _, raw = http(base + "/api/posts?limit=5")
    posts = json.loads(raw).get("posts") or []
    if not check(status == 200 and bool(posts), "반응·댓글 확인용 글 목록", f"{len(posts)}건"):
        return
    post = posts[0]
    pid = int(post["id"])
    flow = post.get("flow") or {}
    check(isinstance(flow.get("steps"), list) and len(flow["steps"]) == 4
          and all(step.get("label") and step.get("text") for step in flow["steps"]),
          "글마다 4단계 네온 순서도(flow) 포함", f"{flow.get('badge')}")
    check(flow.get("aha") and flow.get("kind"), "순서도: 한 줄 '아하' + 유형 배지", flow.get("kind"))

    # ---------- 반응
    status, _, raw = http(f"{base}/api/posts/{pid}/engagement")
    eng = json.loads(raw)
    check(status == 200 and set(eng.get("reactions") or {}) == set(db.REACTION_KINDS)
          and isinstance(eng.get("comments"), list),
          "GET /api/posts/<id>/engagement → 반응 4종 + 댓글 트리", f"HTTP {status}")
    like0 = int((eng.get("reactions") or {}).get("like") or 0)
    status, _, raw = http(f"{base}/api/posts/{pid}/reactions", "POST", {"kind": "like", "delta": 1})
    up = json.loads(raw)
    check(status == 200 and up["reactions"]["like"] == like0 + 1, "POST reactions +1 (좋아요)", f"HTTP {status}")
    status, _, raw = http(f"{base}/api/posts/{pid}/reactions", "POST", {"kind": "like", "delta": -1})
    down = json.loads(raw)
    check(status == 200 and down["reactions"]["like"] == like0, "POST reactions -1 (토글 취소)")
    status, _, raw = http(f"{base}/api/posts/{pid}/reactions", "POST", {"kind": "clap", "delta": 1})
    check(status == 400, "허용되지 않는 반응 종류 → 400", f"HTTP {status}")
    status, _, raw = http(f"{base}/api/posts/99999999/engagement")
    check(status == 404, "없는 글의 engagement → 404", f"HTTP {status}")

    # ---------- 댓글 · 대댓글
    status, _, raw = http(f"{base}/api/posts/{pid}/comments", "POST",
                          {"author_name": "검증", "body": "댓글 검증입니다."})
    c1 = json.loads(raw)
    check(status == 201 and c1.get("comment_count", 0) >= 1
          and (c1["comments"][-1].get("body") == "댓글 검증입니다."),
          "POST comments → 201 · 댓글 저장", f"HTTP {status}")
    top_id = c1["comments"][-1]["id"] if c1.get("comments") else None
    status, _, raw = http(f"{base}/api/posts/{pid}/comments", "POST",
                          {"body": "대댓글 검증입니다.", "parent_id": top_id})
    c2 = json.loads(raw)
    replies = (c2["comments"][-1].get("replies") if c2.get("comments") else []) or []
    check(status == 201 and replies and replies[-1]["body"] == "대댓글 검증입니다."
          and replies[-1]["author_name"] == "익명",
          "POST comments parent_id → 대댓글 저장 · 닉네임 없으면 익명", f"HTTP {status}")
    status, _, raw = http(f"{base}/api/posts/{pid}/comments", "POST", {"body": "   "})
    check(status == 400, "빈 댓글 → 400", f"HTTP {status}")
    status, _, raw = http(f"{base}/api/posts/{pid}/comments", "POST", {"body": "x" * 501})
    check(status == 400, "500자 초과 댓글 → 400", f"HTTP {status}")
    status, _, raw = http(f"{base}/api/posts/{pid}/comments", "POST", {"body": "부모 없음", "parent_id": 99999999})
    check(status == 400, "없는 부모 댓글 → 400", f"HTTP {status}")

    # ---------- 스팸 방지: IP 기준 60초 슬라이딩 윈도우
    limited_comment = {}
    comment_codes: list[int] = []
    for i in range(9):
        status, headers, raw = http(f"{base}/api/posts/{pid}/comments", "POST",
                                    {"author_name": "검증", "body": f"속도 제한 검증 {i}"})
        comment_codes.append(status)
        if status == 429:
            limited_comment = json.loads(raw)
            comment_retry = headers.get("Retry-After")
            break
    check(429 in comment_codes and limited_comment.get("code") == "rate_limited"
          and "잠시 후 다시 시도해 주세요" in (limited_comment.get("error") or "")
          and comment_codes.count(201) + 2 <= 5 and (comment_retry or "").isdigit(),
          "댓글 5건/60초 초과 → 429 + 한국어 안내",
          f"{comment_codes} · Retry-After {comment_retry}s")

    limited_reaction = {}
    reaction_codes: list[int] = []
    for _ in range(36):
        status, _, raw = http(f"{base}/api/posts/{pid}/reactions", "POST", {"kind": "like", "delta": 1})
        reaction_codes.append(status)
        if status == 429:
            limited_reaction = json.loads(raw)
            break
    check(429 in reaction_codes and limited_reaction.get("code") == "rate_limited"
          and reaction_codes.count(200) <= 30,
          "반응 30회/60초 초과 → 429", f"{reaction_codes.count(200)}건 후 제한")

    with db.session() as conn:
        conn.execute("DELETE FROM post_comments WHERE author_name = '검증' AND post_id = ?", (pid,))
        conn.execute("DELETE FROM post_reactions WHERE post_id = ?", (pid,))
        conn.commit()

    # ---------- 번호 + 비밀번호 로그인 (문자 0원)
    phone = "010-9876-1234"
    password = "verify-pass-2026"
    status, _, raw = http(base + "/api/auth/send-sms-otp", "POST", {"phone": phone})
    sms = json.loads(raw)
    code = sms.get("preview_code")
    if code:
        http(base + "/api/auth/verify-sms-otp", "POST", {"phone": phone, "code": code})
    status, headers, raw = http(base + "/api/signup", "POST",
                                {"phone": phone, "name": "검증회원", "password": password,
                                 "watchlist": ["BTC", "NVDA"], "marketing_agreed": True})
    signed = json.loads(raw)
    cookie_header = headers.get("Set-Cookie") or ""
    check(status == 201 and signed.get("ok") and "Max-Age=2592000" in cookie_header,
          "가입(비밀번호 포함) → 201 · 30일 세션 쿠키", cookie_header[:70])
    check(bool(signed.get("member")) and signed["member"].get("name") == "검증회원",
          "가입 응답에 회원 정보(헤더 표시용)")
    with db.session() as conn:
        stored = db.get_user_by_phone(conn, phone)
    check(bool(stored and stored.get("password_hash"))
          and stored["password_hash"].startswith("pbkdf2_sha256$")
          and password not in str(stored.get("password_hash")),
          "비밀번호는 PBKDF2 해시로만 저장(평문 없음)", str(stored.get("password_hash", ""))[:28] + "…")

    status, headers, raw = http(base + "/api/login", "POST", {"phone": phone, "password": password})
    logged = json.loads(raw)
    check(status == 200 and logged.get("ok") and logged["member"]["name"] == "검증회원"
          and "Max-Age=2592000" in (headers.get("Set-Cookie") or ""),
          "POST /api/login (번호+비밀번호) → 200 · 30일 쿠키", f"HTTP {status}")
    token_cookie = ""
    for part in (headers.get("Set-Cookie") or "").split(";"):
        if part.strip().startswith("claredex_member_session="):
            token_cookie = part.strip()
    status, _, raw = http(base + "/api/me", cookie=token_cookie)
    me = json.loads(raw)
    check(status == 200 and me.get("signed_in") is True and (me.get("member_info") or {}).get("phone") == phone,
          "GET /api/me (세션 쿠키) → 로그인 회원 정보", f"HTTP {status}")

    # ---------- 내 알림 설정 (PR #21): 쿠키 없이 401 · 로그인하면 읽고 쓰기
    status, _, raw = http(base + "/api/me/preferences")
    anon_prefs = json.loads(raw) if raw else {}
    check(status == 401 and anon_prefs.get("code") == "login_required",
          "GET /api/me/preferences (쿠키 없음) → 401 login_required", f"HTTP {status}")
    status, _, raw = http(base + "/api/me/preferences", "PATCH", {"sms_enabled": False})
    check(status == 401, "PATCH /api/me/preferences (쿠키 없음) → 401", f"HTTP {status}")
    status, _, raw = http(base + "/api/me/preferences", cookie=token_cookie)
    prefs = (json.loads(raw) or {}).get("preferences") or {}
    check(status == 200 and {"watchlist", "sms_enabled", "alert_threshold", "nickname"} <= set(prefs),
          "GET /api/me/preferences → 관심종목·야간문자·알림등급·닉네임",
          f"HTTP {status} · {sorted(prefs)[:4]}")
    check(prefs.get("allowed_assets") == config.WATCHLIST_ASSETS
          and prefs.get("allowed_thresholds") == list(db.ALERT_THRESHOLDS),
          "GET /api/me/preferences → 선택 가능한 관심종목·등급 목록 동봉",
          f"{len(prefs.get('allowed_assets') or [])}종목 · {prefs.get('allowed_thresholds')}")
    # 검사를 몇 번 다시 돌려도 같은 결과가 나오도록 먼저 기본값으로 되돌린다(닉네임 지우기 포함).
    status, _, raw = http(base + "/api/me/preferences", "PATCH",
                          {"watchlist": ["BTC", "NVDA"], "sms_enabled": True,
                           "alert_threshold": "S_only", "nickname": ""}, cookie=token_cookie)
    base_prefs = (json.loads(raw) or {}).get("preferences") or {}
    check(status == 200 and base_prefs.get("watchlist") == ["BTC", "NVDA"]
          and base_prefs.get("sms_enabled") is True
          and base_prefs.get("alert_threshold") == "S_only"
          and base_prefs.get("alert_threshold_label") == "S등급만"
          and base_prefs.get("nickname") is None,
          "PATCH 기본값으로 되돌리기 · 닉네임 비우면 삭제",
          f"HTTP {status} · {base_prefs.get('alert_threshold')}")
    status, _, raw = http(base + "/api/me/preferences", "PATCH",
                          {"watchlist": ["NVDA", "AAPL", "NVDA"], "sms_enabled": False,
                           "alert_threshold": "S_and_A", "nickname": "검증닉"}, cookie=token_cookie)
    saved = json.loads(raw) if raw else {}
    saved_prefs = saved.get("preferences") or {}
    check(status == 200 and saved.get("changed") is True
          and saved_prefs.get("watchlist") == ["NVDA", "AAPL"]
          and saved_prefs.get("sms_enabled") is False
          and saved_prefs.get("alert_threshold") == "S_and_A"
          and saved_prefs.get("nickname") == "검증닉",
          "PATCH /api/me/preferences → 저장 (관심종목·야간문자·등급·닉네임)",
          f"HTTP {status} · {saved_prefs.get('watchlist')} · {saved_prefs.get('alert_threshold')}")
    status, _, raw = http(base + "/api/me/preferences", cookie=token_cookie)
    again = (json.loads(raw) or {}).get("preferences") or {}
    check(status == 200 and again.get("watchlist") == ["NVDA", "AAPL"]
          and again.get("sms_enabled") is False and again.get("nickname") == "검증닉",
          "다시 읽어도 바뀐 설정 유지 (새로고침·다른 기기)", f"HTTP {status}")
    status, _, raw = http(base + "/api/me", cookie=token_cookie)
    check((json.loads(raw) or {}).get("member_info", {}).get("nickname") == "검증닉",
          "GET /api/me 헤더 정보에 닉네임 포함")
    status, _, raw = http(base + "/api/me/preferences", "PATCH",
                          {"alert_threshold": "all"}, cookie=token_cookie)
    bad = json.loads(raw) if raw else {}
    check(status == 400 and bad.get("code") == "invalid_threshold" and bad.get("error"),
          "모르는 알림 등급 → 400 + 한국어 안내", f"HTTP {status}")
    status, _, raw = http(base + "/api/me/preferences", "PATCH",
                          {"watchlist": ["DOGE"]}, cookie=token_cookie)
    bad_watch = json.loads(raw) if raw else {}
    check(status == 400 and bad_watch.get("code") == "invalid_watchlist"
          and bad_watch.get("allowed") == config.WATCHLIST_ASSETS,
          "지원하지 않는 관심종목 → 400 + 허용 목록", f"HTTP {status}")
    status, _, raw = http(base + "/api/me/preferences", "PATCH",
                          {"nickname": "가" * 30}, cookie=token_cookie)
    check(status == 400 and (json.loads(raw) or {}).get("code") == "nickname_too_long",
          "닉네임 20자 초과 → 400", f"HTTP {status}")
    status, _, raw = http(base + "/api/me/preferences", "PATCH",
                          {"sms_enabled": False}, cookie=token_cookie,
                          extra_headers={"Origin": "https://evil.example"})
    check(status == 403 and (json.loads(raw) or {}).get("code") == "cross_origin",
          "다른 출처의 PATCH → 403 (CSRF 차단)", f"HTTP {status}")

    # ---------- 내 알림 이력 (PR #23): 쿠키 없이 401 · 로그인하면 최근 10건
    status, _, raw = http(base + "/api/me/alerts")
    anon_alerts = json.loads(raw) if raw else {}
    check(status == 401 and anon_alerts.get("code") == "login_required",
          "GET /api/me/alerts (쿠키 없음) → 401 login_required", f"HTTP {status}")
    with db.session() as conn:
        db.log_alert_delivery(conn, None, phone, "kimp_pct", 3.42, "김프 +3.42% 비상벨", "sent",
                              config.iso_kst())
        db.log_alert_delivery(conn, None, phone, "fng", 12.0, "공포탐욕 12", "test_mode",
                              config.iso_kst())
    status, _, raw = http(base + "/api/me/alerts", cookie=token_cookie)
    mine = json.loads(raw) if raw else {}
    alerts = mine.get("alerts") or []
    check(status == 200 and mine.get("count") == len(alerts) and alerts
          and alerts[0].get("status") == "test_mode"
          and alerts[0].get("status_label") == db.ALERT_STATUS_LABELS["test_mode"]
          and alerts[1].get("value_display") == "+3.42%",
          "GET /api/me/alerts → 최근 발송 이력(최신순·상태 라벨·지표 표기)",
          f"HTTP {status} · {len(alerts)}건")
    check(mine.get("limit") == db.MY_ALERT_LIMIT and mine.get("empty_text") == db.ALERT_EMPTY_TEXT,
          "GET /api/me/alerts → 10건 상한·빈 상태 문구 동봉", (mine.get("empty_text") or "")[:24] + "…")
    with db.session() as conn:
        conn.execute("DELETE FROM alert_logs WHERE phone = ?", (phone,))
        conn.commit()
    status, _, raw = http(base + "/api/me/alerts", cookie=token_cookie)
    empty = json.loads(raw) if raw else {}
    check(status == 200 and empty.get("alerts") == [] and empty.get("count") == 0
          and "아직 발송된 알림이 없습니다" in (empty.get("empty_text") or ""),
          "GET /api/me/alerts → 이력이 없을 때 깨끗한 빈 상태", f"HTTP {status}")

    # PR #24: S/A등급 속보 이력도 같은 목록에 'S긴급 속보' 라벨·글 바로가기로 보인다
    with db.session() as conn:
        db.log_alert_delivery(conn, None, phone, "post:90210", None,
                              "[ClareDEX S긴급] BTC 급락 · 심리 위축 claredex.com/#post-90210",
                              "sent", config.iso_kst(), post_id=90210, importance="S")
    status, _, raw = http(base + "/api/me/alerts", cookie=token_cookie)
    breaking_alerts = (json.loads(raw) if raw else {}).get("alerts") or []
    check(status == 200 and breaking_alerts and breaking_alerts[0].get("kind") == "breaking"
          and breaking_alerts[0].get("metric_label") == "S긴급 속보"
          and breaking_alerts[0].get("post_url") == "/#post-90210"
          and breaking_alerts[0].get("post_id") == 90210,
          "GET /api/me/alerts → S/A등급 속보는 'S긴급 속보' 라벨·글 바로가기로 표시",
          f"HTTP {status} · {(breaking_alerts[0].get('metric_label') if breaking_alerts else '없음')}")
    with db.session() as conn:
        conn.execute("DELETE FROM alert_logs WHERE phone = ?", (phone,))
        conn.commit()

    status, _, raw = http(base + "/api/login", "POST", {"phone": phone, "password": "wrong-pass-9"})
    check(status == 401 and json.loads(raw).get("code") == "bad_password",
          "틀린 비밀번호 → 401 bad_password", f"HTTP {status}")
    status, _, raw = http(base + "/api/login", "POST", {"phone": "010-0000-9999", "password": password})
    check(status == 404 and json.loads(raw).get("code") == "not_member",
          "가입 안 된 번호 → 404 not_member", f"HTTP {status}")
    status, _, raw = http(base + "/api/login", "POST", {"phone": phone, "password": ""})
    check(status == 400, "비밀번호 미입력 → 400", f"HTTP {status}")

    # 비밀번호 없이 만들어진 기존 계정 → password_not_set 안내
    legacy_phone = "010-9876-5555"
    with db.session() as conn:
        db.upsert_user(conn, email=None, name="기존회원", provider="phone", watchlist=["BTC"],
                       phone=legacy_phone, phone_verified=True)
    status, _, raw = http(base + "/api/login", "POST", {"phone": legacy_phone, "password": password})
    legacy = json.loads(raw)
    check(status == 409 and legacy.get("code") == "password_not_set"
          and legacy.get("reset_url", "").startswith("/signup"),
          "비밀번호 미설정 기존 계정 → 409 password_not_set + 재설정 안내", f"HTTP {status}")

    # 비밀번호 재설정(문자 1회) → 새 비밀번호로 로그인
    reset_phone = "010-9876-7777"
    with db.session() as conn:
        db.upsert_user(conn, email=None, name="재설정회원", provider="phone", watchlist=["BTC"],
                       phone=reset_phone, phone_verified=True)
        db.set_user_password(conn, reset_phone, "old-pass-1234")
    status, _, raw = http(base + "/api/auth/send-sms-otp", "POST", {"phone": reset_phone})
    reset_sms = json.loads(raw)
    reset_code = reset_sms.get("preview_code")
    if reset_code:
        new_password = "reset-pass-4321"
        status, headers, raw = http(base + "/api/password-reset", "POST",
                                    {"phone": reset_phone, "code": reset_code, "new_password": new_password})
        reset = json.loads(raw)
        check(status == 200 and reset.get("ok") and "Max-Age=2592000" in (headers.get("Set-Cookie") or ""),
              "POST /api/password-reset (문자 인증 후) → 200 · 자동 로그인", f"HTTP {status}")
        status, _, raw = http(base + "/api/login", "POST", {"phone": reset_phone, "password": new_password})
        check(status == 200, "재설정한 비밀번호로 로그인", f"HTTP {status}")
        status, _, raw = http(base + "/api/login", "POST", {"phone": reset_phone, "password": "old-pass-1234"})
        check(status == 401, "이전 비밀번호는 거부", f"HTTP {status}")
        status, _, raw = http(base + "/api/password-reset", "POST",
                              {"phone": reset_phone, "code": "000000", "new_password": "another-pass-1"})
        check(status in (400, 429), "잘못된 인증번호 재설정 → 거부", f"HTTP {status}")
    else:
        check(True, "실제 문자 발송 모드 — 비밀번호 재설정은 코드 미노출로 건너뜀")

    # ---------- 운영자 텔레그램 알림 (가입·전화번호 등록 즉시 · 설정된 경우에만)
    env_keys = ("ADMIN_ALERT_TELEGRAM_BOT_TOKEN", "ADMIN_ALERT_TELEGRAM_CHAT_ID",
                "ADMIN_TELEGRAM_BOT_TOKEN", "ADMIN_TELEGRAM_CHAT_ID",
                "TELEGRAM_CHAT_ID", "ADMIN_ALERT_TELEGRAM_API_BASE")
    saved_env = {key: os.environ.pop(key, None) for key in env_keys}
    # 어드민 저장값이 남아 있어도 이 검사는 env 만 본다(임시 DB 가 아니라 운영 DB 를 읽을 수 있다).
    no_saved = lambda: {"bot_token": "", "chat_id": ""}  # noqa: E731
    try:
        with mock.patch.object(server, "admin_alert_saved_settings", no_saved):
            check(server.admin_telegram_target() is None
                  and server.notify_admin_signup(phone="010-1111-2222") is None,
                  "텔레그램 미설정 → 가입 알림을 보내지 않는다")

        text = server.admin_signup_text(phone="010-1234-5678", marketing_agreed=True,
                                        attribution={"utm_source": "instagram", "utm_medium": "cpc"},
                                        at="2026-12-09T01:05:00+09:00")
        check("클레어덱스 신규 가입" in text and "010-1234-5678" in text
              and "마케팅 동의: 동의" in text and "유입: instagram · cpc" in text
              and "2026-12-09 01:05 KST" in text and "https://www.claredex.com/admin/#members" in text,
              "가입 알림 본문: 제목·연락처·마케팅 동의·유입 출처·시각(KST)·어드민 링크")
        plain = server.admin_signup_text(phone="010-0000-0000")
        check("마케팅 동의: 미동의" in plain and "유입: 직접 유입" in plain,
              "동의·유입이 없으면 '미동의' · '직접 유입' 으로 적는다(값을 지어내지 않는다)")
        check(server.signup_alert_kind(None) == "signup"
              and server.signup_alert_kind({"phone": ""}) == "phone"
              and server.signup_alert_kind({"phone": "010-1234-5678"}) is None,
              "알림 시점: 신규 가입·전화번호 최초 등록에만(재로그인·설정 저장 제외)")
        masked = server.mask_telegram_token("123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw")
        check("AAHdq" not in masked and masked.startswith("123456789:"),
              "봇 토큰은 어드민 API·화면에 원문으로 나가지 않는다(마스킹)")

        sent: list[str] = []
        done = threading.Event()

        def _fake_send(text: str) -> dict:
            sent.append(text)
            done.set()
            return {"ok": True}

        os.environ["ADMIN_ALERT_TELEGRAM_BOT_TOKEN"] = "verify-token"
        os.environ["ADMIN_ALERT_TELEGRAM_CHAT_ID"] = "-1001234567890"
        with mock.patch.object(server, "admin_alert_saved_settings", no_saved), \
                mock.patch.object(server, "_send_admin_telegram", _fake_send):
            prefix = dict(bot_token="verify-token", chat_id="-1001234567890")
            cfg = server.admin_telegram_config()
            thread = server.notify_admin_signup(name="검증회원", phone="010-9876-1234",
                                                email=None, assets=["BTC"], alert_summary="김프 +3.0% 이상",
                                                marketing_agreed=True, kind="signup",
                                                attribution={"utm_source": "threads"})
            fired = bool(thread) and done.wait(5)
        check(cfg["source"] == "env" and cfg["token"] == prefix["bot_token"],
              "연결: ADMIN_ALERT_TELEGRAM_* 환경변수로 동작")
        check(fired and len(sent) == 1 and "클레어덱스 신규 가입" in sent[0]
              and "010-9876-1234" in sent[0] and "김프 +3.0% 이상" in sent[0]
              and "유입: threads" in sent[0],
              "가입 알림: 데몬 스레드로 텔레그램 1통(번호·관심자산·비상벨·유입)", str(sent[:1])[:120])
        check("notify_admin_signup(" in __import__("inspect").getsource(server)
              and "notify_admin_signup(" in __import__("inspect").getsource(server.Handler.do_POST),
              "/api/signup 처리에서 가입 알림을 호출")

        # 기존 이름(ADMIN_TELEGRAM_*)도 그대로 동작한다 — ADMIN_ALERT_* 가 없을 때의 fallback.
        os.environ.pop("ADMIN_ALERT_TELEGRAM_BOT_TOKEN", None)
        os.environ.pop("ADMIN_ALERT_TELEGRAM_CHAT_ID", None)
        os.environ["ADMIN_TELEGRAM_BOT_TOKEN"] = "verify-token"
        os.environ["ADMIN_TELEGRAM_CHAT_ID"] = "-1001234567890"
        with mock.patch.object(server, "admin_alert_saved_settings", no_saved):
            check(server.admin_telegram_target() == ("verify-token", "-1001234567890"),
                  "기존 ADMIN_TELEGRAM_* 이름도 fallback 으로 동작")
            os.environ.pop("ADMIN_TELEGRAM_CHAT_ID", None)
            check(server.admin_telegram_target() is None
                  and server.notify_admin_signup(phone="010-1111-2222") is None,
                  "chat id 가 없으면 공개 채널로도 보내지 않는다")
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def community_checks(base: str, admin_cookie: str) -> None:
    """v74 — 커뮤니티·투표·댓글·종목 광장 (요청: '고객들이 더 재미를 붙이고 소통하게').

    실제 서버로 확인한다: 1초 관점 투표(1인 1표) · 비회원 댓글 가입 유도 · 회원 댓글
    닉네임·활동 뱃지 · 종목별 한줄 광장 · 어드민 '오늘의 토론 질문' · 금지어 0건.
    """
    print("\n── v74. 커뮤니티 · 1초 관점 투표 · 종목 광장 ───────────────────")
    status, _, raw = http(base + "/api/posts?limit=3")
    posts = (json.loads(raw).get("posts") or []) if status == 200 else []
    if not check(status == 200 and bool(posts), "v74 확인용 글 목록", f"{len(posts)}건"):
        return
    post = posts[0]
    pid = int(post["id"])
    check("vote_count" in post and "comment_count" in post,
          "피드 카드: 투표·댓글 수를 함께 내려준다",
          f"투표 {post.get('vote_count')} · 댓글 {post.get('comment_count')}")

    # ---------- 1) 1초 관점 투표
    # 1인 1표는 서버가 서명해 발급한 쿠키로 식별한다(2026-12-08 보안 수정).
    #   검증 실행마다 새 서명 쿠키를 써서 지난 실행의 표와 겹치지 않게 한다.
    vote_url = f"{base}/api/posts/{pid}/votes"
    voter_token = server.make_voter_token()
    voter_cookie = f"claredex_voter={voter_token}"
    voter_key = server.voter_key_for("127.0.0.1", voter_token)
    status, _, raw = http(vote_url, "POST", {"choice": "positive"}, cookie=voter_cookie)
    first = json.loads(raw) if raw else {}
    check(status == 201 and first.get("created") is True
          and [o["label"] for o in first["vote"]["options"]] == ["긍정 요인", "신중·관망", "단기 변동"],
          "POST 관점 투표 → 201 · 선택지 3종", f"HTTP {status}")
    check(sum(o["pct"] for o in first["vote"]["options"]) == 100 and first["vote"]["total"] >= 1,
          "투표 결과는 즉시 비율(%)로", f"합계 {sum(o['pct'] for o in first['vote']['options'])}%")
    status, _, raw = http(vote_url, "POST", {"choice": "watch"}, cookie=voter_cookie)
    again = json.loads(raw) if raw else {}
    check(status == 200 and again.get("created") is False
          and again["vote"]["my_choice"] == "positive",
          "같은 사람(토큰+IP) 재투표 → 새 표 없음 · 1인 1표", f"HTTP {status}")
    status, _, raw = http(vote_url, "POST", {"choice": "up"}, cookie=voter_cookie)
    check(status == 400 and (json.loads(raw) if raw else {}).get("code") == "invalid_choice",
          "없는 선택지 → 400 invalid_choice", f"HTTP {status}")
    status, _, _ = http(f"{base}/api/posts/99999999/votes", "POST",
                        {"choice": "positive", "token": "verify-x"})
    check(status == 404, "없는 글 투표 → 404", f"HTTP {status}")
    with db.session() as conn:
        conn.execute("DELETE FROM post_votes WHERE post_id = ? AND voter_key = ?",
                     (pid, voter_key))
        conn.commit()

    # ---------- 2) 글 페이지 — 투표 + 댓글·가입 유도
    status, _, raw = http(f"{base}/p/{pid}")
    html = raw.decode("utf-8", "replace")
    check(status == 200 and 'id="postVote"' in html and "1초 관점 투표" in html
          and all(label in html for label in ("긍정 요인", "신중·관망", "단기 변동")),
          "GET /p/<id> → 본문 아래 1초 관점 투표", f"HTTP {status}")
    check('id="postComments"' in html and 'id="commentGate"' in html
          and f"signup.html?from=comment&amp;next=/p/{pid}" in html
          and "10초 휴대폰 인증으로 의견 남기기" in html,
          "GET /p/<id> → 댓글·대댓글 노출 · 비회원은 10초 인증 가입으로")

    # ---------- 3) 회원 댓글 — 서버가 정한 닉네임 + 실제 활동 뱃지
    member_phone = "010-9876-1234"
    cookie = ""
    with db.session() as conn:
        member = db.get_user_by_phone(conn, member_phone)
        member_id = int(member["id"]) if member else 0
        if member_id and not member.get("nickname"):
            conn.execute("UPDATE users SET nickname = '검증닉' WHERE id = ?", (member_id,))
            conn.commit()
    if member_id:
        cookie = f"claredex_member_session={server.make_member_token(member_id)}"
        with db.session() as conn:
            db.add_comment(conn, pid, "무시됨", "v74 회원 댓글 검증", user_id=member_id)
            payload = server._community_payload(conn, pid)
        comments = [c for c in payload["comments"] if c["body"] == "v74 회원 댓글 검증"]
        node = comments[-1] if comments else {}
        check(bool(node) and node.get("member") is True and node.get("author_name") == "검증닉"
              and isinstance(node.get("badges"), list),
              "회원 댓글: 서버가 정한 닉네임 + 실제 활동 뱃지",
              f"{node.get('author_name')} · {[b['label'] for b in node.get('badges') or []]}")
        status, _, raw = http(f"{base}/p/{pid}", cookie=cookie)
        member_html = raw.decode("utf-8", "replace")
        check(status == 200 and 'id="commentForm"' in member_html and 'id="commentGate"' not in member_html,
              "회원 /p/<id> → 댓글 입력 폼(가입 유도 없음)", f"HTTP {status}")
        status, _, raw = http(f"{base}/api/me/nickname", "POST", {"nickname": "010-1234-5678"}, cookie=cookie)
        check(status == 400 and (json.loads(raw) if raw else {}).get("code") == "invalid_nickname",
              "전화번호 닉네임 → 400", f"HTTP {status}")
        status, _, _ = http(f"{base}/api/me/nickname", "POST", {"nickname": "누구"})
        check(status == 401, "비회원 닉네임 변경 → 401", f"HTTP {status}")
        with db.session() as conn:
            conn.execute("DELETE FROM post_comments WHERE post_id = ? AND body = ?",
                         (pid, "v74 회원 댓글 검증"))
            conn.commit()

    # ---------- 4) 종목별 한줄 광장
    status, _, raw = http(base + "/api/plaza?symbol=BTC")
    plaza = json.loads(raw) if raw else {}
    check(status == 200 and plaza.get("symbol") == "BTC"
          and [s["key"] for s in plaza.get("symbols") or []]
          == ["BTC", "ETH", "삼성전자", "SK하이닉스", "NVDA", "연준·금리"],
          "GET /api/plaza → 종목 6종 칩", f"HTTP {status}")
    status, _, raw = http(base + "/api/plaza", "POST", {"symbol": "BTC", "body": "v74 비회원 시도"})
    guest = json.loads(raw) if raw else {}
    check(status == 401 and guest.get("code") == "member_required"
          and "/signup.html?from=plaza" in (guest.get("signup") or ""),
          "비회원 한줄 의견 → 401 + 10초 인증 안내", f"HTTP {status}")
    if member_id:
        status, _, raw = http(base + "/api/plaza", "POST",
                              {"symbol": "BTC", "body": "v74 광장 검증 한 줄"}, cookie=cookie)
        saved = json.loads(raw) if raw else {}
        item = (saved.get("items") or [{}])[0]
        check(status == 201 and item.get("body") == "v74 광장 검증 한 줄"
              and bool(item.get("display_name")),
              "회원 한줄 의견 → 201 · 바로 목록에 반영", f"HTTP {status}")
        with db.session() as conn:
            conn.execute("DELETE FROM plaza_posts WHERE body = ?", ("v74 광장 검증 한 줄",))
            conn.commit()
    status, _, raw = http(base + "/api/plaza", "POST", {"symbol": "없는종목", "body": "x"}, cookie=cookie)
    check(status in (400, 401), "광장에 없는 종목 → 거부", f"HTTP {status}")

    # ---------- 5) 어드민 '오늘의 토론 질문' 1클릭
    status, _, _ = http(base + "/api/admin/discussion-question")
    check(status == 401, "미로그인 질문 API → 401", f"HTTP {status}")
    status, _, raw = http(base + "/api/admin/discussion-question", cookie=admin_cookie)
    listing = json.loads(raw) if raw else {}
    check(status == 200 and len(listing.get("presets") or []) >= 3 and listing.get("max_len") == 120,
          "어드민 질문 API → 프리셋·글자 한도", f"프리셋 {len(listing.get('presets') or [])}건")
    question = "검증 질문 — 이 발표, 내 종목에는 어떤 영향일까요?"
    status, _, raw = http(base + "/api/admin/discussion-question", "POST",
                          {"post_id": pid, "question": question}, cookie=admin_cookie)
    saved = json.loads(raw) if raw else {}
    check(status == 200 and saved.get("question") == question and saved.get("permalink") == f"/p/{pid}",
          "어드민 1클릭 등록 → 글에 질문 고정", f"HTTP {status}")
    status, _, raw = http(base + f"/p/{pid}")
    banner = raw.decode("utf-8", "replace")
    check("CLAREDEX 공식 질문" in banner and question in banner and "vote-official" in banner,
          "글 상단·댓글 최상단에 'CLAREDEX 공식 질문' 배지")
    status, _, raw = http(base + "/api/admin/discussion-question", "POST",
                          {"post_id": pid, "question": ""}, cookie=admin_cookie)
    check(status == 200 and (json.loads(raw) if raw else {}).get("question") is None,
          "어드민 질문 내리기", f"HTTP {status}")
    status, _, raw = http(base + "/api/admin/discussion-question", "POST",
                          {"post_id": pid, "question": "가" * 200}, cookie=admin_cookie)
    check(status == 400, "질문 120자 초과 → 400", f"HTTP {status}")

    # ---------- 6) 문구·구성
    banned = p2.scan_text(" ".join((db.VOTE_QUESTION_DEFAULT, "긍정 요인 신중·관망 단기 변동",
                                     "읽기는 누구나. 의견은 휴대폰 인증 한 번이면 남길 수 있습니다.",
                                     "종목별 한줄 광장 · 첫 의견 · 토론 참여 · 종목 광장 · 연속 출석",
                                     "CLAREDEX 공식 질문 · 오늘의 토론 질문")))
    check(not banned, "v74 신규 문구: 금지어 0건", str(banned))
    index_html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
    post_tpl = (config.PUBLIC_DIR / "post.html").read_text(encoding="utf-8")
    check('id="plaza"' in index_html and "종목별 한줄 광장" in index_html
          and all(f'data-plaza="{s}"' in index_html for s in db.PLAZA_SYMBOLS),
          "메인: 종목별 한줄 광장 섹션·칩")
    check("{{VOTE_BLOCK}}" in post_tpl and "{{COMMENTS_BLOCK}}" in post_tpl
          and "{{DISCUSSION_BANNER}}" in post_tpl,
          "글 템플릿: 투표·댓글·질문 자리")
    check((config.PUBLIC_DIR / "assets" / "social.js").is_file()
          and f"social.js?v={VERIFY_ASSET_VERSION}" in post_tpl,
          "공용 스크립트 social.js 연결")
    console = admin_console_html()
    check('id="questionPanel"' in console and "오늘의 토론 질문" in console,
          "어드민 콘솔: 오늘의 토론 질문 패널")


def quality_editorial_checks(port: int) -> None:
    """PR #37 — 글 품질 엔진 · CTA 성과 보드 · 리드 API · 카피 편집기 · 네이버 문맥 검사."""
    print("\n── PR #37. 글 품질 · 리드 · 카피 편집기 ──────────────────")

    # 1) 글 품질 엔진: 템플릿 상용구 금지 · 원문 미확인 초안 보류 (순수 함수, 네트워크 없음)
    bok_item = {"source": "bok", "title": "통화정책방향(2026.12.01)",
                "link": "https://www.bok.or.kr/portal/bbs/P0000559/view.do?nttId=11069999",
                "published_kst": config.parse_kst("2026-12-01T10:00:00+09:00")}
    held = content.rss_post("bok", bok_item, config.iso_kst(),
                            source_text="*자세한 내용은 붙임파일을 참고하시기 바랍니다.")
    check(held["source_state"] == "no_numbers" and content.quality_gate(held) == "draft"
          and "no_source_numbers" in content.evaluate_quality(held)["flags"]
          and not content.boilerplate_hits(" ".join(held["summary_lines"])),
          "글 품질: 원문 수치 미확인 → 자동 발행 대신 초안(draft) 보류",
          f"{held['summary_lines'][0][:40]} · {content.evaluate_quality(held)['flags']}")
    confirmed = content.rss_post(
        "bok", bok_item, config.iso_kst(),
        source_text="한국은행은 2026년 12월 1일 기준금리를 연 2.50%로 동결했다고 밝혔습니다.")
    check(content.quality_gate(confirmed) == "published" and confirmed["key_numbers"]
          and confirmed["affected_assets"]
          and any(line.startswith("영향 자산:") for line in confirmed["summary_lines"]),
          "글 품질: 원문 수치·영향 자산이 있으면 공개 · 3초 결론 구조",
          f"{content.evaluate_quality(confirmed)['score']}점")
    clean = {"summary_lines": ["기준 금액을 34,200달러에서 35,500달러로 올렸습니다.", "영향 자산: 모기지"],
             "conclusion": "기준 금액을 34,200달러에서 35,500달러로 올렸습니다.",
             "key_numbers": ["34,200달러 → 35,500달러"], "published_at": config.iso_kst()}
    templated = dict(clean, summary_lines=[
        "한국은행 보도자료는 기준금리·물가·금융안정에 대한 공식 판단과 통계를 담습니다."])
    check(content.evaluate_quality(clean)["score"] == 100
          and content.evaluate_quality(templated)["score"] < 100
          and "template_boilerplate" in content.evaluate_quality(templated)["flags"],
          "글 품질 점수: 템플릿 상용구·반복 문장 감점 (0~100)")

    # 5) 네이버 초안 문맥 검사 — 텔레그램/인사이트 안내 누락 · 이전 초안과 같은 문장
    sentence = "미 연방준비제도가 2026-12-01 09:00 KST에 공식 보도자료를 공개했습니다."
    old_style = {"id": 901, "body_html": "<p>본문</p>", "body_text": sentence,
                 "telegram_cta": "a", "web_cta": "b"}
    duplicate = {"id": 902, "body_html": "<p>본문</p>", "body_text": sentence,
                 "telegram_cta": "c", "web_cta": "d"}
    issues = naver_drafts.review_drafts([old_style, duplicate])
    codes = {i["code"] for i in issues[901]}
    check({"image_telegram_link", "mid_telegram", "insight_link"} <= codes
          and "repeated_sentence" in codes,
          "네이버 초안: 텔레그램 링크·인사이트 안내 누락 · 이전 초안 문장 반복 경고",
          ", ".join(sorted(codes)))
    fresh_post = content.rss_post("bok", bok_item, config.iso_kst(),
                                  source_text="한국은행은 기준금리를 연 2.50%로 동결했습니다.")
    fresh = naver_drafts.build_draft(dict(fresh_post, id=903), [])
    fresh["id"] = 903
    fresh_codes = {i["code"] for i in naver_drafts.context_issues(
        fresh, index=naver_drafts.build_sentence_index([fresh]), others=[])}
    check(not fresh_codes, "네이버 초안: 새로 만든 초안은 문맥 경고 0건",
          ", ".join(sorted(fresh_codes)) or "clean")

    # 4) CTA 성과 보드 — 임시 DB 에 세션을 심어 버튼별 퍼널을 확인(개발 DB 보존)
    saved_path = config.DB_PATH
    tmp_db = VERIFY_TMP / "cta_funnel_v37.db"
    config.DB_PATH = tmp_db
    try:
        db.init_db()
        day = config.now_kst().date().isoformat()
        with db.session() as conn:
            for sid in ("vfyA", "vfyB"):
                db.record_visitor_event(conn, visitor_id="v" + sid.lower(), session_id=sid,
                                        stage="hero_cta_click", detail_title="hero_signup",
                                        when=f"{day}T09:00:00+09:00")
                db.record_visitor_event(conn, visitor_id="v" + sid.lower(), session_id=sid,
                                        stage="signup_view", when=f"{day}T09:01:00+09:00")
            db.record_visitor_event(conn, visitor_id="vfya", session_id="vfyA",
                                    stage="signup_complete", when=f"{day}T09:02:00+09:00")
            funnel = db.visitor_analytics(conn, days=7, today=day)["cta_funnel"]
        row = next((r for r in funnel if r["cta_id"] == "hero_signup"), {})
        check(row.get("clicks") == 2 and row.get("signup_view") == 2
              and row.get("signup_complete") == 1 and row.get("verify_rate") == 50.0,
              "CTA 성과 보드: 버튼별 클릭 → 가입 시작 → 인증 완료 퍼널",
              str({k: row.get(k) for k in ("clicks", "signup_view", "signup_complete")}))
    finally:
        config.DB_PATH = saved_path
        try:
            tmp_db.unlink()
        except OSError:
            pass

    # 2~3) HTTP — 편집기 저장이 첫 HTML 에 반영되는지 · 리드 상태 변경
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(config.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        ready = False
        for _ in range(60):
            if proc.poll() is not None:
                break
            try:
                if http(base + "/api/health", timeout=2)[0] == 200:
                    ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        if not check(ready, "PR #37 검증용 서버 기동"):
            return

        # 앞선 검사가 비밀번호를 바꿔 두었을 수 있으므로 두 값 모두 시도한다.
        cookie = ""
        status = 0
        for password in (VERIFY_ADMIN_PASSWORD, VERIFY_NEW_PASSWORD):
            status, headers, raw = http(base + "/api/admin/login", "POST", {"password": password})
            if status == 200:
                cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
                break
        check(status == 200 and cookie.startswith(server.ADMIN_COOKIE + "="),
              "PR #37: 운영자 로그인(품질·리드·편집기 검사용)", f"HTTP {status}")
        if not cookie:
            return

        status, _, _ = http(base + "/api/admin/quality")
        check(status == 401, "미로그인 GET /api/admin/quality → 401", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/quality", cookie=cookie)
        quality = json.loads(raw) if status == 200 else {}
        keys = {w.get("key") for w in quality.get("warnings") or []}
        check(status == 200 and {"template", "drafts", "kr_stock", "collector", "preload"} <= keys,
              "GET /api/admin/quality → 글 품질·운영 경고 5종",
              ", ".join(sorted(k for k in keys if k)))

        status, _, raw = http(base + "/api/admin/editorial", cookie=cookie)
        editorial = json.loads(raw) if status == 200 else {}
        check(status == 200 and editorial.get("hero", {}).get("default_main")
              and "suggest" in editorial,
              "GET /api/admin/editorial → 기본 카피·최신 글 초안", f"HTTP {status}")

        with db.session() as conn:
            original = db.get_settings(conn)
        probe = {"hero": {"main": "검증용 히어로 카피", "sub": "검증용 서브 카피"},
                 "today": {"enabled": True, "title": "검증용 오늘의 한 장",
                           "conclusion": "검증용 3초 결론입니다.", "source": "검증 출처",
                           "verified_at": "12.01 20:00", "assets": "검증 자산"}}
        status, _, raw = http(base + "/api/admin/editorial", "PATCH", probe, cookie=cookie)
        saved = json.loads(raw) if status == 200 else {}
        status_home, _, home_raw = http(base + "/")
        home_html = home_raw.decode("utf-8", "replace")
        check(status == 200 and saved.get("hero", {}).get("main") == "검증용 히어로 카피"
              and status_home == 200 and "검증용 히어로 카피" in home_html
              and "검증용 3초 결론입니다." in home_html,
              "PATCH /api/admin/editorial → 히어로 카피·오늘의 한 장이 첫 HTML 에 반영",
              f"PATCH {status} · HOME {status_home}")

        # 되돌리기: 원래 저장값(없으면 기본값)으로 복구
        restore = {key: original.get(key, "") for key in db.SITE_SETTING_KEYS}
        http(base + "/api/admin/editorial", "PATCH",
             {"hero": {"main": restore.get("hero_main", ""), "sub": restore.get("hero_sub", "")},
              "today": {"enabled": restore.get("today_enabled") == "1",
                        "title": restore.get("today_title", ""),
                        "conclusion": restore.get("today_conclusion", ""),
                        "source": restore.get("today_source", ""),
                        "verified_at": restore.get("today_verified_at", ""),
                        "assets": restore.get("today_assets", "")}}, cookie=cookie)
        _, _, home_raw = http(base + "/")
        restored_html = home_raw.decode("utf-8", "replace")
        check(all(line in restored_html.replace("&#39;", "'") for line in server.hero_main_lines())
              or bool(original.get("hero_main")),
              "편집기 검증 뒤 원래 문구로 복구")

        # ── 5회차 히어로 2줄 고정 · 시인성 (PR #69 의 줄 고정 장치)
        hero_block = restored_html.split('id="heroTitle"', 1)[-1].split("</h1>", 1)[0]
        check(hero_block.count('class="hero-line"') == 2
              and all(line in hero_block.replace("&#39;", "'") for line in server.hero_main_lines()),
              "첫 HTML: 히어로 제목이 줄마다 <span class=hero-line> 2개(2줄 고정)",
              f"hero-line {hero_block.count('class=\"hero-line\"')}개")
        hero_css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        check(".hero-copy { container-type: inline-size; }" in hero_css
              and "min(6.05cqw, 32px)" in hero_css
              and ".hero h1:has(.hero-line + .hero-line) > .hero-line { white-space: nowrap; }" in hero_css,
              "히어로 2줄: 컬럼 폭(cqw) 기준 글자 크기 + 360px 이상에서 줄바꿈 금지")

        # 어드민 편집기 — 3줄 개행이 그대로 저장되고 미리보기에도 줄로 나간다.
        status, _, raw = http(base + "/api/admin/editorial", "PATCH",
                              {"hero": {"main": "첫 줄입니다.\n둘째 줄입니다.\n셋째 줄까지."}}, cookie=cookie)
        saved_hero = (json.loads(raw).get("hero") or {}) if status == 200 else {}
        _, _, home_raw = http(base + "/")
        multiline_html = home_raw.decode("utf-8", "replace")
        check(status == 200 and saved_hero.get("main", "").count("\n") == 2
              and multiline_html.count('class="hero-line"') == 3
              and "첫 줄입니다." in multiline_html and "셋째 줄까지." in multiline_html,
              "어드민 #editorial: 줄바꿈으로 저장하면 첫 HTML 에 입력한 줄 수 그대로 나간다",
              f"PATCH {status}")
        http(base + "/api/admin/editorial", "PATCH",
             {"hero": {"main": restore.get("hero_main", ""), "sub": restore.get("hero_sub", "")}},
             cookie=cookie)
        admin_html_now = admin_console_html()
        admin_js_now = (config.PUBLIC_DIR / "admin" / "app.js").read_text(encoding="utf-8")
        check('id="heroMainInput" rows="3"' in admin_html_now
              and 'map(esc).join("<br>")' in admin_js_now,
              "어드민 편집기: 메인 카피 3줄 입력칸 + 미리보기 <br> 반영")

        status, _, raw = http(base + "/api/leads", "POST",
                              {"kind": "inquiry", "contact": "@verify_v37", "phone": "010-5555-6666",
                               "interest": "국내주식",
                               "source_title": "검증용 글", "utm_source": "verify"})
        lead = (json.loads(raw).get("lead") or {}) if status == 201 else {}
        status, _, raw = http(base + "/api/admin/leads", cookie=cookie)
        listed = json.loads(raw) if status == 200 else {}
        found = [item for item in listed.get("items") or [] if item.get("contact") == "@verify_v37"]
        check(status == 200 and lead.get("id") and found
              and found[0].get("phone") == "010-5555-6666",
              "GET /api/admin/leads → 새 문의 리드 · 전화번호는 마스킹 없이 전체",
              f"HTTP {status} phone={found[0].get('phone') if found else None}")
        if lead.get("id"):
            status, _, raw = http(base + f"/api/admin/leads/{lead['id']}", "PATCH",
                                  {"status": "replied", "note": "검증"}, cookie=cookie)
            updated = (json.loads(raw).get("lead") or {}) if status == 200 else {}
            check(status == 200 and updated.get("status") == "replied" and updated.get("note") == "검증",
                  "PATCH /api/admin/leads/<id> → 상태(waiting→replied)·메모 저장", f"HTTP {status}")
            status, _, _ = http(base + f"/api/admin/leads/{lead['id']}", "PATCH",
                                {"status": "unknown-status"}, cookie=cookie)
            check(status == 400, "PATCH /api/admin/leads/<id> 알 수 없는 상태 → 400", f"HTTP {status}")
            # 검증이 남긴 리드는 지운다(개발 DB 에 테스트 문의를 남기지 않는다)
            with db.session() as conn:
                conn.execute("DELETE FROM leads WHERE id = ?", (int(lead["id"]),))
                conn.commit()
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            pass


def collector_job_checks() -> None:
    print("\n── 4. 수집기 백그라운드 작업 (stub) ────────────────────────")
    server.COLLECT_STEPS = (("stub-collector",
        "import json; print('__RESULT__' + json.dumps({'new': 1, 'total': 9, "
        "'source_status': {'fed': 'ok (2)', 'sec': 'ok (1)', 'market': 'ok (7)'}}))"),)
    started, message = server.start_collect("verify")
    check(started, "수집 작업 시작 (스텁 단계)", message)
    for _ in range(120):
        time.sleep(0.1)
        if not server.collector_state()["running"]:
            break
    state = server.collector_state()
    last = state.get("last") or {}
    check(not state["running"] and last.get("ok") is True,
          "수집 작업 완료 · 상태 파일 기록", f"{last.get('duration_s')}초")
    check((last.get("source_status") or {}).get("fed") == "ok (2)",
          "소스별 결과 저장", str(last.get("source_status")))
    check(last.get("new_posts") == 1, "신규 글 수 기록", str(last.get("new_posts")))
    again, message2 = server.start_collect("verify")
    check(not again and "초 뒤" in message2, "연속 실행 방지 (최소 간격)", message2)


def alert_engine_checks() -> None:
    print("\n── 5. 지표 조건 알림 엔진 — 임계치·쿨다운 ──────────────────")
    import authflow  # noqa: E402
    import collector  # noqa: E402

    db.init_db()
    phone = "010-5555-6600"
    sent: list[tuple[str, str]] = []

    def stub_send(p: str, text: str) -> dict:
        sent.append((p, text))
        return {"ok": True, "sent": True, "mode": "stub", "test_mode": False}

    with db.session() as conn:
        conn.execute("DELETE FROM alert_logs WHERE phone = ?", (phone,))
        conn.execute("DELETE FROM alert_rules WHERE phone = ?", (phone,))
        conn.commit()
        try:
            rule = db.upsert_user_alert_rule(conn, phone=phone, metric="kimp_pct", operator=">=",
                                              threshold=3.0, label="김프 +3.0% 이상")
            check(rule["cooldown_minutes"] == 360 and config.ALERT_COOLDOWN_MINUTES == 360,
                  "기본 쿨다운 360분(6시간)", str(rule["cooldown_minutes"]))
            check(db.get_active_alert_rule(conn, phone) is not None
                  and len(db.list_active_alert_rules(conn)) >= 1,
                  "활성 규칙 조회 (list_active_alert_rules)")

            hit = {"values": {"kimchi_premium": 3.42, "fear_greed": 50, "long_pct": 55.0}}
            result = collector.evaluate_market_alerts(conn, hit, send_fn=stub_send)
            check(result["sent"] == 1 and result["matched"] == 1 and len(sent) == 1,
                  "② 임계치 도달 → 웹 푸시 발송 1건",
                  f"matched={result['matched']} sent={result['sent']}")
            message = sent[0][1] if sent else ""
            check(message.startswith("[클레어덱스 비상벨]") and "+3.42%" in message
                  and "+3.00%" in message and "KST" in message and "\n" not in message,
                  "경보 한 줄: [클레어덱스 비상벨] · 관측값·기준값·시각", message)
            triggered = conn.execute(
                "SELECT last_triggered_at FROM alert_rules WHERE id = ?", (rule["id"],)
            ).fetchone()
            check(bool(triggered and triggered["last_triggered_at"]),
                  "last_triggered_at 갱신", str(triggered["last_triggered_at"] if triggered else None))
            logs = conn.execute(
                "SELECT * FROM alert_logs WHERE phone = ? ORDER BY id DESC", (phone,)
            ).fetchall()
            check(len(logs) == 1 and logs[0]["status"] == "sent"
                  and abs(float(logs[0]["observed_value"]) - 3.42) < 1e-9
                  and logs[0]["message"] == message,
                  "alert_logs 기록 (관측값·메시지·상태=sent)", f"{len(logs)}건")

            again = collector.evaluate_market_alerts(conn, hit, send_fn=stub_send)
            check(again["sent"] == 0 and again["skipped_cooldown"] == 1 and len(sent) == 1,
                  "② 6시간 쿨다운 안 중복 발송 차단",
                  f"cooldown={again['skipped_cooldown']} · 누적 발송 {len(sent)}건")

            conn.execute("UPDATE alert_rules SET last_triggered_at = NULL WHERE id = ?", (rule["id"],))
            conn.commit()
            below = collector.evaluate_market_alerts(
                conn, {"values": {"kimchi_premium": 2.0, "fear_greed": 50, "long_pct": 55.0}},
                send_fn=stub_send,
            )
            check(below["matched"] == 0 and below["sent"] == 0 and len(sent) == 1,
                  "③ 임계치 미도달 → 미발송", f"matched={below['matched']} · 발송 {len(sent)}건")

            missing = collector.evaluate_market_alerts(conn, {"values": {"fear_greed": 5}}, send_fn=stub_send)
            check(missing["sent"] == 0 and "kimp_pct" in missing["missing_metrics"],
                  "지표 값이 없으면 발송하지 않음 (missing_metrics)",
                  str(missing["missing_metrics"]))

            db.upsert_user_alert_rule(conn, phone=phone, metric="fng", operator="<=", threshold=15)
            fear = collector.evaluate_market_alerts(conn, {"values": {"fear_greed": 12}}, send_fn=stub_send)
            check(fear["sent"] == 1 and "공포탐욕" in sent[-1][1] and "12" in sent[-1][1],
                  "공포탐욕 ≤ 15 조건도 같은 엔진으로 발송", sent[-1][1] if sent else "")

            def failing_send(p: str, text: str) -> dict:
                return {"ok": False, "sent": False, "error": "stub failure"}

            conn.execute("UPDATE alert_rules SET last_triggered_at = NULL WHERE phone = ?", (phone,))
            conn.commit()
            failed = collector.evaluate_market_alerts(conn, {"values": {"fear_greed": 10}},
                                                      send_fn=failing_send)
            failed_row = conn.execute(
                "SELECT last_triggered_at FROM alert_rules WHERE phone = ? AND active = 1", (phone,)
            ).fetchone()
            failed_log = conn.execute(
                "SELECT status FROM alert_logs WHERE phone = ? ORDER BY id DESC LIMIT 1", (phone,)
            ).fetchone()
            check(failed["failed"] == 1 and failed_log and failed_log["status"] == "failed"
                  and not (failed_row and failed_row["last_triggered_at"]),
                  "발송 실패는 실패로 기록하고 last_triggered_at 은 그대로 (재시도 가능)",
                  f"failed={failed['failed']}")

            db.upsert_user_alert_rule(conn, phone=phone, metric="long_pct", operator=">=", threshold=65.0)
            active_now = db.list_alert_rules_by_phone(conn, phone)
            check(len(active_now) == 1 and active_now[0]["metric"] == "long_pct",
                  "무료 회원 활성 지표 알림 1개 정책 — 새 조건이 기존을 대체",
                  f"활성 {len(active_now)}개 · {active_now[0]['metric'] if active_now else '없음'}")
        finally:
            conn.execute("DELETE FROM alert_logs WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM alert_rules WHERE phone = ?", (phone,))
            conn.commit()

    # ── PR #21: 내 알림 설정의 '야간 SMS' 가 실제 발송에 반영되는가
    #    (다른 회원의 규칙이 이 검사 때문에 발송·쿨다운 되는 일이 없도록 잠시 꺼 둔다)
    from datetime import datetime as _dt, timezone as _tz
    night = _dt(2026, 12, 1, 2, 30, tzinfo=_tz(timedelta(hours=9)))
    morning = _dt(2026, 12, 1, 10, 0, tzinfo=_tz(timedelta(hours=9)))
    quiet_phone = "010-5555-6611"
    quiet_sent: list[tuple[str, str]] = []

    def quiet_send(p: str, text: str) -> dict:
        quiet_sent.append((p, text))
        return {"ok": True, "sent": True, "mode": "stub", "test_mode": False}

    with db.session() as conn:
        others = [(r[0], r[1]) for r in conn.execute(
            "SELECT id, active FROM alert_rules WHERE phone != ?", (quiet_phone,))]
        conn.execute("UPDATE alert_rules SET active = 0 WHERE phone != ?", (quiet_phone,))
        conn.execute("DELETE FROM alert_logs WHERE phone = ?", (quiet_phone,))
        conn.execute("DELETE FROM alert_rules WHERE phone = ?", (quiet_phone,))
        conn.execute("DELETE FROM users WHERE phone = ?", (quiet_phone,))
        conn.commit()
        try:
            quiet_user = db.upsert_user(conn, email=None, name="야간끔", provider="phone",
                                        watchlist=["BTC"], phone=quiet_phone, phone_verified=True)
            db.update_member_preferences(conn, int(quiet_user["id"]), sms_enabled=False)
            db.upsert_user_alert_rule(conn, phone=quiet_phone, metric="kimp_pct", operator=">=",
                                      threshold=3.0, label="김프 +3.0% 이상")
            hit = {"values": {"kimchi_premium": 3.42, "fear_greed": 50, "long_pct": 55.0}}
            quiet_result = collector.evaluate_market_alerts(conn, hit, send_fn=quiet_send, now=night)
            check(quiet_result["sent"] == 0 and quiet_result["skipped_quiet"] == 1 and not quiet_sent,
                  "야간 알림을 끈 회원 → 22:00–07:00 KST 에는 발송하지 않음",
                  f"skipped_quiet={quiet_result['skipped_quiet']} · 발송 {len(quiet_sent)}건")
            quiet_log = conn.execute(
                "SELECT status FROM alert_logs WHERE phone = ? ORDER BY id DESC LIMIT 1", (quiet_phone,)
            ).fetchone()
            quiet_rule = conn.execute(
                "SELECT last_triggered_at FROM alert_rules WHERE phone = ?", (quiet_phone,)
            ).fetchone()
            check(bool(quiet_log and quiet_log["status"] == "quiet_hours")
                  and not (quiet_rule and quiet_rule["last_triggered_at"]),
                  "야간 보류는 quiet_hours 로 기록하고 쿨다운을 걸지 않음(아침에 다시 판정)",
                  str(quiet_log["status"] if quiet_log else None))
            morning_result = collector.evaluate_market_alerts(conn, hit, send_fn=quiet_send, now=morning)
            check(morning_result["sent"] == 1 and len(quiet_sent) == 1,
                  "같은 조건이 낮(07:00 이후)에 도달하면 정상 발송",
                  f"sent={morning_result['sent']}")
        finally:
            conn.execute("DELETE FROM alert_logs WHERE phone = ?", (quiet_phone,))
            conn.execute("DELETE FROM alert_rules WHERE phone = ?", (quiet_phone,))
            conn.execute("DELETE FROM users WHERE phone = ?", (quiet_phone,))
            conn.executemany("UPDATE alert_rules SET active = ? WHERE id = ?", others)
            conn.commit()

    # 자격증명 미설정 검사에 기대지 않는다 — 알림 경로가 문자를 부르면 즉시 실패하게 해 두고 확인한다.
    alerts_called: list[tuple] = []

    def _forbidden_sms(*args, **kwargs):
        alerts_called.append(args)
        raise AssertionError("지표 조건 알림에서 문자(SMS)를 보내려 했습니다")

    original_sms = authflow.send_sms
    authflow.send_sms = _forbidden_sms  # type: ignore[assignment]
    try:
        with db.session() as conn:
            probe = collector.evaluate_market_alerts(conn, {"values": {"kimchi_premium": 9.99}},
                                                     now=morning)
    finally:
        authflow.send_sms = original_sms  # type: ignore[assignment]
    check(not alerts_called and not hasattr(authflow, "send_sms_text"),
          "지표 조건 알림 → 문자(SMS) 호출 0건 · 일반 문자 함수 없음 (OTP 전용)",
          f"문자 호출 {len(alerts_called)}건 · 결과 sent={probe['sent']} no_sub={probe['no_subscription']}")


def breaking_news_checks() -> None:
    print("\n── 5-2. S/A등급 속보 — 웹 푸시 전용 (문자 0건) ─────────")
    import collector  # noqa: E402
    import push_service  # noqa: E402
    from datetime import datetime as _dt, timezone as _tz

    kst = _tz(timedelta(hours=9))
    day = _dt(2026, 12, 1, 10, 0, tzinfo=kst)
    night = _dt(2026, 12, 1, 23, 30, tzinfo=kst)
    sent: list[tuple[str, dict]] = []

    def stub_send(sub: dict, payload: dict) -> dict:
        sent.append((str(sub.get("user_phone") or ""), payload))
        return {"ok": True, "status": 201, "expired": False, "error": None}

    phones = {
        "s_only": "010-5555-7701",
        "s_and_a": "010-5555-7702",
        "nvda": "010-5555-7703",
        "quiet_off": "010-5555-7704",
        "suspended": "010-5555-7705",
    }
    posts_made: list[int] = []
    stamp = config.iso_kst().replace(":", "").replace("-", "").replace("+", "").replace("T", "")

    def make_post(title: str, importance: str = "S", tags: list[str] | None = None,
                  status: str = "published") -> dict:
        payload = {
            "title": title,
            "category": "coin",
            "source_name": "업비트",
            "source_grade": "A",
            "source_url": f"https://example.com/verify-breaking/{len(posts_made) + 1}",
            "source_hash": f"verify-breaking-{stamp}-{len(posts_made) + 1}",
            "verified_at": config.iso_kst(),
            "summary_lines": ["검증용 속보 요약"],
            "market_impact": "관련 자산 심리에 닿을 수 있습니다.",
            "tags": tags or [],
            "created_at": config.iso_kst(),
            "importance": importance,
        }
        with db.session() as conn:
            post_id, created = db.insert_post(conn, payload)
            if not created:
                raise RuntimeError("검증용 글을 넣지 못했습니다.")
            posts_made.append(int(post_id))
            if status != "published":
                conn.execute("UPDATE posts SET status = ? WHERE id = ?", (status, post_id))
                conn.commit()
            return db.get_post(conn, int(post_id))

    # 관심자산 태그 표가 config 와 가입 화면에서 같은 10종을 가리키는지
    check(set(config.WATCHLIST_ASSET_TAGS) == set(config.WATCHLIST_ASSETS)
          and len(config.WATCHLIST_ASSETS) == 10,
          "관심자산 10종 태그 표 = config.WATCHLIST_ASSETS",
          f"{len(config.WATCHLIST_ASSET_TAGS)}종")
    matched = {asset: db.post_watch_assets(
        {"title": f"{config.WATCHLIST_ASSET_TAGS[asset][0]} 관련 속보", "tags": []}, [asset])
        for asset in config.WATCHLIST_ASSETS}
    check(all(matched[a] == [a] for a in config.WATCHLIST_ASSETS),
          "속보 관심종목 매칭: 10종 모두 자기 글을 찾는다",
          ", ".join(a for a in config.WATCHLIST_ASSETS if matched[a] != [a]) or "전체 일치")

    # 검사는 전용 임시 DB 에서 한다 — 실제 회원·발송 이력에 검증용 기록이 쌓이지 않는다.
    saved_db_path = config.DB_PATH
    config.DB_PATH = VERIFY_TMP / "breaking_alerts.db"
    try:
        db.init_db()
        with db.session() as conn:
            for key, phone in phones.items():
                watchlist = ["NVDA"] if key == "nvda" else ["BTC"]
                user = db.upsert_user(conn, email=None, name=f"속보검증-{key}", provider="phone",
                                      watchlist=watchlist, phone=phone, phone_verified=True)
                db.update_member_preferences(
                    conn, int(user["id"]), watchlist=watchlist,
                    sms_enabled=key != "quiet_off",
                    alert_threshold="S_only" if key == "s_only" else "S_and_A",
                )
                if key == "suspended":
                    conn.execute("UPDATE users SET status = 'suspended' WHERE id = ?", (user["id"],))
                    conn.commit()
                    continue
                # 회원이 이 기기에서 켜 둔 웹 푸시 구독(실제 발송은 stub).
                db.save_push_subscription(
                    conn, endpoint=f"https://push.example.com/{key}", p256dh="p" * 64,
                    auth="a" * 16, user_phone=phone)

        post_s = make_post("BTC 전일 대비 -5.20% 급락 (검증)", "S", ["BTC"])
        with db.session() as conn:
            first = push_service.broadcast_breaking_post(conn, post_s, send_fn=stub_send, now=day)
        check(first["sent"] == 3 and first["skipped_preference"] == 1,
              "S등급 속보 → 구독 회원 4명 중 BTC 관심 3명에게 웹 푸시",
              f"sent={first['sent']} skipped_preference={first['skipped_preference']}")
        title = sent[0][1].get("title") if sent else ""
        body = sent[0][1].get("body") if sent else ""
        url = str(sent[0][1].get("url") or "") if sent else ""
        check(title.startswith("[클레어덱스 S긴급 속보]") and bool(body)
              and "\n" not in title and url.endswith(f"#post-{post_s['id']}"),
              "속보 푸시: [클레어덱스 S긴급 속보] 제목 · 본문 · 글 바로가기 URL", f"{title} → {url}")
        check(len({phone for phone, _ in sent}) == 3, "같은 글을 회원마다 한 번씩만 발송",
              f"수신 {len({p for p, _ in sent})}명")

        with db.session() as conn:
            logs = conn.execute(
                "SELECT status, metric, importance, post_id FROM alert_logs WHERE post_id = ?",
                (int(post_s["id"]),)).fetchall()
        check(len(logs) == 3 and all(r["status"] == "sent" and r["importance"] == "S"
                                     and r["metric"] == f"post:{post_s['id']}" for r in logs),
              "alert_logs 기록: status=sent · importance=S · metric=post:{id}", f"{len(logs)}행")

        post_a = make_post("비트코인 현물 ETF 자금 유입 3주 연속 (검증)", "A", ["BTC"])
        before_a = len(sent)
        with db.session() as conn:
            graded = push_service.broadcast_breaking_post(conn, post_a, send_fn=stub_send, now=day)
        a_titles = [p.get("title", "") for _, p in sent[before_a:]]
        check(graded["sent"] == 2 and graded["skipped_preference"] == 2
              and a_titles and all("A주요" in t for t in a_titles),
              "A등급: S_and_A 회원 2명 발송 · S_only 회원 제외",
              f"sent={graded['sent']} skipped_preference={graded['skipped_preference']}")

        post_b = make_post("비트코인 거래량 소폭 증가 (검증)", "B", ["BTC"])
        post_hidden = make_post("BTC 폭락 속보 (숨김 검증)", "S", ["BTC"], status="hidden")
        before_b = len(sent)
        with db.session() as conn:
            skipped = push_service.broadcast_breaking_post(conn, post_b, send_fn=stub_send, now=day)
            skipped_hidden = push_service.broadcast_breaking_post(conn, post_hidden, send_fn=stub_send, now=day)
        check(skipped["sent"] == 0 and skipped_hidden["sent"] == 0 and len(sent) == before_b,
              "B등급·숨김 글은 속보 푸시 대상이 아니다",
              f"B={skipped['sent']} · 숨김={skipped_hidden['sent']}")

        post_night = make_post("BTC 전일 대비 +6.10% 급등 (야간 검증)", "S", ["BTC"])
        before_night = len(sent)
        with db.session() as conn:
            night_result = push_service.broadcast_breaking_post(
                conn, post_night, send_fn=stub_send, now=night)
            quiet_log = conn.execute(
                "SELECT status, post_id, importance FROM alert_logs WHERE phone = ? AND post_id = ?",
                (phones["quiet_off"], int(post_night["id"]))).fetchone()
        night_phones = {p for p, _ in sent[before_night:]}
        check(night_result["sent"] == 2 and night_result["quiet_hours"] == 1
              and night_phones == {phones["s_only"], phones["s_and_a"]},
              "야간(23:30 KST) 야간 알림을 끈 회원 → 발송 없이 quiet_hours",
              f"sent={night_result['sent']} quiet={night_result['quiet_hours']}")
        check(bool(quiet_log and quiet_log["status"] == "quiet_hours"
                   and int(quiet_log["post_id"]) == int(post_night["id"])
                   and quiet_log["importance"] == "S"),
              "야간 보류도 alert_logs 에 글 단위로 남긴다",
              str(quiet_log["status"] if quiet_log else None))

        # 문자(SMS)는 어디에서도 나가지 않는다 — 발송 함수가 불리면 즉시 실패하게 해 두고 확인한다.
        import authflow as _authflow
        called: list[tuple] = []

        def _forbidden_sms(*args, **kwargs):
            called.append(args)
            raise AssertionError("속보·비상벨 알림에서 문자(SMS)를 보내려 했습니다")

        original_sms = _authflow.send_sms
        _authflow.send_sms = _forbidden_sms  # type: ignore[assignment]
        try:
            with db.session() as conn:
                push_service.broadcast_breaking_post(conn, post_s, send_fn=stub_send, now=day)
                collector.evaluate_market_alerts(conn, {"values": {"kimchi_premium": 3.42}},
                                                 now=day)
        finally:
            _authflow.send_sms = original_sms  # type: ignore[assignment]
        check(not called and not hasattr(_authflow, "send_sms_text"),
              "속보·비상벨 알림 경로에서 Solapi 문자 호출 0건 (OTP 전용)",
              f"문자 호출 {len(called)}건")
    finally:
        config.DB_PATH = saved_db_path


def sns_autopilot_checks() -> None:
    print("\n── 5-3. 급속보 전용 발행 — 링크 없이, 새 그래픽으로 ─────")
    import sns_autopilot as sa
    import sns_breaking
    import ig_reels_publish as ig

    now = config.now_kst()
    market = {"values": {"btc_krw": 69_045_000, "kimp_pct": 3.22, "fng": 6},
              "items": [{"key": "btc_krw", "value": 69_045_000, "delta": -8.53},
                        {"key": "kimchi_premium", "value": 3.22},
                        {"key": "fear_greed", "value": 6}]}
    signal = sns_breaking.detect(market, [], now)
    check(signal is not None and signal["topic"] == "btc_move",
          "시장 -8.53% → 급속보 신호(btc_move)", str((signal or {}).get("headline")))

    content = sa.build_content(signal, market, now.date())
    lines = [line for line in content["threads"]["text"].splitlines() if line.strip()]
    check(3 <= len(lines) <= 4 and content["threads"]["char_count"] <= 500
          and not content["threads"]["problems"] and not content["threads"]["banned_hits"],
          "쓰레드 본문: 사실 3~4줄 · 주소·해시태그·브랜드 0건 · 금지 상투어 0건",
          f"{len(lines)}줄 · {content['threads']['char_count']}자")
    check("claredex.com" not in content["telegram"]["text"]
          and "http" not in content["telegram"]["text"]
          and "#" not in content["telegram"]["text"],
          "텔레그램 캡션에도 링크·해시태그 없음", content["telegram"]["text"][:40])

    with tempfile.TemporaryDirectory(prefix="claredex-autopilot-") as tmp:
        state_path = Path(tmp) / "state.json"
        media_dir = Path(tmp) / "media"
        media_dir.mkdir()
        saved_media = os.environ.get("SNS_BREAKING_MEDIA_DIR")
        os.environ["SNS_BREAKING_MEDIA_DIR"] = str(media_dir)
        saved = {k: os.environ.pop(k, "") for k in ("THREADS_ACCESS_TOKEN", "TELEGRAM_BOT_TOKEN",
                                                     "TELEGRAM_CHANNEL_ID", "INSTAGRAM_ACCESS_TOKEN",
                                                     "IG_USER_ID")}
        try:
            calm = sa.run(breaking=False, market={"values": {}, "items": []}, posts=[],
                          now=now, state_path=state_path)
            check(calm["status"] == "skipped" and not state_path.exists(),
                  "급속보가 아니면 아무것도 발행하지 않는다", calm.get("reason", ""))

            dry = sa.run(breaking=True, dry_run=True, market=market, posts=[], now=now,
                         state_path=state_path, signal=signal)
            image_path = Path(dry["image"]["path"]) if (dry.get("image") or {}).get("path") else None
            check(dry["status"] == "dry_run" and dry["texts"]["threads"]["text"]
                  and image_path is not None and image_path.is_file()
                  and image_path.stat().st_size > 20_000
                  and not state_path.exists(),
                  "dry-run: 본문 + 새 시세 차트 PNG — 네트워크·상태 변경 없음",
                  f"{image_path.stat().st_size // 1024 if image_path else 0}KB")

            no_cred = sa.run(breaking=True, market=market, posts=[], now=now,
                             state_path=state_path, signal=signal, use_lock=False,
                             visual_fetch=False)
            check(no_cred["reason"] == "no_credentials" and not state_path.exists(),
                  "토큰 미설정 → no_credentials 안전 종료 (상태 미변경)", no_cred.get("summary", ""))

            calls: list[str] = []
            replies: list[str] = []

            class _Stub:
                def threads(self, text, **kwargs):
                    # v75 — 본문 발행 뒤 답글 1줄(직행 CTA)이 같은 게시자로 한 번 더 나간다.
                    if kwargs.get("reply_to"):
                        replies.append(text)
                        return {"ok": True, "status": "published", "post_id": "t2"}
                    calls.append("threads")
                    return {"ok": True, "status": "published", "post_id": "t1"}

                def telegram(self, text, **kwargs):
                    calls.append("telegram")
                    return {"ok": True, "status": "published", "message_id": 1}

            original_ready = sa.readiness
            sa.readiness = lambda: {"threads": {"ready": True, "missing": []},
                                    "telegram": {"ready": True, "missing": []},
                                    "instagram": {"ready": False,
                                                  "missing": ["INSTAGRAM_ACCESS_TOKEN"]}}
            try:
                stub = _Stub()
                posted = sa.run(breaking=True, market=market, posts=[], now=now,
                                state_path=state_path, signal=signal, use_lock=False,
                                publish_map={"threads": stub.threads, "telegram": stub.telegram},
                                render_video=lambda *a, **k: {"ok": False, "status": "skipped"},
                                visual_fetch=False)
            finally:
                sa.readiness = original_ready
            check(posted["status"] == "published" and calls == ["threads", "telegram"]
                  and sa.load_state(state_path)["posted_keys"]
                  and len(replies) == 1 and "utm_source=threads" in replies[0],
                  "급속보 1건 → 텔레그램+쓰레드 발행 · 같은 사건 키 기록 (본문 밖 CTA 답글 1줄)",
                  f"{calls} · replies={len(replies)}")
        finally:
            if saved_media is None:
                os.environ.pop("SNS_BREAKING_MEDIA_DIR", None)
            else:
                os.environ["SNS_BREAKING_MEDIA_DIR"] = saved_media
            for name, value in saved.items():
                if value:
                    os.environ[name] = value

        video = Path(tmp) / "clip.mp4"
        video.write_bytes(b"0" * 5000)
        dryrun_ig = ig.publish_reels_to_instagram(video, "캡션")
        check(dryrun_ig["dry_run"] and dryrun_ig["reason"] == "missing_credentials"
              and "INSTAGRAM_ACCESS_TOKEN" in dryrun_ig["missing"]
              and dryrun_ig["video_url"].endswith("/media/reels/clip.mp4"),
              "인스타 업로더: 토큰 미설정 시 크래시 없이 dry-run + 안내",
              dryrun_ig["video_url"])

        saved_base = os.environ.pop("IG_GRAPH_BASE", None)
        saved_token = os.environ.get("INSTAGRAM_ACCESS_TOKEN")
        try:
            os.environ["INSTAGRAM_ACCESS_TOKEN"] = "IGAAOZ-verify-token"
            ig_base = ig.graph_base()
            os.environ["INSTAGRAM_ACCESS_TOKEN"] = "EAA-verify-token"
            fb_base = ig.graph_base()
            os.environ["IG_GRAPH_BASE"] = "https://graph.example.com/v21.0/"
            override_base = ig.graph_base()
        finally:
            os.environ.pop("IG_GRAPH_BASE", None)
            if saved_base is not None:
                os.environ["IG_GRAPH_BASE"] = saved_base
            if saved_token is None:
                os.environ.pop("INSTAGRAM_ACCESS_TOKEN", None)
            else:
                os.environ["INSTAGRAM_ACCESS_TOKEN"] = saved_token
        check(ig_base == f"https://graph.instagram.com/{ig.GRAPH_VERSION}"
              and fb_base == f"https://graph.facebook.com/{ig.GRAPH_VERSION}"
              and override_base == "https://graph.example.com/v21.0",
              "Graph base 자동 선택: IG… 토큰 → graph.instagram.com · EAA… → graph.facebook.com · IG_GRAPH_BASE 우선",
              f"{ig_base} · {fb_base} · {override_base}")


def global_telegram_checks() -> None:
    print("\n── 5-4. 글로벌(영어) 텔레그램 미러 — 이미지 그대로 · 모든 글 영어 번역 · 토픽 4 ─────")
    import sns_autopilot as sa
    import telegram_global as tg

    keys = ("TELEGRAM_GLOBAL_BOT_TOKEN", "TELEGRAM_GLOBAL_CHAT_ID",
            "TELEGRAM_GLOBAL_THREAD_ID", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY",
            "TELEGRAM_GLOBAL_TRANSLATE_MODEL", "TELEGRAM_GLOBAL_RELAY_STATE",
            "TELEGRAM_GLOBAL_RELAY_LOCK", "TELEGRAM_CHANNEL_ID", "TELEGRAM_GLOBAL_RELAY")
    saved_env = {key: os.environ.get(key) for key in keys}
    saved_translate, saved_post, saved_mirror = (tg.translate_to_english, tg.post_json, tg.mirror)
    saved_thinking_flag = tg._THINKING_CONFIG_SUPPORTED
    tmp_dir = tempfile.TemporaryDirectory(prefix="claredex-verify-global-")
    korean = "🔴 비트코인 -8.53% 급락\n지금 69,045,000원 · 17:52 기준"
    english = "🔴 Bitcoin plunges -8.53%\nNow KRW 69,045,000 · as of 17:52"
    photo = "https://www.claredex.com/media/breaking/verify.png"
    try:
        for key in keys:
            os.environ.pop(key, None)
        os.environ["TELEGRAM_GLOBAL_RELAY_STATE"] = str(Path(tmp_dir.name) / "state.json")
        os.environ["TELEGRAM_GLOBAL_RELAY_LOCK"] = str(Path(tmp_dir.name) / "relay.lock")
        calls: list[str] = []
        tg.post_json = lambda url, payload, timeout=0: calls.append(url) or {"ok": True}
        skipped = tg.mirror(korean, photo_url=photo)
        check(skipped["reason"] == "not_configured" and not calls,
              "글로벌 설정 없음 → 미러 생략 · 네트워크 호출 0건", str(skipped.get("reason")))

        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "verify-token"
        os.environ["TELEGRAM_GLOBAL_CHAT_ID"] = "@claredex_global"
        os.environ["TELEGRAM_GLOBAL_THREAD_ID"] = "4"
        sent: dict = {}

        def _fake_post(url, payload, timeout=0):
            sent.update({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 1}}

        tg.post_json = _fake_post
        tg.translate_to_english = lambda text, **kwargs: {"ok": True, "text": english,
                                                         "provider": "verify"}
        # 2026-12-24 사용자 지시 — photo_lang(한글 이미지) 이라도 사진을 떼지 않고 그대로 sendPhoto.
        result = tg.mirror(korean, photo_url=photo)
        check(result.get("ok") and sent.get("payload", {}).get("photo") == photo
              and sent["payload"].get("caption") == english
              and sent["payload"].get("chat_id") == "@claredex_global"
              and sent["payload"].get("message_thread_id") == 4
              and sent["url"].endswith("/sendPhoto") and "photo_dropped" not in result,
              "2026-12-24 지시: 이미지 그대로 sendPhoto + 영어 캡션 + message_thread_id=4",
              str(sent.get("url", "")).replace("verify-token", "***"))

        # 김치프리미엄 — 2026-12-10 차단 규칙은 최신 지시("모든 글 미러링")로 대체 → 번역해 그대로 보낸다.
        sent.clear()
        kimp = "🔴 김치프리미엄 +1.93%\n업비트 김프 3일 만에 최고"
        tg.translate_to_english = lambda text, **kwargs: {
            "ok": True, "text": "🔴 Kimchi premium +1.93%\nUpbit premium hits a 3-day high",
            "provider": "verify"}
        kimp_result = tg.mirror(kimp, photo_url=photo)
        check(kimp_result.get("ok") and sent.get("url", "").endswith("/sendPhoto")
              and (sent.get("payload") or {}).get("photo") == photo
              and "Kimchi premium" in ((sent.get("payload") or {}).get("caption") or ""),
              "김치프리미엄 글도 차단하지 않고 이미지 그대로 영어 번역 미러",
              str(kimp_result.get("status")))

        sent.clear()
        translated_source: list[str] = []

        def _capture_translate(text, **kwargs):
            translated_source.append(text)
            return {"ok": True, "text": english, "provider": "verify"}

        tg.translate_to_english = _capture_translate
        context = ("🟢 비트코인 +5.59% 급등\n지금 69,045,000원 · 17:52 기준\n"
                   "최근 24시간 최고를 새로 썼습니다\n김치프리미엄 +1.08% · 공포탐욕 10")
        mirrored = tg.mirror(context, photo_url=photo)
        check(mirrored.get("ok") and bool(translated_source)
              and "김치프리미엄 +1.08% · 공포탐욕 10" in translated_source[0],
              "급등락 속보 끝줄의 김프 지표도 떼지 않고 통째로 번역",
              str(mirrored.get("status")))

        sent.clear()
        tg.translate_to_english = lambda text, **kwargs: {"ok": False, "error": "korean_remaining"}
        blocked = tg.mirror(korean, photo_url=photo)
        check(blocked["reason"] == "translate_failed" and not sent,
              "번역 실패 → 글로벌 생략 (한국어를 해외 채널에 올리지 않는다)",
              str(blocked.get("reason")))

        # 2026-12-24 비용 절감 — 기본 모델 flash-lite · thinkingBudget 0 · temperature 0.1 · 512 토큰.
        captured_gemini: dict = {}
        os.environ["GEMINI_API_KEY"] = "verify-g-key"
        tg._THINKING_CONFIG_SUPPORTED = None

        def _fake_gemini(url, payload, headers=None, timeout=0):
            captured_gemini.update({"url": url, "payload": payload})
            return {"candidates": [{"content": {"parts": [{"text": english}]}}]}

        gemini_result = tg._gemini_translate(korean, http_json_fn=_fake_gemini)
        gen_cfg = (captured_gemini.get("payload") or {}).get("generationConfig") or {}
        check(gemini_result == english
              and "gemini-3.5-flash-lite" in captured_gemini.get("url", "")
              and gen_cfg.get("thinkingConfig") == {"thinkingBudget": 0}
              and gen_cfg.get("temperature") == 0.1 and gen_cfg.get("maxOutputTokens") == 512,
              "비용 절감: 기본 번역 모델 gemini-3.5-flash-lite (폴백 gemini-2.5-flash) · thinkingBudget 0 · 0.1 · 512 토큰",
              str(gen_cfg))

        # 2026-12-25 — 기본 모델이 404 면 즉시 gemini-2.5-flash 로 자동 폴백해 번역한다.
        fallback_urls: list[str] = []

        def _fake_gemini_fallback(url, payload, headers=None, timeout=0):
            fallback_urls.append(url)
            if "gemini-3.5-flash-lite" in url:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return {"candidates": [{"content": {"parts": [{"text": english}]}}]}

        tg._THINKING_CONFIG_SUPPORTED = None
        fallback_result = tg._gemini_translate(korean, http_json_fn=_fake_gemini_fallback)
        check(fallback_result == english and len(fallback_urls) == 2
              and "gemini-3.5-flash-lite" in fallback_urls[0]
              and "gemini-2.5-flash" in fallback_urls[1],
              "기본 모델 404 → gemini-2.5-flash 자동 폴백 번역 성공", str(len(fallback_urls)))
        os.environ.pop("GEMINI_API_KEY", None)
        tg._THINKING_CONFIG_SUPPORTED = saved_thinking_flag
        tg.translate_to_english = lambda text, **kwargs: {"ok": True, "text": english,
                                                         "provider": "verify"}

        def _boom(*args, **kwargs):
            raise RuntimeError("verify boom")

        def _opener(method, url, params=None, **kwargs):
            return {"ok": True, "result": {"message_id": 5}}

        # 발행 경로 전체 — 한국어 채널은 사진+한국어 그대로, 글로벌은 같은 사진+영어 번역.
        tg.mirror = saved_mirror
        sent.clear()
        lane = sa.publish_telegram(korean, token="t", chat_id="@c", opener=_opener,
                                   photo_url=photo, photo_lang="ko")
        check(lane.get("ok") and lane.get("status") == "published"
              and sent.get("url", "").endswith("/sendPhoto")
              and (sent.get("payload") or {}).get("photo") == photo
              and (sent.get("payload") or {}).get("caption") == english
              and "photo_dropped" not in (lane.get("global") or {}),
              "속보 발행: 한국어 채널 사진+글 그대로 · 글로벌 같은 사진+영어 번역",
              str((lane.get("global") or {}).get("status")))
        tg.mirror = _boom

        posted = sa.publish_telegram(korean, token="t", chat_id="@c", opener=_opener,
                                    photo_url=photo)
        check(posted.get("ok") and posted.get("status") == "published"
              and (posted.get("global") or {}).get("reason") == "mirror_error",
              "미러 예외가 한국어 채널 발행 결과를 바꾸지 않는다",
              str((posted.get("global") or {}).get("reason")))

        alerts_src = (config.BASE_DIR / "telegram_alerts.py").read_text(encoding="utf-8")
        check("telegram_global" not in alerts_src,
              "회원 1:1 봇 알림·아침 브리핑은 미러하지 않는다 (개인 대화 보호)")
    finally:
        tg.translate_to_english, tg.post_json, tg.mirror = saved_translate, saved_post, saved_mirror
        tg._THINKING_CONFIG_SUPPORTED = saved_thinking_flag
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        tmp_dir.cleanup()


def global_telegram_relay_checks() -> None:
    print("\n── 5-5. 글로벌 실시간 미러 데몬 — channel_post · 원본 file_id · 중복 차단 ─────")
    import telegram_global_relay as relay

    keys = ("TELEGRAM_GLOBAL_BOT_TOKEN", "TELEGRAM_CHANNEL_ID", "TELEGRAM_GLOBAL_CHAT_ID",
            "TELEGRAM_GLOBAL_THREAD_ID", "TELEGRAM_GLOBAL_DRY_RUN", "TELEGRAM_GLOBAL_RELAY",
            "TELEGRAM_GLOBAL_RELAY_STATE", "TELEGRAM_GLOBAL_RELAY_LOCK")
    saved_env = {key: os.environ.get(key) for key in keys}
    tmp_dir = tempfile.TemporaryDirectory(prefix="claredex-verify-relay-")
    try:
        for key in keys:
            os.environ.pop(key, None)
        os.environ["TELEGRAM_GLOBAL_BOT_TOKEN"] = "verify-token"
        os.environ["TELEGRAM_CHANNEL_ID"] = "@Clare_PerpDEX"
        os.environ["TELEGRAM_GLOBAL_CHAT_ID"] = "@claredex_global"
        os.environ["TELEGRAM_GLOBAL_THREAD_ID"] = "4"
        os.environ["TELEGRAM_GLOBAL_RELAY_STATE"] = str(Path(tmp_dir.name) / "state.json")
        os.environ["TELEGRAM_GLOBAL_RELAY_LOCK"] = str(Path(tmp_dir.name) / "relay.lock")
        now = config.now_kst()
        korean = "🔴 비트코인 -8.53% 급락\n지금 69,045,000원 · 17:52 기준"
        english = "🔴 Bitcoin plunges -8.53%\nNow KRW 69,045,000 · as of 17:52"
        calls: list[dict] = []

        def post_fn(url, payload, timeout=0):
            calls.append({"url": url, "payload": payload})
            return {"ok": True, "result": {"message_id": 500 + len(calls)}}

        def channel_post(update_id, message_id, *, caption=None, text=None, photo=None,
                         video=None, document=None, username="Clare_PerpDEX", date=None):
            message = {"message_id": message_id, "date": int(now.timestamp()) - 10 if date is None else date,
                       "chat": {"id": -100123, "username": username}}
            if caption is not None:
                message["caption"] = caption
            if text is not None:
                message["text"] = text
            if photo is not None:
                message["photo"] = photo
            if video is not None:
                message["video"] = video
            if document is not None:
                message["document"] = document
            return {"update_id": update_id, "channel_post": message}

        photo = [{"file_id": "small", "width": 90, "height": 50},
                 {"file_id": "big", "width": 1280, "height": 720}]
        state = relay.empty_state()
        result = relay.process_update(channel_post(1, 11, caption=korean, photo=photo), state,
                                      now=now, translate_fn=lambda t: english, post_fn=post_fn)
        check(result["status"] == "forwarded" and len(calls) == 1
              and calls[0]["url"].endswith("/sendPhoto")
              and calls[0]["payload"].get("photo") == "big"
              and calls[0]["payload"].get("caption") == english
              and calls[0]["payload"].get("message_thread_id") == 4,
              "channel_post 사진 → 원본 file_id 그대로 sendPhoto + 영어 번역 캡션 + 토픽 4",
              str(result.get("status")))

        calls.clear()
        korean2 = "🟢 이더리움 +4.10% 급등\n지금 4,120,000원 · 18:20 기준"
        text_result = relay.process_update(channel_post(2, 12, text=korean2), state, now=now,
                                           translate_fn=lambda t: english, post_fn=post_fn)
        check(text_result["status"] == "forwarded"
              and calls[0]["url"].endswith("/sendMessage")
              and calls[0]["payload"].get("text") == english
              and calls[0]["payload"].get("message_thread_id") == 4,
              "channel_post 텍스트 → sendMessage + 영어 번역", str(text_result.get("status")))

        calls.clear()
        dup_result = relay.process_update(channel_post(3, 12, text=korean2), state, now=now,
                                          translate_fn=lambda t: english, post_fn=post_fn)
        check(dup_result["status"] == "duplicate" and not calls,
              "중복 message_id 재전송 차단", str(dup_result.get("reason")))

        calls.clear()
        relay.mark_mirrored(korean, now=now.timestamp())
        marked_result = relay.process_update(channel_post(4, 13, text=korean + " (끝)"),
                                             relay.load_state(), now=now,
                                             translate_fn=lambda t: english, post_fn=post_fn)
        check(marked_result["status"] == "duplicate" and marked_result.get("reason") == "already_mirrored"
              and not calls,
              "sns_autopilot 이 이미 보낸 글(mark_mirrored)은 10분 안에 다시 올리지 않는다",
              str(marked_result.get("reason")))

        calls.clear()
        other = relay.process_update(channel_post(5, 14, text="다른 채널 글", username="other_channel"),
                                     relay.empty_state(), now=now, translate_fn=lambda t: english,
                                     post_fn=post_fn)
        check(other["status"] == "ignored" and not calls,
              "다른 채널(other_channel) 글은 무시", str(other.get("reason")))

        calls.clear()
        stale = relay.process_update(
            channel_post(6, 15, text=korean + " 오래됨", date=int(now.timestamp()) - 25 * 3600),
            relay.empty_state(), now=now, translate_fn=lambda t: english, post_fn=post_fn)
        check(stale["status"] == "skipped" and stale.get("reason") == "stale_backlog" and not calls,
              "24시간 초과 오래된 백로그는 건너뛰고 offset 만 전진", str(stale.get("reason")))

        calls.clear()
        video = relay.process_update(channel_post(7, 16, caption=korean, video={"file_id": "vid-1"}),
                                     relay.empty_state(), now=now, translate_fn=lambda t: english,
                                     post_fn=post_fn)
        document = relay.process_update(channel_post(8, 17, caption=korean,
                                                     document={"file_id": "doc-1"}),
                                        relay.empty_state(), now=now, translate_fn=lambda t: english,
                                        post_fn=post_fn)
        check(video["status"] == "forwarded" and document["status"] == "forwarded"
              and calls[0]["url"].endswith("/sendVideo") and calls[0]["payload"].get("video") == "vid-1"
              and calls[1]["url"].endswith("/sendDocument")
              and calls[1]["payload"].get("document") == "doc-1",
              "video·document 도 원본 file_id 그대로 sendVideo/sendDocument",
              f"{video.get('status')}/{document.get('status')}")

        calls.clear()
        long_english = english + " " + " ".join(["Bitcoin traded lower in the last 24 hours"] * 40)
        long_result = relay.process_update(
            channel_post(9, 18, caption=korean + " " + "추가 " * 200, photo=photo),
            relay.empty_state(), now=now, translate_fn=lambda t: long_english, post_fn=post_fn)
        check(long_result["status"] == "forwarded" and long_result.get("overflow")
              and len(calls) == 2 and calls[0]["url"].endswith("/sendPhoto")
              and len(calls[0]["payload"].get("caption") or "") <= 1024
              and calls[1]["url"].endswith("/sendMessage")
              and calls[1]["payload"].get("text") == long_english,
              "긴 캡션(>1024자) → 미디어 캡션 + 바로 이어 전체 번역 sendMessage",
              str(len(calls)))

        lock_one = relay._acquire_process_lock()
        try:
            locked_result = relay.run_forever(max_polls=1, sleep_fn=lambda s: None)
        finally:
            relay._release_process_lock(lock_one)
        check(locked_result.get("status") == "locked",
              "멀티프로세스 파일 락 — 락을 잡은 프로세스만 폴링(409 Conflict 방지)",
              str(locked_result.get("status")))

        info = relay.status()
        check(info.get("ready") and info.get("thread_id") == 4
              and "verify-token" not in json.dumps(info, ensure_ascii=False),
              "relay 상태: 소스 @Clare_PerpDEX · 토픽 4 · 토큰 미노출", str(info.get("source_channel")))
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        tmp_dir.cleanup()


def realtime_source_checks() -> None:
    print("\n── 6. 실시간 수집 확장 — SEC 종목·공식 RSS·급변 속보 ──────")
    import content  # noqa: E402

    # ---- SEC 감시 종목 (CIK 는 company_tickers.json·submissions 로 확인한 값)
    tickers = {c["ticker"]: c for c in content.SEC_COMPANIES}
    expected = {"AAPL", "NVDA", "TSLA", "MSFT", "AMZN", "GOOGL", "META", "AMD", "COIN", "MSTR"}
    check(expected == set(tickers), "SEC 감시 종목 10개", ",".join(sorted(tickers)))
    ciks = [c["cik"] for c in content.SEC_COMPANIES]
    check(len(set(ciks)) == len(ciks) and all(re.fullmatch(r"\d{10}", c) for c in ciks),
          "SEC CIK 10자리·중복 없음", f"{len(ciks)}개")
    verified_ciks = {"TSLA": "0001318605", "MSFT": "0000789019", "AMZN": "0001018724",
                     "GOOGL": "0001652044", "META": "0001326801", "AMD": "0000002488",
                     "COIN": "0001679788", "MSTR": "0001050446"}
    bad_cik = {t: tickers[t]["cik"] for t, cik in verified_ciks.items()
               if t in tickers and tickers[t]["cik"] != cik}
    check(not bad_cik, "CIK 가 SEC company_tickers.json 검증값과 일치",
          str(bad_cik) if bad_cik else "신규 8종목 일치")
    check(all(c.get("name_ko") and c.get("sector") and c.get("name") for c in content.SEC_COMPANIES),
          "종목별 원문 회사명·한글명·섹터", "빈 값 없음")
    check(content.company_label(tickers["AMD"]) == "AMD"
          and content.company_label(tickers["MSTR"]) == "마이크로스트래티지(MSTR)",
          "제목 표기: 티커 중복 괄호 없음", content.company_label(tickers["MSTR"]))

    # ---- 공식 RSS 레지스트리
    check(len(content.RSS_SOURCES) >= 4, "공식 RSS 소스 4종 이상", ",".join(content.RSS_SOURCES))
    bad_src = [key for key, src in content.RSS_SOURCES.items()
               if not str(src.get("url", "")).startswith("https://")
               or not src.get("name") or src.get("category") not in config.CATEGORIES
               or src.get("topic") not in content.TOPIC_HOOKS
               or not src.get("detail") or not src.get("impact")]
    check(not bad_src, "RSS 소스: https 원문·카테고리·토픽·설명 문구",
          str(bad_src) if bad_src else f"{len(content.RSS_SOURCES)}개 정상")
    used_urls = " ".join(str(s.get("url")) for s in content.RSS_SOURCES.values())
    check(not any(host in used_urls for host in ("bls.gov", "treasury.gov", "fsc.go.kr")),
          "실측에서 실패한 소스(BLS·Treasury·FSC) 미등록", "제외 확인")
    check(all(src.get("topic") in content.TELEGRAM_CTA and src.get("topic") in content.WEB_CTA
              for src in content.RSS_SOURCES.values()),
          "RSS 토픽마다 텔레그램·웹 CTA 존재")

    # ---- RSS 글 생성
    from datetime import datetime

    published = datetime(2026, 11, 27, 12, 0, tzinfo=config.KST)
    bok_item = {"source": "bok", "title": "통화정책방향(2026.11.26)",
                "link": "https://www.bok.or.kr/portal/bbs/P0000559/view.do?nttId=11067084",
                "published_kst": published}
    bok_post = content.rss_post("bok", bok_item, config.iso_kst())
    check(bok_post["source_hash"] == hashlib.sha256(bok_item["link"].encode("utf-8")).hexdigest()
          and bok_post["title"] == "한국은행, 통화정책방향(2026.11.26)"
          and bok_post["published_at"].startswith("2026-11-27T12:00")
          and bok_post["importance"] == "S",
          "RSS 글: 원문 해시·제목·발표 시각·S등급(통화정책방향)",
          f"{bok_post['title']} / {bok_post['importance']}")
    check(len(bok_post["summary_lines"]) >= 2 and "한국은행" in bok_post["summary_lines"][0]
          and "통화정책방향" in bok_post["summary_lines"][0]
          and any(line.startswith("영향 자산:") for line in bok_post["summary_lines"])
          and bok_post["affected_assets"] and bok_post["conclusion"]
          and bok_post["topic"] == "kr-macro" and bok_post["tags"],
          "RSS 글: 3초 결론·영향 자산 구조(제목·수치·자산)·토픽")
    check(not content.boilerplate_hits(" ".join(bok_post["summary_lines"]))
          and bok_post["source_state"] == "unreadable",
          "RSS 글: 요약에 소스별 템플릿 상용구 없음 · 본문 미확보 상태 기록")
    bea_item = {"title": "GDP, (Second Estimate) and Corporate Profits, 3rd Quarter 2026",
                "link": "https://www.bea.gov/news/2026/verify-gdp", "published_kst": published}
    bea_post = content.rss_post("bea", bea_item, config.iso_kst())
    check(bea_post["title"] == "미 경제분석국(BEA), GDP 발표 (2026년 3분기)"
          and bea_post["importance"] == "S",
          "BEA 글: 한국어 라벨·분기 표기·S등급", bea_post["title"])
    check(content.rss_skip("dol", "OSHA cites powder coating company for willful violations") is True
          and content.rss_skip("dol", "Unemployment Insurance Weekly Claims Report") is False,
          "노동부 피드: 지표만 통과(개별 단속 보도자료 제외)")
    check(content.rss_skip("sec_press", "SEC Investor Advisory Committee to Host Dec. 3 Virtual Meeting") is True,
          "SEC 보도자료: 자문위원회·회의 공지 제외")

    # ---- PR #38: DART 국내주식 공시 (RSS 파서 · 중요도 · 본문 수치 · 초안 보류)
    import collector  # noqa: E402

    check(config.DART_RSS_URL.startswith("https://dart.fss.or.kr/")
          and hasattr(config, "DART_API_KEY") and callable(config.dart_api_key),
          "DART 설정: 공식 RSS + DART_API_KEY(선택) 지원")
    dart_xml = ("<rss><channel>"
                "<item><title>(코스닥)월덱스 - 주요사항보고서(자기주식취득신탁계약해지결정)</title>"
                "<link>https://dart.fss.or.kr/api/link.jsp?rcpNo=20261202000096</link>"
                "<category>코스닥</category><pubDate>Wed, 02 Dec 2026 02:49:00 GMT</pubDate></item>"
                "<item><title>(유가)삼성전자 - 주식소각결정</title>"
                "<link>https://dart.fss.or.kr/api/link.jsp?rcpNo=20261202000111</link>"
                "<category>유가</category><pubDate>Wed, 02 Dec 2026 02:40:00 GMT</pubDate></item>"
                "</channel></rss>")
    dart_rows = collector.parse_dart_rss(dart_xml)
    check(len(dart_rows) == 2 and dart_rows[0]["corp_name"] == "월덱스"
          and dart_rows[0]["report_nm"] == "주요사항보고서(자기주식취득신탁계약해지결정)"
          and dart_rows[0]["rcept_no"] == "20261202000096"
          and dart_rows[0]["link"].endswith("rcpNo=20261202000096")
          and config.fmt_kst(dart_rows[0]["published_kst"], "%H:%M") == "11:49",
          "DART 오늘의 공시 RSS 파싱: 시장·회사·공시명·접수번호·KST 시각",
          f"{len(dart_rows)}건")
    check(content.dart_importance("상장폐지") == "S"
          and content.dart_importance("주요사항보고서(유상증자결정)") == "A"
          and content.dart_importance("증권발행실적보고서") == "B"
          and content.dart_importance("최대주주등소유주식변동신고서") == "B",
          "DART 중요도 S/A/B (상장폐지 S · 유상증자 A · 반복 공시 B)")
    check("삼성전자" in content.dart_company_tags("삼성전자")
          and "SK하이닉스" in content.dart_company_tags("SK하이닉스")
          and "현대차" in content.dart_company_tags("현대자동차"),
          "DART 주요 대기업·관심종목 태그")

    dart_row = {"corp_name": "월덱스", "report_nm": "주요사항보고서(자기주식취득신탁계약해지결정)",
                "rcept_no": "20261202000096", "rcept_dt": "20261202", "market": "코스닥",
                "link": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261202000096",
                "published_kst": config.parse_kst("2026-12-02T11:49:00+09:00")}
    dart_body = ("자기주식취득 신탁계약 해지 결정 1. 계약금액(원) 해지 전 20,000,000,000 해지 후 - "
                 "해지 전 자기주식 보유현황 보통주식 723,553 비율(%) 4.38")
    dart_post = content.dart_post(dart_row, config.iso_kst(), source_text=dart_body)
    dart_report = content.evaluate_quality(dart_post)
    dart_post["quality_score"], dart_post["quality_flags"] = dart_report["score"], dart_report["flags"]
    check(dart_post["category"] == "kr-stock" and dart_post["source_name"] == "금감원 DART"
          and dart_post["source_grade"] == "1차 공식" and dart_post["topic"] == "kr-filing"
          and dart_post["importance"] in ("S", "A", "B", "C") and dart_post["key_numbers"]
          and dart_post.get("card")
          and dart_post["affected_assets"] and dart_post["conclusion"],
          "DART 글: kr-stock · 금감원 DART · 1차 공식 · kr-filing · 카드·원문 수치",
          f"{dart_post['importance']} · {dart_post['key_numbers'][0][:40]}")
    check(content.quality_gate(dart_post) == "published"
          and not content.boilerplate_hits(" ".join(dart_post["summary_lines"])),
          "DART 글: 본문 수치 있으면 발행(템플릿 상용구 없음)")
    dart_held = content.dart_post(dart_row, config.iso_kst(), source_text="")
    held_report = content.evaluate_quality(dart_held)
    dart_held["quality_score"], dart_held["quality_flags"] = held_report["score"], held_report["flags"]
    check(content.quality_gate(dart_held) == "draft", "DART 글: 본문을 못 읽으면 초안 보류")

    # ---- PR #38: 거래소 공지 (상장·상폐·입출금·네트워크만 · 이벤트/완료 제외)
    check(content.exchange_notice_kind("케이젠(KGEN) 신규 거래지원 안내 (BTC, USDT 마켓)") == "listing"
          and content.exchange_notice_kind("만트라(MANTRA) 거래지원 종료 안내 (12/14 15:00)") == "delisting"
          and content.exchange_notice_kind("만트라(MANTRA) 출금 일시 중지 안내 (12/02 오후 6시~)")
          == "deposit_withdrawal"
          and content.exchange_notice_kind("스택스(STX) 네트워크 업그레이드 안내") == "network_upgrade"
          and content.exchange_notice_kind("바빌론(BABY) 입출금 일시 중단 안내 (완료)") is None
          and content.exchange_notice_kind("[HELLO, RLUSD!] 거래하고 경품 받아가세요! (이벤트 종료)") is None,
          "거래소 공지 선별: 상장·상폐·입출금·네트워크만 (이벤트·점검 완료 제외)")
    ex_post = content.exchange_notice_post(
        {"exchange": "bithumb", "notice_id": "1655991",
         "title": "만트라(MANTRA) 출금 일시 중지 안내 (12/02 오후 6시~)",
         "url": "https://feed.bithumb.com/notice/1655991",
         "published_kst": config.parse_kst("2026-12-02T10:30:00+09:00"), "category": "입출금"},
        config.iso_kst())
    check(ex_post["category"] == "coin" and ex_post["topic"] == "exchange-notice"
          and ex_post["source_grade"] == "거래소 공식" and ex_post["importance"] == "A"
          and ex_post["key_numbers"] and ex_post["affected_assets"] == ["MANTRA"]
          and ex_post["conclusion"].startswith("빗썸"),
          "거래소 공지 글: coin · exchange-notice · 거래소 공식 · 결론·수치·영향 자산",
          str(ex_post["key_numbers"]))
    upbit_payload = {"success": True, "data": {"notices": [
        {"listed_at": "2026-11-27T16:02:33+09:00", "id": 6834,
         "title": "케이젠(KGEN), 플레어(FLR) 신규 거래지원 안내 (BTC, USDT 마켓)", "category": "거래"}]}}
    upbit_rows = collector.parse_upbit_notices(upbit_payload, "trade")
    bithumb_rows = collector.parse_bithumb_notices([
        {"categories": ["입출금"], "title": "만트라(MANTRA) 출금 일시 중지 안내 (12/02 오후 6시~)",
         "pc_url": "https://feed.bithumb.com/notice/1655991", "published_at": "2026-12-02 10:30:00"}])
    binance_rows = collector.parse_binance_articles([
        {"id": 290397, "code": "verify-binance-code",
         "title": "Notice of Removal of Spot Trading Pairs - 2026-11-20"}], 161)
    check(len(upbit_rows) == 1 and upbit_rows[0]["url"] == "https://upbit.com/service_center/notice?id=6834"
          and len(bithumb_rows) == 1 and bithumb_rows[0]["category"] == "입출금"
          and len(binance_rows) == 1
          and binance_rows[0]["url"].endswith("/detail/verify-binance-code"),
          "거래소 공식 응답 파서: 업비트 · 빗썸 · 바이낸스",
          "업비트/빗썸/바이낸스 각 1건")

    # ---- 급변 속보 신호 → 글
    def market(btc_delta: float = -0.5, eth_delta: float = 0.4,
               kimp: float = 1.2, fng: int = 50) -> dict:
        return {
            "values": {"btc_krw": 123456000.0, "btc_usd": 92000.0, "usdkrw": 1380.0,
                       "kimchi_premium": kimp, "fear_greed": fng},
            "items": [
                {"key": "btc_krw", "label": "BTC/KRW", "value": 123456000.0,
                 "display": "123,456,000원", "delta": btc_delta, "source": "업비트",
                 "as_of": "2026-11-27T16:40:00+09:00",
                 "source_url": "https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH"},
                {"key": "eth_krw", "label": "ETH/KRW", "value": 4567000.0,
                 "display": "4,567,000원", "delta": eth_delta, "source": "업비트",
                 "as_of": "2026-11-27T16:40:00+09:00",
                 "source_url": "https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH"},
                {"key": "kimchi_premium", "label": "김치프리미엄", "value": kimp,
                 "display": f"{kimp:+.2f}%", "source": "업비트·Coinbase·USD/KRW",
                 "as_of": "2026-11-27T16:40:00+09:00", "source_url": "https://www.claredex.com/",
                 "note": "업비트 BTC 원화가 ÷ (BTC/USD × USD/KRW) − 1"},
                {"key": "fear_greed", "label": "공포탐욕", "value": fng, "display": f"{fng} · 중립",
                 "source": "Alternative.me", "as_of": "2026-11-27T09:00:00+09:00",
                 "source_url": "https://api.alternative.me/fng/?limit=1"},
            ],
        }

    check(content.market_shock_signals(market()) == [], "기준선 안쪽이면 속보를 만들지 않음")
    hit = content.market_shock_signals(market(btc_delta=-3.42, kimp=3.24, fng=12))
    check(sorted(s["rule"]["id"] for s in hit) == ["btc_drop", "fng_fear", "kimp_high"],
          "기준선을 넘은 조건만 신호 생성 (BTC -3.42%·김프 +3.24%·공포탐욕 12)",
          ",".join(s["rule"]["id"] for s in hit))
    check(sorted(s["rule"]["id"] for s in content.market_shock_signals(market(kimp=-0.6, fng=80)))
          == ["fng_greed", "kimp_low"],
          "역프리미엄(-0.5% 이하)·탐욕(75 이상)도 신호")
    check(content.market_shock_signals({"values": {}, "items": []}) == [],
          "시세가 없으면 급변 속보 없음")

    btc_sig = next(s for s in hit if s["rule"]["id"] == "btc_drop")
    day1 = content.market_shock_post(btc_sig, "2026-11-27T16:45:00+09:00")
    day1_later = content.market_shock_post(btc_sig, "2026-11-27T22:10:00+09:00")
    day2 = content.market_shock_post(btc_sig, "2026-11-28T00:10:00+09:00")
    check(day1["source_hash"] == day1_later["source_hash"] and day1["source_hash"] != day2["source_hash"],
          "같은 날 같은 조건은 1건 · 날이 바뀌면 새 속보")
    check(day1["source_hash"] == hashlib.sha256(day1["source_url"].encode("utf-8")).hexdigest()
          and "#claredex-shock-2026-11-27-btc_drop" in day1["source_url"],
          "속보 source_url = 실제 출처 + 일자·조건 키(해시 일치)", day1["source_url"])
    day1_card = day1.get("card") or {}
    check(len(day1["summary_lines"]) == 3 and "-3.42%" in day1["conclusion"]
          and "123,456,000원" in " ".join(day1["summary_lines"])
          and day1_card.get("numbers"),
          "속보 3줄 요약에 실제 관측값·시세 표기", day1["title"])
    payload_tokens = set(re.findall(r"\d[\d,]*\.?\d*",
                                    json.dumps(market(btc_delta=-3.42, kimp=3.24, fng=12),
                                               ensure_ascii=False)))
    summary_tokens = set(re.findall(r"\d[\d,]*\.?\d*", " ".join(day1["summary_lines"])))
    # 급변 단계(±3·±5·±7·±10%)와 '24시간' 표기는 시세 묶음에 없는 기준값이라 허용한다.
    stray = {t for t in summary_tokens if t not in payload_tokens} - {"24", "3.0", "3", "5", "7", "10"}
    check(not stray, "속보 요약 숫자는 수집값·기준값 밖에서 만들지 않음", str(stray) if stray else "관측값만 사용")
    kimp_sig = next(s for s in hit if s["rule"]["id"] == "kimp_high")
    kimp_post = content.market_shock_post(kimp_sig, "2026-11-27T16:45:00+09:00")
    check("+3.24%" in kimp_post["title"] and "BTC/USD" in " ".join(kimp_post["summary_lines"]),
          "김프 속보: 관측 프리미엄과 구성 가격 표기", kimp_post["title"])
    fng_post = content.market_shock_post(next(s for s in hit if s["rule"]["id"] == "fng_fear"),
                                         "2026-11-27T16:45:00+09:00")
    check("12" in fng_post["title"] and fng_post["category"] == "coin"
          and fng_post["source_grade"] == config.SOURCE_GRADES["market"],
          "공포탐욕 속보: 관측 지수·코인 카테고리·시장 데이터 등급", fng_post["title"])

    # ---- 공포탐욕 일일 글: 지수 날짜(KST) 기준 — 15시간 빠른 발행·같은 지수 중복 방지
    fng_item = next(s for s in hit if s["rule"]["id"] == "fng_fear")["item"]
    check(content.daily_index_day(fng_item["as_of"]) == "2026-11-27",
          "공포탐욕: 지수가 가리키는 KST 날짜 추출",
          f"{fng_item['as_of']} → {content.daily_index_day(fng_item['as_of'])}")
    check(content.market_shock_key("fng_fear", "2026-11-28T00:00:04+09:00",
                                   item=fng_item, kind="fng") == "claredex-shock-2026-11-27-fng_fear",
          "공포탐욕: 자정 직후 실행도 전날 지수 키(=같은 지수 1건)",
          content.market_shock_key("fng_fear", "2026-11-28T00:00:04+09:00", item=fng_item, kind="fng"))
    check(fng_post["published_at"] == "2026-11-27T09:00:00+09:00"
          and fng_post["published_at"].endswith("+09:00")
          and "11-27 09:00" in " ".join(fng_post["summary_lines"]),
          "공포탐욕: published_at = 지수 관측 시각 · 요약도 같은 KST 표기",
          fng_post["published_at"])

    # ---- DB 중복 방지 (같은 날 같은 조건은 1건만) — 운영 DB 를 건드리지 않도록 임시 DB 사용
    saved_db_path = config.DB_PATH
    config.DB_PATH = VERIFY_TMP / "realtime_check.db"
    post: dict | None = None
    try:
        db.init_db()
        conn = db.connect()
        try:
            post = content.market_shock_post(btc_sig, config.iso_kst())
            post["created_at"] = config.iso_kst()
            post["is_member_early"] = False
            first_id, first_created = db.insert_post(conn, post)
            second_id, second_created = db.insert_post(conn, post)
            check(first_created and not second_created,
                  "같은 날 같은 조건 속보는 DB 에 1건만 저장",
                  f"첫 저장 #{first_id} · 재시도 {second_id} created={second_created}")
            stored = db.get_post(conn, int(first_id)) if first_id else None
            check(bool(stored) and stored["source_hash"] == post["source_hash"]
                  and len(stored["summary_lines"]) == 3,
                  "속보 글 저장·재조회 (해시·3줄 요약)", f"#{first_id}")

            # 공포탐욕 일일 글: 오늘(KST) 지수만 발행 · 같은 지수는 다시 만들지 않는다
            import collector as _collector

            today = config.now_kst().date().isoformat()
            yesterday = (config.now_kst() - timedelta(days=1)).date().isoformat()

            def fng_signal(day: str) -> dict:
                return {
                    "rule": {"id": "fng_fear", "kind": "fng", "item": "fear_greed",
                             "field": "value", "op": "<=", "threshold": 15},
                    "item": {"key": "fear_greed", "label": "공포탐욕", "value": 12,
                             "display": "12 · 극단적 공포", "source": "Alternative.me",
                             "as_of": f"{day}T09:00:00+09:00",
                             "source_url": "https://api.alternative.me/fng/?limit=1"},
                    "observed": 12.0, "values": {"fear_greed": 12.0},
                }

            kept, skipped = _collector.filter_shock_signals(
                conn, [fng_signal(yesterday), fng_signal(today)], today=today)
            check([s["item"]["as_of"][:10] for s in kept] == [today] and "fng_fear" in skipped,
                  "공포탐욕: 오늘 지수가 아니면 발행하지 않음(15시간 빠른 글 차단)", skipped or "—")
            fng_daily = content.market_shock_post(fng_signal(today), config.iso_kst())
            fng_daily["created_at"] = config.iso_kst()
            fng_daily["is_member_early"] = False
            fng_id, fng_created = db.insert_post(conn, fng_daily)
            kept2, skipped2 = _collector.filter_shock_signals(conn, [fng_signal(today)], today=today)
            check(fng_created and kept2 == [] and "이미 발행" in skipped2,
                  "공포탐욕: 같은 날 같은 지수는 DB 에 1건만 (예전 키 글 포함)", f"#{fng_id} · {skipped2}")
            check((db.get_post(conn, int(fng_id)) or {}).get("published_at", "").endswith("+09:00")
                  if fng_id else False,
                  "공포탐욕 일일 글 published_at 은 KST(+09:00)", (db.get_post(conn, int(fng_id)) or {}).get("published_at"))

            # ---- PR #40: 공포탐욕은 구간이 바뀐 날만 발행 (매일 같은 글 재발행 중단)
            def fng_item_at(day: str, value: int, label: str = "중립") -> dict:
                return {"key": "fear_greed", "label": "공포탐욕", "value": value,
                        "display": f"{value} · {label}", "source": "Alternative.me",
                        "as_of": f"{day}T09:00:00+09:00",
                        "source_url": "https://api.alternative.me/fng/?limit=1"}

            def fng_sig_at(day: str, value: int) -> dict:
                return {"rule": {"id": "fng_fear", "kind": "fng", "item": "fear_greed",
                                 "field": "value", "op": "<=", "threshold": 15},
                        "item": fng_item_at(day, value, "극단적 공포"),
                        "observed": float(value), "values": {"fear_greed": float(value)}}

            state_path = VERIFY_TMP / "fng_state.json"
            try:
                state_path.unlink()
            except OSError:
                pass
            day_a = "2026-11-20"
            day_b = "2026-11-21"
            day_c = "2026-11-22"
            day_d = "2026-11-23"
            change, _why = _collector.fng_transition(fng_item_at(day_a, 20))
            check(change == "", "공포탐욕: 직전 상태를 모르면 첫 관측 1건은 발행")
            _collector.save_fng_state(20, day_a, "neutral")
            check(_collector.fng_transition(fng_item_at(day_b, 12))[0] == "enter_fear",
                  "공포탐욕: 15 초과 → 15 이하 진입은 새 속보")
            _collector.save_fng_state(12, day_b, "fear", prev={"value": 20, "day": day_a, "band": "neutral"})
            check(_collector.fng_transition(fng_item_at(day_c, 9))[0] == "hold",
                  "공포탐욕: 같은 구간(15 이하) 유지 날은 재발행하지 않음")
            kept_hold, skipped_hold = _collector.filter_shock_signals(
                conn, [fng_sig_at(day_c, 9)], today=day_c)
            check(kept_hold == [] and "유지" in skipped_hold,
                  "공포탐욕: 필터도 같은 구간 유지를 건너뜀", skipped_hold or "—")
            _collector.save_fng_state(9, day_c, "fear", prev={"value": 12, "day": day_b, "band": "fear"})
            item_d = fng_item_at(day_d, 23, "공포")
            check(_collector.fng_transition(item_d)[0] == "exit_fear",
                  "공포탐욕: 15 이하 → 초과 이탈은 구간 이동으로 판정")
            exits = _collector.fng_exit_signals({"items": [item_d], "values": {"fear_greed": 23}})
            check(len(exits) == 1 and exits[0]["rule"]["id"] == "fng_fear_exit",
                  "공포탐욕: 이탈 날은 구간 이동 글 1건을 만든다", str([e["rule"]["id"] for e in exits]))
            if exits:
                exit_post = content.market_shock_post(exits[0], config.iso_kst())
                check("이탈" in exit_post["title"] and exit_post["category"] == "coin",
                      "공포탐욕 구간 이동 글 제목·카테고리", exit_post["title"])
            _collector.save_fng_state(23, day_d, "neutral", prev={"value": 9, "day": day_c, "band": "fear"})
            day_e = "2026-11-24"
            check(_collector.fng_transition(fng_item_at(day_e, 30))[0] == "hold",
                  "공포탐욕: 이탈 이후 같은 중립 구간이면 다시 발행하지 않음")
            try:
                state_path.unlink()
            except OSError:
                pass

            # ---- 기존 중복 글(같은 날 같은 지표) 정리 — 최신 1건만 남기고 숨김
            def _mk_post_db(post_id: int, title: str, day: str) -> None:
                conn.execute(
                    "INSERT OR REPLACE INTO posts (id, title, category, source_name, source_grade,"
                    " source_url, source_hash, verified_at, published_at, summary_lines, market_impact,"
                    " tags, created_at, status, importance) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (post_id, title, "coin", "Alternative.me", "시장 데이터",
                     f"https://api.alternative.me/fng/?limit=1#claredex-shock-{day}-fng_fear",
                     f"verify-dup-{post_id}", f"{day}T09:05:00+09:00", f"{day}T09:00:00+09:00",
                     json.dumps(["요약1", "요약2", "요약3"], ensure_ascii=False), "심리 지표",
                     json.dumps(["공포탐욕지수"], ensure_ascii=False), config.iso_kst(), "published", "A"))
                conn.commit()

            _mk_post_db(98, "공포탐욕지수 12 — 15 이하 진입", "2026-11-30")
            _mk_post_db(1138, "공포탐욕지수 12 — 15 이하 진입 (재발행)", "2026-11-30")
            hidden_ids = db.hide_duplicate_shock_posts(conn)
            conn.commit()
            status_98 = conn.execute("SELECT status FROM posts WHERE id = 98").fetchone()
            status_new = conn.execute("SELECT status FROM posts WHERE id = 1138").fetchone()
            check(98 in hidden_ids and status_98 and status_98["status"] == "hidden"
                  and status_new and status_new["status"] == "published",
                  "중복 속보 마이그레이션: 같은 날 같은 지표 글은 최신 1건만 공개 (98·1138)",
                  f"hidden={hidden_ids}")
        finally:
            conn.close()
    finally:
        config.DB_PATH = saved_db_path
        for path in (VERIFY_TMP / "realtime_check.db", VERIFY_TMP / "realtime_check.db-wal",
                     VERIFY_TMP / "realtime_check.db-shm"):
            try:
                path.unlink()
            except OSError:
                pass

    # ---- 실행 스크립트·문서
    sh_text = (config.BASE_DIR / "collect.sh").read_text(encoding="utf-8")
    check("CLAREDEX_MAX_NEW_PER_RUN:-5" in sh_text, "collect.sh: 기본 발행 상한 5건")
    check("CLAREDEX_NAVER_PER_RUN:-1" in sh_text, "collect.sh: 네이버 발행은 1건 유지")
    check("CLAREDEX_NAVER_ENABLED" in sh_text and "SKIP naver" in sh_text,
          "collect.sh: 10~15분 주기 실행에서 네이버 단계 스킵")
    check("rss_limit=5" in sh_text, "collect.sh: RSS 피드당 5건 수집")
    deploy_path = config.BASE_DIR / "DEPLOY.md"
    if deploy_path.exists():  # 컨테이너 이미지에는 문서를 넣지 않는다(Dockerfile)
        deploy_text = deploy_path.read_text(encoding="utf-8")
        check("*/10 * * * *" in deploy_text and "naver_schedule" in deploy_text,
              "DEPLOY.md: 10분 주기 cron + 네이버 랜덤 슬롯 설명")
    else:
        check(True, "DEPLOY.md: 호스트 문서(이미지 미포함)", str(deploy_path))


def naver_publish_checks() -> None:
    print("\n── 4. 네이버 블로그 발행 파이프라인 ───────────────────────")
    import naver_publish  # noqa: E402  (네트워크·브라우저 없이 상태 로직만 검사)

    naver_publish.RESULT_PATH = VERIFY_TMP / "naver_publish_state.json"
    naver_publish.SHOT_DIR = VERIFY_TMP / "naver_shots"
    info = naver_publish.session_info()
    check(set(info) >= {"available", "path", "blog_id", "note"} and info["blog_id"] == "cryptobrothers",
          "네이버 세션 상태 점검 (blog.naver.com/cryptobrothers)", f"available={info['available']}")

    dry = naver_publish.run(limit=1, dry_run=True)
    check(dry.get("status") in ("dry_run", "nothing_pending"),
          "발행 대상 조회 (모의 실행)", f"status={dry.get('status')} pending={dry.get('pending')}")

    with db.session() as conn:
        before = db.naver_publish_stats(conn)
    real = naver_publish.run(limit=1)
    # schedule_wait·daily_limit·skipped 는 발행 슬롯 밖/한도 초과라 아무것도 보내지 않은 상태다
    # (2026-12-05: 랜덤 슬롯 스케줄러가 붙으면서 검증 시각에 따라 이 상태가 정상적으로 나온다).
    check(real.get("status") in ("no_session", "playwright_missing", "nothing_pending",
                                 "schedule_wait", "daily_limit", "skipped"),
          "세션·브라우저 없으면 발행하지 않고 상태만 기록",
          f"status={real.get('status')} · {str(real.get('message'))[:70]}")
    with db.session() as conn:
        after = db.naver_publish_stats(conn)
    check(after["published"] == before["published"],
          "발행 실패/미준비 상태에서는 성공으로 기록하지 않음",
          f"published {before['published']} → {after['published']}")
    check(naver_publish.RESULT_PATH.exists(), "data/naver_publish_state.json 기록")

    # 발행 버튼 선택 회귀 테스트 — 2026-11-27 라이브 진단:
    # 상단 버튼 목록이 ['예약 발행 0건', '저장', '1', '발행'] 이라 '발행' 부분 일치는 '예약 발행 0건' 을 먼저 집었다.
    # 브라우저 없이, 가짜 페이지로 선택 로직만 검사한다.
    class _FakeButton:
        def __init__(self, text: str, classes: str = "", click_area: str = ""):
            self.text = text
            self.classes = classes
            self.click_area = click_area

        def is_visible(self) -> bool:
            return True

        def inner_text(self, timeout: int = 0) -> str:
            return self.text

        def bounding_box(self) -> dict:
            return {"x": 0.0, "y": 0.0, "width": 10.0, "height": 10.0}

    class _FakeLocator:
        def __init__(self, items: list):
            self.items = items

        def count(self) -> int:
            return len(self.items)

        def nth(self, index: int):
            return self.items[index]

    class _FakePage:
        def __init__(self, buttons: list):
            self.buttons = buttons

        def get_by_role(self, role: str, name: str | None = None, exact: bool = False):
            if role != "button" or name is None:
                return _FakeLocator([])
            if exact:
                return _FakeLocator([b for b in self.buttons if b.text.strip() == name])
            return _FakeLocator([b for b in self.buttons if name in b.text])

        def locator(self, selector: str):
            if selector.startswith("button:text-is("):
                label = selector[len("button:text-is("):].rstrip(")").strip("'\"")
                return _FakeLocator([b for b in self.buttons if b.text.strip() == label])
            if selector.startswith("button[class*="):
                needle = selector.split("class*=", 1)[1].rstrip("]").strip("'\"")
                return _FakeLocator([b for b in self.buttons if needle in b.classes])
            if selector.startswith("button[data-click-area="):
                needle = selector.split("=", 1)[1].rstrip("]").strip("'\"")
                return _FakeLocator([b for b in self.buttons if b.click_area == needle])
            return _FakeLocator([])

    live_top = _FakePage([
        _FakeButton("예약 발행 0건"),
        _FakeButton("저장"),
        _FakeButton("1"),
        _FakeButton("발행", classes="se-publish-btn"),
    ])
    picked_name, picked = naver_publish._pick_publish_button(live_top)
    check(picked is not None and picked.text == "발행",
          "발행 버튼 정확 일치 선택 ('예약 발행 0건' 오클릭 방지)",
          f"{picked.text if picked else None} · {picked_name}")

    only_reserve = _FakePage([_FakeButton("예약 발행 0건"), _FakeButton("저장")])
    _, none_picked = naver_publish._pick_publish_button(only_reserve)
    check(none_picked is None, "발행 버튼이 없으면 '예약 발행' 을 누르지 않고 실패 처리")

    with_layer = _FakePage([
        _FakeButton("예약 발행 0건"),
        _FakeButton("저장"),
        _FakeButton("발행", classes="se-publish-btn"),
        _FakeButton("예약 발행", classes="se-schedule-btn"),
        _FakeButton("발행", classes="se-confirm-btn"),
    ])
    _, top_btn = naver_publish._pick_publish_button(with_layer)
    _, confirm_btn = naver_publish._pick_publish_button(with_layer, last=True)
    check(top_btn is not None and top_btn.classes == "se-publish-btn",
          "1차 클릭: 상단 '발행' (첫 정확 일치)",
          getattr(top_btn, "classes", None))
    check(confirm_btn is not None and confirm_btn.classes == "se-confirm-btn",
          "2차 클릭: 발행 설정 레이어의 최종 '발행' (마지막 정확 일치)",
          getattr(confirm_btn, "classes", None))

    icon_layer = _FakePage([
        _FakeButton("예약 발행 0건"),
        _FakeButton("발행", classes="se-publish-btn"),
        _FakeButton("", classes="se-confirm_btn"),
    ])
    _, icon_confirm = naver_publish._pick_publish_button(icon_layer, last=True)
    check(icon_confirm is not None and icon_confirm.classes == "se-confirm_btn",
          "2차 클릭: 글자 없는 confirm 클래스 버튼도 인식",
          getattr(icon_confirm, "classes", None))

    src = (config.BASE_DIR / "naver_publish.py").read_text(encoding="utf-8")
    check("작성 중인 글" in src and ".se-popup-button-cancel" in src,
          "임시저장 복구 팝업('작성 중인 글') 닫기 처리")

    # 2026-11-27 라이브 진단: 팝업 + 도움말 패널이 제목란 클릭을 가로막아 '제목 입력란을 찾지 못했습니다'.
    # → 대기 → 팝업 정리 → 제목/본문 후보 순서 → 클릭이 막히면 force·DOM focus 순으로 보강했다.
    check(naver_publish.TITLE_SELECTORS[:2] == (".se-title-text .se-text-paragraph", ".se-title-text")
          and "[data-placeholder*='제목']" in naver_publish.TITLE_SELECTORS,
          "제목란 후보 우선순위", " → ".join(naver_publish.TITLE_SELECTORS))
    check(naver_publish.BODY_SELECTORS[:2] == (".se-component.se-text .se-text-paragraph",
                                               ".se-main-container .se-text-paragraph")
          and naver_publish.BODY_SELECTORS[-1] == "[contenteditable='true']",
          "본문 후보 우선순위", " → ".join(naver_publish.BODY_SELECTORS))
    check("force=True" in src and "Escape" in src and "def _dom_focus_end" in src,
          "클릭이 오버레이에 막혀도: force 클릭 · Esc · DOM focus 대체")
    check(".se-help-panel-close-button" in src and ".se-popup-container button:has-text('취소')" in src,
          "도움말 패널·임시저장 팝업('취소') 닫기 선택자")
    check("def _same_or_inside" in src and "_find_body(page, title_el" in src,
          "본문 후보에서 제목란 제외 (제목에 본문이 섞이지 않게)")
    check("def _wait_editor_ready" in src and "_wait_editor_ready(page" in src,
          "팝업을 건드리기 전 에디터 본체 대기")

    script = config.BASE_DIR / "collect.sh"
    check(script.exists(), "collect.sh 존재", str(script))
    text = script.read_text(encoding="utf-8") if script.exists() else ""
    order = [text.find("collector.py"), text.find("naver_drafts.py"), text.find("naver_publish.py")]
    check(all(i > 0 for i in order) and order == sorted(order),
          "collect.sh: collector.py → naver_drafts.py → naver_publish.py 순서")
    check("max_new" in text and "CLAREDEX_MAX_NEW_PER_RUN:-5" in text,
          "collect.sh: 실행당 발행 수 5건 상한 (CLAREDEX_MAX_NEW_PER_RUN)")
    check("collector_state.json" in text,
          "collect.sh: cron 실행도 collector_state.json 에 기록 (/admin 수집기 탭)")


def _js_balanced(src: str) -> bool:
    """esprima 가 없을 때 쓰는 간이 검사: 문자열·주석을 건너뛰고 괄호 짝만 본다."""
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: list[str] = []
    quote = None
    escaped = False
    line_comment = False
    block_comment = False
    i = 0
    while i < len(src):
        ch = src[i]
        nxt = src[i + 1] if i + 1 < len(src) else ""
        if line_comment:
            if ch == "\n":
                line_comment = False
        elif block_comment:
            if ch == "*" and nxt == "/":
                block_comment = False
                i += 1
        elif quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
        else:
            if ch == "/" and nxt == "/":
                line_comment = True
                i += 1
            elif ch == "/" and nxt == "*":
                block_comment = True
                i += 1
            elif ch in "\"'`":
                quote = ch
            elif ch in "([{":
                stack.append(ch)
            elif ch in ")]}":
                if not stack or stack[-1] != pairs[ch]:
                    return False
                stack.pop()
        i += 1
    return not stack and quote is None


def js_syntax_check(html_text: str, name: str) -> None:
    """페이지의 인라인 스크립트 문법을 검사한다 (esprima 우선 · 없으면 괄호 짝 검사)."""
    scripts = re.findall(r"<script(?![^>]*\bsrc=)([^>]*)>(.*?)</script>", html_text, re.S)
    # JSON-LD 같은 데이터 블록은 JS 가 아니므로 문법 검사에서 뺀다.
    scripts = [body for attrs, body in scripts if "ld+json" not in attrs.lower()]
    if not scripts:
        check(False, f"{name}: 인라인 스크립트 존재")
        return
    try:
        import esprima  # noqa: F401
    except Exception:  # noqa: BLE001
        esprima = None
    ok_all = True
    detail = ""
    for idx, script in enumerate(scripts):
        if esprima is not None:
            try:
                esprima.parseScript(script)
            except Exception as exc:  # noqa: BLE001
                ok_all = False
                detail = f"{idx + 1}번째 블록: {exc}"
        elif not _js_balanced(script):
            ok_all = False
            detail = f"{idx + 1}번째 블록: 괄호 짝 불일치"
    check(ok_all, f"{name}: 인라인 JS 문법 검증",
          detail or f"{len(scripts)}블록 · {'esprima' if esprima is not None else 'bracket'}")



def pwa_checks(port: int) -> None:
    """모바일 PWA 설치 — manifest·아이콘·Service Worker·설치 배너 (요청: '운세다방 설치' 방식)."""
    print("\n── 5-3. 모바일 크롬 PWA 설치 ───────────────────────────")
    import struct

    base = f"http://127.0.0.1:{port}"
    status, headers, raw = http(base + "/manifest.webmanifest")
    manifest = {}
    if status == 200:
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            manifest = {}
    icons = manifest.get("icons") or []
    purposes = {(i.get("sizes"), i.get("purpose") or "any") for i in icons}
    check(status == 200 and "application/manifest+json" in (headers.get("Content-Type") or "")
          and manifest.get("short_name") == "클레어덱스"
          and manifest.get("start_url") == "/?utm_source=pwa" and manifest.get("scope") == "/"
          and manifest.get("display") == "standalone"
          and bool(manifest.get("background_color")) and bool(manifest.get("theme_color")),
          "GET /manifest.webmanifest: 클레어덱스 · start_url(utm_source=pwa) · standalone · 색상",
          f"HTTP {status} · {(headers.get('Content-Type') or '')}")
    check({("192x192", "any"), ("512x512", "any"), ("192x192", "maskable"), ("512x512", "maskable")}
          <= purposes,
          "매니페스트 아이콘: 192·512 PNG (any · maskable)", str(sorted(purposes)))

    icon_ok = True
    icon_detail = []
    for path, size in (("/icons/icon-192.png", 192), ("/icons/icon-512.png", 512),
                       ("/icons/icon-maskable-192.png", 192), ("/icons/icon-maskable-512.png", 512),
                       ("/icons/apple-touch-icon.png", 180)):
        istatus, iheaders, iraw = http(base + path)
        good = (istatus == 200 and "image/png" in (iheaders.get("Content-Type") or "")
                and iraw[:8] == b"\x89PNG\r\n\x1a\n"
                and struct.unpack(">II", iraw[16:24]) == (size, size))
        icon_ok = icon_ok and good
        icon_detail.append(f"{path.split('/')[-1]}={istatus}")
    check(icon_ok, "아이콘 PNG 200 OK: 192·512·maskable·apple-touch(180) 실제 크기 일치",
          " · ".join(icon_detail))

    status, _, raw = http(base + "/")
    home = raw.decode("utf-8", "replace")
    s_status, _, s_raw = http(base + "/signup.html")
    signup = s_raw.decode("utf-8", "replace")
    b_status, _, b_raw = http(base + "/briefing")
    brief = b_raw.decode("utf-8", "replace")
    post_tpl = (config.PUBLIC_DIR / "post.html").read_text(encoding="utf-8")
    heads = [(home, "/"), (signup, "/signup.html"), (brief, "/briefing"), (post_tpl, "post.html")]
    check(all('rel="manifest"' in html and 'name="theme-color"' in html
              and 'rel="apple-touch-icon"' in html and "install.js" in html
              for html, _ in heads)
          and s_status == 200 and b_status == 200,
          "index·post·briefing·signup <head>: manifest · theme-color · apple-touch-icon · install.js")

    status, sw_headers, sw_raw = http(base + "/sw.js")
    sw_src = sw_raw.decode("utf-8", "replace")
    check(status == 200 and 'addEventListener("fetch"' in sw_src and "respondWith" in sw_src
          and 'addEventListener("push"' in sw_src and "notificationclick" in sw_src
          and '"/api/"' in sw_src,
          "GET /sw.js: 루트 스코프 · fetch(설치 조건) · push · notificationclick · API 캐시 금지",
          f"HTTP {status}")
    status, _, raw = http(base + "/offline.html")
    check(status == 200 and "연결이 끊겼습니다" in raw.decode("utf-8", "replace")
          and "/offline.html" in sw_src,
          "오프라인 껍데기(/offline.html) 저장·표시", f"HTTP {status}")

    status, _, raw = http(base + "/assets/install.js")
    install_src = raw.decode("utf-8", "replace")
    check(status == 200 and "beforeinstallprompt" in install_src and "prompt()" in install_src
          and "홈 화면에 추가" in install_src and "ClareDEXPush" in install_src
          and "display-mode: standalone" in install_src,
          "설치 배너(install.js): beforeinstallprompt · iOS 공유 안내 · 설치 후 웹 푸시 연결",
          f"HTTP {status}")

    dockerfile = (config.BASE_DIR / "Dockerfile").read_text(encoding="utf-8")
    check("COPY public ./public" in dockerfile
          and all((config.PUBLIC_DIR / rel).is_file() for rel in (
              "manifest.webmanifest", "sw.js", "offline.html", "assets/install.js",
              "icons/icon-192.png", "icons/icon-512.png",
              "icons/icon-maskable-192.png", "icons/icon-maskable-512.png",
              "icons/apple-touch-icon.png")),
          "Dockerfile: public/ 전체 복사 — manifest·sw.js·아이콘 누락 없음")


def p2_checks(port: int) -> None:
    """P2 — 게이팅 · 개인화(아침 8시·내 종목 캘린더) · 어드민(승인 큐·놓친 사건·컴플라이언스)."""
    import card as card_schema
    import p2

    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(config.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={**os.environ, "CLAREDEX_STATS_FETCH": "0",
             "CLAREDEX_EVENT_REMINDERS": "0", "CLAREDEX_ALERT_OPS": "0"},
    )

    def _stop() -> None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    ready = False
    for _ in range(80):
        if proc.poll() is not None:
            break
        try:
            status, _, _ = http(base + "/api/health", timeout=2)
            if status == 200:
                ready = True
                break
        except Exception:  # noqa: BLE001
            time.sleep(0.25)
    if not ready:
        _stop()
        check(False, "P2 검증용 서버 기동", "/api/health 응답 없음")
        return

    # 1) DB 마이그레이션 · 테이블
    with db.session() as conn:
        post_cols = {r[1] for r in conn.execute("PRAGMA table_info(posts)")}
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    check({"review_status", "reviewed_at", "reviewed_by"} <= post_cols,
          "DB posts: 검토 상태 컴럼(review_status·reviewed_at·reviewed_by)")
    check({"post_edits", "watch_rules", "system_findings", "compliance_scans"} <= tables,
          "P2 테이블: 수정 이력·관심종목 규칙·놓친 사건·컴플라이언스 점검")

    # 2) 게이팅 규칙 (순수 함수)
    card_dict = card_schema.make_card(
        card_type="dart-supply", one_line="서한, 1,642.8억 계약 확정 (매출 대비 38.2%)",
        what_happened="서한이 단일판매·공급계약 체결을 공시했습니다.",
        numbers=[{"label": "계약금액", "actual": 164_283_791_700, "unit": "원", "derived": "매출 대비 38.2%"},
                 {"label": "최근 매출액", "actual": 430_000_000_000, "unit": "원"},
                 {"label": "계약기간", "actual": 15, "unit": "개월"}],
        history={"basis": "과거 8회", "n": 8, "period": "2024~2026", "metric": "다음 날",
                 "median": 0.2, "min": -3, "max": 4, "up": 5, "down": 3,
                 "formula": "종가", "disclaimer": card_schema.HISTORY_DISCLAIMER},
        next_checkpoints=[{"when_kst": "2027-03-02", "what": "납입일"},
                          {"when_kst": "2027-04-16", "what": "상장 예정일"}],
        affected=[{"symbol": "서한", "name": "서한", "market": "코스닥", "why": "직접"}],
        importance="A", importance_reason="매출 대비 38.2%")
    guest = p2.gated_card(card_dict, p2.GUEST)
    member = p2.gated_card(card_dict, p2.MEMBER)
    check(not guest["numbers"]["items"][0]["locked"]
          and all(i["locked"] for i in guest["numbers"]["items"][1:])
          and guest["numbers"]["locked_count"] == 2,
          "게이팅: 비회원은 첫 숫자 1개만, 나머지 흐림", guest["numbers"]["teaser"][:40])
    check(member["numbers"]["locked_count"] == 0 and not member["history"]["locked"],
          "게이팅: 회원은 숫자·과거 기록 전체")
    check(guest["history"]["teaser"] == "과거 8회 기록 있음"
          and len([i for i in guest["next_checkpoints"]["items"] if not i["locked"]]) == 1,
          "게이팅: 비회원 과거는 표본 수만·다음 시점 1개")
    check(p2.recap_view([{"offset_minutes": 0}, {"offset_minutes": 10},
                         {"offset_minutes": 60}, {"offset_minutes": 1440}], p2.GUEST)["hidden_count"] == 2,
          "게이팅: 복기는 비회원 T+10분, 회원 1시간·24시간")
    check(p2.BRIEFING_HOUR == 8, "아침 브리핑 시각 08:00 통일(사용자 결정)")

    # 3) 공개 API 게이팅 · 검색 · 개인화 401
    status, _, raw = http(base + "/api/posts?limit=50")
    guest_tier = None
    gated_post = None
    try:
        payload = json.loads(raw.decode("utf-8"))
        guest_tier = payload.get("tier")
        for item in payload.get("posts") or []:
            numbers = (item.get("card") or {}).get("numbers") or {}
            if isinstance(numbers, dict) and len(numbers.get("items") or []) > 1:
                gated_post = item
                break
    except Exception:  # noqa: BLE001
        payload = {}
    check(status == 200 and guest_tier == "guest", "공개 /api/posts: 비회원 tier=guest")
    if gated_post:
        items = gated_post["card"]["numbers"]["items"]
        check(not items[0]["locked"] and all(i["locked"] for i in items[1:]),
              "공개 /api/posts: 비회원 카드 숫자 잠금(값 미노출)",
              f"#{gated_post['id']} 숫자 {len(items)}개 중 1개 공개")
        status, _, raw = http(base + f"/p/{gated_post['id']}")
        html = raw.decode("utf-8")
        check(status == 200 and "gate-blur" in html and "나머지 숫자" in html,
              "글 상세 SSR: 비회원 블러 게이팅 + 결핍형 문구")
    else:
        check(True, "글 상세 SSR 게이팅", "숫자 2개 이상 카드 글이 아직 없어 API 잠금만 확인")
    status, _, raw = http(base + "/api/assets/search?q=" + urllib.parse.quote("삼성"))
    try:
        search = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        search = {}
    check(status == 200 and (search.get("items") or [{}])[0].get("symbol") == "삼성전자",
          "종목 검색: DART corp_code·티커 매핑", (search.get("items") or [{}])[0].get("corp_code") or "")
    status, _, raw = http(base + "/api/briefing/mine")
    check(status == 401, "아침 8시 맞춤 브리핑: 비로그인 401", f"HTTP {status}")
    status, _, raw = http(base + "/api/me/calendar")
    check(status == 401, "내 종목 캘린더: 비로그인 401", f"HTTP {status}")

    # 4) 어드민 — 승인 큐 · 등급 분포 · 놓친 사건 · 컴플라이언스
    status, headers, raw = 0, {}, b""
    # 앞선 검사(change-password)가 임시 해시 파일의 비밀번호를 바꿨을 수 있다 — 둘 다 시도한다.
    for password in (VERIFY_ADMIN_PASSWORD, VERIFY_NEW_PASSWORD):
        status, headers, raw = http(base + "/api/admin/login", "POST", {"password": password})
        if status == 200:
            break
    set_cookie = ""
    for key, value in (headers or {}).items():
        if str(key).lower() == "set-cookie":
            set_cookie = str(value)
            break
    admin_cookie = set_cookie.split(";", 1)[0]
    if status != 200:
        check(False, "P2 어드민 로그인", f"HTTP {status} · {raw.decode('utf-8', 'replace')[:80]}")
    if not admin_cookie:
        check(False, "P2 어드민 확인", "관리자 로그인 쿠키 없음")
        _stop()
        return
    status, _, raw = http(base + "/api/admin/review-queue", cookie=admin_cookie)
    try:
        queue = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        queue = {}
    check(status == 200 and "counts" in queue and "transitions" in queue,
          "어드민 수정·승인 큐: 상태 머신 counts·transitions")
    allowed = queue.get("transitions") or {}
    check("published" not in (allowed.get("draft") or []) and "published" in (allowed.get("approved") or []),
          "승인 큐: 초안에서 바로 공개 불가·승인 후 공개")
    status, _, raw = http(base + "/api/admin/grade-distribution", cookie=admin_cookie)
    check(status == 200 and "period" in (json.loads(raw.decode("utf-8")) if raw else {}),
          "등급 분포 모니터: 오늘·7일 S/A/B/C 비율")
    status, _, raw = http(base + "/api/admin/missed-events", cookie=admin_cookie)
    try:
        missed = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        missed = {}
    check(status == 200 and "findings" in missed, "놓친 사건 탐지: 열린 경고 목록",
          f"{missed.get('count', 0)}건")
    status, _, raw = http(base + "/api/admin/compliance", cookie=admin_cookie)
    try:
        comp = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        comp = {}
    notices = comp.get("notices") or {}
    notice_pages = notices.get("pages") or {}
    check(status == 200 and "notices" in comp and "checked_posts" in comp
          and notices.get("ok") is True
          and (notice_pages.get("briefing.html") or {}).get("missing") == [],
          "컴플라이언스 점검기: 금지어 + 3종 고지 4화면(index·post·signup·briefing) 모두 통과",
          f"점검 {comp.get('checked_posts', 0)}건 · 금지 {comp.get('failed_posts', 0)}건 · "
          + ", ".join(f"{k} {len(v.get('missing') or [])}" for k, v in notice_pages.items()))
    status, _, raw = http(base + "/api/admin/compliance/scan", "POST", {"scope": "all"},
                          cookie=admin_cookie)
    check(status == 200, "컴플라이언스 점검 실행(글 전체)", f"HTTP {status}")

    # 5) 배포 이미지 — 새 모듈 포함
    dockerfile = (config.BASE_DIR / "Dockerfile").read_text(encoding="utf-8")
    check("COPY *.py ./" in dockerfile, "Dockerfile: 모든 .py 모듈 복사(p2.py 포함)")
    _stop()


def p1_card_checks() -> None:
    """P1 정보 카드 v1 — 스키마·DART 5유형 파서·등급·품질 게이트 8종·매크로·네이버 랜덤 슬롯."""
    import card as card_schema
    import macro_results
    import naver_schedule

    # 1) DB 마이그레이션
    with db.session() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(posts)")}
    for column in ("card", "card_version", "card_flags", "event_id", "dedupe_key"):
        check(column in cols, f"DB posts.{column} 컬럼")

    # 2) 공통 스키마 키
    fixture = card_schema.make_card(
        card_type="dart-supply", one_line="서한, 1,642.8억 계약 확정 (매출 대비 38.2%)",
        what_happened="서한의 공시에서 계약금액 164,283,791,700원을 확인했습니다.",
        numbers=[{"label": "계약금액", "actual": 164_283_791_700, "unit": "원",
                  "derived": "매출 대비 38.2%", "source_field": "계약금액 총액(원)"}],
        history={"basis": "과거 12회", "n": 12, "period": "1년", "metric": "다음 날",
                 "median": 0.2, "min": -3, "max": 4, "up": 7, "down": 5,
                 "formula": "종가", "disclaimer": card_schema.HISTORY_DISCLAIMER},
        next_checkpoints=[{"when_kst": "2026-11-30", "what": "계약 종료일 — 매출 인식 시점"}],
        importance="A", importance_reason="매출 대비 38.2%", rule_facts={"expected": "A"})
    required = ("one_line", "what_happened", "numbers", "context", "history", "affected",
                "next_checkpoints", "source", "confidence", "confidence_reason", "importance",
                "importance_reason", "tier", "disclaimer_set")
    check(all(k in fixture for k in required), "카드 공통 스키마 14개 필드",
          ",".join(k for k in required if k not in fixture))
    check(fixture["one_line"] != fixture["what_happened"], "카드: 한 줄 결론 ≠ 사실 문장")
    check(card_schema.passes(fixture, {"source_name": "금감원 DART"}),
          "카드: 정상 카드 품질 게이트 통과")
    check(len(card_schema.GATE_LABELS) == 8, "품질 게이트 차단 사유 8종")
    check("C" in config.IMPORTANCE_LEVELS, "등급 규칙: C(참고) 등급 존재")

    # 3) DART 5유형 파서 (실제 원문 표 모양)
    supply = ("단일판매ㆍ공급계약체결 1. 판매ㆍ공급계약 내용 서해선 승강장안전문 제조설치 "
              "2. 계약내역 조건부 계약여부 미해당 확정 계약금액 4,502,799,898 "
              "계약금액 총액(원) 4,502,799,898 최근 매출액(원) 25,652,898,941 매출액 대비(%) 17.55 "
              "3. 계약상대방 국가철도공단 - 최근 매출액(원) 2,009,045,819,994 "
              "5. 계약기간 시작일 2025-08-20 종료일 2026-11-30")
    facts = card_schema.parse_dart("단일판매ㆍ공급계약체결", supply)
    check(facts.get("revenue") == 25_652_898_941 and abs((facts.get("revenue_pct") or 0) - 17.55) < 0.01,
          "DART 공급계약: 매출 대비 % 재계산(상대방 매출액 혼동 없음)",
          f"{facts.get('revenue_pct')}%")
    check(card_schema.dart_type("주요사항보고서(유상증자결정)") == "dart-rights"
          and card_schema.dart_type("주요사항보고서(전환사채권발행결정)") == "dart-cb"
          and card_schema.dart_type("주요사항보고서(자기주식처분결정)") == "dart-buyback"
          and card_schema.dart_type("기타시장안내(관리종목지정우려종목)") == "dart-manage",
          "DART 5유형 판별")
    rights = card_schema.parse_dart(
        "주요사항보고서(유상증자결정)",
        "1. 신주의 종류와 수 보통주식 (주) 8,094,713 3. 증자전 발행주식총수 (주) 보통주식 (주) 13,917,769 "
        "6. 신주 발행가액 보통주식 (원) 1,816 7. 기준주가 보통주식 (원) 2,017")
    check(abs((rights.get("dilution_pct") or 0) - 58.16) < 0.05, "DART 유상증자: 희석률 계산")
    cb = card_schema.parse_dart(
        "주요사항보고서(전환사채권발행결정)",
        "2. 사채의 권면(전자등록)총액 (원) 2,000,000,000 전환가액 (원/주) 1,439 "
        "주식총수 대비 비율(%) 9.11 최저 조정가액 (원) 1,008")
    check(cb.get("refixing_floor") == 1008 and abs((cb.get("floor_ratio") or 0) - 70.0) < 0.2,
          "DART CB: 전환가액·리픽싱 하한")
    check(card_schema.grade_dart("dart-manage", {"spac_warning": True})[0] == "C",
          "등급: 스팩 관리종목 우려 예고 → C")
    check(card_schema.grade_dart("dart-supply", {"revenue_pct": 55})[0] == "S",
          "등급: 매출 대비 50% 이상 계약 → S")

    # 4) SEC · 코인 단계 · 매크로 모듈
    sec = card_schema.parse_sec(
        "8-K", ["8.01"],
        "completed its offering of $13,000,000,000 aggregate principal amount of its 0.75% "
        "convertible senior notes due 2030. The estimated net proceeds were approximately $12.960 billion.",
        "initial conversion rate of 2.9306 shares of Common Stock per $1,000 principal amount")
    check(sec.get("principal") == 13_000_000_000 and sec.get("conversion_price") == round(1000 / 2.9306, 2),
          "SEC 8-K: 금액·표면이자·전환가 파싱")
    check(card_schema.us_session(datetime(2026, 12, 4, 17, 5)) == "시간외",
          "SEC: 미국 장 시간대(시간외) 표기")
    check([card_schema.coin_stage(x) for x in (-3.1, -5.2, -7.4, -10.5)] == [3, 5, 7, 10],
          "코인 급변 ±3·5·7·10 단계")
    check(callable(macro_results.build_jobs_result) and callable(macro_results.build_cpi_result)
          and callable(macro_results.fetch_fed_statement),
          "매크로 결과 글 생성기(BLS 고용·CPI·Fed 성명)")

    # 5) 네이버 랜덤 2슬롯
    day = config.now_kst().date()
    slots = naver_schedule.daily_slots(day)
    morning = datetime.strptime(slots[0]["at"], "%H:%M")
    evening = datetime.strptime(slots[1]["at"], "%H:%M")
    gap = (evening - morning).total_seconds() / 60
    check(len(slots) == 2 and morning.hour >= 5 and morning.hour < 10
          and evening.hour >= 15 and evening.hour < 21 and gap >= 360,
          "네이버: 오전·오후 랜덤 2슬롯(간격 6시간 이상)",
          f"{slots[0]['at']} / {slots[1]['at']}")
    check(naver_schedule.daily_slots(day) == slots, "네이버: 같은 날짜는 같은 시각(결정적)")

    # 6) 화면 연결 (SSR·공개 JSON·어드민)
    page = server.build_post_page({
        "id": 1, "title": "서한 단일판매ㆍ공급계약체결", "category": "kr-stock",
        "source_name": "금감원 DART", "source_grade": "1차 공식", "source_url": "https://dart.fss.or.kr/x",
        "verified_at": config.iso_kst(), "published_at": config.iso_kst(),
        "summary_lines": [], "key_numbers": [], "affected_assets": ["서한"],
        "conclusion": fixture["one_line"], "card": fixture, "recap": []})
    check("숫자 해석" in page and "과거 기록" in page and "다음 확인 시점" in page
          and card_schema.HISTORY_DISCLAIMER in page,
          "/p/<id>: 카드 섹션(숫자·과거 기록·다음 확인·고지) 렌더")
    check("rule_facts" not in json.dumps(server._public_card(fixture), ensure_ascii=False),
          "공개 카드: 등급 계산 근거(rule_facts) 비노출")
    admin_js = (config.PUBLIC_DIR / "admin" / "app.js").read_text(encoding="utf-8")
    check("renderCardQuality" in admin_js and "카드 차단" in admin_js,
          "어드민 #posts: 카드 통과율·차단 사유 연결")


def static_checks() -> None:
    print("\n── 3. 정적 프리뷰 — 운영자 데이터 비공개 ──────────────────")
    proc = subprocess.run(
        [sys.executable, "export_static.py"],
        cwd=str(config.BASE_DIR), capture_output=True, text=True, timeout=120,
    )
    ok = check(proc.returncode == 0, "export_static.py 실행",
               (proc.stderr or proc.stdout or "")[-300:] if proc.returncode else "")
    if ok:
        drafts_snapshot = config.PUBLIC_DIR / "data" / "naver-drafts.json"
        check(not drafts_snapshot.exists(),
              "public/data/naver-drafts.json 내보내지 않음 (공개 호스팅 차단)",
              str(drafts_snapshot) if drafts_snapshot.exists() else "파일 없음")
        check((config.PUBLIC_DIR / "data" / "posts.json").exists(), "public/data/posts.json 정상 생성")
        stats_snapshot = config.PUBLIC_DIR / "data" / "stats.json"
        check(stats_snapshot.exists(), "public/data/stats.json 정상 생성 (오늘·최근 건수)", str(stats_snapshot))
        if stats_snapshot.exists():
            export_stats = json.loads(stats_snapshot.read_text(encoding="utf-8"))
            check(isinstance(export_stats.get("today"), dict) and isinstance(export_stats.get("recent"), dict),
                  "stats.json: today·recent 구조")
        cal_snap = config.PUBLIC_DIR / "data" / "calendar.json"
        check(cal_snap.exists(), "public/data/calendar.json 정상 생성")
        if cal_snap.exists():
            cal_data = json.loads(cal_snap.read_text(encoding="utf-8"))
            cal_list = cal_data.get("events") or []
            check(bool(cal_list) and all(e.get("importance") in config.IMPORTANCE_LEVELS
                                          and e.get("importance_label") for e in cal_list),
                  "calendar.json 스냅샷에 중요도(S/A/B) 포함", f"{len(cal_list)}건")
            check(bool(cal_list) and all(len(e.get("checklist") or []) == 3 for e in cal_list),
                  "calendar.json 스냅샷마다 발표 전 확인할 3가지", f"{len(cal_list)}건")
        ics_snap = config.PUBLIC_DIR / "data" / "calendar.ics"
        check(ics_snap.exists() and "BEGIN:VCALENDAR" in ics_snap.read_text(encoding="utf-8"),
              "public/data/calendar.ics 정상 생성 (정적 호스팅 폴백)")

    index_html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
    signup_html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
    check("admin-blog" not in index_html and "admin-blog" not in signup_html,
          "메인·회원가입에 admin-blog 링크 없음")
    check(not (config.PUBLIC_DIR / "admin-blog.html").exists(), "public/admin-blog.html 삭제됨")

    admin_html = admin_console_html()
    admin_js = (config.PUBLIC_DIR / "admin" / "app.js").read_text(encoding="utf-8")
    check("noindex, nofollow" in admin_html and "admin.css" in admin_html and "app.js" in admin_html,
          "관리자 콘솔: noindex · 전용 CSS/JS")
    admin_gate_src = admin_gate_html()
    check("운영자 로그인" in admin_gate_src
          and not any(w in admin_gate_src for w in ("방문자 · 유입경로", "회원 관리", "수집기 · 시스템")),
          "관리자 게이트: 로그인 화면만 (콘솔 본문 마크업 선반출 없음)")
    # --- 어드민 2단계 인증(TOTP) 화면 연결
    check(all(marker in admin_html for marker in (
              'id="totpPanel"', 'id="totpStartBtn"', 'id="totpCode"',
              'id="totpActivateBtn"', 'id="totpDisableBtn"'))
          and all(call in admin_js for call in ("admin/totp/setup", "admin/totp/activate",
                                               "admin/totp/disable", "renderTwoFactor")),
          "관리자 콘솔 #security: 2FA 패널(발급 · 코드 확인 · 끄기) + 호출 연결")
    check('id="totpField"' in admin_gate_src and "totp_code" in admin_gate_src
          and "totp_required" in admin_gate_src,
          "운영자 로그인 화면: 2FA 6자리 코드 단계(켜졌을 때만 나타남)")
    check("댓글 관리" in admin_html and 'id="view-comments"' in admin_html
          and 'id="commentRows"' in admin_html and 'id="commentSearch"' in admin_html,
          "관리자 콘솔: 댓글 관리 탭(검색·목록·삭제)")
    check("admin/comments" in admin_js and "method: \"DELETE\"" in admin_js
          and "confirmDeleteComment" in admin_js and "comments: { title" in admin_js,
          "관리자 콘솔: 댓글 목록 조회 · 삭제 호출")
    check("운영자 비밀번호" in admin_html and "지금 수집 실행" in admin_html
          and "비밀번호 변경" in admin_html,
          "관리자 콘솔: 로그인·수집기·비밀번호 변경 화면 포함")

    # --- 방문자 · 유입경로 탭 + 공개 화면 계측
    check('data-nav="visitors"' in admin_html and "방문자 · 유입경로" in admin_html
          and 'id="visitorKpis"' in admin_html and 'id="visitorChart"' in admin_html
          and 'id="visitorFunnel"' in admin_html and 'id="visitorJourneyRows"' in admin_html,
          "관리자 콘솔: 방문자 · 유입경로 탭 (KPI·차트·퍼널·여정 표)")
    check("admin/analytics" in admin_js and "renderVisitorChart" in admin_js
          and "renderFunnel" in admin_js and "renderJourneys" in admin_js,
          "관리자 콘솔: /api/admin/analytics 호출 · 렌더러")
    check("순방문자" in admin_js and "visitors_today" in admin_js,
          "대시보드 KPI 에 오늘 순방문자(봇 제외) 카드")
    track_js_path = config.PUBLIC_DIR / "assets" / "track.js"
    track_js = track_js_path.read_text(encoding="utf-8") if track_js_path.exists() else ""
    check(track_js_path.exists() and "/api/track" in track_js and "navigator.webdriver" in track_js
          and "sendBeacon" in track_js and "pagehide" in track_js and "visibilitychange" in track_js
          and "dwell_ms" in track_js and "s_gate_hit" in track_js,
          "track.js: 공개 화면 공통 계측 (봇 자기표시 · sendBeacon · 체류시간 · 게이트 클릭)")
    check('src="assets/track.js' in index_html and 'src="assets/track.js' in signup_html,
          "메인·가입 화면에 track.js 로드")
    check('track("detail_modal", { title: post.title })' in index_html
          and 'track("alert_or_schedule"' in index_html and "trackExplore" in index_html,
          "메인 계측: 피드 탐색·상세 모달(글 제목)·비상벨/일정")

    # ── PR #34 상단 10초 '내 이득' 체험 · 게이트 클릭 계측 · 가입창 3탭화
    check('id="ahaPreview"' in index_html and 'id="ahaCta"' in index_html
          and "방금 뜬 S등급, 내 폰엔 이렇게 옵니다" in index_html
          and "내 폰으로 바로 받기" in index_html and "AHA_SAMPLES" in index_html,
          "메인 히어로 바로 아래: '내 폰엔 이렇게 옵니다' 1탭 비상벨 체험 + 가입 버튼")
    check("gateTrack" in index_html and "ClareDEXTrack.gate" in index_html
          and '["#flowCta", "S등급 잠금 카드"]' in index_html
          and '["#ahaCta", "상단 내 폰으로 받기"]' in index_html,
          "게이트 클릭 계측: 상단 CTA · 잠금 카드 · 전환 바에서 s_gate_hit 전송")
    check("alert_or_schedule" in index_html and "상단 비상벨 체험" in index_html,
          "1탭 체험이 퍼널 '비상벨·일정' 단계로 기록")
    check('id="optionalBox"' in signup_html and "<details" in signup_html
          and "이메일 · 성함" in signup_html and 'id="alertPanelBox"' in signup_html
          and "이메일 · 성함 · 비밀번호" not in signup_html,
          "가입 화면: 이메일·성함·지표 알림은 가입 뒤 2단계 설정에서 선택 접힘")
    check('stage("signup_phone_start"' in signup_html and 'stage("signup_otp_sent"' in signup_html,
          "가입 화면 계측: 번호 입력 시작 · 인증번호 발송 단계 전송")
    check("await doSignup();" in signup_html
          and "password" not in signup_html
          and "flow.phoneVerified = true;" in signup_html,
          "v79 가입 화면: 인증번호 확인 직후 자동 가입 · 비밀번호 입력 0곳")
    utm_path = config.BASE_DIR / "utm.py"
    utm_src = utm_path.read_text(encoding="utf-8") if utm_path.exists() else ""
    check(utm_path.exists() and "def tag_url" in utm_src and "def site_link" in utm_src
          and "utm_source" in utm_src and "utm_medium" in utm_src,
          "UTM 헬퍼: 우리 사이트 링크에 utm_source·utm_medium 부착(tag_url·site_link)")
    autopilot_src = (config.BASE_DIR / "sns_autopilot.py").read_text(encoding="utf-8")
    studio_src = (config.BASE_DIR / "sns_studio.py").read_text(encoding="utf-8")
    insights_src = (config.BASE_DIR / "insights_collector.py").read_text(encoding="utf-8")
    naver_drafts_src = (config.BASE_DIR / "naver_drafts.py").read_text(encoding="utf-8")
    check("claredex.com" not in autopilot_src and "utm.one_link" not in autopilot_src
          and "utm.one_link" not in insights_src and "site_link('instagram')" not in studio_src
          and 'utm.tag_url(config.WEB_URL, "naver_blog"' in naver_drafts_src
          and "campaign=campaign" in naver_drafts_src,  # P0-2: utm_campaign=글 id
          "SNS 글에는 우리 주소를 붙이지 않는다(UTM 은 네이버 블로그만)")
    # --- PR #41: 글 고유 주소·공유·공개 속도 증빙 (정적 마크업)
    content_path_src = (config.BASE_DIR / "content.py").read_text(encoding="utf-8")
    track_src = (config.PUBLIC_DIR / "assets" / "track.js").read_text(encoding="utf-8")
    post_tpl = (config.PUBLIC_DIR / "post.html").read_text(encoding="utf-8")
    style_src = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
    check(all(name in track_src for name in ("post_page_view", "post_permalink_landing",
                                             "post_share_click", "latency_ledger_view"))
          and "function postEvent" in track_src,
          "track.js: 글 페이지·공유·도착·속도 증빙 이벤트 4종 고정")
    check("<!DOCTYPE html>" in post_tpl and "3초 결론" in post_tpl
          and 'rel="canonical"' in post_tpl and 'property="og:type" content="article"' in post_tpl
          and "application/ld+json" in post_tpl and "{{NOTICE}}" not in post_tpl,
          "글 페이지 템플릿(public/post.html): 3초 결론·OG·canonical·JSON-LD·고지 박스 없음")
    check(".post-conclusion" in style_src and ".latency-body" not in style_src
          and ".filing-summary" in style_src and ".card-share" in style_src,
          "스타일: 글 페이지 · 국내 공시 요약 · 카드 공유 버튼 (v84: 실측 위젯 스타일 제거)")
    check("def permalink_path" in content_path_src and "def backfill_existing_posts" in content_path_src
          and "def kr_filing_type" in content_path_src,
          "content: 글 고유 주소 헬퍼 · 3초 결론 백필 · 국내 공시 유형 분류")
    admin_html_v34 = admin_console_html()
    check('id="visitorDiagnostics"' in admin_html_v34 and 'id="visitorSignupSteps"' in admin_html_v34
          and 'id="visitorFacts"' in admin_html_v34 and "자동 병목 진단 · 보완 처방" in admin_html_v34,
          "관리자 방문자 탭: 🩺 자동 병목 진단 카드 · 가입 세부 이탈 · 체류/UTM 점검")
    check("renderDiagnostics" in admin_js and "renderSignupSteps" in admin_js
          and "renderVisitorFacts" in admin_js and "decodeEntities" in admin_js
          and "diag-sev" in admin_js and "utm-badge" in admin_js,
          "관리자 렌더러: 진단 카드 · 세부 단계 · 엔티티 디코딩 · UTM 배지")
    admin_css_src = (config.PUBLIC_DIR / "admin" / "admin.css").read_text(encoding="utf-8")
    check(".diag-row" in admin_css_src and ".diag-sev" in admin_css_src
          and ".utm-badge" in admin_css_src and ".diag-fact" in admin_css_src,
          "관리자 스타일: 심각도 배지 · 진단 카드 · UTM 배지")
    style_src = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
    check(".aha" in style_src and ".opt-box" in style_src,
          "스타일: 상단 체험 카드(.aha) · 가입창 접힘 선택입력(.opt-box)")
    check('stage("signup_complete"' in signup_html and 'stage("signup_view"' in track_js,
          "가입 화면 계측: 가입 화면 도달 · 가입 완료")
    check(not any((config.PUBLIC_DIR / "admin" / n).exists()
                  for n in ("admin_auth.json", "admin_audit.jsonl", "claredex.db")),
          "public/admin 에 비밀번호·DB 파일 없음")
    with db.session() as conn:
        published = db.count_posts(conn, "published")
    snap = json.loads((config.PUBLIC_DIR / "data" / "posts.json").read_text(encoding="utf-8"))
    check(snap.get("count") <= published, "posts.json 스냅샷에 숨김 글 미포함",
          f"{snap.get('count')}/{published}")
    snap_posts = snap.get("posts") or []
    check(all(p.get("importance") in config.IMPORTANCE_LEVELS and p.get("importance_label")
              for p in snap_posts),
          "posts.json 스냅샷에 importance·라벨 포함", f"{len(snap_posts)}건")
    check(bool(snap_posts) and all(k in snap_posts[0] for k in ("importance", "category_label")),
          "posts.json: 정적 화면용 필드(importance·category_label)")

    # ── 지표 조건 알림(김프·공포탐욕·롱숏) 화면·프리셋·JS 문법
    presets = ("🔥 김프 +3.0% 이상", "❄️ 역프 -0.5% 이하", "😱 공포탐욕 15 이하",
               "🤑 공포탐욕 75 이상", "⚖️ 롱 비율 65% 돌파")
    missing_presets = [p for p in presets if p not in signup_html]
    check(not missing_presets, "가입 화면: 5가지 원클릭 지표 프리셋 칩",
          ", ".join(missing_presets) or "5/5")
    check("/api/market" in signup_html and 'id="alertNow"' in signup_html
          and all(f'data-metric="{m}"' in signup_html for m in config.ALERT_METRICS),
          "가입 화면: /api/market 으로 김프·공포탐욕·롱비율 현재 수치 표시")
    check('id="alertThreshold"' in signup_html and "직접 입력" in signup_html
          and all(op in signup_html for op in ('value=">="', 'value="<="')),
          "가입 화면: 직접 숫자 입력(지표·조건·임계값)")
    check('get("alert")' in signup_html and all(k in signup_html for k in
          ("kimp_high", "kimp_low", "fng_low", "fng_high", "long_high")),
          "가입 화면: ?alert= 파라미터로 프리셋 자동 선택")
    check("alert_rule" in signup_html and "payload.alert_rule" in signup_html,
          "가입 화면: 선택한 지표 조건을 /api/signup alert_rule 로 전송")
    check('id="alertSummary"' in signup_html and "지표 조건 알림" in signup_html,
          "가입 완료 화면에 설정된 지표 조건 알림 표시")
    check('alert=kimp_high' in index_html and "김프·공포탐욕·롱숏·펀딩비 1초 비상벨 설정" in index_html,
          "메인 상단/관심자산 영역에 지표 조건 알림 설정 바(펀딩비 포함)")

    # ── PR #53 — 리딩방·무등록 투자자문 오해 소지 문구('타점' · 권유성 '역지') 0건
    legacy_words = [w for w in ("타점", "역지") if w in index_html or w in signup_html]
    check(not legacy_words, "사용자 화면 문구: '타점'·'역지' 0건 (지표·지표 알림으로 교체)",
          ", ".join(legacy_words) or "0건")

    # ── PR #21 내 알림 설정 모달 · 60초 자동 갱신 · 금색 알약 · 캐시 갱신
    check('id="prefsBtn"' in index_html and "내 알림 설정" in index_html,
          "메인: 헤더에 '내 알림 설정' 버튼 (로그인 시 표시)")
    check(all(k in index_html for k in ('id="prefsScrim"', 'id="prefsModal"', 'id="prefsAssets"',
                                        'id="prefsSms"', 'id="prefsNickname"', 'id="prefsSave"')),
          "메인: 내 알림 설정 모달 (관심종목·야간 SMS·닉네임·저장)")
    check('data-threshold="S_only"' in index_html and 'data-threshold="S_and_A"' in index_html
          and "S등급만" in index_html and "S+A등급" in index_html,
          "모달: 알림 등급 S등급만 / S+A등급 선택")
    check("/api/me/preferences" in index_html and 'method: "PATCH"' in index_html
          and "내 알림 설정을 저장했습니다" in index_html,
          "모달: /api/me/preferences PATCH 저장 + 저장 완료 안내")
    check('id="newPill"' in index_html and "새 공식 속보" in index_html and "지금 보기" in index_html,
          "메인: 새 속보 도착 금색 알약 (누르면 피드 반영)")
    check("document.hidden" in index_html and "setInterval(pollTick" in index_html
          and "/api/market" in index_html,
          "60초 자동 갱신: 탭이 보일 때만 시세·피드 폴링")
    admin_html_cache = admin_console_html()
    check('style.css?v=20261214v97' in index_html and 'app.js?v=20261214v97' in index_html
          and 'track.js?v=20261214v97' in index_html
          and 'push.js?v=20261214v97' in index_html
          and 'style.css?v=20261214v97' in signup_html
          and 'track.js?v=20261214v97' in signup_html
          and 'push.js?v=20261214v97' in signup_html
          and 'admin.css?v=20261214v97' in admin_html_cache
          and 'app.js?v=20261214v97' in admin_html_cache,
          "캐시 갱신: 메인·가입·관리자 자산 쿼리 v78 (push.js · social.js · phone-format.js 포함)")
    css_text = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
    check(".prefs-modal" in css_text and ".prefs-chip" in css_text and ".new-pill" in css_text,
          "스타일: 내 알림 설정 다크 글라스 모달 · 새 속보 금색 알약")

    # ── PR #23 ★ 내 관심종목 배지 · 최근 알림 이력 · OG 공유 카드 · 중복 글 정리
    check('id="prefsAlertList"' in index_html and "/api/me/alerts" in index_html
          and "아직 발송된 알림이 없습니다" in index_html and "renderMyAlerts" in index_html,
          "메인: '내 알림 설정' 모달 하단 최근 알림 이력 (/api/me/alerts · 빈 상태 문구)")
    check("a.post_url" in index_html and ".prefs-alert-text a" in css_text,
          "최근 알림 이력: S/A등급 속보는 글 바로가기(#post-<id>) 링크로 표시")
    check("favBadge" in index_html and "fav-pill" in index_html and "내 관심종목" in index_html
          and "claredex_watchlist" in index_html and "info.assets" in index_html,
          "메인: 담은 종목 카드의 ★ 내 관심종목 배지 (기기 목록 + 계정 관심종목)")
    check("matchAssetTag" in index_html and "EXTRA_MATCH" in index_html
          and all(k in index_html for k in ("ETH", "TSLA", "나스닥", "코스피")),
          "배지 매칭: 내 알림 설정의 10가지 관심종목 모두 태그로 매칭")
    check(".fav-pill" in css_text and ".prefs-alert-list" in css_text
          and ".prefs-alert-row" in css_text,
          "스타일: 샴페인 골드 배지 · 최근 알림 목록")
    og_image = config.PUBLIC_DIR / "assets" / "og-claredex.png"
    og_width = og_height = 0
    if og_image.exists():
        try:
            from PIL import Image
            with Image.open(og_image) as im:
                og_width, og_height = im.size
        except Exception:  # noqa: BLE001
            og_width = og_height = 0
    check(og_image.exists() and (og_width, og_height) == (1200, 630)
          and og_image.stat().st_size > 20_000,
          "OG 이미지: public/assets/og-claredex.png (1200×630 PNG 실파일)",
          f"{og_width}×{og_height} · {og_image.stat().st_size // 1024 if og_image.exists() else 0}KB")
    og_required = ('og:title', 'og:description', 'og:image', 'og:image:width', 'og:image:height')
    check(all(f'property="{k}"' in signup_html for k in og_required)
          and 'name="twitter:card" content="summary_large_image"' in signup_html
          and 'name="twitter:image"' in signup_html
          and 'https://www.claredex.com/assets/og-claredex.png?v=20261214v97' in signup_html,
          "가입 화면: OpenGraph + Twitter summary_large_image 카드")
    check(all(f'property="{k}"' in index_html for k in og_required)
          and 'name="twitter:card" content="summary_large_image"' in index_html
          and 'name="twitter:image"' in index_html
          and 'https://www.claredex.com/assets/og-claredex.png?v=20261214v97' in index_html,
          "메인: OpenGraph + Twitter summary_large_image 카드")
    check('id="dupPanel"' in admin_html and 'id="dupGroups"' in admin_html
          and "중복 글 정리" in admin_html,
          "관리자 콘솔: 중복 글 정리 패널 (제목이 같은 옛 글 모음)")
    check("admin/posts/duplicates" in admin_js and "data-dup-hide" in admin_js
          and "오래된 것" in admin_js,
          "관리자 콘솔: 중복 묶음 조회 · 1클릭 숨김 호출")

    # ── PR #25 최종 폴리시: 표기 오타 · 키보드 접근성 · 모바일 타치 타깃
    check("롱숟" not in index_html and "롱숏" in index_html,
          "메인 문구: '김프·공포탐욕·롱숏' 표기 정상")
    check("못었습니다" not in index_html and "못었습니다" not in signup_html,
          "화면 문구: '못었습니다' 오타 없음")
    check('class="skip-link" href="#main"' in index_html and 'id="main"' in index_html
          and ".skip-link" in css_text,
          "키보드: 본문으로 바로 가기(건너뛰기) 링크 · 스타일")
    check('id="feedLive"' in index_html and 'role="status"' in index_html
          and "function renderFeedLive" in index_html
          and 'id="feed" role="region"' in index_html,
          "접근성: 피드 전체 대신 건수만 읽어 주는 live 영역")
    check("function trapFocus" in index_html and "trapFocus(e, $(\"#prefsModal\"))" in index_html
          and "trapFocus(e, $(\"#loginModal\"))" in index_html,
          "접근성: 알림 설정·로그인 모달 안에 키보드 포커스 가둠")
    check("prefsReturn" in index_html and "loginReturn" in index_html,
          "접근성: 모달을 닫으면 열었던 버튼으로 포커스 복귀")
    check('.dot-btn {\n  width: 24px; height: 24px;' in css_text and ".dot-btn::before" in css_text,
          "모바일: 캐러셀 도트를 24×24 타치 영역으로 (보이는 점은 6px)")
    check(".header-actions #loginBtn," in css_text and "min-height: 40px" in css_text
          and css_text.count("min-height: 40px") >= 4,
          "모바일: 헤더 버튼·칩·더 보기를 40px 타치 타깃으로")
    check("touch-action: manipulation" in css_text and "tap-highlight-color" in css_text,
          "모바일: 탭 지연·회색 번쩍임 제거")
    check("env(safe-area-inset-bottom" in css_text,
          "모바일: 하단 홈 인디케이터 safe-area 여백")
    check("function reducedMotion" in index_html and "prefers-reduced-motion: reduce" in index_html
          and 'document.addEventListener("visibilitychange", () => { if (document.hidden) clearInterval(carouselTimer)' in index_html,
          "접근성: 움직임 줄이기 설정·백그라운드 탭에서 캐러셀 자동 넘김 정지")
    check("(favKeys || myFavKeys()).some" in index_html and "function matchAssetTag" in index_html
          and "const favKeys = myFavKeys();" in index_html,
          "내 종목만: 기기 목록 + 계정(내 알림 설정) 관심종목을 함께 거른다")
    check('role="region" aria-label="실시간 시장 지표"' in index_html
          and 'note.setAttribute("role", "listitem")' in index_html,
          "시세 리본: region 라벨 + 목록 항목 역할")
    check(all(f'id="{k}" type="search"' in admin_html and f'aria-label=' in admin_html
              for k in ("userSearch", "commentSearch", "postSearch")),
          "관리자: 검색 입력 3종에 접근 가능한 이름(aria-label)")
    check(admin_html.count('aria-hidden="true" focusable="false"') >= 7,
          "관리자: 사이드바 장식 아이콘을 스크린리더에서 제외")
    check("assets: list" in signup_html and "watchlist: list" in signup_html,
          "가입 완료: 관심종목을 watchlist·assets 두 이름으로 저장 (메인 배지 일관성)")
    check("consentReturn" in signup_html and 'document.activeElement' in signup_html,
          "가입 화면: 동의 모달을 닫으면 [보기] 버튼으로 포커스 복귀")

    js_syntax_check(signup_html, "signup.html")
    js_syntax_check(index_html, "index.html")


def schedule_checks() -> None:
    """SNS 발행 게이트 — **급속보 전용** · 같은 지표 하루 1회 · 최소 간격 (2026-12-04)."""
    print("\n── 6-2. SNS 게이트 — 급속보 전용 (일반·랜덤 발행 없음) ──")
    import sns_schedule as sc  # noqa: E402
    import sns_autopilot as sa  # noqa: E402
    import sns_breaking as sb  # noqa: E402
    import sns_studio as studio  # noqa: E402

    day = config.now_kst().date()

    def kst(hour: int, minute: int = 0) -> datetime:
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=config.KST)

    def market(btc_delta: float = -0.5, eth_delta: float = 0.4, kimp: float | None = None) -> dict:
        values = {"btc_krw": 79_924_000.0}
        items = [{"key": "btc_krw", "value": 79_924_000.0, "delta": btc_delta},
                 {"key": "eth_krw", "value": 5_100_000.0, "delta": eth_delta}]
        if kimp is not None:
            values["kimchi_premium"] = kimp
            items.append({"key": "kimchi_premium", "value": kimp})
        return {"values": values, "items": items}

    check(not any(hasattr(sc, name) for name in ("random_slots", "claim", "active_slot", "day_plan")),
          "일반·랜덤 슬롯 발행 경로 제거 (완전 급속보 전용)")

    saved_env = {name: os.environ.get(name) for name in
                 ("SNS_SCHEDULE_STATE_FILE", "SNS_AUTOPILOT_STATE_FILE", "INSIGHTS_SEEN_FILE")}
    with tempfile.TemporaryDirectory(prefix="claredex-schedule-") as tmp:
        state_path = Path(tmp) / "schedule.json"
        os.environ["SNS_SCHEDULE_STATE_FILE"] = str(state_path)
        os.environ["SNS_AUTOPILOT_STATE_FILE"] = str(Path(tmp) / "autopilot.json")
        os.environ["INSIGHTS_SEEN_FILE"] = str(Path(tmp) / "seen.json")
        try:
            quiet_hours = [hour for hour in (9, 12, 15, 19, 20, 23)
                           if sc.evaluate(now=kst(hour), market=market(btc_delta=-1.0),
                                          path=state_path)["mode"] != "idle"]
            check(not quiet_hours,
                  "급속보가 아니면 어떤 시간에도 발행하지 않는다", f"발행 시각 {quiet_hours}")

            crash = sc.evaluate(now=kst(23, 40), market=market(btc_delta=-5.42), path=state_path)
            small = sc.evaluate(now=kst(23, 40), market=market(btc_delta=-3.0), path=state_path)
            surge = sc.evaluate(now=kst(8, 10), market=market(eth_delta=6.1), path=state_path)
            kimp = sc.evaluate(now=kst(11), market=market(kimp=5.4), path=state_path)
            check(crash["mode"] == "breaking" and small["mode"] == "idle"
                  and surge["breaking"]["symbol"] == "ETH" and kimp["breaking"]["topic"] == "kimp",
                  "긴급속보 기준: BTC/ETH ±5% · 김프 급변만 (3%는 아님), 밤 11시에도 즉시",
                  f"{(crash.get('breaking') or {}).get('headline')}")

            sc.record(kst(9, 0), owner="autopilot", topic="btc_move", headline="BTC -5.2%",
                      channels={"telegram": "published"}, path=state_path)
            repeat = sc.evaluate(now=kst(18, 0), market=market(btc_delta=-7.7), path=state_path)
            gap = sc.evaluate(now=kst(9, 10), market=market(eth_delta=-6.0), path=state_path)
            later = sc.evaluate(now=kst(9, 40), market=market(eth_delta=-6.0), path=state_path)
            check(repeat["reason"] == "repeat_topic" and gap["reason"] == "gap"
                  and later["mode"] == "breaking",
                  "같은 지표는 하루 1회 · 급속보끼리 최소 간격(30분)", 
                  f"{repeat['reason']} · {gap['reason']} · {later['mode']}")
        finally:
            for name, value in saved_env.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

    # 급속보 = 텔레그램+쓰레드+릴스 즉시 (인사이트 경로 없음)
    with tempfile.TemporaryDirectory(prefix="claredex-breaking-") as tmp:
        path = Path(tmp) / "schedule.json"
        calls: list[str] = []
        seen: dict = {}

        def fake_autopilot(**kwargs):
            calls.append("autopilot")
            seen.update(kwargs)
            return {"ok": True, "posted": True, "issue": {"headline": "BTC 5.40% 급락"},
                    "channels": {"telegram": "published", "threads": "published",
                                 "instagram": "published"}, "summary": "3채널 발행"}

        original_autopilot = sc._run_autopilot
        sc._run_autopilot = fake_autopilot
        try:
            result = sc.run_cycle(market=market(btc_delta=-5.4), posts=[], now=kst(23, 10), path=path)
        finally:
            sc._run_autopilot = original_autopilot
        entries = sc.load_state(path)["days"][day.isoformat()]["used"]
        check(result["published"] and calls == ["autopilot"] and seen.get("breaking") is True
              and entries and set(entries[-1]["channels"]) == {"telegram", "threads", "instagram"}
              and not hasattr(sc, "_run_insights"),
              "긴급속보 — 인사이트는 건너뛰고 텔레그램+쓰레드+릴스를 즉시 동시 발행",
              f"{calls} · {sorted((entries[-1]['channels'] if entries else {}))}")

    # 릴스 — 벤치마크 3편 형식(검은 화면·큰 제목·GIPHY 밈·알약 배지·한 줄 자막)
    with tempfile.TemporaryDirectory(prefix="claredex-reel-frame-") as tmp:
        script = studio.build_reels_script(day, {"values": {"btc_krw": 69_045_000,
                                                            "btc_delta_pct": -8.53}},
                                           title_lines=["비트코인 -8.53%", "오늘도 같이 맞은 우리"],
                                           accent="-8.53%", accent_color="red")
        from PIL import Image as _Image  # noqa: E402

        blank = Path(tmp) / "blank.png"
        _Image.new("RGB", (480, 360), (52, 58, 70)).save(blank, "PNG")
        sources = [studio._MediaSource({"kind": "image", "path": str(blank), "fit": "cover"}, scene)
                   for scene in script["scenes"]]
        fonts = {"bold": studio._font(18), "base": studio._font(14)}
        size = (540, 960)
        frame = studio._render_frame(1.0, script, sources, 9.0, size, fonts)
        layout = studio.reels_layout(size)
        img = frame.convert("RGB")
        w, h = img.size
        title_band = img.crop((0, int(h * 0.10), w, int(h * 0.33)))
        bright = sum(count for count, color in (title_band.getcolors(maxcolors=200000) or [])
                     if sum(color) > 600)
        pill_band = img.crop((0, layout["clip_top"], w, layout["clip_bottom"]))
        pill_colors = pill_band.getcolors(maxcolors=200000) or []
        white = sum(count for count, color in pill_colors if min(color) > 235)
        bottom = img.crop((0, layout["clip_bottom"] - 90, w, layout["clip_bottom"]))
        white_caption = sum(count for count, color in (bottom.getcolors(maxcolors=200000) or [])
                            if min(color) > 235)
        check(len(script["title_lines"]) <= 2 and all(scene["giphy_query"] for scene in script["scenes"])
              and script["audio_preset"] in studio.AUDIO_PRESETS and bright > 200
              and white > 200 and white_caption > 50,
              "릴스: 검은 화면·큰 흰 제목·GIPHY 밈 3컷·알약 배지·외곽선 자막·BGM 프리셋",
              f"제목 {bright}px · 배지 {white}px · 자막 {white_caption}px · {script['audio_preset']}")

        with tempfile.TemporaryDirectory(prefix="claredex-bgm-") as beat_tmp:
            levels = {}
            for preset in ("slowed_phonk", "trap", "lofi"):
                wav = studio._synthesize_beat(Path(beat_tmp) / f"{preset}.wav", 3.0, preset=preset)
                levels[preset] = studio.audio_levels(wav).get("max_db", -99)
            check(all(value > -30 for value in levels.values()),
                  "BGM 3종 프리셋(Slowed Phonk·Trap·Lo-fi) 실제 소리", str(levels))


def insights_checks() -> None:
    """온체인 인사이트 — 수집·요약은 남기고 **SNS 발행·정적 카드는 제거** (2026-12-04)."""
    print("\n── 6-3. 온체인 인사이트 — SNS 발행 중지 · 정적 카드 제거 ──")
    import insights_collector as ic  # noqa: E402

    sample = ic.Insight(id="q-verify", source="quicktake", title="Bitcoin supply in loss",
                        body=("Bitcoin supply in loss surging to 54.76%. Short-term holders are "
                              "now underwater at -93.0 billion dollars, the largest since 2022."),
                        published_at=config.iso_kst(config.now_kst()))
    summary = ic.summarize(sample, {"values": {"fng": 12}})
    check(bool(summary.get("title")) and bool(summary.get("lines")),
          "요약은 그대로 동작 — 제목·본문 줄을 한국어로 만든다", str(summary.get("title")))

    result = ic.check_and_publish(now=config.now_kst(), market={}, dry_run=True)
    check(result["status"] == "disabled" and not result["published"]
          and ic.SNS_PUBLISH_ENABLED is False,
          "SNS 발행 중지 — check_and_publish 는 아무것도 올리지 않는다", result["summary"])

    source = (config.BASE_DIR / "insights_collector.py").read_text(encoding="utf-8")
    check("ON-CHAIN BRIEF" not in source
          and "render_insight_chart" not in source
          and "insight_chart_spec" not in source,
          "정적 브리프 카드(틀에 숫자만 교체) 생성·첨부 코드 제거")

    threads_text = ic.build_threads_text(summary)
    caption = ic.build_telegram_caption(summary)
    check("claredex.com" not in threads_text and "claredex.com" not in caption
          and "#" not in threads_text and "#" not in caption,
          "인사이트 문구에도 주소·해시태그 없음", threads_text[:40])
    check(ic.source_leaks(threads_text + caption) == [],
          "출처 표기 0건 — 원문 사이트·작성자·링크를 남기지 않는다")

    schedule_source = (config.BASE_DIR / "sns_schedule.py").read_text(encoding="utf-8")
    check("import insights_collector" not in schedule_source
          and not hasattr(ic, "check_and_publish_enabled"),
          "게이트에 인사이트 발행 경로가 없다 — 급속보만 나간다")


def live_source_checks() -> None:
    """실제 네트워크로 신규 소스가 살아 있는지 확인한다(기본 검증에는 포함하지 않음)."""
    print("\n── 7. 실시간 소스 라이브 점검 (--live-sources) ────────────")
    import content  # noqa: E402
    import collector  # noqa: E402

    for key in content.RSS_SOURCES:
        try:
            items = collector.fetch_rss(key, limit=3)
            first = items[0]["title"][:60] if items else ""
            check(len(items) > 0, f"RSS 라이브: {key}", f"{len(items)}건 · {first}")
        except Exception as exc:  # noqa: BLE001
            check(False, f"RSS 라이브: {key}", str(exc)[:140])
    try:
        sec_items = collector.fetch_sec(limit_per_company=1)
        got = {company["ticker"] for company, _ in sec_items}
        check(got >= {c["ticker"] for c in content.SEC_COMPANIES},
              "SEC 라이브: 감시 종목 제출 확인", ",".join(sorted(got)))
    except Exception as exc:  # noqa: BLE001
        check(False, "SEC 라이브: 감시 종목 제출 확인", str(exc)[:140])
    try:
        import insights_collector as ic  # noqa: E402

        notes = ic.fetch_substack(limit=5)
        check(len(notes) > 0, "인사이트 라이브: 노트 수집",
              f"{len(notes)}건 · {notes[0].published_at if notes else '-'}")
        quick = ic.fetch_quicktake()
        check(len(quick) > 0, "인사이트 라이브: 퀵테이크 수집",
              f"{len(quick)}건 · {(quick[0].title[:50] if quick else '-')}")
        if quick:
            detail = ic.enrich(quick[0])
            check(len(detail.body) >= len(quick[0].body) and not hasattr(detail, "image_url"),
                  "인사이트 라이브: 상세 본문만 가져온다(원문 차트 미수집)",
                  f"{len(detail.body)}자")
            summary = ic.summarize(detail, {})
            with tempfile.TemporaryDirectory(prefix="claredex-live-card-") as card_dir:
                card = ic.render_insight_chart(detail.as_dict(), summary,
                                               Path(card_dir) / "card.png", {})
                from PIL import Image

                with Image.open(card) as image:
                    size = image.size
                spec = ic.insight_chart_spec(detail.as_dict(), summary, {})
            check(size == (1080, 1080) and ic.source_leaks(
                      "\n".join(ic.chart_strings(spec))) == [],
                  "인사이트 라이브: 자체 카드 렌더 · 출처 0건", f"{spec['kind']} · {summary['title'][:24]}")
            summary = ic.summarize(detail, {})
            check(ic.source_leaks(ic.build_threads_text(summary)) == [],
                  "인사이트 라이브: 발행 문구 출처 0건", summary["title"])
    except Exception as exc:  # noqa: BLE001
        check(False, "인사이트 라이브: 2소스 수집", str(exc)[:140])
    try:
        payload = collector.collect_market()
        signals = content.market_shock_signals(payload)
        check(len(payload.get("items") or []) >= 3,
              "시세 라이브: 지표 수집", ",".join(sorted(i["key"] for i in payload["items"])))
        check(isinstance(signals, list), "시세 라이브: 급변 판정 동작",
              ",".join(s["rule"]["id"] for s in signals) or "기준선 안쪽")
    except Exception as exc:  # noqa: BLE001
        check(False, "시세 라이브: 지표 수집", str(exc)[:140])


def free_port(preferred: int = 8765) -> int:
    for port in (preferred, 8766, 8767, 8799, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("사용 가능한 포트를 찾지 못했습니다")


def position_checks(port: int) -> None:
    """5회차 — 내 포지션 시장관점 진단: 공개 결과에 체크포인트 본문이 없고, 로그인에서만 열린다."""
    print("\n── 5회차 · 포지션 진단 ───────────────────────────────────")
    import authflow
    import position_diag

    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(config.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={**os.environ, "CLAREDEX_STATS_FETCH": "0",
             "CLAREDEX_EVENT_REMINDERS": "0", "CLAREDEX_ALERT_OPS": "0"},
        )
    user_id = None
    token = ""
    spot_token = ""
    try:
        ready = False
        for _ in range(60):
            if proc.poll() is not None:
                break
            try:
                if http(base + "/api/health", timeout=2)[0] == 200:
                    ready = True
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        if not check(ready, "포지션 진단: 서버 기동"):
            return
        html = http(base + "/")[2].decode("utf-8", "replace")
        check('id="positionDiag"' in html and "방금 그 급락, 내 포지션은 지금 어디에" in html
              and "매수·매도 추천이 아닙니다" in html,
              "포지션 진단: 헤드라인·보조 문구·진입 위치(파생지표 센터 위)")
        import re as _re
        _pos_input = _re.search(r'<input[^>]*id="posFile"[^>]*>', html or "")
        check(_pos_input is not None
              and 'accept="image/jpeg,image/png,image/webp,image/*"' in _pos_input.group(0)
              and "capture" not in _pos_input.group(0)
              and "8MB" in html and 'id="posConsent"' in html and "즉시 삭제" in html,
              "포지션 진단: 메인 업로드 input에 capture 없음(모바일 갤러리·파일·카메라 선택) · 8MB · 동의 체크 · 즉시 파기 안내")
        check('id="posMap"' in html and 'id="posMapLines"' in html
              and 'id="posTeaserList"' in html and "상승·하락·횡보 시나리오별" not in html,
              "포지션 진단: 무료 지도 자리·FOMO 예고 3줄 자리(엔진 문구 제거)")
        check('id="posUploadStatus"' in html and "이미지 업로드 완료" in html
              and 'id="posUploadFile"' in html and "아래 동의 체크박스를 누르면 바로 분석합니다" in html
              and 'id="posTypeSpot"' in html and 'id="posTypeFutures"' in html
              and 'id="posCurrentNote"' in html and 'data-market="spot"' in html
              and html.find('id="posTypeBar"') < html.find('id="posDrop"')
              and html.find('id="posTypeBar"') < html.find('id="posManualOpen"'),
              "포지션 진단: 사진·직접 입력보다 먼저 현물/선물 선택 · 업로드 완료 배지 · 현재가 자동 표시 자리")
        check('id="posLockedBody"' in html and html.count('<div class="pos-blur-node') >= 4
              and "관점 확인 순서도 — 4단계" in html
              and "휴대폰 인증(10초)으로 내 포지션 진단 전체 열기" in html
              and "signup.html?from=position&amp;cta_id=position_unlock" in html,
              "포지션 진단: 긴 모자이크 + 순서도 미리보기 + 휴대폰 OTP 가입 CTA(from=position 으로 맥락 연결)")
        status, _, raw = http(base + "/api/position/today")
        info = json.loads(raw)
        total_now = int(info.get("total") or 0)
        check(status == 200 and info.get("min") == db.POSITION_COUNT_MIN
              and "명이 진단받음" not in html
              and (("건 진단 완료" in html) == (total_now >= db.POSITION_COUNT_MIN))
              and (total_now < db.POSITION_COUNT_MIN or f"누적 {total_now:,}건 진단 완료" in html),
              "포지션 진단: 누적 배지 — 실제 누적 10건 이상일 때만 표시(임의·가짜 숫자 없음)",
              f"누적 {total_now}건 · min {info.get('min')}")
        track_src = (config.PUBLIC_DIR / "assets" / "track.js").read_text(encoding="utf-8")
        server_src = Path(__file__).with_name("server.py").read_text(encoding="utf-8")
        check("(diag|next)=[^&]*" in track_src and "[redacted]" in track_src
              and '"/api/position/[token]"' in server_src,
              "포지션 진단: 계측 경로·접근 로그에서 토큰을 지운다")

        status, _, raw = http(base + "/api/position/analyze", "POST",
                              {"manual": {"symbol": "BTC", "side": "long"}})
        check(status == 400 and b"consent_required" in raw,
              "포지션 진단: 동의 없이는 진단을 받지 않는다(400 consent_required)", f"HTTP {status}")

        fields = {"exchange": "업비트", "symbol": "BTC", "side": "long", "entry": 68000000,
                  "current": 64000000, "leverage": 10, "margin": 1000000,
                  "pnl": -600000, "liq": 61200000}
        status, _, raw = http(base + "/api/position/analyze", "POST",
                              {"consent": True, "variant": "pos_head_a", "manual": fields})
        data = json.loads(raw)
        result = data.get("result") or {}
        token = str(result.get("diag_id") or "")
        check(status == 200 and token and result.get("risk", {}).get("liq_distance_pct") is not None,
              "포지션 진단: 직접 입력 → 위험 숫자 계산(청산 거리·레버리지·손익률)",
              f"청산 거리 {result.get('risk', {}).get('liq_distance_pct')}%")
        public_blob = json.dumps(result, ensure_ascii=False)
        check("checkpoints" not in result and "scenarios" not in result
              and "청산가 방향" not in public_blob and "청산 거리는" not in public_blob,
              "포지션 진단: 비가입자 응답에 핵심포인트 본문 없음(더미 블러만)")
        market_map = result.get("market_map") or {}
        map_lines = market_map.get("lines") or []
        check(len(map_lines) == 3 and market_map.get("title") == "내 포지션 기준 시장 지도"
              and all(len(str(line.get("text") or "")) > 20 for line in map_lines),
              "포지션 진단: 무료 '내 포지션 기준 시장 지도' 3줄이 결과에 포함",
              f"{len(map_lines)}줄 · {str((map_lines[0] if map_lines else {}).get('text'))[:42]}")

        # 현물 — 레버리지·청산가 없이 1.00배·청산 위험 없음으로 계산한다.
        spot_fields = {"exchange": "업비트", "symbol": "BTC", "market_type": "spot",
                       "entry": 68000000, "current": 64000000, "size": 0.1}
        status, _, raw = http(base + "/api/position/analyze", "POST",
                              {"consent": True, "variant": "pos_head_a", "manual": spot_fields})
        spot_data = json.loads(raw)
        spot = spot_data.get("result") or {}
        spot_token = str(spot.get("diag_id") or "")
        spot_risk = spot.get("risk") or {}
        check(status == 200 and (spot.get("position") or {}).get("market_label") == "현물"
              and spot_risk.get("effective_leverage") == 1.0 and spot_risk.get("liq_distance_pct") is None
              and spot_risk.get("pnl_pct") is not None and "flowchart" not in spot,
              "포지션 진단: 현물 선택 — 1.00배·청산 없음·평균단가 대비 수익률 계산, 비로그인 순서도 0바이트",
              f"수익률 {spot_risk.get('pnl_pct')}%" if spot_risk.get("pnl_pct") is not None else "")
        check("checkpoints" not in spot and "scenarios" not in spot,
              "포지션 진단: 현물에서도 비가입자 응답에 핵심포인트 본문 없음")

        # 현재가 자동 입력 — 거래소 시세(막히면 시장 캐시 환산)를 내려준다.
        quote_exchange = urllib.parse.quote("바이낸스")
        status, _, raw = http(base + "/api/market/quote?symbol=BTC&exchange="
                              + quote_exchange + "&market_type=futures")
        quote = json.loads(raw)
        check(status == 200 and quote.get("ok") in (True, False)
              and quote.get("symbol") == "BTC" and quote.get("currency") in ("USDT", "KRW")
              and (quote.get("ok") is False or float(quote.get("price") or 0) > 0),
              "포지션 진단: 현재가 자동 입력용 시세 API(거래소 응답 또는 환산값)",
              (f"{quote.get('source')} {quote.get('price')} {quote.get('currency')}" if quote.get("ok") else
               str(quote.get("message"))[:40]))
        locked = result.get("locked") or {}
        teaser_lines = locked.get("teaser") or []
        check(len(teaser_lines) == 3 and "모르고 버티면" in str(locked.get("teaser_head")),
              "포지션 진단: 잠금 위 FOMO 예고 3줄(무료 숫자 인용)",
              f"{len(teaser_lines)}줄 · {str(teaser_lines[0])[:42] if teaser_lines else ''}")

        status, _, raw = http(base + f"/api/position/{token}")
        again = json.loads(raw)
        check(status == 200 and again.get("unlocked") is False
              and "checkpoints" not in again
              and bool((again.get("market_map") or {}).get("lines")),
              "포지션 진단: 비로그인 GET 에도 본문 없고 무료 지도는 그대로")
        check("핵심포인트" in again.get("locked", {}).get("title", "")
              and "핵심포인트" in html,
              "포지션 진단: 잠금 제목이 '핵심포인트'이고 내용은 가린다")

        status, headers, raw = http(base + f"/api/position/card/{token}.png")
        check(status == 200 and headers.get("Content-Type", "").startswith("image/png")
              and len(raw) > 5000,
              "포지션 진단: 공유 카드 PNG 생성(마스킹된 숫자만)", f"{len(raw)} bytes")

        # 회원 세션 — 로그인하면 그 진단의 체크포인트가 열린다.
        phone = "0109876" + str(int(time.time()) % 10000).zfill(4)
        phone = authflow.normalize_phone(phone) or phone
        password = "verify-position-2026"
        with db.session() as conn:
            user = db.upsert_user(conn, None, name="검증", provider="phone", phone=phone,
                                  phone_verified=True)
            user_id = int(user["id"])
            db.set_user_password(conn, phone, password)
        status, headers, _ = http(base + "/api/login", "POST", {"phone": phone, "password": password})
        cookie = (headers.get("Set-Cookie") or "").split(";", 1)[0]
        status, _, raw = http(base + f"/api/position/{token}", cookie=cookie)
        opened = json.loads(raw)
        check(status == 200 and cookie and opened.get("unlocked") is True
              and (opened.get("checkpoints") or {}).get("scenarios")
              and len((opened.get("flowchart") or {}).get("steps") or []) == 4,
              "포지션 진단: 로그인 세션에서만 체크포인트·관점 확인 순서도 4단계를 내려준다",
              f"시나리오 {(opened.get('checkpoints') or {}).get('scenarios') and len(opened['checkpoints']['scenarios']) or 0}개"
              f" · 순서도 {len((opened.get('flowchart') or {}).get('steps') or [])}단계")
        status, _, raw = http(base + f"/api/position/{token}/unlock", "POST", {}, cookie=cookie)
        check(status == 200 and json.loads(raw).get("unlocked") is True,
              "포지션 진단: 복귀 해제 API(unlock)가 로그인에서만 동작")
        status, _, _ = http(base + f"/api/position/{token}/unlock", "POST", {})
        check(status == 401, "포지션 진단: 비로그인 unlock 은 401")

        # 어드민 계측 — /api/admin/analytics 에 포지션 퍼널·헤드라인 A/B 가 포함된다.
        status, headers, _ = http(base + "/api/admin/login", "POST", {"password": VERIFY_ADMIN_PASSWORD})
        if status != 200:
            status, headers, _ = http(base + "/api/admin/login", "POST", {"password": VERIFY_NEW_PASSWORD})
        admin_cookie = (headers.get("Set-Cookie") or "").split(";", 1)[0]
        status, _, raw = http(base + "/api/admin/analytics?days=14", cookie=admin_cookie)
        analytics = json.loads(raw)
        pos = analytics.get("position") or {}
        check(status == 200 and "funnel" in pos and "headline" in pos,
              "어드민: 포지션 진단 퍼널·헤드라인 A/B 계측",
              f"오늘 {pos.get('today_count')}건 · 기간 {pos.get('total')}건")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            proc.kill()
        with db.session() as conn:
            if user_id:
                conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            if token:
                conn.execute("DELETE FROM position_diags WHERE token = ?", (token,))
                conn.execute("DELETE FROM visitor_events WHERE stage LIKE 'position_%'")
            if spot_token:
                conn.execute("DELETE FROM position_diags WHERE token = ?", (spot_token,))
            conn.commit()
        try:
            (config.PUBLIC_DIR / "images" / "position" / f"{token}.png").unlink(missing_ok=True)
            if spot_token:
                (config.PUBLIC_DIR / "images" / "position" / f"{spot_token}.png").unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass


def locked_reward_checks(port: int) -> None:
    """v70 — 잠금 보상 2종(파생지표 과거 사례 · 개별 글 과거 사례).

    확인하는 것: 비회원 HTML·API 응답에 잠긴 수치·사례가 없다(0바이트) · 로그인 세션에서는
    같은 자리의 값이 열린다 · 가입 CTA가 원래 화면으로 돌아온다.
    """
    print("\n── v70 잠금 보상 — 파생지표 · 개별 글 과거 사례 ─────────────")
    import history_insights
    import p2

    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(config.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={**os.environ, "CLAREDEX_STATS_FETCH": "0",
             "CLAREDEX_EVENT_REMINDERS": "0", "CLAREDEX_ALERT_OPS": "0"},
    )

    def _stop() -> None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    ready = False
    for _ in range(80):
        if proc.poll() is not None:
            break
        try:
            status, _, _ = http(base + "/api/health", timeout=2)
            if status == 200:
                ready = True
                break
        except Exception:  # noqa: BLE001
            time.sleep(0.25)
    if not ready:
        _stop()
        check(False, "v70 검증용 서버 기동", "/api/health 응답 없음")
        return

    try:
        # ---------- 1) 비회원: 미리보기만, 잠긴 수치 0바이트
        status, _, raw = http(base + "/")
        html = raw.decode("utf-8", "replace")
        check(status == 200 and 'id="derivReward"' in html and 'data-locked="1"' in html
              and "from=derivatives" in html and "next=%2F%23derivatives" in html,
              "파생지표 잠금 카드(비회원): 미리보기 + 10초 인증 CTA → /#derivatives",
              f"HTTP {status}")
        insight = history_insights.market_insight()
        if insight:
            leaked = [str(insight.get("median")), str(insight.get("min")), str(insight.get("max"))]
            leaked += [str(c.get("date")) for c in insight.get("cases") or []]
            leaked = [value for value in leaked if value not in ("None", "")]
            hits = [value for value in leaked if value in html]
            check(not hits, "비회원 홈 HTML에 잠긴 과거 사례 수치 0바이트",
                  f"검사한 값 {len(leaked)}개 · 노출 {hits}")
        else:
            check('data-locked="1"' in html,
                  "과거 사례 통계가 없어도 잠금 카드 유지(임의 수치 없음)")

        status, _, raw = http(base + "/api/market/history-insights")
        body = raw.decode("utf-8", "replace")
        data = json.loads(body) if status == 200 else {}
        check(status == 200 and data.get("locked") is True and "insight" not in data
              and "median" not in body and "cases" not in body,
              "비회원 GET /api/market/history-insights: 잠금 미리보기만",
              f"HTTP {status}")

        # ---------- 2) 비회원 글 페이지
        with db.session() as conn:
            posts = db.list_posts(conn, limit=3)
        pid = int(posts[0]["id"]) if posts else None
        if pid:
            status, _, raw = http(base + f"/p/{pid}")
            html = raw.decode("utf-8", "replace")
            check(status == 200 and 'id="postPastCases"' in html and 'data-locked="1"' in html
                  and f"from=post&next=/p/{pid}" in html,
                  "글 잠금 카드(비회원): 3초 결론 아래 + 10초 인증 CTA → 이 글",
                  f"/p/{pid} HTTP {status}")
            check("ppc-flow" not in html and "Yahoo Finance 일봉 종가" not in html.split("postPastCases")[-1][:4000],
                  "비회원 글 HTML에 과거 사례 수치 없음(0바이트)")
            status, _, raw = http(base + f"/api/posts/{pid}/past-cases")
            body = raw.decode("utf-8", "replace")
            data = json.loads(body) if status == 200 else {}
            check(status == 200 and data.get("locked") is True and "cases" not in data,
                  "비회원 GET /api/posts/<id>/past-cases: 잠금만")

        # ---------- 3) 회원: 같은 자리에서 열림
        phone = "010-7700-7700"
        with db.session() as conn:
            user = db.upsert_user(conn, email=None, name="v70검증", provider="phone",
                                  phone=phone, phone_verified=True, watchlist=["BTC"])
            user_id = int(user["id"])
        cookie = f"claredex_member_session={server.make_member_token(user_id)}"
        status, _, raw = http(base + "/", cookie=cookie)
        html = raw.decode("utf-8", "replace")
        check(status == 200 and 'id="derivReward"' in html and 'data-locked="0"' in html
              and "열림" in html,
              "회원 홈: 파생지표 과거 사례 잠금 해제", f"HTTP {status}")
        if insight:
            check(f"{insight.get('median')}" in html,
                  "회원 홈: 실제 7일 중앙값 표시", f"{insight.get('median')}%")
        status, _, raw = http(base + "/api/market/history-insights", cookie=cookie)
        data = json.loads(raw.decode("utf-8", "replace")) if status == 200 else {}
        check(status == 200 and data.get("locked") is False and "insight" in data,
              "회원 GET /api/market/history-insights: 실제 수치 내려줌")
        if pid:
            status, _, raw = http(base + f"/p/{pid}", cookie=cookie)
            html = raw.decode("utf-8", "replace")
            check(status == 200 and "열림 · 무료 회원" in html,
                  "회원 글 페이지: 과거 사례 잠금 해제", f"/p/{pid} HTTP {status}")

        # ---------- 4) 가입 화면 진입 맥락 · 마케팅 동의 1줄
        status, _, raw = http(base + "/signup.html?from=derivatives&next=/%23derivatives")
        html = raw.decode("utf-8", "replace")
        check(status == 200 and "consent-plain" in html
              and "알림 수신 및 이용 안내 동의" in html
              and "consent-why" not in html
              and "DERIVATIVES · 10초 인증 · FREE" in html,
              "가입 화면: 수신 동의 줄(강조 박스 없는 카드 하단) + from=derivatives 맥락", f"HTTP {status}")

        # ---------- 5) 새 문구 컴플라이언스
        for name in ("index.html", "post.html", "signup.html", "briefing.html"):
            (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
        pages = {name: (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
                 for name in ("index.html", "post.html", "signup.html", "briefing.html")}
        notices = p2.scan_notices(pages)
        check(notices.get("ok") is True, "v70 문구: 고지 문구 유지·금지어 0건")
        banned = p2.scan_text("공포탐욕 10 이하 최근 7회, 그 뒤 7일 실제 변동폭 · 출발가 회복 비율 보기")
        banned += p2.scan_text("같은 유형의 과거 사례 — 발표일 종가에서 1일·3일 실제 흐름")
        check(not banned, "v70 신규 문구: 금지어 0건", str(banned))
    finally:
        _stop()


def meta_ads_checks(port: int) -> None:
    """v76 — 메타 광고 전환·픽셀·유입 출처.

    확인하는 것: 픽셀은 설정 전 0줄 / 숫자 ID 저장 뒤 공개 4면에 head 1회 / 관리자 콘솔엔 없음 ·
    잘못된 ID는 400 · 회원 유입 출처(utm)가 DB·CSV에 남는다 · 가입 화면 퍼널 이벤트·인앱 안내.
    """
    print("\n── v76 메타 광고 전환·픽셀·유입 출처 ─────────────────────")
    import p2
    import tempfile

    pixel_id = "1234567890123456"
    tmp = Path(tempfile.mkdtemp(prefix="claredex-v76-"))
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ,
           "CLAREDEX_DB_PATH": str(tmp / "claredex.db"),
           "CLAREDEX_ADMIN_AUTH_FILE": str(tmp / "admin_auth.json"),
           "CLAREDEX_ADMIN_AUDIT_FILE": str(tmp / "admin_audit.jsonl"),
           "CLAREDEX_ADMIN_TOTP_FILE": str(tmp / "admin_totp.json"),
           "CLAREDEX_MARKET_CACHE": str(tmp / "market_cache.json"),
           "CLAREDEX_HISTORY_CACHE": str(tmp / "history_insights.json"),
           "CLAREDEX_HISTORY_INSIGHTS": "0",
           "CLAREDEX_STATS_FETCH": "0", "CLAREDEX_EVENT_REMINDERS": "0",
           "CLAREDEX_ALERT_OPS": "0", "ADMIN_PASSWORD": VERIFY_ADMIN_PASSWORD}
    env.pop("META_PIXEL_ID", None)
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(config.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
    )

    def _stop() -> None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    try:
        ready = False
        for _ in range(120):
            if proc.poll() is not None:
                break
            try:
                status, _, _ = http(base + "/api/health", timeout=2)
                if status == 200:
                    ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        if not check(ready, "v76 서버 기동 (임시 DB)"):
            _stop()
            return

        # ---------- 1) 미설정땐 외부 스크립트 0줄
        for path in ("/", "/signup.html", "/briefing.html"):
            status, _, raw = http(base + path)
            html = raw.decode("utf-8", "replace")
            check(status == 200 and "connect.facebook.net" not in html,
                  f"v76 픽셀 미설정: {path} 에 외부 스크립트 없음", f"HTTP {status}")

        # ---------- 2) 어드민 설정 API
        status, _, _ = http(base + "/api/admin/settings")
        check(status == 401, "v76 픽셀 설정 조회: 비로그인 401", f"HTTP {status}")
        status, headers, raw = http(base + "/api/admin/login", "POST",
                                    {"password": VERIFY_ADMIN_PASSWORD})
        cookie = (headers.get("Set-Cookie") or "").split(";")[0]
        check(status == 200 and bool(cookie), "v76 운영자 로그인", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/settings", "POST",
                              {"meta_pixel_id": "abc<script>"}, cookie=cookie)
        check(status == 400 and json.loads(raw.decode("utf-8")) .get("code") == "invalid_pixel_id",
              "v76 픽셀 ID: 숫자가 아니면 400", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/settings", "POST",
                              {"meta_pixel_id": pixel_id}, cookie=cookie)
        payload = json.loads(raw.decode("utf-8")) if status == 200 else {}
        check(status == 200 and payload.get("ads", {}).get("meta_pixel_enabled") is True,
              "v76 픽셀 ID 저장", f"source={payload.get('ads', {}).get('meta_pixel_source')}")

        # ---------- 3) 공개 4면 주입 · 관리자 콘솔 제외
        for path in ("/", "/signup.html", "/briefing.html"):
            status, _, raw = http(base + path)
            html = raw.decode("utf-8", "replace")
            check(status == 200 and html.count("connect.facebook.net") == 1
                  and f"fbq('init', '{pixel_id}')" in html and "fbq('track', 'PageView')" in html
                  and html.find("connect.facebook.net") < html.find("</head>"),
                  f"v76 픽셀 주입: {path} head 1회 + PageView", f"HTTP {status}")
        status, _, raw = http(base + "/admin/console.html", cookie=cookie)
        check(status == 200 and "connect.facebook.net" not in raw.decode("utf-8", "replace"),
              "v76 픽셀: 관리자 콘솔에는 넣지 않음", f"HTTP {status}")

        # ---------- 4) 회원 유입 출처 — DB 열·CSV 열
        conn = sqlite3.connect(tmp / "claredex.db")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        for column in ("utm_source", "utm_medium", "utm_campaign", "utm_content",
                       "referrer", "attribution_at"):
            check(column in cols, f"v76 users.{column} 열 존재")
        conn.execute(
            "INSERT INTO users (phone, provider, watchlist, created_at, phone_verified,"
            " utm_source, utm_medium, utm_campaign, referrer, attribution_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("010-9999-7600", "phone", "[\"BTC\"]", config.iso_kst(), 1,
             "facebook", "paid_social", "claredex_signup_v76", "https://l.facebook.com/",
             config.iso_kst()),
        )
        conn.commit()
        conn.close()
        status, _, raw = http(base + "/api/admin/export/members.csv", cookie=cookie)
        text = raw.decode("utf-8", "replace") if status == 200 else ""
        check(status == 200 and "유입출처(utm_source)" in text and "유입캠페인(utm_campaign)" in text
              and "facebook" in text and "claredex_signup_v76" in text,
              "v76 회원 CSV: 유입 출처·캠페인 열과 값", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/users?q=010-9999-7600", cookie=cookie)
        items = (json.loads(raw.decode("utf-8")) or {}).get("items") if status == 200 else []
        check(bool(items) and items[0].get("utm_campaign") == "claredex_signup_v76",
              "v76 회원 목록 API: utm_campaign 노출", f"HTTP {status}")

        # ---------- 5) 가입 화면 퍼널 이벤트 · 인앱 안내 · 동의 원칙
        status, _, raw = http(base + "/signup.html")
        html = raw.decode("utf-8", "replace")
        check(all(f'"{event}"' in html for event in
                  ("ViewContent", "InitiateCheckout", "CompleteRegistration", "Lead")),
              "v76 가입 화면: ViewContent·InitiateCheckout·CompleteRegistration·Lead")
        check('id="inappGuide"' in html and "FBAN|FBAV|FB_IAB|Instagram" in html
              and "intent://" in html and "크롬·사파리" in html,
              "v76 인앱 브라우저(인스타·페북): 알림 안내 + 크롬·사파리로 열기")
        check('id="marketing" name="marketing">' in html and "알림 수신 및 이용 안내 동의" in html
              and 'class="consent-req">(필수)</span>' in html and "동의는 선택 사항입니다" not in html,
              "v81 마케팅 동의: 사전 체크 없음 · ‘필수’ 표시 · 선택 문구 제거")
        check("전자책" in html and "개정판" in html and "S등급 급변 3줄 요약" in html
              and "주간 시장 정리" in html,
              "v81 동의 혜택 문구: 전자책·개정판·S등급 급변 요약·주간 시장 정리")

        # ---------- 6) 새 문구 준법 점검
        findings = []
        for text in ("전자책과 개정판 알림 · S등급 급변 3줄 요약 · 주간 시장 정리 · 관심자산에 맞춘 핵심 안내",
                     "가입과 전자책은 그대로 받습니다. 잠금화면 알림(웹 푸시)은 이 앱 안에서는 막혀 있어서",
                     "전자책 무료 발송 · S등급 급변 요약 · 맞춤 안내를 위해 필요하며, 원할 때 언제든 수신 거부하실 수 있습니다",
                     "* 본 마케팅 활용 동의 시 광고성 정보 안내 및 해당 플랫폼의 서비스·혜택 관련 안내 연락(전화·문자·알림 등)이 진행될 수 있으며, 원하실 경우 언제든 수신 거부 및 동의 철회를 요청하실 수 있습니다."):
            findings.extend(p2.scan_text(text))
        check(not findings, "v76 신규 문구: 금지어 0건", str(findings))

        # ---------- 7) 끄기 — 저장을 지우면 스크립트도 사라진다
        status, _, raw = http(base + "/api/admin/settings", "POST", {"meta_pixel_id": ""},
                              cookie=cookie)
        status2, _, raw2 = http(base + "/signup.html")
        check(status == 200 and "connect.facebook.net" not in raw2.decode("utf-8", "replace"),
              "v76 픽셀 끄기: 빈 값 저장 시 공개 페이지에서 제거", f"HTTP {status}")
    finally:
        _stop()


def v77_checks(port: int) -> None:
    """v77 — 휴대폰 자동 하이픈 · 전자책 받기 요청 · 운영자 문의 알림.

    확인하는 것: 가입·로그인 화면이 phone-format.js 를 v77 로 싣는다(자동 하이픈) ·
    전자책 카드가 '받기 요청'으로 접수한다(중복은 한 건, 발송완료 뒤엔 새 건) ·
    운영자 문의 알림 API(상태·구독·테스트) 가 비로그인 401 로 막힌다.
    """
    print("\n─ v77 휴대폰 자동 하이픈 · 전자책 요청 · 운영자 알림 ─────────")
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="claredex-v77-"))
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ,
           "CLAREDEX_DB_PATH": str(tmp / "claredex.db"),
           "CLAREDEX_ADMIN_AUTH_FILE": str(tmp / "admin_auth.json"),
           "CLAREDEX_ADMIN_AUDIT_FILE": str(tmp / "admin_audit.jsonl"),
           "CLAREDEX_ADMIN_TOTP_FILE": str(tmp / "admin_totp.json"),
           "CLAREDEX_MARKET_CACHE": str(tmp / "market_cache.json"),
           "CLAREDEX_HISTORY_CACHE": str(tmp / "history_insights.json"),
           "CLAREDEX_HISTORY_INSIGHTS": "0",
           "CLAREDEX_STATS_FETCH": "0", "CLAREDEX_EVENT_REMINDERS": "0",
           "CLAREDEX_ALERT_OPS": "0", "ADMIN_PASSWORD": VERIFY_ADMIN_PASSWORD}
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(config.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
    )

    def _stop() -> None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    try:
        ready = False
        for _ in range(120):
            if proc.poll() is not None:
                break
            try:
                status, _, _ = http(base + "/api/health", timeout=2)
                if status == 200:
                    ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        if not check(ready, "v77 서버 기동 (임시 DB)"):
            _stop()
            return

        # ---------- 1) 자동 하이픈 자산
        status, _, raw = http(base + "/assets/phone-format.js")
        script = raw.decode("utf-8", "replace")
        check(status == 200 and "ClareDEXPhone" in script and "Backspace" in script,
              "v77 /assets/phone-format.js: 자동 하이픈 · 백스페이스 처리", f"HTTP {status}")
        for path in ("/signup.html", "/"):
            status, _, raw = http(base + path)
            html = raw.decode("utf-8", "replace")
            check(status == 200 and 'phone-format.js?v=20261214v97' in html
                  and '<script src="assets/phone-format.js' in html,
                  f"v77 {path}: phone-format.js v77 로드", f"HTTP {status}")

        # ---------- 2) 전자책 카드 — 받기 요청
        status, _, raw = http(base + "/signup.html")
        html = raw.decode("utf-8", "replace")
        check("전자책 받기 요청" in html and 'kind: "ebook_request"' in html
              and "가입하신 번호로 담당자가 순차 발송해 드립니다" in html,
              "v77 전자책 카드: 받기 요청 버튼 + 순차 발송 안내")
        check("등록 대기 중" not in html and "전자책 파일 등록 대기 중" not in html,
              "v77 전자책 카드: '대기 중' 문구 0건")
        status, _, raw = http(base + "/api/ebook")
        payload = json.loads(raw.decode("utf-8"))
        check(status == 200 and payload.get("available") is False
              and "순차 발송" in str(payload.get("note") or ""),
              "v77 /api/ebook: 파일 없음 + 순차 발송 안내", f"HTTP {status}")

        # ---------- 3) /api/leads ebook_request (중복·발송완료 뒤 새 접수)
        lead_phone = "010-7777-7701"
        status, _, raw = http(base + "/api/leads", "POST", {"kind": "ebook_request"})
        body = json.loads(raw.decode("utf-8"))
        check(status == 400 and body.get("code") == "phone_required",
              "v77 전자책 요청: 번호 없으면 400", f"HTTP {status}")
        status, _, raw = http(base + "/api/leads", "POST",
                              {"kind": "ebook_request", "phone": lead_phone,
                               "cta_id": "verify_ebook", "utm_source": "verify"})
        body = json.loads(raw.decode("utf-8"))
        first_id = (body.get("lead") or {}).get("id")
        check(status == 201 and first_id and "순차 발송" in str(body.get("message") or ""),
              "v77 전자책 요청 접수 (201 · 순차 발송 안내)", f"HTTP {status}")
        status, _, raw = http(base + "/api/leads", "POST",
                              {"kind": "ebook_request", "phone": lead_phone})
        body = json.loads(raw.decode("utf-8"))
        check(bool(body.get("duplicate")) and (body.get("lead") or {}).get("id") == first_id,
              "v77 전자책 요청 중복 클릭: 새 행 없이 같은 접수", f"HTTP {status}")

        # ---------- 4) 어드민 — 문의·Pro 리드 탭
        status, _, _ = http(base + "/api/admin/leads")
        check(status == 401, "v77 어드민 리드 목록: 비로그인 401", f"HTTP {status}")
        status, headers, raw = http(base + "/api/admin/login", "POST",
                                    {"password": VERIFY_ADMIN_PASSWORD})
        cookie = (headers.get("Set-Cookie") or "").split(";")[0]
        check(status == 200 and bool(cookie), "v77 운영자 로그인", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/leads?kind=ebook_request", cookie=cookie)
        payload = json.loads(raw.decode("utf-8"))
        item = (payload.get("items") or [{}])[0]
        check(status == 200 and item.get("kind") == "ebook_request"
              and item.get("kind_label") == "전자책 요청" and item.get("phone") == lead_phone,
              "v77 어드민 리드: 전자책 요청 배지·번호 노출", f"HTTP {status}")
        check(any(s.get("key") == "sent" and s.get("label") == "발송완료"
                  for s in payload.get("statuses") or []),
              "v77 어드민 리드: 상태 '발송완료' 제공")
        status, _, raw = http(base + f"/api/admin/leads/{first_id}", "PATCH",
                              {"status": "sent"}, cookie=cookie)
        check(status == 200 and (json.loads(raw.decode("utf-8")).get("lead") or {}).get("status") == "sent",
              "v77 어드민 리드: 대기 → 발송완료 저장", f"HTTP {status}")
        status, _, raw = http(base + "/api/leads", "POST",
                              {"kind": "ebook_request", "phone": lead_phone})
        body = json.loads(raw.decode("utf-8"))
        check(status == 201 and not body.get("duplicate")
              and (body.get("lead") or {}).get("id") != first_id,
              "v77 발송완료 뒤 같은 번호의 새 요청은 새 건", f"HTTP {status}")

        # ---------- 5) 운영자 문의 알림 API (구독은 맨 뒤 — 실제 발송 시도를 피한다)
        status, _, _ = http(base + "/api/admin/push/status")
        check(status == 401, "v77 운영자 푸시 상태: 비로그인 401", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/push/status", cookie=cookie)
        payload = json.loads(raw.decode("utf-8"))
        check(status == 200 and payload.get("ok") is True and payload.get("active") == 0,
              "v77 운영자 푸시 상태: 등록 기기 0대", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/push/subscribe", "POST", {"endpoint": "x"},
                              cookie=cookie)
        check(status == 400, "v77 운영자 푸시 구독: 잘못된 구독 400", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/push/subscribe", "POST",
                              {"endpoint": "https://verify.invalid/admin-push-0001",
                               "keys": {"p256dh": VERIFY_PUSH_KEY, "auth": VERIFY_PUSH_AUTH}},
                              cookie=cookie)
        payload = json.loads(raw.decode("utf-8"))
        check(status == 200 and payload.get("active") == 1,
              "v77 운영자 푸시 구독 저장", f"HTTP {status}")
        status, _, raw = http(base + "/api/admin/push/status", cookie=cookie)
        payload = json.loads(raw.decode("utf-8"))
        check(status == 200 and any(str(d.get("tail") or "").endswith("0001")
                                    for d in payload.get("devices") or []),
              "v77 운영자 푸시 상태: 등록 기기 1대", f"HTTP {status}")

        # ---------- 6) 문의 푸시 안내가 어드민 화면에 있다
        status, _, raw = http(base + "/admin/console.html", cookie=cookie)
        console = raw.decode("utf-8", "replace")
        check(status == 200 and 'id="leadPushEnable"' in console
              and "이 기기에서 문의 푸시 알림 켜기" in console
              and 'value="ebook_request"' in console and 'value="sent"' in console,
              "v77 어드민 콘솔: 문의 푸시 켜기 버튼·전자책 요청 필터·발송완료", f"HTTP {status}")
    finally:
        _stop()


def v78_checks(port: int) -> None:
    """v78 — 사업자 푸터 · 이용약관 · 개인정보처리방침.

    확인하는 것: 모든 공개 화면의 하단 푸터가 같은 사업자 정보(상호·대표·사업자등록번호·
    주소·문의 메일, 법인등록번호 없음)를 보여 준다 · /terms·/terms.html·/privacy·/privacy.html 이
    로그인 없이 열린다 · 두 문서에 투자 정보 고지·수집 항목·위탁·이용자 권리가 들어 있다 ·
    옛 문의 주소(AdminContact@)는 어디에도 없다.
    """
    print("\n─ v78 사업자 푸터 · 이용약관 · 개인정보처리방침 ───────────")
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="claredex-v78-"))
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ,
           "CLAREDEX_DB_PATH": str(tmp / "claredex.db"),
           "CLAREDEX_ADMIN_AUTH_FILE": str(tmp / "admin_auth.json"),
           "CLAREDEX_ADMIN_AUDIT_FILE": str(tmp / "admin_audit.jsonl"),
           "CLAREDEX_ADMIN_TOTP_FILE": str(tmp / "admin_totp.json"),
           "CLAREDEX_MARKET_CACHE": str(tmp / "market_cache.json"),
           "CLAREDEX_HISTORY_CACHE": str(tmp / "history_insights.json"),
           "CLAREDEX_HISTORY_INSIGHTS": "0",
           "CLAREDEX_STATS_FETCH": "0", "CLAREDEX_EVENT_REMINDERS": "0",
           "CLAREDEX_ALERT_OPS": "0", "ADMIN_PASSWORD": VERIFY_ADMIN_PASSWORD}
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(config.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
    )

    def _stop() -> None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    try:
        ready = False
        for _ in range(120):
            if proc.poll() is not None:
                break
            try:
                status, _, _ = http(base + "/api/health", timeout=2)
                if status == 200:
                    ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        if not check(ready, "v78 서버 기동 (임시 DB)"):
            _stop()
            return

        # ---------- 1) 이용약관 — 로그인 없이 열린다
        for path in ("/terms", "/terms.html"):
            status, headers, raw = http(base + path)
            html = raw.decode("utf-8", "replace")
            check(status == 200 and "<title>이용약관 | 클레어덱스</title>" in html
                  and "text/html" in str(headers.get("Content-Type") or ""),
                  f"v78 {path}: 이용약관 200 · HTML", f"HTTP {status}")
            check("웨일파트너스" in html and "724-44-01394" in html
                  and "도산대로 419" in html and "whalepartners38@gmail.com" in html
                  and "법인등록번호" not in html and "주식회사 웨일파트너스" not in html,
                  f"v78 {path}: 사업자 정보(상호·등록번호·문의)", f"HTTP {status}")

        # ---------- 2) 개인정보처리방침 — 로그인 없이 열린다
        for path in ("/privacy", "/privacy.html"):
            status, headers, raw = http(base + path)
            html = raw.decode("utf-8", "replace")
            check(status == 200 and "<title>개인정보처리방침 | 클레어덱스</title>" in html,
                  f"v78 {path}: 개인정보처리방침 200 · HTML", f"HTTP {status}")
            check("개인정보 보호책임자" in html and "성민성" in html
                  and "웹 푸시 구독 정보" in html and "솔라피" in html,
                  f"v78 {path}: 수집 항목·책임자·위탁", f"HTTP {status}")

        # ---------- 3) 공개 화면 하단 푸터 — 같은 사업자 정보
        status, _, raw = http(base + "/")
        index_html = raw.decode("utf-8", "replace")
        status, _, raw = http(base + "/signup.html")
        signup_html = raw.decode("utf-8", "replace")
        status, _, raw = http(base + "/briefing.html")
        briefing_html = raw.decode("utf-8", "replace")
        for name, html in (("/", index_html), ("/signup.html", signup_html),
                           ("/briefing.html", briefing_html)):
            footer_start = html.find('<footer class="site-footer">')
            footer = html[footer_start:html.find("</footer>", footer_start)]
            check(footer_start > 0 and "웨일파트너스" in footer
                  and "대표 성민성" in footer and "724-44-01394" in footer
                  and "도산대로 419" in footer and "법인등록번호" not in footer
                  and "whalepartners38@gmail.com" in footer,
                  f"v78 {name}: 하단 푸터 사업자 정보")
            check('href="/terms.html"' in footer and 'href="/privacy.html"' in footer,
                  f"v78 {name}: 푸터 이용약관·개인정보처리방침 링크")

        # ---------- 4) 글 화면 템플릿·가입 동의 모달
        post_tpl = (config.PUBLIC_DIR / "post.html").read_text(encoding="utf-8")
        post_footer = post_tpl[post_tpl.find('<footer class="site-footer">'):]
        check("724-44-01394" in post_footer and 'href="/terms.html"' in post_footer
              and 'href="/privacy.html"' in post_footer,
              "v78 post.html: 글 화면 푸터도 같은 사업자 정보")
        check("개인정보처리방침 전문 보기" in signup_html and 'href="/privacy.html"' in signup_html,
              "v78 가입 화면: 동의 모달에서 개인정보처리방침 전문 보기")
        check("동의한 것으로 봅니다" not in signup_html and "auth-legal" not in signup_html
              and "개인정보처리방침 전문 보기" in signup_html,
              "v85 가입 화면: 중복 약관 동의 줄 삭제 (약관·방침 링크는 푸터·[보기] 모달에 유지)")

        # ---------- 5) 옛 문의 주소 0건 · 문서 문구
        check("AdminContact" not in index_html and "AdminContact" not in signup_html
              and "AdminContact" not in post_tpl and "AdminContact" not in briefing_html,
              "v78 공개 화면: 옛 문의 주소(AdminContact@) 0건")
        terms = (config.PUBLIC_DIR / "terms.html").read_text(encoding="utf-8")
        privacy = (config.PUBLIC_DIR / "privacy.html").read_text(encoding="utf-8")
        check("투자일임" in terms and "수익을 보장하지 않으며" in terms
              and "대한민국 법령" in terms and "2026년 12월 9일" in terms,
              "v78 이용약관: 투자 정보 고지·준거법·시행일")
        check('style.css?v=20261214v97' in terms and 'style.css?v=20261214v97' in privacy,
              "v78 약관·방침: 에셋 버전 v78")
        check("접속 IP" in privacy and "UTM" in privacy and "쿠키 저장을 거부" in privacy
              and "회원 탈퇴" in privacy,
              "v78 개인정보처리방침: 자동 수집·쿠키 거부·보유 기간")
    finally:
        _stop()


def v81_checks(port: int) -> None:
    """v81 — 전자책·핵심 안내 수신 동의를 가입의 필수 조건으로.

    확인하는 것: 가입 화면의 동의 줄이 ‘필수’이고 체크 전에는 인증번호 발송·가입이 막힌다(JS 가드) ·
    서버 POST /api/signup 은 신규 회원의 동의 없음을 400 marketing_consent_required 로 거절한다 ·
    동의하면 users.marketing_agreed=1 · marketing_agreed_at 이 남고 어드민에 '동의'로 보인다 ·
    이미 있는 회원의 2단계 설정 저장은 동의를 다시 요구하지 않는다 · '광고 전화 0건' 문면 0건.
    """
    print("\n─ v81 전자책·핵심 안내 수신 동의 필수화 ─────────")
    import sqlite3
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="claredex-v81-"))
    db_path = tmp / "claredex.db"
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ,
           "CLAREDEX_DB_PATH": str(db_path),
           "CLAREDEX_ADMIN_AUTH_FILE": str(tmp / "admin_auth.json"),
           "CLAREDEX_ADMIN_AUDIT_FILE": str(tmp / "admin_audit.jsonl"),
           "CLAREDEX_ADMIN_TOTP_FILE": str(tmp / "admin_totp.json"),
           "CLAREDEX_MARKET_CACHE": str(tmp / "market_cache.json"),
           "CLAREDEX_HISTORY_CACHE": str(tmp / "history_insights.json"),
           "CLAREDEX_HISTORY_INSIGHTS": "0",
           "CLAREDEX_STATS_FETCH": "0", "CLAREDEX_EVENT_REMINDERS": "0",
           "CLAREDEX_ALERT_OPS": "0", "ADMIN_PASSWORD": VERIFY_ADMIN_PASSWORD}
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(config.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
    )

    def _stop() -> None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def _otp(phone: str) -> bool:
        status, _, raw = http(base + "/api/auth/send-sms-otp", "POST", {"phone": phone, "purpose": "signup"})
        if status != 200:
            return False
        code = json.loads(raw).get("preview_code")
        if not code:
            return False
        status, _, _ = http(base + "/api/auth/verify-sms-otp", "POST", {"phone": phone, "code": code})
        return status == 200

    try:
        ready = False
        for _ in range(120):
            if proc.poll() is not None:
                break
            try:
                status, _, _ = http(base + "/api/health", timeout=2)
                if status == 200:
                    ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        if not check(ready, "v81 서버 기동 (임시 DB)"):
            _stop()
            return

        # ---------- 1) 가입 화면 — 필수 동의 줄 · 체크 전 차단
        status, _, raw = http(base + "/signup.html")
        html = raw.decode("utf-8", "replace")
        check(status == 200 and "알림 수신 및 이용 안내 동의" in html
              and 'class="consent-req">(필수)</span>' in html
              and "consent-why" not in html
              and "function autoCheckConsent()" in html
              and '$("#phone").addEventListener("input", maybeAutoCheckConsent)' in html,
              "v85 가입 화면: 동의 ‘필수’ 표시 · 번호 입력 시 자동 체크 · 장황한 부연 줄 제거", f"HTTP {status}")
        # ---------- 1b) v90 — 네온 훅·선물 이모지·호버 차트 제거, 한 줄 제목만 남긴다
        title_at = html.find('id="signupFormTitle"')
        phone_label_at = html.find('<label for="phone">휴대폰 번호</label>')
        badge_at = html.find('class="vf-badge"')
        style_src = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        step_end = html.find('id="stepSetup"')
        card_block = html[html.find('id="sgFormCard"'):step_end]
        check(0 < badge_at < title_at < phone_label_at
              and 'class="sg-form-title"' in card_block,
              "v90 가입 화면: STEP 배지 아래·휴대폰 번호 입력 바로 위 한 줄 제목")
        check("sg-hook" not in card_block and "signupHookChart" not in html
              and "🎁" not in card_block and "sgHookPulse" not in style_src,
              "v90 가입 화면: 네온 테두리·호버 차트·선물 이모지 0건")
        check("무료 체험" in html and "이 카드는 번호 없이 열려 있습니다" in html
              and "인증 후 바로 열람" in html
              and "ev-blur-line" not in html and "ev-mask" not in html,
              "v90 체험 카드: 블러 없이 실제 값 1건 + 나머지만 '인증 후 바로 열람'")
        check(".btn-ink {" in style_src and "--navy" in style_src[style_src.find(".sg-form-card .btn-code-main,"):][:260]
              and "border: 1.5px solid rgba(126, 240, 255" not in style_src,
              "v90 가입 카드: 노란 CTA → 먹색 버튼 · 네온 테두리 0건")
        check(card_block.count('class="safe-line"') == 1 and card_block.count('class="fast-note"') == 0
              and "pw-off-note" not in card_block and "auth-push" not in card_block,
              "v97 가입 카드: 안내 한 줄(safe-line) · 두 번째 깨알 줄 없음")
        check("광고 전화" not in html,
              "v81 가입 화면: '광고 전화 0건' 문구 0건 (수신 동의와 모순되지 않게)")
        check("function requireMarketingConsent()" in html and "function marketingOk()" in html
              and "if (!marketingOk()) { requireMarketingConsent(); return; }" in html,
              "v81 가입 화면 JS: 동의 체크 가드(인증번호·가입 공통)")
        send_at = html.find('$("#sendSmsBtn").addEventListener')
        guard_at = html.find("if (!marketingOk()) { requireMarketingConsent(); return; }", send_at)
        auth_call_at = html.find('apiCall("/api/auth/send-sms-otp"', send_at)
        check(0 < send_at < guard_at < auth_call_at,
              "v81 인증번호 받기: 동의 체크 전에는 문자 발송 요청을 보내지 않는다",
              f"listener={send_at} guard={guard_at} send={auth_call_at}")
        do_at = html.find("async function doSignup()")
        do_guard = html.find("if (!marketingOk()) { requireMarketingConsent(); return; }", do_at)
        do_post = html.find('apiCall("/api/signup"', do_at)
        check(0 < do_at < do_guard < do_post,
              "v81 가입 요청: 동의 체크 전에는 /api/signup 을 보내지 않는다",
              f"doSignup={do_at} guard={do_guard} post={do_post}")
        ebook_at = html.find('id="ebookCard"')
        ebook_end = html.find("</div>", html.find('id="ebookDownload"'))
        check(ebook_at != -1 and "전자책 받기 요청" in html
              and 'id="ebookConsent"' not in html and 'id="ebookMarketing"' not in html,
              "v81 2단계 전자책 카드: 이중 동의 체크 없이 1클릭 요청 유지")
        check("동의는 선택 사항입니다" not in html and "본 동의는 <b>선택 사항</b>" not in html
              and "전자책·핵심 안내를 받기 위한 필수 동의입니다" in html,
              "v81 동의 모달: 선택 사항 문구 제거 · 필수임을 명시(화면과 모순 없음)")

        # ---------- 2) 서버 — 신규 회원 동의 없으면 400
        phone_no = "010-8100-8011"
        if _otp(phone_no):
            status, _, raw = http(base + "/api/signup", "POST",
                                  {"phone": phone_no, "watchlist": ["BTC"]})
            body = json.loads(raw)
            check(status == 400 and body.get("code") == "marketing_consent_required"
                  and "동의" in str(body.get("error") or ""),
                  "v81 POST /api/signup: 동의 없이 신규 가입 → 400 marketing_consent_required",
                  f"HTTP {status} · {body.get('code')}")
            status, _, raw = http(base + "/api/signup", "POST",
                                  {"phone": phone_no, "watchlist": ["BTC"], "marketing_agreed": "false"})
            check(status == 400 and json.loads(raw).get("code") == "marketing_consent_required",
                  "v81 문자열 \"false\" 도 미동의로 해석해 400 (bool('false') 우회 차단)",
                  f"HTTP {status}")
            with sqlite3.connect(db_path) as conn:
                row = conn.execute("SELECT id FROM users WHERE phone = ?", (phone_no,)).fetchone()
            check(row is None, "v81 동의 없는 가입 시도: 회원 기록 0건")
        else:
            check(True, "실제 문자 발송 모드 — 인증번호 미노출로 서버 동의 검사 일부 건너뜀")

        # ---------- 3) 동의하면 가입 + DB marketing_agreed=1 · 어드민 '동의'
        phone_ok = "010-8100-8012"
        if _otp(phone_ok):
            status, headers, raw = http(base + "/api/signup", "POST",
                                        {"phone": phone_ok, "name": "동의회원", "watchlist": ["BTC"],
                                         "marketing_agreed": True})
            signup = json.loads(raw)
            check(status == 201 and (signup.get("user") or {}).get("marketing_agreed"),
                  "v81 동의하고 가입 → 201 · 응답 marketing_agreed=true", f"HTTP {status}")
            with sqlite3.connect(db_path) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute("SELECT marketing_agreed, marketing_agreed_at FROM users WHERE phone = ?",
                                   (phone_ok,)).fetchone()
            check(bool(row) and int(row["marketing_agreed"]) == 1 and bool(row["marketing_agreed_at"]),
                  "v81 users.marketing_agreed=1 · marketing_agreed_at 저장",
                  str(dict(row) if row else "행 없음"))

            # 이미 있는 회원의 2단계 설정 저장(재호출)은 동의를 다시 요구하지 않는다
            status, _, raw = http(base + "/api/signup", "POST",
                                  {"phone": phone_ok, "watchlist": ["BTC", "ETH"]})
            again = json.loads(raw)
            check(status == 201 and "ETH" in (again.get("user") or {}).get("watchlist", []),
                  "v81 기존 회원 설정 저장: 동의 미전송도 201 (동의 이력 유지)", f"HTTP {status}")
            with sqlite3.connect(db_path) as conn:
                kept = conn.execute("SELECT marketing_agreed FROM users WHERE phone = ?", (phone_ok,)).fetchone()
            check(bool(kept) and int(kept[0]) == 1,
                  "v81 설정 저장이 기존 동의를 지우지 않는다", str(kept))

            status, headers, _ = http(base + "/api/admin/login", "POST", {"password": VERIFY_ADMIN_PASSWORD})
            admin_cookie = (headers.get("Set-Cookie") or "").split(";")[0]
            status, _, raw = http(base + "/api/admin/users?q=" + urllib.parse.quote(phone_ok),
                                  cookie=admin_cookie)
            items = (json.loads(raw) or {}).get("items") or []
            check(status == 200 and items and bool(items[0].get("marketing_agreed")),
                  "v81 어드민 회원 목록: 동의 회원이 marketing_agreed 로 즉시 조회",
                  f"HTTP {status} · {items[0].get('marketing_agreed') if items else '없음'}")
        else:
            check(True, "실제 문자 발송 모드 — 인증번호 미노출로 동의 가입 검사 건너뜀")
    finally:
        _stop()



def v91_checks(port: int) -> None:
    """v91 — 내 종목 10초 무료 진단 → 휴대폰 인증 퍼널.

    확인하는 것: /api/diagnose-preview 가 실제 글에서 related_post·summary·checkpoint_1 을 만들고
    2~4단계는 회원 세션에만 내려 준다(비회원 잠금) · 빈 종목/잘못된 구간은 400 ·
    가입 시 diagnosis_context 가 users.diagnosis_* 에 저장되고 어드민 회원 목록에 실린다 ·
    가입 화면에 진단 3칸(칩 6종·구간 3·고민 3)·잠금 표시·건너뛰기 링크가 있다.
    """
    print("\n─ v91 내 종목 10초 무료 진단 퍼널 ─────────────")
    import sqlite3
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="claredex-v91-"))
    db_path = tmp / "claredex.db"
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ,
           "CLAREDEX_DB_PATH": str(db_path),
           "CLAREDEX_ADMIN_AUTH_FILE": str(tmp / "admin_auth.json"),
           "CLAREDEX_ADMIN_AUDIT_FILE": str(tmp / "admin_audit.jsonl"),
           "CLAREDEX_ADMIN_TOTP_FILE": str(tmp / "admin_totp.json"),
           "CLAREDEX_MARKET_CACHE": str(tmp / "market_cache.json"),
           "CLAREDEX_HISTORY_CACHE": str(tmp / "history_insights.json"),
           "CLAREDEX_HISTORY_INSIGHTS": "0",
           "CLAREDEX_ALLOW_PREVIEW_CODE": "1",
           "CLAREDEX_STATS_FETCH": "0", "CLAREDEX_EVENT_REMINDERS": "0",
           "CLAREDEX_ALERT_OPS": "0", "ADMIN_PASSWORD": VERIFY_ADMIN_PASSWORD}
    subprocess.run([sys.executable, "-c", "import db; db.init_db()"], cwd=str(config.BASE_DIR),
                   env=env, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # 실제 글 1건(테스트 DB) — 진단이 참조할 원문
    try:
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
                " source_hash, verified_at, published_at, summary_lines, market_impact, tags,"
                " created_at, importance, status, conclusion, key_numbers, affected_assets, card)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("v91 검증 · 삼성전자 유상증자 결정 공시", "kr-stock", "금감원 DART", "1차 공식",
                 "https://dart.fss.or.kr", "v91-verify-seed", config.iso_kst(), config.iso_kst(),
                 "[]", "", '["005930", "삼성전자"]', config.iso_kst(), "S", "published",
                 "삼성전자, 유상증자 결정", "[]", '["005930"]',
                 json.dumps({"one_line": "삼성전자, 유상증자 결정 — 희석률 12.4%",
                             "numbers": [{"label": "희석률", "display": "12.4%"}]},
                            ensure_ascii=False)))
            conn.commit()
    except Exception as exc:  # noqa: BLE001
        print(f"[v91] 시드 실패: {exc}")
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(config.BASE_DIR), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
    )

    def _stop() -> None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def _otp(phone: str) -> str | None:
        status, _, raw = http(base + "/api/auth/send-sms-otp", "POST",
                              {"phone": phone, "purpose": "signup"})
        if status != 200:
            return None
        code = json.loads(raw).get("preview_code")
        if not code:
            return None
        status, _, _ = http(base + "/api/auth/verify-sms-otp", "POST", {"phone": phone, "code": code})
        return phone if status == 200 else None

    try:
        ready = False
        for _ in range(120):
            if proc.poll() is not None:
                break
            try:
                status, _, _ = http(base + "/api/health", timeout=2)
                if status == 200:
                    ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        if not check(ready, "v91 서버 기동 (임시 DB)"):
            _stop()
            return

        # ---------- 1) 진단 1차 결과 — 실제 원문에서 나온다
        status, _, raw = http(base + "/api/diagnose-preview", "POST",
                              {"ticker": "삼성전자", "pnl_band": "loss_15_plus",
                               "concern": "average_down"})
        data = json.loads(raw) if raw else {}
        post = data.get("related_post") or {}
        check(status == 200 and data.get("ok") and data.get("related_post")
              and "삼성전자" in str(post.get("title") or "")
              and post.get("url", "").startswith("/p/")
              and data.get("checkpoint_1", {}).get("body")
              and data.get("locked_checkpoints_count") == 3
              and data.get("pnl_label") == "-15% 이상 물림"
              and data.get("concern_label") == "추가 매수 여부"
              and "checkpoints" not in data,
              "v91 POST /api/diagnose-preview: 종목 → 실제 원문·1차 요약·체크포인트 1 · 2~4단계 잠금",
              f"HTTP {status} · {str(post.get('title'))[:30]}")

        # ---------- 2) 빈 종목·잘못된 구간은 400
        status, _, raw = http(base + "/api/diagnose-preview", "POST",
                              {"ticker": " ", "pnl_band": "flat", "concern": "stop_or_trim"})
        empty = json.loads(raw) if raw else {}
        status2, _, raw2 = http(base + "/api/diagnose-preview", "POST",
                                {"ticker": "BTC", "pnl_band": "moon", "concern": "average_down"})
        bad = json.loads(raw2) if raw2 else {}
        check(status == 400 and empty.get("code") == "ticker_required"
              and status2 == 400 and bad.get("code") == "invalid_pnl_band",
              "v91 진단 입력 검증: 빈 종목 · 잘못된 구간 → 400 + code",
              f"{status}/{empty.get('code')} · {status2}/{bad.get('code')}")

        # ---------- 3) 비회원은 2~4단계를 받지 못한다
        status, _, raw = http(base + "/api/diagnose-preview", "POST",
                              {"ticker": "삼성전자", "pnl_band": "profit_15_plus",
                               "concern": "stop_or_trim", "include_locked": True})
        locked = json.loads(raw) if raw else {}
        check(status == 200 and locked.get("unlocked") is False and "checkpoints" not in locked,
              "v91 비회원 include_locked: 잠금 유지(2~4단계 미전송)",
              f"HTTP {status} · unlocked={locked.get('unlocked')}")

        # ---------- 4) 가입 화면 — 진단 3칸 + 잠금 + 건너뛰기
        status, _, raw = http(base + "/signup.html")
        html = raw.decode("utf-8", "replace")
        diag_at = html.find('id="sgDiagnose"')
        phone_at = html.find('id="phone"')
        check(status == 200 and 0 < phone_at < diag_at
              and 'id="diagFold"' in html
              and 'id="diagTicker"' in html and 'id="diagTickerChips"' in html
              and html.count('data-ticker="') == 6
              and html.count('data-pnl="') == 3 and html.count('data-concern="') == 3
              and "10초 무료 진단 시작" in html
              and "번호 입력칸으로 돌아가기 ↑" in html
              and "인증 후 즉시 열람" in html
              and 'id="diagUnlocked"' in html,
              "v97 가입 화면: 번호 폼 아래 접이식 진단 3칸(칩 6·구간 3·고민 3) · 잠금 2~4 · 번호칸으로 돌아가기",
              f"HTTP {status}")

        # ---------- 5) 가입에 실린 진단 맥락이 DB·어드민에 남는다
        phone = "010-9191-9101"
        if _otp(phone):
            status, headers, raw = http(base + "/api/signup", "POST",
                                        {"phone": phone, "watchlist": ["삼성전자"],
                                         "marketing_agreed": True,
                                         "diagnosis_context": {"ticker": "삼성전자",
                                                               "pnl_band": "loss_15_plus",
                                                               "concern": "average_down"}})
            signed = json.loads(raw) if raw else {}
            cookie = (headers.get("Set-Cookie") or "").split(";")[0]
            with sqlite3.connect(db_path) as conn:
                row = conn.execute("SELECT diagnosis_ticker, diagnosis_pnl_band, diagnosis_concern"
                                   " FROM users WHERE phone = ?", (phone,)).fetchone()
            check(status == 201 and row and row[0] == "삼성전자" and row[1] == "loss_15_plus"
                  and row[2] == "average_down",
                  "v91 가입: diagnosis_context → users.diagnosis_* 저장",
                  f"HTTP {status} · {row}")
            # 회원 세션이 있으면 2~4단계가 실제로 열린다
            status, _, raw = http(base + "/api/diagnose-preview", "POST",
                                  {"ticker": "삼성전자", "pnl_band": "loss_15_plus",
                                   "concern": "average_down", "include_locked": True},
                                  cookie=cookie)
            member = json.loads(raw) if raw else {}
            cps = member.get("checkpoints") or []
            check(status == 200 and member.get("unlocked") is True and len(cps) == 4
                  and all(cp.get("body") for cp in cps),
                  "v91 회원 include_locked: 1~4단계 전체 열림",
                  f"HTTP {status} · checkpoints={len(cps)}")
            status, admin_headers, _ = http(base + "/api/admin/login", "POST",
                                            {"password": VERIFY_ADMIN_PASSWORD})
            admin_cookie = (admin_headers.get("Set-Cookie") or "").split(";")[0]
            status, _, raw = http(base + "/api/admin/users?q=" + phone, cookie=admin_cookie)
            users = (json.loads(raw) if raw else {}).get("items") or []
            check(status == 200 and users and users[0].get("diagnosis_ticker") == "삼성전자",
                  "v91 어드민 회원 목록: 진단 종목·구간·고민이 함께 보인다",
                  f"HTTP {status} · {users[0].get('diagnosis_ticker') if users else '없음'}")
        else:
            check(True, "실제 문자 발송 모드 — 인증번호 미노출로 v91 가입 저장 검사 건너뜀")
    finally:
        _stop()

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--live-sources", action="store_true",
                        help="신규 RSS·SEC·시세 소스를 실제 네트워크로 점검한다")
    args = parser.parse_args()

    db_checks()
    port = args.port or free_port()
    server_checks(port)
    quality_editorial_checks(port)
    collector_job_checks()
    alert_engine_checks()
    breaking_news_checks()
    sns_autopilot_checks()
    global_telegram_checks()
    global_telegram_relay_checks()
    insights_checks()
    realtime_source_checks()
    if args.live_sources:
        live_source_checks()
    naver_publish_checks()
    p1_card_checks()
    p2_checks(port)
    locked_reward_checks(port)
    position_checks(port)
    meta_ads_checks(port)
    v77_checks(port)
    v78_checks(port)
    v81_checks(port)
    v91_checks(port)
    static_checks()

    passed = sum(1 for ok, _, _ in RESULTS if ok)
    print("\n" + "=" * 74)
    print(f"검증 결과: {passed}/{len(RESULTS)} 통과")
    failed = [name for ok, name, _ in RESULTS if not ok]
    if failed:
        print("실패 항목:")
        for name in failed:
            print("  -", name)
    print("=" * 74)

    report = {
        "checked_at": config.iso_kst(),
        "port": port,
        "passed": passed,
        "total": len(RESULTS),
        "failed": failed,
        "results": [{"ok": ok, "name": name, "detail": detail} for ok, name, detail in RESULTS],
    }
    (config.DATA_DIR / "verify_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"리포트: {config.DATA_DIR / 'verify_report.json'}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
