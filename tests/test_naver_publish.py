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
        if event == "response":
            for response in getattr(self, "response_events", []):
                handler(response)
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


class ToastClockPage(ClockPage):
    """evaluate 호출마다 다른 화면 진단을 돌려준다 — 토스트가 잠깐 떴다 사라지는 상황 재현."""

    def __init__(self, urls, samples):
        super().__init__(urls)
        self.samples = list(samples) or [{}]
        self.eval_calls = 0

    def evaluate(self, script, *args):
        index = min(self.eval_calls, len(self.samples) - 1)
        self.eval_calls += 1
        return dict(self.samples[index])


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

    def test_diagnostics_collects_toasts(self):
        page = FakePage([EDITOR], diagnostics={
            "url": EDITOR,
            "popups": [],
            "toasts": ["일시적인 오류가 발생했습니다. 다시 시도해 주세요."],
            "text": "발행",
        })
        diag = np._publish_diagnostics(page)
        self.assertEqual(diag["toasts"], ["일시적인 오류가 발생했습니다. 다시 시도해 주세요."])
        message = np._publish_unverified_message(
            page, [], ["HTTP 500 https://blog.naver.com/cryptobrothers/postwrite"]
        )
        self.assertIn("토스트", message)
        self.assertIn("일시적인 오류", message)
        self.assertIn("응답", message)
        self.assertIn("HTTP 500", message)

    def test_diagnostics_without_toasts_key_is_empty(self):
        page = FakePage([EDITOR], diagnostics={"url": EDITOR, "popups": [], "text": ""})
        self.assertEqual(np._publish_diagnostics(page)["toasts"], [])


class PollDiagnosticsTest(unittest.TestCase):
    """_wait_published_url 폴링 중 화면 진단 수집 — 2~3초 만에 사라지는 토스트를 놓치지 않는다."""

    def test_transient_toast_and_popup_are_collected(self):
        page = ToastClockPage([EDITOR] * 12, [
            {"url": EDITOR, "popups": [], "toasts": ["제목을 입력해 주세요"], "text": "발행"},
            {"url": EDITOR, "popups": [], "toasts": ["카테고리를 선택해 주세요"], "text": "발행"},
            {"url": EDITOR, "popups": ["일일 발행 한도를 초과했습니다"], "toasts": [],
             "text": "자동저장 오후 03:13"},
        ])
        diag = np._new_poll_diag()
        with mock.patch.object(np.time, "time", lambda: page.clock):
            outcome, url = np._wait_published_url(page, timeout_s=1.2, diag=diag)
        self.assertEqual(outcome, "unverified")
        self.assertEqual(url, EDITOR)
        self.assertEqual(diag["toasts"], ["제목을 입력해 주세요", "카테고리를 선택해 주세요"])
        self.assertEqual(diag["popups"], ["일일 발행 한도를 초과했습니다"])
        self.assertGreaterEqual(diag["samples"], 3)
        self.assertIn("자동저장 오후 03:13", diag["texts"])

    def test_sampling_stops_once_published(self):
        page = ToastClockPage([EDITOR, POST_VIEW], [
            {"url": EDITOR, "popups": [], "toasts": ["일시적인 오류"], "text": ""},
        ])
        diag = np._new_poll_diag()
        outcome, url = np._wait_published_url(page, timeout_s=5, diag=diag)
        self.assertEqual((outcome, url), ("published", POST_VIEW))
        self.assertEqual(diag["samples"], 1)
        self.assertEqual(page.eval_calls, 1)

    def test_evaluate_failure_keeps_polling(self):
        page = ClockPage([EDITOR] * 6, fail_evaluate=True)
        diag = np._new_poll_diag()
        with mock.patch.object(np.time, "time", lambda: page.clock):
            outcome, _ = np._wait_published_url(page, timeout_s=0.6, diag=diag)
        self.assertEqual(outcome, "unverified")
        self.assertGreaterEqual(diag["samples"], 1)
        self.assertEqual(diag["toasts"], [])

    def test_no_diag_bucket_still_polls(self):
        page = ClockPage([EDITOR, POST_VIEW])
        self.assertEqual(np._wait_published_url(page, timeout_s=2), ("published", POST_VIEW))

    def test_polled_toast_reaches_message_without_duplication(self):
        page = FakePage([EDITOR], diagnostics={
            "url": EDITOR, "popups": [], "toasts": ["제목을 입력해 주세요"], "text": "발행"
        })
        polled = {"toasts": ["제목을 입력해 주세요", "카테고리를 선택해 주세요"],
                  "popups": [], "texts": [], "urls": [], "samples": 4}
        message = np._publish_unverified_message(page, [], [], polled=polled)
        self.assertIn("토스트(폴링 수집)", message)
        self.assertIn("카테고리를 선택해 주세요", message)
        self.assertIn("제목을 입력해 주세요", message)
        self.assertEqual(message.count("제목을 입력해 주세요"), 1)

    def test_message_without_polled_diag_is_unchanged(self):
        page = FakePage([EDITOR], diagnostics={"url": EDITOR, "popups": [], "toasts": [], "text": ""})
        message = np._publish_unverified_message(page, [])
        self.assertNotIn("폴링 수집", message)


