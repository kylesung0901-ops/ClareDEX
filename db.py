"""SQLite 스키마와 접근 함수.

brief 의 3개 테이블(posts, users, naver_drafts)을 그대로 만들고,
글의 원문 발표 시각을 사실대로 보존하기 위해 posts 에 published_at 컬럼을 추가로 둔다.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Iterable
from urllib.parse import urlparse

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT NOT NULL,
    category        TEXT NOT NULL,
    source_name     TEXT NOT NULL,
    source_grade    TEXT NOT NULL,
    source_url      TEXT NOT NULL,
    source_hash     TEXT NOT NULL UNIQUE,
    verified_at     TEXT NOT NULL,
    summary_lines   TEXT NOT NULL,
    market_impact   TEXT NOT NULL,
    tags            TEXT NOT NULL,
    image_path      TEXT,
    is_member_early INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    published_at    TEXT,
    topic           TEXT,
    status          TEXT NOT NULL DEFAULT 'published',
    importance      TEXT NOT NULL DEFAULT 'B',
    conclusion      TEXT,
    key_numbers     TEXT,
    affected_assets TEXT,
    quality_score   INTEGER,
    quality_flags   TEXT,
    -- P1 정보 카드 v1: 공통 스키마(card.py) 를 JSON 으로 보관한다.
    card            TEXT,
    card_version    TEXT,
    card_flags      TEXT,
    -- 매크로 결과 글 ↔ 일정(event_id) 연결 · DART 중복 키(corp_code+report_type+rcept_dt+핵심 금액)
    event_id        TEXT,
    dedupe_key      TEXT
);

CREATE INDEX IF NOT EXISTS idx_posts_category ON posts(category);
CREATE INDEX IF NOT EXISTS idx_posts_created  ON posts(created_at DESC);

CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    email           TEXT UNIQUE,
    name            TEXT,
    provider        TEXT NOT NULL DEFAULT 'email',
    watchlist       TEXT NOT NULL DEFAULT '[]',
    created_at      TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'active',
    phone           TEXT,
    email_verified  INTEGER NOT NULL DEFAULT 0,
    phone_verified  INTEGER NOT NULL DEFAULT 0,
    marketing_agreed    INTEGER NOT NULL DEFAULT 0,
    marketing_agreed_at TEXT,
    -- 내 알림 설정: 화면에 보일 이름 · 야간(22:00–07:00 KST) 문자 수신 · 알림 등급(S_only / S_and_A)
    nickname        TEXT,
    sms_enabled     INTEGER NOT NULL DEFAULT 1,
    alert_threshold TEXT NOT NULL DEFAULT 'S_only',
    -- P2-B(PR #44): 알림 발송 방식(instant 실시간 / daily_digest 일일 요약) · 조용 시간(KST) · 텔레그램 연결
    delivery_mode     TEXT NOT NULL DEFAULT 'instant',
    quiet_start       TEXT NOT NULL DEFAULT '22:00',
    quiet_end         TEXT NOT NULL DEFAULT '07:00',
    telegram_chat_id  TEXT,
    briefing_subscribed INTEGER NOT NULL DEFAULT 0,
    -- v76 광고 유입: 이 회원이 어느 캠페인으로 왔는지(가입 시점 첫 유입만 남긴다).
    utm_source        TEXT,
    utm_medium        TEXT,
    utm_campaign      TEXT,
    utm_content       TEXT,
    referrer          TEXT,
    attribution_at    TEXT
);

CREATE INDEX IF NOT EXISTS idx_users_phone ON users(phone);

-- 본인인증 OTP (이메일·휴대폰). 코드는 해시로만 저장한다.
CREATE TABLE IF NOT EXISTS auth_otp (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    channel       TEXT NOT NULL,
    target        TEXT NOT NULL,
    email         TEXT,
    code_hash     TEXT NOT NULL,
    delivery_mode TEXT NOT NULL DEFAULT 'unconfigured',
    sent_at       TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    attempts      INTEGER NOT NULL DEFAULT 0,
    consumed_at   TEXT
);

CREATE INDEX IF NOT EXISTS idx_auth_otp_target ON auth_otp(channel, target, sent_at DESC);

-- 가입 직전 인증 상태 (이메일 1건당 1행 · 이메일을 쓰지 않는 휴대폰 단독 가입에는 쓰지 않는다)
CREATE TABLE IF NOT EXISTS signup_verification (
    email             TEXT PRIMARY KEY,
    phone             TEXT,
    email_verified_at TEXT,
    phone_verified_at TEXT,
    updated_at        TEXT NOT NULL
);

-- 휴대폰 단독 가입용 인증 상태 (휴대폰 번호 1건당 1행)
CREATE TABLE IF NOT EXISTS phone_auth_state (
    phone       TEXT PRIMARY KEY,
    verified_at TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- 지표 조건 알림: 회원이 정한 지표 조건(예: 김프 +3.0% 이상)을 넘으면 문자로 알린다.
-- 무료 회원 1인당 활성 규칙 1개(active=1) 기본 정책 — 새로 설정하면 기존 활성 규칙은 꺼진다.
CREATE TABLE IF NOT EXISTS alert_rules (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER,
    phone             TEXT NOT NULL,
    metric            TEXT NOT NULL,
    operator          TEXT NOT NULL,
    threshold         REAL NOT NULL,
    label             TEXT,
    cooldown_minutes  INTEGER NOT NULL DEFAULT 360,
    last_triggered_at TEXT,
    active            INTEGER NOT NULL DEFAULT 1,
    created_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_alert_rules_phone  ON alert_rules(phone, active);
CREATE INDEX IF NOT EXISTS idx_alert_rules_active ON alert_rules(active);

-- 지표 조건 알림 발송 이력 (같은 조건의 중복 발송·실패를 사실대로 남긴다)
-- post_id 는 S/A등급 속보 문자(PR #24) 이력을 같은 표에 쌓기 위한 컬럼이다.
--   · metric = 'post:{post_id}' · rule_id = NULL · importance = 'S'|'A'
--   · 같은 번호에 같은 글을 두 번 보내지 않도록 (phone, post_id) 로 막는다
CREATE TABLE IF NOT EXISTS alert_logs (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id        INTEGER,
    phone          TEXT NOT NULL,
    metric         TEXT NOT NULL,
    observed_value REAL,
    message        TEXT,
    status         TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    post_id        INTEGER,
    importance     TEXT
);

CREATE INDEX IF NOT EXISTS idx_alert_logs_rule ON alert_logs(rule_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_logs_phone ON alert_logs(phone, created_at DESC);
-- post_id 인덱스는 init_db 의 마이그레이션에서 만든다(예전 DB 에 컬럼이 아직 없기 때문).

-- P2-B(PR #44) 단방향 텔레그램 봇 연결 토큰 — 회원이 만든 1회용 토큰으로 chat_id 를 연결한다.
-- 토큰은 30분 뒤 만료되고, 한 번 연결되면 used_at 이 남아 다시 쓸 수 없다.
CREATE TABLE IF NOT EXISTS telegram_links (
    token      TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at    TEXT
);

CREATE INDEX IF NOT EXISTS idx_telegram_links_user ON telegram_links(user_id, created_at DESC);

-- 발송 로그(PR #44) — 문자·푸시·텔레그램으로 나간 모든 알림을 한 표에 남긴다.
--   channel: sms | push | telegram · kind: breaking | market_alert | event_reminder | digest | briefing
--   status: sent | test_mode | failed | quiet_hours | digest_queued | digest_sent | opt_out
CREATE TABLE IF NOT EXISTS alert_deliveries (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER,
    phone        TEXT,
    channel      TEXT NOT NULL,
    kind         TEXT NOT NULL,
    reference    TEXT,
    status       TEXT NOT NULL,
    detail       TEXT,
    created_at   TEXT NOT NULL,
    delivered_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_alert_deliveries_created ON alert_deliveries(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_deliveries_status ON alert_deliveries(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_deliveries_phone ON alert_deliveries(phone, created_at DESC);

-- '오늘 확인 3가지' 체크(PR #44) — 회원·날짜(KST)·항목 단위로 한 줄. 연속 일수는 이 표로 센다.
CREATE TABLE IF NOT EXISTS briefing_checks (
    user_id    INTEGER NOT NULL,
    date_kst   TEXT NOT NULL,
    item       TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (user_id, date_kst, item)
);

-- 발표 후 복기 스냅샷(PR #44) — 발표 시점 기준 T+10분·1시간·24시간 값.
-- 실제로 기록한 값만 넣는다. 기록 시점을 놓쳤으면 status='missed' 로 남기고 값을 지어내지 않는다.
CREATE TABLE IF NOT EXISTS recap_snapshots (
    event_id       TEXT NOT NULL,
    offset_minutes INTEGER NOT NULL,
    captured_at    TEXT NOT NULL,
    btc_usd        REAL,
    eth_usd        REAL,
    usdkrw         REAL,
    kimp_pct       REAL,
    source         TEXT,
    status         TEXT NOT NULL DEFAULT 'recorded',
    note           TEXT,
    PRIMARY KEY (event_id, offset_minutes)
);

-- P1 정보 카드 v1 — 하루 1번 갱신되는 지표(공포탐욕 등)의 일별 값.
--   "이 구간(≤10)에 있었던 과거 일수와 그 뒤 7일 분포"를 우리 기록으로만 계산한다.
CREATE TABLE IF NOT EXISTS metric_daily (
    metric      TEXT NOT NULL,
    date_kst    TEXT NOT NULL,
    value       REAL NOT NULL,
    source      TEXT,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (metric, date_kst)
);

-- 공식 일정 알림 예약 (PR #42) — 공식 일정 카드의 "발표 10분 전 알림 예약".
-- 같은 회원·같은 일정은 한 건만 남긴다(다시 예약하면 시각만 새로 맞춘다).
-- sent_at 이 비어 있으면 아직 보내지 않은 예약이고, 보낸 뒤에는 행을 지우지 않고 기록으로 남긴다.
CREATE TABLE IF NOT EXISTS event_reminders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER,
    phone        TEXT NOT NULL,
    event_id     TEXT NOT NULL,
    event_title  TEXT,
    event_at     TEXT NOT NULL,
    lead_minutes INTEGER NOT NULL DEFAULT 10,
    active       INTEGER NOT NULL DEFAULT 1,
    sent_at      TEXT,
    created_at   TEXT NOT NULL,
    UNIQUE(phone, event_id)
);

CREATE INDEX IF NOT EXISTS idx_event_reminders_phone  ON event_reminders(phone, active);
CREATE INDEX IF NOT EXISTS idx_event_reminders_due    ON event_reminders(active, sent_at);

-- 네이버 블로그 발행 이력
CREATE TABLE IF NOT EXISTS naver_publish (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id    INTEGER NOT NULL REFERENCES naver_drafts(id) ON DELETE CASCADE,
    post_id     INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    status      TEXT NOT NULL DEFAULT 'pending',
    url         TEXT,
    message     TEXT,
    attempted_at TEXT NOT NULL,
    published_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_naver_publish_draft ON naver_publish(draft_id);

CREATE TABLE IF NOT EXISTS naver_drafts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id      INTEGER NOT NULL UNIQUE REFERENCES posts(id) ON DELETE CASCADE,
    seo_title    TEXT NOT NULL,
    keywords     TEXT NOT NULL,
    body_html    TEXT NOT NULL,
    body_text    TEXT NOT NULL,
    telegram_cta TEXT NOT NULL,
    web_cta      TEXT NOT NULL,
    image_path   TEXT,
    created_at   TEXT NOT NULL
);

-- 상세 모달 반응(좋아요·별표·호재·주의) 집계 — 글 1건 + 종류당 한 행
CREATE TABLE IF NOT EXISTS post_reactions (
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    kind    TEXT NOT NULL,
    count   INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (post_id, kind)
);

CREATE INDEX IF NOT EXISTS idx_post_reactions_post ON post_reactions(post_id);

-- 상세 모달·글 페이지 댓글·대댓글 — parent_id 가 NULL 이면 최상위 댓글
-- user_id 는 휴대폰 인증 회원이 남긴 댓글에만 채운다(익명 댓글은 NULL · 활동 뱃지 계산의 근거).
CREATE TABLE IF NOT EXISTS post_comments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id     INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    parent_id   INTEGER REFERENCES post_comments(id) ON DELETE CASCADE,
    user_id     INTEGER,
    author_name TEXT NOT NULL,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_post_comments_post ON post_comments(post_id, id);
CREATE INDEX IF NOT EXISTS idx_post_comments_parent ON post_comments(parent_id);

-- 1초 관점 투표 — 글 1건에 브라우저 토큰+IP 1표. 선택은 긍정 요인/신중·관망/단기 변동 3가지뿐이다.
CREATE TABLE IF NOT EXISTS post_votes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id    INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    choice     TEXT NOT NULL,
    voter_key  TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_post_votes_once ON post_votes(post_id, voter_key);
CREATE INDEX IF NOT EXISTS idx_post_votes_post ON post_votes(post_id);

-- 종목별 한줄 광장 — 휴대폰 인증 회원의 한 줄 의견. 읽기는 비회원에게도 열려 있다.
CREATE TABLE IF NOT EXISTS plaza_posts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol     TEXT NOT NULL,
    user_id    INTEGER NOT NULL,
    body       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_plaza_symbol ON plaza_posts(symbol, id DESC);
CREATE INDEX IF NOT EXISTS idx_plaza_user   ON plaza_posts(user_id);

-- 방문자 세션: 사람 방문 1건(30분) = 1행. 봇은 여기에 들어오지 않는다(별도 카운터로 센다).
-- max_stage 는 계단식 순서(1 메인 → 6 가입 완료)의 최고 도달 단계다.
CREATE TABLE IF NOT EXISTS visitor_sessions (
    session_id       TEXT PRIMARY KEY,
    visitor_id       TEXT NOT NULL,
    date_kst         TEXT NOT NULL,
    started_at       TEXT NOT NULL,
    last_seen_at     TEXT NOT NULL,
    source_channel   TEXT NOT NULL DEFAULT '직접 접속',
    referrer_url     TEXT,
    referrer_host    TEXT,
    utm_source       TEXT,
    utm_medium       TEXT,
    utm_campaign     TEXT,
    landing_path     TEXT,
    device_type      TEXT NOT NULL DEFAULT '데스크톱',
    max_stage        INTEGER NOT NULL DEFAULT 1,
    max_stage_key    TEXT NOT NULL DEFAULT 'landing',
    max_stage_label  TEXT NOT NULL DEFAULT '메인 도착',
    last_path        TEXT,
    last_detail_title TEXT,
    pageviews        INTEGER NOT NULL DEFAULT 0,
    journey_json     TEXT NOT NULL DEFAULT '[]',
    is_member        INTEGER NOT NULL DEFAULT 0,
    -- 페이지 이탈 때 브라우저가 알려 준 체류 시간 합(ms). 개인정보는 담지 않는다.
    dwell_ms         INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_visitor_sessions_date    ON visitor_sessions(date_kst);
CREATE INDEX IF NOT EXISTS idx_visitor_sessions_visitor ON visitor_sessions(visitor_id);
CREATE INDEX IF NOT EXISTS idx_visitor_sessions_seen    ON visitor_sessions(last_seen_at DESC);

-- 방문자 화면 이벤트: 세션 안에서 지나간 화면·행동의 원장(현장 기록).
CREATE TABLE IF NOT EXISTS visitor_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id   TEXT NOT NULL,
    visitor_id   TEXT NOT NULL,
    date_kst     TEXT NOT NULL,
    stage        TEXT NOT NULL,
    stage_rank   INTEGER NOT NULL,
    path         TEXT,
    detail_title TEXT,
    cta_id       TEXT,
    created_at   TEXT NOT NULL,
    -- dwell 단계에서만 값이 들어간다(그 화면에 머문 시간, ms).
    dwell_ms     INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_visitor_events_date    ON visitor_events(date_kst);
CREATE INDEX IF NOT EXISTS idx_visitor_events_session ON visitor_events(session_id, id);

-- 5회차: 내 포지션 시장관점 진단. 익명 토큰 1건 = 1행.
--   원본 이미지·계좌·UID·이름·번호는 담지 않는다. 7일이 지나면 지운다.
CREATE TABLE IF NOT EXISTS position_diags (
    token       TEXT PRIMARY KEY,
    day_kst     TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    symbol      TEXT,
    side        TEXT,
    variant     TEXT,
    source      TEXT NOT NULL DEFAULT 'manual',
    member      INTEGER NOT NULL DEFAULT 0,
    payload     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_position_diags_day ON position_diags(day_kst);
-- 봇 차단 일별 카운터: "봇을 실제로 걸러내고 있다"를 운영자가 숫자로 확인한다.
CREATE TABLE IF NOT EXISTS bot_hits_daily (
    date_kst        TEXT PRIMARY KEY,
    hits            INTEGER NOT NULL DEFAULT 0,
    last_user_agent TEXT,
    last_path       TEXT,
    updated_at      TEXT NOT NULL
);

-- 웹 푸시 구독 (Service Worker + PushManager · PR #35).
-- endpoint 는 기기·브라우저 1개당 1개(UNIQUE)이고, 같은 기기에서 다시 켜면 키만 갱신한다.
-- user_phone 은 로그인한 회원의 번호 — 가입 전에 켠 구독은 NULL 로 두고, 가입 후 다시 연결한다.
-- 만료(404/410) 구독은 지우지 않고 active=0 으로 내려 발송 이력을 사실대로 남긴다.
CREATE TABLE IF NOT EXISTS push_subscriptions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint     TEXT NOT NULL UNIQUE,
    p256dh       TEXT NOT NULL,
    auth         TEXT NOT NULL,
    user_phone   TEXT,
    user_agent   TEXT,
    active       INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL,
    last_sent_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_push_active  ON push_subscriptions(active);
CREATE INDEX IF NOT EXISTS idx_push_phone   ON push_subscriptions(user_phone);

-- 운영자(대표) 기기 푸시 구독 (v77).
-- 새 문의·전자책 발송 요청이 접수되면 등록된 운영자 기기로 바로 알림을 보낸다.
-- 회원 구독(push_subscriptions)과 분리한다 — 회원 알림 대상·발송 규칙과 섞이지 않게.
CREATE TABLE IF NOT EXISTS admin_push_subscriptions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint     TEXT NOT NULL UNIQUE,
    p256dh       TEXT NOT NULL,
    auth         TEXT NOT NULL,
    label        TEXT,
    user_agent   TEXT,
    active       INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL,
    last_sent_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_admin_push_active ON admin_push_subscriptions(active);

-- 리드 · 문의 (PR #36).
-- 가입 전에 남기는 신호를 사실대로 모은다: Pro 대기 신청(pro_waitlist) · 1:1 문의(inquiry).
-- 전화번호는 필수가 아니다(텔레그램·이메일 문의는 contact 만 남긴다). 상태는 운영자가 손으로 바꾼다.
CREATE TABLE IF NOT EXISTS leads (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    kind           TEXT NOT NULL,
    phone          TEXT,
    contact        TEXT,
    interest       TEXT,
    source_post_id INTEGER,
    source_title   TEXT,
    utm_source     TEXT,
    cta_id         TEXT,
    status         TEXT NOT NULL DEFAULT 'waiting',
    note           TEXT,
    created_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_leads_created ON leads(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_leads_kind    ON leads(kind, status);
CREATE INDEX IF NOT EXISTS idx_leads_phone   ON leads(phone);

-- 운영자 문구 설정 (PR #37).
-- 히어로 카피·오늘의 한 장처럼 코드 수정 없이 바꿔야 하는 문구를 한 줄씩 key/value 로 둔다.
-- 값이 없으면 사이트는 지금까지의 기본 문구를 그대로 쓴다(빈 설정이 화면을 비우지 않는다).
CREATE TABLE IF NOT EXISTS site_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT
);

-- P2 수정·승인 큐: 글의 검토 상태는 posts.review_status 에, 값 수정 이력은 여기에 남긴다.
CREATE TABLE IF NOT EXISTS post_edits (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id      INTEGER NOT NULL,
    field        TEXT NOT NULL,
    before_value TEXT,
    after_value  TEXT,
    actor        TEXT,
    edited_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_post_edits_post ON post_edits(post_id, id DESC);

-- P2 종목별 알림 규칙: 관심종목마다 등급 범위·유형·조용 시간·발송 방식을 저장한다.
CREATE TABLE IF NOT EXISTS watch_rules (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    symbol        TEXT NOT NULL,
    grade_scope   TEXT NOT NULL DEFAULT 'S_and_A',
    types         TEXT NOT NULL DEFAULT '[]',
    quiet_start   TEXT NOT NULL DEFAULT '22:00',
    quiet_end     TEXT NOT NULL DEFAULT '07:00',
    delivery_mode TEXT NOT NULL DEFAULT 'instant',
    updated_at    TEXT NOT NULL,
    UNIQUE(user_id, symbol)
);

-- P2 놓친 사건 탐지 결과 — 같은 사건은 하루에 한 번만 열린 채로 둔다.
CREATE TABLE IF NOT EXISTS system_findings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    severity    TEXT NOT NULL DEFAULT 'B',
    title       TEXT NOT NULL,
    detail      TEXT,
    ref         TEXT NOT NULL,
    source_url  TEXT,
    status      TEXT NOT NULL DEFAULT 'open',
    detected_at TEXT NOT NULL,
    resolved_at TEXT,
    UNIQUE(kind, ref, detected_at)
);

CREATE INDEX IF NOT EXISTS idx_findings_status ON system_findings(status, detected_at DESC);

-- P2 컴플라이언스 점검 기록(글·편집기 문구). 점검 시각과 결과를 남긴다.
CREATE TABLE IF NOT EXISTS compliance_scans (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    scope      TEXT NOT NULL,
    ref        TEXT,
    ok         INTEGER NOT NULL,
    findings   TEXT NOT NULL DEFAULT '[]',
    scanned_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_compliance_scans_at ON compliance_scans(scanned_at DESC);

-- 운영자(어드민) 세션 — 메모리가 아니라 data/ 볼륨의 SQLite 에 둔다(v73).
-- 컨테이너를 재빌드(재배포)해도 PC 브라우저의 운영자 로그인이 풀리지 않는다.
-- 토큰 원문은 저장하지 않고 sha256 지문만 남긴다(DB 가 새도 세션을 훔칠 수 없다).
CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash   TEXT PRIMARY KEY,
    ip           TEXT NOT NULL DEFAULT '',
    ua           TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    last_seen    TEXT,
    last_seen_ts REAL NOT NULL DEFAULT 0,
    renewed_at   REAL NOT NULL DEFAULT 0,
    expires_at   REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_admin_sessions_expires ON admin_sessions(expires_at);
"""


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def session():
    """with db.session() as conn: ... — 블록이 끝나면 반드시 close."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def init_db(conn: sqlite3.Connection | None = None) -> None:
    own = conn is None
    conn = conn or connect()
    try:
        conn.executescript(SCHEMA)
        # 이전 버전 DB 호환: topic 컬럼이 없으면 추가
        cols = {r[1] for r in conn.execute("PRAGMA table_info(posts)")}
        if "topic" not in cols:
            conn.execute("ALTER TABLE posts ADD COLUMN topic TEXT")
        # 운영자 콘텐츠 관리: 공개/숨김 상태 (기존 글은 모두 공개)
        if "status" not in cols:
            conn.execute("ALTER TABLE posts ADD COLUMN status TEXT NOT NULL DEFAULT 'published'")
        # 중요도(S/A/B) 분류: 기존 글도 등급을 잃지 않도록 컬럼만 추가하고 아래에서 백필한다.
        if "importance" not in cols:
            conn.execute("ALTER TABLE posts ADD COLUMN importance TEXT NOT NULL DEFAULT 'B'")
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        if "status" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        # 본인인증 가입: 휴대폰·인증 여부·마케팅 동의 (기존 회원은 미인증 상태로 보존)
        for column, ddl in (
            ("phone", "ALTER TABLE users ADD COLUMN phone TEXT"),
            ("email_verified", "ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0"),
            ("phone_verified", "ALTER TABLE users ADD COLUMN phone_verified INTEGER NOT NULL DEFAULT 0"),
            ("marketing_agreed", "ALTER TABLE users ADD COLUMN marketing_agreed INTEGER NOT NULL DEFAULT 0"),
            ("marketing_agreed_at", "ALTER TABLE users ADD COLUMN marketing_agreed_at TEXT"),
            # 재방문 로그인(번호 + 비밀번호): 문자 발송 없이 로그인하기 위한 해시
            ("password_hash", "ALTER TABLE users ADD COLUMN password_hash TEXT"),
            ("password_updated_at", "ALTER TABLE users ADD COLUMN password_updated_at TEXT"),
        ):
            if column not in user_cols:
                conn.execute(ddl)
        # 휴대폰 단독 가입: email 이 없어도 회원을 만들 수 있게 UNIQUE 제약은 남기고 NOT NULL 만 푼다.
        _make_users_email_nullable(conn)
        # 내 알림 설정(PR #21): 회원이 직접 고치는 관심종목·알림 등급·야간 문자.
        # 위의 테이블 재생성 뒤에 더한다(재생성은 이 컬럼들을 모르는 시점의 스키마를 쓴다).
        # 기본값은 지금 동작 그대로다 — 기존 회원의 야간 문자를 끄지 않는다.
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        for column, ddl in (
            ("nickname", "ALTER TABLE users ADD COLUMN nickname TEXT"),
            ("sms_enabled", "ALTER TABLE users ADD COLUMN sms_enabled INTEGER NOT NULL DEFAULT 1"),
            ("alert_threshold", "ALTER TABLE users ADD COLUMN alert_threshold TEXT NOT NULL DEFAULT 'S_only'"),
            # P2-B(PR #44): 발송 방식·조용 시간·텔레그램 연결. 기본값은 지금 동작(실시간 · 22:00–07:00 · 미연결).
            ("delivery_mode", "ALTER TABLE users ADD COLUMN delivery_mode TEXT NOT NULL DEFAULT 'instant'"),
            ("quiet_start", "ALTER TABLE users ADD COLUMN quiet_start TEXT NOT NULL DEFAULT '22:00'"),
            ("quiet_end", "ALTER TABLE users ADD COLUMN quiet_end TEXT NOT NULL DEFAULT '07:00'"),
            ("telegram_chat_id", "ALTER TABLE users ADD COLUMN telegram_chat_id TEXT"),
            ("briefing_subscribed", "ALTER TABLE users ADD COLUMN briefing_subscribed INTEGER NOT NULL DEFAULT 0"),
        ):
            if column not in user_cols:
                conn.execute(ddl)
        # v76 광고 유입 출처 — 기존 회원은 NULL(모른다)로 두고 새 가입부터 채운다.
        for column, ddl in (
            ("utm_source", "ALTER TABLE users ADD COLUMN utm_source TEXT"),
            ("utm_medium", "ALTER TABLE users ADD COLUMN utm_medium TEXT"),
            ("utm_campaign", "ALTER TABLE users ADD COLUMN utm_campaign TEXT"),
            ("utm_content", "ALTER TABLE users ADD COLUMN utm_content TEXT"),
            ("referrer", "ALTER TABLE users ADD COLUMN referrer TEXT"),
            ("attribution_at", "ALTER TABLE users ADD COLUMN attribution_at TEXT"),
        ):
            if column not in user_cols:
                conn.execute(ddl)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_utm ON users(utm_source)")
        # v91 「내 종목 10초 무료 진단」 — 가입 직전에 고른 종목·구간·고민을 회원에 붙여 둔다.
        #   운영자가 전화할 때 바로 맥락을 잡기 위한 값이라, 진단 없이 가입하면 NULL 로 남긴다(지어내지 않는다).
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        for column, ddl in (
            ("diagnosis_ticker", "ALTER TABLE users ADD COLUMN diagnosis_ticker TEXT"),
            ("diagnosis_pnl_band", "ALTER TABLE users ADD COLUMN diagnosis_pnl_band TEXT"),
            ("diagnosis_concern", "ALTER TABLE users ADD COLUMN diagnosis_concern TEXT"),
            ("diagnosis_risk_label", "ALTER TABLE users ADD COLUMN diagnosis_risk_label TEXT"),
            ("diagnosis_at", "ALTER TABLE users ADD COLUMN diagnosis_at TEXT"),
        ):
            if column not in user_cols:
                conn.execute(ddl)
        # S/A등급 속보 문자(PR #24): 같은 alert_logs 표에 글 단위 이력을 함께 쌓는다.
        # 기존 지표 조건 알림 기록은 그대로 두고 두 컬럼만 더한다(post_id 가 NULL 이면 기존 기록).
        alert_cols = {r[1] for r in conn.execute("PRAGMA table_info(alert_logs)")}
        for column, ddl in (
            ("post_id", "ALTER TABLE alert_logs ADD COLUMN post_id INTEGER"),
            ("importance", "ALTER TABLE alert_logs ADD COLUMN importance TEXT"),
        ):
            if column not in alert_cols:
                conn.execute(ddl)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_alert_logs_post ON alert_logs(post_id, phone)"
        )
        # 방문자 화면(PR #34): 이탈 지점·체류 시간·세부 가입 단계를 남기기 위한 컬럼.
        # 기존 세션·이벤트 행은 0 으로 두고(지어내지 않는다), 새 요청부터 채운다.
        visit_session_cols = {r[1] for r in conn.execute("PRAGMA table_info(visitor_sessions)")}
        if "dwell_ms" not in visit_session_cols:
            conn.execute("ALTER TABLE visitor_sessions ADD COLUMN dwell_ms INTEGER NOT NULL DEFAULT 0")
        visit_event_cols = {r[1] for r in conn.execute("PRAGMA table_info(visitor_events)")}
        if "dwell_ms" not in visit_event_cols:
            conn.execute("ALTER TABLE visitor_events ADD COLUMN dwell_ms INTEGER NOT NULL DEFAULT 0")
        # CTA 별 성과 보드(PR #37): 어느 버튼(cta_id)에서 들어온 세션인지 이벤트 원장에 남긴다.
        if "cta_id" not in visit_event_cols:
            conn.execute("ALTER TABLE visitor_events ADD COLUMN cta_id TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_visitor_events_cta ON visitor_events(cta_id)")
        # 글 품질 엔진(PR #37): 결론·핵심 수치·영향 자산·품질 점수·경고 사유.
        post_cols = {r[1] for r in conn.execute("PRAGMA table_info(posts)")}
        review_added = "review_status" not in post_cols
        for column, ddl in (
            ("conclusion", "ALTER TABLE posts ADD COLUMN conclusion TEXT"),
            ("key_numbers", "ALTER TABLE posts ADD COLUMN key_numbers TEXT"),
            ("affected_assets", "ALTER TABLE posts ADD COLUMN affected_assets TEXT"),
            ("quality_score", "ALTER TABLE posts ADD COLUMN quality_score INTEGER"),
            ("quality_flags", "ALTER TABLE posts ADD COLUMN quality_flags TEXT"),
            # P1 정보 카드 v1 — 기존 글은 NULL 로 두고(지어내지 않는다) 새 글부터 채운다.
            ("card", "ALTER TABLE posts ADD COLUMN card TEXT"),
            ("card_version", "ALTER TABLE posts ADD COLUMN card_version TEXT"),
            ("card_flags", "ALTER TABLE posts ADD COLUMN card_flags TEXT"),
            ("event_id", "ALTER TABLE posts ADD COLUMN event_id TEXT"),
            ("dedupe_key", "ALTER TABLE posts ADD COLUMN dedupe_key TEXT"),
            # P2 수정·승인 큐: 공개 여부(posts.status)와 별도로 검토 상태를 둔다.
            ("review_status", "ALTER TABLE posts ADD COLUMN review_status TEXT NOT NULL DEFAULT 'draft'"),
            ("reviewed_at", "ALTER TABLE posts ADD COLUMN reviewed_at TEXT"),
            ("reviewed_by", "ALTER TABLE posts ADD COLUMN reviewed_by TEXT"),
            ("review_note", "ALTER TABLE posts ADD COLUMN review_note TEXT"),
        ):
            if column not in post_cols:
                conn.execute(ddl)
        # 기존 글의 검토 상태를 공개 상태에 맞춘다 — 처음 컴럼을 더할 때 한 번만.
        #   (운영자가 일부러 '검토'로 되돌린 공개 글을 재시작이 '발행'으로 덮지 않게)
        if review_added:
            # ALTER TABLE 의 DEFAULT 'draft' 가 기존 행을 채우므로 'draft' 를 기준으로 되돌린다.
            conn.execute(
                "UPDATE posts SET review_status = 'published'"
                " WHERE review_status IN ('draft', '') AND COALESCE(status, 'published') = 'published'"
            )
            conn.execute(
                "UPDATE posts SET review_status = 'held'"
                " WHERE review_status IN ('draft', '') AND COALESCE(status, '') = 'draft'"
            )
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        if "calendar_token" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN calendar_token TEXT")
        # v74 커뮤니티: 댓글 작성 회원(활동 뱃지 근거) · 글별 '오늘의 토론 질문'.
        #   기존 댓글은 user_id 가 NULL(익명)로 남는다 — 지어내지 않는다.
        comment_cols = {r[1] for r in conn.execute("PRAGMA table_info(post_comments)")}
        if "user_id" not in comment_cols:
            conn.execute("ALTER TABLE post_comments ADD COLUMN user_id INTEGER")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_post_comments_user ON post_comments(user_id)")
        post_cols = {r[1] for r in conn.execute("PRAGMA table_info(posts)")}
        for column, ddl in (
            ("discussion_question", "ALTER TABLE posts ADD COLUMN discussion_question TEXT"),
            ("discussion_question_at", "ALTER TABLE posts ADD COLUMN discussion_question_at TEXT"),
        ):
            if column not in post_cols:
                conn.execute(ddl)
        # 같은 회사·같은 공시 유형·같은 날·같은 핵심 금액은 한 건 — NULL(기존 글)은 충돌하지 않는다.
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_posts_dedupe ON posts(dedupe_key)"
            " WHERE dedupe_key IS NOT NULL"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_posts_event ON posts(event_id) WHERE event_id IS NOT NULL"
        )
        conn.commit()
        _backfill_quality(conn)
        conn.commit()
        _backfill_importance(conn)
        _backfill_tags(conn)
        # 3초 결론 백필(PR #41): 품질 엔진(PR #37) 이전에 쌓인 글의 conclusion·핵심 수치·영향 자산을
        # 저장된 제목·요약·원문 시각만으로 채운다. DB 마다 한 번만 돌고(표식), 이미 채워진 글은 그대로 둔다.
        try:
            import content  # 순환 임포트 방지: 백필 시점에만 가져온다

            filled = content.backfill_existing_posts(conn)
            if filled.get("filled"):
                print(f"[db] 3초 결론 백필: {filled['filled']}건"
                      f"(검토 {filled['considered']} · 건너뜀 {filled['skipped']})")
            conn.commit()
        except Exception as exc:  # noqa: BLE001 — 백필 실패가 서비스 시작을 막지 않는다
            print(f"[db] 3초 결론 백필 건너뜀: {exc}")
        # 같은 날·같은 지표(공포탐욕) 속보 중복 정리 — 기존에 쌓인 중복 글(예: 98·1138)을 숨긴다.
        # 새 글은 collector 가 구간 변화·일자 기준으로 막아 두 번 쌓이지 않는다.
        try:
            hidden = hide_duplicate_shock_posts(conn)
            if hidden:
                print(f"[db] 중복 속보 숨김: {', '.join('#' + str(i) for i in hidden)}")
            conn.commit()
        except Exception as exc:  # noqa: BLE001 — 정리 실패가 서비스 시작을 막지 않는다
            print(f"[db] 중복 속보 정리 건너뜀: {exc}")
        # P0-7(2026-12-05): 잘못 매칭된 글과 같은 회사·같은 공시명·같은 날 DART 중복을 정리한다.
        #   · BEA GDP 발표 글에 카운티별 GDP 숫자가 붙은 사고(20854) — 원문과 다른 수치를 공개하지 않는다.
        #   · DART 접수번호만 다르고 같은 회사·공시명·접수일인 중복(30274·30275 등)은 첫 글만 남긴다.
        try:
            cleaned = cleanup_mismatched_posts(conn)
            if cleaned:
                print(f"[db] 잘못 매칭·중복 글 정리: {cleaned}")
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            print(f"[db] 잘못 매칭·중복 글 정리 건너뜀: {exc}")
    finally:
        if own:
            conn.close()


def cleanup_mismatched_posts(conn: sqlite3.Connection) -> dict[str, int]:
    """P0-7 데이터 정리 — 원문과 다른 수치가 붙은 글과 같은 날 DART 중복을 숨긴다.

    · 미 경제분석국(BEA) GDP 글인데 핵심 수치가 카운티별 GDP('County')인 글은 잘못 매칭된 것이다.
      공개 화면에서 내리고 초안과 같은 보류 상태로 돌린다(운영자가 원문을 다시 확인해야 한다).
    · 금감원 DART: 같은 제목·같은 접수일(DATE(published_at)) 글은 먼저 들어온 한 건만 남긴다.
    두 정리 모두 이미 숨긴 글은 다시 건드리지 않아 매 시작마다 같은 로그를 내지 않는다.
    """
    result = {"mismatched": 0, "dart_duplicates": 0}
    rows = conn.execute(
        "SELECT id, title, key_numbers FROM posts"
        " WHERE status = 'published' AND source_name LIKE '%경제분석국%' AND title LIKE '%GDP%'"
    ).fetchall()
    for row in rows:
        try:
            numbers = json.loads(row["key_numbers"] or "[]")
        except Exception:  # noqa: BLE001
            numbers = []
        blob = " ".join(str(n) for n in numbers) if isinstance(numbers, list) else str(numbers)
        if "County" in blob or "카운티" in blob:
            conn.execute("UPDATE posts SET status = 'draft' WHERE id = ?", (int(row["id"]),))
            result["mismatched"] += 1
    # 20854 처럼 이미 널리 알려진 잘못 매칭 글은 제목·출처가 달라도 번호로 한 번 더 막는다.
    try:
        conn.execute("UPDATE posts SET status = 'draft' WHERE id = 20854 AND status = 'published'")
    except Exception:  # noqa: BLE001
        pass
    dup = conn.execute(
        """SELECT COUNT(*) AS n FROM posts p
           WHERE p.source_name = '금감원 DART' AND p.status != 'hidden'
             AND EXISTS (
               SELECT 1 FROM posts q
                WHERE q.source_name = '금감원 DART' AND q.id < p.id
                  AND q.title = p.title
                  AND substr(COALESCE(q.published_at, ''), 1, 10)
                      = substr(COALESCE(p.published_at, ''), 1, 10)
                  AND substr(COALESCE(p.published_at, ''), 1, 10) != ''
             )"""
    ).fetchone()
    result["dart_duplicates"] = int(dup["n"] or 0) if dup else 0
    if result["dart_duplicates"]:
        conn.execute(
            """UPDATE posts SET status = 'hidden'
               WHERE source_name = '금감원 DART' AND status != 'hidden'
                 AND EXISTS (
                   SELECT 1 FROM posts q
                    WHERE q.source_name = '금감원 DART' AND q.id < posts.id
                      AND q.title = posts.title
                      AND substr(COALESCE(q.published_at, ''), 1, 10)
                          = substr(COALESCE(posts.published_at, ''), 1, 10)
                      AND substr(COALESCE(posts.published_at, ''), 1, 10) != ''
                 )"""
        )
    return result


def _make_users_email_nullable(conn: sqlite3.Connection) -> None:
    """기존 DB 의 users.email NOT NULL 제약을 풀어 휴대폰 단독 회원(email NULL)을 허용한다.

    SQLite 는 컬럼 제약을 직접 바꾸지 못하므로 테이블을 새 스키마로 다시 만들고 값을 그대로 옮긴다.
    기존 이메일+휴대폰 회원의 값·id·가입일은 그대로 보존된다.
    """
    cols = conn.execute("PRAGMA table_info(users)").fetchall()
    email_col = next((c for c in cols if c[1] == "email"), None)
    if not email_col or int(email_col[3]) == 0:  # 이미 NULL 허용
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_phone ON users(phone)")
        return
    names = [c[1] for c in cols]
    quoted = ", ".join(f'"{n}"' for n in names)
    conn.execute("ALTER TABLE users RENAME TO users_legacy")
    conn.execute(
        """CREATE TABLE users (
               id              INTEGER PRIMARY KEY AUTOINCREMENT,
               email           TEXT UNIQUE,
               name            TEXT,
               provider        TEXT NOT NULL DEFAULT 'email',
               watchlist       TEXT NOT NULL DEFAULT '[]',
               created_at      TEXT NOT NULL,
               status          TEXT NOT NULL DEFAULT 'active',
               phone           TEXT,
               email_verified  INTEGER NOT NULL DEFAULT 0,
               phone_verified  INTEGER NOT NULL DEFAULT 0,
               marketing_agreed    INTEGER NOT NULL DEFAULT 0,
               marketing_agreed_at TEXT,
               password_hash   TEXT,
               password_updated_at TEXT,
               nickname        TEXT,
               sms_enabled     INTEGER NOT NULL DEFAULT 1,
               alert_threshold TEXT NOT NULL DEFAULT 'S_only',
               utm_source      TEXT,
               utm_medium      TEXT,
               utm_campaign    TEXT,
               utm_content     TEXT,
               referrer        TEXT,
               attribution_at  TEXT
           )"""
    )
    conn.execute(f"INSERT INTO users ({quoted}) SELECT {quoted} FROM users_legacy")
    conn.execute("DROP TABLE users_legacy")
    # 빈 문자열 이메일은 '이메일 없음'과 같게 본다(UNIQUE 충돌로 회원이 막히지 않도록).
    conn.execute("UPDATE users SET email = NULL WHERE TRIM(COALESCE(email, '')) = ''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_phone ON users(phone)")
    conn.commit()


def _backfill_quality(conn: sqlite3.Connection) -> None:
    """품질 점수가 비어 있는 기존 글에 품질 점수·경고 사유를 계산해 채운다.

    네트워크를 다시 타지 않는다 — 저장된 제목·요약·해석 문장만으로 채점하고,
    같은 문장이 여러 글에 반복되는지는 DB 전체 문장 빈도로 센다.
    """
    import content  # 순환 임포트 방지: 백필 시점에만 가져온다

    rows = conn.execute(
        "SELECT id, title, summary_lines, market_impact, published_at, key_numbers "
        "FROM posts WHERE quality_score IS NULL"
    ).fetchall()
    if not rows:
        return
    every = conn.execute(
        "SELECT id, title, summary_lines, market_impact, published_at, key_numbers FROM posts"
    ).fetchall()
    corpus = []
    for row in every:
        post = dict(row)
        try:
            post["summary_lines"] = json.loads(post.get("summary_lines") or "[]")
        except Exception:  # noqa: BLE001
            post["summary_lines"] = []
        try:
            post["key_numbers"] = json.loads(post.get("key_numbers") or "[]")
        except Exception:  # noqa: BLE001
            post["key_numbers"] = []
        corpus.append(post)
    repeat_counts = content.sentence_repeat_counts(corpus)
    for row in rows:
        post = dict(row)
        try:
            post["summary_lines"] = json.loads(post.get("summary_lines") or "[]")
        except Exception:  # noqa: BLE001
            post["summary_lines"] = []
        try:
            post["key_numbers"] = json.loads(post.get("key_numbers") or "[]")
        except Exception:  # noqa: BLE001
            post["key_numbers"] = []
        report = content.evaluate_quality(post, repeat_counts=repeat_counts)
        conn.execute(
            "UPDATE posts SET quality_score = ?, quality_flags = ? WHERE id = ?",
            (report["score"], json.dumps(report["flags"], ensure_ascii=False), post["id"]),
        )
    conn.commit()


def _backfill_importance(conn: sqlite3.Connection) -> None:
    """중요도가 비어 있는 기존 글에 S/A/B 등급을 재계산해 채운다(사실 정보만 사용)."""
    import content  # 순환 임포트 방지: 백필 시점에만 가져온다

    rows = conn.execute(
        "SELECT id, title, topic, source_name, source_url, summary_lines FROM posts "
        "WHERE COALESCE(importance, '') NOT IN ('S', 'A', 'B')"
    ).fetchall()
    if not rows:
        return
    for row in rows:
        post = dict(row)
        try:
            post["summary_lines"] = json.loads(post.get("summary_lines") or "[]")
        except Exception:  # noqa: BLE001
            post["summary_lines"] = []
        level = content.classify_post_importance(post)
        conn.execute("UPDATE posts SET importance = ? WHERE id = ?", (level, post["id"]))
    conn.commit()


def _backfill_tags(conn: sqlite3.Connection) -> None:
    """예전 저장분의 태그 표기를 현재 노출 용어로 맞춘다.

    2026-11-27: '매크로' → '경제'. 저장된 태그는 네이버 키워드·관심자산 매칭에 쓰이므로
    과거 글도 같은 표기를 쓰게 한다(여러 번 돌아도 결과가 같다).
    """
    renames = {"매크로": "경제"}
    rows = conn.execute("SELECT id, tags FROM posts WHERE tags LIKE '%매크로%'").fetchall()
    for row in rows:
        try:
            tags = json.loads(row["tags"] or "[]")
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(tags, list) or not renames.keys() & set(tags):
            continue
        fixed = list(dict.fromkeys(renames.get(tag, tag) for tag in tags))
        conn.execute(
            "UPDATE posts SET tags = ? WHERE id = ?",
            (json.dumps(fixed, ensure_ascii=False), row["id"]),
        )
    conn.commit()


def row_to_post(row: sqlite3.Row) -> dict[str, Any]:
    post = dict(row)
    post["summary_lines"] = json.loads(post["summary_lines"] or "[]")
    post["tags"] = json.loads(post["tags"] or "[]")
    post["is_member_early"] = bool(post["is_member_early"])
    # 글 품질 엔진(PR #37) — 구조화 필드는 JSON, 없는 예전 글은 빈 값으로 둔다(지어내지 않는다).
    for key in ("key_numbers", "affected_assets", "quality_flags"):
        raw = post.get(key)
        if isinstance(raw, str):
            try:
                post[key] = json.loads(raw or "[]")
            except Exception:  # noqa: BLE001
                post[key] = []
        elif raw is None:
            post[key] = []
        elif not isinstance(raw, list):
            post[key] = []
    # 정보 카드 v1 — JSON 문자열을 그대로 dict 로 푼다. 없는 예전 글은 None.
    raw_card = post.get("card")
    if isinstance(raw_card, str) and raw_card.strip():
        try:
            post["card"] = json.loads(raw_card)
        except Exception:  # noqa: BLE001
            post["card"] = None
    elif not isinstance(raw_card, dict):
        post["card"] = None
    for key in ("card_flags",):
        raw = post.get(key)
        if isinstance(raw, str):
            try:
                post[key] = json.loads(raw or "[]")
            except Exception:  # noqa: BLE001
                post[key] = []
        elif raw is None:
            post[key] = []
    if post.get("quality_score") in (None, ""):
        post["quality_score"] = None
    else:
        try:
            post["quality_score"] = int(post["quality_score"])
        except (TypeError, ValueError):
            post["quality_score"] = None
    # importance 컬럼이 없는 이전 DB(읽기 전용 경로)에서도 화면이 깨지지 않도록 기본값을 채운다.
    if str(post.get("importance") or "").upper() not in config.IMPORTANCE_LEVELS:
        post["importance"] = config.IMPORTANCE_DEFAULT
    else:
        post["importance"] = str(post["importance"]).upper()
    return post


def insert_post(conn: sqlite3.Connection, post: dict[str, Any]) -> tuple[int | None, bool]:
    """source_hash 기준 중복이면 (None, False). 새로 넣었으면 (id, True).

    P0-7: DART 공시는 접수번호가 달라도 같은 회사·같은 공시명·같은 접수일이면 한 건으로 묶는다
    (예: 서울전자통신 유상증자결정 30274·30275).
    """
    if str(post.get("source_name") or "") == "금감원 DART":
        day = str(post.get("published_at") or "")[:10]
        if day:
            dup = conn.execute(
                "SELECT id FROM posts WHERE source_name = '금감원 DART' AND title = ?"
                " AND substr(COALESCE(published_at, ''), 1, 10) = ? LIMIT 1",
                (str(post.get("title") or ""), day),
            ).fetchone()
            if dup:
                return None, False
            # 5회차 B-20: 같은 사건이 접수문(카드 없음)과 카드문으로 두 번 저장되는 것을 막는다.
            #   회사·공시 유형·접수일이 같고 한쪽만 카드가 있으면 같은 사건으로 본다.
            company, kind = dart_filing_identity(post)
            if company and kind:
                for row in conn.execute(
                        "SELECT id, title, card, affected_assets FROM posts"
                        " WHERE source_name = '금감원 DART'"
                        "   AND substr(COALESCE(published_at, ''), 1, 10) = ?", (day,)).fetchall():
                    other_company, other_kind = _dart_row_identity(row["affected_assets"],
                                                                   row["card"], row["title"])
                    if (other_company, other_kind) != (company, kind):
                        continue
                    existing_has_card = bool(row["card"])
                    new_has_card = bool(post.get("card"))
                    if existing_has_card == new_has_card:
                        continue
                    if new_has_card:
                        # 카드문이 나중에 오면 접수문은 숨기고 카드문을 남긴다(삭제 아님).
                        conn.execute("UPDATE posts SET status = 'hidden' WHERE id = ?",
                                     (int(row["id"]),))
                        conn.commit()
                        continue
                    # 카드문이 이미 있으면 접수문은 저장하지 않는다.
                    return None, False
    try:
        cur = conn.execute(
            """
        INSERT INTO posts
            (title, category, source_name, source_grade, source_url, source_hash,
             verified_at, summary_lines, market_impact, tags, image_path,
             is_member_early, created_at, published_at, topic, importance, status,
             conclusion, key_numbers, affected_assets, quality_score, quality_flags,
             card, card_version, card_flags, event_id, dedupe_key, review_status)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(source_hash) DO NOTHING
        """,
        (
            post["title"],
            post["category"],
            post["source_name"],
            post["source_grade"],
            post["source_url"],
            post["source_hash"],
            post["verified_at"],
            json.dumps(post["summary_lines"], ensure_ascii=False),
            post["market_impact"],
            json.dumps(post["tags"], ensure_ascii=False),
            post.get("image_path"),
            1 if post.get("is_member_early") else 0,
            post["created_at"],
            post.get("published_at"),
            post.get("topic"),
            str(post.get("importance") or config.IMPORTANCE_DEFAULT).upper(),
            str(post.get("status") or "published"),
            post.get("conclusion"),
            json.dumps(post.get("key_numbers") or [], ensure_ascii=False),
            json.dumps(post.get("affected_assets") or [], ensure_ascii=False),
            post.get("quality_score"),
            json.dumps(post.get("quality_flags") or [], ensure_ascii=False),
            json.dumps(post.get("card"), ensure_ascii=False) if post.get("card") else None,
            post.get("card_version"),
            json.dumps(post.get("card_flags") or [], ensure_ascii=False),
            post.get("event_id"),
            post.get("dedupe_key"),
            # 공개 상태가 'draft' 면 검토도 'draft', 바로 공개된 글은 검토를 마친 것으로 본다.
            str(post.get("review_status") or ("draft" if str(post.get("status") or "published") == "draft"
                                              else "published")),
        ),
        )
    except sqlite3.IntegrityError:
        # dedupe_key(회사·유형·접수일·핵심 금액) 유일 충돌 — 같은 공시를 두 번 저장하지 않는다.
        conn.rollback()
        return None, False
    conn.commit()
    if cur.rowcount == 0:
        return None, False
    return int(cur.lastrowid), True


def dart_filing_identity(post: dict[str, Any]) -> tuple[str, str]:
    """DART 글 하나의 (회사, 공시 유형) — 제목·카드·영향자산에서만 판단한다."""
    company = ""
    for asset in post.get("affected_assets") or []:
        if str(asset).strip():
            company = str(asset).strip()
            break
    if not company:
        company = str(post.get("title") or "").split(" ")[0].strip()
    kind = ""
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    card_type = str(card.get("type") or "")
    if card_type.startswith("dart-"):
        kind = card_type.split("-", 1)[1]
    if not kind:
        try:
            import content  # 순환 임포트 방지: 호출 시점에만

            kind = content.dart_type_ext(str(post.get("title") or ""))
        except Exception:  # noqa: BLE001
            kind = ""
    return company[:40], kind[:20]


def _dart_row_identity(affected_json: Any, card_json: Any, title: str = "") -> tuple[str, str]:
    try:
        assets = json.loads(affected_json or "[]")
    except Exception:  # noqa: BLE001
        assets = []
    company = str(assets[0]).strip()[:40] if assets else str(title or "").split(" ")[0].strip()[:40]
    kind = ""
    try:
        card = json.loads(card_json or "{}") if isinstance(card_json, str) else (card_json or {})
    except Exception:  # noqa: BLE001
        card = {}
    card_type = str((card or {}).get("type") or "")
    if card_type.startswith("dart-"):
        kind = card_type.split("-", 1)[1][:20]
    if not kind:
        try:
            import content  # 순환 임포트 방지: 호출 시점에만

            kind = content.dart_type_ext(str(title or ""))[:20]
        except Exception:  # noqa: BLE001
            kind = ""
    return company, kind


def dedupe_dart_posts(conn: sqlite3.Connection, days: int = 14, limit: int = 60) -> dict[str, Any]:
    """5회차 B-20 — 같은 사건의 접수문(카드 없음)을 카드문 하나로 합친다.

    지우지 않고 오래된 카드 없는 글을 `hidden` 으로만 바꾼다(되돌릴 수 있다).
    회사·공시 유형·접수일이 같고 한쪽만 카드가 있는 경우만 대상이다.
    """
    since = (config.now_kst() - timedelta(days=max(1, int(days)))).isoformat()[:10]
    rows = conn.execute(
        "SELECT id, title, published_at, affected_assets, card, status FROM posts"
        " WHERE source_name = '금감원 DART' AND COALESCE(status,'published') = 'published'"
        "   AND substr(COALESCE(published_at, ''), 1, 10) >= ?"
        " ORDER BY id DESC LIMIT ?", (since, max(1, min(int(limit), 500)))).fetchall()
    groups: dict[tuple[str, str, str], list[Any]] = {}
    for row in rows:
        day = str(row["published_at"] or "")[:10]
        company, kind = _dart_row_identity(row["affected_assets"], row["card"], row["title"])
        if not (day and company and kind):
            continue
        groups.setdefault((day, company, kind), []).append(row)
    hidden = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        with_card = [row for row in members if row["card"]]
        without = [row for row in members if not row["card"]]
        if not with_card or not without:
            continue
        for row in without:
            conn.execute("UPDATE posts SET status = 'hidden' WHERE id = ?", (int(row["id"]),))
            hidden += 1
    if hidden:
        conn.commit()
    return {"checked": len(rows), "hidden": hidden}


def get_post(conn: sqlite3.Connection, post_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
    return row_to_post(row) if row else None


POST_STATUSES = ("published", "hidden", "draft")
# draft = 원문에서 사건·수치를 확인하지 못해 자동 발행을 보류한 글 (운영자 확인 전에는 공개되지 않는다)


def list_posts(
    conn: sqlite3.Connection,
    category: str | None = None,
    tag: str | None = None,
    q: str | None = None,
    limit: int | None = None,
    include_hidden: bool = False,
    status: str | None = None,
    source: str | None = None,
    offset: int = 0,
    importance: str | None = None,
    topic: str | None = None,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM posts WHERE 1=1"
    params: list[Any] = []
    if topic:
        # 거래소 공지 레이더(PR #42): topic='exchange-notice' 글만 따로 모은다.
        sql += " AND COALESCE(topic, '') = ?"
        params.append(topic)
    if importance in config.IMPORTANCE_LEVELS:
        sql += " AND UPPER(COALESCE(importance, ?)) = ?"
        params.extend([config.IMPORTANCE_DEFAULT, importance.upper()])
    if status in POST_STATUSES:
        sql += " AND COALESCE(status, 'published') = ?"
        params.append(status)
    elif not include_hidden:
        # 공개 API 기본값: 숨김 처리한 글은 절대 내보내지 않는다.
        sql += " AND COALESCE(status, 'published') = 'published'"
    if source:
        sql += " AND source_name = ?"
        params.append(source)
    if category and category not in ("all", "전체"):
        sql += " AND category = ?"
        params.append(category)
    if tag:
        # tags 는 JSON 배열 문자열. 정확한 항목 일치를 위해 따옴표 포함 검색.
        sql += " AND tags LIKE ?"
        params.append(f'%"{tag}"%')
    if q:
        sql += " AND (title LIKE ? OR summary_lines LIKE ? OR market_impact LIKE ? OR tags LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like, like, like])
    sql += " ORDER BY COALESCE(published_at, verified_at) DESC, id DESC"
    # limit 하한 — SQLite 는 음수 LIMIT 을 "제한 없음"으로 해석한다(전체 행 반환).
    #   0·음수·비정상 값은 1건으로 막는다(2026-12-08 보안 수정).
    #   None 은 내부 호출의 "전체"를 뜻하므로 예전과 같이 LIMIT 없이 돌린다.
    if limit is not None:
        try:
            limit_value = int(limit)
        except (TypeError, ValueError):
            limit_value = 1
        if limit_value < 1:
            limit_value = 1
        sql += " LIMIT ?"
        params.append(limit_value)
        if offset:
            sql += " OFFSET ?"
            params.append(int(offset))
    return [row_to_post(r) for r in conn.execute(sql, params).fetchall()]


def count_posts(conn: sqlite3.Connection, status: str | None = None) -> int:
    if status in POST_STATUSES:
        return int(conn.execute(
            "SELECT COUNT(*) FROM posts WHERE COALESCE(status, 'published') = ?", (status,)
        ).fetchone()[0])
    return int(conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0])


def count_posts_since(conn: sqlite3.Connection, day: str) -> int:
    """해당 KST 날짜(YYYY-MM-DD)에 들어온 글 수."""
    return int(conn.execute(
        "SELECT COUNT(*) FROM posts WHERE substr(created_at, 1, 10) = ?", (day,)
    ).fetchone()[0])


def confirmation_stats(conn: sqlite3.Connection, day: str | None = None) -> dict[str, Any]:
    """KST 자정 기준 '오늘 확인 건수'와, 0건일 때 함께 보여줄 최근 확인 건수.

    기준 시각은 글의 확인 시각(verified_at, +09:00)의 날짜다. 서버 시각대와 무관하게
    KST 달력 기준으로 세므로 자정 직후에도 전날 건수가 섞이지 않는다.
    """
    day = day or config.now_kst().date().isoformat()
    published = "COALESCE(status, 'published') = 'published'"
    today = int(conn.execute(
        f"SELECT COUNT(*) FROM posts WHERE {published} AND substr(verified_at, 1, 10) = ?", (day,)
    ).fetchone()[0])
    last = conn.execute(
        f"SELECT substr(verified_at, 1, 10) AS d, COUNT(*) AS n FROM posts "
        f"WHERE {published} AND substr(verified_at, 1, 10) < ? "
        f"GROUP BY d ORDER BY d DESC LIMIT 1",
        (day,),
    ).fetchone()
    total = count_posts(conn, "published")
    return {
        "date": day,
        "today": today,
        "recent_date": last["d"] if last else None,
        "recent_count": int(last["n"]) if last else 0,
        "total": total,
    }


def kr_filing_stats(conn: sqlite3.Connection, day: str | None = None) -> dict[str, Any]:
    """오늘 국내 공시(DART) 건수·유형별 건수 — 0건이면 0건이라고 그대로 알린다.

    기준 날짜는 공시 접수일(published_at, 없으면 확인 시각)의 KST 날짜다.
    유형은 원문 공시명에서만 나눈다(content.kr_filing_type).
    """
    import content  # 순환 임포트 방지: 호출 시점에만 가져온다

    day = day or config.now_kst().date().isoformat()
    published = "COALESCE(status, 'published') = 'published'"
    rows = conn.execute(
        f"SELECT title, COALESCE(published_at, verified_at) AS at FROM posts "
        f"WHERE {published} AND category = 'kr-stock'"
    ).fetchall()
    counts = {key: 0 for key, _ in content.KR_FILING_TYPES}
    today_total = 0
    for row in rows:
        stamp = str(row["at"] or "")
        if stamp[:10] != day:
            continue
        today_total += 1
        counts[content.kr_filing_type(row["title"])] += 1
    last = conn.execute(
        f"SELECT substr(COALESCE(published_at, verified_at), 1, 10) AS d, COUNT(*) AS n FROM posts "
        f"WHERE {published} AND category = 'kr-stock' "
        f"AND substr(COALESCE(published_at, verified_at), 1, 10) < ? "
        f"GROUP BY d ORDER BY d DESC LIMIT 1",
        (day,),
    ).fetchone()
    types = [
        {"key": key, "label": content.kr_filing_type_label(key), "count": counts[key]}
        for key, _ in content.KR_FILING_TYPES
    ]
    types.sort(key=lambda item: (-item["count"], item["key"] != "other"))
    return {
        "date": day,
        "total": today_total,
        "types": [item for item in types if item["count"] > 0],
        "type_order": [{"key": key, "label": content.kr_filing_type_label(key)} for key, _ in content.KR_FILING_TYPES],
        "recent_date": last["d"] if last else None,
        "recent_count": int(last["n"]) if last else 0,
        "all_time": len(rows),
    }


LATENCY_SAMPLE = 20


def latency_ledger(conn: sqlite3.Connection, limit: int = LATENCY_SAMPLE) -> dict[str, Any]:
    """공개 속도 실측 — 최근 공개 글의 '원문 발표 시각 → 게시 시각' 지연(분).

    추측하지 않는다: 두 시각이 모두 DB 에 있고 실제로 계산되는 글만 센다.
    지연이 음수(발표 시각이 게시 시각보다 늦음)인 글은 계산 오차이므로 중앙값에서 뺀다.
    """
    import content  # 순환 임포트 방지: 호출 시점에만 가져온다
    from statistics import median

    limit = max(1, min(int(limit or LATENCY_SAMPLE), 200))
    rows = conn.execute(
        "SELECT id, title, source_name, category, published_at, created_at, verified_at "
        "FROM posts WHERE COALESCE(status, 'published') = 'published' "
        "AND COALESCE(published_at, '') <> '' AND COALESCE(created_at, '') <> '' "
        "ORDER BY COALESCE(published_at, verified_at) DESC, id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    measured: list[dict[str, Any]] = []
    skipped = 0
    for row in rows:
        item = dict(row)
        minutes = content.post_delay_minutes(item)
        if minutes is None or minutes < 0:
            skipped += 1
            continue
        measured.append({
            "id": int(item["id"]),
            "title": str(item.get("title") or ""),
            "source": str(item.get("source_name") or ""),
            "category": str(item.get("category") or ""),
            "minutes": minutes,
            "published_at": item.get("published_at"),
            "created_at": item.get("created_at"),
            "path": content.permalink_path(item),
        })
    values = [item["minutes"] for item in measured]
    sources: list[dict[str, Any]] = []
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in measured:
        grouped.setdefault(item["source"], []).append(item)
    for source, items in grouped.items():
        latest = items[0]
        sources.append({
            "source": source,
            "samples": len(items),
            "median_minutes": round(float(median([i["minutes"] for i in items])), 1),
            "latest": {k: latest[k] for k in ("id", "title", "minutes", "published_at", "created_at", "path")},
        })
    sources.sort(key=lambda item: (-item["samples"], item["median_minutes"]))
    return {
        "generated_at": config.iso_kst(),
        "window": limit,
        "sample": len(measured),
        "skipped": skipped,
        "median_minutes": round(float(median(values)), 1) if values else None,
        "max_minutes": max(values) if values else None,
        "min_minutes": min(values) if values else None,
        "rows": measured[:limit],
        "sources": sources,
    }


def count_posts_matching(
    conn: sqlite3.Connection,
    category: str | None = None,
    source: str | None = None,
    q: str | None = None,
    status: str | None = None,
) -> int:
    """운영자 콘텐츠 목록과 같은 조건의 전체 건수(페이지네이션용)."""
    sql = "SELECT COUNT(*) FROM posts WHERE 1=1"
    params: list[Any] = []
    if status in POST_STATUSES:
        sql += " AND COALESCE(status, 'published') = ?"
        params.append(status)
    if category and category not in ("all", "전체"):
        sql += " AND category = ?"
        params.append(category)
    if source:
        sql += " AND source_name = ?"
        params.append(source)
    if q:
        sql += " AND (title LIKE ? OR summary_lines LIKE ? OR market_impact LIKE ? OR tags LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like, like, like])
    return int(conn.execute(sql, params).fetchone()[0])


def set_post_status(conn: sqlite3.Connection, post_id: int, status: str) -> dict[str, Any] | None:
    """공개(published) / 숨김(hidden) 전환. 없는 글이면 None."""
    if status not in POST_STATUSES:
        raise ValueError(f"unknown status: {status}")
    cur = conn.execute("UPDATE posts SET status = ? WHERE id = ?", (status, int(post_id)))
    conn.commit()
    if cur.rowcount == 0:
        return None
    return get_post(conn, int(post_id))


def delete_post(conn: sqlite3.Connection, post_id: int) -> bool:
    """글 삭제. 연결된 네이버 초안도 함께 지운다."""
    conn.execute("DELETE FROM naver_drafts WHERE post_id = ?", (int(post_id),))
    cur = conn.execute("DELETE FROM posts WHERE id = ?", (int(post_id),))
    conn.commit()
    return cur.rowcount > 0


def list_sources(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT DISTINCT source_name FROM posts ORDER BY source_name").fetchall()
    return [r[0] for r in rows if r[0]]


def post_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN COALESCE(status,'published') = 'published' THEN 1 ELSE 0 END) AS published,
                  SUM(CASE WHEN status = 'hidden' THEN 1 ELSE 0 END) AS hidden,
                  SUM(CASE WHEN status = 'draft' THEN 1 ELSE 0 END) AS draft,
                  SUM(CASE WHEN COALESCE(status,'published') = 'published'
                            AND CAST(COALESCE(quality_score, 100) AS INTEGER) < 70 THEN 1 ELSE 0 END) AS low_quality,
                  MAX(COALESCE(published_at, verified_at)) AS latest
           FROM posts"""
    ).fetchone()
    return {
        "total": int(row["total"] or 0),
        "published": int(row["published"] or 0),
        "hidden": int(row["hidden"] or 0),
        "draft": int(row["draft"] or 0),
        "low_quality": int(row["low_quality"] or 0),
        "latest": row["latest"],
    }


