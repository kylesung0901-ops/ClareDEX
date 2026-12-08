/* ClareDEX — 사람 방문 화면 추적기.
 *
 * 운영자 '방문자 · 유입경로' 화면에 쓰는 값만 보낸다: 익명 방문자 ID, 세션 ID,
 * 어느 화면(단계)에 닿았는지, 상세로 열어 본 글 제목, 첫 유입 경로(레퍼러·UTM).
 * 개인을 알아볼 수 있는 값(이름·번호·이메일·IP)은 보내지 않는다.
 *
 * - 방문자 ID: 이 기기의 localStorage (익명 난수, 1년 유지)
 * - 세션 ID: 탭의 sessionStorage, 30분 조용하면 새 세션 → index → signup 으로 이어진다
 * - 첫 유입 경로: sessionStorage 에 처음 한 번만 저장 → 가입 화면까지 원래 유입이 유지된다
 * - 자동화 브라우저(navigator.webdriver)는 스스로 표시하고, 서버가 방문자로 세지 않는다
 */
(function () {
  "use strict";

  var ENDPOINT = "/api/track";
  var VID_KEY = "claredex_visitor_id";
  var SESS_KEY = "claredex_session";
  var ATTR_KEY = "claredex_attribution";
  var FIRST_KEY = "claredex_first_touch";
  var SESSION_TTL_MS = 30 * 60 * 1000;
  var ID_RE = /^[A-Za-z0-9_-]{4,64}$/;

  var automated = false;
  try { automated = navigator.webdriver === true; } catch (e) { automated = false; }

  function safeStore(name) {
    try { return window[name] || null; } catch (e) { return null; }
  }
  var LS = safeStore("localStorage");
  var SS = safeStore("sessionStorage");

  function read(store, key) {
    try { return store ? store.getItem(key) : null; } catch (e) { return null; }
  }
  function write(store, key, value) {
    try { if (store) store.setItem(key, value); } catch (e) { /* 저장소를 막은 브라우저는 그냥 건너뛴다 */ }
  }
  function randomId(prefix) {
    var out = "";
    try {
      if (window.crypto && window.crypto.getRandomValues) {
        var buf = new Uint8Array(9);
        window.crypto.getRandomValues(buf);
        for (var i = 0; i < buf.length; i += 1) out += (buf[i] % 36).toString(36);
      }
    } catch (e) { out = ""; }
    if (!out) out = Math.random().toString(36).slice(2, 11);
    return prefix + out;
  }

  function visitorId() {
    var id = read(LS, VID_KEY);
    if (!id || !ID_RE.test(id)) {
      id = randomId("v");
      write(LS, VID_KEY, id);
    }
    return id;
  }

  function sessionId() {
    var now = Date.now();
    var raw = read(SS, SESS_KEY);
    if (raw) {
      try {
        var saved = JSON.parse(raw);
        if (saved && ID_RE.test(String(saved.sid || "")) && now - Number(saved.at || 0) < SESSION_TTL_MS) {
          saved.at = now;
          write(SS, SESS_KEY, JSON.stringify(saved));
          return saved.sid;
        }
      } catch (e) { /* 깨진 값은 새로 만든다 */ }
    }
    var sid = randomId("s");
    write(SS, SESS_KEY, JSON.stringify({ sid: sid, at: now }));
    return sid;
  }

  function attribution() {
    var raw = read(SS, ATTR_KEY);
    var saved = null;
    try { saved = raw ? JSON.parse(raw) : null; } catch (e) { saved = null; }
    if (saved && typeof saved === "object" && typeof saved.referrer === "string") return saved;
    /* v76 — 이 기기의 첫 유입(localStorage)은 지우지 않는다. 탭을 닫았다 광고로 다시 들어와도
       가입 시점에 '어느 캠페인이 데려왔는지'를 그대로 보낼 수 있게. */
    var first = null;
    try { first = JSON.parse(read(LS, FIRST_KEY) || "null"); } catch (e) { first = null; }
    if (!first || typeof first !== "object") first = {};
    var params = null;
    try { params = new URLSearchParams(location.search); } catch (e) { params = null; }
    var pick = function (key) {
      var fromUrl = "";
      try { fromUrl = (params && params.get(key)) || ""; } catch (e) { fromUrl = ""; }
      return String(fromUrl || first[key] || "");
    };
    saved = {
      referrer: String(document.referrer || first.referrer || ""),
      utm_source: pick("utm_source"),
      utm_medium: pick("utm_medium"),
      utm_campaign: pick("utm_campaign"),
      utm_content: pick("utm_content")
    };
    /* 첫 유입은 한 번만 박아 둔다 — 나중에 들어온 링크가 원래 캠페인을 덮지 않는다. */
    if (!read(LS, FIRST_KEY) && (saved.utm_source || saved.utm_campaign)) {
      write(LS, FIRST_KEY, JSON.stringify(saved));
    }
    /* 가입 화면으로 넘어가도 원래 유입이 남도록 탭 저장소에 고정한다(최초 유입 기준). */
    write(SS, ATTR_KEY, JSON.stringify(saved));
    return saved;
  }

  var lastSent = {};
  var sentOnce = {};

  function post(payload) {
    try {
      if (navigator.sendBeacon) {
        var blob = new Blob([payload], { type: "application/json" });
        if (navigator.sendBeacon(ENDPOINT, blob)) return;
      }
    } catch (e) { /* sendBeacon 이 막히면 fetch 로 */ }
    try {
      fetch(ENDPOINT, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: payload,
        cache: "no-store",
        keepalive: true
      }).catch(function () { /* 계측 실패는 화면에 알리지 않는다 */ });
    } catch (e) { /* 네트워크가 없으면 조용히 넘어간다 */ }
  }

  /* stage: landing · feed_explore · detail_modal · alert_or_schedule · signup_view · signup_complete
     세부: s_gate_hit · signup_phone_start · signup_otp_sent · dwell
     opts: {title, once, dwell_ms} — once 면 이 페이지에서 같은 제목으로 한 번만 보낸다. */
  function stage(name, opts) {
    opts = opts || {};
    if (!name) return;
    var title = String(opts.title || "").slice(0, 200);
    var key = name + "|" + title;
    var now = Date.now();
    if (lastSent[key] && now - lastSent[key] < 1500) return;  // 연달아 같은 이벤트는 한 번만
    if (opts.once && sentOnce[key]) return;
    lastSent[key] = now;
    sentOnce[key] = true;
    var attr = attribution();
    /* 5회차 — 포지션 진단 토큰·가입 복귀 주소는 계측 경로에 남기지 않는다(자유 결과 링크 보호). */
    var path = (location.pathname + location.search)
      .replace(/([?&])(diag|next)=[^&]*/g, "$1$2=[redacted]");
    var payload = {
      visitor_id: visitorId(),
      session_id: sessionId(),
      stage: name,
      path: path.slice(0, 300),
      detail_title: title,
      referrer: attr.referrer || "",
      utm_source: attr.utm_source || "",
      utm_medium: attr.utm_medium || "",
      utm_campaign: attr.utm_campaign || "",
      screen_w: window.innerWidth || 0,
      webdriver: automated
    };
    if (opts.dwell_ms) payload.dwell_ms = Math.max(0, Math.min(3600000, Math.round(opts.dwell_ms)));
    post(JSON.stringify(payload));
  }

  /* S등급 잠금 카드·무료 가입 게이트 버튼을 눌렀다 — '게이트까지 왔는데 가입으로 안 넘어감'을 잡는다. */
  function gate(title) {
    stage("s_gate_hit", { title: title || "무료 가입 게이트", once: true });
  }

  /* CTA 4종(가입·텔레그램·1:1 문의·Pro 대기)과 상세 모달 행동을 따로 센다.
     name: hero_cta_click · cta_click · inquiry_click · pro_waitlist_submit ·
           alarm_preview_tap · push_permission_allow · detail_modal_open · source_link_click
     label: 어느 버튼인지(cta_id) — 운영자 화면에서 '어느 버튼이 가입을 만들었는지'로 읽린다. */
  var CTA_EVENTS = ["hero_cta_click", "cta_click", "inquiry_click", "pro_waitlist_submit",
                    "alarm_preview_tap", "push_permission_allow", "detail_modal_open", "source_link_click"];
  function cta(name, label) {
    if (CTA_EVENTS.indexOf(name) === -1) return;
    stage(name, { title: String(label || "").slice(0, 120), once: true });
  }

  /* 체류 시간: 페이지를 벗어날 때 한 번만, ms 만 보낸다(개인정보 없음). */
  function watchDwell() {
    var startedAt = Date.now();
    var sent = false;
    var flush = function () {
      if (sent) return;
      sent = true;
      var ms = Date.now() - startedAt;
      if (ms >= 1000) stage("dwell", { dwell_ms: ms });
    };
    window.addEventListener("pagehide", flush);
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "hidden") flush();
    });
  }

  /* 피드 탐색: 40% 이상 스크롤하면 한 번 */
  function watchScroll() {
    var sent = false;
    var depth = function () {
      var root = document.documentElement;
      var max = Math.max(1, (root.scrollHeight || 0) - (root.clientHeight || 0));
      var y = window.pageYOffset || root.scrollTop || 0;
      return Math.min(1, Math.max(0, y / max));
    };
    var onScroll = function () {
      if (sent) return;
      if (depth() >= 0.4) {
        sent = true;
        stage("feed_explore", { once: true });
        window.removeEventListener("scroll", onScroll);
      }
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  function isSignupPage() {
    return /^\/signup(\/|\.html)?$/.test(location.pathname);
  }

  function boot() {
    watchClicks();  /* 4회차 — 모든 화면에서 CTA 클릭을 남긴다 */
    if (isSignupPage()) {
      stage("signup_view");
      stage("signup_page_view", { once: true });
      watchDwell();
      return;
    }
    stage("landing");
    watchScroll();
    watchDwell();
  }

  /* PR #41 — 글 단위 고유 주소(/p/<id>) · 공유 · 공개 속도 증빙 이벤트.
     이름을 여기서 고정해, 다른 이름으로 쌓여 집계에서 빠지는 일을 막는다.
       post_page_view          글 페이지를 실제로 봤다
       post_permalink_landing  공유 링크(/p/<id>)로 들어왔다
       post_share_click        글 공유(링크 복사·공유 시트)를 눌렀다
       latency_ledger_view     공개 속도 위젯을 실제로 봤다 */
  var POST_EVENTS = ["post_page_view", "post_permalink_landing", "post_share_click", "latency_ledger_view"];
  function postEvent(name, title) {
    if (POST_EVENTS.indexOf(name) === -1) return;
    stage(name, { title: String(title || "").slice(0, 200), once: true });
  }

  /* PR #42 — 파생지표 센터 · 거래소 공지 레이더 · 일정 ICS/알림 예약 · 내 종목/비상벨.
     이름을 여기서 고정해, 다른 이름으로 쌓여 집계에서 빠지는 일을 막는다.
       derivatives_panel_view   크립토 파생지표 센터를 실제로 봄(한 번)
       exchange_notice_view     거래소 공지 필터로 공지를 모아 봄
       calendar_subscribe_ics   공식 일정 ICS 구독 버튼
       event_reminder_set       발표 10분 전 알림 예약
       watch_add / watch_remove 내 종목 담기·빼기
       alert_rule_create / alert_rule_delete  지표 조건 알림 저장·끄기 */
  var FEATURE_EVENTS = ["derivatives_panel_view", "exchange_notice_view", "calendar_subscribe_ics",
                        "event_reminder_set", "watch_add", "watch_remove",
                        "alert_rule_create", "alert_rule_delete"];
  function feature(name, label) {
    if (FEATURE_EVENTS.indexOf(name) === -1) return;
    stage(name, { title: String(label || "").slice(0, 200), once: true });
  }

  /* PR #44 — 아침 브리핑 · 과거 반응 · 복기 · 텔레그램 연결 · 알림 끄기.
     이름을 여기서 고정해, 다른 이름으로 쌓여 집계에서 빠지는 일을 막는다.
       briefing_subscribe       아침 브리핑 알림 신청
       briefing_open            아침 브리핑을 실제로 염
       weekly_report_open       주간 리포트를 염
       event_reaction_stats_view 과거 반응 통계를 염(발표 종류)
       recap_open               발표 후 복기 카드를 염
       telegram_connect_start   텔레그램 연결 링크를 만들기 시작
       telegram_connect_complete 텔레그램 연결 완료
       alert_opt_out            알림을 끔(조용 시간·알림 해제) */
  /* P0-1/P0-2(2026-12-05) — 가입·CTA 요구 이벤트 이름을 여기서도 고정한다.
       signup_page_view · signup_phone_start · otp_sent · signup_complete · watchlist_add
       alert_rule_save · telegram_link_click · telegram_link_complete · click_cta */
  var SIGNUP_EVENTS = ["signup_page_view", "signup_phone_start", "otp_sent", "signup_complete",
                       "watchlist_add", "alert_rule_save", "telegram_link_click",
                       "telegram_link_complete", "click_cta"];
  function signupEvent(name, label) {
    if (SIGNUP_EVENTS.indexOf(name) === -1) return;
    stage(name, { title: String(label || "").slice(0, 160), once: true });
  }

  /* 5회차 — 포지션 진단: 시작 · 업로드 · 결과 · 잠금 클릭 · 복귀 해제 · 카드 저장 · 헤드라인 A/B 노출 */
  var POSITION_EVENTS = ["position_headline_view", "position_start", "position_upload",
                         "position_result", "position_blur_click", "position_unlock",
                         "position_share_save"];
  function positionEvent(name, label) {
    if (POSITION_EVENTS.indexOf(name) === -1) return;
    stage(name, { title: String(label || "").slice(0, 200) });
  }

  var BRIEFING_EVENTS = ["briefing_subscribe", "briefing_open", "weekly_report_open",
                         "event_reaction_stats_view", "recap_open", "telegram_connect_start",
                         "telegram_connect_complete", "alert_opt_out"];
  function briefingEvent(name, label) {
    if (BRIEFING_EVENTS.indexOf(name) === -1) return;
    stage(name, { title: String(label || "").slice(0, 200), once: true });
  }

  /* 4회차 — 화면 어디를 눌러도 '가입으로 가는 링크'와 data-cta 버튼은 어느 버튼인지 남긴다.
     예전에는 홈의 data-cta 버튼만 집계되어, 상세·브리핑 페이지의 가입 링크를 누른 세션이
     어드민 CTA 보드에서 사라졌다(14일 44세션 · 가입 화면 13세션 · CTA 클릭 0). */
  function ctaIdFor(el) {
    if (!el) return "";
    var named = String((el.dataset && el.dataset.cta) || el.getAttribute && el.getAttribute("data-cta") || "").trim();
    if (named) return named.slice(0, 60);
    var href = String((el.getAttribute && el.getAttribute("href")) || "");
    if (href.indexOf("signup.html") === -1) return "";
    try {
      var query = href.split("?")[1] || "";
      var params = new URLSearchParams(query);
      var fromUrl = params.get("cta_id") || params.get("from");
      if (fromUrl) return String(fromUrl).trim().slice(0, 60);
    } catch (e) { /* URLSearchParams 가 없는 브라우저 */ }
    return String(el.id || "signup_link").trim().slice(0, 60);
  }

  function watchClicks(root) {
    var doc = root || document;
    if (!doc || doc.__claredexClicks) return;
    doc.__claredexClicks = true;
    doc.addEventListener("click", function (e) {
      var el = e.target && e.target.closest ? e.target.closest("[data-cta], a[href]") : null;
      var id = ctaIdFor(el);
      if (!id) return;
      cta("cta_click", id);
      stage("click_cta", { title: id, once: true });
    }, true);
  }

  /* 늦게 실행되는 인라인 스크립트(defer 뒤)도 안전하게 쓰도록 — 준비되면 한 번 실행한다. */
  function ready(fn) {
    try {
      if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fn, { once: true });
      else fn();
    } catch (e) { /* noop */ }
  }

  window.ClareDEXTrack = { stage: stage, gate: gate, cta: cta, postEvent: postEvent, feature: feature,
                           briefingEvent: briefingEvent, signupEvent: signupEvent,
                           positionEvent: positionEvent,
                           watchClicks: watchClicks, ctaIdFor: ctaIdFor, ready: ready,
                           signupEvents: SIGNUP_EVENTS.slice(),
                           postEvents: POST_EVENTS.slice(),
                           featureEvents: FEATURE_EVENTS.slice(),
                           positionEvents: POSITION_EVENTS.slice(),
                           briefingEvents: BRIEFING_EVENTS.slice(),
                           attribution: attribution,
                           ctaEvents: CTA_EVENTS.slice(),
                           visitorId: visitorId, sessionId: sessionId,
                           automated: automated };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
})();
