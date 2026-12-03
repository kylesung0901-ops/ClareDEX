"""naver_publish.py 테스트 — 발행 후 글 주소 폴링 · 세션 만료 분류 · 실패 진단 메시지.

실행:
    python3 -m pytest tests/test_naver_publish.py -q
    python3 tests/test_naver_publish.py

실제 네이버·브라우저 없이 돈다(Playwright 는 가짜 객체로 대체).
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import naver_publish as np  # noqa: E402

EDITOR = "https://blog.naver.com/cryptobrothers/postwrite"
POST_VIEW = "https://blog.naver.com/PostView.naver?blogId=cryptobrothers&logNo=223456789012"
POST_NUM = "https://blog.naver.com/cryptobrothers/223456789012"
MOBILE_POST = "https://m.blog.naver.com/cryptobrothers/223456789012"
LOGIN = "https://nid.naver.com/nidlogin.login?url=https%3A%2F%2Fblog.naver.com"


class FakePage:
    """wait_for_timeout 마다 다음 URL 로 넘어가는 가짜 페이지."""

    def __init__(self, urls, diagnostics=None, fail_evaluate=False, dialog_message=None):
        self._urls = list(urls) or [""]
        self._index = 0
        self.waits: list[int] = []
        self.screenshots: list[str] = []
        self.diagnostics = diagnostics if diagnostics is not None else {}
        self.fail_evaluate = fail_evaluate
        self.dialog_message = dialog_message
        self.dialog_handlers: list = []

    @property
    def url(self):
        return self._urls[min(self._index, len(self._urls) - 1)]

    def goto(self, *args, **kwargs):
        return None

    def wait_for_timeout(self, ms):
        self.waits.append(ms)
        if self._index < len(self._urls) - 1:
            self._index += 1

    def evaluate(self, script, *args):
        if self.fail_evaluate:
            raise RuntimeError("evaluate 실패")
        return dict(self.diagnostics)

    def screenshot(self, path, **kwargs):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"png")
        self.screenshots.append(str(target))
        return path

    def on(self, event, handler):
        self.dialog_handlers.append((event, handler))
        if event == "dialog" and self.dialog_message is not None:
            handler(FakeDialog(self.dialog_message))


class ClockPage(FakePage):
    """wait_for_timeout 이 가상 시계를 진행시키는 페이지 — 실제로 기다리지 않고 폴링 간격을 검사한다."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.clock = 1_000_000.0

    def wait_for_timeout(self, ms):
        self.clock += ms / 1000
        super().wait_for_timeout(ms)


class FakeDialog:
    def __init__(self, message):
        self.message = message
        self.dismissed = False

    def dismiss(self):
        self.dismissed = True


class FakeContext:
    def __init__(self, page):
        self._page = page

    def grant_permissions(self, *args, **kwargs):
        return None

    def new_page(self):
        return self._page

    def close(self):
        return None


class FakeBrowser:
    def __init__(self, page):
        self._page = page

    def new_context(self, **kwargs):
        return FakeContext(self._page)

    def close(self):
        return None


class FakeChromium:
    def __init__(self, page):
        self._page = page

    def launch(self, **kwargs):
        return FakeBrowser(self._page)


class FakePlaywright:
    def __init__(self, page):
        self.chromium = FakeChromium(page)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class PostUrlTest(unittest.TestCase):
    def test_accepts_postview_and_numeric_post_url(self):
        for url in (POST_VIEW, POST_NUM, MOBILE_POST):
            self.assertTrue(np._is_post_url(url), url)

    def test_rejects_editor_other_blog_and_empty(self):
        for url in ("", EDITOR, "https://blog.naver.com/otherblog/223456789012",
                    "https://blog.naver.com/cryptobrothers", LOGIN):
            self.assertFalse(np._is_post_url(url), url)

    def test_polling_defaults(self):
        self.assertEqual(np.PUBLISH_REDIRECT_TIMEOUT, 15.0)
        self.assertEqual(np.PUBLISH_REDIRECT_INTERVAL, 0.5)


class WaitPublishedUrlTest(unittest.TestCase):
    def test_published_after_redirect(self):
        page = ClockPage([EDITOR, EDITOR, POST_VIEW])
        outcome, url = np._wait_published_url(page, timeout_s=5)
        self.assertEqual(outcome, "published")
        self.assertEqual(url, POST_VIEW)
        self.assertEqual(page.waits, [500, 500])

    def test_published_on_numeric_url_without_postview(self):
        page = ClockPage([EDITOR, POST_NUM])
        outcome, url = np._wait_published_url(page, timeout_s=5)
        self.assertEqual((outcome, url), ("published", POST_NUM))

    def test_login_expired_during_polling(self):
        page = ClockPage([EDITOR, EDITOR, LOGIN])
        outcome, url = np._wait_published_url(page, timeout_s=5)
        self.assertEqual(outcome, "login_expired")
        self.assertIn("nid.naver.com", url)

    def test_timeout_returns_unverified_and_last_url(self):
        page = ClockPage([EDITOR] * 20)
        outcome, url = np._wait_published_url(page, timeout_s=0)
        self.assertEqual(outcome, "unverified")
        self.assertEqual(url, EDITOR)
        self.assertEqual(page.waits, [])

    def test_keeps_polling_until_timeout(self):
        page = ClockPage([EDITOR] * 20)
        with mock.patch.object(np.time, "time", lambda: page.clock):
            outcome, url = np._wait_published_url(page, timeout_s=1.6)
        self.assertEqual(outcome, "unverified")
        self.assertEqual(url, EDITOR)
        self.assertEqual(page.waits[:3], [500, 500, 500])
        self.assertTrue(all(0 < ms <= 500 for ms in page.waits))
        self.assertLessEqual(sum(page.waits), 1601)


