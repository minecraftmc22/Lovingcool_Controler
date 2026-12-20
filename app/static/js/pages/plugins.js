/* 插件页:已安装插件管理 + 在线插件市场 */
import { api } from "../api.js";
import { $, confirmDialog, el, esc, icon, reportError, toast } from "../winui.js";

let plugins = [];
let scenes = [];
let dirs = {};
let indexUrl = "";
let marketUrl = "";

function showError(message) {
  const bar = $("#plugins-error");
  $("#plugins-error-msg").textContent = message;
  bar.hidden = !message;
}

/* ------------------------------------------------------------------ 已安装插件 */
function renderPlugins() {
  const list = $("#plugin-list");
  list.innerHTML = "";
  $("#plugins-empty").hidden = plugins.length > 0;
  for (const p of plugins) list.append(pluginCard(p));
  const d = dirs || {};
  $("#plugin-dirs").textContent = `用户插件目录:${d.user || "--"}　·　内置插件目录:${d.builtin || "--"}`;
}

function pluginCard(p) {
  const node = el("section", { class: "card plugin-card", "data-id": p.id });
  const chips = [];
  for (const s of p.sensors || []) chips.push(`<span class="chip">${icon("E9D9")}${esc(s.label)}</span>`);
  for (const sc of p.scenes || []) chips.push(`<span class="chip">${icon("E91B")}${esc(sc.name)} · ${Math.round(sc.fps)} fps</span>`);
  chips.push(`<span class="chip mono">${esc(p.id)}</span>`);
  const statusBadge = p.error
    ? '<span class="badge critical">加载失败</span>'
    : !p.enabled
      ? '<span class="badge neutral">已禁用</span>'
      : p.loaded
        ? '<span class="badge success">已加载</span>'
        : '<span class="badge caution">未加载</span>';
  node.innerHTML = `
    <div class="plugin-card-head">
      <div class="device-icon">${icon("E8F1")}</div>
      <div class="grow" style="min-width:0">
        <div class="plugin-title">
          <span class="plugin-name">${esc(p.name)}</span>
          <span class="badge neutral">v${esc(p.version)}</span>
          <span class="badge ${p.builtin ? "" : "neutral"}">${p.builtin ? "内置" : "用户"}</span>
          ${statusBadge}
        </div>
        ${p.description ? `<div class="plugin-desc">${esc(p.description)}</div>` : ""}
        <div class="plugin-meta">${p.author ? `<span>作者:${esc(p.author)}</span>` : ""}${p.homepage ? `<a href="${esc(p.homepage)}" target="_blank" rel="noopener">主页</a>` : ""}</div>
        <div class="plugin-chips">${chips.join("")}</div>
      </div>
      <label class="toggle" title="${p.enabled ? "点击禁用" : "点击启用"}">
        <input type="checkbox" ${p.enabled ? "checked" : ""} aria-label="启用 ${esc(p.name)}">
        <span class="toggle-track"><span class="toggle-knob"></span></span>
      </label>
    </div>
    ${p.error ? `<div class="infobar severity-critical">${icon("E7BA", "infobar-icon")}<div class="infobar-content"><div class="infobar-message">${esc(p.error)}</div></div></div>` : ""}
    ${p.usage ? `<details class="expander plugin-usage"><summary>${icon("E946", "usage-icon")}<span>使用说明</span>${icon("E70D", "expander-chevron")}</summary><div class="expander-content">${esc(p.usage)}</div></details>` : ""}
    <div class="plugin-card-actions"></div>`;

  const toggle = node.querySelector('input[type="checkbox"]');
  toggle.addEventListener("change", async () => {
    const enable = toggle.checked;
    toggle.disabled = true;
    showError("");
    try {
      await api.post(`/api/plugins/${encodeURIComponent(p.id)}/${enable ? "enable" : "disable"}`);
      toast({ severity: "success", message: `${enable ? "已启用" : "已禁用"}「${p.name}」` });
      await load();
    } catch (e) {
      toggle.checked = !enable;
      toggle.disabled = false;
      reportError(e, "操作失败");
    }
  });
  const actions = node.querySelector(".plugin-card-actions");
  const reload = el("button", { class: "button subtle", type: "button", html: `${icon("E72C")} 重新加载` });
  reload.addEventListener("click", async () => {
    showError("");
    try {
      const res = await api.post(`/api/plugins/${encodeURIComponent(p.id)}/reload`);
      if (res.plugin && res.plugin.error) toast({ severity: "caution", title: "重新加载失败", message: res.plugin.error });
      else toast({ severity: "success", message: `已重新加载「${p.name}」` });
      await load();
    } catch (e) {
      reportError(e, "重载失败");
    }
  });
  actions.append(reload);
  if (!p.builtin) {
    const del = el("button", { class: "button subtle", type: "button", html: `${icon("E74D")} 卸载` });
    del.addEventListener("click", async () => {
      const ok = await confirmDialog({
        title: `卸载插件「${p.name}」?`,
        content: "<p>插件目录会被删除;它注册的传感器和画面源会立即失效。</p>",
        primaryText: "卸载",
      });
      if (!ok) return;
      try {
        await api.del(`/api/plugins/${encodeURIComponent(p.id)}`);
        toast({ severity: "success", message: `已卸载「${p.name}」` });
        await load();
        if (marketUrl) loadMarket(marketUrl);
      } catch (e) {
        reportError(e, "卸载失败");
      }
    });
    actions.append(del);
  }
  return node;
}

