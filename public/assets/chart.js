/* ClareDEX v99 — /chart 자동 파동 차트 (외부 위젯 없이 자체 HTML5 canvas 렌더).
 *
 * 원칙
 *   · 숫자는 서버(/api/chart/klines · /api/chart/analysis)가 바이낸스 공개 캔들로 계산한 값만 쓴다.
 *   · 캔들·엘리엇 파동·큰 스윙 피보나치·차트 패턴·지지/저항·매물대·거래량 주목도(20봉 평균선)를
 *     한 캔버스에 직접 그리고, 겹치는 라벨은 자리를 옮겨 잘리지 않게 둔다.
 *   · 12초마다 새 캔들·분석을 다시 받는다(탭이 숨겨져 있으면 쉰다).
 *
 * v101 — 실시간 시세
 *   · 브라우저가 바이낸스 공개 WebSocket(data-stream.binance.vision)에 직접 붙어 BTC·ETH·SOL 현재가와
 *     지금 차트의 마지막 캔들을 틱마다 갱신한다(상단 탭·현재가 헤드라인·우측 가격칩·현재가 점선·수수료 계산기).
 *   · 파동·피보나치·패턴·지지/저항·매물대 분석은 기존처럼 12초마다 서버에서 백그라운드로 다시 받는다(틱마다 재분석 안 함).
 *   · 소켓이 끊기면 1.5s→3s→6s→10s 백오프로 다시 붙고, 그동안 /api/chart/tickers 를 2초마다 불러 끊기지 않게 유지한다.
 */
