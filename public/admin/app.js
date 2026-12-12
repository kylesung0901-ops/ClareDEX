/* ==========================================================================
   ClareDEX Admin Console — app.js
   로그인 게이트 · 라우터 · 대시보드 · 회원 · 콘텐츠 · 수집기 · 블로그 초안 · 보안
   ========================================================================== */
(function () {
  "use strict";

  /* ------------------------------------------------------------- 기본 유틸 */
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const BASE = location.pathname.replace(/admin\/(index|console)\.html$/i, "").replace(/admin\/?$/i, "");
  const API = (path) => BASE + "api/" + path;

  const PROVIDER_LABEL = { email: "이메일", phone: "휴대폰", kakao: "카카오", google: "구글" , naver: "네이버" };
  const AUDIT_LABEL = {
    login: "로그인", login_fail: "로그인 실패", logout: "로그아웃",
    password_change: "비밀번호 변경", password_change_fail: "변경 실패",
    post_status: "글 상태 변경", post_delete: "글 삭제", collect_start: "수집 실행",
    login_totp_challenge: "2FA 코드 요구", totp_fail: "2FA 코드 실패",
    totp_setup: "2FA 발급", totp_enable: "2FA 켜기", totp_cancel: "2FA 발급 취소",
    totp_activate_fail: "2FA 켜기 실패", totp_disable: "2FA 끄기",
    totp_disable_fail: "2FA 끄기 실패"
  };
  const SOURCE_LABEL = {
    fed: "연준 보도자료 RSS", sec: "SEC EDGAR", dart: "OpenDART 공시",
    ecos: "한국은행 ECOS", market: "시장 지표 API",
    rss_dol: "미 노동부 RSS", rss_bok: "한국은행 RSS",
    rss_bea: "미 경제분석국(BEA)", rss_sec_press: "SEC 보도자료 RSS",
    upbit: "업비트 공지", bithumb: "빗썸 공지", binance: "바이낸스 공지",
    shock: "급변 속보", alerts: "비상벨 발송"
  };
  const SOURCE_DESC = {
    fed: "federalreserve.gov", sec: "data.sec.gov", dart: "opendart.fss.or.kr",
    ecos: "ecos.bok.or.kr", market: "업비트 · OKX · F&G · 환율",
    rss_dol: "dol.gov (403 시 BLS 대체 경로)", rss_bok: "bok.or.kr",
    rss_bea: "bea.gov", rss_sec_press: "sec.gov/newsroom",
    upbit: "업비트 공지 API", bithumb: "빗썸 공지", binance: "바이낸스 공지",
    shock: "기준선 돌파 판정", alerts: "웹 푸시 · 텔레그램"
  };
  const VIEW_META = {
    overview: { title: "대시보드", eyebrow: "Overview" },
    visitors: { title: "방문자 · 유입경로", eyebrow: "Traffic" },
    members: { title: "회원 관리", eyebrow: "Members" },
    posts: { title: "콘텐츠 관리", eyebrow: "Content" },
    comments: { title: "댓글 관리", eyebrow: "Comments" },
    leads: { title: "문의 · Pro 리드", eyebrow: "Leads" },
    editorial: { title: "카피 · 오늘의 한 장", eyebrow: "Editorial" },
    system: { title: "수집기 · 시스템", eyebrow: "Collector" },
    alerts: { title: "알림 발송 운영", eyebrow: "Alerts" },
    blog: { title: "네이버 블로그 초안", eyebrow: "Blog desk" },
    security: { title: "보안 · 설정", eyebrow: "Security" }
  };

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
  const num = (n) => (n == null || isNaN(n) ? "—" : Number(n).toLocaleString("ko-KR"));
  /* 글 제목에 섞여 들어온 HTML 엔티티(&middot; 등)를 화면에서 바로 펼친다(서버도 디코딩한다). */
  const ENTITIES = { middot: "·", amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " ", hellip: "…",
    mdash: "—", ndash: "–", lsquo: "‘", rsquo: "’", ldquo: "“", rdquo: "”", bull: "•", times: "×", deg: "°" };
  const decodeEntities = (s) => String(s == null ? "" : s).replace(/&(#x?[0-9a-fA-F]+|[a-zA-Z]+);/g, (m, body) => {
    if (body.charAt(0) === "#") {
      const code = body.charAt(1).toLowerCase() === "x" ? parseInt(body.slice(2), 16) : parseInt(body.slice(1), 10);
      return isNaN(code) || code > 0x10ffff ? m : String.fromCodePoint(code);
    }
    return Object.prototype.hasOwnProperty.call(ENTITIES, body) ? ENTITIES[body] : m;
  });
  const pad = (n) => String(n).padStart(2, "0");

  function fmtDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return esc(String(iso));
    const k = new Date(d.toLocaleString("en-US", { timeZone: "Asia/Seoul" }));
    return `${k.getFullYear()}.${pad(k.getMonth() + 1)}.${pad(k.getDate())} ${pad(k.getHours())}:${pad(k.getMinutes())}`;
  }
  function fmtDay(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return esc(String(iso));
    const k = new Date(d.toLocaleString("en-US", { timeZone: "Asia/Seoul" }));
    return `${k.getFullYear()}.${pad(k.getMonth() + 1)}.${pad(k.getDate())}`;
  }
  function rel(iso) {
    if (!iso) return "—";
    const then = new Date(iso).getTime();
    if (isNaN(then)) return esc(String(iso));
    const diff = Math.max(0, Date.now() - then) / 1000;
    if (diff < 60) return "방금 전";
    if (diff < 3600) return `${Math.floor(diff / 60)}분 전`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}시간 전`;
    if (diff < 86400 * 7) return `${Math.floor(diff / 86400)}일 전`;
    return fmtDay(iso);
  }

  /* StaticMode: 정적 프리뷰(서버 없이 배포된 페이지) — 세션과 무관한 화면이다.
     TransientError: 재배포·컨테이너 재기동 중의 502/503·네트워크 끊김 — 로그아웃이 아니다.
     AuthError: 서버가 401 을 준 진짜 세션 만료 — 이때만 로그인 화면으로 보낸다. */
  class StaticMode extends Error {}
  class AuthError extends Error {}
  class TransientError extends Error { constructor(kind) { super(kind || "transient"); this.kind = kind || "transient"; } }

  const isSoft = (e) => e instanceof AuthError || e instanceof StaticMode || e instanceof TransientError;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  /* 연결이 잠깐 끊긴 동안의 안내 배너 — 세션은 그대로 두고 화면만 알린다. */
  let connDown = false;
  function connBanner(show, text) {
    const el = $("#connBanner");
    if (!el) return;
    if (text) $("#connText").textContent = text;
    el.hidden = !show;
    connDown = !!show;
  }
  function noteOffline() {
    if (!connDown) connBanner(true, "서버에 다시 연결하는 중입니다. 로그인은 유지됩니다.");
  }
  function noteOnline() {
    if (connDown) connBanner(false);
  }

  async function api(path, options) {
    let res;
    try {
      res = await fetch(API(path), Object.assign({ cache: "no-store", credentials: "same-origin" }, options || {}));
    } catch (e) {
      noteOffline();
      throw new TransientError("network");
    }
    const ctype = res.headers.get("content-type") || "";
    if (!ctype.includes("json")) {
      /* 502/503/504(프록시·컨테이너 재기동) 및 0 은 일시 장애로 본다. 200 HTML 만 정적 프리뷰. */
      if (res.status >= 500 || res.status === 408) {
        noteOffline();
        throw new TransientError("http-" + res.status);
      }
      throw new StaticMode("not-json");
    }
    let data = {};
    try { data = (await res.json()) || {}; } catch (e) { throw new TransientError("bad-json"); }
    if (res.status === 401 && path !== "admin/login") {
      noteOnline();
      showLogin(data.error || "세션이 만료되었습니다. 다시 로그인해 주세요.");
      throw new AuthError(data.error || "unauthorized");
    }
    if (res.status >= 500) {
      noteOffline();
      throw new TransientError("http-" + res.status);
    }
    noteOnline();
    return { status: res.status, data };
  }

  const postJSON = (body) => ({
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {})
  });
  const patchJSON = (body) => ({
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {})
  });

  function toast(message, kind) {
    const el = $("#toast");
    el.textContent = message;
    el.className = "toast show" + (kind ? " " + kind : "");
    clearTimeout(el._t);
    el._t = setTimeout(() => { el.className = "toast"; }, 3000);
  }

  /* ------------------------------------------------------------- 상태 */
  const state = {
    view: "overview",
    overview: null,
    users: { limit: 50, offset: 0, q: "", provider: "all", status: "all", total: 0, items: [], loaded: false },
    posts: { limit: 25, offset: 0, q: "", category: "all", source: "", status: "all", total: 0, items: [], loaded: false },
    comments: { limit: 30, offset: 0, q: "", total: 0, items: [], loaded: false },
    analytics: null,
    analyticsDays: 14,
    quality: null,
    leads: { items: [], kind: "", status: "", q: "", counts: {}, loaded: false },
    editorial: null,
    ads: null,
    telegram: null,
    drafts: [],
    draft: null,
    draftTab: "preview",
    pollTimer: null,
    pollCount: 0,
    system: null
  };

  /* ------------------------------------------------------------- 게이트
     로그인 화면은 /admin/ (index.html) 이 맡는다. 이 스크립트는 세션이 있는
     /admin/console.html 에서만 실행되고, 세션이 없으면 서버가 게이트를 다시 내려준다. */
  const appView = $("#appView");
  const sidebar = $("#sidebar");

  function gotoGate() {
    try { location.replace(BASE + "admin/"); } catch (e) { location.reload(); }
  }
  /* 세션이 끊긴 화면에서 같은 이름을 쓰는 코드(api 401 처리)를 그대로 둔다. */
  function showLogin() { gotoGate(); }
  function showStatic() { gotoGate(); }

  async function logout() {
    try { await api("admin/logout", postJSON({})); } catch (e) { /* 화면은 어차피 게이트로 */ }
    state.overview = null;
    state.users.loaded = false;
    state.posts.loaded = false;
    state.drafts = [];
    state.draft = null;
    if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
    gotoGate();
  }
  const logoutBtn = $("#logoutBtn");
  if (logoutBtn) logoutBtn.addEventListener("click", logout);

  /* ------------------------------------------------------------- 라우터 */
  function go(name) {
    if (!VIEW_META[name]) name = "overview";
    state.view = name;
    $$(".view").forEach((v) => { v.hidden = v.id !== "view-" + name; });
    $$(".nav-item").forEach((a) => a.classList.toggle("active", a.dataset.nav === name));
    $("#pageTitle").textContent = VIEW_META[name].title;
    $("#pageEyebrow").textContent = VIEW_META[name].eyebrow;
    document.title = VIEW_META[name].title + " · 관리자 콘솔 · 클레어덱스";
    setSidebar(false);
    scheduleTableLabels();

    if (name === "overview") { loadOverview(); loadQuality(); }
    else if (name === "visitors") loadAnalytics();
    else if (name === "members") loadUsers();
    else if (name === "posts") { loadPosts(); loadDuplicates(); loadQuality(); loadReviewQueue(); loadGradeDist(); }
    else if (name === "comments") { loadComments(); loadDiscussionQuestion(); }
    else if (name === "leads") { loadLeads(); refreshLeadPushState(); }
    else if (name === "editorial") { loadEditorial(); loadCompliance(); }
    else if (name === "system") { loadSystem(); loadMissedEvents(); }
    else if (name === "alerts") loadAlertsOps();
    else if (name === "blog") loadDrafts();
    else if (name === "security") { loadSecurity(); loadAds(); loadTelegram(); }
  }

  window.addEventListener("hashchange", () => {
    if (appView.hidden) return;
    go(location.hash.replace(/^#/, ""));
  });

  /* 모바일 드로어: 스크림 + 닫기 버튼으로도 닫을 수 있게 */
  const sideScrim = $("#sideScrim");
  function setSidebar(open) {
    sidebar.classList.toggle("open", !!open);
    if (sideScrim) sideScrim.hidden = !open;
    const toggle = $("#menuToggle");
    if (toggle) toggle.setAttribute("aria-expanded", String(!!open));
  }
  $$(".nav-item").forEach((a) => a.addEventListener("click", () => setSidebar(false)));
  $("#menuToggle").addEventListener("click", (ev) => {
    ev.stopPropagation();
    setSidebar(!sidebar.classList.contains("open"));
  });
  if (sideScrim) sideScrim.addEventListener("click", () => setSidebar(false));
  const sideClose = $("#sideClose");
  if (sideClose) sideClose.addEventListener("click", () => setSidebar(false));
  document.addEventListener("click", (ev) => {
    if (sidebar.classList.contains("open") && !sidebar.contains(ev.target) && ev.target !== $("#menuToggle")) {
      setSidebar(false);
    }
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && sidebar.classList.contains("open")) setSidebar(false);
  });

  function setClock() {
    const now = new Date();
    const k = new Date(now.toLocaleString("en-US", { timeZone: "Asia/Seoul" }));
    $("#kstClock").textContent = `${pad(k.getHours())}:${pad(k.getMinutes())}:${pad(k.getSeconds())}`;
  }
  setInterval(setClock, 1000);
  setClock();

  $("#refreshBtn").addEventListener("click", () => {
    go(state.view);
    toast("최신 상태로 새로고침했습니다.");
  });

  /* --------------------------------------------------- 표 라벨 · 카드형 행 (v80)
     모바일(≤760px)에서는 표를 '항목 이름 | 값' 카드로 쌓는다. 이름은 thead th 글자를
     td[data-label] 로 옮겨 CSS(::before attr)가 그린다 — 열이 늘거나 순서가 바뀌어도
     라벨이 어긋나지 않고, 정적 표·동적 표(페이지·검색·폴링) 모두 같은 규칙을 따른다. */
  const LABEL_TABLE_SEL = "table.data, table.table, table.review-nums";
  function decorateTableLabels(root) {
    const scope = root && root.querySelectorAll ? root : document;
    const tables = $$(LABEL_TABLE_SEL, scope);
    if (scope.matches && scope.matches(LABEL_TABLE_SEL)) tables.push(scope);
    tables.forEach((table) => {
      const head = table.tHead && table.tHead.rows.length ? table.tHead.rows[table.tHead.rows.length - 1] : null;
      if (!head) return;
      const headers = Array.from(head.cells).map((th) => (th.textContent || "").replace(/\s+/g, " ").trim());
      $$("tbody tr", table).forEach((tr) => {
        Array.from(tr.cells).forEach((td, i) => {
          if (td.hasAttribute("colspan")) { td.removeAttribute("data-label"); return; }
          const label = headers[i] || "";
          if (td.getAttribute("data-label") !== label) td.setAttribute("data-label", label);
          /* 값은 오른쪽 열에 한 덩어리로 — 칸 안에 여러 요소(배지·부제·여정 칩)가 있어도
             라벨 아래로 흘러내리지 않는다. innerHTML 로 다시 그려지면 다음 변경에서 다시 묶인다. */
          const firstEl = td.firstElementChild;
          const wrapped = firstEl && firstEl.classList.contains("td-val") && td.childNodes.length === 1;
          if (!wrapped && td.childNodes.length) {
            const box = document.createElement("span");
            box.className = "td-val";
            while (td.firstChild) box.appendChild(td.firstChild);
            td.appendChild(box);
          }
        });
      });
    });
  }
  let labelTick = 0;
  function scheduleTableLabels() {
    if (labelTick) return;
    labelTick = (window.requestAnimationFrame || window.setTimeout)(() => {
      labelTick = 0;
      decorateTableLabels(document);
    }, 30);
  }
  if (window.MutationObserver && document.body) {
    new MutationObserver(scheduleTableLabels).observe(document.body, { childList: true, subtree: true });
  }

  /* ============================================================= 대시보드 */
  const ICON = {
    users: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="9" cy="8" r="3"/><path d="M3.8 19c.4-3 2.6-4.8 5.2-4.8s4.8 1.8 5.2 4.8"/><path d="M15.8 5.4a2.8 2.8 0 0 1 0 5.2M17 19c0-1.9-.5-3.4-1.5-4.5 2.3-.2 4.3 1.3 4.7 4.5"/></svg>',
    plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 5v14M5 12h14"/></svg>',
    week: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 9.5h17M8 3.5v3M16 3.5v3"/></svg>',
    doc: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M6 3.5h8l4 4v13H6z"/><path d="M9 11h6M9 14.5h6M9 18h4"/></svg>',
    pen: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 20l1-4.5L16.5 4l3.5 3.5L8.5 19z"/><path d="M14.5 6l3.5 3.5"/></svg>',
    pulse: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M2.5 12.5h4l2.2-5 3.4 9 2.4-5.5h7"/></svg>',
    eye: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/></svg>',
    bot: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="4.5" y="8" width="15" height="10" rx="2.5"/><path d="M12 4.5V8M8.5 12.5v1.5M15.5 12.5v1.5M2.5 12v3M21.5 12v3"/></svg>'
  };

  function kpiCard(o) {
    return `<div class="kpi tone-${o.tone || "navy"}">
      <div class="kpi-label"><span>${esc(o.label)}</span>${o.icon || ""}</div>
      <div class="kpi-value${o.small ? " small" : ""}">${o.value}${o.unit ? `<small>${esc(o.unit)}</small>` : ""}</div>
      <div class="kpi-sub">${o.sub || ""}</div>
    </div>`;
  }

  async function loadOverview() {
    const grid = $("#kpiGrid");
    if (!state.overview) {
      grid.innerHTML = Array.from({ length: 6 }, () => '<div class="kpi"><div class="kpi-label">불러오는 중…</div><div class="kpi-value small">—</div></div>').join("");
    }
    let data;
    try {
      ({ data } = await api("admin/overview"));
    } catch (e) {
      if (isSoft(e)) return;
      grid.innerHTML = '<div class="empty-state">현황을 불러오지 못했습니다. 새로고침해 주세요.</div>';
      return;
    }
    renderOverview(data);
  }

  function renderOverview(data) {
    state.overview = data;
    const k = data.kpis || {};
    const c = k.collector || {};

    $("#overviewStamp").textContent =
      `서버 시각 ${fmtDate(data.generated_at)} KST · 가입·수집 데이터를 한 화면에 정리했습니다.`;
    $("#navUsers").textContent = num(k.users_total);
    $("#navVisitors").textContent = num(k.visitors_today);
    $("#navPosts").textContent = num(k.posts_total);
    if (data.leads && data.leads.total != null) $("#navLeads").textContent = num(data.leads.total);
    if (k.comments_total != null) $("#navComments").textContent = num(k.comments_total);
    $("#navCollector").className = "dot" + (c.running ? " on" : "");

    $("#kpiGrid").innerHTML = [
      kpiCard({ label: "순방문자 · 페이지뷰", value: num(k.visitors_today), unit: "명",
        sub: `페이지뷰 <b>${num(k.pageviews_today)}</b> · 봇 차단 ${num(k.bots_blocked_today)}`,
        tone: "signal", icon: ICON.eye }),
      kpiCard({ label: "회원", value: num(k.users_total), unit: "명",
        sub: `오늘 <b>+${num(k.users_today)}</b> · 7일 <b>+${num(k.users_7d)}</b>`,
        tone: "navy", icon: ICON.users }),
      kpiCard({ label: "오늘 속보", value: num(k.posts_today), unit: "건",
        sub: `전체 <b>${num(k.posts_total)}</b> · 공개 ${num(k.posts_published)} · 숨김 ${num(k.posts_hidden)}`,
        tone: "gold", icon: ICON.doc }),
      kpiCard({ label: "블로그 발행 · 초안", value: num(k.drafts_total), unit: "건",
        sub: `오늘 <b>+${num(k.drafts_today)}</b> · 수집 글 ${num(k.posts_today)}건`,
        tone: "gold", icon: ICON.pen }),
      kpiCard({
        label: "수집기 상태",
        value: c.running ? "실행 중" : (c.ok === true ? "정상" : (c.ok === false ? "실패" : "대기")),
        small: true,
        sub: c.running ? "백그라운드 실행 중"
          : (c.last_run_at ? `마지막 <b>${esc(rel(c.last_run_at))}</b>` : `최근 글 ${esc(rel(c.latest_post_at || k.latest_post_at))}`),
        tone: c.running ? "signal" : (c.ok === false ? "signal" : (c.ok === true ? "ok" : "warn")),
        icon: ICON.pulse
      })
    ].join("");

    renderChart(data.trend || []);
    renderDist($("#categoryDist"), (data.categories || []).map((x) => ({
      name: x.label, count: x.count, color: x.color
    })));
    renderDist($("#sourceDist"), (data.sources || []).map((x) => ({ name: x.name, count: x.count })));
    renderRecentUsers(data.recent_users || []);
    renderRecentPosts(data.recent_posts || []);

    const total = (data.trend || []).reduce((a, b) => a + (b.count || 0), 0);
    $("#chartMeta").textContent = `최근 14일 · 합계 ${num(total)}명`;
  }

  function renderChart(series) {
    const box = $("#signupChart");
    const n = series.length || 14;
    const w = 720, h = 240, padL = 34, padR = 12, padT = 14, padB = 28;
    const innerW = w - padL - padR, innerH = h - padT - padB;
    const max = Math.max(4, ...series.map((s) => s.count || 0));
    const bw = Math.min(30, (innerW / n) * 0.54);
    const parts = [];
    for (let i = 0; i <= 4; i++) {
      const y = padT + innerH - (innerH * i) / 4;
      parts.push(`<line class="grid-line" x1="${padL}" x2="${w - padR}" y1="${y}" y2="${y}"/>`);
      parts.push(`<text x="${padL - 7}" y="${y + 3}" text-anchor="end">${Math.round((max * i) / 4)}</text>`);
    }
    series.forEach((s, i) => {
      const x = padL + (innerW * (i + 0.5)) / n;
      const count = s.count || 0;
      const bh = count > 0 ? Math.max(5, (innerH * count) / max) : 2;
      const y = padT + innerH - bh;
      parts.push(`<rect class="bar${count ? "" : " zero"}" x="${x - bw / 2}" y="${y}" width="${bw}" height="${bh}" rx="3"><title>${esc(s.date)} · ${count}명</title></rect>`);
      if (n <= 14 || i % 2 === 0) {
        parts.push(`<text x="${x}" y="${h - 9}" text-anchor="middle">${esc(String(s.date).slice(5).replace("-", "/"))}</text>`);
      }
      if (count > 0) {
        parts.push(`<text x="${x}" y="${y - 5}" text-anchor="middle" style="fill:#4a5260">${count}</text>`);
      }
    });
    box.innerHTML = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="최근 14일 일별 신규 가입 막대 차트">${parts.join("")}</svg>`;
    const total = series.reduce((a, b) => a + (b.count || 0), 0);
    if (!total) {
      box.insertAdjacentHTML("beforeend",
        `<div class="chart-empty">최근 14일간 신규 가입이 없습니다. 회원가입 페이지(<b>/signup.html</b>)로 가입이 들어오면 이 차트에 일별로 쌓입니다.</div>`);
    }
  }

  function renderDist(box, items) {
    if (!items.length) {
      box.innerHTML = '<div class="empty-note">표시할 데이터가 없습니다.</div>';
      return;
    }
    const max = Math.max(1, ...items.map((i) => i.count || 0));
    box.innerHTML = items.slice(0, 8).map((it) => `
      <div class="dist-row">
        <span class="dist-name" title="${esc(it.name)}">${esc(it.name)}</span>
        <span class="dist-track"><span class="dist-fill" style="width:${Math.max(3, ((it.count || 0) / max) * 100)}%;background:${esc(it.color || "#1e3a5f")}"></span></span>
        <span class="dist-count">${num(it.count)}</span>
      </div>`).join("");
  }

  function renderRecentUsers(items) {
    const body = $("#recentUsers");
    if (!items.length) {
      body.innerHTML = `<tr><td colspan="3"><div class="empty-state"><b>아직 가입한 회원이 없습니다</b><p>/signup.html 에서 가입하면 이곳에 즉시 표시됩니다.</p></div></td></tr>`;
      return;
    }
    body.innerHTML = items.map((u) => `
      <tr>
        <td><span class="cell-title" title="${esc(u.email || u.phone)}">${u.name ? esc(u.name) : (u.email ? esc(u.email) : esc(u.phone || "휴대폰 가입"))}</span>${diagCell(u)}
            <span class="cell-sub">${u.name && (u.email || u.phone) ? esc(u.email || u.phone) + " · " : ""}${esc(PROVIDER_LABEL[u.provider] || u.provider || "")}${u.email && u.phone ? " · " + esc(u.phone) : ""}</span></td>
        <td><div class="tag-list">${(u.watchlist || []).slice(0, 3).map((t) => `<span class="tag">${esc(t)}</span>`).join("") || '<span class="cell-sub">—</span>'}${(u.watchlist || []).length > 3 ? `<span class="tag">+${u.watchlist.length - 3}</span>` : ""}</div></td>
        <td class="num">${esc(fmtDate(u.created_at))}</td>
      </tr>`).join("");
  }

  function renderRecentPosts(items) {
    const body = $("#recentPosts");
    if (!items.length) {
      body.innerHTML = `<tr><td colspan="3"><div class="empty-state"><b>수집된 글이 없습니다</b><p>수집기 · 시스템에서 “지금 수집 실행”을 눌러 주세요.</p></div></td></tr>`;
      return;
    }
    body.innerHTML = items.map((p) => `
      <tr>
        <td><span class="cell-title" title="${esc(p.title)}">${esc(p.title)}</span>
            <span class="cell-sub">${esc(p.source_name)} · ${esc(p.source_grade)}</span></td>
        <td><span class="badge navy">${esc(p.category_label || p.category)}</span></td>
        <td class="num">${esc(fmtDate(p.verified_at))}</td>
      </tr>`).join("");
  }

  /* ============================================================= 방문자 · 유입경로 */
  const pct = (v) => `${(Number(v) || 0).toFixed(1)}%`;
  const shortPath = (p) => {
    if (!p) return "—";
    const raw = String(p);
    return raw.length > 26 ? raw.slice(0, 25) + "…" : raw;
  };
  /* 세션 시작 시각 — 오늘이면 시:분만, 아니면 월.일 시:분 */
  const shortWhen = (iso) => {
    if (!iso) return "—";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    const k = new Date(d.toLocaleString("en-US", { timeZone: "Asia/Seoul" }));
    const today = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Seoul" }));
    const hm = `${pad(k.getHours())}:${pad(k.getMinutes())}`;
    return k.toDateString() === today.toDateString() ? hm : `${pad(k.getMonth() + 1)}.${pad(k.getDate())} ${hm}`;
  };

  async function loadAnalytics() {
    const kpis = $("#visitorKpis");
    const rows = $("#visitorJourneyRows");
    if (!state.analytics) {
      kpis.innerHTML = Array.from({ length: 4 }, () => '<div class="kpi"><div class="kpi-label">불러오는 중…</div><div class="kpi-value small">—</div></div>').join("");
      rows.innerHTML = '<tr><td colspan="6" class="loading">방문자 여정을 불러오는 중…</td></tr>';
    }
    let data;
    try {
      ({ data } = await api(`admin/analytics?days=${state.analyticsDays}`));
    } catch (e) {
      if (isSoft(e)) return;
      kpis.innerHTML = '<div class="empty-state">방문자 데이터를 불러오지 못했습니다. 새로고침해 주세요.</div>';
      return;
    }
    renderAnalytics(data);
  }

  function renderAnalytics(d) {
    state.analytics = d;
    const s = d.summary || {};
    const range = d.range || {};
    const days = d.days || 14;

    $("#visitorStamp").textContent =
      `서버 시각 ${fmtDate(d.generated_at)} KST · ${range.start} ~ ${range.end} · 사람 방문만 셉니다(자동 봇·크롤러 제외).`;
    $("#visitorRange").textContent = `최근 ${days}일`;
    const botTotal = (d.daily || []).reduce((a, b) => a + (b.bots_blocked || 0), 0);
    $("#visitorBotBadge").textContent = `${days}일 봇 차단 ${num(botTotal)}건`;
    $("#navVisitors").textContent = num(s.visitors_today);

    const pvPerVisitor = (Number(s.pageviews_today) || 0) / Math.max(1, Number(s.visitors_today) || 0);
    $("#visitorKpis").innerHTML = [
      kpiCard({ label: "오늘 순방문자", value: num(s.visitors_today), unit: "명",
        sub: `세션 <b>${num(s.sessions_today)}</b> · 최근 7일 <b>${num(s.visitors_7d)}</b>명`,
        tone: "signal", icon: ICON.eye }),
      kpiCard({ label: "오늘 페이지뷰", value: num(s.pageviews_today), unit: "건",
        sub: `방문자당 <b>${pvPerVisitor.toFixed(1)}</b>회 · 최근 14일 <b>${num(s.visitors_14d)}</b>명`,
        tone: "navy", icon: ICON.doc }),
      kpiCard({ label: "봇 차단 (오늘)", value: num(s.bots_blocked_today), unit: "건",
        sub: "UA·자동화 브라우저는 방문자에서 뺍니다", tone: "warn", icon: ICON.bot }),
      kpiCard({ label: "가입 전환율 (오늘)", value: pct(s.signup_rate_today),
        sub: `가입 완료 <b>${num(s.signups_today)}</b>명 · 일평균 <b>${num(s.avg_daily_visitors)}</b>명`,
        tone: "gold", icon: ICON.plus })
    ].join("");

    renderVisitorChart(d.daily || []);
    renderDist($("#visitorSourceDist"), (d.sources || []).map((x, i) => ({
      name: x.signups ? `${x.channel} · 가입 ${x.signups}` : x.channel, count: x.visitors,
      color: ["#b3261e", "#1d2d4a", "#d4af5f", "#15724f", "#6b4fa8", "#9aa0a9", "#c2c8d0"][i % 7]
    })));
    renderDist($("#visitorCampaignDist"), (d.campaigns || []).map((x) => ({ name: x.name, count: x.visitors })));
    renderDist($("#visitorReferrerDist"), (d.referrers || []).map((x) => ({ name: x.name, count: x.visitors })));
    renderChannelTable(d);
    renderDiagnostics(d.diagnostics || [], d);
    renderSignupSteps(d.signup_steps || [], d.gate || {});
    renderVisitorFacts(d);
    renderFunnel(d.funnel || []);
    renderCtaFunnel(d.cta_funnel || []);
    renderPositionPanel(d.position || {});
    renderJourneys(d.journeys || []);

    const pvTotal = (d.daily || []).reduce((a, b) => a + (b.pageviews || 0), 0);
    $("#visitorChartMeta").textContent = `최근 ${days}일 · 페이지뷰 합계 ${num(pvTotal)}`;

    const stat = (label, value, hint) => `<div class="chart-stat"><span>${esc(label)}</span><b>${value}</b>${hint ? `<small>${hint}</small>` : ""}</div>`;
    $("#visitorChartStats").innerHTML = [
      stat("기간 순방문자", `${num(s.visitors_window)}명`, `일평균 ${num(s.avg_daily_visitors)}명`),
      stat("세션", `${num(d.total_sessions)}건`, `방문자당 ${((d.total_sessions || 0) / Math.max(1, s.visitors_window || 0)).toFixed(1)}세션`),
      stat("페이지뷰", `${num(s.pageviews_window)}건`, `방문자당 ${((s.pageviews_window || 0) / Math.max(1, s.visitors_window || 0)).toFixed(1)}회`),
      stat("가입 완료", `${num(s.signups_window)}명`, `전환 ${pct(s.signups_window / Math.max(1, s.visitors_window) * 100)}`)
    ].join("");
  }

  /* 5회차 — 내 포지션 시장관점 진단: 단계별 세션과 헤드라인 A/B */
  function renderPositionPanel(p) {
    const body = $("#positionFunnelRows");
    const headBody = $("#positionHeadlineRows");
    if (!body) return;
    const meta = $("#positionMeta");
    if (meta) {
      meta.textContent = `오늘 ${num(p.today_count)}건 · 기간 ${num(p.total)}건 · 회원 진단 ${num(p.member_runs)}건 · 세션 기준`;
    }
    const rows = p.funnel || [];
    if (!rows.length) {
      body.innerHTML = '<tr><td colspan="4" class="loading">이 기간에 포지션 진단 기록이 없습니다.</td></tr>';
    } else {
      body.innerHTML = rows.map((r) => `<tr>
        <td><b>${esc(r.label || r.stage)}</b></td>
        <td>${num(r.sessions)}</td>
        <td>${num(r.events)}</td>
        <td>${r.sessions || r.events ? pct(r.of_start_pct) : "—"}</td>
      </tr>`).join("");
    }
    const variants = p.headline || [];
    if (!headBody) return;
    if (!variants.length) {
      headBody.innerHTML = '<tr><td colspan="6" class="loading">아직 헤드라인 노출 기록이 없습니다.</td></tr>';
      return;
    }
    const LABEL = { pos_head_a: "A · 급락 질문", pos_head_b: "B · 캡처 한 장", pos_head_c: "C · -7% 청산가" };
    headBody.innerHTML = variants.map((v) => `<tr>
      <td><b>${esc(LABEL[v.variant] || v.variant)}</b><span class="meta" style="display:block">${esc(v.variant)}</span></td>
      <td>${num(v.views)}</td>
      <td>${num(v.results)}</td>
      <td>${v.views ? pct(v.result_rate) : "—"}</td>
      <td>${num(v.unlocks)}</td>
      <td>${v.views ? pct(v.unlock_rate) : "—"}</td>
    </tr>`).join("");
  }

  function renderCtaFunnel(rows) {
    const box = $("#ctaFunnelRows");
    if (!box) return;
    if (!rows.length) {
      box.innerHTML = '<tr><td colspan="8" class="loading">이 기간에 기록된 CTA 클릭이 없습니다. 히어로·상세·가입 화면 버튼을 누르면 여기에 쌓입니다.</td></tr>';
      return;
    }
    const cell = (n, of) => `${num(n)}${of ? `<small style="color:var(--faint)"> ${pct((100 * n) / Math.max(1, of))}</small>` : ""}`;
    box.innerHTML = rows.map((r) => `
      <tr>
        <td><b>${esc(r.label || r.cta_id)}</b><br><small style="color:var(--faint)">${esc(r.cta_id)}</small></td>
        <td><b>${num(r.clicks)}</b></td>
        <td>${cell(r.signup_view || 0, r.clicks)}</td>
        <td>${cell(r.signup_complete || 0, r.clicks)}</td>
        <td>${cell(r.push_permission_allow || 0, r.clicks)}</td>
        <td>${cell(r.inquiry_click || 0, r.clicks)}</td>
        <td>${pct(r.signup_rate)}</td>
        <td>${pct(r.verify_rate)}</td>
      </tr>`).join("");
  }

  function renderVisitorChart(series) {
    const box = $("#visitorChart");
    const n = series.length || 14;
    const w = 1100, h = 300, padL = 40, padR = 14, padT = 18, padB = 32;
    const innerW = w - padL - padR, innerH = h - padT - padB;
    const max = Math.max(4, ...series.map((s) => Math.max(s.visitors || 0, s.pageviews || 0)));
    const slot = innerW / n;
    const bw = Math.min(26, slot * 0.32);
    const parts = [];
    for (let i = 0; i <= 4; i += 1) {
      const y = padT + innerH - (innerH * i) / 4;
      parts.push(`<line class="grid-line" x1="${padL}" x2="${w - padR}" y1="${y}" y2="${y}"/>`);
      parts.push(`<text x="${padL - 8}" y="${y + 3}" text-anchor="end">${Math.round((max * i) / 4)}</text>`);
    }
    const points = [];
    series.forEach((s, i) => {
      const cx = padL + slot * (i + 0.5);
      const visitors = s.visitors || 0;
      const bots = s.bots_blocked || 0;
      const bh = visitors > 0 ? Math.max(4, (innerH * visitors) / max) : 2;
      parts.push(`<rect class="bar${visitors ? "" : " zero"}" x="${cx - bw / 2}" y="${padT + innerH - bh}" width="${bw}" height="${bh}" rx="2"><title>${esc(s.date)} (${esc(s.weekday || "")}) · 순방문자 ${visitors}명 · 봇 차단 ${bots}건</title></rect>`);
      const pv = s.pageviews || 0;
      const py = padT + innerH - (pv > 0 ? Math.max(2, (innerH * pv) / max) : 0);
      points.push(`${cx.toFixed(1)},${py.toFixed(1)}`);
      parts.push(`<circle class="pv-dot" cx="${cx.toFixed(1)}" cy="${py.toFixed(1)}" r="2.6"><title>${esc(s.date)} · 페이지뷰 ${pv}건</title></circle>`);
      if (n <= 14 || i % 2 === 0) {
        parts.push(`<text x="${cx.toFixed(1)}" y="${h - 10}" text-anchor="middle">${esc(String(s.date).slice(5).replace("-", "/"))}</text>`);
      }
      if (visitors > 0) {
        parts.push(`<text x="${cx.toFixed(1)}" y="${(padT + innerH - bh - 5).toFixed(1)}" text-anchor="middle" style="fill:#4a5260">${visitors}</text>`);
      }
    });
    if (points.length) {
      parts.push(`<polyline class="pv-line" points="${points.join(" ")}"/>`);
    }
    box.innerHTML = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="최근 ${n}일 일별 순방문자·페이지뷰·봇 차단 차트">${parts.join("")}</svg>`;
    const total = series.reduce((a, b) => a + (b.visitors || 0), 0);
    if (!total) {
      box.insertAdjacentHTML("beforeend",
        '<div class="chart-empty">아직 사람 방문 기록이 없습니다. 메인·가입 화면에 방문자가 들어오면 이 차트에 일별로 쌓입니다(봇은 빠집니다).</div>');
    }
  }

  function renderFunnel(steps) {
    const box = $("#visitorFunnel");
    if (!steps.length) {
      box.innerHTML = '<div class="empty-note">표시할 퍼널 데이터가 없습니다.</div>';
      return;
    }
    const base = Math.max(1, steps[0].reached || 0);
    box.innerHTML = steps.map((s) => {
      const width = Math.max(2, ((s.reached || 0) / base) * 100);
      const dropText = s.rank === 1 ? "시작" : (s.drop ? `-${num(s.drop)} (${pct(s.drop_pct)})` : "이탈 없음");
      const exact = Number(s.exact || 0);
      const exactNote = exact < (s.reached || 0) ? `<small>직접 ${num(exact)}</small>` : "";
      return `<div class="funnel-row">
        <span class="funnel-step">${s.rank}</span>
        <span class="funnel-label">${esc(s.label)}</span>
        <span class="funnel-track"><i style="width:${width.toFixed(1)}%"></i></span>
        <span class="funnel-count">${num(s.reached)}${exactNote}<small>세션</small></span>
        <span class="funnel-drop${s.drop ? " has-drop" : ""}" title="직전 단계 대비 이탈">${esc(dropText)}</span>
        <span class="funnel-ratio">${pct(s.of_landing_pct)}</span>
      </div>`;
    }).join("");
  }

  /* 🩺 자동 병목 진단 — 약한 곳 1순위부터, 바로 할 일과 함께 */
  const DIAG_TONE = { "주의": "bad", "보통": "warn", "양호": "ok" };
  function renderDiagnostics(items, d) {
    const box = $("#visitorDiagList");
    const meta = $("#visitorDiagMeta");
    if (!box) return;
    if (meta) {
      const worst = items.find((x) => x.severity !== "양호");
      meta.textContent = worst
        ? `1순위 · ${worst.area} · 최근 ${d && d.days ? d.days : ""}일 기준`
        : `최근 ${d && d.days ? d.days : ""}일 · 큰 병목 없음`;
    }
    if (!items.length) {
      box.innerHTML = '<div class="empty-note">표시할 진단이 없습니다.</div>';
      return;
    }
    box.innerHTML = items.map((item, i) => {
      const tone = DIAG_TONE[item.severity] || "warn";
      return `<div class="diag-row${i === 0 ? " is-top" : ""}">
        <div class="diag-row-head">
          <span class="diag-sev ${tone}">${esc(item.severity || "보통")}</span>
          <span class="diag-area">${esc(item.area || "")}</span>
          <span class="diag-metric">${esc(item.metric || "")}</span>
        </div>
        <p class="diag-finding">${esc(item.finding || "")}</p>
        <p class="diag-action"><b>바로 할 일</b>${esc(item.action || "")}</p>
      </div>`;
    }).join("");
  }

  /* 가입 화면 안 세부 단계 — 번호 입력 전 / 인증번호 요청 전 / 입력 단계 */
  function renderSignupSteps(steps, gate) {
    const box = $("#visitorSignupSteps");
    if (!box) return;
    if (!steps.length) {
      box.innerHTML = '<div class="empty-note">가입 화면 기록이 없습니다.</div>';
    } else {
      const base = Math.max(1, steps[0].reached || 0);
      box.innerHTML = steps.map((s, idx) => {
        const width = s.reached ? Math.max(2, (s.reached / base) * 100) : 0;
        const dropText = idx === 0 ? "가입 화면 입장" : (s.drop ? `-${num(s.drop)} (${pct(s.drop_pct)})` : "이탈 없음");
        return `<div class="funnel-row diag-step">
          <span class="funnel-step">${idx + 1}</span>
          <span class="funnel-label">${esc(s.label)}</span>
          <span class="funnel-track"><i style="width:${width.toFixed(1)}%"></i></span>
          <span class="funnel-count">${num(s.reached)}<small>세션</small></span>
          <span class="funnel-drop${s.drop ? " has-drop" : ""}">${esc(dropText)}</span>
          <span class="funnel-ratio">${pct(s.of_view_pct)}</span>
        </div>`;
      }).join("");
    }
    const note = $("#visitorGateNote");
    if (note) {
      const hits = Number(gate.hits || 0);
      note.textContent = hits
        ? `S등급 잠금·무료 가입 게이트 클릭 ${num(hits)}세션 중 ${num(gate.to_signup || 0)}세션이 가입 화면까지 옴 (${pct(gate.to_signup_pct)}).`
        : "아직 S등급 잠금·무료 가입 게이트 클릭 기록이 없습니다.";
    }
  }

  /* 체류 · 유입 태그 · 게이트 전환을 한눈에 */
  /* 2회차: 채널별 가입률·7일 재방문 + Pro/문의(매출 전 단계) 신호 */
  function renderChannelTable(d) {
    const body = $("#channelRows");
    if (!body) return;
    const rows = d.sources || [];
    const revisit = d.revisit || {};
    const interest = d.interest || {};
    const meta = $("#visitorChannelMeta");
    if (meta) {
      meta.textContent = revisit.visitors
        ? `7일 재방문 ${pct(revisit.rate)} (${num(revisit.returning)}/${num(revisit.visitors)}명) · 채널별 가입률`
        : "아직 7일 재방문 기록이 없습니다 · 채널별 가입률";
    }
    const facts = $("#visitorInterestFacts");
    if (facts) {
      const items = [
        ["Pro 대기 신청", `${num(interest.pro_waitlist)}명`, `Pro 버튼 클릭 ${num(interest.pro_clicks)}회`],
        ["1:1 문의", `${num(interest.inquiry)}건`, `문의 클릭 ${num(interest.inquiry_clicks)}회`],
        ["7일 재방문율", revisit.visitors ? pct(revisit.rate) : "—",
          revisit.visitors ? `다시 온 사람 ${num(revisit.returning)}명 · ${num(revisit.visitors)}명 중` : "표본 없음"]
      ].map(([label, value, sub]) => `<div class="diag-fact">
        <span class="diag-fact-label">${esc(label)}</span>
        <b class="diag-fact-value">${esc(value)}</b>
        <span class="diag-fact-sub">${esc(sub)}</span>
      </div>`).join("");
      facts.innerHTML = items;
    }
    if (!rows.length) {
      body.innerHTML = '<tr><td colspan="7" class="loading">이 기간에 기록된 방문 세션이 없습니다.</td></tr>';
      return;
    }
    body.innerHTML = rows.map((r) => `<tr>
      <td><b>${esc(r.channel || "—")}</b></td>
      <td>${num(r.visitors)}</td>
      <td>${num(r.sessions)}</td>
      <td>${num(r.signups)}</td>
      <td>${r.sessions ? pct(r.conversion) : "—"}</td>
      <td>${num(r.returning_7d || 0)} / ${num(r.visitors_7d || 0)}</td>
      <td>${r.visitors_7d ? pct(r.revisit_rate_7d) : "—"}</td>
    </tr>`).join("");
  }

  function renderVisitorFacts(d) {
    const box = $("#visitorFacts");
    if (!box) return;
    const dwell = d.dwell || {};
    const utm = d.utm || {};
    const gate = d.gate || {};
    const rows = [
      ["평균 체류", dwell.sessions ? `${num(dwell.avg_sec)}초` : "—",
        dwell.sessions ? `중간값 ${num(dwell.median_sec)}초 · ${num(dwell.sessions)}세션 기록` : "체류 기록 없음"],
      ["UTM 태그 유입", pct(utm.tagged_pct),
        `태그 ${num(utm.tagged_sessions)}세션 · 직접 접속 ${num(utm.direct_sessions)}세션`],
      ["게이트 → 가입 화면", gate.hits ? pct(gate.to_signup_pct) : "—",
        gate.hits ? `클릭 ${num(gate.hits)}세션 중 ${num(gate.to_signup || 0)}세션` : "게이트 클릭 기록 없음"]
    ];
    box.innerHTML = rows.map(([label, value, sub]) => `<div class="diag-fact">
      <span class="diag-fact-label">${esc(label)}</span>
      <b class="diag-fact-value">${esc(value)}</b>
      <span class="diag-fact-sub">${esc(sub)}</span>
    </div>`).join("");
  }

  function renderJourneys(items) {
    const body = $("#visitorJourneyRows");
    if (!items.length) {
      body.innerHTML = '<tr><td colspan="6"><div class="empty-state"><b>아직 방문자 여정이 없습니다</b><p>메인 화면을 열면 그 즉시 이곳에 나타납니다(자동 봇은 제외).</p></div></td></tr>';
      return;
    }
    body.innerHTML = items.map((v) => {
      const where = [v.source_channel];
      if (v.referrer_host) where.push(v.referrer_host);
      if (v.utm_campaign) where.push(`campaign:${v.utm_campaign}`);
      if (!v.referrer_host && !v.utm_campaign) where.push("레퍼러 없음");
      const utmBadge = v.utm_source
        ? `<span class="utm-badge" title="UTM 유입 태그">utm:${esc(decodeEntities(v.utm_source))}</span>`
        : '<span class="utm-badge is-off" title="UTM 태그가 없어 직접 접속으로 남았습니다">UTM 없음</span>';
      const title = decodeEntities(v.last_detail_title || "");
      const trail = (v.journey || []).map((step, idx) => {
        const label = step.short || step.label || step.stage || "";
        const stepTitle = decodeEntities(step.title || "");
        const detail = stepTitle ? ` · ${stepTitle}` : "";
        const when = step.at ? ` · ${fmtDate(step.at)}` : "";
        return `${idx ? '<span class="trail-arrow" aria-hidden="true">→</span>' : ""}<span class="trail-chip" title="${esc((step.label || "") + detail + when + (step.path ? " · " + step.path : ""))}">${esc(label)}${stepTitle ? `<b>${esc(stepTitle.slice(0, 16))}${stepTitle.length > 16 ? "…" : ""}</b>` : ""}</span>`;
      }).join("") || '<span class="cell-sub">기록 없음</span>';
      const dwellText = v.dwell_sec ? `체류 ${num(v.dwell_sec)}초` : "체류 —";
      return `<tr>
        <td><span class="cell-title">${esc(v.visitor_tag)}</span><span class="cell-sub"><span class="device-tag">${esc(v.device_type)}</span>${v.is_member ? ' <span class="tag-gold">가입</span>' : ""}</span></td>
        <td><span class="cell-title">${esc(v.source_channel)}</span><span class="cell-sub">${esc(where.slice(1).join(" · "))}${utmBadge}</span></td>
        <td class="mono path-cell"><span class="cell-title" title="${esc(v.landing_path || "")}">${esc(shortPath(v.landing_path))}</span><span class="cell-sub">PV ${num(v.pageviews)} · ${esc(dwellText)}</span></td>
        <td><span class="stage-pill r${v.max_stage}">${esc(v.max_stage_label)}</span>${title ? `<span class="cell-sub detail-hit" title="${esc(title)}">${esc(title.slice(0, 24))}${title.length > 24 ? "…" : ""}</span>` : ""}</td>
        <td><span class="trail">${trail}</span></td>
        <td class="num"><span class="cell-title">${esc(rel(v.last_seen_at))}</span><span class="cell-sub">시작 ${esc(shortWhen(v.started_at))}</span></td>
      </tr>`;
    }).join("");
  }

  /* ============================================================= 회원 관리 */
  function renderProviderOptions(providers) {
    const sel = $("#userProvider");
    const current = sel.value;
    const opts = ['<option value="all">가입경로 전체</option>'];
    (providers || []).forEach((p) => {
      opts.push(`<option value="${esc(p.key)}">${esc(PROVIDER_LABEL[p.key] || p.key)} (${num(p.count)})</option>`);
    });
    sel.innerHTML = opts.join("");
    sel.value = current && Array.from(sel.options).some((o) => o.value === current) ? current : "all";
  }

  /* v76 — 어느 광고·캠페인으로 가입했는가. 첫 유입만 저장되므로 없으면 '미기록'으로 정직하게 표시. */
  function utmCell(u) {
    const src = String(u.utm_source || "").trim();
    const camp = String(u.utm_campaign || "").trim();
    if (!src && !camp) return '<span class="cell-sub">미기록</span>';
    const sub = [u.utm_medium ? String(u.utm_medium).trim() : "", camp ? "· " + camp : ""]
      .filter(Boolean).join(" ");
    const title = [u.utm_source, u.utm_medium, u.utm_campaign, u.utm_content, u.referrer]
      .filter(Boolean).join(" / ");
    return `<span class="badge navy" title="${esc(title)}">${esc(src || "캠페인")}</span>`
      + (sub ? `<div class="cell-sub">${esc(sub)}</div>` : "");
  }

  async function loadUsers() {
    const p = state.users;
    $("#userRows").innerHTML = '<tr><td colspan="10" class="loading">회원 목록을 불러오는 중…</td></tr>';
    const qs = new URLSearchParams({
      q: p.q, provider: p.provider, status: p.status,
      limit: String(p.limit), offset: String(p.offset)
    });
    let data;
    try { ({ data } = await api("admin/users?" + qs)); }
    catch (e) {
      if (isSoft(e)) return;
      $("#userRows").innerHTML = `<tr><td colspan="10" class="empty-state">회원 목록을 불러오지 못했습니다.</td></tr>`;
      return;
    }
    p.total = data.total || 0;
    p.items = data.items || [];
    p.loaded = true;
    renderProviderOptions(data.providers);
    $("#userResult").textContent = `${num(p.total)}명`;
    $("#navUsers").textContent = num(p.total);

    const rows = $("#userRows");
    if (!p.items.length) {
      rows.innerHTML = `<tr><td colspan="10"><div class="empty-state">
        <b>${p.q || p.provider !== "all" || p.status !== "all" ? "조건에 맞는 회원이 없습니다" : "아직 가입한 회원이 없습니다"}</b>
        <p>${p.q || p.provider !== "all" || p.status !== "all" ? "검색어나 필터를 바꿔 보세요." : "회원가입 페이지(/signup.html)에서 가입하면 이 목록에 바로 저장됩니다."}</p>
      </div></td></tr>`;
    } else {
      rows.innerHTML = p.items.map((u) => `
        <tr>
          <td><span class="cell-title" title="${esc(u.email)}">${u.email ? esc(u.email) : '<span class="cell-sub">휴대폰 가입</span>'}</span></td>
          <td>${u.name ? esc(u.name) : '<span class="cell-sub">—</span>'}</td>
          <td>${u.phone ? `<a class="mono nowrap" href="tel:${esc(String(u.phone).replace(/[^0-9+]/g, ""))}" title="${esc(u.phone)}">${esc(u.phone)}</a>` : '<span class="cell-sub">—</span>'}</td>
          <td><div class="tag-list">
            ${u.email_verified ? '<span class="badge ok" title="이메일 인증"><span class="pip"></span>이메일</span>' : '<span class="badge muted" title="이메일 미인증"><span class="pip"></span>이메일</span>'}
            ${u.phone_verified ? '<span class="badge ok" title="휴대폰 인증"><span class="pip"></span>휴대폰</span>' : '<span class="badge muted" title="휴대폰 미인증"><span class="pip"></span>휴대폰</span>'}
          </div></td>
          <td>${u.marketing_agreed
            ? `<span class="badge ok"><span class="pip"></span>동의</span>${u.marketing_agreed_at ? `<div class="cell-sub">${esc(fmtDate(u.marketing_agreed_at))}</div>` : ""}`
            : '<span class="badge muted">미동의</span>'}</td>
          <td><div class="tag-list">${(u.watchlist || []).map((t) => `<span class="tag">${esc(t)}</span>`).join("") || '<span class="cell-sub">미선택</span>'}</div>${diagCell(u)}</td>
          <td><span class="badge muted">${esc(PROVIDER_LABEL[u.provider] || u.provider || "이메일")}</span></td>
          <td>${utmCell(u)}</td>
          <td class="num">${esc(fmtDate(u.created_at))}</td>
          <td><span class="badge ${u.status === "paused" ? "warn" : "ok"}"><span class="pip"></span>${u.status === "paused" ? "정지" : "활성"}</span></td>
        </tr>`).join("");
    }
    renderPager($("#userPager"), p, loadUsers);
  }

  function renderCardQuality(q) {
    const panel = $("#cardQualityPanel");
    if (!panel) return;
    if (!q || !q.total) { panel.hidden = true; return; }
    panel.hidden = false;
    $("#cardQualityStamp").textContent = `최근 ${q.days}일 · ${num(q.total)}건`;
    const passText = q.pass_rate === null ? "—" : `${q.pass_rate}%`;
    $("#cardQualityLead").innerHTML =
      `카드 통과율 <b>${passText}</b> (${num(q.passed)}/${num(q.with_card)}) · 카드 없음 <b>${num(q.missing_card)}</b> · S/A 비율 <b>${q.sa_ratio === null ? "—" : q.sa_ratio + "%"}</b>`
      + (q.sa_ratio !== null && q.sa_ratio > 40 ? ' <span class="badge warn">S/A 40% 초과</span>' : "");    const dist = q.importance_dist || {};
    $("#cardQualityGrid").innerHTML = ["S", "A", "B", "C"].map((lv) =>
      `<div class="card-quality-cell"><span>${lv}</span><b>${num(dist[lv] || 0)}</b></div>`).join("");
    const fails = q.top_failures || [];
    $("#cardQualityFails").innerHTML = fails.length
      ? "<b>차단 사유 Top" + fails.length + "</b><ul>" + fails.map((f) =>
          `<li>${esc(f.label)} <span class="muted">(${esc(f.code)})</span> <b>${num(f.count)}</b></li>`).join("") + "</ul>"
      : '<span class="badge ok">차단 사유 없음 — 최근 글 100% 통과</span>';
  }

  /* 카드 백필 — 카드가 없는 최근 국내 공시 글의 DART 원문을 다시 읽어 카드를 채운다.
     수집기도 10분마다 5건씩 자동으로 채우므로, 이 버튼은 바로 앞당겨 볼 때만 쓴다. */
  (function bindCardBackfill() {
    const btn = $("#cardBackfillBtn");
    const msg = $("#cardBackfillMsg");
    if (!btn) return;
    btn.addEventListener("click", async () => {
      const label = btn.textContent;
      btn.disabled = true;
      btn.textContent = "카드 채우는 중…";
      if (msg) msg.textContent = "DART 원문을 다시 읽고 있습니다(최대 1~2분).";
      try {
        const { data } = await api("admin/cards/backfill", postJSON({ limit: 10 }));
        if (msg) {
          const cov = data.coverage || {};
          const why = Object.entries(data.reasons || {})
            .sort((a, b) => b[1] - a[1])
            .map(([k, v]) => `${k} ${v}`)
            .join(" · ");
          msg.textContent = `채움 ${num(data.filled)}건 / 확인 ${num(data.checked)}건 · 건너뜀 ${num(data.skipped)}건`
            + (why ? ` (${why})` : "")
            + (typeof data.queue === "number" && data.queue >= 0 ? ` · 대기 ${num(data.queue)}건` : "")
            + (cov.pct === null || cov.pct === undefined ? "" : ` · 최근 10일 카드 ${cov.pct}%`);
        }
        await loadPosts();
      } catch (e) {
        if (msg) msg.textContent = "카드를 채우지 못했습니다. 잠시 뒤 다시 시도해 주세요.";
      } finally {
        btn.disabled = false;
        btn.textContent = label;
      }
    });
  })();

  function renderPager(box, p, reload) {
    const from = p.total === 0 ? 0 : p.offset + 1;
    const to = Math.min(p.offset + p.items.length, p.total);
    const prev = Math.max(0, p.offset - p.limit);
    const next = p.offset + p.limit;
    box.innerHTML = `
      <span>${num(from)}–${num(to)} / 전체 ${num(p.total)}</span>
      <span class="btns">
        <button class="btn btn-sm" type="button" data-page="prev" ${p.offset <= 0 ? "disabled" : ""}>← 이전</button>
        <button class="btn btn-sm" type="button" data-page="next" ${next >= p.total ? "disabled" : ""}>다음 →</button>
      </span>`;
    box.querySelectorAll("[data-page]").forEach((btn) => {
      btn.addEventListener("click", () => {
        p.offset = btn.dataset.page === "prev" ? prev : next;
        reload();
      });
    });
  }

  let userTimer = null;
  $("#userSearch").addEventListener("input", (ev) => {
    clearTimeout(userTimer);
    userTimer = setTimeout(() => {
      state.users.q = ev.target.value.trim();
      state.users.offset = 0;
      loadUsers();
    }, 280);
  });
  $("#userProvider").addEventListener("change", (ev) => {
    state.users.provider = ev.target.value;
    state.users.offset = 0;
    loadUsers();
  });
  $("#userStatus").addEventListener("change", (ev) => {
    state.users.status = ev.target.value;
    state.users.offset = 0;
    loadUsers();
  });

  function csvCell(v) {
    const s = String(v == null ? "" : v);
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }

  $("#exportCsv").addEventListener("click", async () => {
    const btn = $("#exportCsv");
    btn.disabled = true;
    btn.textContent = "내보내는 중…";
    try {
      const p = state.users;
      /* PR #70: 서버가 CSV 를 만든다 — 연락처는 전체 번호, 마케팅 동의 여부·동의 일시 포함.
         세션 토큰·비밀번호 해시는 어떤 경우에도 넣지 않는다(내려받기 감사 로그는 남는다). */
      const qs = new URLSearchParams({ q: p.q, provider: p.provider, status: p.status });
      const a = document.createElement("a");
      a.href = "/api/admin/export/members.csv?" + qs.toString();
      a.download = `claredex-members-${new Date().toISOString().slice(0, 10)}.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      toast("회원 CSV를 내보냈습니다(전체 연락처 · 마케팅 동의/일시 포함 · 세션 토큰 제외).", "ok");
    } catch (e) {
      if (!(isSoft(e))) toast("CSV 내보내기에 실패했습니다.", "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "CSV 내보내기";
    }
  });

  /* ============================================================= 콘텐츠 관리 */
  function renderPostFilterOptions(data) {
    const cat = $("#postCategory");
    const curCat = cat.value;
    const cats = (data.categories || []).map((c) => `<option value="${esc(c.key)}">${esc(c.label)} (${num(c.count)})</option>`);
    cat.innerHTML = '<option value="all">카테고리 전체</option>' + cats.join("");
    cat.value = Array.from(cat.options).some((o) => o.value === curCat) ? curCat : "all";

    const src = $("#postSource");
    const curSrc = src.value;
    src.innerHTML = '<option value="">출처 전체</option>' +
      (data.sources || []).map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
    src.value = Array.from(src.options).some((o) => o.value === curSrc) ? curSrc : "";
  }

  async function loadPosts() {
    const p = state.posts;
    $("#postRows").innerHTML = '<tr><td colspan="6" class="loading">글 목록을 불러오는 중…</td></tr>';
    const qs = new URLSearchParams({
      category: p.category, source: p.source, status: p.status, q: p.q,
      limit: String(p.limit), offset: String(p.offset)
    });
    let data;
    try { ({ data } = await api("admin/posts?" + qs)); }
    catch (e) {
      if (isSoft(e)) return;
      $("#postRows").innerHTML = '<tr><td colspan="6" class="empty-state">글 목록을 불러오지 못했습니다.</td></tr>';
      return;
    }
    p.total = data.total || 0;
    p.items = data.items || [];
    p.loaded = true;
    renderPostFilterOptions(data);
    $("#postResult").textContent = `${num(p.total)}건`;
    const st = data.stats || {};
    $("#postStatsBadge").textContent = `전체 ${num(st.total)} · 공개 ${num(st.published)} · 초안 ${num(st.draft || 0)} · 숨김 ${num(st.hidden)}`;
    $("#navPosts").textContent = num(st.total);
    renderCardQuality(data.quality);

    const rows = $("#postRows");
    if (!p.items.length) {
      rows.innerHTML = `<tr><td colspan="6"><div class="empty-state"><b>조건에 맞는 글이 없습니다</b><p>필터를 바꾸거나 수집기 · 시스템에서 수집을 실행해 보세요.</p></div></td></tr>`;
    } else {
      rows.innerHTML = p.items.map((post) => `
        <tr data-id="${post.id}">
          <td>
            <span class="cell-title" title="${esc(post.title)}">${esc(post.title)}</span>
            <span class="cell-sub">#${post.id} · ${esc((post.tags || []).slice(0, 3).map((t) => "#" + t).join(" "))}</span>
            ${(post.card_flags || []).length ? `<span class="badge warn" title="${esc((post.card_flags || []).map((f) => f.label).join(" · "))}">카드 차단 ${(post.card_flags || []).length}</span>` : (post.card ? '<span class="badge ok">카드 v1</span>' : '')}
          </td>
          <td><span class="badge navy">${esc(post.category_label || post.category)}</span></td>
          <td><span class="cell-sub" style="font-size:11px;color:#5d6470">${esc(post.source_name)}</span><br><span class="cell-sub">${esc(post.source_grade)}</span></td>
          <td><span class="badge ${post.status === "hidden" ? "muted" : post.status === "draft" ? "warn" : "ok"}"><span class="pip"></span>${post.status === "hidden" ? "숨김" : post.status === "draft" ? "초안 보류" : "공개"}</span></td>
          <td class="num">${esc(fmtDate(post.verified_at))}</td>
          <td style="text-align:right;white-space:nowrap">
            <button class="btn btn-sm" type="button" data-act="view" data-id="${post.id}">보기</button>
            <button class="btn btn-sm" type="button" data-act="toggle" data-id="${post.id}" data-status="${post.status === "published" ? "hidden" : "published"}">${post.status === "published" ? "숨김" : post.status === "draft" ? "초안 공개" : "공개"}</button>
            <button class="btn btn-sm" type="button" data-act="question" data-id="${post.id}" title="이 글에 오늘의 토론 질문 띄우기">질문</button>
            <button class="btn btn-sm btn-danger" type="button" data-act="delete" data-id="${post.id}">삭제</button>
          </td>
        </tr>`).join("");
    }
    renderPager($("#postPager"), p, loadPosts);
  }

  $("#postRows").addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-act]");
    if (!btn) return;
    const id = Number(btn.dataset.id);
    const post = state.posts.items.find((x) => x.id === id);
    if (!post) return;
    if (btn.dataset.act === "view") showPostModal(post);
    else if (btn.dataset.act === "toggle") togglePost(post, btn.dataset.status);
    else if (btn.dataset.act === "question") {
      /* 콘텐츠 관리에서 누른 '질문' — 댓글 관리 화면의 질문 패널로 그 글을 들고 간다 */
      location.hash = "comments";
      setTimeout(() => {
        const sel = $("#questionPost");
        if (sel) {
          ensureQuestionPostOption(String(id), post.title);
          sel.value = String(id);
        }
        const box = $("#questionPanel");
        if (box) box.scrollIntoView({ behavior: "smooth", block: "center" });
        const text = $("#questionText");
        if (text) text.focus();
      }, 120);
    }
    else if (btn.dataset.act === "delete") confirmDeletePost(post);
  });

  function showPostModal(post) {
    const href = /^https?:\/\//i.test(post.source_url || "") ? post.source_url : "#";
    openModal({
      title: post.title,
      body: `
        <dl class="kv">
          <dt>카테고리</dt><dd>${esc(post.category_label || post.category)}</dd>
          <dt>출처</dt><dd>${esc(post.source_name)} · ${esc(post.source_grade)}</dd>
          <dt>확인 시각</dt><dd>${esc(fmtDate(post.verified_at))} KST</dd>
          <dt>상태</dt><dd>${post.status === "hidden" ? "숨김" : post.status === "draft" ? "초안 보류 (자동 발행 안 됨)" : "공개"}</dd>
          <dt>품질</dt><dd>${post.quality_score == null ? "—" : `${num(post.quality_score)}점`} ${(post.quality_flags || []).map((f) => `<span class="badge warn" style="margin-left:4px">${esc(QUALITY_FLAG_LABEL[f] || f)}</span>`).join("")}</dd>
          <dt>태그</dt><dd>${(post.tags || []).map((t) => esc("#" + t)).join(" ") || "—"}</dd>
        </dl>
        <p style="font-weight:600;margin-bottom:6px">3줄 요약</p>
        <ul class="summary-list">${(post.summary_lines || []).map((l) => `<li>${esc(l)}</li>`).join("") || "<li>—</li>"}</ul>
        <p style="font-weight:600;margin:14px 0 6px">시장 영향</p>
        <p>${esc(post.market_impact || "—")}</p>`,
      actions: `
        <a class="btn btn-sm" href="${esc(href)}" target="_blank" rel="noopener noreferrer">원문 열기 ↗</a>
        <button class="btn btn-sm btn-primary" type="button" data-close="1">닫기</button>`
    });
  }

  async function togglePost(post, nextStatus) {
    try {
      const { status, data } = await api("admin/posts/status", postJSON({ id: post.id, status: nextStatus }));
      if (status !== 200 || !data.ok) {
        toast(data.error || "상태를 바꾸지 못했습니다.", "err");
        return;
      }
      toast(nextStatus === "hidden" ? "글을 숨김 처리했습니다. 메인·공개 API에서 제외됩니다."
        : post.status === "draft" ? "초안을 공개했습니다. 메인·공개 API에 반영됩니다."
        : "글을 다시 공개했습니다.", "ok");
      await loadPosts();
      if (state.overview) loadOverview();
    } catch (e) {
      if (!(isSoft(e))) toast("상태 변경에 실패했습니다.", "err");
    }
  }

  /* ------------------------------------------------------------- P2 수정·승인 큐 */
  const REVIEW_LABEL = { draft: "초안", review: "검토 중", approved: "승인", published: "발행", held: "보류" };

  async function loadReviewQueue() {
    const panel = $("#reviewQueuePanel");
    const box = $("#reviewQueue");
    if (!panel || !box) return;
    try {
      const { data } = await api("admin/review-queue?limit=20");
      panel.hidden = false;
      const counts = data.counts || {};
      $("#reviewQueueStamp").textContent =
        `초안 ${num(counts.draft || 0)} · 검토 ${num(counts.review || 0)} · 승인 ${num(counts.approved || 0)} · 보류 ${num(counts.held || 0)}`;
      const items = data.items || [];
      state.reviewSource = {};
      items.forEach((p) => { state.reviewSource[p.id] = ((p.card && p.card.numbers) || []).slice(); });
      if (!items.length) {
        box.innerHTML = '<p class="badge ok">발행 전 대기 중인 글이 없습니다.</p>';
        return;
      }
      box.innerHTML = items.map((post) => {
        const rs = post.review_status || "draft";
        const nums = (post.card && post.card.numbers) || [];
        const rows = nums.map((n, i) => `
          <tr data-idx="${i}">
            <td><input class="input" data-f="label" value="${esc(n.label || "")}" aria-label="항목"></td>
            <td><input class="input" data-f="display" value="${esc(n.display || "")}" aria-label="표시값"></td>
            <td><input class="input" data-f="derived" value="${esc(n.derived || "")}" aria-label="계산값"></td>
            <td class="muted" style="font-size:11px">${esc(n.source_field || "—")}</td>
          </tr>`).join("");
        const actions = [];
        if (rs === "draft") actions.push(["review", "검토 시작"]);
        if (rs === "review") actions.push(["approved", "승인"], ["draft", "초안으로"]);
        if (rs === "approved") actions.push(["published", "발행"], ["review", "검토로"]);
        if (rs === "held") actions.push(["review", "검토 시작"], ["draft", "초안으로"]);
        if (rs !== "held") actions.push(["held", "보류"]);
        const edits = post.edits || [];
        return `<div class="review-row" data-id="${post.id}">
          <div class="review-head">
            <b class="cell-title" title="${esc(post.title)}">${esc(post.title)}</b>
            <span class="badge ${rs === "approved" ? "ok" : rs === "published" ? "navy" : "warn"}">${esc(REVIEW_LABEL[rs] || rs)}</span>
            <span class="badge muted">${esc(post.importance || "B")}등급</span>
            ${(post.card_flags || []).length ? `<span class="badge warn">게이트 ${(post.card_flags || []).length}</span>` : ""}
          </div>
          <p class="cell-sub">#${post.id} · ${esc(post.source_name || "")} · ${esc(fmtDate(post.verified_at))}</p>
          ${nums.length ? `<div class="table-scroll"><table class="data review-nums"><thead><tr><th>항목</th><th>표시값</th><th>계산값</th><th>원문 칸</th></tr></thead><tbody>${rows}</tbody></table></div>
            <div class="review-actions"><button class="btn btn-sm" type="button" data-review-save="${post.id}">숫자 저장</button></div>` : '<p class="muted">이 글에는 정보 카드 숫자가 없습니다.</p>'}
          <div class="review-actions">
            ${actions.map(([to, label]) => `<button class="btn btn-sm ${to === "published" ? "btn-primary" : ""}" type="button" data-review-to="${to}" data-review-id="${post.id}">${label}</button>`).join("")}
          </div>
          ${edits.length ? `<details class="review-edits"><summary>수정 이력 ${edits.length}건</summary><ul>${edits.map((e) => `<li>${esc(fmtDate(e.edited_at))} · ${esc(e.field)} · ${esc(e.actor || "")}</li>`).join("")}</ul></details>` : ""}
        </div>`;
      }).join("");
    } catch (e) {
      if (!(isSoft(e))) box.innerHTML = '<p class="hint">큐를 불러오지 못했습니다.</p>';
    }
  }

  async function loadGradeDist() {
    const panel = $("#gradeDistPanel");
    const box = $("#gradeDistStats");
    if (!panel || !box) return;
    try {
      const { data } = await api("admin/grade-distribution?days=7");
      panel.hidden = false;
      $("#gradeDistStamp").textContent = `최근 ${data.days}일`;
      const block = (label, d) => {
        const dist = d.dist || {};
        return `<div><div class="muted" style="font-size:11px">${label} · ${num(d.total)}건</div>
          <div class="card-quality-grid">${["S", "A", "B", "C"].map((lv) => `<div class="card-quality-cell"><span>${lv}</span><b>${num(dist[lv] || 0)}</b></div>`).join("")}</div>
          <div class="muted" style="font-size:11px">S/A ${d.sa_ratio == null ? "—" : d.sa_ratio + "%"} ${d.warn ? '<span class="badge warn">40% 초과</span>' : ""}</div></div>`;
      };
      box.innerHTML = block("오늘", data.today || {}) + block(`최근 ${data.days}일`, data.period || {});
    } catch (e) { panel.hidden = true; }
  }

  const reviewQueueEl = $("#reviewQueue");
  if (reviewQueueEl) reviewQueueEl.addEventListener("click", async (ev) => {
    const toBtn = ev.target.closest("[data-review-to]");
    if (toBtn) {
      const id = Number(toBtn.dataset.reviewId);
      const to = toBtn.dataset.reviewTo;
      toBtn.disabled = true;
      try {
        const { status, data } = await api("admin/posts/review", postJSON({ id, to, note: toBtn.dataset.note || "" }));
        if (status !== 200 || !data.ok) { toast(data.error || "상태를 바꾸지 못했습니다.", "err"); toBtn.disabled = false; return; }
        toast(`${REVIEW_LABEL[to] || to}(으)로 바꿨습니다.`, "ok");
        await loadReviewQueue();
        await loadPosts();
      } catch (e) { toBtn.disabled = false; }
      return;
    }
    const saveBtn = ev.target.closest("[data-review-save]");
    if (saveBtn) {
      const row = saveBtn.closest(".review-row");
      const id = Number(saveBtn.dataset.reviewSave);
      const numbers = $$("tbody tr", row).map((tr) => {
        const inputs = $$("input", tr);
        const old = state.reviewSource && state.reviewSource[id] && state.reviewSource[id][Number(tr.dataset.idx)];
        return {
          label: inputs[0].value, display: inputs[1].value, derived: inputs[2].value,
          actual: old ? old.actual : null, consensus: old ? old.consensus : null,
          previous: old ? old.previous : null, unit: old ? old.unit : "",
          source_field: old ? old.source_field : ""
        };
      });
      saveBtn.disabled = true;
      try {
        const { status, data } = await api("admin/posts/numbers", postJSON({ id, numbers }));
        if (status !== 200 || !data.ok) { toast(data.error || "저장하지 못했습니다.", "err"); saveBtn.disabled = false; return; }
        toast("숫자 표를 저장했습니다. 수정 이력에 남았습니다.", "ok");
        await loadReviewQueue();
      } catch (e) { saveBtn.disabled = false; }
    }
  });

  /* ------------------------------------------------------------- P2 놓친 사건 · 컴플라이언스 */
  function renderMissedEvents(data) {
    const box = $("#missedEventsList");
    if (!box) return;
    const items = data.findings || [];
    $("#missedEventsStamp").textContent = items.length ? `열린 경고 ${items.length}건` : "열린 경고 없음";
    if (!items.length) {
      box.innerHTML = '<li class="badge ok">지금은 놓친 사건이 없습니다.</li>';
      return;
    }
    box.innerHTML = items.map((f) => `<li class="review-row finding-row" data-finding="${f.id}">
      <div class="finding-main">
        <div class="review-head"><span class="badge ${f.severity === "S" ? "warn" : "navy"}">${esc(f.severity)}</span>
        <b>${esc(f.title)}</b></div>
        <p class="cell-sub">${esc(f.detail || "")}</p>
        <p class="cell-sub">${esc(fmtDate(f.detected_at))}${f.source_url ? ` · <a href="${esc(f.source_url)}" target="_blank" rel="noopener">원문</a>` : ""}</p>
      </div>
      <button class="btn btn-sm finding-act" type="button" data-resolve-finding="${f.id}">확인함</button>
    </li>`).join("");
  }

  async function loadMissedEvents() {
    const box = $("#missedEventsList");
    if (!box) return;
    try {
      const { data } = await api("admin/missed-events");
      renderMissedEvents(data);
    } catch (e) { if (!(isSoft(e))) box.innerHTML = '<li class="hint">불러오지 못했습니다.</li>'; }
  }

  const missedListEl = $("#missedEventsList");
  if (missedListEl) missedListEl.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-resolve-finding]");
    if (!btn) return;
    btn.disabled = true;
    try {
      const { status, data } = await api("admin/findings/resolve", postJSON({ id: Number(btn.dataset.resolveFinding) }));
      if (status !== 200 || !data.ok) { toast(data.error || "처리하지 못했습니다.", "err"); btn.disabled = false; return; }
      toast("확인 처리했습니다.", "ok");
      loadMissedEvents();
    } catch (e) { btn.disabled = false; }
  });

  const scanMissedEl = $("#scanMissed");
  if (scanMissedEl) scanMissedEl.addEventListener("click", async () => {
    scanMissedEl.disabled = true;
    scanMissedEl.textContent = "점검 중…";
    try {
      const { data } = await api("admin/missed-events/scan", postJSON({}));
      toast(`점검 완료 · 새 경고 ${num(data.added || 0)}건 (DART ${esc(data.dart || "")})`, "ok");
      loadMissedEvents();
    } catch (e) { /* 오류 토스트는 api 가 처리 */ }
    finally { scanMissedEl.disabled = false; scanMissedEl.textContent = "지금 점검"; }
  });

  function renderCompliance(data) {
    const box = $("#complianceBody");
    if (!box) return;
    const notices = data.notices || {};
    const pages = Object.keys(notices.pages || {});
    const missing = pages.filter((p) => !(notices.pages[p] || {}).ok);
    $("#complianceStamp").textContent = `최근 점검 · 글 ${num(data.checked_posts || 0)}건`;
    box.innerHTML = `<div class="collect-stats">
      <div><span>카드 글 점검</span><b>${num(data.checked_posts || 0)}</b></div>
      <div><span>금지 표현 있는 글</span><b>${num(data.failed_posts || 0)}</b></div>
      <div><span>3종 고지 누락 화면</span><b>${missing.length ? num(missing.length) : 0}</b></div>
    </div>
    ${missing.length ? `<p class="badge warn">고지 누락: ${missing.map(esc).join(" · ")}</p>` : '<p class="badge ok">공개 화면 고지 포함</p>'}
    ${(data.failures || []).length ? `<ul>${data.failures.map((f) => `<li><b>#${f.post_id}</b> ${esc(f.title)} — ${f.findings.map((x) => esc(x.word)).join(", ")}</li>`).join("")}</ul>` : '<p class="badge ok">최근 글에서 금지 표현 0건</p>'}`;
  }

  async function loadCompliance() {
    const box = $("#complianceBody");
    if (!box) return;
    try {
      const { data } = await api("admin/compliance");
      renderCompliance(data);
    } catch (e) { if (!(isSoft(e))) box.innerHTML = '<p class="hint">불러오지 못했습니다.</p>'; }
  }

  const runComplianceEl = $("#runCompliance");
  if (runComplianceEl) runComplianceEl.addEventListener("click", async () => {
    runComplianceEl.disabled = true;
    runComplianceEl.textContent = "점검 중…";
    try {
      const { data } = await api("admin/compliance/scan", postJSON({ scope: "all" }));
      toast(`점검 완료 · 금지 표현 있는 글 ${num(data.failed || 0)}건`, "ok");
      loadCompliance();
    } catch (e) { /* noop */ }
    finally { runComplianceEl.disabled = false; runComplianceEl.textContent = "지금 점검"; }
  });

  function confirmDeletePost(post) {
    openModal({
      title: "글을 삭제할까요?",
      body: `<p><b>${esc(post.title)}</b></p>
             <p>연결된 네이버 블로그 초안도 함께 삭제됩니다. 이 작업은 되돌릴 수 없습니다. 잠시 숨기려는 것이라면 <b>숨김</b>을 사용하세요.</p>`,
      actions: `<button class="btn btn-sm" type="button" data-close="1">취소</button>
                <button class="btn btn-sm btn-danger" type="button" id="confirmDelete">삭제</button>`
    });
    $("#confirmDelete").addEventListener("click", async () => {
      $("#confirmDelete").disabled = true;
      try {
        const { status, data } = await api("admin/posts/delete", postJSON({ id: post.id }));
        closeModal();
        if (status !== 200 || !data.ok) { toast(data.error || "삭제하지 못했습니다.", "err"); return; }
        toast("글을 삭제했습니다.", "ok");
        state.posts.offset = Math.max(0, state.posts.offset - (state.posts.items.length === 1 ? state.posts.limit : 0));
        await loadPosts();
        if (state.overview) loadOverview();
      } catch (e) {
        closeModal();
        if (!(isSoft(e))) toast("삭제에 실패했습니다.", "err");
      }
    });
  }

  let postTimer = null;
  $("#postSearch").addEventListener("input", (ev) => {
    clearTimeout(postTimer);
    postTimer = setTimeout(() => {
      state.posts.q = ev.target.value.trim();
      state.posts.offset = 0;
      loadPosts();
    }, 280);
  });
  ["postCategory", "postSource", "postStatus"].forEach((id) => {
    $("#" + id).addEventListener("change", (ev) => {
      const p = state.posts;
      if (id === "postCategory") p.category = ev.target.value;
      if (id === "postSource") p.source = ev.target.value;
      if (id === "postStatus") p.status = ev.target.value;
      p.offset = 0;
      loadPosts();
    });
  });

  /* ------------------------------------------------------------- 중복 글 정리 (PR #23) */
  async function loadDuplicates() {
    const box = $("#dupGroups");
    const panel = $("#dupPanel");
    if (!box || !panel) return;
    try {
      const { data } = await api("admin/posts/duplicates");
      const groups = data.groups || [];
      if (!groups.length) {
        panel.hidden = true;
        box.innerHTML = "";
        return;
      }
      panel.hidden = false;
      $("#dupStamp").textContent = `묶음 ${num(groups.length)} · 숨길 후보 ${num(data.duplicate_count || 0)}건`;
      box.innerHTML = groups.map((g) => `
        <div class="dup-row" data-dup-key="${esc(g.key)}">
          <div class="dup-main">
            <span class="dup-title">${esc(g.title)}</span>
            <span class="dup-meta">공개 ${num(g.count)}건${g.hidden ? ` · 이미 숨김 ${num(g.hidden)}건` : ""} · 최신 #${g.keep_id} 유지</span>
          </div>
          <button class="btn btn-sm btn-danger" type="button" data-dup-hide="${g.hide_ids.join(",")}">오래된 것 ${num(g.hide_ids.length)}건 숨기기</button>
        </div>`).join("");
    } catch (e) {
      if (isSoft(e)) return;
      panel.hidden = true;
    }
  }

  if ($("#dupGroups")) {
    $("#dupGroups").addEventListener("click", async (ev) => {
      const btn = ev.target.closest("button[data-dup-hide]");
      if (!btn) return;
      const ids = String(btn.dataset.dupHide || "").split(",")
        .map((x) => Number(String(x).trim())).filter((n) => n > 0);
      if (!ids.length) return;
      const label = btn.textContent;
      btn.disabled = true;
      btn.textContent = "숨기는 중…";
      let done = 0;
      let failed = 0;
      for (const id of ids) {
        try {
          const { status, data } = await api("admin/posts/status", postJSON({ id, status: "hidden" }));
          if (status === 200 && data.ok) done += 1;
          else failed += 1;
        } catch (e) {
          if (isSoft(e)) { failed += 1; break; }
          failed += 1;
        }
      }
      btn.disabled = false;
      btn.textContent = label;
      toast(failed
        ? `${num(done)}건 숨김 · ${num(failed)}건 실패 — 아래 표에서 상태를 확인해 주세요.`
        : `오래된 글 ${num(done)}건을 숨겼습니다. 메인·공개 API에서 제외됩니다.`,
        failed ? "err" : "ok");
      await loadPosts();
      await loadDuplicates();
    });
  }

  /* ============================================================= 댓글 관리 */
  async function loadComments() {
    const c = state.comments;
    $("#commentRows").innerHTML = '<tr><td colspan="4" class="loading">댓글을 불러오는 중…</td></tr>';
    const qs = new URLSearchParams({ q: c.q, limit: String(c.limit), offset: String(c.offset) });
    let data;
    try { ({ data } = await api("admin/comments?" + qs)); }
    catch (e) {
      if (isSoft(e)) return;
      $("#commentRows").innerHTML = '<tr><td colspan="4" class="empty-state">댓글을 불러오지 못했습니다.</td></tr>';
      return;
    }
    c.total = data.total || 0;
    c.items = data.items || [];
    c.loaded = true;
    $("#commentResult").textContent = `${num(c.total)}건`;
    $("#commentStatsBadge").textContent = `전체 ${num(c.total)}건`;
    $("#navComments").textContent = num(c.total);
    const rows = $("#commentRows");
    if (!c.items.length) {
      rows.innerHTML = '<tr><td colspan="4"><div class="empty-state"><b>아직 댓글이 없습니다</b><p>속보 상세에서 댓글이 달리면 여기에 모입니다.</p></div></td></tr>';
    } else {
      rows.innerHTML = c.items.map((cm) => `
        <tr data-id="${cm.id}">
          <td>
            <span class="cell-title">${esc(cm.body)}</span>
            <span class="cell-sub">#${cm.id} · ${esc(cm.author_name || "익명")}${cm.parent_id ? " · 답글" : ""}${cm.reply_count ? ` · 답글 ${cm.reply_count}개` : ""}</span>
          </td>
          <td>
            <span class="cell-sub" style="font-size:11px;color:#5d6470">${esc(cm.post_title || "(삭제된 글)")}</span>
            <span class="cell-sub">글 #${cm.post_id}${cm.post_status === "hidden" ? " · 숨김" : ""}</span>
          </td>
          <td class="num">${esc(fmtDate(cm.created_at))}</td>
          <td style="text-align:right;white-space:nowrap">
            <a class="btn btn-sm" href="/#post-${cm.post_id}" target="_blank" rel="noopener">글 보기</a>
            <button class="btn btn-sm btn-danger" type="button" data-act="delete" data-id="${cm.id}">삭제</button>
          </td>
        </tr>`).join("");
    }
    renderPager($("#commentPager"), c, loadComments);
  }

  $("#commentRows").addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-act]");
    if (!btn) return;
    const id = Number(btn.dataset.id);
    const comment = state.comments.items.find((x) => x.id === id);
    if (comment && btn.dataset.act === "delete") confirmDeleteComment(comment);
  });

  function confirmDeleteComment(comment) {
    const extra = comment.reply_count ? ` 이 댓글에 달린 답글 ${comment.reply_count}개도 함께 지워집니다.` : "";
    openModal({
      title: "댓글을 삭제할까요?",
      body: `<p><b>${esc(comment.author_name || "익명")}</b> · 글 #${comment.post_id}</p>
             <p style="white-space:pre-wrap">${esc(comment.body)}</p>
             <p>삭제한 댓글은 되돌릴 수 없습니다.${extra}</p>`,
      actions: `<button class="btn btn-sm" type="button" data-close="1">취소</button>
                <button class="btn btn-sm btn-danger" type="button" id="confirmCommentDelete">삭제</button>`
    });
    $("#confirmCommentDelete").addEventListener("click", async () => {
      const btn = $("#confirmCommentDelete");
      btn.disabled = true;
      try {
        const { status, data } = await api(`admin/comments/${comment.id}`, { method: "DELETE" });
        closeModal();
        if (status !== 200 || !data.ok) { toast(data.error || "삭제하지 못했습니다.", "err"); return; }
        toast("댓글을 삭제했습니다.", "ok");
        state.comments.offset = Math.max(0, state.comments.offset - (state.comments.items.length === 1 ? state.comments.limit : 0));
        await loadComments();
        if (state.overview) loadOverview();
      } catch (e) {
        closeModal();
        if (!(isSoft(e))) toast("삭제에 실패했습니다.", "err");
      }
    });
  }

  let commentTimer = null;
  $("#commentSearch").addEventListener("input", (ev) => {
    clearTimeout(commentTimer);
    commentTimer = setTimeout(() => {
      state.comments.q = ev.target.value.trim();
      state.comments.offset = 0;
      loadComments();
    }, 280);
  });

  /* ============================================================= 오늘의 토론 질문 (v74) */
  const QUESTION_PRESETS_FALLBACK = [
    "이 이슈, 내 종목에는 어떤 영향일까요?",
    "오늘 이 발표에서 가장 먼저 확인해야 할 숫자는 무엇일까요?",
    "이 속보는 어디까지 이미 가격에 반영됐을까요?",
    "지금 시장 반응은 과한 편일까요, 아직 초입일까요?",
    "다음 발표 전까지 무엇을 확인해 두어야 할까요?"
  ];

  function ensureQuestionPostOption(value, title) {
    const sel = $("#questionPost");
    if (!sel || !value) return;
    const exists = Array.from(sel.options).some((o) => o.value === String(value));
    if (!exists) {
      const opt = document.createElement("option");
      opt.value = String(value);
      opt.textContent = `#${value} · ${String(title || "").slice(0, 60)}`;
      sel.appendChild(opt);
    }
  }

  function renderQuestionActive(items) {
    const box = $("#questionActive");
    if (!box) return;
    const list = items || [];
    $("#questionCurrent").textContent = list.length ? `지금 ${list.length}건 떠 있음` : "아직 없음";
    if (!list.length) {
      box.innerHTML = '<li class="question-empty">아직 띄운 질문이 없습니다. 첫 질문이 빈 댓글창을 엽니다.</li>';
      return;
    }
    box.innerHTML = list.map((q) => `
      <li data-post="${q.post_id}">
        <span class="badge gold">CLAREDEX 공식 질문</span>
        <span class="question-active-text">${esc(q.question || "")}</span>
        <span class="question-active-meta">#${q.post_id} · ${esc(String(q.title || "").slice(0, 44))}</span>
        <a class="btn btn-sm" href="/p/${q.post_id}" target="_blank" rel="noopener">글 보기</a>
        <button class="btn btn-sm btn-danger" type="button" data-question-clear="${q.post_id}">내리기</button>
      </li>`).join("");
  }

  async function loadDiscussionQuestion(selectPostId) {
    const panel = $("#questionPanel");
    if (!panel) return;
    let data;
    try { ({ data } = await api("admin/discussion-question")); }
    catch (e) { if (isSoft(e)) return; return; }
    const presets = data.presets || QUESTION_PRESETS_FALLBACK;
    const box = $("#questionPresets");
    box.innerHTML = presets.map((text) =>
      `<button class="btn btn-sm question-preset" type="button" data-preset="${esc(text)}">${esc(text)}</button>`).join("");
    renderQuestionActive(data.items || []);
    /* 공개 글 목록 — 글 고르기 한 번이면 등록 준비 끝 */
    try {
      const { data: posts } = await api("admin/posts?status=published&limit=80");
      const sel = $("#questionPost");
      const items = posts.items || [];
      const current = sel.value;
      sel.innerHTML = '<option value="">— 글 고르기 —</option>' + items.map((p) =>
        `<option value="${p.id}">#${p.id} · ${esc(String(p.title || "").slice(0, 60))}</option>`).join("");
      if (selectPostId) ensureQuestionPostOption(String(selectPostId));
      if (current && Array.from(sel.options).some((o) => o.value === current)) sel.value = current;
    } catch (e) { /* 글 목록이 없어도 질문 목록은 보여 준다 */ }
    if (selectPostId) $("#questionPost").value = String(selectPostId);
  }

  async function saveDiscussionQuestion(question, silent) {
    const sel = $("#questionPost");
    const msg = $("#questionMsg");
    const postId = Number(sel && sel.value);
    if (!postId) {
      if (!silent) { msg.textContent = "질문을 띄울 글을 먼저 골라 주세요."; toast("글을 먼저 고르세요.", "err"); }
      if (sel) sel.focus();
      return false;
    }
    if (msg) msg.textContent = "저장 중…";
    try {
      const { status, data } = await api("admin/discussion-question", postJSON({ post_id: postId, question }));
      if (status !== 200 || !data.ok) {
        if (msg) msg.textContent = data.error || "저장하지 못했습니다.";
        toast(data.error || "저장하지 못했습니다.", "err");
        return false;
      }
      if (msg) msg.textContent = data.question ? "등록했습니다 · " + data.permalink : "질문을 내렸습니다.";
      toast(data.question ? "오늘의 질문을 띄웠습니다." : "질문을 내렸습니다.", "ok");
      renderQuestionActive(data.items || []);
      return true;
    } catch (e) {
      if (!(isSoft(e)) && msg) msg.textContent = "저장에 실패했습니다.";
      if (!(isSoft(e))) toast("저장에 실패했습니다.", "err");
      return false;
    }
  }

  if ($("#questionPanel")) {
    $("#questionPresets").addEventListener("click", async (ev) => {
      const btn = ev.target.closest("[data-preset]");
      if (!btn) return;
      const text = btn.getAttribute("data-preset") || "";
      $("#questionText").value = text;
      if (!$("#questionPost").value) { toast("글을 먼저 고르면 프리셋 한 번으로 등록됩니다.", "err"); $("#questionPost").focus(); return; }
      /* 프리셋 1클릭 = 바로 등록 */
      await saveDiscussionQuestion(text);
    });
    $("#questionSave").addEventListener("click", async () => {
      const text = ($("#questionText").value || "").trim();
      if (!text) { toast("질문을 입력하거나 프리셋을 눌러 주세요.", "err"); $("#questionText").focus(); return; }
      await saveDiscussionQuestion(text);
    });
    $("#questionClear").addEventListener("click", async () => {
      if (!$("#questionPost").value) { toast("질문을 내릴 글을 골라 주세요.", "err"); $("#questionPost").focus(); return; }
      $("#questionText").value = "";
      await saveDiscussionQuestion("");
    });
    $("#questionActive").addEventListener("click", async (ev) => {
      const btn = ev.target.closest("[data-question-clear]");
      if (!btn) return;
      ensureQuestionPostOption(btn.getAttribute("data-question-clear"));
      $("#questionPost").value = btn.getAttribute("data-question-clear");
      await saveDiscussionQuestion("");
      await loadDiscussionQuestion();
    });
  }

  /* ============================================================= 수집기 · 시스템 */
  /* 수집 소스 상태 문자열 → 배지. v89: 긴 사유를 잘라 버리지 않고 읽히게 다듬는다.
     예) "none (fng_fear(극단적 공포 구간(15 이하) 유지 · 직전 지수 5 (2026-12-12T14:05:00+09:00)))"
      →  "대기 · 극단적 공포 구간(15 이하) 유지 · 직전 지수 5" */
  function cleanSourceReason(raw) {
    let s = String(raw || "").trim();
    s = s.replace(/\(\d{4}-\d{2}-\d{2}[T ][\d:+\-]+(?:\+\d{2}:?\d{2})?\)/g, "");
    s = s.replace(/\b[a-z][a-z0-9]*(?:_[a-z0-9]+)*\(/g, "");   // 규칙 id 괄호: fng_fear(
    s = s.replace(/^(none|ok|fail|skip|no-key)\s*:?\s*/i, "");
    s = s.replace(/\s+/g, " ").trim();
    /* 중첩 괄호를 편다 — 앞에 겹친 '(( '는 벗기고, 남는 닫는 괄호만 지운다. */
    s = s.replace(/^[\(\s·]+/, "");
    s = s.replace(/\s*·\s*$/, "").trim();
    let opens = (s.match(/\(/g) || []).length;
    let closes = (s.match(/\)/g) || []).length;
    while (closes > opens && /[)\s]$/.test(s)) {
      s = s.replace(/[)\s]+$/, "");
      closes -= 1;
      if (!s.endsWith(")")) break;
    }
    return s.replace(/\s*·\s*$/, "").trim();
  }

  function clipLabel(text, limit) {
    const s = String(text || "");
    return s.length > limit ? s.slice(0, limit - 1).trimEnd() + "…" : s;
  }

  function parseSourceStatus(value) {
    const v = String(value || "").trim();
    if (!v) return { kind: "muted", label: "기록 없음" };
    if (v.startsWith("ok")) {
      const m = v.match(/^(ok)\s*\((.*)\)$/s);
      const label = m ? `정상 · ${cleanSourceReason(m[2])}` : "정상";
      return { kind: "ok", label: clipLabel(label, 80), full: v };
    }
    /* P0-4: 키 미설정·403·이번 실행 0건은 '건너뜀'이 아니라 고쳐야 할 상태로 보인다. */
    if (v === "no-key" || v.startsWith("no-key")) {
      return { kind: "warn", label: "키 미설정 · ECOS_API_KEY", full: v };
    }
    if (v.startsWith("fail")) {
      return { kind: "signal", label: clipLabel(`실패 · ${cleanSourceReason(v.replace(/^fail:?\s*/, ""))}`, 90), full: v };
    }
    if (v.startsWith("none")) {
      const reason = cleanSourceReason(v);
      return { kind: "warn", label: reason ? clipLabel(`대기 · ${reason}`, 120) : "대기 · 이번 실행 신규 없음", full: v };
    }
    if (v.startsWith("skip")) {
      const reason = cleanSourceReason(v);
      return { kind: "muted", label: reason ? `건너뜀 · ${reason}` : "건너뜀", full: v };
    }
    return { kind: "muted", label: clipLabel(v, 90), full: v };
  }

  /* ------------------------------------------------ 알림 발송 운영 (PR #44) */
  async function loadAlertsOps() {
    let data;
    try { ({ data } = await api("admin/alerts-ops?hours=24")); }
    catch (e) {
      if (isSoft(e)) return;
      toast("알림 발송 운영을 불러오지 못했습니다.", "err");
      return;
    }
    renderAlertsOps(data);
  }

  function renderAlertsOps(d) {
    const statusLabels = { sent: "발송", test_mode: "테스트", failed: "실패", quiet_hours: "조용 시간 보류",
                           digest_queued: "아침 묶음 대기", digest_sent: "아침 묶음 발송", opt_out: "수신 거부", missed: "놓침" };
    const channelLabels = { sms: "문자", push: "푸시", telegram: "텔레그램" };
    const kindLabels = { breaking: "속보", market_alert: "비상벨", event_reminder: "일정 알림",
                         digest: "아침 요약", briefing: "아침 브리핑", link: "텔레그램 연결" };
    $("#alertsOpsStamp").textContent = fmtDate(d.generated_at);
    $("#alertsOpsWindow").textContent = "최근 " + (d.window_hours || 24) + "시간";
    const stats = $("#alertsOpsStats");
    if (stats) {
      const by = d.by_status || {};
      stats.innerHTML = [
        ["발송", by.sent || 0], ["실패", by.failed || 0],
        ["조용 시간 보류", by.quiet_hours || 0], ["아침 묶음 대기", d.digest_queued || 0]
      ].map(([label, value]) => `<div class="collect-stat"><span>${esc(label)}</span><b>${num(value)}</b></div>`).join("");
    }
    const queued = $("#alertsOpsQueued");
    if (queued) {
      const modes = d.members_by_mode || {};
      queued.textContent = "하루 한 번 요약 회원 " + num(modes.daily_digest || 0) + "명 · 실시간 회원 " + num(modes.instant || 0)
        + "명 · 아침 발송 시각 " + String(d.digest_hour ?? 8) + ":00 KST";
    }
    const bd = $("#alertsOpsBreakdown");
    if (bd) {
      const byChannel = d.by_channel || {};
      const byKind = d.by_kind || {};
      const parts = [];
      Object.keys(channelLabels).forEach((key) => parts.push([channelLabels[key], byChannel[key] || 0]));
      Object.keys(kindLabels).forEach((key) => parts.push([kindLabels[key], byKind[key] || 0]));
      bd.innerHTML = parts.map(([label, value]) => `<div class="collect-stat"><span>${esc(label)}</span><b>${num(value)}</b></div>`).join("");
    }
    const members = $("#alertsOpsMembers");
    if (members) {
      members.textContent = "텔레그램 연결 " + num(d.telegram_linked || 0) + "명 · 아침 브리핑 신청 "
        + num(d.briefing_subscribers || 0) + "명 · 봇 " + (d.telegram_configured ? "설정됨" : "미설정");
    }
    const tbody = $("#alertsOpsTable") && $("#alertsOpsTable").querySelector("tbody");
    if (!tbody) return;
    const rows = d.recent || [];
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="muted">최근 발송 기록이 없습니다.</td></tr>';
      return;
    }
    tbody.innerHTML = rows.map((r) => `<tr>
      <td class="num">${esc(fmtDate(r.created_at))}</td>
      <td>${esc(channelLabels[r.channel] || r.channel)}</td>
      <td>${esc(kindLabels[r.kind] || r.kind)}</td>
      <td><span class="badge ${r.status === "sent" || r.status === "digest_sent" ? "ok" : (r.status === "failed" ? "signal" : "muted")}">${esc(statusLabels[r.status] || r.status)}</span></td>
      <td class="num">${esc(r.phone || (r.user_id ? "회원 #" + r.user_id : "—"))}</td>
      <td><span class="cell-title">${esc(r.detail || "—")}</span></td>
    </tr>`).join("");
  }

  async function loadSystem() {
    let data;
    try { ({ data } = await api("admin/collector")); }
    catch (e) {
      if (isSoft(e)) return;
      toast("수집기 상태를 불러오지 못했습니다.", "err");
      return;
    }
    let security = null;
    try { security = (await api("admin/security")).data; } catch (e) { /* 선택 정보 */ }
    state.system = data;
    state.security = security;
    renderSystem(data, security);
  }

  function renderSystem(d, security) {
    const last = d.last || {};
    const job = d.job || {};
    const running = !!d.running;
    const badge = $("#collectorBadge");
    if (running) {
      badge.className = "badge signal";
      const via = job.source === "cron" ? "자동 수집" : "수집";
      const elapsed = typeof job.elapsed_s === "number" ? ` · ${Math.max(0, Math.round(job.elapsed_s))}초` : "";
      badge.innerHTML = '<span class="spinner" style="border-color:rgba(179,38,30,.3);border-top-color:#b3261e"></span> '
        + esc(`${via} 실행 중${elapsed}`);
    } else if (job.stale) {
      /* v89: 시작 시각만 남고 결과가 없는 '실행 중' — 컨테이너가 중간에 죽었을 때.
         영원히 '실행 중'으로 보이지 않게 중단으로 보여 주고, 다음 수집을 막지 않는다. */
      badge.className = "badge warn";
      badge.innerHTML = '<span class="pip"></span> 이전 실행 중단';
    } else if (last.ok === true) {
      badge.className = "badge ok";
      badge.innerHTML = '<span class="pip"></span> 정상';
    } else if (last.ok === false) {
      badge.className = "badge signal";
      badge.innerHTML = '<span class="pip"></span> 실패';
    } else {
      badge.className = "badge muted";
      badge.textContent = "실행 기록 없음";
    }
    const startedLabel = job.started_at || (d.job && d.job.started_at) || null;
    $("#collectorStamp").textContent = running
      ? `${job.source === "cron" ? "자동 수집" : "수동 수집"} 시작 ${fmtDate(startedLabel)}`
      : (last.last_run_at ? `마지막 실행 ${fmtDate(last.last_run_at)}` : "—");

    const resultLabel = running
      ? `실행 중${typeof job.elapsed_s === "number" ? ` (${Math.round(job.elapsed_s)}초)` : ""}`
      : (job.stale ? "이전 실행 중단"
        : (last.ok === true ? (last.skipped ? "건너뜀 (다른 실행 중)" : "성공")
          : (last.ok === false ? "실패" : "—")));
    $("#collectStats").innerHTML = `
      <dl class="stat-box"><dt>마지막 실행</dt><dd>${last.last_run_at ? esc(rel(last.last_run_at)) : "—"}</dd></dl>
      <dl class="stat-box"><dt>결과</dt><dd>${esc(resultLabel)}</dd></dl>
      <dl class="stat-box"><dt>신규 글 / 누적</dt><dd>${num(last.new_posts)} / ${num(last.total_posts)}</dd></dl>
      <dl class="stat-box"><dt>소요 시간</dt><dd>${durationLabel(last.duration_s)}</dd></dl>`;

    const sourceStatus = last.source_status || {};
    const keys = Object.keys(SOURCE_LABEL);
    $("#sourceGrid").innerHTML = keys.map((key) => {
      const st = parseSourceStatus(sourceStatus[key]);
      return `<div class="source-row">
        <div class="source-main"><span class="name">${esc(SOURCE_LABEL[key])}</span><span class="desc">${esc(SOURCE_DESC[key])}</span></div>
        <span class="badge ${st.kind}"${st.full ? ` title="${esc(st.full)}"` : ""}><span class="pip"></span><span class="src-label">${esc(st.label)}</span></span>
      </div>`;
    }).join("");

    renderNaverPublish(d.naver || {}, last.naver || {}, d.naver_runtime || {});

    const log = last.log || [];
    $("#collectLog").innerHTML = log.length
      ? esc(log.join("\n")).replace(/\[(fail|!|실패)[^\]]*\]/g, '<span class="err">$&</span>')
      : esc(last.last_run_at ? "이번 실행에서 출력된 로그가 없습니다." : "아직 실행 기록이 없습니다. “지금 수집 실행”을 눌러 주세요.");
    $("#logStamp").textContent = last.last_run_at ? `${fmtDate(last.last_run_at)} · ${last.trigger || "-"} · ${last.duration_s || 0}초` : "—";

    const info = [
      ["서버 시각", fmtDate(d.generated_at) + " KST"],
      ["공개 사이트", security ? security.public_base_url : "—"],
      ["최근 글 수집", d.latest_post_at ? fmtDate(d.latest_post_at) + " KST" : "—"],
      ["최근 실행 트리거", last.trigger ? (last.trigger === "admin" ? "관리자 콘솔" : String(last.trigger)) : "—"],
      ["실행 단계", "collector.py → naver_drafts.py → naver_publish.py"],
      ["관리자 세션", security ? `${Math.round((security.session_ttl || 0) / 3600)}시간 · HttpOnly` : "—"],
      ["비밀번호 저장", security && security.auth ? (security.auth.storage === "file" ? "admin_auth.json 해시" : security.auth.storage === "env" ? "환경변수 초기값" : "미설정") : "—"],
      ["API 보호", "미로그인 401"]
    ];
    $("#systemInfo").innerHTML = info.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");

    if (!running && state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
      restoreCollectButton();
    }
  }

  const NAVER_STATUS = {
    published: { kind: "ok", label: "발행 완료" },
    nothing_pending: { kind: "muted", label: "새 글 없음" },
    no_session: { kind: "warn", label: "세션 없음" },
    login_expired: { kind: "signal", label: "세션 만료" },
    playwright_missing: { kind: "warn", label: "브라우저 미설치" },
    failed: { kind: "signal", label: "발행 실패" },
    skipped: { kind: "muted", label: "건너뜀" },
    dry_run: { kind: "muted", label: "모의 실행" },
    /* v89: 크론이 랜덤 슬롯 밖에서 남기는 상태 — 원문 코드(schedule_wait)가 그대로 보였다. */
    schedule_wait: { kind: "muted", label: "발행 슬롯 대기" },
    scheduled: { kind: "muted", label: "발행 예약" },
    already_published: { kind: "ok", label: "이미 발행" },
    no_draft: { kind: "muted", label: "초안 없음" }
  };

  /* P0-4: 0초/— 로 보이던 소요 시간은 '기록 없음'과 실제 짧은 실행을 구분해 표시한다. */
  function durationLabel(value) {
    if (value == null || value === "" || isNaN(Number(value))) return "기록 없음";
    const n = Number(value);
    if (n <= 0) return "기록 없음 (0초로 저장됨)";
    return (n < 10 ? n.toFixed(1) : Math.round(n)) + "초";
  }

  function renderNaverPublish(stats, run, runtime) {
    const session = (runtime && runtime.session) || run.session || {};
    const st = NAVER_STATUS[run.status] || { kind: "muted", label: run.status || "기록 없음" };
    $("#naverStamp").textContent = run.finished_at ? `마지막 시도 ${fmtDate(run.finished_at)}` : "—";
    const blogId = (run.blog_id || stats.blog_id || "cryptobrothers");
    $("#naverStats").innerHTML = `
      <dl class="stat-box"><dt>누적 발행</dt><dd>${num(stats.published)}건</dd></dl>
      <dl class="stat-box"><dt>발행 대기 초안</dt><dd>${num(stats.pending)}건</dd></dl>
      <dl class="stat-box"><dt>마지막 상태</dt><dd><span class="badge ${st.kind}"><span class="pip"></span><span class="src-label">${esc(st.label)}</span></span></dd></dl>
      <dl class="stat-box naver-blog-box"><dt>대상 블로그</dt><dd class="blog-target"><span class="host">blog.naver.com</span><span class="blog-id">${esc(blogId)}</span></dd></dl>`;

    const lines = [];
    if (run.status) {
      lines.push(`<div class="naver-line"><b>${esc(st.label)}</b> · ${esc(run.message || "")}</div>`);
    }
    if (run.items && run.items.length) {
      lines.push(`<div class="naver-line meta">` + run.items.map((it) => {
        const url = it.url ? ` <a href="${esc(it.url)}" target="_blank" rel="noopener">발행 글 보기 ↗</a>` : "";
        return `<div>· ${esc(it.title || "#" + it.draft_id)} <span class="cell-sub">${esc(it.status)}</span>${url}</div>`;
      }).join("") + `</div>`);
    }
    const statePath = session.path || "data/naver_state.json";
    const pathSrc = session.path_source ? ` (${esc(session.path_source)})` : "";
    const sess = session.available
      ? `<div class="naver-line ok-line">세션 준비됨 · <code>${esc(statePath)}</code>${pathSrc}${session.age_days != null ? ` (${esc(session.age_days)}일 전 저장)` : ""}</div>`
      : `<div class="naver-line warn-line">네이버 로그인 세션 없음 · <code>${esc(statePath)}</code>${pathSrc} 을 올리면 이 서버에서 발행이 시작됩니다.</div>`;
    /* P0-5: 이 서버가 보는 세션 경로와, DB 에 기록된 실제 발행 흔적을 함께 보여 준다.
       경로가 다르면(다른 컨테이너·크론·NAVER_STORAGE_STATE) 여기 숫자로 드러난다. */
    const runtimeBits = [];
    if (runtime && runtime.published_24h != null) {
      runtimeBits.push(`DB 기록 발행(24시간) <b>${num(runtime.published_24h)}건</b>`);
    }
    if (runtime && runtime.last_published_at) {
      runtimeBits.push(`마지막 DB 발행 ${esc(fmtDate(runtime.last_published_at))}`);
    }
    if (session.path) runtimeBits.push(`세션 경로 <code>${esc(session.path)}</code> (${esc(session.path_source || "기본")})`);
    if (runtimeBits.length) {
      lines.push(`<div class="naver-line meta">${runtimeBits.join(" · ")}</div>`);
      if (run.status === "no_session" && Number(runtime.published_24h || 0) > 0) {
        lines.push(`<div class="naver-line warn-line">이 서버는 세션이 없다고 보는데 DB 에는 24시간 내 발행 기록이 있습니다 — <b>다른 프로세스(크론·다른 컨테이너)가 발행 중</b>일 수 있습니다. 호스트에서 <code>crontab -l</code>·<code>docker ps</code>로 확인하세요.</div>`);
      }
    }
    $("#naverSession").innerHTML = lines.join("") + sess;
  }

  function restoreCollectButton() {
    const btn = $("#runCollect");
    btn.disabled = false;
    btn.textContent = "지금 수집 실행";
  }

  function startPolling() {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollCount = 0;
    state.pollTimer = setInterval(async () => {
      state.pollCount += 1;
      try {
        const { data } = await api("admin/collector");
        if (state.view === "system") renderSystem(data, state.security || null);
        if (!data.running) {
          clearInterval(state.pollTimer);
          state.pollTimer = null;
          restoreCollectButton();
          const last = data.last || {};
          if (last.ok === true) toast(`수집 완료 · 신규 ${num(last.new_posts)}건 · 초안 ${num(last.drafts_created)}건`, "ok");
          else if (last.ok === false) toast("수집이 실패했습니다. 실행 로그를 확인해 주세요.", "err");
          if (state.view === "system") loadSystem();
          loadOverview();
        } else if (state.pollCount > 150) {
          clearInterval(state.pollTimer);
          state.pollTimer = null;
          restoreCollectButton();
          toast("수집이 예상보다 오래 걸립니다. 잠시 후 상태를 확인해 주세요.");
        }
      } catch (e) {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
        restoreCollectButton();
      }
    }, 2000);
  }

  $("#runCollect").addEventListener("click", async () => {
    const btn = $("#runCollect");
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> 시작하는 중…';
    try {
      const { status, data } = await api("admin/collect", postJSON({ trigger: "admin" }));
      if (status === 202 && data.ok) {
        toast("수집을 시작했습니다. 완료되면 알려 드릴게요.");
        btn.innerHTML = '<span class="spinner"></span> 실행 중…';
        startPolling();
        return;
      }
      toast(data.error || "수집을 시작하지 못했습니다.", "err");
    } catch (e) {
      if (!(isSoft(e))) toast("수집 요청에 실패했습니다.", "err");
    }
    restoreCollectButton();
  });

  /* ============================================================= 글 품질 · 운영 경고 */
  const QUALITY_FLAG_LABEL = {
    template_boilerplate: "템플릿 상용구",
    no_source_numbers: "원문 수치 없음",
    event_unconfirmed: "사건 미확인",
    source_unreadable: "원문 미확보",
    missing_published_at: "발표 시각 없음",
    repeated_sentence: "문장 반복"
  };
  const STATUS_LABEL = { published: "공개", hidden: "숨김", draft: "초안 보류" };

  async function loadQuality() {
    const badges = $("#qualityBadges");
    if (badges && !state.quality) badges.innerHTML = '<span class="badge muted">불러오는 중…</span>';
    let data;
    try { ({ data } = await api("admin/quality?days=7")); }
    catch (e) {
      if (isSoft(e)) return;
      if (badges) badges.innerHTML = '<span class="badge bad">품질 점검을 불러오지 못했습니다</span>';
      return;
    }
    state.quality = data;
    renderQuality(data);
  }

  function renderQuality(d) {
    const warnings = d.warnings || [];
    const tone = (s) => (s === "bad" ? "bad" : s === "warn" ? "warn" : "ok");
    const counts = d.stats || {};

    /* 접힌 요약줄: 경고가 있으면 앞 3건만 한 줄로, 없으면 '경고 없음' (PR #51) */
    const summary = $("#qualitySummary");
    if (summary) {
      const bad = warnings.filter((w) => w.severity !== "ok");
      const top = (bad.length ? bad : warnings).slice(0, 3);
      const valueOf = (w) => (w.key === "collector" ? (w.count >= 0 ? `${w.count}h` : "기록 없음") : `${num(w.count)}건`);
      summary.textContent = bad.length
        ? `⚠ ${top.map((w) => `${w.label} ${valueOf(w)}`).join(" · ")}${bad.length > 3 ? ` 외 ${bad.length - 3}건` : ""}`
        : "경고 없음";
      summary.classList.toggle("is-warn", !!bad.length);
    }

    const badges = $("#qualityBadges");
    if (badges) {
      badges.innerHTML = warnings.map((w) => {
        const value = w.key === "collector"
          ? (w.count >= 0 ? `${w.count}h` : "기록 없음")
          : num(w.count);
        return `<button class="quality-badge tone-${tone(w.severity)}" type="button"
                 data-go="${esc(w.target || "posts")}" title="${esc(w.detail)}">
          <span class="qb-dot" aria-hidden="true"></span>
          <b>${esc(w.label)}</b><span class="qb-value">${value}</span>
        </button>`;
      }).join("");
      $$(".quality-badge", badges).forEach((el) => el.addEventListener("click", () => {
        location.hash = "#" + (el.dataset.go || "posts");
      }));
    }
    const meta = $("#qualityMeta");
    if (meta) {
      meta.textContent = `최근 7일 · 공개 ${num(counts.published)} · 초안 ${num(counts.draft)} · 생성 ${fmtDate(d.generated_at)}`;
    }

    const flagged = d.flagged || [];
    const list = $("#qualityFlagged");
    if (list) {
      if (!flagged.length) {
        list.innerHTML = '<p class="empty-note">경고가 걸린 글이 없습니다. 모든 글이 원문 수치와 사건 요약을 갖췄습니다.</p>';
      } else {
        list.innerHTML = `<p class="flagged-head">손볼 글 <b>${flagged.length}</b>건</p>` + flagged.map((p) => `
          <div class="flagged-row">
            <span class="score score-${p.score >= 80 ? "ok" : p.score >= 60 ? "warn" : "bad"}">${num(p.score)}</span>
            <div class="flagged-main">
              <b>${esc(decodeEntities(p.title))}</b>
              <small>${esc(STATUS_LABEL[p.status] || p.status)} · ${esc(p.source_name || "")} · ${esc(fmtDate(p.verified_at))}</small>
              <div class="flag-tags">${(p.flags || []).map((f) => `<span>${esc(QUALITY_FLAG_LABEL[f] || f)}</span>`).join("")}</div>
            </div>
          </div>`).join("");
      }
    }

    const strip = $("#postQualityStrip");
    if (strip) {
      const bad = warnings.filter((w) => w.severity !== "ok");
      strip.hidden = !bad.length;
      strip.innerHTML = bad.length
        ? `<b>⚠ 운영 경고</b>` + bad.map((w) => {
          const value = w.key === "collector"
            ? (w.count >= 0 ? `${w.count}시간 전` : "기록 없음")
            : `${num(w.count)}건`;
          return `<span class="strip-item" title="${esc(w.detail)}">${esc(w.label)} <b>${value}</b></span>`;
        }).join("")
        : "";
    }
  }

  /* ============================================================= 문의 · Pro 리드 */
  const LEAD_KIND_LABEL = { pro_waitlist: "Pro 대기", inquiry: "1:1 문의", ebook_request: "전자책 요청" };
  const LEAD_KIND_CHIP = { pro_waitlist: "gold", inquiry: "navy", ebook_request: "signal" };
  const LEAD_STATUS_LABEL = { waiting: "대기", sent: "발송완료", replied: "답변함", done: "완료" };

  const DIAG_PNL_LABEL = {
    loss_15_plus: "-15% 이상 물림", flat: "본전·보합권", profit_15_plus: "+15% 이상 수익"
  };
  const DIAG_CONCERN_LABEL = {
    average_down: "추가 매수 여부", stop_or_trim: "손절·비중 축소", disclosure_risk: "공시·급변 리스크"
  };
  /* v91 — 가입 직전에 고른 종목·구간·고민 한 줄 (전화할 때 바로 읽는 맥락) */
  function diagLine(d) {
    if (!d || !d.ticker) return "";
    return [d.ticker, DIAG_PNL_LABEL[d.pnl_band] || "", DIAG_CONCERN_LABEL[d.concern] || ""]
      .filter(Boolean).join(" · ");
  }
  /* 회원 행은 diagnosis_ticker/pnl_band/concern 컬럼을 쓴다(리드 행의 diagnosis 객체와 모양이 다르다). */
  function diagUserLine(u) {
    if (!u || !u.diagnosis_ticker) return "";
    return [u.diagnosis_ticker, DIAG_PNL_LABEL[u.diagnosis_pnl_band] || "",
            DIAG_CONCERN_LABEL[u.diagnosis_concern] || ""].filter(Boolean).join(" · ");
  }
  function diagCell(u) {
    const line = diagUserLine(u);
    return line ? `<div class="cell-sub diag-sub" title="진단: ${esc(line)}">진단: ${esc(line)}</div>` : "";
  }
  async function loadLeads() {
    const box = $("#leadRows");
    if (!state.leads.loaded) box.innerHTML = '<tr><td colspan="8" class="loading">리드를 불러오는 중…</td></tr>';
    const L = state.leads;
    const qs = new URLSearchParams({ limit: "200" });
    if (L.kind) qs.set("kind", L.kind);
    if (L.status) qs.set("status", L.status);
    if (L.q) qs.set("q", L.q);
    let data;
    try { ({ data } = await api("admin/leads?" + qs.toString())); }
    catch (e) {
      if (isSoft(e)) return;
      box.innerHTML = '<tr><td colspan="8" class="loading" style="color:var(--signal)">리드를 불러오지 못했습니다.</td></tr>';
      return;
    }
    state.leads.loaded = true;
    state.leads.items = data.items || [];
    state.leads.counts = data.counts || {};
    renderLeads(data);
  }

  function renderLeads(d) {
    const items = d.items || [];
    const counts = d.counts || {};
    const byKind = counts.by_kind || {};
    const byStatus = counts.by_status || {};
    $("#leadTotal").textContent = `전체 ${num(counts.total || 0)}건`;
    $("#leadWaiting").textContent = `대기 ${num(byStatus.waiting || 0)}`;
    $("#navLeads").textContent = num(counts.total || 0);
    $("#leadResult").innerHTML = `전자책 요청 <b>${num(byKind.ebook_request || 0)}</b> · Pro 대기 <b>${num(byKind.pro_waitlist || 0)}</b> · 문의 <b>${num(byKind.inquiry || 0)}</b> · 표시 <b>${num(items.length)}</b>`;
    const box = $("#leadRows");
    if (!items.length) {
      box.innerHTML = '<tr><td colspan="8" class="loading">조건에 맞는 리드가 없습니다. 전자책 요청·Pro 대기 신청·1:1 문의가 들어오면 여기에 쌓입니다.</td></tr>';
      return;
    }
    box.innerHTML = items.map((l) => {
      const contact = [l.phone, l.contact].filter(Boolean).join(" · ") || "—";
      const src = [l.utm_source, l.cta_id].filter(Boolean).join(" / ") || "직접";
      return `<tr data-lead="${l.id}">
        <td class="nowrap">${esc(fmtDate(l.created_at))}<br><small class="lead-src">${esc(src)}</small></td>
        <td><span class="chip ${LEAD_KIND_CHIP[l.kind] || "navy"}">${esc(LEAD_KIND_LABEL[l.kind] || l.kind)}</span>${l.kind === "ebook_request" && l.status === "waiting" ? ' <span class="chip signal">보내기 전</span>' : ""}</td>
        <td class="nowrap"><b>${esc(contact)}</b>${l.diagnosis ? `<div class="cell-sub diag-sub">진단: ${esc(diagLine(l.diagnosis))}</div>` : ""}</td>
        <td class="lead-interest">${esc(l.interest || "—")}</td>
        <td class="cell-title">${l.source_title ? esc(decodeEntities(l.source_title)) : "—"}</td>
        <td><select class="select select-sm" data-role="status">${Object.keys(LEAD_STATUS_LABEL).map((k) => `<option value="${k}"${(l.status === k ? " selected" : "")}>${LEAD_STATUS_LABEL[k]}</option>`).join("")}</select></td>
        <td><input class="input input-sm" data-role="note" value="${esc(l.note || "")}" placeholder="운영자 메모" maxlength="500"></td>
        <td style="text-align:right"><button class="btn btn-sm" type="button" data-role="save">저장</button></td>
      </tr>`;
    }).join("");
    $$("tr[data-lead]", box).forEach((row) => {
      const btn = $("button[data-role=save]", row);
      btn.addEventListener("click", async () => {
        const id = row.dataset.lead;
        const status = $("select[data-role=status]", row).value;
        const note = $("input[data-role=note]", row).value;
        btn.disabled = true;
        try {
          const { data } = await api(`admin/leads/${id}`, patchJSON({ status, note }));
          if (data.ok) {
            toast(`리드 #${id} 저장했습니다.`);
            state.leads.counts = data.counts || state.leads.counts;
            renderLeads({ items: state.leads.items.map((x) => (String(x.id) === String(id) ? data.lead : x)),
              counts: state.leads.counts });
          } else {
            toast(data.error || "저장하지 못했습니다.", "bad");
          }
        } catch (e) {
          if (!(isSoft(e))) toast("저장하지 못했습니다.", "bad");
        } finally { btn.disabled = false; }
      });
    });
  }

  let leadTimer = null;
  function bindLeadFilters() {
    const reload = () => { state.leads.loaded = false; loadLeads(); };
    ["#leadKind", "#leadStatus"].forEach((sel) => {
      const el = $(sel);
      if (el) el.addEventListener("change", () => {
        state.leads.kind = $("#leadKind").value;
        state.leads.status = $("#leadStatus").value;
        reload();
      });
    });
    const search = $("#leadSearch");
    if (search) search.addEventListener("input", () => {
      state.leads.q = search.value.trim();
      clearTimeout(leadTimer);
      leadTimer = setTimeout(reload, 220);
    });
  }

  /* ============================================================= 문의 푸시 알림 (v77)
     대표님 PC·폰에서 한 번만 켜 두면, 새 전자책 요청·문의가 들어올 때마다 이 기기로 알림이 울린다.
     이 브라우저의 구독을 /api/admin/push/subscribe 에 저장하고, 서버는 리드가 접수되면 그 기기들로 보낸다. */
  const leadPush = { active: 0, configured: false, here: false, busy: false, note: "" };

  function pushSupported() {
    return typeof navigator !== "undefined" && "serviceWorker" in navigator
      && "PushManager" in window && "Notification" in window;
  }

  function b64ToUint8(base64String) {
    const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
    const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
    const raw = atob(base64);
    const out = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
    return out;
  }

  function renderLeadPushState() {
    const btn = $("#leadPushEnable");
    const label = $("#leadPushState");
    if (!btn || !label) return;
    if (!pushSupported()) {
      btn.hidden = true;
      label.textContent = "이 브라우저는 웹 푸시를 지원하지 않습니다. 크롬·엣지·삼성 인터넷에서 켜 주세요.";
      return;
    }
    btn.hidden = false;
    btn.disabled = leadPush.busy;
    btn.textContent = leadPush.here ? "이 기기 알림 켜짐 · 다시 확인" : "이 기기에서 문의 푸시 알림 켜기";
    if (leadPush.note) { label.textContent = leadPush.note; return; }
    if (leadPush.here) label.textContent = `이 기기로 받는 중 · 등록 기기 ${num(leadPush.active)}대`;
    else if (leadPush.active) label.textContent = `등록 기기 ${num(leadPush.active)}대 · 이 기기는 아직 꺼짐`;
    else label.textContent = "아직 켜지 않았습니다";
    if (!leadPush.configured) label.textContent += " · 서버 푸시 키 미설정";
  }

  async function refreshLeadPushState() {
    if (!pushSupported()) { renderLeadPushState(); return; }
    try {
      const reg = await navigator.serviceWorker.getRegistration("/");
      const sub = reg ? await reg.pushManager.getSubscription() : null;
      const { data } = await api("admin/push/status");
      leadPush.active = Number((data && data.active) || 0);
      leadPush.configured = !!(data && data.configured);
      leadPush.here = !!(sub && ((data && data.devices) || []).some((d) => sub.endpoint.endsWith(String(d.tail || ""))));
    } catch (e) {
      if (isSoft(e)) return;
      leadPush.here = false;
    }
    renderLeadPushState();
  }

  async function enableLeadPush() {
    if (leadPush.busy) return;
    leadPush.busy = true;
    leadPush.note = "";
    renderLeadPushState();
    try {
      if (!pushSupported()) {
        throw new Error("이 브라우저는 웹 푸시를 지원하지 않습니다. 크롬·엣지·삼성 인터넷에서 켜 주세요.");
      }
      if (Notification.permission === "denied") {
        throw new Error("브라우저에서 알림이 차단되어 있습니다. 주소창 옆 자물쇠에서 알림을 허용해 주세요.");
      }
      let permission = Notification.permission;
      if (permission !== "granted") permission = await Notification.requestPermission();
      if (permission !== "granted") throw new Error("알림 권한을 허용해야 푸시가 도착합니다.");

      const reg = await navigator.serviceWorker.register("/sw.js", { scope: "/", updateViaCache: "none" });
      const keyRes = await fetch("/api/push/public-key", { cache: "no-store" });
      const keyData = await keyRes.json().catch(() => ({}));
      if (!keyRes.ok || !keyData.ok || !keyData.public_key) {
        throw new Error(keyData.error || "서버 푸시 키를 받지 못했습니다.");
      }
      let sub = await reg.pushManager.getSubscription();
      if (!sub) {
        sub = await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: b64ToUint8(keyData.public_key)
        });
      }
      const json = sub.toJSON ? sub.toJSON() : {};
      const keys = json.keys || {};
      if (!json.endpoint || !keys.p256dh || !keys.auth) {
        throw new Error("푸시 구독 정보를 만들지 못했습니다. 잠시 후 다시 시도해 주세요.");
      }
      const { data } = await api("admin/push/subscribe", postJSON({
        endpoint: json.endpoint,
        keys: { p256dh: keys.p256dh, auth: keys.auth },
        label: "관리자 콘솔"
      }));
      if (!data.ok) throw new Error(data.error || "구독을 저장하지 못했습니다.");
      leadPush.here = true;
      leadPush.active = Number(data.active || 1);
      leadPush.configured = true;
      toast(data.message || "이 기기로 문의 알림을 받습니다.");
      /* 켠 직후 테스트 알림 1건 — "켰는데 안 울리는" 상태를 만들지 않는다. */
      try {
        const test = await api("admin/push/test", postJSON({}));
        if (test.data && test.data.message) leadPush.note = test.data.message;
      } catch (e) {
        if (!isSoft(e) && e && e.message) leadPush.note = e.message;
      }
    } catch (e) {
      if (!isSoft(e)) {
        const msg = (e && e.message) || "알림을 켜지 못했습니다.";
        toast(msg, "bad");
        leadPush.note = msg;
      }
    } finally {
      leadPush.busy = false;
      renderLeadPushState();
    }
  }

  function bindLeadPush() {
    const btn = $("#leadPushEnable");
    if (btn) btn.addEventListener("click", () => { enableLeadPush(); });
    renderLeadPushState();
  }

  /* ============================================================= 카피 · 오늘의 한 장 */
  async function loadEditorial() {
    let data;
    try { ({ data } = await api("admin/editorial")); }
    catch (e) {
      if (isSoft(e)) return;
      toast("편집기 데이터를 불러오지 못했습니다.", "bad");
      return;
    }
    state.editorial = data;
    renderEditorial(data);
  }

  function renderEditorial(d) {
    const hero = d.hero || {};
    const today = d.today || {};
    $("#heroMainInput").value = hero.main || "";
    $("#heroSubInput").value = hero.sub || "";
    $("#heroCustomMeta").textContent = hero.custom_main || hero.custom_sub ? "운영자 수정본" : "기본 문구";
    $("#todayEnabled").checked = !!today.enabled;
    $("#todayTitleInput").value = today.title || "";
    $("#todayConclusionInput").value = today.conclusion || "";
    $("#todaySourceInput").value = today.source || "";
    $("#todayVerifiedInput").value = today.verified_at || "";
    $("#todayAssetsInput").value = today.assets || "";
    $("#todayMeta").textContent = today.enabled ? "운영자 고정 카드" : "자동 선정";
    $("#editorialStamp").textContent = today.updated_at ? `저장 ${fmtDate(today.updated_at)}` : "저장된 문구";

    const preview = $("#editorialPreview");
    // 히어로 메인 카피는 줄바꿈(\n)마다 한 줄 — 첫 화면과 같은 3줄로 미리보기를 그린다(PR #69).
    const heroLines = String(hero.main || "").split(/\r?\n/).map((ln) => ln.trim()).filter(Boolean);
    const heroPreview = heroLines.length
      ? heroLines.map(esc).join("<br>")
      : '<span class="muted">기본 3줄 문구</span>';
    const cardTitle = today.enabled && today.title ? today.title : (d.suggest && d.suggest.title) || "오늘 확인된 공식 원문";
    const cardBody = today.enabled && (today.conclusion || today.assets)
      ? [today.conclusion, today.assets].filter(Boolean).join(" ")
      : (d.suggest && d.suggest.conclusion) || "원문에서 확인한 3초 결론이 들어갑니다.";
    const meta = today.enabled
      ? `오늘의 한 장 · 운영자 직접 작성${today.source ? " · 출처 " + today.source : ""}${today.verified_at ? " · " + today.verified_at + " KST" : ""}`
      : "오늘의 한 장 · 자동 선정(최신 S등급)";
    preview.innerHTML = `
      <div class="preview-hero">
        <span class="preview-eyebrow">OFFICIAL BREAKING</span>
        <h3>${heroPreview}</h3>
        <p>${esc(hero.sub || "")}</p>
        <span class="preview-cta">내 종목 S등급 푸시 받기 →</span>
      </div>
      <div class="preview-card">
        <small>${esc(meta)}</small>
        <b>${esc(cardTitle)}</b>
        <p>${esc(cardBody)}</p>
      </div>`;
  }

  function editorialPayload() {
    return {
      hero: { main: $("#heroMainInput").value.trim(), sub: $("#heroSubInput").value.trim() },
      today: {
        enabled: $("#todayEnabled").checked,
        title: $("#todayTitleInput").value.trim(),
        conclusion: $("#todayConclusionInput").value.trim(),
        source: $("#todaySourceInput").value.trim(),
        verified_at: $("#todayVerifiedInput").value.trim(),
        assets: $("#todayAssetsInput").value.trim()
      }
    };
  }

  async function saveEditorial(part) {
    const body = editorialPayload();
    if (part === "hero") { delete body.today; }
    else { delete body.hero; }
    try {
      const { data } = await api("admin/editorial", patchJSON(body));
      if (!data.ok) { toast(data.error || "저장하지 못했습니다.", "bad"); return; }
      state.editorial = data;
      renderEditorial(data);
      toast(part === "hero" ? "히어로 카피를 저장했습니다. 새로고침 없이 첫 화면에 반영됩니다."
        : "오늘의 한 장을 저장했습니다. 첫 HTML 부터 이 카드가 나갑니다.");
      if (data.warning) toast(data.warning, "warn");
    } catch (e) {
      if (!(isSoft(e))) toast("저장하지 못했습니다.", "bad");
    }
  }

  function bindEditorial() {
    const heroSave = $("#heroSave");
    if (heroSave) heroSave.addEventListener("click", () => saveEditorial("hero"));
    const todaySave = $("#todaySave");
    if (todaySave) todaySave.addEventListener("click", () => saveEditorial("today"));
    const heroReset = $("#heroReset");
    if (heroReset) heroReset.addEventListener("click", () => {
      $("#heroMainInput").value = "";
      $("#heroSubInput").value = "";
      saveEditorial("hero");
    });
    const todayReset = $("#todayReset");
    if (todayReset) todayReset.addEventListener("click", () => {
      $("#todayEnabled").checked = false;
      ["#todayTitleInput", "#todayConclusionInput", "#todaySourceInput", "#todayVerifiedInput", "#todayAssetsInput"]
        .forEach((sel) => { $(sel).value = ""; });
      saveEditorial("today");
    });
    const suggest = $("#todaySuggest");
    if (suggest) suggest.addEventListener("click", () => {
      const s = (state.editorial && state.editorial.suggest) || null;
      if (!s) { toast("최신 글을 찾지 못했습니다.", "bad"); return; }
      $("#todayTitleInput").value = s.title || "";
      $("#todayConclusionInput").value = s.conclusion || "";
      $("#todaySourceInput").value = s.source || "";
      $("#todayVerifiedInput").value = s.verified_at || "";
      $("#todayAssetsInput").value = s.assets || "";
      $("#todayEnabled").checked = true;
      renderEditorial(Object.assign({}, state.editorial, {
        today: { enabled: true, title: $("#todayTitleInput").value, conclusion: $("#todayConclusionInput").value,
          source: $("#todaySourceInput").value, verified_at: $("#todayVerifiedInput").value,
          assets: $("#todayAssetsInput").value }
      }));
      toast("최신 글에서 초안을 채웠습니다. 고쳐서 저장하세요.");
    });
    bindLeadFilters();
    bindLeadPush();
  }
  bindEditorial();

  /* ============================================================= 블로그 초안 */
  const blog = { tab: "preview" };

  async function loadDrafts() {
    const box = $("#draftItems");
    box.innerHTML = '<div class="loading">초안을 불러오는 중…</div>';
    let data;
    try { ({ data } = await api("naver-drafts")); }
    catch (e) {
      if (isSoft(e)) return;
      box.innerHTML = '<div class="loading" style="color:var(--signal)">초안을 불러오지 못했습니다.</div>';
      return;
    }
    state.drafts = data.drafts || [];
    $("#draftCountBadge").textContent = `총 ${num(state.drafts.length)}건`;
    if (!state.drafts.length) {
      box.innerHTML = '<div class="loading">아직 초안이 없습니다.<br>수집기 · 시스템에서 수집을 실행하세요.</div>';
      $("#draftTitle").textContent = "초안이 없습니다";
      return;
    }
    box.innerHTML = state.drafts.map((d, i) => `
      <button class="draft-item" type="button" data-idx="${i}" aria-current="${state.draft && state.draft.id === d.id}">
        <b>${esc(d.seo_title)}</b>
        <span>${esc(d.category)} · ${esc(fmtDate(d.created_at))}</span>
        ${(d.context_issues || []).length ? `<span class="draft-warn">⚠ ${(d.context_issues || []).length}</span>` : ""}
      </button>`).join("");
    $$(".draft-item", box).forEach((el) => {
      el.addEventListener("click", () => selectDraft(Number(el.dataset.idx)));
    });
    const keep = state.draft && state.drafts.find((d) => d.id === state.draft.id);
    selectDraft(keep ? state.drafts.indexOf(keep) : 0);
  }

  function selectDraft(idx) {
    const d = state.drafts[idx];
    if (!d) return;
    state.draft = d;
    $$(".draft-item").forEach((el) => el.setAttribute("aria-current", String(Number(el.dataset.idx) === idx)));
    $("#draftTitle").textContent = d.seo_title;
    $("#draftSourceMeta").innerHTML = `<span>${esc(d.source_name)} · ${esc(d.source_grade)}</span><span>확인 ${esc(fmtDate(d.verified_at))} KST</span>`;
    $("#draftKeywords").innerHTML = (d.keywords || []).map((k) => `<span>#${esc(k)}</span>`).join("");
    renderDraftIssues(d);
    $("#previewPane").innerHTML = d.body_html_preview || d.body_html || "";
    $("#htmlPane").textContent = d.body_html || "";
    $("#textPane").textContent = d.body_text || "";
    const link = $("#imageOpen");
    link.href = d.image_url || "#";
    link.style.display = d.image_url ? "" : "none";
    setDraftTab(blog.tab);
  }

  function renderDraftIssues(d) {
    const box = $("#draftIssues");
    if (!box) return;
    const issues = d.context_issues || [];
    if (!issues.length) {
      box.hidden = true;
      box.innerHTML = "";
      return;
    }
    box.hidden = false;
    box.innerHTML = `<b>붙여넣기 전 확인 ${issues.length}건</b>` + issues.map((i) => `
      <span class="issue ${i.severity === "bad" ? "bad" : "warn"}">${esc(i.label)}${i.count ? " " + i.count + "건" : ""}${i.detail ? " · " + esc(i.detail) : ""}</span>`).join("")
      + (issues.some((i) => i.samples) ? `<ul>${issues.filter((i) => i.samples).flatMap((i) => i.samples).map((s) => `<li>${esc(s)}…</li>`).join("")}</ul>` : "");
  }

  function setDraftTab(next) {
    blog.tab = next;
    $$(".tab").forEach((t) => t.setAttribute("aria-selected", String(t.dataset.tab === next)));
    $("#previewPane").hidden = next !== "preview";
    $("#htmlPane").hidden = next !== "html";
    $("#textPane").hidden = next !== "text";
  }
  $$(".tab").forEach((t) => t.addEventListener("click", () => setDraftTab(t.dataset.tab)));

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (e) {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    }
  }

  async function copyRich(html, text) {
    try {
      if (window.ClipboardItem && navigator.clipboard.write) {
        await navigator.clipboard.write([new ClipboardItem({
          "text/html": new Blob([html], { type: "text/html" }),
          "text/plain": new Blob([text], { type: "text/plain" })
        })]);
        return true;
      }
    } catch (e) { /* fall through */ }
    const holder = document.createElement("div");
    holder.innerHTML = html;
    holder.style.position = "fixed";
    holder.style.left = "-9999px";
    document.body.appendChild(holder);
    const range = document.createRange();
    range.selectNodeContents(holder);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    const ok = document.execCommand("copy");
    sel.removeAllRanges();
    holder.remove();
    return ok;
  }

  $$("[data-copy]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const d = state.draft;
      if (!d) { toast("먼저 초안을 선택해 주세요."); return; }
      const kind = btn.dataset.copy;
      let ok = false;
      if (kind === "title") ok = await copyText(d.seo_title);
      else if (kind === "rich") ok = await copyRich(d.body_html, d.body_text);
      else if (kind === "html") ok = await copyText(d.body_html);
      else if (kind === "tags") ok = await copyText((d.keywords || []).map((k) => "#" + k).join(" "));
      else if (kind === "image") ok = await copyText(d.image_url || "");
      if (ok) {
        btn.classList.add("copied");
        const old = btn.textContent;
        btn.textContent = "복사됨 ✓";
        setTimeout(() => { btn.classList.remove("copied"); btn.textContent = old; }, 1400);
      } else {
        toast("복사에 실패했습니다. HTML 탭에서 직접 선택해 주세요.", "err");
      }
    });
  });

  /* ============================================================= 보안 */
  async function loadSecurity() {
    let data;
    try { ({ data } = await api("admin/security")); }
    catch (e) {
      if (isSoft(e)) return;
      toast("보안 정보를 불러오지 못했습니다.", "err");
      return;
    }
    renderSecurity(data);
    // 발급만 하고 확인 전인 키가 있으면 화면을 다시 열었을 때도 같은 키를 보여 준다(재발급 아님).
    if (data.two_factor && data.two_factor.pending) await totpSetup(false, true);
  }

  function renderSecurity(data) {
    const auth = data.auth || {};
    const storage = auth.storage === "file" ? "해시 파일 (data/admin_auth.json)"
      : auth.storage === "env" ? "환경변수 초기값 (.env)"
      : "미설정 ⚠";
    const rows = [
      ["비밀번호", storage],
      ["마지막 변경", auth.updated_at ? fmtDate(auth.updated_at) : "변경 기록 없음"],
      ["해시 방식", `${auth.algorithm || "pbkdf2_sha256"} · ${num(auth.iterations)}회`],
      ["세션", `${ttlLabel(data.session_ttl || 2592000)} · sliding renewal · HttpOnly · SameSite=Lax`],
      ["활성 세션", `${num(data.session_count)}개`],
      ["로그인 잠금", `${data.policy.login_max_fails}회 실패 / ${Math.round(data.policy.login_window / 60)}분`],
      ["2단계 인증", data.two_factor && data.two_factor.enabled ? "켜짐 · 인증 앱 6자리" : "꺼짐"],
      ["API 보호", data.policy.api_auth],
      ["검색 노출", "noindex, nofollow"],
      ["서버 시각", fmtDate(data.server_time) + " KST"]
    ];
    $("#securityInfo").innerHTML = rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")
    renderSessions(data);;
    renderTwoFactor(data.two_factor || {});
    $("#securityStamp").textContent = auth.updated_at ? `변경 ${rel(auth.updated_at)}` : "초기 비밀번호 사용 중";
    const badge = $("#securityBadge");
    badge.className = "badge " + (auth.storage === "default" || auth.storage === "unset" ? "warn" : "ok");
    badge.innerHTML = `<span class="pip"></span>${auth.storage === "default" || auth.storage === "unset" ? "비밀번호 미설정" : "보호됨"}`;

    const list = $("#auditList");
    if (!data.audit || !data.audit.length) {
      list.innerHTML = '<div class="empty-note">아직 감사 로그가 없습니다.</div>';
    } else {
      list.innerHTML = data.audit.map((a) => `
        <div class="audit-row">
          <span class="when">${esc(fmtDate(a.at))}</span>
          <span class="what">${esc(AUDIT_LABEL[a.action] || a.action)}</span>
          <span class="detail">${esc(a.detail || "")}${a.ip ? ` <span style="color:#aeb4bc">· ${esc(a.ip)}</span>` : ""}</span>
        </div>`).join("");
    }
  }

  /* v76 — 메타 광고 픽셀 ID: 저장하면 공개 페이지에 바로 들어간다(서버 캐시 없음). */
  async function loadAds() {
    let data;
    try { ({ data } = await api("admin/settings")); }
    catch (e) {
      if (isSoft(e)) return;
      return;
    }
    state.ads = (data && data.ads) || null;
    renderAds();
  }

  function renderAds() {
    const ads = state.ads || {};
    const on = !!ads.meta_pixel_enabled;
    const badge = $("#pixelBadge");
    if (badge) {
      badge.className = "badge " + (on ? "ok" : "muted");
      badge.innerHTML = `<span class="pip"></span>${on ? "켜짐" : "꺼짐"}`;
    }
    const input = $("#pixelId");
    if (input && document.activeElement !== input) input.value = ads.meta_pixel_id || "";
    const stateEl = $("#pixelState");
    if (stateEl) {
      if (!ads.meta_pixel_enabled) {
        stateEl.textContent = ads.meta_pixel_source === "env"
          ? "지금은 .env META_PIXEL_ID 값으로 동작 중입니다. 여기에 저장하면 이 값이 우선합니다."
          : "아직 픽셀이 꺼져 있습니다 — 공개 페이지에 외부 스크립트가 들어가지 않습니다.";
      } else {
        const from = ads.meta_pixel_source === "env" ? ".env META_PIXEL_ID" : "어드민 저장값";
        stateEl.textContent = `동작 중 · ${from} · ${(ads.pages || []).join(" · ")} 에 PageView 전송`;
      }
    }
  }

  async function saveAds(value) {
    const err = $("#pixelErr");
    const btn = $("#pixelSave");
    if (err) err.textContent = "";
    if (btn) { btn.disabled = true; btn.textContent = "저장 중…"; }
    try {
      const { data } = await api("admin/settings", postJSON({ meta_pixel_id: value }));
      state.ads = (data && data.ads) || null;
      renderAds();
      toast(data.message || "저장했습니다.", "ok");
    } catch (e) {
      if (isSoft(e)) return;
      const d = e.data || {};
      if (err) err.textContent = d.error || e.message || "저장하지 못했습니다.";
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "광고 픽셀 저장"; }
    }
  }

  const pixelSaveEl = $("#pixelSave");
  if (pixelSaveEl) pixelSaveEl.addEventListener("click", () => saveAds(String(($("#pixelId") || {}).value || "").trim()));
  const pixelClearEl = $("#pixelClear");
  if (pixelClearEl) pixelClearEl.addEventListener("click", () => {
    const input = $("#pixelId");
    if (input) input.value = "";
    saveAds("");
  });
  const pixelIdEl = $("#pixelId");
  if (pixelIdEl) pixelIdEl.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); saveAds(String(pixelIdEl.value || "").trim()); }
  });

  /* v78 — 신규 가입 알림(@kylesungplan_bot): 토큰·채팅 ID 저장 · 채팅 ID 자동 찾기 · 테스트 발송 */
  async function loadTelegram() {
    let data;
    try { ({ data } = await api("admin/telegram")); }
    catch (e) {
      if (isSoft(e)) return;
      return;
    }
    state.telegram = (data && data.telegram) || null;
    renderTelegram();
  }

  function renderTelegram() {
    const tg = state.telegram || {};
    const on = !!tg.configured;
    const badge = $("#tgBadge");
    if (badge) {
      badge.className = "badge " + (on ? "ok" : "muted");
      badge.innerHTML = `<span class="pip"></span>${on ? "연결됨" : "꺼짐"}`;
    }
    const tokenEl = $("#tgToken");
    if (tokenEl && document.activeElement !== tokenEl) {
      tokenEl.value = "";
      tokenEl.placeholder = tg.bot_token_set
        ? `${tg.bot_token_masked} (저장됨 · 바꿀 때만 새로 입력)`
        : "봇 토큰 (123456789:AA…)";
    }
    const chatEl = $("#tgChat");
    if (chatEl && document.activeElement !== chatEl) chatEl.value = tg.chat_id || "";
    const stateEl = $("#tgState");
    if (stateEl) {
      const from = tg.source === "settings" ? "어드민 저장값"
        : tg.source === "env" ? `.env (${(tg.keys || []).join(" · ")})`
        : "설정 없음";
      stateEl.textContent = on
        ? `동작 중 · ${from} · ${tg.bot_username || "봇"} → ${tg.chat_id}`
        : "아직 연결되지 않았습니다 — 봇 토큰과 채팅 ID를 넣고 저장하세요.";
    }
  }

  async function saveTelegram() {
    const err = $("#tgErr");
    const btn = $("#tgSave");
    if (err) err.textContent = "";
    if (btn) { btn.disabled = true; btn.textContent = "저장 중…"; }
    try {
      const { data } = await api("admin/telegram", postJSON({
        bot_token: String(($("#tgToken") || {}).value || "").trim(),
        chat_id: String(($("#tgChat") || {}).value || "").trim(),
      }));
      if (!data || data.ok === false) throw new Error((data && data.error) || "저장하지 못했습니다.");
      state.telegram = (data && data.telegram) || null;
      renderTelegram();
      toast(data.message || "저장했습니다.", "ok");
    } catch (e) {
      if (err) err.textContent = isSoft(e)
        ? "서버에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요."
        : (e.message || "저장하지 못했습니다.");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "봇 연결 저장"; }
    }
  }

  async function testTelegram() {
    const err = $("#tgErr");
    const btn = $("#tgTest");
    if (err) err.textContent = "";
    if (btn) { btn.disabled = true; btn.textContent = "보내는 중…"; }
    try {
      const { data } = await api("admin/telegram/test", postJSON({}));
      if (!data || data.ok === false) throw new Error((data && data.error) || "테스트 알림을 보내지 못했습니다.");
      toast(data.message || "테스트 알림을 보냈습니다.", "ok");
    } catch (e) {
      /* 보내지 못한 사유(잘못된 토큰·chat id·차단)는 반드시 화면에 남긴다. */
      if (err) err.textContent = isSoft(e)
        ? "서버에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요."
        : (e.message || "테스트 알림을 보내지 못했습니다.");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "테스트 알림 보내기"; }
    }
  }

  async function discoverTelegram() {
    const err = $("#tgErr");
    const btn = $("#tgDiscover");
    if (err) err.textContent = "";
    if (btn) { btn.disabled = true; btn.textContent = "찾는 중…"; }
    try {
      const { data } = await api("admin/telegram/discover", postJSON({
        bot_token: String(($("#tgToken") || {}).value || "").trim(),
      }));
      if (!data || data.ok === false) throw new Error((data && data.error) || "채팅 ID를 찾지 못했습니다.");
      const chats = (data && data.chats) || [];
      if (chats.length) {
        const chatEl = $("#tgChat");
        if (chatEl) chatEl.value = chats[0].id;
        const label = chats[0].title || chats[0].username || chats[0].id;
        toast(`채팅 ID를 찾았습니다 · ${label} (${chats[0].id})`, "ok");
      } else if (err) {
        err.textContent = data.message || "채팅 ID를 찾지 못했습니다.";
      }
    } catch (e) {
      if (err) err.textContent = isSoft(e)
        ? "서버에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요."
        : (e.message || "채팅 ID를 찾지 못했습니다.");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "내 채팅 ID 가져오기"; }
    }
  }

  async function clearTelegram() {
    const err = $("#tgErr");
    if (err) err.textContent = "";
    try {
      const { data } = await api("admin/telegram", postJSON({ clear: true }));
      if (!data || data.ok === false) throw new Error((data && data.error) || "해제하지 못했습니다.");
      state.telegram = (data && data.telegram) || null;
      renderTelegram();
      toast(data.message || "연결을 해제했습니다.", "ok");
    } catch (e) {
      if (err) err.textContent = isSoft(e)
        ? "서버에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요."
        : (e.message || "해제하지 못했습니다.");
    }
  }

  const tgSaveEl = $("#tgSave");
  if (tgSaveEl) tgSaveEl.addEventListener("click", saveTelegram);
  const tgTestEl = $("#tgTest");
  if (tgTestEl) tgTestEl.addEventListener("click", testTelegram);
  const tgDiscoverEl = $("#tgDiscover");
  if (tgDiscoverEl) tgDiscoverEl.addEventListener("click", discoverTelegram);
  const tgClearEl = $("#tgClear");
  if (tgClearEl) tgClearEl.addEventListener("click", clearTelegram);
  const tgChatEl = $("#tgChat");
  if (tgChatEl) tgChatEl.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); saveTelegram(); }
  });

  /* P0-6: 활성 세션 목록 + 즉시 취소 */
  function renderSessions(data) {
    const tbody = $("#sessionTable") && $("#sessionTable").querySelector("tbody");
    if (!tbody) return;
    const sessions = data.sessions || [];
    $("#sessionStamp").textContent = `${sessions.length}개 · ${fmtDate(data.server_time)}`;
    if (!sessions.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-note">활성 세션이 없습니다.</td></tr>';
      return;
    }
    tbody.innerHTML = sessions.map((s) => `
      <tr>
        <td class="mono">${esc(s.ip || "—")}${s.current ? ' <span class="badge ok"><span class="pip"></span>현재</span>' : ""}</td>
        <td class="cell-sub" title="${esc(s.device || "")}">${esc(String(s.device || "—").slice(0, 46))}</td>
        <td>${esc(fmtDate(s.created_at))}</td>
        <td>${esc(fmtDate(s.last_seen))}</td>
        <td>${esc(fmtDate(s.expires_at))}</td>
        <td>${s.current ? '<span class="cell-sub">현재 세션</span>'
          : `<button class="btn btn-sm" type="button" data-revoke="${esc(s.id)}">취소</button>`}</td>
      </tr>`).join("");
    tbody.querySelectorAll("[data-revoke]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          const { status, data: res } = await api("admin/sessions/revoke", postJSON({ id: btn.dataset.revoke }));
          toast(status === 200 && res.revoked ? "세션을 취소했습니다." : "이미 끝난 세션입니다.", "ok");
          await loadSecurity();
        } catch (e) {
          btn.disabled = false;
          if (!(isSoft(e))) toast("세션을 취소하지 못했습니다.", "err");
        }
      });
    });
  }

  /* 2단계 인증(RFC 6238 TOTP) — 발급 → 6자리 확인 → 활성화/끄기 */
  function renderTwoFactor(tf) {
    const badge = $("#totpBadge");
    const off = $("#totpOffBox"), setup = $("#totpSetupBox"), on = $("#totpOnBox");
    if (!badge || !off || !setup || !on) return;
    const enabled = !!(tf && tf.enabled);
    const pending = !enabled && !!(tf && tf.pending);
    badge.className = "badge " + (enabled ? "ok" : pending ? "warn" : "muted");
    badge.innerHTML = `<span class="pip"></span>${enabled ? "켜짐" : pending ? "발급됨 · 확인 대기" : "꺼짐"}`;
    off.hidden = enabled || pending;
    setup.hidden = !pending;
    on.hidden = !enabled;
    if (pending) {
      $("#totpErr").textContent = "";
    }
    if (enabled) {
      $("#totpOnState").textContent = `${tf.algorithm || "SHA1"} · ${tf.digits || 6}자리 · ${tf.period || 30}초`;
      $("#totpActivatedAt").textContent = tf.activated_at ? fmtDate(tf.activated_at) : "—";
      $("#totpLastUsed").textContent = tf.last_used_at ? rel(tf.last_used_at) : "—";
    }
  }

  function showTotpSetup(data) {
    $("#totpKey").textContent = data.manual_key || data.secret || "—";
    const link = $("#totpUri");
    link.href = data.otpauth_uri || "#";
    link.hidden = !data.otpauth_uri;
    $("#totpOffBox").hidden = true;
    $("#totpOnBox").hidden = true;
    $("#totpSetupBox").hidden = false;
    $("#totpBadge").className = "badge warn";
    $("#totpBadge").innerHTML = '<span class="pip"></span>발급됨 · 확인 대기';
    $("#totpErr").textContent = "";
    $("#totpCode").value = "";
    $("#totpCode").focus();
  }

  async function totpSetup(restart, quiet) {
    const btn = restart ? $("#totpRestartBtn") : $("#totpStartBtn");
    if (btn) btn.disabled = true;
    try {
      const { status, data } = await api("admin/totp/setup", postJSON(restart ? { restart: true } : {}));
      if (status !== 200) { toast(data.error || "2FA 설정을 시작하지 못했습니다.", "err"); return; }
      state.totpSecret = data.secret;
      showTotpSetup(data);
      if (!quiet) {
        toast(restart ? "새 키를 발급했습니다. 앱에 다시 등록해 주세요." : "키를 발급했습니다. 인증 앱에 등록해 주세요.", "ok");
      }
    } catch (e) {
      if (!(isSoft(e))) toast("2FA 설정을 시작하지 못했습니다.", "err");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  $("#totpStartBtn") && $("#totpStartBtn").addEventListener("click", () => totpSetup(false));
  $("#totpRestartBtn") && $("#totpRestartBtn").addEventListener("click", () => totpSetup(true));

  $("#totpCopyKey") && $("#totpCopyKey").addEventListener("click", async () => {
    const key = $("#totpKey").textContent.trim();
    if (!key || key === "—") { toast("먼저 키를 발급해 주세요.", "err"); return; }
    try {
      await navigator.clipboard.writeText(key);
      toast("키를 복사했습니다.", "ok");
    } catch (e) {
      toast("복사하지 못했습니다. 키를 직접 선택해 주세요.", "err");
    }
  });

  $("#totpActivateBtn") && $("#totpActivateBtn").addEventListener("click", async () => {
    const code = ($("#totpCode").value || "").replace(/\D/g, "");
    const err = $("#totpErr");
    err.textContent = "";
    if (code.length !== 6) { err.textContent = "인증 앱의 6자리 코드를 입력해 주세요."; return; }
    const btn = $("#totpActivateBtn");
    btn.disabled = true;
    try {
      const { status, data } = await api("admin/totp/activate", postJSON({ code }));
      if (status !== 200) { err.textContent = data.error || "코드가 맞지 않습니다."; return; }
      $("#totpCode").value = "";
      toast("2단계 인증을 켰습니다. 다음 로그인부터 6자리 코드가 필요합니다.", "ok");
      await loadSecurity();
    } catch (e) {
      if (!(isSoft(e))) err.textContent = "활성화하지 못했습니다.";
    } finally {
      btn.disabled = false;
    }
  });

  $("#totpCancelBtn") && $("#totpCancelBtn").addEventListener("click", async () => {
    try {
      await api("admin/totp/cancel", postJSON({}));
      toast("2FA 설정을 취소했습니다. (꺼진 상태 그대로)", "ok");
      await loadSecurity();
    } catch (e) {
      if (!(isSoft(e))) toast("취소하지 못했습니다.", "err");
    }
  });

  $("#totpDisableBtn") && $("#totpDisableBtn").addEventListener("click", async () => {
    const err = $("#totpDisableErr");
    err.textContent = "";
    const password = $("#totpDisablePw").value;
    const code = ($("#totpDisableCode").value || "").replace(/\D/g, "");
    if (!password) { err.textContent = "현재 비밀번호를 입력해 주세요."; return; }
    if (code.length !== 6) { err.textContent = "인증 앱의 현재 6자리 코드를 입력해 주세요."; return; }
    const btn = $("#totpDisableBtn");
    btn.disabled = true;
    try {
      const { status, data } = await api("admin/totp/disable", postJSON({ password, code }));
      if (status !== 200) { err.textContent = data.error || "2FA 를 끄지 못했습니다."; return; }
      $("#totpDisablePw").value = "";
      $("#totpDisableCode").value = "";
      toast("2단계 인증을 껐습니다.", "ok");
      await loadSecurity();
    } catch (e) {
      if (!(isSoft(e))) err.textContent = "2FA 를 끄지 못했습니다.";
    } finally {
      btn.disabled = false;
    }
  });

  $("#pwForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const cur = $("#curPw").value;
    const next = $("#newPw").value;
    const confirm = $("#confirmPw").value;
    const err = $("#pwErr");
    err.textContent = "";
    if (!cur || !next || !confirm) { err.textContent = "모든 항목을 입력해 주세요."; return; }
    if (next.length < 10) { err.textContent = "새 비밀번호는 10자 이상이어야 합니다."; return; }
    if (next !== confirm) { err.textContent = "새 비밀번호와 확인이 일치하지 않습니다."; return; }
    if (next === cur) { err.textContent = "현재 비밀번호와 다른 비밀번호를 입력해 주세요."; return; }

    const btn = $("#pwSubmit");
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> 변경 중…';
    try {
      const { status, data } = await api("admin/change-password", postJSON({
        current_password: cur, new_password: next, confirm_password: confirm
      }));
      if (status === 200 && data.ok) {
        toast("비밀번호를 변경했습니다. 서버를 재시작해도 유지됩니다.", "ok");
        $("#pwForm").reset();
        updateStrength("");
        await loadSecurity();
        return;
      }
      err.textContent = data.error || "비밀번호를 변경하지 못했습니다.";
    } catch (e) {
      if (!(isSoft(e))) err.textContent = "변경 요청에 실패했습니다. 잠시 후 다시 시도해 주세요.";
    } finally {
      btn.disabled = false;
      btn.textContent = "비밀번호 변경";
    }
  });

  function updateStrength(value) {
    const bar = $("#pwStrengthBar");
    const label = $("#pwStrengthLabel");
    if (!value) {
      bar.style.width = "0%";
      label.textContent = "영문·숫자·기호를 섞으면 더 안전합니다.";
      return;
    }
    let score = 0;
    if (value.length >= 10) score++;
    if (value.length >= 14) score++;
    if (/[a-z]/.test(value) && /[A-Z]/.test(value)) score++;
    if (/[0-9]/.test(value)) score++;
    if (/[^A-Za-z0-9]/.test(value)) score++;
    const table = [
      { w: 20, c: "#b3261e", t: "너무 짧습니다" },
      { w: 40, c: "#b5731a", t: "조금 약합니다" },
      { w: 60, c: "#b5731a", t: "보통입니다" },
      { w: 80, c: "#15724f", t: "안전합니다" },
      { w: 100, c: "#15724f", t: "매우 안전합니다" }
    ];
    const step = table[Math.max(0, Math.min(4, score - 1))];
    bar.style.width = step.w + "%";
    bar.style.background = step.c;
    label.textContent = step.t + ` · ${value.length}자`;
  }
  $("#newPw").addEventListener("input", (ev) => updateStrength(ev.target.value));

  $$(".pw-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = $("#" + btn.dataset.target);
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.textContent = show ? "숨김" : "보기";
    });
  });

  /* ============================================================= 모달 */
  const modal = $("#modal");
  function openModal({ title, body, actions }) {
    $("#modalTitle").textContent = title;
    $("#modalBody").innerHTML = body || "";
    $("#modalActions").innerHTML = actions || '<button class="btn btn-sm btn-primary" type="button" data-close="1">닫기</button>';
    modal.hidden = false;
    modal.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeModal));
  }
  function closeModal() { modal.hidden = true; }
  $("#modalClose").addEventListener("click", closeModal);
  modal.addEventListener("click", (ev) => { if (ev.target === modal) closeModal(); });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && !modal.hidden) closeModal();
  });

  /* ============================================================= 시작 */
  function ttlLabel(seconds) {
    const sec = Number(seconds) || 0;
    if (sec >= 86400) return `${Math.round(sec / 86400)}일`;
    return `${Math.round(sec / 3600)}시간`;
  }

  async function enterApp() {
    appView.hidden = false;
    try {
      const { data } = await api("admin/session");
      const sourceLabel = data.password_source === "file" ? "해시 파일" : data.password_source === "env" ? "환경변수 초기값" : "미설정";
      $("#sideAuth").textContent = `비밀번호 ${sourceLabel} · 세션 ${ttlLabel(data.expires_in || 2592000)} (30일 sliding)`;
    } catch (e) { /* 세션 표시는 부가 정보 */ }

    const name = location.hash.replace(/^#/, "");
    if (!VIEW_META[name]) {
      if (location.hash) history.replaceState(null, "", "#overview");
      go("overview");
    } else {
      go(name);
      if (name !== "overview") loadOverview();
    }
  }

  const retryBtn = $("#connRetry");
  let retryRequested = false;
  if (retryBtn) retryBtn.addEventListener("click", () => { retryRequested = true; });

  (async function init() {
    /* 재배포·컨테이너 재기동(502/503)·네트워크 끊김으로는 로그인 화면에 가지 않는다.
       서버가 다시 뜨면 같은 쿠키(30일)로 그대로 들어간다. 게이트로 보내는 건 401 뿐. */
    let attempt = 0;
    for (;;) {
      try {
        const { data } = await api("admin/session");
        if (data.authenticated) { await enterApp(); return; }
        gotoGate();
        return;
      } catch (e) {
        if (e instanceof TransientError) {
          attempt += 1;
          connBanner(true, attempt > 1
            ? `서버에 다시 연결하는 중입니다 (${attempt}번째 시도). 로그인은 유지됩니다.`
            : "서버에 다시 연결하는 중입니다. 로그인은 유지됩니다.");
          await sleep(retryRequested ? 200 : Math.min(1500 * attempt, 5000));
          retryRequested = false;
          continue;
        }
        /* 401(진짜 만료) · 정적 프리뷰 → 게이트 */
        gotoGate();
        return;
      }
    }
  })();
})();
