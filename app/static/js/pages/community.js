/* 主题社区页:在线社区索引浏览/导入 + 本地分享码/主题文件分享 */
import { api } from "../api.js";
import { $, el, esc, icon, reportError, toast } from "../winui.js";

let currentUrl = "";
let shareBundle = null;
let shareFilename = "theme.llktheme.json";

/* ------------------------------------------------------------------ 在线社区 */
function showCommunityError(message) {
  $("#community-error").hidden = !message;
  $("#community-error-msg").textContent = message || "";
}

function renderCommunity(data, mode = "list", message = "") {
  const grid = $("#community-grid");
  grid.innerHTML = "";
  const empty = $("#community-empty");
  const title = $("#community-empty-title");
  const desc = $("#community-empty-desc");
  if (mode === "loading") {
    empty.hidden = false;
    title.innerHTML = '<span class="row-12"><span class="progressring small"></span>正在读取主题社区…</span>';
    desc.textContent = currentUrl;
    return;
  }
  if (mode === "error") {
    empty.hidden = false;
    title.textContent = "无法读取主题社区";
    desc.textContent = message || "";
    return;
  }
  if (!data) {
    empty.hidden = false;
    title.textContent = "还没有配置主题社区";
    desc.textContent = "填写上面的索引地址并点「保存并刷新」,这里会列出社区分享的主题。";
    return;
  }
  if (!data.items.length) {
    empty.hidden = false;
    title.textContent = "主题社区里还没有主题";
    desc.textContent = `索引地址:${data.url}`;
    return;
  }
  empty.hidden = true;
  for (const it of data.items) grid.append(communityCard(it, data.url));
}

function communityCard(it, indexUrl) {
  const card = el("div", { class: "card theme-card community-card", "data-id": it.id });
  const tags = (it.tags || []).map((t) => `<span class="chip">${esc(t)}</span>`).join("");
  const size = it.width && it.height ? `${it.width}×${it.height}` : "";
  card.innerHTML = `
    <div class="theme-thumb"><img src="${esc(it.thumbUrl)}" alt="${esc(it.name)}" loading="lazy"></div>
    <div class="theme-card-top">
      <span class="theme-name" title="${esc(it.name)}">${esc(it.name)}</span>
      ${size ? `<span class="theme-size">${esc(size)}</span>` : ""}
    </div>
    <div class="community-author">${it.author ? `作者:${esc(it.author)}` : "佚名"}</div>
    ${it.description ? `<div class="community-desc" title="${esc(it.description)}">${esc(it.description)}</div>` : ""}
    ${tags ? `<div class="plugin-chips">${tags}</div>` : ""}
    <div class="theme-card-actions"></div>`;
  const actions = card.querySelector(".theme-card-actions");
  const btn = el("button", { class: "button accent", type: "button", html: `${icon("E898")} 导入` });
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    btn.textContent = "正在导入…";
    showCommunityError("");
    try {
      const res = await api.post("/api/community/import", { id: it.id, url: indexUrl });
      const name = res.theme ? res.theme.name : it.name;
      toast({ severity: "success", title: `已导入主题「${name}」`, message: "可以在「设备控制 → 主题」里应用它。" });
      btn.disabled = false;
      btn.innerHTML = `${icon("E898")} 导入`;
      await loadShareThemes(name);
    } catch (e) {
      reportError(e, "导入失败");
      btn.disabled = false;
      btn.innerHTML = `${icon("E898")} 导入`;
    }
  });
  actions.append(btn);
  return card;
}

async function loadCommunity(url) {
  currentUrl = (url || "").trim();
  showCommunityError("");
  if (!currentUrl) {
    renderCommunity(null);
    return;
  }
  renderCommunity(null, "loading");
  try {
    const data = await api.get(`/api/community?url=${encodeURIComponent(currentUrl)}`);
    renderCommunity(data);
  } catch (e) {
    showCommunityError(e.message || String(e));
    renderCommunity(null, "error", e.message);
  }
}

/* ------------------------------------------------------------------ 分享我的主题 */
async function loadShareThemes(selectName) {
  const sel = $("#share-theme");
  try {
    const data = await api.get("/api/themes");
    const prev = sel.value;
    sel.innerHTML = "";
    if (!data.items.length) {
      sel.append(el("option", { value: "", text: "还没有主题" }));
      return;
    }
    for (const t of data.items) {
      const label = `${t.name}${t.builtin ? "(内置,会导出副本)" : ""} · ${t.width}×${t.height}`;
      sel.append(el("option", { value: t.id, text: label }));
    }
    const want = selectName ? data.items.find((t) => t.name === selectName) : null;
    if (want) sel.value = want.id;
    else if (prev && data.items.some((t) => t.id === prev)) sel.value = prev;
  } catch (e) {
    sel.innerHTML = '<option value="">读取主题失败</option>';
  }
}