/* ------------------------------------------------------------------ 市场 */
function renderMarket(data, mode = "list", message = "") {
  const list = $("#market-list");
  list.innerHTML = "";
  const empty = $("#market-empty");
  const title = $("#market-empty-title");
  const desc = $("#market-empty-desc");
  if (mode === "loading") {
    empty.hidden = false;
    title.innerHTML = '<span class="row-12"><span class="progressring small"></span>正在读取插件市场…</span>';
    desc.textContent = marketUrl;
    return;
  }
  if (mode === "error") {
    empty.hidden = false;
    title.textContent = "无法读取插件市场";
    desc.textContent = message || "";
    return;
  }
  if (!data) {
    empty.hidden = false;
    title.textContent = "还没有配置插件市场";
    desc.textContent = "填写上面的索引地址并点「保存并刷新」,这里会列出可安装的插件。";
    return;
  }
  if (!data.items.length) {
    empty.hidden = false;
    title.textContent = "插件市场里还没有插件";
    desc.textContent = `索引地址:${data.url}`;
    return;
  }
  empty.hidden = true;
  for (const it of data.items) list.append(marketCard(it, data.url));
}

function marketCard(it, indexUrlForInstall) {
  const node = el("section", { class: "card plugin-card", "data-id": it.id });
  const status = it.installed
    ? (it.updateAvailable ? '<span class="badge caution">可更新</span>' : '<span class="badge success">已安装</span>') +
      (it.installedVersion ? `<span class="caption text-secondary">已装 v${esc(it.installedVersion)}</span>` : "")
    : `<span class="badge neutral">v${esc(it.version)}</span>`;
  node.innerHTML = `
    <div class="plugin-card-head">
      <div class="device-icon">${icon("E8F1")}</div>
      <div class="grow" style="min-width:0">
        <div class="plugin-title"><span class="plugin-name">${esc(it.name)}</span>${status}</div>
        ${it.description ? `<div class="plugin-desc">${esc(it.description)}</div>` : ""}
        <div class="plugin-meta">${it.author ? `<span>作者:${esc(it.author)}</span>` : ""}${it.homepage ? `<a href="${esc(it.homepage)}" target="_blank" rel="noopener">主页</a>` : ""}<span class="mono">${esc(it.id)}</span></div>
      </div>
    </div>
    <div class="plugin-card-actions"></div>`;
  const actions = node.querySelector(".plugin-card-actions");
  const label = it.installed ? (it.updateAvailable ? "更新" : "重新安装") : "安装";
  const btn = el("button", { class: `button ${it.installed && !it.updateAvailable ? "" : "accent"}`, type: "button", html: `${icon("E898")} ${label}` });
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    btn.textContent = "正在安装…";
    showError("");
    try {
      const res = await api.post("/api/plugins/marketplace/install", { id: it.id, url: indexUrlForInstall });
      const p = res.plugin || {};
      if (p.error) toast({ severity: "caution", title: `「${p.name || it.name}」已安装,但加载失败`, message: p.error, timeout: 8000 });
      else toast({ severity: "success", message: `已安装「${p.name || it.name}」` });
      await load();
      await loadMarket(marketUrl);
    } catch (e) {
      reportError(e, "安装失败");
      btn.disabled = false;
      btn.innerHTML = `${icon("E898")} ${label}`;
    }
  });
  actions.append(btn);
  return node;
}

async function loadMarket(url) {
  marketUrl = (url || "").trim();
  renderMarket(null, "loading");
  try {
    const q = marketUrl ? `?url=${encodeURIComponent(marketUrl)}` : "";
    const data = await api.get(`/api/plugins/marketplace${q}`);
    renderMarket(data);
  } catch (e) {
    renderMarket(null, "error", e.message);
  }
}

/* ------------------------------------------------------------------ 动作 */
async function load() {
  const data = await api.get("/api/plugins");
  plugins = data.items || [];
  scenes = data.scenes || [];
  dirs = data.dirs || {};
  indexUrl = data.indexUrl || "";
  const input = $("#market-url");
  if (document.activeElement !== input) input.value = indexUrl;
  renderPlugins();
}

function bind() {
  $("#plugins-error-close").addEventListener("click", () => showError(""));

  $("#market-save").addEventListener("click", async () => {
    const url = $("#market-url").value.trim();
    try {
      await api.put("/api/settings", { plugin_index_url: url });
      indexUrl = url;
      toast({ severity: "success", message: url ? "已保存插件索引地址" : "已清空插件索引地址" });
      await loadMarket(url);
    } catch (e) {
      reportError(e, "保存失败");
    }
  });
  $("#market-url").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      $("#market-save").click();
    }
  });

  const zipInput = $("#plugin-zip-input");
  $("#btn-install-zip").addEventListener("click", () => zipInput.click());
  zipInput.addEventListener("change", async () => {
    const file = zipInput.files && zipInput.files[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file, file.name);
    showError("");
    toast({ severity: "informational", message: `正在安装 ${file.name}…`, timeout: 2500 });
    try {
      const res = await api.form("/api/plugins/install", fd);
      const p = res.plugin || {};
      if (p.error) toast({ severity: "caution", title: `「${p.name || file.name}」已安装,但加载失败`, message: p.error, timeout: 8000 });
      else toast({ severity: "success", message: `已安装「${p.name || file.name}」` });
      await load();
      if (marketUrl) loadMarket(marketUrl);
    } catch (e) {
      reportError(e, "安装失败");
    } finally {
      zipInput.value = "";
    }
  });

  $("#btn-plugins-reload").addEventListener("click", async () => {
    showError("");
    try {
      await api.post("/api/plugins/reload");
      await load();
      if (marketUrl) loadMarket(marketUrl);
      toast({ severity: "success", message: "已重新扫描并加载插件" });
    } catch (e) {
      reportError(e, "重新加载失败");
    }
  });
}

async function boot() {
  bind();
  try {
    await load();
    if (indexUrl) await loadMarket(indexUrl);
    else renderMarket(null);
  } catch (e) {
    showError(e.message || String(e));
  }
}

boot();
