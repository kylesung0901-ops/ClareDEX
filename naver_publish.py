"""ClareDEX v2 → 네이버 블로그(cryptobrothers) 자동 발행.

파이프라인
  collector.py → naver_drafts.py → **naver_publish.py**
  (collect.sh 가 날짜별 랜덤 2슬롯(naver_schedule.py)에만 이 단계를 돌린다 — 하루 최대 2건)

원칙
  · 네이버는 로그인 세션 없이는 한 줄도 올릴 수 없다. 그래서 세션(storage state)이 없으면
    발행을 "시도조차 하지 않고" status="no_session" 으로 정직하게 기록한다.
  · 실제 발행에 성공한 것만 DB(naver_publish)에 published 로 남긴다. 실패·건너뜀은 사유와 함께 남긴다.
  · 결과는 data/naver_publish_state.json 과 /admin 수집기 탭에 그대로 보인다.

세션 준비 (한 번만)
  방법 1) PC 에서 네이버 로그인 후 storage state 내보내기
      python naver_publish.py --login          # 창이 열린다 → 직접 로그인 → Enter
      → data/naver_state.json 생성
      서버로 복사:  scp data/naver_state.json root@72.62.72.12:/root/claredex-v2/data/
  방법 2) 브라우저 확장으로 쿠키를 export 해 Playwright storage_state 형식으로 저장
  .env 에 NAVER_STORAGE_STATE=/app/data/naver_state.json 로 경로를 지정할 수도 있다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import config

config.load_env()

import db  # noqa: E402
import naver_schedule  # noqa: E402

BLOG_ID = (os.environ.get("NAVER_BLOG_ID") or "cryptobrothers").strip()
STATE_PATH = Path(os.environ.get("NAVER_STORAGE_STATE") or (config.DATA_DIR / "naver_state.json"))
RESULT_PATH = config.DATA_DIR / "naver_publish_state.json"
SHOT_DIR = config.DATA_DIR / "naver_shots"
EDITOR_URL = "https://blog.naver.com/{blog_id}/postwrite"
POST_VIEW = "PostView.naver"
# 발행된 글 주소 판정: PostView.naver 또는 blog.naver.com/{BLOG_ID}/<글번호 숫자>
POST_URL_RE = re.compile(r"blog\.naver\.com/" + re.escape(BLOG_ID) + r"/\d+")
# 최종 발행 버튼을 누른 뒤 글 주소 전환을 기다리는 시간(초). 0.5초 간격으로 폴링한다.
# 2026-12-01 이후 4회 연속 "글 주소를 확인하지 못했습니다" 가 났다 → 고정 3초 대기 대신 15초 폴링.
PUBLISH_REDIRECT_TIMEOUT = float(os.environ.get("CLAREDEX_NAVER_PUBLISH_TIMEOUT", "15"))
PUBLISH_REDIRECT_INTERVAL = 0.5
# 이 시간보다 오래된 초안은 "새 글"이 아니므로 발행하지 않고 skipped 로 남긴다.
MAX_AGE_HOURS = float(os.environ.get("CLAREDEX_NAVER_MAX_AGE_HOURS", "24"))

STATUS_LABEL = {
    "published": "발행 완료",
    "nothing_pending": "발행할 새 글이 없음",
    "no_session": "네이버 로그인 세션 없음",
    "login_expired": "네이버 세션 만료",
    "playwright_missing": "Playwright 미설치",
    "failed": "발행 실패",
    "skipped": "건너뜀",
    "dry_run": "모의 실행",
    "schedule_wait": "발행 슬롯 대기",
    "daily_limit": "오늘 발행 한도(2회) 도달",
}


def log(msg: str) -> None:
    print(msg, flush=True)


def session_info() -> dict:
    path = STATE_PATH
    exists = path.is_file()
    age_days = None
    if exists:
        age_days = round((time.time() - path.stat().st_mtime) / 86400, 1)
    return {
        "available": exists,
        "path": str(path),
        # P0-5: 어느 설정에서 온 경로인지 밝혀 #system·#blog·실제 크론이 같은 파일을 보게 한다.
        "path_source": ("NAVER_STORAGE_STATE" if os.environ.get("NAVER_STORAGE_STATE") else
                        "data/naver_state.json"),
        "env_override": bool(os.environ.get("NAVER_STORAGE_STATE")),
        "age_days": age_days,
        "blog_id": BLOG_ID,
        "note": (
            "저장된 네이버 로그인 세션을 사용합니다."
            if exists else
            "네이버 로그인 세션이 없습니다. PC 에서 `python naver_publish.py --login` 으로 만든 "
            f"storage state 를 {path.name} 로 복사해야 실제 발행이 됩니다."
        ),
    }


def playwright_available() -> bool:
    try:
        import playwright  # noqa: F401
        from playwright.sync_api import sync_playwright  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _save_state() -> None:
    try:
        RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
        RESULT_PATH.write_text(
            json.dumps(_STATE, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except Exception as exc:  # noqa: BLE001
        log(f"[naver] 상태 저장 실패: {exc}")


_STATE: dict = {}


def _screenshot(page, name: str) -> str | None:
    try:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = SHOT_DIR / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.png"
        page.screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception:  # noqa: BLE001
        return None


PUBLISH_LABEL = "발행"
# 라이브 진단(2026-11-27) 상단 버튼 목록: ['예약 발행 0건', '저장', '1', '발행', ...]
# `button:has-text('발행')` 부분 일치는 이 목록의 첫 버튼 '예약 발행 0건' 을 먼저 집어 발행에 실패했다.
# → '발행' 과 정확히 일치하는 버튼만 고르고, '예약 발행' 이 들어간 버튼은 후보에서 뺀다.
PUBLISH_BLOCKLIST = ("예약 발행", "예약발행")

EDITOR_POPUP_TEXT = "작성 중인 글"  # 임시저장 복구 팝업: "작성 중인 글이 있습니다"
# 2026-11-27 라이브 진단: 팝업 제목은 STRONG.se-popup-title, 버튼은 .se-popup-container 안의 '취소'.
# 같은 문구가 숨은 템플릿에도 여러 벌 있어 is_visible() 로 보이는 것만 누른다.
EDITOR_POPUP_MARKERS = (
    ".se-popup-button-cancel",
    ".se-popup-title",
    "[class*='popup'] [class*='popup-title']",
)
EDITOR_POPUP_CANCEL = (
    ".se-popup-button-cancel",
    ".se-popup-container button:has-text('취소')",
    ".se-popup-container :text-is('취소')",
    "[class*='popup'] button:text-is('취소')",
    "[class*='popup'] button:has-text('취소')",
    "[class*='dialog'] button:text-is('취소')",
    "button:text-is('취소')",
)
HELP_PANEL_CLOSE = (
    ".se-help-panel-close-button",
    "[class*='help_panel'] [class*='close']",
    "[class*='help-panel'] [class*='close']",
    "[class*='help'] button[class*='close']",
    ".se-help-panel [class*='close']",
)
# 발행 설정 레이어(공개 범위·최종 발행)가 아직 화면에 있는지 판별하는 신호.
# 최종 '발행' 을 눌렀는데 레이어가 그대로 남아 있으면 네이버가 발행을 거부한 것이다(제목/카테고리 누락 등).
PUBLISH_LAYER_SELECTORS = (
    "[class*='publish_layer']",
    "[class*='publish-layer']",
    "[class*='layer_publish']",
    ".se-publish-layer",
    ".se-publish-setting",
)
PUBLISH_LAYER_TEXTS = ("공개 범위", "발행 설정")
# 에디터 본체가 그려졌는지 판단하는 신호 (제목란·편집 가능 영역)
EDITOR_READY_SELECTORS = (
    ".se-title-text",
    "[data-placeholder*='제목']",
    ".se-component.se-documentTitle",
    "[contenteditable='true']",
)
# 제목란 후보 — 라이브 DOM 은 DIV.se-module.se-title-text 자체가 편집 영역이다.
TITLE_SELECTORS = (
    ".se-title-text .se-text-paragraph",
    ".se-title-text",
    "[data-placeholder*='제목']",
    ".se-component.se-documentTitle [contenteditable='true']",
)
# 본문 후보 — 제목란을 제외하고 고른다.
BODY_SELECTORS = (
    ".se-component.se-text .se-text-paragraph",
    ".se-main-container .se-text-paragraph",
    ".se-content [contenteditable='true']",
    "[contenteditable='true']",
)


def _label_of(el) -> str:
    """버튼의 눈에 보이는 글자. 읽지 못하면 빈 문자열."""
    try:
        return (el.inner_text(timeout=1500) or "").replace("\n", " ").strip()
    except Exception:  # noqa: BLE001
        return ""


def _pick_publish_button(page, *, last: bool = False, exclude_box: dict | None = None):
    """'발행' 과 정확히 일치하는 보이는 버튼 하나를 고른다. '예약 발행' 은 절대 고르지 않는다.

    last=False: 상단 '발행' — 정확 일치 → 클래스 → data-click-area 순서의 첫 버튼.
    last=True : 발행 설정 레이어의 최종 '발행' — confirm 클래스/레이어 한정 선택자를 먼저 보고,
                없으면 정확 일치 버튼 중 마지막을 고른다.
    exclude_box 를 주면 같은 자리에 있는 버튼(이미 누른 상단 '발행')은 건너뛴다.
    """
    blocked = list(PUBLISH_BLOCKLIST) + (["취소", "닫기"] if last else [])
    candidates: list[tuple[str, object]] = []
    if last:
        for selector in (
            "button[class*='confirm_btn']",
            "button[class*='confirm-btn']",
            "[class*='layer'] button:text-is('발행')",
            "[class*='publish_layer'] button:text-is('발행')",
        ):
            try:
                candidates.append((selector, page.locator(selector)))
            except Exception:  # noqa: BLE001
                continue
    try:
        candidates.append(("role=button[name=발행,exact]",
                           page.get_by_role("button", name=PUBLISH_LABEL, exact=True)))
    except Exception:  # noqa: BLE001
        pass
    for selector in (
        "button:text-is('발행')",
        "button[class*='publish_btn']",
        "button[class*='publish-btn']",
        "button[data-click-area='tpb.publish']",
    ):
        try:
            candidates.append((selector, page.locator(selector)))
        except Exception:  # noqa: BLE001
            continue

    for name, locator in candidates:
        try:
            total = locator.count()
        except Exception:  # noqa: BLE001
            continue
        chosen = None
        for index in range(min(total, 25)):
            el = locator.nth(index)
            try:
                if not el.is_visible():
                    continue
            except Exception:  # noqa: BLE001
                continue
            if any(bad in _label_of(el) for bad in blocked):
                continue
            if exclude_box is not None:
                try:
                    box = el.bounding_box()
                except Exception:  # noqa: BLE001
                    box = None
                if box and all(abs(box[k] - exclude_box[k]) < 1 for k in ("x", "y", "width", "height")):
                    continue
            chosen = el
            if not last:
                break
        if chosen is not None:
            return name, chosen
    return None, None


def _visible_elements(page, selector: str, limit: int = 5) -> list:
    """선택자에 걸린 요소 중 지금 화면에 보이는 것만 돌려준다(숨은 템플릿 제외)."""
    out = []
    try:
        loc = page.locator(selector)
        total = min(loc.count(), limit)
    except Exception:  # noqa: BLE001
        return out
    for index in range(total):
        try:
            el = loc.nth(index)
            if el.is_visible():
                out.append(el)
        except Exception:  # noqa: BLE001
            continue
    return out


def _robust_click(el, timeout: int = 4000) -> str:
    """일반 클릭 → force 클릭 → JS 클릭 순서로 시도하고 쓴 방법을 돌려준다. 다 막히면 빈 문자열."""
    try:
        el.click(timeout=timeout)
        return "click"
    except Exception:  # noqa: BLE001
        pass
    try:
        el.click(timeout=timeout, force=True)
        return "force"
    except Exception:  # noqa: BLE001
        pass
    try:
        el.evaluate("(e) => e.click()")
        return "js"
    except Exception:  # noqa: BLE001
        return ""


def _dom_focus_end(el) -> bool:
    """DOM focus 로 커서를 요소 끝에 둔다.

    오버레이·도움말 패널은 마우스 클릭만 막고 DOM focus 는 막지 못한다 → 클릭이 계속 막힐 때의 확실한 수단.
    """
    try:
        return bool(el.evaluate(
            """(e) => {
                const doc = e.ownerDocument || document;
                let target = e;
                if (!target.isContentEditable) {
                    target = e.querySelector(
                        "[contenteditable='true'], [contenteditable=''], .se-text-paragraph, p"
                    ) || e;
                }
                try { target.focus(); } catch (err) {}
                try {
                    const range = doc.createRange();
                    range.selectNodeContents(target);
                    range.collapse(false);
                    const sel = doc.defaultView.getSelection();
                    sel.removeAllRanges();
                    sel.addRange(range);
                } catch (err) {}
                const active = doc.activeElement;
                return active === target || target.contains(active) || (active && active.contains(target));
            }"""
        ))
    except Exception:  # noqa: BLE001
        return False


def _same_or_inside(el, other) -> bool:
    """두 요소가 같거나 한쪽이 다른 쪽을 품고 있는지(제목란을 본문 후보에서 빼기 위한 검사).

    ElementHandle 을 JS 인자로 넘기면 직렬화되어 비교가 실패했다 → page 쪽에 표시를 남기고
    후보 요소에서 그 표시와의 관계를 본다(요소 속성은 건드리지 않는다).
    """
    try:
        other.evaluate("(e) => { window.__pickleExclude = e; }")
        return bool(el.evaluate(
            """(e) => {
                const t = window.__pickleExclude;
                return !!t && (e === t || e.contains(t) || t.contains(e));
            }"""
        ))
    except Exception:  # noqa: BLE001
        return False


def _has_text(el, text: str) -> bool:
    probe = (text or "").strip()[:24]
    if not probe:
        return True
    try:
        return probe in (el.inner_text(timeout=2000) or "")
    except Exception:  # noqa: BLE001
        return False


def _focused_editable(page) -> bool:
    """지금 키보드 포커스가 편집 가능한 요소에 있는지. 클릭이 오버레이에 먹혔는지 판별한다."""
    try:
        return bool(page.evaluate(
            """() => {
                const a = document.activeElement;
                return !!(a && (a.isContentEditable ||
                    (a.getAttribute && a.getAttribute('contenteditable') !== null)));
            }"""
        ))
    except Exception:  # noqa: BLE001
        return False


def _page_text_len(page) -> int:
    try:
        return int(page.evaluate("() => ((document.body && document.body.innerText) || '').length"))
    except Exception:  # noqa: BLE001
        return 0


def _popup_scopes(page) -> list:
    """page 와 그 하위 프레임들. 네이버 에디터는 팝업을 iframe 안에 그리는 경우가 있다.

    page.locator 는 메인 프레임만 보므로, 프레임 안의 '취소' 버튼을 놓치지 않으려면
    프레임마다 따로 찾아야 한다(메인 프레임은 page 와 겹치니 뺀다).
    """
    scopes = [page]
    try:
        main = page.main_frame
    except Exception:  # noqa: BLE001
        main = None
    try:
        frames = list(page.frames or [])
    except Exception:  # noqa: BLE001
        frames = []
    for frame in frames:
        if frame is None or frame is main or frame is page:
            continue
        scopes.append(frame)
    return scopes


def _popup_visible(page) -> bool:
    """임시저장 복구 팝업이 아직 떠 있는지(페이지·프레임 모두).

    아무 팝업(.se-popup-container)이나 잡으면 발행 설정 레이어의 '취소'를 눌러 버릴 수 있어,
    복구 팝업에만 있는 신호(제목 문구·취소 버튼 클래스)로 판단한다.
    """
    for scope in _popup_scopes(page):
        for selector in EDITOR_POPUP_MARKERS:
            if _visible_elements(scope, selector, limit=3):
                return True
        if _visible_elements(scope, f"text={EDITOR_POPUP_TEXT}", limit=3):
            return True
    return False


def _note(closed: list[str], label: str) -> None:
    """닫기 로그에 같은 문구를 두 번 남기지 않는다(재시도 루프 대비)."""
    if label not in closed:
        closed.append(label)


def _close_help_panel(page, closed: list[str]) -> bool:
    """도움말 패널을 닫는다. 제목란·팝업 '취소' 버튼 위를 덮어 클릭을 가로막는 주범이다.

    반환: 이번 호출에서 실제로 닫았으면 True.
    """
    for scope in _popup_scopes(page):
        for selector in HELP_PANEL_CLOSE:
            visible = _visible_elements(scope, selector, limit=3)
            if not visible:
                continue
            how = _robust_click(visible[0], 3000)
            if not how:
                continue
            page.wait_for_timeout(500)
            _note(closed, f"도움말 패널 닫기({selector} · {how})")
            return True
    return False


def _cancel_candidates(page) -> list[tuple[str, object]]:
    """임시저장 복구 팝업의 '취소' 후보 — 페이지와 프레임을 함께 본다."""
    found: list[tuple[str, object]] = []
    seen: set[int] = set()
    for scope in _popup_scopes(page):
        for selector in EDITOR_POPUP_CANCEL:
            for el in _visible_elements(scope, selector, limit=4):
                if id(el) in seen:
                    continue
                seen.add(id(el))
                found.append((selector, el))
        try:
            role_btn = scope.get_by_role("button", name="취소", exact=True)
            for index in range(min(role_btn.count(), 4)):
                el = role_btn.nth(index)
                try:
                    if not el.is_visible():
                        continue
                except Exception:  # noqa: BLE001
                    continue
                if id(el) in seen:
                    continue
                seen.add(id(el))
                found.append(("role=button[취소]", el))
        except Exception:  # noqa: BLE001
            continue
    return found


def _cancel_popup_once(page, closed: list[str]) -> bool:
    """취소 버튼 하나를 눌러 본다. 하나라도 눌렀으면 True."""
    for selector, el in _cancel_candidates(page):
        how = _robust_click(el, 3000)
        if not how:
            continue
        page.wait_for_timeout(900)
        _note(closed, f"임시저장 팝업 취소({selector} · {how})")
        return True
    return False


def _dismiss_popups(page) -> list[str]:
    """에디터 진입을 막는 도움말 패널·임시저장 복구 팝업을 닫는다. 없으면 조용히 넘어간다.

    '취소' 는 복구하지 않고 새 글로 시작한다는 뜻 — 자동 발행에는 빈 에디터가 필요하다.

    순서가 핵심이다. 도움말 패널(백드롭)이 팝업의 '취소' 버튼 위를 덮고 있으면 취소 클릭이
    조용히 실패해 팝업이 그대로 남고, 발행 시점에야 닫혀 제목 입력이 무효가 된다
    (VPS 로그 2026-12-03). → 도움말 패널 먼저 → 팝업 취소 → 남으면 패널 다시 닫고 재시도 → Esc.
    """
    closed: list[str] = []

    # 1) 도움말 패널부터 — 팝업 버튼을 가로막는 백드롭을 먼저 걷어낸다.
    _close_help_panel(page, closed)

    # 2) 임시저장 복구 팝업 취소: page 뿐 아니라 프레임 안의 취소 버튼도 찾아 누른다.
    for _attempt in range(3):
        if not _popup_visible(page):
            break
        if _cancel_popup_once(page, closed):
            continue
        # 취소 버튼을 못 눌렀다 → 도움말 패널/백드롭이 되살아났는지 보고 한 번 더 시도한다.
        if not _close_help_panel(page, closed):
            break
        if not _cancel_popup_once(page, closed):
            break

    # 3) Esc 로 닫히는 팝업도 있다.
    if _popup_visible(page):
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(700)
            label = "임시저장 팝업 Esc"
            if _popup_visible(page):
                label = "임시저장 팝업 Esc(효과 없음)"
            _note(closed, label)
        except Exception:  # noqa: BLE001
            pass

    # 4) 이후 제목·본문 클릭이 막히지 않도록 마지막에 도움말 패널을 한 번 더 확인한다.
    _close_help_panel(page, closed)

    if _popup_visible(page):
        log("[naver] 임시저장 팝업이 아직 남아 있습니다 → 제목란은 DOM focus 로 잡습니다.")
    if closed:
        log("[naver] 에디터 팝업 정리 · " + ", ".join(closed))
    return closed


def _wait_editor_ready(page, timeout_ms: int = 20000) -> bool:
    """에디터 본체(제목란·편집 영역)가 그려질 때까지 잠깐 기다린다."""
    deadline = time.time() + timeout_ms / 1000
    while True:
        for selector in EDITOR_READY_SELECTORS:
            if _visible_elements(page, selector, limit=3):
                return True
        if time.time() >= deadline:
            return False
        page.wait_for_timeout(400)


def _find_title(page, timeout_ms: int = 15000):
    """제목란 요소와 그 선택자를 돌려준다. 없으면 (None, '')."""
    deadline = time.time() + timeout_ms / 1000
    while True:
        for selector in TITLE_SELECTORS:
            visible = _visible_elements(page, selector, limit=5)
            if visible:
                return visible[0], selector
        if time.time() >= deadline:
            return None, ""
        page.wait_for_timeout(500)


def _find_body(page, exclude=None, timeout_ms: int = 10000):
    """본문 입력란(제목란 제외)과 그 선택자를 돌려준다. 없으면 (None, '')."""
    deadline = time.time() + timeout_ms / 1000
    while True:
        for selector in BODY_SELECTORS:
            visible = _visible_elements(page, selector, limit=25)
            if exclude is not None:
                visible = [el for el in visible if not _same_or_inside(el, exclude)]
            if visible:
                return visible[-1], selector
        if time.time() >= deadline:
            return None, ""
        page.wait_for_timeout(500)


# 클릭 뒤 이 포커스 상태면 '제목란을 잡았다' 로 보고 입력을 시도한다.
TYPING_FOCUS_STATES = ("editable", "iframe", "inside")


def _focus_state(el) -> str:
    """클릭 뒤 키보드 포커스가 제목 영역(또는 iframe)에 있는지 판정한다.

    SmartEditor ONE 은 제목란을 iframe 안에 그리는 경우가 있어, 문서 activeElement 가 iframe 이면
    그 안이 편집 영역일 가능성이 높다. 클릭 직후 _focused_editable 이 False 라고 바로 포기하면
    2026-12-03 처럼 제목이 js-value 로 떨어지므로, 이 판정으로 한 번 더 확인한다.

    반환: "editable"(편집 가능 요소) | "iframe" | "inside"(제목 요소 안) | ""(그 밖)
    """
    try:
        return str(el.evaluate(
            """(e) => {
                const doc = e.ownerDocument || document;
                const a = doc.activeElement;
                if (!a) return '';
                const tag = (a.tagName || '').toLowerCase();
                if (tag === 'iframe' || tag === 'frame') return 'iframe';
                if (a.isContentEditable ||
                    (a.getAttribute && a.getAttribute('contenteditable') !== null)) {
                    return 'editable';
                }
                if (a === e || (e.contains && e.contains(a)) || (a.contains && a.contains(e))) {
                    return 'inside';
                }
                return '';
            }"""
        ) or "")
    except Exception:  # noqa: BLE001
        return ""


def _clipboard_paste_text(page, el, text: str) -> bool:
    """클립보드에 글자를 넣고 Control+V 로 붙여넣는다 — 에디터 모델 반영용 폴백.

    insert_text 는 keydown/input 만 만들어 ProseMirror(SmartEditor) 내부 문서가 받지 않을 수 있다.
    paste 는 에디터가 직접 처리하므로 제목이 실제 글 상태에 들어간다.
    붙여넣기 대상이 엉뚱한 곳(본문)이 되지 않도록 반드시 제목란에 포커스를 잡은 뒤에만 누른다.
    """
    if not (text or "").strip():
        return False
    try:
        wrote = page.evaluate(
            """async (value) => {
                try {
                    await navigator.clipboard.writeText(value);
                    return 'clipboard';
                } catch (err) {}
                // 권한이 없으면 임시 textarea + execCommand('copy') 로 대체한다.
                try {
                    const area = document.createElement('textarea');
                    area.value = value;
                    area.setAttribute('readonly', '');
                    area.style.position = 'fixed';
                    area.style.top = '-1000px';
                    (document.body || document.documentElement).appendChild(area);
                    area.select();
                    const ok = document.execCommand('copy');
                    area.remove();
                    return ok ? 'execCommand' : '';
                } catch (err) {
                    return '';
                }
            }""",
            text,
        )
    except Exception:  # noqa: BLE001
        return False
    if not wrote:
        return False
    if not _dom_focus_end(el):
        # 포커스를 제목란으로 못 돌리면 붙여넣기가 본문으로 갈 수 있다 → 중단.
        return False
    try:
        page.keyboard.press("Control+V")
    except Exception:  # noqa: BLE001
        return False
    page.wait_for_timeout(600)
    return _has_text(el, text)


def _type_text(page, el, text: str) -> str:
    """지금 포커스에 글자를 넣는다 — insert_text → 클립보드 붙여넣기. 성공한 방법을 돌려준다."""
    page.keyboard.insert_text(text)
    page.wait_for_timeout(400)
    if _has_text(el, text):
        return "insert"
    if _clipboard_paste_text(page, el, text):
        return "paste"
    return ""


def _type_into(page, el, text: str, *, allow_force: bool = True) -> str:
    """제목란에 글자를 넣는다: 일반 클릭 → force 클릭 → DOM focus → 클립보드 붙여넣기.

    클릭이 오버레이에 먹히면 포커스가 엉뚱한 곳으로 가므로, 클릭 뒤 포커스가 제목 영역인지
    먼저 확인한 뒤에만 입력한다(팝업의 '확인' 등을 잘못 누르지 않게). 다만 _focused_editable 이
    False 여도 activeElement 가 iframe 이거나 제목 영역 안이면 입력을 시도한다(VPS 로그 2026-12-03:
    포커스가 iframe 안에 있어 제목 입력이 매번 js-value 로 떨어졌다). 글자가 실제로 들어갔는지는
    _has_text 로 확인하므로 잘못된 곳에 입력해도 그대로 성공 처리되지는 않는다.
    """
    modes = [("click", False)]
    if allow_force:
        modes.append(("force", True))
    for mode, force in modes:
        try:
            el.click(timeout=6000, force=force)
        except Exception:  # noqa: BLE001
            continue
        page.wait_for_timeout(300)
        if not _focused_editable(page):
            state = _focus_state(el)
            if state not in TYPING_FOCUS_STATES:
                continue
            log(f"[naver] 클릭 후 포커스가 편집 영역 밖(activeElement={state}) → 입력 시도")
        how = _type_text(page, el, text)
        if how == "insert":
            return mode
        if how == "paste":
            return f"{mode}+clipboard"
    if _dom_focus_end(el):
        how = _type_text(page, el, text)
        if how == "insert":
            return "dom-focus"
        if how == "paste":
            return "dom-focus+clipboard"
    return ""


def _publish_layer_visible(page) -> bool:
    """발행 설정 레이어가 아직 화면에 있는지 — 남아 있으면 최종 발행이 거부된 것이다."""
    try:
        current = page.url or ""
    except Exception:  # noqa: BLE001
        current = ""
    if _is_post_url(current) or "nid.naver.com" in current:
        return False
    for selector in PUBLISH_LAYER_SELECTORS:
        if _visible_elements(page, selector, limit=3):
            return True
    for text in PUBLISH_LAYER_TEXTS:
        if _visible_elements(page, f"text={text}", limit=2):
            return True
    return False


def _click_publish(page, notes: list | None = None) -> str:
    """스마트에디터 ONE 의 '발행' 버튼 → 발행 설정 레이어의 최종 '발행' 까지 누른다.

    notes 를 주면 최종 버튼의 disabled 여부와 클릭 뒤 발행 설정 레이어가 남아 있는지를 기록한다
    (발행이 거부되면 레이어가 닫히지 않은 채 토스트만 잠깐 든다).
    """
    _dismiss_popups(page)
    name, btn = _pick_publish_button(page)
    if btn is None:
        # 도움말 패널·팝업이 버튼을 가리고 있을 수 있어 한 번 더 정리하고 재시도한다.
        _dismiss_popups(page)
        name, btn = _pick_publish_button(page)
    if btn is None:
        raise RuntimeError("발행 버튼을 찾지 못했습니다. 네이버 에디터 구조가 바뀌었을 수 있습니다.")
    try:
        top_box = btn.bounding_box()
    except Exception:  # noqa: BLE001
        top_box = None
    log(f"[naver] 발행 버튼 클릭 · {name} · '{_label_of(btn)}'")
    try:
        btn.click(timeout=8000)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"발행 버튼 클릭 실패({name}): {exc}") from exc
    page.wait_for_timeout(1800)

    # 발행 설정 레이어: 공개 범위(전체 공개) 확인 후 최종 발행
    try:
        for label in ("전체 공개", "공개"):
            opt = page.get_by_text(label, exact=True).first
            if opt.count() and opt.is_visible():
                opt.click(timeout=4000)
                break
    except Exception:  # noqa: BLE001
        pass

    # 최종 발행 버튼: 정확 일치 우선. 레이어가 늦게 뜨는 경우를 대비해 최대 8초 기다린다.
    confirm = None
    confirm_name = ""
    deadline = time.time() + 8
    while True:
        confirm_name, confirm = _pick_publish_button(page, last=True, exclude_box=top_box)
        if confirm is not None or time.time() >= deadline:
            break
        page.wait_for_timeout(500)
    if confirm is None:
        return "second_click_missing"
    # 발행이 거부된 경우 이 버튼이 disabled 인 채로 남아 있다 → 로그·메시지에 남긴다.
    disabled = None
    try:
        disabled = bool(confirm.is_disabled())
    except Exception:  # noqa: BLE001
        disabled = None
    if disabled is not None:
        note = f"최종 발행 버튼 disabled={disabled}"
        log(f"[naver] {note}")
        if notes is not None:
            notes.append(note)
    log(f"[naver] 최종 발행 버튼 클릭 · {confirm_name} · '{_label_of(confirm)}'")
    try:
        confirm.click(timeout=8000)
    except Exception as exc:  # noqa: BLE001
        log(f"[naver] 최종 발행 버튼 클릭 실패 · {exc}")
        return "second_click_missing"
    page.wait_for_timeout(2500)
    if _publish_layer_visible(page):
        note = "발행 설정 레이어가 클릭 후에도 남아 있음(발행이 거부됐을 수 있음)"
        log(f"[naver] {note}")
        if notes is not None:
            notes.append(note)
    return "ok"


def _is_post_url(url: str) -> bool:
    """발행된 글 주소인지 — PostView.naver 또는 blog.naver.com/{BLOG_ID}/<글번호>."""
    text = (url or "").strip()
    if not text:
        return False
    if POST_VIEW in text:
        return True
    return bool(POST_URL_RE.search(text))


def _new_poll_diag() -> dict:
    """_wait_published_url 이 폴링 중에 모은 화면 진단 버킷."""
    return {"urls": [], "toasts": [], "popups": [], "texts": [], "samples": 0}


def _sample_publish_screen(page, diag: dict | None) -> None:
    """폴링 한 번마다 화면의 토스트/팝업 문구를 누적한다.

    네이버 토스트("제목을 입력해 주세요", "카테고리를 선택해 주세요", 일일 한도 초과 등)는
    2~3초 만에 사라져서 마지막에 한 번 읽으면 이미 없다. 그래서 0.5초 폴링 때마다
    _DIAG_JS 로 샘플을 뜨고, 서로 다른 문구만 중복 없이 모은다.
    """
    if not isinstance(diag, dict):
        return
    diag["samples"] = int(diag.get("samples") or 0) + 1
    try:
        data = page.evaluate(_DIAG_JS) or {}
    except Exception:  # noqa: BLE001
        return
    if not isinstance(data, dict):
        return
    for key in ("toasts", "popups"):
        bucket = diag.setdefault(key, [])
        for raw in data.get(key) or []:
            text = _squash(str(raw))[:160]
            if text and text not in bucket and len(bucket) < 6:
                bucket.append(text)
    text = _squash(str(data.get("text") or ""))[:120]
    if text:
        texts = diag.setdefault("texts", [])
        if text not in texts and len(texts) < 3:
            texts.append(text)
    url = str(data.get("url") or "")
    if url:
        urls = diag.setdefault("urls", [])
        if url not in urls and len(urls) < 4:
            urls.append(url)


def _wait_published_url(
    page,
    timeout_s: float | None = None,
    interval_s: float = PUBLISH_REDIRECT_INTERVAL,
    diag: dict | None = None,
) -> tuple[str, str]:
    """최종 발행 버튼을 누른 뒤 글 주소로 넘어가는지 폴링한다.

    반환: ("published", 글주소) | ("login_expired", 현재주소) | ("unverified", 마지막 주소)
    · 0.5초 간격으로 URL 을 확인하고, PostView.naver 또는 blog.naver.com/{BLOG_ID}/<숫자> 면 성공.
    · 폴링 도중 nid.naver.com 으로 가면 세션 만료로 정확히 분류한다.
    · diag 를 주면 매 회차 화면의 토스트/팝업 문구를 그 dict 에 누적한다(순식간에 사라지는
      경고를 놓치지 않기 위해). 제한 시간 안에 확인되지 않으면 마지막 URL 을 돌려주고
      호출부가 진단 메시자를 남긴다.
    """
    timeout = PUBLISH_REDIRECT_TIMEOUT if timeout_s is None else timeout_s
    deadline = time.time() + max(0.0, float(timeout))
    last_url = ""
    while True:
        try:
            current = page.url or ""
        except Exception:  # noqa: BLE001
            current = ""
        if current:
            last_url = current
        if "nid.naver.com" in current:
            return "login_expired", current
        if _is_post_url(current):
            return "published", current
        _sample_publish_screen(page, diag)
        remaining = deadline - time.time()
        if remaining <= 0:
            return "unverified", last_url
        pause = min(interval_s, remaining)
        try:
            # 0ms 대기는 아무것도 기다리지 않아 루프가 제한 시간을 못 넘길 수 있다 → 최소 1ms.
            page.wait_for_timeout(max(1, int(pause * 1000)))
        except Exception:  # noqa: BLE001
            time.sleep(max(0.001, pause))


def _squash(text: str) -> str:
    """공백·줄바꿈을 한 칸으로 줄인 한 줄 문자열."""
    return " ".join((text or "").split())


# 발행 실패 시 화면에 떠 있는 팝업/경고문과 본문 일부를 한 번에 읽는다(캡차·오류 메시지 진단용).
_DIAG_JS = """() => {
    const squash = (s) => (s || '').replace(/\\s+/g, ' ').trim();
    const visible = (el) => {
        if (!el || !el.getBoundingClientRect) return false;
        const rect = el.getBoundingClientRect();
        const style = el.ownerDocument.defaultView.getComputedStyle(el);
        return rect.width > 0 && rect.height > 0 &&
            style.display !== 'none' && style.visibility !== 'hidden' &&
            parseFloat(style.opacity || '1') > 0.05;
    };
    const selectors = ['.se-popup-container', '.layer_popup', '[class*="layer_popup"]',
                       '[class*="popup-container"]', '[role="alertdialog"]', '[role="alert"]'];
    const collect = (list, out, limit) => {
        for (const selector of list) {
            for (const el of document.querySelectorAll(selector)) {
                if (!visible(el)) continue;
                const text = squash(el.innerText);
                if (text && out.indexOf(text) === -1) out.push(text);
                if (out.length >= limit) return;
            }
            if (out.length >= limit) return;
        }
    };
    const popups = [];
    collect(selectors, popups, 3);
    // 발행을 막은 이유는 대개 대화상자가 아니라 토스트·오류 문구로만 나온다.
    const toasts = [];
    collect(['.se-toast', '[class*="toast"]', '[class*="alert"]', '[class*="error_msg"]',
             '[class*="error-msg"]', '[class*="errorMessage"]'], toasts, 3);
    for (const text of popups) {
        const index = toasts.indexOf(text);
        if (index !== -1) toasts.splice(index, 1);
    }
    return {url: location.href, popups: popups, toasts: toasts,
            text: squash((document.body && document.body.innerText) || '').slice(0, 300)};
}"""


def _publish_diagnostics(page) -> dict:
    """발행 실패 시 화면 요약 — 현재 URL·보이는 팝업/경고문·화면 글자 일부."""
    try:
        data = page.evaluate(_DIAG_JS) or {}
    except Exception:  # noqa: BLE001
        data = {}
    if not isinstance(data, dict):
        data = {}
    url = str(data.get("url") or "")
    if not url:
        try:
            url = page.url or ""
        except Exception:  # noqa: BLE001
            url = ""
    popups: list[str] = []
    for raw in data.get("popups") or []:
        text = _squash(str(raw))
        if text and text not in popups:
            popups.append(text)
    toasts: list[str] = []
    for raw in data.get("toasts") or []:
        text = _squash(str(raw))
        if text and text not in toasts and text not in popups:
            toasts.append(text)
    return {"url": url, "popups": popups[:3], "toasts": toasts[:3],
            "text": _squash(str(data.get("text") or ""))[:200]}


_RESPONSE_ERROR_KEY = re.compile(
    r'"(?:error|errorCode|errorMessage|error_message|isError|resultCode|failReason)"'
)


def _response_note(response, *, limit: int = 200) -> str | None:
    """발행 중 네이버 응답에서 실패 신호(4xx/5xx · 에러 JSON)만 뽑아 한 줄로 만든다.

    네이버 에디터는 200 응답에 {result:{error:...}} 로 실패를 돌려주는 경우가 있어
    상태코드만 보면 놓친다. 실패가 아니면 None.
    """
    try:
        url = str(response.url or "")
    except Exception:  # noqa: BLE001
        return None
    if not url or "naver.com" not in url:
        return None
    try:
        status = int(response.status)
    except Exception:  # noqa: BLE001
        status = 0
    if status >= 400:
        detail = f"HTTP {status}"
    elif 200 <= status < 300:
        detail = "에러 JSON"
    else:
        return None
    try:
        headers = response.headers or {}
    except Exception:  # noqa: BLE001
        headers = {}
    body = ""
    if detail == "에러 JSON":
        ctype = str(headers.get("content-type") or headers.get("Content-Type") or "").lower()
        if "json" not in ctype:
            return None
        try:
            payload = json.dumps(response.json(), ensure_ascii=False)
        except Exception:  # noqa: BLE001
            return None
        if not _RESPONSE_ERROR_KEY.search(payload):
            return None
        body = payload[:limit]
    if not body:
        try:
            body = (response.text() or "")
        except Exception:  # noqa: BLE001
            body = ""
    return _squash(f"{detail} {url} {body}")[: max(60, limit + 60)]


def _network_error_notes(responses, limit: int = 3) -> list[str]:
    """모아 둔 응답에서 실패 신호만 뽑는다(최근 것부터 확인해 오래된 순서로 돌려준다)."""
    notes: list[str] = []
    try:
        items = list(responses)[-12:]
    except Exception:  # noqa: BLE001
        items = []
    for response in reversed(items):
        try:
            note = _response_note(response)
        except Exception:  # noqa: BLE001
            note = None
        if not note or note in notes:
            continue
        notes.append(note)
        if len(notes) >= limit:
            break
    return list(reversed(notes))


def _publish_unverified_message(page, dialogs=(), network_errors=(), polled=None, notes=()) -> str:
    """글 주소를 확인하지 못했을 때 남길 진단 메시지(URL·경고창·팝업·토스트·실패 응답·화면 일부).

    polled 는 _wait_published_url 이 폴링 중에 모은 진단(_new_poll_diag) — 2~3초 만에 사라진
    토스트도 여기서 '폴링 수집' 으로 함께 실린다. notes 는 발행 버튼 상태(disabled 여부,
    발행 설정 레이어 잔류) 같은 _click_publish 기록이다.
    """
    diag = _publish_diagnostics(page)
    parts = [
        f"발행 버튼은 눌렀지만 {PUBLISH_REDIRECT_TIMEOUT:.0f}초 안에 글 주소를 확인하지 못했습니다."
    ]
    if diag["url"]:
        parts.append(f"URL {diag['url']}")
    seen: set[str] = set()
    for message in list(dialogs)[-3:]:
        text = _squash(str(message))[:120]
        parts.append(f"경고창 '{text}'" if text else "경고창(빈 메시지)")
        if text:
            seen.add(text)
    for popup in diag["popups"]:
        parts.append(f"팝업 '{popup[:160]}'")
        seen.add(popup[:160])
    for toast in diag.get("toasts") or []:
        parts.append(f"토스트 '{toast[:160]}'")
        seen.add(toast[:160])
    # 폴링 중에만 보였던 문구 — 마지막 화면에는 이미 사라졌지만 발행을 막은 이유가 여기에 있다.
    for toast in list((polled or {}).get("toasts") or []):
        text = str(toast)[:160]
        if not text or text in seen:
            continue
        parts.append(f"토스트(폴링 수집) '{text}'")
        seen.add(text)
    for popup in list((polled or {}).get("popups") or []):
        text = str(popup)[:160]
        if not text or text in seen:
            continue
        parts.append(f"팝업(폴링 수집) '{text}'")
        seen.add(text)
    for note in list(notes)[:4]:
        text = _squash(str(note))[:120]
        if text:
            parts.append(f"상태 '{text}'")
    for error in list(network_errors)[-3:]:
        text = _squash(str(error))[:200]
        if text:
            parts.append(f"응답 '{text}'")
    if diag["text"]:
        parts.append(f"화면 '{diag['text'][:160]}'")
    for text in list((polled or {}).get("texts") or [])[:2]:
        text = str(text)[:120]
        if text and text not in diag["text"] and f"화면 '{text}'" not in parts:
            parts.append(f"화면(폴링) '{text}'")
    parts.append("네이버에서 직접 확인해 주세요.")
    return " · ".join(parts)


def _publish_login_expired_message(page) -> str:
    """발행 도중 로그인 화면으로 튕겼을 때 남길 메시지."""
    diag = _publish_diagnostics(page)
    parts = [
        "발행 버튼을 누른 뒤 네이버 로그인 화면(nid.naver.com)으로 넘어갔습니다. "
        "storage state 를 다시 만들어 주세요."
    ]
    if diag["url"]:
        parts.append(f"URL {diag['url']}")
    if diag["text"]:
        parts.append(f"화면 '{diag['text'][:160]}'")
    return " · ".join(parts)


def _paste_body(page, el, html: str, text: str) -> str:
    """본문 입력란을 잡고 HTML 을 클립보드로 붙여넣는다. 본문이 비면 일반 텍스트로 대체한다."""
    how = _robust_click(el, 6000)
    focused = _focused_editable(page)
    if not how or not focused:
        if _dom_focus_end(el):
            how = f"{how}+dom-focus" if how else "dom-focus"
    page.wait_for_timeout(300)

    before = _page_text_len(page)
    want = max(8, min(len(text or ""), 4000) * 0.4)
    if html:
        try:
            page.evaluate(
                """async (payload) => {
                    const item = new ClipboardItem({
                        'text/html': new Blob([payload.html], {type: 'text/html'}),
                        'text/plain': new Blob([payload.text], {type: 'text/plain'})
                    });
                    await navigator.clipboard.write([item]);
                }""",
                {"html": html, "text": text},
            )
            page.keyboard.press("Control+V")
            page.wait_for_timeout(2500)
            if _page_text_len(page) - before >= want:
                return f"{how}+clipboard"
            log("[naver] 클립보드 붙여넣기 후 본문이 비어 있음 → 일반 텍스트로 대체")
        except Exception as exc:  # noqa: BLE001
            log(f"[naver] HTML 붙여넣기 실패 → 일반 텍스트로 대체: {exc}")

    if not _focused_editable(page):
        _dom_focus_end(el)
    if not _focused_editable(page):
        # 붙여넣기 과정에서 문단이 다시 그려졌을 수 있어 본문 입력란을 한 번 더 찾아 포커스를 준다.
        refound, _ref_sel = _find_body(page, None, timeout_ms=4000)
        if refound is not None:
            _dom_focus_end(refound)
    page.keyboard.insert_text((text or "")[:4000])
    page.wait_for_timeout(1200)
    return f"{how}+text"


def _set_title_value(el, title: str) -> str:
    """마지막 수단: 에디터에 직접 값을 넣는다. 쓴 방법("insertText"/"textContent"/"")을 돌려준다.

    textContent 대입은 DOM 만 바뀌고 SmartEditor(ProseMirror) 내부 모델은 비어 있어, 발행할 때
    "제목을 입력해 주세요" 로 되돌아갔다(VPS 로그 2026-12-03). → 브라우저 편집 명령
    (selectAll + insertText)을 먼저 쓴다. execCommand 는 실제 편집 명령이라 에디터가 변경을
    자기 문서에 반영한다. 단, 선택 범위를 제목 편집 호스트 안으로 한정한다 — 범위가 본문까지
    번지면 insertText 가 본문을 지운다. 막히면 예전 방식(textContent + input)으로 대체한다.
    """
    try:
        how = el.evaluate(
            """(e, value) => {
                const doc = e.ownerDocument || document;
                let target = e;
                if (!target.isContentEditable) {
                    target = e.querySelector(
                        "[contenteditable='true'], [contenteditable=''], .se-text-paragraph, p"
                    ) || e;
                }
                try { target.focus(); } catch (err) {}

                const hostOf = (node) => {
                    let current = node;
                    while (current && current !== doc.body && current !== doc.documentElement) {
                        if (current.isContentEditable) return current;
                        current = current.parentElement;
                    }
                    return null;
                };
                const scope = hostOf(target);
                const scoped = !!scope && (scope === e || e.contains(scope));
                if (scoped) {
                    try {
                        const selection = doc.defaultView.getSelection();
                        const range = doc.createRange();
                        range.selectNodeContents(scope);
                        selection.removeAllRanges();
                        selection.addRange(range);
                    } catch (err) {}
                    let selected = false;
                    try { selected = doc.execCommand('selectAll', false, null); } catch (err) { selected = false; }
                    if (selected) {
                        try {
                            if (doc.execCommand('insertText', false, value)) return 'insertText';
                        } catch (err) {}
                    }
                }
                try {
                    target.textContent = value;
                    target.dispatchEvent(new InputEvent('input', {
                        bubbles: true, inputType: 'insertText', data: value
                    }));
                    return 'textContent';
                } catch (err) {
                    return '';
                }
            }""",
            title,
        )
    except Exception:  # noqa: BLE001
        how = ""
    return str(how or "")


def _title_text_of(el) -> str:
    """제목란에 지금 들어 있는 글자(없거나 못 읽으면 빈 문자열)."""
    try:
        return (el.inner_text(timeout=2000) or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _ensure_title_text(page, title_el, title_selector: str, title: str) -> str:
    """발행 직전 제목 확인 — 팝업이 이때 닫혔다면 js-value 제목이 사라질 수 있다.

    팝업이 살아 있는 동안 DOM 으로 우회 입력한 제목(js-value)은 네이버 에디터 내부 상태에
    반영되지 않아, 팝업이 닫힌 뒤 제목란이 비어 버리면 발행이 무효가 된다.
    제목란이 비어 있으면 정상 입력으로 다시 넣는다(이미 들어 있으면 중복 입력하지 않는다).

    반환: 재입력에 쓴 방법("click"/"force"/"dom-focus"/"…+clipboard"/"js-value(insertText)") 또는 ""(그대로 둠).
    """
    if not (title or "").strip():
        return ""
    if _popup_visible(page):
        _dismiss_popups(page)
    target = title_el
    selector = title_selector
    fresh, fresh_selector = _find_title(page, timeout_ms=5000)
    if fresh is not None:
        target, selector = fresh, fresh_selector
    if _title_text_of(target):
        return ""
    how = _type_into(page, target, title, allow_force=not _popup_visible(page))
    if not how:
        try:
            method = _set_title_value(target, title)
            how = f"js-value({method})" if method else "js-value"
        except Exception:  # noqa: BLE001
            return ""
    page.wait_for_timeout(400)
    return f"{selector or title_selector} · {how}"


def _fill_editor(page, draft: dict) -> None:
    title = (draft.get("seo_title") or draft.get("post_title") or "").strip()[:100]
    html = draft.get("body_html") or ""
    text = draft.get("body_text") or ""

    # 1) 본체가 그려지기 전에 팝업을 건드리면 아무것도 못 닫는다 → 제목란이 보일 때까지 잠깐 기다린다.
    if not _wait_editor_ready(page, timeout_ms=20000):
        log("[naver] 에디터 제목란이 늦게 뜹니다 → 팝업 정리 후 다시 확인")

    # 2) '작성 중인 글이 있습니다' 팝업은 본체가 그려진 뒤 늦게 뜬다 → 800ms 기다렸다가 닫는다.
    page.wait_for_timeout(800)
    _dismiss_popups(page)
    if _popup_visible(page):
        # 첫 시도에서 못 닫았으면 레이어가 다 그려질 시간을 주고 한 번 더 시도한다.
        page.wait_for_timeout(700)
        _dismiss_popups(page)
    if not _wait_editor_ready(page, timeout_ms=15000):
        raise RuntimeError("네이버 에디터가 열리지 않았습니다(제목란 없음).")

    # 3) 제목 — 팝업이 남아 있으면 force 클릭은 팝업 버튼을 눌러 버릴 수 있으니 DOM focus 로 잡는다.
    title_el, title_selector = _find_title(page, timeout_ms=15000)
    if title_el is None:
        raise RuntimeError("제목 입력란을 찾지 못했습니다.")
    how = _type_into(page, title_el, title, allow_force=not _popup_visible(page))
    if how:
        log(f"[naver] 제목 입력 · {title_selector} · {how}")
    else:
        try:
            method = _set_title_value(title_el, title)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"제목 입력란 클릭 실패({title_selector}): {exc}") from exc
        page.wait_for_timeout(400)
        log(f"[naver] 제목 입력 · {title_selector} · js-value({method or 'none'})")

    page.wait_for_timeout(500)

    # 4) 본문 — 제목란과 겹치지 않는 편집 영역을 고른다. 없으면 제목에서 Enter 로 첫 문단을 만든다.
    body_el, body_selector = _find_body(page, title_el, timeout_ms=8000)
    if body_el is None:
        _dom_focus_end(title_el)
        page.keyboard.press("Enter")
        page.wait_for_timeout(1400)
        body_el, body_selector = _find_body(page, title_el, timeout_ms=14000)
    if body_el is None:
        raise RuntimeError("본문 입력란을 찾지 못했습니다.")

    how = _paste_body(page, body_el, html, text)
    log(f"[naver] 본문 입력 · {body_selector} · {how} · {len(text)}자")

    # 5) 발행 직전 안전장치: 팝업이 그 사이 닫혔다면 js-value 제목이 비었을 수 있다 → 확인 후 재입력.
    retyped = _ensure_title_text(page, title_el, title_selector, title)
    if retyped:
        log(f"[naver] 제목 재입력 · {retyped}")


def publish_draft(draft: dict, headless: bool = True) -> dict:
    """초안 1건을 네이버에 발행한다. (status, url, message) 를 담은 dict 반환."""
    from playwright.sync_api import sync_playwright

    started = time.time()
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--lang=ko-KR"],
        )
        context = browser.new_context(
            storage_state=str(STATE_PATH),
            locale="ko-KR",
            timezone_id="Asia/Seoul",
            viewport={"width": 1440, "height": 1000},
        )
        try:
            context.grant_permissions(
                ["clipboard-read", "clipboard-write"], origin="https://blog.naver.com"
            )
        except Exception:  # noqa: BLE001
            pass
        page = context.new_page()
        shot = None
        # 발행 중 뜨는 alert 는 기록해 두고 닫는다(캡차·오류 문구를 진단 메시지에 남기기 위해).
        dialogs: list[str] = []

        def _on_dialog(dialog) -> None:
            try:
                dialogs.append(dialog.message or "")
            except Exception:  # noqa: BLE001
                dialogs.append("")
            try:
                dialog.dismiss()
            except Exception:  # noqa: BLE001
                pass

        try:
            page.on("dialog", _on_dialog)
        except Exception:  # noqa: BLE001
            pass

        # 발행이 막힌 이유는 4xx/5xx 나 에러 JSON 으로만 남는 경우가 많아 응답도 함께 모아 둔다.
        # 핸들러 안에서 body 를 읽으면 발행 흐름을 막을 수 있어, 읽기는 실패 진단 시점에 한다.
        network_responses: list = []

        def _on_response(response) -> None:
            if len(network_responses) < 12:
                network_responses.append(response)

        try:
            page.on("response", _on_response)
        except Exception:  # noqa: BLE001
            pass
        try:
            page.goto(EDITOR_URL.format(blog_id=BLOG_ID), wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            if "nid.naver.com" in page.url:
                shot = _screenshot(page, "login-expired")
                return {"status": "login_expired", "url": None, "shot": shot,
                        "message": "네이버 로그인 화면으로 넘어갔습니다. storage state 를 다시 만들어 주세요."}
            _fill_editor(page, draft)
            click_notes: list[str] = []
            result = _click_publish(page, click_notes)
            if result != "ok":
                shot = _screenshot(page, "publish-unconfirmed")
                diag = _publish_diagnostics(page)
                detail = [f"URL {diag['url']}"] if diag["url"] else []
                detail += [f"팝업 '{p[:160]}'" for p in diag["popups"]]
                detail += [f"토스트 '{t[:160]}'" for t in diag.get("toasts") or []]
                detail += [f"상태 '{_squash(str(n))[:120]}'" for n in click_notes]
                detail += [f"응답 '{_squash(str(e))[:200]}'"
                           for e in _network_error_notes(network_responses)]
                message = "발행 설정 창의 최종 발행 버튼을 찾지 못했습니다."
                if detail:
                    message = f"{message} · " + " · ".join(detail)
                return {"status": "failed", "url": None, "shot": shot,
                        "message": message}
            # 고정 3초 대기 + URL 1회 확인 대신, 최대 15초 동안 0.5초 간격으로 폴링한다.
            # 네이버가 발행 후 화면을 늦게 넘기거나 PostView 대신 blog.naver.com/{id}/<숫자> 로
            # 보내는 경우를 놓쳐 "글 주소를 확인하지 못했습니다" 가 반복됐다.
            # 폴링할 때마다 화면 진단을 모아 2~3초 만에 사라지는 토스트도 메시지에 남긴다.
            poll_diag = _new_poll_diag()
            outcome, url = _wait_published_url(page, diag=poll_diag)
            if outcome == "login_expired":
                shot = _screenshot(page, "login-expired")
                return {"status": "login_expired", "url": None, "shot": shot,
                        "message": _publish_login_expired_message(page)}
            if outcome != "published":
                shot = _screenshot(page, "publish-unverified")
                return {"status": "failed", "url": None, "shot": shot,
                        "message": _publish_unverified_message(
                            page, dialogs, _network_error_notes(network_responses),
                            polled=poll_diag, notes=click_notes)}
            return {"status": "published", "url": url, "shot": None,
                    "message": f"발행 완료 ({round(time.time() - started, 1)}초)"}
        except Exception as exc:  # noqa: BLE001
            shot = _screenshot(page, "error")
            return {"status": "failed", "url": None, "shot": shot,
                    "message": f"발행 중 오류: {exc}"}
        finally:
            try:
                context.close()
                browser.close()
            except Exception:  # noqa: BLE001
                pass


def run(limit: int = 1, dry_run: bool = False, headless: bool = True,
        respect_schedule: bool | None = None) -> dict:
    global _STATE
    config.ensure_dirs()
    db.init_db()

    if respect_schedule is None:
        respect_schedule = str(os.environ.get("CLAREDEX_NAVER_SCHEDULE", "1")).strip().lower() not in (
            "0", "false", "no", "off")
    slot = None
    schedule = naver_schedule.status()
    if respect_schedule and not dry_run:
        with db.session() as conn:
            published_today = db.count_naver_published_today(conn)
        if published_today >= naver_schedule.MAX_PER_DAY:
            _STATE = {"ok": True, "status": "daily_limit", "schedule": schedule,
                      "message": "오늘 네이버 발행은 이미 2회입니다. 다음 날 슬롯으로 넘어갑니다.",
                      "finished_at": config.iso_kst()}
            _save_state()
            log("[naver] 오늘 발행 한도(2회) 도달 — 건너뜀")
            return _STATE
        slot = naver_schedule.due_slot()
        if slot is None:
            _STATE = {"ok": True, "status": "schedule_wait", "schedule": schedule,
                      "message": ("오늘 발행 슬롯이 아직입니다. "
                                  f"오전 {schedule['slots'][0]['at']} · 오후 {schedule['slots'][1]['at']} (KST)"),
                      "finished_at": config.iso_kst()}
            _save_state()
            log(f"[naver] 슬롯 대기 — 오늘 {schedule['slots'][0]['at']} / {schedule['slots'][1]['at']} KST")
            return _STATE

    with db.session() as conn:
        stats = db.naver_publish_stats(conn)
        pending = db.pending_naver_drafts(conn, limit=max(1, limit))
        stale = []

    session = session_info()
    base = {
        "blog_id": BLOG_ID,
        "schedule": schedule,
        "limit": limit,
        "pending": stats.get("pending"),
        "published_total": stats.get("published"),
        "session": session,
        "playwright": playwright_available(),
        "dry_run": dry_run,
        "items": [],
        "started_at": config.iso_kst(),
    }

    # 너무 오래된 초안은 발행하지 않고 skipped 로 정리한다 (묵은 뉴스가 블로그에 올라가지 않도록)
    fresh = []
    for draft in pending:
        created = draft.get("created_at")
        try:
            age_h = (config.now_kst() - config.parse_kst(created)).total_seconds() / 3600 if created else 0
        except Exception:  # noqa: BLE001
            age_h = 0
        if age_h > MAX_AGE_HOURS:
            stale.append(draft)
        else:
            fresh.append(draft)
    if not dry_run and stale:
        with db.session() as conn:
            for draft in stale:
                db.record_naver_publish(
                    conn, draft_id=draft["id"], post_id=draft["post_id"], status="skipped",
                    message=f"{MAX_AGE_HOURS:.0f}시간이 지난 초안이라 발행하지 않았습니다.",
                    attempted_at=config.iso_kst(),
                )
        log(f"[naver] {len(stale)}건은 {MAX_AGE_HOURS:.0f}시간이 지나 skipped 처리")
    pending = fresh
    if not pending and not stale:
        _STATE = {**base, "ok": True, "status": "nothing_pending",
                  "message": "발행할 새 글이 없습니다.", "finished_at": config.iso_kst()}
        _save_state()
        log("[naver] 발행할 새 초안이 없습니다.")
        return _STATE

    if dry_run:
        _STATE = {**base, "ok": True, "status": "dry_run",
                  "message": f"모의 실행 · 대상 {len(pending)}건",
                  "items": [{"draft_id": d["id"], "post_id": d["post_id"],
                             "title": d["seo_title"][:80]} for d in pending],
                  "finished_at": config.iso_kst()}
        _save_state()
        log(f"[naver] 모의 실행 · 대상 {len(pending)}건")
        return _STATE

    if not session["available"]:
        _STATE = {**base, "ok": True, "status": "no_session", "message": session["note"],
                  "items": [{"draft_id": d["id"], "post_id": d["post_id"], "status": "no_session"}
                            for d in pending],
                  "finished_at": config.iso_kst()}
        _save_state()
        log(f"[naver] 세션 없음 → 발행하지 않았습니다. {session['path']} 를 준비해 주세요.")
        return _STATE

    if not playwright_available():
        _STATE = {**base, "ok": True, "status": "playwright_missing",
                  "message": "Playwright 가 설치되어 있지 않습니다. requirements.txt 를 확인해 주세요.",
                  "items": [{"draft_id": d["id"], "post_id": d["post_id"], "status": "playwright_missing"}
                            for d in pending],
                  "finished_at": config.iso_kst()}
        _save_state()
        log("[naver] Playwright 미설치 → 발행 건너뜀")
        return _STATE

    items: list[dict] = []
    published = 0
    failed = 0
    for draft in pending:
        log(f"[naver] 발행 시도 #{draft['id']} · {draft['seo_title'][:60]}")
        outcome = publish_draft(draft, headless=headless)
        status = outcome["status"]
        items.append({
            "draft_id": draft["id"],
            "post_id": draft["post_id"],
            "title": (draft.get("seo_title") or "")[:80],
            "status": status,
            "url": outcome.get("url"),
            "message": outcome.get("message"),
            "shot": outcome.get("shot"),
        })
        with db.session() as conn:
            db.record_naver_publish(
                conn, draft_id=draft["id"], post_id=draft["post_id"], status=status,
                url=outcome.get("url"), message=outcome.get("message"),
                attempted_at=config.iso_kst(),
                published_at=config.iso_kst() if status == "published" else None,
            )
        if status == "published":
            published += 1
            if slot:
                naver_schedule.mark_used(slot["id"])
            log(f"[naver] 발행 완료 · {outcome.get('url')}")
        else:
            failed += 1
            log(f"[naver] 발행 실패({status}) · {outcome.get('message')}")
            break  # 세션 만료·구조 변경이면 다음 초안도 실패한다 → 한 번에서 멈춘다

    status = "published" if published and not failed else ("failed" if failed else "skipped")
    _STATE = {
        **base,
        "ok": failed == 0,
        "status": status,
        "attempted": len(items),
        "published": published,
        "failed": failed,
        "items": items,
        "message": (
            f"네이버 발행 {published}건 완료" if published and not failed else
            f"네이버 발행 실패 {failed}건 · {items[-1]['message'] if items else ''}"
        ),
        "finished_at": config.iso_kst(),
    }
    _save_state()
    return _STATE


def main() -> int:
    parser = argparse.ArgumentParser(description="ClareDEX v2 → 네이버 블로그 발행")
    parser.add_argument("--limit", type=int, default=int(os.environ.get("CLAREDEX_NAVER_PER_RUN", "1")))
    parser.add_argument("--dry-run", action="store_true", help="발행하지 않고 대상만 확인")
    parser.add_argument("--check", action="store_true", help="세션·Playwright 상태만 출력")
    parser.add_argument("--headful", action="store_true", help="브라우저 창을 띄워 실행")
    parser.add_argument("--login", action="store_true", help="한 번만 직접 로그인해 storage state 저장")
    parser.add_argument("--ignore-schedule", action="store_true",
                        help="오늘의 랜덤 슬롯을 무시하고 즉시 발행(수동 점검용)")
    parser.add_argument("--schedule-status", action="store_true", help="오늘의 발행 슬롯만 출력")
    args = parser.parse_args()

    if args.schedule_status:
        print(json.dumps(naver_schedule.status(), ensure_ascii=False, indent=2))
        return 0

    if args.check:
        info = {"session": session_info(), "playwright": playwright_available(),
                "blog_id": BLOG_ID, "state_path": str(STATE_PATH),
                "schedule": naver_schedule.status()}
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    if args.login:
        return _interactive_login()

    result = run(limit=args.limit, dry_run=args.dry_run, headless=not args.headful,
                 respect_schedule=False if args.ignore_schedule else None)
    print(f"[naver] {result.get('status')} · {result.get('message')}")
    print("__RESULT__" + json.dumps(result, ensure_ascii=False, default=str))
    # 세션·Playwright 미준비는 "실패"가 아니라 "아직 발행할 수 없는 상태"다. cron 이 계속 돌도록 0 을 돌려준다.
    return 0 if result.get("status") in (
        "published", "nothing_pending", "dry_run", "no_session", "playwright_missing",
        "schedule_wait", "daily_limit", "skipped",
    ) else 1


def _interactive_login() -> int:
    """창을 띄워 사용자가 직접 로그인하게 하고 storage state 를 저장한다(로컬 PC 용)."""
    if not playwright_available():
        print("Playwright 가 필요합니다:  pip install playwright && python -m playwright install chromium")
        return 2
    from playwright.sync_api import sync_playwright

    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(locale="ko-KR", timezone_id="Asia/Seoul")
        page = context.new_page()
        page.goto("https://nid.naver.com/nidlogin.login", wait_until="domcontentloaded")
        print("\n브라우저에서 네이버에 로그인한 뒤, 이 터미널에서 Enter 를 누르세요.")
        try:
            input()
        except EOFError:
            pass
        check = context.new_page()
        check.goto(f"https://blog.naver.com/{BLOG_ID}", wait_until="domcontentloaded")
        logged_in = "nid.naver.com" not in check.url
        context.storage_state(path=str(STATE_PATH))
        browser.close()
    if logged_in:
        print(f"저장 완료: {STATE_PATH}")
        print(f"서버로 복사:  scp {STATE_PATH.name} root@72.62.72.12:/root/claredex-v2/data/")
        return 0
    print("로그인이 확인되지 않았습니다. 저장된 상태로는 발행할 수 없습니다.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