async function generateShare() {
  const id = $("#share-theme").value;
  if (!id) {
    toast({ severity: "caution", message: "先选择一个要分享的主题。" });
    return;
  }
  const btn = $("#share-generate");
  btn.disabled = true;
  const old = btn.innerHTML;
  btn.innerHTML = '<span class="progressring small"></span> 正在生成…';
  try {
    const res = await api.post("/api/community/share", { theme_id: id });
    shareBundle = res.bundle;
    shareFilename = res.filename || "theme.llktheme.json";
    const code = res.code || "";
    $("#share-code").value = code;
    $("#share-result").hidden = false;
    const mediaCount = (res.bundle && res.bundle.media ? res.bundle.media.length : 0);
    $("#share-info").textContent = `分享码 ${code.length.toLocaleString("zh-CN")} 个字符${mediaCount ? `,含 ${mediaCount} 张图片` : ""}${code.length > 200000 ? " —— 比较长,建议用「下载主题文件」分享" : ""}`;
  } catch (e) {
    reportError(e, "生成分享码失败");
  } finally {
    btn.disabled = false;
    btn.innerHTML = old;
  }
}

async function copyShare() {
  const box = $("#share-code");
  const text = box.value;
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    toast({ severity: "success", message: "分享码已复制到剪贴板" });
  } catch {
    box.focus();
    box.select();
    const ok = document.execCommand && document.execCommand("copy");
    toast({ severity: ok ? "success" : "caution", message: ok ? "分享码已复制到剪贴板" : "复制失败,请手动全选复制" });
  }
}

function downloadShare() {
  if (!shareBundle) return;
  const blob = new Blob([JSON.stringify(shareBundle, null, 2)], { type: "application/json" });
  const a = el("a", { href: URL.createObjectURL(blob), download: shareFilename });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/* ------------------------------------------------------------------ 导入分享 */
async function importFromCode() {
  const text = $("#import-code").value.trim();
  if (!text) {
    toast({ severity: "caution", message: "请先粘贴分享码或主题包 JSON。" });
    return;
  }
  const btn = $("#import-code-btn");
  btn.disabled = true;
  showCommunityError("");
  try {
    let body;
    if (text.startsWith("{")) {
      let bundle;
      try {
        bundle = JSON.parse(text);
      } catch {
        throw new Error("粘贴的内容不是有效的 JSON。");
      }
      body = { bundle };
    } else {
      body = { code: text };
    }
    const res = await api.post("/api/community/import-share", body);
    const name = res.theme ? res.theme.name : "主题";
    toast({ severity: "success", title: `已导入主题「${name}」`, message: "可以在「设备控制 → 主题」里应用它。" });
    $("#import-code").value = "";
    await loadShareThemes(name);
  } catch (e) {
    reportError(e, "导入失败");
  } finally {
    btn.disabled = false;
  }
}

async function importFromFile(file) {
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file, file.name);
  try {
    const res = await api.form("/api/community/import-file", fd);
    const name = res.theme ? res.theme.name : "主题";
    toast({ severity: "success", title: `已导入主题「${name}」`, message: "可以在「设备控制 → 主题」里应用它。" });
    await loadShareThemes(name);
  } catch (e) {
    reportError(e, "导入失败");
  }
}

/* ------------------------------------------------------------------ 启动 */
function bind() {
  $("#community-save").addEventListener("click", async () => {
    const url = $("#community-url").value.trim();
    try {
      await api.put("/api/settings", { community_index_url: url });
      toast({ severity: "success", message: url ? "已保存主题社区索引地址" : "已清空主题社区索引地址" });
      await loadCommunity(url);
    } catch (e) {
      reportError(e, "保存失败");
    }
  });
  $("#community-url").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      $("#community-save").click();
    }
  });
  $("#btn-community-refresh").addEventListener("click", async () => {
    try {
      const s = await api.get("/api/settings");
      const url = currentUrl || (s.settings && s.settings.community_index_url) || "";
      $("#community-url").value = url;
      await loadCommunity(url);
      await loadShareThemes();
    } catch (e) {
      reportError(e, "刷新失败");
    }
  });
  $("#share-generate").addEventListener("click", generateShare);
  $("#share-copy").addEventListener("click", copyShare);
  $("#share-download").addEventListener("click", downloadShare);
  $("#import-code-btn").addEventListener("click", importFromCode);
  const fileInput = $("#import-file");
  $("#import-file-btn").addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", async () => {
    const file = fileInput.files && fileInput.files[0];
    fileInput.value = "";
    await importFromFile(file);
  });
}

async function boot() {
  bind();
  try {
    const s = await api.get("/api/settings");
    const url = (s.settings && s.settings.community_index_url) || "";
    $("#community-url").value = url;
    renderCommunity(null);
    if (url) await loadCommunity(url);
    await loadShareThemes();
  } catch (e) {
    reportError(e, "打开主题社区失败");
  }
}

boot();
