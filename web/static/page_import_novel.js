// 獨立「匯入小說」頁（#/import-novel）：針對小說轉漫（t2c）整本 .txt/.md/.docx 預覽切章並建專案
(function () {
  "use strict";

  const { h } = FE;

  PAGES["import-novel"] = async (ctx) => {
    CS.setProject("", "");
    ctx.crumbs([{ label: "匯入小說" }]);

    const projRes = await FE.api("/api/projects");
    if (ctx.active && !ctx.active()) return;
    const existing = projRes.projects || [];

    const fileInput = h("input", { type: "file", multiple: true, accept: ".txt,.md,.docx" });
    const targetSel = h(
      "select",
      { onchange: () => { titleRow.style.display = targetSel.value === "__new__" ? "" : "none"; } },
      h("option", { value: "__new__" }, "新建專案"),
      ...existing.map((p) => h("option", { value: p.id }, "匯入至既有專案：" + p.title)),
    );
    const titleIn = h("input", { type: "text", placeholder: "例如：屋頂的便當" });
    const titleRow = CS.field("作品名稱（新建專案時使用）", titleIn);
    const styleSel = h(
      "select",
      {},
      h("option", { value: "jp_bw" }, "日式黑白頁漫"),
      h("option", { value: "jp_color" }, "日式彩色頁漫"),
      h("option", { value: "us_color" }, "美式著色"),
    );
    const modeSel = h(
      "select",
      {},
      h("option", { value: "chapter" }, "自動偵測章節標題（第X章 / Chapter N / 楔子）"),
      h("option", { value: "markdown" }, "依 Markdown 標題（# 標題）切章"),
    );
    const conflictSel = h(
      "select",
      {},
      h("option", { value: "skip" }, "既有章節：略過（預設）"),
      h("option", { value: "overwrite" }, "既有章節：備份後覆蓋"),
      h("option", { value: "append" }, "既有章節：接在後面"),
    );

    const previewBox = h("div", { class: "cs-sub" }, "選擇 .txt / .md / .docx 後可先按「預覽切章」（預覽不寫檔）。");

    async function ensureProject() {
      let pid = targetSel.value;
      if (pid === "__new__") {
        const autoTitle = titleIn.value.trim()
          || (fileInput.files && fileInput.files[0] ? fileInput.files[0].name.replace(/\.[^.]+$/, "") : "未命名小說轉漫");
        const created = await FE.api("/api/projects", {
          method: "POST",
          body: { title: autoTitle, kind: "novel", style: styleSel.value, reading: "rtl" },
        });
        pid = created.project.id;
      }
      return pid;
    }

    const previewBtn = h("button", {
      class: "btn",
      type: "button",
      onclick: async () => {
        if (!fileInput.files || !fileInput.files.length) { CS.toast("請先選擇 .txt / .md / .docx", "warn"); return; }
        // 若選既有專案就用它的 id 預覽，否則暫時提示直接匯入或先建專案
        const pid = targetSel.value !== "__new__" ? targetSel.value : (existing[0] ? existing[0].id : "");
        if (!pid) {
          previewBox.textContent = "已選 " + fileInput.files.length + " 個檔案，按「建立並匯入切章」即可自動切章。";
          return;
        }
        const fd = new FormData();
        for (const f of fileInput.files) fd.append("files", f);
        const res = await FE.api(
          "/api/projects/" + encodeURIComponent(pid) + "/source/novel-import?preview_only=true&mode=" + encodeURIComponent(modeSel.value) + "&conflict=" + encodeURIComponent(conflictSel.value),
          { method: "POST", body: fd },
        );
        const chs = res.chapters || [];
        previewBox.textContent = "預覽切出 " + chs.length + " 章：" + chs.slice(0, 8).map((c) => "第" + c.no + "章「" + (c.title || "") + "」(" + c.chars + "字)").join("、") + (chs.length > 8 ? "…" : "");
      },
    }, "預覽切章");

    const commitBtn = h("button", {
      class: "btn btn-primary",
      type: "button",
      onclick: async () => {
        if (!fileInput.files || !fileInput.files.length) { CS.toast("請先選擇 .txt / .md / .docx", "warn"); return; }
        const pid = await ensureProject();
        const fd = new FormData();
        for (const f of fileInput.files) fd.append("files", f);
        const res = await FE.api(
          "/api/projects/" + encodeURIComponent(pid) + "/source/novel-import?mode=" + encodeURIComponent(modeSel.value) + "&conflict=" + encodeURIComponent(conflictSel.value),
          { method: "POST", body: fd },
        );
        const parts = ["已匯入 " + res.written + " 章原著小說"];
        if ((res.skipped || []).length) parts.push("略過 " + res.skipped.length + " 章既有章節");
        if ((res.replaced || []).length) parts.push("覆蓋 " + res.replaced.length + " 章（已備份）");
        CS.toast(parts.join("；"), res.written ? "ok" : "warn");
        CS.openProject(res.project);
      },
    }, "匯入並進入小說轉漫");

    const head = h(
      "div",
      { class: "cs-head" },
      h("div", {}, h("h1", {}, "匯入小說（轉漫畫）"), h("p", { class: "cs-sub" }, "支援從 Novel Studio（NS）小說專案目錄直接匯入，或上傳 .txt / .md / .docx 整本切章。")),
    );

    // ── 卡片 A：從 Novel Studio（NS）小說專案目錄匯入 ──
    const nsDirIn = h("input", {
      type: "text",
      placeholder: "例如：E:\\books\\我的小說（含 book.json 與 manuscript/）",
      style: "flex:1",
    });
    // t2x-suite 深連結（#/open?ns=）帶來的書資料夾：預填一次就清掉
    const prefillNs = FE.store.get("cs.prefill_ns", "");
    if (prefillNs) {
      nsDirIn.value = prefillNs;
      FE.store.remove("cs.prefill_ns");
    }
    const nsPickBtn = h("button", {
      class: "btn",
      type: "button",
      onclick: async () => {
        const chosen = await CS.pickPath("dir", "選擇 Novel Studio 書籍資料夾（含 book.json）");
        if (chosen) nsDirIn.value = chosen;
      },
    }, "選資料夾…");
    const nsTitleIn = h("input", { type: "text", placeholder: "留空則自動使用 book.json 的書名" });
    const nsStyleSel = h(
      "select",
      {},
      h("option", { value: "jp_bw" }, "日式黑白頁漫"),
      h("option", { value: "jp_color" }, "日式彩色頁漫"),
      h("option", { value: "us_color" }, "美式著色"),
    );
    const nsImportBtn = h("button", {
      class: "btn btn-primary",
      type: "button",
      onclick: async () => {
        const dir = nsDirIn.value.trim();
        if (!dir) { CS.toast("請先選擇或貼上 Novel Studio 書籍資料夾路徑", "warn"); return; }
        nsImportBtn.disabled = true;
        try {
          const res = await FE.api("/api/projects/import-ns", {
            method: "POST",
            body: { source_dir: dir, title: nsTitleIn.value.trim(), style: nsStyleSel.value, reading: "rtl" },
          });
          const cards = res.cards_imported || 0;
          CS.toast("已從 Novel Studio 匯入 " + res.chapters + " 章正文" + (cards ? "、" + cards + " 張角色視覺卡" : ""));
          CS.openProject(res.project);
        } finally {
          nsImportBtn.disabled = false;
        }
      },
    }, "匯入 NS 小說專案並進入小說轉漫");

    const nsCard = h(
      "div",
      { class: "cs-card" },
      h("div", { class: "cs-card-title" }, "從 Novel Studio（NS）小說專案目錄匯入", CS.badge("唯讀複製")),
      h("p", { class: "cs-sub" }, "自動讀取 book.json、manuscript/ 正文定稿、bible/visual-cards/ 視覺卡、bible/characters/ 人物卡與世界觀參考設定（絕不更動原 NS 書庫）。"),
      CS.field("Novel Studio 書籍資料夾", h("div", { class: "cs-row" }, nsDirIn, nsPickBtn)),
      h("div", { class: "cs-grid" },
        CS.field("自訂作品名稱（選填）", nsTitleIn),
        CS.field("漫畫畫風", nsStyleSel),
      ),
      h("div", { class: "cs-row", style: "margin-top:8px" }, nsImportBtn),
    );

    // ── 卡片 B：上傳 .txt / .md / .docx 整本切章 ──
    const card = h(
      "div",
      { class: "cs-card", style: "margin-top:16px" },
      h("div", { class: "cs-card-title" }, "上傳小說檔案（.txt / .md / .docx）"),
      CS.field("選擇小說檔案（可多選）", fileInput),
      CS.field("匯入到", targetSel),
      titleRow,
      h("div", { class: "cs-grid" },
        CS.field("切章方式", modeSel),
        CS.field("重複章節", conflictSel),
        CS.field("漫畫畫風", styleSel),
      ),
      previewBox,
      h("div", { class: "cs-row", style: "margin-top:8px" }, previewBtn, commitBtn),
    );

    ctx.view(h("div", { class: "cs-page" }, head, nsCard, card));
  };
})();
