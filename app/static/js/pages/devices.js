/* 设备页:列出在线的屏幕,连接 / 断开 */
import { api } from "../api.js";
import { STATE_SEVERITY, STATE_TEXT, subscribe } from "../events.js";
import { $, el, esc, icon, reportError, toast } from "../winui.js";

let devices = [];
let snapshot = null;
const BUSY = new Set(["connecting", "restarting", "recovering"]);

async function refresh() {
  const data = await api.get("/api/devices");
  devices = data.items;
  render();
}

function render() {
  const grid = $("#device-grid");
  grid.innerHTML = "";
  $("#devices-empty").hidden = devices.length > 0;
  for (const d of devices) grid.append(card(d));
}

function card(d) {
  const snap = d.active ? snapshot : null;
  const info = snap && snap.info;
  const state = snap ? snap.state : "disconnected";
  const busy = BUSY.has(state);
  const connected = state === "connected";
  const node = el("section", { class: `card device-card${d.active ? " is-active" : ""}`, "data-port": d.port });
  node.innerHTML = `
    <div class="device-card-top">
      <div class="device-icon">${icon("E7F8")}</div>
      <div class="grow" style="min-width:0">
        <div class="device-name">${esc(info ? info.model : "LOVINGCOOL 屏幕")}</div>
        <div class="device-meta">${esc(d.port)} · VID_${esc(d.vid)}&amp;PID_${esc(d.pid)}${snap && snap.detail ? ` · ${esc(snap.detail)}` : ""}</div>
      </div>
      ${busy ? '<div class="progressring small" role="status"></div>' : ""}
      <span class="badge ${STATE_SEVERITY[state] || "neutral"}">${STATE_TEXT[state] || state}</span>
    </div>
    ${info ? infoHtml(info) : ""}
    <div class="device-actions"></div>`;
  const actions = node.querySelector(".device-actions");
  if (!d.active) {
    const b = el("button", { class: "button accent", type: "button", html: `${icon("E703")} 连接` });
    b.addEventListener("click", () => connect(d.port));
    actions.append(b);
  } else if (connected) {
    const go = el("a", { class: "button accent", href: "/control", html: `${icon("E72A")} 转到控制页` });
    actions.append(go);
    actions.append(el("span", { class: "spacer" }));
    const dis = el("button", { class: "button", type: "button", html: `${icon("E8CD")} 断开` });
    dis.addEventListener("click", disconnect);
    actions.append(dis);
  } else if (state === "error") {
    const retry = el("button", { class: "button", type: "button", html: `${icon("E72C")} 重试` });
    retry.addEventListener("click", () => connect(d.port));
    const clear = el("button", { class: "button subtle", type: "button", text: "清除" });
    clear.addEventListener("click", disconnect);
    actions.append(retry, clear);
  }
  return node;
}

function infoHtml(info) {
  const rows = [
    ["型号", info.model],
    ["固件", info.version],
    ["分辨率", info.width && info.height ? `${info.width} × ${info.height}` : null],
    ["UID", info.uid],
    ["背光", info.brightness],
    ["显示", info.diplay_on ? "开" : "关"],
    ["内部存储", info.i_blocks ? `${info.i_block_free ?? "--"} / ${info.i_blocks} 块可用` : null],
  ].filter(([, v]) => v !== undefined && v !== null && v !== "");
  return `<dl class="device-info">${rows.map(([k, v]) => `<div class="kv"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>`;
}

async function connect(port) {
  $("#official-app-hint").hidden = true;
  try {
    await api.post(`/api/devices/${encodeURIComponent(port)}/connect`);
    toast({ severity: "success", message: `已连接 ${port}` });
  } catch (e) {
    reportError(e, "连接失败");
    if (/占用|拒绝/.test(e.message)) $("#official-app-hint").hidden = false;
  }
}

async function disconnect() {
  try {
    await api.post("/api/devices/disconnect");
  } catch (e) {
    reportError(e, "断开失败");
  }
}

function boot() {
  $("#btn-refresh").addEventListener("click", () => refresh().catch((e) => reportError(e, "刷新失败")));
  $("#btn-refresh-empty").addEventListener("click", () => refresh().catch((e) => reportError(e, "刷新失败")));
  subscribe({
    devices(data) {
      devices = data.items;
      render();
    },
    device(data) {
      snapshot = data;
      render();
    },
    log(entry) {
      if (!entry) return;
      const severity = { info: "informational", warning: "caution", error: "critical" }[entry.level] || "informational";
      toast({ severity, message: entry.message });
    },
  });
  refresh().catch((e) => reportError(e, "读取设备列表失败"));
}

boot();