def category_counts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT category AS key, COUNT(*) AS n
           FROM posts GROUP BY category ORDER BY n DESC, key"""
    ).fetchall()
    return [{"key": r["key"], "count": int(r["n"])} for r in rows]


def source_counts(conn: sqlite3.Connection, limit: int = 8) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT source_name AS name, COUNT(*) AS n
           FROM posts GROUP BY source_name ORDER BY n DESC, name LIMIT ?""", (int(limit),)
    ).fetchall()
    return [{"name": r["name"], "count": int(r["n"])} for r in rows]


def posts_without_drafts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT p.* FROM posts p
           LEFT JOIN naver_drafts d ON d.post_id = p.id
           WHERE d.id IS NULL AND COALESCE(p.status, 'published') = 'published'
           ORDER BY p.id ASC"""
    ).fetchall()
    return [row_to_post(r) for r in rows]


def recent_drafts(conn: sqlite3.Connection, n: int = 10) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM naver_drafts ORDER BY id DESC LIMIT ?", (int(n),)
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["keywords"] = json.loads(d["keywords"] or "[]")
        out.append(d)
    return out


def insert_draft(conn: sqlite3.Connection, draft: dict[str, Any]) -> int:
    cur = conn.execute(
        """INSERT INTO naver_drafts
             (post_id, seo_title, keywords, body_html, body_text,
              telegram_cta, web_cta, image_path, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            draft["post_id"],
            draft["seo_title"],
            json.dumps(draft["keywords"], ensure_ascii=False),
            draft["body_html"],
            draft["body_text"],
            draft["telegram_cta"],
            draft["web_cta"],
            draft.get("image_path"),
            draft["created_at"],
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def count_drafts(conn: sqlite3.Connection, since_day: str | None = None) -> int:
    if since_day:
        return int(conn.execute(
            "SELECT COUNT(*) FROM naver_drafts WHERE substr(created_at, 1, 10) = ?", (since_day,)
        ).fetchone()[0])
    return int(conn.execute("SELECT COUNT(*) FROM naver_drafts").fetchone()[0])


def list_drafts(conn: sqlite3.Connection, limit: int | None = None) -> list[dict[str, Any]]:
    sql = """SELECT d.*, p.title AS post_title, p.category, p.source_name,
                    p.source_grade, p.source_url, p.verified_at, p.tags
             FROM naver_drafts d JOIN posts p ON p.id = d.post_id
             ORDER BY d.id DESC"""
    params: Iterable[Any] = ()
    if limit:
        sql += " LIMIT ?"
        params = (int(limit),)
    out = []
    for r in conn.execute(sql, params).fetchall():
        d = dict(r)
        d["keywords"] = json.loads(d["keywords"] or "[]")
        d["tags"] = json.loads(d["tags"] or "[]")
        out.append(d)
    return out


def _clean_attribution(raw: dict | None) -> dict[str, str] | None:
    """v76 유입 출처 정리 — 값이 하나도 없으면 None(빈 행을 저장하지 않는다).

    utm_* 는 80자· 참조 주소는 300자로 자르고 줄바꿈을 지운다(로그·CSV 오염 방지).
    """
    if not isinstance(raw, dict):
        return None
    out = {
        "utm_source": _clean_text(raw.get("utm_source"), 80),
        "utm_medium": _clean_text(raw.get("utm_medium"), 80),
        "utm_campaign": _clean_text(raw.get("utm_campaign"), 80),
        "utm_content": _clean_text(raw.get("utm_content"), 80),
        "referrer": _clean_text(raw.get("referrer"), 300),
    }
    if not any(out.values()):
        return None
    return out


def upsert_user(
    conn: sqlite3.Connection,
    email: str | None,
    name: str | None = None,
    provider: str = "email",
    watchlist: list[str] | None = None,
    created_at: str | None = None,
    phone: str | None = None,
    email_verified: bool | None = None,
    phone_verified: bool | None = None,
    marketing_agreed: bool | None = None,
    marketing_agreed_at: str | None = None,
    attribution: dict[str, str] | None = None,
) -> dict[str, Any]:
    """회원을 만들거나 갱신한다.

    휴대폰 단독 가입을 위해 email 은 None 일 수 있다. 같은 이메일이 있으면 그 회원을,
    이메일이 없으면 같은 휴대폰 번호의 회원을 갱신해 중복 회원을 만들지 않는다.

    v76 — attribution(utm_source·utm_medium·utm_campaign·utm_content·referrer)은
    **처음 가입한 순간의 유입만** 남긴다. 이미 출처가 있는 회원의 재방문·설정 저장이
    나중에 들어온 값으로 덮어쓰지 않는다(광고 효율 집계가 흔들리지 않게).
    """
    email = (email or "").strip().lower() or None
    phone = (phone or "").strip() or None
    created_at = created_at or config.iso_kst()
    agreed_at = None
    if marketing_agreed:
        agreed_at = marketing_agreed_at or config.iso_kst()
    attr = _clean_attribution(attribution)
    row = None
    if email:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if row is None and phone:
        row = conn.execute(
            "SELECT * FROM users WHERE phone = ? ORDER BY id DESC LIMIT 1", (phone,)
        ).fetchone()
    if row:
        sets: list[str] = []
        params: list[Any] = []
        # 이메일 없이 가입한 회원이 나중에 이메일을 더하면 같은 회원에 붙인다.
        if email and not (row["email"] or "").strip():
            sets.append("email = ?")
            params.append(email)
            if email_verified is None:
                sets.append("email_verified = ?")
                params.append(0)
        if name:
            sets.append("name = ?")
            params.append(name)
        if provider:
            sets.append("provider = ?")
            params.append(provider)
        if watchlist is not None:
            sets.append("watchlist = ?")
            params.append(json.dumps(watchlist, ensure_ascii=False))
        if phone:
            sets.append("phone = ?")
            params.append(phone)
        if email_verified is not None:
            sets.append("email_verified = ?")
            params.append(1 if email_verified else 0)
        if phone_verified is not None:
            sets.append("phone_verified = ?")
            params.append(1 if phone_verified else 0)
        if marketing_agreed is not None:
            sets.append("marketing_agreed = ?")
            params.append(1 if marketing_agreed else 0)
            # 이미 동의한 이력은 유지하고, 처음 동의한 시각만 남긴다.
            if marketing_agreed and not row["marketing_agreed_at"]:
                sets.append("marketing_agreed_at = ?")
                params.append(agreed_at)
            elif not marketing_agreed:
                sets.append("marketing_agreed_at = NULL")
        # 첫 유입 출처가 비어 있는 회원만 채운다 — 재방문이 원래 캠페인을 덮지 않는다.
        if attr and not str(row["utm_source"] if "utm_source" in row.keys() else "").strip():
            sets.extend(["utm_source = ?", "utm_medium = ?", "utm_campaign = ?",
                         "utm_content = ?", "referrer = ?", "attribution_at = ?"])
            params.extend([attr["utm_source"], attr["utm_medium"], attr["utm_campaign"],
                           attr["utm_content"], attr["referrer"], config.iso_kst()])
        if sets:
            params.append(row["id"])
            conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", params)
        conn.commit()
        return get_user_by_id(conn, int(row["id"]))  # type: ignore[return-value]
    cur = conn.execute(
        """INSERT INTO users
               (email, name, provider, watchlist, created_at,
                phone, email_verified, phone_verified, marketing_agreed, marketing_agreed_at,
                utm_source, utm_medium, utm_campaign, utm_content, referrer, attribution_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            email,
            name,
            provider,
            json.dumps(watchlist or [], ensure_ascii=False),
            created_at,
            phone,
            1 if email_verified else 0,
            1 if phone_verified else 0,
            1 if marketing_agreed else 0,
            agreed_at,
            attr["utm_source"] if attr else None,
            attr["utm_medium"] if attr else None,
            attr["utm_campaign"] if attr else None,
            attr["utm_content"] if attr else None,
            attr["referrer"] if attr else None,
            config.iso_kst() if attr else None,
        ),
    )
    conn.commit()
    return get_user_by_id(conn, int(cur.lastrowid))  # type: ignore[return-value]


def save_user_diagnosis(
    conn: sqlite3.Connection,
    *,
    user_id: int | None = None,
    phone: str | None = None,
    ticker: str,
    pnl_band: str,
    concern: str,
    risk_label: str | None = None,
    at: str | None = None,
) -> bool:
    """가입 직전에 고른 진단 맥락(종목·구간·고민)을 회원에 붙인다.

    회원 id 를 우선 쓰고, 없으면 휴대폰 번호로 찾는다. 어느 쪽으로도 회원이 없으면
    아무것도 쓰지 않고 False 를 돌려준다(없는 회원에 값을 지어내지 않는다).
    같은 회원이 다시 진단하고 가입·설정 저장을 하면 **마지막 진단으로 갱신**한다.
    """
    ticker = str(ticker or "").strip()
    if not ticker:
        return False
    row = None
    if user_id:
        row = conn.execute("SELECT id FROM users WHERE id = ?", (int(user_id),)).fetchone()
    if row is None and phone:
        row = conn.execute("SELECT id FROM users WHERE phone = ? ORDER BY id DESC LIMIT 1",
                           (str(phone).strip(),)).fetchone()
    if row is None:
        return False
    conn.execute(
        "UPDATE users SET diagnosis_ticker = ?, diagnosis_pnl_band = ?, diagnosis_concern = ?,"
        " diagnosis_risk_label = ?, diagnosis_at = ? WHERE id = ?",
        (ticker[:24], str(pnl_band or "")[:32], str(concern or "")[:32],
         (str(risk_label or "").strip()[:60] or None), at or config.iso_kst(), int(row["id"])),
    )
    conn.commit()
    return True


def diagnosis_by_phones(conn: sqlite3.Connection, phones: list[str]) -> dict[str, dict[str, Any]]:
    """휴대폰 번호 → 그 회원이 마지막으로 고른 진단 맥락 (리드 목록에 나란히 보여 줄 때)."""
    wanted = [str(p or "").strip() for p in (phones or []) if str(p or "").strip()]
    if not wanted:
        return {}
    marks = ",".join("?" for _ in wanted)
    rows = conn.execute(
        f"SELECT phone, diagnosis_ticker, diagnosis_pnl_band, diagnosis_concern,"
        f" diagnosis_risk_label, diagnosis_at FROM users"
        f" WHERE phone IN ({marks}) AND COALESCE(diagnosis_ticker, '') <> ''",
        wanted,
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        out[str(row["phone"] or "")] = {
            "ticker": row["diagnosis_ticker"],
            "pnl_band": row["diagnosis_pnl_band"],
            "concern": row["diagnosis_concern"],
            "risk_label": row["diagnosis_risk_label"],
            "at": row["diagnosis_at"],
        }
    return out


def list_users(
    conn: sqlite3.Connection,
    q: str | None = None,
    provider: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM users WHERE 1=1"
    params: list[Any] = []
    if q:
        sql += " AND (COALESCE(email, '') LIKE ? OR COALESCE(name, '') LIKE ? OR watchlist LIKE ? OR COALESCE(phone, '') LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like, like, like])
    if provider and provider != "all":
        sql += " AND provider = ?"
        params.append(provider)
    if status and status != "all":
        sql += " AND COALESCE(status, 'active') = ?"
        params.append(status)
    sql += " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
    params.extend([int(limit), int(offset)])
    out = []
    for r in conn.execute(sql, params).fetchall():
        user = dict(r)
        user["watchlist"] = json.loads(user["watchlist"] or "[]")
        out.append(user)
    return out


def count_users(
    conn: sqlite3.Connection,
    q: str | None = None,
    provider: str | None = None,
    status: str | None = None,
) -> int:
    sql = "SELECT COUNT(*) FROM users WHERE 1=1"
    params: list[Any] = []
    if q:
        sql += " AND (COALESCE(email, '') LIKE ? OR COALESCE(name, '') LIKE ? OR watchlist LIKE ? OR COALESCE(phone, '') LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like, like, like])
    if provider and provider != "all":
        sql += " AND provider = ?"
        params.append(provider)
    if status and status != "all":
        sql += " AND COALESCE(status, 'active') = ?"
        params.append(status)
    return int(conn.execute(sql, params).fetchone()[0])


def user_stats(conn: sqlite3.Connection, days: int = 14) -> dict[str, Any]:
    """가입 KPI + 일별 추이 (KST 날짜 기준, 비어 있는 날도 0으로 채움)."""
    from datetime import date, timedelta

    today = config.now_kst().date()
    start = today - timedelta(days=int(days) - 1)
    rows = conn.execute(
        """SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS n
           FROM users WHERE substr(created_at, 1, 10) >= ?
           GROUP BY d""",
        (start.isoformat(),),
    ).fetchall()
    by_day = {r["d"]: int(r["n"]) for r in rows}
    series = []
    cursor = start
    while cursor <= today:
        series.append({"date": cursor.isoformat(), "count": by_day.get(cursor.isoformat(), 0)})
        cursor += timedelta(days=1)
    week_start = (today - timedelta(days=6)).isoformat()
    month_start = (today - timedelta(days=29)).isoformat()
    total = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    today_n = by_day.get(today.isoformat(), 0)
    week_n = int(conn.execute(
        "SELECT COUNT(*) FROM users WHERE substr(created_at, 1, 10) >= ?", (week_start,)
    ).fetchone()[0])
    month_n = int(conn.execute(
        "SELECT COUNT(*) FROM users WHERE substr(created_at, 1, 10) >= ?", (month_start,)
    ).fetchone()[0])
    return {
        "total": total,
        "today": today_n,
        "last7": week_n,
        "last30": month_n,
        "series": series,
    }


def recent_users(conn: sqlite3.Connection, n: int = 6) -> list[dict[str, Any]]:
    out = []
    for r in conn.execute("SELECT * FROM users ORDER BY created_at DESC, id DESC LIMIT ?", (int(n),)).fetchall():
        user = dict(r)
        user["watchlist"] = json.loads(user["watchlist"] or "[]")
        out.append(user)
    return out


def provider_counts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT provider AS key, COUNT(*) AS n FROM users
           GROUP BY provider ORDER BY n DESC, key"""
    ).fetchall()
    return [{"key": r["key"], "count": int(r["n"])} for r in rows]


def get_user(conn: sqlite3.Connection, email: str | None) -> dict[str, Any] | None:
    email = (email or "").strip().lower()
    if not email:
        return None
    row = conn.execute(
        "SELECT * FROM users WHERE email = ?", (email,)
    ).fetchone()
    if not row:
        return None
    user = dict(row)
    user["watchlist"] = json.loads(user["watchlist"] or "[]")
    return user


def get_user_by_id(conn: sqlite3.Connection, user_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
    if not row:
        return None
    user = dict(row)
    user["watchlist"] = json.loads(user["watchlist"] or "[]")
    return user


def get_user_by_phone(conn: sqlite3.Connection, phone: str | None) -> dict[str, Any] | None:
    phone = (phone or "").strip()
    if not phone:
        return None
    row = conn.execute(
        "SELECT * FROM users WHERE phone = ? ORDER BY id DESC LIMIT 1", (phone,)
    ).fetchone()
    if not row:
        return None
    user = dict(row)
    user["watchlist"] = json.loads(user["watchlist"] or "[]")
    return user


def set_watchlist(conn: sqlite3.Connection, email: str, watchlist: list[str]) -> dict[str, Any]:
    email = email.strip().lower()
    conn.execute(
        "UPDATE users SET watchlist = ? WHERE email = ?",
        (json.dumps(watchlist, ensure_ascii=False), email),
    )
    conn.commit()
    return get_user(conn, email)  # type: ignore[return-value]


def set_watchlist_by_id(conn: sqlite3.Connection, user_id: int, watchlist: list[str]) -> dict[str, Any]:
    """이메일 없이 가입한 회원(휴대폰 단독)의 관심자산도 저장한다."""
    conn.execute(
        "UPDATE users SET watchlist = ? WHERE id = ?",
        (json.dumps(watchlist, ensure_ascii=False), int(user_id)),
    )
    conn.commit()
    return get_user_by_id(conn, int(user_id))  # type: ignore[return-value]


# ---------------------------------------------------------------- 내 알림 설정 (PR #21)
# 회원이 직접 고치는 세 가지: 관심종목(watchlist) · 알림 등급(alert_threshold) · 야간 문자(sms_enabled).
# 관심종목은 기존 users.watchlist 컬럼을 그대로 쓴다(가입 화면과 같은 목록).
ALERT_THRESHOLDS = ("S_only", "S_and_A")
ALERT_THRESHOLD_LABELS = {"S_only": "S등급만", "S_and_A": "S+A등급"}
# 알림 발송 방식(PR #44): instant = 조건 도달 즉시, daily_digest = 하루 한 번 아침 요약.
# 일일 요약은 보낼 것을 버리지 않고 alert_deliveries 에 쌓아 두었다가 아침에 한 통으로 보낸다.
DELIVERY_MODES = ("instant", "daily_digest")
DELIVERY_MODE_LABELS = {"instant": "실시간", "daily_digest": "하루 한 번 요약"}
DELIVERY_DIGEST_HOUR = 8  # daily_digest 발송 시각(KST) — 08:00~08:10 사이에 한 번
DEFAULT_QUIET_START = "22:00"
DEFAULT_QUIET_END = "07:00"


def normalize_delivery_mode(value: Any, default: str = "instant") -> str:
    raw = str(value or "").strip()
    return raw if raw in DELIVERY_MODES else default


def normalize_hhmm(value: Any, default: str) -> str:
    """'22:00' 형식만 받는다. 모르는 값은 기본값(조용 시간 계산이 깨지지 않게)."""
    raw = str(value or "").strip()
    if len(raw) == 5 and raw[2] == ":" and raw[:2].isdigit() and raw[3:].isdigit():
        hour, minute = int(raw[:2]), int(raw[3:])
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return f"{hour:02d}:{minute:02d}"
    return default


def normalize_alert_threshold(value: Any, default: str = "S_only") -> str:
    """알림 등급 값을 저장 가능한 값으로 정리한다(모르는 값은 기본값)."""
    raw = str(value or "").strip()
    return raw if raw in ALERT_THRESHOLDS else default


def member_preferences(user: dict[str, Any]) -> dict[str, Any]:
    """users 행 → 화면·API 가 함께 쓰는 알림 설정 모양."""
    assets = user.get("watchlist") or []
    if isinstance(assets, str):
        try:
            assets = json.loads(assets)
        except Exception:  # noqa: BLE001
            assets = []
    threshold = normalize_alert_threshold(user.get("alert_threshold"))
    sms_enabled = bool(int(user.get("sms_enabled") if user.get("sms_enabled") is not None else 1))
    delivery_mode = normalize_delivery_mode(user.get("delivery_mode"))
    return {
        "watchlist": [str(a) for a in assets if str(a).strip()],
        "sms_enabled": sms_enabled,
        "alert_threshold": threshold,
        "alert_threshold_label": ALERT_THRESHOLD_LABELS[threshold],
        "nickname": (user.get("nickname") or None),
        # P2-B: 발송 방식 · 조용 시간. quiet.enabled 는 기존 '야간 알림 수신'을 끈 상태와 같은 뜻이다.
        "delivery_mode": delivery_mode,
        "delivery_mode_label": DELIVERY_MODE_LABELS[delivery_mode],
        "quiet_hours": {
            "enabled": not sms_enabled,
            "start": normalize_hhmm(user.get("quiet_start"), DEFAULT_QUIET_START),
            "end": normalize_hhmm(user.get("quiet_end"), DEFAULT_QUIET_END),
        },
        "telegram_linked": bool(str(user.get("telegram_chat_id") or "").strip()),
        "briefing_subscribed": bool(int(user.get("briefing_subscribed") or 0)),
        "allowed_assets": list(config.WATCHLIST_ASSETS),
        "allowed_thresholds": list(ALERT_THRESHOLDS),
        "allowed_delivery_modes": list(DELIVERY_MODES),
    }


def update_member_preferences(
    conn: sqlite3.Connection,
    user_id: int,
    watchlist: list[str] | None = None,
    sms_enabled: bool | None = None,
    alert_threshold: str | None = None,
    nickname: str | None = None,
    delivery_mode: str | None = None,
    quiet_start: str | None = None,
    quiet_end: str | None = None,
) -> dict[str, Any]:
    """보낸 항목만 바꿉니다(보내지 않은 설정은 그대로 둡니다).

    검증은 호출한 쪽(server)이 먼저 끝낸다. 여기서는 저장과 반환만 책임진다.
    """
    sets: list[str] = []
    params: list[Any] = []
    if watchlist is not None:
        sets.append("watchlist = ?")
        params.append(json.dumps(list(watchlist), ensure_ascii=False))
    if sms_enabled is not None:
        sets.append("sms_enabled = ?")
        params.append(1 if sms_enabled else 0)
    if alert_threshold is not None:
        sets.append("alert_threshold = ?")
        params.append(normalize_alert_threshold(alert_threshold))
    if nickname is not None:
        # 빈 문자열은 '지우기'로 본다(헤더는 이름, 그것도 없으면 회원 인증됨으로 보인다).
        sets.append("nickname = ?")
        params.append(str(nickname).strip() or None)
    if delivery_mode is not None:
        sets.append("delivery_mode = ?")
        params.append(normalize_delivery_mode(delivery_mode))
    if quiet_start is not None:
        sets.append("quiet_start = ?")
        params.append(normalize_hhmm(quiet_start, DEFAULT_QUIET_START))
    if quiet_end is not None:
        sets.append("quiet_end = ?")
        params.append(normalize_hhmm(quiet_end, DEFAULT_QUIET_END))
    if sets:
        params.append(int(user_id))
        conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", params)
        conn.commit()
    user = get_user_by_id(conn, int(user_id))
    return member_preferences(user or {})


def member_sms_enabled(conn: sqlite3.Connection, phone: str | None) -> bool:
    """야간 문자 수신 여부 — 회원으로 저장되지 않은 번호는 지금 동작(수신)을 유지한다."""
    phone = (phone or "").strip()
    if not phone:
        return True
    try:
        row = conn.execute(
            "SELECT sms_enabled FROM users WHERE phone = ? ORDER BY id DESC LIMIT 1", (phone,)
        ).fetchone()
    except sqlite3.OperationalError:
        # 아직 스키마가 올라가지 않은 DB — 발송을 막지 않는다.
        return True
    if not row or row[0] is None:
        return True
    try:
        return bool(int(row[0]))
    except (TypeError, ValueError):
        return True


def member_delivery_mode(conn: sqlite3.Connection, phone: str | None) -> str:
    """회원의 발송 방식 — 회원이 아니면 지금 동작(실시간)."""
    phone = (phone or "").strip()
    if not phone:
        return "instant"
    try:
        row = conn.execute(
            "SELECT delivery_mode FROM users WHERE phone = ? ORDER BY id DESC LIMIT 1", (phone,)
        ).fetchone()
    except sqlite3.OperationalError:
        return "instant"
    if not row:
        return "instant"
    return normalize_delivery_mode(row[0])


def member_quiet_window(conn: sqlite3.Connection, phone: str | None) -> tuple[str, str] | None:
    """회원의 조용 시간(시작, 끝 HH:MM). 조용 시간을 끈 회원·비회원은 None(지금처럼 언제나 발송)."""
    phone = (phone or "").strip()
    if not phone:
        return None
    try:
        row = conn.execute(
            "SELECT sms_enabled, quiet_start, quiet_end FROM users WHERE phone = ?"
            " ORDER BY id DESC LIMIT 1", (phone,)
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if not row:
        return None
    try:
        enabled = bool(int(row["sms_enabled"])) if row["sms_enabled"] is not None else True
    except (TypeError, ValueError):
        enabled = True
    if enabled:  # 야간 수신을 켜 둔 회원(기본값)은 조용 시간이 없다
        return None
    start = normalize_hhmm(row["quiet_start"], DEFAULT_QUIET_START)
    end = normalize_hhmm(row["quiet_end"], DEFAULT_QUIET_END)
    return None if start == end else (start, end)


def in_quiet_window(window: tuple[str, str] | None, hhmm: str) -> bool:
    """HH:MM 이 조용 시간 안인가. 자정을 넘는 구간(22:00→07:00)도 처리한다."""
    if not window:
        return False
    start, end = window
    if start <= end:
        return start <= hhmm < end
    return hhmm >= start or hhmm < end


# ---------------------------------------------------------------- 본인인증 OTP

def insert_otp(
    conn: sqlite3.Connection,
    channel: str,
    target: str,
    code_hash: str,
    delivery_mode: str,
    sent_at: str,
    expires_at: str,
    email: str | None = None,
) -> int:
    cur = conn.execute(
        """INSERT INTO auth_otp (channel, target, email, code_hash, delivery_mode, sent_at, expires_at)
           VALUES (?,?,?,?,?,?,?)""",
        (channel, target, email, code_hash, delivery_mode, sent_at, expires_at),
    )
    conn.commit()
    return int(cur.lastrowid)


def latest_otp(conn: sqlite3.Connection, channel: str, target: str) -> dict[str, Any] | None:
    row = conn.execute(
        """SELECT * FROM auth_otp WHERE channel = ? AND target = ? AND consumed_at IS NULL
           ORDER BY id DESC LIMIT 1""",
        (channel, target),
    ).fetchone()
    return dict(row) if row else None


def count_recent_otp(conn: sqlite3.Connection, channel: str, target: str, since_iso: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM auth_otp WHERE channel = ? AND target = ? AND sent_at >= ?",
        (channel, target, since_iso),
    ).fetchone()
    return int(row[0]) if row else 0


def bump_otp_attempts(conn: sqlite3.Connection, otp_id: int) -> int:
    conn.execute("UPDATE auth_otp SET attempts = attempts + 1 WHERE id = ?", (otp_id,))
    conn.commit()
    row = conn.execute("SELECT attempts FROM auth_otp WHERE id = ?", (otp_id,)).fetchone()
    return int(row[0]) if row else 0


def consume_otp(conn: sqlite3.Connection, otp_id: int, when: str) -> None:
    conn.execute("UPDATE auth_otp SET consumed_at = ? WHERE id = ?", (when, otp_id))
    conn.commit()


def set_verification(
    conn: sqlite3.Connection,
    email: str,
    phone: str | None = None,
    email_ok: bool | None = None,
    phone_ok: bool | None = None,
    when: str | None = None,
) -> dict[str, Any]:
    email = email.strip().lower()
    when = when or config.iso_kst()
    row = conn.execute("SELECT * FROM signup_verification WHERE email = ?", (email,)).fetchone()
    if row:
        sets = ["updated_at = ?"]
        params: list[Any] = [when]
        if phone:
            sets.append("phone = ?")
            params.append(phone)
            # 휴대폰 번호가 바뀌면 이전 휴대폰 인증은 무효다.
            if phone != row["phone"] and phone_ok is None:
                sets.append("phone_verified_at = NULL")
        if email_ok:
            sets.append("email_verified_at = ?")
            params.append(when)
        if phone_ok:
            sets.append("phone_verified_at = ?")
            params.append(when)
        params.append(email)
        conn.execute(f"UPDATE signup_verification SET {', '.join(sets)} WHERE email = ?", params)
    else:
        conn.execute(
            """INSERT INTO signup_verification
                   (email, phone, email_verified_at, phone_verified_at, updated_at)
               VALUES (?,?,?,?,?)""",
            (email, phone, when if email_ok else None, when if phone_ok else None, when),
        )
    conn.commit()
    return get_verification(conn, email) or {}


def get_verification(conn: sqlite3.Connection, email: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM signup_verification WHERE email = ?", (email.strip().lower(),)
    ).fetchone()
    return dict(row) if row else None


def set_phone_verification(conn: sqlite3.Connection, phone: str, when: str | None = None) -> dict[str, Any]:
    """휴대폰 단독 가입용 인증 기록. 같은 번호는 1행만 유지하고 인증 시각을 갱신한다."""
    phone = (phone or "").strip()
    when = when or config.iso_kst()
    if not phone:
        return {}
    row = conn.execute("SELECT * FROM phone_auth_state WHERE phone = ?", (phone,)).fetchone()
    if row:
        conn.execute(
            "UPDATE phone_auth_state SET verified_at = ?, updated_at = ? WHERE phone = ?",
            (when, when, phone),
        )
    else:
        conn.execute(
            "INSERT INTO phone_auth_state (phone, verified_at, updated_at) VALUES (?,?,?)",
            (phone, when, when),
        )
    conn.commit()
    return get_phone_verification(conn, phone) or {}


def get_phone_verification(conn: sqlite3.Connection, phone: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM phone_auth_state WHERE phone = ?", ((phone or "").strip(),)
    ).fetchone()
    return dict(row) if row else None


# ------------------------------------------------------------ 네이버 발행 이력

def pending_naver_drafts(conn: sqlite3.Connection, limit: int = 1) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT d.*, p.title AS post_title, p.source_url, p.verified_at, p.topic
           FROM naver_drafts d
           JOIN posts p ON p.id = d.post_id
           WHERE p.status = 'published'
             AND NOT EXISTS (
                 SELECT 1 FROM naver_publish np
                 WHERE np.draft_id = d.id AND np.status IN ('published', 'skipped')
             )
           ORDER BY d.id DESC
           LIMIT ?""",
        (int(limit),),
    ).fetchall()
    return [dict(r) for r in rows]


def record_naver_publish(
    conn: sqlite3.Connection,
    draft_id: int,
    post_id: int,
    status: str,
    url: str | None = None,
    message: str | None = None,
    attempted_at: str | None = None,
    published_at: str | None = None,
) -> int:
    cur = conn.execute(
        """INSERT INTO naver_publish (draft_id, post_id, status, url, message, attempted_at, published_at)
           VALUES (?,?,?,?,?,?,?)""",
        (draft_id, post_id, status, url, message, attempted_at or config.iso_kst(), published_at),
    )
    conn.commit()
    return int(cur.lastrowid)


def naver_publish_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT status, COUNT(*) AS n FROM naver_publish GROUP BY status"
    ).fetchall()
    counts = {r["status"]: int(r["n"]) for r in rows}
    last = conn.execute(
        "SELECT * FROM naver_publish ORDER BY id DESC LIMIT 1"
    ).fetchone()
    # P0-5: 이 DB 에 기록된 실제 발행 흔적 — #system 이 '세션 없음'인데 블로그에 글이 올라오는
    #   모순을 숫자로 보여 주기 위해 최근 24시간/마지막 발행 시각을 함께 준다.
    since = config.iso_kst(config.now_kst() - timedelta(hours=24))
    recent = conn.execute(
        "SELECT COUNT(*) AS n, MAX(COALESCE(published_at, attempted_at)) AS last_at"
        " FROM naver_publish WHERE status = 'published' AND attempted_at >= ?", (since,)
    ).fetchone()
    any_last = conn.execute(
        "SELECT MAX(COALESCE(published_at, attempted_at)) AS last_at"
        " FROM naver_publish WHERE status = 'published'"
    ).fetchone()
    return {
        "published": counts.get("published", 0),
        "failed": counts.get("failed", 0),
        "skipped": counts.get("skipped", 0),
        "counts": counts,
        "last": dict(last) if last else None,
        "pending": len(pending_naver_drafts(conn, limit=999)),
        "published_24h": int(recent["n"] or 0) if recent else 0,
        "last_published_at": (any_last["last_at"] if any_last else None),
    }


# ------------------------------------------------------------ 지표 조건 알림

def _alert_rule_dict(row: sqlite3.Row) -> dict[str, Any]:
    rule = dict(row)
    rule["threshold"] = float(rule["threshold"])
    rule["cooldown_minutes"] = int(rule["cooldown_minutes"] or config.ALERT_COOLDOWN_MINUTES)
    rule["active"] = bool(rule["active"])
    return rule


def validate_alert_rule(metric: str, operator: str, threshold: Any) -> float:
    """지원 지표·연산자·임계치 범위를 확인하고 threshold 를 float 로 돌려준다."""
    metric = str(metric or "").strip()
    operator = str(operator or "").strip()
    if metric not in config.ALERT_METRICS:
        raise ValueError(f"지원하지 않는 지표입니다: {metric}")
    if operator not in config.ALERT_OPERATORS:
        raise ValueError("연산자는 '>=' 또는 '<=' 만 쓸 수 있습니다.")
    try:
        value = float(threshold)
    except (TypeError, ValueError):
        raise ValueError("임계값은 숫자로 입력해 주세요.") from None
    meta = config.ALERT_METRICS[metric]
    if value != value or value in (float("inf"), float("-inf")):  # NaN·inf 차단
        raise ValueError("임계값은 숫자로 입력해 주세요.")
    if value < float(meta["min"]) or value > float(meta["max"]):
        raise ValueError(
            f"{meta['label']} 임계값은 {meta['min']:g}~{meta['max']:g}{meta['unit']} 사이로 입력해 주세요."
        )
    return value


def default_alert_label(metric: str, operator: str, threshold: float) -> str:
    word = "이상" if operator == ">=" else "이하"
    return f"{config.alert_metric_label(metric)} {config.fmt_alert_value(metric, threshold)} {word}"


def upsert_user_alert_rule(
    conn: sqlite3.Connection,
    phone: str,
    metric: str,
    operator: str,
    threshold: float,
    label: str | None = None,
    cooldown_minutes: int | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    """지표 조건 알림 규칙을 저장한다(무료 회원 1인당 활성 1개).

    같은 조건을 다시 저장하면 라벨만 고치고 쿨다운 기록은 그대로 둔다.
    조건(지표·연산자·임계치)이 달라지면 기존 활성 규칙을 끄고 새 규칙을 만든다.
    """
    phone = (phone or "").strip()
    if not phone:
        raise ValueError("휴대폰 번호가 필요합니다.")
    value = validate_alert_rule(metric, operator, threshold)
    operator = str(operator).strip()
    cooldown = int(cooldown_minutes or config.ALERT_COOLDOWN_MINUTES)
    cooldown = max(config.ALERT_COOLDOWN_MIN, min(config.ALERT_COOLDOWN_MAX, cooldown))
    label = (str(label).strip() if label else "") or default_alert_label(metric, operator, value)
    label = label[: config.ALERT_LABEL_MAX]
    now = config.iso_kst()

    rows = [
        _alert_rule_dict(r) for r in conn.execute(
            "SELECT * FROM alert_rules WHERE phone = ? AND active = 1 ORDER BY id DESC", (phone,)
        ).fetchall()
    ]
    same = next(
        (r for r in rows
         if r["metric"] == metric and r["operator"] == operator
         and abs(float(r["threshold"]) - value) < 1e-9),
        None,
    )
    if same:
        sets = ["label = ?", "cooldown_minutes = ?"]
        params: list[Any] = [label, cooldown]
        if user_id:
            sets.append("user_id = ?")
            params.append(int(user_id))
        params.append(int(same["id"]))
        conn.execute(f"UPDATE alert_rules SET {', '.join(sets)} WHERE id = ?", params)
        conn.commit()
        return get_alert_rule(conn, int(same["id"]))  # type: ignore[return-value]

    if rows:
        conn.execute("UPDATE alert_rules SET active = 0 WHERE phone = ? AND active = 1", (phone,))
    cur = conn.execute(
        """INSERT INTO alert_rules
               (user_id, phone, metric, operator, threshold, label,
                cooldown_minutes, last_triggered_at, active, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (int(user_id) if user_id else None, phone, metric, operator, value, label,
         cooldown, None, 1, now),
    )
    conn.commit()
    return get_alert_rule(conn, int(cur.lastrowid))  # type: ignore[return-value]


def set_alert_rules_active(conn: sqlite3.Connection, phone: str, active: bool) -> int:
    """휴대폰 기준 활성 규칙을 켜거나 끈다. 바뀐 규칙 수를 돌려준다."""
    cur = conn.execute(
        "UPDATE alert_rules SET active = ? WHERE phone = ? AND active = ?",
        (1 if active else 0, (phone or "").strip(), 0 if active else 1),
    )
    conn.commit()
    return int(cur.rowcount or 0)


def get_alert_rule(conn: sqlite3.Connection, rule_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM alert_rules WHERE id = ?", (int(rule_id),)).fetchone()
    return _alert_rule_dict(row) if row else None


def list_alert_rules_by_phone(
    conn: sqlite3.Connection, phone: str, include_inactive: bool = False
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM alert_rules WHERE phone = ?"
    if not include_inactive:
        sql += " AND active = 1"
    sql += " ORDER BY id DESC"
    return [_alert_rule_dict(r) for r in conn.execute(sql, ((phone or "").strip(),)).fetchall()]


def get_active_alert_rule(conn: sqlite3.Connection, phone: str) -> dict[str, Any] | None:
    rows = list_alert_rules_by_phone(conn, phone)
    return rows[0] if rows else None


# ---------------------------------------------------------------- 공식 일정 알림 예약 (PR #42)

def _event_reminder_dict(row: sqlite3.Row | dict) -> dict[str, Any]:
    data = dict(row)
    for key in ("id", "user_id", "lead_minutes", "active"):
        if data.get(key) is not None:
            try:
                data[key] = int(data[key])
            except (TypeError, ValueError):
                pass
    return data


def upsert_event_reminder(
    conn: sqlite3.Connection,
    phone: str,
    event_id: str,
    event_title: str | None,
    event_at: str,
    lead_minutes: int | None = None,
    user_id: int | None = None,
) -> dict[str, Any] | None:
    """공식 일정 한 건의 발표 전 알림 예약을 저장한다(회원·일정 단위 1건).

    같은 일정을 다시 예약하면 제목·시각·발송 상태를 새로 맞춘다(다시 켜는 경우 포함).
    이미 발표 시각이 지난 일정은 예약하지 않고 None 을 돌려준다.
    """
    phone = (phone or "").strip()
    event_id = (event_id or "").strip()
    if not phone or not event_id or not event_at:
        raise ValueError("휴대폰 번호·일정 ID·발표 시각이 필요합니다.")
    when = config.parse_kst(str(event_at))
    if when <= config.now_kst():
        return None
    lead = int(lead_minutes or config.EVENT_REMINDER_LEAD_MINUTES)
    lead = max(1, min(120, lead))
    now = config.iso_kst()
    conn.execute(
        """INSERT INTO event_reminders
               (user_id, phone, event_id, event_title, event_at, lead_minutes, active, sent_at, created_at)
           VALUES (?,?,?,?,?,?,1,NULL,?)
           ON CONFLICT(phone, event_id) DO UPDATE SET
               user_id = excluded.user_id,
               event_title = excluded.event_title,
               event_at = excluded.event_at,
               lead_minutes = excluded.lead_minutes,
               active = 1,
               sent_at = NULL,
               created_at = excluded.created_at""",
        (int(user_id) if user_id else None, phone, event_id, event_title, event_at, lead, now),
    )
    conn.commit()
    return get_event_reminder(conn, phone, event_id)


def get_event_reminder(conn: sqlite3.Connection, phone: str, event_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM event_reminders WHERE phone = ? AND event_id = ? AND active = 1",
        ((phone or "").strip(), (event_id or "").strip()),
    ).fetchone()
    return _event_reminder_dict(row) if row else None


def list_event_reminders(conn: sqlite3.Connection, phone: str,
                         upcoming_only: bool = True) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM event_reminders WHERE phone = ? AND active = 1 ORDER BY event_at",
        ((phone or "").strip(),),
    ).fetchall()
    items = [_event_reminder_dict(r) for r in rows]
    if upcoming_only:
        now = config.now_kst()
        keep = []
        for item in items:
            try:
                if config.parse_kst(str(item.get("event_at"))) > now:
                    keep.append(item)
            except Exception:  # noqa: BLE001 — 깨진 시각은 목록에서 빼지 않는다
                keep.append(item)
        items = keep
    return items


def delete_event_reminder(conn: sqlite3.Connection, phone: str, event_id: str) -> int:
    cur = conn.execute(
        "DELETE FROM event_reminders WHERE phone = ? AND event_id = ?",
        ((phone or "").strip(), (event_id or "").strip()),
    )
    conn.commit()
    return int(cur.rowcount or 0)


def count_event_reminders(conn: sqlite3.Connection, phone: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) FROM event_reminders WHERE phone = ? AND active = 1",
        ((phone or "").strip(),),
    ).fetchone()
    return int(row[0] if row else 0)


def due_event_reminders(conn: sqlite3.Connection, now: datetime | None = None) -> list[dict[str, Any]]:
    """지금 보내야 할 예약 — 발표 lead 분 전을 지났고, 발표 시각이 아직 오지 않았거나
    놓쳤더라도 유예 시간(EVENT_REMINDER_GRACE_MINUTES) 안인 것. 이미 보낸 예약은 뺀다."""
    now = now or config.now_kst()
    rows = conn.execute(
        "SELECT * FROM event_reminders WHERE active = 1 AND sent_at IS NULL ORDER BY event_at"
    ).fetchall()
    due: list[dict[str, Any]] = []
    for row in rows:
        item = _event_reminder_dict(row)
        try:
            event_at = config.parse_kst(str(item.get("event_at")))
        except Exception:  # noqa: BLE001 — 깨진 시각은 보내지 않는다(추측 금지)
            continue
        lead = int(item.get("lead_minutes") or config.EVENT_REMINDER_LEAD_MINUTES)
        fire_at = event_at - timedelta(minutes=lead)
        if fire_at <= now <= event_at + timedelta(minutes=config.EVENT_REMINDER_GRACE_MINUTES):
            due.append(item)
    return due


def claim_due_event_reminders(conn: sqlite3.Connection,
                              now: datetime | None = None) -> list[dict[str, Any]]:
    """발송할 예약을 원자적으로 '선점'한다(서버 스레드·cron 이 동시에 돌아도 한 번만).

    선점한 행은 sent_at 에 `claim:<시각>` 을 넣어 다른 경로가 건너뛰게 하고,
    발송에 실패하면 release_event_reminder() 로 되돌려 다음 차례에 다시 시도한다.
    """
    now = now or config.now_kst()
    stamp = config.iso_kst(now)
    claimed: list[dict[str, Any]] = []
    for item in due_event_reminders(conn, now):
        cur = conn.execute(
            "UPDATE event_reminders SET sent_at = ? WHERE id = ? AND sent_at IS NULL",
            (f"claim:{stamp}", int(item["id"])),
        )
        conn.commit()
        if cur.rowcount:
            claimed.append(item)
    return claimed


def release_event_reminder(conn: sqlite3.Connection, reminder_id: int) -> None:
    """선점만 하고 보내지 못한 예약을 다시 대기 상태로 돌린다."""
    conn.execute(
        "UPDATE event_reminders SET sent_at = NULL WHERE id = ? AND sent_at LIKE 'claim:%'",
        (int(reminder_id),),
    )
    conn.commit()


def mark_event_reminder_sent(conn: sqlite3.Connection, reminder_id: int,
                             when: str | None = None) -> None:
    conn.execute(
        "UPDATE event_reminders SET sent_at = ? WHERE id = ?",
        (when or config.iso_kst(), int(reminder_id)),
    )
    conn.commit()


def list_active_alert_rules(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM alert_rules WHERE active = 1 ORDER BY id"
    ).fetchall()
    return [_alert_rule_dict(r) for r in rows]


def mark_alert_rule_triggered(
    conn: sqlite3.Connection, rule_id: int, when: str | None = None
) -> dict[str, Any] | None:
    conn.execute(
        "UPDATE alert_rules SET last_triggered_at = ? WHERE id = ?",
        (when or config.iso_kst(), int(rule_id)),
    )
    conn.commit()
    return get_alert_rule(conn, int(rule_id))


def log_alert_delivery(
    conn: sqlite3.Connection,
    rule_id: int | None,
    phone: str,
    metric: str,
    observed_value: float | None,
    message: str,
    status: str,
    when: str | None = None,
    post_id: int | None = None,
    importance: str | None = None,
) -> int:
    """발송 1건을 alert_logs 에 남긴다.

    지표 조건 알림은 rule_id·observed_value 를, S/A등급 속보(PR #24)는 post_id·importance 를 쓴다.
    """
    cur = conn.execute(
        """INSERT INTO alert_logs
               (rule_id, phone, metric, observed_value, message, status, created_at,
                post_id, importance)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (int(rule_id) if rule_id else None, phone, metric, observed_value, message,
         status, when or config.iso_kst(),
         int(post_id) if post_id is not None else None,
         (str(importance).upper() if importance else None)),
    )
    conn.commit()
    return int(cur.lastrowid)


def breaking_alert_logged(conn: sqlite3.Connection, phone: str, post_id: int) -> bool:
    """같은 번호에 같은 글을 이미 보냈(거나 보류·실패로 기록했)는지 — 두 번 보내지 않는다."""
    phone = (phone or "").strip()
    if not phone or post_id is None:
        return False
    row = conn.execute(
        "SELECT 1 FROM alert_logs WHERE phone = ? AND post_id = ? LIMIT 1",
        (phone, int(post_id)),
    ).fetchone()
    return bool(row)


# ---------------------------------------------------------------- 속보 대상 회원 (PR #24)
# 글 1건을 받을 회원: 활동 중(정지 아님) + 휴대폰 있음 + 관심종목 있음.
# 같은 번호로 여러 행이 있으면 가장 최근 행(최대 id)의 설정을 쓴다 — 같은 번호는 한 번만 계산한다.
def list_alert_members(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT u.* FROM users u
             JOIN (SELECT phone, MAX(id) AS max_id FROM users
                    WHERE COALESCE(phone, '') <> ''
                      AND COALESCE(status, 'active') = 'active'
                    GROUP BY phone) m
               ON u.id = m.max_id
            ORDER BY u.id DESC"""
    ).fetchall()
    members: list[dict[str, Any]] = []
    for row in rows:
        member = dict(row)
        try:
            member["watchlist"] = json.loads(member.get("watchlist") or "[]")
        except (TypeError, ValueError):
            member["watchlist"] = []
        members.append(member)
    return members


def post_watch_assets(post: dict[str, Any], assets: Iterable[str] | None = None) -> list[str]:
    """글 1건에 해당하는 관심자산 — 제목·태그·종목명을 config.WATCHLIST_ASSET_TAGS 규칙으로 본다.

    가입 화면(public/signup.html ASSET_TAGS)과 같은 규칙이라 BTC·NVDA·삼성전자·연준·금리 등
    10종이 같은 글을 가리킨다. 돌려주는 값은 회원 관심목록과의 교집합(관심목록 순서).
    """
    tags = post.get("tags") or []
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except (TypeError, ValueError):
            tags = [tags]
    pieces = [str(t) for t in tags]
    pieces.append(str(post.get("title") or ""))
    pieces.append(str(post.get("topic") or ""))
    pieces.append(str(post.get("ticker") or ""))
    haystack = unicodedata.normalize("NFKC", " ".join(pieces)).upper()
    wanted = list(assets) if assets is not None else list(config.WATCHLIST_ASSETS)
    hits: list[str] = []
    for asset in wanted:
        key = str(asset or "").strip()
        if not key:
            continue
        keywords = config.WATCHLIST_ASSET_TAGS.get(key, [key])
        if any(unicodedata.normalize("NFKC", str(kw)).upper() in haystack for kw in keywords):
            hits.append(key)
    return hits


def alert_rule_summaries(conn: sqlite3.Connection, phones: Iterable[str | None]) -> dict[str, dict[str, Any]]:
    """관리자 회원 목록용: 휴대폰 → 활성 지표 알림 요약(없으면 키 없음)."""
    wanted = [str(p).strip() for p in phones if str(p or "").strip()]
    if not wanted:
        return {}
    marks = ",".join("?" for _ in wanted)
    rows = conn.execute(
        f"""SELECT * FROM alert_rules WHERE active = 1 AND phone IN ({marks})
            ORDER BY id DESC""",
        wanted,
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        rule = _alert_rule_dict(row)
        out.setdefault(rule["phone"], {
            "id": rule["id"],
            "metric": rule["metric"],
            "metric_label": config.alert_metric_label(rule["metric"]),
            "operator": rule["operator"],
            "threshold": rule["threshold"],
            "label": rule["label"],
            "cooldown_minutes": rule["cooldown_minutes"],
            "last_triggered_at": rule["last_triggered_at"],
        })
    return out


def mask_phone(phone: str | None) -> str:
    """010-****-1234 형식 — 관리 화면·이력의 기본 표시. 번호가 없으면 빈 문자열."""
    raw = re.sub(r"\D", "", str(phone or ""))
    if not raw:
        return ""
    if len(raw) < 7:
        return "****"
    return f"{raw[:3]}-****-{raw[-4:]}"


def recent_alert_logs(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM alert_logs ORDER BY id DESC LIMIT ?", (int(limit),)
    ).fetchall()
    out = [dict(r) for r in rows]
    for row in out:
        row["phone"] = mask_phone(row.get("phone"))
    return out


# ---------------------------------------------------------------- 내 알림 이력 (PR #23)
# 회원이 '내 알림 설정' 모달에서 자기 번호로 나간 최근 비상벨 발송 기록을 본다.
MY_ALERT_LIMIT = 10
ALERT_STATUS_LABELS = {
    "sent": "발송 완료",
    "test_mode": "테스트 발송",
    "failed": "발송 실패",
    "quiet_hours": "야간 보류",
    "no_subscription": "푸시 미연결",
}
ALERT_EMPTY_TEXT = "아직 발송된 알림이 없습니다 — 조건이 감지되면 3초 안에 도착합니다"


def list_alert_logs_by_phone(
    conn: sqlite3.Connection, phone: str, limit: int = MY_ALERT_LIMIT
) -> list[dict[str, Any]]:
    """회원 번호로 나간 최근 발송 이력 (최신순 · 기본 10건)."""
    rows = conn.execute(
        "SELECT * FROM alert_logs WHERE phone = ? ORDER BY created_at DESC, id DESC LIMIT ?",
        ((phone or "").strip(), max(1, int(limit))),
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- 중복 글 정리 (PR #23)
# 운영자가 오래된 중복 글(예: 며칠째 반복 발행된 공포탐욕 속보)을 한 번에 숨길 수 있게
# 제목에서 날짜·숫자만 다른 글을 같은 묶음으로 모은다. 자동으로 숨기지는 않는다 — 누르는 것은 운영자다.
_TITLE_DATE = re.compile(r"\d{4}\s*[-./년]\s*\d{1,2}\s*[-./월]\s*\d{1,2}\s*일?")
_TITLE_NOISE = re.compile(r"[^0-9a-z가-힣]+")
_NUMERIC = re.compile(r"\d+")


def post_title_key(title: str) -> str:
    """중복 판단용 제목 키 — 날짜·숫자·문장부호를 뺀 나머지 글자만 남긴다."""
    text = unicodedata.normalize("NFKC", str(title or "")).lower()
    text = _TITLE_DATE.sub(" ", text)
    text = _NUMERIC.sub(" ", text)
    text = _TITLE_NOISE.sub(" ", text)
    return " ".join(text.split())


def duplicate_post_groups(conn: sqlite3.Connection, limit: int = 20,
                          min_count: int = 2) -> list[dict[str, Any]]:
    """공개 글이 2건 이상 같은 제목 키로 묶이는 그룹 — 최신 1건만 남기고 숨길 id 를 함께 준다."""
    rows = conn.execute(
        """SELECT id, title, status, verified_at, published_at, category, source_name
               FROM posts ORDER BY id DESC"""
    ).fetchall()
    buckets: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        item = dict(row)
        key = post_title_key(item.get("title") or "")
        if not key:
            continue
        buckets.setdefault(key, []).append(item)

    groups: list[dict[str, Any]] = []
    for key, items in buckets.items():
        published = [i for i in items if (i.get("status") or "published") == "published"]
        if len(published) < min_count:
            continue
        ordered = sorted(published,
                         key=lambda i: (str(i.get("verified_at") or ""), int(i["id"])),
                         reverse=True)
        groups.append({
            "key": key,
            "title": ordered[0].get("title") or "",
            "count": len(published),
            "total": len(items),
            "hidden": len(items) - len(published),
            "keep_id": int(ordered[0]["id"]),
            "hide_ids": [int(i["id"]) for i in ordered[1:]],
            "items": [{"id": int(i["id"]), "title": i.get("title") or "",
                        "status": i.get("status") or "published",
                        "verified_at": i.get("verified_at"),
                        "category": i.get("category"),
                        "source_name": i.get("source_name")} for i in ordered],
        })
    groups.sort(key=lambda g: (len(g["hide_ids"]), g["count"]), reverse=True)
    return groups[: max(1, int(limit))]


# ---------------------------------------------------------------- 반응 · 댓글 (상세 모달)

REACTION_KINDS = ("like", "star", "bull", "caution")
REACTION_MAX_DELTA = 5          # 한 번에 움직일 수 있는 최대 증감
COMMENT_MAX_LEN = 500           # 댓글 본문 최대 길이(자)
COMMENT_AUTHOR_MAX = 40         # 닉네임 최대 길이


def post_exists(conn: sqlite3.Connection, post_id: int) -> bool:
    row = conn.execute("SELECT 1 FROM posts WHERE id = ?", (int(post_id),)).fetchone()
    return row is not None


def shock_post_exists(conn: sqlite3.Connection, day: str, rule_id: str,
                      title_prefix: str | None = None) -> bool:
    """같은 날 같은 급변 조건의 속보가 이미 있는지 본다(숨김 글 제외).

    source_url 의 일자·조건 키로 먼저 보고, title_prefix 가 있으면 발표일이 같은
    같은 종류의 글도 중복으로 본다(예전 형식 키로 들어간 글까지 잡기 위해).
    같은 지표의 제목에 공백만 다른 경우도 같은 글로 본다.
    """
    sql = ("SELECT 1 FROM posts WHERE COALESCE(status, 'published') != 'hidden' "
           "AND (source_url LIKE ?")
    params: list[Any] = [f"%#claredex-shock-{day}-{rule_id}%"]
    if title_prefix:
        sql += (" OR (substr(COALESCE(published_at, verified_at), 1, 10) = ? "
                "AND (title LIKE ? OR REPLACE(title, ' ', '') LIKE ?))")
        params.extend([day, f"{title_prefix}%", f"{title_prefix.replace(' ', '')}%"])
    sql += ") LIMIT 1"
    return conn.execute(sql, params).fetchone() is not None


def hide_duplicate_shock_posts(conn: sqlite3.Connection,
                               prefixes: tuple[str, ...] = ("공포탐욕지수",),
                               extra_ids: tuple[int, ...] = (98, 1138)) -> list[int]:
    """이미 쌓인 같은 날·같은 지표 속보를 정리한다 — 최신 1건만 남기고 나머지는 숨김.

    · 같은 날 같은 제목 앞부분(기본 '공포탐욕지수') 글은 최신 id 1건만 공개로 남긴다.
    · source_url 의 일자·조건 키(#claredex-shock-...)가 같은 글도 1건만 남긴다.
    · extra_ids(예전 중복 글 98·1138)는 같은 날짜·같은 제목의 더 최신 글이 있을 때만 숨긴다
      (짝이 없으면 지우지 않는다 — 지표가 다른 정상 글이 섞여 있을 수 있다).

    돌려주는 값: 숨긴 글 id 목록. 몇 번 실행해도 결과가 같다(멱등).
    """
    hidden: list[int] = []

    def _hide(post_id: int) -> None:
        conn.execute("UPDATE posts SET status = 'hidden' WHERE id = ?", (int(post_id),))
        hidden.append(int(post_id))

    for prefix in prefixes:
        rows = conn.execute(
            "SELECT id, substr(COALESCE(published_at, verified_at), 1, 10) AS day "
            "FROM posts WHERE COALESCE(status, 'published') != 'hidden' AND title LIKE ? "
            "ORDER BY day, id",
            (f"{prefix}%",),
        ).fetchall()
        newest: dict[str, int] = {}
        for row in rows:
            newest[str(row["day"])] = int(row["id"])   # id 오름차순 → 마지막이 최신
        for row in rows:
            if int(row["id"]) != newest.get(str(row["day"])):
                _hide(int(row["id"]))

    rows = conn.execute(
        "SELECT id, source_url FROM posts WHERE COALESCE(status, 'published') != 'hidden' "
        "AND source_url LIKE '%#claredex-shock-%' ORDER BY id"
    ).fetchall()
    seen_keys: dict[str, int] = {}
    for row in rows:
        key = str(row["source_url"] or "").split("#", 1)[-1]
        if not key:
            continue
        if key in seen_keys:
            _hide(int(row["id"]))
        else:
            seen_keys[key] = int(row["id"])

    for post_id in extra_ids:
        row = conn.execute(
            "SELECT id, title, substr(COALESCE(published_at, verified_at), 1, 10) AS day, "
            "COALESCE(status, 'published') AS status FROM posts WHERE id = ?", (int(post_id),)
        ).fetchone()
        if not row or str(row["status"]) == "hidden" or not row["title"]:
            continue
        twin = conn.execute(
            "SELECT id FROM posts WHERE COALESCE(status, 'published') != 'hidden' AND id != ? "
            "AND substr(COALESCE(published_at, verified_at), 1, 10) = ? "
            "AND title LIKE ? ORDER BY id DESC LIMIT 1",
            (int(post_id), str(row["day"]), f"{str(row['title'])[:8]}%"),
        ).fetchone()
        if twin:
            _hide(int(post_id))
    return hidden


def reaction_counts(conn: sqlite3.Connection, post_id: int) -> dict[str, int]:
    """글 1건의 반응 집계 — 종류별 0으로 채운 dict."""
    counts = {kind: 0 for kind in REACTION_KINDS}
    rows = conn.execute(
        "SELECT kind, count FROM post_reactions WHERE post_id = ?", (int(post_id),)
    ).fetchall()
    for row in rows:
        kind = str(row["kind"])
        if kind in counts:
            counts[kind] = max(0, int(row["count"] or 0))
    return counts


def bump_reaction(conn: sqlite3.Connection, post_id: int, kind: str, delta: int) -> dict[str, int]:
    """반응 수를 증감한다(0 미만으로는 내려가지 않는다). 갱신된 전체 집계를 돌려준다."""
    kind = str(kind or "").strip()
    if kind not in REACTION_KINDS:
        raise ValueError(f"지원하지 않는 반응입니다: {kind}")
    try:
        delta = int(delta)
    except (TypeError, ValueError):
        raise ValueError("delta 는 정수여야 합니다.") from None
    delta = max(-REACTION_MAX_DELTA, min(REACTION_MAX_DELTA, delta))
    conn.execute(
        """INSERT INTO post_reactions (post_id, kind, count, updated_at)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(post_id, kind) DO UPDATE SET
             count = MAX(0, post_reactions.count + excluded.count),
             updated_at = excluded.updated_at""",
        (int(post_id), kind, delta, config.iso_kst()),
    )
    conn.commit()
    return reaction_counts(conn, post_id)


def add_comment(conn: sqlite3.Connection, post_id: int, author_name: str | None,
                body: str, parent_id: int | None = None,
                user_id: int | None = None) -> dict[str, Any]:
    """댓글 저장. parent_id 가 대댓글이면 같은 글의 최상위 댓글 아래로 붙인다(2단계까지).

    user_id 는 휴대폰 인증 회원이 남긴 댓글에만 넣는다 — 익명 댓글은 NULL 이고
    활동 뱃지 계산에서 빠진다(가짜 회원·가짜 활동을 만들지 않는다).
    """
    text = str(body or "").strip()
    if not text:
        raise ValueError("댓글 내용을 입력해 주세요.")
    if len(text) > COMMENT_MAX_LEN:
        raise ValueError(f"댓글은 {COMMENT_MAX_LEN}자 이내로 남겨 주세요.")
    author = str(author_name or "").strip() or "익명"
    if len(author) > COMMENT_AUTHOR_MAX:
        author = author[:COMMENT_AUTHOR_MAX]
    parent: int | None = None
    if parent_id not in (None, "", 0):
        try:
            parent = int(parent_id)
        except (TypeError, ValueError):
            raise ValueError("parent_id 는 숫자여야 합니다.") from None
        row = conn.execute(
            "SELECT id, post_id, parent_id FROM post_comments WHERE id = ?", (parent,)
        ).fetchone()
        if not row or int(row["post_id"]) != int(post_id):
            raise ValueError("답글을 달 댓글을 찾지 못했습니다.")
        # 대댓글에 다시 답글을 달면 화면이 깊어지지 않도록 최상위 댓글 밑으로 모은다.
        if row["parent_id"] is not None:
            parent = int(row["parent_id"])
    cur = conn.execute(
        """INSERT INTO post_comments (post_id, parent_id, user_id, author_name, body, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (int(post_id), parent, int(user_id) if user_id else None, author, text, config.iso_kst()),
    )
    conn.commit()
    saved = conn.execute("SELECT * FROM post_comments WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _comment_dict(saved)


def _comment_dict(row: Any) -> dict[str, Any]:
    keys = row.keys() if hasattr(row, "keys") else []
    user_id = row["user_id"] if "user_id" in keys else None
    return {
        "id": int(row["id"]),
        "post_id": int(row["post_id"]),
        "parent_id": int(row["parent_id"]) if row["parent_id"] is not None else None,
        "user_id": int(user_id) if user_id else None,
        "author_name": row["author_name"],
        "body": row["body"],
        "created_at": row["created_at"],
    }


def list_comments(conn: sqlite3.Connection, post_id: int, limit: int = 300) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM post_comments WHERE post_id = ? ORDER BY id ASC LIMIT ?",
        (int(post_id), int(limit)),
    ).fetchall()
    return [_comment_dict(r) for r in rows]


def comment_tree(conn: sqlite3.Connection, post_id: int, limit: int = 300) -> list[dict[str, Any]]:
    """최상위 댓글 + 그 아래 대댓글(replies)로 묶어 돌려준다."""
    flat = list_comments(conn, post_id, limit=limit)
    by_id = {c["id"]: dict(c, replies=[]) for c in flat}
    roots: list[dict[str, Any]] = []
    for comment in flat:
        node = by_id[comment["id"]]
        parent_id = comment.get("parent_id")
        if parent_id and parent_id in by_id:
            by_id[parent_id]["replies"].append(node)
        else:
            roots.append(node)
    return roots


def count_comments(conn: sqlite3.Connection, q: str | None = None,
                   since_day: str | None = None) -> int:
    """댓글 수. q 는 본문·닉네임 검색, since_day 는 KST 날짜(YYYY-MM-DD) 기준."""
    sql = "SELECT COUNT(*) FROM post_comments WHERE 1=1"
    params: list[Any] = []
    if q:
        sql += " AND (body LIKE ? OR author_name LIKE ?)"
        params.extend([f"%{q}%", f"%{q}%"])
    if since_day:
        sql += " AND substr(created_at, 1, 10) = ?"
        params.append(since_day)
    return int(conn.execute(sql, params).fetchone()[0])


def list_recent_comments(conn: sqlite3.Connection, q: str | None = None, limit: int = 50,
                         offset: int = 0) -> list[dict[str, Any]]:
    """운영자 댓글 관리용 — 최근 댓글 + 글 제목·주소·대댓글 수."""
    sql = """
        SELECT c.*, p.title AS post_title, p.status AS post_status,
               (SELECT COUNT(*) FROM post_comments r WHERE r.parent_id = c.id) AS reply_count
          FROM post_comments c
          LEFT JOIN posts p ON p.id = c.post_id
         WHERE 1=1
    """
    params: list[Any] = []
    if q:
        sql += " AND (c.body LIKE ? OR c.author_name LIKE ? OR p.title LIKE ?)"
        params.extend([f"%{q}%", f"%{q}%", f"%{q}%"])
    sql += " ORDER BY c.id DESC LIMIT ? OFFSET ?"
    params.extend([max(1, int(limit)), max(0, int(offset))])
    out: list[dict[str, Any]] = []
    for row in conn.execute(sql, params).fetchall():
        item = _comment_dict(row)
        item.update({
            "post_title": row["post_title"],
            "post_status": row["post_status"] or "published",
            "reply_count": int(row["reply_count"] or 0),
        })
        out.append(item)
    return out


def delete_comment(conn: sqlite3.Connection, comment_id: int) -> dict[str, Any] | None:
    """댓글 1건 삭제(대댓글 포함). 없으면 None, 있으면 삭제한 댓글 요약을 돌려준다."""
    row = conn.execute("SELECT * FROM post_comments WHERE id = ?", (int(comment_id),)).fetchone()
    if not row:
        return None
    replies = int(conn.execute(
        "SELECT COUNT(*) FROM post_comments WHERE parent_id = ?", (int(comment_id),)
    ).fetchone()[0])
    conn.execute("DELETE FROM post_comments WHERE parent_id = ?", (int(comment_id),))
    conn.execute("DELETE FROM post_comments WHERE id = ?", (int(comment_id),))
    conn.commit()
    removed = _comment_dict(row)
    removed["replies"] = replies
    return removed


def engagement_payload(conn: sqlite3.Connection, post_id: int,
                       voter_key: str | None = None) -> dict[str, Any]:
    """상세 모달·글 페이지 1회 호출용 — 반응 집계 + 투표 + 댓글·대댓글 + 총 댓글 수."""
    comments = comment_tree(conn, post_id)
    total = sum(1 + len(c["replies"]) for c in comments)
    return {
        "post_id": int(post_id),
        "reactions": reaction_counts(conn, post_id),
        "vote": vote_breakdown(conn, post_id, voter_key),
        "comments": comments,
        "comment_count": total,
    }


def engagement_counts(conn: sqlite3.Connection, post_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    """목록 화면용: 글 id → {reactions 총합, comment_count, vote_count}. 쿼리 3번으로 끝낸다."""
    wanted = [int(i) for i in post_ids]
    if not wanted:
        return {}
    marks = ",".join("?" for _ in wanted)
    out: dict[int, dict[str, Any]] = {i: {"reaction_count": 0, "comment_count": 0, "vote_count": 0}
                                      for i in wanted}
    for row in conn.execute(
        f"SELECT post_id, SUM(count) AS total FROM post_reactions WHERE post_id IN ({marks}) GROUP BY post_id",
        wanted,
    ).fetchall():
        out[int(row["post_id"])]["reaction_count"] = int(row["total"] or 0)
    for row in conn.execute(
        f"SELECT post_id, COUNT(*) AS total FROM post_comments WHERE post_id IN ({marks}) GROUP BY post_id",
        wanted,
    ).fetchall():
        out[int(row["post_id"])]["comment_count"] = int(row["total"] or 0)
    for row in conn.execute(
        f"SELECT post_id, COUNT(*) AS total FROM post_votes WHERE post_id IN ({marks}) GROUP BY post_id",
        wanted,
    ).fetchall():
        out[int(row["post_id"])]["vote_count"] = int(row["total"] or 0)
    return out


# ---------------------------------------------------------------- 1초 관점 투표 (v74)
# 방향을 권하는 선택지는 두지 않는다 — 시장 영향에 대한 '관점'만 센다.
#   긍정 요인 / 신중·관망 / 단기 변동 (매수·매도·호재·악재 같은 리딩방 표현 금지)
VOTE_CHOICES: tuple[tuple[str, str], ...] = (
    ("positive", "긍정 요인"),
    ("watch", "신중·관망"),
    ("volatile", "단기 변동"),
)
VOTE_CHOICE_LABELS = dict(VOTE_CHOICES)
VOTE_QUESTION_DEFAULT = "이 이슈, 시장에 어떤 영향일까요?"

PLAZA_MAX_LEN = 120            # 종목 광장 한줄 의견 최대 길이(자)
PLAZA_MIN_LEN = 2


def vote_totals(conn: sqlite3.Connection, post_id: int) -> dict[str, int]:
    """글 1건의 선택지별 투표 수 + 합계."""
    counts = {key: 0 for key, _ in VOTE_CHOICES}
    for row in conn.execute(
        "SELECT choice, COUNT(*) AS n FROM post_votes WHERE post_id = ? GROUP BY choice",
        (int(post_id),),
    ).fetchall():
        key = str(row["choice"])
        if key in counts:
            counts[key] = int(row["n"] or 0)
    counts["total"] = sum(counts[key] for key, _ in VOTE_CHOICES)
    return counts


def my_vote(conn: sqlite3.Connection, post_id: int, voter_key: str | None) -> str | None:
    if not voter_key:
        return None
    row = conn.execute(
        "SELECT choice FROM post_votes WHERE post_id = ? AND voter_key = ?",
        (int(post_id), str(voter_key)),
    ).fetchone()
    return str(row["choice"]) if row else None


def add_vote(conn: sqlite3.Connection, post_id: int, choice: str,
             voter_key: str) -> dict[str, Any]:
    """투표 1표. 같은 사람(토큰+IP)이 다시 누르면 새 표를 만들지 않고 기존 선택을 돌려준다."""
    if choice not in VOTE_CHOICE_LABELS:
        raise ValueError("투표 선택지가 올바르지 않습니다.")
    key = str(voter_key or "").strip()
    if not key:
        raise ValueError("투표 식별자를 확인하지 못했습니다.")
    before = my_vote(conn, post_id, key)
    if before:
        return {"created": False, "previous": before, "choice": before,
                "totals": vote_totals(conn, post_id)}
    conn.execute(
        "INSERT INTO post_votes (post_id, choice, voter_key, created_at) VALUES (?, ?, ?, ?)",
        (int(post_id), choice, key[:80], config.iso_kst()),
    )
    conn.commit()
    return {"created": True, "previous": None, "choice": choice,
            "totals": vote_totals(conn, post_id)}


def vote_breakdown(conn: sqlite3.Connection, post_id: int,
                   voter_key: str | None = None) -> dict[str, Any]:
    """화면용 투표 묶음 — 선택지·표수·비율·내 선택."""
    totals = vote_totals(conn, post_id)
    total = totals["total"]
    options = []
    for key, label in VOTE_CHOICES:
        count = int(totals.get(key) or 0)
        options.append({"key": key, "label": label, "count": count,
                        "pct": round(count * 100 / total) if total else 0})
    return {"options": options, "total": total, "my_choice": my_vote(conn, post_id, voter_key)}


# ---------------------------------------------------------------- 종목별 한줄 광장 (v74)
# 화면·검색에서 쓰는 종목 키. 새 종목은 서버 상수만 늘리면 된다.
PLAZA_SYMBOLS: tuple[str, ...] = ("BTC", "ETH", "삼성전자", "SK하이닉스", "NVDA", "연준·금리")


def plaza_symbol(value: Any) -> str | None:
    """허용된 종목 키만 돌려준다(임의 문자열로 저장되는 일을 막는다)."""
    text = str(value or "").strip()
    return text if text in PLAZA_SYMBOLS else None


def add_plaza_post(conn: sqlite3.Connection, symbol: str, user_id: int,
                   body: str) -> dict[str, Any]:
    key = plaza_symbol(symbol)
    if not key:
        raise ValueError("광장에 없는 종목입니다.")
    text = " ".join(str(body or "").split())
    if len(text) < PLAZA_MIN_LEN:
        raise ValueError("한 줄 의견을 2자 이상 적어 주세요.")
    if len(text) > PLAZA_MAX_LEN:
        raise ValueError(f"한 줄 의견은 {PLAZA_MAX_LEN}자 이내로 적어 주세요.")
    cur = conn.execute(
        "INSERT INTO plaza_posts (symbol, user_id, body, created_at) VALUES (?, ?, ?, ?)",
        (key, int(user_id), text, config.iso_kst()),
    )
    conn.commit()
    return {"id": int(cur.lastrowid), "symbol": key, "user_id": int(user_id),
            "body": text, "created_at": config.iso_kst()}


def plaza_list(conn: sqlite3.Connection, symbol: str, limit: int = 30) -> list[dict[str, Any]]:
    key = plaza_symbol(symbol)
    if not key:
        return []
    rows = conn.execute(
        "SELECT id, symbol, user_id, body, created_at FROM plaza_posts"
        " WHERE symbol = ? ORDER BY id DESC LIMIT ?",
        (key, max(1, int(limit))),
    ).fetchall()
    return [{"id": int(r["id"]), "symbol": r["symbol"], "user_id": int(r["user_id"]),
             "body": r["body"], "created_at": r["created_at"]} for r in rows]


def plaza_counts(conn: sqlite3.Connection) -> dict[str, int]:
    out = {key: 0 for key in PLAZA_SYMBOLS}
    for row in conn.execute(
        "SELECT symbol, COUNT(*) AS n FROM plaza_posts GROUP BY symbol"
    ).fetchall():
        if row["symbol"] in out:
            out[str(row["symbol"])] = int(row["n"] or 0)
    return out


# ---------------------------------------------------------------- 닉네임·활동 뱃지 (v74)
NICKNAME_MIN = 2
NICKNAME_MAX = 16
# 운영자를 사칭하거나 서비스 이름을 쓰는 닉네임은 받지 않는다.
NICKNAME_RESERVED = ("운영자", "관리자", "클레어덱스", "claredex", "admin", "웨일파트너스")
BADGE_STREAK_MIN = 2
BADGE_TALK_MIN = 3
BADGE_PLAZA_MIN = 3


def default_nickname(user: dict[str, Any] | None) -> str:
    """닉네임·이름이 없는 회원의 익명 표시 — 회원 번호 기반 고정값(개인정보 없음)."""
    try:
        uid = int((user or {}).get("id") or 0)
    except (TypeError, ValueError):
        uid = 0
    return f"투자자·{uid % 10000:04d}" if uid else "투자자·0000"


def display_name(user: dict[str, Any] | None) -> str:
    """댓글·광장에 보이는 이름 — 설정 닉네임 → 성함 → 익명 기본 닉네임."""
    nick = str((user or {}).get("nickname") or "").strip()
    if nick:
        return nick[:NICKNAME_MAX]
    name = str((user or {}).get("name") or "").strip()
    if name:
        return name[:NICKNAME_MAX]
    return default_nickname(user)


def clean_nickname(value: Any) -> str:
    """닉네임 검증 — 2~16자 · 공백/특수문자 정리 · 사칭·연락처·URL 금지."""
    text = " ".join(str(value or "").split())
    if len(text) < NICKNAME_MIN:
        raise ValueError(f"닉네임은 {NICKNAME_MIN}자 이상으로 정해 주세요.")
    if len(text) > NICKNAME_MAX:
        raise ValueError(f"닉네임은 {NICKNAME_MAX}자 이내로 정해 주세요.")
    if not re.fullmatch(r"[0-9A-Za-z가-힣_·.\- ]+", text):
        raise ValueError("닉네임에는 한글·영문·숫자··_-. 만 쓸 수 있습니다.")
    if re.search(r"(?<!\d)(?:\+?82[-\s]?)?0?1[016789][-\s]?\d{3,4}[-\s]?\d{4}(?!\d)", text):
        raise ValueError("전화번호는 닉네임으로 쓸 수 없습니다.")
    if "@" in text or "http" in text.lower() or ".com" in text.lower():
        raise ValueError("링크·이메일은 닉네임으로 쓸 수 없습니다.")
    lowered = text.lower().replace(" ", "")
    if any(word in lowered for word in NICKNAME_RESERVED):
        raise ValueError("운영자·서비스 이름은 닉네임으로 쓸 수 없습니다.")
    return text


def set_nickname(conn: sqlite3.Connection, user_id: int, nickname: Any) -> dict[str, Any] | None:
    text = clean_nickname(nickname)
    conn.execute("UPDATE users SET nickname = ? WHERE id = ?", (text, int(user_id)))
    conn.commit()
    return get_user_by_id(conn, int(user_id))


def _streak_days(days: Iterable[str], today: str | None = None) -> int:
    """오늘(또는 어제)부터 거슬러 올라간 연속 활동 일수."""
    have = sorted({str(d) for d in days if d})
    if not have:
        return 0
    try:
        anchor = date.fromisoformat(today or config.iso_kst()[:10])
    except ValueError:
        anchor = date.today()
    have_set = {date.fromisoformat(d) for d in have if len(d) == 10}
    if not have_set:
        return 0
    cursor = anchor if anchor in have_set else anchor - timedelta(days=1)
    if cursor not in have_set:
        return 0
    streak = 0
    while cursor in have_set:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def activity_badges(activity: dict[str, Any]) -> list[dict[str, str]]:
    """실제 DB 활동만으로 만든 뱃지 — 가장 센 것 2개만 보여 준다(화면을 더덕더덕 붙이지 않는다).

    '첫 의견'은 더 높은 참여 뱃지가 없을 때만 붙인다(같이 붙이면 의미가 겹친다).
    """
    earned: list[dict[str, str]] = []
    if int(activity.get("comments") or 0) >= BADGE_TALK_MIN:
        earned.append({"key": "talk", "label": "토론 참여"})
    if int(activity.get("plaza") or 0) >= BADGE_PLAZA_MIN:
        earned.append({"key": "plaza", "label": "종목 광장"})
    if not earned and int(activity.get("total") or 0) >= 1:
        earned.append({"key": "first", "label": "첫 의견"})
    streak = int(activity.get("streak") or 0)
    if streak >= BADGE_STREAK_MIN:
        earned.insert(0, {"key": "streak",
                          "label": f"연속 출석 {streak}일" if streak >= 3 else "연속 출석"})
    return earned[:2]


def member_activity(conn: sqlite3.Connection, user_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    """회원별 댓글·광장 건수와 연속 출석 일수(쿼리 2번 + 파이썬 계산)."""
    wanted = sorted({int(u) for u in user_ids if u})
    out: dict[int, dict[str, Any]] = {}
    if not wanted:
        return out
    marks = ",".join("?" for _ in wanted)
    raw: dict[int, dict[str, Any]] = {u: {"comments": 0, "plaza": 0, "days": set()} for u in wanted}
    for row in conn.execute(
        f"SELECT user_id, substr(created_at, 1, 10) AS d, COUNT(*) AS n FROM post_comments"
        f" WHERE user_id IN ({marks}) GROUP BY user_id, d", wanted,
    ).fetchall():
        uid = int(row["user_id"])
        if uid in raw:
            raw[uid]["comments"] += int(row["n"] or 0)
            raw[uid]["days"].add(str(row["d"]))
    for row in conn.execute(
        f"SELECT user_id, substr(created_at, 1, 10) AS d, COUNT(*) AS n FROM plaza_posts"
        f" WHERE user_id IN ({marks}) GROUP BY user_id, d", wanted,
    ).fetchall():
        uid = int(row["user_id"])
        if uid in raw:
            raw[uid]["plaza"] += int(row["n"] or 0)
            raw[uid]["days"].add(str(row["d"]))
    for uid, item in raw.items():
        total = int(item["comments"]) + int(item["plaza"])
        if total <= 0:
            continue          # 활동이 없는 회원은 뱃지 계산 대상이 아니다
        activity = {"comments": int(item["comments"]), "plaza": int(item["plaza"]),
                    "total": total, "streak": _streak_days(item["days"])}
        activity["badges"] = activity_badges(activity)
        out[uid] = activity
    return out


def users_brief(conn: sqlite3.Connection, user_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    """댓글·광장 표시용 최소 정보(id·nickname·name)만 한 번에 읽는다."""
    wanted = sorted({int(u) for u in user_ids if u})
    if not wanted:
        return {}
    marks = ",".join("?" for _ in wanted)
    rows = conn.execute(
        f"SELECT id, nickname, name FROM users WHERE id IN ({marks})", wanted
    ).fetchall()
    return {int(r["id"]): {"id": int(r["id"]), "nickname": r["nickname"], "name": r["name"]}
            for r in rows}


def set_discussion_question(conn: sqlite3.Connection, post_id: int,
                            question: str | None) -> dict[str, Any] | None:
    """운영자 '오늘의 토론 질문' — 빈 값이면 내린다(NULL)."""
    text = " ".join(str(question or "").split())
    if len(text) > DISCUSSION_QUESTION_MAX:
        raise ValueError(f"질문은 {DISCUSSION_QUESTION_MAX}자 이내로 적어 주세요.")
    if not post_exists(conn, int(post_id)):
        return None
    if not text:
        conn.execute("UPDATE posts SET discussion_question = NULL, discussion_question_at = NULL"
                     " WHERE id = ?", (int(post_id),))
        conn.commit()
        return get_post(conn, int(post_id))
    conn.execute("UPDATE posts SET discussion_question = ?, discussion_question_at = ? WHERE id = ?",
                 (text, config.iso_kst(), int(post_id)))
    conn.commit()
    return get_post(conn, int(post_id))


DISCUSSION_QUESTION_MAX = 120


def list_discussion_questions(conn: sqlite3.Connection, limit: int = 10) -> list[dict[str, Any]]:
    """운영자가 띄운 '오늘의 토론 질문' 목록(최근 순)."""
    rows = conn.execute(
        """SELECT id, title, status, discussion_question, discussion_question_at
             FROM posts
            WHERE discussion_question IS NOT NULL AND discussion_question <> ''
            ORDER BY discussion_question_at DESC, id DESC LIMIT ?""",
        (max(1, int(limit)),),
    ).fetchall()
    return [{"post_id": int(r["id"]), "title": r["title"], "status": r["status"],
             "question": r["discussion_question"], "at": r["discussion_question_at"]}
            for r in rows]



# ---------------------------------------------------------------- 비밀번호 · 재방문 로그인
# 번호 + 비밀번호 로그인: 문자 발송 비용 0원. 비밀번호는 PBKDF2-HMAC-SHA256 + salt 로만 저장한다.
PASSWORD_ALGO = "pbkdf2_sha256"
PASSWORD_ITERATIONS = 200_000
PASSWORD_MIN = 4
PASSWORD_MAX = 72
PASSWORD_SALT_BYTES = 16


def hash_password(password: str) -> str:
    """비밀번호 → 'pbkdf2_sha256$<iter>$<salt_hex>$<hash_hex>' (평문은 저장하지 않는다)."""
    text = str(password or "")
    if len(text) < PASSWORD_MIN:
        raise ValueError(f"비밀번호는 {PASSWORD_MIN}자 이상이어야 합니다.")
    if len(text) > PASSWORD_MAX:
        raise ValueError(f"비밀번호는 {PASSWORD_MAX}자 이하여야 합니다.")
    salt = os.urandom(PASSWORD_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", text.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"{PASSWORD_ALGO}${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    """저장된 해시와 비교. 형식이 낯설거나 비어 있으면 False(예외 없이)."""
    if not stored or not str(password or ""):
        return False
    try:
        algo, iterations, salt_hex, digest_hex = str(stored).split("$")
        if algo != PASSWORD_ALGO:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt, int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def set_user_password(conn: sqlite3.Connection, phone: str | None, password: str) -> bool:
    """휴대폰 번호로 회원을 찾아 비밀번호 해시를 저장한다. 회원이 없으면 False."""
    user = get_user_by_phone(conn, phone)
    if not user:
        return False
    conn.execute(
        "UPDATE users SET password_hash = ?, password_updated_at = ? WHERE id = ?",
        (hash_password(password), config.iso_kst(), int(user["id"])),
    )
    conn.commit()
    return True


def user_has_password(user: dict | None) -> bool:
    return bool(user and str(user.get("password_hash") or "").strip())


# ---------------------------------------------------------------- 방문자 분석 엔진
# 사람 방문만 남긴다. 봇·크롤러·모니터링은 세션으로 만들지 않고 bot_hits_daily 에만 센다.

STAGE_ORDER = (
    "landing",            # 1 메인 도착
    "feed_explore",       # 2 피드 탐색 (스크롤 40% · 필터/검색/관심종목)
    "detail_modal",       # 3 상세 모달 (더 보기)
    "alert_or_schedule",  # 4 비상벨 시뮬레이터 · 공식 일정 · 알림 설정
    "signup_view",        # 5 가입 화면
    "signup_complete",    # 6 가입 완료
)
STAGE_RANK = {key: index + 1 for index, key in enumerate(STAGE_ORDER)}
STAGE_LABELS = {
    "landing": "메인 도착",
    "feed_explore": "피드 탐색",
    "detail_modal": "상세 모달",
    "alert_or_schedule": "비상벨·일정",
    "signup_view": "가입 화면",
    "signup_complete": "가입 완료",
}
STAGE_SHORT = {
    "landing": "메인",
    "feed_explore": "피드",
    "detail_modal": "상세",
    "alert_or_schedule": "비상벨",
    "signup_view": "가입화면",
    "signup_complete": "가입완료",
}
# 세부(마이크로) 단계 — 6단계 퍼널 계단은 그대로 두고, '어디서 손을 떼는지'만 따로 센다.
# rank: 세션의 최고 단계(max_stage)에 반영할 계단 위치. 게이트 클릭은 메인에서 일어나므로
#       계단을 올리지 않고(1), 가입 화면 안의 두 단계는 '가입 화면 도달(5)'로 본다.
MICRO_STAGE_RANK = {
    "s_gate_hit": 1,            # S등급 잠금 카드 · 무료 가입 게이트 클릭 (메인 안에서의 행동)
    "signup_phone_start": 5,    # 가입 화면에서 전화번호 입력 시작
    "signup_otp_sent": 5,       # 인증번호 발송 성공
    # P0-1(2026-12-05) — 가입 화면 도달·번호 입력 시작·인증 발송·가입 완료·관심종목 저장·
    #   알림 조건 저장·텔레그램 연결·CTA 클릭을 같은 이름으로도 남긴다(요구 이벤트 이름).
    "signup_page_view": 5,      # 가입 화면을 실제로 염
    "otp_sent": 5,              # 인증번호 발송 성공(요구 이름)
    "watchlist_add": 5,         # 가입 화면에서 관심종목을 담음
    "alert_rule_save": 5,       # 가입과 함께 지표 조건 알림 저장
    "telegram_link_click": 4,   # 텔레그램 연결 버튼 클릭
    "telegram_link_complete": 5, # 텔레그램 연결 완료(딥링크 전달)
    "click_cta": 1,             # 위치별 CTA 클릭(cta_id)
    "push_permission_prompt": 4,   # 브라우저 알림 권한 창을 띄움
    "push_permission_granted": 4,  # 브라우저 알림 권한 허용
    "dwell": 1,                 # 페이지 이탈 시 체류 시간(개인정보 없음)
    # PR #36 — CTA 4종 역할 분리 이후 '어느 버튼이 무엇을 낳았는지'만 따로 센다.
    "hero_cta_click": 1,        # 히어로 CTA 4종 클릭 (cta_id 별)
    "cta_click": 1,             # 그 밖의 CTA 클릭 (가입·일정·시뮬레이터)
    "inquiry_click": 5,         # 1:1 문의 클릭 — 가입 대신 사람에게 말을 거는 의향
    "pro_waitlist_submit": 5,   # Pro 대기 신청 제출 (번호를 남김)
    "alarm_preview_tap": 4,     # 알림 미리보기 1탭 체험 (비상벨·일정 단계)
    "push_permission_allow": 4, # 브라우저 푸시 권한 허용
    "detail_modal_open": 3,     # 상세 모달 열기
    "source_link_click": 3,     # 상세에서 공식 원문 링크 클릭
    # PR #41 — 글 고유 주소(/p/<id>)와 공개 속도 증빙
    "post_page_view": 3,         # /p/<id> 글 페이지 조회 (상세 읽기와 같은 계단)
    "post_permalink_landing": 3, # 공유 링크(/p/<id>)로 들어온 첫 도착
    "post_share_click": 3,       # 글 공유(링크 복사·공유 시트)
    "latency_ledger_view": 2,    # 메인 공개 속도 위젯을 실제로 봄(피드 탐색 단계)
    # PR #42 — 파생지표 센터 · 거래소 공지 레이더 · 일정 ICS/알림 예약 · 내 종목/비상벨
    "derivatives_panel_view": 2,   # 크립토 파생지표 센터를 실제로 봄(피드 탐색 단계)
    "exchange_notice_view": 2,     # 거래소 공지 필터를 골라 공지를 봄
    "calendar_subscribe_ics": 4,   # 공식 일정 ICS 구독 버튼(비상벨·일정 단계)
    "event_reminder_set": 4,       # 발표 10분 전 알림 예약(비상벨·일정 단계)
    "watch_add": 2,                # 내 종목 담기(피드 탐색)
    "watch_remove": 2,             # 내 종목 빼기(피드 탐색)
    "alert_rule_create": 4,        # 지표 알림 조건 저장(비상벨·일정 단계)
    "alert_rule_delete": 4,        # 지표 알림 조건 끄기(비상벨·일정 단계)
    # 5회차 — 내 포지션 시장관점 진단 (진단 시작 → 업로드 → 결과 → 블러 클릭 → 가입 복귀 해제 → 공유 저장)
    "position_headline_view": 1,      # 헤드라인 A/B 노출 (detail_title = 헤드라인 키)
    "position_start": 1,              # 진단 영역에서 올리기·직접 입력을 시작
    "position_upload": 1,             # 이미지 업로드 또는 직접 입력 제출
    "position_result": 2,             # 무료 결과를 실제로 봄
    "position_blur_click": 2,         # 잠긴 체크포인트를 눌러 가입으로 이동
    "position_unlock": 2,             # 가입/로그인 복귀 후 블러 해제 (가입 퍼널 계단은 건드리지 않는다)
    "position_share_save": 2,         # 공유 카드 저장·공유
    # PR #44 — 아침 브리핑 · 과거 반응 · 복기 · 텔레그램 연결
    "briefing_subscribe": 4,          # 아침 브리핑 알림 신청(알림 단계)
    "briefing_open": 2,               # 아침 브리핑을 실제로 엶
    "weekly_report_open": 2,          # 주간 리포트를 엶
    "event_reaction_stats_view": 2,   # 과거 반응 통계를 엶
    "recap_open": 3,                  # 발표 후 복기 카드를 엶
    "telegram_connect_start": 4,      # 텔레그램 연결 시작(알림 단계)
    "telegram_connect_complete": 5,   # 텔레그램 연결 완료(가입 다음 단계)
    "alert_opt_out": 1,               # 알림 끄기(설정을 되돌림)
    # v91 — 내 종목 10초 무료 진단 퍼널 (진단 시작 → 1차 결과 확인)
    "diagnose_start": 1,              # 종목·구간·고민을 고르고 '10초 무료 진단 시작'을 누름
    "diagnose_chip_onetap": 1,        # 인기 종목 칩 1탭으로 바로 진단(v94)
    "diagnose_result": 1,             # 진단 1차 결과(요약 + 체크포인트 1)를 실제로 봄
    "diagnose_unlock": 5,             # 가입 완료 뒤 2~4단계 전체 리포트가 열림(가입 화면 단계)
}
MICRO_STAGE_LABELS = {
    "s_gate_hit": "가입 게이트 클릭",
    "signup_phone_start": "전화번호 입력 시작",
    "signup_otp_sent": "인증번호 발송",
    "signup_page_view": "가입 화면 도달",
    "otp_sent": "인증번호 발송",
    "watchlist_add": "관심종목 저장",
    "alert_rule_save": "알림 조건 저장",
    "telegram_link_click": "텔레그램 연결 클릭",
    "telegram_link_complete": "텔레그램 연결 완료",
    "click_cta": "CTA 클릭",
    "push_permission_prompt": "푸시 권한 요청",
    "push_permission_granted": "푸시 권한 허용",
    "dwell": "체류 시간",
    "hero_cta_click": "히어로 CTA 클릭",
    "cta_click": "CTA 클릭",
    "inquiry_click": "1:1 문의 클릭",
    "pro_waitlist_submit": "Pro 대기 신청",
    "alarm_preview_tap": "알림 미리보기 탭",
    "push_permission_allow": "푸시 권한 허용",
    "detail_modal_open": "상세 모달 열기",
    "source_link_click": "원문 링크 클릭",
    "post_page_view": "글 페이지 조회",
    "post_permalink_landing": "공유 링크 도착",
    "post_share_click": "글 공유 클릭",
    "latency_ledger_view": "속도 증빙 확인",
    "derivatives_panel_view": "파생지표 센터 확인",
    "exchange_notice_view": "거래소 공지 필터",
    "calendar_subscribe_ics": "일정 ICS 구독",
    "event_reminder_set": "일정 알림 예약",
    "watch_add": "내 종목 담기",
    "watch_remove": "내 종목 빼기",
    "alert_rule_create": "비상벨 조건 저장",
    "alert_rule_delete": "비상벨 조건 끄기",
    # P2-B(PR #44) — 브리핑·과거 반응·복기·텔레그램 연결
    "position_headline_view": "진단 헤드라인 노출",
    "position_start": "진단 시작",
    "position_upload": "진단 업로드",
    "position_result": "진단 결과 조회",
    "position_blur_click": "핵심포인트 잠금 클릭",
    "position_unlock": "가입 복귀 블러 해제",
    "position_share_save": "진단 카드 저장",
    "briefing_subscribe": "아침 브리핑 알림 신청",
    "briefing_open": "아침 브리핑 열기",
    "weekly_report_open": "주간 리포트 열기",
    "event_reaction_stats_view": "과거 반응 통계 확인",
    "recap_open": "발표 후 복기 카드 열기",
    "telegram_connect_start": "텔레그램 연결 시작",
    "telegram_connect_complete": "텔레그램 연결 완료",
    "alert_opt_out": "알림 끄기",
    "diagnose_start": "종목 진단 시작",
    "diagnose_chip_onetap": "인기 종목 1탭 진단",
    "diagnose_result": "종목 진단 결과 확인",
    "diagnose_unlock": "종목 진단 전체 열람",
}
MICRO_STAGE_SHORT = {
    "position_headline_view": "진단헤드라인",
    "position_start": "진단시작",
    "position_upload": "진단업로드",
    "position_result": "진단결과",
    "position_blur_click": "잠금클릭",
    "position_unlock": "블러해제",
    "position_share_save": "진단카드",
    "s_gate_hit": "게이트",
    "signup_phone_start": "번호입력",
    "signup_otp_sent": "인증발송",
    "signup_page_view": "가입화면",
    "otp_sent": "인증발송",
    "watchlist_add": "관심종목",
    "alert_rule_save": "알림조건",
    "telegram_link_click": "텔레그램클릭",
    "telegram_link_complete": "텔레그램연결",
    "click_cta": "CTA",
    "push_permission_prompt": "권한요청",
    "push_permission_granted": "권한허용",
    "dwell": "체류",
    "hero_cta_click": "히어로CTA",
    "cta_click": "CTA",
    "inquiry_click": "문의",
    "pro_waitlist_submit": "Pro대기",
    "alarm_preview_tap": "알림탭",
    "push_permission_allow": "푸시허용",
    "detail_modal_open": "상세",
    "source_link_click": "원문",
    "post_page_view": "글페이지",
    "post_permalink_landing": "공유도착",
    "post_share_click": "공유클릭",
    "latency_ledger_view": "속도증빙",
    "derivatives_panel_view": "파생지표",
    "exchange_notice_view": "거래소공지",
    "calendar_subscribe_ics": "ICS구독",
    "event_reminder_set": "일정알림",
    "watch_add": "종목담기",
    "watch_remove": "종목빼기",
    "alert_rule_create": "비상벨설정",
    "alert_rule_delete": "비상벨끄기",
    "briefing_subscribe": "브리핑신청",
    "briefing_open": "브리핑",
    "weekly_report_open": "주간리포트",
    "event_reaction_stats_view": "과거반응",
    "recap_open": "복기카드",
    "telegram_connect_start": "텔레그램시작",
    "telegram_connect_complete": "텔레그램연결",
    "alert_opt_out": "알림끄기",
    "diagnose_start": "종목진단",
    "diagnose_chip_onetap": "1탭진단",
    "diagnose_result": "진단결과",
    "diagnose_unlock": "진단전체",
}
# 여정(breadcrumb)에 한 줄로 남기는 세부 단계. 체류 시간은 여정을 어지럽히므로 남기지 않는다.
JOURNEY_MICRO_STAGES = (
    "s_gate_hit", "hero_cta_click", "cta_click", "inquiry_click", "pro_waitlist_submit",
    "alarm_preview_tap", "push_permission_allow", "detail_modal_open", "source_link_click",
    "post_page_view", "post_permalink_landing", "post_share_click",
    "derivatives_panel_view", "exchange_notice_view", "calendar_subscribe_ics",
    "event_reminder_set", "watch_add", "watch_remove",
    "alert_rule_create", "alert_rule_delete",
    "briefing_subscribe", "briefing_open", "weekly_report_open", "event_reaction_stats_view",
    "recap_open", "telegram_connect_start", "telegram_connect_complete", "alert_opt_out",
    "signup_phone_start", "signup_otp_sent",
    "signup_page_view", "otp_sent", "watchlist_add", "alert_rule_save",
    "telegram_link_click", "telegram_link_complete", "click_cta",
    "push_permission_prompt", "push_permission_granted",
    "diagnose_start", "diagnose_chip_onetap", "diagnose_result", "diagnose_unlock",
)
# 가입 화면 안에서 '어디서 빠지는지'를 세는 세부 단계 순서(위→아래).
SIGNUP_MICRO_ORDER = ("signup_view", "signup_phone_start", "signup_otp_sent", "signup_complete")

# CTA 성과 보드(PR #37) — 어느 버튼이 가입·인증·푸시·문의로 이어졌는지 버튼 단위로 센다.
CTA_STAGE_KEYS = ("hero_cta_click", "cta_click", "inquiry_click", "pro_waitlist_submit", "click_cta")
CTA_LABELS = {
    "hero_signup": "히어로 · 가입(알림)",
    "hero_telegram": "히어로 · 텔레그램",
    "hero_inquiry": "히어로 · 1:1 문의",
    "hero_pro": "히어로 · Pro 대기",
    "hero_aha": "아하 카드 · 가입",
    "detail_inquiry": "상세 · 1:1 문의",
    "detail_signup": "상세 · 가입",
    "pro_telegram": "Pro 모달 · 텔레그램",
    "from": "가입 화면 직접 진입",
    "alert": "비상벨 링크",
    "watch": "관심종목 링크",
    # 4회차 — 가입으로 가는 나머지 버튼들(헤더·아하·피처드·계획·시뮬레이터·상세·푸터·글·브리핑)
    "header_signup": "헤더 · 무료 가입",
    "footer_signup": "푸터 · 무료 가입",
    "hero_schedule": "히어로 · 일정 알림 예약",
    "featured_cta": "피처드 카드 · 가입",
    "convert_bar": "전환 바 · 관심종목 알림",
    "plans_cta": "요금 안내 · 가입",
    "sim_cta": "시뮬레이터 · 알림 켜기",
    "flow_cta": "상세 흐름 · 전체 보기",
    "pulse_cta": "파생지표 · 비상벨 링크",
    "login_foot_signup": "로그인 화면 · 무료 가입",
    "feed_empty_signup": "빈 피드 · 알림 신청",
    "post_signup": "글 페이지 · 무료 가입",
    "briefing_signup": "브리핑 · 무료 가입",
    "briefing_watch_signup": "브리핑 관심자산 · 무료 가입",
    "position_unlock": "포지션 진단 · 핵심포인트 열기",
    "position_alert": "포지션 진단 · 종목 급변 알림",
    "signup_alert_preset": "가입 화면 · 지표 알림 다시 설정",
    "signup_link": "가입 링크(이름 없음)",
    "krstock_notify": "국내주식 출시 알림",
    "inquiry_other": "기타 문의 클릭",
    "cta_other": "기타 CTA 클릭",
    "pro_waitlist": "Pro 대기 제출",
    # v95 — 투자 계산기 · 알림 종
    "calculator_signup": "계산기 · 조건 저장 + 문자 알림",
    "calculator_diag": "계산기 · 내 종목 진단",
    "calc_header": "계산기 헤더 · 무료 가입",
    "diag_calculator": "가입 진단 · 투자 계산기",
    "bell_signup": "알림 종 · 내 종목 알림",
}
_CTA_ID_RE = re.compile(r"^(?:cta:)?[a-z][a-z0-9_]{1,29}$")


def normalize_cta_id(stage: str, raw: Any) -> str:
    """버튼 이름을 'cta_id' 하나로 정리한다.

    화면마다 버튼 이름을 detail_title 로 보내기도 하고('hero_signup'),
    '도착:hero_signup' 처럼 붙여 보내기도 한다. 사람이 읽을 수 없는 문장은
    단계별 기타 칸으로 모아 표가 지저분해지지 않게 한다.
    """
    text = str(raw or "").strip()
    if text.startswith("도착:"):
        text = text[3:].strip()
    elif text.startswith("cta:"):
        text = text[4:].strip()
    if text and _CTA_ID_RE.match(text):
        return text
    return {
        "inquiry_click": "inquiry_other",
        "pro_waitlist_submit": "pro_waitlist",
        "cta_click": "cta_other",
        "hero_cta_click": "cta_other",
        "click_cta": "cta_other",
    }.get(str(stage or ""), "")


def is_valid_stage(stage: Any) -> bool:
    """기록을 받아 주는 단계 이름인가(퍼널 6단계 + 세부 단계)."""
    key = str(stage or "").strip()
    return key in STAGE_RANK or key in MICRO_STAGE_RANK


def stage_rank(stage: str) -> int:
    key = str(stage or "").strip()
    return STAGE_RANK[key] if key in STAGE_RANK else MICRO_STAGE_RANK[key]


def stage_label(stage: str) -> str:
    key = str(stage or "").strip()
    return STAGE_LABELS[key] if key in STAGE_LABELS else MICRO_STAGE_LABELS[key]


def stage_short(stage: str) -> str:
    key = str(stage or "").strip()
    return STAGE_SHORT[key] if key in STAGE_SHORT else MICRO_STAGE_SHORT[key]


# 페이지뷰로 세는 단계 — 실제로 새 문서를 받은 화면만 센다(스크롤·클릭은 페이지뷰가 아니다).
PAGE_STAGES = ("landing", "signup_view")

SOURCE_CHANNELS = ("인스타그램", "쓰레드", "텔레그램", "네이버", "구글", "직접 접속", "기타")
SOURCE_PREFIX = "기타"

# 레퍼러 호스트 → 유입 채널. 앞에서부터 먼저 맞는 규칙을 쓴다.
SOURCE_HOST_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("인스타그램", ("instagram.com", "instagr.am", "cdninstagram.com")),
    ("쓰레드", ("threads.net", "threads.com")),
    ("텔레그램", ("t.me", "telegram.me", "telegram.org", "telegram.dog", "tg.dev")),
    ("네이버", ("naver.com", "naver.me", "naver.net", "naverapp.com")),
    ("구글", ("google.", "g.co", "googleusercontent.com")),
)
# UTM 소스 이름 → 유입 채널 (레퍼러가 비어 있을 때만 본다).
SOURCE_UTM_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("인스타그램", ("instagram", "insta", "ig", "reels")),
    ("쓰레드", ("threads", "thread")),
    ("텔레그램", ("telegram", "tg", "telegram_channel")),
    ("네이버", ("naver", "blog", "cafe")),
    ("구글", ("google", "adwords", "gdn")),
    # 2회차: 독자가 자기 채널로 공유한 링크(utm_source=share) — '직접 접속'과 따로 센다.
    ("링크 공유", ("share", "copylink", "kakao", "kakaotalk")),
)

# 봇 판별: UA 에 이 조각이 있으면 봇. "bot" 은 단어 경계로만 본다(CUBOT 같은 기기명 오탐 방지).
BOT_UA_MARKERS: tuple[str, ...] = (
    "crawler", "crawl", "spider", "slurp", "curl/", "wget", "python-requests",
    "python-urllib", "python/", "httpx", "aiohttp", "httpclient", "libwww", "scrapy",
    "headlesschrome", "headless", "playwright", "puppeteer", "selenium", "phantomjs",
    "lighthouse", "pingdom", "uptimerobot", "uptime-kuma", "datadog", "statuscake",
    "gptbot", "chatgpt-user", "oai-searchbot", "claudebot", "claude-web", "anthropic-ai",
    "bytespider", "yandex", "bingpreview", "facebookexternalhit", "slackbot", "telegrambot",
    "whatsapp", "kakaotalk-scrap", "daumoa", "yeti/", "embedly", "twitterbot", "linkedinbot",
    "discordbot", "applebot", "petalbot", "semrushbot", "ahrefsbot", "mj12bot", "dotbot",
    "googlebot", "bingbot", "naverbot", "adsbot", "mediapartners", "feedfetcher",
    "archive.org_bot", "ia_archiver", "node-fetch", "axios/", "go-http-client", "okhttp",
    "java/", "monitoring", "uptime", "preview",
)
_BOT_TOKEN_RE = re.compile(r"(?:^|[^a-z])bot(?:[^a-z]|$)")


def _ua_headers(headers: dict[str, str] | None) -> dict[str, str]:
    return {str(k).lower(): str(v) for k, v in (headers or {}).items()}


def is_bot_request(user_agent: str | None, headers: dict[str, str] | None = None,
                   webdriver: bool = False) -> bool:
    """사람이 아닌 요청인가. UA 가 비었거나, 봇 표식이 있거나, 브라우저가 자동화면 봇으로 본다."""
    if webdriver:
        return True
    ua = str(user_agent or "").strip()
    if not ua:
        return True
    lowered = ua.lower()
    if _BOT_TOKEN_RE.search(lowered):
        return True
    if any(marker in lowered for marker in BOT_UA_MARKERS):
        return True
    hdrs = _ua_headers(headers)
    if hdrs.get("x-moz", "").lower() == "prefetch":
        return True
    if "prefetch" in hdrs.get("purpose", "").lower() or "prefetch" in hdrs.get("x-purpose", "").lower():
        return True
    return False


def referrer_host(url: str | None) -> str:
    """레퍼러 문자열 → 소문자 호스트. 스킴이 없는 값도 받아 준다."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    if "//" not in raw:
        raw = "https://" + raw
    try:
        return (urlparse(raw).netloc or "").lower().split("@")[-1]
    except Exception:  # noqa: BLE001
        return ""


def site_hosts() -> set[str]:
    """우리 사이트 호스트 — 내부 이동은 유입 경로가 아니다."""
    hosts = {"claredex.com", "www.claredex.com", "localhost", "127.0.0.1"}
    host = referrer_host(config.PUBLIC_BASE_URL)
    if host:
        hosts.add(host)
    return hosts


def classify_source(referrer: str | None = None, utm_source: str | None = None,
                    own_hosts: Iterable[str] | None = None) -> str:
    """레퍼러·UTM → 유입 채널(인스타그램·쓰레드·텔레그램·네이버·구글·직접 접속·기타)."""
    host = referrer_host(referrer)
    own = {h.lower() for h in (own_hosts if own_hosts is not None else site_hosts())}
    if host and any(host == o or host.endswith("." + o) for o in own):
        host = ""  # 같은 사이트 안에서 넘어온 경우
    if host:
        for channel, patterns in SOURCE_HOST_RULES:
            if any(p in host for p in patterns):
                return channel
        return SOURCE_PREFIX
    utm = str(utm_source or "").strip().lower()
    if utm:
        for channel, keys in SOURCE_UTM_RULES:
            if utm in keys or any(utm.startswith(key + "_") or utm.startswith(key + "-") for key in keys):
                return channel
        return SOURCE_PREFIX
    return "직접 접속"


def _clean_text(value: Any, limit: int = 200) -> str:
    text = str(value if value is not None else "").replace("\x00", " ").strip()
    text = re.sub(r"[\r\n\t]+", " ", text)
    return text[:limit]


def _clean_lines(value: Any, limit: int = 1200) -> str:
    """줄바꿈을 남기는 문구 정리 — 줄마다 앞뒤 공백만 지우고 빈 줄은 버린다(히어로 3줄 카피)."""
    raw = (str(value if value is not None else "").replace("\x00", " ")
           .replace("\r\n", "\n").replace("\r", "\n"))
    lines = [" ".join(line.split()) for line in raw.split("\n")]
    return "\n".join(line for line in lines if line)[:limit]


def decode_entities(value: Any) -> str:
    """기사 제목에 섞여 들어온 HTML 엔티티를 실제 글자로 되돌린다(`&middot;` → `·`).

    수집기·피드가 넘겨준 제목을 저장할 때와 집계할 때 모두 거친다(예전 행도 화면에서 깨지지 않게).
    """
    text = str(value if value is not None else "")
    if not text or "&" not in text:
        return text
    return html.unescape(text)


def _clean_title(value: Any, limit: int = 200) -> str:
    """제목: 공백·줄바꿈 정리 → HTML 엔티티 디코딩 → 길이 제한."""
    return decode_entities(_clean_text(value, limit))[:limit]


def _clean_dwell(value: Any) -> int:
    """체류 시간(ms) — 0 ~ 1시간으로 자른다. 숫자가 아니면 0."""
    try:
        ms = int(float(value))
    except (TypeError, ValueError):
        return 0
    return max(0, min(ms, 3_600_000))


_ID_RE = re.compile(r"[A-Za-z0-9_-]{4,64}")


def valid_visitor_id(value: Any) -> bool:
    return bool(_ID_RE.fullmatch(str(value or "")))


def record_visitor_event(conn: sqlite3.Connection, *, visitor_id: str, session_id: str, stage: str,
                         path: str = "", detail_title: str = "", referrer: str = "",
                         utm_source: str = "", utm_medium: str = "", utm_campaign: str = "",
                         screen_w: int | None = None, when: str | None = None,
                         dwell_ms: int | None = 0, cta_id: str = "") -> dict[str, Any]:
    """사람 방문의 화면 이벤트 1건을 세션·이벤트 원장에 남긴다.

    - 세션이 없으면 지금 이 화면을 착지(landing)로 보고 유입 경로를 처음 한 번만 정한다(최초 유입 기준).
    - max_stage 는 되돌아가지 않는다(메인으로 돌아와도 상세 도달 기록은 남는다).
    - 같은 화면을 연달아 다시 보낸 경우 여정(breadcrumb)에는 한 번만 남긴다.
    - 세부 단계(s_gate_hit · signup_phone_start · signup_otp_sent · dwell)는 이벤트·여정에만 남기고
      퍼널 계단(max_stage)은 해당 위치까지만 올린다(게이트 클릭은 계단을 올리지 않는다).
    """
    stage = str(stage or "").strip()
    if not is_valid_stage(stage):
        raise ValueError(f"unknown stage: {stage}")
    if not valid_visitor_id(visitor_id) or not valid_visitor_id(session_id):
        raise ValueError("invalid visitor_id/session_id")

    now = _clean_text(when, 40) if when else config.iso_kst()
    if not re.match(r"\d{4}-\d{2}-\d{2}T", now):
        now = config.iso_kst()
    date_kst = now[:10]
    micro = stage not in STAGE_RANK
    rank = stage_rank(stage)
    label = stage_label(stage)
    short = stage_short(stage)
    path_text = _clean_text(path, 300)
    title = _clean_title(detail_title, 200)
    dwell = _clean_dwell(dwell_ms)
    referrer_text = _clean_text(referrer, 500)
    utm_s = _clean_text(utm_source, 80)
    utm_m = _clean_text(utm_medium, 80)
    utm_c = _clean_text(utm_campaign, 120)
    # CTA 별 성과 보드: 버튼 이름(cta_id)을 이벤트 원장에 남긴다.
    # 예전 화면은 cta_id 를 보내지 않고 버튼 이름을 detail_title 로 보내므로 그 값을 그대로 쓴다.
    cta = normalize_cta_id(stage, _clean_text(cta_id, 60) or title) if stage in CTA_STAGE_KEYS else ""
    try:
        width = int(screen_w) if screen_w not in (None, "") else 0
    except (TypeError, ValueError):
        width = 0
    device = "모바일" if 0 < width <= 820 else "데스크톱"
    pageview = 1 if stage in PAGE_STAGES else 0
    journey_ok = (not micro) or stage in JOURNEY_MICRO_STAGES

    def _entry() -> dict[str, Any]:
        entry = {"stage": stage, "label": label, "short": short,
                 "path": path_text, "title": title, "at": now}
        if dwell:
            entry["dwell_ms"] = dwell
        return entry

    row = conn.execute("SELECT * FROM visitor_sessions WHERE session_id = ?", (session_id,)).fetchone()
    if row is None:
        channel = classify_source(referrer_text, utm_s)
        journey = [_entry()] if journey_ok else []
        # 첫 이벤트가 세부 단계여도 세션의 계단은 그 단계 위치(보통 1 메인)로 시작한다.
        base_rank = rank if not micro else min(rank, 1)
        base_key = stage if base_rank == rank and not micro else "landing"
        base_label = label if base_rank == rank and not micro else STAGE_LABELS["landing"]
        conn.execute(
            """INSERT INTO visitor_sessions (
                   session_id, visitor_id, date_kst, started_at, last_seen_at, source_channel,
                   referrer_url, referrer_host, utm_source, utm_medium, utm_campaign, landing_path,
                   device_type, max_stage, max_stage_key, max_stage_label, last_path,
                   last_detail_title, pageviews, journey_json, is_member, dwell_ms)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (session_id, visitor_id, date_kst, now, now, channel, referrer_text or None,
             referrer_host(referrer_text) or None, utm_s or None, utm_m or None, utm_c or None,
             path_text or None, device, base_rank, base_key, base_label, path_text or None,
             title or None, pageview, json.dumps(journey, ensure_ascii=False),
             1 if stage == "signup_complete" else 0, dwell),
        )
        max_stage, max_key, max_label = base_rank, base_key, base_label
    else:
        max_stage = int(row["max_stage"] or 0)
        max_key = str(row["max_stage_key"] or "landing")
        max_label = str(row["max_stage_label"] or STAGE_LABELS["landing"])
        if rank > max_stage:
            max_stage, max_key, max_label = rank, stage, label
        try:
            journey = json.loads(row["journey_json"] or "[]")
        except Exception:  # noqa: BLE001
            journey = []
        if not isinstance(journey, list):
            journey = []
        if journey_ok:
            last = journey[-1] if journey else {}
            if not (last.get("stage") == stage and (last.get("title") or "") == title
                    and (last.get("path") or "") == path_text):
                journey.append(_entry())
                journey = journey[-40:]
        total_dwell = int(row["dwell_ms"] or 0) + dwell
        conn.execute(
            """UPDATE visitor_sessions
                  SET last_seen_at = ?, max_stage = ?, max_stage_key = ?, max_stage_label = ?,
                      last_path = ?, last_detail_title = COALESCE(?, last_detail_title),
                      pageviews = pageviews + ?, journey_json = ?, dwell_ms = ?,
                      is_member = CASE WHEN ? = 1 THEN 1 ELSE is_member END
                WHERE session_id = ?""",
            (now, max_stage, max_key, max_label, path_text or row["last_path"], title or None,
             pageview, json.dumps(journey, ensure_ascii=False), total_dwell,
             1 if stage == "signup_complete" else 0, session_id),
        )

    conn.execute(
        """INSERT INTO visitor_events (session_id, visitor_id, date_kst, stage, stage_rank,
                                       path, detail_title, cta_id, created_at, dwell_ms)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (session_id, visitor_id, date_kst, stage, rank, path_text or None, title or None,
         cta or None, now, dwell),
    )
    conn.commit()
    return {"recorded": True, "session_id": session_id, "visitor_id": visitor_id,
            "stage": stage, "rank": rank, "max_stage": max_stage,
            "max_stage_label": max_label, "device_type": device,
            "date_kst": date_kst, "dwell_ms": dwell}


def record_bot_hit(conn: sqlite3.Connection, user_agent: str | None, path: str = "",
                   when: str | None = None) -> int:
    """차단한 봇 요청 1건을 오늘 카운터에 더한다. 오늘 누적 건수를 돌려준다."""
    now = _clean_text(when, 40) if when else config.iso_kst()
    if not re.match(r"\d{4}-\d{2}-\d{2}T", now):
        now = config.iso_kst()
    day = now[:10]
    conn.execute(
        """INSERT INTO bot_hits_daily (date_kst, hits, last_user_agent, last_path, updated_at)
           VALUES (?, 1, ?, ?, ?)
           ON CONFLICT(date_kst) DO UPDATE SET
               hits = hits + 1,
               last_user_agent = excluded.last_user_agent,
               last_path = excluded.last_path,
               updated_at = excluded.updated_at""",
        (day, _clean_text(user_agent, 300) or None, _clean_text(path, 200) or None, now),
    )
    conn.commit()
    found = conn.execute("SELECT hits FROM bot_hits_daily WHERE date_kst = ?", (day,)).fetchone()
    return int(found[0]) if found else 1


def _pct(part: int | float, whole: int | float) -> float:
    if not whole:
        return 0.0
    return round(float(part) / float(whole) * 100, 1)


def visitor_today_summary(conn: sqlite3.Connection, today: str | None = None) -> dict[str, Any]:
    """오늘의 순방문자·페이지뷰·가입·봇 차단 — 대시보드 KPI 카드용."""
    day = today or config.now_kst().date().isoformat()
    row = conn.execute(
        """SELECT COUNT(DISTINCT visitor_id) AS visitors,
                  SUM(CASE WHEN stage IN ('landing','signup_view') THEN 1 ELSE 0 END) AS pageviews,
                  COUNT(DISTINCT CASE WHEN stage = 'signup_complete' THEN visitor_id END) AS signups
             FROM visitor_events WHERE date_kst = ?""",
        (day,)).fetchone()
    sessions = conn.execute(
        "SELECT COUNT(*) FROM visitor_sessions WHERE date_kst = ?", (day,)).fetchone()[0]
    bots = conn.execute("SELECT hits FROM bot_hits_daily WHERE date_kst = ?", (day,)).fetchone()
    visitors = int(row["visitors"] or 0)
    signups = int(row["signups"] or 0)
    return {
        "date": day,
        "visitors": visitors,
        "pageviews": int(row["pageviews"] or 0),
        "sessions": int(sessions or 0),
        "signups": signups,
        "bots_blocked": int(bots[0]) if bots else 0,
        "signup_rate": _pct(signups, visitors),
    }


def _diag(severity: str, area: str, metric: str, finding: str, action: str,
          weight: float = 0.0) -> dict[str, Any]:
    return {"severity": severity, "area": area, "metric": metric,
            "finding": finding, "action": action, "weight": round(float(weight), 1)}


def _funnel_step(funnel: Sequence[dict[str, Any]], key: str) -> dict[str, Any]:
    for step in funnel or ():
        if step.get("stage") == key:
            return step
    return {"stage": key, "reached": 0, "drop": 0, "drop_pct": 0.0, "of_landing_pct": 0.0}


def _signup_step(signup_steps: Sequence[dict[str, Any]], key: str) -> dict[str, Any]:
    for step in signup_steps or ():
        if step.get("stage") == key:
            return step
    return {"stage": key, "reached": 0, "drop": 0, "drop_pct": 0.0, "of_view_pct": 0.0}


# 병목 판정 최소 표본 — 세션이 이보다 적으면 비율로 단정하지 않는다.
DIAG_MIN_SESSIONS = 5
DIAG_SEVERITY_ORDER = {"주의": 0, "보통": 1, "양호": 2}


def build_diagnostics(*, funnel: Sequence[dict[str, Any]], signup_steps: Sequence[dict[str, Any]],
                      gate: dict[str, Any], utm: dict[str, Any], total_sessions: int,
                      sources: Sequence[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """현재 기간의 퍼널·유입·이탈 지점에서 '가장 약한 곳'과 바로 할 일을 뽑는다.

    운영자가 숫자를 해석하지 않아도 되도록, 이탈이 큰 구간을 위에서부터 보여 주고
    각 항목에 실행 가능한 보완 처방을 함께 붙인다(심각도: 주의 > 보통 > 양호).
    """
    found: list[dict[str, Any]] = []
    gate = gate or {}
    utm = utm or {}

    if total_sessions < DIAG_MIN_SESSIONS:
        return [_diag(
            "양호", "표본", f"세션 {total_sessions}건",
            "아직 사람 방문이 적어 어디서 빠지는지 비율로 단정하지 않았습니다.",
            "방문이 5세션 이상 쌓이면 이 카드가 자동으로 가장 약한 구간을 짚어 줍니다.",
            total_sessions)]

    # 1) 첫 화면에서 바로 빠지는가 — 피드 탐색 전 이탈
    first = _funnel_step(funnel, "feed_explore")
    if first["drop"] >= 3 and first["drop_pct"] >= 45:
        found.append(_diag(
            "주의", "첫 화면 · 이탈 1순위", f"메인 → 피드 탐색 {pct_text(first['drop_pct'])}",
            f"메인에 들어온 {first['reached'] + first['drop']}세션 중 {first['drop']}세션이 "
            "피드를 훑기 전에 나갔습니다(첫 10초 안에 이득을 못 봤다는 신호).",
            "히어로 바로 아래의 ‘오늘 내 폰에 올 알림’ 미리보기(오늘 S등급·김프·공포탐욕)와 "
            "‘내 폰으로 바로 받기’ 버튼이 첫 화면 안에 있는지 확인하고, 스크롤 없이 보이게 하세요.",
            first["drop_pct"]))

    # 2) 잠금(게이트)까지 왔는데 가입 화면으로 안 넘어가는가
    if int(gate.get("hits") or 0) >= 3 and float(gate.get("to_signup_pct") or 0) < 40:
        found.append(_diag(
            "주의", "S등급 게이트 → 가입 전환", f"게이트 클릭 {gate['hits']}세션 중 가입 화면 {gate['to_signup']}세션",
            "잠금 카드·무료 가입 버튼을 누른 사람의 절반 이상이 가입 화면에 도달하기 전에 나갔습니다.",
            "게이트 버튼을 누르면 가입 화면의 번호 입력란으로 바로 포커스가 가고, 버튼 위에 "
            "‘번호 + 인증번호 6자리면 끝’ 문구가 보이게 하세요(v88부터 모바일 첫 화면에 번호 입력란이 있습니다).",
            100 - float(gate.get("to_signup_pct") or 0)))

    # 3) 가입 화면 안 세부 이탈 — 번호 입력 / 인증번호 요청 / 인증번호 입력
    phone = _signup_step(signup_steps, "signup_phone_start")
    otp = _signup_step(signup_steps, "signup_otp_sent")
    done = _signup_step(signup_steps, "signup_complete")
    if phone["drop"] >= 3 and phone["drop_pct"] >= 45:
        found.append(_diag(
            "주의", "가입창 · 번호 입력 전 이탈", f"가입 화면 → 번호 입력 {pct_text(phone['drop_pct'])}",
            f"가입 화면까지 온 {phone['reached'] + phone['drop']}세션 중 {phone['drop']}세션이 "
            "전화번호를 넣기 전에 나갔습니다.",
            # v79~v88 구조: 이메일·성함·비밀번호 단계가 없다(번호 + 6자리면 끝). 옛 ‘선택 입력 접기’ 처방은 지난 버전 이야기다.
            "지금 가입 화면은 번호 입력란 하나에 인증번호 6자리면 끝나고(이메일·성함·비밀번호 단계 없음), "
            "11자리를 넣고 Enter를 누르면 발송됩니다. 첫 화면에서 번호 입력란이 잘 보이는지, "
            "‘인증번호 받기’ 버튼이 입력란 바로 옆에 붙어 있는지 확인하세요.",
            phone["drop_pct"]))
    if otp["drop"] >= 2 and otp["drop_pct"] >= 30:
        found.append(_diag(
            "보통", "가입창 · 인증번호 요청 전 이탈", f"번호 입력 → 인증번호 발송 {pct_text(otp['drop_pct'])}",
            f"번호를 넣기 시작한 {otp['reached'] + otp['drop']}세션 중 {otp['drop']}세션이 "
            "인증번호를 받지 못했습니다(버튼을 못 찾았거나 발송이 늦었습니다).",
            "번호를 다 넣고 Enter를 누르거나 ‘인증번호 받기’를 한 번 누르면 발송됩니다 — 발송 실패 사유"
            "(번호 형식·발송 한도)를 화면에 그대로 보여 주고, 버튼에 남은 시간을 표시하세요.",
            otp["drop_pct"]))
    if done["drop"] >= 2 and done["drop_pct"] >= 30:
        found.append(_diag(
            "주의", "가입창 · 인증번호 입력 단계 이탈", f"인증번호 발송 → 가입 완료 {pct_text(done['drop_pct'])}",
            f"인증번호를 받은 {done['reached'] + done['drop']}세션 중 {done['drop']}세션이 "
            "6자리를 넣기 전에 나갔습니다(문자를 열어 보지 않았거나 입력이 번거로웠습니다).",
            "6자리가 채워지면 확인 버튼 없이 자동으로 확인·가입까지 이어집니다 — 문자 앱에서 돌아왔을 때 "
            "입력란에 포커스가 있는지 확인하고, ‘문자가 안 왔어요’ 재발송 안내를 입력란 아래에 두세요.",
            done["drop_pct"]))

    # 4) 유입 태그가 없어 채널을 못 가르는가
    tagged_pct = float(utm.get("tagged_pct") or 0)
    if total_sessions >= DIAG_MIN_SESSIONS and tagged_pct < 60:
        severity = "주의" if tagged_pct < 30 else "보통"
        found.append(_diag(
            severity, f"유입 추적 · UTM 미부착 {pct_text(100 - tagged_pct)}",
            f"UTM 태그 세션 {utm.get('tagged_sessions', 0)}/{total_sessions}세션",
            f"{utm.get('direct_sessions', 0)}세션이 ‘직접 접속’으로 남아 어느 채널이 사람을 데려오는지 "
            "가려지지 않습니다.",
            "SNS·블로그 발행 링크에 utm_source(telegram·threads·instagram·naver_blog)를 자동으로 붙이고, "
            "채널별 전환을 이 화면에서 비교하세요.",
            100 - tagged_pct))

    # 5) 상세까지 보는데 잠금 게이트가 기록되지 않는가
    detail = _funnel_step(funnel, "detail_modal")
    if detail["reached"] >= 3 and int(gate.get("hits") or 0) == 0:
        found.append(_diag(
            "보통", "S등급 게이트 노출", f"상세 {detail['reached']}세션 · 게이트 클릭 0세션",
            "상세 모달까지 왔지만 S등급 잠금 카드를 누른 기록이 없습니다(잠금이 눈에 띄지 않거나 S등급 노출이 적습니다).",
            "상세 모달 상단에 ‘S등급 전체 보기’ 잠금 카드를 고정하고, 첫 피드 카드에 S등급을 1건 이상 노출하세요.",
            20.0))

    if not found:
        best = max(funnel or [{"stage": "landing", "drop_pct": 0.0}],
                   key=lambda s: float(s.get("drop_pct") or 0))
        worst = min((s for s in (funnel or []) if s.get("rank", 0) > 1),
                    key=lambda s: float(s.get("drop_pct") or 0), default=None)
        if worst and float(worst.get("drop_pct") or 0) <= 20:
            found.append(_diag(
                "양호", "퍼널 전체", f"가장 큰 이탈 {pct_text(best.get('drop_pct'))}",
                "구간별 이탈이 모두 20% 아래로, 흐름이 끊기는 곳이 없습니다.",
                "지금 구조를 유지하면서 방문 수를 늘리는 쪽(채널·발행 빈도)에 힘을 쓰세요.", 0.0))
        else:
            found.append(_diag(
                "보통", "퍼널 전체", f"가장 큰 이탈 {pct_text(best.get('drop_pct'))}",
                f"‘{best.get('label') or best.get('stage')}’ 구간이 상대적으로 약합니다.",
                "해당 구간의 문구·버튼 위치를 먼저 손보고, 다음 기간에 이 숫자로 효과를 확인하세요.",
                float(best.get("drop_pct") or 0)))

    found.sort(key=lambda d: (DIAG_SEVERITY_ORDER.get(d["severity"], 9), -float(d["weight"])))
    return found[:4]


def pct_text(value: float | int | None) -> str:
    """진단 문구용 백분율 표기(정수면 정수로)."""
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        number = 0.0
    return f"{number:.0f}%" if abs(number - round(number)) < 0.05 else f"{number:.1f}%"


CTA_FUNNEL_STEPS = (
    # (키, 라벨) — 클릭 → 가입 시작 → 인증 완료 → 푸시 허용 → 문의 클릭
    ("signup_view", "가입 시작"),
    ("signup_complete", "인증 완료"),
    ("push_permission_allow", "푸시 허용"),
    ("inquiry_click", "문의 클릭"),
)


def cta_funnel(conn: sqlite3.Connection, start_day: str, end_day: str) -> list[dict[str, Any]]:
    """CTA(버튼)별 클릭 → 가입 시작 → 인증 완료 → 푸시 허용 → 문의 클릭.

    각 칸은 '그 버튼을 누른 세션 중 그 단계까지 간 세션' 수다(같은 세션 안에서만 잇는다).
    버튼 이름이 비어 있는 예전 기록은 detail_title 로 복원한다.
    """
    click_events: dict[str, int] = {}
    sessions_by_cta: dict[str, set[str]] = {}
    marks = ",".join("?" for _ in CTA_STAGE_KEYS)
    for row in conn.execute(
        f"""SELECT stage, cta_id, detail_title, session_id
              FROM visitor_events
             WHERE date_kst BETWEEN ? AND ? AND stage IN ({marks})""",
        (start_day, end_day, *CTA_STAGE_KEYS),
    ).fetchall():
        cta = normalize_cta_id(str(row["stage"]), row["cta_id"] or row["detail_title"])
        # 버튼 이름을 알 수 없는 클릭(문장 라벨)은 표에서 빼 '기타' 행이 표를 덮지 않게 한다.
        if not cta or cta in ("inquiry_other", "cta_other", "pro_waitlist"):
            continue
        click_events[cta] = click_events.get(cta, 0) + 1
        sessions_by_cta.setdefault(cta, set()).add(str(row["session_id"]))

    if not sessions_by_cta:
        return []

    wanted = set().union(*sessions_by_cta.values())
    stage_marks = ",".join("?" for _ in CTA_FUNNEL_STEPS)
    reached: dict[str, dict[str, int]] = {}
    sql = (f"SELECT session_id, stage FROM visitor_events WHERE date_kst BETWEEN ? AND ? "
           f"AND stage IN ({stage_marks})")
    rows = conn.execute(sql, (start_day, end_day, *[k for k, _ in CTA_FUNNEL_STEPS])).fetchall()
    for row in rows:
        sid = str(row["session_id"])
        if sid not in wanted:
            continue
        reached.setdefault(sid, {})[str(row["stage"])] = 1

    out: list[dict[str, Any]] = []
    for cta, sessions in sessions_by_cta.items():
        counts = {
            key: sum(1 for sid in sessions if reached.get(sid, {}).get(key))
            for key, _ in CTA_FUNNEL_STEPS
        }
        clicks = len(sessions)
        out.append({
            "cta_id": cta,
            "label": CTA_LABELS.get(cta, cta),
            "clicks": clicks,
            "click_events": click_events.get(cta, clicks),
            **counts,
            "signup_rate": _pct(counts["signup_view"], clicks),
            "verify_rate": _pct(counts["signup_complete"], clicks),
        })
    out.sort(key=lambda item: (-item["clicks"], item["cta_id"]))
    return out


def visitor_analytics(conn: sqlite3.Connection, days: int = 14, journey_limit: int = 30,
                      today: str | None = None) -> dict[str, Any]:
    """운영자 '방문자 · 유입경로' 화면 데이터 (봇 제외)."""
    days = max(1, min(int(days or 14), 90))
    today_d = date.fromisoformat(today) if today else config.now_kst().date()
    start_day = (today_d - timedelta(days=days - 1)).isoformat()
    today_s = today_d.isoformat()
    week_start = (today_d - timedelta(days=6)).isoformat()

    daily_rows = {
        str(r["date_kst"]): r for r in conn.execute(
            """SELECT date_kst,
                      COUNT(DISTINCT visitor_id) AS visitors,
                      SUM(CASE WHEN stage IN ('landing','signup_view') THEN 1 ELSE 0 END) AS pageviews,
                      COUNT(DISTINCT CASE WHEN stage = 'signup_complete' THEN visitor_id END) AS signups
                 FROM visitor_events
                WHERE date_kst BETWEEN ? AND ?
                GROUP BY date_kst""", (start_day, today_s)).fetchall()
    }
    bot_rows = {str(r["date_kst"]): int(r["hits"] or 0) for r in conn.execute(
        "SELECT date_kst, hits FROM bot_hits_daily WHERE date_kst BETWEEN ? AND ?",
        (start_day, today_s)).fetchall()}

    daily: list[dict[str, Any]] = []
    for offset in range(days):
        day = (today_d - timedelta(days=days - 1 - offset)).isoformat()
        row = daily_rows.get(day)
        daily.append({
            "date": day,
            "weekday": "월화수목금토일"[date.fromisoformat(day).weekday()],
            "visitors": int(row["visitors"] or 0) if row else 0,
            "pageviews": int(row["pageviews"] or 0) if row else 0,
            "signups": int(row["signups"] or 0) if row else 0,
            "bots_blocked": bot_rows.get(day, 0),
        })

    def _distinct_visitors(since: str, until: str = today_s) -> int:
        found = conn.execute(
            "SELECT COUNT(DISTINCT visitor_id) FROM visitor_events WHERE date_kst BETWEEN ? AND ?",
            (since, until)).fetchone()
        return int(found[0] or 0)

    today_row = daily[-1] if daily else {"visitors": 0, "pageviews": 0, "signups": 0, "bots_blocked": 0}
    summary = {
        "date": today_s,
        "visitors_today": today_row["visitors"],
        "pageviews_today": today_row["pageviews"],
        "signups_today": today_row["signups"],
        "bots_blocked_today": today_row["bots_blocked"],
        "sessions_today": int(conn.execute(
            "SELECT COUNT(*) FROM visitor_sessions WHERE date_kst = ?", (today_s,)).fetchone()[0] or 0),
        "visitors_7d": _distinct_visitors(week_start),
        "visitors_14d": _distinct_visitors(start_day),
        "visitors_window": _distinct_visitors(start_day),
        "signups_window": sum(d["signups"] for d in daily),
        "pageviews_window": sum(d["pageviews"] for d in daily),
        "bots_window": sum(d["bots_blocked"] for d in daily),
        "signup_rate_today": _pct(today_row["signups"], today_row["visitors"]),
        "avg_daily_visitors": round(sum(d["visitors"] for d in daily) / max(1, len(daily)), 1),
    }

    # 채널별 '다시 온 사람' — 같은 채널에서 세션 2회 이상인 방문자(최근 7일).
    # 기간(days) 표의 세션은 창 전체를 쓰고, 재방문율은 7일 기준으로 따로 계산해 라벨에 밝힌다.
    revisit_rows = {str(r["channel"]): r for r in conn.execute(
            """SELECT channel, COUNT(*) AS visitors,
                      SUM(CASE WHEN n >= 2 THEN 1 ELSE 0 END) AS came_back
                 FROM (SELECT visitor_id, source_channel AS channel, COUNT(*) AS n
                         FROM visitor_sessions WHERE date_kst BETWEEN ? AND ?
                        GROUP BY visitor_id, source_channel)
                GROUP BY channel""",
            (week_start, today_s)).fetchall()}

    sources = []
    for r in conn.execute(
            """SELECT source_channel AS channel,
                      COUNT(*) AS sessions,
                      COUNT(DISTINCT visitor_id) AS visitors,
                      SUM(CASE WHEN is_member = 1 THEN 1 ELSE 0 END) AS signups,
                      SUM(pageviews) AS pageviews
                 FROM visitor_sessions WHERE date_kst BETWEEN ? AND ?
                GROUP BY source_channel ORDER BY visitors DESC, sessions DESC""",
            (start_day, today_s)).fetchall():
        channel = str(r["channel"])
        rv = revisit_rows.get(channel)
        rv_visitors = int(rv["visitors"] or 0) if rv else 0
        rv_returning = int(rv["came_back"] or 0) if rv else 0
        sources.append({
            "channel": channel,
            "sessions": int(r["sessions"] or 0),
            "visitors": int(r["visitors"] or 0),
            "signups": int(r["signups"] or 0),
            "pageviews": int(r["pageviews"] or 0),
            "conversion": _pct(int(r["signups"] or 0), int(r["sessions"] or 0)),
            "visitors_7d": rv_visitors,
            "returning_7d": rv_returning,
            "revisit_rate_7d": _pct(rv_returning, rv_visitors),
        })

    # 전체 7일 재방문율 — 7일 안에 온 사람 중 두 번 이상 온 사람.
    rev = conn.execute(
        """SELECT COUNT(*) AS visitors, SUM(CASE WHEN n >= 2 THEN 1 ELSE 0 END) AS came_back
             FROM (SELECT visitor_id, COUNT(*) AS n FROM visitor_sessions
                    WHERE date_kst BETWEEN ? AND ? GROUP BY visitor_id)""",
        (week_start, today_s)).fetchone()
    rev_visitors = int(rev["visitors"] or 0) if rev else 0
    rev_returning = int(rev["came_back"] or 0) if rev else 0
    revisit = {
        "days": 7,
        "visitors": rev_visitors,
        "returning": rev_returning,
        "rate": _pct(rev_returning, rev_visitors),
        "by_channel": [{"channel": row["channel"], "visitors": row["visitors_7d"],
                        "returning": row["returning_7d"], "rate": row["revisit_rate_7d"]}
                       for row in sources],
    }

    # 매출 전 단계 신호 — Pro 대기 신청·1:1 문의(리드)와 그 버튼 클릭 수.
    lead_kind_rows = {str(r["kind"]): int(r["n"] or 0) for r in conn.execute(
        "SELECT kind, COUNT(*) AS n FROM leads GROUP BY kind").fetchall()}
    click_rows = {str(r["stage"]): int(r["n"] or 0) for r in conn.execute(
        """SELECT stage, COUNT(*) AS n FROM visitor_events
            WHERE date_kst BETWEEN ? AND ? AND stage IN ('pro_waitlist_submit','inquiry_click')
            GROUP BY stage""", (start_day, today_s)).fetchall()}
    interest = {
        "pro_waitlist": lead_kind_rows.get("pro_waitlist", 0),
        "inquiry": lead_kind_rows.get("inquiry", 0),
        "pro_clicks": click_rows.get("pro_waitlist_submit", 0),
        "inquiry_clicks": click_rows.get("inquiry_click", 0),
    }

    campaigns = [{
        "name": str(r["name"]),
        "channel": str(r["channel"]),
        "visitors": int(r["visitors"] or 0),
        "sessions": int(r["sessions"] or 0),
    } for r in conn.execute(
        """SELECT TRIM(utm_campaign) AS name, source_channel AS channel,
                  COUNT(DISTINCT visitor_id) AS visitors, COUNT(*) AS sessions
             FROM visitor_sessions
            WHERE date_kst BETWEEN ? AND ? AND TRIM(COALESCE(utm_campaign, '')) <> ''
            GROUP BY TRIM(utm_campaign), source_channel
            ORDER BY visitors DESC, sessions DESC LIMIT 8""",
        (start_day, today_s)).fetchall()]

    referrers = [{
        "name": str(r["host"]),
        "channel": str(r["channel"]),
        "visitors": int(r["visitors"] or 0),
        "sessions": int(r["sessions"] or 0),
    } for r in conn.execute(
        """SELECT referrer_host AS host, source_channel AS channel,
                  COUNT(DISTINCT visitor_id) AS visitors, COUNT(*) AS sessions
             FROM visitor_sessions
            WHERE date_kst BETWEEN ? AND ? AND TRIM(COALESCE(referrer_host, '')) <> ''
            GROUP BY referrer_host, source_channel
            ORDER BY visitors DESC, sessions DESC LIMIT 8""",
        (start_day, today_s)).fetchall()]

    stage_counts = {str(r[0]): int(r[1]) for r in conn.execute(
        """SELECT stage, COUNT(DISTINCT session_id) FROM visitor_events
            WHERE date_kst BETWEEN ? AND ? GROUP BY stage""",
        (start_day, today_s)).fetchall()}
    total_sessions = int(conn.execute(
        "SELECT COUNT(*) FROM visitor_sessions WHERE date_kst BETWEEN ? AND ?",
        (start_day, today_s)).fetchone()[0] or 0)

    # 세션이 실제로 닿은 '가장 깊은 계단' — 상위 단계에 닿았으면 그 아래 계단도 지나온 것으로 본다.
    max_rank_rows = conn.execute(
        """SELECT max_stage AS rank, COUNT(*) AS n FROM visitor_sessions
            WHERE date_kst BETWEEN ? AND ? GROUP BY max_stage""",
        (start_day, today_s)).fetchall()

    def _reached_at_least(rank: int) -> int:
        """그 계단 이상에 닿은 세션 수(누적).

        세션이 스크롤 없이 카드를 눌러 상세로 바로 가도 '피드 탐색'이 0으로 찍혀
        이탈률이 -100%로 뒤집히는 착시를 없앤다.
        """
        return sum(int(r["n"] or 0) for r in max_rank_rows if int(r["rank"] or 0) >= rank)

    funnel = []
    previous = None
    top = total_sessions
    for key in STAGE_ORDER:
        rank = STAGE_RANK[key]
        reached = _reached_at_least(rank)
        exact = stage_counts.get(key, 0)
        drop = 0 if previous is None else max(0, previous - reached)
        funnel.append({
            "stage": key,
            "rank": rank,
            "label": STAGE_LABELS[key],
            "reached": reached,
            "exact": exact,
            "cumulative": True,
            "drop": drop,
            "drop_pct": _pct(drop, previous) if previous else 0.0,
            "of_landing_pct": _pct(reached, top),
        })
        previous = reached

    def _sessions_with(stages: tuple[str, ...]) -> int:
        """그 행동 중 하나라도 한 세션 수(세부 단계 집계)."""
        marks = ",".join("?" for _ in stages)
        found = conn.execute(
            f"""SELECT COUNT(DISTINCT session_id) FROM visitor_events
                 WHERE date_kst BETWEEN ? AND ? AND stage IN ({marks})""",
            (start_day, today_s, *stages)).fetchone()
        return int(found[0] or 0)

    # 가입 화면 안에서 어디서 빠지는지 — 뒤 단계에 닿은 세션은 앞 단계도 지나온 것으로 센다.
    signup_steps = []
    signup_done = _sessions_with(("signup_complete",))
    signup_otp = _sessions_with(("signup_otp_sent", "signup_complete"))
    signup_phone = _sessions_with(("signup_phone_start", "signup_otp_sent", "signup_complete"))
    signup_view = max(_reached_at_least(STAGE_RANK["signup_view"]), signup_phone)
    previous = None
    for key, label, reached in (
        ("signup_view", "가입 화면 도달", signup_view),
        ("signup_phone_start", MICRO_STAGE_LABELS["signup_phone_start"], signup_phone),
        ("signup_otp_sent", MICRO_STAGE_LABELS["signup_otp_sent"], signup_otp),
        ("signup_complete", STAGE_LABELS["signup_complete"], signup_done),
    ):
        drop = 0 if previous is None else max(0, previous - reached)
        signup_steps.append({
            "stage": key,
            "label": label,
            "reached": reached,
            "drop": drop,
            "drop_pct": _pct(drop, previous) if previous else 0.0,
            "of_view_pct": _pct(reached, signup_view),
        })
        previous = reached

    gate_hits = _sessions_with(("s_gate_hit",))
    gate_to_signup = int(conn.execute(
        """SELECT COUNT(DISTINCT e.session_id) FROM visitor_events e
             WHERE e.date_kst BETWEEN ? AND ? AND e.stage = 's_gate_hit'
               AND EXISTS (SELECT 1 FROM visitor_events v
                            WHERE v.session_id = e.session_id AND v.stage = 'signup_view')""",
        (start_day, today_s)).fetchone()[0] or 0)
    gate = {"hits": gate_hits, "to_signup": gate_to_signup,
            "to_signup_pct": _pct(gate_to_signup, gate_hits)}

    tagged_sessions = int(conn.execute(
        """SELECT COUNT(*) FROM visitor_sessions WHERE date_kst BETWEEN ? AND ?
              AND TRIM(COALESCE(utm_source, '')) <> ''""",
        (start_day, today_s)).fetchone()[0] or 0)
    direct_sessions = int(conn.execute(
        """SELECT COUNT(*) FROM visitor_sessions WHERE date_kst BETWEEN ? AND ?
              AND source_channel = '직접 접속'""",
        (start_day, today_s)).fetchone()[0] or 0)
    utm = {"tagged_sessions": tagged_sessions, "direct_sessions": direct_sessions,
           "total_sessions": total_sessions,
           "tagged_pct": _pct(tagged_sessions, total_sessions),
           "direct_pct": _pct(direct_sessions, total_sessions)}

    dwell_rows = sorted(int(r[0] or 0) for r in conn.execute(
        """SELECT dwell_ms FROM visitor_sessions WHERE date_kst BETWEEN ? AND ?
              AND dwell_ms > 0""", (start_day, today_s)).fetchall())
    dwell = {
        "sessions": len(dwell_rows),
        "avg_sec": round(sum(dwell_rows) / len(dwell_rows) / 1000, 1) if dwell_rows else 0.0,
        "median_sec": round(dwell_rows[len(dwell_rows) // 2] / 1000, 1) if dwell_rows else 0.0,
    }

    diagnostics = build_diagnostics(funnel=funnel, signup_steps=signup_steps, gate=gate,
                                    utm=utm, total_sessions=total_sessions, sources=sources)

    journeys = []
    for row in conn.execute(
            "SELECT * FROM visitor_sessions ORDER BY last_seen_at DESC LIMIT ?",
            (max(1, int(journey_limit)),)).fetchall():
        try:
            trail = json.loads(row["journey_json"] or "[]")
        except Exception:  # noqa: BLE001
            trail = []
        if not isinstance(trail, list):
            trail = []
        for step in trail:
            if isinstance(step, dict) and step.get("title"):
                step["title"] = decode_entities(str(step["title"]))
        vid = str(row["visitor_id"] or "")
        total_dwell = int(row["dwell_ms"] or 0)
        journeys.append({
            "session_id": str(row["session_id"]),
            "visitor_id": vid,
            "visitor_tag": f"익명 · {vid[:4].upper()}" if vid else "익명",
            "device_type": str(row["device_type"] or "데스크톱"),
            "source_channel": str(row["source_channel"] or "직접 접속"),
            "referrer_url": row["referrer_url"],
            "referrer_host": row["referrer_host"],
            "utm_source": row["utm_source"],
            "utm_medium": row["utm_medium"],
            "utm_campaign": row["utm_campaign"],
            "utm_tagged": bool(str(row["utm_source"] or "").strip()),
            "landing_path": row["landing_path"],
            "max_stage": int(row["max_stage"] or 1),
            "max_stage_key": str(row["max_stage_key"] or "landing"),
            "max_stage_label": str(row["max_stage_label"] or STAGE_LABELS["landing"]),
            "last_path": row["last_path"],
            "last_detail_title": decode_entities(str(row["last_detail_title"] or "")) or None,
            "pageviews": int(row["pageviews"] or 0),
            "dwell_ms": total_dwell,
            "dwell_sec": round(total_dwell / 1000, 1) if total_dwell else 0.0,
            "is_member": bool(row["is_member"]),
            "started_at": row["started_at"],
            "last_seen_at": row["last_seen_at"],
            "journey": trail[-12:],
        })

    return {
        "days": days,
        "range": {"start": start_day, "end": today_s},
        "generated_at": config.iso_kst(),
        "summary": summary,
        "cta_funnel": cta_funnel(conn, start_day, today_s),
        "daily": daily,
        "sources": sources,
        "revisit": revisit,
        "interest": interest,
        "campaigns": campaigns,
        "referrers": referrers,
        "funnel": funnel,
        "signup_steps": signup_steps,
        "bottlenecks": signup_steps,   # 같은 목록의 별칭(가입 화면 안 이탈 지점 순서)
        "gate": gate,
        "utm": utm,
        "dwell": dwell,
        "diagnostics": diagnostics,
        "journeys": journeys,
        "stages": [{"stage": k, "rank": STAGE_RANK[k], "label": STAGE_LABELS[k]} for k in STAGE_ORDER],
        "channels": list(SOURCE_CHANNELS),
        "total_sessions": total_sessions,
    }


# ------------------------------------------------------------ 웹 푸시 구독
def _push_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    item = dict(row)
    item["active"] = bool(int(item.get("active") or 0))
    return item


def save_push_subscription(
    conn: sqlite3.Connection,
    endpoint: str,
    p256dh: str,
    auth: str,
    user_phone: str | None = None,
    user_agent: str | None = None,
    when: str | None = None,
) -> dict[str, Any]:
    """웹 푸시 구독을 저장한다 — 같은 endpoint 는 키·번호만 갱신하고 다시 활성화한다."""
    endpoint = str(endpoint or "").strip()
    p256dh = str(p256dh or "").strip()
    auth = str(auth or "").strip()
    if not endpoint or not p256dh or not auth:
        raise ValueError("구독 정보(endpoint·p256dh·auth)가 필요합니다.")
    phone = str(user_phone or "").strip() or None
    ua = str(user_agent or "").strip()[:200] or None
    conn.execute(
        """INSERT INTO push_subscriptions
               (endpoint, p256dh, auth, user_phone, user_agent, active, created_at)
           VALUES (?, ?, ?, ?, ?, 1, ?)
           ON CONFLICT(endpoint) DO UPDATE SET
               p256dh      = excluded.p256dh,
               auth        = excluded.auth,
               user_phone  = COALESCE(NULLIF(excluded.user_phone, ''), push_subscriptions.user_phone),
               user_agent  = COALESCE(excluded.user_agent, push_subscriptions.user_agent),
               active      = 1""",
        (endpoint, p256dh, auth, phone, ua, when or config.iso_kst()),
    )
    conn.commit()
    saved = get_push_subscription(conn, endpoint)
    if saved is None:  # pragma: no cover — 방금 넣었으므로 정상적으로는 나오지 않는다
        raise ValueError("구독을 저장하지 못했습니다.")
    return saved


def get_push_subscription(conn: sqlite3.Connection, endpoint: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM push_subscriptions WHERE endpoint = ?", (str(endpoint or "").strip(),)
    ).fetchone()
    return _push_row(row)


def list_push_subscriptions(conn: sqlite3.Connection, active_only: bool = True,
                            phone: str | None = None) -> list[dict[str, Any]]:
    """구독 목록 — 최근에 켠 기기부터. phone 을 주면 그 회원의 구독만."""
    clauses: list[str] = []
    params: list[Any] = []
    if active_only:
        clauses.append("active = 1")
    if phone:
        clauses.append("user_phone = ?")
        params.append(str(phone).strip())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM push_subscriptions {where} ORDER BY id DESC", params
    ).fetchall()
    return [_push_row(r) for r in rows if r is not None]  # type: ignore[misc]


def deactivate_push_subscription(conn: sqlite3.Connection, endpoint: str) -> int:
    """만료된 구독을 active=0 으로 내린다(기록은 남긴다). 바뀐 행 수를 돌려준다."""
    cur = conn.execute(
        "UPDATE push_subscriptions SET active = 0 WHERE endpoint = ? AND active = 1",
        (str(endpoint or "").strip(),),
    )
    conn.commit()
    return int(cur.rowcount or 0)


def delete_push_subscription(conn: sqlite3.Connection, endpoint: str) -> bool:
    cur = conn.execute(
        "DELETE FROM push_subscriptions WHERE endpoint = ?", (str(endpoint or "").strip(),)
    )
    conn.commit()
    return bool(cur.rowcount)


def mark_push_sent(conn: sqlite3.Connection, endpoint: str, when: str | None = None) -> None:
    conn.execute(
        "UPDATE push_subscriptions SET last_sent_at = ? WHERE endpoint = ?",
        (when or config.iso_kst(), str(endpoint or "").strip()),
    )
    conn.commit()


def count_push_subscriptions(conn: sqlite3.Connection, active_only: bool = False) -> int:
    sql = "SELECT COUNT(*) FROM push_subscriptions" + (" WHERE active = 1" if active_only else "")
    return int(conn.execute(sql).fetchone()[0])


# ------------------------------------------------------------ 운영자 기기 푸시 구독 (v77)
PUSH_ENDPOINT_MAX = 1000


def _admin_push_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    item = dict(row)
    item["active"] = bool(int(item.get("active") or 0))
    return item


def save_admin_push_subscription(
    conn: sqlite3.Connection,
    endpoint: str,
    p256dh: str,
    auth: str,
    label: str | None = None,
    user_agent: str | None = None,
    when: str | None = None,
) -> dict[str, Any]:
    """운영자 기기 구독 저장 — 같은 endpoint 는 키만 갱신하고 다시 활성화한다."""
    endpoint = str(endpoint or "").strip()
    p256dh = str(p256dh or "").strip()
    auth = str(auth or "").strip()
    if not endpoint or not p256dh or not auth:
        raise ValueError("구독 정보(endpoint·p256dh·auth)가 필요합니다.")
    if len(endpoint) > PUSH_ENDPOINT_MAX:
        raise ValueError("구독 주소가 너무 깁니다.")
    conn.execute(
        """INSERT INTO admin_push_subscriptions
               (endpoint, p256dh, auth, label, user_agent, active, created_at)
           VALUES (?, ?, ?, ?, ?, 1, ?)
           ON CONFLICT(endpoint) DO UPDATE SET
               p256dh     = excluded.p256dh,
               auth       = excluded.auth,
               label      = COALESCE(excluded.label, admin_push_subscriptions.label),
               user_agent = COALESCE(excluded.user_agent, admin_push_subscriptions.user_agent),
               active     = 1""",
        (endpoint, p256dh, auth,
         (str(label or "").strip()[:60] or None),
         (str(user_agent or "").strip()[:200] or None),
         when or config.iso_kst()),
    )
    conn.commit()
    saved = get_admin_push_subscription(conn, endpoint)
    if saved is None:  # pragma: no cover — 방금 넣었으므로 정상적으로는 나오지 않는다
        raise ValueError("구독을 저장하지 못했습니다.")
    return saved


def get_admin_push_subscription(conn: sqlite3.Connection,
                                endpoint: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM admin_push_subscriptions WHERE endpoint = ?", (str(endpoint or "").strip(),)
    ).fetchone()
    return _admin_push_row(row)


def list_admin_push_subscriptions(conn: sqlite3.Connection,
                                  active_only: bool = True) -> list[dict[str, Any]]:
    sql = "SELECT * FROM admin_push_subscriptions"
    if active_only:
        sql += " WHERE active = 1"
    sql += " ORDER BY id DESC"
    return [_admin_push_row(r) for r in conn.execute(sql).fetchall() if r is not None]  # type: ignore[misc]


def count_admin_push_subscriptions(conn: sqlite3.Connection, active_only: bool = True) -> int:
    sql = "SELECT COUNT(*) FROM admin_push_subscriptions" + (" WHERE active = 1" if active_only else "")
    return int(conn.execute(sql).fetchone()[0])


def deactivate_admin_push_subscription(conn: sqlite3.Connection, endpoint: str) -> int:
    cur = conn.execute(
        "UPDATE admin_push_subscriptions SET active = 0 WHERE endpoint = ? AND active = 1",
        (str(endpoint or "").strip(),),
    )
    conn.commit()
    return int(cur.rowcount or 0)


def mark_admin_push_sent(conn: sqlite3.Connection, endpoint: str, when: str | None = None) -> None:
    conn.execute(
        "UPDATE admin_push_subscriptions SET last_sent_at = ? WHERE endpoint = ?",
        (when or config.iso_kst(), str(endpoint or "").strip()),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# 리드 · 문의 (PR #36)
# 가입하지 않은 사람이 남기는 신호를 버리지 않고 DB 에 남긴다.
# - pro_waitlist: Pro 대기 신청 (번호를 남긴 사람만)
# - inquiry: 1:1 문의 · 국내주식 종목 요청 등 (번호·텔레그램·이메일 중 하나)
# ---------------------------------------------------------------------------
LEAD_KINDS = ("pro_waitlist", "inquiry", "ebook_request")
LEAD_STATUSES = ("waiting", "sent", "replied", "done")
LEAD_LABELS = {"pro_waitlist": "Pro 대기 신청", "inquiry": "1:1 문의", "ebook_request": "전자책 요청"}
LEAD_STATUS_LABELS = {"waiting": "대기", "sent": "발송완료", "replied": "답변함", "done": "완료"}
LEAD_PHONE_MAX = 20
LEAD_TEXT_MAX = 120
LEAD_NOTE_MAX = 300


def _lead_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    out["kind_label"] = LEAD_LABELS.get(str(out.get("kind") or ""), str(out.get("kind") or ""))
    return out


def add_lead(
    conn: sqlite3.Connection,
    *,
    kind: str,
    phone: str | None = None,
    contact: str | None = None,
    interest: str | None = None,
    source_post_id: int | None = None,
    source_title: str | None = None,
    utm_source: str | None = None,
    cta_id: str | None = None,
    note: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """리드 1건 저장. 알 수 없는 kind 는 ValueError."""
    kind_key = str(kind or "").strip()
    if kind_key not in LEAD_KINDS:
        raise ValueError(f"kind 는 {', '.join(LEAD_KINDS)} 중 하나여야 합니다.")

    def clean(value: Any, limit: int) -> str | None:
        text = _clean_text(value, limit)
        return text or None

    try:
        post_id = int(source_post_id) if source_post_id not in (None, "", 0) else None
    except (TypeError, ValueError):
        post_id = None
    cur = conn.execute(
        "INSERT INTO leads (kind, phone, contact, interest, source_post_id, source_title,"
        " utm_source, cta_id, status, note, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'waiting', ?, ?)",
        (
            kind_key,
            clean(phone, LEAD_PHONE_MAX),
            clean(contact, LEAD_TEXT_MAX),
            clean(interest, LEAD_TEXT_MAX),
            post_id,
            clean(source_title, 200),
            clean(utm_source, 60),
            clean(cta_id, 60),
            clean(note, LEAD_NOTE_MAX),
            created_at or config.iso_kst(),
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM leads WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _lead_row(row) or {}


def find_waiting_lead(conn: sqlite3.Connection, *, kind: str, phone: str | None) -> dict[str, Any] | None:
    """같은 번호의 '대기' 리드 1건 — 전자책 요청을 여러 번 눌러도 새 행을 쌓지 않는다.

    운영자가 '발송완료'로 바꾸면 대기 행이 사라지므로, 그 뒤의 새 요청은 새 리드로 접수된다.
    """
    if not phone:
        return None
    row = conn.execute(
        "SELECT * FROM leads WHERE kind = ? AND phone = ? AND status = 'waiting'"
        " ORDER BY id DESC LIMIT 1",
        (str(kind or "").strip(), str(phone or "").strip()),
    ).fetchone()
    return _lead_row(row)


def get_lead(conn: sqlite3.Connection, lead_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM leads WHERE id = ?", (int(lead_id),)).fetchone()
    return _lead_row(row)


def list_leads(conn: sqlite3.Connection, kind: str | None = None, limit: int = 100,
               status: str | None = None, q: str | None = None) -> list[dict[str, Any]]:
    """어드민 '문의 · Pro 리드' 목록 — 종류·상태·검색어로 거른다."""
    sql = "SELECT * FROM leads WHERE 1=1"
    params: list[Any] = []
    if kind in LEAD_KINDS:
        sql += " AND kind = ?"
        params.append(kind)
    if status in LEAD_STATUSES:
        sql += " AND status = ?"
        params.append(status)
    if q:
        like = f"%{q}%"
        sql += (" AND (COALESCE(phone,'') LIKE ? OR COALESCE(contact,'') LIKE ?"
                " OR COALESCE(interest,'') LIKE ? OR COALESCE(source_title,'') LIKE ?)")
        params.extend([like, like, like, like])
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(int(limit), 500)))
    rows = conn.execute(sql, params).fetchall()
    return [_lead_row(r) or {} for r in rows]


def count_leads(conn: sqlite3.Connection, kind: str | None = None, since_day: str | None = None) -> int:
    sql = "SELECT COUNT(*) FROM leads WHERE 1=1"
    params: list[Any] = []
    if kind in LEAD_KINDS:
        sql += " AND kind = ?"
        params.append(kind)
    if since_day:
        sql += " AND substr(created_at, 1, 10) = ?"
        params.append(str(since_day)[:10])
    return int(conn.execute(sql, params).fetchone()[0])


# ---------------------------------------------------------------- 운영 문구 설정 (PR #37)
# 히어로 카피·오늘의 한 장 — 코드를 고치지 않고 /admin/ 에서 바꾸는 값.
SITE_SETTING_KEYS = (
    "hero_main", "hero_sub",
    "today_enabled", "today_title", "today_conclusion",
    "today_source", "today_verified_at", "today_assets", "today_updated_at",
    # v76 — 광고 전환 추적: 메타 픽셀 ID(숫자). 비우면 픽셀을 넣지 않는다.
    "meta_pixel_id",
    # v78 — 신규 가입 알림 텔레그램 연결(@kylesungplan_bot): 봇 토큰·chat id.
    #   여기 저장하면 .env 를 고치거나 다시 빌드하지 않아도 바로 동작한다(비우면 해제).
    "admin_alert_telegram_bot_token", "admin_alert_telegram_chat_id",
)
# 줄바꿈을 살려 저장하는 키 — 히어로 제목은 줄마다 첫 화면에서 한 줄로 떨어진다(PR #69).
MULTILINE_SETTING_KEYS = ("hero_main",)


def get_settings(conn: sqlite3.Connection) -> dict[str, str]:
    """저장된 운영 문구. 없는 키는 결과에 없으므로 화면은 기본값을 쓴다."""
    out: dict[str, str] = {}
    for row in conn.execute("SELECT key, value FROM site_settings").fetchall():
        out[str(row["key"])] = str(row["value"] or "")
    return out


def set_settings(conn: sqlite3.Connection, values: dict[str, Any],
                 updated_by: str | None = None) -> dict[str, str]:
    """운영 문구를 키 단위로 저장한다(빈 문자열은 '기본값으로 되돌리기')."""
    now = config.iso_kst()
    for key, value in values.items():
        if key not in SITE_SETTING_KEYS:
            continue
        text = (_clean_lines if key in MULTILINE_SETTING_KEYS else _clean_text)(value, 1200)
        if not text:
            conn.execute("DELETE FROM site_settings WHERE key = ?", (key,))
            continue
        conn.execute(
            """INSERT INTO site_settings (key, value, updated_at, updated_by)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET
                   value = excluded.value,
                   updated_at = excluded.updated_at,
                   updated_by = excluded.updated_by""",
            (key, text, now, updated_by),
        )
    conn.commit()
    return get_settings(conn)


def update_lead(conn: sqlite3.Connection, lead_id: int, *, status: str | None = None,
                note: str | None = None) -> dict[str, Any] | None:
    """리드의 상태·운영자 메모를 바꾼다. 없는 리드는 None."""
    row = conn.execute("SELECT * FROM leads WHERE id = ?", (int(lead_id),)).fetchone()
    if not row:
        return None
    sets: list[str] = []
    params: list[Any] = []
    if status is not None:
        if status not in LEAD_STATUSES:
            raise ValueError(f"status 는 {', '.join(LEAD_STATUSES)} 중 하나여야 합니다.")
        sets.append("status = ?")
        params.append(status)
    if note is not None:
        sets.append("note = ?")
        params.append(_clean_text(note, LEAD_NOTE_MAX) or None)
    if sets:
        params.append(int(lead_id))
        conn.execute(f"UPDATE leads SET {', '.join(sets)} WHERE id = ?", params)
        conn.commit()
    return get_lead(conn, lead_id)


def lead_counts(conn: sqlite3.Connection) -> dict[str, Any]:
    """리드 현황 — 종류별·상태별 건수(어드민 탭 상단)."""
    by_kind: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for row in conn.execute("SELECT kind, status, COUNT(*) AS n FROM leads GROUP BY kind, status").fetchall():
        by_kind[str(row["kind"])] = by_kind.get(str(row["kind"]), 0) + int(row["n"] or 0)
        by_status[str(row["status"])] = by_status.get(str(row["status"]), 0) + int(row["n"] or 0)
    return {"total": sum(by_kind.values()), "by_kind": by_kind, "by_status": by_status}


# ---------------------------------------------------------------- P2-B(PR #44)
# 단방향 텔레그램 봇 연결 · 발송 로그 · 오늘 확인 3가지 · 발표 후 복기 스냅샷

TELEGRAM_LINK_TTL_MINUTES = 30
BRIEFING_CHECK_ITEMS = ("schedule", "filings", "indicators")


def create_telegram_link(conn: sqlite3.Connection, user_id: int, token: str,
                         ttl_minutes: int = TELEGRAM_LINK_TTL_MINUTES,
                         now: datetime | None = None) -> dict[str, Any]:
    """회원 1명의 1회용 연결 토큰을 만든다. 같은 회원의 이전 토큰은 지운다(링크 하나만 살아 있게)."""
    now = now or config.now_kst()
    expires = now + timedelta(minutes=max(5, int(ttl_minutes)))
    conn.execute("DELETE FROM telegram_links WHERE user_id = ? AND used_at IS NULL", (int(user_id),))
    conn.execute(
        "INSERT INTO telegram_links (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (str(token), int(user_id), config.iso_kst(now), config.iso_kst(expires)),
    )
    conn.commit()
    return {"token": str(token), "expires_at": config.iso_kst(expires)}


def get_telegram_link(conn: sqlite3.Connection, token: str,
                      now: datetime | None = None) -> dict[str, Any] | None:
    """토큰 1건 — 만료·사용 여부를 함께 돌려준다(판정은 호출한 쪽이 한다)."""
    row = conn.execute("SELECT * FROM telegram_links WHERE token = ?", (str(token or ""),)).fetchone()
    if not row:
        return None
    now = now or config.now_kst()
    item = dict(row)
    item["expired"] = str(item.get("expires_at") or "") < config.iso_kst(now)
    item["used"] = bool(item.get("used_at"))
    return item


def mark_telegram_link_used(conn: sqlite3.Connection, token: str,
                            now: datetime | None = None) -> None:
    conn.execute(
        "UPDATE telegram_links SET used_at = ? WHERE token = ?",
        (config.iso_kst(now), str(token)),
    )
    conn.commit()


def set_telegram_chat(conn: sqlite3.Connection, user_id: int, chat_id: str) -> dict[str, Any] | None:
    """회원의 텔레그램 chat_id 를 연결한다. 같은 chat_id 는 한 회원에게만 붙는다."""
    chat = str(chat_id or "").strip()
    if not chat:
        return None
    conn.execute("UPDATE users SET telegram_chat_id = NULL WHERE telegram_chat_id = ? AND id <> ?",
                 (chat, int(user_id)))
    conn.execute("UPDATE users SET telegram_chat_id = ? WHERE id = ?", (chat, int(user_id)))
    conn.commit()
    return get_user_by_id(conn, int(user_id))


def get_telegram_chat(conn: sqlite3.Connection, user_id: int) -> str | None:
    row = conn.execute("SELECT telegram_chat_id FROM users WHERE id = ?", (int(user_id),)).fetchone()
    chat = str((row["telegram_chat_id"] if row else "") or "").strip()
    return chat or None


def clear_telegram_chat(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("UPDATE users SET telegram_chat_id = NULL WHERE id = ?", (int(user_id),))
    conn.commit()


def telegram_linked_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM users WHERE telegram_chat_id IS NOT NULL AND TRIM(telegram_chat_id) <> ''"
    ).fetchone()
    return int(row["n"] or 0) if row else 0


# ---------------------------------------------------------------- 발송 로그
ALERT_DELIVERY_STATUSES = ("sent", "test_mode", "failed", "quiet_hours",
                           "digest_queued", "digest_sent", "opt_out", "missed")


def log_delivery(conn: sqlite3.Connection, *, channel: str, kind: str, status: str,
                 phone: str | None = None, user_id: int | None = None,
                 reference: str | None = None, detail: str | None = None,
                 delivered_at: str | None = None,
                 when: datetime | None = None) -> int:
    """문자·푸시·텔레그램으로 나간(또는 보류된) 알림 1건을 alert_deliveries 에 남긴다."""
    cur = conn.execute(
        """INSERT INTO alert_deliveries
               (user_id, phone, channel, kind, reference, status, detail, created_at, delivered_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (int(user_id) if user_id is not None else None, (phone or None),
         str(channel), str(kind), reference, str(status), (detail or "")[:400],
         config.iso_kst(when), delivered_at),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def queue_digest_delivery(conn: sqlite3.Connection, *, phone: str, channel: str, kind: str,
                          reference: str | None = None, detail: str | None = None,
                          user_id: int | None = None,
                          when: datetime | None = None) -> int:
    """daily_digest 회원에게 보낼 알림을 아침 묶음으로 쌓아 둔다(버리지 않는다)."""
    return log_delivery(conn, channel=channel, kind=kind, status="digest_queued",
                        phone=phone, user_id=user_id, reference=reference,
                        detail=detail, when=when)


def queued_digest_groups(conn: sqlite3.Connection, since_iso: str) -> list[dict[str, Any]]:
    """아직 보내지 않은 아침 묶음 — 번호별로 묶고 최근 24시간 것만(오래된 것은 한 번만 보내고 정리)."""
    rows = conn.execute(
        "SELECT * FROM alert_deliveries WHERE status = 'digest_queued' AND created_at >= ?"
        " ORDER BY id", (since_iso,)
    ).fetchall()
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        phone = str(row["phone"] or "")
        if not phone:
            continue
        group = groups.setdefault(phone, {"phone": phone, "ids": [], "items": [], "user_id": row["user_id"]})
        group["ids"].append(int(row["id"]))
        group["items"].append({
            "id": int(row["id"]), "channel": row["channel"], "kind": row["kind"],
            "reference": row["reference"], "detail": row["detail"],
            "created_at": row["created_at"],
        })
    return list(groups.values())


def mark_digest_sent(conn: sqlite3.Connection, ids: list[int], status: str = "digest_sent",
                     delivered_at: str | None = None) -> int:
    """아침 묶음 행의 상태를 바꾼다 — 실제로 나간(digest_sent) 때만 발송 시각을 채운다."""
    if not ids:
        return 0
    placeholders = ",".join("?" for _ in ids)
    stamp = delivered_at if status == "digest_sent" else None
    cur = conn.execute(
        f"UPDATE alert_deliveries SET status = ?, delivered_at = ? WHERE id IN ({placeholders})",
        [status, stamp, *[int(i) for i in ids]],
    )
    conn.commit()
    return int(cur.rowcount or 0)


def delivery_ops(conn: sqlite3.Connection, hours: int = 24, limit: int = 20) -> dict[str, Any]:
    """어드민 '알림 발송 운영' — 최근 구간의 채널·상태별 건수와 최근 발송 이력."""
    since = config.iso_kst(config.now_kst() - timedelta(hours=max(1, int(hours))))
    by_status: dict[str, int] = {}
    by_channel: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for row in conn.execute(
        "SELECT channel, kind, status, COUNT(*) AS n FROM alert_deliveries"
        " WHERE created_at >= ? GROUP BY channel, kind, status", (since,)
    ).fetchall():
        n = int(row["n"] or 0)
        by_status[str(row["status"])] = by_status.get(str(row["status"]), 0) + n
        by_channel[str(row["channel"])] = by_channel.get(str(row["channel"]), 0) + n
        by_kind[str(row["kind"])] = by_kind.get(str(row["kind"]), 0) + n
    recent = [dict(r) for r in conn.execute(
        "SELECT * FROM alert_deliveries ORDER BY id DESC LIMIT ?", (max(1, int(limit)),)
    ).fetchall()]
    # PR #70: 운영자 알림 발송 운영 화면은 받는 번호를 전체로 보여 준다(발송 문제 확인·재연락용).
    #   이 함수는 /api/admin/alerts-ops(운영자 세션 전용)에서만 쓰인다.
    modes = {m: 0 for m in DELIVERY_MODES}
    for row in conn.execute("SELECT delivery_mode, COUNT(*) AS n FROM users GROUP BY delivery_mode").fetchall():
        modes[normalize_delivery_mode(row["delivery_mode"])] = int(row["n"] or 0)
    queued = conn.execute(
        "SELECT COUNT(*) AS n FROM alert_deliveries WHERE status = 'digest_queued'"
    ).fetchone()
    return {
        "ok": True, "window_hours": int(hours), "generated_at": config.iso_kst(),
        "by_status": by_status, "by_channel": by_channel, "by_kind": by_kind,
        "recent": recent,
        "members_by_mode": modes,
        "member_modes": {k: DELIVERY_MODE_LABELS[k] for k in DELIVERY_MODES},
        "digest_queued": int(queued["n"] or 0) if queued else 0,
        "telegram_linked": telegram_linked_count(conn),
        "digest_hour": DELIVERY_DIGEST_HOUR,
    }


# ---------------------------------------------------------------- 오늘 확인 3가지

def briefing_checks(conn: sqlite3.Connection, user_id: int, day: str) -> dict[str, bool]:
    rows = conn.execute(
        "SELECT item FROM briefing_checks WHERE user_id = ? AND date_kst = ?", (int(user_id), str(day))
    ).fetchall()
    done = {str(r["item"]) for r in rows}
    return {item: (item in done) for item in BRIEFING_CHECK_ITEMS}


def set_briefing_check(conn: sqlite3.Connection, user_id: int, day: str, item: str,
                       checked: bool = True, now: datetime | None = None) -> dict[str, Any]:
    """한 칸을 체크/해제한다. 항목 이름이 맞지 않으면 ValueError."""
    if item not in BRIEFING_CHECK_ITEMS:
        raise ValueError(f"item 은 {', '.join(BRIEFING_CHECK_ITEMS)} 중 하나여야 합니다.")
    if checked:
        conn.execute(
            "INSERT OR REPLACE INTO briefing_checks (user_id, date_kst, item, checked_at) VALUES (?, ?, ?, ?)",
            (int(user_id), str(day), str(item), config.iso_kst(now)),
        )
    else:
        conn.execute(
            "DELETE FROM briefing_checks WHERE user_id = ? AND date_kst = ? AND item = ?",
            (int(user_id), str(day), str(item)),
        )
    conn.commit()
    return briefing_checks(conn, int(user_id), str(day))


def set_briefing_subscription(conn: sqlite3.Connection, user_id: int, subscribed: bool) -> dict[str, Any]:
    conn.execute("UPDATE users SET briefing_subscribed = ? WHERE id = ?",
                 (1 if subscribed else 0, int(user_id)))
    conn.commit()
    return get_user_by_id(conn, int(user_id)) or {}


def briefing_subscribers(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """아침 브리핑을 받기로 한 회원 중 텔레그램이 연결된 사람 — 하루 한 번 보낼 대상."""
    rows = conn.execute(
        "SELECT id, phone, telegram_chat_id, delivery_mode FROM users"
        " WHERE briefing_subscribed = 1 AND telegram_chat_id IS NOT NULL"
        "   AND TRIM(telegram_chat_id) <> '' AND status = 'active'"
        " ORDER BY id"
    ).fetchall()
    return [dict(r) for r in rows]


def briefing_streak(conn: sqlite3.Connection, user_id: int,
                    day: str | None = None) -> int:
    """오늘(또는 어제)부터 거슬러 올라가며 하루라도 체크한 날이 며칠 이어졌는지.

    오늘 아직 체크하지 않았어도 어제까지의 연속 일수는 유지된다(하루가 시작됐다고 끊지 않는다).
    """
    today = datetime.strptime(day or config.iso_kst()[:10], "%Y-%m-%d").date()
    rows = conn.execute(
        "SELECT DISTINCT date_kst FROM briefing_checks WHERE user_id = ? ORDER BY date_kst DESC LIMIT 400",
        (int(user_id),),
    ).fetchall()
    days = {str(r["date_kst"]) for r in rows}
    if not days:
        return 0
    cursor = today if today.isoformat() in days else today - timedelta(days=1)
    streak = 0
    while cursor.isoformat() in days:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


# ---------------------------------------------------------------- 발표 후 복기 스냅샷
RECAP_OFFSETS = (10, 60, 1440)


def upsert_recap_snapshot(conn: sqlite3.Connection, event_id: str, offset_minutes: int, *,
                          captured_at: str, btc_usd: float | None = None,
                          eth_usd: float | None = None, usdkrw: float | None = None,
                          kimp_pct: float | None = None, source: str | None = None,
                          status: str = "recorded", note: str | None = None) -> dict[str, Any]:
    conn.execute(
        """INSERT INTO recap_snapshots
               (event_id, offset_minutes, captured_at, btc_usd, eth_usd, usdkrw, kimp_pct,
                source, status, note)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(event_id, offset_minutes) DO UPDATE SET
                   captured_at = excluded.captured_at, btc_usd = excluded.btc_usd,
                   eth_usd = excluded.eth_usd, usdkrw = excluded.usdkrw,
                   kimp_pct = excluded.kimp_pct, source = excluded.source,
                   status = excluded.status, note = excluded.note""",
        (str(event_id), int(offset_minutes), str(captured_at), btc_usd, eth_usd, usdkrw,
         kimp_pct, source, status, note),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM recap_snapshots WHERE event_id = ? AND offset_minutes = ?",
        (str(event_id), int(offset_minutes)),
    ).fetchone()
    return dict(row) if row else {}


def list_recap_snapshots(conn: sqlite3.Connection,
                         event_ids: list[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    if event_ids is None:
        rows = conn.execute(
            "SELECT * FROM recap_snapshots ORDER BY event_id, offset_minutes"
        ).fetchall()
    elif not event_ids:
        return {}
    else:
        placeholders = ",".join("?" for _ in event_ids)
        rows = conn.execute(
            f"SELECT * FROM recap_snapshots WHERE event_id IN ({placeholders})"
            " ORDER BY event_id, offset_minutes", list(event_ids)
        ).fetchall()
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(str(row["event_id"]), []).append(dict(row))
    return out


def recap_recorded_offsets(conn: sqlite3.Connection, event_id: str) -> set[int]:
    rows = conn.execute(
        "SELECT offset_minutes FROM recap_snapshots WHERE event_id = ?", (str(event_id),)
    ).fetchall()
    return {int(r["offset_minutes"]) for r in rows}


# ---------------------------------------------------------------- P1 정보 카드 v1

def find_post_by_event(conn: sqlite3.Connection, event_id: str) -> dict[str, Any] | None:
    """일정(event_id)에 연결된 결과 글 1건 — 매크로 결과 글 중복 생성 방지."""
    row = conn.execute(
        "SELECT * FROM posts WHERE event_id = ? ORDER BY id LIMIT 1", (str(event_id),)
    ).fetchone()
    return row_to_post(row) if row else None


SHOCK_MARKER_PREFIX = "claredex-shock-"
# 급변 글 주소 뒤에 붙는 키는 규칙 id(btc_surge·btc_drop)로 만들어지고,
# 갱신 확인 코드는 방향 이름(rise·drop)을 썼다. 그래서 '상승' 단계 글은 영영 찾지 못해
# 새 글을 만들려다 같은 source_hash 로 중복 처리되고, 화면에는 옛 % 글이 남았다(4회차).
SHOCK_UP_SUFFIXES = ("surge", "rise", "up")
SHOCK_DOWN_SUFFIXES = ("drop", "fall", "down")


def find_shock_post(conn: sqlite3.Connection, day: str, symbol: str,
                    direction: str) -> dict[str, Any] | None:
    """같은 날·같은 자산·같은 방향의 급변 글 — 단계가 올라가면 새 글 대신 이 글을 갱신한다.

    방향 표기(rise/surge, drop/fall)가 섞여도 같은 방향으로 본다.
    """
    base = f"{SHOCK_MARKER_PREFIX}{day}-{symbol.lower()}_"
    rows = conn.execute(
        "SELECT * FROM posts WHERE category = 'coin' AND source_url LIKE ?"
        " ORDER BY id DESC LIMIT 20", (f"%{base}%",)
    ).fetchall()
    if not rows:
        return None
    want_up = str(direction or "").lower() in SHOCK_UP_SUFFIXES
    for row in rows:
        url = str(row["source_url"] or "")
        suffix = url.split(base, 1)[1].lower() if base in url else ""
        if want_up and suffix.startswith(SHOCK_UP_SUFFIXES):
            return row_to_post(row)
        if not want_up and suffix.startswith(SHOCK_DOWN_SUFFIXES):
            return row_to_post(row)
    return None


def update_shock_post(conn: sqlite3.Connection, post_id: int, *, title: str, conclusion: str,
                      summary_lines: list[str], key_numbers: list[str], market_impact: str,
                      importance: str, card: dict[str, Any], tags: list[str],
                      source_url: str | None = None,
                      published_at: str | None = None) -> None:
    """급변 단계 상승 — 기존 글을 새 단계 내용으로 갱신한다(타임라인은 card 안에 남는다)."""
    conn.execute(
        """UPDATE posts SET title = ?, conclusion = ?, summary_lines = ?, key_numbers = ?,
               market_impact = ?, importance = ?, card = ?, card_version = ?, tags = ?,
               source_url = COALESCE(?, source_url), published_at = COALESCE(?, published_at),
               verified_at = ?
           WHERE id = ?""",
        (title, conclusion, json.dumps(summary_lines, ensure_ascii=False),
         json.dumps(key_numbers, ensure_ascii=False), market_impact, importance,
         json.dumps(card, ensure_ascii=False), str(card.get("version") or "v1"),
         json.dumps(tags, ensure_ascii=False), source_url, published_at,
         config.iso_kst(), int(post_id)),
    )
    conn.commit()


def update_post_card(conn: sqlite3.Connection, post_id: int, card: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE posts SET card = ?, card_version = ? WHERE id = ?",
        (json.dumps(card, ensure_ascii=False), str(card.get("version") or "v1"), int(post_id)),
    )
    conn.commit()


def count_importance_since(conn: sqlite3.Connection, since_iso: str) -> dict[str, int]:
    rows = conn.execute(
        "SELECT UPPER(COALESCE(importance, 'B')) AS lv, COUNT(*) AS n FROM posts"
        " WHERE COALESCE(status, 'published') = 'published'"
        "   AND COALESCE(published_at, verified_at) >= ? GROUP BY lv", (since_iso,)
    ).fetchall()
    return {str(r["lv"]): int(r["n"]) for r in rows}


def card_gate_sample(conn: sqlite3.Connection, days: int = 7, limit: int = 400) -> list[dict[str, Any]]:
    """최근 N일 글 — 어드민 #posts 품질 게이트 통과율 계산용."""
    since = config.iso_kst(config.now_kst() - timedelta(days=max(1, days)))
    rows = conn.execute(
        "SELECT id, title, category, source_name, importance, status, card, card_flags,"
        "       published_at, verified_at FROM posts"
        " WHERE COALESCE(published_at, verified_at) >= ?"
        " ORDER BY COALESCE(published_at, verified_at) DESC LIMIT ?",
        (since, int(limit)),
    ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        for key in ("card", "card_flags"):
            raw = item.get(key)
            if isinstance(raw, str) and raw.strip():
                try:
                    item[key] = json.loads(raw)
                except Exception:  # noqa: BLE001
                    item[key] = None if key == "card" else []
            elif not isinstance(item.get(key), (dict, list)):
                item[key] = None if key == "card" else []
        out.append(item)
    return out


def _card_backfill_where(exclude_ids: tuple[int, ...] | list[int] = ()) -> tuple[str, list[Any]]:
    """백필 대상 조건 — 최근 국내 공시 글 중 카드가 없고 원문 주소가 있는 글.

    v89: 공개 글뿐 아니라 '초안'도 포함한다. 카드 게이트에서 막혀 초안이 된 글은 원문 본문을
    못 읽어 숫자가 비었던 경우가 많은데, 다시 읽어 카드를 채우면 그대로 공개할 수 있다.
    (예전에는 초안을 영원히 다시 보지 않아 초안만 쌓였다.)

    exclude_ids 는 최근에 이미 시도해서 건너뛴 글이다. 이 조건이 없으면 대기열 맨 앞의
    '카드로 만들 수 없는 유형'이 매 실행마다 다시 잡혀 뒤쪽 글까지 영영 내려가지 못한다.
    """
    sql = (" WHERE COALESCE(status, 'published') IN ('published', 'draft')"
           "   AND category = 'kr-stock'"
           "   AND card IS NULL"
           "   AND source_url LIKE '%rcpNo=%'"
           "   AND COALESCE(published_at, verified_at) >= ?")
    ids = [int(i) for i in (exclude_ids or ())][:500]
    if ids:
        sql += " AND id NOT IN (" + ",".join("?" for _ in ids) + ")"
    return sql, ids


def card_backfill_candidates(conn: sqlite3.Connection, days: int = 10,
                             limit: int = 6,
                             exclude_ids: tuple[int, ...] | list[int] = ()) -> list[dict[str, Any]]:
    """카드가 없는 최근 국내 공시 글 — DART 원문을 다시 읽어 카드를 채울 대상.

    공개 글과 초안을 고른다(숨김은 제외). 이미 카드가 있으면 제외한다.
    exclude_ids(최근에 건너뛴 글)를 빼고 최신순으로 limit 건을 고른다.
    """
    since = config.iso_kst(config.now_kst() - timedelta(days=max(1, days)))
    where, ids = _card_backfill_where(exclude_ids)
    rows = conn.execute(
        "SELECT * FROM posts" + where +
        " ORDER BY COALESCE(published_at, verified_at) DESC LIMIT ?",
        (since, *ids, max(1, min(int(limit), 50))),
    ).fetchall()
    return [row_to_post(row) for row in rows]


def card_backfill_pending(conn: sqlite3.Connection, days: int = 10,
                          exclude_ids: tuple[int, ...] | list[int] = ()) -> int:
    """아직 시도하지 않은 백필 대상 수 — 어드민 상태 줄에 '대기 n'으로 보여 준다."""
    since = config.iso_kst(config.now_kst() - timedelta(days=max(1, days)))
    where, ids = _card_backfill_where(exclude_ids)
    row = conn.execute("SELECT COUNT(*) AS n FROM posts" + where, (since, *ids)).fetchone()
    return int(row["n"] or 0) if row else 0


def apply_card_backfill(conn: sqlite3.Connection, post_id: int, *, conclusion: str,
                        key_numbers: list[str], summary_lines: list[str], market_impact: str,
                        importance: str, affected_assets: list[str],
                        card: dict[str, Any]) -> bool:
    """백필 결과를 글에 쓴다. 그 사이 카드가 생긴 글은 덮어쓰지 않는다(card IS NULL 조건)."""
    cur = conn.execute(
        """UPDATE posts SET card = ?, card_version = ?, conclusion = ?, key_numbers = ?,
               summary_lines = ?, market_impact = ?, importance = ?, affected_assets = ?
           WHERE id = ? AND card IS NULL""",
        (json.dumps(card, ensure_ascii=False), str(card.get("version") or "v1"),
         str(conclusion or ""), json.dumps(key_numbers or [], ensure_ascii=False),
         json.dumps(summary_lines or [], ensure_ascii=False), str(market_impact or ""),
         str(importance or "B").upper(), json.dumps(affected_assets or [], ensure_ascii=False),
         int(post_id)),
    )
    conn.commit()
    return bool(cur.rowcount)


def promote_gated_post(conn: sqlite3.Connection, post_id: int, *,
                       reason: str = "카드 보완 후 품질 게이트 통과",
                       max_age_hours: int = 72) -> bool:
    """카드가 채워져 게이트를 통과한 초안을 공개로 올린다(v89).

    지금까지 초안은 카드가 채워져도 계속 초안으로 남았다 — 어드민 '초안 n건'이 줄지 않는 이유.
    최근 글(기본 72시간)만 자동 공개해, 오래된 초안이 한꺼번에 올라와 피드 순서가 뒤집히지 않게 한다.
    """
    since = config.iso_kst(config.now_kst() - timedelta(hours=max(1, int(max_age_hours))))
    cur = conn.execute(
        "UPDATE posts SET status = 'published', review_status = 'published',"
        "       published_at = COALESCE(published_at, verified_at), reviewed_at = ?,"
        "       reviewed_by = 'collector', review_note = COALESCE(review_note, ?)"
        " WHERE id = ? AND COALESCE(status, 'published') = 'draft'"
        "   AND COALESCE(published_at, verified_at) >= ?",
        (config.iso_kst(), reason, int(post_id), since),
    )
    conn.commit()
    return bool(cur.rowcount)


def card_coverage(conn: sqlite3.Connection, days: int = 10) -> dict[str, Any]:
    """최근 N일 글의 카드 보유율 — 백필 효과를 같은 기준으로 다시 잰다."""
    since = config.iso_kst(config.now_kst() - timedelta(days=max(1, days)))
    row = conn.execute(
        "SELECT COUNT(*) AS total,"
        "       SUM(CASE WHEN card IS NOT NULL THEN 1 ELSE 0 END) AS with_card"
        "  FROM posts WHERE COALESCE(published_at, verified_at) >= ?",
        (since,),
    ).fetchone()
    total = int(row["total"] or 0) if row else 0
    with_card = int(row["with_card"] or 0) if row else 0
    return {"days": days, "total": total, "with_card": with_card,
            "pct": round(with_card / total * 100, 1) if total else None}


# 3회차 B-04: 전망성 상용구 — 이 문장이 남아 있으면 '확인할 것' 사실 문장으로 다시 쓴다.
VAGUE_IMPACT_PATTERNS = ("영향을 줄 수 있습니다", "영향을 미칠 수 있습니다",
                         "닿을 수 있습니다", "반응할 수 있습니다",
                         "나타날 수 있습니다", "커질 수 있습니다")


def _vague_impact_where() -> str:
    clauses = " OR ".join("market_impact LIKE ?" for _ in VAGUE_IMPACT_PATTERNS)
    return f"({clauses})"


def _vague_impact_params() -> tuple[str, ...]:
    return tuple(f"%{pattern}%" for pattern in VAGUE_IMPACT_PATTERNS)


def latest_topic_post(conn: sqlite3.Connection, topic: str, days: int = 2) -> dict[str, Any] | None:
    """최근 N일 안에 공개된 지정 주제의 가장 최근 글 — 아침 브리핑의 공시 요약 링크에 쓴다."""
    since = config.iso_kst(config.now_kst() - timedelta(days=max(1, days)))
    row = conn.execute(
        "SELECT * FROM posts"
        " WHERE COALESCE(topic, '') = ? AND COALESCE(status, 'published') = 'published'"
        "   AND COALESCE(published_at, verified_at) >= ?"
        " ORDER BY COALESCE(published_at, verified_at) DESC, id DESC LIMIT 1",
        (str(topic), since),
    ).fetchone()
    return row_to_post(row) if row else None


def vague_impact_candidates(conn: sqlite3.Connection, limit: int = 60) -> list[dict[str, Any]]:
    """'영향을 줄 수 있습니다' 상용구가 남은 공개 글 — 확인 항목으로 바꿀 대상(3회차).

    카드가 있는 글은 카드의 확인 항목으로, 없는 글은 제목·출처·접수 시각만으로 다시 쓴다.
    이미 카드 확인 항목으로 쓰인 글은 문장에 상용구가 없으므로 대상에서 빠진다.
    """
    rows = conn.execute(
        "SELECT * FROM posts"
        f" WHERE COALESCE(status, 'published') = 'published' AND {_vague_impact_where()}"
        " ORDER BY COALESCE(published_at, verified_at) DESC, id DESC LIMIT ?",
        (*_vague_impact_params(), max(1, min(int(limit), 200))),
    ).fetchall()
    return [row_to_post(row) for row in rows]


def apply_impact_wording(conn: sqlite3.Connection, post_id: int, text: str) -> bool:
    """바뀐 확인 항목 한 줄을 쓴다. 그 사이 운영자가 고쳤으면 상용구가 없어 덮어쓰지 않는다."""
    cur = conn.execute(
        f"UPDATE posts SET market_impact = ? WHERE id = ? AND {_vague_impact_where()}",
        (str(text or ""), int(post_id), *_vague_impact_params()),
    )
    conn.commit()
    return bool(cur.rowcount)


def vague_impact_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM posts"
        f" WHERE COALESCE(status, 'published') = 'published' AND {_vague_impact_where()}",
        _vague_impact_params(),
    ).fetchone()
    return int(row["n"] or 0) if row else 0


# 4회차 B-19: 원문 영어 문장이 3줄 요약·핵심 수치에 섞인 글.
# 3어절 이상 영문이면서 한글이 한 자도 없는 줄은 '한국어 3초 요약'을 깨므로 걷어 낸다.
HANGUL_RE = re.compile(r"[가-힣]")
ENGLISH_LINE_RE = re.compile(r"[A-Za-z]{2,}[ ,][A-Za-z]{2,}[ ,][A-Za-z]{2,}")


def is_english_fact_line(line: Any) -> bool:
    """원문 영어 문장인가(한글 없이 영문 어절 3개 이상)."""
    text = str(line or "").strip()
    if not text or HANGUL_RE.search(text):
        return False
    return bool(ENGLISH_LINE_RE.search(text))


def post_has_english_facts(post: dict[str, Any]) -> bool:
    return any(is_english_fact_line(line) for line in (post.get("summary_lines") or []) + (post.get("key_numbers") or []))


def english_fact_candidates(conn: sqlite3.Connection, limit: int = 40,
                            days: int = 14) -> list[dict[str, Any]]:
    """요약·핵심 수치에 원문 영어 문장이 남은 최근 글 — 재작성 대상(4회차)."""
    since = config.iso_kst(config.now_kst() - timedelta(days=max(1, days)))
    rows = conn.execute(
        "SELECT * FROM posts"
        " WHERE COALESCE(status, 'published') = 'published'"
        "   AND COALESCE(published_at, verified_at) >= ?"
        " ORDER BY COALESCE(published_at, verified_at) DESC, id DESC LIMIT 600",
        (since,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        post = row_to_post(row)
        if post_has_english_facts(post):
            out.append(post)
        if len(out) >= max(1, min(int(limit), 200)):
            break
    return out


def apply_summary_rewrite(conn: sqlite3.Connection, post_id: int, *,
                          summary_lines: list[str], key_numbers: list[str],
                          old_summary: list[str] | None = None,
                          old_numbers: list[str] | None = None) -> bool:
    """요약·핵심 수치를 다시 쓴다. 그 사이 다른 경로가 고친 글은 덮어쓰지 않는다."""
    cur = conn.execute(
        """UPDATE posts SET summary_lines = ?, key_numbers = ?
           WHERE id = ? AND summary_lines = ? AND key_numbers = ?""",
        (json.dumps(summary_lines or [], ensure_ascii=False),
         json.dumps(key_numbers or [], ensure_ascii=False), int(post_id),
         json.dumps(old_summary or [], ensure_ascii=False),
         json.dumps(old_numbers or [], ensure_ascii=False)),
    )
    conn.commit()
    return bool(cur.rowcount)


def english_fact_count(conn: sqlite3.Connection, days: int = 14) -> int:
    """남은 영어 원문 문장 글 수(어드민 상태 줄용)."""
    since = config.iso_kst(config.now_kst() - timedelta(days=max(1, days)))
    rows = conn.execute(
        "SELECT summary_lines, key_numbers FROM posts"
        " WHERE COALESCE(status, 'published') = 'published'"
        "   AND COALESCE(published_at, verified_at) >= ?",
        (since,),
    ).fetchall()
    total = 0
    for row in rows:
        lines: list[Any] = []
        for key in ("summary_lines", "key_numbers"):
            raw = row[key]
            if isinstance(raw, str) and raw.strip():
                try:
                    parsed = json.loads(raw)
                except Exception:  # noqa: BLE001
                    parsed = []
                if isinstance(parsed, list):
                    lines.extend(parsed)
        if any(is_english_fact_line(line) for line in lines):
            total += 1
    return total


def upsert_metric_daily(conn: sqlite3.Connection, metric: str, date_kst: str, value: float,
                        source: str | None = None) -> None:
    conn.execute(
        "INSERT INTO metric_daily (metric, date_kst, value, source, recorded_at)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(metric, date_kst) DO UPDATE SET value = excluded.value,"
        "   source = excluded.source, recorded_at = excluded.recorded_at",
        (str(metric), str(date_kst), float(value), source, config.iso_kst()),
    )
    conn.commit()


def list_metric_daily(conn: sqlite3.Connection, metric: str, days: int = 365) -> list[dict[str, Any]]:
    since = (config.now_kst() - timedelta(days=max(1, days))).strftime("%Y-%m-%d")
    rows = conn.execute(
        "SELECT * FROM metric_daily WHERE metric = ? AND date_kst >= ? ORDER BY date_kst",
        (str(metric), since),
    ).fetchall()
    return [dict(r) for r in rows]


def count_naver_published_today(conn: sqlite3.Connection, today: str | None = None) -> int:
    day = today or config.now_kst().strftime("%Y-%m-%d")
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM naver_publish WHERE status = 'published'"
        " AND substr(COALESCE(published_at, attempted_at), 1, 10) = ?", (day,)
    ).fetchone()
    return int(row["n"] or 0) if row else 0


# ---------------------------------------------------------------- P2 수정·승인 큐

REVIEW_STATUSES = ("draft", "review", "approved", "published", "held")
REVIEW_LABELS = {"draft": "초안", "review": "검토 중", "approved": "승인",
                 "published": "발행", "held": "보류"}
# 허용 전이 — 발행은 '승인'을 거쳐야만 한다(초안·검토 중 상태에서 바로 공개 차단).
REVIEW_TRANSITIONS = {
    "draft": {"review", "held"},
    "review": {"approved", "draft", "held"},
    "approved": {"published", "review", "held"},
    "published": {"held", "review"},
    "held": {"draft", "review"},
}


def normalize_review_status(value: Any, default: str = "draft") -> str:
    text = str(value or "").strip().lower()
    return text if text in REVIEW_STATUSES else default


def set_review_status(conn: sqlite3.Connection, post_id: int, to_status: str, *,
                      actor: str = "operator", note: str | None = None) -> dict[str, Any]:
    """검토 상태 전이. 발행은 'approved'에서만. 공개 여부(posts.status)도 함께 맞춘다."""
    target = normalize_review_status(to_status, "")
    if not target:
        raise ValueError("unknown review status")
    row = conn.execute("SELECT * FROM posts WHERE id = ?", (int(post_id),)).fetchone()
    if not row:
        return {}
    post = row_to_post(row)
    current = normalize_review_status(post.get("review_status"), "draft")
    if target == current:
        return post
    if target not in REVIEW_TRANSITIONS.get(current, set()):
        raise ValueError(f"{REVIEW_LABELS.get(current, current)} → {REVIEW_LABELS.get(target, target)}"
                         " 전이는 허용되지 않습니다.")
    if target == "published" and current != "approved":
        raise ValueError("검토 완료(승인) 전에는 공개할 수 없습니다.")
    now = config.iso_kst()
    public_status = post.get("status") or "published"
    published_at = post.get("published_at")
    if target == "published":
        public_status = "published"
        published_at = published_at or now
    elif target == "held":
        public_status = "draft"
    conn.execute(
        "UPDATE posts SET review_status = ?, status = ?, published_at = ?,"
        " reviewed_at = ?, reviewed_by = ?, review_note = COALESCE(?, review_note) WHERE id = ?",
        (target, public_status, published_at, now, actor, note, int(post_id)),
    )
    conn.commit()
    return get_post(conn, int(post_id)) or {}


def list_review_queue(conn: sqlite3.Connection, status: str | None = None,
                      limit: int = 40) -> list[dict[str, Any]]:
    sql = "SELECT * FROM posts WHERE 1=1"
    params: list[Any] = []
    if status in REVIEW_STATUSES:
        sql += " AND COALESCE(review_status, 'draft') = ?"
        params.append(status)
    else:
        # 기본은 발행 전 단계(초안·검토·승인)와 보류만 — 큐의 목적.
        sql += " AND COALESCE(review_status, 'draft') IN ('draft','review','approved','held')"
    sql += " ORDER BY CASE COALESCE(review_status,'draft') WHEN 'review' THEN 0 WHEN 'draft' THEN 1"
    sql += " WHEN 'approved' THEN 2 ELSE 3 END, id DESC LIMIT ?"
    params.append(max(1, min(int(limit), 200)))
    rows = conn.execute(sql, params).fetchall()
    return [row_to_post(r) for r in rows]


def review_queue_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT COALESCE(review_status, 'draft') AS s, COUNT(*) AS n FROM posts GROUP BY s"
    ).fetchall()
    counts = {key: 0 for key in REVIEW_STATUSES}
    for row in rows:
        key = str(row["s"] or "draft")
        counts[key if key in counts else "draft"] = int(row["n"] or 0)
    counts["pending"] = counts["draft"] + counts["review"] + counts["approved"] + counts["held"]
    return counts


def record_post_edit(conn: sqlite3.Connection, post_id: int, field: str, before: Any,
                     after: Any, actor: str = "operator") -> None:
    conn.execute(
        "INSERT INTO post_edits (post_id, field, before_value, after_value, actor, edited_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (int(post_id), str(field), json.dumps(before, ensure_ascii=False),
         json.dumps(after, ensure_ascii=False), actor, config.iso_kst()),
    )


def update_card_numbers(conn: sqlite3.Connection, post_id: int,
                        numbers: list[dict], actor: str = "operator") -> dict[str, Any]:
    """카드의 숫자 표를 인라인 편집한다 — 수정 전/후를 post_edits 에 남긴다."""
    row = conn.execute("SELECT * FROM posts WHERE id = ?", (int(post_id),)).fetchone()
    if not row:
        return {}
    post = row_to_post(row)
    card_data = post.get("card") if isinstance(post.get("card"), dict) else None
    if not card_data:
        raise ValueError("이 글에는 정보 카드가 없습니다.")
    cleaned: list[dict] = []
    for item in numbers or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        if not label:
            continue
        entry = {
            "label": label[:80],
            "actual": _number_or_none(item.get("actual")),
            "consensus": _number_or_none(item.get("consensus")),
            "previous": _number_or_none(item.get("previous")),
            "unit": str(item.get("unit") or "").strip()[:20],
            "derived": str(item.get("derived") or "").strip()[:160] or None,
            "source_field": str(item.get("source_field") or "").strip()[:120] or None,
        }
        entry["display"] = str(item.get("display") or "").strip()[:80] or None
        cleaned.append(entry)
    before = card_data.get("numbers") or []
    card_data = dict(card_data)
    card_data["numbers"] = cleaned
    card_data["edited_at"] = config.iso_kst()
    card_data["edited_by"] = actor
    raw = json.dumps(card_data, ensure_ascii=False)
    flags = []
    try:
        import card as card_schema

        violations = card_schema.gate(card_data, post)
        flags = violations
    except Exception:  # noqa: BLE001 — 게이트 재계산 실패가 저장을 막지 않는다
        flags = post.get("card_flags") or []
    conn.execute(
        "UPDATE posts SET card = ?, card_flags = ?, key_numbers = ? WHERE id = ?",
        (raw, json.dumps(flags, ensure_ascii=False),
         json.dumps([n.get("display") or n.get("label") for n in cleaned], ensure_ascii=False),
         int(post_id)),
    )
    record_post_edit(conn, int(post_id), "card.numbers", before, cleaned, actor)
    conn.commit()
    return get_post(conn, int(post_id)) or {}


def _number_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("−", "-")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def list_post_edits(conn: sqlite3.Connection, post_id: int, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM post_edits WHERE post_id = ? ORDER BY id DESC LIMIT ?",
        (int(post_id), max(1, min(int(limit), 100))),
    ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        for key in ("before_value", "after_value"):
            try:
                item[key] = json.loads(item[key] or "null")
            except Exception:  # noqa: BLE001
                pass
        out.append(item)
    return out


def grade_distribution(conn: sqlite3.Connection, days: int = 7) -> dict[str, Any]:
    """등급 분포 모니터 — 오늘·최근 N일 S/A/B/C 비율. S/A가 40%를 넘으면 경고."""
    since = (config.now_kst() - timedelta(days=max(1, days))).strftime("%Y-%m-%d")
    today = config.now_kst().strftime("%Y-%m-%d")

    def _dist(sql: str, params: tuple[Any, ...]) -> dict[str, int]:
        rows = conn.execute(sql, params).fetchall()
        dist = {k: 0 for k in ("S", "A", "B", "C")}
        for row in rows:
            level = str(row["importance"] or "B").upper()
            dist[level if level in dist else "B"] += int(row["n"] or 0)
        return dist

    base = "SELECT UPPER(COALESCE(importance,'B')) AS importance, COUNT(*) AS n FROM posts"
    period = _dist(base + " WHERE datetime(COALESCE(published_at, verified_at)) >= datetime(?)"
                   " GROUP BY importance", (since + " 00:00:00",))
    today_dist = _dist(base + " WHERE substr(COALESCE(published_at, verified_at), 1, 10) = ?"
                       " GROUP BY importance", (today,))
    total = sum(period.values())
    sa = period["S"] + period["A"]
    today_total = sum(today_dist.values())
    today_sa = today_dist["S"] + today_dist["A"]
    return {
        "days": days,
        "period": {"dist": period, "total": total,
                   "sa_ratio": round(sa / total * 100, 1) if total else None,
                   "warn": bool(total and sa / total > 0.4)},
        "today": {"dist": today_dist, "total": today_total,
                  "sa_ratio": round(today_sa / today_total * 100, 1) if today_total else None,
                  "warn": bool(today_total and today_sa / today_total > 0.4)},
        "rule": "S/A 비율이 40%를 넘으면 등급이 정보를 주지 못하는 상태로 봅니다.",
    }


# ---------------------------------------------------------------- P2 관심종목 규칙 · 캘린더 토큰

def save_watch_rules(conn: sqlite3.Connection, user_id: int, rules: list[dict]) -> list[dict[str, Any]]:
    """회원의 종목별 알림 규칙을 통째로 저장한다(보낸 목록이 최종 상태)."""
    import p2

    now = config.iso_kst()
    cleaned = []
    for raw in rules or []:
        if not isinstance(raw, dict):
            continue
        symbol = str(raw.get("symbol") or "").strip()[:40]
        if not symbol:
            continue
        rule = p2.normalize_rule(raw)
        cleaned.append((int(user_id), symbol, rule["grade_scope"],
                        json.dumps(rule["types"], ensure_ascii=False),
                        rule["quiet_start"], rule["quiet_end"], rule["delivery_mode"], now))
    conn.execute("DELETE FROM watch_rules WHERE user_id = ?", (int(user_id),))
    if cleaned:
        conn.executemany(
            "INSERT INTO watch_rules (user_id, symbol, grade_scope, types, quiet_start, quiet_end,"
            " delivery_mode, updated_at) VALUES (?,?,?,?,?,?,?,?)", cleaned)
    conn.commit()
    return list_watch_rules(conn, int(user_id))


def list_watch_rules(conn: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM watch_rules WHERE user_id = ? ORDER BY id", (int(user_id),)
    ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        try:
            item["types"] = json.loads(item.get("types") or "[]")
        except Exception:  # noqa: BLE001
            item["types"] = []
        out.append(item)
    return out


def ensure_calendar_token(conn: sqlite3.Connection, user_id: int) -> str:
    """내 캘린더 구독 토큰 — 없으면 만든다. 회원 id 를 그대로 노출하지 않는 랜덤 값."""
    row = conn.execute("SELECT calendar_token FROM users WHERE id = ?", (int(user_id),)).fetchone()
    if not row:
        return ""
    token = str(row["calendar_token"] or "").strip()
    if token:
        return token
    token = secrets.token_urlsafe(24)
    conn.execute("UPDATE users SET calendar_token = ? WHERE id = ?", (token, int(user_id)))
    conn.commit()
    return token


def get_user_by_calendar_token(conn: sqlite3.Connection, token: str) -> dict[str, Any] | None:
    value = str(token or "").strip()
    if not value or len(value) < 16:
        return None
    row = conn.execute("SELECT * FROM users WHERE calendar_token = ?", (value,)).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------- P2 놓친 사건 · 컴플라이언스

def upsert_findings(conn: sqlite3.Connection, findings: list[dict], day: str | None = None) -> int:
    """같은 날 같은 사건은 한 번만 남긴다. 이미 있으면 내용만 갱신한다."""
    now = config.iso_kst()
    day_key = day or now[:10]
    added = 0
    for item in findings or []:
        ref = f"{day_key}|{item.get('ref')}"
        exists = conn.execute(
            "SELECT id FROM system_findings WHERE kind = ? AND ref = ?",
            (str(item.get("kind")), ref)).fetchone()
        if exists:
            conn.execute(
                "UPDATE system_findings SET title = ?, detail = ?, severity = ? WHERE id = ?",
                (str(item.get("title")), str(item.get("detail") or ""),
                 str(item.get("severity") or "B"), int(exists["id"])))
            continue
        conn.execute(
            "INSERT INTO system_findings (kind, severity, title, detail, ref, source_url,"
            " status, detected_at) VALUES (?,?,?,?,?,?,'open',?)",
            (str(item.get("kind")), str(item.get("severity") or "B"), str(item.get("title")),
             str(item.get("detail") or ""), ref, item.get("source_url") or "", now))
        added += 1
    conn.commit()
    return added


def list_findings(conn: sqlite3.Connection, status: str = "open", limit: int = 50) -> list[dict[str, Any]]:
    sql = "SELECT * FROM system_findings"
    params: list[Any] = []
    if status in ("open", "resolved"):
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY detected_at DESC, id DESC LIMIT ?"
    params.append(max(1, min(int(limit), 200)))
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def resolve_finding(conn: sqlite3.Connection, finding_id: int) -> bool:
    cur = conn.execute(
        "UPDATE system_findings SET status = 'resolved', resolved_at = ? WHERE id = ? AND status = 'open'",
        (config.iso_kst(), int(finding_id)))
    conn.commit()
    return bool(cur.rowcount)


def record_compliance_scan(conn: sqlite3.Connection, scope: str, ref: str | None,
                           findings: list[dict], ok: bool | None = None) -> dict[str, Any]:
    now = config.iso_kst()
    conn.execute(
        "INSERT INTO compliance_scans (scope, ref, ok, findings, scanned_at) VALUES (?,?,?,?,?)",
        (str(scope), ref, 1 if (ok if ok is not None else not findings) else 0,
         json.dumps(findings or [], ensure_ascii=False), now))
    conn.commit()
    return {"scope": scope, "ref": ref, "ok": not findings, "findings": findings, "scanned_at": now}


def latest_compliance_scans(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM compliance_scans ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 100)),)
    ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        try:
            item["findings"] = json.loads(item.get("findings") or "[]")
        except Exception:  # noqa: BLE001
            item["findings"] = []
        item["ok"] = bool(item.get("ok"))
        out.append(item)
    return out


POSITION_STAGES = (
    ("position_start", "진단 시작"),
    ("position_upload", "업로드·입력"),
    ("position_result", "결과 조회"),
    ("position_blur_click", "잠금 클릭"),
    ("position_unlock", "복귀·해제"),
    ("position_share_save", "카드 저장"),
)


def purge_position_diags(conn: sqlite3.Connection, days: int = 7) -> int:
    """보관 기간이 지난 진단과 그 공유 카드 파일을 함께 지운다(익명 토큰 행만)."""
    cutoff = (config.now_kst() - timedelta(days=max(1, int(days)))).isoformat()
    old = [str(row["token"]) for row in conn.execute(
        "SELECT token FROM position_diags WHERE created_at < ?", (cutoff,)).fetchall()]
    cur = conn.execute("DELETE FROM position_diags WHERE created_at < ?", (cutoff,))
    conn.commit()
    for token in old:
        try:
            (config.PUBLIC_DIR / "images" / "position" / f"{token}.png").unlink(missing_ok=True)
        except OSError:
            pass
    return int(cur.rowcount or 0)


def get_position_diag(conn: sqlite3.Connection, token: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM position_diags WHERE token = ?", (str(token or ""),)).fetchone()
    if not row:
        return None
    item = dict(row)
    try:
        item["payload"] = json.loads(item.get("payload") or "{}")
    except Exception:  # noqa: BLE001
        item["payload"] = {}
    return item


def position_today_count(conn: sqlite3.Connection, day: str | None = None) -> int:
    day = day or config.now_kst().date().isoformat()
    found = conn.execute("SELECT COUNT(*) FROM position_diags WHERE day_kst = ?", (day,)).fetchone()
    return int(found[0] or 0)


# 누적 진단 카운터 — position_diags 는 7일 뒤 자동 삭제되므로, 삭제와 무관한 실제 실행 합계를
# site_settings 에 1건씩 쌓아 둔다. 만들어 내는 숫자는 없다(실제 저장 성공 횟수만).
POSITION_TOTAL_KEY = "position_diag_total"
POSITION_COUNT_MIN = 10


def position_total_count(conn: sqlite3.Connection) -> int:
    """누적 진단 건수. 카운터가 없으면(기존 DB) 지금 남아 있는 실제 행 수로 시작한다."""
    row = conn.execute("SELECT value FROM site_settings WHERE key = ?", (POSITION_TOTAL_KEY,)).fetchone()
    if row is not None:
        try:
            return max(0, int(str(row["value"]).strip()))
        except (TypeError, ValueError):
            pass
    total = int(conn.execute("SELECT COUNT(*) FROM position_diags").fetchone()[0] or 0)
    conn.execute(
        "INSERT OR REPLACE INTO site_settings (key, value, updated_at, updated_by) VALUES (?,?,?,?)",
        (POSITION_TOTAL_KEY, str(total), config.iso_kst(), "system"))
    conn.commit()
    return total


def bump_position_total(conn: sqlite3.Connection) -> int:
    """진단 1건 저장 직후 누적 카운터 +1. 저장이 성공한 건만 센다."""
    row = conn.execute("SELECT value FROM site_settings WHERE key = ?", (POSITION_TOTAL_KEY,)).fetchone()
    if row is None:
        return position_total_count(conn)
    try:
        value = max(0, int(str(row["value"]).strip())) + 1
    except (TypeError, ValueError):
        value = position_total_count(conn) + 1
    conn.execute("UPDATE site_settings SET value = ?, updated_at = ?, updated_by = 'system'"
                 " WHERE key = ?", (str(value), config.iso_kst(), POSITION_TOTAL_KEY))
    conn.commit()
    return value


def position_admin_stats(conn: sqlite3.Connection, days: int = 14,
                         today: str | None = None) -> dict[str, Any]:
    """어드민 '포지션 진단' 패널 — 오늘 건수, 퍼널(세션 기준), 헤드라인 A/B, 화면 이벤트."""
    days = max(1, min(int(days or 14), 90))
    today_d = date.fromisoformat(today) if today else config.now_kst().date()
    start_day = (today_d - timedelta(days=days - 1)).isoformat()
    today_s = today_d.isoformat()
    total = int(conn.execute(
        "SELECT COUNT(*) FROM position_diags WHERE day_kst BETWEEN ? AND ?",
        (start_day, today_s)).fetchone()[0] or 0)
    today_count = position_today_count(conn, today_s)
    members = int(conn.execute(
        "SELECT COUNT(*) FROM position_diags WHERE member = 1 AND day_kst BETWEEN ? AND ?",
        (start_day, today_s)).fetchone()[0] or 0)

    marks = ",".join("?" for _ in POSITION_STAGES)
    counts: dict[str, int] = {}
    sessions: dict[str, set[str]] = {}
    for row in conn.execute(
            f"""SELECT stage, session_id, COUNT(*) AS n FROM visitor_events
                 WHERE date_kst BETWEEN ? AND ? AND stage IN ({marks})
                 GROUP BY stage, session_id""",
            (start_day, today_s, *[key for key, _ in POSITION_STAGES])).fetchall():
        key = str(row["stage"])
        counts[key] = counts.get(key, 0) + int(row["n"] or 0)
        sessions.setdefault(key, set()).add(str(row["session_id"]))
    funnel = []
    base = max(1, len(sessions.get("position_start") or set()))
    for index, (key, label) in enumerate(POSITION_STAGES):
        reached = len(sessions.get(key) or set())
        funnel.append({"stage": key, "label": label, "events": counts.get(key, 0),
                       "sessions": reached,
                       "of_start_pct": round(reached / base * 100, 1) if index or base else 0.0})

    # 헤드라인 A/B — 노출·결과·가입 해제를 헤드라인 키로 나눈다.
    variants: dict[str, dict[str, int]] = {}
    for row in conn.execute(
            """SELECT stage, detail_title, session_id FROM visitor_events
                WHERE date_kst BETWEEN ? AND ?
                  AND stage IN ('position_headline_view','position_result','position_unlock')""",
            (start_day, today_s)).fetchall():
        variant = str(row["detail_title"] or "").strip()[:24] or "—"
        bucket = variants.setdefault(variant, {"views": 0, "results": 0, "unlocks": 0})
        stage = str(row["stage"])
        if stage == "position_headline_view":
            bucket["views"] += 1
        elif stage == "position_result":
            bucket["results"] += 1
        elif stage == "position_unlock":
            bucket["unlocks"] += 1
    headline = [{"variant": key, **value,
                 "result_rate": round(value["results"] / value["views"] * 100, 1) if value["views"] else 0.0,
                 "unlock_rate": round(value["unlocks"] / value["views"] * 100, 1) if value["views"] else 0.0}
                for key, value in sorted(variants.items())]

    recent = []
    for row in conn.execute(
            "SELECT created_at, symbol, side, variant, source, member FROM position_diags"
            " WHERE day_kst BETWEEN ? AND ? ORDER BY created_at DESC LIMIT 12",
            (start_day, today_s)).fetchall():
        recent.append({"created_at": row["created_at"], "symbol": row["symbol"],
                       "side": row["side"], "variant": row["variant"],
                       "source": row["source"], "member": bool(row["member"])})
    return {"days": days, "today": today_s, "today_count": today_count, "total": total,
            "member_runs": members, "funnel": funnel, "headline": headline,
            "events": counts, "recent": recent}


if __name__ == "__main__":
    init_db()
    with connect() as c:
        print(f"DB ready: {config.DB_PATH}")
        print("posts:", count_posts(c), "| drafts:", count_drafts(c))
