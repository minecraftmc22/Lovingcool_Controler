/* 主题编辑器:左侧控件库 / 中间画布 / 右侧属性与图层。
   预览由服务端用同一份 Pillow 渲染器出图(POST /api/themes/render),所以编辑器里看到的就是屏幕上会显示的。 */
import { api } from "../api.js";
import { subscribe } from "../events.js";
import { ICONS, $, $$, confirmDialog, el, esc, icon, initControls, reportError, showDialog, toast } from "../winui.js";

/* ------------------------------------------------------------------ 状态 */
const state = {
  theme: null,          // 正在编辑的主题(JSON)
  originalId: null,     // 已保存到服务端的 id;null = 还没保存过
  selectedId: null,
  zoom: 1,
  live: true,
  dirty: false,
  undo: [],
  redo: [],
  sensors: [],
  fonts: [],
  widgetTypes: [],
  device: null,
};

const TYPE_ICON = { text: "text", clock: "clock", sensor: "sensor", progress: "progress", ring: "gauge", linechart: "chart",
                    cores: "cores", image: "image", shape: "shape" };
const LABELS = { text: "文本", clock: "时间", sensor: "传感器数值", progress: "进度条", ring: "环形仪表", linechart: "折线图",
                 cores: "多核占用", image: "图片 / GIF", shape: "形状" };
const DEFAULT_COLORS = ["#4CC2FF", "#FFB900", "#FF6B6B", "#6CCB5F"];
const UNDO_LIMIT = 100;

const W = () => state.theme.width;
const H = () => state.theme.height;
const widget = (id) => state.theme.widgets.find((w) => w.id === id);
const sel = () => (state.selectedId ? widget(state.selectedId) : null);
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const round1 = (v) => Math.round(v * 10) / 10;
const uid = () => Math.random().toString(16).slice(2, 12);

function getPath(obj, path) {
  return path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
}

function setPath(obj, path, value) {
  const keys = path.split(".");
  let o = obj;
  for (let i = 0; i < keys.length - 1; i++) {
    if (o[keys[i]] == null || typeof o[keys[i]] !== "object") o[keys[i]] = {};
    o = o[keys[i]];
  }
  o[keys[keys.length - 1]] = value;
}

/* ------------------------------------------------------------------ 撤销 / 变更 */
function pushUndo() {
  state.undo.push(JSON.stringify(state.theme));
  if (state.undo.length > UNDO_LIMIT) state.undo.shift();
  state.redo = [];
  updateUndoButtons();
}

function undo() {
  if (!state.undo.length) return;
  state.redo.push(JSON.stringify(state.theme));
  state.theme = JSON.parse(state.undo.pop());
  fixSelection();
  afterChange(true);
}

function redo() {
  if (!state.redo.length) return;
  state.undo.push(JSON.stringify(state.theme));
  state.theme = JSON.parse(state.redo.pop());
  fixSelection();
  afterChange(true);
}

function fixSelection() {
  if (state.selectedId && !widget(state.selectedId)) state.selectedId = null;
}

function updateUndoButtons() {
  $("#ed-undo").disabled = !state.undo.length;
  $("#ed-redo").disabled = !state.redo.length;
}

function setDirty(v) {
  state.dirty = v;
  $("#ed-status").textContent = v ? "有未保存的修改" : state.originalId ? "已保存" : "预览由本机实时渲染";
}

/** 一次改动之后:刷新画布覆盖层 / 图层 / 尺寸徽章,并安排一次预览渲染。 */
function afterChange(rerenderProps = false) {
  setDirty(true);
  renderOverlay();
  renderLayers();
  updateSizeBadge();
  if (rerenderProps) renderProps();
  else updatePropsGeometry();
  scheduleRender();
  updateUndoButtons();
}

function updateSizeBadge() {
  $("#editor-size").textContent = `${W()} × ${H()}`;
}

/* 在一次手势(拖动 / 连续输入)开始时调用:只压入第一张快照。 */
const armed = new Set();
function arm(key) {
  if (armed.has(key)) return;
  armed.add(key);
  pushUndo();
}

/* ------------------------------------------------------------------ 预览渲染 */
let renderTimer = 0;
let renderSeq = 0;
let rendering = false;
let pendingRender = false;

function scheduleRender(immediate = false) {
  clearTimeout(renderTimer);
  renderTimer = setTimeout(doRender, immediate ? 0 : 90);
}

async function doRender() {
  if (rendering) {
    pendingRender = true;
    return;
  }
  const seq = ++renderSeq;
  rendering = true;
  $("#ed-status").textContent = "正在渲染…";
  try {
    const res = await fetch("/api/themes/render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ theme: state.theme, live: state.live }),
    });
    if (!res.ok) throw new Error((await res.text()).slice(0, 200));
    const blob = await res.blob();
    if (seq !== renderSeq) return;                      // 已有更新的请求,丢弃这一张
    const img = $("#canvas-img");
    if (img.dataset.url) URL.revokeObjectURL(img.dataset.url);
    img.dataset.url = URL.createObjectURL(blob);
    img.src = img.dataset.url;
  } catch (e) {
    reportError(e, "预览渲染失败");
  } finally {
    rendering = false;
    if (!state.dirty) $("#ed-status").textContent = state.originalId ? "已保存" : "预览由本机实时渲染";
    else $("#ed-status").textContent = "有未保存的修改";
    if (pendingRender) {
      pendingRender = false;
      scheduleRender();
    }
  }
}

/* ------------------------------------------------------------------ 画布覆盖层 */
function renderOverlay() {
  const ov = $("#canvas-overlay");
  ov.innerHTML = "";
  if (!state.theme) return;
  for (const w of state.theme.widgets) ov.append(widgetBox(w));
}

function widgetBox(w) {
  const z = state.zoom;
  const cls = "widget-box" + (w.id === state.selectedId ? " is-selected" : "") + (w.locked ? " is-locked" : "")
    + (w.visible === false ? " is-hidden" : "");
  const box = el("div", { class: cls, "data-id": w.id, title: w.name || LABELS[w.type] });
  box.style.left = `${w.x * z}px`;
  box.style.top = `${w.y * z}px`;
  box.style.width = `${Math.max(4, w.w) * z}px`;
  box.style.height = `${Math.max(4, w.h) * z}px`;
  if (w.rotation) box.style.transform = `rotate(${w.rotation}deg)`;
  if (w.id === state.selectedId) {
    for (const h of ["n", "ne", "e", "se", "s", "sw", "w", "nw"]) box.append(el("div", { class: `handle handle-${h}`, "data-handle": h }));
    box.append(el("div", { class: "handle handle-rotate", "data-handle": "rotate", title: "拖动旋转" }));
  }
  return box;
}

let drag = null;

