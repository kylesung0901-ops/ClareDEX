/* 휴대폰 번호 자동 하이픈 (v77 · 2026-12-08)
 *
 * 숫자만 입력해도 010-1234-5678 처럼 하이픈이 들어간다.
 *   - 11자리: 010-1234-5678
 *   - 10자리: 010-123-4567
 *   - 부분 입력: 010-1234 (7자리) 처럼 자연스럽게 이어 붙인다.
 * 붙여넣기는 숫자만 뽑는다. 01012345678 · 010-1234-5678 · +82 10-1234-5678 · 0082…
 * 모두 국내 표기(0으로 시작)로 바꾸고 최대 11자리까지만 남긴다.
 * 하이픈 바로 뒤에서 백스페이스를 누르면 하이픈이 아니라 그 앞 숫자가 지워진다(커서가 멈추지 않는다).
 *
 * 적용 대상: 페이지의 input[type="tel"] 전체. 특정 칸을 빼려면 data-phone-format="off".
 * (휴대폰 번호가 아닌 연락처 — 텔레그램·이메일을 함께 받는 칸 — 는 type="text" 라 자동으로 빠진다.)
 */
(function () {
  "use strict";

  var MAX = 11;
  var HYPHEN = "-";

  function digitsOf(value) {
    return String(value == null ? "" : value).replace(/[^0-9]/g, "");
  }

  /* 국가번호 표기(+82 / 0082)를 국내 표기로 바꾸고 11자리로 자른다. */
  function toLocalDigits(value) {
    var d = digitsOf(value);
    if (d.length > MAX) {
      if (d.indexOf("0082") === 0) d = "0" + d.slice(4);
      else if (d.indexOf("82") === 0) d = "0" + d.slice(2);
    }
    return d.slice(0, MAX);
  }

  function format(digits) {
    var d = digits || "";
    if (!d) return "";
    if (d.length <= 3) return d;
    if (d.length <= 7) return d.slice(0, 3) + HYPHEN + d.slice(3);
    if (d.length === 10) return d.slice(0, 3) + HYPHEN + d.slice(3, 6) + HYPHEN + d.slice(6);
    if (d.length === 11) return d.slice(0, 3) + HYPHEN + d.slice(3, 7) + HYPHEN + d.slice(7);
    /* 8·9자리(입력 중) — 010-1234-5 처럼 이어 둔다. */
    return d.slice(0, 3) + HYPHEN + d.slice(3, 7) + HYPHEN + d.slice(7);
  }

  function digitsBefore(text, pos) {
    var count = 0;
    var end = Math.min(pos == null ? text.length : pos, text.length);
    for (var i = 0; i < end; i++) {
      var code = text.charCodeAt(i);
      if (code >= 48 && code <= 57) count++;
    }
    return count;
  }

  function isDigitChar(ch) {
    var code = ch.charCodeAt(0);
    return code >= 48 && code <= 57;
  }

  /* digits 를 포맷해 넣고, 커서를 '앞에서 센 숫자 개수(digitIndex)' 자리에 둔다. */
  function render(el, digits, digitIndex) {
    var out = format(digits);
    if (el.value !== out) el.value = out;
    var want = digitIndex == null ? digits.length : digitIndex;
    if (want < 0) want = 0;
    if (want > digits.length) want = digits.length;
    var pos = 0;
    var seen = 0;
    while (pos < out.length && seen < want) {
      if (isDigitChar(out.charAt(pos))) seen++;
      pos++;
    }
    try { el.setSelectionRange(pos, pos); } catch (e) { /* 커서를 못 옮기는 환경은 그냥 둔다 */ }
  }

  function apply(el) {
    var raw = el.value;
    if (!raw) return;
    var caret = el.selectionStart;
    if (caret == null) caret = raw.length;
    var wanted = digitsBefore(raw, caret);
    var digits = toLocalDigits(raw);
    if (wanted > digits.length) wanted = digits.length;
    render(el, digits, wanted);
  }

  function attach(el) {
    if (!el || el.dataset.phoneFormat === "off" || el.dataset.phoneFormatted === "1") return;
    el.dataset.phoneFormatted = "1";

    /* 010-1234-5678 = 13자리를 받을 수 있어야 한다. */
    var max = parseInt(el.getAttribute("maxlength"), 10);
    if (!isNaN(max) && max < 13) el.setAttribute("maxlength", "13");

    el.addEventListener("input", function () { apply(el); });

    /* 하이픈 바로 뒤에서 백스페이스 — 하이픈만 지우면 곧바로 다시 붙어 커서가 멈춘다.
       그때는 하이픈 앞 숫자를 함께 지운다. */
    el.addEventListener("keydown", function (e) {
      if (e.key !== "Backspace" || e.isComposing) return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      var start = el.selectionStart;
      var end = el.selectionEnd;
      if (start == null || start !== end || start === 0) return;
      if (el.value.charAt(start - 1) !== HYPHEN) return;
      var digits = digitsOf(el.value);
      var index = digitsBefore(el.value, start - 1);
      if (index <= 0) return;
      e.preventDefault();
      render(el, digits.slice(0, index - 1) + digits.slice(index), index - 1);
      try { el.dispatchEvent(new Event("input", { bubbles: true })); } catch (err) { /* 구형 브라우저 */ }
    });

    /* 자동완성·프로그램 입력처럼 input 이벤트가 없던 값도 칸을 떠날 때 정리한다. */
    el.addEventListener("blur", function () {
      if (!el.value) return;
      var digits = toLocalDigits(el.value);
      if (el.value !== format(digits)) el.value = format(digits);
    });

    if (el.value) render(el, toLocalDigits(el.value), toLocalDigits(el.value).length);
  }

  function attachAll(root) {
    var list = (root || document).querySelectorAll('input[type="tel"]');
    for (var i = 0; i < list.length; i++) attach(list[i]);
  }

  /* 다른 스크립트·검사에서 같은 규칙을 쓸 수 있게 열어 둔다. */
  window.ClareDEXPhone = { format: format, digits: toLocalDigits, apply: apply, attach: attach, MAX: MAX };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { attachAll(document); });
  } else {
    attachAll(document);
  }
})();