class FakeResponse:
    """Playwright Response 흉내 — _response_note 가 보는 필드만 가진다."""

    def __init__(self, url, status, payload=None, content_type="application/json", body=""):
        self.url = url
        self.status = status
        self.headers = {"content-type": content_type}
        self._payload = payload
        self._body = body

    def json(self):
        if self._payload is None:
            raise ValueError("JSON 아님")
        return self._payload

    def text(self):
        return self._body


class ResponseNoteTest(unittest.TestCase):
    """발행 실패 진단을 보강하는 네이버 응답 수집."""

    BLOG = "https://blog.naver.com/cryptobrothers/postwrite"

    def test_http_error_is_noted(self):
        note = np._response_note(FakeResponse(self.BLOG, 500, body="Internal Server Error"))
        self.assertIn("HTTP 500", note)
        self.assertIn("postwrite", note)

    def test_error_json_with_200_is_noted(self):
        note = np._response_note(FakeResponse(self.BLOG, 200, payload={"result": {"error": "로그인 필요"}}))
        self.assertIn("에러 JSON", note)
        self.assertIn("로그인 필요", note)

    def test_ok_json_and_non_json_are_ignored(self):
        self.assertIsNone(np._response_note(FakeResponse(self.BLOG, 200, payload={"result": {"logNo": 1}})))
        self.assertIsNone(np._response_note(
            FakeResponse(self.BLOG, 200, content_type="text/html", payload={"error": "x"})
        ))

    def test_other_host_is_ignored(self):
        self.assertIsNone(np._response_note(FakeResponse("https://example.com/x", 500)))

    def test_network_error_notes_keeps_latest_three(self):
        responses = [FakeResponse(self.BLOG, 500, body=f"실패 {index}") for index in range(5)]
        responses.insert(2, FakeResponse("https://blog.naver.com/ok", 200, payload={"logNo": 1}))
        notes = np._network_error_notes(responses, limit=3)
        self.assertEqual(len(notes), 3)
        self.assertIn("실패 4", notes[-1])
        self.assertIn("실패 2", notes[0])
        self.assertTrue(all("HTTP 500" in note for note in notes))

    def test_network_error_notes_empty_when_all_ok(self):
        responses = [FakeResponse("https://blog.naver.com/ok", 200, payload={"result": {}})]
        self.assertEqual(np._network_error_notes(responses), [])


class UiEl:
    """클릭·가시성·텍스트만 흉내내는 가짜 요소. 클릭은 공유 log 에 순서대로 쌓인다."""

    def __init__(self, log, label, *, visible=True, blocked=False, text="", on_click=None):
        self.log = log
        self.label = label
        self.visible = visible
        self.blocked = blocked
        self.text = text
        self.on_click = on_click

    def is_visible(self):
        return self.visible

    def is_attached(self):
        return True

    def inner_text(self, timeout=None):
        return self.text

    def click(self, timeout=None, force=False):
        if self.blocked:
            raise RuntimeError(f"click 차단: {self.label}")
        self._fire()

    def evaluate(self, script):
        if self.blocked:
            raise RuntimeError(f"js click 차단: {self.label}")
        self._fire()
        return True

    def _fire(self):
        self.log.append(self.label)
        if self.on_click is not None:
            self.on_click(self)

    def bounding_box(self):
        return None


