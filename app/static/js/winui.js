/* Lovingcool_Controler · WinUI 3 风格的基础交互:导航、滑杆、数字框、对话框、通知 */

export const ICONS = {
  menu: "E700", settings: "E713", devices: "E772", control: "E7F8",
  refresh: "E72C", forward: "E72A", back: "E72B", connect: "E703", disconnect: "E8CD",
  brightness: "E706", photo: "E91B", add: "E710", remove: "E738", delete: "E74D",
  up: "E74A", down: "E74B", chevronUp: "E70E", chevronDown: "E70D",
  play: "E768", stop: "E71A", edit: "E70F", color: "E790", save: "E74E", upload: "E898", download: "E896",
  undo: "E7A7", redo: "E7A6", copy: "E8C8", restart: "E777", repair: "E90F",
  warning: "E7BA", info: "E946", error: "EA39", success: "E73E", cancel: "E711", check: "E73E",
  layers: "E81C", zoomIn: "E8A3", zoomOut: "E71F", fit: "E9A6", lock: "E72E", unlock: "E785",
  hide: "ED1A", view: "E890", text: "E8D2", clock: "E823", gauge: "E9C9", chart: "E9D2",
  image: "E91B", shape: "E8A0", progress: "EA3A", cores: "E7F4", sensor: "E9D9",
  more: "E712", globe: "E774", filter: "E71C", search: "E721", openFile: "E8E5", import: "E8B5",
  help: "E897", lightning: "E945", pin: "E718", eye: "E7B3",
};

const SEVERITY_ICON = { informational: "info", success: "success", caution: "warning", critical: "error" };

export const $ = (sel, scope = document) => scope.querySelector(sel);
export const $$ = (sel, scope = document) => Array.from(scope.querySelectorAll(sel));

export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/** 生成图标字形。name 可以是 ICONS 里的键("save")或直接给码位("E74E")。 */
export function icon(name, cls = "") {
  const code = /^[0-9A-Fa-f]{3,5}$/.test(String(name)) ? String(name) : ICONS[name];
  return `<i class="icon ${cls}" aria-hidden="true">${code ? `&#x${code};` : ""}</i>`;
}

/** 建元素:el("button", { class: "button accent", onclick: fn }, "文字") */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "html") node.innerHTML = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, v);
  }
  for (const c of children.flat(4)) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

