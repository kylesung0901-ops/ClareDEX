/* ClareDEX — 내 포지션 시장관점 진단 (5회차 · v68).
 *
 * 차트 캡처 → 서버에서 값 추출(이미지는 즉시 파기) → 현물/선물 자동 분류 → 확인 폼 → 무료 결과.
 * - 올린 캡처에 레버리지·청산가·롱/숏이 보이면 선물, 아니면 현물로 폼을 맞춘다.
 * - 현재가는 /api/market/quote 의 실시간 시세로 채우고, 사용자가 고친 값은 덮지 않는다.
 * - 핵심포인트·관점 확인 순서도 본문은 서버가 로그인 세션에만 내려준다. 이 파일은 잠금 상태에서
 *   더미 문구만 흐리게 보여 주고, 가입/로그인으로 돌아오면(?diag=토큰) 서버에서 받아 블러를 걷는다.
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
  var state = {
    variant: "", token: "", result: null, prefill: {}, consented: false, pendingFile: null,
    market: "futures", currentTouched: false, currentAuto: false, quoteSeq: 0, quote: null,
    quoteTimer: null, thumbUrl: ""
  };

  function $(sel) { return document.querySelector(sel); }
  function $$(sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); }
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
      var parts = new Intl.DateTimeFormat("ko-KR", {
        timeZone: "Asia/Seoul", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false
      }).formatToParts(d);
      var pick = function (type) {
        for (var i = 0; i < parts.length; i += 1) { if (parts[i].type === type) return parts[i].value; }
        return "";
      };
      return pick("month") + "/" + pick("day") + " " + pick("hour") + ":" + pick("minute") + " KST";
    } catch (e) { return String(iso); }
  }
  function fmtSize(bytes) {
    var size = Number(bytes || 0);
    if (size >= 1024 * 1024) return (size / (1024 * 1024)).toFixed(1) + "MB";
    if (size >= 1024) return Math.round(size / 1024) + "KB";
    return size + "B";
  }
  function rawValue(id) {
    var el = $("#" + id);
    return el ? String(el.value || "").trim() : "";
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
    var total = span ? Number(span.getAttribute("data-position-total") || 0) : 0;
    if (!span || !(total >= 10)) { holder.hidden = true; return; }
    holder.hidden = false;
  }

  function msg(text, bad) {
    var box = $("#posMsg");
    if (!box) return;
    box.textContent = text || "";
    box.classList.toggle("is-error", !!bad);
  }

  function submitBaseLabel() {
    return state.market === "spot" ? "수익률·자리 확인" : "위험 숫자 확인";
  }

  function busy(on, text) {
    var upload = $("#posStepUpload");
    var submit = $("#posSubmit");
    if (text) msg(text);
    if (submit) {
      submit.disabled = !!on;
      submit.innerHTML = on ? "계산 중…" : submitBaseLabel() + ' <span aria-hidden="true">→</span>';
    }
    if (upload) upload.classList.toggle("is-busy", !!on);
  }

  function setStep(name) {
    $("#posStepUpload").hidden = name !== "upload";
    $("#posForm").hidden = name !== "form";
    $("#posResult").hidden = name !== "result";
    var bar = $("#posTypeBar");
    if (bar) bar.hidden = name === "result";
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

  function consentChecked() {
    var box = $("#posConsent");
    return !!(box && box.checked);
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

  /* ------------------------------------------------------------ 업로드 완료 표시 */
  function showUploadStatus(file) {
    var box = $("#posUploadStatus");
    var name = $("#posUploadFile");
    var hint = $("#posUploadHint");
    var thumb = $("#posUploadThumb");
    if (!box) return;
    if (name) name.textContent = (file.name || "차트 캡처") + " · " + fmtSize(file.size);
    if (hint) {
      hint.textContent = consentChecked()
        ? "동의 확인됨 — 이 이미지로 바로 분석합니다"
        : "아래 동의 체크박스를 누르면 바로 분석합니다";
      hint.classList.toggle("is-wait", !consentChecked());
    }
    if (thumb && window.URL && URL.createObjectURL) {
      try {
        if (state.thumbUrl) URL.revokeObjectURL(state.thumbUrl);
        state.thumbUrl = URL.createObjectURL(file);
        thumb.src = state.thumbUrl;
        thumb.hidden = false;
      } catch (e) { thumb.hidden = true; }
    }
    box.hidden = false;
    var main = $("#posDropMain");
    if (main) main.textContent = "다른 이미지로 바꾸려면 누르세요";
    var drop = $("#posDrop");
    if (drop) drop.classList.add("has-file");
  }

  function clearUploadStatus() {
    var box = $("#posUploadStatus");
    if (box) box.hidden = true;
    var thumb = $("#posUploadThumb");
    if (thumb) { thumb.removeAttribute("src"); thumb.hidden = true; }
    if (state.thumbUrl) {
      try { URL.revokeObjectURL(state.thumbUrl); } catch (e) { /* noop */ }
      state.thumbUrl = "";
    }
    var drop = $("#posDrop");
    if (drop) drop.classList.remove("has-file");
    var main = $("#posDropMain");
    if (main) main.textContent = "눌러서 차트 캡처 올리기";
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
    /* 고른 즉시 '업로드 완료'를 보여 준다 — 동의 전에도 파일을 버리지 않는다. */
    state.pendingFile = file;
    showUploadStatus(file);
    var box = $("#posConsent");
    if (box && !box.checked) {
      msg("이미지 업로드 완료 — 고른 이미지는 그대로 두었습니다. 아래 동의 체크박스를 누르면 바로 분석합니다.");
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
    var hint = $("#posUploadHint");
    if (hint) hint.textContent = "이미지를 읽고 있어요 — 원본은 곧 삭제됩니다";
    readFile(file).then(function (dataUrl) {
      return postJSON("/api/position/analyze", {
        consent: true, image: dataUrl, variant: state.variant
      });
    }).then(function (data) {
      busy(false, "");
      state.pendingFile = null;
      if (data.need_manual) {
        var fields = data.extraction || {};
        fillForm(fields);
        showForm(data.vision || {});
        track("position_upload", state.variant);
        if (data.ready) {
          /* 레버리지·청산가·롱숏까지 읽혔으면 확인 버튼 없이 그대로 계산한다. */
          autoSubmit();
        } else if (hint) {
          hint.textContent = "이미지 업로드 완료 — 읽지 못한 값만 채우면 됩니다";
        }
      }
    }).catch(function (err) {
      busy(false, "");
      msg(err.message || "이미지를 분석하지 못했습니다.", true);
    });
  }

  /* ------------------------------------------------------------ 현물 / 선물 */
  function setMarket(market, opts) {
    opts = opts || {};
    state.market = market === "spot" ? "spot" : "futures";
    var form = $("#posForm");
    if (form) form.setAttribute("data-market", state.market);
    $$(".pos-type-btn").forEach(function (btn) {
      var on = btn.getAttribute("data-market") === state.market;
      btn.classList.toggle("is-on", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    });
    $$(".pos-field[data-market]").forEach(function (el) {
      var show = el.getAttribute("data-market") === state.market;
      el.hidden = !show;
      el.classList.toggle("is-off", !show);
      Array.prototype.forEach.call(el.querySelectorAll("input, select"), function (input) {
        input.disabled = !show;
      });
    });
    var entryLabel = $("#posEntryLabel");
    if (entryLabel) entryLabel.textContent = state.market === "spot" ? "매수 평균가" : "진입가";
    var help = $("#posFormHelp");
    if (help) {
      help.textContent = state.market === "spot"
        ? "평균단가와 현재가면 수익률과 24시간 밴드 안 위치를 계산합니다. 수량·투자금은 선택입니다. 현물은 레버리지 1.00배이고 청산이 없습니다."
        : "청산가를 비우면 레버리지로 참고값을 계산합니다(수수료·유지증거금 제외). 비어 있는 칸은 계산에서 빠집니다.";
    }
    var typeHint = $("#posTypeHint");
    if (typeHint) {
      typeHint.textContent = state.market === "spot"
        ? "현물 — 평균단가·현재가만 받습니다. 청산 위험 없음 · 레버리지 1.00배"
        : "선물 — 롱/숏·레버리지·청산가로 청산 거리를 계산합니다.";
    }
    var submit = $("#posSubmit");
    if (submit && !submit.disabled) {
      submit.innerHTML = submitBaseLabel() + ' <span aria-hidden="true">→</span>';
    }
    var symbol = $("#posSymbol");
    if (symbol && rawValue("posSymbol") && !opts.silent) scheduleQuote(true);
  }

  function bindTypeToggle() {
    $$(".pos-type-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var next = btn.getAttribute("data-market");
        if (next === state.market) return;
        setMarket(next);
        track("position_market_type", next);
      });
    });
  }

  /* ------------------------------------------------------------ 현재가 자동 입력 */
  function quoteDigits(price) {
    var v = Math.abs(Number(price) || 0);
    if (v >= 100) return 0;
    if (v >= 1) return 2;
    if (v >= 0.01) return 4;
    return 6;
  }

  function quoteValue(price, currency) {
    var digits = currency === "KRW" ? 0 : quoteDigits(price);
    return String(Number(Number(price).toFixed(digits)));
  }

  function quoteText(data) {
    var currency = data.currency === "KRW" ? "원" : " USDT";
    var digits = data.currency === "KRW" ? 0 : quoteDigits(data.price);
    var head = (data.converted ? "환산 " : "") + (data.source || "시세");
    return head + " " + num(data.price, digits) + currency + " · " + kst(data.as_of) + " 자동 입력";
  }

  function showQuoteNote(text, bad) {
    var note = $("#posCurrentNote");
    var badge = $("#posAutoBadge");
    var refresh = $("#posCurrentRefresh");
    if (note) {
      note.textContent = text || "";
      note.hidden = !text;
      note.classList.toggle("is-error", !!bad);
    }
    if (badge) badge.hidden = !!bad;
    if (refresh) refresh.hidden = !bad;
  }

  function symbolForQuote() {
    return rawValue("posSymbol").toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 12);
  }

  function fetchQuote(force) {
    var symbol = symbolForQuote();
    if (!symbol) { showQuoteNote("", false); return Promise.resolve(null); }
    if (!force && state.currentTouched) return Promise.resolve(null);
    var exchange = rawValue("posExchange") || "기타";
    var seq = ++state.quoteSeq;
    var url = "/api/market/quote?symbol=" + encodeURIComponent(symbol) +
      "&exchange=" + encodeURIComponent(exchange) + "&market_type=" + state.market;
    return fetch(url, { cache: "no-store" })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (seq !== state.quoteSeq) return null;
        if (!data || data.ok === false || data.price == null) {
          if (!rawValue("posCurrent")) {
            showQuoteNote((data && data.message) || "시세를 확인하지 못했습니다. 직접 입력해 주세요.", true);
          }
          return null;
        }
        state.quote = data;
        var field = $("#posCurrent");
        if (field && (force || !state.currentTouched)) {
          field.value = quoteValue(data.price, data.currency);
          state.currentAuto = true;
          state.currentTouched = false;
        }
        showQuoteNote(quoteText(data), false);
        return data;
      })
      .catch(function () {
        if (seq === state.quoteSeq && !rawValue("posCurrent")) {
          showQuoteNote("시세를 확인하지 못했습니다. 직접 입력해 주세요.", true);
        }
        return null;
      });
  }

  function scheduleQuote(force) {
    if (state.quoteTimer) clearTimeout(state.quoteTimer);
    state.quoteTimer = setTimeout(function () { fetchQuote(!!force); }, force ? 80 : 420);
  }

  function bindCurrentPrice() {
    var field = $("#posCurrent");
    if (field) field.addEventListener("input", function () {
      state.currentTouched = true;
      state.currentAuto = false;
      showQuoteNote("직접 입력한 값을 씁니다 — 시세로 되돌리려면 아래 버튼", true);
    });
    var refresh = $("#posCurrentRefresh");
    if (refresh) refresh.addEventListener("click", function () {
      state.currentTouched = false;
      fetchQuote(true);
    });
    var symbol = $("#posSymbol");
    if (symbol) {
      symbol.addEventListener("input", function () { scheduleQuote(true); });
      symbol.addEventListener("change", function () { scheduleQuote(true); });
    }
    var exchange = $("#posExchange");
    if (exchange) exchange.addEventListener("change", function () { scheduleQuote(true); });
  }

  /* ------------------------------------------------------------ 폼 */
  function fillForm(fields) {
    state.prefill = fields || {};
    if (fields && fields.market_type) setMarket(fields.market_type, { silent: true });
    var map = {
      posExchange: "exchange", posSymbol: "symbol", posSide: "side",
      posLeverage: "leverage", posEntry: "entry", posCurrent: "current",
      posMargin: "margin", posPnl: "pnl", posLiq: "liq",
      posSize: "size", posInvested: "invested"
    };
    Object.keys(map).forEach(function (id) {
      var el = $("#" + id);
      if (!el) return;
      var value = fields[map[id]];
      if (value === undefined || value === null) return;
      el.value = String(value);
    });
    if (fields && fields.current != null) {
      state.currentTouched = true;
      state.currentAuto = false;
      showQuoteNote("차트에서 읽은 값 — 실시간 시세로 바꿉니다", false);
    }
    if (!fields.symbol) { var symbol = $("#posSymbol"); if (symbol) symbol.focus(); }
  }

  function showForm(vision, manualMode) {
    setStep("form");
    var heading = $("#posFormTitle");
    if (heading) heading.textContent = manualMode
      ? "포지션 값을 입력해 주세요"
      : "읽은 값이 맞는지 확인해 주세요";
    var note = $("#posFormNote");
    if (note) {
      if (vision && vision.available && vision.error) {
        note.textContent = "자동 추출이 일부만 되었습니다. 값을 확인하고 고쳐 주세요. 이미지는 이미 삭제되었습니다.";
      } else if (manualMode || (vision && vision.available === false)) {
        note.textContent = "직접 입력합니다. 이미지는 처리 후 즉시 삭제되었습니다. 현재가는 시세가 자동으로 채웁니다.";
      } else {
        note.textContent = "읽은 값이 맞는지 확인해 주세요. 이미지는 처리 후 즉시 삭제되었습니다.";
      }
    }
    var exchange = $("#posExchange");
    if (exchange && !exchange.value) exchange.value = "업비트";
  }

  function collectForm() {
    function value(id) {
      var raw = rawValue(id).replace(/,/g, "");
      return raw === "" ? null : raw;
    }
    return {
      market_type: state.market,
      exchange: value("posExchange"), symbol: value("posSymbol"), side: value("posSide"),
      leverage: value("posLeverage"), entry: value("posEntry"), current: value("posCurrent"),
      margin: value("posMargin"), pnl: value("posPnl"), liq: value("posLiq"),
      size: value("posSize"), invested: value("posInvested")
    };
  }

  function submitManual(opts) {
    opts = opts || {};
    var manual = collectForm();
    var spot = state.market === "spot";
    if (!manual.symbol) { msg("종목을 입력해 주세요.", true); $("#posSymbol").focus(); return; }
    if (!manual.current) { msg("현재가를 입력해 주세요.", true); $("#posCurrent").focus(); return; }
    if (spot && !manual.entry) { msg("매수 평균가를 입력해 주세요.", true); $("#posEntry").focus(); return; }
    if (!spot && !manual.leverage && !manual.margin) {
      msg("레버리지나 증거금 중 하나는 필요합니다.", true); $("#posLeverage").focus(); return;
    }
    if (state.currentAuto) manual.auto_current = true;
    track("position_upload", state.variant);
    busy(true, spot ? "평균단가와 지금 시세를 견주는 중…" : "시장 데이터와 견주는 중…");
    postJSON("/api/position/analyze", {
      consent: true, manual: manual, variant: state.variant
    }).then(function (data) {
      busy(false, "");
      if (data.result) renderResult(data.result, { auto: !!opts.auto });
    }).catch(function (err) {
      busy(false, "");
      msg(err.message || "계산하지 못했습니다.", true);
    });
  }

  function submitForm(e) {
    if (e) e.preventDefault();
    if (!state.consented && !ensureConsent()) return;
    submitManual({});
  }

  function autoSubmit() {
    /* 이미지에서 충분히 읽혔을 때 — 실시간 시세만 확인한 뒤 확인 버튼 없이 바로 계산한다. */
    fetchQuote(true).catch(function () { return null; }).then(function () {
      submitManual({ auto: true });
    });
  }

  /* ------------------------------------------------------------ 결과 */
  function riskCell(label, value, note, tone) {
    return '<div class="pos-risk-cell' + (tone ? " is-" + tone : "") + '">' +
      '<span class="pos-risk-label">' + esc(label) + "</span>" +
      '<b class="pos-risk-value">' + esc(value) + "</b>" +
      (note ? '<span class="pos-risk-note">' + esc(note) + "</span>" : "") + "</div>";
  }

  function renderMarketMap(map) {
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
    var head = $("#posTeaserHead");
    var list = $("#posTeaserList");
    if (head && locked && locked.teaser_head) head.textContent = locked.teaser_head;
    if (list) {
      list.innerHTML = ((locked && locked.teaser) || []).map(function (line) {
        return "<li>" + esc(line) + "</li>";
      }).join("");
    }
    var unlock = $("#posUnlockCta");
    if (unlock && locked && locked.cta) {
      unlock.textContent = locked.cta + " →";
    }
    var note = $("#posUnlockNote");
    if (note && locked && locked.cta_note) note.textContent = locked.cta_note;
  }

  function renderResult(result, opts) {
    opts = opts || {};
    state.result = result;
    state.token = result.diag_id || "";
    setStep("result");
    var position = result.position || {};
    var risk = result.risk || {};
    var spot = (position.market_type || "futures") === "spot";
    var currency = position.currency === "USDT" ? " USDT" : "원";
    var sideLabel = position.side_label || (position.side === "short" ? "숏" : "롱");
    var marketText = spot ? "현물" : "선물 " + sideLabel;
    var title = $("#posResultTitle");
    if (title) {
      title.textContent = spot
        ? (position.symbol || "") + " 현물 · 수익률과 지금 자리"
        : (position.symbol || "") + " 선물 " + sideLabel + " · 위험 숫자";
    }
    var kicker = $("#posResultKicker");
    if (kicker) kicker.textContent = (spot ? "현물 진단" : "선물 진단") + " · " + (position.exchange || "거래소 미입력");
    var meta = $("#posResultMeta");
    if (meta) {
      var bits = [];
      if (position.current != null) bits.push("현재가 " + num(position.current, 0) + currency + " (" + (position.current_source || "입력") + ")");
      if (spot && position.entry != null) bits.push("평균단가 " + num(position.entry, 0) + currency);
      if (!spot && position.liq != null) bits.push("청산가 " + num(position.liq, 0) + currency + " (" + (position.liq_source || "입력") + ")");
      bits.push("기준 확인 " + kst(result.created_at));
      meta.textContent = bits.join(" · ");
    }
    var autoDone = $("#posAutoDone");
    if (autoDone) {
      if (opts.auto) {
        autoDone.hidden = false;
        autoDone.innerHTML = '<span class="pos-auto-tag">차트에서 바로</span> 올린 캡처에서 읽은 값으로 바로 계산했습니다.' +
          ' <button class="pos-auto-edit" id="posEditValues" type="button">값 수정</button>';
        var edit = $("#posEditValues");
        if (edit) edit.addEventListener("click", function () { setStep("form"); });
      } else {
        autoDone.hidden = true;
        autoDone.innerHTML = "";
      }
    }

    var grid = $("#posRiskGrid");
    if (grid) {
      var cells;
      if (spot) {
        var pnl = risk.pnl_pct;
        var posPct = risk.range_position_pct;
        var rng = risk.range_pct_24h;
        cells = [
          riskCell("평균단가 대비", pnl == null ? "—" : signed(pnl) + "%",
            risk.evaluated_value == null ? (risk.pnl_source || "") : "평가금액 " + num(risk.evaluated_value, 0) + currency,
            pnl != null && pnl < 0 ? "down" : ""),
          riskCell("24시간 밴드 내", posPct == null ? "—" : Math.round(posPct) + "%",
            rng == null ? "24시간 고가·저가 없음" : "오늘 변동폭 " + rng.toFixed(2) + "%"),
          riskCell("실효 레버리지", "1.00배", "현물은 빌린 돈이 없습니다"),
          riskCell("청산 위험", "없음", "현물은 강제청산이 없습니다")
        ];
      } else {
        var dist = risk.liq_distance_pct;
        var move = position.side === "short" ? "상승" : "하락";
        cells = [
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
      unlock.href = "signup.html?from=position&next=" + encodeURIComponent("/?diag=" + state.token) + "&cta_id=position_unlock";
    }
    var alertCta = $("#posAlertCta");
    if (alertCta && position.symbol) {
      alertCta.href = "signup.html?watch=" + encodeURIComponent(position.symbol) + "&cta_id=position_alert";
    }
    if (result.unlocked && result.checkpoints) {
      renderCheckpoints(result.checkpoints, false, result.flowchart, spot);
    } else {
      renderTeaser(result.locked);
      var locked = $("#posLocked");
      if (locked) locked.hidden = false;
      var cps = $("#posCheckpoints");
      if (cps) { cps.hidden = true; cps.innerHTML = ""; }
    }
    track("position_result", state.variant);
  }

  function renderCheckpoints(cps, animate, flowchart, spot) {
    var locked = $("#posLocked");
    var box = $("#posCheckpoints");
    if (!box) return;
    if (locked) locked.hidden = true;
    var parts = ['<div class="pos-cp-head"><span class="pos-lock-badge is-open">열림</span><h4>' +
      esc(cps.title || "지금 이 포지션의 핵심포인트") + "</h4>" +
      (spot ? '<span class="pos-cp-market">현물</span>' : "") + "</div>"];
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
    if (flowchart && (flowchart.steps || []).length) {
      parts.push(renderFlowchart(flowchart));
    }
    box.innerHTML = parts.join("");
    box.hidden = false;
    box.classList.toggle("is-revealed", !!animate);
    if (animate) {
      try { box.scrollIntoView({ block: "center", behavior: "smooth" }); } catch (e) { box.scrollIntoView(); }
    }
  }

  function renderFlowchart(fc) {
    var parts = ['<section class="pos-cp-flow"><div class="pos-flow-head">' +
      '<span class="pos-flow-kicker">FLOWCHART</span>' +
      "<h5>" + esc(fc.title || "관점 확인 순서도") + "</h5>" +
      '<p class="pos-flow-sub">' + esc(fc.sub || "") + "</p></div><ol class=\"pos-flow-steps\">"];
    (fc.steps || []).forEach(function (step) {
      parts.push('<li class="pos-flow-step" data-step="' + esc(step.no) + '">' +
        '<span class="pos-flow-no">' + esc(step.no) + "</span>" +
        '<div class="pos-flow-body"><b>' + esc(step.label) + "</b>" +
        "<p>" + esc(step.text) + "</p>");
      if ((step.values || []).length) {
        parts.push('<div class="pos-flow-values">' + step.values.map(function (v) {
          return "<span>" + esc(v) + "</span>";
        }).join("") + "</div>");
      }
      if ((step.branches || []).length) {
        parts.push('<div class="pos-flow-branches">' + step.branches.map(function (b) {
          return '<div class="pos-flow-branch is-' + esc(b.dir || "up") + '"><i>' + esc(b.label) + "</i><p>" + esc(b.text) + "</p></div>";
        }).join("") + "</div>");
      }
      parts.push("</div></li>");
    });
    parts.push('</ol><p class="pos-flow-foot">' + esc(fc.foot || "") + "</p></section>");
    return parts.join("");
  }

  function unlockWithToken(token) {
    if (!token) return;
    fetch("/api/position/" + encodeURIComponent(token), { cache: "no-store" })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        if (!data || data.ok === false) return;
        renderResult(data, {});
        if (data.unlocked && data.checkpoints) {
          renderCheckpoints(data.checkpoints, true, data.flowchart,
            (data.position || {}).market_type === "spot");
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
    state.currentTouched = false;
    state.currentAuto = false;
    state.quote = null;
    setStep("upload");
    msg("");
    clearUploadStatus();
    showQuoteNote("", false);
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
    showForm({ available: false }, true);
    var symbol = $("#posSymbol");
    if (symbol) symbol.focus();
  }

  function bind() {
    var drop = $("#posDrop");
    var file = $("#posFile");
    if (!drop || !file) return;
    drop.addEventListener("click", function (e) {
      if (e.target && e.target.closest && e.target.closest("#posUploadStatus")) return;
      file.click();
    });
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
      var hint = $("#posUploadHint");
      if (hint && state.pendingFile) {
        hint.textContent = consent.checked
          ? "동의 확인됨 — 이 이미지로 바로 분석합니다"
          : "아래 동의 체크박스를 누르면 바로 분석합니다";
        hint.classList.toggle("is-wait", !consent.checked);
      }
      if (!consent.checked || !state.pendingFile) return;
      var pending = state.pendingFile;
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
      else window.location.href = "signup.html?from=position&next=" + encodeURIComponent("/?diag=" + state.token) + "&cta_id=position_unlock";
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
    bindTypeToggle();
    bindCurrentPrice();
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
    setMarket("futures", { silent: true });
    var token = "";
    try { token = new URLSearchParams(location.search).get("diag") || ""; } catch (e) { token = ""; }
    if (token) unlockWithToken(token);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot, { once: true });
  else boot();
})();
