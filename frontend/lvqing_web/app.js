/* 官网客服前端：调用 /api/lvqing/chat/message，展示回复、引用来源与推荐项目。 */
(function () {
  "use strict";

  var API_BASE = "/api/lvqing";
  var STORAGE_KEY = "lvqing_chat_session";
  var WELCOME =
    "您好，我是粤教服务的 AI 留学顾问吕青。可以问我留学政策、项目推荐、活动报名或常见问题。";

  var $messages = document.getElementById("messages");
  var $composer = document.getElementById("composer");
  var $input = document.getElementById("input");
  var $send = document.getElementById("send");
  var $quick = document.getElementById("quickReplies");
  var $newChat = document.getElementById("newChat");

  var sessionId = "";
  var busy = false;

  try {
    sessionId = localStorage.getItem(STORAGE_KEY) || "";
  } catch (e) {
    sessionId = "";
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function scrollToBottom() {
    $messages.scrollTop = $messages.scrollHeight;
  }

  function addBubble(role, text) {
    var wrap = el("div", "msg " + role);
    wrap.appendChild(el("div", "bubble", text));
    $messages.appendChild(wrap);
    scrollToBottom();
    return wrap;
  }

  function addSystem(text) {
    var wrap = el("div", "msg assistant");
    var bubble = el("div", "bubble", text);
    bubble.style.background = "#fff7e6";
    bubble.style.borderColor = "#ffe2b3";
    bubble.style.color = "#8a5a00";
    wrap.appendChild(bubble);
    $messages.appendChild(wrap);
    scrollToBottom();
  }

  function addTyping() {
    var wrap = el("div", "msg assistant typing");
    wrap.appendChild(el("div", "bubble", "正在思考…"));
    $messages.appendChild(wrap);
    scrollToBottom();
    return wrap;
  }

  function formatPrice(price) {
    if (price === null || price === undefined || price === "") return "";
    var n = Number(price);
    if (!Number.isFinite(n)) return String(price);
    return "¥" + n.toLocaleString("zh-CN");
  }

  function renderCitations(citations) {
    if (!citations || !citations.length) return null;
    var details = el("details", "citations");
    details.appendChild(el("summary", "", "参考来源（" + citations.length + "）"));
    var list = el("ul");
    citations.forEach(function (c) {
      var title = c.title || c.source_file || "知识库资料";
      var extra = [];
      if (c.version) extra.push("版本 " + c.version);
      if (c.effective_date) extra.push("生效 " + c.effective_date);
      var line = title + (extra.length ? "（" + extra.join("，") + "）" : "");
      list.appendChild(el("li", "", line));
    });
    details.appendChild(list);
    return details;
  }

  function renderRecommendations(recs) {
    if (!recs || !recs.length) return null;
    var box = el("div", "recs");
    recs.forEach(function (rec) {
      var card = el("div", "rec");
      card.appendChild(el("h3", "", rec.project_name || "项目推荐"));

      var meta = [];
      if (rec.category) meta.push(rec.category);
      if (rec.duration) meta.push("学制 " + rec.duration);
      var price = formatPrice(rec.price);
      if (price) meta.push("参考费用 " + price);
      if (meta.length) card.appendChild(el("div", "meta", meta.join(" · ")));

      if (rec.description) card.appendChild(el("p", "", rec.description));

      if (rec.reasons && rec.reasons.length) {
        var reasons = el("p", "", "匹配点：" + rec.reasons.join("；"));
        reasons.style.color = "#2f6bff";
        card.appendChild(reasons);
      }

      if (rec.tags && rec.tags.length) {
        var tags = el("div", "tags");
        rec.tags.forEach(function (t) {
          tags.appendChild(el("span", "tag", String(t)));
        });
        card.appendChild(tags);
      }
      box.appendChild(card);
    });
    return box;
  }

  function renderReply(data) {
    var wrap = addBubble("assistant", data.reply || "（没有返回内容）");
    var extra = el("div", "msg-extra");

    var citations = renderCitations(data.citations);
    if (citations) extra.appendChild(citations);

    var recs = renderRecommendations(data.recommendations);
    if (recs) extra.appendChild(recs);

    if (extra.childNodes.length) {
      wrap.appendChild(extra);
      scrollToBottom();
    }
  }

  function setBusy(value) {
    busy = value;
    $send.disabled = value;
    $input.disabled = false;
    $send.textContent = value ? "发送中" : "发送";
  }

  function autoGrow() {
    $input.style.height = "auto";
    $input.style.height = Math.min($input.scrollHeight, 120) + "px";
  }

  async function send(rawText) {
    if (busy) return;
    var message = String(rawText === undefined ? $input.value : rawText).trim();
    if (!message) return;

    setBusy(true);
    addBubble("user", message);
    $input.value = "";
    autoGrow();

    var typing = addTyping();
    try {
      var res = await fetch(API_BASE + "/chat/message", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: sessionId || null,
          message: message,
          channel: "web",
        }),
      });
      var body = await res.json();
      typing.remove();
      if (!res.ok || body.code !== 0) {
        addSystem(body.message || "服务暂时不可用，请稍后重试。");
      } else {
        var data = body.data || {};
        if (data.session_id) {
          sessionId = data.session_id;
          try {
            localStorage.setItem(STORAGE_KEY, sessionId);
          } catch (e) {
            /* 隐私模式下 localStorage 不可用时忽略 */
          }
        }
        renderReply(data);
      }
    } catch (err) {
      typing.remove();
      addSystem("网络异常，请确认客服服务已启动后重试。");
    } finally {
      setBusy(false);
      $input.focus();
    }
  }

  async function resetChat() {
    if (busy) return;
    if (sessionId) {
      try {
        await fetch(API_BASE + "/chat/session/" + encodeURIComponent(sessionId), {
          method: "DELETE",
        });
      } catch (e) {
        /* 忽略关闭失败，本地重置即可 */
      }
    }
    sessionId = "";
    try {
      localStorage.removeItem(STORAGE_KEY);
    } catch (e) {
      /* ignore */
    }
    $messages.innerHTML = "";
    addBubble("assistant", WELCOME);
  }

  async function restoreHistory() {
    addBubble("assistant", WELCOME);
    if (!sessionId) return;
    try {
      var res = await fetch(
        API_BASE + "/chat/history/" + encodeURIComponent(sessionId)
      );
      var body = await res.json();
      if (res.ok && body.code === 0 && body.data && body.data.messages) {
        body.data.messages.forEach(function (msg) {
          if (msg.role === "user" || msg.role === "assistant") {
            addBubble(msg.role, msg.content || "");
          }
        });
      }
    } catch (e) {
      /* 恢复失败不影响新对话 */
    }
  }

  $composer.addEventListener("submit", function (event) {
    event.preventDefault();
    send();
  });

  $input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      send();
    }
  });

  $input.addEventListener("input", autoGrow);

  if ($quick) {
    $quick.addEventListener("click", function (event) {
      var btn = event.target.closest("button");
      if (btn) send(btn.textContent);
    });
  }

  if ($newChat) {
    $newChat.addEventListener("click", resetChat);
  }

  restoreHistory();
})();
