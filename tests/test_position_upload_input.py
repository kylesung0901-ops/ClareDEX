"""모바일 포지션 업로드 — 갤러리(스크린샷)·파일·카메라 선택 회귀.

사용자가 2026-12-06 23:48에 갤럭시로 라이브 사이트를 열어 업로드 박스를 눌렀더니
갤러리 선택창 없이 삼성 카메라 앱이 바로 떴다(캡처: 카메라 UI만 보임).

원인: 메인 input의 `capture="environment"`. 모바일 브라우저는 capture가 있으면
파일 선택창을 건너뛰고 후면 카메라를 바로 연다. 그래서 스크린샷을 고를 수 없다.

계약:
- 메인 업로드 input(`#posFile`)에는 `capture` 속성이 없어야 한다 —
  없으면 안드로이드 크롬·삼성 인터넷·iOS 사파리 모두 갤러리 / 파일 / 카메라 선택창을 띄운다.
- accept 는 `image/jpeg,image/png,image/webp,image/*` (image/* 로 갤러리의 스크린샷을 연다).
- 드롭존 클릭·엔터는 그 input을 연다(`file.click()`), JS에서 카메라를 강제하지 않는다
  (getUserMedia · capture 스위치 0).
- 안내 문구가 갤러리·카메라 선택임을 알린다.
"""
from __future__ import annotations

import re
import unittest

import config


def _index() -> str:
    return (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")


def _position_js() -> str:
    return (config.PUBLIC_DIR / "assets" / "position.js").read_text(encoding="utf-8")


def _file_inputs(html: str) -> list[str]:
    return re.findall(r"<input[^>]*type=\"file\"[^>]*>", html)


class PositionUploadInputTest(unittest.TestCase):
    def test_main_input_has_no_capture(self) -> None:
        tag = re.search(r"<input[^>]*id=\"posFile\"[^>]*>", _index())
        self.assertIsNotNone(tag, "#posFile input이 없다")
        assert tag is not None
        self.assertNotIn("capture", tag.group(0))

    def test_main_input_accepts_gallery_images(self) -> None:
        tag = re.search(r"<input[^>]*id=\"posFile\"[^>]*>", _index())
        assert tag is not None
        self.assertIn('accept="image/jpeg,image/png,image/webp,image/*"', tag.group(0))

    def test_no_file_input_forces_camera(self) -> None:
        # capture 속성은 어떤 파일 input에도 붙이지 않는다 — 붙이면 그 박스는 카메라 전용이 된다.
        for tag in _file_inputs(_index()):
            self.assertNotIn("capture", tag, tag)

    def test_drop_zone_opens_the_plain_input(self) -> None:
        js = _position_js()
        self.assertIn('var file = $("#posFile")', js)
        self.assertIn('drop.addEventListener("click"', js)
        self.assertIn("file.click();", js)
        self.assertNotIn("getUserMedia", js)
        self.assertNotIn("capture", js)

    def test_copy_names_gallery_and_camera(self) -> None:
        html = _index()
        self.assertIn("눌러서 차트 캡처 올리기", html)
        self.assertIn("갤러리 · 파일 · 카메라", html)


class ConsentPendingFileTest(unittest.TestCase):
    """동의 전에 고른 스크린샷을 버리지 않는다 — 체크하면 그 파일로 바로 분석."""

    def test_pending_file_is_kept_before_consent(self) -> None:
        js = _position_js()
        self.assertIn("state.pendingFile = file", js)
        self.assertIn("if (box && !box.checked)", js)
        self.assertIn("고른 이미지는 그대로 두었습니다", js)

    def test_consent_check_resumes_pending_file(self) -> None:
        js = _position_js()
        self.assertIn('consent.addEventListener("change"', js)
        self.assertIn("analyzeFile(pending)", js)

    def test_reset_clears_pending_file(self) -> None:
        js = _position_js()
        self.assertIn("state.pendingFile = null;", js)


if __name__ == "__main__":
    unittest.main()
