"use strict";
const stages = {
  review: "待质检",
  fix: "待整改",
  verify: "待复核",
  none: "未抽检",
  done: "已办结",
};
const roles = { user: "客户", human: "人工客服", assistant: "AI 客服" };
const source = {
  faq: "FAQ",
  rag: "知识库",
  excerpt: "公开资料原文",
  model: "模型",
  human: "人工",
  fallback: "兜底",
};
const actions = {
  mark: "人工标注",
  fix: "指派整改",
  submit: "提交整改",
  finish: "复核通过",
  assigned_review: "质检分配",
  assigned_fix: "整改分配",
  assigned_verify: "复核分配",
};
const labels = {
  all: "全部会话",
  pending: "待处理",
  risk: "风险告警",
  low: "低评分",
  rated: "已评价",
  done: "已办结",
};
let view = "all",
  offset = 0,
  selected = "",
  data,
  current,
  sequence = 0;
function login() {
  root.innerHTML =
    '<div class="welcome">' +
    brand("留学服务") +
    '<h1>会话质检工作台</h1><form><label>工作台会话令牌<input type="password" required autocomplete="off"></label><button class="primary">进入工作台</button></form>' +
    (demo ? '<button id="demo">使用演示管理员体验</button>' : "") +
    '<a href="chat.html">进入客户咨询页</a></div>';
  $("form").onsubmit = (e) => {
    e.preventDefault();
    connect($("input").value.trim());
  };
  if (demo) $("#demo").onclick = () => connect("mock_admin");
}
async function connect(value) {
  token = value;
  try {
    const me = await api("me");
    sessionStorage.whToken = value;
    root.innerHTML =
      "<header>" +
      brand("会话质检") +
      (demo ? '<span class="demo">本地演示</span>' : "") +
      '<nav><a href="../">消息与待办</a><a href="chat.html">咨询页</a>' +
      (me.admin
        ? '<button id="config" class="plain">' +
          icon("settings") +
          "质检规则</button>"
        : "") +
      '<button class="plain" id="exit" title="切换身份">' +
      esc(me.name) +
      ' · 退出</button></nav></header><main><div id="metrics"></div><section class="desk"><aside><div class="row"><h2>会话列表</h2><button class="plain" id="refresh" aria-label="刷新">' +
      icon("refresh") +
      '</button></div><form id="filters"><label class="search">' +
      icon("search") +
      '<input aria-label="搜索会话" placeholder="搜索访客、会话编号或消息"></label><select aria-label="渠道">' +
      options({ "": "所有渠道", ...channel }) +
      '</select><input aria-label="日期" type="date"><button>查询</button></form><div id="items"></div><footer></footer></aside><article></article></section></main>';
    $("#exit").onclick = () => {
      sessionStorage.removeItem("whToken");
      location.replace("./");
    };
    $("#refresh").onclick = () => load();
    $("#filters").onsubmit = (e) => {
      e.preventDefault();
      offset = 0;
      load("");
    };
    if (me.admin) $("#config").onclick = configure;
    await load(location.hash.slice(1));
    if (me.admin && !data.configured) await configure();
    window.onhashchange = () => load(location.hash.slice(1));
  } catch (err) {
    login();
    toast(err.message);
  }
}
function pill(item) {
  return (
    '<span class="pill ' + item.stage + '">' + stages[item.stage] + "</span>"
  );
}
async function load(want = selected) {
  if (!/^[a-f0-9]{32}$/.test(want)) want = "";
  const seq = ++sequence;
  const query = new URLSearchParams({
    view,
    offset,
    q: $(".search input").value,
    channel: $("select").value,
    day: $("[type=date]").value,
  });
  if (!query.get("day")) query.delete("day");
  const res = await api("quality/sessions?" + query);
  if (seq !== sequence) return;
  data = res;
  const stats = data.stats;
  $("#metrics").innerHTML =
    Object.entries(labels)
      .map(
        ([k, v]) =>
          '<button data-view="' +
          k +
          '" class="' +
          (k === view ? "active" : "") +
          '">' +
          v +
          "<b>" +
          stats[k] +
          "</b></button>",
      )
      .join("") +
    '<div title="4 星及以上占已评价会话的比例">满意度 <strong>' +
    (stats.satisfaction === null ? "—" : stats.satisfaction + "%") +
    "</strong><small>均分 " +
    (stats.average ?? "—") +
    "</small></div>";
  $("#metrics").onclick = (e) => {
    const b = e.target.closest("button");
    if (b) {
      view = b.dataset.view;
      offset = 0;
      load("");
    }
  };
  selected = want || data.items[0]?.id || "";
  $("#items").innerHTML =
    data.items
      .map(
        (c, i) =>
          '<button data-id="' +
          c.id +
          '" class="item ' +
          (selected === c.id ? "chosen" : "") +
          '"><span class="avatar tone' +
          (i % 4) +
          '">' +
          esc(c.name[0]) +
          '</span><span class="summary"><span class="row"><strong>' +
          esc(c.name) +
          "</strong><small>" +
          when(c.time) +
          '</small></span><span class="row"><span class="line">' +
          channel[c.channel] +
          " · " +
          (c.stars ? c.stars + " 星" : "未评价") +
          "</span>" +
          pill(c) +
          '</span><span class="flags">' +
          (c.reasons.length
            ? c.reasons.map((r) => "<em>" + esc(r) + "</em>").join("")
            : statusName[c.status]) +
          "</span></span></button>",
      )
      .join("") || '<p class="empty">没有符合条件的会话</p>';
  $("#items").onclick = (e) => {
    const b = e.target.closest("button");
    if (b) choose(b.dataset.id, true);
  };
  $("footer").innerHTML =
    '<button id="prev" ' +
    (!offset ? "disabled" : "") +
    ">上一页</button><small>共 " +
    stats[view] +
    ' 条</small><button id="next" ' +
    (offset + 30 >= stats[view] ? "disabled" : "") +
    ">下一页</button>";
  $("#prev").onclick = () => {
    offset -= 30;
    load("");
  };
  $("#next").onclick = () => {
    offset += 30;
    load("");
  };
  if (selected) await choose(selected, Boolean(want));
  else $("article").innerHTML = '<p class="empty">请选择一条会话</p>';
}
async function choose(id, open) {
  selected = id;
  document
    .querySelectorAll(".item")
    .forEach((b) => b.classList.toggle("chosen", b.dataset.id === id));
  const seq = ++sequence;
  const box = $("article");
  box.innerHTML = '<p class="empty">正在读取会话…</p>';
  let c;
  try {
    c = await api("quality/sessions/" + id);
  } catch (err) {
    if (seq !== sequence) return;
    $(".desk").classList.remove("reading");
    box.textContent = err.message;
    toast(err.message);
    return;
  }
  if (seq !== sequence) return;
  current = c;
  if (open) $(".desk").classList.add("reading");
  const fix = c.stage === "fix",
    reviewer = data.manager || !fix;
  box.innerHTML =
    '<div class="heading"><div class="row"><button id="back" class="plain" aria-label="返回列表">' +
    icon("back") +
    "</button><h2>" +
    esc(c.name) +
    "</h2>" +
    pill(c) +
    '<span class="spacer"></span><button id="advice">' +
    icon("stars") +
    "辅助质检</button></div><small>" +
    channel[c.channel] +
    "　" +
    statusName[c.status] +
    "　" +
    when(c.created) +
    "　" +
    (c.owner ? "负责人 #" + c.owner : "") +
    "</small></div>" +
    '<div class="scroll">' +
    (c.risk
      ? '<div class="warning">' +
        icon("risk") +
        "<b>" +
        (c.risk === "high" ? "高风险" : "敏感词告警") +
        "</b> " +
        esc(
          c.reasons.filter((r) => r !== "高风险" && r !== "敏感词").join(" / "),
        ) +
        "</div>"
      : "") +
    '<div id="suggestion" hidden></div>' +
    c.messages
      .map(
        (m) =>
          '<section class="msg ' +
          m.role +
          '"><div class="by"><b>' +
          roles[m.role] +
          "</b><small>" +
          m.time.slice(11) +
          "　#" +
          m.id +
          "</small>" +
          (reviewer
            ? '<button class="plain" data-mark="' +
              m.id +
              '">' +
              icon("pen") +
              "标注</button>"
            : "") +
          '</div><div class="bubble ' +
          (m.blocked ? "blocked" : "") +
          '">' +
          esc(m.content) +
          "</div>" +
          (m.reason
            ? '<div class="warntext">' +
              (m.blocked ? "已拦截，客户不可见 · " : "") +
              esc(m.reason) +
              "</div>"
            : "") +
          (m.role != "user"
            ? "<small>" +
              [
                source[m.source],
                m.citation,
                m.intent,
                m.latency + " ms",
                m.audit ? "审计 #" + m.audit : "",
              ]
                .filter(Boolean)
                .map(esc)
                .join("　") +
              "</small>"
            : "") +
          "</section>",
      )
      .join("") +
    (c.stars
      ? '<div class="score">客户评价　<b>' +
        "★".repeat(c.stars) +
        "☆".repeat(5 - c.stars) +
        "</b>　" +
        { yes: "已解决", no: "未解决", partial: "部分解决" }[c.resolved] +
        "　" +
        esc(c.feedback) +
        "</div>"
      : "") +
    "<h3>处理记录</h3>" +
    c.marks
      .map(
        (m) =>
          '<div class="mark"><small>' +
          when(m.time) +
          "　#" +
          m.operator +
          "</small> " +
          actions[m.action] +
          " " +
          (m.message_id ? " · 消息 #" + m.message_id : "") +
          " " +
          esc(m.category) +
          "<div>" +
          esc(m.note) +
          "</div></div>",
      )
      .join("") +
    '<small class="sid">会话编号　' +
    c.id +
    "</small></div>" +
    '<div class="actions">' +
    (data.manager ? '<button id="sample">执行抽检</button>' : "") +
    '<span class="spacer"></span>' +
    (fix
      ? data.uid === c.owner
        ? '<button class="primary" data-act="submit">提交整改</button>'
        : "等待整改人处理"
      : (c.messages.length ? '<button data-act="fix">指派整改</button>' : "") +
        (["review", "verify"].includes(c.stage)
          ? '<button class="primary" data-act="finish">' +
            icon("check") +
            "复核通过</button>"
          : "")) +
    "</div>";
  $("#back").onclick = () => $(".desk").classList.remove("reading");
  box.onclick = (e) => {
    let d = e.target.closest("button")?.dataset;
    if (d?.act || d?.mark) review(c, d.act || "mark", d.mark);
  };
  $("#advice").onclick = async (e) => {
    let b = e.currentTarget,
      el = $("#suggestion");
    b.disabled = true;
    try {
      el.hidden = false;
      el.textContent = "正在分析…";
      el.textContent = (
        await api("quality/sessions/" + id + "/advice", {})
      ).advice;
    } catch (err) {
      el.textContent = err.message;
    } finally {
      b.disabled = false;
    }
  };
  if ($("#sample"))
    $("#sample").onclick = () =>
      preview(
        "quality/sample",
        {},
        "立即抽检已结束的未抽样会话，并处理超时会话",
        async (r) => {
          toast("新增 " + r.sampled + " 条质检任务");
          await load();
        },
      );
}
function review(c, action, id) {
  let pick = action === "mark" || action === "fix",
    fix = action === "fix";
  dialog(
    actions[action],
    (pick
      ? '<label>关联消息<select name="message_id">' +
        options(
          Object.fromEntries(
            c.messages.map((m) => [
              m.id,
              "#" + m.id + " " + m.content.slice(0, 30),
            ]),
          ),
          id || c.messages.at(-1)?.id,
        ) +
        '</select></label><label>标注分类<select name="category">' +
        listOptions([
          "知识错误",
          "答非所问",
          "知识库缺失",
          "意图识别错误",
          "多意图遗漏",
          "违规承诺",
          "应转人工未转",
          "表达不当",
          "回答正确",
          "优秀回答",
        ]) +
        "</select></label>"
      : "") +
      (fix
        ? '<label>整改人员工 ID<input required type="number" min="1" name="assignee" placeholder="填写可登录的员工编号"></label>'
        : "") +
      '<label>处理说明<textarea name="note" maxlength="1000" ' +
      (fix || action === "submit" ? "required" : "") +
      "></textarea></label>",
    async (f) => {
      const body = {
        action,
        version: c.version,
        category: f.category || actions[action],
        note: f.note,
        message_id: +f.message_id || null,
        assignee: +f.assignee || null,
      };
      await preview(
        "quality/sessions/" + c.id + "/reviews",
        body,
        [
          c.name,
          actions[action],
          f.message_id ? "消息 #" + f.message_id : "",
          f.category,
          f.assignee ? "指派给 #" + f.assignee : "",
          f.note,
        ]
          .filter(Boolean)
          .join("\n"),
        async () => {
          toast("已提交");
          await load(data.manager || action === "mark" ? c.id : "");
        },
      );
      if (!data.manager && action !== "mark")
        $(".desk").classList.remove("reading");
    },
    "预览并提交",
  );
}
const fields = {
  reviewer: "质检负责人 ID",
  deadline_hours: "处理期限（小时）",
  idle_minutes: "会话超时（分钟）",
  low: "低评分上限（星）",
  sample: "普通抽检 %",
  human_sample: "人工会话抽检 %",
  fallback_sample: "兜底会话抽检 %",
  days: "普通保留天数",
  marked_days: "标注保留天数",
  high_days: "高风险保留天数",
};
function word(w) {
  return (
    '<div class="word"><input aria-label="规则开关" type="checkbox" ' +
    (w.enabled ? "checked" : "") +
    '><input aria-label="敏感词" required maxlength="48" placeholder="敏感词" value="' +
    esc(w.text) +
    '"><select aria-label="发送方">' +
    options({ reply: "客服", user: "客户" }, w.side) +
    '</select><select aria-label="等级">' +
    options({ high: "高风险", medium: "提醒" }, w.level) +
    '</select><button type="button" aria-label="删除敏感词" class="plain" onclick="this.parentElement.remove()">✕</button></div>'
  );
}
async function configure() {
  const cfg = await api("quality/settings");
  dialog(
    "质检规则",
    '<div class="grid"><label>每日检查时间<input type="time" required name="at" value="' +
      cfg.at +
      '"></label><label>每日抽检<select name="enabled">' +
      options({ true: "启用", false: "暂停" }, String(cfg.enabled)) +
      "</select></label>" +
      Object.entries(fields)
        .map(
          ([k, v]) =>
            "<label>" +
            v +
            '<input type="number" required name="' +
            k +
            '" value="' +
            cfg[k] +
            '"></label>',
        )
        .join("") +
      "</div><p>到期会话及其关联记录将在每日检查时删除。暂停抽检不会停止清理。</p><h3>通知渠道</h3>" +
      Object.entries({
        system: "站内",
        wecom: "企业微信",
        wechat: "微信",
        email: "邮件",
        sms: "短信",
      })
        .map(
          ([k, v]) =>
            '<label class="inline"><input type="checkbox" name="channels" value="' +
            k +
            '" ' +
            (cfg.channels.includes(k) ? "checked" : "") +
            ">" +
            v +
            "</label>",
        )
        .join("") +
      '<h3>敏感词</h3><p>高风险客服回复将被拦截。内置违规承诺与联系方式检测始终启用。</p><div id="words">' +
      cfg.words.map(word).join("") +
      '</div><button type="button" id="add">添加敏感词</button>',
    async (f, form) => {
      const body = {
        enabled: f.enabled === "true",
        at: f.at,
        channels: new FormData(form).getAll("channels"),
        words: [...form.querySelectorAll(".word")].map(({ children: a }) => ({
          enabled: a[0].checked,
          text: a[1].value,
          side: a[2].value,
          level: a[3].value,
        })),
      };
      for (let k in fields) body[k] = Number(f[k]);
      await preview(
        "quality/settings",
        body,
        [
          "每日 " + body.at + " 检查并清理到期数据",
          "自动抽检 " + (body.enabled ? "开启" : "暂停"),
          ...Object.keys(fields).map((k) => fields[k] + " " + body[k]),
          "通知 " + body.channels.join("、"),
          "敏感词 " +
            body.words
              .map((w) => w.text + (w.enabled ? "" : "（停用）"))
              .join("、"),
        ].join("\n"),
        async () => {
          toast("设置已保存");
          await load();
        },
        "PUT",
      );
    },
    "预览并保存",
  );
  $("#add").onclick = () =>
    $("#words").insertAdjacentHTML(
      "beforeend",
      word({ enabled: true, text: "", side: "reply", level: "medium" }),
    );
}
async function init() {
  demo = (await api("quality/context")).demo;
  if (token) await connect(token);
  else login();
}
init();