class UiLocator:
    def __init__(self, elements):
        self._elements = list(elements)

    def count(self):
        return len(self._elements)

    def nth(self, index):
        return self._elements[index]

    @property
    def first(self):
        return self._elements[0]


class UiKeyboard:
    def __init__(self, log):
        self.log = log

    def press(self, key):
        self.log.append(f"key:{key}")

    def insert_text(self, text):
        self.log.append(f"text:{text}")


class UiPage:
    """locator/get_by_role 만 흉내내는 가짜 페이지. mapping: {선택자: [UiEl]}"""

    def __init__(self, mapping=None, frames=()):
        self.mapping = dict(mapping or {})
        self.frames = list(frames)
        self.main_frame = self
        self.log: list[str] = []
        self.waits: list[int] = []
        self.keyboard = UiKeyboard(self.log)

    def locator(self, selector):
        return UiLocator(self.mapping.get(selector, []))

    def get_by_role(self, role, name=None, exact=False):
        return UiLocator(self.mapping.get(f"role:{name}", []))

    def wait_for_timeout(self, ms):
        self.waits.append(ms)

    def evaluate(self, script, *args):
        return True


class PopupDismissTest(unittest.TestCase):
    """_dismiss_popups — 도움말 패널 우선 · 프레임 안 취소 버튼 · 재시도."""

    def _page(self):
        page = UiPage()

        def close_popup(el):
            # 실제 팝업은 취소를 누르면 제목·취소 버튼이 함께 사라진다.
            page.popup_el.visible = False
            page.cancel_el.visible = False

        def hide_help(el):
            el.visible = False

        page.popup_el = UiEl(page.log, "popup", text="작성 중인 글이 있습니다")
        page.cancel_el = UiEl(page.log, "cancel", on_click=close_popup)
        page.help_el = UiEl(page.log, "help", on_click=hide_help)
        page.mapping[".se-popup-title"] = [page.popup_el]
        page.mapping[".se-popup-button-cancel"] = [page.cancel_el]
        page.mapping[".se-help-panel-close-button"] = [page.help_el]
        return page

    def test_help_panel_closed_before_popup_cancel(self):
        page = self._page()
        closed = np._dismiss_popups(page)
        self.assertEqual(page.log, ["help", "cancel"])
        self.assertLess(page.log.index("help"), page.log.index("cancel"))
        self.assertTrue(closed[0].startswith("도움말 패널 닫기"), closed)
        self.assertTrue(any("임시저장 팝업 취소" in item for item in closed), closed)
        self.assertFalse(np._popup_visible(page))

    def test_retries_cancel_after_help_panel_closed_again(self):
        page = UiPage()
        state = {"help_clicks": 0}

        def close_popup(el):
            page.popup_el.visible = False
            page.cancel_el.visible = False

        def hide_help(el):
            state["help_clicks"] += 1
            if state["help_clicks"] >= 2:
                # 두 번째 시도에서야 패널이 닫히고 팝업 '취소'가 눌린다.
                el.visible = False
                page.cancel_el.blocked = False

        page.popup_el = UiEl(page.log, "popup", text="작성 중인 글이 있습니다")
        page.cancel_el = UiEl(page.log, "cancel", blocked=True, on_click=close_popup)
        page.help_el = UiEl(page.log, "help", on_click=hide_help)
        page.mapping[".se-popup-title"] = [page.popup_el]
        page.mapping[".se-popup-button-cancel"] = [page.cancel_el]
        page.mapping[".se-help-panel-close-button"] = [page.help_el]

        closed = np._dismiss_popups(page)
        self.assertEqual(state["help_clicks"], 2)
        self.assertEqual(page.log, ["help", "help", "cancel"])
        self.assertFalse(np._popup_visible(page))
        self.assertEqual([item for item in closed if item.startswith("도움말 패널 닫기")],
                         ["도움말 패널 닫기(.se-help-panel-close-button · click)"])
        self.assertTrue(any("임시저장 팝업 취소" in item for item in closed), closed)

    def test_cancel_button_inside_frame(self):
        page = UiPage()
        frame = UiPage()
        popup_el = UiEl(frame.log, "popup", text="작성 중인 글이 있습니다")

        def close_popup(el):
            popup_el.visible = False
            cancel_el.visible = False

        cancel_el = UiEl(frame.log, "cancel", on_click=close_popup)
        frame.mapping[".se-popup-title"] = [popup_el]
        frame.mapping[".se-popup-button-cancel"] = [cancel_el]
        page.frames = [page, frame]

        closed = np._dismiss_popups(page)
        self.assertEqual(frame.log, ["cancel"])
        self.assertIn("임시저장 팝업 취소(.se-popup-button-cancel · click)", closed)
        self.assertFalse(np._popup_visible(page))

    def test_nothing_to_dismiss_is_silent(self):
        page = UiPage()
        self.assertEqual(np._dismiss_popups(page), [])
        self.assertEqual(page.log, [])
        self.assertEqual(page.waits, [])