function bindCanvas() {
  const overlay = $("#canvas-overlay");
  overlay.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    const box = e.target.closest(".widget-box");
    if (!box) {
      select(null);
      return;
    }
    const w = widget(box.dataset.id);
    if (!w) return;
    const handle = (e.target.closest(".handle") || {}).dataset ? e.target.closest(".handle").dataset.handle : "move";
    select(w.id);
    if (w.locked) return;
    pushUndo();
    drag = { id: w.id, handle, px: e.clientX, py: e.clientY, s: { x: w.x, y: w.y, w: w.w, h: w.h, rot: w.rotation || 0 } };
    overlay.setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  overlay.addEventListener("pointermove", (e) => {
    if (drag) applyDrag(e);
  });
  const end = () => {
    if (!drag) return;
    clearGuides();
    drag = null;
    setDirty(true);
    updatePropsGeometry();
    scheduleRender(true);
  };
  overlay.addEventListener("pointerup", end);
  overlay.addEventListener("pointercancel", end);
}

function applyDrag(e) {
  const w = widget(drag.id);
  if (!w) return;
  const s = drag.s;
  const dx = (e.clientX - drag.px) / state.zoom;
  const dy = (e.clientY - drag.py) / state.zoom;
  clearGuides();
  if (drag.handle === "move") {
    let nx = s.x + dx;
    let ny = s.y + dy;
    const sx = snapAxis(nx, w.w, "x", w.id);
    const sy = snapAxis(ny, w.h, "y", w.id);
    if (sx.v !== null) nx = sx.v;
    if (sy.v !== null) ny = sy.v;
    w.x = round1(nx);
    w.y = round1(ny);
    drawGuides(sx.g, sy.g);
  } else if (drag.handle === "rotate") {
    const r = $("#canvas-overlay").getBoundingClientRect();
    const cx = r.left + (s.x + s.w / 2) * state.zoom;
    const cy = r.top + (s.y + s.h / 2) * state.zoom;
    let deg = (Math.atan2(e.clientY - cy, e.clientX - cx) * 180) / Math.PI + 90;
    const m = Math.round(deg / 45) * 45;
    if (Math.abs(deg - m) < 4) deg = m;
    w.rotation = Math.round((((deg + 180) % 360) + 360) % 360 - 180);
  } else {
    resizeWidget(w, s, drag.handle, dx, dy);
  }
  setDirty(true);
  renderOverlay();
  updatePropsGeometry();
  scheduleRender(false);
}

/** 把指针位移换算到控件自己的坐标系再改尺寸,对边保持不动。 */
function resizeWidget(w, s, handle, dx, dy) {
  const rad = (s.rot * Math.PI) / 180;
  const cos = Math.cos(rad);
  const sin = Math.sin(rad);
  const ldx = dx * cos + dy * sin;
  const ldy = -dx * sin + dy * cos;
  const hx = handle.includes("e") ? 1 : handle.includes("w") ? -1 : 0;
  const hy = handle.includes("s") ? 1 : handle.includes("n") ? -1 : 0;
  const nw = hx ? Math.max(4, s.w + hx * ldx) : s.w;
  const nh = hy ? Math.max(4, s.h + hy * ldy) : s.h;
  const dclx = hx ? (hx * (nw - s.w)) / 2 : 0;
  const dcly = hy ? (hy * (nh - s.h)) / 2 : 0;
  const dcx = dclx * cos - dcly * sin;
  const dcy = dclx * sin + dcly * cos;
  const cx = s.x + s.w / 2 + dcx;
  const cy = s.y + s.h / 2 + dcy;
  w.w = round1(nw);
  w.h = round1(nh);
  w.x = round1(cx - w.w / 2);
  w.y = round1(cy - w.h / 2);
}

/* 吸附:画布中线 / 边,以及其它控件的边和中线 */
function snapAxis(pos, size, axis, selfId) {
  const thr = 6 / state.zoom;
  const total = axis === "x" ? W() : H();
  const cands = [
    [total / 2 - size / 2, total / 2],
    [0, 0],
    [total - size, total],
  ];
  for (const o of state.theme.widgets) {
    if (o.id === selfId || o.visible === false) continue;
    const op = axis === "x" ? o.x : o.y;
    const os = axis === "x" ? o.w : o.h;
    cands.push([op, op], [op + os - size, op + os], [op + os / 2 - size / 2, op + os / 2]);
  }
  let best = { v: null, g: null, d: thr };
  for (const [c, g] of cands) {
    const d = Math.abs(pos - c);
    if (d < best.d) best = { v: round1(c), g, d };
  }
  return best;
}

function drawGuides(gx, gy) {
  const ov = $("#canvas-overlay");
  const z = state.zoom;
  if (gx !== null && gx !== undefined) {
    const g = el("div", { class: "snap-guide v" });
    g.style.left = `${gx * z}px`;
    ov.append(g);
  }
  if (gy !== null && gy !== undefined) {
    const g = el("div", { class: "snap-guide h" });
    g.style.top = `${gy * z}px`;
    ov.append(g);
  }
}

function clearGuides() {
  $$(".snap-guide", $("#canvas-overlay")).forEach((n) => n.remove());
}

function select(id) {
  if (state.selectedId === (id || null)) return;
  state.selectedId = id || null;
  renderOverlay();
  renderProps();
  renderLayers();
}

/* ------------------------------------------------------------------ 缩放 */
function setZoom(z) {
  state.zoom = clamp(z, 0.1, 4);
  const shell = $("#canvas-shell");
  shell.style.width = `${W() * state.zoom}px`;
  shell.style.height = `${H() * state.zoom}px`;
  $("#zoom-label").textContent = `${Math.round(state.zoom * 100)}%`;
  renderOverlay();
}

function fitZoom() {
  const area = $("#canvas-area");
  const aw = area.clientWidth - 64;
  const ah = area.clientHeight - 96;
  setZoom(Math.min(aw / W(), ah / H(), 3));
}

/* ------------------------------------------------------------------ 键盘 */
function bindKeys() {
  window.addEventListener("keydown", (e) => {
    const focused = e.target instanceof Element ? e.target.closest("input, textarea, select, [contenteditable=true]") : null;
    if (focused) return;
    const mod = e.ctrlKey || e.metaKey;
    const key = e.key.toLowerCase();
    if (mod && key === "s") {
      e.preventDefault();
      save();
      return;
    }
    if (mod && key === "z") {
      e.preventDefault();
      if (e.shiftKey) redo();
      else undo();
      return;
    }
    if (mod && key === "y") {
      e.preventDefault();
      redo();
      return;
    }
    const w = sel();
    if (!w) return;
    if (e.key === "Escape") {
      select(null);
      return;
    }
    if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      if (!w.locked) removeWidget(w.id);
      return;
    }
    if (mod && key === "d") {
      e.preventDefault();
      duplicateWidget(w.id);
      return;
    }
    const step = e.shiftKey ? 10 : 1;
    let dx = 0;
    let dy = 0;
    if (e.key === "ArrowLeft") dx = -step;
    else if (e.key === "ArrowRight") dx = step;
    else if (e.key === "ArrowUp") dy = -step;
    else if (e.key === "ArrowDown") dy = step;
    else return;
    e.preventDefault();
    if (w.locked) return;
    arm("nudge");
    w.x = round1(w.x + dx);
    w.y = round1(w.y + dy);
    afterChange();
  });
  window.addEventListener("pointerup", () => armed.delete("nudge"));
  window.addEventListener("beforeunload", (e) => {
    if (state.dirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
}

/* ------------------------------------------------------------------ 控件库 */
function renderPalette() {
  const pal = $("#palette");
  pal.innerHTML = "";
  for (const t of state.widgetTypes) {
    const item = el("div", { class: "palette-item", "data-type": t.type, role: "button", tabindex: 0, title: `添加${t.label}(也可以拖到画布上)` });
    item.innerHTML = `${icon(TYPE_ICON[t.type] || "add")}<span>${esc(t.label)}</span>`;
    item.addEventListener("click", () => {
      if (item.dataset.dragged) {
        delete item.dataset.dragged;
        return;
      }
      addWidget(t.type);
    });
    item.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        addWidget(t.type);
      }
    });
    item.addEventListener("pointerdown", (e) => startPaletteDrag(e, t.type, item));
    pal.append(item);
  }
}