export function debounce(fn, ms = 200) {
  let t = 0;
  const wrapped = (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
  wrapped.cancel = () => clearTimeout(t);
  wrapped.flush = (...args) => {
    clearTimeout(t);
    fn(...args);
  };
  return wrapped;
}

export function fmtInt(n) {
  return Number.isFinite(n) ? n.toLocaleString("zh-CN") : "--";
}

export function fmtKB(kb) {
  if (!Number.isFinite(kb)) return "--";
  return kb >= 1024 ? `${(kb / 1024).toFixed(2)} MB/s` : `${kb.toFixed(1)} KB/s`;
}

/* ------------------------------------------------------------------ 通知 */
export function toast({ severity = "informational", title = "", message = "", timeout = 4500 } = {}) {
  const stack = $("#toast-stack");
  if (!stack) return;
  const node = el("div", { class: `toast infobar severity-${severity}`, role: "status" });
  node.innerHTML =
    icon(SEVERITY_ICON[severity] || "info", "infobar-icon") +
    `<div class="infobar-content">${title ? `<div class="infobar-title">${esc(title)}</div>` : ""}` +
    `${message ? `<div class="infobar-message">${esc(message)}</div>` : ""}</div>`;
  const closeBtn = el("button", { class: "button icon infobar-close", type: "button", "aria-label": "关闭", html: icon("cancel") });
  const close = () => {
    if (!node.isConnected) return;
    node.classList.add("is-leaving");
    setTimeout(() => node.remove(), 200);
  };
  closeBtn.addEventListener("click", close);
  node.append(closeBtn);
  stack.append(node);
  while (stack.children.length > 4) stack.firstElementChild.remove();
  if (timeout) setTimeout(close, timeout);
}

export function reportError(err, title = "操作失败") {
  console.error(err);
  toast({ severity: "critical", title, message: err && err.message ? err.message : String(err) });
}

/* ------------------------------------------------------------------ 对话框 */
let dialogState = null;

/**
 * 打开 ContentDialog。返回 { result: Promise<value>, close(value), setContent(html|Node), setBusy(bool) }。
 * buttons: [{ text, value, kind: "accent" | "" | "subtle" }]
 */
export function openDialog({
  title = "",
  content = "",
  buttons = [{ text: "确定", value: "ok", kind: "accent" }, { text: "取消", value: "" }],
  dismissable = true,
} = {}) {
  const dlg = $("#app-dialog");
  const titleEl = $("#app-dialog-title");
  const contentEl = $("#app-dialog-content");
  const footerEl = $("#app-dialog-footer");
  titleEl.textContent = title;
  titleEl.hidden = !title;
  contentEl.innerHTML = "";
  setContent(content);
  footerEl.innerHTML = "";

  let settled = false;
  let resolveFn;
  const result = new Promise((resolve) => { resolveFn = resolve; });
  const finish = (value) => {
    if (settled) return;
    settled = true;
    dialogState = null;
    if (dlg.open) dlg.close(value);
    resolveFn(value);
  };

  for (const b of buttons) {
    const btn = el("button", { class: `button ${b.kind || ""}`, type: "button" }, b.text);
    btn.addEventListener("click", () => finish(b.value));
    footerEl.append(btn);
  }
  dialogState = { finish, dismissable };
  dlg.returnValue = "";
  if (!dlg.open) dlg.showModal();
  return {
    result,
    close: finish,
    setContent,
    setBusy(on, text) {
      footerEl.querySelectorAll("button").forEach((b) => (b.disabled = !!on));
      if (on) {
        const ring = el("div", { class: "row-12", role: "status" }, el("div", { class: "progressring" }), el("span", { text: text || "正在处理…" }));
        contentEl.append(ring);
      } else {
        contentEl.querySelectorAll(".progressring").forEach((r) => r.parentElement.remove());
      }
    },
  };

  function setContent(c) {
    if (c instanceof Node) contentEl.append(c);
    else if (typeof c === "string") contentEl.innerHTML = c;
  }
}

export function showDialog(opts) {
  return openDialog(opts).result;
}

export function confirmDialog({ title, content, primaryText = "确定", secondaryText = "取消" }) {
  return showDialog({
    title,
    content,
    buttons: [{ text: primaryText, value: "ok", kind: "accent" }, { text: secondaryText, value: "" }],
  }).then((v) => v === "ok");
}

function initDialog() {
  const dlg = $("#app-dialog");
  if (!dlg) return;
  dlg.addEventListener("cancel", (e) => {
    if (!dialogState || !dialogState.dismissable) e.preventDefault();
    else dialogState.finish("");
  });
  dlg.addEventListener("click", (e) => {
    if (e.target === dlg && dialogState && dialogState.dismissable) dialogState.finish("");
  });
}

/* ------------------------------------------------------------------ 导航 */
function initNav() {
  const nav = $(".navview");
  const toggle = $("#nav-toggle");
  if (!nav || !toggle) return;
  const prefersClosed = () => localStorage.getItem("nav.closed") === "1";
  const apply = () => {
    const w = window.innerWidth;
    const mode = w >= 1008 ? (prefersClosed() ? "compact" : "open") : w >= 641 ? "compact" : "minimal";
    if (nav.dataset.mode !== mode) nav.dataset.mode = mode;
    if (mode === "open" || (mode === "compact" && w >= 1008)) nav.dataset.overlay = "closed";
  };
  toggle.addEventListener("click", () => {
    if (window.innerWidth >= 1008) {
      localStorage.setItem("nav.closed", nav.dataset.mode === "open" ? "1" : "0");
      apply();
    } else {
      nav.dataset.overlay = nav.dataset.overlay === "open" ? "closed" : "open";
    }
  });
  const scrim = $(".navview-scrim");
  if (scrim) scrim.addEventListener("click", () => (nav.dataset.overlay = "closed"));
  nav.addEventListener("click", (e) => {
    if (e.target.closest(".navview-item")) nav.dataset.overlay = "closed";
  });
  window.addEventListener("resize", apply);
  apply();
}

/* ------------------------------------------------------------------ 控件 */
export function initSlider(scope) {
  const input = scope.querySelector('input[type="range"]');
  if (!input || input.dataset.ready) return;
  input.dataset.ready = "1";
  let bubble = scope.querySelector(".slider-bubble");
  if (!bubble) {
    bubble = el("div", { class: "slider-bubble" });
    scope.append(bubble);
  }
  const unit = scope.dataset.unit ?? input.dataset.unit ?? "";
  const update = () => {
    const min = Number(input.min || 0), max = Number(input.max || 100);
    const v = Number(input.value);
    const pct = max > min ? ((v - min) / (max - min)) * 100 : 0;
    input.style.setProperty("--fill", `${pct}%`);
    scope.style.setProperty("--pct", String(pct / 100));
    bubble.textContent = `${v}${unit}`;
  };
  input.addEventListener("input", update);
  input.addEventListener("pointerdown", () => scope.classList.add("is-dragging"));
  window.addEventListener("pointerup", () => scope.classList.remove("is-dragging"));
  update();
}

export function initNumberbox(scope) {
  const input = scope.querySelector("input");
  if (!input || input.dataset.ready) return;
  input.dataset.ready = "1";
  let spin = scope.querySelector(".numberbox-spin");
  if (!spin) {
    spin = el("div", { class: "numberbox-spin" });
    scope.append(spin);
  }
  spin.innerHTML = "";
  const step = Number(input.step || 1);
  const clamp = (v) => {
    const min = input.min === "" ? -Infinity : Number(input.min);
    const max = input.max === "" ? Infinity : Number(input.max);
    let out = Math.min(max, Math.max(min, v));
    const decimals = (String(step).split(".")[1] || "").length;
    return out.toFixed(decimals);
  };
  const nudge = (dir) => {
    if (input.disabled) return;
    const cur = Number(input.value);
    input.value = clamp(Number.isFinite(cur) ? cur + dir * step : dir * step);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const up = el("button", { type: "button", "aria-label": "增大", html: "&#xE70E;" });
  const down = el("button", { type: "button", "aria-label": "减小", html: "&#xE70D;" });
  up.addEventListener("click", () => nudge(1));
  down.addEventListener("click", () => nudge(-1));
  spin.append(up, down);
  input.addEventListener("change", () => {
    const cur = Number(input.value);
    if (Number.isFinite(cur)) input.value = clamp(cur);
  });
}

export function initControls(scope = document) {
  scope.querySelectorAll(".slider").forEach(initSlider);
  scope.querySelectorAll(".numberbox").forEach(initNumberbox);
}

/* ------------------------------------------------------------------ 强调色 / 主题 */
function luminance(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ""));
  if (!m) return 0.3;
  const n = parseInt(m[1], 16);
  const ch = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
}

