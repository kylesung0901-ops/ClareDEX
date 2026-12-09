/* 클레어덱스 앱 설치 (PWA) — 모바일 크롬·삼성 인터넷·엣지의 설치 배너
 *
 * 1) beforeinstallprompt 를 잡아 두고, 모바일에서만 조용한 하단 배너를 띄운다.
 * 2) [설치] 를 누르면 브라우저 설치 창을 띄우고, 설치가 끝나면 바로 '잠금화면 알림 켜기'로 이어진다.
 * 3) iOS Safari 는 설치 API 가 없어 "공유 → 홈 화면에 추가" 한 줄만 보여 준다.
 * 4) 한 번 닫으면 14일 동안 다시 띄우지 않는다. 알림 권한은 사용자가 버튼을 누를 때만 요청한다.
 * 5) 가입 화면(/signup.html)에서는 띄우지 않는다 — 광고 유입이 설치 배너를 누르고 가입 전에 나갔다(v79).
 */
(function () {
  "use strict";

  /* v79(2026-12-09) — 가입 화면에서는 설치 배너를 아예 만들지 않는다.
     메타 광고로 들어온 모바일 방문 5명 중 2명이 이 배너(pwa_install_tap)를 누르고 번호 입력 전에 이탈했다.
     가입을 끝낸 뒤 설정 화면의 '이 기기 푸시' 안내가 같은 역할을 하므로 가입 전 배너는 이탈만 만든다. */
  if (/signup/i.test(String(location.pathname || ""))) return;

  const DISMISS_KEY = "claredex_install_dismissed_at";
  const DISMISS_DAYS = 14;
  const STYLE_ID = "claredexInstallStyle";

  let deferredPrompt = null;
  let banner = null;

  function standalone() {
    return (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches)
      || window.navigator.standalone === true;
  }

  function mobile() {
    const ua = navigator.userAgent || "";
    if (/android|iphone|ipad|ipod|mobile/i.test(ua)) return true;
    return navigator.maxTouchPoints > 1 && /macintosh/i.test(ua);   // 아이패드 사파리
  }

  function iOS() {
    const ua = navigator.userAgent || "";
    return /iphone|ipad|ipod/i.test(ua) || (/macintosh/i.test(ua) && navigator.maxTouchPoints > 1);
  }

  function dismissedRecently() {
    try {
      const at = Number(localStorage.getItem(DISMISS_KEY) || 0);
      return at > 0 && (Date.now() - at) < DISMISS_DAYS * 86400000;
    } catch (e) { return false; }
  }

  function rememberDismiss() {
    try { localStorage.setItem(DISMISS_KEY, String(Date.now())); } catch (e) { /* 저장 실패는 무시 */ }
  }

  function pushStatus() {
    try {
      return (window.ClareDEXPush && window.ClareDEXPush.status) ? window.ClareDEXPush.status() : null;
    } catch (e) { return null; }
  }

  function track(label) {
    try {
      if (window.ClareDEXTrack && window.ClareDEXTrack.cta) window.ClareDEXTrack.cta("cta_click", label);
    } catch (e) { /* 계측 실패가 배너를 막지 않는다 */ }
  }

  function injectStyle() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = `
.claredex-install{position:fixed;left:10px;right:10px;bottom:calc(10px + env(safe-area-inset-bottom,0px));
  z-index:55;display:flex;align-items:center;gap:12px;padding:12px 12px 12px 14px;max-width:520px;margin:0 auto;
  background:#0b1120;color:#fff;border:1px solid rgba(242,201,76,.35);border-radius:14px;
  box-shadow:0 18px 40px -22px rgba(11,17,32,.85);
  font:400 13px/1.45 "Pretendard","Noto Sans KR","Apple SD Gothic Neo",system-ui,sans-serif;
  transform:translateY(16px);opacity:0;transition:transform .24s ease,opacity .24s ease}
.claredex-install.is-in{transform:none;opacity:1}
.claredex-install__mark{flex:0 0 34px;width:34px;height:34px;border-radius:9px;background:#080d19;display:grid;place-items:center}
.claredex-install__mark i{width:12px;height:12px;background:#f2c94c;transform:rotate(45deg);border-radius:1px}
.claredex-install__copy{flex:1 1 auto;min-width:0}
.claredex-install__title{display:block;font-weight:700;font-size:13.5px;letter-spacing:-.01em}
.claredex-install__sub{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;margin-top:2px;color:#c7d0e0;font-size:11.5px;line-height:1.35;overflow:hidden}
.claredex-install__actions{display:flex;align-items:center;gap:6px;flex:0 0 auto}
.claredex-install__go{border:0;border-radius:9px;background:#f2c94c;color:#0b1120;font-weight:800;font-size:12.5px;padding:9px 14px;cursor:pointer}
.claredex-install__go:disabled{opacity:.6}
.claredex-install__go:active{background:#eabf3c}
.claredex-install__no{border:0;background:transparent;color:#9aa7bd;font-size:12px;padding:8px 6px;cursor:pointer}
@media (min-width:821px){.claredex-install{display:none}}
`;
    document.head.appendChild(style);
  }

  function ensureBanner() {
    if (banner && document.body.contains(banner)) return banner;
    injectStyle();
    banner = document.createElement("div");
    banner.className = "claredex-install";
    banner.setAttribute("role", "dialog");
    banner.setAttribute("aria-label", "클레어덱스 앱 설치");
    banner.innerHTML = [
      '<span class="claredex-install__mark" aria-hidden="true"><i></i></span>',
      '<span class="claredex-install__copy">',
      '<b class="claredex-install__title">클레어덱스 앱 설치</b>',
      '<span class="claredex-install__sub">앱처럼 열고 속보를 바로 받습니다.</span>',
      "</span>",
      '<span class="claredex-install__actions">',
      '<button type="button" class="claredex-install__go">설치</button>',
      '<button type="button" class="claredex-install__no" aria-label="설치 안내 닫기">닫기</button>',
      "</span>",
    ].join("");
    document.body.appendChild(banner);
    banner.querySelector(".claredex-install__no").addEventListener("click", () => {
      rememberDismiss();
      hide();
    });
    banner.querySelector(".claredex-install__go").addEventListener("click", onPrimary);
    return banner;
  }

  function setCopy(title, sub, action) {
    ensureBanner();
    banner.querySelector(".claredex-install__title").textContent = title;
    banner.querySelector(".claredex-install__sub").textContent = sub;
    const go = banner.querySelector(".claredex-install__go");
    go.textContent = action;
    go.disabled = false;
  }

  function show() {
    if (standalone() || dismissedRecently() || !mobile()) return;
    ensureBanner();
    // 다음 프레임에 올려야 transform 전환이 보인다
    window.requestAnimationFrame(() => { if (banner) banner.classList.add("is-in"); });
  }

  function hide() {
    const target = banner;
    banner = null;
    if (!target) return;
    target.classList.remove("is-in");
    window.setTimeout(() => { if (target.parentNode) target.parentNode.removeChild(target); }, 260);
  }

  /* 설치가 끝났거나 이미 설치된 앱으로 열렸을 때: 바로 알림으로 이어 준다. */
  function offerPush() {
    const status = pushStatus();
    if (!status || !status.supported || status.permission === "granted") { hide(); return; }
    setCopy("잠금화면 알림까지 켤까요?", "속보를 잠금화면에서 받습니다", "알림 켜기");
    show();
  }

  async function enablePush() {
    const go = banner ? banner.querySelector(".claredex-install__go") : null;
    if (go) { go.disabled = true; go.textContent = "켜는 중…"; }
    try {
      await window.ClareDEXPush.enable();
      track("pwa_push_enabled");
      setCopy("알림이 켜졌습니다", "속보가 도착하면 잠금화면에 바로 표시됩니다.", "확인");
      const confirm = banner ? banner.querySelector(".claredex-install__go") : null;
      if (confirm) confirm.addEventListener("click", hide, { once: true });
      window.setTimeout(hide, 4500);
    } catch (e) {
      setCopy("알림을 켜지 못했습니다",
        (e && e.message) || "브라우저 설정에서 알림을 허용해 주세요.", "다시");
    }
  }

  async function runInstallPrompt() {
    if (!deferredPrompt) { hide(); return; }
    const prompt = deferredPrompt;
    deferredPrompt = null;
    let accepted = false;
    try {
      prompt.prompt();
      const choice = await prompt.userChoice;
      accepted = !!(choice && choice.outcome === "accepted");
      track(accepted ? "pwa_install_accepted" : "pwa_install_dismissed");
    } catch (e) { /* 프롬프트 실패는 무시 */ }
    if (accepted) {
      setCopy("설치가 시작됐습니다", "홈 화면의 클레어덱스 아이콘으로 열립니다.", "확인");
      window.setTimeout(offerPush, 1200);
    } else {
      rememberDismiss();
      hide();
    }
  }

  let mode = "install";   // install · push · ios

  async function onPrimary() {
    if (mode === "push") return enablePush();
    if (mode === "ios") return hide();
    track("pwa_install_tap");
    return runInstallPrompt();
  }

  function showIosGuide() {
    mode = "ios";
    setCopy("클레어덱스 홈 화면에 추가", "공유 → 홈 화면에 추가", "확인");
    show();
  }

  function boot() {
    if (standalone()) {
      // 이미 홈 화면 앱으로 열렸다 — 알림만 아직이면 한 번 권한다(닫으면 14일 쉼).
      registerWorker();
      if (mobile() && !dismissedRecently()) {
        window.setTimeout(() => { mode = "push"; offerPush(); }, 1800);
      }
      return;
    }
    if (!mobile() || dismissedRecently()) {
      registerWorker();
      return;
    }
    registerWorker();
    window.setTimeout(() => {
      if (deferredPrompt) { mode = "install"; show(); }
      else if (iOS()) showIosGuide();
    }, 2400);
  }

  /* 설치 조건에는 "fetch 를 처리하는 서비스 워커"가 들어간다.
     push.js 가 없는 화면(글·브리핑)에서도 설치가 가능하도록 여기서도 등록한다(같은 스코프). */
  function registerWorker() {
    if (!("serviceWorker" in navigator)) return;
    try {
      navigator.serviceWorker.register("/sw.js", { scope: "/", updateViaCache: "none" })
        .catch(() => { /* 등록 실패는 배너·푸시가 따로 알린다 */ });
    } catch (e) { /* 구형 브라우저는 무시 */ }
  }

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredPrompt = event;
    if (mobile() && !standalone() && !dismissedRecently()) {
      mode = "install";
      show();
    }
  });

  window.addEventListener("appinstalled", () => {
    track("pwa_installed");
    mode = "push";
    offerPush();
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
