"""PR #40 — P0 컴플라이언스 · 시뮬레이터 예시 표기 · 공포탐욕 재발행 중단 · D-day SSR · gzip · 공개 API 정리.

검사 항목
- 유사투자자문업 3종 고지 박스 미노출(2026-12-02 제거, 운영자가 직접 문구를 넣을 예정) · 일반 정보 고지 유지
- '이 발표 해석 물어보기' 등 금지 문구 부재 · t.me/claredex_kr 버튼 문구 통일
- 3초 비상벨 시뮬레이터 [예시] 배지 · '실제 시세가 아닌 예시 화면입니다'
- 공포탐욕: 구간(15 이하 · 75 이상)이 바뀐 날만 발행 · 같은 구간 유지 시 재발행 없음
- 기존 중복 글(id 98·1138) 숨김 마이그레이션
- D-00 00:00:00 자리표시자 대신 서버가 계산한 D-day
- Accept-Encoding: gzip → HTML·JSON·CSS·JS 압축 + Vary
- 공개 API(/api/posts·프리로드)에서 quality_flags·source_hash 미노출 (운영자 응답은 유지)

실행:
    python3 -m pytest tests/test_p0_compliance_perf.py -q      (레포 루트에서)
"""
from __future__ import annotations

import gzip
import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import collector  # noqa: E402
import config  # noqa: E402
import content  # noqa: E402
import db  # noqa: E402
import server  # noqa: E402

HUMAN_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/140.0.0.0 Mobile Safari/537.36")

NOTICE = ("웨일파트너스(유사투자자문업 신고 준비 중 · 정식 금융투자업자 아님) · "
          "1:1 개별 투자상담 및 자금운용 불가 · 원금 손실 가능하며 투자 판단과 손실은 투자자 본인에게 귀속됩니다.")
SUPPORT_LABEL = "고객지원(가입·알림 설정·오류 문의 · 투자 상담 불가)"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _get(url: str, *, gzip_ok: bool = True, timeout: float = 10.0):
    headers = {"Accept": "*/*", "User-Agent": HUMAN_UA}
    if gzip_ok:
        headers["Accept-Encoding"] = "gzip"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        head = dict(resp.headers)
        if head.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return resp.status, head, raw


