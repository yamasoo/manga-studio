// 獨立「匯入漫畫」頁（#/import-comic）：結合 comic frame 拖放區 + c2t 本機檔案/資料夾/PDF 匯入
(function () {
  "use strict";

  const { h } = FE;

  PAGES["import-comic"] = async (ctx) => {
    CS.setProject("", "");
    ctx.crumbs([{ label: "匯入漫畫" }]);

    const projRes = await FE.api("/api/projects");
    if (ctx.active && !ctx.active()) return;
    const existing = projRes.projects || [];

    let droppedFiles = [];

    // 1. 拖放區（圖片 / ZIP / CBZ）
    const fileInput = h("input", {
      type: "file",
      multiple: true,
      accept: ".png,.jpg,.jpeg,.webp,.zip,.cbz",
      style: "display:none",
    });
    const dropLabel = h("div", { class: "cs-sub" }, "尚未選擇檔案");

    function updateFiles(list) {
      droppedFiles = Array.from(list || []);
      if (!droppedFiles.length) {
        dropLabel.textContent = "尚未選擇檔案";
      } else {
        dropLabel.textContent = "已選 " + droppedFiles.length + " 個檔案：" + droppedFiles.slice(0, 3).map((f) => f.name).join("、") + (droppedFiles.length > 3 ? "…" : "");
        if (!titleIn.value.trim() && targetSel.value === "__new__") {
          titleIn.value = droppedFiles[0].name.replace(/\.[^.]+$/, "");
        }
      }
    }

    fileInput.addEventListener("change", () => updateFiles(fileInput.files));

    const dropZone = h(
      "div",
      {
        style: "border:2px dashed var(--line-strong, #c4b8a3);border-radius:10px;padding:28px 16px;text-align:center;cursor:pointer;background:var(--bg-sunken, rgba(0,0,0,0.02))",
        onclick: () => fileInput.click(),
        ondragover: (e) => { e.preventDefault(); dropZone.style.borderColor = "var(--accent, #8a3b2e)"; },
        ondragleave: () => { dropZone.style.borderColor = "var(--line-strong, #c4b8a3)"; },
        ondrop: (e) => {
          e.preventDefault();
          dropZone.style.borderColor = "var(--line-strong, #c4b8a3)";
          if (e.dataTransfer && e.dataTransfer.files) updateFiles(e.dataTransfer.files);
        },
      },
      h("div", { style: "font-size:1.05rem;font-weight:600;margin-bottom:6px" }, "拖放一頁圖、一堆圖，或一個 ZIP / CBZ 到這裡"),
      h("div", { class: "cs-sub" }, "也可以點擊此處或按「選檔」挑圖；支援 PNG、JPG、WEBP、ZIP、CBZ"),
      h("div", { style: "margin-top:8px" }, dropLabel),
    );

    // 2. 或從本機路徑匯入（支援圖片資料夾 / PDF / CBZ / ZIP）
    const pathIn = h("input", { type: "text", placeholder: "完整路徑：.cbz / .zip / .pdf / 圖片資料夾", style: "flex:1" });
    const pickFileBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: async () => {
        const p = await CS.pickPath("file", "選擇漫畫檔（CBZ / ZIP / PDF）", [["漫畫檔", "*.cbz;*.zip;*.pdf"], ["所有檔案", "*.*"]]);
        if (p) {
          pathIn.value = p;
          if (!titleIn.value.trim()) titleIn.value = p.split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
        }
      },
    }, "選檔案…");
    const pickDirBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: async () => {
        const p = await CS.pickPath("dir", "選擇漫畫圖片資料夾");
        if (p) {
          pathIn.value = p;
          if (!titleIn.value.trim()) titleIn.value = p.split(/[\\/]/).pop();
        }
      },
    }, "選資料夾…");

    // 3. 目標專案與參數
    const targetSel = h(
      "select",
      { onchange: () => { titleRow.style.display = targetSel.value === "__new__" ? "" : "none"; } },
      h("option", { value: "__new__" }, "新建專案"),
      ...existing.map((p) => h("option", { value: p.id }, "匯入至既有專案：" + p.title)),
    );
    const titleIn = h("input", { type: "text", placeholder: "留空自動以檔名／資料夾名命名" });
    const titleRow = CS.field("作品名稱（新建專案時使用）", titleIn);

    const srcLangSel = h(
      "select",
      {},
      h("option", { value: "日文" }, "日文"),
      h("option", { value: "英文" }, "英文"),
      h("option", { value: "韓文" }, "韓文"),
      h("option", { value: "簡體中文" }, "簡體中文"),
    );
    const tgtLangIn = h("input", { type: "text", value: "繁體中文（台灣用語）" });
    const readingSel = h(
      "select",
      {},
      h("option", { value: "rtl" }, "日式右翻（由右到左）"),
      h("option", { value: "ltr" }, "左翻（歐美／條漫）"),
    );

    async function waitImportJob(job) {
      CS.trackJob(job);
      for (;;) {
        const j = await FE.api("/api/jobs/" + encodeURIComponent(job.id));
        if (j.status === "done") return j.result || {};
        if (j.status === "stopped") throw new Error("已停止匯入");
        if (j.status === "error") throw new Error(j.error || "匯入失敗");
        await new Promise((resolve) => setTimeout(resolve, 700));
      }
    }

    let importing = false;

    async function doImport(nextRoutePrefix) {
      if (importing) return;
      const localPath = pathIn.value.trim();
      if (!droppedFiles.length && !localPath) {
        CS.toast("請先拖放檔案、選檔，或填入本機漫畫檔案／資料夾路徑", "warn");
        return;
      }
      importing = true;
      try {
        await doImportInner(nextRoutePrefix, localPath);
      } catch (err) {
        CS.toast("匯入失敗：" + (err.message || err), "error");
      } finally {
        importing = false;
      }
    }

    async function doImportInner(nextRoutePrefix, localPath) {
      let pid = targetSel.value;
      if (pid === "__new__") {
        const autoTitle = titleIn.value.trim()
          || (localPath ? localPath.split(/[\\/]/).pop().replace(/\.[^.]+$/, "") : "")
          || (droppedFiles[0] ? droppedFiles[0].name.replace(/\.[^.]+$/, "") : "未命名漫畫");
        const created = await FE.api("/api/projects", {
          method: "POST",
          body: {
            title: autoTitle,
            kind: "comic",
            reading: readingSel.value,
            source_lang: srcLangSel.value,
            target_lang: tgtLangIn.value.trim() || "繁體中文（台灣用語）",
          },
        });
        pid = created.project.id;
      }

      let added = 0;
      CS.toast("開始匯入，進度會顯示在右側任務面板");
      if (droppedFiles.length) {
        const fd = new FormData();
        for (const f of droppedFiles) fd.append("files", f);
        const r = await FE.api("/api/projects/" + encodeURIComponent(pid) + "/source/pages?background=1", { method: "POST", body: fd });
        added += (r.job ? await waitImportJob(r.job) : r).added || 0;
      }
      if (localPath) {
        const r = await FE.api("/api/projects/" + encodeURIComponent(pid) + "/source/pages-path", {
          method: "POST",
          body: { source_path: localPath, background: true },
        });
        added += (r.job ? await waitImportJob(r.job) : r).added || 0;
      }
      CS.toast("匯入完成（共 " + added + " 頁原圖）");
      location.hash = nextRoutePrefix + encodeURIComponent(pid);
    }

    const head = h(
      "div",
      { class: "cs-head" },
      h("div", {}, h("h1", {}, "匯入漫畫"), h("p", { class: "cs-sub" }, "匯入一次原圖（source/pages/），即可同時用於「翻譯嵌字」與「分鏡偵測」。")),
    );

    const card = CS.section(
      "上傳漫畫原圖",
      { color: "accent", id: "imp-comic-upload" },
      fileInput,
      dropZone,
      h("div", { class: "cs-row" },
        h("button", { class: "btn btn-sm", type: "button", onclick: () => fileInput.click() }, "選檔（多圖／ZIP）"),
        h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => updateFiles([]) }, "清空"),
      ),
      h("hr", { style: "border:none;border-top:1px solid var(--border, #ddd);margin:6px 0" }),
      CS.field("或直接指定本機漫畫檔／圖片資料夾（支援 .cbz / .zip / .pdf / 資料夾）",
        h("div", { class: "cs-row" }, pathIn, pickFileBtn, pickDirBtn),
      ),
      CS.field("匯入到", targetSel),
      titleRow,
      h("div", { class: "cs-grid-3" },
        CS.field("來源語言", srcLangSel),
        CS.field("翻譯目標語言", tgtLangIn),
        CS.field("閱讀方向", readingSel),
      ),
      h("div", { class: "cs-row", style: "margin-top:8px" },
        h("button", { class: "btn btn-primary", type: "button", onclick: () => doImport("#/translate/") }, "匯入並開始翻譯嵌字"),
        h("button", { class: "btn btn-primary", type: "button", onclick: () => doImport("#/frames/") }, "匯入並開始分鏡偵測"),
        h("button", { class: "btn", type: "button", onclick: () => doImport("#/project/") }, "僅匯入並回專案總覽"),
      ),
    );

    ctx.view(h("div", { class: "cs-page" }, head, card));
  };
})();
