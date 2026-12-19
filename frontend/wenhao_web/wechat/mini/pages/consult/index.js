// The host supplies the HTTPS gateway and the current verified session. No service keys.
function api(path, body) {
  const { gateway, sessionToken } = getApp().globalData;
  if (!sessionToken || !/^https:\/\//.test(gateway))
    return Promise.reject(Error("请先登录微信助手并连接工作台"));
  return new Promise((resolve, reject) =>
    wx.request({
      url: gateway.replace(/\/$/, "") + "/api/wenhao/chat-sessions" + path,
      method: body ? "POST" : "GET",
      data: body,
      header: { "X-Session-Token": sessionToken },
      success: (r) =>
        r.data?.code === 0
          ? resolve(r.data.data)
          : reject(Error(r.data?.message || "请求失败")),
      fail: () => reject(Error("连接失败，请检查网络")),
    }),
  );
}
function confirm(content) {
  return new Promise((resolve) =>
    wx.showModal({
      title: "请确认",
      content,
      success: (r) => resolve(r.confirm),
      fail: () => resolve(false),
    }),
  );
}
Page({
  data: {
    sessions: [],
    items: [],
    sid: "",
    active: false,
    text: "",
    busy: false,
    stars: 5,
    feedback: "",
    resolved: "yes",
    error: "",
  },
  onShow() {
    this.reset();
    this.timer = setInterval(() => {
      if (this.data.active && !this.data.busy)
        this.read().catch((e) => this.setData({ error: e.message }));
    }, 4000);
  },
  onHide() {
    clearInterval(this.timer);
  },
  onUnload() {
    clearInterval(this.timer);
  },
  async run(action) {
    if (this.data.busy) return;
    this.setData({ busy: true, error: "" });
    try {
      await action();
    } catch (e) {
      this.setData({ error: e.message });
    } finally {
      this.setData({ busy: false });
    }
  },
  reset() {
    this.setData({
      sid: "",
      sessions: [],
      items: [],
      active: false,
      text: "",
      feedback: "",
    });
    this.run(() => this.history());
  },
  async history(id) {
    const sessions = (await api("")).map((x) => ({
      ...x,
      label: x.time.slice(0, 16).replace("T", " ") + " · " + x.name,
    }));
    this.setData({ sessions, sid: id || sessions[0]?.id || "" });
    if (this.data.sid) await this.read();
  },
  async read() {
    const id = this.data.sid,
      key = (this.seq = (this.seq || 0) + 1);
    const c = await api("/" + id);
    if (key !== this.seq || id !== this.data.sid) return;
    this.setData({
      active: c.status === "active",
      rated: c.stars || 0,
      items: c.messages,
      anchor: "m" + (c.messages[c.messages.length - 1]?.id || 0),
    });
  },
  create() {
    this.run(async () => {
      if (await confirm("咨询内容将用于客服与服务质检。请勿填写敏感资料。")) {
        const session = await api("", { channel: "mini" });
        this.setData({ text: "", feedback: "" });
        await this.history(session.id);
      }
    });
  },
  switchSession(e) {
    this.run(async () => {
      this.setData({
        sid: this.data.sessions[e.detail.value].id,
        text: "",
        feedback: "",
      });
      await this.read();
    });
  },
  input(e) {
    this.setData({ [e.currentTarget.dataset.key]: e.detail.value });
  },
  send(e) {
    this.run(async () => {
      let content = this.data.text.trim();
      if (e.currentTarget.dataset.transfer) {
        if (!(await confirm("将本次会话转给人工客服？"))) return;
        content += "；请转人工";
      }
      if (!content) return;
      const value = this.data.sid + content;
      if (this.pending !== value) {
        this.event =
          "mini_" + Date.now() + "_" + Math.floor(Math.random() * 1000000);
        this.pending = value;
      }
      await api("/" + this.data.sid + "/messages", {
        event_id: this.event,
        content,
      });
      this.pending = "";
      this.setData({ text: "" });
      await this.read();
    });
  },
  close() {
    this.run(async () => {
      const path = "/" + this.data.sid + "/close",
        res = await api(path, {});
      if (await confirm(res.preview)) {
        await api(path + "?confirm=true", {});
        await this.read();
      }
    });
  },
  rating() {
    this.run(async () => {
      const path = "/" + this.data.sid + "/ratings",
        body = {
          stars: this.data.stars,
          resolved: this.data.resolved,
          feedback: this.data.feedback,
        };
      const res = await api(path, body);
      if (
        await confirm(
          "提交 " + res.preview.stars + " 星评价？" + res.preview.feedback,
        )
      ) {
        await api(path + "?confirm=true", body);
        await this.read();
      }
    });
  },
});