class ComplianceMarkupTest(unittest.TestCase):
    """정적 마크업 — 3종 고지 위치 · 금지 문구 · 예시 표기."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        cls.signup = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")

    def test_legal_notices_present_everywhere(self) -> None:
        # 2026-12-05 P0-7(G0 승인): 3종 고지를 홈·가입에 넣는다. 신고 상태를 단정하는 옛 표현은 쓰지 않는다.
        for label, html in (("홈", self.index), ("가입", self.signup)):
            for line in config.LEGAL_NOTICES:
                self.assertIn(line, html, f"{label}에 3종 고지 누락: {line[:20]}")
        self.assertNotIn("신고 준비", self.index)
        self.assertNotIn("신고 예정", self.index)
        self.assertNotIn("신고 준비", self.signup)
        self.assertNotIn("compliance-notice", self.index)
        self.assertNotIn("compliance-notice", self.signup)
        self.assertNotIn('id="complianceNotice"', self.index)
        self.assertNotIn('id="signupCompliance"', self.signup)
        pro_block = self.index.split('class="plan-col pro"', 1)[-1].split("</section>", 1)[0]
        self.assertNotIn(NOTICE, pro_block, "Pro 카드 안 고지 박스")
        # 일반 정보 고지(투자 권유 아님)는 그대로 남는다
        self.assertIn("클레어덱스가 제공하는 모든 정보는", self.index)
        self.assertIn("클레어덱스가 제공하는 모든 정보는", self.signup)

    def test_banned_phrases_removed(self) -> None:
        for text, name in ((self.index, "index"), (self.signup, "signup")):
            self.assertNotIn("이 발표 해석 물어보기", text, name)
            self.assertNotIn("이 발표 해석까지 직접 물어보세요", text, name)

    def test_support_buttons_unified(self) -> None:
        # v102 단방향 정보 제공 — 1:1 문의(텔레그램 고객지원) 버튼을 공개 화면에서 걷어내고,
        # 행정 문의는 사업자 이메일(whalepartners38@gmail.com) 하나로 통일한다.
        self.assertNotIn(SUPPORT_LABEL, self.index)
        self.assertNotIn(SUPPORT_LABEL, self.signup)
        self.assertNotIn("t.me/claredex_kr", self.index)
        self.assertNotIn("t.me/claredex_kr", self.signup)
        self.assertIn("whalepartners38@gmail.com", self.index)
        self.assertIn("whalepartners38@gmail.com", self.signup)

    def test_simulator_example_badge(self) -> None:
        self.assertIn("3초 비상벨, 이런 모양으로 옵니다", self.index)
        self.assertNotIn("실제로 이렇게 옵니다", self.index)
        self.assertIn('id="simSampleBadge"', self.index)
        self.assertIn("[예시]", self.index)
        self.assertIn("실제 시세가 아닌 예시 화면입니다", self.index)

    def test_style_supports_simulator_badge(self) -> None:
        css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")
        self.assertNotIn(".compliance-notice", css)
        self.assertIn(".sim-sample", css)
        self.assertIn(".sim-disclaimer", css)


class RenderSsrTest(unittest.TestCase):
    """SSR — D-day 실값 · 고지 노출."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.dir = Path("/tmp") / f"claredex-p0-ssr-{id(cls)}"
        cls.dir.mkdir(exist_ok=True)
        cls.patch = mock.patch.object(config, "DB_PATH", cls.dir / "ssr.db")
        cls.patch.start()
        db.init_db()
        cls.html = None

    @classmethod
    def tearDownClass(cls) -> None:
        cls.patch.stop()
        for path in cls.dir.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            cls.dir.rmdir()
        except OSError:
            pass

    def _render(self) -> str:
        source = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        preload = server.build_home_preload()
        return server.render_home_html(source, preload)

    def test_no_placeholder_and_real_dday(self) -> None:
        html = self._render()
        self.assertNotIn("D-00 00:00:00", html)
        self.assertIn('id="cdClock"', html)
        import re
        clock = re.search(r'id="cdClock">([^<]*)<', html)
        self.assertIsNotNone(clock)
        value = clock.group(1)
        self.assertTrue(value.startswith("D-") or value == "발표 완료", value)
        if value.startswith("D-"):
            self.assertRegex(value, r"^D-\d{2} \d{2}:\d{2}:\d{2}$")
            self.assertNotEqual(value, "D-00 00:00:00")

    def test_notice_block_absent_after_ssr(self) -> None:
        html = self._render()
        self.assertNotIn(NOTICE, html)
        self.assertIn("[예시]", html)

    def test_dday_text_helpers(self) -> None:
        from datetime import timedelta
        target = (config.now_kst() + timedelta(days=2, hours=3, minutes=4, seconds=5)).isoformat()
        text = server._dday_text(target)
        self.assertRegex(text, r"^D-02 03:04:0\d$")
        past = (config.now_kst() - timedelta(hours=1)).isoformat()
        self.assertEqual(server._dday_text(past), "발표 완료")


