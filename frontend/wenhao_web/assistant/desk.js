"use strict";
Object.assign(paths, {
  reception: "M3 4h18v13H9l-6 4zM8 10h1m3 0h1m3 0h1",
  quality: "M4 5h10m-10 5h7m-7 5h4m3 1 3 3 7-9",
  knowledge: "M12 6Q6 3 2 5v14q4-2 10 1 6-3 10-1V5q-4-2-10 1v14",
});
function menu() {
  const p = ["todos", "messages"];
  if (me.suite) {
    const staff =
      me.visible_modules.includes("chat") &&
      me.capabilities.includes("feedback.follow");
    if (me.admin || staff) p.unshift("reception");
    if (me.admin || staff || me.visible_modules.includes("manage"))
      p.push("quality");
    if (me.admin) p.push("knowledge");
  }
  if (me.admin) p.push("rules", "templates", "deliveries");
  return p;
}
async function welcome() {
  const ctx = await api("quality/context").catch(() => ({}));
  if (!ctx.suite) return login();
  modal(
    "粤教服务 · 留学咨询",
    '<p>从客户咨询进入，或使用工作台会话登录员工端。</p><a class="primary" href="quality_codex/chat.html">开始咨询</a> ' +
      btn("account", "员工登录") +
      (ctx.demo ? " " + actionButton("try", "体验接待台") : ""),
  );
}
const actionButton = (a, label, cls = "") =>
  `<button type="button" class="${cls}" data-desk="${a}">${label}</button>`;
const originLabels = {
  wechat: "公众号",
  pc: "官网",
  h5: "手机网页",
  mini: "小程序",
};
let active = "",
  socket,
  previous = "",
  lookupData,
  replyDraft = {},
  searchTerm = "",
  channelFilter = "";
