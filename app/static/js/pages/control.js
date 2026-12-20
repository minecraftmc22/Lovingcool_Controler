/* 设备控制页:设备信息、背光、图片 / GIF 显示与轮播、测试动画、主题、插件画面、重启与恢复 */
import { api } from "../api.js";
import { STATE_SEVERITY, STATE_TEXT, subscribe } from "../events.js";
import { $, $$, confirmDialog, debounce, el, esc, fmtInt, fmtKB, icon, initControls, reportError, toast } from "../winui.js";

let dev = null;
let settings = null;
let uploads = [];
let activeThemeId = null;
let lastState = "disconnected";
let lightPending = false;
let pluginScenes = [];
let liveSeq = null;
let liveUrl = null;
let liveHasFrame = false;
let liveBusy = false;

const KIND_TEXT = { image: "图片", slideshow: "轮播", gif: "GIF", demo: "测试动画", theme: "主题", plugin: "插件画面" };
const DEFAULT_OPTS = { fps: 5, interval: 5, fit: "cover", profile: "balanced" };

const connected = () => !!dev && dev.state === "connected" && !dev.busy;

/* ------------------------------------------------------------------ 推流选项(记在浏览器里) */
function loadOptions() {
  const saved = loadSettingsOptions();
  Object.assign(saved, readLocalStorage());
  writeOptions(saved);
  return saved;
}

function readLocalStorage() {
  try {
    return JSON.parse(localStorage.getItem("stream.opts") || "{}") || {};
  } catch {
    return {};
  }
}

function loadSettingsOptions() {
  return {
    fps: settings ? settings.static_fps : DEFAULT_OPTS.fps,
    interval: settings ? settings.slideshow_interval : DEFAULT_OPTS.interval,
    fit: settings ? settings.fit_mode : DEFAULT_OPTS.fit,
    profile: settings ? settings.profile : DEFAULT_OPTS.profile,
  };
}

function writeOptions(o) {
  $("#opt-fit").value = o.fit;
  $("#opt-fps").value = o.fps;
  $("#opt-interval").value = o.interval;
  $("#opt-profile").value = o.profile;
}

function readOptions() {
  return {
    fit: $("#opt-fit").value,
    fps: Number($("#opt-fps").value) || DEFAULT_OPTS.fps,
    interval: Number($("#opt-interval").value) || DEFAULT_OPTS.interval,
    profile: $("#opt-profile").value || DEFAULT_OPTS.profile,
  };
}

function saveOptions() {
  localStorage.setItem("stream.opts", JSON.stringify(readOptions()));
}

/* ------------------------------------------------------------------ 渲染 */
function setBadge(node, state) {
  node.className = `badge ${STATE_SEVERITY[state] || "neutral"}`;
  node.textContent = STATE_TEXT[state] || state;
}

function renderDevice() {
  const d = dev || {};
  const state = d.state || "disconnected";
  $("#no-device").hidden = !!d.port;
  $("#error-bar").hidden = !(state === "error" && d.error);
  $("#error-message").textContent = state === "error" ? d.error || "" : "";
  $("#job-card").hidden = !d.busy;
  if (d.busy) {
    $("#job-title").textContent = d.busy === "restart" ? "正在重启屏幕" : "正在恢复设备";
    $("#job-detail").textContent = d.detail || "请稍候…";
  }
  $("#dev-model").textContent = d.info ? d.info.model : d.port || "未连接";
  $("#dev-meta").textContent = d.info
    ? `${d.port} · 固件 ${d.info.version} · ${d.info.width}×${d.info.height}`
    : d.port ? `${d.port}${d.detail ? ` · ${d.detail}` : ""}` : "--";
  setBadge($("#dev-state"), state);
  const on = connected();
  $("#light-slider").disabled = !on;
  $("#btn-show").disabled = !on || uploads.length === 0;
  $("#btn-demo").disabled = !on;
  $("#btn-stop").disabled = !on || !d.streaming;
  $("#btn-stop-top").disabled = !on || !d.streaming;
  $("#btn-restart").disabled = !on;
  $("#btn-recover").disabled = !!d.busy;
  $("#btn-refresh-info").disabled = !on || !!d.streaming;
  renderInfo();
  renderLight();
  renderStreamBar();
  renderLiveStatus();
  renderDefaultThemeCard();
}

