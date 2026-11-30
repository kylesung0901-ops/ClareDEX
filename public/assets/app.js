/* ClareDEX — 상단 2px 샴페인 골드 읽기 진행률 헤어라인.
 *
 * index.html 의 #scrollProgressBar 폭만 바꾼다(앱 상태와 무관한 DOM 전용 스크립트).
 * 스크롤 이벤트는 passive + requestAnimationFrame 으로 묶어 프레임마다 한 번만 계산한다.
 * prefers-reduced-motion 사용자는 CSS 의 전역 규칙이 transition 을 끄므로 값만 즉시 바뀐다.
 */
(function () {
  "use strict";

  var bar = document.getElementById("scrollProgressBar");
  if (!bar) return;

  var docEl = document.documentElement;
  var ticking = false;

  function ratio() {
    var max = docEl.scrollHeight - docEl.clientHeight;
    if (max <= 0) return 0;
    var y = window.pageYOffset || docEl.scrollTop || 0;
    var pct = (y / max) * 100;
    return Math.min(100, Math.max(0, pct));
  }

  function paint() {
    bar.style.width = ratio().toFixed(2) + "%";
    ticking = false;
  }

  function onScroll() {
    if (ticking) return;
    ticking = true;
    if (window.requestAnimationFrame) window.requestAnimationFrame(paint);
    else paint();
  }

  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll, { passive: true });
  window.addEventListener("load", paint);
  paint();
})();