class BraveFortuneTest(unittest.TestCase):
    """공포탐욕 — 구간이 바뀐 날만 발행."""

    def setUp(self) -> None:
        self.dir = Path("/tmp") / f"claredex-p0-fng-{id(self)}"
        self.dir.mkdir(exist_ok=True)
        self.db_patch = mock.patch.object(config, "DB_PATH", self.dir / "fng.db")
        self.db_patch.start()
        self.state_patch = mock.patch.object(collector, "FNG_STATE_PATH", self.dir / "fng_state.json")
        self.state_patch.start()
        db.init_db()
        self.conn = db.connect()

    def tearDown(self) -> None:
        self.conn.close()
        self.state_patch.stop()
        self.db_patch.stop()
        for path in self.dir.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            self.dir.rmdir()
        except OSError:
            pass

    @staticmethod
    def _item(day: str, value: int, label: str = "중립", prev: int | None = None) -> dict:
        item = {"key": "fear_greed", "label": "공포탐욕", "value": value,
                "display": f"{value} · {label}", "source": "Alternative.me",
                "as_of": f"{day}T09:00:00+09:00",
                "source_url": "https://api.alternative.me/fng/?limit=1"}
        if prev is not None:
            item["prev_value"] = prev
        return item

    def _signal(self, day: str, value: int, rule_id: str = "fng_fear") -> dict:
        return {"rule": {"id": rule_id, "kind": "fng", "item": "fear_greed", "field": "value",
                         "op": "<=" if rule_id == "fng_fear" else ">=",
                         "threshold": 15 if rule_id == "fng_fear" else 75},
                "item": self._item(day, value, "극단적 공포" if rule_id == "fng_fear" else "극단적 탐욕"),
                "observed": float(value), "values": {"fear_greed": float(value)}}

    def test_band_classification(self) -> None:
        self.assertEqual(collector.fng_band(15), "fear")
        self.assertEqual(collector.fng_band(16), "neutral")
        self.assertEqual(collector.fng_band(75), "greed")
        self.assertEqual(collector.fng_band(None), "")

    def test_first_observation_publishes_then_hold_skips(self) -> None:
        # 1일차: 상태 없음 → 첫 관측은 발행
        self.assertEqual(collector.fng_transition(self._item("2026-11-20", 20))[0], "")
        collector.save_fng_state(20, "2026-11-20", "neutral")
        # 2일차: 중립 → 15 이하 진입 = 발행
        self.assertEqual(collector.fng_transition(self._item("2026-11-21", 12))[0], "enter_fear")
        collector.save_fng_state(12, "2026-11-21", "fear",
                                 prev={"value": 20, "day": "2026-11-20", "band": "neutral"})
        # 3일차: 같은 구간(9) = 재발행 없음
        self.assertEqual(collector.fng_transition(self._item("2026-11-22", 9))[0], "hold")
        kept, skipped = collector.filter_shock_signals(self.conn, [self._signal("2026-11-22", 9)],
                                                       today="2026-11-22")
        self.assertEqual(kept, [])
        self.assertIn("유지", skipped)

    def test_exit_and_reenter(self) -> None:
        collector.save_fng_state(9, "2026-11-22", "fear",
                                 prev={"value": 12, "day": "2026-11-21", "band": "fear"})
        item = self._item("2026-11-23", 23, "공포")
        change, why = collector.fng_transition(item)
        self.assertEqual(change, "exit_fear", why)
        exits = collector.fng_exit_signals({"items": [item], "values": {"fear_greed": 23}})
        self.assertEqual(len(exits), 1)
        self.assertEqual(exits[0]["rule"]["id"], "fng_fear_exit")
        post = content.market_shock_post(exits[0], config.iso_kst())
        self.assertIn("이탈", post["title"])
        self.assertEqual(post["category"], "coin")
        # 이탈 뒤 같은 중립 구간이 이어지면 다시 발행하지 않는다.
        collector.save_fng_state(23, "2026-11-23", "neutral",
                                 prev={"value": 9, "day": "2026-11-22", "band": "fear"})
        self.assertEqual(collector.fng_transition(self._item("2026-11-24", 31))[0], "hold")

    def test_prev_day_value_from_api_is_used_without_state(self) -> None:
        # 상태 파일이 없어도 API 전일 지수로 판단한다.
        self.assertEqual(collector.fng_transition(self._item("2026-11-25", 12, prev=40))[0], "enter_fear")
        self.assertEqual(collector.fng_transition(self._item("2026-11-25", 30, prev=40))[0], "hold")

    def test_record_observation_keeps_previous_band(self) -> None:
        collector.save_fng_state(20, "2026-11-20", "neutral")
        collector.record_fng_observation({"items": [self._item("2026-11-21", 12)]}, conn=None)
        state = collector.load_fng_state()
        self.assertEqual(state["band"], "fear")
        self.assertEqual(state["day"], "2026-11-21")
        self.assertEqual(state["prev"]["band"], "neutral")

    def test_same_index_day_not_republished(self) -> None:
        collector.save_fng_state(12, "2026-11-22", "fear",
                                 prev={"value": 20, "day": "2026-11-21", "band": "neutral"})
        post = content.market_shock_post(self._signal("2026-11-22", 12), config.iso_kst())
        post["created_at"] = config.iso_kst()
        post["is_member_early"] = False
        post_id, created = db.insert_post(self.conn, post)
        self.assertTrue(created)
        kept, skipped = collector.filter_shock_signals(self.conn, [self._signal("2026-11-22", 12)],
                                                       today="2026-11-22")
        self.assertEqual(kept, [])
        self.assertIn("이미 발행", skipped)


