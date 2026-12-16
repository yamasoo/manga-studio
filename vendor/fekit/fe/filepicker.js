/* fekit filepicker.js — 本機檔案／資料夾選擇對話框（唯讀 GET /api/fs/list）。
 * 用法：const p = await FE.filepicker.open({ mode: "dir" | "file", exts: [".txt"], title, start });
 * 回傳選取的路徑字串；取消回傳 null。載入時需要 core.js。 */
(function () {
  "use strict";

  const FE = window.FE;
  if (!FE) throw new Error("fekit：filepicker.js 要在 core.js 之後載入");
  if (FE.filepicker) {
    console.warn("fekit：filepicker.js 被載入了兩次，第二次已略過");
    return;
  }

  const { h } = FE;
  const DEFAULT_TITLES = { dir: "選擇資料夾", file: "選擇檔案" };

  function normalizeExts(value) {
    const list = Array.isArray(value) ? value : String(value || "").split(",");
    return list.map((item) => String(item || "").trim()).filter(Boolean);
  }

  function samePath(a, b) {
    const norm = (value) => String(value || "").replace(/[\\/]+$/, "").toLowerCase();
    return norm(a) === norm(b);
  }

  function open(opts) {
    const o = opts || {};
    const mode = o.mode === "file" ? "file" : "dir";
    const exts = normalizeExts(o.exts);
    let data = { path: "", parent: null, home: "", roots: [], entries: [] };
    let selected = "";
    let seq = 0;
    let fallbackUsed = false;
    let closeModal = null;

    const pathInput = h("input", {
      type: "text",
      style: "flex:1;min-width:0",
      placeholder: "輸入完整路徑後按 Enter",
      "aria-label": "路徑",
      spellcheck: "false",
      "data-autofocus": "",
    });
    const statusEl = h("div", { class: "muted", style: "min-height:1.2rem" });
    const listEl = h("div", {
      style: "display:flex;flex-direction:column;gap:2px;max-height:50vh;min-height:8rem;overflow:auto;border:1px solid var(--line,#ddd);border-radius:6px;padding:4px",
    });
    const rootsEl = h("div", { style: "display:flex;align-items:center;gap:6px;flex-wrap:wrap" });
    const upBtn = h("button", { type: "button", class: "btn btn-sm" }, "↑ 上一層");
    upBtn.addEventListener("click", () => { if (data.parent) load(data.parent); });
    upBtn.disabled = true;

    function setStatus(text, isError) {
      statusEl.textContent = text || "";
      statusEl.style.color = isError ? "var(--err,#b91c1c)" : "";
    }

    function choose(entry) {
      if (entry.is_dir) { load(entry.path); return; }
      selected = entry.path;
      setStatus("");
      renderList();
    }

    function confirmSelection() {
      if (!closeModal) return;
      if (mode === "dir") {
        if (!data.path) { setStatus("資料夾還沒載入完成", true); return; }
        closeModal(data.path);
        return;
      }
      if (!selected) { setStatus("請先選一個檔案", true); return; }
      closeModal(selected);
    }

    function entryRow(entry) {
      const isDir = !!entry.is_dir;
      const active = !isDir && selected === entry.path;
      return h("button", {
        type: "button",
        title: entry.path,
        class: "btn btn-ghost btn-sm",
        style: "display:flex;align-items:center;gap:8px;width:100%;justify-content:flex-start;text-align:left;font-weight:400;min-height:0;padding:4px 8px" +
          (active ? ";background:var(--accent-soft,#e8eefc);border-color:var(--accent,#4c6ef5)" : ""),
        onclick: () => choose(entry),
        ondblclick: () => {
          if (!isDir) {
            selected = entry.path;
            confirmSelection();
          }
        },
      },
      h("span", { "aria-hidden": "true" }, isDir ? "📁" : "📄"),
      h("span", { style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, entry.name));
    }

    function renderList() {
      const entries = data.entries || [];
      if (!entries.length) {
        listEl.replaceChildren(h("div", { class: "muted", style: "padding:8px" },
          mode === "file" ? "這個資料夾沒有子資料夾或符合的檔案。" : "這個資料夾沒有子資料夾。"));
        return;
      }
      listEl.replaceChildren(...entries.map(entryRow));
    }

    function renderRoots() {
      const nodes = [];
      if (data.home) {
        nodes.push(h("button", { type: "button", class: "btn btn-sm", onclick: () => load(data.home) }, "主資料夾"));
      }
      const roots = data.roots || [];
      if (roots.length) {
        nodes.push(h("span", { class: "muted" }, "位置："));
        for (const root of roots) {
          nodes.push(h("button", {
            type: "button",
            class: "btn btn-sm" + (samePath(root, data.path) ? " btn-primary" : ""),
            title: root,
            onclick: () => load(root),
          }, root));
        }
      }
      rootsEl.replaceChildren(...nodes);
    }

    function renderCount() {
      const entries = data.entries || [];
      const dirs = entries.filter((item) => item.is_dir).length;
      const files = entries.length - dirs;
      if (mode === "file") setStatus(dirs + " 個資料夾、" + files + " 個檔案");
      else setStatus(dirs + " 個資料夾");
    }

    async function load(path) {
      const mine = ++seq;
      const asked = String(path || "");
      selected = "";
      setStatus("載入中…");
      listEl.replaceChildren();
      try {
        const res = await FE.api("/api/fs/list", {
          query: { path: asked, mode, exts: exts.join(",") },
        });
        if (mine !== seq) return;
        data = Object.assign({ path: "", parent: null, home: "", roots: [], entries: [] }, res || {});
        if (!Array.isArray(data.entries)) data.entries = [];
        pathInput.value = data.path || "";
        upBtn.disabled = !data.parent;
        renderRoots();
        renderList();
        renderCount();
      } catch (err) {
        if (mine !== seq) return;
        if (!fallbackUsed && asked) {
          fallbackUsed = true;
          load("");
          return;
        }
        pathInput.value = asked;
        setStatus((err && err.message) || String(err), true);
        listEl.replaceChildren();
      }
    }

    const goBtn = h("button", {
      type: "button",
      class: "btn btn-sm",
      onclick: () => load(pathInput.value.trim()),
    }, "前往");
    pathInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        load(pathInput.value.trim());
      }
    });

    const close = FE.modal({
      title: o.title || DEFAULT_TITLES[mode],
      wide: true,
      body: h("div", { style: "display:flex;flex-direction:column;gap:8px" },
        h("div", { style: "display:flex;gap:6px;align-items:center" }, pathInput, goBtn),
        h("div", { style: "display:flex;gap:6px;align-items:center;flex-wrap:wrap" }, upBtn, rootsEl),
        statusEl,
        listEl),
      foot: (done) => [
        h("button", { class: "btn", type: "button", onclick: () => done(null) }, "取消"),
        h("button", {
          class: "btn btn-primary",
          type: "button",
          onclick: () => confirmSelection(),
        }, mode === "dir" ? "選擇此資料夾" : "選擇檔案"),
      ],
    });
    closeModal = close;
    load(o.start || "");
    return close.closed.then((value) => (typeof value === "string" && value ? value : null));
  }

  FE.filepicker = { open };
})();
