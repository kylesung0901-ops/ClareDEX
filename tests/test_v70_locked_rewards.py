"""v70 — 잠금 보상 2종(파생지표 과거 사례 · 개별 글 과거 사례) 검증.

핵심 원칙을 그대로 시험한다.
  1) 비회원 HTML·API 응답에는 잠긴 실제 사례 수치·목록이 한 글자도 없다.
  2) 로그인 세션에서는 같은 자리에 실제 계산값이 열린다.
  3) 값은 실제 과거 기록으로만 계산하고, 표본이 3건 미만이면 만들지 않는다.
  4) 새 문구는 금지어(매수·매도·목표가·보장·호재/악재) 검사를 통과한다.

실행:
    python3 -m pytest tests/test_v70_locked_rewards.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import content  # noqa: E402
import db  # noqa: E402
import history_insights  # noqa: E402
import p2  # noqa: E402
import server  # noqa: E402

HUMAN_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/140.0.0.0 Mobile Safari/537.36")

# 테스트용 '실제처럼 생긴' 수치 — 비회원 응답에 이 값이 나오면 실패다.
FAKE_MEDIAN = -12.34
FAKE_MIN = -23.45
FAKE_MAX = 6.78
FAKE_CASES = [
    {"date": "2026-11-28", "fng": 10, "change": -9.87, "recovered": True, "peak": 0.82, "low": -9.87},
    {"date": "2026-11-19", "fng": 10, "change": 3.21, "recovered": True, "peak": 4.0, "low": -1.2},
]
FAKE_INSIGHT = {
    "ok": True,
    "as_of": "",  # 테스트에서 채운다
    "fng": 6.0,
    "fng_day": "2026-12-07",
    "band": {"low": 0, "high": 10, "label": "극단적 공포", "range": "10 이하"},
    "n": 7,
    "median": FAKE_MEDIAN,
    "min": FAKE_MIN,
    "max": FAKE_MAX,
    "up": 3,
    "down": 4,
    "flat": 0,
    "recovered": 4,
    "period": "2025-11-03~2026-12-07",
    "series": "업비트 일봉 종가",
    "cases": FAKE_CASES,
    "note": "과거 사례이며 미래를 예측하지 않습니다",
}


def _post(post_id: int, title: str, day: str, *, category: str = "kr-stock",
          topic: str = "kr-filing", assets: list[str] | None = None,
          tags: list[str] | None = None, status: str = "published") -> dict:
    return dict(
        id=post_id, title=title, category=category, source_name="금감원 DART",
        source_grade="1차 공식", source_url=f"https://dart.fss.or.kr/{post_id}",
        source_hash=content.sha256_url(f"https://dart.fss.or.kr/{post_id}"),
        verified_at=f"{day}T10:00:00+09:00", published_at=f"{day}T10:00:00+09:00",
        created_at=f"{day}T10:00:00+09:00", summary_lines=[title], market_impact="확인할 것",
        tags=tags or ["국내주식", "공시", "코스닥"], topic=topic, importance="A",
        conclusion=title, key_numbers=[], affected_assets=assets or ["가상전자"],
        status=status, card=None, card_version=None, image_path=None,
    )


class MarketInsightTest(unittest.TestCase):
    """공포탐욕 구간 → 그 뒤 7일 변동 (순수 계산)."""

    def _rows(self) -> list[tuple[str, float]]:
        # 공포탐욕 5(극단적 공포)는 5·12·19일 — 7일 뒤 일봉이 모두 있는 날만 표본이 된다.
        rows = [(f"2026-01-{d:02d}", 5.0 if d in (5, 12, 19) else 60.0) for d in range(1, 31)]
        return rows

    def _closes(self) -> dict[str, float]:
        closes = {}
        for d in range(1, 31):
            base = 1_000_000 + d * 1_000
            closes[f"2026-01-{d:02d}"] = float(base)
        return closes

    def test_band_boundaries_match_collector(self) -> None:
        self.assertEqual(history_insights.fng_band(0)[:2], (0, 10))
        self.assertEqual(history_insights.fng_band(10)[:2], (0, 10))
        self.assertEqual(history_insights.fng_band(11)[:2], (11, 25))
        self.assertEqual(history_insights.fng_band(75)[:2], (56, 75))
        self.assertEqual(history_insights.fng_band(76)[:2], (76, 100))
        self.assertEqual(history_insights.fng_band(6)[2], "극단적 공포")

    def test_computes_only_with_three_or_more_samples(self) -> None:
        rows = self._rows()
        closes = self._closes()
        insight = history_insights.compute_market_insight(rows, closes, current=5)
        self.assertIsNotNone(insight)
        self.assertEqual(insight["n"], 3)          # 10·20·30일 중 7일 뒤가 있는 날
        self.assertIn("median", insight)
        self.assertLessEqual(len(insight["cases"]), 5)
        # 표본이 3건 미만이면 통계를 만들지 않는다.
        fewer = [(d, v) for d, v in rows if d <= "2026-01-12"]
        self.assertIsNone(history_insights.compute_market_insight(fewer, closes, current=5))

    def test_summary_has_no_locked_numbers_for_guest(self) -> None:
        summary = history_insights.market_insight_summary(FAKE_INSIGHT, 6)
        text = json.dumps(summary, ensure_ascii=False)
        for value in (FAKE_MEDIAN, FAKE_MIN, FAKE_MAX):
            self.assertNotIn(str(value), text)
        for case in FAKE_CASES:
            self.assertNotIn(case["date"], text)
        self.assertIn("7회", summary["teaser"])   # 횟수는 미리보기용으로 허용
        self.assertTrue(summary["cta"].startswith("휴대폰 인증"))


class CaseBuilderTest(unittest.TestCase):
    """같은 유형의 과거 글 → 1일·3일 실제 흐름."""

    def _closes(self, days: list[str]) -> dict[str, float]:
        return {day: 100.0 + i * 10 for i, day in enumerate(sorted(days))}

    def test_same_asset_cases_come_first(self) -> None:
        current = _post(99, "삼성전자 공급계약", "2026-03-10", assets=["삼성전자"])
        same = _post(10, "삼성전자 수주", "2026-01-05", assets=["삼성전자"])
        other = _post(11, "다른회사 수주", "2026-01-06", assets=["다른회사"])
        days = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]
        closes = self._closes(days)

        def loader(kind: str, symbol: str) -> dict[str, float]:
            return closes

        cases = history_insights.build_cases(current, [same, other], limit=3, close_loader=loader)
        # 같은 자산 사례가 먼저 오고, 같은 유형의 다른 회사 사례는 '시장 대표'로 뒤에 붙는다.
        self.assertEqual([c["post_id"] for c in cases], [10, 11])
        self.assertFalse(cases[0]["proxy"])
        self.assertTrue(cases[1]["proxy"])

    def test_proxy_is_flagged_not_pretended(self) -> None:
        current = _post(99, "가상전자 공급계약", "2026-03-10", assets=["가상전자"], tags=["코스닥"])
        past = _post(10, "다른회사 공급계약", "2026-01-05", assets=["다른회사"],
                     topic="kr-filing", tags=["코스닥"])
        days = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
        closes = self._closes(days)
        cases = history_insights.build_cases(current, [past], limit=3,
                                             close_loader=lambda k, s: closes)
        self.assertEqual(len(cases), 1)
        self.assertTrue(cases[0]["proxy"])
        self.assertEqual(cases[0]["asset"], "KOSDAQ")
        self.assertAlmostEqual(cases[0]["d1"], 10.0)

    def test_future_posts_are_not_cases(self) -> None:
        current = _post(99, "가상전자", "2026-01-01", assets=["가상전자"])
        later = _post(10, "가상전자", "2026-02-01", assets=["가상전자"])
        closes = {f"2026-02-0{d}": 100.0 + d for d in range(1, 5)}
        self.assertEqual(history_insights.build_cases(current, [later],
                                                      close_loader=lambda k, s: closes), [])


class RenderTest(unittest.TestCase):
    """SSR — 비회원 응답에는 수치가 없고, 회원 응답에는 있다."""

    def test_deriv_card_guest_vs_member(self) -> None:
        summary = history_insights.market_insight_summary(FAKE_INSIGHT, 6)
        guest = server._ssr_deriv_insight(p2.GUEST, summary, FAKE_INSIGHT, kimp=4.05)
        member = server._ssr_deriv_insight(p2.MEMBER, summary, FAKE_INSIGHT, kimp=4.05)
        for text in (f"{FAKE_MEDIAN}", f"{FAKE_MIN}", f"{FAKE_MAX}"):
            self.assertNotIn(text, guest)
        self.assertNotIn("2026-11-28", guest)
        self.assertIn("data-locked=\"1\"", guest)
        self.assertIn("signup.html?from=derivatives", guest)
        self.assertIn("next=%2F%23derivatives", guest)
        self.assertIn(f"{FAKE_MEDIAN}", member)
        self.assertIn("2026-11-28", member)
        self.assertIn("data-locked=\"0\"", member)

    def test_post_card_guest_vs_member(self) -> None:
        post = _post(99, "가상전자 공급계약", "2026-03-10")
        cases = [{"post_id": 10, "title": "가상전자 수주", "date": "2026-01-05",
                  "asset": "가상전자", "proxy": False, "d1": -3.3, "d3": 9.33,
                  "series": "업비트 일봉 종가"},
                 {"post_id": 11, "title": "다른회사 수주", "date": "2026-01-06",
                  "asset": "KOSDAQ", "proxy": True, "d1": 1.11, "d3": -2.22,
                  "series": "Yahoo Finance 일봉 종가"}]
        guest = server._ssr_post_past_cases(p2.GUEST, post, cases)
        member = server._ssr_post_past_cases(p2.MEMBER, post, cases)
        for text in ("-3.30%", "+9.33%", "+1.11%", "-2.22%", "2026-01-05"):
            self.assertNotIn(text, guest)
        self.assertIn("from=post&next=/p/99", guest)
        for text in ("-3.30%", "+9.33%", "시장 대표 · KOSDAQ", "2026-01-05"):
            self.assertIn(text, member)
        self.assertIn("같은 유형의 과거 사례 2건", member)


class CopyTest(unittest.TestCase):
    """가입 화면 문구·버전·컴플라이언스."""

    def test_signup_has_marketing_line_and_entry_contexts(self) -> None:
        html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        # v85 — 장황한 부연 줄(consent-why)은 카드에서 걱지고 상세는 [보기] 모달로 일원화했다.
        self.assertIn("consent-plain", html)
        self.assertNotIn("consent-why", html)
        self.assertIn("알림 수신 및 이용 안내 동의", html)  # v97: 담백한 한 줄
        self.assertIn("DERIVATIVES · 10초 인증 · FREE", html)
        self.assertIn("POST · 10초 인증 · FREE", html)
        self.assertIn("파생지표 과거 사례 바로 열기", html)

    def test_assets_bumped_to_v70(self) -> None:
        for name in ("index.html", "post.html", "signup.html", "briefing.html"):
            html = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            self.assertIn("20261214v97", html, name)
            self.assertNotIn("20261207v69", html, name)

    def test_new_copy_passes_compliance(self) -> None:
        samples = [
            "지금 구간과 같은 과거 사례 통계",
            "공포탐욕 10 이하 최근 7회, 그 뒤 7일 실제 변동폭 · 출발가 회복 비율 보기",
            "같은 유형의 공시·속보가 나온 뒤 발표일 종가에서 1일·3일, 실제로 어떻게 움직였는지 보기",
            "주가 일봉이 없는 종목은 같은 시장 지수로 표시 · 과거 사례이며 미래를 예측하지 않습니다.",
            "전자책 무료 발송 · S등급 급변 요약 · 맞춤 안내를 위해 필요하며, 원할 때 언제든 수신 거부하실 수 있습니다",
        ]
        for text in samples:
            self.assertEqual(p2.scan_text(text), [], text)
        pages = {name: (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
                 for name in ("index.html", "post.html", "signup.html", "briefing.html")}
        self.assertTrue(p2.scan_notices(pages)["ok"])


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _request(url: str, cookie: str = "", timeout: float = 30.0) -> tuple[int, str]:
    headers = {"Accept": "*/*", "User-Agent": HUMAN_UA}
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


class HttpLockTest(unittest.TestCase):
    """실제 서버 — 비회원 응답 0바이트 · 로그인 후 해제."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="claredex-v70-")
        tmp = Path(cls.tmp.name)
        cls.db_path = tmp / "http.db"
        cls.cache_path = tmp / "history_insights.json"
        cls.secret = "v70-test-session-secret"
        old_db = config.DB_PATH
        config.DB_PATH = cls.db_path
        os.environ["CLAREDEX_SESSION_SECRET"] = cls.secret
        try:
            db.init_db()
            with db.session() as conn:
                user = db.upsert_user(conn, email="v70-http@claredex.test",
                                      phone="010-7700-7701", phone_verified=True,
                                      watchlist=["가상전자"])
                cls.user_id = int(user["id"])
                for post in (_post(1, "가상전자 단일판매 공급계약", "2026-11-03"),
                             _post(2, "가상전자 공급계약 정정", "2026-11-10")):
                    db.insert_post(conn, post)
        finally:
            config.DB_PATH = old_db
        payload = dict(FAKE_INSIGHT, as_of=config.iso_kst())
        cls.cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        cls.cookie = f"claredex_member_session={server.make_member_token(cls.user_id)}"
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env.update({
            "CLAREDEX_DB_PATH": str(cls.db_path),
            "CLAREDEX_SESSION_SECRET": cls.secret,
            "CLAREDEX_HISTORY_CACHE": str(cls.cache_path),
            "CLAREDEX_HISTORY_INSIGHTS": "0",     # 외부 호출 없이 캐시만 쓴다
            "CLAREDEX_MARKET_CACHE": str(tmp / "market_cache.json"),
            "CLAREDEX_EVENT_REMINDERS": "0",
            "CLAREDEX_ALERT_OPS": "0",
            "CLAREDEX_STATS_FETCH": "0",
            "ADMIN_PASSWORD": "v70-admin-pass",
        })
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        cls.ready = False
        for _ in range(160):
            if cls.proc.poll() is not None:
                break
            try:
                if _request(cls.base + "/api/health", timeout=1.5)[0] == 200:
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
        cls.tmp.cleanup()

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("테스트 서버가 뜨지 않았습니다")

    def _assert_no_locked_numbers(self, text: str) -> None:
        for value in (f"{FAKE_MEDIAN}", f"{FAKE_MIN}", f"{FAKE_MAX}", "-9.87", "+3.21"):
            self.assertNotIn(value, text, f"잠긴 수치 {value} 노출")
        for case in FAKE_CASES:
            self.assertNotIn(case["date"], text, "잠긴 사례 날짜 노출")
        self.assertNotIn("deriv-reward-cases", text)
        self.assertNotIn("ppc-case-date", text)

    def test_guest_home_shows_preview_only(self) -> None:
        status, html = _request(self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn("derivReward", html)
        self.assertIn("data-locked=\"1\"", html)
        self.assertIn("from=derivatives", html)
        self._assert_no_locked_numbers(html)

    def test_member_home_shows_real_values(self) -> None:
        status, html = _request(self.base + "/", self.cookie)
        self.assertEqual(status, 200)
        self.assertIn("data-locked=\"0\"", html)
        self.assertIn(f"{FAKE_MEDIAN}", html)
        self.assertIn("2026-11-28", html)

    def test_guest_api_returns_no_values(self) -> None:
        status, body = _request(self.base + "/api/market/history-insights")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["locked"])
        self.assertNotIn("insight", data)
        self.assertNotIn("median", body)
        self.assertNotIn("cases", body)
        self._assert_no_locked_numbers(body)

    def test_member_api_returns_values(self) -> None:
        status, body = _request(self.base + "/api/market/history-insights", self.cookie)
        data = json.loads(body)
        self.assertEqual(status, 200)
        self.assertFalse(data["locked"])
        self.assertEqual(data["insight"]["median"], FAKE_MEDIAN)

    def test_guest_post_has_no_case_numbers(self) -> None:
        status, html = _request(self.base + "/p/1")
        self.assertEqual(status, 200)
        self.assertIn("postPastCases", html)
        self.assertIn("from=post&next=/p/1", html)
        self.assertNotIn("ppc-flow", html)
        status, body = _request(self.base + "/api/posts/1/past-cases")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["locked"])
        self.assertNotIn("cases", data)

    def test_member_post_shows_unlocked_block(self) -> None:
        status, html = _request(self.base + "/p/1", self.cookie)
        self.assertEqual(status, 200)
        self.assertIn("postPastCases", html)
        # 가격 일봉을 끈 테스트라 사례는 0건 — 그래도 '열림'과 정직한 안내가 보여야 한다.
        self.assertIn("열림 · 무료 회원", html)
        self.assertIn("같은 유형의 과거 공시·속보가 아직 3건 미만", html)


if __name__ == "__main__":
    unittest.main()
