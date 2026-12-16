// 故事企劃頁（#/story）：書本企劃、卷綱、章綱與世界觀。
// 資料：story/book.yaml、story/volumes/volNNN.yaml、outline/chNNN.yaml、bible/world.yaml。
(function () {
  "use strict";
  const { h, PAGES } = FE;

  const BOOK_FIELDS = [
    ["logline", "Logline（一句話故事）", 2],
    ["main_plot", "主線", 4],
    ["theme", "主題", 2],
    ["tone", "基調", 2],
    ["world_rules", "世界規則", 3],
    ["character_arcs", "角色弧線", 4],
  ];

  function field(label, el, hint) {
    return h("div", { class: "stack t2c-field" },
      h("label", { class: "t2c-label" }, label),
      el,
      hint ? h("p", { class: "muted t2c-small" }, hint) : null);
  }

  function textArea(value, rows, opts) {
    return h("textarea", Object.assign({ class: "t2c-editor", rows: rows || 3 }, opts || {}), value || "");
  }

  function lineList(list) {
    return (list || []).join("\n");
  }

  function parseAllocation(text) {
    const out = [];
    for (const raw of String(text || "").split(/\r?\n/)) {
      const line = raw.trim();
      if (!line) continue;
      const parts = line.split("|").map((x) => x.trim());
      const entry = { no: parseInt(parts[0], 10) };
      if (!(entry.no > 0)) throw new Error("章節分配每行要從章號開始：" + line);
      if (parts[1]) entry.function = parts[1];
      if (parts[2]) entry.page_budget = parseInt(parts[2], 10);
      out.push(entry);
    }
    return out;
  }

  function allocationText(chapters) {
    return (chapters || []).map((c) => [c.no, c.function || "", c.page_budget || ""].join(" | ")).join("\n");
  }

  function parseFactions(text) {
    return String(text || "").split(/\r?\n/).map((line) => line.trim()).filter(Boolean).map((line) => {
      const i = line.indexOf("|");
      return i < 0 ? { name: line, summary: "" } : { name: line.slice(0, i).trim(), summary: line.slice(i + 1).trim() };
    });
  }

  PAGES.story = async (ctx) => {
    if (!T2C.need(ctx, "故事企劃")) return;
    ctx.crumbs([{ label: "總覽", href: "#/project" }, { label: "故事企劃" }]);

    let data;
    let exportScope;
    try {
      [data, exportScope] = await Promise.all([
        T2C.get("/api/outline/overview", {}, ctx),
        T2C.get("/api/export/scope", {}, ctx),
      ]);
    } catch (error) {
      if (error.name !== "AbortError") FE.fail(error);
      return;
    }
    if (ctx.active && !ctx.active()) return;

    const book = data.book || {};
    const exportVolumes = (exportScope && exportScope.volumes) || [];
    const exportChapters = (exportScope && exportScope.chapters) || [];
    const world = data.world || {};
    const volumes = data.volumes || [];
    const outlines = data.outlines || {};
    const chapters = data.chapters || [];

    // ---- 世界觀 ----
    const wSetting = textArea(world.setting, 4);
    const wRules = textArea(lineList(world.rules), 4, { placeholder: "一行一條規則" });
    const wFactions = textArea((world.factions || []).map((f) => [f.name, f.summary].filter(Boolean).join(" | ")).join("\n"), 4, { placeholder: "一行一個勢力：名稱 | 說明" });
    const wNotes = textArea(world.notes, 3);
    const saveWorld = async () => {
      try {
        await T2C.post("/api/outline/world", { world: {
          setting: wSetting.value, rules: wRules.value.split(/\r?\n/), factions: parseFactions(wFactions.value), notes: wNotes.value,
        } }, ctx);
        CS.toast("世界觀已儲存", "ok");
        FE.route();
      } catch (error) { FE.fail(error); }
    };
    const worldCard = h("section", { class: "t2c-section" },
      h("h2", {}, "世界觀設定（bible/world.yaml）"),
      h("p", { class: "muted" }, "世界觀會進入改編規劃與劇本的提示詞。"),
      field("世界觀", wSetting), field("世界規則", wRules), field("勢力", wFactions), field("備註", wNotes),
      h("div", { class: "row" }, h("button", { class: "btn btn-primary", type: "button", onclick: saveWorld }, "儲存世界觀")));

    // ---- 書本企劃 ----
    const bookInputs = {};
    const saveBook = async () => {
      const payload = {};
      for (const [key] of BOOK_FIELDS) payload[key] = bookInputs[key].value;
      try {
        await T2C.post("/api/outline/book", { book: payload }, ctx);
        CS.toast("書本企劃已儲存", "ok");
        FE.route();
      } catch (error) { FE.fail(error); }
    };
    const bookCard = h("section", { class: "t2c-section" },
      h("h2", {}, "書本企劃（story/book.yaml）"),
      h("p", { class: "muted" }, "六個欄位都是必填。"),
      ...BOOK_FIELDS.map(([key, label, rows]) => {
        const el = rows <= 2 ? h("input", { class: "input", type: "text", value: book[key] || "" }) : textArea(book[key], rows);
        bookInputs[key] = el;
        return field(label, el);
      }),
      h("div", { class: "row" }, h("button", { class: "btn btn-primary", type: "button", onclick: saveBook }, "儲存書本企劃")));

    // ---- 卷綱 ----
    const volNo = h("input", { class: "input", type: "number", min: "1", max: "999", value: (volumes[volumes.length - 1] || {}).no || 1 });
    const volTitle = h("input", { class: "input", type: "text", value: "" });
    const volGoal = textArea("", 2);
    const volChapters = textArea("", 4, { placeholder: "一行一章：章號 | 章功能 | 頁數預算（後兩項可省略）" });
    const volForeshadow = textArea("", 2, { placeholder: "一行一條伏筆" });
    const volPayoff = textArea("", 2, { placeholder: "一行一條回收" });
    const fillVolume = (v) => {
      if (!v) { volTitle.value = ""; volGoal.value = ""; volChapters.value = ""; volForeshadow.value = ""; volPayoff.value = ""; return; }
      volNo.value = v.no; volTitle.value = v.title || ""; volGoal.value = v.goal || "";
      volChapters.value = allocationText(v.chapters); volForeshadow.value = lineList(v.foreshadow); volPayoff.value = lineList(v.payoff);
    };
    const saveVolume = async () => {
      try {
        const no = parseInt(volNo.value, 10);
        const volume = { title: volTitle.value, goal: volGoal.value, chapters: parseAllocation(volChapters.value),
          foreshadow: volForeshadow.value.split(/\r?\n/), payoff: volPayoff.value.split(/\r?\n/) };
        await T2C.post("/api/outline/volume", { no, volume }, ctx);
        CS.toast("卷綱已儲存", "ok");
        FE.route();
      } catch (error) { FE.fail(error); }
    };
    const deleteVolume = async (v) => {
      if (!(await FE.confirm(`刪除第 ${v.no} 卷《${v.title}》的卷綱？`))) return;
      try { await T2C.post("/api/outline/volume/delete", { no: v.no }, ctx); CS.toast("已刪除", "ok"); FE.route(); } catch (error) { FE.fail(error); }
    };
    const volumeRows = volumes.map((v) => h("tr", {},
      h("td", {}, `第 ${v.no} 卷`),
      h("td", {}, v.title),
      h("td", { class: "muted" }, `${(v.chapters || []).length} 章｜${v.goal}`),
      h("td", {},
        h("button", { class: "btn btn-sm", type: "button", onclick: () => fillVolume(v) }, "載入"),
        " ",
        h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => deleteVolume(v) }, "刪除"))));
    const volumeCard = h("section", { class: "t2c-section" },
      h("h2", {}, "卷綱（story/volumes/）"),
      volumes.length ? h("table", { class: "table" }, h("tbody", {}, volumeRows))
        : h("p", { class: "muted" }, "還沒有卷綱。填好下方欄位後儲存第一卷。"),
      field("卷號", volNo), field("卷名", volTitle), field("卷目標", volGoal), field("章節分配", volChapters),
      field("伏筆", volForeshadow), field("回收", volPayoff),
      h("div", { class: "row" }, h("button", { class: "btn btn-primary", type: "button", onclick: saveVolume }, "儲存卷綱")));

    // ---- 章綱 ----
    const chNo = h("input", { class: "input", type: "number", min: "1", max: "9999", value: chapters[0] || 1 });
    const chTitle = h("input", { class: "input", type: "text", value: "" });
    const chVolume = h("input", { class: "input", type: "number", min: "1", max: "999", value: "" });
    const chSummary = textArea("", 3);
    const chBeats = textArea("", 5, { placeholder: "一行一個節拍" });
    const chHook = h("input", { class: "input", type: "text", value: "" });
    const fillOutline = (o) => {
      if (!o) { chTitle.value = ""; chVolume.value = ""; chSummary.value = ""; chBeats.value = ""; chHook.value = ""; return; }
      chNo.value = o.chapter; chTitle.value = o.title || ""; chVolume.value = o.volume || "";
      chSummary.value = o.summary || ""; chBeats.value = lineList(o.beats); chHook.value = o.hook || "";
    };
    const loadOutline = () => fillOutline(outlines[parseInt(chNo.value, 10)] || null);
    const saveOutline = async () => {
      try {
        const chapter = parseInt(chNo.value, 10);
        const outline = { title: chTitle.value, volume: chVolume.value ? parseInt(chVolume.value, 10) : null,
          summary: chSummary.value, beats: chBeats.value.split(/\r?\n/).filter((x) => x.trim()), hook: chHook.value };
        await T2C.post("/api/outline/chapter", { chapter, outline }, ctx);
        CS.toast("章綱已儲存", "ok");
        FE.route();
      } catch (error) { FE.fail(error); }
    };
    const outlineList = Object.values(outlines).sort((a, b) => a.chapter - b.chapter);
    const outlineRows = outlineList.map((o) => h("tr", {},
      h("td", {}, `第 ${o.chapter} 章`),
      h("td", {}, o.title || "－"),
      h("td", { class: "muted" }, o.summary || (o.beats || [])[0] || ""),
      h("td", {}, h("button", { class: "btn btn-sm", type: "button", onclick: () => { chNo.value = o.chapter; fillOutline(o); } }, "載入"))));
    const outlineCard = h("section", { class: "t2c-section" },
      h("h2", {}, "章綱（outline/chNNN.yaml）"),
      h("p", { class: "muted" }, "章綱可以先於正文存在；規劃與劇本提示詞會帶入。", chapters.length ? `目前章節：${chapters.join("、")}` : ""),
      outlineList.length ? h("table", { class: "table" }, h("tbody", {}, outlineRows))
        : h("p", { class: "muted" }, "還沒有章綱。"),
      field("章號", chNo),
      h("div", { class: "row" }, h("button", { class: "btn btn-sm", type: "button", onclick: loadOutline }, "載入這一章")),
      field("章名", chTitle), field("所屬卷（選填）", chVolume), field("摘要", chSummary), field("節拍", chBeats), field("頁末 hook", chHook),
      h("div", { class: "row" }, h("button", { class: "btn btn-primary", type: "button", onclick: saveOutline }, "儲存章綱")));

    // ---- 匯出整本／單卷 ----
    const exportHref = (path, q) => `${path}?${new URLSearchParams(Object.assign({ project: T2C.project() }, q))}`;
    const exportBtn = (path, q, label) => h("a", { class: "btn btn-sm", href: exportHref(path, q), download: "" }, label);
    const bookExportRow = h("div", { class: "row t2c-tight" },
      exportBtn("/api/export/book", { format: "pdf" }, "匯出整本 PDF"),
      exportBtn("/api/export/book", { format: "cbz" }, "匯出整本 CBZ"));
    const volumeExportRows = exportVolumes.map((v) => h("tr", {},
      h("td", {}, `第 ${v.no} 卷`),
      h("td", {}, v.title || "－"),
      h("td", { class: "muted" }, (v.chapters || []).length ? `第 ${(v.chapters || []).join("、")} 章` : "還沒有分配章節"),
      h("td", {},
        exportBtn("/api/export/volume", { volume: v.no, format: "pdf" }, "匯出 PDF"), " ",
        exportBtn("/api/export/volume", { volume: v.no, format: "cbz" }, "匯出 CBZ"))));
    const exportCard = h("section", { class: "t2c-section" },
      h("h2", {}, "匯出整本／單卷（PDF／CBZ）"),
      h("p", { class: "muted" }, "把已經輸出的頁面 PNG 依章節與頁碼順序串成一本（PDF、CBZ 都是右翻）。匯出前會先通過交付前 QA 檢查：缺頁面 PNG 一律阻擋；嵌字排版問題要在網址加上 override=1 才能照樣輸出。"),
      h("div", { class: "row" }, h("b", {}, `整本（目前 ${exportChapters.length} 章）`), bookExportRow),
      exportVolumes.length
        ? h("table", { class: "table" }, h("tbody", {}, volumeExportRows))
        : h("p", { class: "muted" }, "還沒有卷綱；整本匯出仍會包含專案裡的所有章節。"));

    ctx.view(h("div", { class: "stack t2c-page" },
      h("h1", { class: "t2c-title" }, "故事企劃"),
      h("p", { class: "muted" }, "先寫書本企劃與世界觀，再排卷綱，最後替每一章寫章綱。"),
      bookCard, worldCard, volumeCard, outlineCard, exportCard));
  };
})();