class DuplicateCleanupTest(unittest.TestCase):
    """기존 중복 글(98·1138) 숨김 — 최신 1건만 공개."""

    def setUp(self) -> None:
        self.dir = Path("/tmp") / f"claredex-p0-dup-{id(self)}"
        self.dir.mkdir(exist_ok=True)
        self.patch = mock.patch.object(config, "DB_PATH", self.dir / "dup.db")
        self.patch.start()
        db.init_db()
        self.conn = db.connect()

    def tearDown(self) -> None:
        self.conn.close()
        self.patch.stop()
        for path in self.dir.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            self.dir.rmdir()
        except OSError:
            pass

    def _insert(self, post_id: int, title: str, day: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO posts (id, title, category, source_name, source_grade, source_url,"
            " source_hash, verified_at, published_at, summary_lines, market_impact, tags, created_at,"
            " status, importance) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (post_id, title, "coin", "Alternative.me", "시장 데이터",
             f"https://api.alternative.me/fng/?limit=1#claredex-shock-{day}-fng_fear",
             f"test-dup-{post_id}", f"{day}T09:05:00+09:00", f"{day}T09:00:00+09:00",
             json.dumps(["a", "b", "c"], ensure_ascii=False), "심리", json.dumps(["공포탐욕지수"], ensure_ascii=False),
             config.iso_kst(), "published", "A"),
        )
        self.conn.commit()

    def test_hide_old_duplicates(self) -> None:
        self._insert(98, "공포탐욕지수 12 — 15 이하 진입", "2026-11-30")
        self._insert(1138, "공포탐욕지수 12 — 15 이하 진입 (재발행)", "2026-11-30")
        hidden = db.hide_duplicate_shock_posts(self.conn)
        self.conn.commit()
        self.assertIn(98, hidden)
        rows = {r["id"]: r["status"] for r in self.conn.execute("SELECT id, status FROM posts")}
        self.assertEqual(rows[1138], "published")
        self.assertEqual(rows[98], "hidden")
        # 멱등: 다시 실행해도 더 숨기지 않는다.
        self.assertEqual(db.hide_duplicate_shock_posts(self.conn), [])

    def test_different_days_both_stay(self) -> None:
        self._insert(201, "공포탐욕지수 12 — 15 이하 진입", "2026-11-29")
        self._insert(202, "공포탐욕지수 10 — 15 이하 진입", "2026-11-30")
        self.assertEqual(db.hide_duplicate_shock_posts(self.conn), [])
        rows = {r["id"]: r["status"] for r in self.conn.execute("SELECT id, status FROM posts")}
        self.assertEqual((rows[201], rows[202]), ("published", "published"))