/** 设置强调色;深色主题下填充色是提亮的,文字一律用黑色。 */
export function applyAccent(color) {
  const root = document.documentElement;
  root.style.setProperty("--system-accent", color);
  const dark = root.dataset.theme === "dark";
  const on = dark || luminance(color) > 0.6 ? "0,0,0" : "255,255,255";
  root.style.setProperty("--text-on-accent-primary", dark || luminance(color) > 0.6 ? "#000000" : "#FFFFFF");
  root.style.setProperty("--text-on-accent-secondary", `rgba(${on},0.70)`);
  root.style.setProperty("--text-on-accent-disabled", `rgba(${on},0.54)`);
}

export function setTheme(mode) {
  const root = document.documentElement;
  root.dataset.themeMode = mode;
  const dark = mode === "dark" || (mode === "auto" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  root.dataset.theme = dark ? "dark" : "light";
  const accent = root.style.getPropertyValue("--system-accent").trim() || "#0078D4";
  applyAccent(accent);
}

/* ------------------------------------------------------------------ 启动 */
function boot() {
  initDialog();
  initNav();
  initControls(document);
  const accent = document.body.dataset.accent;
  if (accent) applyAccent(accent);
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  mq.addEventListener("change", () => {
    if (document.documentElement.dataset.themeMode === "auto") setTheme("auto");
  });
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
else boot();
