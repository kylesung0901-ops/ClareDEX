/* 클레어덱스 커뮤니티 (v74) — 1초 관점 투표 · 댓글·대댓글 · 종목별 한줄 광장 · 활동 뱃지
 *
 * /p/<id> 글 페이지와 메인 상세 모달이 같은 규칙을 쓰도록 한 파일에 모았다.
 *  - 투표: 브라우저 토큰 + IP 로 1인 1표. 결과는 즉시 비율(%).
 *  - 댓글: 읽기는 누구나, 쓰기는 휴대폰 인증 회원(비회원은 가입 링크로 안내).
 *  - 광장: 종목 칩을 누르면 그 종목의 한 줄 의견으로 전환.
 * 서버가 계산한 실제 기록만 그린다(가짜 회원·가짜 댓글을 만들지 않는다).
 */
(function () {
  "use strict";

  var VOTER_KEY = "claredex_voter";
  var CD = {};

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function voterToken() {
    try {
      var token = localStorage.getItem(VOTER_KEY);
      if (token && token.length >= 8) return token;
      var made = "v" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
      localStorage.setItem(VOTER_KEY, made);
      return made;
    } catch (e) {
      return "";
    }
  }

  function timeAgo(iso) {
    var t = new Date(iso).getTime();
    if (isNaN(t)) return "";
    var diff = Date.now() - t;
    if (diff < 60 * 1000) return "방금";
    if (diff < 3600 * 1000) return Math.floor(diff / 60000) + "분 전";
    if (diff < 86400 * 1000) return Math.floor(diff / 3600000) + "시간 전";
    if (diff < 7 * 86400 * 1000) return Math.floor(diff / 86400000) + "일 전";
    return String(iso).slice(5, 16).replace("T", " ");
  }

  function badgeHtml(badges) {
    var list = (badges || []).slice(0, 2);
    if (!list.length) return null;
    var row = document.createElement("span");
    row.className = "badge-row";
    list.forEach(function (badge) {
      var chip = document.createElement("span");
      chip.className = "badge-chip badge-" + String(badge.key || "");
      chip.textContent = badge.label || "";
      row.appendChild(chip);
    });
    return row;
  }

  function track(name, detail) {
    try {
      if (window.ClareDEXTrack && window.ClareDEXTrack.stage) {
        window.ClareDEXTrack.stage(name, { detail: detail || "", once: true });
      }
    } catch (e) { /* 계측 실패는 화면을 막지 않는다 */ }
  }

  async function jsonFetch(url, options) {
    var res = await fetch(url, options);
    var data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok || !data || data.ok === false) {
      var err = new Error((data && data.error) || "요청을 처리하지 못했습니다.");
      err.status = res.status;
      err.code = data && data.code;
      err.data = data;
      throw err;
    }
    return data;
  }

  function postJSON(url, body) {
    return jsonFetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(body || {})
    });
  }

  /* ------------------------------------------------------------ 1초 관점 투표 */
  function paintVote(root, vote) {
    var total = Number(vote.total || 0);
    var totalEl = $(".vote-total", root) || $("#voteTotal");
    if (totalEl) totalEl.textContent = total + "명 참여";
    var questionEl = $(".vote-question", root);
    if (questionEl && vote.question) {
      questionEl.textContent = vote.question;
      if (vote.official) {
        var badge = document.createElement("span");
        badge.className = "vote-official";
        badge.textContent = "공식 질문";
        questionEl.appendChild(badge);
      }
    }
    (vote.options || []).forEach(function (option) {
      var btn = $('.vote-option[data-vote="' + option.key + '"]', root);
      if (!btn) return;
      var mine = vote.my_choice === option.key;
      btn.setAttribute("aria-pressed", mine ? "true" : "false");
      btn.classList.toggle("is-mine", !!mine);
      var fill = $(".vote-fill", btn);
      if (fill) fill.style.width = Number(option.pct || 0) + "%";
      var pct = $(".vote-pct", btn);
      if (pct) pct.textContent = Number(option.pct || 0) + "%";
      var count = $(".vote-count", btn);
      if (count) count.textContent = Number(option.count || 0) + "명";
    });
  }

  function buildVote(root) {
    root.classList.add("vote-block");
    root.innerHTML =
      '<div class="vote-head"><p class="vote-kicker">1초 관점 투표</p>' +
      '<p class="vote-total">0명 참여</p></div>' +
      '<p class="vote-question" id="voteQuestion">이 이슈, 시장에 어떤 영향일까요?</p>' +
      '<div class="vote-options" role="group" aria-label="관점 선택"></div>' +
      '<p class="vote-note">클릭 한 번이면 끝 · 1인 1표</p>';
    var box = $(".vote-options", root);
    [["positive", "긍정 요인"], ["watch", "신중·관망"], ["volatile", "단기 변동"]].forEach(function (pair) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "vote-option";
      btn.setAttribute("data-vote", pair[0]);
      btn.setAttribute("aria-pressed", "false");
      btn.innerHTML = '<span class="vote-label">' + esc(pair[1]) + '</span>' +
        '<span class="vote-bar" aria-hidden="true"><span class="vote-fill" style="width:0%"></span></span>' +
        '<span class="vote-pct">0%</span><span class="vote-count">0명</span>';
      box.appendChild(btn);
    });
  }

  function bindVote(root, postId) {
    if (root.getAttribute("data-vote-bound") === "1") return;
    root.setAttribute("data-vote-bound", "1");
    root.addEventListener("click", async function (ev) {
      var btn = ev.target.closest(".vote-option");
      if (!btn) return;
      var choice = btn.getAttribute("data-vote");
      if (!choice) return;
      var note = $(".vote-note", root);
      $$(".vote-option", root).forEach(function (other) { other.disabled = true; });
      try {
        var data = await postJSON("/api/posts/" + encodeURIComponent(postId) + "/votes",
          { choice: choice, token: voterToken() });
        paintVote(root, data.vote || {});
        if (note) {
          note.textContent = data.created
            ? "참여했습니다 · 결과는 계속 바뀝니다"
            : (data.vote && data.vote.my_choice === choice
              ? "이미 참여하셨어요 · 1인 1표"
              : "이미 참여하셨어요");
        }
        track("vote_" + choice, "post_" + postId);
      } catch (err) {
        if (note) note.textContent = err.message || "투표를 저장하지 못했습니다.";
      } finally {
        $$(".vote-option", root).forEach(function (other) { other.disabled = false; });
      }
    });
  }

  CD.mountVote = async function (root, postId) {
    if (!root) return;
    if (root.getAttribute("data-vote-ready") !== "1") {
      if (!root.querySelector(".vote-options")) buildVote(root);
      root.setAttribute("data-vote-ready", "1");
      bindVote(root, postId);
    }
    // 이미 참여한 선택을 표시하려고 한 번만 서버에 묻는다(SSR 은 표 숫자만 안다).
    try {
      var data = await jsonFetch("/api/posts/" + encodeURIComponent(postId) +
        "/engagement?token=" + encodeURIComponent(voterToken()), { credentials: "same-origin" });
      if (data.vote) paintVote(root, data.vote);
    } catch (e) { /* 서버가 없으면 SSR 숫자를 그대로 둔다 */ }
  };

  /* ------------------------------------------------------------ 댓글·대댓글 */
  function commentNode(comment, isReply, ctx) {
    var li = document.createElement("li");
    li.className = "comment" + (isReply ? " is-reply" : "");
    li.dataset.commentId = String(comment.id);

    var top = document.createElement("div");
    top.className = "comment-top";
    var author = document.createElement("span");
    author.className = "comment-author";
    author.textContent = comment.display_name || comment.author_name || "익명";
    top.appendChild(author);
    var badges = badgeHtml(comment.badges);
    if (badges) top.appendChild(badges);
    var time = document.createElement("time");
    time.className = "comment-time";
    time.textContent = timeAgo(comment.created_at);
    time.title = String(comment.created_at || "").replace("T", " ");
    top.appendChild(time);

    var body = document.createElement("p");
    body.className = "comment-body-text";
    body.textContent = comment.body || "";

    li.appendChild(top);
    li.appendChild(body);

    if (!isReply && ctx.member) {
      var actions = document.createElement("div");
      actions.className = "comment-actions";
      var toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "reply-toggle";
      toggle.textContent = "답글";
      toggle.setAttribute("aria-expanded", "false");
      actions.appendChild(toggle);
      li.appendChild(actions);
      var holder = document.createElement("div");
      li.appendChild(holder);
      toggle.addEventListener("click", function () {
        var open = holder.childElementCount > 0;
        holder.textContent = "";
        toggle.setAttribute("aria-expanded", open ? "false" : "true");
        if (open) return;
        holder.appendChild(replyForm(comment, ctx));
        var box = $("textarea", holder);
        if (box) box.focus();
      });
    }
    return li;
  }

  function replyForm(comment, ctx) {
    var form = document.createElement("form");
    form.className = "comment-form is-reply-form";
    form.innerHTML = '<div class="comment-form-row">' +
      '<textarea class="comment-body" rows="2" maxlength="500" required ' +
      'placeholder="' + esc((comment.display_name || comment.author_name || "익명") + "에게 답글") + '"></textarea>' +
      '<button class="btn btn-gold btn-sm comment-submit" type="submit">등록</button></div>' +
      '<p class="comment-msg" role="status"></p>';
    var area = $("textarea", form);
    var submit = $("button", form);
    var msg = $(".comment-msg", form);
    form.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      var text = area.value.trim();
      if (!text) { area.focus(); return; }
      submit.disabled = true;
      msg.textContent = "";
      try {
        var data = await postJSON("/api/posts/" + encodeURIComponent(ctx.postId) + "/comments",
          { body: text, parent_id: comment.id, token: voterToken() });
        ctx.render(data);
        track("comment_reply", "post_" + ctx.postId);
      } catch (err) {
        msg.textContent = err.message;
      } finally {
        submit.disabled = false;
      }
    });
    return form;
  }

  CD.comments = function (root) {
    if (!root) return null;
    var postId = root.getAttribute("data-post-id") || "";
    var gate = $(".comment-gate", root);
    var form = $("#commentForm", root);
    var list = $("#commentList", root);
    var countEl = $("#commentCount", root);
    var emptyEl = $("#commentEmpty", root);
    var ctx = { postId: postId, member: !gate && !!form, render: null };

    ctx.render = function (payload) {
      var comments = (payload && payload.comments) || [];
      list.textContent = "";
      comments.forEach(function (comment) {
        list.appendChild(commentNode(comment, false, ctx));
        (comment.replies || []).forEach(function (reply) {
          list.appendChild(commentNode(reply, true, ctx));
        });
      });
      var total = Number((payload && payload.comment_count) || 0);
      if (countEl) countEl.textContent = String(total);
      if (emptyEl) emptyEl.hidden = total > 0;
      var badge = document.querySelector('[data-post-id="' + postId + '"] .eng-badge');
      if (badge) {
        var parts = [];
        if (payload && payload.vote && payload.vote.total) parts.push("투표 " + payload.vote.total + "명");
        if (total) parts.push("댓글 " + total + "개");
        if (parts.length) badge.textContent = parts.join(" · ");
      }
    };

    if (form) {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        var area = $(".comment-body", form);
        var submit = $(".comment-submit", form);
        var msg = $("#commentMsg", root);
        var text = area.value.trim();
        if (!text) { area.focus(); return; }
        submit.disabled = true;
        submit.textContent = "등록 중…";
        if (msg) { msg.textContent = ""; msg.classList.remove("is-ok"); }
        try {
          var data = await postJSON("/api/posts/" + encodeURIComponent(postId) + "/comments",
            { body: text, token: voterToken() });
          ctx.render(data);
          area.value = "";
          if (msg) { msg.textContent = "등록되었습니다"; msg.classList.add("is-ok"); }
          track("comment_post", "post_" + postId);
        } catch (err) {
          if (msg) msg.textContent = err.message;
        } finally {
          submit.disabled = false;
          submit.textContent = "등록";
        }
      });
    }

    // 닉네임 변경 — 회원 본인만, 댓글 이름표 자리에서 바로.
    var edit = $("#nicknameEdit", root);
    if (edit) {
      edit.addEventListener("click", function () {
        var holder = $(".comment-as", root);
        if (!holder || holder.querySelector("input")) return;
        var current = holder.querySelector("b");
        var form2 = document.createElement("form");
        form2.className = "nickname-form";
        form2.innerHTML = '<input type="text" maxlength="16" aria-label="새 닉네임" ' +
          'value="' + esc(current ? current.textContent : "") + '">' +
          '<button class="btn btn-gold btn-sm" type="submit">저장</button>' +
          '<button class="link-button" type="button" data-cancel="1">취소</button>';
        holder.appendChild(form2);
        var input = $("input", form2);
        input.focus();
        $('[data-cancel="1"]', form2).addEventListener("click", function () {
          holder.textContent = "";
          holder.innerHTML = '의견은 <b>' + esc(current ? current.textContent : "") + '</b> 님 이름으로 남습니다 · ' +
            '<button class="link-button" id="nicknameEdit2" type="button">닉네임 변경</button>';
          $("#nicknameEdit2", holder).addEventListener("click", function () { edit.click(); });
        });
        form2.addEventListener("submit", async function (ev) {
          ev.preventDefault();
          var msg = document.createElement("p");
          msg.className = "comment-msg";
          holder.appendChild(msg);
          try {
            var data = await postJSON("/api/me/nickname", { nickname: input.value });
            holder.innerHTML = '의견은 <b>' + esc(data.nickname) + '</b> 님 이름으로 남습니다 · ' +
              '<button class="link-button" id="nicknameEdit2" type="button">닉네임 변경</button>';
            $("#nicknameEdit2", holder).addEventListener("click", function () { edit.click(); });
            msg.remove();
          } catch (err) {
            msg.textContent = err.message;
          }
        });
      });
    }
    return ctx;
  };

  /* ------------------------------------------------------------ 종목별 한줄 광장 */
  function plazaItem(item) {
    var li = document.createElement("li");
    li.className = "plaza-item";
    li.dataset.plazaId = String(item.id);
    var text = document.createElement("p");
    text.className = "plaza-text";
    text.textContent = item.body || "";
    var meta = document.createElement("p");
    meta.className = "plaza-meta";
    var name = document.createElement("span");
    name.className = "plaza-name";
    name.textContent = item.display_name || item.author_name || "투자자";
    meta.appendChild(name);
    var badges = badgeHtml(item.badges);
    if (badges) meta.appendChild(badges);
    var time = document.createElement("time");
    time.textContent = timeAgo(item.created_at);
    meta.appendChild(time);
    li.appendChild(text);
    li.appendChild(meta);
    return li;
  }

  CD.plaza = function (section) {
    if (!section) return;
    var shell = $("#plazaShell", section);
    if (!shell) return;
    var chips = $("#plazaChips", section);
    var list = $("#plazaList", section);
    var empty = $("#plazaEmpty", section);
    var form = $("#plazaForm", section);
    var input = $("#plazaInput", section);
    var msg = $("#plazaMsg", section);
    var submit = $("#plazaSubmit", section);
    var symbol = shell.getAttribute("data-symbol") || "";
    var loaded = {};

    function paintChips(symbols, active) {
      (symbols || []).forEach(function (info) {
        var chip = $('.plaza-chip[data-plaza="' + info.key + '"]', chips);
        if (!chip) return;
        var on = info.key === active;
        chip.classList.toggle("is-active", on);
        chip.setAttribute("aria-selected", on ? "true" : "false");
        var count = $(".plaza-chip-count", chip);
        if (info.count > 0) {
          if (!count) {
            count = document.createElement("span");
            count.className = "plaza-chip-count";
            chip.appendChild(count);
          }
          count.textContent = String(info.count);
        } else if (count) {
          count.remove();
        }
      });
    }

    function paint(json) {
      symbol = json.symbol || symbol;
      shell.setAttribute("data-symbol", symbol);
      list.textContent = "";
      (json.items || []).forEach(function (item) { list.appendChild(plazaItem(item)); });
      if (empty) empty.hidden = !!(json.items && json.items.length);
      paintChips(json.symbols, symbol);
      loaded[symbol] = json;
    }

    async function load(next) {
      var data = await jsonFetch("/api/plaza?symbol=" + encodeURIComponent(next), { credentials: "same-origin" });
      paint(data);
    }

    if (chips) {
      chips.addEventListener("click", async function (ev) {
        var chip = ev.target.closest(".plaza-chip");
        if (!chip) return;
        var next = chip.getAttribute("data-plaza");
        if (!next || next === symbol) return;
        symbol = next;
        shell.setAttribute("data-symbol", next);
        paintChips(null, next);
        try { await load(next); } catch (e) { /* 잠깐 실패하면 이전 목록 유지 */ }
        track("plaza_symbol", next);
      });
    }

    if (form) {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        var text = (input.value || "").trim();
        if (text.length < 2) { input.focus(); return; }
        submit.disabled = true;
        submit.textContent = "남기는 중…";
        if (msg) { msg.textContent = ""; msg.classList.remove("is-ok"); }
        try {
          var data = await postJSON("/api/plaza", { symbol: symbol, body: text });
          paint(data);
          input.value = "";
          if (msg) { msg.textContent = "남겼습니다"; msg.classList.add("is-ok"); }
          track("plaza_post", symbol);
        } catch (err) {
          if (err.code === "member_required") {
            location.href = (err.data && err.data.signup) || "/signup.html?from=plaza&next=/%23plaza";
            return;
          }
          if (msg) msg.textContent = err.message;
        } finally {
          submit.disabled = false;
          submit.textContent = "남기기";
        }
      });
    }
  };

  CD.ready = function (fn) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fn);
    else fn();
  };

  window.CDSocial = CD;
})();
