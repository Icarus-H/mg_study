"use strict";
const $ = (s) => document.querySelector(s),
  root = $("#root"),
  modal = $("#dialog");
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const icons = {
  logo: "M3 4h18v13h-9l-6 4v-4H3z M8 10l3 3 5-6",
  refresh: "M21 11a9 9 0 1 0-2 7M21 4v7h-7",
  risk: "M12 3l10 17H2zM12 9v4m0 3v1",
  settings: "M3 7h10m4 0h4M3 17h4m4 0h10M13 4h4v6h-4zM7 14h4v6H7z",
  check: "M4 12l5 5L20 6",
  pen: "M4 20l4-1L21 6l-3-3L5 16zM15 6l3 3",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0M15 15l6 6",
  back: "M20 12H4m7-7-7 7 7 7",
  stars: "M11 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2zM19 15v6m-3-3h6",
};
const icon = (k) =>
  '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="' +
  icons[k] +
  '"/></svg>';
const brand = (name) =>
  '<strong class="brand"><b>' + icon("logo") + "</b>" + name + "</strong>";
const channel = {
  pc: "PC 官网",
  h5: "手机网页",
  wechat: "微信",
  mini: "小程序",
};
const statusName = { closed: "已结束", timeout: "已超时", active: "咨询中" };
const when = (t) => t.slice(5, 16).replace("T", " ");
const options = (values, selected) =>
  Object.entries(values)
    .map(
      ([v, name]) =>
        '<option value="' +
        esc(v) +
        '" ' +
        (v == selected ? "selected" : "") +
        ">" +
        esc(name) +
        "</option>",
    )
    .join("");
const listOptions = (a, s) =>
  options(Object.fromEntries(a.map((x) => [x, x])), s);
let token = sessionStorage.whToken || "",
  guest = "",
  demo = false,
  timer;
function toast(t) {
  let el = $("output");
  if (modal.open) {
    let error = modal.querySelector("[role=alert]");
    if (!error) {
      error = document.createElement("p");
      error.setAttribute("role", "alert");
      error.className = "warntext";
      modal.append(error);
    }
    error.textContent = t;
    error.scrollIntoView({ block: "nearest" });
    return;
  }
  el.textContent = t;
  el.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (el.hidden = true), 4200);
}
async function api(path, body, method) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers["X-Session-Token"] = token;
  else if (guest) headers["X-Visitor-Token"] = guest;
  const r = await fetch("/api/wenhao/" + path, {
    headers,
    method: method || (body ? "POST" : "GET"),
    body: body && JSON.stringify(body),
    cache: "no-store",
  });
  const result = await r.json();
  if (!r.ok || result.code) throw Error(result.message || "请求失败");
  return result.data;
}
function dialog(title, html, submit, label = "确认") {
  modal.innerHTML =
    '<form><div class="row"><h2>' +
    esc(title) +
    '</h2><button type="button" class="plain" aria-label="关闭" id="cancel">✕</button></div>' +
    html +
    (submit
      ? '<div class="actions"><button class="primary">' +
        esc(label) +
        "</button></div>"
      : "") +
    "</form>";
  $("#cancel").onclick = () => modal.close();
  modal.querySelector("form").onsubmit = async (e) => {
    e.preventDefault();
    if (!submit) return;
    const b = e.submitter;
    if (b) b.disabled = true;
    try {
      await submit(Object.fromEntries(new FormData(e.target)), e.target);
    } finally {
      if (b) b.disabled = false;
    }
  };
  modal.showModal();
}
async function preview(path, body, description, done, method = "POST") {
  const res = await api(path, body, method);
  if (!res.preview) throw Error("未能生成预览");
  if (!confirm(description + "\n\n确认提交？")) return;
  const value = await api(path + "?confirm=true", body, method);
  modal.close();
  await done(value);
}
window.addEventListener("unhandledrejection", (e) => {
  toast(e.reason.message || "操作失败");
  e.preventDefault();
});