(function () {
  "use strict";

  var SYMBOL_KEYS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"];
  var INTERVAL_LABEL = { "1m": "1분봉", "5m": "5분봉", "15m": "15분봉", "30m": "30분봉", "1h": "1시간봉", "4h": "4시간봉", "1d": "일봉" };
  var MODE_DEFAULTS = {
    all: { sr: true, vp: true },
    wave: { sr: true, vp: true },
    fibo: { sr: false, vp: false },
    pattern: { sr: false, vp: false }
  };
  var KLINE_LIMIT = 200;
  var MIN_BARS = 12;
  var WEEKDAY_KR = ["월", "화", "수", "목", "금", "토", "일"];
  var HM_RAMP_VOL = [[18, 29, 52], [26, 42, 74], [142, 104, 32], [242, 201, 76]];
  var HM_RAMP_RVOL = [[18, 29, 52], [22, 48, 72], [30, 110, 150], [56, 189, 248]];
  var FEE_PRESETS = [
    { key: "taker", rate: 0.05, label: "일반 테이커 0.05%" },
    { key: "maker", rate: 0.02, label: "지정가 메이커 0.02%" },
    { key: "hf-maker", rate: -0.025, label: "고빈도 참고 메이커 -0.025%" },
    { key: "hf-taker", rate: 0.075, label: "고빈도 참고 테이커 +0.075%" }
  ];
  var FEE_COMPARE = [
    { key: "taker", rate: 0.05, label: "일반 테이커 0.05%", cls: "" },
    { key: "maker", rate: 0.02, label: "지정가 메이커 0.02%", cls: "is-maker" },
    { key: "hf-maker", rate: -0.025, label: "고빈도 참고 메이커 -0.025%", cls: "is-rebate" },
    { key: "hf-taker", rate: 0.075, label: "고빈도 참고 테이커 +0.075%", cls: "" }
  ];
  var feeState = { priceAuto: true, preset: "taker" };

  /* v101 실시간 시세 상수 */
  var WS_BASE = "wss://data-stream.binance.vision/stream?streams=";
  var WS_BACKOFF_MS = [1500, 3000, 6000, 10000];
  var WS_WATCHDOG_MS = 25000;
  var TICKER_POLL_MS = 2000;
  var TICK_FLASH_MS = 450;
  var LIVE_PULSE_GAP_MS = 900;
  var MONO = '"Roboto Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
  var SANS = '"Noto Sans KR", "Pretendard", "Apple SD Gothic Neo", system-ui, sans-serif';
  var trackedLabels = [];  // 이번 그림에서 그린 라벨 상자 — 자동 진단(잘림 확인)용
  var chipDiag = null;     // 우측 현재가 칩의 글자 폭·박스(잘림 0px 자동 진단용)

  function track(kind, x, y, w, h) {
    trackedLabels.push({
      kind: kind, x: Math.round(x * 100) / 100, y: Math.round(y * 100) / 100,
      w: Math.round(w * 100) / 100, h: Math.round(h * 100) / 100
    });
  }

  var C = {
    up: "rgba(52, 211, 153, 0.95)", down: "rgba(251, 113, 133, 0.95)",
    upSoft: "rgba(52, 211, 153, 0.42)", downSoft: "rgba(251, 113, 133, 0.42)",
    grid: "rgba(255, 255, 255, 0.06)", axisText: "#8fa1ba", timeText: "#7f90a8",
    wave: "#f2c94c", waveAlt: "#a5b4fc",
    fib: "#a5b4fc", fibKey: "#c7d2fe", fibExt: "rgba(251, 191, 36, 0.92)", fibBand: "rgba(129, 140, 248, 0.12)",
    fibGolden: "rgba(129, 140, 248, 0.22)",
    zone: "rgba(196, 181, 253, 0.9)", zoneFill: "rgba(196, 181, 253, 0.08)",
    pattern: "#5eead4", patternFill: "rgba(45, 212, 191, 0.10)", neck: "rgba(253, 164, 175, 0.95)",
    resistance: "rgba(251, 113, 133, 0.85)", support: "rgba(52, 211, 153, 0.85)",
    vpFill: "rgba(56, 189, 248, 0.16)", vpStroke: "rgba(56, 189, 248, 0.5)", vpText: "#93d6f7",
    vma: "rgba(242, 201, 76, 0.6)",
    priceLine: "rgba(242, 201, 76, 0.9)", chipText: "#0b1120",
    crosshair: "rgba(255, 255, 255, 0.34)"
  };

  var state = {
    symbol: "BTCUSDT",
    interval: "15m",
    mode: "all",
    bars: [],
    quotes: {},
    analysis: null,
    view: { count: 120, end: 0 },
    follow: true,
    show: { sr: true, vp: true },
    useAlt: false,
    patternIndex: 0,
    evidenceTab: "wave",
    hover: null,
    loading: false,
    error: "",
    feed: "binance",
    stale: false,
    asOf: "",
    pollMs: 12000,
    pollTimer: 0,
    reqSeq: 0,
    priceDigits: 2,
    cssW: 320, cssH: 300, dpr: 1,
    pointers: {},
    pinch: null,
    drag: null,
    raf: 0,
    lastFocus: null,
    heatmap: null,
    heatmapSymbol: "",
    heatmapMetric: "vol",
    heatmapView: "",
    heatmapViewChosen: false,
    heatmapAt: 0,
    heatmapTimer: 0,
    heatmapSeq: 0,
    heatmapError: "",
    heatmapSel: null
  };

  /* ---------------------------------------------------------------- 도우미 */
  function $(id) { return document.getElementById(id); }

  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  function digitsFor(price) {
    var p = Math.abs(Number(price) || 0);
    if (p >= 100) return 2;
    if (p >= 1) return 4;
    return 6;
  }

  function fmtPrice(v, digits) {
    var d = digits == null ? state.priceDigits : digits;
    if (v == null || !isFinite(Number(v))) return "—";
    return Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  function fmtAxis(v, digits) {
    if (digits >= 2 && Math.abs(v) >= 1000) {
      return Number(v).toLocaleString("en-US", { maximumFractionDigits: 0 });
    }
    return Number(v).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function pad2(n) { return n < 10 ? "0" + n : "" + n; }

  function kstDate(ms) { return new Date(Number(ms) + 9 * 3600 * 1000); }

  function fmtKstClock(ms) {
    var d = kstDate(ms);
    return pad2(d.getUTCHours()) + ":" + pad2(d.getUTCMinutes()) + ":" + pad2(d.getUTCSeconds());
  }

  function fmtKstDateTime(ms, withYear) {
    var d = kstDate(ms);
    var date = (withYear ? d.getUTCFullYear() + "-" : "") + pad2(d.getUTCMonth() + 1) + "-" + pad2(d.getUTCDate());
    return date + " " + pad2(d.getUTCHours()) + ":" + pad2(d.getUTCMinutes());
  }

  function isoToClock(iso) {
    var m = /T(\d{2}:\d{2}:\d{2})/.exec(String(iso || ""));
    return m ? m[1] : "";
  }

  function roundRect(ctx, x, y, w, h, r) {
    var rr = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.lineTo(x + w - rr, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
    ctx.lineTo(x + w, y + h - rr);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
    ctx.lineTo(x + rr, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
    ctx.lineTo(x, y + rr);
    ctx.quadraticCurveTo(x, y, x + rr, y);
    ctx.closePath();
  }

  function boxOverlap(a, b) {
    return !(a.x + a.w < b.x || b.x + b.w < a.x || a.y + a.h < b.y || b.y + b.h < a.y);
  }

  function symbolLabel(sym) { return (sym || state.symbol).replace("USDT", ""); }

  /* ---------------------------------------------------------------- 상태 파생 */
  function waveVisible() { return state.mode === "all" || state.mode === "wave"; }
  function fibVisible() { return state.mode === "all" || state.mode === "fibo"; }
  function patternVisible() { return state.mode === "all" || state.mode === "pattern"; }

  function primaryWave() {
    var w = state.analysis && state.analysis.wave;
    return (w && w.primary) || null;
  }

  function altWave() {
    var w = state.analysis && state.analysis.wave;
    return (w && w.alternative) || null;
  }

  function currentWave() {
    if (!waveVisible()) return null;
    if (state.useAlt && altWave()) return altWave();
    return primaryWave();
  }

  function fibData() {
    var f = state.analysis && state.analysis.fibonacci;
    return (f && f.status === "ok" && f.swing) ? f : null;
  }

  function patternData() {
    var p = state.analysis && state.analysis.patterns;
    return (p && p.patterns) ? p : null;
  }

  function activePattern() {
    var p = patternData();
    if (!p || p.status !== "ok" || !p.patterns.length) return null;
    var idx = clamp(Number(state.patternIndex) || 0, 0, p.patterns.length - 1);
    return p.patterns[idx];
  }

  function visibleRange() {
    var n = state.bars.length;
    if (!n) return { start: 0, end: -1, count: 0 };
    var count = clamp(Math.round(state.view.count), MIN_BARS, n);
    var end = clamp(Math.round(state.view.end), count - 1, n - 1);
    return { start: end - count + 1, end: end, count: count };
  }

  var measureCanvas = null;
  function measureCtx() {
    if (!measureCanvas) measureCanvas = document.createElement("canvas");
    return measureCanvas.getContext("2d");
  }

  // 우측 가격축(padRight) — 현재가 칩·가격 눈금·지지/저항 칩 글자를 실제 measureText() 폭으로 재어
  // 6자리 가격(예: 116,569.08)까지 모바일에서도 여유 있게 들어가도록 거터를 확보한다.
  function rightGutter(W) {
    var digits = state.priceDigits;
    var sample = digits >= 6 ? "0.999999" : (digits >= 4 ? "99.9999" : "116,569.08");
    var texts = [sample];
    var last = state.bars.length ? state.bars[state.bars.length - 1] : null;
    if (last && isFinite(Number(last.c))) texts.push(fmtPrice(last.c, digits));
    var sr = state.analysis && state.analysis.support_resistance;
    if (sr) {
      (sr.resistances || []).concat(sr.supports || []).forEach(function (lv) {
        if (lv && isFinite(Number(lv.price))) texts.push(fmtPrice(lv.price, digits));
      });
    }
    var mc = measureCtx();
    mc.font = "700 10.5px " + MONO;
    var chipW = 0;
    texts.forEach(function (t) { chipW = Math.max(chipW, mc.measureText(t).width); });
    mc.font = "500 10.5px " + MONO;
    var axisW = 0;
    texts.forEach(function (t) {
      var v = Number(String(t).replace(/,/g, ""));
      if (isFinite(v)) axisW = Math.max(axisW, mc.measureText(fmtAxis(v, digits)).width);
    });
    var needChip = Math.ceil(chipW) + 10 + 6;  // 칩 좌우 패딩 10 + 우측 여백 2 + 플롯 간격 2 + 여유 2
    var needAxis = Math.ceil(axisW) + 6 + 3;   // 눈금 시작 6 + 우측 여백 3
    return Math.max(W < 500 ? 56 : 72, needChip, needAxis);
  }

  function layout() {
    var W = state.cssW, H = state.cssH;
    var padRight = rightGutter(W);
    var x0 = 8, x1 = W - padRight;
    var legendTop = 12;
    var y0 = W < 500 ? legendTop + 28 : 12;  // 모바일: 상단 배지 줄 아래에서 플롯 시작
    var axisH = 20;
    var volH = Math.max(34, Math.round(H * 0.14));
    var y1 = H - axisH - volH - 8;
    return {
      W: W, H: H, gutter: padRight, padRight: padRight, x0: x0, x1: x1, y0: y0, y1: y1, legendTop: legendTop,
      volTop: y1 + 8, volBottom: H - axisH, axisH: axisH,
      plotW: x1 - x0, plotH: y1 - y0
    };
  }

  function stepOf(vis, lay) { return lay.plotW / Math.max(1, vis.count); }

  function indexToX(idx, vis, lay) {
    return lay.x0 + (idx - vis.start + 0.5) * stepOf(vis, lay);
  }

  function fractionalIndexAt(x, vis, lay) {
    return vis.start + (x - lay.x0) / stepOf(vis, lay) - 0.5;
  }

  function buildScale(vis, lay) {
    var lo = Infinity, hi = -Infinity;
    for (var i = vis.start; i <= vis.end; i++) {
      var b = state.bars[i];
      if (b.l < lo) lo = b.l;
      if (b.h > hi) hi = b.h;
    }
    if (!isFinite(lo) || !isFinite(hi)) { lo = 0; hi = 1; }
    var raw = Math.max(hi - lo, hi * 0.001);
    var margin = raw * 0.42;
    var wave = currentWave();
    if (wave && wave.points) {
      wave.points.forEach(function (pt) {
        if (pt.idx >= vis.start && pt.idx <= vis.end) {
          lo = Math.min(lo, pt.price);
          hi = Math.max(hi, pt.price);
        }
      });
    }
    if (fibVisible()) {
      var f = fibData();
      if (f) {
        (f.levels || []).forEach(function (lv) {
          if (lv.kind === "retracement" && lv.price >= lo - margin && lv.price <= hi + margin) {
            lo = Math.min(lo, lv.price);
            hi = Math.max(hi, lv.price);
          }
          if (lv.kind === "extension" && state.mode === "fibo" && lv.price <= hi + raw * 0.32) {
            lo = Math.min(lo, lv.price);
            hi = Math.max(hi, lv.price);
          }
        });
      }
    }
    if (patternVisible()) {
      var pat = activePattern();
      if (pat) {
        var pts = [];
        if (pat.polygon) pts = pts.concat(pat.polygon);
        if (pat.points) pts = pts.concat(pat.points);
        if (pat.lines) pat.lines.forEach(function (ln) { pts.push(ln.from, ln.to); });
        if (pat.neckline) pts.push(pat.neckline.to);
        pts.forEach(function (pt) {
          if (pt.idx >= vis.start && pt.idx <= vis.end + 1) {
            lo = Math.min(lo, pt.price);
            hi = Math.max(hi, pt.price);
          }
        });
      }
    }
    var zones = (waveVisible() && state.analysis && state.analysis.reference_zones) || [];
    zones.forEach(function (zn) {
      if (zn.high >= lo - margin && zn.low <= hi + margin) {
        lo = Math.min(lo, zn.low);
        hi = Math.max(hi, zn.high);
      }
    });
    var sr = state.analysis && state.analysis.support_resistance;
    if (state.show.sr && sr) {
      (sr.resistances || []).concat(sr.supports || []).forEach(function (lv) {
        if (lv.price >= lo - margin && lv.price <= hi + margin) {
          lo = Math.min(lo, lv.price);
          hi = Math.max(hi, lv.price);
        }
      });
    }
    var pad = Math.max((hi - lo) * 0.07, (hi + lo) * 0.0002);
    return { lo: lo - pad, hi: hi + pad };
  }

  function priceToY(p, scale, lay) {
    var span = scale.hi - scale.lo || 1;
    return lay.y0 + (scale.hi - p) / span * lay.plotH;
  }

  /* ---------------------------------------------------------------- 캔버스 크기 */
  function fitCanvas() {
    var c = $("chartCanvas");
    if (!c) return;
    var rect = c.getBoundingClientRect();
    var w = Math.max(240, Math.round(rect.width));
    var h = Math.max(160, Math.round(rect.height));
    var dpr = Math.min(window.devicePixelRatio || 1, 2.5);
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
      c.width = Math.round(w * dpr);
      c.height = Math.round(h * dpr);
    }
    state.cssW = w;
    state.cssH = h;
    state.dpr = dpr;
  }

  /* ---------------------------------------------------------------- 공통 라벨 배치 */
  // 겹치면 위·아래로 비켜 배치하고, 캔버스 밖으로는 나가지 않게 자리를 제한한다.
  function placeLabel(ctx, text, x, y, opts) {
    opts = opts || {};
    var placed = opts.placed || [];
    var padX = opts.padX == null ? 9 : opts.padX;
    var th = opts.h || 16;
    var tw = ctx.measureText(text).width + padX;
    var preferAbove = !!opts.above;
    var gap = opts.gap == null ? 8 : opts.gap;
    var lay = opts.lay;
    var minX = opts.minX != null ? opts.minX : 2;
    var maxX = opts.maxX != null ? opts.maxX : (lay ? lay.x1 : state.cssW) - 2;
    var minY = opts.minY != null ? opts.minY : (lay ? lay.y0 + 2 : 2);
    var maxY = opts.maxY != null ? opts.maxY : (lay ? lay.y1 - 2 : state.cssH) - th;
    var aboveY = y - gap - th;
    var belowY = y + gap;
    var offsets = preferAbove
      ? [aboveY, belowY, aboveY - th - 2, belowY + th + 2, aboveY - th * 2 - 4, belowY + th * 2 + 4]
      : [belowY, aboveY, belowY + th + 2, aboveY - th - 2, belowY + th * 2 + 4, aboveY - th * 2 - 4];
    var chosen = null;
    for (var c = 0; c < offsets.length && !chosen; c++) {
      var bx = clamp(x - tw / 2, minX, Math.max(minX, maxX - tw));
      var by = clamp(offsets[c], minY, Math.max(minY, maxY));
      var box = { x: bx, y: by, w: tw, h: th };
      var hit = false;
      for (var j = 0; j < placed.length; j++) {
        if (boxOverlap(box, placed[j])) { hit = true; break; }
      }
      if (!hit) chosen = box;
    }
    if (!chosen) {
      chosen = {
        x: clamp(x - tw / 2, minX, Math.max(minX, maxX - tw)),
        y: clamp(preferAbove ? aboveY : belowY, minY, Math.max(minY, maxY)),
        w: tw, h: th
      };
    }
    placed.push(chosen);
    var bg = opts.bg || "rgba(11, 17, 32, 0.88)";
    ctx.fillStyle = bg;
    roundRect(ctx, chosen.x, chosen.y, chosen.w, chosen.h, opts.radius == null ? 5 : opts.radius);
    ctx.fill();
    if (opts.border) {
      ctx.strokeStyle = opts.border;
      ctx.lineWidth = opts.lineWidth || 1;
      roundRect(ctx, chosen.x, chosen.y, chosen.w, chosen.h, opts.radius == null ? 5 : opts.radius);
      ctx.stroke();
    }
    ctx.fillStyle = opts.color || "#e2e8f0";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, chosen.x + chosen.w / 2, chosen.y + chosen.h / 2 + 0.5);
    track(opts.kind || "label", chosen.x, chosen.y, chosen.w, chosen.h);
    return chosen;
  }

  // 우측 거터 가격 칩(현재가 · 지지/저항)의 자리를 먼저 잡는다 — 가격 눈금과 겹치면 눈금을 건너뛰고,
  // 칩끼리 겹치면 위로 비켜 놓는다.
  function planGutterChips(lay, scale) {
    var out = { price: null, sr: [], boxes: [] };
    var mc = measureCtx();
    var last = state.bars[state.bars.length - 1];
    if (last) {
      var cy = priceToY(last.c, scale, lay);
      if (cy >= lay.y0 && cy <= lay.y1) {
        var ptext = fmtPrice(last.c, state.priceDigits);
        mc.font = "700 10.5px " + MONO;
        var ptw = mc.measureText(ptext).width;
        var ppw = Math.ceil(ptw + 10);
        var ppx = lay.W - 2 - ppw;
        if (ppx < lay.x1 + 2) ppx = lay.x1 + 2;
        var ppy = clamp(Math.round(cy) - 9, lay.y0, lay.y1 - 18);
        out.price = { x: ppx, y: ppy, w: ppw, h: 18, text: ptext, tw: ptw };
        out.boxes.push({ x: ppx, y: ppy, w: ppw, h: 18 });
      }
    }
    var sr = state.show.sr ? (state.analysis && state.analysis.support_resistance) : null;
    if (sr) {
      var levels = (sr.resistances || []).concat(sr.supports || []);
      mc.font = "600 10px " + MONO;
      levels.forEach(function (lv) {
        var rec = null;
        var y = priceToY(lv.price, scale, lay);
        if (y >= lay.y0 && y <= lay.y1) {
          var priceText = fmtPrice(lv.price, state.priceDigits);
          var tw = mc.measureText(priceText).width;
          var pw = Math.ceil(tw + 8);
          var px = lay.x1 + 4;
          if (px + pw > lay.W - 2) px = Math.max(lay.x0, lay.W - 2 - pw);
          var py = clamp(Math.round(y) - 8, lay.y0, lay.y1 - 16);
          var tries = 0;
          while (tries < 5) {
            var clash = false;
            for (var g = 0; g < out.boxes.length; g++) {
              if (boxOverlap({ x: px, y: py, w: pw, h: 16 }, out.boxes[g])) { clash = true; break; }
            }
            if (!clash) break;
            py -= 17; tries++;
          }
          if (py >= lay.y0) {
            rec = { x: px, y: py, w: pw, h: 16, text: priceText, tw: tw, isR: lv.kind === "resistance" };
            out.boxes.push({ x: px, y: py, w: pw, h: 16 });
          }
        }
        out.sr.push(rec);
      });
    }
    return out;
  }

  /* ---------------------------------------------------------------- 그리기 */
  function draw() {
    var c = $("chartCanvas");
    if (!c) return;
    fitCanvas();
    var ctx = c.getContext("2d");
    if (!ctx) return;
    var lay = layout();
    ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
    ctx.clearRect(0, 0, lay.W, lay.H);
    if (!state.bars.length) return;

    var vis = visibleRange();
    var scale = buildScale(vis, lay);
    var step = stepOf(vis, lay);
    var compact = state.mode === "all";
    var placed = [];
    trackedLabels = [];
    chipDiag = null;
    var chips = planGutterChips(lay, scale);
    seedLegendBoxes(ctx, lay, placed);

    drawGrid(ctx, lay, vis, scale, chips);
    if (fibVisible()) drawFibonacci(ctx, lay, vis, scale, placed, compact);
    if (state.show.vp) drawVolumeProfile(ctx, lay, scale, placed, compact || state.mode === "wave");
    if (state.show.sr) drawSupportResistance(ctx, lay, scale, placed, compact, chips);
    drawVolume(ctx, lay, vis, step);
    drawCandles(ctx, lay, vis, scale, step);
    if (waveVisible() && state.analysis && state.analysis.reference_zones) {
      drawReferenceZones(ctx, lay, vis, scale, placed, compact);
    }
    if (waveVisible()) drawWave(ctx, lay, vis, scale, placed);
    if (patternVisible()) drawPattern(ctx, lay, vis, scale, placed, compact);
    drawPriceLine(ctx, lay, scale, chips.price);
    drawLegendChips(ctx, lay);
    drawCrosshair(ctx, lay, vis, scale, step);

    // 자동 진단: 캔버스 밖으로 나간 라벨 수(가격 라벨 잘림 0px 확인용)
    var clipped = trackedLabels.filter(function (l) {
      return l.x < -0.5 || l.y < -0.5 || l.x + l.w > lay.W + 0.5 || l.y + l.h > lay.H + 0.5;
    }).length;
    var pat = patternVisible() ? activePattern() : null;
    window.__CHART_DIAG__ = {
      canvasWidth: lay.W, canvasHeight: lay.H, labels: trackedLabels, clipped: clipped,
      clippedRight: trackedLabels.filter(function (l) { return l.x + l.w > lay.W + 0.5; }).length,
      padRight: lay.padRight, plotTop: lay.y0, priceChip: chipDiag,
      priceChipClippedPx: chipDiag ? Math.max(0, Math.round((chipDiag.textRight - (lay.W - 2)) * 100) / 100) : 0,
      mode: state.mode, waveShown: !!(waveVisible() && currentWave()), waveAlt: state.useAlt,
      fibShown: !!(fibVisible() && fibData()), patternShown: !!pat,
      patternKind: pat ? pat.kind : null, srShown: state.show.sr, vpShown: state.show.vp,
      refZonesShown: (waveVisible() && state.analysis && (state.analysis.reference_zones || []).length) || 0,
      rvolMaShown: !!(state.analysis && state.analysis.volume_attention && state.analysis.volume_attention.ma && state.analysis.volume_attention.ma.length),
      view: { count: state.view.count, end: state.view.end }
    };
  }

  function scheduleDraw() {
    if (state.raf) return;
    state.raf = window.requestAnimationFrame(function () {
      state.raf = 0;
      draw();
    });
  }

  function drawGrid(ctx, lay, vis, scale, chips) {
    ctx.lineWidth = 1;
    var ticks = 5;
    ctx.font = "500 10.5px " + MONO;
    ctx.textBaseline = "middle";
    for (var k = 0; k <= ticks; k++) {
      var p = scale.lo + (scale.hi - scale.lo) * (k / ticks);
      var y = Math.round(priceToY(p, scale, lay)) + 0.5;
      if (y < lay.y0 || y > lay.y1) continue;
      ctx.strokeStyle = C.grid;
      ctx.beginPath(); ctx.moveTo(lay.x0, y); ctx.lineTo(lay.x1, y); ctx.stroke();
      var text = fmtAxis(p, state.priceDigits);
      var tw = ctx.measureText(text).width;
      var tx = lay.x1 + 6;
      if (tx + tw > lay.W - 3) { tx = lay.W - 3 - tw; }
      if (tx < lay.x1 + 2) tx = lay.x1 + 2;
      // 가격 칩이 덮는 눈금은 숨긴다(칩 글자와 겹침 0건).
      var covered = false;
      if (chips) {
        for (var bi = 0; bi < chips.boxes.length; bi++) {
          if (boxOverlap({ x: tx, y: y - 6, w: tw, h: 12 }, chips.boxes[bi])) { covered = true; break; }
        }
      }
      if (covered) continue;
      ctx.fillStyle = C.axisText;
      ctx.textAlign = "left";
      ctx.fillText(text, tx, y);
      track("axis", tx, y - 6, tw, 12);
    }
    // 세로 시간 눈금
    var count = lay.W < 520 ? 4 : Math.min(6, Math.max(4, Math.round(lay.plotW / 110)));
    ctx.font = "500 10px " + MONO;
    var last = -1;
    for (var t = 0; t < count; t++) {
      var idx = Math.round(vis.start + (vis.count - 1) * (t / (count - 1)));
      if (idx === last) continue;
      last = idx;
      var b = state.bars[idx];
      if (!b || b.t == null) continue;
      var x = Math.round(indexToX(idx, vis, lay)) + 0.5;
      ctx.strokeStyle = "rgba(255,255,255,0.045)";
      ctx.beginPath(); ctx.moveTo(x, lay.y0); ctx.lineTo(x, lay.volBottom); ctx.stroke();
      var label = state.interval === "1d"
        ? fmtKstDateTime(b.t, true).slice(0, 10)
        : (state.interval === "1h" || state.interval === "4h" || state.interval === "30m"
          ? fmtKstDateTime(b.t, false) : fmtKstClock(b.t).slice(0, 5));
      var lw = ctx.measureText(label).width;
      var lx = x;
      ctx.textAlign = "center";
      if (lx - lw / 2 < lay.x0) { ctx.textAlign = "left"; lx = lay.x0; }
      else if (lx + lw / 2 > lay.x1) { ctx.textAlign = "right"; lx = lay.x1; }
      ctx.fillStyle = C.timeText;
      ctx.fillText(label, lx, lay.H - 9);
      track("time", ctx.textAlign === "center" ? lx - lw / 2 : (ctx.textAlign === "right" ? lx - lw : lx), lay.H - 16, lw, 12);
    }
  }

  function drawCandles(ctx, lay, vis, scale, step) {
    var cw = Math.max(1, Math.min(12, step * 0.62));
    ctx.save();
    ctx.beginPath();
    ctx.rect(lay.x0, lay.y0 - 2, lay.plotW, lay.plotH + 4);
    ctx.clip();
    for (var i = vis.start; i <= vis.end; i++) {
      var b = state.bars[i];
      var x = indexToX(i, vis, lay);
      var up = b.c >= b.o;
      var col = up ? C.up : C.down;
      var yH = priceToY(b.h, scale, lay);
      var yL = priceToY(b.l, scale, lay);
      ctx.strokeStyle = col;
      ctx.lineWidth = Math.max(1, Math.min(2, step * 0.12));
      ctx.beginPath();
      ctx.moveTo(x, yH);
      ctx.lineTo(x, yL);
      ctx.stroke();
      var yo = priceToY(b.o, scale, lay);
      var yc = priceToY(b.c, scale, lay);
      var top = Math.min(yo, yc);
      var bh = Math.max(1.1, Math.abs(yc - yo));
      ctx.fillStyle = up ? "rgba(52, 211, 153, 0.9)" : "rgba(251, 113, 133, 0.9)";
      if (step >= 2.2) {
        ctx.fillRect(x - cw / 2, top, cw, bh);
      } else {
        ctx.fillRect(x - 0.5, top, 1.4, bh);
      }
    }
    ctx.restore();
  }

  function drawVolume(ctx, lay, vis, step) {
    var vmax = 0;
    for (var i = vis.start; i <= vis.end; i++) vmax = Math.max(vmax, state.bars[i].v || 0);
    var va = state.analysis && state.analysis.volume_attention;
    var ma = (va && va.ma && va.ma.length === state.bars.length) ? va.ma : null;
    if (ma) {
      for (var m = vis.start; m <= vis.end; m++) vmax = Math.max(vmax, ma[m] || 0);
    }
    if (vmax <= 0) return;
    var hgt = lay.volBottom - lay.volTop;
    var bw = Math.max(1, Math.min(10, step * 0.6));
    ctx.save();
    ctx.beginPath();
    ctx.rect(lay.x0, lay.volTop, lay.plotW, hgt);
    ctx.clip();
    for (var j = vis.start; j <= vis.end; j++) {
      var b = state.bars[j];
      var x = indexToX(j, vis, lay);
      var h = Math.max(0.5, (b.v || 0) / vmax * (hgt - 2));
      ctx.fillStyle = b.c >= b.o ? C.upSoft : C.downSoft;
      ctx.fillRect(x - bw / 2, lay.volBottom - h, bw, h);
    }
    if (ma) {
      // 거래량 20봉 평균선 — 은은한 점선
      ctx.strokeStyle = C.vma;
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      var started = false;
      for (var k = vis.start; k <= vis.end; k++) {
        var xk = indexToX(k, vis, lay);
        var yk = lay.volBottom - Math.max(0.5, (ma[k] || 0) / vmax * (hgt - 2));
        if (!started) { ctx.moveTo(xk, yk); started = true; } else { ctx.lineTo(xk, yk); }
      }
      ctx.stroke();
      ctx.setLineDash([]);
    }
    ctx.restore();
    if (ma) {
      ctx.save();
      ctx.font = "500 9.5px " + MONO;
      ctx.fillStyle = "rgba(242, 201, 76, 0.72)";
      ctx.textAlign = "left";
      ctx.textBaseline = "top";
      ctx.fillText("거래량 20봉 평균", lay.x0 + 4, lay.volTop + 1);
      ctx.restore();
    }
  }

  /* ---------------------------------------------------------------- 피보나치 */
  function drawFibonacci(ctx, lay, vis, scale, placed, compact) {
    var f = fibData();
    if (!f) return;
    var sw = f.swing;
    var xStart = indexToX(sw.start_idx, vis, lay);
    var xEnd = indexToX(state.bars.length - 1, vis, lay);
    var left = clamp(xStart, lay.x0, lay.x1);
    var right = clamp(xEnd, lay.x0, lay.x1);
    if (right - left < 16) return;
    var byRatio = {};
    (f.levels || []).forEach(function (lv) { byRatio[lv.ratio] = lv; });
    function priceAt(k) { return byRatio[k] ? byRatio[k].price : null; }
    function yAt(k) { var p = priceAt(k); return p == null ? null : priceToY(p, scale, lay); }

    ctx.save();
    ctx.beginPath();
    ctx.rect(lay.x0, lay.y0, lay.plotW, lay.plotH);
    ctx.clip();

    var bandPairs = compact
      ? [[0.382, 0.618, C.fibGolden]]
      : [[0, 0.236, C.fibBand], [0.236, 0.382, "rgba(129,140,248,0.07)"], [0.382, 0.5, C.fibGolden],
         [0.5, 0.618, "rgba(129,140,248,0.17)"], [0.618, 0.786, "rgba(129,140,248,0.07)"], [0.786, 1.0, C.fibBand]];
    bandPairs.forEach(function (bp) {
      var y1 = yAt(bp[0]), y2 = yAt(bp[1]);
      if (y1 == null || y2 == null) return;
      var top = Math.min(y1, y2), bottom = Math.max(y1, y2);
      if (bottom < lay.y0 || top > lay.y1) return;
      ctx.fillStyle = bp[2];
      ctx.fillRect(left, Math.max(top, lay.y0), right - left, Math.min(bottom, lay.y1) - Math.max(top, lay.y0));
    });

    if (compact) {
      // 전체 모드: 0.382~0.618 황금 구간 밴드만 은은하게 그린다(수치 라벨은 피보나치 모드·요약 카드에서).
      [0.382, 0.618].forEach(function (k) {
        var y = yAt(k);
        if (y == null || y < lay.y0 || y > lay.y1) return;
        ctx.strokeStyle = "rgba(165, 180, 252, 0.5)";
        ctx.lineWidth = 1;
        ctx.setLineDash([4, 4]);
        ctx.beginPath(); ctx.moveTo(left, Math.round(y) + 0.5); ctx.lineTo(right, Math.round(y) + 0.5); ctx.stroke();
        ctx.setLineDash([]);
      });
      ctx.restore();
      return;
    }
    var ratios = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0];
    {
      [0, 1.0].forEach(function (k) {
        var y = yAt(k);
        if (y == null || y < lay.y0 || y > lay.y1) return;
        ctx.strokeStyle = "rgba(199, 210, 254, 0.45)";
        ctx.lineWidth = 1;
        ctx.setLineDash([]);
        ctx.beginPath(); ctx.moveTo(left, Math.round(y) + 0.5); ctx.lineTo(right, Math.round(y) + 0.5); ctx.stroke();
      });
    }
    ratios.forEach(function (k) {
      var lv = byRatio[k];
      if (!lv) return;
      var y = priceToY(lv.price, scale, lay);
      if (y < lay.y0 || y > lay.y1) return;
      var key = k === 0.5 || k === 0.618;
      ctx.strokeStyle = key ? "rgba(199, 210, 254, 0.95)" : "rgba(165, 180, 252, 0.62)";
      ctx.lineWidth = key ? 1.4 : 1;
      ctx.setLineDash(k === 0.5 ? [] : [5, 4]);
      ctx.beginPath(); ctx.moveTo(left, Math.round(y) + 0.5); ctx.lineTo(right, Math.round(y) + 0.5); ctx.stroke();
      ctx.setLineDash([]);
      ctx.font = "700 10px " + MONO;
      var text = lv.label + "  " + fmtAxis(lv.price, state.priceDigits);
      var tw = ctx.measureText(text).width + 10;
      var cx = clamp(right - 6 - tw / 2, lay.x0 + 2 + tw / 2, lay.x1 - 2 - tw / 2);
      placeLabel(ctx, text, cx, y, {
        placed: placed, above: true, gap: 4, h: 15, padX: 10,
        bg: key ? "rgba(30, 41, 59, 0.94)" : "rgba(11, 17, 32, 0.82)",
        border: key ? "rgba(199, 210, 254, 0.9)" : "rgba(165, 180, 252, 0.55)",
        color: key ? "#e0e7ff" : "#c7d2fe", kind: "fib", lay: lay, minX: lay.x0 + 2, maxX: lay.x1
      });
    });
    if (!compact) {
      var ext = byRatio[1.618];
      if (ext) {
        var ey = priceToY(ext.price, scale, lay);
        if (ey >= lay.y0 && ey <= lay.y1) {
          ctx.strokeStyle = C.fibExt;
          ctx.lineWidth = 1.2;
          ctx.setLineDash([6, 4]);
          ctx.beginPath(); ctx.moveTo(left, Math.round(ey) + 0.5); ctx.lineTo(right, Math.round(ey) + 0.5); ctx.stroke();
          ctx.setLineDash([]);
          ctx.font = "700 10px " + MONO;
          var et = "1.618 확장  " + fmtAxis(ext.price, state.priceDigits);
          var ew = ctx.measureText(et).width + 10;
          placeLabel(ctx, et, clamp(right - 6 - ew / 2, lay.x0 + 2 + ew / 2, lay.x1 - 2 - ew / 2), ey, {
            placed: placed, above: false, gap: 4, h: 15, padX: 10,
            bg: "rgba(66, 32, 6, 0.9)", border: "rgba(251, 191, 36, 0.85)", color: "#fde68a",
            kind: "fib", lay: lay, minX: lay.x0 + 2, maxX: lay.x1
          });
        }
      }
    }
    ctx.restore();
  }

  /* ---------------------------------------------------------------- 점선 참고 구간 */
  function drawReferenceZones(ctx, lay, vis, scale, placed, compact) {
    var zones = (state.analysis && state.analysis.reference_zones) || [];
    if (!zones.length) return;
    var rightIdx = state.bars.length - 1;
    ctx.save();
    ctx.beginPath();
    ctx.rect(lay.x0, lay.y0, lay.plotW, lay.plotH);
    ctx.clip();
    ctx.font = "700 10px " + SANS;
    zones.forEach(function (zn, zIdx) {
      if (compact && zIdx > 0) return;
      var xFrom = indexToX(zn.from_idx, vis, lay);
      var xTo = indexToX(rightIdx, vis, lay);
      var xl = clamp(xFrom, lay.x0 + 2, lay.x1);
      var w = xTo - xl;
      if (w < 12) return;
      var yHi = priceToY(zn.high, scale, lay);
      var yLo = priceToY(zn.low, scale, lay);
      if (yLo < lay.y0 || yHi > lay.y1) return;
      var top = clamp(yHi, lay.y0, lay.y1);
      var bottom = clamp(yLo, lay.y0, lay.y1);
      if (bottom - top < 2) return;
      ctx.fillStyle = C.zoneFill;
      ctx.fillRect(xl, top, w, bottom - top);
      ctx.strokeStyle = C.zone;
      ctx.lineWidth = 1;
      ctx.setLineDash([5, 4]);
      ctx.strokeRect(xl + 0.5, top + 0.5, w - 1, bottom - top - 1);
      ctx.setLineDash([]);
      var shortName = String(zn.name || "").split(" · ")[0].replace(" 참고 구간", "");
      var text = compact ? "참고 구간(예측 아님)" : shortName + " 참고 구간(예측 아님)";
      var tw = ctx.measureText(text).width + 10;
      var cx = clamp(xl + w - tw / 2 - 4, lay.x0 + 2 + tw / 2, lay.x1 - 2 - tw / 2);
      placeLabel(ctx, text, cx, top, {
        placed: placed, above: true, gap: 3, h: 15, padX: 10,
        bg: "rgba(30, 27, 75, 0.86)", border: C.zone, color: "#ddd6fe", kind: "zone",
        lay: lay, minX: lay.x0 + 2, maxX: lay.x1
      });
    });
    ctx.restore();
  }

  /* ---------------------------------------------------------------- 차트 패턴 */
  function drawPattern(ctx, lay, vis, scale, placed, compact) {
    var pat = activePattern();
    if (!pat) return;
    var color = C.pattern;
    var xOf = function (idx) { return indexToX(idx, vis, lay); };
    var yOf = function (p) { return priceToY(p, scale, lay); };
    ctx.save();
    ctx.beginPath();
    ctx.rect(lay.x0, lay.y0, lay.plotW, lay.plotH);
    ctx.clip();

    if (pat.polygon && pat.polygon.length >= 3) {
      ctx.beginPath();
      pat.polygon.forEach(function (pt, i) {
        var x = xOf(pt.idx), y = yOf(pt.price);
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.closePath();
      ctx.fillStyle = C.patternFill;
      ctx.fill();
      ctx.strokeStyle = "rgba(94, 234, 212, 0.5)";
      ctx.lineWidth = 1;
      ctx.stroke();
    }
    (pat.lines || []).forEach(function (ln) {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.7;
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.moveTo(xOf(ln.from.idx), yOf(ln.from.price));
      ctx.lineTo(xOf(ln.to.idx), yOf(ln.to.price));
      ctx.stroke();
    });
    if (pat.points && pat.points.length >= 2 && !(pat.lines && pat.lines.length)) {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.8;
      ctx.setLineDash([]);
      ctx.beginPath();
      pat.points.forEach(function (pt, i) {
        var x = xOf(pt.idx), y = yOf(pt.price);
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.stroke();
    }
    if (pat.neckline) {
      var nf = pat.neckline.from, nt = pat.neckline.to;
      ctx.strokeStyle = C.neck;
      ctx.lineWidth = 1.4;
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      ctx.moveTo(xOf(nf.idx), yOf(nf.price));
      ctx.lineTo(xOf(nt.idx), yOf(nt.price));
      ctx.stroke();
      ctx.setLineDash([]);
      if (!compact) {
        ctx.font = "700 10px " + MONO;
        var nText = "넥라인 " + fmtAxis(pat.neckline.level, state.priceDigits);
        var nw = ctx.measureText(nText).width + 10;
        var nx = clamp(xOf(nt.idx) - nw / 2 - 4, lay.x0 + 2 + nw / 2, lay.x1 - 2 - nw / 2);
        placeLabel(ctx, nText, nx, yOf(nt.price), {
          placed: placed, above: true, gap: 3, h: 15, padX: 10,
          bg: "rgba(76, 29, 43, 0.88)", border: C.neck, color: "#fecdd3", kind: "pattern",
          lay: lay, minX: lay.x0 + 2, maxX: lay.x1
        });
      }
    }
    // 꼭짓점 점 + 라벨 (전체 모드에서는 점만 찍고 라벨은 차트 패턴 모드에서 보여 준다)
    ctx.font = "700 11px " + SANS;
    if (!compact) (pat.labels || []).forEach(function (lb) {
      if (lb.idx < vis.start - 2 || lb.idx > vis.end + 2) return;
      var x = xOf(lb.idx), y = yOf(lb.price);
      if (x < lay.x0 - 4 || x > lay.x1 + 4) return;
      ctx.beginPath();
      ctx.arc(x, y, 3.4, 0, Math.PI * 2);
      ctx.fillStyle = "#0b1120";
      ctx.fill();
      ctx.lineWidth = 1.7;
      ctx.strokeStyle = color;
      ctx.stroke();
      if (lb.text) {
        placeLabel(ctx, lb.text, x, y, {
          placed: placed, above: lb.type === "high", gap: 7, h: 16, padX: 10,
          bg: "rgba(11, 17, 32, 0.88)", border: color, color: "#ccfbf1", kind: "pattern",
          lay: lay, minX: lay.x0 + 2, maxX: lay.x1
        });
      }
    });
    if (!compact) {
      var labeled = {};
      (pat.labels || []).forEach(function (lb) { labeled[lb.idx + ":" + lb.price] = true; });
      (pat.points || []).forEach(function (pt) {
        if (labeled[pt.idx + ":" + pt.price]) return;
        var x = xOf(pt.idx), y = yOf(pt.price);
        ctx.beginPath();
        ctx.arc(x, y, 2.8, 0, Math.PI * 2);
        ctx.fillStyle = "#0b1120";
        ctx.fill();
        ctx.lineWidth = 1.4;
        ctx.strokeStyle = color;
        ctx.stroke();
      });
    }
    ctx.restore();
  }

  /* ---------------------------------------------------------------- 엘리엇 파동 */
  function drawWave(ctx, lay, vis, scale, placed) {
    var wave = currentWave();
    if (!wave || !wave.points || wave.points.length < 2) return;
    var color = (state.useAlt && altWave()) ? C.waveAlt : C.wave;
    var pts = wave.points;
    ctx.save();
    ctx.beginPath();
    ctx.rect(lay.x0, lay.y0, lay.plotW, lay.plotH);
    ctx.clip();

    ctx.strokeStyle = color;
    ctx.lineWidth = 1.8;
    ctx.lineJoin = "round";
    ctx.globalAlpha = 0.95;
    ctx.beginPath();
    for (var i = 0; i < pts.length; i++) {
      var x = indexToX(pts[i].idx, vis, lay);
      var y = priceToY(pts[i].price, scale, lay);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.stroke();
    ctx.globalAlpha = 1;

    pts.forEach(function (pt) {
      var x = indexToX(pt.idx, vis, lay);
      var y = priceToY(pt.price, scale, lay);
      ctx.beginPath();
      ctx.arc(x, y, 3.2, 0, Math.PI * 2);
      ctx.fillStyle = "#0b1120";
      ctx.fill();
      ctx.lineWidth = 1.6;
      ctx.strokeStyle = color;
      ctx.stroke();
    });

    ctx.font = "700 11.5px " + MONO;
    pts.forEach(function (pt) {
      if (!pt.label) return;
      if (pt.idx < vis.start - 2 || pt.idx > vis.end + 2) return;
      var x = indexToX(pt.idx, vis, lay);
      var y = priceToY(pt.price, scale, lay);
      if (x < lay.x0 - 4 || x > lay.x1 + 4) return;
      placeLabel(ctx, pt.label, x, y, {
        placed: placed, above: pt.type === "high", gap: 7, h: 16, padX: 9,
        bg: "rgba(11, 17, 32, 0.86)", border: color, color: color, kind: "wave",
        lay: lay, minX: lay.x0 + 2, maxX: lay.x1
      });
    });
    ctx.restore();
  }

  /* ---------------------------------------------------------------- 지지·저항 */
  function drawSupportResistance(ctx, lay, scale, placed, compact, chips) {
    var sr = state.analysis && state.analysis.support_resistance;
    if (!sr) return;
    var levels = [];
    (sr.resistances || []).forEach(function (lv) { levels.push(lv); });
    (sr.supports || []).forEach(function (lv) { levels.push(lv); });
    if (!levels.length) return;

    ctx.save();
    ctx.font = "600 10px " + SANS;
    levels.forEach(function (lv, li) {
      var y = priceToY(lv.price, scale, lay);
      if (y < lay.y0 || y > lay.y1) return;
      var isR = lv.kind === "resistance";
      var col = isR ? C.resistance : C.support;
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1;
      ctx.strokeStyle = col;
      ctx.beginPath();
      ctx.moveTo(lay.x0, Math.round(y) + 0.5);
      ctx.lineTo(lay.x1, Math.round(y) + 0.5);
      ctx.stroke();
      ctx.setLineDash([]);

      // 왼쪽 안쪽 태그: "저항 · 4회" (전체 모드에서는 가격 칩만 남겨 깔끔하게)
      var tag = (isR ? "저항" : "지지") + " · " + (lv.touches || 1) + "회";
      ctx.font = "600 10px " + SANS;
      var tw = ctx.measureText(tag).width + 10;
      if (!compact) (function () {
        var box = { x: lay.x0 + 4, y: clamp(Math.round(y) - 19, lay.y0 + 2, lay.y1 - 16), w: tw, h: 15 };
        var offsets = [box.y, clamp(Math.round(y) + 4, lay.y0 + 2, lay.y1 - 16),
                       box.y - 17, clamp(Math.round(y) + 21, lay.y0 + 2, lay.y1 - 16)];
        for (var c = 0; c < offsets.length; c++) {
          var cand = { x: box.x, y: offsets[c], w: tw, h: 15 };
          var hit = false;
          for (var i = 0; i < placed.length; i++) { if (boxOverlap(cand, placed[i])) { hit = true; break; } }
          if (!hit) {
            placed.push(cand);
            ctx.fillStyle = "rgba(11, 17, 32, 0.76)";
            roundRect(ctx, cand.x, cand.y, cand.w, cand.h, 4);
            ctx.fill();
            ctx.strokeStyle = col;
            ctx.lineWidth = 1;
            ctx.stroke();
            ctx.fillStyle = isR ? "#fda4af" : "#6ee7b7";
            ctx.textAlign = "left";
            ctx.textBaseline = "middle";
            ctx.fillText(tag, cand.x + 5, cand.y + cand.h / 2 + 0.5);
            track("sr-tag", cand.x, cand.y, cand.w, cand.h);
            return;
          }
        }
      })();

      // 오른쪽 가격 칩(거터 안) — planGutterChips가 잡아 둔 자리(현재가 칩·다른 칩과 겹침 없음)
      var box = chips && chips.sr ? chips.sr[li] : null;
      if (!box) return;
      ctx.font = "600 10px " + MONO;
      ctx.fillStyle = isR ? "rgba(190, 24, 93, 0.62)" : "rgba(4, 120, 87, 0.68)";
      roundRect(ctx, box.x, box.y, box.w, 16, 4);
      ctx.fill();
      ctx.fillStyle = "#f8fafc";
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(box.text, box.x + (box.w - box.tw) / 2, box.y + 8.5);
      track("sr-price", box.x, box.y, box.w, 16);
    });
    ctx.restore();
  }

  function drawVolumeProfile(ctx, lay, scale, placed, compact) {
    var vp = state.analysis && state.analysis.volume_profile;
    if (!vp || !vp.bands || !vp.bands.length) return;
    var maxShare = 0;
    vp.bands.forEach(function (b) { maxShare = Math.max(maxShare, b.volume_share || 0); });
    if (maxShare <= 0) return;
    var maxW = lay.plotW * 0.40;
    ctx.save();
    ctx.font = "500 10px " + MONO;
    ctx.textBaseline = "middle";
    vp.bands.forEach(function (band) {
      var yHigh = priceToY(band.high, scale, lay);
      var yLow = priceToY(band.low, scale, lay);
      if (yLow < lay.y0 || yHigh > lay.y1) return;
      var top = clamp(yHigh, lay.y0, lay.y1);
      var bottom = clamp(yLow, lay.y0, lay.y1);
      var h = Math.max(2, bottom - top);
      var w = Math.max(18, maxW * (band.volume_share || 0) / maxShare);
      ctx.fillStyle = C.vpFill;
      ctx.strokeStyle = C.vpStroke;
      ctx.lineWidth = 1;
      roundRect(ctx, lay.x0 + 3, top, w, h, 3);
      ctx.fill();
      ctx.stroke();
      if (compact) return;
      var text = "매물대 " + fmtAxis(band.low, state.priceDigits) + "–" + fmtAxis(band.high, state.priceDigits)
        + " · " + Math.round((band.volume_share || 0) * 100) + "%";
      var tw = ctx.measureText(text).width;
      var tx = lay.x0 + 3 + w + 6;
      if (tx + tw > lay.x1 - 4) {
        tx = lay.x0 + 3 + w - tw - 6;
        if (tx < lay.x0 + 6) { tx = lay.x0 + 6; }
      }
      var ty = top + h / 2;
      if (h < 12) ty = top + h + 8 > lay.y1 ? top - 4 : top + h + 8;
      if (ty < lay.y0 + 6) ty = lay.y0 + 6;
      if (ty > lay.y1 - 6) ty = lay.y1 - 6;
      ctx.fillStyle = "rgba(11, 17, 32, 0.55)";
      ctx.fillRect(tx - 3, ty - 7, tw + 6, 14);
      ctx.fillStyle = C.vpText;
      ctx.textAlign = "left";
      ctx.fillText(text, tx, ty + 0.5);
      track("vp", tx - 3, ty - 7, tw + 6, 14);
    });
    ctx.restore();
  }

  function drawPriceLine(ctx, lay, scale, chip) {
    var last = state.bars[state.bars.length - 1];
    if (!last) return;
    var price = last.c;
    var y = priceToY(price, scale, lay);
    if (y < lay.y0 || y > lay.y1) return;
    ctx.save();
    ctx.setLineDash([2, 3]);
    ctx.strokeStyle = C.priceLine;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(lay.x0, Math.round(y) + 0.5);
    ctx.lineTo(lay.x1, Math.round(y) + 0.5);
    ctx.stroke();
    ctx.setLineDash([]);
    if (!chip) { ctx.restore(); return; }
    ctx.font = "700 10.5px " + MONO;
    ctx.fillStyle = "#f2c94c";
    roundRect(ctx, chip.x, chip.y, chip.w, chip.h, 4);
    ctx.fill();
    ctx.fillStyle = C.chipText;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    var textX = chip.x + (chip.w - chip.tw) / 2;
    ctx.fillText(chip.text, textX, chip.y + 9.5);
    track("price", chip.x, chip.y, chip.w, chip.h);
    chipDiag = { x: chip.x, y: chip.y, w: chip.w, h: chip.h, text: chip.text,
                 textW: Math.round(chip.tw * 100) / 100, textX: Math.round(textX * 100) / 100,
                 textRight: Math.round((textX + chip.tw) * 100) / 100 };
    ctx.restore();
  }

  function legendChipLayout(ctx, lay) {
    var chips = [];
    var wave = currentWave();
    if (wave) {
      var isAlt = state.useAlt && altWave();
      chips.push({ text: isAlt ? "다른 셈" : "기본 셈", color: isAlt ? C.waveAlt : C.wave });
    }
    if (fibVisible() && fibData()) chips.push({ text: "피보나치", color: C.fib });
    if (patternVisible() && activePattern()) chips.push({ text: activePattern().kind_label, color: C.pattern });
    ctx.save();
    ctx.font = "700 10.5px " + SANS;
    var x = lay.x0 + 4, y = (lay.legendTop == null ? lay.y0 : lay.legendTop) + 2;
    var out = [];
    chips.forEach(function (ch) {
      var tw = ctx.measureText(ch.text).width + 14;
      if (x + tw > lay.x1 - 4) return;
      out.push({ text: ch.text, color: ch.color, x: x, y: y, w: tw });
      x += tw + 4;
    });
    ctx.restore();
    return out;
  }

  function seedLegendBoxes(ctx, lay, placed) {
    var layoutChips = legendChipLayout(ctx, lay);
    layoutChips.forEach(function (ch) {
      placed.push({ x: ch.x - 2, y: ch.y - 2, w: ch.w + 4, h: 22 });
    });
  }

  function drawLegendChips(ctx, lay) {
    var layoutChips = legendChipLayout(ctx, lay);
    ctx.save();
    ctx.font = "700 10.5px " + SANS;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    layoutChips.forEach(function (ch) {
      ctx.fillStyle = "rgba(11, 17, 32, 0.78)";
      roundRect(ctx, ch.x, ch.y, ch.w, 18, 9);
      ctx.fill();
      ctx.strokeStyle = ch.color;
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.fillStyle = ch.color;
      ctx.fillText(ch.text, ch.x + 7, ch.y + 11.5);
      track("legend", ch.x, ch.y, ch.w, 18);
    });
    ctx.restore();
  }

  function drawCrosshair(ctx, lay, vis, scale, step) {
    var hv = state.hover;
    if (!hv || hv.x < lay.x0 || hv.x > lay.x1 || hv.y < lay.y0 || hv.y > lay.volBottom) return;
    var idx = clamp(Math.round(fractionalIndexAt(hv.x, vis, lay)), vis.start, vis.end);
    var x = Math.round(indexToX(idx, vis, lay)) + 0.5;
    ctx.save();
    ctx.setLineDash([3, 3]);
    ctx.strokeStyle = C.crosshair;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, lay.y0);
    ctx.lineTo(x, lay.volBottom);
    ctx.stroke();
    if (hv.y <= lay.y1) {
      var y = Math.round(hv.y) + 0.5;
      ctx.beginPath();
      ctx.moveTo(lay.x0, y);
      ctx.lineTo(lay.x1, y);
      ctx.stroke();
      ctx.setLineDash([]);
      var span = scale.hi - scale.lo || 1;
      var p = scale.hi - (y - lay.y0) / lay.plotH * span;
      var text = fmtPrice(p, state.priceDigits);
      ctx.font = "600 10px " + MONO;
      var tw = ctx.measureText(text).width + 8;
      var px = Math.max(lay.x1 + 2, lay.W - 2 - tw);
      ctx.fillStyle = "rgba(226, 232, 240, 0.92)";
      roundRect(ctx, px, clamp(y - 8, lay.y0, lay.y1 - 16), tw, 16, 4);
      ctx.fill();
      ctx.fillStyle = "#0b1120";
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(text, px + 4, y + 0.5);
      track("crosshair", px, y - 8, tw, 16);
    }
    ctx.restore();
  }

  /* ---------------------------------------------------------------- 읽기 표시 */
  function setReadout(idx) {
    var el = $("chartReadout");
    if (!el) return;
    if (idx == null || !state.bars[idx]) {
      el.innerHTML = '차트를 움직이면 봉별 시가·고가·저가·종가·거래량을 보여 줍니다.<span class="ro-guide"> · 드래그 이동 · 휠 확대 · 자동 맞춤으로 초기화</span>';
      return;
    }
    var b = state.bars[idx];
    var up = b.c >= b.o;
    var cls = up ? "ro-up" : "ro-down";
    var parts = [
      "<b>" + fmtKstDateTime(b.t, true) + " KST</b>",
      "시 " + fmtPrice(b.o),
      "고 " + fmtPrice(b.h),
      "저 " + fmtPrice(b.l),
      "종 <span class=\"" + cls + "\">" + fmtPrice(b.c) + "</span>",
      "거래량 " + Number(b.v || 0).toLocaleString("en-US", { maximumFractionDigits: 2 })
    ];
    var va = state.analysis && state.analysis.volume_attention;
    if (va && va.ma && va.ma[idx] > 0) {
      parts.push("20봉 평균 대비 " + (Number(b.v || 0) / va.ma[idx]).toFixed(2) + "×");
    }
    el.innerHTML = parts.join(" · ");
  }

  /* ---------------------------------------------------------------- DOM 갱신 */
  function updateTabsDom() {
    SYMBOL_KEYS.forEach(function (sym) {
      var q = state.quotes[sym];
      var pEl = document.querySelector('[data-price-for="' + sym + '"]');
      var cEl = document.querySelector('[data-chg-for="' + sym + '"]');
      if (pEl) pEl.textContent = q ? fmtPrice(q.price, digitsFor(q.price)) : "—";
      // v101 — 실시간 스트림이 24시간 등락률(change24_pct)을 주면 그 값을, 아니면 서버 창 구간 값을 보여 준다.
      var chg = q ? (q.change24_pct != null ? q.change24_pct : q.change_pct) : null;
      if (cEl) {
        if (chg != null && isFinite(Number(chg))) {
          cEl.textContent = (chg >= 0 ? "+" : "") + Number(chg).toFixed(2) + "%";
          cEl.className = "chart-symbol-chg " + (chg >= 0 ? "is-up" : "is-down");
        } else {
          cEl.textContent = "—";
        }
      }
    });
    document.querySelectorAll(".chart-symbol").forEach(function (btn) {
      btn.setAttribute("aria-selected", btn.getAttribute("data-symbol") === state.symbol ? "true" : "false");
    });
    document.querySelectorAll(".chart-tf").forEach(function (btn) {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-interval") === state.interval ? "true" : "false");
    });
    document.querySelectorAll(".chart-mode").forEach(function (btn) {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-mode") === state.mode ? "true" : "false");
    });
    var sr = $("toggleSr"), vp = $("toggleVp");
    if (sr) sr.setAttribute("aria-pressed", state.show.sr ? "true" : "false");
    if (vp) vp.setAttribute("aria-pressed", state.show.vp ? "true" : "false");
  }

  function updateQuoteDom(kline) {
    if (!kline) return;
    var d = state.priceDigits;
    var q = state.quotes[state.symbol];
    // v101 — 현재가 헤드라인은 실시간 스트림이 갱신한 값을 우선 쓴다(서버 12초 폴링 값이 덮지 않게).
    var price = q && q.price != null ? q.price : kline.price;
    var priceEl = $("chartQuotePrice");
    var chgEl = $("chartQuoteChg");
    if (priceEl) priceEl.textContent = fmtPrice(price, d);
    if (chgEl) {
      var chg = Number(kline.change_pct || 0);
      chgEl.textContent = (chg >= 0 ? "+" : "") + chg.toFixed(2) + "% · " + (kline.count || KLINE_LIMIT) + "봉 구간";
      chgEl.className = "chart-quote-chg " + (chg >= 0 ? "is-up" : "is-down");
    }
    var nameEl = $("chartQuoteName");
    if (nameEl) nameEl.textContent = symbolLabel(state.symbol) + " · " + (INTERVAL_LABEL[state.interval] || state.interval);
    var asofEl = $("chartQuoteAsof");
    if (asofEl) {
      asofEl.textContent = "시세 기준 " + isoToClock(kline.as_of) + " KST" + (kline.stale ? " · 지연된 값" : "");
    }
    rtUpdateBadge();
    var upd = $("chartUpdated");
    // 실시간 스트림이 붙어 있으면 갱신 시각은 틱마다 rtFlush 가 찍는다.
    if (upd && !RT.wsOpen) upd.textContent = "갱신 " + fmtKstClock(Date.now()) + " KST";
    var pollEcho = $("chartPollEcho");
    if (pollEcho && kline.poll_seconds) pollEcho.textContent = String(kline.poll_seconds);
  }

  function setText(id, value) {
    var el = $(id);
    if (el) el.textContent = value == null ? "" : String(value);
  }

  function setCard(id, value, sub, cls) {
    var card = $(id);
    if (!card) return;
    var vEl = card.querySelector(".sum-value");
    var sEl = card.querySelector(".sum-sub");
    if (vEl) vEl.textContent = value == null ? "—" : String(value);
    if (sEl) sEl.textContent = sub == null ? "" : String(sub);
    card.classList.remove("is-warn", "is-good", "is-alt");
    if (cls) card.classList.add(cls);
  }

  function setAltButtons() {
    var hasAlt = !!altWave();
    var label = state.useAlt ? "기본 셈으로 보기" : "다른 셈 보기";
    ["altCountBtn", "evidenceAltBtn"].forEach(function (id) {
      var btn = $(id);
      if (!btn) return;
      btn.disabled = !hasAlt;
      btn.setAttribute("aria-pressed", state.useAlt ? "true" : "false");
      btn.textContent = hasAlt ? label : "다른 셈 없음";
    });
  }

  function updateSummaryDom() {
    var a = state.analysis;
    var pill = $("chartStatusPill");
    var text = $("chartSummaryText");
    var note = $("chartCountNote");
    if (pill) {
      pill.classList.remove("is-warn", "is-none");
      if (!a) { pill.textContent = "파동 계산 중"; }
      else if (a.status === "ok") { pill.textContent = "파동 셈 있음"; }
      else if (a.status === "no_valid_wave") { pill.classList.add("is-warn"); pill.textContent = "규칙 통과 셈 없음"; }
      else { pill.classList.add("is-none"); pill.textContent = "스윙 부족"; }
    }
    var wave = currentWave();
    if (text) {
      if (wave) text.textContent = (state.useAlt && altWave() ? "다른 셈 — " : "") + wave.summary;
      else if (a) text.textContent = a.status_message || "파동을 표시할 셈이 없습니다.";
      else text.textContent = "캔들을 불러와 규칙 기반 계산을 준비하고 있습니다.";
    }
    if (note) {
      if (wave && state.useAlt && altWave()) { note.textContent = "다른 셈 보기 중 · 대안 셈"; note.classList.add("is-alt"); }
      else if (wave) { note.textContent = "기본 셈"; note.classList.remove("is-alt"); }
      else { note.textContent = ""; note.classList.remove("is-alt"); }
    }
    setAltButtons();
    updateCards();
  }

  function updateCards() {
    var a = state.analysis;
    if (!a) return;
    // 1) 파동
    var wave = (state.useAlt && altWave()) ? altWave() : primaryWave();
    if (wave) {
      var m = wave.metrics || {};
      setCard("sumWave", (state.useAlt && altWave() ? "다른 셈 · " : "") + wave.stage,
        wave.direction_label + " 5파 · 3파 " + Number(m.wave3_vs_wave1 || 0).toFixed(2) + "배 · 4파 되돌림 "
        + Number(m.wave4_retrace_pct || 0).toFixed(1) + "%",
        wave.direction === "up" ? "is-good" : "");
    } else {
      setCard("sumWave", a.status === "no_valid_wave" ? "규칙 통과 셈 없음" : "스윙 부족",
        a.status === "no_valid_wave" ? "엘리엇 규칙 3가지 모두 통과한 셈 없음" : "스윙 고점·저점이 부족합니다",
        a.status === "no_valid_wave" ? "is-warn" : "");
    }
    // 2) 피보나치
    var f = fibData();
    if (f) {
      var k5 = f.key_levels ? f.key_levels["0.5"] : null;
      var k618 = f.key_levels ? f.key_levels["0.618"] : null;
      setCard("sumFibo", k618 != null ? "0.618 · " + fmtPrice(k618) : "—",
        (k5 != null ? "0.5 · " + fmtPrice(k5) + " · " : "") + f.swing.direction_label + " 스윙 · 현재 "
        + Number(f.current_retrace_pct || 0).toFixed(1) + "% 되돌림");
    } else {
      setCard("sumFibo", "—", "피보나치를 계산할 캔들이 부족합니다", "is-warn");
    }
    // 3) 패턴
    var pd = patternData();
    if (pd && pd.status === "ok" && pd.patterns.length) {
      var pat = activePattern();
      setCard("sumPattern", pat.kind_label,
        "신뢰도 " + Number(pat.confidence).toFixed(0) + (pd.count > 1 ? " · " + pd.count + "개 중 " + (clamp(state.patternIndex, 0, pd.patterns.length - 1) + 1) + "번째" : ""),
        "is-good");
    } else {
      setCard("sumPattern", "패턴 없음", pd ? "현재 구간 뚜렷한 패턴 없음" : "—", "is-warn");
    }
    // 4) 지지·저항
    var sr = a.support_resistance || {};
    var rs = sr.resistances || [], ss = sr.supports || [];
    if (rs.length || ss.length) {
      setCard("sumSr", rs.length ? "저항 " + fmtPrice(rs[0].price) : "저항 —",
        (ss.length ? "지지 " + fmtPrice(ss[0].price) + " · " : "") + "레벨 " + (rs.length + ss.length) + "개 (피벗 " + (ss[0] ? ss[0].touches : (rs[0] ? rs[0].touches : 0)) + "회 닿음)");
    } else {
      setCard("sumSr", "—", "잡히는 피벗 지지·저항이 없습니다", "is-warn");
    }
    // 5) 매물대
    var vp = a.volume_profile || {};
    var bands = vp.bands || [];
    if (bands.length) {
      var topBand = bands.slice().sort(function (x, y) { return (y.volume_share || 0) - (x.volume_share || 0); })[0];
      setCard("sumVp", fmtAxis(topBand.low, state.priceDigits) + "–" + fmtAxis(topBand.high, state.priceDigits),
        "상위 30% 중 " + (Number(topBand.volume_share || 0) * 100).toFixed(1) + "% · POC "
        + (vp.poc ? fmtPrice(vp.poc.price) : "—"));
    } else {
      setCard("sumVp", "—", "거래량 분포를 계산할 캔들이 부족합니다");
    }
    // 6) 거래량 주목도(RVOL)
    var va = a.volume_attention;
    if (va && va.ok) {
      setCard("sumRvol", va.label,
        "3봉 평균 ÷ 20봉 평균" + (va.rvol_last != null ? " · 최근 봉 " + Number(va.rvol_last).toFixed(2) + "×" : ""),
        va.level === "surge" ? "is-good" : (va.level === "quiet" ? "" : ""));
    } else {
      setCard("sumRvol", "—", "거래량이 0이라 배수를 계산하지 못했습니다");
    }
  }

  function setEmpty(message, showRetry) {
    var box = $("chartEmpty");
    if (!box) return;
    if (!message) { box.hidden = true; return; }
    $("chartEmptyMsg").textContent = message;
    $("chartRetry").hidden = !showRetry;
    box.hidden = false;
  }

  /* ---------------------------------------------------------------- 근거 보기 */
  function li(cls) { var el = document.createElement("li"); if (cls) el.className = cls; return el; }

  function emptyLi(text) {
    var item = li("evidence-empty");
    item.textContent = text;
    return item;
  }

  function markOf(status) {
    return status === "pass" ? "✓" : (status === "fail" ? "✕" : "·");
  }

  function fillChecks(listEl, checks, emptyText) {
    if (!listEl) return;
    listEl.innerHTML = "";
    if (!checks || !checks.length) {
      listEl.appendChild(emptyLi(emptyText || "표시할 체크 항목이 없습니다."));
      return;
    }
    checks.forEach(function (chk) {
      var item = li();
      var mark = document.createElement("span");
      mark.className = "chk-mark " + (chk.status === "pass" ? "pass" : (chk.status === "fail" ? "fail" : "info"));
      mark.textContent = markOf(chk.status);
      mark.setAttribute("aria-label", chk.status === "pass" ? "규칙 통과" : (chk.status === "fail" ? "규칙 위반" : "측정값"));
      var body = document.createElement("span");
      var rule = document.createElement("span");
      rule.className = "chk-rule";
      rule.textContent = chk.rule || "";
      var det = document.createElement("span");
      det.className = "chk-detail";
      det.textContent = chk.detail || "";
      body.appendChild(rule);
      body.appendChild(det);
      item.appendChild(mark);
      item.appendChild(body);
      listEl.appendChild(item);
    });
  }

  function fillLevels(listEl, sr, currentPrice) {
    if (!listEl) return;
    listEl.innerHTML = "";
    var items = [];
    (sr.resistances || []).forEach(function (lv) { items.push(lv); });
    (sr.supports || []).forEach(function (lv) { items.push(lv); });
    if (!items.length) {
      listEl.appendChild(emptyLi("현재가 위·아래로 잡히는 피벗 지지·저항이 없습니다."));
      return;
    }
    items.forEach(function (lv) {
      var item = li();
      var name = document.createElement("span");
      name.className = "lvl-name " + (lv.kind === "resistance" ? "is-r" : "is-s");
      name.textContent = lv.kind === "resistance" ? "저항" : "지지";
      var price = document.createElement("span");
      price.className = "lvl-price";
      price.textContent = fmtPrice(lv.price, state.priceDigits);
      var meta = document.createElement("span");
      meta.className = "lvl-meta";
      meta.textContent = (lv.touches || 1) + "회 · " + (lv.pct_from_price >= 0 ? "+" : "") + Number(lv.pct_from_price || 0).toFixed(2) + "%";
      item.appendChild(name);
      item.appendChild(price);
      item.appendChild(meta);
      listEl.appendChild(item);
    });
  }

  function buildEvidence() {
    var a = state.analysis;
    var kicker = $("evidenceKicker");
    if (kicker) kicker.textContent = symbolLabel(state.symbol) + " · " + (INTERVAL_LABEL[state.interval] || state.interval) + " · 수치 근거";
    setAltButtons();
    if (!a) return;

    /* ---- 탭 1: 파동 ---- */
    var wave = (state.useAlt && altWave()) ? altWave() : primaryWave();
    var stage = $("evidenceStage");
    if (stage) {
      stage.className = "chart-status-pill" + (a.status === "ok" ? "" : (a.status === "no_valid_wave" ? " is-warn" : " is-none"));
      stage.textContent = wave ? (state.useAlt && altWave() ? "다른 셈 · " + wave.stage : wave.stage) : (a.status_label || "—");
    }
    setText("evidenceSummary", wave ? ((state.useAlt && altWave() ? "다른 셈 — " : "") + wave.summary) : (a.status_message || ""));
    fillChecks($("evidenceChecks"), wave ? wave.checks : [],
      "규칙을 통과한 셈이 없어 체크리스트가 없습니다. 지지·저항·매물대는 '지지·저항·매물대' 탭에 그대로 표시합니다.");
    var zonesUl = $("evidenceZones");
    if (zonesUl) {
      zonesUl.innerHTML = "";
      var zones = a.reference_zones || [];
      if (!zones.length) {
        zonesUl.appendChild(emptyLi("파동 셈이 있을 때만 점선 참고 구간을 계산합니다."));
      }
      zones.forEach(function (zn) {
        var item = li();
        var nm = document.createElement("span");
        nm.className = "zone-name";
        nm.textContent = zn.name;
        var rg = document.createElement("span");
        rg.className = "zone-range";
        rg.textContent = fmtPrice(zn.low, state.priceDigits) + " ~ " + fmtPrice(zn.high, state.priceDigits);
        var nt = document.createElement("span");
        nt.className = "zone-note";
        nt.textContent = zn.note + (zn.anchor ? " · " + zn.anchor : " · 매물대·지지/저항과 겹치는 구간 없음");
        item.appendChild(nm);
        item.appendChild(rg);
        item.appendChild(nt);
        zonesUl.appendChild(item);
      });
    }

    /* ---- 탭 2: 피보나치 ---- */
    var f = fibData();
    setText("fiboSummary", f ? f.summary : "피보나치를 계산할 캔들이 부족합니다.");
    setText("fiboCriteria", f ? f.criteria : "");
    setText("fiboDisclaimer", f ? (f.disclaimer || "") : "");
    var fiboSwing = $("fiboSwing");
    if (fiboSwing) {
      fiboSwing.innerHTML = "";
      if (f) {
        var sw = f.swing;
        [["고점", sw.high, "is-r"], ["저점", sw.low, "is-s"]].forEach(function (row) {
          var item = li();
          var nm = document.createElement("span");
          nm.className = "lvl-name " + row[2];
          nm.textContent = row[0];
          var pr = document.createElement("span");
          pr.className = "lvl-price";
          pr.textContent = fmtPrice(row[1].price, state.priceDigits);
          var mt = document.createElement("span");
          mt.className = "lvl-meta";
          mt.textContent = (row[1].time ? String(row[1].time).slice(5, 16).replace("T", " ") : "—") + " · 봉 #" + row[1].idx;
          item.appendChild(nm); item.appendChild(pr); item.appendChild(mt);
          fiboSwing.appendChild(item);
        });
        var metaItem = li();
        var mn = document.createElement("span");
        mn.className = "lvl-name";
        mn.textContent = "스윙 구간";
        var mp = document.createElement("span");
        mp.className = "lvl-price";
        mp.textContent = sw.direction_label + " · " + sw.bars + "봉 · +" + Number(sw.amplitude_pct).toFixed(2) + "%";
        var mm = document.createElement("span");
        mm.className = "lvl-meta";
        mm.textContent = "폭 " + fmtPrice(sw.amplitude, state.priceDigits) + " · 현재 " + Number(f.current_retrace_pct).toFixed(1) + "% 되돌림";
        metaItem.appendChild(mn); metaItem.appendChild(mp); metaItem.appendChild(mm);
        fiboSwing.appendChild(metaItem);
      } else {
        fiboSwing.appendChild(emptyLi("—"));
      }
    }
    var fiboLevels = $("fiboLevels");
    if (fiboLevels) {
      fiboLevels.innerHTML = "";
      if (f && f.levels && f.levels.length) {
        f.levels.forEach(function (lv) {
          var item = li(lv.is_key ? "is-key" : (lv.kind === "extension" ? "is-ext" : ""));
          var rt = document.createElement("span");
          rt.className = "fib-ratio";
          rt.textContent = lv.label + (lv.kind === "extension" ? " 확장" : "");
          var pr = document.createElement("span");
          pr.className = "fib-price";
          pr.textContent = fmtPrice(lv.price, state.priceDigits);
          var mt = document.createElement("span");
          mt.className = "fib-meta";
          mt.textContent = (lv.pct_from_price >= 0 ? "+" : "") + Number(lv.pct_from_price).toFixed(2) + "%" + (lv.note ? " · " + lv.note : "");
          item.appendChild(rt); item.appendChild(pr); item.appendChild(mt);
          fiboLevels.appendChild(item);
        });
      } else {
        fiboLevels.appendChild(emptyLi("—"));
      }
    }

    /* ---- 탭 3: 패턴 ---- */
    var pd = patternData();
    var pList = $("patternList");
    var pCount = $("evidencePatternCount");
    var pSummary = $("patternSummary");
    var pDetail = $("patternDetailBlock");
    if (pList) {
      pList.innerHTML = "";
      if (pd && pd.status === "ok" && pd.patterns.length) {
        pd.patterns.forEach(function (pat, idx) {
          var btn = document.createElement("button");
          btn.type = "button";
          btn.className = "pattern-pick";
          btn.setAttribute("aria-pressed", idx === clamp(Number(state.patternIndex) || 0, 0, pd.patterns.length - 1) ? "true" : "false");
          btn.appendChild(document.createTextNode(pat.kind_label + " "));
          var sp = document.createElement("span");
          sp.textContent = Number(pat.confidence).toFixed(0);
          btn.appendChild(sp);
          btn.addEventListener("click", function () {
            state.patternIndex = idx;
            if (state.mode === "wave" || state.mode === "fibo") setMode("pattern", true);
            buildEvidence();
            scheduleDraw();
          });
          pList.appendChild(btn);
        });
      }
    }
    if (pCount) {
      pCount.className = "chart-status-pill" + (pd && pd.status === "ok" ? "" : " is-warn");
      pCount.textContent = pd && pd.status === "ok" ? pd.count + "개 탐지" : "패턴 없음";
    }
    var pat = activePattern();
    if (pat) {
      setText("patternSummary", pat.summary);
      fillChecks($("patternChecks"), pat.checks, "패턴 근거가 없습니다.");
      if (pDetail) pDetail.hidden = false;
    } else {
      setText("patternSummary", (pd && pd.message) || "현재 구간 뚜렷한 패턴 없음");
      fillChecks($("patternChecks"), [], "탐지된 패턴이 없어 억지로 그리지 않았습니다. 삼각수렴·쌍바닥/쌍봉·헤드앤숄더·채널/쐐기의 피벗 조건을 모두 통과한 형태가 없습니다.");
      if (pDetail) pDetail.hidden = false;
    }
    setText("patternDisclaimer", (pd && pd.disclaimer) || "패턴은 지난 캔들의 피벗·추세선으로 판정한 참고 형태이며, 이후 가격 방향을 예측하지 않습니다.");

    /* ---- 탭 4: 지지·저항·매물대·거래량 주목도 ---- */
    var sr = a.support_resistance || {};
    fillLevels($("evidenceLevels"), sr, a.current_price);
    var bandsUl = $("evidenceBands");
    var vp = a.volume_profile || {};
    if (bandsUl) {
      bandsUl.innerHTML = "";
      var bl = vp.bands || [];
      if (!bl.length) bandsUl.appendChild(emptyLi("거래량 분포를 계산할 캔들이 부족합니다."));
      bl.forEach(function (band) {
        var item = li();
        var range = document.createElement("span");
        range.className = "band-range";
        range.textContent = fmtPrice(band.low, state.priceDigits) + " – " + fmtPrice(band.high, state.priceDigits);
        var meta = document.createElement("span");
        meta.className = "band-meta";
        meta.textContent = (Number(band.volume_share || 0) * 100).toFixed(1) + "% · " + (band.bin_count || 0) + "칸";
        item.appendChild(range);
        item.appendChild(meta);
        bandsUl.appendChild(item);
      });
    }
    setText("evidencePoc", vp.poc
      ? "최대 거래량 가격대 " + fmtPrice(vp.poc.price, state.priceDigits) + " (" + (Number(vp.poc.volume_share || 0) * 100).toFixed(1) + "%) · 상위 "
        + Math.round((vp.share || 0.3) * 100) + "% 가격대까지 " + (Number(vp.share_covered || 0) * 100).toFixed(1) + "% 포착 · 최근 "
        + (vp.bar_count || 0) + "봉"
      : "");
    var va = a.volume_attention;
    setText("evidenceRvol", va && va.label ? va.label : "—");
    setText("evidenceRvolDetail", va ? (va.detail + " · " + (va.basis || "") + " 기준, 거래량 막대의 점선이 " + (va.period || 20) + "봉 평균선입니다.") : "");

    var discText = a.disclaimer || "이 차트의 캔들로 규칙 기반 코드가 계산한 참고 값입니다.";
    setText("evidenceDisclaimer", discText + (discText.indexOf("예측") >= 0 ? "" : " 미래 가격을 예측하지 않습니다."));
    var w = a.wave || {};
    setText("evidenceMethod", (a.method_note || "") + (w.threshold_pct != null
      ? " · ZigZag 임계치 " + w.threshold_pct + "% · 스윙 피벗 " + (w.pivot_count || 0) + "개 · 통과한 셈 " + (w.candidate_count || 0) + "개"
      : "") + (wave && wave.degree_note ? " · 지금 보는 셈: " + wave.degree_note : ""));
  }

  function selectEvidenceTab(tab) {
    if (["wave", "fibo", "pattern", "levels"].indexOf(tab) < 0) tab = "wave";
    state.evidenceTab = tab;
    document.querySelectorAll(".evidence-tab").forEach(function (btn) {
      btn.setAttribute("aria-selected", btn.getAttribute("data-evidence-tab") === tab ? "true" : "false");
    });
    document.querySelectorAll(".evidence-panel").forEach(function (panel) {
      panel.hidden = panel.getAttribute("data-panel") !== tab;
    });
    var body = $("evidenceBody");
    if (body) body.scrollTop = 0;
  }

  function openEvidence(tab) {
    state.evidenceTab = tab || state.evidenceTab || "wave";
    buildEvidence();
    selectEvidenceTab(state.evidenceTab);
    state.lastFocus = document.activeElement;
    var backdrop = $("evidenceBackdrop");
    var modal = $("evidenceModal");
    if (backdrop) backdrop.hidden = false;
    if (modal) modal.hidden = false;
    document.documentElement.classList.add("evidence-open");
    var close = $("closeEvidence");
    if (close) close.focus();
  }

  function closeEvidence() {
    var backdrop = $("evidenceBackdrop");
    var modal = $("evidenceModal");
    if (backdrop) backdrop.hidden = true;
    if (modal) modal.hidden = true;
    document.documentElement.classList.remove("evidence-open");
    if (state.lastFocus && state.lastFocus.focus) {
      try { state.lastFocus.focus(); } catch (e) { /* noop */ }
    }
  }

  function evidenceOpen() {
    var modal = $("evidenceModal");
    return modal && !modal.hidden;
  }

  /* ================================================================
     v104 — 로그아웃 방문자 무료 체험 5회 · 설정 저장 전환 게이트
     · 로그인 회원(/api/auth/me → signed_in/member): 알약·게이트 없음 — 무제한.
     · 로그아웃 방문자: 차트 조작 클릭 수를 localStorage에 세고 툴바 옆
       '무료 체험 N/5' 알약을 보여 준다. 1~4번째 클릭은 그대로 동작한다.
     · 5번째 클릭: 동작을 반영한 뒤 현재 설정을 저장하고 #chartSaveGateModal을 연다.
       닫은 뒤 다시 조작하면 모달만 다시 띄운다(그 조작은 막는다).
     · 가짜 마감 타이머는 없다. 저장한 설정은 /signup.html?next=/chart?restored=1
       로 가입을 마치고 돌아왔을 때 또는 로그인 상태로 다시 열 때 복원한다.
     ================================================================ */
  var MAX_FREE_CLICKS = 5;
  var GATE_CLICKS_KEY = "claredex_chart_trial_clicks_v1";
  var GATE_PRESET_KEY = "claredex_chart_pending_preset_v1";
  var GATE_UTM_KEYS = ["utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "utm_id", "fbclid"];
  var MODE_LABEL = { all: "자동 파동", wave: "파동", fibo: "피보나치", pattern: "차트 패턴" };
  var gate = {
    signedIn: null,      // null = 확인 중 · true = 회원 · false = 로그아웃
    clicks: 0,
    open: false,
    pendingOpen: false,
    lastFocus: null,
    toastTimer: 0,
    authAsked: false
  };
  window.__CHART_GATE__ = gate;   // 진단용 — 체험 클릭 수·로그인 확인 결과·모달 열림 상태

  function gateStoreGet(key) {
    try { return window.localStorage.getItem(key); } catch (e) { return null; }
  }
  function gateStoreSet(key, val) {
    try { window.localStorage.setItem(key, val); } catch (e) { /* 저장소를 막은 브라우저는 그냥 넘어간다 */ }
  }
  function gateStoreDel(key) {
    try { window.localStorage.removeItem(key); } catch (e) { /* noop */ }
  }

  function gateReadClicks() {
    var n = parseInt(gateStoreGet(GATE_CLICKS_KEY), 10);
    if (!isFinite(n) || n < 0) return 0;
    return Math.min(MAX_FREE_CLICKS, n);
  }

  function gateReadPreset() {
    var raw = gateStoreGet(GATE_PRESET_KEY);
    if (!raw) return null;
    var p = null;
    try { p = JSON.parse(raw); } catch (e) { p = null; }
    if (!p || typeof p !== "object") return null;
    if (SYMBOL_KEYS.indexOf(p.symbol) < 0) return null;
    if (!INTERVAL_LABEL[p.interval]) return null;
    if (!MODE_DEFAULTS[p.mode]) return null;
    return p;
  }

  function gateWritePreset() {
    var preset = {
      symbol: state.symbol,
      interval: state.interval,
      mode: state.mode,
      altIndex: state.useAlt ? 1 : 0,
      overlays: { sr: !!state.show.sr, vp: !!state.show.vp },
      savedAt: new Date().toISOString()
    };
    gateStoreSet(GATE_PRESET_KEY, JSON.stringify(preset));
    return preset;
  }

  function gateMarkRestored(p) {
    if (!p) return;
    p.restoredAt = new Date().toISOString();
    gateStoreSet(GATE_PRESET_KEY, JSON.stringify(p));
  }

  function gateRenderPill() {
    var pill = $("chartTrialPill");
    if (!pill) return;
    if (gate.signedIn !== false) { pill.hidden = true; return; }
    var n = Math.min(MAX_FREE_CLICKS, gate.clicks);
    var num = $("chartTrialCount");
    if (num) num.textContent = String(n);
    pill.hidden = false;
    pill.classList.toggle("is-warn", n >= 4);
  }

  /* 조작 동작 전에 호출한다. true 를 돌려주면 그 동작을 그대로 진행한다. */
  function gateAllow() {
    if (gate.signedIn === true) return true;
    if (gate.clicks >= MAX_FREE_CLICKS) {
      gateOpenModal();
      return false;
    }
    gate.clicks += 1;
    gateStoreSet(GATE_CLICKS_KEY, String(gate.clicks));
    gateRenderPill();
    if (gate.clicks >= MAX_FREE_CLICKS) {
      /* 5번째 클릭: 이번 동작은 그대로 반영하고, 반영된 설정으로 저장 + 모달은 다음 틱에 연다. */
      gate.pendingOpen = true;
      window.setTimeout(function () {
        if (!gate.pendingOpen) return;
        gate.pendingOpen = false;
        if (gate.signedIn === true || gate.open) return;
        gateWritePreset();
        gateOpenModal();
      }, 0);
    }
    return true;
  }

  function gateTrack(name) {
    try {
      if (window.ClareDEXTrack && typeof window.ClareDEXTrack.gate === "function") window.ClareDEXTrack.gate(name);
    } catch (e) { /* 계측 실패는 화면에 알리지 않는다 */ }
  }

  /* 가입·로그인 이동 주소 — 들어온 UTM(7종)을 그대로 싣고 next=/chart?restored=1 로 돌아온다. */
  function gateSignupHref() {
    var parts = ["next=%2Fchart%3Frestored%3D1", "from=chart_gate", "cta_id=chart_gate_signup"];
    var params = null;
    try { params = new URLSearchParams(location.search); } catch (e) { params = null; }
    if (params) {
      GATE_UTM_KEYS.forEach(function (k) {
        var v = "";
        try { v = params.get(k) || ""; } catch (e) { v = ""; }
        v = String(v).trim();
        if (!v) return;
        parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(v.slice(0, 200)));
      });
    }
    return "/signup.html?" + parts.join("&");
  }

  function gateRenderModal() {
    var chip = $("chartGateChip");
    if (chip) {
      chip.textContent = state.symbol + " · " + (INTERVAL_LABEL[state.interval] || state.interval)
        + " · " + (MODE_LABEL[state.mode] || state.mode);
    }
    var sym = symbolLabel(state.symbol);
    var q = state.quotes[state.symbol];
    var price = q && q.price != null ? q.price : (state.bars.length ? state.bars[state.bars.length - 1].c : null);
    var digits = price != null ? digitsFor(price) : state.priceDigits;
    var sr = state.analysis && state.analysis.support_resistance;
    var level = null, isRes = false;
    if (sr && sr.resistances && sr.resistances.length) { level = sr.resistances[0]; isRes = true; }
    else if (sr && sr.supports && sr.supports.length) { level = sr.supports[0]; isRes = false; }
    var head = $("chartGateAlertHead"), sub = $("chartGateAlertSub");
    if (head) {
      if (level && level.price != null && isFinite(Number(level.price))) {
        head.textContent = "📈 " + sym + (isRes ? " 주요 저항선($" : " 주요 지지선($")
          + fmtAxis(level.price, digits) + ") 부근 안내";
      } else if (price != null && isFinite(Number(price))) {
        head.textContent = "📈 " + sym + " 현재가($" + fmtAxis(price, digits) + ") 변동 안내";
      } else {
        head.textContent = "📈 " + sym + " 현재가 변동 안내";
      }
    }
    if (sub) {
      sub.textContent = "현재가 " + (price != null && isFinite(Number(price)) ? "$" + fmtPrice(price, digits) : "—")
        + " · 실시간 갱신";
    }
    var cta = $("chartGateCta");
    if (cta) cta.setAttribute("href", gateSignupHref());
    var login = $("chartGateLogin");
    if (login) login.setAttribute("href", "/?login=1&next=%2Fchart%3Frestored%3D1");
  }

  function gateOpenModal() {
    if (gate.signedIn === true) return;
    var backdrop = $("chartSaveGateBackdrop");
    var modal = $("chartSaveGateModal");
    if (!modal) return;
    if (!gate.open) gate.lastFocus = document.activeElement;
    gateWritePreset();
    gateRenderModal();
    if (backdrop) backdrop.hidden = false;
    modal.hidden = false;
    gate.open = true;
    document.documentElement.classList.add("gate-open");
    document.body.classList.add("modal-open");
    var close = $("chartGateClose");
    if (close) { try { close.focus(); } catch (e) { /* noop */ } }
    gateTrack("chart_gate_open");
  }

  function gateCloseModal() {
    var backdrop = $("chartSaveGateBackdrop");
    var modal = $("chartSaveGateModal");
    if (backdrop) backdrop.hidden = true;
    if (modal) modal.hidden = true;
    gate.open = false;
    gate.pendingOpen = false;
    document.documentElement.classList.remove("gate-open");
    document.body.classList.remove("modal-open");
    var back = gate.lastFocus;
    gate.lastFocus = null;
    if (back && back.focus && document.contains(back)) {
      try { back.focus(); } catch (e) { /* noop */ }
    }
  }

  function gateShowRestoreToast() {
    var el = $("chartRestoreToast");
    if (!el) return;
    if (gate.toastTimer) { window.clearTimeout(gate.toastTimer); gate.toastTimer = 0; }
    el.hidden = false;
    window.requestAnimationFrame(function () { el.classList.add("is-show"); });
    gate.toastTimer = window.setTimeout(function () {
      gate.toastTimer = 0;
      el.classList.remove("is-show");
      window.setTimeout(function () { if (!el.classList.contains("is-show")) el.hidden = true; }, 320);
    }, 5200);
  }

  /* 저장된 설정(symbol·interval·mode·altIndex·overlays)을 상태에만 앉힌다. */
  function gateApplyPresetState(p) {
    if (!p) return false;
    if (p.symbol && SYMBOL_KEYS.indexOf(p.symbol) >= 0) state.symbol = p.symbol;
    if (p.interval && INTERVAL_LABEL[p.interval]) state.interval = p.interval;
    if (p.mode && MODE_DEFAULTS[p.mode]) state.mode = p.mode;
    var d = MODE_DEFAULTS[state.mode] || MODE_DEFAULTS.all;
    var ov = (p.overlays && typeof p.overlays === "object") ? p.overlays : null;
    state.show.sr = ov && typeof ov.sr === "boolean" ? ov.sr : d.sr;
    state.show.vp = ov && typeof ov.vp === "boolean" ? ov.vp : d.vp;
    state.useAlt = !!(p.altIndex && Number(p.altIndex) > 0);
    state.patternIndex = 0;
    feeState.priceAuto = true;
    return true;
  }

  /* 인증 확인 뒤(비동기) 복원: 바뀐 값이 있으면 다시 불러오고 토스트를 띄운다. */
  function gateApplyPresetLive(p) {
    var prevSym = state.symbol, prevItv = state.interval;
    if (!gateApplyPresetState(p)) return;
    updateTabsDom();
    if (evidenceOpen()) buildEvidence();
    if (state.symbol !== prevSym) {
      clearHeatmap();
      loadHeatmap(true);
      rtOnQueryChange();
      refresh({ resetView: true });
    } else if (state.interval !== prevItv) {
      rtOnQueryChange();
      refresh({ resetView: true });
    } else {
      fitView();
      scheduleDraw();
      updateSummaryDom();
    }
    syncFeePrice();
    updateFeeCalc();
    gateMarkRestored(p);
    gateShowRestoreToast();
  }

  /* ?restored=1 로 들어오면 첫 refresh 전에 저장된 설정을 바로 앉힌다. */
  function gateRestoreOnLoad() {
    var wantRestore = false;
    try { wantRestore = new URLSearchParams(location.search).get("restored") === "1"; } catch (e) { wantRestore = false; }
    if (!wantRestore) return;
    var preset = gateReadPreset();
    if (!preset) return;
    if (!gateApplyPresetState(preset)) return;
    gateMarkRestored(preset);
    gateShowRestoreToast();
    try {
      var u = new URL(location.href);
      u.searchParams.delete("restored");
      var qs = u.searchParams.toString();
      window.history.replaceState(null, "", u.pathname + (qs ? "?" + qs : "") + u.hash);
    } catch (e) { /* 주소 정리는 실패해도 복원은 그대로 */ }
  }

  function gateOnAuth(signed) {
    gate.signedIn = signed;
    if (signed) {
      gate.clicks = 0;
      gateStoreDel(GATE_CLICKS_KEY);
      if (gate.open) gateCloseModal();
    }
    gateRenderPill();
    if (signed) {
      var preset = gateReadPreset();
      if (preset && !preset.restoredAt) gateApplyPresetLive(preset);
    }
  }

  function gateCheckAuth() {
    if (gate.authAsked) return;
    gate.authAsked = true;
    var finish = function (signed) { gateOnAuth(!!signed); };
    try {
      fetch("/api/auth/me", { credentials: "same-origin", cache: "no-store", headers: { "Accept": "application/json" } })
        .then(function (res) { return res.ok ? res.json() : null; })
        .then(function (data) { finish(!!(data && (data.signed_in === true || data.member === true))); })
        .catch(function () { finish(false); });
    } catch (e) { finish(false); }
  }

  function gateBindModal() {
    var close = $("chartGateClose");
    if (close) close.addEventListener("click", gateCloseModal);
    var backdrop = $("chartSaveGateBackdrop");
    if (backdrop) backdrop.addEventListener("click", gateCloseModal);
    var cta = $("chartGateCta");
    if (cta) cta.addEventListener("click", function () {
      gateWritePreset();
      gateTrack("chart_gate_signup_click");
    });
    var login = $("chartGateLogin");
    if (login) login.addEventListener("click", function () { gateWritePreset(); });
  }

  function gateInit() {
    gate.clicks = gateReadClicks();
    gateRenderPill();
    gateBindModal();
    gateRestoreOnLoad();
    gateCheckAuth();
  }

  /* ---------------------------------------------------------------- 모드 */
  function setMode(mode, keepView) {
    if (!MODE_DEFAULTS[mode]) return;
    state.mode = mode;
    var d = MODE_DEFAULTS[mode];
    state.show.sr = d.sr;
    state.show.vp = d.vp;
    document.querySelectorAll(".chart-mode").forEach(function (btn) {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-mode") === mode ? "true" : "false");
    });
    var sr = $("toggleSr"), vp = $("toggleVp");
    if (sr) sr.setAttribute("aria-pressed", state.show.sr ? "true" : "false");
    if (vp) vp.setAttribute("aria-pressed", state.show.vp ? "true" : "false");
    if (!keepView) fitView();
    scheduleDraw();
  }

  /* ---------------------------------------------------------------- 데이터 */
  function fetchJSON(url) {
    return fetch(url, { headers: { "Accept": "application/json" }, cache: "no-store" }).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!res.ok) {
          var err = new Error((data && data.error) || ("시세 응답 오류 (" + res.status + ")"));
          err.status = res.status;
          throw err;
        }
        if (!data) throw new Error("시세 응답을 읽지 못했습니다");
        return data;
      });
    });
  }

  function query(symbol, interval) {
    return "symbol=" + encodeURIComponent(symbol) + "&interval=" + encodeURIComponent(interval) + "&limit=" + KLINE_LIMIT;
  }

  function clampView() {
    var n = state.bars.length;
    if (!n) { state.view = { count: 0, end: 0 }; return; }
    var count = clamp(Math.round(state.view.count), Math.min(MIN_BARS, n), n);
    var end = clamp(Math.round(state.view.end), count - 1, n - 1);
    state.view = { count: count, end: end };
  }

  function fitView() {
    var n = state.bars.length;
    if (!n) { state.view = { count: 0, end: 0 }; return; }
    var minCount = state.cssW < 520 ? 70 : 90;
    var defaultStart = Math.max(0, n - (state.cssW < 520 ? 80 : 130));
    var start = defaultStart;
    var candidates = [];
    if (state.mode === "all" || state.mode === "wave") {
      var wave = currentWave();
      if (wave && wave.points && wave.points.length) candidates.push(wave.points[0].idx);
      if (state.mode === "all") {
        var f = fibData();
        if (f) candidates.push(Math.min(f.swing.low_idx, f.swing.high_idx));
        var pat = activePattern();
        if (pat) candidates.push(pat.start_idx);
      }
    } else if (state.mode === "fibo") {
      var f2 = fibData();
      if (f2) candidates.push(Math.min(f2.swing.low_idx, f2.swing.high_idx));
    } else if (state.mode === "pattern") {
      var pat2 = activePattern();
      if (pat2) candidates.push(pat2.start_idx);
    }
    if (candidates.length) {
      var firstIdx = Math.min.apply(null, candidates);
      var pad = Math.max(4, Math.round(n * 0.045));
      start = Math.max(0, firstIdx - pad);
    }
    start = Math.min(start, Math.max(0, n - minCount));
    state.view = { count: n - start, end: n - 1 };
    state.follow = true;
    clampView();
  }

  function applyData(klines, analysis, resetView) {
    var oldLast = state.bars.length ? state.bars[state.bars.length - 1].t : null;
    var wasFollowing = state.follow;
    klines.forEach(function (k) {
      if (k && k.symbol && k.bars && k.bars.length) {
        var cur = state.quotes[k.symbol] || {};
        // v101 — 실시간 스트림이 살아 있으면 그 값(현재가·24h 등락률)을 지키고 서버 폴링 값으로 덮지 않는다.
        var keepLive = !!cur.price && (RT.wsOpen || RT.fallbackOk);
        state.quotes[k.symbol] = {
          price: keepLive ? cur.price : k.price,
          change_pct: k.change_pct,
          change24_pct: cur.change24_pct != null ? cur.change24_pct : null
        };
      }
    });
    var idx = SYMBOL_KEYS.indexOf(state.symbol);
    var kline = klines[idx];
    if (!kline) return;
    state.bars = kline.bars || [];
    var liveQ = state.quotes[state.symbol];
    state.priceDigits = digitsFor(liveQ && liveQ.price != null ? liveQ.price : kline.price);
    state.feed = kline.feed || "binance";
    state.stale = !!kline.stale;
    state.asOf = kline.as_of || "";
    state.pollMs = Math.max(5000, Number(kline.poll_seconds || 12) * 1000);
    state.analysis = analysis || null;
    // v101 — 서버 응답이 오는 사이에 받아 둔 실시간 캔들 틱이 있으면 마지막 봉에 다시 덮어써 깜빡임을 막는다.
    if (RT.kline && RT.kline.symbol === state.symbol && RT.kline.interval === state.interval
        && Date.now() - RT.kline.at < 15000 && state.bars.length) {
      applyKlineTick(RT.kline);
    }
    if (!altWave()) state.useAlt = false;
    var pd = patternData();
    if (!pd || pd.status !== "ok" || !pd.patterns.length) state.patternIndex = 0;
    else state.patternIndex = clamp(Number(state.patternIndex) || 0, 0, pd.patterns.length - 1);

    var newLast = state.bars.length - 1;
    if (resetView || !oldLast) {
      fitView();
    } else {
      if (wasFollowing) { state.view.end = newLast; }
      state.follow = state.view.end >= newLast;
    }
    clampView();
    setEmpty("");
    updateTabsDom();
    updateQuoteDom(kline);
    syncFeePrice();
    updateFeeCalc();
    updateHeatmapNow();
    updateSummaryDom();
    if (evidenceOpen()) buildEvidence();
    if (gate.open) gateRenderModal();
    if (state.hover) {
      var vis = visibleRange(), lay = layout();
      var hi = clamp(Math.round(fractionalIndexAt(state.hover.x, vis, lay)), vis.start, vis.end);
      setReadout(hi);
    } else {
      setReadout(null);
    }
    scheduleDraw();
    // v101 — 첫 데이터가 오면 실시간 WebSocket 스트림을 연다(픽스처 모드에서는 붙지 않는다).
    if (!RT.started) rtStart();
  }

  function refresh(opts) {
    opts = opts || {};
    var seq = ++state.reqSeq;
    state.loading = true;
    var sym = state.symbol, itv = state.interval;
    var jobs = SYMBOL_KEYS.map(function (s) { return fetchJSON("/api/chart/klines?" + query(s, itv)); });
    jobs.push(fetchJSON("/api/chart/analysis?" + query(sym, itv)));
    return Promise.all(jobs).then(function (res) {
      if (seq !== state.reqSeq) return;
      state.error = "";
      applyData(res.slice(0, 3), res[3], !!opts.resetView);
    }).catch(function (err) {
      if (seq !== state.reqSeq) return;
      var msg = (err && err.message) ? err.message : "시세를 불러오지 못했습니다.";
      state.error = msg;
      if (!state.bars.length) {
        setEmpty(msg + " 잠시 후 다시 시도해 주세요.", true);
      } else {
        var live = $("chartLive");
        var liveText = $("chartLiveText");
        if (live && liveText) { live.classList.add("is-stale"); liveText.textContent = "지연"; }
      }
    }).then(function () {
      state.loading = false;
      schedulePoll();
    });
  }

  function schedulePoll() {
    if (state.pollTimer) clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(function () {
      state.pollTimer = 0;
      if (document.hidden) { schedulePoll(); return; }
      refresh({});
    }, state.pollMs || 12000);
  }

  /* ---------------------------------------------------------------- v101 실시간 시세(WebSocket + 2초 폴백) */
  // 브라우저가 바이낸스 공개 스트림(data-stream.binance.vision)에 직접 붙는다.
  //   · miniTicker 3종(btc·eth·sol) → 상단 탭 현재가·24h 등락률, 현재가 헤드라인, 수수료 계산기
  //   · kline_{interval} 1종(지금 심볼) → 마지막 캔들 OHLC·거래량, 우측 가격칩·현재가 점선(캔버스 재그림)
  //   · 소켓이 끊기면 백오프 재연결 + 그동안 /api/chart/tickers 를 2초마다 불러 폴백한다.
  var RT = {
    started: false,
    suspended: false,
    gen: 0,
    ws: null,
    wsOpen: false,
    retries: 0,
    reconnectTimer: 0,
    watchdogTimer: 0,
    newBarTimer: 0,
    fallbackTimer: 0,
    fallbackBusy: false,
    fallbackActive: false,
    fallbackOk: false,
    flushRaf: 0,
    freshTimer: 0,
    lastPulseAt: 0,
    kline: null,       // 현재 심볼·타임프레임의 마지막 실시간 캔들 틱
    lastShown: {},     // 심볼별 마지막으로 화면에 보여 준 가격(등락 플래시 방향 판정)
    pending: {},       // 이번 프레임에 DOM 에 반영할 심볼별 최신 시세
    stats: {
      state: "idle", url: "", opens: 0, closes: 0, errors: 0, reconnects: 0, lastRetryDelayMs: 0,
      ticks: 0, miniTicks: 0, klineTicks: 0, newBars: 0, priceChanges: 0, domUpdates: 0,
      fallbackPolls: 0, fallbackErrors: 0, fallbackActive: false,
      lastTickAt: 0, lastMessage: "", lastPrice: {}
    }
  };
  window.__CHART_RT__ = RT.stats;

  function rtStreams() {
    var sym = String(state.symbol || "BTCUSDT").toLowerCase();
    var itv = String(state.interval || "15m");
    return ["btcusdt@miniTicker", "ethusdt@miniTicker", "solusdt@miniTicker", sym + "@kline_" + itv].join("/");
  }

  function rtUrl() { return WS_BASE + rtStreams(); }

  function rtCloseSocket() {
    var ws = RT.ws;
    RT.ws = null;
    RT.wsOpen = false;
    if (ws) {
      ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null;
      try { ws.close(); } catch (e) { /* noop */ }
      RT.stats.closes++;
    }
    if (RT.watchdogTimer) { clearTimeout(RT.watchdogTimer); RT.watchdogTimer = 0; }
  }

  function rtArmWatchdog() {
    if (RT.watchdogTimer) clearTimeout(RT.watchdogTimer);
    RT.watchdogTimer = setTimeout(function () {
      RT.watchdogTimer = 0;
      if (!RT.wsOpen) return;
      if (Date.now() - RT.stats.lastTickAt > WS_WATCHDOG_MS) {
        var ws = RT.ws;
        if (ws) { try { ws.close(); } catch (e) { rtOnDisconnect(); } }
        else rtOnDisconnect();
      } else {
        rtArmWatchdog();
      }
    }, 10000);
  }

  function rtConnect() {
    if (RT.suspended || state.feed === "fixture") return;
    if (!("WebSocket" in window)) {
      RT.stats.state = "unsupported";
      rtStartFallback();
      return;
    }
    rtCloseSocket();
    if (RT.reconnectTimer) { clearTimeout(RT.reconnectTimer); RT.reconnectTimer = 0; }
    var gen = ++RT.gen;
    var url = rtUrl();
    RT.stats.url = url;
    RT.stats.state = "connecting";
    var ws;
    try {
      ws = new WebSocket(url);
    } catch (e) {
      RT.stats.errors++;
      RT.stats.state = "error";
      rtOnDisconnect();
      return;
    }
    RT.ws = ws;
    ws.onopen = function () {
      if (gen !== RT.gen) return;
      RT.wsOpen = true;
      RT.retries = 0;
      RT.stats.opens++;
      RT.stats.state = "open";
      rtStopFallback();
      rtUpdateBadge();
      rtArmWatchdog();
    };
    ws.onmessage = function (ev) {
      if (gen !== RT.gen) return;
      rtHandleMessage(ev && ev.data);
    };
    ws.onerror = function () {
      if (gen !== RT.gen) return;
      RT.stats.errors++;
      RT.stats.state = "error";
    };
    ws.onclose = function () {
      if (gen !== RT.gen) return;
      RT.stats.closes++;
      RT.wsOpen = false;
      RT.ws = null;
      rtOnDisconnect();
    };
  }

  function rtOnDisconnect() {
    if (RT.watchdogTimer) { clearTimeout(RT.watchdogTimer); RT.watchdogTimer = 0; }
    RT.wsOpen = false;
    if (RT.suspended) { RT.stats.state = "paused"; rtUpdateBadge(); return; }
    RT.stats.state = "closed";
    rtStartFallback();
    rtUpdateBadge();
    var delay = WS_BACKOFF_MS[Math.min(RT.retries, WS_BACKOFF_MS.length - 1)];
    RT.retries++;
    RT.stats.reconnects++;
    RT.stats.lastRetryDelayMs = delay;
    if (RT.reconnectTimer) clearTimeout(RT.reconnectTimer);
    RT.reconnectTimer = setTimeout(function () {
      RT.reconnectTimer = 0;
      rtConnect();
    }, delay);
  }

  function rtNum(v) {
    var n = Number(v);
    return isFinite(n) ? n : null;
  }

  function rtHandleMessage(raw) {
    if (!raw) return;
    var msg;
    try { msg = JSON.parse(raw); } catch (e) { return; }
    var stream = String(msg.stream || "");
    var d = msg.data || msg;
    if (!d || !d.e) return;
    RT.stats.lastTickAt = Date.now();
    RT.stats.lastMessage = stream || String(d.e);
    if (d.e === "24hrMiniTicker") {
      var sym = String(d.s || "").toUpperCase();
      if (SYMBOL_KEYS.indexOf(sym) < 0) return;
      var price = rtNum(d.c);
      if (price == null || price <= 0) return;
      var open = rtNum(d.o);
      var chg24 = open && open > 0 ? (price - open) / open * 100 : null;
      RT.stats.ticks++;
      RT.stats.miniTicks++;
      rtIngestQuote(sym, price, chg24, "miniTicker");
      return;
    }
    if (d.e === "kline") {
      var k = d.k || {};
      var ks = String(d.s || "").toUpperCase();
      if (ks !== state.symbol || String(k.i || "") !== state.interval) return;
      var kt = rtNum(k.t), ko = rtNum(k.o), kh = rtNum(k.h), kl = rtNum(k.l), kc = rtNum(k.c), kv = rtNum(k.v);
      if (kt == null || ko == null || kh == null || kl == null || kc == null) return;
      RT.stats.ticks++;
      RT.stats.klineTicks++;
      RT.kline = { symbol: ks, interval: state.interval, t: kt, T: rtNum(k.T), o: ko, h: kh, l: kl, c: kc,
                   v: kv == null ? 0 : kv, at: Date.now() };
      rtIngestQuote(ks, kc, null, "kline");
      applyKlineTick(RT.kline);
      return;
    }
  }

  function rtIngestQuote(sym, price, chg24, source) {
    if (!(price > 0)) return;
    var q = state.quotes[sym] || (state.quotes[sym] = { price: price, change_pct: null });
    q.price = price;
    if (chg24 != null && isFinite(chg24)) q.change24_pct = chg24;
    q.liveAt = Date.now();
    q.liveSource = source;
    RT.pending[sym] = true;
    RT.stats.lastPrice[sym] = price;
    rtScheduleFlush();
  }

  // 200봉 상한을 넘기면 가장 오래된 봉을 버리고, 분석 객체의 인덱스 참조(…idx)와 거래량 평균 배열도 한 칸 당긴다.
  // 다음 서버 분석 응답이 오면 통째로 교체되므로, 그때까지의 임시 정렬이다.
  function trimOldestBar() {
    if (state.bars.length) state.bars.shift();
    var a = state.analysis;
    if (a) {
      (function shift(node) {
        if (!node || typeof node !== "object") return;
        if (Object.prototype.toString.call(node) === "[object Array]") { node.forEach(shift); return; }
        Object.keys(node).forEach(function (k) {
          var v = node[k];
          if (v && typeof v === "object") shift(v);
          else if (typeof v === "number" && /idx$/.test(k)) node[k] = v - 1;
        });
      })(a);
      var va = a.volume_attention;
      if (va && Object.prototype.toString.call(va.ma) === "[object Array]" && va.ma.length) {
        va.ma.shift();
        va.ma.push(va.ma[va.ma.length - 1] != null ? va.ma[va.ma.length - 1] : 0);
      }
    }
    if (state.view.end > 0) state.view.end = state.view.end - 1;
  }

  function applyKlineTick(k) {
    var bars = state.bars;
    if (!bars.length || !k) return;
    var last = bars[bars.length - 1];
    if (k.t < last.t) return;                       // 이전 스트림의 늦은 메시지는 무시
    if (k.t > last.t) {
      if (bars.length >= KLINE_LIMIT) trimOldestBar();
      bars.push({ t: k.t, ct: k.T, o: k.o, h: k.h, l: k.l, c: k.c, v: k.v });
      RT.stats.newBars++;
      if (state.follow) state.view.end = bars.length - 1;
      clampView();
      // 새 캔들이 열리면 서버 분석(파동·피보·패턴)도 곧바로 한 번 다시 받아 새 캔들 기준으로 맞춘다.
      if (!RT.newBarTimer) {
        RT.newBarTimer = setTimeout(function () {
          RT.newBarTimer = 0;
          if (document.hidden || state.loading || !state.bars.length) return;
          refresh({});
        }, 400);
      }
    } else {
      last.o = k.o; last.h = k.h; last.l = k.l; last.c = k.c; last.v = k.v;
      if (k.T != null) last.ct = k.T;
    }
  }

  function flashTick(el, dir) {
    if (!el || !dir) return;
    el.classList.remove("tick-up", "tick-down");
    void el.offsetWidth;                            // 같은 방향이 연달아 와도 애니메이션이 다시 시작되게
    el.classList.add(dir > 0 ? "tick-up" : "tick-down");
    if (el.__tickTimer) clearTimeout(el.__tickTimer);
    el.__tickTimer = setTimeout(function () {
      el.__tickTimer = 0;
      el.classList.remove("tick-up", "tick-down");
    }, TICK_FLASH_MS);
  }

  function rtWindowChangePct() {
    if (!state.bars.length) return null;
    var first = state.bars[0], last = state.bars[state.bars.length - 1];
    if (!first || !(first.o > 0) || !last) return null;
    return (last.c - first.o) / first.o * 100;
  }

  function rtScheduleFlush() {
    if (RT.flushRaf) return;
    RT.flushRaf = window.requestAnimationFrame(function () {
      RT.flushRaf = 0;
      rtFlush();
    });
  }

  function rtFlush() {
    if (!Object.keys(RT.pending).length) return;
    RT.pending = {};
    var now = Date.now();
    var activeTouched = false;
    SYMBOL_KEYS.forEach(function (sym) {
      var q = state.quotes[sym];
      if (!q || q.price == null) return;
      var prev = RT.lastShown[sym];
      var dir = prev != null && q.price !== prev ? (q.price > prev ? 1 : -1) : 0;
      if (dir) RT.stats.priceChanges++;
      RT.lastShown[sym] = q.price;
      var pEl = document.querySelector('[data-price-for="' + sym + '"]');
      if (pEl) pEl.textContent = fmtPrice(q.price, digitsFor(q.price));
      var cEl = document.querySelector('[data-chg-for="' + sym + '"]');
      if (cEl) {
        var chg = q.change24_pct != null ? q.change24_pct : q.change_pct;
        if (chg != null && isFinite(Number(chg))) {
          cEl.textContent = (chg >= 0 ? "+" : "") + Number(chg).toFixed(2) + "%";
          cEl.className = "chart-symbol-chg " + (chg >= 0 ? "is-up" : "is-down");
        }
      }
      if (dir) flashTick(pEl, dir);
      if (sym === state.symbol) {
        var d = digitsFor(q.price);
        state.priceDigits = d;
        var priceEl = $("chartQuotePrice");
        if (priceEl) priceEl.textContent = fmtPrice(q.price, d);
        if (dir) flashTick(priceEl, dir);
        var chgEl = $("chartQuoteChg");
        if (chgEl && state.bars.length) {
          var winChg = rtWindowChangePct();
          if (winChg != null && isFinite(winChg)) {
            chgEl.textContent = (winChg >= 0 ? "+" : "") + winChg.toFixed(2) + "% · " + state.bars.length + "봉 구간";
            chgEl.className = "chart-quote-chg " + (winChg >= 0 ? "is-up" : "is-down");
          }
        }
        activeTouched = true;
      }
    });
    if (!activeTouched) return;
    RT.stats.domUpdates++;
    var upd = $("chartUpdated");
    if (upd) upd.textContent = "갱신 " + fmtKstClock(now) + " KST";
    var live = $("chartLive");
    if (live && now - RT.lastPulseAt >= LIVE_PULSE_GAP_MS) {
      RT.lastPulseAt = now;
      live.classList.remove("is-fresh");
      void live.offsetWidth;
      live.classList.add("is-fresh");
      if (RT.freshTimer) clearTimeout(RT.freshTimer);
      RT.freshTimer = setTimeout(function () {
        RT.freshTimer = 0;
        live.classList.remove("is-fresh");
      }, 650);
    }
    // 수수료 계산기 — 사용자가 진입가를 직접 입력하지 않은 연동 모드일 때만 현재가를 따라간다.
    var feeEl = $("feePrice");
    if (feeState.priceAuto && feeEl && document.activeElement !== feeEl) {
      syncFeePrice();
      updateFeeCalc();
    }
    if (gate.open) gateRenderModal();
    scheduleDraw();
    if (state.hover) {
      var lay = layout();
      var vis = visibleRange();
      if (state.hover.x >= lay.x0 && state.hover.x <= lay.x1) {
        setReadout(clamp(Math.round(fractionalIndexAt(state.hover.x, vis, lay)), vis.start, vis.end));
      }
    }
  }

  function rtUpdateBadge() {
    var live = $("chartLive");
    var liveText = $("chartLiveText");
    if (!live || !liveText) return;
    live.classList.remove("is-stale", "is-fixture", "is-fallback");
    if (state.feed === "fixture") { live.classList.add("is-fixture"); liveText.textContent = "FIXTURE"; return; }
    if (RT.wsOpen) { liveText.textContent = "LIVE"; return; }
    if (state.stale) { live.classList.add("is-stale"); liveText.textContent = "지연"; return; }
    if (RT.fallbackActive) { live.classList.add("is-fallback"); liveText.textContent = "LIVE · 2초"; return; }
    liveText.textContent = "LIVE";
  }

  /* ---- 2초 REST 티커 폴백 ---- */
  function rtStartFallback() {
    if (RT.fallbackActive || state.feed === "fixture" || RT.suspended) return;
    RT.fallbackActive = true;
    RT.fallbackOk = false;
    RT.stats.fallbackActive = true;
    rtPullTickers();
  }

  function rtStopFallback() {
    if (RT.fallbackTimer) { clearTimeout(RT.fallbackTimer); RT.fallbackTimer = 0; }
    RT.fallbackActive = false;
    RT.stats.fallbackActive = false;
  }

  function rtScheduleFallbackNext() {
    if (RT.fallbackTimer) clearTimeout(RT.fallbackTimer);
    RT.fallbackTimer = 0;
    if (RT.suspended || RT.wsOpen || state.feed === "fixture") return;
    RT.fallbackTimer = setTimeout(function () {
      RT.fallbackTimer = 0;
      if (RT.wsOpen || RT.suspended) return;
      rtPullTickers();
    }, TICKER_POLL_MS);
  }

  function rtPullTickers() {
    if (RT.fallbackBusy) { rtScheduleFallbackNext(); return; }
    RT.fallbackBusy = true;
    RT.stats.fallbackPolls++;
    fetchJSON("/api/chart/tickers").then(function (data) {
      var list = data && data.tickers;
      if (!list || !list.length) return;
      RT.fallbackOk = true;
      list.forEach(function (t) {
        var sym = String(t.symbol || "").toUpperCase();
        var price = Number(t.price);
        if (SYMBOL_KEYS.indexOf(sym) < 0 || !(price > 0)) return;
        rtIngestQuote(sym, price, t.change_pct != null ? Number(t.change_pct) : null, "ticker");
        if (sym === state.symbol && state.bars.length) {
          var last = state.bars[state.bars.length - 1];
          last.c = price;
          if (price > last.h) last.h = price;
          if (price < last.l) last.l = price;
        }
      });
    }).catch(function () {
      RT.fallbackOk = false;
      RT.stats.fallbackErrors++;
    }).then(function () {
      RT.fallbackBusy = false;
      rtScheduleFallbackNext();
      rtUpdateBadge();
    });
  }

  /* ---- 시작 / 정지 / 재개 ---- */
  function rtStart() {
    if (RT.started) return;
    RT.started = true;
    if (state.feed === "fixture") { rtUpdateBadge(); return; }
    rtConnect();
  }

  function rtSuspend() {
    RT.suspended = true;
    RT.gen++;
    rtCloseSocket();
    if (RT.reconnectTimer) { clearTimeout(RT.reconnectTimer); RT.reconnectTimer = 0; }
    if (RT.newBarTimer) { clearTimeout(RT.newBarTimer); RT.newBarTimer = 0; }
    rtStopFallback();
    RT.pending = {};
    RT.stats.state = "paused";
  }

  function rtResume() {
    if (!RT.suspended) return;
    RT.suspended = false;
    if (state.feed === "fixture" || !RT.started) return;
    RT.retries = 0;
    rtConnect();
  }

  // 심볼·타임프레임이 바뀌면 이전 kline 스트림 소켓을 닫고 새 스트림으로 곧바로 다시 연결한다(중복 연결 방지).
  function rtOnQueryChange() {
    RT.kline = null;
    RT.pending = {};
    SYMBOL_KEYS.forEach(function (s) {
      var q = state.quotes[s];
      if (q && q.price != null) RT.lastShown[s] = q.price;
    });
    if (state.feed === "fixture" || !RT.started || RT.suspended) return;
    RT.retries = 0;
    rtConnect();
  }

  /* ---------------------------------------------------------------- 상호작용 */
  function localPoint(e) {
    var c = $("chartCanvas");
    var rect = c.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  }

  function setViewByAnchor(count, idxAnchor, frac) {
    var n = state.bars.length;
    if (!n) return;
    var c = clamp(Math.round(count), Math.min(MIN_BARS, n), n);
    var start = idxAnchor - frac * c;
    var end = Math.round(start + c - 1);
    end = clamp(end, c - 1, n - 1);
    state.view = { count: c, end: end };
    state.follow = end >= n - 1;
  }

  function onPointerDown(e) {
    var c = $("chartCanvas");
    try { c.setPointerCapture(e.pointerId); } catch (err) { /* noop */ }
    var p = localPoint(e);
    state.pointers[e.pointerId] = p;
    var ids = Object.keys(state.pointers);
    if (ids.length >= 2) {
      var pts = ids.slice(0, 2).map(function (k) { return state.pointers[k]; });
      var dx = pts[0].x - pts[1].x, dy = pts[0].y - pts[1].y;
      var lay = layout();
      var vis = visibleRange();
      var midX = (pts[0].x + pts[1].x) / 2;
      state.pinch = {
        dist: Math.max(8, Math.sqrt(dx * dx + dy * dy)),
        count: state.view.count,
        idxAnchor: fractionalIndexAt(midX, vis, lay),
        frac: clamp((midX - lay.x0) / lay.plotW, 0, 1)
      };
      state.drag = null;
    } else {
      state.pinch = null;
      state.drag = { x: e.clientX, end: state.view.end, moved: false };
    }
    state.hover = { x: p.x, y: p.y };
    scheduleDraw();
  }

  function onPointerMove(e) {
    var p = localPoint(e);
    var active = state.pointers[e.pointerId];
    if (active) { state.pointers[e.pointerId] = p; }
    var ids = Object.keys(state.pointers);

    if (state.pinch && ids.length >= 2) {
      var pts = ids.slice(0, 2).map(function (k) { return state.pointers[k]; });
      var dx = pts[0].x - pts[1].x, dy = pts[0].y - pts[1].y;
      var dist = Math.max(8, Math.sqrt(dx * dx + dy * dy));
      var nextCount = state.pinch.count * (state.pinch.dist / dist);
      setViewByAnchor(nextCount, state.pinch.idxAnchor, state.pinch.frac);
      state.hover = null;
      scheduleDraw();
      return;
    }

    if (state.drag && active) {
      var dxp = e.clientX - state.drag.x;
      if (!state.drag.moved && Math.abs(dxp) < 4) {
        state.hover = { x: p.x, y: p.y };
        scheduleDraw();
        return;
      }
      state.drag.moved = true;
      var lay = layout();
      var vis = visibleRange();
      var step = stepOf(vis, lay);
      var shift = Math.round(dxp / Math.max(0.5, step));
      var n = state.bars.length;
      var end = clamp(state.drag.end - shift, vis.count - 1, n - 1);
      state.view.end = end;
      state.follow = end >= n - 1;
      state.hover = null;
      setReadout(null);
      scheduleDraw();
      return;
    }

    if (e.pointerType === "mouse" || active) {
      state.hover = { x: p.x, y: p.y };
      var lay2 = layout();
      var vis2 = visibleRange();
      if (state.bars.length && p.x >= lay2.x0 && p.x <= lay2.x1 && p.y >= lay2.y0 && p.y <= lay2.volBottom) {
        var idx = clamp(Math.round(fractionalIndexAt(p.x, vis2, lay2)), vis2.start, vis2.end);
        setReadout(idx);
      } else {
        setReadout(null);
      }
      scheduleDraw();
    }
  }

  function onPointerUp(e) {
    var wasTouch = e.pointerType !== "mouse";
    delete state.pointers[e.pointerId];
    var ids = Object.keys(state.pointers);
    if (ids.length < 2) state.pinch = null;
    if (!ids.length) {
      state.drag = null;
      if (wasTouch) {
        state.hover = null;
        setReadout(null);
        scheduleDraw();
      }
    } else if (ids.length === 1) {
      state.drag = { x: e.clientX, end: state.view.end, moved: true };
    }
  }

  function onPointerLeave() {
    if (Object.keys(state.pointers).length) return;
    state.hover = null;
    setReadout(null);
    scheduleDraw();
  }

  function onWheel(e) {
    if (!state.bars.length) return;
    e.preventDefault();
    var p = localPoint(e);
    var lay = layout();
    if (p.x < lay.x0 || p.x > lay.x1) return;
    var vis = visibleRange();
    var idxAnchor = fractionalIndexAt(p.x, vis, lay);
    var frac = clamp((p.x - lay.x0) / lay.plotW, 0, 1);
    var factor = e.deltaY < 0 ? 1 / 1.14 : 1.14;
    setViewByAnchor(state.view.count * factor, idxAnchor, frac);
    clampView();
    scheduleDraw();
  }

  /* ---------------------------------------------------------------- v100 KST 히트맵 */
  function kstNow() {
    var d = new Date(Date.now() + 9 * 3600 * 1000);
    return { weekday: (d.getUTCDay() + 6) % 7, hour: d.getUTCHours(), minute: d.getUTCMinutes() };
  }

  function fmtVolPct(v) { return v == null || !isFinite(Number(v)) ? "—" : Number(v).toFixed(2) + "%"; }
  function fmtRvol(v) { return v == null || !isFinite(Number(v)) ? "—" : Number(v).toFixed(2) + "×"; }

  function rvolWord(r) {
    if (r == null || !isFinite(Number(r))) return "—";
    var v = Number(r);
    if (v < 0.8) return "한산";
    if (v < 1.15) return "보통";
    if (v < 1.4) return "다소 집중";
    return "집중";
  }

  function rgbCss(c) { return "rgb(" + c[0] + ", " + c[1] + ", " + c[2] + ")"; }

  function hmRamp(metric) { return metric === "rvol" ? HM_RAMP_RVOL : HM_RAMP_VOL; }

  function hmColor(metric, t) {
    var stops = hmRamp(metric);
    var x = clamp(Number(t) || 0, 0, 1) * (stops.length - 1);
    var i = Math.min(stops.length - 2, Math.floor(x));
    var f = x - i;
    var a = stops[i], b = stops[i + 1];
    var c = [Math.round(a[0] + (b[0] - a[0]) * f), Math.round(a[1] + (b[1] - a[1]) * f), Math.round(a[2] + (b[2] - a[2]) * f)];
    return { bg: rgbCss(c), dark: x > (stops.length - 1) * 0.66 };
  }

  function hmRampGradient(metric) {
    var stops = hmRamp(metric);
    var parts = stops.map(function (c, i) {
      return rgbCss(c) + " " + Math.round(i / (stops.length - 1) * 100) + "%";
    });
    return "linear-gradient(90deg, " + parts.join(", ") + ")";
  }

  function hmMetricVal(stat, metric) {
    if (!stat || !stat.n) return null;
    var v = metric === "rvol" ? stat.rvol : stat.vol_pct;
    return v == null || !isFinite(Number(v)) ? null : Number(v);
  }

  function hmScale(hm, metric) {
    var o = (hm && hm.overall) || {};
    var lo = metric === "rvol" ? o.rvol_min : o.vol_pct_min;
    var hi = metric === "rvol" ? o.rvol_max : o.vol_pct_max;
    if (lo == null || hi == null || !isFinite(Number(lo)) || !isFinite(Number(hi))) return { lo: 0, hi: 1 };
    return { lo: Number(lo), hi: Number(hi) };
  }

  function hmNorm(v, scale) {
    if (v == null) return 0.5;
    var span = scale.hi - scale.lo;
    if (!(span > 0)) return 0.5;
    return clamp((v - scale.lo) / span, 0, 1);
  }

  function hmCellButton(stat, metric, scale, view, d, key, isNow, labelText) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "hm-cell";
    btn.setAttribute("data-view", view);
    btn.setAttribute("data-d", String(d));
    btn.setAttribute(view === "blocks" ? "data-b" : "data-h", String(key));
    var v = hmMetricVal(stat, metric);
    if (!stat || !stat.n) {
      btn.className += " is-empty";
    } else {
      var col = hmColor(metric, hmNorm(v, scale));
      btn.style.background = col.bg;
      if (view === "blocks") btn.style.color = col.dark ? "#0b1120" : "#e8edf6";
      if (stat.low_sample) btn.className += " is-low";
    }
    if (isNow) btn.className += " is-now";
    var sel = state.heatmapSel;
    if (sel && sel.view === view && sel.d === d && sel.key === key) btn.className += " is-selected";
    if (stat && stat.n) {
      var tip = labelText + " · 변동폭 " + fmtVolPct(stat.vol_pct) + " · 거래량 " + fmtRvol(stat.rvol) + " · 표본 " + stat.n + "봉";
      btn.setAttribute("aria-label", tip);
      btn.title = tip;
    } else {
      btn.setAttribute("aria-label", labelText + " 표본 없음");
      btn.title = labelText + " · 표본 없음";
    }
    if (view === "blocks") {
      if (!stat || !stat.n) btn.textContent = "—";
      else if (metric === "rvol") btn.textContent = stat.rvol == null ? "—" : Number(stat.rvol).toFixed(2) + "×";
      else btn.textContent = stat.vol_pct == null ? "—" : Number(stat.vol_pct).toFixed(2);
    }
    return btn;
  }

  function renderHeatmapFull() {
    var grid = $("hmGrid");
    if (!grid) return;
    grid.textContent = "";
    var hm = state.heatmap;
    if (!hm) return;
    var metric = state.heatmapMetric;
    var scale = hmScale(hm, metric);
    var now = kstNow();
    var corner = document.createElement("div");
    corner.className = "hm-corner";
    corner.textContent = "KST";
    grid.appendChild(corner);
    for (var h = 0; h < 24; h++) {
      var lab = document.createElement("div");
      lab.className = "hm-hlabel";
      lab.textContent = pad2(h);
      grid.appendChild(lab);
    }
    var cells = hm.cells || [];
    for (var d = 0; d < 7; d++) {
      var day = document.createElement("div");
      day.className = "hm-day";
      day.textContent = WEEKDAY_KR[d];
      grid.appendChild(day);
      for (var hh = 0; hh < 24; hh++) {
        var c = cells[d * 24 + hh] || { d: d, h: hh, n: 0 };
        var isNow = d === now.weekday && hh === now.hour;
        grid.appendChild(hmCellButton(c, metric, scale, "full", d, hh, isNow, WEEKDAY_KR[d] + " " + pad2(hh) + "시"));
      }
    }
  }

  function renderHeatmapBlocks() {
    var box = $("hmBlocks");
    if (!box) return;
    box.textContent = "";
    var hm = state.heatmap;
    if (!hm) return;
    var metric = state.heatmapMetric;
    var scale = hmScale(hm, metric);
    var now = kstNow();
    var nowBlock = Math.floor(now.hour / 4);
    var blks = hm.blocks || [];
    var corner = document.createElement("div");
    corner.className = "hm-corner";
    corner.textContent = "KST";
    box.appendChild(corner);
    blks.forEach(function (blk) {
      var el = document.createElement("div");
      el.className = "hm-blabel";
      el.textContent = blk.label;
      box.appendChild(el);
    });
    for (var d = 0; d < 7; d++) {
      var day = document.createElement("div");
      day.className = "hm-day";
      day.textContent = WEEKDAY_KR[d];
      box.appendChild(day);
      blks.forEach(function (blk, bi) {
        var c = (blk.days || [])[d] || { d: d, n: 0 };
        var isNow = d === now.weekday && bi === nowBlock;
        box.appendChild(hmCellButton(c, metric, scale, "blocks", d, bi, isNow, WEEKDAY_KR[d] + " " + blk.label + "시 묶음"));
      });
    }
  }

  function renderHeatmapLegend() {
    var hm = state.heatmap;
    var bar = $("hmLegendBar"), lo = $("hmLegendLow"), hi = $("hmLegendHigh");
    if (!hm || !bar) return;
    var metric = state.heatmapMetric;
    var scale = hmScale(hm, metric);
    bar.style.background = hmRampGradient(metric);
    if (lo) lo.textContent = "낮음 " + (metric === "rvol" ? fmtRvol(scale.lo) : fmtVolPct(scale.lo));
    if (hi) hi.textContent = "높음 " + (metric === "rvol" ? fmtRvol(scale.hi) : fmtVolPct(scale.hi));
  }

  function renderHeatmap() {
    var hm = state.heatmap;
    if (!hm) return;
    var narrow = window.matchMedia && window.matchMedia("(max-width: 640px)").matches;
    if (!state.heatmapView) state.heatmapView = narrow ? "blocks" : "full";
    var view = state.heatmapView;
    var scroll = $("hmScroll"), blocks = $("hmBlocks");
    if (scroll) scroll.hidden = view !== "full";
    if (blocks) blocks.hidden = view !== "blocks";
    document.querySelectorAll(".hm-view-btn").forEach(function (btn) {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-hm-view") === view ? "true" : "false");
    });
    document.querySelectorAll(".hm-metric-btn").forEach(function (btn) {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-hm-metric") === state.heatmapMetric ? "true" : "false");
    });
    if (view === "full") renderHeatmapFull(); else renderHeatmapBlocks();
    renderHeatmapLegend();
    var meta = $("hmMeta");
    if (meta) {
      var days = hm.overall && hm.overall.days ? Math.max(1, Math.round(hm.overall.days)) : 0;
      meta.textContent = "· " + (hm.symbol_label || symbolLabel(state.symbol)) + " 1시간봉 " + (hm.count || 0) + "개"
        + (days ? " (약 " + days + "일)" : "") + " · 기준 " + isoToClock(hm.as_of) + " KST" + (hm.stale ? " · 지연된 값" : "");
    }
  }

  function hmStatFor(view, d, key) {
    var hm = state.heatmap;
    if (!hm) return null;
    if (view === "blocks") {
      var blk = (hm.blocks || [])[key];
      if (!blk) return null;
      return { stat: (blk.days || [])[d] || null, label: WEEKDAY_KR[d] + " " + blk.label + "시 묶음" };
    }
    var cell = (hm.cells || [])[d * 24 + key];
    return { stat: cell || null, label: WEEKDAY_KR[d] + " " + pad2(key) + "시" };
  }

  function hmDescribe(view, d, key) {
    var got = hmStatFor(view, d, key);
    if (!got) return "";
    var stat = got.stat || { n: 0 };
    var text = got.label + " · ";
    if (!stat.n) return text + "표본 없음";
    text += "평균 변동폭 " + fmtVolPct(stat.vol_pct) + " · 거래량 " + fmtRvol(stat.rvol) + " (" + rvolWord(stat.rvol) + ") · 표본 " + stat.n + "봉";
    if (stat.low_sample) text += " · 표본 적음";
    if (view === "full") {
      var now = kstNow();
      if (d === now.weekday && key === now.hour) text += " · 지금 이 시간대";
    }
    return text;
  }

  function showHmReadout(btn) {
    var view = btn.getAttribute("data-view") || "full";
    var d = Number(btn.getAttribute("data-d"));
    var key = Number(view === "blocks" ? btn.getAttribute("data-b") : btn.getAttribute("data-h"));
    var out = $("hmReadout");
    if (out) out.textContent = hmDescribe(view, d, key);
  }

  function selectHmCell(btn) {
    var view = btn.getAttribute("data-view") || "full";
    var d = Number(btn.getAttribute("data-d"));
    var key = Number(view === "blocks" ? btn.getAttribute("data-b") : btn.getAttribute("data-h"));
    state.heatmapSel = { view: view, d: d, key: key };
    document.querySelectorAll(".hm-cell.is-selected").forEach(function (el) { el.classList.remove("is-selected"); });
    btn.classList.add("is-selected");
    showHmReadout(btn);
  }

  function updateHeatmapNow() {
    var line = $("hmNowLine");
    var hm = state.heatmap;
    var now = kstNow();
    document.querySelectorAll(".hm-cell.is-now").forEach(function (el) { el.classList.remove("is-now"); });
    if (!hm) {
      if (line) line.textContent = state.heatmapError || "현재 KST 시각 기준 요약을 불러오는 중…";
      return;
    }
    var nowBlock = Math.floor(now.hour / 4);
    document.querySelectorAll(".hm-cell").forEach(function (el) {
      var v = el.getAttribute("data-view");
      var d = Number(el.getAttribute("data-d"));
      if (v === "full" && d === now.weekday && Number(el.getAttribute("data-h")) === now.hour) el.classList.add("is-now");
      else if (v === "blocks" && d === now.weekday && Number(el.getAttribute("data-b")) === nowBlock) el.classList.add("is-now");
    });
    if (!line) return;
    line.textContent = "";
    var tag = document.createElement("span");
    tag.className = "hm-now-tag";
    tag.textContent = "NOW";
    line.appendChild(tag);
    var hstat = (hm.hours || [])[now.hour] || { n: 0 };
    var days = hm.overall && hm.overall.days ? Math.max(1, Math.round(hm.overall.days)) : 0;
    var addT = function (t) { line.appendChild(document.createTextNode(t)); };
    var addB = function (t) { var b = document.createElement("b"); b.textContent = t; line.appendChild(b); };
    addT("현재 KST ");
    addB(WEEKDAY_KR[now.weekday] + " " + pad2(now.hour) + "시");
    if (!hstat.n) {
      addT(" · 이 시간대 표본이 아직 없습니다");
    } else {
      addT(" · 최근 " + (days || "약 30") + "일 이 시간대 평균 변동폭 ");
      addB(fmtVolPct(hstat.vol_pct));
      addT(" · 거래량 ");
      addB(rvolWord(hstat.rvol) + " (" + fmtRvol(hstat.rvol) + ")");
    }
  }

  function clearHeatmap(msg) {
    state.heatmap = null;
    state.heatmapSymbol = "";
    state.heatmapSel = null;
    ["hmGrid", "hmBlocks"].forEach(function (id) { var el = $(id); if (el) el.textContent = ""; });
    var meta = $("hmMeta");
    if (meta) meta.textContent = "";
    var out = $("hmReadout");
    if (out) out.textContent = msg || "셀에 마우스를 올리거나 탭하면 그 시간대의 평균 변동폭·거래량 배수·표본 수를 보여줍니다.";
    var line = $("hmNowLine");
    if (line) line.textContent = msg || "현재 KST 시각 기준 요약을 불러오는 중…";
  }

  function loadHeatmap(force) {
    var sym = state.symbol;
    if (!force && state.heatmap && state.heatmapSymbol === sym && state.heatmapAt && (Date.now() - state.heatmapAt) < 300000) return;
    var seq = ++state.heatmapSeq;
    fetchJSON("/api/chart/heatmap?symbol=" + encodeURIComponent(sym)).then(function (data) {
      if (seq !== state.heatmapSeq) return;
      state.heatmap = data;
      state.heatmapSymbol = sym;
      state.heatmapAt = Date.now();
      state.heatmapError = "";
      state.heatmapSel = null;
      var out = $("hmReadout");
      if (out) out.textContent = "셀에 마우스를 올리거나 탭하면 그 시간대의 평균 변동폭·거래량 배수·표본 수를 보여줍니다.";
      renderHeatmap();
      updateHeatmapNow();
      scheduleHeatmapPoll(false);
    }).catch(function (err) {
      if (seq !== state.heatmapSeq) return;
      state.heatmapError = (err && err.message) ? err.message : "히트맵을 불러오지 못했습니다.";
      if (!state.heatmap || state.heatmapSymbol !== sym) clearHeatmap(state.heatmapError + " 잠시 후 다시 시도합니다.");
      scheduleHeatmapPoll(true);
    });
  }

  function scheduleHeatmapPoll(retry) {
    if (state.heatmapTimer) clearTimeout(state.heatmapTimer);
    state.heatmapTimer = setTimeout(function () {
      state.heatmapTimer = 0;
      if (document.hidden) { scheduleHeatmapPoll(retry); return; }
      loadHeatmap(true);
    }, retry ? 30000 : 300000);
  }

  /* ---------------------------------------------------------------- v100 수수료·펀딩 손익분기 계산기 */
  function feeNum(id, fallback) {
    var el = $(id);
    if (!el) return fallback;
    var raw = String(el.value == null ? "" : el.value).replace(/,/g, "").trim();
    if (raw === "") return fallback;
    var n = Number(raw);
    return isFinite(n) ? n : fallback;
  }

  function fmtUsdt(v) {
    if (v == null || !isFinite(Number(v))) return "—";
    var n = Number(v);
    var abs = Math.abs(n);
    var digits = abs > 0 && abs < 1 ? 4 : 2;
    return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: digits });
  }

  function fmtSignedUsdt(v) {
    if (v == null || !isFinite(Number(v))) return "—";
    var n = Number(v);
    return (n < 0 ? "−" : "") + fmtUsdt(Math.abs(n));
  }

  function fmtAmtPct(v, digits) {
    if (v == null || !isFinite(Number(v))) return "—";
    var n = Number(v);
    var d = digits == null ? 3 : digits;
    return (n < 0 ? "−" : "") + Math.abs(n).toFixed(d) + "%";
  }

  function fmtBps(pct) {
    if (pct == null || !isFinite(Number(pct))) return "—";
    var bps = Number(pct) * 100;
    return (bps < 0 ? "−" : "") + Math.abs(bps).toFixed(1) + " bps";
  }

  function fmtQty(v) {
    if (v == null || !isFinite(Number(v))) return "—";
    var n = Number(v);
    var digits = n >= 100 ? 2 : (n >= 1 ? 4 : 6);
    return n.toLocaleString("en-US", { maximumFractionDigits: digits });
  }

  function updateFeeLink() {
    var el = $("feeLinkNote");
    if (!el) return;
    el.textContent = feeState.priceAuto ? (symbolLabel(state.symbol) + " 현재가 연동") : "진입가 직접 입력";
    if (feeState.priceAuto) el.classList.add("is-auto"); else el.classList.remove("is-auto");
  }

  function syncFeePrice() {
    if (feeState.priceAuto) {
      var q = state.quotes[state.symbol];
      var p = q && q.price != null ? Number(q.price) : null;
      var el = $("feePrice");
      if (el && p != null && p > 0) {
        var next = p.toFixed(digitsFor(p));
        if (el.value !== next) el.value = next;
      }
    }
    updateFeeLink();
  }

  function markFeePreset(key) {
    feeState.preset = key || "";
    document.querySelectorAll(".fee-preset").forEach(function (btn) {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-fee-preset") === feeState.preset ? "true" : "false");
    });
  }

  function detectFeePreset() {
    var entry = feeNum("feeEntryPct", NaN);
    var exit = feeNum("feeExitPct", NaN);
    var found = "";
    FEE_PRESETS.forEach(function (p) {
      if (!found && Math.abs(entry - p.rate) < 1e-9 && Math.abs(exit - p.rate) < 1e-9) found = p.key;
    });
    markFeePreset(found);
  }

  function markFeeHours() {
    var h = feeNum("feeHours", NaN);
    document.querySelectorAll(".fee-chip").forEach(function (btn) {
      btn.setAttribute("aria-pressed", Number(btn.getAttribute("data-fee-hours")) === h ? "true" : "false");
    });
  }

  function buildFeeCompareRows() {
    var box = $("feeCmpBars");
    if (!box || box.children.length) return;
    FEE_COMPARE.forEach(function (row) {
      var r = document.createElement("div");
      r.className = "fee-bar-row " + row.cls;
      r.setAttribute("data-fee-row", row.key);
      var name = document.createElement("span");
      name.className = "fee-bar-name";
      name.textContent = row.label;
      var track = document.createElement("span");
      track.className = "fee-bar-track";
      var fill = document.createElement("span");
      fill.className = "fee-bar-fill";
      fill.style.display = "block";
      fill.style.width = "0%";
      track.appendChild(fill);
      var val = document.createElement("span");
      val.className = "fee-bar-val";
      val.textContent = "—";
      r.appendChild(name);
      r.appendChild(track);
      r.appendChild(val);
      box.appendChild(r);
    });
  }

  function updateFeeCompare(notional) {
    var box = $("feeCmpBars");
    if (!box) return;
    var maxAbs = 0;
    FEE_COMPARE.forEach(function (row) { maxAbs = Math.max(maxAbs, Math.abs(row.rate * 2)); });
    FEE_COMPARE.forEach(function (row) {
      var rtp = row.rate * 2;
      var cost = notional * rtp / 100;
      var rowEl = box.querySelector('[data-fee-row="' + row.key + '"]');
      if (!rowEl) return;
      var fill = rowEl.querySelector(".fee-bar-fill");
      var val = rowEl.querySelector(".fee-bar-val");
      var w = maxAbs > 0 ? Math.max(3, Math.abs(rtp) / maxAbs * 100) : 0;
      if (fill) fill.style.width = w.toFixed(1) + "%";
      if (val) val.textContent = (cost < 0 ? "−" : "") + fmtUsdt(Math.abs(cost)) + " USDT (" + fmtAmtPct(rtp, 3) + ")";
    });
    var diff = $("feeCmpDiff");
    if (diff) {
      var diffCost = notional * (0.05 - 0.02) * 2 / 100;
      var hfDiffCost = notional * (0.075 - (-0.025)) * 2 / 100;
      diff.textContent = "테이커 − 지정가 메이커 차이: " + fmtUsdt(diffCost) + " USDT (0.060%p) · 고빈도 참고 기준 차이: " + fmtUsdt(hfDiffCost) + " USDT (0.200%p)";
    }
  }

  function updateFeeCalc() {
    var price = feeNum("feePrice", NaN);
    var notional = Math.max(0, feeNum("feeNotional", 0) || 0);
    var lev = clamp(Math.round(feeNum("feeLevNum", 10) || 10), 1, 20);
    var entryPct = feeNum("feeEntryPct", 0);
    var exitPct = feeNum("feeExitPct", 0);
    var hours = Math.max(0, feeNum("feeHours", 0) || 0);
    var fundingPct = feeNum("feeFundingPct", 0);

    var range = $("feeLevRange");
    if (range && document.activeElement !== range && Number(range.value) !== lev) range.value = String(lev);
    setText("feeLevEcho", lev + "x");
    setText("feeEntryBps", fmtBps(entryPct));
    setText("feeExitBps", fmtBps(exitPct));
    var fundCount = Math.floor((hours + 1e-9) / 8);
    setText("feeFundCount", "8시간 기준 " + fundCount + "회");

    var entryFee = notional * entryPct / 100;
    var exitFee = notional * exitPct / 100;
    var roundTrip = entryFee + exitFee;
    var roundTripPct = entryPct + exitPct;
    var fundingCost = notional * fundingPct / 100 * fundCount;
    var totalCost = roundTrip + fundingCost;
    var bePct = notional > 0 ? totalCost / notional * 100 : 0;
    var hasPrice = isFinite(price) && price > 0;
    var beLong = hasPrice ? price * (1 + bePct / 100) : null;
    var beShort = hasPrice ? price * (1 - bePct / 100) : null;
    var roeBe = bePct * lev;

    setText("feeFeeTotal", fmtSignedUsdt(roundTrip) + " USDT");
    setText("feeFeeSub", "왕복 " + fmtAmtPct(roundTripPct, 3) + " · 진입 " + fmtSignedUsdt(entryFee) + " + 청산 " + fmtSignedUsdt(exitFee));
    setText("feeFundTotal", fmtSignedUsdt(fundingCost) + " USDT");
    setText("feeFundSub", "8시간 기준 " + fundCount + "회 · 8h당 " + fmtAmtPct(fundingPct, 3));
    setText("feeBePct", fmtAmtPct(bePct, 3));
    setText("feeBeSub", "총비용 " + fmtSignedUsdt(totalCost) + " USDT · " + lev + "x 증거금 기준 " + fmtAmtPct(roeBe, 2) + " 움직임");
    var digits = hasPrice ? digitsFor(price) : 2;
    setText("feeBeLong", hasPrice ? fmtPrice(beLong, digits) + " USDT" : "—");
    setText("feeBeShort", hasPrice ? fmtPrice(beShort, digits) + " USDT" : "—");
    setText("feeBePriceSub", hasPrice
      ? "진입가 " + fmtPrice(price, digits) + " USDT 기준 · 롱 " + fmtAmtPct(bePct, 3) + " / 숏 " + fmtAmtPct(-bePct, 3)
      : "진입 가격을 입력하면 롱·숏 도달 가격을 계산합니다");
    var outBe = $("feeOutBe");
    if (outBe) {
      outBe.classList.toggle("is-good", bePct <= 0);
      outBe.classList.toggle("is-warn", bePct > 0 && bePct >= 0.5);
    }
    setText("feeCmpNotional", fmtUsdt(notional).replace(/\.00$/, ""));
    updateFeeCompare(notional);
    var meta = $("feeMeta");
    if (meta) {
      meta.textContent = "증거금(" + lev + "x) " + fmtUsdt(notional / lev) + " USDT · 수량 약 "
        + (hasPrice ? fmtQty(notional / price) : "—") + " " + symbolLabel(state.symbol)
        + " · 레버리지는 증거금과 증거금 대비 변동폭 환산에만 반영됩니다";
    }
  }

  function initFeeCalc() {
    buildFeeCompareRows();
    updateFeeLink();
    updateFeeCalc();
  }

  function bindExtras() {
    document.querySelectorAll(".hm-metric-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var m = btn.getAttribute("data-hm-metric");
        if (!m || m === state.heatmapMetric) return;
        state.heatmapMetric = m;
        if (state.heatmap) renderHeatmap(); else updateHeatmapNow();
      });
    });
    document.querySelectorAll(".hm-view-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var v = btn.getAttribute("data-hm-view");
        if (!v || v === state.heatmapView) return;
        state.heatmapView = v;
        state.heatmapViewChosen = true;
        if (state.heatmap) {
          renderHeatmap();
          var out = $("hmReadout");
          if (out) out.textContent = "셀에 마우스를 올리거나 탭하면 그 시간대의 평균 변동폭·거래량 배수·표본 수를 보여줍니다.";
        }
      });
    });
    ["hmGrid", "hmBlocks"].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.addEventListener("pointerover", function (ev) {
        var b = ev.target && ev.target.closest ? ev.target.closest(".hm-cell") : null;
        if (b) showHmReadout(b);
      });
      el.addEventListener("focusin", function (ev) {
        var b = ev.target && ev.target.closest ? ev.target.closest(".hm-cell") : null;
        if (b) showHmReadout(b);
      });
      el.addEventListener("click", function (ev) {
        var b = ev.target && ev.target.closest ? ev.target.closest(".hm-cell") : null;
        if (b) selectHmCell(b);
      });
    });
    try {
      var mq = window.matchMedia("(max-width: 640px)");
      var onMq = function () {
        if (state.heatmapViewChosen) return;
        var next = mq.matches ? "blocks" : "full";
        if (next !== state.heatmapView) {
          state.heatmapView = next;
          if (state.heatmap) renderHeatmap();
        }
      };
      if (mq.addEventListener) mq.addEventListener("change", onMq);
    } catch (e) { /* noop */ }

    var feePrice = $("feePrice");
    if (feePrice) feePrice.addEventListener("input", function () {
      feeState.priceAuto = false;
      updateFeeLink();
      updateFeeCalc();
    });
    var reset = $("feePriceReset");
    if (reset) reset.addEventListener("click", function () {
      feeState.priceAuto = true;
      syncFeePrice();
      updateFeeCalc();
    });
    ["feeNotional", "feeEntryPct", "feeExitPct", "feeHours", "feeFundingPct"].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.addEventListener("input", function () {
        if (id === "feeEntryPct" || id === "feeExitPct") detectFeePreset();
        if (id === "feeHours") markFeeHours();
        updateFeeCalc();
      });
    });
    var levRange = $("feeLevRange"), levNum = $("feeLevNum");
    if (levRange) levRange.addEventListener("input", function () {
      if (levNum) levNum.value = levRange.value;
      updateFeeCalc();
    });
    if (levNum) {
      levNum.addEventListener("input", function () {
        var v = clamp(Math.round(Number(levNum.value) || 1), 1, 20);
        if (levRange) levRange.value = String(v);
        updateFeeCalc();
      });
      levNum.addEventListener("change", function () {
        var v = clamp(Math.round(Number(levNum.value) || 1), 1, 20);
        levNum.value = String(v);
        if (levRange) levRange.value = String(v);
        updateFeeCalc();
      });
    }
    document.querySelectorAll(".fee-preset").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var key = btn.getAttribute("data-fee-preset");
        var p = null;
        FEE_PRESETS.forEach(function (x) { if (x.key === key) p = x; });
        if (!p) return;
        if (!gateAllow()) return;
        var en = $("feeEntryPct"), ex = $("feeExitPct");
        if (en) en.value = String(p.rate);
        if (ex) ex.value = String(p.rate);
        markFeePreset(p.key);
        updateFeeCalc();
      });
    });
    document.querySelectorAll(".fee-chip").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var h = btn.getAttribute("data-fee-hours");
        var el = $("feeHours");
        if (el) el.value = h;
        markFeeHours();
        updateFeeCalc();
      });
    });
  }

  function bindControls() {
    document.querySelectorAll(".chart-symbol").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var sym = btn.getAttribute("data-symbol");
        if (!sym || sym === state.symbol) return;
        if (!gateAllow()) return;
        state.symbol = sym;
        state.useAlt = false;
        state.patternIndex = 0;
        feeState.priceAuto = true;
        syncFeePrice();
        updateFeeCalc();
        clearHeatmap();
        loadHeatmap(true);
        rtOnQueryChange();
        refresh({ resetView: true });
      });
    });
    document.querySelectorAll(".chart-tf").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var itv = btn.getAttribute("data-interval");
        if (!itv || itv === state.interval) return;
        if (!gateAllow()) return;
        state.interval = itv;
        state.useAlt = false;
        state.patternIndex = 0;
        rtOnQueryChange();
        refresh({ resetView: true });
      });
    });
    document.querySelectorAll(".chart-mode").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var mode = btn.getAttribute("data-mode");
        if (!mode || !MODE_DEFAULTS[mode]) return;
        if (!gateAllow()) return;
        setMode(mode, false);
      });
    });
    var sr = $("toggleSr");
    if (sr) sr.addEventListener("click", function () {
      if (!gateAllow()) return;
      state.show.sr = !state.show.sr;
      sr.setAttribute("aria-pressed", state.show.sr ? "true" : "false");
      scheduleDraw();
    });
    var vp = $("toggleVp");
    if (vp) vp.addEventListener("click", function () {
      if (!gateAllow()) return;
      state.show.vp = !state.show.vp;
      vp.setAttribute("aria-pressed", state.show.vp ? "true" : "false");
      scheduleDraw();
    });
    var fit = $("chartFitBtn");
    if (fit) fit.addEventListener("click", function () { fitView(); scheduleDraw(); });
    var retry = $("chartRetry");
    if (retry) retry.addEventListener("click", function () { refresh({ resetView: true }); });

    function toggleAlt() {
      if (!altWave()) return;
      if (!gateAllow()) return;
      state.useAlt = !state.useAlt;
      fitView();
      updateSummaryDom();
      if (evidenceOpen()) buildEvidence();
      scheduleDraw();
    }
    var altBtn = $("altCountBtn");
    if (altBtn) altBtn.addEventListener("click", toggleAlt);
    var evAlt = $("evidenceAltBtn");
    if (evAlt) evAlt.addEventListener("click", toggleAlt);

    var openBtn = $("openEvidence");
    if (openBtn) openBtn.addEventListener("click", function () {
      if (!gateAllow()) return;
      openEvidence(state.evidenceTab || "wave");
    });
    var sumBtn = $("summaryEvidenceBtn");
    if (sumBtn) sumBtn.addEventListener("click", function () { openEvidence("wave"); });
    document.querySelectorAll(".sum-card").forEach(function (card) {
      card.addEventListener("click", function () {
        openEvidence(card.getAttribute("data-tab") || "wave");
      });
    });
    document.querySelectorAll(".evidence-tab").forEach(function (tabBtn) {
      tabBtn.addEventListener("click", function () {
        selectEvidenceTab(tabBtn.getAttribute("data-evidence-tab"));
      });
    });
    var closeBtn = $("closeEvidence");
    if (closeBtn) closeBtn.addEventListener("click", closeEvidence);
    var backdrop = $("evidenceBackdrop");
    if (backdrop) backdrop.addEventListener("click", closeEvidence);

    document.addEventListener("keydown", function (ev) {
      if (ev.key !== "Escape") return;
      if (gate.open) { gateCloseModal(); return; }
      if (evidenceOpen()) closeEvidence();
    });
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) {
        // 숨은 탭에서는 소켓·폴백을 닫아 메모리·트래픽을 아낀다.
        rtSuspend();
        return;
      }
      rtResume();
      if (state.bars.length && !state.loading) refresh({});
    });
    window.addEventListener("pagehide", function () { rtSuspend(); });
    window.addEventListener("pageshow", function (ev) { if (ev && ev.persisted) rtResume(); });

    var canvas = $("chartCanvas");
    if (canvas) {
      canvas.addEventListener("pointerdown", onPointerDown);
      canvas.addEventListener("pointermove", onPointerMove);
      canvas.addEventListener("pointerup", onPointerUp);
      canvas.addEventListener("pointercancel", onPointerUp);
      canvas.addEventListener("pointerleave", onPointerLeave);
      canvas.addEventListener("wheel", onWheel, { passive: false });
    }
    window.addEventListener("resize", function () {
      fitCanvas();
      clampView();
      scheduleDraw();
    });
    window.addEventListener("orientationchange", function () {
      setTimeout(function () { fitCanvas(); clampView(); scheduleDraw(); }, 180);
    });
  }

  function init() {
    fitCanvas();
    state.heatmapView = (window.matchMedia && window.matchMedia("(max-width: 640px)").matches) ? "blocks" : "full";
    bindControls();
    bindExtras();
    gateInit();          // v104 — 저장된 설정 복원(동기) + 로그인 확인(비동기) + 무료 체험 알약
    initFeeCalc();
    updateTabsDom();
    updateSummaryDom();
    refresh({ resetView: true });
    loadHeatmap(true);
    // 웹폰트(Roboto Mono) 로드 후 글자 폭이 바뀌면 한 번 더 그려 라벨·가격칩 폭을 맞춘다.
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(function () { scheduleDraw(); });
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
