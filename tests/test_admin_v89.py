"""v89 — 어드민 전체 점검 회귀 테스트.

2026-12-12 운영자 캡처에서 확인된 문제들
  1) 수집기·시스템 '급변 속보' 카드: 제목이 한 글자씩 세로로 짜부라지고, 긴 상태 배지가
     카드 경계를 넘어 잘렸다. 네이버 대상 블로그는 'c / ryptobrothers' 로 끊겼다.
  2) 방문자·유입경로 '자동 병목 진단' 처방이 v79 이전 구조('이메일·성함·비밀번호 선택 입력')를
     그대로 안내했다.
  3) 실행 상태가 꼬였다 — 크론 실행은 소요 시간이 늘 '기록 없음', 서버가 죽은 뒤에는
     '실행 중'이 남아 새 수집을 막았다.
  4) 놓친 사건 경고가 해소되지 않고 쌓였다(시총 상위 공시는 해소 경로 자체가 없었고,
     우리가 글로 만들지 않는 정형 공시까지 경고했다).
  5) 카드 게이트에서 막힌 초안은 카드가 채워져도 영원히 초안으로 남아 '초안 n건'이 줄지 않았다.
  6) 카피·오늘의 한 장의 컴플라이언스 점검이 카드 history 가 목록일 때 AttributeError 로 죽었다.

이 테스트가 보는 것
  A) 정적: CSS/JS 계약(줄바꿈·min-width·상태 배지·블로그 주소) · 진단 문구 · 에셋 버전 v89
  B) 단위: 컴플라이언스 점검 · 놓친 사건 탐지/해소 · 실행 상태(파일·오래된 실행·락) ·
     초안 자동 공개
  C) 실측: 1440·390 폭에서 수집기 '소스 상태' 카드가 잘리지 않고 제목이 가로로 남는지

실행:
    python3 -m pytest tests/test_admin_v89.py -q
"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CSS = ROOT / "public" / "admin" / "admin.css"
APP_JS = ROOT / "public" / "admin" / "app.js"
CONSOLE_HTML = ROOT / "public" / "admin" / "console.html"
ADMIN_INDEX = ROOT / "public" / "admin" / "index.html"

V = "20261212v90"
ADMIN_PASSWORD = "v89-admin-test-2026"
LONG_SHOCK = ("none (fng_fear(극단적 공포 구간(15 이하) 유지 · 직전 지수 5 "
              "(2026-12-12T14:05:00+09:00)))")

# 이 모듈은 임시 DB 만 쓴다(운영·개발 DB 를 건드리지 않는다).
#   pytest 는 다른 테스트 모듈이 먼저 config 를 임포트했을 수 있으므로, 임포트 때의 환경변수에
#   기대지 않고 setUpClass 마다 config.DB_PATH 를 직접 바꿔 끼운다.
_MODULE_TMP = Path(tempfile.mkdtemp(prefix="claredex-v89-"))
_ENV_KEYS = ("CLAREDEX_DB_PATH", "ADMIN_PASSWORD", "CLAREDEX_EVENT_REMINDERS", "CLAREDEX_ALERT_OPS")
_ORIG_ENV = {key: os.environ.get(key) for key in _ENV_KEYS}
os.environ.setdefault("CLAREDEX_DB_PATH", str(_MODULE_TMP / "boot.db"))
os.environ.setdefault("ADMIN_PASSWORD", ADMIN_PASSWORD)
os.environ.setdefault("CLAREDEX_EVENT_REMINDERS", "0")
os.environ.setdefault("CLAREDEX_ALERT_OPS", "0")

import config  # noqa: E402
import db  # noqa: E402
import p2  # noqa: E402
import collector  # noqa: E402
import server  # noqa: E402

_ORIG_DB_PATH = config.DB_PATH
_ORIG_STATE = server.COLLECT_STATE_PATH
_ORIG_JOB = server.COLLECT_JOB_PATH


def _use_temp_db(name: str) -> Path:
    """이 테스트 클래스 전용 DB 로 갈아 끼운다."""
    path = Path(tempfile.mkdtemp(prefix=f"claredex-v89-{name}-")) / "claredex.db"
    config.DB_PATH = path
    db.init_db()
    return path


def tearDownModule() -> None:  # noqa: N802 — unittest 모듈 훅
    """다른 테스트 모듈이 이 모듈의 임시 DB·환경변수를 물려받지 않게 되돌린다.

    config.DB_PATH 는 '환경변수를 되돌린 뒤 새 프로세스가 계산할 값'으로 맞춘다.
    (서브프로세스를 띄워 DB 를 확인하는 다른 테스트가 같은 파일을 보게 하기 위해서다.)
    """
    server.COLLECT_STATE_PATH = _ORIG_STATE
    server.COLLECT_JOB_PATH = _ORIG_JOB
    for key, value in _ORIG_ENV.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    config.DB_PATH = Path(os.environ.get("CLAREDEX_DB_PATH") or (config.DATA_DIR / "claredex.db"))


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _rule(css: str, selector: str) -> str:
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return match.group(1) if match else ""


# --------------------------------------------------------------------- A) 정적 계약

class AdminLayoutContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.css = _text(CSS)
        self.js = _text(APP_JS)

    def test_source_row_wraps_and_never_squeezes_title(self) -> None:
        row = _rule(self.css, ".source-row")
        self.assertIn("flex-wrap: wrap", row, "소스 카드가 줄바꿈으로 풀려야 합니다")
        main = _rule(self.css, ".source-row .source-main")
        self.assertIn("min-width: 0", main)
        self.assertRegex(main, r"flex:\s*1 1 \d+px", "제목 영역은 최소 폭을 갖고 남는 폭을 채웁니다")

    def test_long_status_badge_wraps_inside_card(self) -> None:
        badge = _rule(self.css, ".source-row .badge")
        self.assertIn("white-space: normal", badge, "긴 상태 배지는 줄바꿈되어야 합니다")
        self.assertIn("max-width: 100%", badge, "배지가 카드 밖으로 넘치면 안 됩니다")
        self.assertIn("overflow-wrap: anywhere", _text(CSS), "긴 토큰은 어디서든 끊습니다")

    def test_blog_target_is_two_lines(self) -> None:
        self.assertIn(".stat-box dd.blog-target", self.css)
        self.assertIn("blog-target", self.js)
        self.assertNotIn('dd>blog.naver.com/${', self.js,
                         "도메인과 아이디를 한 덩어리로 붙이면 'c / ryptobrothers' 로 끊깁니다")

    def test_source_status_is_humanised(self) -> None:
        self.assertIn("cleanSourceReason", self.js, "규칙 id·중첩 괄호·시각을 걷어 내야 합니다")
        self.assertIn("대기 ·", self.js)
        self.assertNotIn(".slice(0, 52)", self.js, "사유를 잘라 버리면 읽을 수 없습니다")

    def test_naver_schedule_wait_has_korean_label(self) -> None:
        self.assertIn("schedule_wait", self.js, "크론이 남기는 상태 코드에 한국어 라벨이 필요합니다")
        self.assertIn("발행 슬롯 대기", self.js)

    def test_duration_label_distinguishes_old_cron_runs(self) -> None:
        # v89 부터 크론도 소요 시간을 기록한다 — null 은 '기록 없음'으로만 보이고 0초와 구분된다.
        self.assertIn("function durationLabel(value)", self.js)
        self.assertIn("기록 없음 (0초로 저장됨)", self.js)

    def test_asset_version_is_v90(self) -> None:
        for path in (CONSOLE_HTML, ADMIN_INDEX):
            html = _text(path)
            # 다른 버전(v88 이하)이 남아 있으면 브라우저가 새 CSS·JS 를 받지 않는다.
            stale = sorted(set(re.findall(r"20261212v(?!90)\d+", html)))
            self.assertEqual(stale, [], f"{path.name} 에 옛 버전 캐시 쿼리가 남았습니다")
        self.assertIn(f"admin.css?v={V}", _text(CONSOLE_HTML))
        self.assertIn(f"app.js?v={V}", _text(CONSOLE_HTML))


class DiagnosticsWordingTest(unittest.TestCase):
    """처방 문구가 지금 가입 구조(v79~v88: 번호 + 6자리, Enter 발송, 자동 확인)를 설명하는가."""

    @classmethod
    def setUpClass(cls) -> None:
        funnel = [
            {"stage": "landing", "rank": 1, "label": "메인 도착", "reached": 300, "drop": 0, "drop_pct": 0.0},
            {"stage": "feed_explore", "rank": 2, "label": "피드 탐색", "reached": 240, "drop": 60, "drop_pct": 20.0},
            {"stage": "detail_modal", "rank": 3, "label": "상세 모달", "reached": 120, "drop": 120, "drop_pct": 50.0},
            {"stage": "signup_view", "rank": 5, "label": "가입 화면", "reached": 163, "drop": 0, "drop_pct": 0.0},
            {"stage": "signup_complete", "rank": 6, "label": "가입 완료", "reached": 71, "drop": 0, "drop_pct": 0.0},
        ]
        steps = [
            {"stage": "signup_view", "label": "가입 화면 도달", "reached": 163, "drop": 0, "drop_pct": 0.0},
            {"stage": "signup_phone_start", "label": "번호 입력 시작", "reached": 86, "drop": 77, "drop_pct": 47.2},
            {"stage": "signup_otp_sent", "label": "인증번호 발송", "reached": 55, "drop": 31, "drop_pct": 36.0},
            {"stage": "signup_complete", "label": "가입 완료", "reached": 36, "drop": 19, "drop_pct": 34.5},
        ]
        cls.items = db.build_diagnostics(
            funnel=funnel, signup_steps=steps, gate={"hits": 0, "to_signup": 0, "to_signup_pct": 0},
            utm={"tagged_pct": 48.1, "tagged_sessions": 139, "direct_sessions": 156},
            total_sessions=241)

    def test_no_retired_choose_input_advice(self) -> None:
        joined = " ".join(str(item.get("action") or "") for item in self.items)
        self.assertNotIn("선택 입력", joined, "v79 이전 구조(이메일·성함·비밀번호 선택 입력)의 옛 처방입니다")
        self.assertNotIn("비밀번호를 ‘선택 입력’", joined)

    def test_phone_step_describes_current_signup(self) -> None:
        item = next(i for i in self.items if i["area"] == "가입창 · 번호 입력 전 이탈")
        self.assertIn("6자리", item["action"])
        self.assertIn("Enter", item["action"], "v88 부터 Enter 로 발송합니다")
        self.assertIn("이메일·성함·비밀번호 단계 없음", item["action"])

    def test_otp_step_mentions_enter_and_limits(self) -> None:
        item = next(i for i in self.items if i["area"] == "가입창 · 인증번호 요청 전 이탈")
        self.assertIn("Enter", item["action"])
        self.assertIn("발송 한도", item["action"])

    def test_complete_step_mentions_auto_verify(self) -> None:
        item = next(i for i in self.items if i["area"] == "가입창 · 인증번호 입력 단계 이탈")
        self.assertIn("자동", item["action"])


# --------------------------------------------------------------------- B) 단위

class ComplianceScanTest(unittest.TestCase):
    def test_card_history_list_does_not_crash(self) -> None:
        post = {"id": 1, "title": "삼성전자 공급계약", "market_impact": "확인 포인트",
                "summary_lines": ["원문 확인"], "card": {
                    "one_line": "계약 체결", "what_happened": "공시", "numbers": [],
                    "history": [{"when_kst": "2026-11-01", "what": "계약", "value": 1.0}],
                }}
        result = p2.scan_post(post)
        self.assertFalse(result["blocked"])
        self.assertFalse(result["history_notice"])

    def test_history_dict_with_notice(self) -> None:
        post = {"id": 2, "title": "t", "card": {"one_line": "a", "what_happened": "b",
                                                "history": {"disclaimer": p2.PAST_STATS_NOTICE}}}
        self.assertTrue(p2.scan_post(post)["history_notice"])


class MissedEventTest(unittest.TestCase):
    NOW_S = "2026-12-12T15:00:00+09:00"

    def _now(self):
        return config.parse_kst(self.NOW_S)

    def test_routine_filing_is_not_a_missed_event(self) -> None:
        rows = [{"corp_name": "삼성전자", "report_nm": "임원·주요주주특정증권등소유상황보고서",
                 "rcept_no": "20261212000001", "rcept_dt": "20261212"}]
        found = p2.detect_missed_events(posts=[], calendar={"events": []}, market={"items": []},
                                        now=self._now(), dart_rows=rows)
        self.assertFalse([f for f in found if f["kind"] == "top_cap_filing_missing"],
                         "수집기가 글로 만들지 않는 정형 공시는 '미수집'이 아닙니다")

    def test_major_filing_is_one_warning_per_corp_and_day(self) -> None:
        rows = [
            {"corp_name": "삼성전자", "report_nm": "단일판매·공급계약체결", "rcept_no": "1", "rcept_dt": "20261212"},
            {"corp_name": "삼성전자", "report_nm": "유상증자결정", "rcept_no": "2", "rcept_dt": "20261212"},
        ]
        found = [f for f in p2.detect_missed_events(posts=[], calendar={"events": []},
                                                    market={"items": []}, now=self._now(), dart_rows=rows)
                 if f["kind"] == "top_cap_filing_missing"]
        self.assertEqual(len(found), 1, "한 회사·하루에 경고는 1건이어야 합니다")
        self.assertIn("삼성전자", found[0]["title"])
        self.assertTrue(found[0]["ref"].startswith("dart:삼성전자:2026-12-12"), found[0]["ref"])


class FindingResolveTest(unittest.TestCase):
    """공시 미수집 경고도 글이 올라오면 자동으로 닫혀야 한다(손으로 닫게 두지 않는다)."""

    @classmethod
    def setUpClass(cls) -> None:
        _use_temp_db("finding")
        cls.tmp = Path(tempfile.mkdtemp(prefix="claredex-v89-finding-state-"))
        cls.orig_state = server.COLLECT_STATE_PATH
        server.COLLECT_STATE_PATH = cls.tmp / "collector_state.json"

    @classmethod
    def tearDownClass(cls) -> None:
        server.COLLECT_STATE_PATH = cls.orig_state

    def test_top_cap_finding_resolves_when_post_appears(self) -> None:
        now = config.now_kst()
        with db.session() as conn:
            db.upsert_findings(conn, [{"kind": "top_cap_filing_missing", "severity": "A",
                                       "title": "시총 상위 공시 미수집 — NAVER",
                                       "detail": "NAVER 공시가 없습니다.",
                                       "ref": "dart:NAVER:2026-12-12"}],
                               day=now.strftime("%Y-%m-%d"))
            posts = [{"id": 1, "title": "NAVER 유상증자결정",
                      "verified_at": db.config.iso_kst(now - timedelta(hours=1)),
                      "published_at": db.config.iso_kst(now - timedelta(hours=1)),
                      "card": None, "event_id": None}]
            resolved = server._resolve_covered_findings(conn, posts, now)
            self.assertGreaterEqual(resolved, 1)
            open_rows = db.list_findings(conn, status="open", limit=50)
            self.assertFalse([f for f in open_rows if "NAVER" in str(f.get("title"))])

    def test_legacy_rcept_ref_also_resolves(self) -> None:
        now = config.now_kst()
        with db.session() as conn:
            db.upsert_findings(conn, [{"kind": "top_cap_filing_missing", "severity": "A",
                                       "title": "시총 상위 공시 미수집 — SK하이닉스",
                                       "detail": "SK하이닉스 공시가 없습니다.",
                                       "ref": "dart:20261211000999"},
                                      ], day=now.strftime("%Y-%m-%d"))
            posts = [{"id": 2, "title": "SK하이닉스 잠정실적",
                      "verified_at": db.config.iso_kst(now - timedelta(hours=2)),
                      "published_at": db.config.iso_kst(now - timedelta(hours=2)),
                      "card": None, "event_id": None}]
            server._resolve_covered_findings(conn, posts, now)
            open_rows = db.list_findings(conn, status="open", limit=50)
            self.assertFalse([f for f in open_rows if "SK하이닉스" in str(f.get("title"))])


class CollectJobStateTest(unittest.TestCase):
    """실행 중 표시가 파일로 살아남고, 오래된 실행은 '중단'으로 풀리는가."""

    @classmethod
    def setUpClass(cls) -> None:
        _use_temp_db("job")
        cls.tmp = Path(tempfile.mkdtemp(prefix="claredex-v89-job-"))
        cls.orig_job = server.COLLECT_JOB_PATH
        cls.orig_state = server.COLLECT_STATE_PATH
        server.COLLECT_JOB_PATH = cls.tmp / "collector_job.json"
        server.COLLECT_STATE_PATH = cls.tmp / "collector_state.json"

    @classmethod
    def tearDownClass(cls) -> None:
        server.COLLECT_JOB_PATH = cls.orig_job
        server.COLLECT_STATE_PATH = cls.orig_state

    def tearDown(self) -> None:
        server.write_collect_job(None)
        with server._collect_lock:
            server._collect_job = {"running": False, "started_at": None, "trigger": None}

    def test_running_job_file_is_visible(self) -> None:
        server.write_collect_job({"running": True, "started_at": "2026-12-12T14:05:00+09:00",
                                       "started_ts": time.time() - 5, "trigger": "cron", "source": "cron"})
        view = server.collect_job_view()
        self.assertTrue(view["running"])
        self.assertEqual(view["source"], "cron")
        self.assertFalse(view["stale"])
        self.assertIsInstance(view["elapsed_s"], int)

    def test_stale_job_is_not_running(self) -> None:
        old = time.time() - (server.COLLECT_STALE_SECONDS + 60)
        server.write_collect_job({"running": True, "started_at": "2026-12-12T10:00:00+09:00",
                                       "started_ts": old, "trigger": "cron", "source": "cron"})
        view = server.collect_job_view()
        self.assertFalse(view["running"], "죽은 실행이 새 수집을 영원히 막으면 안 됩니다")
        self.assertTrue(view["stale"])

    def test_recover_clears_previous_process_job(self) -> None:
        server.write_collect_job({"running": True, "started_at": "2026-12-12T10:00:00+09:00",
                                       "started_ts": time.time(), "trigger": "admin", "source": "admin"})
        server.recover_collect_job()
        saved = json.loads((self.tmp / "collector_job.json").read_text(encoding="utf-8"))
        self.assertFalse(saved["running"])
        self.assertIn("interrupted_at", saved)


class CollectorLockTest(unittest.TestCase):
    def test_lock_blocks_second_run_and_stale_lock_is_reclaimed(self) -> None:
        import collector

        tmp = Path(tempfile.mkdtemp(prefix="claredex-v89-lock-"))
        orig = collector.COLLECT_LOCK_PATH
        collector.COLLECT_LOCK_PATH = tmp / "collector.lock"
        try:
            self.assertTrue(collector.acquire_run_lock())
            self.assertFalse(collector.acquire_run_lock(), "동시 실행은 한 번만 돌아야 합니다")
            # 오래된 락(=죽은 실행)은 회수한다
            os.utime(collector.COLLECT_LOCK_PATH,
                     (time.time() - collector.COLLECT_LOCK_STALE_SECONDS - 60,) * 2)
            self.assertTrue(collector.acquire_run_lock())
        finally:
            collector.release_run_lock()
            collector.COLLECT_LOCK_PATH = orig
        self.assertIsNone(collector.run_lock_age())

    def test_lock_from_dead_process_is_reclaimed(self) -> None:
        """죽은 프로세스가 남긴 락은 나이를 기다리지 않고 바로 회수한다.

        (예전에는 이 락 때문에 어드민이 ‘실행 중’에서 멈춰 새 수집을 거부했다.)
        """
        tmp = Path(tempfile.mkdtemp(prefix="claredex-v89-lock2-"))
        orig = collector.COLLECT_LOCK_PATH
        collector.COLLECT_LOCK_PATH = tmp / "collector.lock"
        try:
            collector.COLLECT_LOCK_PATH.write_text(
                json.dumps({"pid": 999999, "started_at": "2026-12-12T14:00:00+09:00"}),
                encoding="utf-8")
            self.assertTrue(collector.acquire_run_lock(), "죽은 실행의 락이 새 수집을 막았습니다")
            saved = json.loads(collector.COLLECT_LOCK_PATH.read_text(encoding="utf-8"))
            self.assertEqual(saved["pid"], os.getpid())
        finally:
            collector.release_run_lock()
            collector.COLLECT_LOCK_PATH = orig


class DraftPromotionTest(unittest.TestCase):
    """카드가 채워져 게이트를 통과한 초안은 공개로 올라가야 한다(초안 무한 누적 방지)."""

    @classmethod
    def setUpClass(cls) -> None:
        _use_temp_db("draft")

    def test_backfill_candidates_include_drafts(self) -> None:
        sql, _ = db._card_backfill_where()
        self.assertIn("'draft'", sql, "초안도 카드 백필 대상이어야 합니다")

    def test_promote_flips_draft_to_published(self) -> None:
        now = config.now_kst()
        with db.session() as conn:
            cur = conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                " verified_at, summary_lines, market_impact, tags, created_at, published_at, status,"
                " review_status, importance) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("삼성전자 단일판매·공급계약체결", "kr-stock", "금감원 DART", "1차",
                 "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261212000077", "h-v89-1",
                 config.iso_kst(now), "[]", "-", "[]", config.iso_kst(now), config.iso_kst(now),
                 "draft", "draft", "A"))
            post_id = int(cur.lastrowid)
            conn.commit()
            self.assertTrue(db.promote_gated_post(conn, post_id))
            row = conn.execute("SELECT status, review_status, reviewed_by FROM posts WHERE id = ?",
                               (post_id,)).fetchone()
            self.assertEqual(row["status"], "published")
            self.assertEqual(row["review_status"], "published")
            self.assertEqual(row["reviewed_by"], "collector")

    def test_old_draft_is_not_promoted(self) -> None:
        old = config.iso_kst(config.now_kst() - timedelta(days=30))
        with db.session() as conn:
            cur = conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                " verified_at, summary_lines, market_impact, tags, created_at, published_at, status,"
                " review_status, importance) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("오래된 초안 공시", "kr-stock", "금감원 DART", "1차",
                 "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261101000011", "h-v89-2",
                 old, "[]", "-", "[]", old, old, "draft", "draft", "B"))
            post_id = int(cur.lastrowid)
            conn.commit()
            self.assertFalse(db.promote_gated_post(conn, post_id))
            status = conn.execute("SELECT status FROM posts WHERE id = ?", (post_id,)).fetchone()[0]
            self.assertEqual(status, "draft")


# --------------------------------------------------------------------- C) 실측

_MEASURE_JS = r"""
() => {
  const vw = document.documentElement.clientWidth;
  const rows = Array.from(document.querySelectorAll('#sourceGrid .source-row'));
  const out = [];
  rows.forEach((row) => {
    const name = row.querySelector('.name');
    const badge = row.querySelector('.badge');
    const label = badge ? badge.querySelector('.src-label') || badge : null;
    const cell = row.parentElement.getBoundingClientRect();
    const b = badge ? badge.getBoundingClientRect() : null;
    const l = label ? label.getBoundingClientRect() : null;
    const n = name ? name.getBoundingClientRect() : null;
    out.push({
      name: name ? name.textContent.trim() : '',
      nameHeight: n ? Math.round(n.height) : 0,
      nameWidth: n ? Math.round(n.width) : 0,
      badgeRight: b ? Math.round(b.right) : 0,
      badgeWidth: b ? Math.round(b.width) : 0,
      labelClipped: !!(label && (label.scrollWidth > label.clientWidth + 1 || l.right > b.right + 1)),
      outsideCard: !!(b && (b.right > cell.right + 1 || b.left < cell.left - 1)),
      outsideViewport: !!(b && b.right > vw + 1),
      text: label ? (label.textContent || '').trim() : '',
    });
  });
  const blog = document.querySelector('.stat-box dd.blog-target');
  const blogBox = blog ? blog.getBoundingClientRect() : null;
  const blogId = blog ? blog.querySelector('.blog-id') : null;
  return {
    vw,
    rows: out,
    blog: blog ? {
      host: (blog.querySelector('.host') || {}).textContent || '',
      id: blogId ? (blogId.textContent || '').trim() : '',
      idClipped: !!(blogId && blogId.scrollWidth > blogId.clientWidth + 1),
      right: Math.round(blogBox.right),
    } : null,
    docOverflow: Math.max(0, document.documentElement.scrollWidth - vw),
  };
}
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class AdminCollectorBrowserTest(unittest.TestCase):
    """1440·390 폭에서 소스 상태 카드가 잘리지 않는지 실제 브라우저로 잰다."""

    @classmethod
    def setUpClass(cls) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            raise unittest.SkipTest(f"playwright 없음: {exc}")
        extra = [p for p in ("/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",) if Path(p).is_dir()]
        if extra:
            os.environ["LD_LIBRARY_PATH"] = ":".join(extra + [os.environ.get("LD_LIBRARY_PATH") or ""])

        cls.tmp = Path(tempfile.mkdtemp(prefix="claredex-v89-ui-"))
        _use_temp_db("ui")
        os.environ["ADMIN_PASSWORD"] = ADMIN_PASSWORD
        os.environ["CLAREDEX_ADMIN_AUTH_FILE"] = str(cls.tmp / "admin_auth.json")
        os.environ["CLAREDEX_ADMIN_AUDIT_FILE"] = str(cls.tmp / "audit.jsonl")
        os.environ["CLAREDEX_ADMIN_TOTP_FILE"] = str(cls.tmp / "admin_totp.json")
        server.COLLECT_STATE_PATH = cls.tmp / "collector_state.json"
        server.COLLECT_JOB_PATH = cls.tmp / "collector_job.json"
        server.COLLECT_STATE_PATH.write_text(json.dumps({
            "last_run_at": config.iso_kst(),
            "started_at": config.iso_kst(),
            "trigger": "cron", "ok": True, "duration_s": 41.5,
            "new_posts": 3, "total_posts": 882, "drafts_created": 2,
            "source_status": {"fed": "ok (5)", "ecos": "no-key: ECOS_API_KEY 미설정",
                              "shock": LONG_SHOCK},
        }, ensure_ascii=False), encoding="utf-8")
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.httpd = server.serve(port=cls.port, host="127.0.0.1")
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        time.sleep(0.5)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.httpd.shutdown()
        except Exception:  # noqa: BLE001
            pass

    def _measure(self, width: int, height: int) -> dict:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": width, "height": height})
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.goto(self.base + "/admin/", wait_until="domcontentloaded")
            page.fill("#password", ADMIN_PASSWORD)
            page.click("#loginBtn")
            page.wait_for_selector("#appView:not([hidden])", timeout=20000)
            page.goto(self.base + "/admin/#system", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            data = page.evaluate(_MEASURE_JS)
            data["errors"] = [e for e in errors if "ERR_EMPTY_RESPONSE" not in e]
            browser.close()
            return data

    def test_desktop_1440(self) -> None:
        data = self._measure(1440, 900)
        self.assertEqual(data["docOverflow"], 0)
        self.assertFalse(data["errors"], data["errors"])
        shock = next(r for r in data["rows"] if r["name"] == "급변 속보")
        self.assertTrue(shock["text"].startswith("대기 ·"), shock["text"])
        self.assertNotIn("fng_fear", shock["text"])
        self.assertNotIn("2026-12-12T", shock["text"])
        self.assertFalse(shock["labelClipped"], "긴 상태 문구가 잘렸습니다")
        self.assertFalse(shock["outsideCard"], "배지가 카드 밖으로 나갔습니다")
        self.assertFalse(shock["outsideViewport"])
        self.assertGreaterEqual(shock["nameWidth"], 40, "제목이 세로로 짜부라졌습니다")
        self.assertLessEqual(shock["nameHeight"], 40, "제목이 여러 줄로 찌그러졌습니다")
        self.assertEqual(data["blog"]["host"], "blog.naver.com")
        self.assertTrue(data["blog"]["id"])
        self.assertFalse(data["blog"]["idClipped"], "블로그 아이디가 중간에서 끊겼습니다")

    def test_mobile_390(self) -> None:
        data = self._measure(390, 844)
        self.assertEqual(data["docOverflow"], 0)
        self.assertFalse(data["errors"], data["errors"])
        for row in data["rows"]:
            self.assertFalse(row["outsideCard"], f"{row['name']} 배지가 카드 밖으로 나갔습니다")
            self.assertFalse(row["outsideViewport"], f"{row['name']} 배지가 화면을 넘었습니다")
            self.assertFalse(row["labelClipped"], f"{row['name']} 상태 문구가 잘렸습니다")
            self.assertLessEqual(row["nameHeight"], 40, f"{row['name']} 제목이 세로로 찌그러졌습니다")
        shock = next(r for r in data["rows"] if r["name"] == "급변 속보")
        self.assertIn("직전 지수 5", shock["text"])


if __name__ == "__main__":
    unittest.main()