function startPaletteDrag(e, type, item) {
  if (e.button !== 0) return;
  const sx = e.clientX;
  const sy = e.clientY;
  let ghost = null;
  const move = (ev) => {
    if (!ghost && Math.hypot(ev.clientX - sx, ev.clientY - sy) > 5) {
      item.dataset.dragged = "1";
      ghost = el("div", { class: "palette-item dragging", html: `${icon(TYPE_ICON[type] || "add")}<span>${esc(LABELS[type])}</span>` });
      ghost.style.cssText = "position:fixed;z-index:2000;pointer-events:none;width:160px;background:var(--flyout-bg-solid);box-shadow:var(--shadow-flyout);";
      document.body.append(ghost);
    }
    if (ghost) {
      ghost.style.left = `${ev.clientX + 8}px`;
      ghost.style.top = `${ev.clientY + 8}px`;
    }
  };
  const up = async (ev) => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    if (!ghost) return;
    ghost.remove();
    const area = $("#canvas-area").getBoundingClientRect();
    const inside = ev.clientX >= area.left && ev.clientX <= area.right && ev.clientY >= area.top && ev.clientY <= area.bottom;
    const r = $("#canvas-overlay").getBoundingClientRect();
    await addWidget(type, inside ? (ev.clientX - r.left) / state.zoom : W() / 2, inside ? (ev.clientY - r.top) / state.zoom : H() / 2);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}

const defaultsCache = {};

async function addWidget(type, cx, cy) {
  try {
    if (!defaultsCache[type]) defaultsCache[type] = await api.get(`/api/widgets/${encodeURIComponent(type)}/default`);
    const w = JSON.parse(JSON.stringify(defaultsCache[type]));
    const n = state.theme.widgets.length % 5;
    w.x = Math.round((cx ?? W() / 2) - w.w / 2) + n * 16;
    w.y = Math.round((cy ?? H() / 2) - w.h / 2) + n * 16;
    w.x = clamp(w.x, 0, Math.max(0, W() - w.w));
    w.y = clamp(w.y, 0, Math.max(0, H() - w.h));
    w.id = uid();
    w.name = "";
    pushUndo();
    state.theme.widgets.push(w);
    state.selectedId = w.id;
    afterChange(true);
  } catch (e) {
    reportError(e, "添加控件失败");
  }
}

function removeWidget(id) {
  pushUndo();
  state.theme.widgets = state.theme.widgets.filter((w) => w.id !== id);
  if (state.selectedId === id) state.selectedId = null;
  afterChange(true);
}

function duplicateWidget(id) {
  const src = widget(id);
  if (!src) return;
  pushUndo();
  const copy = JSON.parse(JSON.stringify(src));
  copy.id = uid();
  copy.x = round1(src.x + 12);
  copy.y = round1(src.y + 12);
  const idx = state.theme.widgets.indexOf(src);
  state.theme.widgets.splice(idx + 1, 0, copy);
  state.selectedId = copy.id;
  afterChange(true);
}

/** dir=1 向上(更靠前一层),-1 向下 */
function moveLayer(dir) {
  const w = sel();
  if (!w) return;
  const arr = state.theme.widgets;
  const i = arr.indexOf(w);
  const j = i + dir;
  if (j < 0 || j >= arr.length) return;
  arm("layer");
  [arr[i], arr[j]] = [arr[j], arr[i]];
  afterChange();
}

/* ------------------------------------------------------------------ 图层 */
function renderLayers() {
  const box = $("#layers");
  box.innerHTML = "";
  const list = [...state.theme.widgets].reverse();      // 上层在前
  if (!list.length) {
    box.append(el("div", { class: "caption text-secondary", style: "padding: 8px 12px;", text: "还没有控件。点击或拖动左侧控件库添加。" }));
    return;
  }
  for (const w of list) {
    const item = el("div", { class: "layer-item" + (w.id === state.selectedId ? " is-selected" : "") + (w.visible === false ? " is-hidden-layer" : ""), "data-id": w.id });
    item.innerHTML = `${icon(TYPE_ICON[w.type] || "add", "layer-icon")}<span class="layer-name" title="双击重命名">${esc(w.name || LABELS[w.type])}</span>`;
    const eye = el("button", { class: "button icon small", type: "button", title: w.visible === false ? "显示" : "隐藏", html: icon(w.visible === false ? "hide" : "view") });
    eye.addEventListener("click", (e) => {
      e.stopPropagation();
      arm("vis:" + w.id);
      w.visible = w.visible === false;
      afterChange();
    });
    const lock = el("button", { class: "button icon small", type: "button", title: w.locked ? "解锁" : "锁定", html: icon(w.locked ? "lock" : "unlock") });
    if (!w.locked) lock.style.opacity = "0.55";
    lock.addEventListener("click", (e) => {
      e.stopPropagation();
      arm("lock:" + w.id);
      w.locked = !w.locked;
      afterChange();
    });
    item.addEventListener("click", () => select(w.id));
    const name = item.querySelector(".layer-name");
    name.addEventListener("dblclick", (e) => {
      e.stopPropagation();
      name.contentEditable = "true";
      name.focus();
      document.execCommand("selectAll", false, null);
    });
    const done = () => {
      name.contentEditable = "false";
      const v = name.textContent.trim();
      if (v !== (w.name || "")) {
        arm("name:" + w.id);
        w.name = v;
        afterChange();
      }
    };
    name.addEventListener("blur", done);
    name.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        name.blur();
      }
      e.stopPropagation();
    });
    item.append(eye, lock);
    box.append(item);
  }
}

/* ------------------------------------------------------------------ 属性面板 */
const ALIGN = [["left", "左对齐"], ["center", "居中"], ["right", "右对齐"]];
const VALIGN = [["top", "靠上"], ["middle", "居中"], ["bottom", "靠下"]];
const FIT = [["cover", "裁剪填满"], ["contain", "完整显示"], ["stretch", "拉伸"]];
const WEIGHTS = [["400", "常规"], ["600", "半粗"], ["700", "粗体"]];
const isGradient = (t) => t.background.type === "gradient";
const isImage = (t) => t.background.type === "image";

