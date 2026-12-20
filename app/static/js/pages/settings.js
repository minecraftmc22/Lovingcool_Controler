/* 设置页:所有控件用 data-setting 绑到设置项,改动即保存 */
import { api } from "../api.js";
import { $, $$, applyAccent, confirmDialog, initControls, reportError, setTheme, toast } from "../winui.js";

let meta = null;

function read(input) {
  if (input.type === "checkbox") return input.checked;
  if (input.type === "number" || input.type === "range") return Number(input.value);
  return input.value;
}

function write(input, value) {
  if (input.type === "checkbox") input.checked = !!value;
  else input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

async function save(patch) {
  try {
    const res = await api.put("/api/settings", patch);
    return res.settings;
  } catch (e) {
    reportError(e, "保存设置失败");
    return null;
  }
}

function debounce(fn, ms) {
  let t = 0;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

function sideEffect(input) {
  const key = input.dataset.setting;
  const value = read(input);
  if (key === "theme_mode") setTheme(value);
  if (key === "apply_light_on_connect") syncLight(value);
}

function syncLight(on) {
  const box = document.querySelector('[data-setting="light_on_connect"]');
  if (box) box.disabled = !on;
}

function bind() {
  for (const input of $$("[data-setting]")) {
    const key = input.dataset.setting;
    const send = debounce(() => save({ [key]: read(input) }), input.tagName === "SELECT" || input.type === "checkbox" ? 0 : 350);
    input.addEventListener("change", () => {
      sideEffect(input);
      send();
    });
    if (input.type === "range" || input.type === "number") input.addEventListener("input", send);
  }
}

function renderSwatches(settings) {
  const box = $("#accent-swatches");
  box.innerHTML = "";
  const current = (settings.accent || "#0078D4").toLowerCase();
  const known = meta.accents.some((a) => a.color.toLowerCase() === current);
  for (const a of meta.accents) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `swatch${a.color.toLowerCase() === current ? " is-selected" : ""}`;
    b.style.background = a.color;
    b.title = a.color;
    b.setAttribute("aria-label", `强调色 ${a.color}`);
    b.addEventListener("click", () => {
      applyAccent(a.color);
      save({ accent: a.color });
      renderSwatches({ accent: a.color });
    });
    box.append(b);
  }
  const custom = document.createElement("label");
  custom.className = `swatch${known ? "" : " is-selected"}`;
  custom.style.background = known ? "transparent" : current;
  custom.title = "自定义颜色";
  custom.innerHTML = `<input type="color" value="${known ? "#0078D4" : current}" aria-label="自定义强调色"><span style="position:absolute;inset:0;display:grid;place-items:center;color:${known ? "var(--text-primary)" : "#fff"};text-shadow:0 0 3px rgba(0,0,0,.6)">${"\uE70F"}</span>`;
  custom.style.fontFamily = "var(--icon-font)";
  const picker = custom.querySelector("input");
  picker.addEventListener("change", () => {
    applyAccent(picker.value);
    save({ accent: picker.value });
    renderSwatches({ accent: picker.value });
  });
  box.append(custom);
}

async function load() {
  const data = await api.get("/api/settings");
  meta = data.meta;
  for (const input of $$("[data-setting]")) write(input, data.settings[input.dataset.setting]);
  syncLight(data.settings.apply_light_on_connect);
  renderSwatches(data.settings);
  applyAccent(data.settings.accent);
  initControls(document);
}

function boot() {
  bind();
  load().catch((e) => reportError(e, "读取设置失败"));
  $("#btn-reset").addEventListener("click", async () => {
    const ok = await confirmDialog({
      title: "重置设置?",
      content: "<p>所有设置项恢复为默认值(不影响已保存的主题和媒体)。</p>",
      primaryText: "重置",
    });
    if (!ok || !meta) return;
    const defaults = meta.defaults;
    if (!defaults) return;
    const res = await save(defaults);
    if (res) {
      setTheme(res.theme_mode);
      applyAccent(res.accent);
      await load();
      toast({ severity: "success", message: "设置已重置" });
    }
  });
}

boot();