class FillEditorTest(unittest.TestCase):
    """_fill_editor — 본체가 뜬 뒤 늦게 오는 팝업을 800ms 기다렸다 닫고, 남으면 700ms 후 재시도."""

    def _fill(self, page, popup_state):
        title_el = UiEl(page.log, "title", text="제목")
        body_el = UiEl(page.log, "body")
        dismissals = []

        def fake_dismiss(target):
            dismissals.append(target)
            return []

        with mock.patch.object(np, "_wait_editor_ready", lambda page, timeout_ms=20000: True), \
                mock.patch.object(np, "_find_title",
                                  lambda page, timeout_ms=15000: (title_el, ".se-title-text")), \
                mock.patch.object(np, "_type_into",
                                  lambda page, el, text, allow_force=True: "click"), \
                mock.patch.object(np, "_find_body",
                                  lambda page, exclude=None, timeout_ms=10000:
                                  (body_el, ".se-text-paragraph")), \
                mock.patch.object(np, "_paste_body",
                                  lambda page, el, html, text: "click+clipboard"), \
                mock.patch.object(np, "_dismiss_popups", fake_dismiss), \
                mock.patch.object(np, "_popup_visible", lambda page: popup_state["visible"]), \
                mock.patch.object(np, "_ensure_title_text", lambda *args, **kwargs: ""):
            np._fill_editor(page, {"seo_title": "제목", "body_text": "본문"})
        return dismissals

    def test_late_popup_is_dismissed_again_after_700ms(self):
        page = UiPage()
        dismissals = self._fill(page, {"visible": True})
        self.assertEqual(len(dismissals), 2)
        self.assertEqual(page.waits[0], 800)
        self.assertIn(700, page.waits)

    def test_popup_absent_dismisses_once(self):
        page = UiPage()
        dismissals = self._fill(page, {"visible": False})
        self.assertEqual(len(dismissals), 1)
        self.assertEqual(page.waits[0], 800)
        self.assertNotIn(700, page.waits)


class EnsureTitleTest(unittest.TestCase):
    """발행 직전 제목 안전장치 — 제목란이 비었으면 다시 넣고, 들어 있으면 건드리지 않는다."""

    def test_retypes_when_title_empty_after_popup_closed(self):
        page = UiPage()
        title_el = UiEl(page.log, "title", text="")
        typed = []
        state = {"visible": True}

        def fake_type(target_page, el, text, allow_force=True):
            typed.append((el.label, text, allow_force))
            return "click"

        with mock.patch.object(np, "_popup_visible", lambda target: state["visible"]), \
                mock.patch.object(np, "_dismiss_popups", lambda target: state.update(visible=False) or []), \
                mock.patch.object(np, "_find_title",
                                  lambda target, timeout_ms=5000: (title_el, ".se-title-text")), \
                mock.patch.object(np, "_type_into", fake_type):
            result = np._ensure_title_text(page, title_el, ".se-title-text", "제목")

        self.assertEqual(state["visible"], False)
        self.assertEqual(typed, [("title", "제목", True)])
        self.assertIn(".se-title-text", result)
        self.assertIn("click", result)

    def test_keeps_existing_title(self):
        page = UiPage()
        title_el = UiEl(page.log, "title", text="이미 들어간 제목")
        typed = []

        with mock.patch.object(np, "_popup_visible", lambda target: False), \
                mock.patch.object(np, "_find_title",
                                  lambda target, timeout_ms=5000: (title_el, ".se-title-text")), \
                mock.patch.object(np, "_type_into",
                                  lambda target, el, text, allow_force=True: typed.append(text) or "click"):
            result = np._ensure_title_text(page, title_el, ".se-title-text", "제목")

        self.assertEqual(result, "")
        self.assertEqual(typed, [])


