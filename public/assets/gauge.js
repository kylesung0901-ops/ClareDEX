/* ClareDEX v95 — 상단 실시간 시장·공시 게이지 바 + 알림 종.
 *
 * 원칙: 숫자는 서버(/api/gauge)가 실제로 수집한 값만 쓴다.
 *   · 수집이 실패한 지표는 null → 화면 '—' (임의·랜덤 값 금지)
 *   · 15~30초(서버가 poll_seconds 로 알려 준 값)마다 다시 받아 막대는 CSS transition,
 *     숫자는 짧은 rAF 트윈으로 부드럽게 바뀐다. 탭이 숨겨져 있으면 요청하지 않는다.
 *   · index 는 첫 HTML 의 PRELOAD(window.__CLAREDEX_PRELOAD__)로 네트워크 전에 먼저 칠한다.
 *
 * 알림 종: 최근 S/A등급 5건 드롭다운 + '내 종목 실시간 알림 켜기 →' (/signup.html).
 */
(function () {
  "use strict";

  var API = "/api/gauge";
  var DEFAULT_POLL_MS = 20000;          // 서버 값이 없을 때만 쓰는 기본 간격(15~30초)
  var reduceMotion = false;
  try {
    reduceMotion = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  } catch (e) { /* noop */ }

  var state = { payload: null, alerts: [], timer: 0, busy: false };

  function $(id) { return document.getElementById(id); }

  function esc(value) { return String(value == null ? "" : value); }

  function num(value) {
    return (typeof value === "number" && isFinite(value)) ? value : null;
  }

  function clamp(value, low, high) {
    return Math.max(low, Math.min(high, value));
  }

  /* ---------------------------------------------------------------- 숫자 트윈 */
  function tweenNumber(el, from, to, digits) {
    if (!el) return;
    if (reduceMotion || from == null || to == null || from === to) {
      el.textContent = to == null ? "—" : to.toFixed(digits);
      return;
    }
    var start = 0;
    var duration = 520;
    function frame(ts) {
      if (!start) start = ts;
      var t = clamp((ts - start) / duration, 0, 1);
      var eased = 1 - Math.pow(1 - t, 3);
      el.textContent = (from + (to - from) * eased).toFixed(digits);
      if (t < 1) window.requestAnimationFrame(frame);
    }
    window.requestAnimationFrame(frame);
  }

  /* ---------------------------------------------------------------- 게이지 바 */
  function gaugeItemEl(key) {
    var box = $("cdGauge");
    if (!box) return null;
    return box.querySelector('.gauge-item[data-key="' + key + '"]');
  }

  function buildItem(item) {
    var el = document.createElement("span");
    el.className = "gauge-item";
    el.setAttribute("data-key", esc(item.key));
    el.setAttribute("role", "listitem");
    if (item.title) el.title = esc(item.title);

    var label = document.createElement("span");
    label.className = "gauge-label";
    var full = document.createElement("span");
    full.className = "gauge-label-full";
    full.textContent = esc(item.label);
    var short = document.createElement("span");
    short.className = "gauge-label-short";
    short.textContent = esc(item.short || item.label);
    label.appendChild(full);
    label.appendChild(short);
    el.appendChild(label);

    var value = document.createElement("b");
    value.className = "gauge-val";
    value.textContent = "—";
    el.appendChild(value);

    if (item.band) {
      var band = document.createElement("span");
      band.className = "gauge-band";
      band.textContent = esc(item.band);
      el.appendChild(band);
    }

    if (num(item.pct) != null) {
      var track = document.createElement("span");
      track.className = "gauge-track";
      track.setAttribute("aria-hidden", "true");
      var fill = document.createElement("i");
      fill.className = "gauge-fill";
      fill.style.width = "0%";
      track.appendChild(fill);
      if (item.key === "long" && num(item.short_pct) != null) {
        track.classList.add("is-split");
        var shortFill = document.createElement("i");
        shortFill.className = "gauge-fill is-short";
        shortFill.style.width = "0%";
        track.appendChild(shortFill);
      }
      el.appendChild(track);
    }
    return el;
  }

  function paintGauge(payload) {
    var box = $("cdGauge");
    if (!box) return;
    var inner = box.querySelector(".gauge-inner");
    if (!inner) return;
    var live = inner.querySelector(".gauge-live");
    var stamp = $("cdGaugeStamp");
    var items = (payload && payload.items) || [];

    var existing = {};
    var nodes = inner.querySelectorAll(".gauge-item");
    for (var i = 0; i < nodes.length; i++) existing[nodes[i].getAttribute("data-key")] = nodes[i];

    items.forEach(function (item) {
      var el = existing[item.key];
      if (!el) {
        el = buildItem(item);
        if (stamp) inner.insertBefore(el, stamp);
        else inner.appendChild(el);
      }
      delete existing[item.key];

      var fullLabel = el.querySelector(".gauge-label-full");
      var shortLabel = el.querySelector(".gauge-label-short");
      if (fullLabel) fullLabel.textContent = esc(item.label);
      if (shortLabel) shortLabel.textContent = esc(item.short || item.label);

      var valueEl = el.querySelector(".gauge-val");
      var prev = null;
      if (valueEl && valueEl.getAttribute("data-value") !== null) {
        prev = parseFloat(valueEl.getAttribute("data-value"));
        if (!isFinite(prev)) prev = null;
      }
      var to = num(item.value);
      var digits = (item.key === "fng" || item.key === "filings") ? 0 : 1;
      if (item.key === "kimp") digits = 2;
      if (valueEl) {
        /* 라벨(단위·부호)이 있는 표시 문자열을 그대로 쓰고, 트윈은 숫자만 움직인다. */
        if (to == null) {
          valueEl.textContent = "—";
        } else {
          tweenNumber(valueEl, prev, to, digits);
        }
        valueEl.setAttribute("data-value", to == null ? "" : String(to));
        var suffix = item.key === "filings" ? "건" : (item.key === "fng" ? "" : "%");
        var prefix = (item.key === "kimp" && to != null && to > 0) ? "+" : "";
        var wrapText = function () {
          var text = valueEl.textContent;
          if (to == null) { valueEl.textContent = "—"; return; }
          valueEl.textContent = prefix + text + suffix;
        };
        /* 트윈이 끝난 뒤 한 번 더 — 진행 중에는 순수 숫자만 보여 준다. */
        window.setTimeout(function () {
          if (to == null) { valueEl.textContent = "—"; return; }
          var shown = parseFloat(valueEl.textContent);
          var fixed = isFinite(shown) ? shown.toFixed(digits) : to.toFixed(digits);
          valueEl.textContent = prefix + fixed + suffix;
        }, reduceMotion ? 0 : 560);
      }

      var bandEl = el.querySelector(".gauge-band");
      if (!bandEl && item.band) {
        bandEl = document.createElement("span");
        bandEl.className = "gauge-band";
        el.appendChild(bandEl);
      }
      if (bandEl) bandEl.textContent = item.band ? esc(item.band) : "";

      var track = el.querySelector(".gauge-track");
      if (!track && num(item.pct) != null) {
        track = document.createElement("span");
        track.className = "gauge-track";
        track.setAttribute("aria-hidden", "true");
        track.appendChild(document.createElement("i")).className = "gauge-fill";
        el.appendChild(track);
      }
      if (track) {
        var fill = track.querySelector(".gauge-fill");
        if (fill) {
          fill.style.width = num(item.pct) == null ? "0%" : clamp(item.pct, 0, 100).toFixed(1) + "%";
          fill.className = "gauge-fill" + (item.tone ? " tone-" + item.tone : "");
        }
        if (item.key === "long" && num(item.short_pct) != null) {
          track.classList.add("is-split");
          var shortFill = track.querySelector(".gauge-fill.is-short");
          if (!shortFill) {
            shortFill = document.createElement("i");
            shortFill.className = "gauge-fill is-short";
            track.appendChild(shortFill);
          }
          shortFill.style.width = clamp(item.short_pct, 0, 100).toFixed(1) + "%";
        }
      }
      el.classList.remove("is-loading");
      if (item.tone) el.setAttribute("data-tone", item.tone);
      else el.removeAttribute("data-tone");
    });

    Object.keys(existing).forEach(function (key) { existing[key].remove(); });

    if (live) {
      live.classList.remove("is-fresh");
      /* 강제 리플로 → 점이 한 번 깜빡이며 '방금 받았다'를 보여 준다. */
      void live.offsetWidth;
      live.classList.add("is-fresh");
    }
    if (stamp) {
      var when = payload && (payload.market_as_of || payload.generated_at);
      var text = when ? stampLabel(when) : "지금";
      if (payload && payload.stale) text = "지연 · " + text;
      stamp.textContent = text;
    }
    box.classList.toggle("is-stale", !!(payload && payload.stale));
  }

  function stampLabel(iso) {
    var m = /T(\d{2}):(\d{2})/.exec(String(iso || ""));
    return m ? (m[1] + ":" + m[2] + " KST") : "지금";
  }

  /* ---------------------------------------------------------------- 알림 종 */
  function timeAgo(item) {
    var at = item && item.at ? Date.parse(item.at) : NaN;
    if (!isFinite(at)) return esc(item && item.time ? item.time : "");
    var diff = Math.max(0, Date.now() - at) / 1000;
    if (diff < 60) return "방금 전";
    if (diff < 3600) return Math.floor(diff / 60) + "분 전";
    if (diff < 86400) return Math.floor(diff / 3600) + "시간 전";
    if (diff < 86400 * 7) return Math.floor(diff / 86400) + "일 전";
    return esc(item.time || "");
  }

  function paintBell(payload) {
    var btn = $("cdBellBtn");
    if (!btn) return;
    var count = $("cdBellCount");
    var alerts = (payload && payload.alerts) || [];
    state.alerts = alerts;
    if (count) {
      var fresh = num(payload && payload.alerts_new) || 0;
      count.textContent = fresh > 0 ? String(fresh) : "";
      count.hidden = !(fresh > 0);
    }
    btn.classList.toggle("has-new", !!(payload && payload.alerts_new > 0));
    var list = $("cdBellList");
    if (!list) return;
    list.innerHTML = "";
    if (!alerts.length) {
      var empty = document.createElement("li");
      empty.className = "bell-empty";
      empty.textContent = "지금은 새 S·A등급이 없습니다. 다음 공시는 바로 알려드립니다.";
      list.appendChild(empty);
      return;
    }
    alerts.forEach(function (item) {
      var li = document.createElement("li");
      li.className = "bell-row";
      var a = document.createElement("a");
      a.href = esc(item.url || "#");
      a.className = "bell-link";
      var grade = document.createElement("span");
      grade.className = "bell-grade is-" + esc(String(item.grade || "B").toLowerCase());
      grade.textContent = esc(item.grade || "");
      var title = document.createElement("span");
      title.className = "bell-title";
      title.textContent = esc(item.title || "");
      var time = document.createElement("span");
      time.className = "bell-time";
      time.textContent = timeAgo(item);
      a.appendChild(grade);
      a.appendChild(title);
      a.appendChild(time);
      li.appendChild(a);
      list.appendChild(li);
    });
  }

  function setBellOpen(open) {
    var btn = $("cdBellBtn");
    var menu = $("cdBellMenu");
    if (!btn || !menu) return;
    menu.hidden = !open;
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    btn.classList.toggle("is-open", open);
    if (open) {
      /* 열 때 최신 상태를 한 번 더 — 오래 열어 둬도 숫자가 멈추지 않게 */
      if (state.payload) paintBell(state.payload);
    }
  }

  function bindBell() {
    var btn = $("cdBellBtn");
    var menu = $("cdBellMenu");
    if (!btn || !menu) return;
    btn.setAttribute("aria-expanded", "false");
    btn.addEventListener("click", function (ev) {
      ev.stopPropagation();
      setBellOpen(menu.hidden);
    });
    document.addEventListener("click", function (ev) {
      if (menu.hidden) return;
      if (menu.contains(ev.target) || btn.contains(ev.target)) return;
      setBellOpen(false);
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape" && !menu.hidden) { setBellOpen(false); btn.focus(); }
    });
    var cta = menu.querySelector(".bell-cta");
    if (cta && window.ClareDEXTrack && window.ClareDEXTrack.cta) {
      cta.addEventListener("click", function () { window.ClareDEXTrack.cta("cta_click", "bell_signup"); });
    }
  }

  /* ---------------------------------------------------------------- PRELOAD 선칠 */
  function preloadPayload() {
    var pre = window.__CLAREDEX_PRELOAD__;
    if (!pre || !pre.ticker) return null;
    var values = pre.ticker.values || {};
    var stats = pre.stats || {};
    var items = [];
    var fng = num(values.fear_greed);
    var band = fng == null ? "" : (fng <= 24 ? "극단적 공포" : fng <= 44 ? "공포" : fng <= 55 ? "중립" : fng <= 75 ? "탐욕" : "극단적 탐욕");
    items.push({ key: "fng", label: "공포탐욕", short: "공포탐욕", value: fng, display: fng == null ? "—" : String(Math.round(fng)),
                 band: band, tone: "none", pct: fng == null ? null : clamp(fng, 0, 100) });
    var kimp = num(values.kimchi_premium);
    items.push({ key: "kimp", label: "김프", short: "김프", value: kimp, display: kimp == null ? "—" : (kimp > 0 ? "+" : "") + kimp.toFixed(2) + "%",
                 band: "", tone: kimp == null ? "none" : (kimp > 0 ? "up" : kimp < 0 ? "down" : "none"),
                 pct: kimp == null ? null : clamp(50 + kimp * 10, 0, 100) });
    var longPct = num(values.long_pct);
    items.push({ key: "long", label: "BTC 롱", short: "롱", value: longPct, display: longPct == null ? "—" : longPct.toFixed(1) + "%",
                 band: longPct == null ? "" : "숏 " + (100 - longPct).toFixed(1) + "%", tone: "none",
                 pct: longPct == null ? null : clamp(longPct, 0, 100), short_pct: longPct == null ? null : 100 - longPct });
    var today = (stats.today && num(stats.today.count) != null) ? num(stats.today.count) : null;
    var kr = stats.kr_stock && num(stats.kr_stock.total) != null ? num(stats.kr_stock.total) : null;
    items.push({ key: "filings", label: "오늘 포착", short: "오늘", value: today, display: today == null ? "—" : today + "건",
                 band: kr == null ? "" : "공시 " + kr, tone: "none", pct: null });
    return { items: items, stale: !!pre.ticker.stale,
             market_as_of: pre.ticker.served_at || pre.ticker.generated_at || "" };
  }

  /* ---------------------------------------------------------------- 수집 */
  function fetchGauge() {
    if (state.busy) return Promise.resolve();
    state.busy = true;
    var url = API + "?t=" + String(Date.now());
    return fetch(url, { credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (payload) {
        if (!payload || !payload.ok) throw new Error("bad payload");
        state.payload = payload;
        paintGauge(payload);
        paintBell(payload);
        if (num(payload.poll_seconds)) DEFAULT_POLL_MS = clamp(payload.poll_seconds, 15, 30) * 1000;
        document.dispatchEvent(new CustomEvent("claredex:gauge", { detail: payload }));
      })
      .catch(function () {
        var box = $("cdGauge");
        if (box && !box.querySelector(".gauge-item")) box.classList.add("is-error");
        /* 실패해도 마지막으로 그린 값을 그대로 둔다 — 0 이나 가짜 수치로 덮지 않는다. */
      })
      .then(function () { state.busy = false; });
  }

  function schedule() {
    window.clearTimeout(state.timer);
    state.timer = window.setTimeout(function loop() {
      if (!document.hidden) fetchGauge().then(schedule);
      else schedule();
    }, DEFAULT_POLL_MS);
  }

  function start() {
    var hasGauge = !!$("cdGauge");
    var hasBell = !!$("cdBellBtn");
    if (!hasGauge && !hasBell) return;
    var pre = preloadPayload();
    if (pre) { paintGauge(pre); paintBell(pre); }
    bindBell();
    fetchGauge().then(schedule);
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) fetchGauge();
    });
  }

  window.ClareDEXGauge = { refresh: fetchGauge };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