class PublicApiFieldsTest(unittest.TestCase):
    """공개 API·프리로드에서 내부 필드 제거."""

    def setUp(self) -> None:
        self.dir = Path("/tmp") / f"claredex-p0-api-{id(self)}"
        self.dir.mkdir(exist_ok=True)
        self.patch = mock.patch.object(config, "DB_PATH", self.dir / "api.db")
        self.patch.start()
        db.init_db()
        with db.session() as conn:
            conn.execute(
                "INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,"
                " verified_at, summary_lines, market_impact, tags, created_at, status, importance,"
                " quality_flags, quality_score) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("P0 필드 노출 확인용 공시", "us-stock", "미 SEC EDGAR", "1차 공식",
                 "https://www.sec.gov/p0-example", "p0-hash-secret", config.iso_kst(),
                 json.dumps(["요약1", "요약2", "요약3"], ensure_ascii=False), "영향",
                 json.dumps(["NVDA"], ensure_ascii=False), config.iso_kst(), "published", "S",
                 json.dumps(["template_boilerplate"], ensure_ascii=False), 55),
            )
            conn.commit()

    def tearDown(self) -> None:
        self.patch.stop()
        for path in self.dir.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            self.dir.rmdir()
        except OSError:
            pass

    def test_preload_strips_internal_fields(self) -> None:
        preload = server.build_home_preload()
        self.assertTrue(preload["posts"])
        for post in preload["posts"]:
            self.assertNotIn("quality_flags", post)
            self.assertNotIn("source_hash", post)
            self.assertNotIn("quality_score", post)

    def test_admin_helper_keeps_internal_fields(self) -> None:
        with db.session() as conn:
            post = db.list_posts(conn, limit=1)[0]
        admin = server._admin_post_json(post)
        self.assertIn("quality_flags", admin)
        self.assertIn("source_hash", admin)
        public = server._public_post_json(post)
        self.assertNotIn("quality_flags", public)
        self.assertNotIn("source_hash", public)


class HttpGzipTest(unittest.TestCase):
    """실제 서버 — gzip 압축 · D-day · 공개 API 필드."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='compliance-test-password'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(120):
            if cls.proc.poll() is not None:
                break
            try:
                status, _, _ = _get(cls.base + "/api/health", timeout=1.5)
                if status == 200:
                    cls.ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            cls.proc.kill()

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("테스트 서버가 뜨지 않았습니다")

    def test_home_html_gzip(self) -> None:
        status, head, raw = _get(self.base + "/", gzip_ok=True)
        self.assertEqual(status, 200)
        self.assertEqual(head.get("Content-Encoding"), "gzip")
        self.assertIn("accept-encoding", (head.get("Vary") or "").lower())
        html = raw.decode("utf-8", "replace")
        self.assertIn("<!doctype html", html.lower())
        self.assertNotIn("D-00 00:00:00", html)
        self.assertIn("[예시]", html)
        self.assertNotIn(NOTICE, html)

    def test_identity_when_not_requested(self) -> None:
        status, head, raw = _get(self.base + "/", gzip_ok=False)
        self.assertEqual(status, 200)
        self.assertNotEqual(head.get("Content-Encoding"), "gzip")
        self.assertTrue(raw.startswith(b"<!doctype") or raw.startswith(b"<!DOCTYPE"))

    def test_json_css_js_gzip(self) -> None:
        for path, token in (("/api/posts?limit=5", "application/json"),
                            ("/assets/style.css", "text/css"),
                            ("/assets/app.js", "javascript")):
            status, head, raw = _get(self.base + path, gzip_ok=True)
            self.assertEqual(status, 200, path)
            self.assertEqual(head.get("Content-Encoding"), "gzip", path)
            self.assertIn(token, head.get("Content-Type") or "", path)
            self.assertIn("accept-encoding", (head.get("Vary") or "").lower(), path)
            self.assertTrue(raw, path)

    def test_public_api_hides_internal_fields(self) -> None:
        status, _, raw = _get(self.base + "/api/posts?limit=5", gzip_ok=True)
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("utf-8"))
        self.assertTrue(payload.get("posts"))
        for post in payload["posts"]:
            self.assertNotIn("quality_flags", post)
            self.assertNotIn("source_hash", post)


if __name__ == "__main__":
    unittest.main()