class TitleKeyboard:
    """keyboard — insert_text 결과와 Control+V 붙여넣기 결과를 따로 흉내낸다."""

    def __init__(self, page):
        self.page = page
        self.log: list[str] = []
        self.insert_works = True
        self.paste_works = True

    def insert_text(self, text):
        self.log.append(f"insert:{text}")
        if self.insert_works:
            self.page.el.text = text

    def press(self, key):
        self.log.append(f"press:{key}")
        if key == "Control+V" and self.paste_works and self.page.clipboard:
            self.page.el.text = self.page.clipboard[-1]


class TitleEl:
    """제목란 흉내 — 클릭 성공 여부·activeElement 판정·DOM focus 만 제어한다."""

    def __init__(self, *, click_works=True, state="iframe", focus_ok=True):
        self.text = ""
        self.clicks: list[str] = []
        self.focus_calls = 0
        self.click_works = click_works
        self.state = state
        self.focus_ok = focus_ok

    def inner_text(self, timeout=None):
        return self.text

    def click(self, timeout=None, force=False):
        self.clicks.append("force" if force else "click")
        if not self.click_works:
            raise RuntimeError("오버레이에 막힘")

    def evaluate(self, script, *args):
        if "focus" in script:  # _dom_focus_end
            self.focus_calls += 1
            return self.focus_ok
        if "activeElement" in script:  # _focus_state
            return self.state
        return True


class TypePage:
    """_focused_editable 은 False, 클립보드 쓰기는 기록만 하는 가짜 페이지."""

    def __init__(self, el, *, editable=False):
        self.el = el
        self.editable = editable
        self.waits: list[int] = []
        self.clipboard: list[str] = []
        self.keyboard = TitleKeyboard(self)

    def wait_for_timeout(self, ms):
        self.waits.append(ms)

    def evaluate(self, script, *args):
        if "navigator.clipboard.writeText" in script:
            self.clipboard.append(args[0] if args else "")
            return "clipboard"
        return self.editable


class TitleTypingTest(unittest.TestCase):
    """제목 입력 — 포커스가 iframe·제목 영역이면 입력, 아니면 DOM focus → 클립보드 붙여넣기."""

    def test_types_when_active_element_is_iframe(self):
        el = TitleEl(click_works=True, state="iframe")
        page = TypePage(el)
        self.assertEqual(np._type_into(page, el, "제목입니다", allow_force=False), "click")
        self.assertEqual(el.text, "제목입니다")
        self.assertEqual(page.clipboard, [])
        self.assertEqual(page.keyboard.log, ["insert:제목입니다"])

    def test_types_when_focus_is_inside_title_area(self):
        el = TitleEl(click_works=True, state="inside")
        page = TypePage(el)
        self.assertEqual(np._type_into(page, el, "제목", allow_force=False), "click")
        self.assertEqual(el.text, "제목")

    def test_skips_typing_when_focus_is_elsewhere(self):
        el = TitleEl(click_works=True, state="")
        page = TypePage(el)
        el.focus_ok = False
        self.assertEqual(np._type_into(page, el, "제목", allow_force=False), "")
        self.assertEqual(el.text, "")
        self.assertNotIn("press:Control+V", page.keyboard.log)

    def test_dom_focus_then_clipboard_when_insert_text_does_not_take(self):
        el = TitleEl(click_works=False)  # 클릭은 오버레이에 막힘
        page = TypePage(el)
        page.keyboard.insert_works = False
        self.assertEqual(np._type_into(page, el, "제목", allow_force=False), "dom-focus+clipboard")
        self.assertEqual(el.text, "제목")
        self.assertEqual(page.clipboard, ["제목"])
        self.assertIn("press:Control+V", page.keyboard.log)

    def test_click_path_uses_clipboard_when_insert_text_does_not_take(self):
        el = TitleEl(click_works=True, state="iframe")
        page = TypePage(el)
        page.keyboard.insert_works = False
        self.assertEqual(np._type_into(page, el, "제목", allow_force=False), "click+clipboard")
        self.assertEqual(el.text, "제목")

    def test_no_clipboard_paste_when_insert_text_worked(self):
        el = TitleEl(click_works=False, focus_ok=True)
        page = TypePage(el)
        self.assertEqual(np._type_into(page, el, "제목", allow_force=False), "dom-focus")
        self.assertEqual(page.clipboard, [])

    def test_force_click_skipped_when_not_allowed(self):
        el = TitleEl(click_works=False)
        page = TypePage(el)
        np._type_into(page, el, "제목", allow_force=False)
        self.assertEqual(el.clicks, ["click"])