function renderInfo() {
  const grid = $("#info-grid");
  const i = dev && dev.info;
  if (!i) {
    grid.innerHTML = '<div class="kv" style="grid-column:1/-1"><dd class="text-secondary">连接后显示型号、固件、分辨率等信息。</dd></div>';
    return;
  }
  const rows = [
    ["型号", i.model],
    ["固件", i.version],
    ["分辨率", i.width && i.height ? `${i.width} × ${i.height}` : null],
    ["UID", i.uid],
    ["外形 / 分区", [i.shape, i.region].filter(Boolean).join(" / ") || "—"],
    ["面板方向", i.angle != null ? `${i.angle}°` : null],
    ["显示", i.diplay_on ? "开" : "关"],
    ["背光", i.brightness],
    ["内部存储", i.i_blocks ? `${i.i_block_free ?? "--"} / ${i.i_blocks} 块可用` : null],
    ["实例", dev.instance],
  ].filter(([, v]) => v !== undefined && v !== null && v !== "");
  grid.innerHTML = rows.map(([k, v]) => `<div class="kv"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("");
}

function renderLight() {
  if (!dev) return;
  const slider = $("#light-slider");
  const v = dev.light;
  if (typeof v === "number" && !lightPending) {
    if (Number(slider.value) !== v) slider.value = v;
    slider.dispatchEvent(new Event("input"));
  }
  $("#light-value").textContent = typeof v === "number" ? `${v}` : "--";
  const rb = $("#light-readback");
  const b = dev.info && dev.info.brightness;
  rb.hidden = b === undefined || b === null;
  rb.textContent = `屏幕读回 ${b}`;
}

function renderStreamBar() {
  const s = (dev && dev.stream) || {};
  const live = !!s.active;
  $("#stream-bar").hidden = !live;
  $("#stream-bar").classList.toggle("is-live", live);
  $("#stream-label").textContent = `正在推流:${s.label || ""}`;
  $("#stream-target").textContent = s.target_fps ? String(Math.round(s.target_fps)) : "--";
  $("#stream-fps").textContent = Number.isFinite(s.fps) && live ? s.fps.toFixed(1) : "--";
  $("#stream-kbps").textContent = live ? fmtKB(s.kbps) : "--";
  $("#stream-frames").textContent = live ? fmtInt(s.frames) : "--";
  $("#stream-elapsed").textContent = live ? fmtDuration(s.elapsed || 0) : "--";
  const kind = $("#stream-kind");
  kind.hidden = !live;
  kind.textContent = KIND_TEXT[s.kind] || s.kind || "";
}

function fmtDuration(sec) {
  sec = Math.floor(sec);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}

/* ------------------------------------------------------------------ 背光 */
function bindLight() {
  const slider = $("#light-slider");
  let dragging = false;
  const send = debounce(async () => {
    lightPending = true;
    try {
      const res = await api.post("/api/device/light", { value: Number(slider.value) });
      dev.light = res.value;
    } catch (e) {
      reportError(e, "设置背光失败");
    } finally {
      lightPending = false;
      renderLight();
    }
  }, 500);
  slider.addEventListener("pointerdown", () => (dragging = true));
  window.addEventListener("pointerup", () => (dragging = false));
  slider.addEventListener("input", () => {
    $("#light-value").textContent = slider.value;
    if (connected()) send();
  });
  slider.addEventListener("change", () => {
    dragging = false;
    if (connected()) send.flush();
  });
  $("#light-slider-wrap").addEventListener("pointerup", () => {
    if (connected()) send.flush();
  });
  $("#btn-refresh-info").addEventListener("click", async () => {
    try {
      dev = await api.post("/api/device/info");
      renderDevice();
    } catch (e) {
      reportError(e, "读取设备信息失败");
    }
  });
}

/* ------------------------------------------------------------------ 上传 */
function bindUploads() {
  const zone = $("#dropzone");
  const input = $("#file-input");
  const pick = () => input.click();
  zone.addEventListener("click", pick);
  zone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      pick();
    }
  });
  ["dragenter", "dragover"].forEach((n) =>
    zone.addEventListener(n, (e) => {
      e.preventDefault();
      zone.classList.add("is-over");
    }),
  );
  ["dragleave", "drop"].forEach((n) =>
    zone.addEventListener(n, (e) => {
      e.preventDefault();
      zone.classList.remove("is-over");
    }),
  );
  zone.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));
  input.addEventListener("change", () => {
    addFiles(input.files);
    input.value = "";
  });
  for (const id of ["#opt-fit", "#opt-fps", "#opt-interval"]) $(id).addEventListener("change", saveOptions);
  $("#opt-profile").addEventListener("change", saveOptions);
  $("#btn-show").addEventListener("click", showImages);
  $("#btn-demo").addEventListener("click", runDemo);
  $("#btn-stop").addEventListener("click", stopStream);
  $("#btn-stop-top").addEventListener("click", stopStream);
  $("#btn-themes-refresh").addEventListener("click", () => loadThemes().catch((e) => reportError(e, "刷新主题失败")));
}

function addFiles(list) {
  for (const f of Array.from(list || [])) {
    if (!f.type.startsWith("image/") && !/\.(gif|png|jpe?g|webp|bmp|apng)$/i.test(f.name)) continue;
    if (uploads.length >= 20) {
      toast({ severity: "caution", message: "一次最多显示 20 个文件" });
      break;
    }
    uploads.push({ file: f, url: URL.createObjectURL(f), gif: f.type === "image/gif" || /\.gif$/i.test(f.name) });
  }
  renderUploads();
}

function renderUploads() {
  const list = $("#upload-list");
  list.innerHTML = "";
  uploads.forEach((u, idx) => {
    const node = el("div", { class: "upload-thumb" });
    node.innerHTML = `<img src="${u.url}" alt="${esc(u.file.name)}">${u.gif ? '<span class="badge caution gif-tag">GIF</span>' : ""}<span class="badge neutral">${idx + 1}</span><div class="upload-thumb-actions"></div>`;
    const actions = node.querySelector(".upload-thumb-actions");
    const mk = (name, title, fn) => {
      const b = el("button", { class: "button icon small", type: "button", title, "aria-label": title, html: icon(name) });
      b.addEventListener("click", fn);
      return b;
    };
    actions.append(
      mk("up", "前移", () => moveUpload(idx, -1)),
      mk("down", "后移", () => moveUpload(idx, 1)),
      mk("remove", "移除", () => {
        uploads.splice(idx, 1);
        renderUploads();
      }),
    );
    list.append(node);
  });
  $("#btn-show").disabled = !connected() || uploads.length === 0;
}

function moveUpload(idx, delta) {
  const j = idx + delta;
  if (j < 0 || j >= uploads.length) return;
  [uploads[idx], uploads[j]] = [uploads[j], uploads[idx]];
  renderUploads();
}

/* ------------------------------------------------------------------ 推流动作 */
async function withBusy(button, fn) {
  const html = button.innerHTML;
  button.disabled = true;
  button.innerHTML = `<span class="progressring small" style="background:conic-gradient(var(--accent-fill) 0 25%,transparent 25%)"></span> 处理中…`;
  try {
    return await fn();
  } finally {
    button.innerHTML = html;
    renderDevice();
  }
}

async function showImages() {
  if (!uploads.length) return;
  await withBusy($("#btn-show"), async () => {
    const o = readOptions();
    const fd = new FormData();
    for (const u of uploads) fd.append("files", u.file, u.file.name);
    fd.append("fps", String(o.fps));
    fd.append("interval", String(o.interval));
    fd.append("fit", o.fit);
    fd.append("profile", o.profile);
    try {
      dev = await api.form("/api/stream/images", fd);
      activeThemeId = null;
      renderThemes();
    } catch (e) {
      reportError(e, "显示失败");
    }
  });
}

async function runDemo() {
  await withBusy($("#btn-demo"), async () => {
    try {
      dev = await api.post("/api/stream/demo", { fps: 30, profile: readOptions().profile });
      activeThemeId = null;
      renderThemes();
    } catch (e) {
      reportError(e, "测试动画失败");
    }
  });
}

async function stopStream() {
  try {
    dev = await api.post("/api/stream/stop");
    activeThemeId = null;
    renderDevice();
    renderThemes();
  } catch (e) {
    reportError(e, "停止失败");
  }
}

/* ------------------------------------------------------------------ 主题 */
async function loadThemes() {
  const data = await api.get("/api/themes");
  themes = data.items;
  renderThemes();
}

let themes = [];

async function applyTheme(id) {
  try {
    dev = await api.post("/api/stream/theme", { theme_id: id, fps: settings ? settings.theme_fps : 10 });
    activeThemeId = id;
    renderDevice();
    renderThemes();
  } catch (e) {
    reportError(e, "应用主题失败");
  }
}

async function deleteTheme(t) {
  const ok = await confirmDialog({ title: `删除主题"${t.name}"?`, content: "<p>删除后无法恢复。</p>", primaryText: "删除" });
  if (!ok) return;
  try {
    await api.del(`/api/themes/${encodeURIComponent(t.id)}`);
    await loadThemes();
  } catch (e) {
    reportError(e, "删除失败");
  }
}

function renderThemes() {
  const grid = $("#theme-grid");
  if (!grid) return;
  const active = dev && dev.streaming && dev.stream && dev.stream.kind === "theme" ? activeThemeId : null;
  grid.innerHTML = "";
  for (const t of themes) {
    const card = el("div", { class: `card theme-card${t.id === active ? " is-active" : ""}`, "data-id": t.id });
    card.innerHTML = `
      <div class="theme-thumb"><img src="${t.thumbUrl}" alt="${esc(t.name)}" loading="lazy">${t.builtin ? '<span class="badge">内置</span>' : ""}</div>
      <div class="theme-card-top"><span class="theme-name" title="${esc(t.name)}">${esc(t.name)}</span><span class="theme-size">${t.width}×${t.height}</span></div>
      <div class="theme-card-actions"></div>`;
    const actions = card.querySelector(".theme-card-actions");
    const apply = el("button", { class: `button${t.id === active ? " accent" : ""}`, type: "button", title: "在屏幕上显示这个主题", html: `${icon("E768")} 应用` });
    apply.addEventListener("click", () => applyTheme(t.id));
    const edit = el("button", { class: "button subtle", type: "button", html: `${icon("E70F")} 编辑` });
    edit.addEventListener("click", () => (location.href = `/editor?theme=${encodeURIComponent(t.id)}`));
    actions.append(apply, edit);
    if (!t.builtin) {
      const del = el("button", { class: "button icon", type: "button", title: "删除", "aria-label": "删除", html: icon("delete") });
      del.addEventListener("click", () => deleteTheme(t));
      actions.append(del);
    }
    grid.append(card);
  }
  renderDefaultThemeCard();
}

/* ------------------------------------------------------------------ 默认主题(仅自定义固件) */
let defaultThemeBusy = false;

function isCustomFirmware() {
  return !!(dev && dev.state === "connected" && dev.custom_firmware);
}

function renderDefaultThemeCard() {
  const card = $("#default-theme-card");
  if (!card) return;
  const show = isCustomFirmware();
  card.hidden = !show;
  if (!show) return;
  const sel = $("#default-theme-select");
  if (sel) {
    const cur = sel.value;
    sel.innerHTML = themes
      .map((t) => `<option value="${esc(t.id)}">${esc(t.name)}${t.builtin ? " (内置)" : ""}</option>`)
      .join("");
    if (cur && themes.some((t) => t.id === cur)) sel.value = cur;
  }
  const ready = connected() && !defaultThemeBusy;
  if ($("#btn-default-theme")) $("#btn-default-theme").disabled = !ready || themes.length === 0;
  if ($("#btn-default-file")) $("#btn-default-file").disabled = !ready;
}

async function runDefaultUpload(call, successMsg) {
  defaultThemeBusy = true;
  const status = $("#default-theme-status");
  if (status) status.textContent = "正在生成并写入默认画面…";
  renderDefaultThemeCard();
  try {
    const res = await call();
    if (res && res.device) dev = res.device;
    activeThemeId = null;
    toast({ severity: "success", message: `${successMsg}(${res.frames} 帧,${Math.ceil(res.bytes / 1024)} KB)` });
    if (status) status.textContent = "写入完成,屏幕已重启。";
  } catch (e) {
    reportError(e, "设置默认画面失败");
    if (status) status.textContent = "写入失败。";
  } finally {
    defaultThemeBusy = false;
    renderDevice();
    renderThemes();
  }
}

function bindDefaultTheme() {
  const btn = $("#btn-default-theme");
  if (!btn) return;
  btn.addEventListener("click", async () => {
    if (!isCustomFirmware() || defaultThemeBusy) return;
    const sel = $("#default-theme-select");
    const id = sel && sel.value;
    if (!id) return;
    const name = (sel.options[sel.selectedIndex] && sel.options[sel.selectedIndex].textContent) || id;
    const ok = await confirmDialog({
      title: "设为默认画面?",
      content: `<p>将把主题「${esc(name)}」写入屏幕 Flash,作为未连接时循环显示的默认画面。</p>` +
        '<p class="text-secondary">写入过程中请勿断开 USB;完成后屏幕会自动重启并重新连接。如正在推流会先停止推流。</p>',
      primaryText: "写入",
    });
    if (!ok) return;
    await runDefaultUpload(() => api.post("/api/device/default-theme/theme", { theme_id: id }), `已写入默认画面:${name}`);
  });
  const fileBtn = $("#btn-default-file");
  const fileInput = $("#default-file-input");
  if (!fileBtn || !fileInput) return;
  fileBtn.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", async () => {
    const f = fileInput.files && fileInput.files[0];
    fileInput.value = "";
    if (!f || !isCustomFirmware() || defaultThemeBusy) return;
    if (f.size > 20 * 1024 * 1024) {
      toast({ severity: "caution", message: "文件不能超过 20 MB" });
      return;
    }
    const ok = await confirmDialog({
      title: "上传为默认画面?",
      content: `<p>将把「${esc(f.name)}」转换为 480×480 MJPEG 并写入屏幕 Flash,作为未连接时循环显示的默认画面。</p>` +
        '<p class="text-secondary">写入过程中请勿断开 USB;完成后屏幕会自动重启并重新连接。</p>',
      primaryText: "写入",
    });
    if (!ok) return;
    const fd = new FormData();
    fd.append("file", f, f.name);
    await runDefaultUpload(() => api.form("/api/device/default-theme/file", fd), `已写入默认画面:${f.name}`);
  });
}

/* ------------------------------------------------------------------ 插件画面 */
async function loadPlugins() {
  try {
    const data = await api.get("/api/plugins");
    setPluginScenes(data.scenes || []);
  } catch (e) {
    console.warn("读取插件列表失败", e);
  }
}

function setPluginScenes(scenes) {
  pluginScenes = Array.isArray(scenes) ? scenes : [];
  const card = $("#plugin-scenes-card");
  if (!card) return;
  card.hidden = pluginScenes.length === 0;
  const list = $("#plugin-scene-list");
  list.innerHTML = "";
  for (const s of pluginScenes) {
    const row = el("div", { class: "scene-row", "data-plugin": s.plugin_id, "data-scene": s.id });
    row.innerHTML = `
      <div class="scene-icon">${icon("E91B")}</div>
      <div class="grow" style="min-width:0">
        <div class="scene-name">${esc(s.name)}<span class="badge neutral">${Math.round(s.fps)} fps</span></div>
        <div class="scene-desc">${esc(s.description || "")}${s.description ? " · " : ""}来自插件 ${esc(s.plugin_name || s.plugin_id)}</div>
      </div>`;
    const btn = el("button", { class: "button accent", type: "button", html: `${icon("E768")} 显示` });
    btn.disabled = !connected();
    btn.addEventListener("click", async () => {
      const old = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = '<span class="progressring small"></span> 处理中…';
      try {
        dev = await api.post("/api/stream/plugin", { plugin_id: s.plugin_id, scene_id: s.id });
        activeThemeId = null;
        renderDevice();
        renderThemes();
      } catch (e) {
        reportError(e, "启动插件画面失败");
        btn.disabled = false;
        btn.innerHTML = old;
      }
    });
    row.append(btn);
    list.append(row);
  }
  renderDevice();
}

/* ------------------------------------------------------------------ 实时屏幕画面 */
function setLivePlaceholder(text) {
  $("#screen-placeholder-text").textContent = text;
  $("#screen-placeholder").hidden = false;
  $("#screen-img").hidden = true;
}

function clearLiveImage() {
  liveHasFrame = false;
  liveSeq = null;
  const img = $("#screen-img");
  img.hidden = true;
  img.removeAttribute("src");
  if (liveUrl) {
    URL.revokeObjectURL(liveUrl);
    liveUrl = null;
  }
}

function renderLiveStatus() {
  const badge = $("#live-status");
  if (!badge) return;
  const connected = !!(dev && dev.state === "connected");
  const streaming = !!(dev && dev.streaming);
  let text = "未连接";
  let cls = "neutral";
  let ph = "连接屏幕并开始显示后,这里会实时显示屏幕上的画面";
  if (!connected) {
    if (dev && dev.port) {
      text = "未就绪";
      ph = "设备正在连接或重启,稍候…";
    }
  } else if (streaming) {
    if (liveHasFrame) {
      text = "实时";
      cls = "success";
    } else {
      text = "等待画面";
      cls = "attention";
      ph = "正在等待第一帧…";
    }
  } else if (liveHasFrame) {
    text = "已停止 · 最后一帧";
  } else {
    text = "暂无画面";
    ph = "在下方「画面显示」或「主题」里开始推流后,这里会实时显示屏幕画面";
  }
  badge.className = `badge ${cls}`;
  badge.textContent = text;
  if (liveHasFrame) {
    $("#screen-placeholder").hidden = true;
    $("#screen-img").hidden = false;
  } else {
    setLivePlaceholder(ph);
  }
}

async function pollLiveFrame() {
  if (liveBusy) return;
  if (!(dev && dev.state === "connected")) {
    if (liveHasFrame || liveSeq !== null || liveUrl) clearLiveImage();
    renderLiveStatus();
    return;
  }
  liveBusy = true;
  try {
    const qs = liveSeq !== null ? `?seq=${liveSeq}` : "";
    const res = await fetch(`/api/screen/frame${qs}`, { cache: "no-store" });
    if (res.status === 200) {
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const img = $("#screen-img");
      const prev = liveUrl;
      liveUrl = url;
      liveSeq = Number(res.headers.get("X-Frame-Seq") || 0);
      liveHasFrame = true;
      img.src = url;
      if (prev) URL.revokeObjectURL(prev);
    } else if (res.status === 404) {
      if (liveHasFrame || liveSeq !== null) clearLiveImage();
    }
  } catch {
    // 服务暂时不可达:保留当前画面,下个轮询周期再试
  } finally {
    liveBusy = false;
    renderLiveStatus();
  }
}

function bindLive() {
  $("#btn-live-refresh").addEventListener("click", () => {
    liveSeq = -1;                 // 强制重新下载当前帧
    pollLiveFrame();
  });
  setInterval(pollLiveFrame, 120);
  renderLiveStatus();
}

/* ------------------------------------------------------------------ 重启 / 恢复 */
async function restartDevice() {
  const ok = await confirmDialog({
    title: "重启屏幕?",
    content:
      "<p>屏幕会脱离 USB 约 12 秒后重新出现,期间不要拔线。程序会等它回来后自动重新连接。</p>" +
      '<p class="text-secondary">平时停止推流不需要重启;只有屏幕行为异常时才需要。</p>',
    primaryText: "重启",
  });
  if (!ok) return;
  try {
    dev = await api.post("/api/device/restart");
    renderDevice();
  } catch (e) {
    reportError(e, "重启失败");
  }
}

async function recoverDevice() {
  const ok = await confirmDialog({
    title: "恢复设备?",
    content:
      "<p>屏幕「端口在但不应答」时使用:重启它的即插即用设备,再重新握手。需要管理员权限。</p>" +
      '<p class="text-secondary">失败的话请拔插 USB 线,或以管理员身份重新运行本程序。</p>',
    primaryText: "恢复",
  });
  if (!ok) return;
  try {
    dev = await api.post("/api/device/recover", {});
    renderDevice();
  } catch (e) {
    reportError(e, "恢复失败");
  }
}

/* ------------------------------------------------------------------ 启动 */
function bindActions() {
  $("#error-close").addEventListener("click", () => ($("#error-bar").hidden = true));
  $("#btn-restart").addEventListener("click", restartDevice);
  $("#btn-recover").addEventListener("click", recoverDevice);
}

async function loadAll() {
  const [d, s] = await Promise.all([api.get("/api/device"), api.get("/api/settings")]);
  dev = d;
  settings = s.settings;
  loadOptions();
  renderDevice();
  renderUploads();
  await Promise.all([loadThemes(), loadPlugins()]);
}

subscribe({
  device(data) {
    const was = lastState;
    dev = data;
    lastState = data.state;
    if (data.state === "connected" && (was === "restarting" || was === "recovering")) {
      toast({ severity: "success", message: data.busy === "restart" ? "屏幕已重启并重新连接" : "设备已恢复" });
    }
    renderDevice();
  },
  stream(data) {
    if (dev) {
      dev.stream = data;
      dev.streaming = !!data.active;
    }
    if (!data.active) activeThemeId = null;
    renderStreamBar();
    renderThemes();
    renderDevice();
  },
  plugins(data) {
    if (data && Array.isArray(data.scenes)) setPluginScenes(data.scenes);
  },
  log(entry) {
    if (!entry) return;
    const severity = { info: "informational", warning: "caution", error: "critical" }[entry.level] || "informational";
    toast({ severity, message: entry.message });
  },
});

initControls(document);
bindLight();
bindLive();
bindDefaultTheme();
bindUploads();
bindActions();
loadAll().catch((e) => reportError(e, "读取设备状态失败"));
