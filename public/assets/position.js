/* ClareDEX — 내 포지션 시장관점 진단 (5회차).
 *
 * 차트 캡처 → 서버에서 값 추출(이미지는 즉시 파기) → 사용자 확인 폼 → 무료 결과.
 * 핵심포인트 본문은 서버가 로그인 세션에만 내려준다. 이 파일은 잠금 상태에서 더미 문구만
 * 흐리게 보여 주고, 가입/로그인으로 돌아오면(?diag=토큰) 서버에서 받아 블러를 걷는다.
 */
(function () {
  "use strict";

  var MAX_BYTES = 8 * 1024 * 1024;
  var HEADLINES = {
    pos_head_a: "방금 그 급락, 내 포지션은 지금 어디에 서 있을까?",
    pos_head_b: "차트 캡처 한 장이면, 지금 시장이 내 포지션에 어떤 상황인지 보여드려요",
    pos_head_c: "방금 -7%, 당신 포지션 청산가까지 몇 %인지 아세요?"
  };
  var HEADLINE_KEY = "claredex_pos_headline";
  var HEADLINE_SEEN = "claredex_pos_headline_seen";
  var state = { variant: "", token: "", result: null, prefill: {}, consented: false, pendingFile: null };

  function $(sel) { return document.querySelector(sel); }
  function track(name, title) {
    try {
      var T = window.ClareDEXTrack;
      if (!T) return;
      if (T.positionEvent) T.positionEvent(name, title || "");
      else if (T.stage) T.stage(name, { title: title || "" });
    } catch (e) { /* noop */ }
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function num(n, digits) {
    if (n == null || n === "" || isNaN(Number(n))) return "—";
    var v = Number(n);
    return v.toLocaleString("ko-KR", { maximumFractionDigits: digits == null ? 2 : digits });
  }
  function signed(n, digits) {
    if (n == null || n === "" || isNaN(Number(n))) return "—";
    var v = Number(n);
    return (v > 0 ? "+" : "") + v.toLocaleString("ko-KR", { maximumFractionDigits: digits == null ? 2 : digits });
  }
  function kst(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    try {
      return new Intl.DateTimeFormat("ko-KR", {
        timeZone: "Asia/Seoul", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false
      }).format(d) + " KST";
    } catch (e) { return String(iso); }
  }

  /* 헤드라인 A/B — 이 기기에서 한 번 고른 뒤 유지하고, 노출을 헤드라인 키로 남긴다. */
  function pickVariant() {
    var saved = "";
    try { saved = localStorage.getItem(HEADLINE_KEY) || ""; } catch (e) { saved = ""; }
    if (!HEADLINES[saved]) {
      var keys = Object.keys(HEADLINES);
      saved = keys[Math.floor(Math.random() * keys.length)];
      try { localStorage.setItem(HEADLINE_KEY, saved); } catch (e) { /* 저장소 차단 */ }
    }
    state.variant = saved;
    var title = $("#posTitle");
    if (title) {
      title.textContent = HEADLINES[saved];
      title.setAttribute("data-pos-variant", saved);
    }
    var seen = "";
    try { seen = sessionStorage.getItem(HEADLINE_SEEN) || ""; } catch (e) { seen = ""; }
    if (seen !== saved) {
      track("position_headline_view", saved);
      try { sessionStorage.setItem(HEADLINE_SEEN, saved); } catch (e) { /* noop */ }
    }
  }

  function showCount() {
    var holder = $("#posCount");
    if (!holder) return;
    var span = holder.querySelector("[data-position-count]");
    if (!span) { holder.hidden = true; return; }
    holder.hidden = false;
  }

  function msg(text, bad) {
    var box = $("#posMsg");
    if (!box) return;
    box.textContent = text || "";
    box.classList.toggle("is-error", !!bad);
  }

  function busy(on, text) {
    var upload = $("#posStepUpload");
    var form = $("#posForm");
    var submit = $("#posSubmit");
    if (text) msg(text);
    if (submit) {
      submit.disabled = !!on;
      submit.textContent = on ? "계산 중…" : "위험 숫자 확인 →";
    }
    if (upload) upload.classList.toggle("is-busy", !!on);
  }

  function setStep(name) {
    $("#posStepUpload").hidden = name !== "upload";
    $("#posForm").hidden = name !== "form";
    $("#posResult").hidden = name !== "result";
  }

  function postJSON(url, payload) {
    return fetch(url, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload), cache: "no-store"
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok || data.ok === false) {
          var err = new Error(data.error || "요청을 처리하지 못했습니다.");
          err.payload = data;
          throw err;
        }
        return data;
      });
    });
  }

  function readFile(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () { resolve(String(reader.result || "")); };
      reader.onerror = function () { reject(new Error("이미지를 읽지 못했습니다.")); };
      reader.readAsDataURL(file);
    });
  }

  function ensureConsent() {
    var box = $("#posConsent");
    if (!box || !box.checked) {
      msg("이미지 처리·즉시 파기 안내에 동의해야 진단할 수 있습니다.", true);
      if (box) box.focus();
      return false;
    }
    state.consented = true;
    return true;
  }

  function handleFile(file) {
    if (!file) return;
    if (!/^image\/(jpeg|png|webp)$/.test(file.type || "")) {
      msg("JPG · PNG · WEBP 이미지만 올려 주세요.", true);
      return;
    }
    if (file.size > MAX_BYTES) {
      msg("이미지는 8MB 이하만 올릴 수 있습니다.", true);
      return;
    }
    /* 동의 전에 고른 이미지도 버리지 않는다 — 체크하는 순간 그 이미지로 바로 분석한다.
       (모바일에서는 갤러리를 다시 여는 일이 번거롭다.) */
    var box = $("#posConsent");
    if (box && !box.checked) {
      state.pendingFile = file;
      msg("고른 이미지는 그대로 두었습니다. 위 동의에 체크하면 바로 분석합니다.", true);
      box.focus();
      return;
    }
    analyzeFile(file);
  }

  function analyzeFile(file) {
    if (!file) return;
    if (!ensureConsent()) return;
    track("position_start", state.variant);
    busy(true, "이미지를 읽는 중… (원본은 분석 직후 삭제됩니다)");
    readFile(file).then(function (dataUrl) {
      return postJSON("/api/position/analyze", {
        consent: true, image: dataUrl, variant: state.variant
      });
    }).then(function (data) {
      busy(false, "");
      if (data.need_manual) {
        fillForm(data.extraction || {});
        showForm(data.vision || {});
        track("position_upload", state.variant);
      }
    }).catch(function (err) {
      busy(false, "");
      msg(err.message || "이미지를 분석하지 못했습니다.", true);
    });
  }

  function fillForm(fields) {
    state.prefill = fields || {};
    var map = { posExchange: "exchange", posSymbol: "symbol", posSide: "side",
      posLeverage: "leverage", posEntry: "entry", posCurrent: "current",
      posMargin: "margin", posPnl: "pnl", posLiq: "liq" };
    Object.keys(map).forEach(function (id) {
      var el = $("#" + id);
      if (!el) return;
      var value = fields[map[id]];
      if (value === undefined || value === null) return;
      el.value = String(value);
    });
    if (!fields.symbol) { var symbol = $("#posSymbol"); if (symbol) symbol.focus(); }
  }

  function showForm(vision) {
    setStep("form");
    var note = $("#posFormNote");
    if (note) {
      if (vision && vision.available && vision.error) {
        note.textContent = "자동 추출이 일부만 되었습니다. 값을 확인하고 고쳐 주세요. 이미지는 이미 삭제되었습니다.";
      } else if (vision && vision.available === false) {
        note.textContent = "자동 추출을 사용할 수 없어 직접 입력합니다. 이미지는 처리 후 즉시 삭제되었습니다.";
      } else {
        note.textContent = "읽은 값이 맞는지 확인해 주세요. 이미지는 처리 후 즉시 삭제되었습니다.";
      }
    }
    var exchange = $("#posExchange");
    if (exchange && !exchange.value) exchange.value = "업비트";
  }

  function collectForm() {
    function value(id) {
      var el = $("#" + id);
      var raw = el ? String(el.value || "").trim().replace(/,/g, "") : "";
      return raw === "" ? null : raw;
    }
    return {
      exchange: value("posExchange"), symbol: value("posSymbol"), side: value("posSide"),
      leverage: value("posLeverage"), entry: value("posEntry"), current: value("posCurrent"),
      margin: value("posMargin"), pnl: value("posPnl"), liq: value("posLiq")
    };
  }

  function submitForm(e) {
    if (e) e.preventDefault();
    if (!state.consented && !ensureConsent()) return;
    var manual = collectForm();
    if (!manual.symbol) { msg("종목을 입력해 주세요.", true); $("#posSymbol").focus(); return; }
    if (!manual.current) { msg("현재가를 입력해 주세요.", true); $("#posCurrent").focus(); return; }
    if (!manual.leverage && !manual.margin) { msg("레버리지나 증거금 중 하나는 필요합니다.", true); $("#posLeverage").focus(); return; }
    track("position_upload", state.variant);
    busy(true, "시장 데이터와 견주는 중…");
    postJSON("/api/position/analyze", {
      consent: true, manual: manual, variant: state.variant
    }).then(function (data) {
      busy(false, "");
      if (data.result) renderResult(data.result);
    }).catch(function (err) {
      busy(false, "");
      msg(err.message || "계산하지 못했습니다.", true);
    });
  }

  function riskCell(label, value, note, tone) {
    return '<div class="pos-risk-cell' + (tone ? " is-" + tone : "") + '">' +
      '<span class="pos-risk-label">' + esc(label) + "</span>" +
      '<b class="pos-risk-value">' + esc(value) + "</b>" +
      (note ? '<span class="pos-risk-note">' + esc(note) + "</span>" : "") + "</div>";
  }

  function renderMarketMap(map) {
    /* 무료 '내 포지션 기준 시장 지도' — 위험 숫자와 시장 표 사이에서 내 숫자로 연결한 3줄. */
    var box = $("#posMap");
    var list = $("#posMapLines");
    var foot = $("#posMapFoot");
    if (!box || !list) return;
    var lines = (map && map.lines) || [];
    if (!lines.length) {
      box.hidden = true;
      list.innerHTML = "";
      return;
    }
    list.innerHTML = lines.map(function (line, i) {
      var no = line.no || ("0" + (i + 1)).slice(-2);
      return '<li><span class="pos-map-no">' + esc(no) + "</span>" +
        '<span class="pos-map-text"><b>' + esc(line.label || "") + "</b>" + esc(line.text || "") + "</span></li>";
    }).join("");
    if (foot) {
      foot.textContent = map.foot || "";
      foot.hidden = !map.foot;
    }
    box.hidden = false;
  }

  function renderTeaser(locked) {
    /* 잠금 위 예고 3줄 — 서버가 무료 숫자와 일정만으로 만든 문장. 본문은 오지 않는다. */
    var head = $("#posTeaserHead");
    var list = $("#posTeaserList");
    if (head && locked && locked.teaser_head) head.textContent = locked.teaser_head;
    if (list) {
      list.innerHTML = ((locked && locked.teaser) || []).map(function (line) {
        return "<li>" + esc(line) + "</li>";
      }).join("");
    }
  }

  function renderResult(result) {
    state.result = result;
    state.token = result.diag_id || "";
    setStep("result");
    var position = result.position || {};
    var risk = result.risk || {};
    var currency = position.currency === "USDT" ? " USDT" : "원";
    var sideLabel = position.side_label || (position.side === "short" ? "숏" : "롱");
    var title = $("#posResultTitle");
    if (title) title.textContent = (position.symbol || "") + " " + sideLabel + " 포지션 · 위험 숫자";
    var kicker = $("#posResultKicker");
    if (kicker) kicker.textContent = "시장관점 진단 · " + (position.exchange || "거래소 미입력");
    var meta = $("#posResultMeta");
    if (meta) {
      var bits = [];
      if (position.current != null) bits.push("현재가 " + num(position.current, 0) + currency + " (" + (position.current_source || "입력") + ")");
      if (position.liq != null) bits.push("청산가 " + num(position.liq, 0) + currency + " (" + (position.liq_source || "입력") + ")");
      bits.push("기준 확인 " + kst(result.created_at));
      meta.textContent = bits.join(" · ");
    }

    var grid = $("#posRiskGrid");
    if (grid) {
      var dist = risk.liq_distance_pct;
      var move = position.side === "short" ? "상승" : "하락";
      var cells = [
        riskCell("청산가까지", dist == null ? "—" : Math.abs(dist).toFixed(2) + "%",
          dist == null ? "청산가·진입가가 없어 계산하지 않았습니다" : move + " 시 청산가 도달", dist != null && Math.abs(dist) < 3 ? "warn" : ""),
        riskCell("실효 레버리지", risk.effective_leverage == null ? "—" : risk.effective_leverage.toFixed(2) + "배",
          risk.notional == null ? "" : "명목 " + num(risk.notional, 0) + currency),
        riskCell("24시간 변동폭 대비", risk.liq_vs_range == null ? "—" : risk.liq_vs_range.toFixed(1) + "배",
          risk.range_pct_24h == null ? "24시간 고가·저가 없음" : "24시간 변동폭 " + risk.range_pct_24h.toFixed(2) + "%"),
        riskCell("미실현 손익률", risk.pnl_pct == null ? "—" : signed(risk.pnl_pct) + "%",
          risk.pnl_source || "", risk.pnl_pct != null && risk.pnl_pct < 0 ? "down" : "")
      ];
      if (risk.liq_side_mismatch) {
        cells.unshift(riskCell("확인 필요", "청산가 방향", "롱/숏과 청산가가 반대편입니다", "warn"));
      }
      grid.innerHTML = cells.join("");
    }

    renderMarketMap(result.market_map);

    var market = $("#posMarket");
    if (market) {
      var rows = (result.market && result.market.rows) || [];
      if (!rows.length) {
        market.innerHTML = '<p class="pos-market-empty">이 종목의 시장 지표를 확인하지 못했습니다. 현재 파생지표는 BTC·ETH만 제공하며, 거래소·종목을 확인해 주세요.</p>';
      } else {
        market.innerHTML = '<p class="pos-market-head">지금 시장 상황 <span>출처·확인 시각 KST</span></p>' +
          '<div class="pos-market-rows">' + rows.map(function (row) {
            return '<div class="pos-market-row"><span class="pos-market-label">' + esc(row.label) + "</span>" +
              '<b class="pos-market-value">' + esc(row.display || "—") + "</b>" +
              '<span class="pos-market-src">' + esc(row.source || "") + (row.as_of ? " · " + esc(kst(row.as_of)) : "") + "</span></div>";
          }).join("") + "</div>";
      }
      var events = result.events || [];
      if (events.length) {
        market.innerHTML += '<div class="pos-events"><p class="pos-events-head">같은 종목 최근 확인 글</p><ul>' +
          events.map(function (ev) {
            return "<li><a href=\"" + esc(ev.path) + "\">" + esc(ev.title) + "</a><span>" + esc(kst(ev.verified_at)) + "</span></li>";
          }).join("") + "</ul></div>";
      }
    }

    var stat = $("#posStat");
    if (stat) {
      if (result.stat_teaser) {
        stat.hidden = false;
        stat.innerHTML = '<span class="pos-stat-tag">과거 통계</span>' + esc(result.stat_teaser) +
          ' <span class="pos-stat-note">실제 확인 글 기준 · 미래를 예측하지 않습니다</span>';
      } else {
        stat.hidden = true;
      }
    }

    var unlock = $("#posUnlockCta");
    if (unlock && state.token) {
      unlock.href = "signup.html?next=" + encodeURIComponent("/?diag=" + state.token) + "&cta_id=position_unlock";
    }
    var alertCta = $("#posAlertCta");
    if (alertCta && position.symbol) {
      alertCta.href = "signup.html?watch=" + encodeURIComponent(position.symbol) + "&cta_id=position_alert";
    }
    if (result.unlocked && result.checkpoints) {
      renderCheckpoints(result.checkpoints, false);
    } else {
      renderTeaser(result.locked);
      var locked = $("#posLocked");
      if (locked) locked.hidden = false;
      var cps = $("#posCheckpoints");
      if (cps) { cps.hidden = true; cps.innerHTML = ""; }
    }
    track("position_result", state.variant);
  }

  function renderCheckpoints(cps, animate) {
    var locked = $("#posLocked");
    var box = $("#posCheckpoints");
    if (!box) return;
    if (locked) locked.hidden = true;
    var parts = ['<div class="pos-cp-head"><span class="pos-lock-badge is-open">열림</span><h4>' +
      esc(cps.title || "지금 이 포지션의 핵심포인트") + "</h4></div>"];
    (cps.scenarios || []).forEach(function (group) {
      parts.push('<section class="pos-cp-group"><h5>' + esc(group.label) + "</h5><ul>" +
        (group.lines || []).map(function (line) { return "<li>" + esc(line) + "</li>"; }).join("") + "</ul></section>");
    });
    if (cps.stats && cps.stats.line) {
      parts.push('<p class="pos-cp-stat">' + esc(cps.stats.line) + "</p>");
    }
    if ((cps.risk_checklist || []).length) {
      parts.push('<section class="pos-cp-group"><h5>리스크 점검</h5><ul>' +
        cps.risk_checklist.map(function (line) { return "<li>" + esc(line) + "</li>"; }).join("") + "</ul></section>");
    }
    if ((cps.calendar || []).length) {
      parts.push('<section class="pos-cp-group"><h5>다음 주요 일정 (KST)</h5><ul>' +
        cps.calendar.map(function (ev) { return "<li>" + esc(ev.line || "") + "</li>"; }).join("") + "</ul></section>");
    }
    box.innerHTML = parts.join("");
    box.hidden = false;
    box.classList.toggle("is-revealed", !!animate);
    if (animate) {
      try { box.scrollIntoView({ block: "center", behavior: "smooth" }); } catch (e) { box.scrollIntoView(); }
    }
  }

  function unlockWithToken(token) {
    if (!token) return;
    fetch("/api/position/" + encodeURIComponent(token), { cache: "no-store" })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (!data || data.ok === false) return;
        renderResult(data);
        if (data.unlocked && data.checkpoints) {
          renderCheckpoints(data.checkpoints, true);
          track("position_unlock", state.variant);
        } else if (!$("#posStepUpload").hidden) {
          setStep("result");
        }
      }).catch(function () { /* 조용히 */ });
  }

  function reset() {
    state.token = "";
    state.result = null;
    state.prefill = {};
    state.pendingFile = null;
    setStep("upload");
    msg("");
    var form = $("#posForm");
    if (form) form.reset();
    var result = $("#posResult");
    if (result) result.hidden = true;
    var file = $("#posFile");
    if (file) file.value = "";
  }

  function openManual() {
    if (!ensureConsent()) return;
    track("position_start", state.variant);
    setStep("form");
    showForm({ available: false });
    var symbol = $("#posSymbol");
    if (symbol) symbol.focus();
  }

  function bind() {
    var drop = $("#posDrop");
    var file = $("#posFile");
    if (!drop || !file) return;
    drop.addEventListener("click", function () { file.click(); });
    drop.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); file.click(); }
    });
    file.addEventListener("change", function () { handleFile(file.files && file.files[0]); });
    ["dragenter", "dragover"].forEach(function (name) {
      drop.addEventListener(name, function (e) { e.preventDefault(); drop.classList.add("is-over"); });
    });
    ["dragleave", "drop"].forEach(function (name) {
      drop.addEventListener(name, function (e) { e.preventDefault(); drop.classList.remove("is-over"); });
    });
    drop.addEventListener("drop", function (e) {
      var item = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      handleFile(item);
    });
    var consent = $("#posConsent");
    if (consent) consent.addEventListener("change", function () {
      if (!consent.checked || !state.pendingFile) return;
      var pending = state.pendingFile;
      state.pendingFile = null;
      analyzeFile(pending);
    });
    var manual = $("#posManualOpen");
    if (manual) manual.addEventListener("click", openManual);
    var form = $("#posForm");
    if (form) form.addEventListener("submit", submitForm);
    var back = $("#posBack");
    if (back) back.addEventListener("click", reset);
    var again = $("#posAgain");
    if (again) again.addEventListener("click", reset);
    var login = $("#posLoginBtn");
    if (login) login.addEventListener("click", function () {
      track("position_blur_click", state.variant);
      var btn = document.getElementById("loginBtn");
      if (btn && !btn.hidden) btn.click();
      else window.location.href = "signup.html?next=" + encodeURIComponent("/?diag=" + state.token) + "&cta_id=position_unlock";
    });
    var unlock = $("#posUnlockCta");
    if (unlock) unlock.addEventListener("click", function () { track("position_blur_click", state.variant); });
    var locked = $("#posLocked");
    if (locked) locked.addEventListener("click", function (e) {
      if (e.target === locked || (e.target.closest && e.target.closest(".pos-locked-cover"))) return;
      track("position_blur_click", state.variant);
    });
    var share = $("#posShareBtn");
    if (share) share.addEventListener("click", function () {
      if (!state.token) return;
      track("position_share_save", state.variant);
      var link = document.createElement("a");
      link.href = "/api/position/card/" + encodeURIComponent(state.token) + ".png";
      link.download = "claredex-position-" + state.token.slice(0, 8) + ".png";
      document.body.appendChild(link);
      link.click();
      link.remove();
    });
    document.addEventListener("claredex:member-login", function () {
      if (state.token) unlockWithToken(state.token);
    });
  }

  function boot() {
    if (!$("#positionDiag")) return;
    pickVariant();
    showCount();
    bind();
    reset();
    var token = "";
    try { token = new URLSearchParams(location.search).get("diag") || ""; } catch (e) { token = ""; }
    if (token) unlockWithToken(token);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot, { once: true });
  else boot();
})();