class DiagnosticsTest(unittest.TestCase):
    def _page(self, **kwargs):
        defaults = {
            "url": POST_VIEW,
            "popups": ["자동입력 방지 문자를 입력해 주세요"],
            "text": "발행  설정\n자동입력 방지 문자를 입력해 주세요 확인",
        }
        defaults.update(kwargs)
        return FakePage([EDITOR], diagnostics=defaults)

    def test_diagnostics_squashes_text_and_limits(self):
        diag = np._publish_diagnostics(self._page())
        self.assertEqual(diag["url"], POST_VIEW)
        self.assertEqual(diag["popups"], ["자동입력 방지 문자를 입력해 주세요"])
        self.assertNotIn("\n", diag["text"])

    def test_diagnostics_falls_back_to_page_url(self):
        diag = np._publish_diagnostics(FakePage([EDITOR], fail_evaluate=True))
        self.assertEqual(diag["url"], EDITOR)
        self.assertEqual(diag["popups"], [])
        self.assertEqual(diag["text"], "")

    def test_unverified_message_carries_url_popup_dialog_and_screen(self):
        page = self._page()
        message = np._publish_unverified_message(page, ["확인", "경고문입니다"])
        self.assertIn("글 주소를 확인하지 못했습니다", message)
        self.assertIn("15초", message)
        self.assertIn(POST_VIEW, message)
        self.assertIn("자동입력 방지 문자", message)
        self.assertIn("경고문입니다", message)
        self.assertIn("화면", message)

    def test_unverified_message_without_js_still_has_url(self):
        page = FakePage([EDITOR], fail_evaluate=True)
        message = np._publish_unverified_message(page, [])
        self.assertIn(EDITOR, message)
        self.assertIn("발행 버튼은 눌렀지만", message)

    def test_login_expired_message_mentions_session(self):
        page = FakePage([LOGIN], diagnostics={"url": LOGIN, "popups": [], "text": "로그인"})
        message = np._publish_login_expired_message(page)
        self.assertIn("nid.naver.com", message)
        self.assertIn("storage state", message)


class PublishDraftTest(unittest.TestCase):
    """publish_draft 의 발행 후 처리(폴링 결과 → 상태·스크린샷·메시지)를 확인한다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.shot_dir = Path(self.tmp.name)
        self.draft = {"seo_title": "테스트 글", "body_text": "본문"}

    def _run(self, page, timeout_s=0.6):
        clock = getattr(page, "clock", None)
        with mock.patch("playwright.sync_api.sync_playwright", lambda: FakePlaywright(page)), \
                mock.patch.object(np, "_fill_editor", lambda page, draft: None), \
                mock.patch.object(np, "_click_publish", lambda page: "ok"), \
                mock.patch.object(np, "SHOT_DIR", self.shot_dir), \
                mock.patch.object(np, "PUBLISH_REDIRECT_TIMEOUT", timeout_s), \
                mock.patch.object(np.time, "time", lambda: page.clock if clock is not None else 0.0):
            return np.publish_draft(self.draft, headless=True)

    def test_returns_published_with_post_url(self):
        page = ClockPage([EDITOR, EDITOR, POST_VIEW])
        outcome = self._run(page)
        self.assertEqual(outcome["status"], "published")
        self.assertEqual(outcome["url"], POST_VIEW)
        self.assertIsNone(outcome["shot"])
        self.assertEqual(page.screenshots, [])

    def test_unverified_saves_publish_unverified_shot_and_diagnostics(self):
        page = ClockPage(
            [EDITOR] * 10,
            diagnostics={"url": EDITOR, "popups": ["캡차를 입력해 주세요"], "text": "임시저장된 글이 있습니다"},
            dialog_message="발행에 실패했습니다",
        )
        outcome = self._run(page)
        self.assertEqual(outcome["status"], "failed")
        self.assertIn("글 주소를 확인하지 못했습니다", outcome["message"])
        self.assertIn(EDITOR, outcome["message"])
        self.assertIn("캡차를 입력해 주세요", outcome["message"])
        self.assertIn("발행에 실패했습니다", outcome["message"])
        self.assertEqual(len(page.screenshots), 1)
        self.assertIn("publish-unverified", Path(outcome["shot"]).name)

    def test_login_redirect_becomes_login_expired(self):
        page = ClockPage([EDITOR, EDITOR, LOGIN], diagnostics={"url": LOGIN, "popups": [], "text": "네이버 로그인"})
        outcome = self._run(page)
        self.assertEqual(outcome["status"], "login_expired")
        self.assertIn("nid.naver.com", outcome["message"])
        self.assertIn("login-expired", Path(outcome["shot"]).name)

    def test_second_click_missing_still_fails(self):
        page = FakePage([EDITOR])
        with mock.patch("playwright.sync_api.sync_playwright", lambda: FakePlaywright(page)), \
                mock.patch.object(np, "_fill_editor", lambda page, draft: None), \
                mock.patch.object(np, "_click_publish", lambda page: "second_click_missing"), \
                mock.patch.object(np, "SHOT_DIR", self.shot_dir):
            outcome = np.publish_draft(self.draft, headless=True)
        self.assertEqual(outcome["status"], "failed")
        self.assertIn("최종 발행 버튼", outcome["message"])
        self.assertIn("publish-unconfirmed", Path(outcome["shot"]).name)


class SourceGuardTest(unittest.TestCase):
    def test_no_single_fixed_url_check_left(self):
        source = Path(np.__file__).read_text(encoding="utf-8")
        self.assertNotIn("POST_VIEW in page.url", source)
        self.assertNotIn("page.wait_for_timeout(3000)", source)


if __name__ == "__main__":
    unittest.main()
