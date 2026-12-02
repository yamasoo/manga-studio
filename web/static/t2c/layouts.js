// 分鏡版型庫（#/layouts，1.19.0）：左欄「共用資源」底下。兩個分頁：
// ① 現有版型：內建＋這個專案自訂的模板，畫出格子長相（右翻閱讀順序的編號）、mood／翻頁、用在哪幾頁；
// ② 自訂版型：貼上 JSON 或匯入 .json 檔 → 檢查並預覽 → 存進專案（layouts/custom.json，project.yaml 用 merge 疊上）。
// 存好的模板會出現在分鏡頁的模板下拉（標「專案」）。格式見 docs/02_資料格式.md 第 6 節。
(function () {
  "use strict";
  const { h, svg, PAGES } = FE;

  const MOOD = { quiet: "日常對話", reveal: "登場揭示", suspense: "懸念", climax: "高潮爆發", action: "動作衝突（斜格）", montage: "快速蒙太奇", any: "通用" };
  const TURN = { before: "翻頁前（奇數頁・左頁）", after: "翻頁後（偶數頁・右頁）" };
  const DRAFT_KEY = "layouts.draft";
  const TAB_KEY = "layouts.tab";

  const EXAMPLE = {
    templates: {
      my3r: {
        name: "右大格配左二（自訂範例）",
        mood: "reveal",
        turn: "after",
        panels: [[0.4, 0, 1, 1], [0, 0, 0.4, 0.5], [0, 0.5, 0.4, 1]],
      },
      my2slant: {
        name: "斜切兩格（自訂範例）",
        mood: "action",
        panels: [[0, 0, 1, 0.55], [0, 0.45, 1, 1]],
        shapes: [[[0, 0], [1, 0], [1, 0.45], [0, 0.55]], [[0, 0.55], [1, 0.45], [1, 1], [0, 1]]],
      },
    },
  };

  /** 一個模板的縮圖：格子（斜格畫多邊形）＋右翻閱讀順序的編號。page 給頁面長寬比。 */
  function templateSvg(tpl, page) {
    const W = 100, H = 100 * (page.height_mm || 257) / (page.width_mm || 182), pad = 1.2;
    const cells = (tpl.panels || []).map((b, i) => {
      const shape = tpl.shapes && tpl.shapes[i];
      const cx = (b[0] + b[2]) / 2 * W, cy = (b[1] + b[3]) / 2 * H;
      return svg("g", {},
        shape ? svg("polygon", { points: shape.map(([x, y]) => `${x * W},${y * H}`).join(" ") })
          : svg("rect", { x: b[0] * W + pad, y: b[1] * H + pad, width: Math.max(0, (b[2] - b[0]) * W - pad * 2), height: Math.max(0, (b[3] - b[1]) * H - pad * 2) }),
        svg("text", { x: cx, y: cy }, String(i + 1)));
    });
    return svg("svg", { class: "ly-svg", viewBox: `-2 -2 ${W + 4} ${H + 4}`, role: "img", "aria-label": `${tpl.name || ""}（${(tpl.panels || []).length} 格）` },
      svg("rect", { class: "ly-frame", x: 0, y: 0, width: W, height: H }), ...cells);
  }

  /** JSON 縮排，但最內層的數字陣列（[x0, y0, x1, y1]、[x, y]）留在同一行，比較好讀好改。 */
  function pretty(obj) {
    return JSON.stringify(obj, null, 2).replace(/\[\s*(-?[\d.]+(?:,\s*-?[\d.]+)*)\s*\]/g, (_, inner) => `[${inner.replace(/\s+/g, " ")}]`);
  }

  /** 模板的 JSON（給「看 JSON」與「複製成新版型」）：只留格式裡的欄位。 */
  function templateJson(t) {
    const out = {};
    for (const k of ["name", "mood", "turn", "panels", "shapes"]) if (t[k] !== undefined) out[k] = t[k];
    return out;
  }

  PAGES.layouts = async (ctx) => {
    if (!T2C.need(ctx, "分鏡版型")) return;
    ctx.crumbs([{ label: "共用資源" }, { label: "分鏡版型" }]);
    let lib = await T2C.get("/api/layouts", {}, ctx);
    let tab = FE.store.get(TAB_KEY, "list") === "custom" ? "custom" : "list";
    let fresh = new Set();                           // 剛存好的模板，卡片加框提示

    const tabBtns = {};
    const listPane = h("div", { class: "stack" });
    const customPane = h("div", { class: "stack" });
    const head = h("div", { class: "stack t2c-tight" });

    function drawHead() {
      const info = lib.layout || {};
      const mine = lib.templates.filter((t) => t.source === "project").length;
      head.replaceChildren(...[
        h("h1", { class: "t2c-title" }, "分鏡版型"),
        h("p", { class: "muted" }, "分鏡每一頁用哪一種格子切法。內建 ", String(lib.templates.length - mine), " 種",
          mine ? `、這個專案自訂 ${mine} 種` : "", "；自訂的會出現在分鏡頁的模板下拉（標「專案」）。"),
        info.file ? h("p", { class: "muted t2c-small" }, `專案版型檔：${info.file}（${info.mode === "replace" ? "覆寫：只用專案的模板" : "疊加在內建模板上"}）`) : null,
      ].filter(Boolean));   // replaceChildren(null) 會印出 "null"
    }

    function select(key) {
      tab = key;
      FE.store.set(TAB_KEY, key);
      listPane.hidden = key !== "list";
      customPane.hidden = key !== "custom";
      for (const k of Object.keys(tabBtns)) {
        tabBtns[k].className = "t2c-tab" + (k === key ? " is-active" : "");
        tabBtns[k].setAttribute("aria-selected", k === key ? "true" : "false");
      }
    }
    const tabBar = h("div", { class: "t2c-tabs", role: "tablist" },
      (tabBtns.list = h("button", { type: "button", class: "t2c-tab", role: "tab", onclick: () => select("list") }, "現有版型")),
      (tabBtns.custom = h("button", { type: "button", class: "t2c-tab", role: "tab", onclick: () => select("custom") }, "自訂版型（JSON）")));

    /* ── ① 現有版型 ── */
    const filters = { count: "", source: "", mood: "", q: "" };
    const grid = h("div", { class: "ly-grid" });
    const countSel = h("select", { "aria-label": "格數", onchange: () => { filters.count = countSel.value; drawGrid(); } });
    const sourceSel = h("select", { "aria-label": "來源", onchange: () => { filters.source = sourceSel.value; drawGrid(); } },
      [["", "全部"], ["builtin", "內建"], ["project", "這個專案自訂"]].map(([v, l]) => h("option", { value: v }, l)));
    const moodSel = h("select", { "aria-label": "用途", onchange: () => { filters.mood = moodSel.value; drawGrid(); } },
      h("option", { value: "" }, "全部"), ...Object.entries(MOOD).map(([v, l]) => h("option", { value: v }, `${l}（${v}）`)));
    const search = h("input", { type: "search", placeholder: "代號或名稱", "aria-label": "搜尋版型", oninput: () => { filters.q = search.value.trim().toLowerCase(); drawGrid(); } });

    function drawCountOptions() {
      const counts = [...new Set(lib.templates.map((t) => t.panels.length))].sort((a, b) => a - b);
      countSel.replaceChildren(h("option", { value: "" }, "全部"), ...counts.map((c) => h("option", { value: String(c), selected: String(c) === filters.count }, `${c} 格`)));
    }

    function card(t, opts = {}) {
      const used = (lib.usage || {})[t.key] || [];
      const jsonBox = h("pre", { class: "ly-json", hidden: true }, pretty({ [t.key]: templateJson(t) }));
      const sourceChip = t.source === "project"
        ? T2C.chip(t.overrides_builtin ? "專案（蓋掉內建）" : "專案", t.overrides_builtin ? "warn" : "info")
        : T2C.chip("內建", "");
      return h("article", { class: ["card card-flat stack t2c-tight ly-card", fresh.has(t.key) && "ly-new"] },
        templateSvg(t, lib.page),
        h("div", { class: "row t2c-tight" }, h("code", {}, t.key), h("span", { class: "grow" }), opts.preview ? null : sourceChip),
        h("b", {}, t.name || t.key),
        h("div", { class: "row t2c-tight", style: { flexWrap: "wrap" } },
          T2C.chip(`${t.panels.length} 格`, ""),
          t.shapes && t.shapes.some(Boolean) ? T2C.chip("斜格", "") : null,
          t.mood ? T2C.chip(MOOD[t.mood] || t.mood, "") : null,
          t.turn ? T2C.chip(TURN[t.turn] || t.turn, "") : null),
        opts.preview ? null : h("p", { class: "muted t2c-small", title: used.join("、") }, used.length ? `用在 ${used.length} 頁：${used.slice(0, 3).join("、")}${used.length > 3 ? "…" : ""}` : "還沒有分鏡用它"),
        opts.preview ? null : h("div", { class: "row t2c-tight", style: { flexWrap: "wrap" } },
          h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => { jsonBox.hidden = !jsonBox.hidden; } }, "看 JSON"),
          h("button", { class: "btn btn-sm", type: "button", title: "把這個版型的 JSON 帶到「自訂版型」改一改，存成新的", onclick: () => copyToEditor(t) }, "複製成新版型"),
          t.source === "project" ? h("button", { class: "btn btn-sm btn-danger", type: "button", disabled: used.length > 0,
            title: used.length ? "還有分鏡在用，先到分鏡頁換掉" : "從這個專案刪掉", onclick: () => remove(t.key) }, "刪除") : null),
        jsonBox);
    }

    function drawGrid() {
      const rows = lib.templates.filter((t) =>
        (!filters.count || t.panels.length === Number(filters.count))
        && (!filters.source || t.source === filters.source)
        && (!filters.mood || t.mood === filters.mood)
        && (!filters.q || t.key.toLowerCase().includes(filters.q) || String(t.name || "").toLowerCase().includes(filters.q)));
      rows.sort((a, b) => (a.source === b.source ? a.panels.length - b.panels.length || a.key.localeCompare(b.key) : a.source === "project" ? -1 : 1));
      grid.replaceChildren(...(rows.length ? rows.map((t) => card(t)) : [h("div", { class: "empty" }, "沒有符合條件的版型。")]));
    }

    listPane.append(
      h("div", { class: "row ly-filters" },
        h("label", { class: "field" }, h("span", { class: "t2c-small" }, "格數"), countSel),
        h("label", { class: "field" }, h("span", { class: "t2c-small" }, "來源"), sourceSel),
        h("label", { class: "field" }, h("span", { class: "t2c-small" }, "用途（mood）"), moodSel),
        h("label", { class: "field" }, h("span", { class: "t2c-small" }, "搜尋"), search)),
      h("p", { class: "muted t2c-small" }, "格子上的數字是右翻的閱讀順序（右上開始、同一排由右到左、再往下）；分鏡的第 N 格就是這裡的 N。"),
      grid);

    /* ── ② 自訂版型 ── */
    const editor = T2C.editor(FE.store.get(DRAFT_KEY, ""), { mono: true, rows: 16, onsave: () => save(), oninput: (v) => { FE.store.set(DRAFT_KEY, v); FE.dirty.set(false); } });   // 草稿隨打隨存在瀏覽器，離開頁面不用再問
    const overwrite = h("input", { type: "checkbox" });
    const preview = h("div", { class: "stack" });
    const fileInput = h("input", { type: "file", accept: ".json,application/json", hidden: true, onchange: () => readFile() });

    function setText(text) {
      editor.value = text;
      FE.store.set(DRAFT_KEY, text);
      preview.replaceChildren();
    }

    function copyToEditor(t) {
      let key = `${t.key}_my`;
      for (let i = 2; lib.templates.some((x) => x.key === key); i += 1) key = `${t.key}_my${i}`;
      setText(pretty({ templates: { [key]: Object.assign(templateJson(t), { name: `${t.name || t.key}（改）` }) } }));
      select("custom");
      FE.toast(`已帶入「${t.key}」，代號改成 ${key}；改好後按「檢查並預覽」`, "ok");
    }

    function readFile() {
      const file = fileInput.files && fileInput.files[0];
      if (!file) return;
      if (file.size > 1024 * 1024) { FE.toast("檔案超過 1 MB，不像是版型檔", "warn"); return; }
      const reader = new FileReader();
      reader.onload = () => { setText(String(reader.result || "")); fileInput.value = ""; check(); };
      reader.onerror = () => FE.toast("讀不到這個檔案", "warn");
      reader.readAsText(file, "utf-8");
    }

    function showResult(out, saved) {
      const c = out.conflicts || { builtin: [], project: [] };
      preview.replaceChildren(...[
        saved ? h("div", { class: "alert alert-ok" }, `已存進 ${saved.file}：新增 ${saved.added.length} 個${saved.updated.length ? `、更新 ${saved.updated.length} 個` : ""}。到分鏡頁的模板下拉就找得到（標「專案」）。`,
          " ", h("a", { href: FE.hash("chapter", FE.store.get("chapter", 1) || 1, { tab: "storyboard" }) }, "到分鏡頁 →")) : null,
        c.builtin.length ? h("div", { class: "alert alert-warn" }, `和內建模板同名：${c.builtin.join("、")}。要蓋掉內建的，勾選下面的「蓋掉同名的內建模板」；不然請改代號。`) : null,
        c.project.length ? h("div", { class: "alert alert-info" }, `這個專案已經有：${c.project.join("、")}，存檔會更新成新的內容。`) : null,
        (out.notes || []).length ? h("div", { class: "alert alert-warn" }, h("ul", {}, out.notes.map((n) => h("li", {}, n)))) : null,
        !saved && !(out.notes || []).length && !c.builtin.length ? h("div", { class: "alert alert-ok" }, `格式正確：${out.templates.length} 個模板，格子都鋪滿頁面。`) : null,
        (out.templates || []).length ? h("div", { class: "ly-grid" }, out.templates.map((t) => card(t, { preview: true }))) : null,
      ].filter(Boolean));
    }

    async function check() {
      try {
        const out = await T2C.post("/api/layouts/check", { text: editor.value }, ctx);
        showResult(out);
        return out;
      } catch (error) {
        if (error.name === "AbortError") throw error;
        preview.replaceChildren(h("div", { class: "alert alert-err" }, error.message));
        return null;
      }
    }

    async function save() {
      try {
        const out = await T2C.post("/api/layouts/save", { text: editor.value, overwrite_builtin: overwrite.checked }, ctx);
        lib = out.library;
        fresh = new Set([...out.added, ...out.updated]);
        FE.toast(`已存 ${out.added.length + out.updated.length} 個版型`, "ok");
        drawHead(); drawCountOptions(); drawGrid();
        showResult({ templates: [], notes: out.notes, conflicts: { builtin: [], project: [] } }, out);
      } catch (error) {
        if (error.name === "AbortError") throw error;
        preview.replaceChildren(h("div", { class: "alert alert-err" }, error.message));
      }
    }

    async function remove(key) {
      if (!(await FE.confirm(`從這個專案刪掉版型「${key}」？（內建的不受影響）`, { danger: true, ok: "刪除" }))) return;
      try {
        const out = await T2C.post("/api/layouts/delete", { keys: [key] }, ctx);
        lib = out.library;
        fresh = new Set();
        FE.toast(`已刪除「${key}」`, "ok");
        drawHead(); drawCountOptions(); drawGrid();
      } catch (error) { FE.fail(error); }
    }

    customPane.append(
      h("p", { class: "muted" }, "貼上 JSON，或匯入 .json 檔。先「檢查並預覽」看格子長相，沒問題再「存進這個專案」。也可以在「現有版型」按「複製成新版型」從現成的改。"),
      h("div", { class: "row" },
        h("button", { class: "btn", type: "button", onclick: () => fileInput.click() }, "匯入 JSON 檔…"), fileInput,
        h("button", { class: "btn btn-ghost", type: "button", onclick: () => { setText(pretty(EXAMPLE)); check(); } }, "填入範例"),
        h("span", { class: "grow" }),
        h("button", { class: "btn", type: "button", onclick: () => check() }, "檢查並預覽"),
        h("button", { class: "btn btn-primary", type: "button", onclick: () => save() }, "存進這個專案")),
      editor,
      h("label", { class: "check" }, overwrite, "蓋掉同名的內建模板（不勾的話，同名會擋下來）"),
      h("details", { class: "card card-flat" },
        h("summary", {}, "格式說明"),
        h("ul", { class: "t2c-small" },
          h("li", {}, "三種寫法都可以：和內建 pages.json 一樣的 {\"templates\": {代號: 模板, …}}；直接 {代號: 模板, …}；或單一模板 {\"key\": \"代號\", \"name\": …, \"panels\": […]}。"),
          h("li", {}, "代號只能用小寫英文、數字、底線、連字號，例如 my4。和內建同名時要勾選上面的方框才會蓋掉。"),
          h("li", {}, "panels：每一格是 [x0, y0, x1, y1]，0–1 的比例，左上 (0,0)、右下 (1,1)；依右翻閱讀順序排（右上開始、同排由右到左、再往下一排）。格子要彼此相接、剛好鋪滿，白邊在組版時才扣。"),
          h("li", {}, "shapes（選填，斜格）：和 panels 一一對應；直角格寫 null，斜格寫凸多邊形的頂點 [[x, y], …]，panels 那一格要寫它的外接矩形。"),
          h("li", {}, "mood（選填）：quiet、reveal、suspense、climax、action、montage、any，給改編規劃挑版型用。turn（選填）：before（翻頁前）或 after（翻頁後）。"))),
      preview);

    ctx.view(h("div", { class: "stack t2c-page" }, head, tabBar, listPane, customPane));
    drawHead(); drawCountOptions(); drawGrid();
    select(tab);
  };

  T2C.templateSvg = templateSvg;
})();