const BG_SCHEMA = [
  { title: "画布", rows: [
    { path: "width", label: "宽度", type: "number", min: 16, max: 4096, step: 1 },
    { path: "height", label: "高度", type: "number", min: 16, max: 4096, step: 1 },
  ] },
  { title: "背景", rows: [
    { path: "background.type", label: "类型", type: "select", rerender: true,
      options: [["color", "纯色"], ["gradient", "渐变"], ["image", "图片 / GIF"]] },
    { path: "background.color", label: "颜色", type: "color", show: (t) => t.background.type === "color" },
    { path: "background.gradient.start", label: "起始色", type: "color", show: isGradient },
    { path: "background.gradient.end", label: "结束色", type: "color", show: isGradient },
    { path: "background.gradient.angle", label: "角度", type: "slider", min: 0, max: 360, step: 1, unit: "°", show: isGradient },
    { path: "background.media_id", label: "图片", type: "media", show: isImage },
    { path: "background.fit", label: "适配", type: "select", options: FIT, show: isImage },
  ] },
];

const COMMON_SCHEMA = [
  { title: "布局", rows: [{ type: "geom" }, { path: "rotation", label: "旋转", type: "number", min: -360, max: 360, step: 1 },
                          { path: "opacity", label: "不透明度", type: "slider", min: 0.1, max: 1, step: 0.05 }] },
  { title: "控件", rows: [{ path: "name", label: "名称", type: "text" }, { path: "visible", label: "显示", type: "toggle" },
                          { path: "locked", label: "锁定", type: "toggle" }] },
  { title: "显示条件(可选)", rows: [
    { path: "show_when", label: "仅当文本传感器非空时显示", type: "showWhen", rerender: true },
  ] },
  { title: "动画(可选)", rows: [
    { path: "animate.trigger", label: "触发", type: "animTrigger", rerender: true },
    { path: "animate.fade_in", label: "淡入(秒)", type: "number", min: 0, max: 30, step: 0.1, show: (t) => !!(t.animate && t.animate.trigger) },
    { path: "animate.hold", label: "停留(秒)", type: "number", min: 0, max: 120, step: 0.5, show: (t) => !!(t.animate && t.animate.trigger) },
    { path: "animate.fade_out", label: "淡出(秒)", type: "number", min: 0, max: 30, step: 0.1, show: (t) => !!(t.animate && t.animate.trigger) },
  ] },
];

const FONT_ROW = (path, label = "字体") => ({ path, label, type: "font" });
const COLOR = (path, label, extra = {}) => ({ path, label, type: "color", ...extra });
const SENSOR = { path: "key", label: "传感器", type: "sensor", rerender: true };
const SENSOR_NUM = { ...SENSOR, numericOnly: true };          // 进度条 / 环形仪表只能用数值传感器
const SHOW_VALUE = (t) => !!t.show_value;

const WIDGET_SCHEMA = {
  text: [
    { title: "文本", rows: [
      { path: "text", label: "内容", type: "textarea" }, FONT_ROW("font"), COLOR("color", "颜色"),
      { path: "align", label: "水平", type: "select", options: ALIGN },
      { path: "valign", label: "垂直", type: "select", options: VALIGN },
      { path: "line_spacing", label: "行距", type: "number", min: 0.8, max: 3, step: 0.1 },
    ] },
    { title: "效果", rows: [
      { path: "stroke_width", label: "描边宽度", type: "number", min: 0, max: 12, step: 1 },
      COLOR("stroke_color", "描边颜色"), { path: "shadow", label: "投影", type: "toggle" },
    ] },
  ],
  clock: [
    { title: "时间", rows: [
      { path: "time_format", label: "格式", type: "select", options: [["HH:MM", "时:分"], ["HH:MM:SS", "时:分:秒"]] },
      { path: "show_date", label: "显示日期", type: "toggle", rerender: true },
      { path: "date_format", label: "日期格式", type: "select", show: (t) => t.show_date,
        options: [["M月D日 周X", "M月D日 周X"], ["M月D日", "M月D日"], ["MM-DD", "MM-DD"], ["YYYY-MM-DD", "YYYY-MM-DD"]] },
      FONT_ROW("font", "时间字体"), FONT_ROW("date_font", "日期字体"),
      COLOR("color", "时间颜色"), COLOR("date_color", "日期颜色", { nullable: true, show: (t) => t.show_date }),
      { path: "align", label: "水平", type: "select", options: ALIGN }, { path: "shadow", label: "投影", type: "toggle" },
    ] },
  ],
  sensor: [
    { title: "数据", rows: [
      SENSOR, { path: "label", label: "标题", type: "text", placeholder: "留空则不显示" },
      { path: "decimals", label: "小数位", type: "number", min: 0, max: 4, step: 1, nullable: true, placeholder: "自动" },
      { path: "__unit", label: "单位", type: "unit" },
    ] },
    { title: "外观", rows: [
      FONT_ROW("font"), COLOR("color", "颜色"), { path: "align", label: "水平", type: "select", options: ALIGN },
      FONT_ROW("label_font", "标题字体"), COLOR("label_color", "标题颜色"), { path: "shadow", label: "投影", type: "toggle" },
    ] },
  ],
  progress: [
    { title: "数据", rows: [SENSOR_NUM, { path: "orientation", label: "方向", type: "select", options: [["horizontal", "横向"], ["vertical", "纵向"]] }] },
    { title: "外观", rows: [
      COLOR("fg", "前景"), COLOR("bg", "背景"), { path: "radius", label: "圆角", type: "number", min: 0, max: 200, step: 1 },
      { path: "show_value", label: "显示数值", type: "toggle", rerender: true },
      FONT_ROW("value_font", "数值字体"), COLOR("value_color", "数值颜色"),
    ] },
  ],
  ring: [
    { title: "数据", rows: [SENSOR_NUM, { path: "label", label: "标题", type: "text", placeholder: "留空则不显示" }] },
    { title: "外观", rows: [
      COLOR("fg", "前景"), COLOR("bg", "背景"), { path: "thickness", label: "线宽", type: "number", min: 1, max: 200, step: 1 },
      { path: "start_angle", label: "起始角", type: "number", min: -360, max: 360, step: 1 },
      { path: "sweep", label: "弧度", type: "number", min: 15, max: 360, step: 5 },
      { path: "show_value", label: "显示数值", type: "toggle", rerender: true },
      FONT_ROW("value_font", "数值字体"), COLOR("color", "数值颜色"), FONT_ROW("label_font", "标题字体"), COLOR("label_color", "标题颜色"),
    ] },
  ],
  linechart: [
    { title: "曲线", rows: [{ type: "keys" }] },
    { title: "坐标轴", rows: [
      { path: "window", label: "时间窗", type: "number", min: 5, max: 600, step: 5 },
      { path: "y_min", label: "Y 最小", type: "number", nullable: true, placeholder: "自动" },
      { path: "y_max", label: "Y 最大", type: "number", nullable: true, placeholder: "自动" },
    ] },
    { title: "外观", rows: [
      { path: "fill", label: "填充", type: "toggle" }, { path: "grid", label: "网格", type: "toggle" },
      { path: "line_width", label: "线宽", type: "number", min: 1, max: 12, step: 1 }, COLOR("bg", "背景"),
    ] },
  ],
  cores: [
    { title: "布局", rows: [
      { path: "columns", label: "列数", type: "number", min: 0, max: 32, step: 1, placeholder: "0 = 自动" },
      { path: "gap", label: "间距", type: "number", min: 0, max: 40, step: 1 },
      { path: "show_labels", label: "编号", type: "toggle" },
    ] },
    { title: "颜色", rows: [COLOR("low_color", "低负载"), COLOR("high_color", "高负载"), COLOR("bg", "背景")] },
  ],
  image: [
    { title: "图片", rows: [
      { path: "media_id", label: "图片", type: "media", rerender: true },
      { path: "fit", label: "适配", type: "select", options: FIT },
      { path: "radius", label: "圆角", type: "number", min: 0, max: 400, step: 1 },
    ] },
  ],
  shape: [
    { title: "形状", rows: [
      { path: "shape", label: "类型", type: "select", rerender: true,
        options: [["rect", "矩形"], ["rounded", "圆角矩形"], ["circle", "圆形"], ["line", "线条"]] },
      { path: "radius", label: "圆角", type: "number", min: 0, max: 400, step: 1, show: (t) => t.shape === "rounded" },
      COLOR("fill", "填充"), COLOR("stroke_color", "描边"), { path: "stroke_width", label: "描边宽度", type: "number", min: 0, max: 40, step: 1 },
    ] },
  ],
};

