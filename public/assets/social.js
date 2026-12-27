/* 클레어덱스 v102 (2026-12-27) — 단방향 정보 제공 정책.
 *
 * 유사투자자문업 제출 기준에 따라 한 줄 광장 · 1초 관점 투표 · 댓글·대댓글 등
 * 양방향 커뮤니티 UI 와 API 호출을 비활성화했다.
 * 이 파일은 이전 화면이 남아 있어도 아무 기능도 켜지 않도록 빈 껍데기만 노출한다.
 */
(function () {
  "use strict";

  var noop = function () { return null; };

  window.CDSocial = {
    mountVote: noop,
    comments: noop,
    plaza: noop,
    ready: function (fn) {
      if (typeof fn !== "function") return;
      if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fn);
      else fn();
    }
  };
})();
