/* ClareDEX — v103 모바일 메뉴 드로어 (☰)
 *
 * 헤더의 ☰ 버튼(#navToggle)을 누르면 스티키 헤더 바로 아래로 #mobileMenuDrawer 가 내려온다.
 * · 메뉴 6개(실시간 속보 · 공식 일정 · 차트 · 투자 계산기 · 아침 브리핑 · Pro 안내)를 항상 같은 순서로 보여 준다.
 *   페이지에 이미 있는 .main-nav 링크의 href 를 우선 재사용하고, 없는 항목만 기본 경로로 채운다.
 * · 로그인 상태(index.html 의 #logoutBtn/#memberChip/#prefsBtn)를 읽어 '● 회원 인증됨 · 내 알림 설정 · 로그아웃'
 *   또는 '로그인 · 무료 가입'을 보여 준다. 상태가 바뀌면 index.html 이 window.claredexMobileNav.sync() 를 부른다.
 * · 닫기: ☰ 다시 누르기 · 바깥(스크림) 탭 · × · Escape · 메뉴 링크 탭. 901px 이상으로 넓어지면 자동 닫힘.
 */
(function () {
  "use strict";

  var header = document.querySelector("header.site-header");
  var toggle = document.getElementById("navToggle");
  if (!header || !toggle) return;

  var SVG_OPEN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
  var ICONS = {
    breaking: SVG_OPEN + '<path d="M13 3 5 13h6l-1 8 8-10h-6l1-8Z"/></svg>',
    calendar: SVG_OPEN + '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/></svg>',
    chart: SVG_OPEN + '<path d="M4 4v16h16"/><path d="m7 15 4-5 3 3 4-6"/></svg>',
    calculator: SVG_OPEN + '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8 7h8M8 11h1M12 11h1M16 11h0M8 15h1M12 15h1M16 15h0M8 18h1M12 18h1M16 18h0"/></svg>',
    briefing: SVG_OPEN + '<path d="M12 3v3M5.6 8.6l1.8 1.8M18.4 8.6l-1.8 1.8M2 18h20M5 21h14"/><path d="M7 18a5 5 0 0 1 10 0"/></svg>',
    pro: SVG_OPEN + '<path d="m12 3 2.6 6.4L21 12l-6.4 2.6L12 21l-2.6-6.4L3 12l6.4-2.6L12 3Z"/></svg>',
    bell: SVG_OPEN + '<path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/></svg>'
  };

  var ITEMS = [
    { key: "breaking", label: "실시간 속보", href: "/#breaking" },
    { key: "calendar", label: "공식 일정", href: "/#calendar" },
    { key: "chart", label: "차트", href: "/chart" },
    { key: "calculator", label: "투자 계산기", href: "/calculator.html" },
    { key: "briefing", label: "아침 브리핑", href: "/briefing" },
    { key: "pro", label: "Pro 안내", href: "/#plans" }
  ];

  function norm(s) { return (s || "").replace(/\s+/g, " ").trim(); }

  // 페이지에 이미 있는 .main-nav 링크에서 href·aria-current 를 가져온다
  var existing = {};
  Array.prototype.forEach.call(document.querySelectorAll(".main-nav a"), function (a) {
    var t = norm(a.textContent);
    if (t) existing[t] = a;
  });

  var navHtml = ITEMS.map(function (it) {
    var a = existing[it.label];
    var href = a ? a.getAttribute("href") : it.href;
    var cur = a && a.getAttribute("aria-current") ? ' aria-current="' + a.getAttribute("aria-current") + '"' : "";
    return '<a class="mobile-nav-link" data-nav="' + it.key + '" href="' + href + '"' + cur + ">" +
      '<span class="mn-ico">' + ICONS[it.key] + "</span>" +
      '<span class="mn-label">' + it.label + "</span>" +
      '<span class="mn-arrow" aria-hidden="true">›</span></a>';
  }).join("");

  // 가입 링크는 헤더의 기존 '무료 가입' 링크(cta_id 포함)를 그대로 잇는다
  var headerSignup = document.querySelector(".header-actions #headerSignup, .header-actions .btn-sm, .header-actions a.btn-gold");
  var signupHref = headerSignup ? headerSignup.getAttribute("href") : "/signup.html";
  if (!signupHref) signupHref = "/signup.html";
  if (signupHref.indexOf("signup") < 0) signupHref = "/signup.html";
  if (signupHref.charAt(0) !== "/" && signupHref.charAt(0) !== "#" && signupHref.indexOf("://") < 0) signupHref = "/" + signupHref;

  var scrim = document.createElement("div");
  scrim.className = "mobile-nav-scrim";
  scrim.id = "mobileMenuScrim";
  scrim.hidden = true;

  var drawer = document.createElement("div");
  drawer.className = "mobile-nav-drawer";
  drawer.id = "mobileMenuDrawer";
  drawer.hidden = true;
  drawer.setAttribute("role", "dialog");
  drawer.setAttribute("aria-label", "모바일 메뉴");
  drawer.innerHTML =
    '<div class="mobile-nav-head">' +
      '<span class="mobile-nav-status" id="mobileMenuStatus" hidden>' +
        '<span class="mn-dot" aria-hidden="true">●</span><b>회원 인증됨</b>' +
        '<span class="mn-name" id="mobileMenuName" hidden></span>' +
      "</span>" +
      '<button class="mobile-nav-close" id="mobileMenuClose" type="button" aria-label="메뉴 닫기">&times;</button>' +
    "</div>" +
    '<nav class="mobile-nav-list" aria-label="주요 메뉴">' + navHtml + "</nav>" +
    '<div class="mobile-nav-account">' +
      '<button class="mn-act mn-prefs" id="mnPrefs" type="button" hidden><span class="mn-ico">' + ICONS.bell + "</span>내 알림 설정</button>" +
      '<button class="mn-act mn-logout" id="mnLogout" type="button" hidden>로그아웃</button>' +
      '<a class="mn-act mn-signup" id="mnSignup" href="' + signupHref + '">무료 가입</a>' +
      '<a class="mn-act mn-login" id="mnLogin" href="/?login=1">로그인</a>' +
    "</div>";

  document.body.appendChild(scrim);
  document.body.appendChild(drawer);

  var statusEl = drawer.querySelector("#mobileMenuStatus");
  var nameEl = drawer.querySelector("#mobileMenuName");
  var closeBtn = drawer.querySelector("#mobileMenuClose");
  var prefsAct = drawer.querySelector("#mnPrefs");
  var logoutAct = drawer.querySelector("#mnLogout");
  var signupAct = drawer.querySelector("#mnSignup");
  var loginAct = drawer.querySelector("#mnLogin");

  var isOpen = false;
  var closeTimer = null;
  var lastFocus = null;

  function headerOffset() {
    var r = header.getBoundingClientRect();
    var h = Math.max(0, Math.ceil(r.bottom > 0 ? r.height : header.offsetHeight));
    return h || 64;
  }

  function place() {
    var h = headerOffset();
    drawer.style.top = h + "px";
    scrim.style.top = h + "px";
    drawer.style.maxHeight = Math.max(220, window.innerHeight - h) + "px";
  }

  function closeBellMenu() {
    var menu = document.getElementById("cdBellMenu");
    var btn = document.getElementById("cdBellBtn");
    if (menu && !menu.hidden) menu.hidden = true;
    if (btn) btn.setAttribute("aria-expanded", "false");
  }

  function openMenu() {
    if (isOpen) return;
    if (window.innerWidth > 900) return;
    isOpen = true;
    if (closeTimer) { clearTimeout(closeTimer); closeTimer = null; }
    closeBellMenu();
    place();
    scrim.hidden = false;
    drawer.hidden = false;
    document.body.classList.add("mobile-nav-open");
    toggle.setAttribute("aria-expanded", "true");
    toggle.setAttribute("aria-label", "메뉴 닫기");
    // 다음 프레임에 슬라이드-다운
    if (window.requestAnimationFrame) {
      window.requestAnimationFrame(function () { drawer.classList.add("is-open"); });
    } else {
      drawer.classList.add("is-open");
    }
    lastFocus = document.activeElement;
    try { closeBtn.focus({ preventScroll: true }); } catch (e) { /* 구형 */ }
  }

  function finishClose() {
    drawer.hidden = true;
    scrim.hidden = true;
    drawer.classList.remove("is-open");
    document.body.classList.remove("mobile-nav-open");
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-label", "메뉴 열기");
    if (lastFocus && document.contains(lastFocus) && drawer.contains(lastFocus)) {
      try { toggle.focus({ preventScroll: true }); } catch (e) { /* 구형 */ }
    } else if (document.activeElement && drawer.contains(document.activeElement)) {
      try { toggle.focus({ preventScroll: true }); } catch (e) { /* 구형 */ }
    }
    lastFocus = null;
  }

  function closeMenu(immediate) {
    if (!isOpen) return;
    isOpen = false;
    drawer.classList.remove("is-open");
    document.body.classList.remove("mobile-nav-open");
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-label", "메뉴 열기");
    if (immediate) { finishClose(); return; }
    closeTimer = setTimeout(function () { closeTimer = null; if (!isOpen) finishClose(); }, 190);
  }

  function toggleMenu() { if (isOpen) closeMenu(); else openMenu(); }

  function sync() {
    var logoutBtn = document.getElementById("logoutBtn");
    var memberChip = document.getElementById("memberChip");
    var prefsBtn = document.getElementById("prefsBtn");
    var signedIn = !!(logoutBtn && !logoutBtn.hidden);
    if (signedIn) {
      var chipText = memberChip ? norm(memberChip.textContent) : "";
      var extra = chipText && chipText !== "회원 인증됨" ? chipText : "";
      nameEl.textContent = extra;
      nameEl.hidden = !extra;
      statusEl.hidden = false;
      prefsAct.hidden = !(prefsBtn && !prefsBtn.hidden);
      logoutAct.hidden = false;
      loginAct.hidden = true;
      signupAct.hidden = true;
    } else {
      // 로그인 버튼이 없는 페이지(chart·terms 등)에서도 드로어에는 로그인·무료 가입을 둔다
      statusEl.hidden = true;
      nameEl.hidden = true;
      prefsAct.hidden = true;
      logoutAct.hidden = true;
      loginAct.hidden = false;
      signupAct.hidden = false;
    }
  }

  toggle.addEventListener("click", function (e) {
    e.preventDefault();
    e.stopPropagation();
    toggleMenu();
  });

  scrim.addEventListener("click", function () { closeMenu(); });
  closeBtn.addEventListener("click", function () { closeMenu(); });

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && isOpen) {
      e.preventDefault();
      closeMenu();
      try { toggle.focus({ preventScroll: true }); } catch (err) { /* 구형 */ }
    }
  });

  // 메뉴 링크 탭 → 드로어 닫기 (페이지 내 앵커 이동은 그대로 진행)
  drawer.addEventListener("click", function (e) {
    var t = e.target;
    var act = t.closest ? t.closest("a,button") : null;
    if (!act) return;
    if (act === logoutAct) {
      closeMenu(true);
      var hb = document.getElementById("logoutBtn");
      if (hb) hb.click();
      return;
    }
    if (act === prefsAct) {
      closeMenu(true);
      var pb = document.getElementById("prefsBtn");
      if (pb) pb.click();
      return;
    }
    if (act === loginAct) {
      var lb = document.getElementById("loginBtn");
      if (lb) {
        e.preventDefault();
        closeMenu(true);
        lb.click();
      } else {
        closeMenu(true);
      }
      return;
    }
    closeMenu(true);
  });

  var resizeTimer = null;
  window.addEventListener("resize", function () {
    if (window.innerWidth > 900) { if (isOpen) closeMenu(true); return; }
    if (isOpen) {
      if (resizeTimer) clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () { resizeTimer = null; if (isOpen) place(); }, 80);
    }
  });

  window.claredexMobileNav = {
    sync: sync,
    open: openMenu,
    close: closeMenu,
    toggle: toggleMenu,
    isOpen: function () { return isOpen; }
  };

  sync();
})();