function renderProps() {
  const panel = $("#props");
  panel.innerHTML = "";
  armed.clear();
  const w = sel();
  $("#props-target").textContent = w ? w.name || LABELS[w.type] : "画布";
  const schema = w ? [...COMMON_SCHEMA, ...(WIDGET_SCHEMA[w.type] || [])] : BG_SCHEMA;
  const target = w || state.theme;
  const prefix = w ? w.id : "bg";
  for (const group of schema) {
    const box = el("div", { class: "prop-group" });
    box.append(el("div", { class: "prop-group-title", text: group.title }));
    for (const row of group.rows) {
      if (row.show && !row.show(target)) continue;
      box.append(buildRow(row, target, prefix));
    }
    panel.append(box);
  }
  panel.append(fontDatalist());
  initControls(panel);
  panel.onfocusout = () => armed.clear();
}

function buildRow(spec, target, prefix) {
  const key = `${prefix}:${spec.path || spec.type}`;
  const apply = (value) => {
    if (spec.type === "unit") {
      target.unit = value;
    } else {
      setPath(target, spec.path, value);
    }
    if (spec.path === "width" || spec.path === "height") {
      state.theme.width = clamp(Math.round(state.theme.width), 16, 4096);
      state.theme.height = clamp(Math.round(state.theme.height), 16, 4096);
      setZoom(state.zoom);
    }
    afterChange(!!spec.rerender);
  };
  if (spec.type === "geom") return geomRow(target);
  if (spec.type === "keys") return keysRow(target, key);
  const row = el("div", { class: "prop-row" });
  row.append(el("label", { text: spec.label, title: spec.label }));
  row.append(buildControl(spec, getPath(target, spec.path), apply, key, target));
  return row;
}

function buildControl(spec, value, apply, key, target) {
  const t = spec.type;
  if (t === "text" || t === "textarea") {
    const inp = el(t === "textarea" ? "textarea" : "input", { class: "textbox", type: t === "text" ? "text" : null, value: t === "text" ? value ?? "" : null,
      placeholder: spec.placeholder || null, spellcheck: "false" });
    if (t === "textarea") inp.value = value ?? "";
    inp.addEventListener("focus", () => arm(key));
    inp.addEventListener("input", () => apply(inp.value));
    if (t === "textarea") inp.addEventListener("keydown", (e) => e.stopPropagation());
    return inp;
  }
  if (t === "number") {
    const wrap = el("div", { class: "numberbox" });
    const inp = el("input", { type: "number", min: spec.min, max: spec.max, step: spec.step, value: value ?? "", placeholder: spec.placeholder || null,
      "data-path": spec.path || null });
    const commit = () => {
      let v = inp.value.trim();
      if (v === "") {
        if (!spec.nullable) return;
        apply(null);
        return;
      }
      const n = Number(v);
      if (!Number.isFinite(n)) return;
      apply(Math.min(spec.max, Math.max(spec.min, n)));
    };
    inp.addEventListener("focus", () => arm(key));
    inp.addEventListener("input", commit);
    inp.addEventListener("change", commit);
    wrap.append(inp);
    return wrap;
  }
  if (t === "slider") {
    const wrap = el("div", { class: "slider", "data-unit": spec.unit || "" });
    const inp = el("input", { type: "range", min: spec.min, max: spec.max, step: spec.step, value });
    inp.addEventListener("pointerdown", () => arm(key));
    inp.addEventListener("input", () => apply(Number(inp.value)));
    wrap.append(inp);
    return wrap;
  }
  if (t === "toggle") {
    const lab = el("label", { class: "toggle", title: spec.label });
    const inp = el("input", { type: "checkbox", "aria-label": spec.label });
    inp.checked = !!value;
    inp.addEventListener("change", () => {
      arm(key);
      armed.delete(key);
      apply(inp.checked);
    });
    lab.append(inp, el("span", { class: "toggle-track" }, el("span", { class: "toggle-knob" })));
    return lab;
  }
  if (t === "select") {
    const wrap = el("div", { class: "combobox" });
    const s = el("select", { "aria-label": spec.label });
    for (const [v, label] of spec.options) s.append(el("option", { value: v, text: label }));
    s.value = value ?? "";
    s.addEventListener("change", () => {
      arm(key);
      armed.delete(key);
      apply(s.value);
    });
    wrap.append(s);
    return wrap;
  }
  if (t === "sensor") return sensorSelect(value, (v) => apply(v), key, !!spec.numericOnly);
  if (t === "showWhen") {
    const wrap = el("div", { class: "combobox" });
    const s = el("select", { "aria-label": "显示条件文本传感器" });
    s.append(el("option", { value: "", text: "始终显示" }));
    for (const d of state.sensors) {
      if (d.kind !== "text") continue;
      s.append(el("option", { value: d.key, text: `${d.label}(文本)` }));
    }
    const cur = target.show_when || "";
    if (cur && !Array.from(s.options).some((o) => o.value === cur)) s.append(el("option", { value: cur, text: cur }));
    s.value = cur;
    s.addEventListener("change", () => {
      arm(key);
      armed.delete(key);
      target.show_when = s.value;
      afterChange(true);
    });
    wrap.append(s);
    return wrap;
  }
  if (t === "animTrigger") {
    const wrap = el("div", { class: "combobox" });
    const s = el("select", { "aria-label": "动画触发传感器" });
    s.append(el("option", { value: "", text: "不启用动画" }));
    for (const d of state.sensors) {
      if (d.kind !== "text") continue;
      s.append(el("option", { value: d.key, text: `${d.label}(文本)` }));
    }
    const cur = (target.animate && target.animate.trigger) || "";
    if (cur && !Array.from(s.options).some((o) => o.value === cur)) s.append(el("option", { value: cur, text: cur }));
    s.value = cur;
    s.addEventListener("change", () => {
      arm(key);
      armed.delete(key);
      if (!s.value) target.animate = null;
      else target.animate = { trigger: s.value, fade_in: target.animate?.fade_in ?? 0.6, hold: target.animate?.hold ?? 4.0, fade_out: target.animate?.fade_out ?? 0.8 };
      afterChange(true);
    });
    wrap.append(s);
    return wrap;
  }
  if (t === "unit") {
    const wrap = el("div", { class: "combobox" });
    const s = el("select", { "aria-label": "单位" });
    s.append(el("option", { value: "__auto__", text: "按传感器定义" }), el("option", { value: "__none__", text: "不带单位" }));
    s.value = target.unit === "" ? "__none__" : "__auto__";
    s.addEventListener("change", () => {
      arm(key);
      armed.delete(key);
      apply(s.value === "__none__" ? "" : null);
    });
    wrap.append(s);
    return wrap;
  }
  if (t === "color") return colorField(value, apply, key, !!spec.nullable);
  if (t === "font") return fontField(value || {}, (v) => apply(v), key);
  if (t === "media") return mediaField(value, apply, key);
  return el("span", { text: "?" });
}

