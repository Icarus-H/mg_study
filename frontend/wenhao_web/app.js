"use strict";
const $ = (s) => document.querySelector(s);
const panel = $("#panel"),
  list = $("#list"),
  tools = $("#tools");
const paths = {
  todos: "M9 6H4v15h16V6h-5M9 3h6v5H9zM8 14l3 3 6-6",
  messages: "M3 5h18v14H3zM3 6l9 7 9-7",
  rules: "M3 7h5m4 0h9M3 17h10m4 0h4M8 4h4v6H8zM13 14h4v6h-4z",
  deliveries: "M3 12a9 9 0 1 0 3-7L3 8V3m0 5h5m4-1v6l4 2",
  templates: "M6 3h9l4 4v14H6zM9 11h7m-7 4h5",
  refresh: "M20 9a8 8 0 1 0 0 7M20 3v6h-6",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 6v6l4 2",
  check: "M4 12l5 5L20 6",
  complaint_follow: "M3 4h18v13H9l-5 4zM8 9h8m-8 4h5",
};
const icon = (k) =>
  ' <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="' +
  (paths[k] || paths.todos) +
  '"/></svg>';
const titles = {
  todos: "我的待办",
  messages: "站内消息",
  rules: "提醒策略",
  templates: "通知模板",
  deliveries: "发送记录",
  reception: "咨询接待",
  knowledge: "问答与资料",
  quality: "会话质检",
};
const channels = {
  system: "站内",
  wecom: "企业微信",
  wechat: "微信",
  email: "邮件",
  sms: "短信",
};
const statuses = {
  pending: "待处理",
  done: "已办结",
  cancelled: "已取消",
  in_progress: "处理中",
  remind: "提醒入队",
  sent: "发送成功",
  failed: "发送失败",
};
const esc = (x) =>
  String(x ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
const stamp = (x) => (x ? x.slice(0, 16).replace("T", " ") : "未设置");
const btn = (act, label, cls = "") =>
  `<button class="${cls}" data-action="${act}">${label}</button>`;
const badge = (s, c = "") => `<span class="badge ${c}">${esc(s)}</span>`;
let me,
  settings,
  records = [],
  page = "todos",
  filter = "open",
  offset = 0,
  rev = 0,
  token = sessionStorage.whToken || "",
  timer;
function toast(message) {
  const el = $("#toast");
  el.textContent = message;
  if (panel.open) panel.append(el);
  else document.body.append(el);
  el.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (el.hidden = true), 3200);
}
async function api(path, method = "GET", data) {
  const r = await fetch("/api/wenhao/" + path, {
    method,
    headers: { "X-Session-Token": token, "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const j = await r.json();
  if (!r.ok || j.code) throw Error(j.message || "请求失败");
  return j.data;
}
function modal(title, body) {
  document.body.append($("#toast"));
  panel.innerHTML = `<div class="bar"><h2>${esc(title)}</h2>${btn("close", "关闭")}</div>${body}`;
  if (!panel.open) panel.showModal();
}
function login() {
  modal(
    "连接工作台",
    `<form id="login"><label>工作台会话令牌<input type="password" name="token" autocomplete="off" required></label><button class="primary">进入工作台</button></form>`,
  );
}
function row(k, title, desc, left, right, action) {
  return `<article class="row"><div class="mark ${k}">${icon(k)}</div><div><h3>${esc(title)}</h3><div class="sub">${esc(desc)}</div></div><div class="sub">${left}</div><div>${right}</div>${action}</article>`;
}
function schedule(x) {
  if (x.mode === "daily") return (x.weekdays_only ? "工作日 " : "每天 ") + x.at;
  const first =
    x.mode === "deadline"
      ? "截止" +
        (x.before_minutes >= 0 ? "前" : "后") +
        Math.abs(x.before_minutes) +
        " 分钟"
      : "创建 " + x.first_minutes + " 分钟后";
  return first + "，每 " + x.interval_minutes + " 分钟";
}
function render(x, i) {
  const detail = btn("detail:" + i, "查看");
  if (page === "todos")
    return row(
      x.todo_type,
      x.title,
      me.labels[x.todo_type] + " · " + statuses[x.status],
      x.due_time ? "截止 " + stamp(x.due_time) : "无截止时间",
      x.overdue
        ? badge("已超期", "late")
        : badge(
            x.last_reminder && !["done", "cancelled"].includes(x.status)
              ? "已提醒"
              : statuses[x.status],
            "muted",
          ),
      detail,
    );
  if (page === "messages")
    return row(
      "messages",
      x.title,
      x.content.slice(0, 64),
      stamp(x.sent),
      x.read_time ? badge("已读", "muted") : badge("未读"),
      detail,
    );
  if (page === "rules")
    return row(
      "clock",
      me.labels[x.todo_type],
      schedule(x),
      x.channels.map((c) => channels[c]).join("、"),
      x.enabled ? badge("启用中") : badge("已停用", "muted"),
      btn("edit:" + i, "编辑"),
    );
  if (page === "templates")
    return row(
      "templates",
      x.title,
      x.content.slice(0, 64),
      esc(x.code),
      "",
      btn("edit:" + i, "编辑"),
    );
  return row(
    "deliveries",
    x.title,
    stamp(x.created) + " · 用户 " + x.user_id,
    channels[x.channel] + " · 重试 " + x.retries + " 次",
    badge(
      x.mock
        ? "模拟发送"
        : x.status === "pending"
          ? "等待发送"
          : statuses[x.status],
      x.status === "failed" ? "late" : "",
    ),
    detail,
  );
}
async function load() {
  if (!me) return;
  const version = ++rev;
  const pages = menu();
  page = pages.includes(location.hash.slice(1))
    ? location.hash.slice(1)
    : "todos";
  const custom = ["knowledge", "reception"].includes(page);
  const prefs = ["rules", "templates"].includes(page);
  const [counts, data] = await Promise.all([
    api("todos/summary"),
    api(
      custom
        ? page
        : prefs
          ? "settings"
          : page +
            "?offset=" +
            offset +
            (page === "todos"
              ? "&closed=" +
                (filter === "closed") +
                "&overdue=" +
                (filter === "late")
              : ""),
    ),
  ]);
  if (version !== rev) return;
  if (prefs) settings = data;
  records = prefs ? settings[page] : data;
  $("h1").textContent = titles[page];
  $("nav").innerHTML = pages
    .map(
      (p) =>
        (p === "rules" ? "<small>运营管理</small>" : "") +
        btn(
          "nav:" + p,
          icon(p) +
            titles[p] +
            (p === "messages" && counts.unread
              ? "<span>" + counts.unread + "</span>"
              : ""),
          page === p ? "current" : "",
        ),
    )
    .join("");
  list.className = custom ? page : "";
  if (custom) {
    $("footer").replaceChildren();
    await displayDesk(page, data, version);
    return;
  }
  tools.innerHTML = {
    todos:
      '<div class="tabs">' +
      [
        ["open", "待处理 " + counts.open],
        ["late", "已超期 " + counts.overdue],
        ["closed", "已结束"],
      ]
        .map(([k, v]) => btn("filter:" + k, v, filter === k ? "active" : ""))
        .join("") +
      "</div>",
    messages: "<span>未读 " + counts.unread + " 条</span>",
    rules:
      btn("scan", "预览本次推送") +
      btn("policy", "全局免打扰与限频") +
      btn("edit:new", "＋ 新建策略", "primary"),
    templates: btn("edit:new", "＋ 新建模板", "primary"),
    deliveries: "<span>最近的渠道投递记录</span>",
  }[page];
  list.innerHTML =
    records.map(render).join("") ||
    '<div class="empty">' + icon("check") + "当前没有匹配的记录</div>";
  $("footer").innerHTML =
    (offset ? btn("prev", "上一页") : "") +
    "<span>北京时间 · " +
    (me.mock ? "模拟环境 · 外部渠道不会真实发送" : "每分钟更新") +
    "</span>" +
    (!prefs && records.length === 100 ? btn("next", "下一页") : "");
}
async function connect() {
  const user = await api("me");
  me = user;
  sessionStorage.whToken = token;
  offset = 0;
  filter = "open";
  records = [];
  settings = null;
  for (const area of [list, tools, $("nav"), $("footer")])
    area.replaceChildren();
  $("#account").textContent = user.name + " · 切换";
  if (!location.hash && menu().includes("reception"))
    history.replaceState(null, "", "#reception");
  panel.close();
  document.body.append($("#toast"));
  panel.replaceChildren();
  await load();
  subscribe();
}
async function detail(x) {
  let html = "",
    link = x.target_url;
  if (page === "todos") {
    const history = await api("todos/" + x.id + "/history");
    html =
      `<p>${esc(x.description) || me.labels[x.todo_type]}</p><p>截止时间　${stamp(x.due_time)}</p><h3>处理记录</h3>` +
      history
        .map(
          (h) => `<p class="sub">${stamp(h.time)}　${statuses[h.action]}</p>`,
        )
        .join("");
    if (
      me.demo &&
      x.demo_task &&
      me.admin &&
      ["pending", "in_progress"].includes(x.status)
    )
      html += btn("finish:" + x.id, "模拟业务办结", "primary");
  } else if (page === "messages") {
    await api("messages/" + x.id + "/read", "POST");
    html = "<p>" + esc(x.content) + "</p>";
    await load();
  } else {
    html = `<p>记录编号　${x.id}
发送渠道　${channels[x.channel]}
最近尝试　${stamp(x.last_attempt)}
下次重试　${stamp(x.next_retry)}
${esc(x.error)}</p>`;
    if (x.status === "failed" && !x.error?.startsWith("已停止"))
      html += btn("retry:" + x.id, "重新发送");
  }
  if (
    link &&
    link != "/api/wenhao/web/" &&
    new URL(link, location.href).origin === location.origin
  )
    html += `<a class="primary" href="${esc(link)}">${link.endsWith("#todos") ? "查看待办" : "进入业务页面"}</a>`;
  modal(x.title, html);
}
const field = (title, name, value, type = "text", attr = "") =>
  `<label>${title}<input required name="${name}" type="${type}" value="${esc(value)}" ${attr}></label>`;
const check = (title, k, v) =>
  `<label><input name="${k}" type="checkbox" ${v ? "checked" : ""}>${title}</label>`;
const select = (title, k, val, opts) =>
  `<label>${title}<select name="${k}">${Object.entries(opts)
    .map(
      ([id, l]) =>
        `<option value="${id}" ${id === val ? "selected" : ""}>${l}</option>`,
    )
    .join("")}</select></label>`;
function edit(path, x = {}) {
  let body = "";
  if (path === "templates") {
    body =
      field(
        "模板编号",
        "code",
        x.code,
        "text",
        x.code ? "readonly" : 'pattern="[a-zA-Z][a-zA-Z0-9_-]{0,63}"',
      ) +
      field("通知标题", "title", x.title) +
      `<label>正文，可使用 {count} 等变量<textarea required name="content">${esc(x.content)}</textarea></label>`;
  } else {
    if (path === "rules") {
      const options = x.todo_type
        ? { [x.todo_type]: me.labels[x.todo_type] }
        : Object.fromEntries(
            Object.entries(me.labels)
              .filter(([key]) => key !== "reception")
              .filter(([k]) => !records.some((r) => r.todo_type === k)),
          );
      if (!Object.keys(options).length)
        return toast("每类事项已有一条策略，请直接编辑");
      body =
        select("待办类型", "todo_type", x.todo_type, options) +
        select("提醒方式", "mode", x.mode, {
          interval: "间隔提醒",
          daily: "固定时间",
          deadline: "按截止时间",
        }) +
        '<div id="daily">' +
        field("推送时间", "at", x.at || "09:00", "time") +
        '</div><div id="interval">' +
        field(
          "首次提醒（创建后分钟数）",
          "first_minutes",
          x.first_minutes ?? 30,
          "number",
          'min="0"',
        ) +
        '</div><div id="deadline">' +
        field(
          "截止前分钟数（负数表示超期后）",
          "before_minutes",
          x.before_minutes ?? 60,
          "number",
        ) +
        '</div><div class="pair"><div id="gap">' +
        field(
          "间隔分钟",
          "interval_minutes",
          x.interval_minutes ?? 120,
          "number",
          'min="1"',
        ) +
        "</div>" +
        field(
          "每日上限",
          "daily_limit",
          x.daily_limit ?? 3,
          "number",
          'min="1" max="50"',
        ) +
        "</div>" +
        '<div class="checks">' +
        check("启用", "enabled", x.enabled ?? true) +
        check("仅周一至周五", "weekdays_only", x.weekdays_only) +
        check(
          "含处理中",
          "include_in_progress",
          x.include_in_progress ?? true,
        ) +
        '</div><div class="checks">' +
        Object.entries(channels)
          .map(([k, v]) => check(v, k, (x.channels || ["system"]).includes(k)))
          .join("") +
        "</div>";
    } else
      body = field(
        "单用户每个渠道每小时上限",
        "hourly_limit",
        x.hourly_limit,
        "number",
        'min="1" max="500"',
      );
    body +=
      '<div class="pair">' +
      field("免打扰开始", "quiet_start", x.quiet_start || "22:00", "time") +
      field("免打扰结束", "quiet_end", x.quiet_end || "08:00", "time") +
      "</div><small>两端时间相同表示不限制。全局限制同时生效。</small>";
  }
  modal(
    titles[path] || "全局发送策略",
    `<form id="config" data-path="${path}">${body}<button class="primary">预览更改</button></form>`,
  );
  const mode = $("[name=mode]");
  if (mode) {
    mode.onchange = () => {
      for (const k of ["daily", "interval", "deadline"])
        $("#" + k).hidden = mode.value !== k;
      $("#gap").hidden = mode.value === "daily";
    };
    mode.onchange();
  }
}
async function save(form) {
  const path = form.dataset.path,
    data = {};
  for (const el of form.elements) {
    if (!el.name || el.name in channels) continue;
    data[el.name] =
      el.type === "checkbox"
        ? el.checked
        : el.type === "number"
          ? el.valueAsNumber
          : el.value;
  }
  if (path === "rules") {
    data.channels = Object.keys(channels).filter(
      (k) => form.elements[k].checked,
    );
    if (!data.channels.length) return toast("请至少选择一个发送渠道");
  }
  const x = (await api(path, "PUT", data)).preview;
  const text =
    path === "templates"
      ? [x.code, x.title, x.content]
      : [
          path === "rules"
            ? [
                me.labels[x.todo_type],
                x.enabled ? "启用" : "停用",
                schedule(x),
                "每日最多 " + x.daily_limit + " 次",
                x.channels.map((k) => channels[k]).join("、"),
                x.weekdays_only ? "仅工作日" : "每天",
                x.include_in_progress ? "含处理中" : "仅待处理",
              ].join(" · ")
            : "每小时最多 " + x.hourly_limit + " 条",
          "免打扰 " + x.quiet_start + " 至 " + x.quiet_end,
        ];
  if (confirm(text.join("\n") + "\n\n确认保存？")) {
    await api(path + "?confirm=true", "PUT", data);
    panel.close();
    await load();
    toast("配置已更新");
  }
}
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const old = token;
  try {
    if (e.target.id === "login") {
      token = e.target.elements.token.value.trim();
      await connect();
    } else await save(e.target);
  } catch (err) {
    token = old;
    toast(err.message);
  }
});
document.addEventListener("click", async (e) => {
  const el = e.target.closest("button,a");
  if (!el) return;
  const [action, v] = (el.dataset.action || el.id).split(":");
  try {
    if (el.tagName === "A" || action === "close") panel.close();
    if (action === "account") login();
    if (action === "refresh") await load();
    if (action === "nav") {
      if (v === "quality") {
        location.href = "quality_codex/";
        return;
      }
      offset = 0;
      filter = "open";
      history.pushState(null, "", "#" + v);
      await load();
    }
    if (action === "filter") {
      offset = 0;
      filter = v;
      await load();
    }
    if (action === "next" || action === "prev") {
      offset += action === "next" ? 100 : -100;
      await load();
    }
    if (action === "detail") await detail(records[v]);
    if (action === "edit") edit(page, records[v]);
    if (action === "policy") edit("policy", settings.policy);
    if (action === "scan") {
      const result = await api("rules/run", "POST", { dry_run: true });
      if (!result.task_count) return toast("当前没有符合推送条件的待办");
      if (
        confirm(
          "当前有 " +
            result.task_count +
            " 条到期待办，将按负责人和类型合并为 " +
            result.batch_count +
            " 批。确认加入发送队列？",
        )
      ) {
        const sent = await api("rules/run", "POST", { dry_run: false });
        toast(sent.batch_count + " 批通知已入队，调度器将自动投递");
      }
    }
    if (action === "finish") {
      const path = "demo/" + v + "/finish";
      const result = await api(path, "POST");
      if (confirm("模拟办结「" + result.preview + "」并停止提醒？")) {
        await api(path + "?confirm=true", "POST");
        panel.close();
        await load();
        toast("已办结，停止提醒");
      }
    }
    if (action === "retry") {
      const path = "deliveries/" + v + "/retry";
      const result = await api(path, "POST");
      if (confirm("确认补发「" + result.preview + "」？")) {
        await api(path + "?confirm=true", "POST");
        panel.close();
        await load();
      }
    }
  } catch (err) {
    toast(err.message);
  }
});
$("#refresh").innerHTML = icon("refresh") + "刷新";
$("#date").textContent = new Date().toLocaleDateString("zh-CN", {
  timeZone: "Asia/Shanghai",
  month: "long",
  day: "numeric",
  weekday: "long",
});
window.onhashchange = () => {
  panel.close();
  offset = 0;
  filter = "open";
  load().catch((e) => toast(e.message));
};
setInterval(() => {
  if (!panel.open && !document.hidden) load().catch((e) => toast(e.message));
}, 60000);
window.addEventListener("DOMContentLoaded", () => {
  if (token) connect().catch(login);
  else welcome();
});