function subscribe() {
  socket?.close();
  if (!menu().includes("reception")) return;
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const connection = (socket = new WebSocket(
    protocol + "//" + location.host + "/api/wenhao/reception-live",
  ));
  connection.onopen = () => connection.send(token);
  connection.onmessage = () => checkInbox().catch((e) => toast(e.message));
}
async function checkInbox() {
  if (!me || document.hidden || panel.open || !menu().includes("reception"))
    return;
  const items = await api("reception");
  const signature = JSON.stringify(items);
  if (signature === previous) return;
  if (
    previous &&
    items.some((x) => x.phase === "waiting" && !previous.includes(x.id))
  )
    toast("有新的咨询等待接待");
  previous = signature;
  if (page === "reception") await load();
}
setInterval(() => checkInbox().catch(() => {}), 5000);
function transcript(thread) {
  return thread.messages
    .map(
      (m) =>
        `<div class="talk ${m.role === "user" ? "from" : "to"}"><small>${{ user: "访客", assistant: "智能助手", human: "顾问" }[m.role]}　${m.time.slice(11, 16)}</small><p>${esc(m.content)}</p>${m.citation ? "<small>" + esc(m.citation) + "</small>" : ""}</div>`,
    )
    .join("");
}
async function displayDesk(kind, data, version) {
  if (kind === "knowledge") {
    lookupData = data;
    tools.innerHTML = `<input id="filterFAQ" placeholder="查问题、答案或相似问" aria-label="查问答" value="${esc(searchTerm)}"><div class="bar">${actionButton("test", "试问检索")}${actionButton("docs", "公开资料 · " + data.docs.length)}${actionButton("faq", "新增问答", "primary")}</div>`;
    $("#filterFAQ").oninput = (e) => {
      searchTerm = e.target.value;
      showAnswers();
    };
    return showAnswers();
  }
  const matches = data.filter(
    (c) => !channelFilter || c.channel === channelFilter,
  );
  if (!matches.find((c) => c.id === active))
    active =
      matches.find((c) => c.phase === "waiting")?.id || matches[0]?.id || "";
  const current = matches.find((c) => c.id === active);
  const thread = active ? await api("reception/" + active) : null;
  if (version !== rev) return;
  tools.innerHTML = `<div class="bar"><select aria-label="筛选渠道" id="channel"><option value="">全部渠道</option>${Object.entries(
    originLabels,
  )
    .map(
      ([k, v]) =>
        '<option value="' +
        k +
        '" ' +
        (channelFilter === k ? "selected" : "") +
        ">" +
        v +
        "</option>",
    )
    .join(
      "",
    )}</select>${badge(matches.filter((x) => x.phase === "waiting").length + " 待接入", "late")}</div><div class="bar"><a target="_blank" rel="noopener" href="quality_codex/chat.html">打开客户咨询页 ↗</a>${me.admin ? actionButton("routing", "接待设置") : ""}</div>`;
  $("#channel").onchange = (e) => {
    channelFilter = e.target.value;
    load().catch((e) => toast(e.message));
  };
  if (!thread) {
    list.innerHTML =
      '<div class="empty">' + icon("check") + "暂无待接待会话</div>";
    return;
  }
  const focused = $("#respond textarea") === document.activeElement;
  const waiting = current.phase === "waiting";
  list.innerHTML = `<div class="queue"><h3>当前会话 · ${matches.length}</h3>${matches.map((x) => actionButton("thread:" + x.id, `<b>${esc(x.name.slice(0, 1))}</b><span>${esc(x.name)}<small>${originLabels[x.channel]} · ${stamp(x.time).slice(5)}</small></span><i class="${x.phase}">${x.phase === "waiting" ? "等待" : "接待中"}</i>`, x.id === active ? "chosen" : "")).join("")}</div>
 <div class="thread"><div class="bar"><h3>${esc(current.name)}　<small>${originLabels[current.channel]}</small></h3><small>${waiting ? "已提醒 " + current.attempts + " 次" : "接待人 #" + current.agent}</small></div>
 <div class="history">${transcript(thread)}</div>
 ${waiting ? '<div class="pick"><span>等待人工接入</span>' + actionButton("accept", "接待此会话", "primary") + "</div>" : current.agent === me.uid ? `<form id="respond"><textarea required maxlength="4000" placeholder="回复客户" aria-label="回复客户">${esc(replyDraft[active])}</textarea><div class="bar">${actionButton("finish", "结束接待")}<button class="primary">发送回复</button></div></form>` : '<p class="pick">其他顾问正在接待</p>'}</div>`;
  const log = $(".history");
  log.scrollTop = log.scrollHeight;
  if ($("#respond")) {
    const id = active,
      input = $("#respond textarea");
    if (focused) input.focus();
    input.oninput = () => (replyDraft[id] = input.value);
    $("#respond").onsubmit = async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      e.submitter.disabled = true;
      try {
        const res = await api("reception/" + id + "/messages", "POST", {
          content: text,
          event_id: crypto.randomUUID(),
        });
        replyDraft[id] = "";
        await load();
        if (res.blocked) toast("回复已被质检拦截，请检查措辞");
      } catch (err) {
        toast(err.message);
      } finally {
        e.submitter.disabled = false;
      }
    };
  }
}
function showAnswers() {
  const filtered = lookupData.faq.filter((x) =>
    [x.question, x.answer, ...x.keywords].join(" ").includes(searchTerm.trim()),
  );
  list.innerHTML =
    filtered
      .map(
        (x) =>
          `<article class="faq-entry"><div><small>${esc(x.category)}　v${x.version}　命中 ${x.hits} 次</small><h3>${esc(x.question)}</h3><p>${esc(x.answer)}</p></div>${badge(x.status ? "启用" : "已停用", x.status ? "" : "muted")}${actionButton("faq:" + x.id, "编辑")}${actionButton("history:" + x.id, "历史")}</article>`,
      )
      .join("") || '<div class="empty">未找到匹配的问题</div>';
}
function editor(action, x = {}) {
  let body = "";
  if (action === "faq")
    body =
      field("分类", "category", x.category) +
      field("标准问题", "question", x.question) +
      `<label>标准答复<textarea name="answer" required maxlength="3800">${esc(x.answer)}</textarea></label><label>相似问法或关键词，用 | 分隔<textarea name="keywords">${esc(x.keywords?.join("|"))}</textarea></label><div class="checks">${check("启用", "status", x.status ?? true)}</div>`;
  if (action === "routing")
    body =
      field("接待员工 ID，多个以逗号分隔", "agents", x.agents.join(",")) +
      field(
        "未接单提醒间隔（秒）",
        "seconds",
        x.seconds,
        "number",
        'min="10" max="3600"',
      ) +
      field(
        "最多催办次数",
        "repeats",
        x.repeats,
        "number",
        'min="0" max="10"',
      ) +
      `<label>超时通知主管 ID（选填）<input name="supervisor" type="number" min="1" value="${esc(x.supervisor)}"></label><div class="checks">${Object.entries(
        channels,
      )
        .map(([k, v]) => check(v, k, x.channels.includes(k)))
        .join("")}</div>`;
  if (action === "test")
    body =
      field("咨询内容", "question", "") +
      '<div id="result" aria-live="polite"></div>';
  modal(
    { test: "检索测试", faq: "审核标准问答", routing: "人工接待设置" }[action],
    `<form id="editDesk">${body}<button class="primary">${action === "test" ? "查看检索结果" : "预览更改"}</button></form>`,
  );
  $("#editDesk").onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    try {
      if (action === "test") {
        const res = await api("knowledge/preview", "POST", f);
        $("#result").innerHTML =
          "<small>" +
          esc(res.citation || "待澄清") +
          "　匹配度 " +
          Math.round(res.score * 100) +
          "%</small><p>" +
          esc(res.answer) +
          "</p>";
        return;
      }
      const path =
        action === "faq" ? "faqs/" + (x.id || 0) : "reception/settings";
      const data =
        action === "faq"
          ? {
              ...f,
              status: !!f.status,
              keywords: f.keywords
                .split("|")
                .map((v) => v.trim())
                .filter(Boolean),
              version: x.version || 0,
            }
          : {
              agents: f.agents.split(/[,，]/).map(Number),
              seconds: +f.seconds,
              repeats: +f.repeats,
              supervisor: +f.supervisor || null,
              channels: Object.keys(channels).filter((k) => f[k]),
            };
      const p = (await api(path, "PUT", data)).preview;
      const preview =
        action === "faq"
          ? [
              p.category,
              p.question,
              p.answer,
              p.keywords.join("、"),
              p.status ? "启用" : "停用",
            ]
          : [
              p.agents.join("、"),
              "间隔 " + p.seconds + " 秒，最多 " + p.repeats + " 次",
              "主管 " + (p.supervisor || "未设置"),
              p.channels.map((k) => channels[k]).join("、"),
            ];
      if (confirm(preview.join("\n") + "\n确认保存？")) {
        await api(path + "?confirm=true", "PUT", data);
        panel.close();
        await load();
        toast("更改已保存");
      }
    } catch (err) {
      toast(err.message);
    }
  };
}
document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-desk]");
  if (!el) return;
  const [action, id] = el.dataset.desk.split(":");
  try {
    if (action === "try") {
      token = "mock_admin";
      history.replaceState(null, "", "#reception");
      return await connect();
    }
    if (action === "thread") {
      active = id;
      await load();
    }
    if (action === "accept" || action === "finish") {
      const path = "reception/" + active + "/" + action;
      const p = await api(path, "POST");
      if (
        confirm(
          (action === "accept" ? "确认接待 " : "确认结束 ") +
            p.preview +
            " 的会话？",
        )
      ) {
        await api(path + "?confirm=true", "POST");
        await load();
      }
    }
    if (action === "routing") editor(action, await api("reception/settings"));
    if (action === "test") editor(action);
    if (action === "faq")
      editor(
        action,
        lookupData.faq.find((x) => x.id === +id),
      );
    if (action === "docs")
      modal(
        "公开资料",
        lookupData.docs
          .map(
            (x) =>
              `<p>${esc(x.title)} · ${esc(x.version)}<br><small>生效 ${x.effective_date}　复核 ${x.review_date}</small></p>`,
          )
          .join(""),
      );
    if (action === "history")
      modal(
        "修订记录",
        (await api("faqs/" + id + "/history"))
          .map(
            (x) =>
              `<p>v${x.version} · ${stamp(x.time)} · #${x.editor}<br>${esc(x.question)}<br>${esc(x.answer)}</p>`,
          )
          .join(""),
      );
  } catch (err) {
    toast(err.message);
  }
});