function sensorSelect(value, apply, key, numericOnly = false) {
  const wrap = el("div", { class: "combobox" });
  const s = el("select", { "aria-label": "传感器" });
  const groups = {};
  for (const d of state.sensors) {
    if (numericOnly && d.kind === "text") continue;
    (groups[d.group] = groups[d.group] || []).push(d);
  }
  for (const [g, items] of Object.entries(groups)) {
    const og = el("optgroup", { label: GROUP_LABEL[g] || g });
    for (const d of items) {
      const tag = d.kind === "text" ? "文本" : (!d.available ? "不可用" : "");
      og.append(el("option", { value: d.key, text: tag ? `${d.label}(${tag})` : d.label }));
    }
    s.append(og);
  }
  if (value && !Array.from(s.options).some((o) => o.value === value)) {
    s.append(el("option", { value, text: value }));       // 当前值不在列表里(例如插件被禁用):保留显示
  }
  s.value = value || "cpu.usage";
  s.addEventListener("change", () => {
    arm(key);
    armed.delete(key);
    apply(s.value);
  });
  wrap.append(s);
  return wrap;
}

const GROUP_LABEL = { cpu: "处理器", mem: "内存", gpu: "显卡", disk: "磁盘", net: "网络", battery: "电池", plugin: "插件" };

function geomRow(target) {
  const row = el("div", { class: "prop-row" });
  row.append(el("label", { text: "位置尺寸" }));
  const grid = el("div", { class: "prop-grid4" });
  for (const [k, label] of [["x", "X"], ["y", "Y"], ["w", "宽"], ["h", "高"]]) {
    const inp = el("input", { class: "textbox prop-mini", type: "number", step: "1", "aria-label": label, "data-geom": k });
    inp.value = Math.round(target[k] * 10) / 10;
    inp.addEventListener("focus", () => arm("geom:" + k));
    inp.addEventListener("input", () => {
      const v = Number(inp.value);
      if (!Number.isFinite(v)) return;
      target[k] = k === "w" || k === "h" ? Math.max(4, v) : v;
      afterChange();
    });
    inp.addEventListener("keydown", (e) => e.stopPropagation());
    grid.append(inp);
  }
  return el("div", { class: "prop-stack" }, row, grid);
}

function updatePropsGeometry() {
  const w = sel();
  if (!w) return;
  for (const inp of $$("[data-geom]", $("#props"))) {
    if (document.activeElement === inp) continue;
    inp.value = Math.round(w[inp.dataset.geom] * 10) / 10;
  }
  const rot = $('#props input[data-path="rotation"]');
  if (rot && document.activeElement !== rot) rot.value = Math.round(w.rotation || 0);
}