class ScriptEl:
    """evaluate 로 넘어온 JS 만 기록하는 요소 — _set_title_value 의 명령 순서를 본다."""

    def __init__(self, result="insertText"):
        self.scripts: list[str] = []
        self.result = result

    def evaluate(self, script, *args):
        self.scripts.append(script)
        return self.result


class BoomEl:
    def evaluate(self, script, *args):
        raise RuntimeError("evaluate 실패")


class SetTitleValueTest(unittest.TestCase):
    """js-value 마지막 수단 — textContent 대입 전에 execCommand(selectAll+insertText)를 쓴다."""

    def test_returns_browser_edit_command(self):
        self.assertEqual(np._set_title_value(ScriptEl(), "제목"), "insertText")

    def test_select_all_insert_text_precede_text_content(self):
        el = ScriptEl()
        np._set_title_value(el, "제목")
        script = el.scripts[0]
        self.assertIn("execCommand('selectAll'", script)
        self.assertIn("execCommand('insertText'", script)
        self.assertLess(script.index("execCommand('selectAll'"), script.index("execCommand('insertText'"))
        self.assertLess(script.index("execCommand('insertText'"), script.index("target.textContent = value"))

    def test_selection_stays_inside_title_component(self):
        el = ScriptEl()
        np._set_title_value(el, "제목")
        script = el.scripts[0]
        # 선택 범위가 본문까지 번지면 insertText 가 본문을 지운다 → 제목 컴포넌트 안으로 한정한다.
        self.assertIn("e.contains(scope)", script)
        self.assertIn("selectNodeContents(scope)", script)

    def test_falls_back_to_text_content(self):
        self.assertEqual(np._set_title_value(ScriptEl(result="textContent"), "제목"), "textContent")

    def test_evaluate_failure_is_empty(self):
        self.assertEqual(np._set_title_value(BoomEl(), "제목"), "")


class PublishBtn(UiEl):
    def __init__(self, log, label, *, disabled=False):
        super().__init__(log, label)
        self.disabled = disabled

    def is_disabled(self):
        return self.disabled