function colorField(value, apply, key, nullable) {
  const wrap = el("div", { class: "color-input" });
  const hex6 = (v) => (/^#[0-9a-f]{6}/i.exec(String(v || "")) || ["#000000"])[0].slice(0, 7);
  const picker = el("input", { type: "color", value: hex6(value), "aria-label": "选择颜色" });
  const txt = el("input", { class: "textbox", value: value ?? "", placeholder: "#RRGGBB", spellcheck: "false" });
  const commit = (v) => {
    apply(v);
    txt.value = v ?? "";
    picker.value = hex6(v);
  };
  picker.addEventListener("input", () => {
    const prev = String(value || "");
    const alpha = /^#[0-9a-f]{8}$/i.test(prev) ? prev.slice(7) : "";
    arm(key);
    value = picker.value + alpha;
    apply(value);
    txt.value = value;
  });
  txt.addEventListener("focus", () => arm(key));
  txt.addEventListener("change", () => {
    let v = txt.value.trim();
    if (!v.startsWith("#")) v = "#" + v;
    if (/^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(v)) commit(v.toLowerCase());
    else txt.value = value ?? "";
  });
  wrap.append(picker, txt);
  if (nullable) {
    const none = el("button", { class: "button subtle", type: "button", text: "自动" });
    none.addEventListener("click", () => {
      arm(key);
      armed.delete(key);
      value = null;
      commit(null);
    });
    wrap.append(none);
  }
  return wrap;
}

function fontField(font, apply, key) {
  const box = el("div", { class: "prop-stack" });
  const fam = el("input", { class: "textbox", list: "font-families", value: font.family || "", placeholder: "字体族", spellcheck: "false" });
  fam.addEventListener("focus", () => arm(key));
  fam.addEventListener("change", () => apply({ ...font, family: fam.value.trim() || "Microsoft YaHei UI" }));
  const row = el("div", { class: "row" });
  const nb = el("div", { class: "numberbox", style: "width: 84px;" });
  const size = el("input", { type: "number", min: 6, max: 400, step: 1, value: font.size ?? 24, "aria-label": "字号" });
  size.addEventListener("focus", () => arm(key));
  size.addEventListener("input", () => {
    const v = Number(size.value);
    if (Number.isFinite(v)) apply({ ...font, size: clamp(Math.round(v), 6, 400) });
  });
  nb.append(size);
  const wb = el("div", { class: "combobox", style: "flex: 1; min-width: 0;" });
  const ws = el("select", { "aria-label": "字重" });
  for (const [v, label] of WEIGHTS) ws.append(el("option", { value: v, text: label }));
  ws.value = String(font.weight ?? 400);
  ws.addEventListener("change", () => {
    arm(key);
    armed.delete(key);
    apply({ ...font, weight: Number(ws.value) });
  });
  wb.append(ws);
  const ital = el("label", { class: "toggle", title: "斜体" });
  const ic = el("input", { type: "checkbox", "aria-label": "斜体" });
  ic.checked = !!font.italic;
  ic.addEventListener("change", () => {
    arm(key);
    armed.delete(key);
    apply({ ...font, italic: ic.checked });
  });
  ital.append(ic, el("span", { class: "toggle-track" }, el("span", { class: "toggle-knob" })));
  row.append(nb, wb, ital);
  box.append(fam, row);
  return box;
}

function fontDatalist() {
  let dl = document.getElementById("font-families");
  if (!dl) {
    dl = el("datalist", { id: "font-families" });
    document.body.append(dl);
  }
  dl.innerHTML = "";
  for (const f of state.fonts) dl.append(el("option", { value: f.family }));
  return el("span");
}

function mediaField(value, apply, key) {
  const wrap = el("div", { class: "media-pick" });
  let mediaId = value || null;
  const file = el("input", { type: "file", accept: "image/*", hidden: true });
  const thumb = el("img", { class: "thumb", alt: "" });
  const name = el("span", { class: "name", text: "未选择图片" });
  const pick = el("button", { class: "button", type: "button", html: `${icon("upload")} 选择` });
  const clear = el("button", { class: "button icon", type: "button", title: "移除", "aria-label": "移除", html: icon("delete") });
  const refresh = () => {
    clear.hidden = !mediaId;
    if (!mediaId) {
      thumb.hidden = true;
      name.textContent = "未选择图片";
      return Promise.resolve();
    }
    thumb.hidden = false;
    thumb.src = `/api/media/${mediaId}/thumb?px=80`;
    name.textContent = "已选择图片";
    return api.get(`/api/media/${mediaId}/info`)
      .then((meta) => {
        name.textContent = `${meta.name}${meta.frames > 1 ? `(${meta.frames} 帧)` : ""}`;
        name.title = name.textContent;
      })
      .catch(() => {
        name.textContent = "图片不存在";
      });
  };
  file.addEventListener("change", async () => {
    const f = file.files && file.files[0];
    if (!f) return;
    pick.disabled = true;
    pick.textContent = "上传中…";
    try {
      const fd = new FormData();
      fd.append("file", f, f.name);
      const meta = await api.form("/api/media", fd);
      arm(key);
      armed.delete(key);
      mediaId = meta.id;
      apply(meta.id);
      await refresh();
    } catch (e) {
      reportError(e, "上传图片失败");
    } finally {
      pick.disabled = false;
      pick.innerHTML = `${icon("upload")} 选择`;
      file.value = "";
    }
  });
  pick.addEventListener("click", () => file.click());
  clear.addEventListener("click", () => {
    arm(key);
    armed.delete(key);
    mediaId = null;
    apply(null);
    refresh();
  });
  wrap.append(file, thumb, name, pick, clear);
  refresh();
  return wrap;
}

function keysRow(target, key) {
  const row = el("div", { class: "prop-row", style: "grid-template-columns: 1fr;" });
  const box = el("div", { class: "prop-stack" });
  const keys = [...(target.keys || [])];
  const colors = [...(target.colors || [])];
  const commit = () => {
    target.keys = keys.filter(Boolean);
    target.colors = colors.slice(0, keys.length);
    afterChange(true);
  };
  keys.forEach((k, i) => {
    const line = el("div", { class: "row" });
    const def = state.sensors.find((d) => d.key === k);
    const c = el("input", { type: "color", value: (colors[i] || DEFAULT_COLORS[i % 4]).slice(0, 7), "aria-label": "曲线颜色",
      style: "width: 28px; height: 24px; padding: 0; border: 1px solid var(--control-stroke-strong); border-radius: 4px; background: transparent; flex: none;" });
    c.addEventListener("input", () => {
      arm(`${key}:c${i}`);
      colors[i] = c.value;
      target.colors = colors.slice();
      afterChange();
    });
    const del = el("button", { class: "button icon small", type: "button", title: "移除", "aria-label": "移除", html: icon("remove") });
    del.addEventListener("click", () => {
      arm(key);
      keys.splice(i, 1);
      colors.splice(i, 1);
      commit();
    });
    line.append(c, el("span", { class: "grow", style: "overflow: hidden; text-overflow: ellipsis; white-space: nowrap;", text: def ? def.label : k }), del);
    box.append(line);
  });
  const addWrap = el("div", { class: "combobox" });
  const add = el("select", { "aria-label": "添加曲线" });
  add.append(el("option", { value: "", text: "添加曲线…" }));
  for (const d of state.sensors) {
    if (d.key === "cpu.cores" || d.kind === "text" || keys.includes(d.key)) continue;
    add.append(el("option", { value: d.key, text: d.available ? d.label : `${d.label}(不可用)` }));
  }
  add.addEventListener("change", () => {
    if (!add.value) return;
    arm(key);
    armed.delete(key);
    keys.push(add.value);
    colors.push(DEFAULT_COLORS[keys.length % 4]);
    commit();
  });
  addWrap.append(add);
  box.append(addWrap);
  row.append(box);
  return row;
}

/* ------------------------------------------------------------------ 保存 / 应用 / 导入导出 */
function adopt(saved) {
  state.theme = JSON.parse(JSON.stringify(saved));
  state.theme.builtin = false;
  state.originalId = saved.id;
  state.undo = [];
  state.redo = [];
  fixSelection();
  $("#ed-name").value = state.theme.name || "";
  $("#editor-nosave").hidden = true;
  setDirty(false);
  history.replaceState(null, "", `/editor?theme=${encodeURIComponent(saved.id)}`);
  updateSizeBadge();
  setZoom(state.zoom);
  renderOverlay();
  renderProps();
  renderLayers();
  updateUndoButtons();
  scheduleRender(true);
}

async function save() {
  if (!state.theme) return false;
  state.theme.name = $("#ed-name").value.trim() || "未命名主题";
  try {
    let saved;
    if (state.originalId) saved = await api.put(`/api/themes/${encodeURIComponent(state.originalId)}`, state.theme);
    else saved = await api.post("/api/themes", { theme: state.theme });
    adopt(saved);
    toast({ severity: "success", message: `已保存「${saved.name}」` });
    return true;
  } catch (e) {
    reportError(e, "保存失败");
    return false;
  }
}

async function saveAs() {
  const input = el("input", { class: "textbox", value: `${state.theme.name || "未命名主题"} 副本` });
  const res = await showDialog({ title: "另存为", content: el("div", { class: "field" }, el("label", { class: "field-label", text: "主题名称" }), input),
    buttons: [{ text: "保存", value: "ok", kind: "accent" }, { text: "取消", value: "" }] });
  if (res !== "ok") return;
  state.theme.name = input.value.trim() || "未命名主题";
  try {
    const saved = await api.post("/api/themes", { theme: state.theme });
    adopt(saved);
    toast({ severity: "success", message: `已另存为「${saved.name}」` });
  } catch (e) {
    reportError(e, "另存失败");
  }
}

async function applyToScreen() {
  try {
    state.device = await api.get("/api/device");
  } catch (e) {
    reportError(e);
    return;
  }
  const size = state.device && state.device.size;
  if (!size) {
    toast({ severity: "caution", title: "还没有连接屏幕", message: "请先在「设备」页连接屏幕,再应用主题。" });
    return;
  }
  if (size[0] !== W() || size[1] !== H()) {
    const ok = await confirmDialog({ title: "尺寸不一致",
      content: `<p>主题是 ${W()} × ${H()},屏幕是 ${size[0]} × ${size[1]}。应用时会整体缩放到屏幕分辨率。</p>`, primaryText: "继续" });
    if (!ok) return;
  }
  if (state.dirty || !state.originalId || state.theme.builtin) {
    if (!(await save())) return;
  }
  try {
    await api.post("/api/stream/theme", { theme_id: state.originalId });
    toast({ severity: "success", message: "主题已应用到屏幕" });
  } catch (e) {
    reportError(e, "应用失败");
  }
}

function exportTheme() {
  const data = { ...JSON.parse(JSON.stringify(state.theme)), name: $("#ed-name").value.trim() || "未命名主题" };
  delete data.id;
  delete data.builtin;
  delete data.updated_at;
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const a = el("a", { href: URL.createObjectURL(blob), download: `${data.name}.json` });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function importTheme(file) {
  const reader = new FileReader();
  reader.onload = () => {
    try {
      const data = JSON.parse(String(reader.result));
      if (!data || typeof data !== "object" || !Array.isArray(data.widgets)) throw new Error("缺少 widgets 列表");
      pushUndo();
      state.theme = { ...state.theme, ...data, id: uid(), builtin: false, updated_at: 0,
        width: clamp(Math.round(data.width) || 480, 16, 4096), height: clamp(Math.round(data.height) || 480, 16, 4096) };
      state.originalId = null;
      $("#ed-name").value = state.theme.name || "导入的主题";
      $("#editor-nosave").hidden = true;
      fixSelection();
      setZoom(state.zoom);
      afterChange(true);
      toast({ severity: "success", message: "主题已载入(尚未保存)" });
    } catch (e) {
      reportError(e, "导入失败:不是有效的主题文件");
    }
  };
  reader.readAsText(file, "utf-8");
}

/* ------------------------------------------------------------------ 启动 */
function bindToolbar() {
  $("#ed-save").addEventListener("click", save);
  $("#ed-saveas").addEventListener("click", saveAs);
  $("#ed-apply").addEventListener("click", applyToScreen);
  $("#ed-export").addEventListener("click", exportTheme);
  $("#ed-import").addEventListener("click", () => $("#ed-import-file").click());
  $("#ed-import-file").addEventListener("change", (e) => {
    const f = e.target.files && e.target.files[0];
    if (f) importTheme(f);
    e.target.value = "";
  });
  $("#ed-undo").addEventListener("click", undo);
  $("#ed-redo").addEventListener("click", redo);
  $("#zoom-in").addEventListener("click", () => setZoom(state.zoom * 1.2));
  $("#zoom-out").addEventListener("click", () => setZoom(state.zoom / 1.2));
  $("#zoom-fit").addEventListener("click", fitZoom);
  $("#layer-up").addEventListener("click", () => moveLayer(1));
  $("#layer-down").addEventListener("click", () => moveLayer(-1));
  $("#layer-delete").addEventListener("click", () => {
    const w = sel();
    if (w && !w.locked) removeWidget(w.id);
  });
  $("#ed-live").addEventListener("change", (e) => {
    state.live = e.target.checked;
    scheduleRender(true);
  });
  const name = $("#ed-name");
  name.addEventListener("focus", () => arm("theme-name"));
  name.addEventListener("input", () => {
    state.theme.name = name.value;
    setDirty(true);
    $("#ed-status").textContent = "有未保存的修改";
  });
  name.addEventListener("keydown", (e) => e.stopPropagation());
  window.addEventListener("resize", () => {
    if (!state.theme) return;
    setZoom(state.zoom);
  });
  const area = $("#canvas-area");
  area.addEventListener("dragover", (e) => e.preventDefault());
  area.addEventListener("drop", (e) => {
    e.preventDefault();
    const f = e.dataTransfer.files && e.dataTransfer.files[0];
    if (f && state.selectedId && sel() && sel().type === "image") {
      const fd = new FormData();
      fd.append("file", f, f.name);
      api.form("/api/media", fd).then((meta) => {
        const w = sel();
        arm(w.id + ":media_id");
        w.media_id = meta.id;
        afterChange(true);
      }).catch((err) => reportError(err, "上传图片失败"));
    }
  });
}

async function load() {
  const params = new URLSearchParams(location.search);
  const id = params.get("theme");
  const [sensors, themes, device] = await Promise.all([
    api.get("/api/sensors"), api.get("/api/themes"), api.get("/api/device").catch(() => null),
  ]);
  state.sensors = sensors.items;
  state.widgetTypes = themes.widgetTypes;
  state.device = device;
  if (id) {
    const theme = await api.get(`/api/themes/${encodeURIComponent(id)}`);
    const wasBuiltin = !!theme.builtin;
    state.theme = theme;
    state.theme.builtin = false;
    state.originalId = theme.id;
    $("#editor-nosave").hidden = !wasBuiltin;
  } else {
    const size = device && device.size ? device.size : [480, 480];
    state.theme = { id: uid(), name: "未命名主题", width: size[0], height: size[1],
      background: { type: "gradient", color: "#0B1020", gradient: { start: "#1B2A4A", end: "#0B1020", angle: 135 }, media_id: null, fit: "cover" },
      widgets: [], builtin: false, updated_at: 0 };
    state.originalId = null;
    $("#editor-nosave").hidden = true;
    setDirty(true);
  }
  $("#ed-name").value = state.theme.name || "";
  updateSizeBadge();
  renderPalette();
  setZoom(1);
  renderOverlay();
  renderProps();
  renderLayers();
  updateUndoButtons();
  requestAnimationFrame(() => {
    fitZoom();
    scheduleRender(true);
  });
  api.get("/api/fonts").then((r) => {
    state.fonts = r.items;
    fontDatalist();
  }).catch(() => {});
}

subscribe({
  device(data) {
    state.device = data;
  },
  log(entry) {
    if (entry && entry.level === "error") toast({ severity: "critical", message: entry.message });
  },
});

bindCanvas();
bindKeys();
bindToolbar();
updateUndoButtons();
window.__llkEditor = state;          // 调试用:控制台里可以直接查看编辑器状态
load().catch((e) => reportError(e, "打开编辑器失败"));