class ClickPublishNotesTest(unittest.TestCase):
    """최종 발행 버튼 disabled 여부 · 발행 설정 레이어 잔류를 로그와 메시지에 남긴다."""

    def _run(self, *, disabled=False, layer_visible=False, disabled_known=True):
        page = UiPage()
        top = PublishBtn(page.log, "top")
        confirm = PublishBtn(page.log, "confirm", disabled=disabled)
        if not disabled_known:
            confirm.is_disabled = lambda: (_ for _ in ()).throw(RuntimeError("unknown"))
        layer = UiEl(page.log, "layer", visible=layer_visible)
        page.mapping["[class*='publish_layer']"] = [layer]
        notes: list[str] = []
        logs: list[str] = []

        def fake_pick(target, *, last=False, exclude_box=None):
            return ("confirm", confirm) if last else ("top", top)

        with mock.patch.object(np, "_pick_publish_button", fake_pick), \
                mock.patch.object(np, "_dismiss_popups", lambda target: []), \
                mock.patch.object(np, "log", logs.append):
            result = np._click_publish(page, notes)
        return result, notes, logs, page

    def test_disabled_confirm_is_noted(self):
        result, notes, logs, page = self._run(disabled=True)
        self.assertEqual(result, "ok")
        self.assertIn("최종 발행 버튼 disabled=True", notes)
        self.assertTrue(any("disabled=True" in line for line in logs))
        self.assertEqual(page.log, ["top", "confirm"])

    def test_disabled_false_is_also_logged(self):
        _, notes, _, _ = self._run(disabled=False)
        self.assertIn("최종 발행 버튼 disabled=False", notes)

    def test_unknown_disabled_state_adds_no_note(self):
        _, notes, _, _ = self._run(disabled_known=False)
        self.assertEqual([note for note in notes if "disabled" in note], [])

    def test_layer_left_open_after_click_is_noted(self):
        result, notes, _, _ = self._run(layer_visible=True)
        self.assertEqual(result, "ok")
        self.assertTrue(any("레이어" in note and "남아 있음" in note for note in notes), notes)

    def test_closed_layer_adds_no_layer_note(self):
        _, notes, _, _ = self._run(layer_visible=False)
        self.assertEqual([note for note in notes if "레이어" in note], [])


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
                mock.patch.object(np, "_click_publish", lambda page, notes=None: "ok"), \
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

    def test_unverified_message_carries_network_error(self):
        page = ClockPage([EDITOR] * 10, diagnostics={"url": EDITOR, "popups": [], "toasts": [], "text": ""})
        page.response_events = [
            FakeResponse("https://blog.naver.com/cryptobrothers/postwrite/save", 500,
                         body="Internal Server Error")
        ]
        outcome = self._run(page)
        self.assertEqual(outcome["status"], "failed")
        self.assertIn("응답", outcome["message"])
        self.assertIn("HTTP 500", outcome["message"])

    def test_second_click_missing_still_fails(self):
        page = FakePage([EDITOR])
        with mock.patch("playwright.sync_api.sync_playwright", lambda: FakePlaywright(page)), \
                mock.patch.object(np, "_fill_editor", lambda page, draft: None), \
                mock.patch.object(np, "_click_publish", lambda page, notes=None: "second_click_missing"), \
                mock.patch.object(np, "SHOT_DIR", self.shot_dir):
            outcome = np.publish_draft(self.draft, headless=True)
        self.assertEqual(outcome["status"], "failed")
        self.assertIn("최종 발행 버튼", outcome["message"])
        self.assertIn("publish-unconfirmed", Path(outcome["shot"]).name)

    def test_unverified_message_includes_polled_toast(self):
        """2~3초 만에 사라진 토스트도 발행 실패 메시지에 남는다(폴링 수집)."""
        page = ToastClockPage(
            [EDITOR] * 12,
            [
                {"url": EDITOR, "popups": [], "toasts": ["제목을 입력해 주세요"], "text": "자동저장 오후 03:13"},
                {"url": EDITOR, "popups": [], "toasts": [], "text": "자동저장 오후 03:13"},
            ],
        )
        outcome = self._run(page, timeout_s=1.2)
        self.assertEqual(outcome["status"], "failed")
        self.assertIn("토스트(폴링 수집)", outcome["message"])
        self.assertIn("제목을 입력해 주세요", outcome["message"])

    def test_unconfirmed_message_carries_click_notes(self):
        """최종 발행 버튼 상태(disabled·레이어 잔류)는 발행 버튼을 못 찾은 경우에도 남는다."""
        page = FakePage([EDITOR], diagnostics={"url": EDITOR, "popups": [], "toasts": [], "text": ""})

        def fake_click(target, notes=None):
            if notes is not None:
                notes.append("최종 발행 버튼 disabled=True")
            return "second_click_missing"

        with mock.patch("playwright.sync_api.sync_playwright", lambda: FakePlaywright(page)), \
                mock.patch.object(np, "_fill_editor", lambda page, draft: None), \
                mock.patch.object(np, "_click_publish", fake_click), \
                mock.patch.object(np, "SHOT_DIR", self.shot_dir):
            outcome = np.publish_draft(self.draft, headless=True)
        self.assertEqual(outcome["status"], "failed")
        self.assertIn("disabled=True", outcome["message"])


class SourceGuardTest(unittest.TestCase):
    def test_no_single_fixed_url_check_left(self):
        source = Path(np.__file__).read_text(encoding="utf-8")
        self.assertNotIn("POST_VIEW in page.url", source)
        self.assertNotIn("page.wait_for_timeout(3000)", source)


if __name__ == "__main__":
    unittest.main()
