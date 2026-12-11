// 專案的三個入口頁（LAYOUT A）：`#/new` 新建專案、`#/projects` 開啟專案、`#/project` 總覽。
// 中間一次只放一件事；章節在 chapter.js，聖經、嵌字、設定各自有自己的檔。
(function () {
  "use strict";
  const { h, PAGES } = FE;

  /* ──────────────── 畫風預設集（GET /api/styles） ──────────────── */

  // 新建與總覽的換畫風共用一份；頁面層級的變數，重新載入頁面才會重抓。
  let stylesCache = null;
  function loadStyles(ctx) {
    if (!stylesCache) {
      stylesCache = T2C.get("/api/styles", {}, ctx)
        .then((data) => ({ presets: ((data && data.presets) || []).filter((p) => p && p.name),
                           fallback: (data && data.default) || "" }))
        .catch((error) => { stylesCache = null; throw error; });
    }
    return stylesCache;
  }

  const styleOptions = (presets) => presets.map((p) => h("option", { value: p.name }, `${p.label}（${p.name}）`));

  function styleLabel(presets, name) {
    const found = presets.find((p) => p.name === name);
    return found ? found.label : String(name || "－");
  }

  function stageCell(value, unit) {
    return value === null || value === undefined ? h("span", { class: "muted" }, "－") : `${value}${unit || ""}`;
  }

  function progress(done, total) {
    if (!total) return h("span", { class: "muted" }, "－");
    return h("span", { class: done >= total ? "t2c-ok" : "" }, `${done}／${total}`);
  }

  /* ──────────────── #/projects 開啟專案 ──────────────── */

  function openForm(ctx) {
    const input = h("input", { type: "text", class: "grow", placeholder: "E:\\comics\\作品名（有 project.yaml 的資料夾）", value: T2C.project() });
    const open = async (path) => {
      path = (path || input.value).trim();
      if (!path) return FE.toast("請輸入專案資料夾", "warn");
      try {
        await FE.api("/api/project", { query: { project: path }, signal: ctx.signal });
        T2C.setProject(path);
        FE.go("#/project");                                             // 開完就進總覽，不在同一頁堆三個表單
      } catch (error) { FE.fail(error); }
    };
    const browse = async () => {
      const path = await FE.filepicker.open({ mode: "dir", title: "選擇漫畫專案資料夾", start: input.value || undefined });
      if (path) { input.value = path; open(path); }
    };
    const recent = T2C.recent();
    return h("div", { class: "stack" },
      h("section", { class: "card stack" },
        h("h2", { class: "card-title" }, "開啟一個已經存在的專案"),
        h("div", { class: "row" }, input,
          h("button", { class: "btn", type: "button", onclick: browse }, "瀏覽…"),
          h("button", { class: "btn btn-primary", type: "button", onclick: () => open() }, "開啟")),
        h("p", { class: "muted t2c-small" }, "貼上專案資料夾的路徑（裡面要有 project.yaml）。沒開過專案的話，先", h("a", { href: "#/new" }, "新建一個"), "。")),
      recent.length ? h("section", { class: "card stack" },
        h("h2", { class: "card-title" }, "最近開過"),
        h("div", { class: "stack t2c-tight" }, recent.map((p) => h("div", { class: "row t2c-recent" },
          h("button", { class: ["btn btn-sm", p === T2C.project() ? "btn-primary" : "btn-ghost"], type: "button", title: p, onclick: () => open(p) },
            p.split(/[\\/]/).filter(Boolean).slice(-2).join(" / ")),
          h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "從清單移除", "aria-label": "從清單移除",
            onclick: () => { T2C.forget(p); FE.route(); } }, "×")))))
        : null);
  }

  /* ──────────────── #/new 新建專案 ──────────────── */

  function createForm(ctx) {
    const path = h("input", { type: "text", class: "grow", placeholder: "新資料夾的完整路徑，例如 E:\\comics\\屋頂的便當" });
    const title = h("input", { type: "text", placeholder: "作品名" });
    const preset = h("select", { "aria-label": "畫風" }, h("option", { value: "" }, "畫風清單載入中…"));
    const style = h("textarea", { rows: 2, placeholder: "英文的自由畫風描述；填了會蓋掉預設集的那一欄，留空就用預設集" });
    const mode = { blank: h("input", { type: "radio", name: "t2c-new", checked: true }), sample: h("input", { type: "radio", name: "t2c-new" }) };
    const renders = h("input", { type: "checkbox" });
    const rendersNote = h("span", { class: "muted t2c-small" });
    loadStyles(ctx).then((loaded) => {
      if (!loaded.presets.length) { preset.replaceChildren(h("option", { value: "" }, "沒有可用的畫風預設集，會用預設值")); return; }
      preset.replaceChildren(...styleOptions(loaded.presets));
      preset.value = loaded.presets.some((p) => p.name === loaded.fallback) ? loaded.fallback : loaded.presets[0].name;
    }).catch((error) => {
      if (error.name === "AbortError") return;
      preset.replaceChildren(h("option", { value: "" }, "讀不到畫風清單，會用預設值"));
    });
    FE.api("/api/info", { signal: ctx.signal }).then((info) => {           // 範例的出圖不進版控，新下載的工具沒有
      if (info && info.sample_renders === false) {
        renders.checked = false;
        renders.disabled = true;
        rendersNote.textContent = "（這份範例沒有出圖，不能勾）";
      }
    }).catch(() => {});
    const browse = async () => {
      const dir = await FE.filepicker.open({ mode: "dir", title: "選擇要放新專案的上層資料夾" });
      if (dir) path.value = dir.replace(/[\\/]+$/, "") + (dir.includes("/") && !dir.includes("\\") ? "/" : "\\") + (title.value.trim() || "新作品");
    };
    const create = async () => {
      const body = {
        path: path.value.trim(), title: title.value.trim(), style_preset: preset.value || "",
        from_sample: mode.sample.checked, sample_renders: renders.checked,
      };
      const custom = style.value.trim();
      if (custom) body.style = custom;                                     // 有填才送；留空就把 style 那一欄交給預設集
      try {
        const data = await FE.api("/api/project/create", { body, signal: ctx.signal });
        T2C.setProject(data.root);
        FE.toast(`已建立：${data.root}`, "ok");
        FE.go("#/project");
      } catch (error) { FE.fail(error); }
    };
    return h("section", { class: "card stack" },
      h("h2", { class: "card-title" }, "建立一個新的專案資料夾"),
      h("div", { class: "row" }, path, h("button", { class: "btn", type: "button", onclick: browse }, "選上層資料夾…")),
      h("div", { class: "row" }, h("label", { class: "check" }, mode.blank, "空白專案"),
        h("label", { class: "check" }, mode.sample, "複製範例「屋頂的便當」（一章、兩個角色，用來試流程）"),
        h("label", { class: "check" }, renders, "連同範例的出圖（沒有 GPU 也能走完一章）", rendersNote)),
      h("label", { class: "field" }, "作品名", title),
      h("label", { class: "field" }, "畫風", preset),
      h("details", { class: "t2c-tight" },
        h("summary", { class: "muted t2c-small" }, "自訂畫風（進階）"),
        h("label", { class: "field" }, "自訂畫風字串（英文）", style)),
      h("div", { class: "row" }, h("button", { class: "btn btn-primary", type: "button", onclick: create }, "建立")));
  }

  /* ──────────────── 總覽的畫風（POST /api/project/style） ──────────────── */

  function styleCard(ctx, data) {
    const cfg = data.config || {};
    const preset = h("select", { "aria-label": "換這部作品的畫風預設集" }, h("option", { value: "" }, "載入中…"));
    const current = h("b", {}, "－");
    const note = h("div", { class: "alert alert-warn", hidden: true });
    const custom = cfg.style
      ? h("span", { class: "muted t2c-small" }, "（project.yaml 另有明寫的 style，會蓋掉預設集的那一欄；換一次畫風就清掉）")
      : null;
    let presets = [];
    let fallback = "mono";
    let value = cfg.style_preset || "";

    const show = (name) => {
      const key = name || fallback;
      current.textContent = `${styleLabel(presets, key)}（${key}）`;
    };

    loadStyles(ctx).then((loaded) => {
      presets = loaded.presets;
      fallback = loaded.fallback || fallback;
      preset.replaceChildren(...(presets.length ? styleOptions(presets) : [h("option", { value: "" }, "沒有可用的畫風預設集")]));
      preset.value = presets.some((p) => p.name === value) ? value : (presets.length ? fallback : "");
      show(value);
    }).catch((error) => {
      if (error.name === "AbortError") return;
      preset.replaceChildren(h("option", { value: "" }, "讀不到畫風清單"));
      show(value);
    });

    const apply = async () => {
      const chosen = preset.value;
      if (!chosen || chosen === value) return;
      preset.disabled = true;
      try {
        const reply = await T2C.post("/api/project/style", { preset: chosen }, ctx);
        value = reply.preset || chosen;
        if (!presets.some((p) => p.name === value)) {                      // 快取比後端舊：補上這一組，顯示才不會只剩名稱
          presets = presets.concat([{ name: value, label: (reply.resolved && reply.resolved.name) || value }]);
          preset.replaceChildren(...styleOptions(presets));
        }
        preset.value = value;
        show(value);
        FE.toast(`畫風已改成 ${styleLabel(presets, value)}（${value}）`, "ok");
        const dropped = Array.isArray(reply.dropped) ? reply.dropped : [];
        if (dropped.length) {
          note.textContent = `已拿掉 project.yaml 裡明寫的 ${dropped.join("／")}，不然會蓋掉預設集。`;
          note.hidden = false;
        } else {
          note.hidden = true;
        }
      } catch (error) {
        FE.fail(error);
        preset.value = value;
      } finally { preset.disabled = false; }
    };
    preset.addEventListener("change", apply);

    return FE.section("畫風", { color: "accent", id: "ms-prj-style", badge: preset },
      h("p", {}, "畫風：", current, custom),
      note,
      baseStylesRow(ctx, cfg.base_styles || []),
      h("p", { class: "muted t2c-small" }, "畫風改了要在分鏡／編劇本之前改；已畫好的圖不會重畫。"));
  }

  /* ──────────────── 基本畫風（GET /api/base-styles、POST /api/project/base-styles） ──────────────── */

  // 短畫風詞（Danbooru 標籤）：出圖提示詞一律放最前面（Anima 在前綴標籤之前；MOSS 在整格描述第一句）。
  // 同一組只能選一個，「畫面效果」可以疊加。清單和 Novel Studio 同一份。
  let baseCache = null;
  function loadBaseStyles(ctx) {
    if (!baseCache) {
      baseCache = T2C.get("/api/base-styles", {}, ctx).catch((error) => { baseCache = null; throw error; });
    }
    return baseCache;
  }

  function baseStylesRow(ctx, initial) {
    let names = Array.isArray(initial) ? initial.slice() : [];
    let catalog = null;
    const chips = h("span", {});
    const byName = () => {
      const map = {};
      ((catalog && catalog.groups) || []).forEach((g) => g.items.forEach((it) => { map[it.name] = it; }));
      return map;
    };
    const renderChips = () => {
      const map = byName();
      chips.replaceChildren(...(names.length
        ? names.map((n) => h("span", { class: "badge", title: (map[n] && map[n].tag) || n, style: { marginRight: "4px" } },
          map[n] ? `${map[n].zh}（${map[n].tag}）` : n))
        : [h("span", { class: "muted" }, "（沒有）")]));
    };
    loadBaseStyles(ctx).then((data) => { catalog = data; renderChips(); }).catch((error) => {
      if (error.name !== "AbortError") renderChips();
    });
    renderChips();

    const open = () => {
      if (!catalog) return FE.toast("基本畫風清單還在載入", "warn");
      let sel = names.slice();
      const boxes = {};
      const groupOf = {};
      const body = catalog.groups.map((g) => h("div", { class: "stack", style: { gap: "4px", marginBottom: "10px" } },
        h("b", {}, g.name + (g.multi ? "（可以複選）" : "（單選）")),
        h("div", { class: "row t2c-tight", style: { flexWrap: "wrap", gap: "6px 14px" } },
          g.items.map((it) => {
            groupOf[it.name] = g;
            const box = h("input", { type: "checkbox", checked: sel.includes(it.name) });
            boxes[it.name] = box;
            box.addEventListener("change", () => {
              if (box.checked && !g.multi) {                   // 同組只留這一個
                g.items.forEach((other) => {
                  if (other.name !== it.name && boxes[other.name]) boxes[other.name].checked = false;
                });
                sel = sel.filter((n) => groupOf[n] !== g);
              }
              sel = box.checked ? sel.filter((n) => n !== it.name).concat([it.name]) : sel.filter((n) => n !== it.name);
            });
            return h("label", { class: "row t2c-tight", title: it.note || it.tag, style: { gap: "4px" } }, box,
              h("span", {}, it.zh), h("span", { class: "muted t2c-small" }, it.tag));
          }))));
      FE.modal({
        title: "基本畫風",
        body: h("div", { class: "stack" }, h("p", { class: "muted t2c-small" }, "出圖時放在提示詞最前面；一個詞就能明顯改變畫風，建議合計不超過 3 個。"), h("p", { class: "muted t2c-small" }, "和畫風預設集、Anima 前綴標籤衝突時以基本畫風為準：例如選了色調，就拿掉 monochrome、black and white；選了上色方式，就拿掉 screentone。"), ...body),
        foot: (done) => [
          h("button", { class: "btn", type: "button", onclick: () => { Object.values(boxes).forEach((b) => { b.checked = false; }); sel = []; } }, "全部取消"),
          h("span", { class: "grow" }),
          h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消"),
          h("button", {
            class: "btn btn-primary", type: "button",
            onclick: async () => {
              try {
                const reply = await T2C.post("/api/project/base-styles", { names: sel }, ctx);
                names = reply.base_styles || [];
                renderChips();
                FE.toast("基本畫風已儲存；之後出的圖才會套用", "ok");
                done(true);
              } catch (error) { FE.fail(error); }
            },
          }, "儲存"),
        ],
      });
    };

    return h("div", { class: "row t2c-tight", style: { flexWrap: "wrap" } },
      h("span", {}, "基本畫風："), chips,
      h("button", { class: "btn", type: "button", onclick: open }, "選基本畫風"));
  }

  /* ──────────────── 總覽的組版後處理（網點／限定色碼表） ──────────────── */

  // 組版後處理的設定表單（專案設定頁和「組版測試／單圖處理」頁共用）。
  // 回傳 { el, value(), onchange }；value() 是送給後端的 finish 設定。
  function finishForm(ctx, initial, opts) {
    const onchange = (opts && opts.onchange) || null;
    const fin = Object.assign({
      mode: "off", preset: "", tone_style: "dots", tone_cell: 4.5, tone_angle: 45,
      black_cut: 0.18, white_cut: 0.86, contrast: 1.0, sharpen: 0.0, line_strength: 1.0, line_crisp: false,
      ink_color: "#141414", paper_color: "#FFFFFF",
      colors: ["#141414", "#555555", "#B8B8B8", "#FFFFFF"], dither: 0.05, blend: 1.0,
      sheet_light: 0.18, sheet_dark: 0.42, gradation: 1.0, white_lines: 0.4,
    }, initial || {});

    let activePreset = fin.preset || "";
    const modeSel = h("select", { "aria-label": "組版後處理模式" },
      h("option", { value: "off" }, "關閉（保留原圖色彩）"),
      h("option", { value: "screentone" }, "程序化漫畫網點（Screentone）"),
      h("option", { value: "palette" }, "嚴格限定色碼表（Palette）"));
    modeSel.value = fin.mode || "off";

    const toneStyleSel = h("select", { "aria-label": "網點樣式" },
      h("option", { value: "dots" }, "圓點網點（Dots）"),
      h("option", { value: "hatch" }, "鋼筆排線（Hatching）"),
      h("option", { value: "crosshatch" }, "交叉排線（Cross-hatching）"),
      h("option", { value: "bayer" }, "有序網點（Bayer 4×4）"),
      h("option", { value: "flat" }, "連續灰階（Flat）"),
      h("option", { value: "sheet" }, "網點紙（四階＋漸層網）"));
    toneStyleSel.value = fin.tone_style || "dots";

    const numInput = (val, step, min, max) => h("input", { type: "number", value: String(val), step: String(step), min: String(min), max: String(max), style: { width: "6rem" } });
    const cellIn = numInput(fin.tone_cell, 0.5, 2, 16);
    const angleIn = numInput(fin.tone_angle, 5, 0, 90);
    const blackIn = numInput(fin.black_cut, 0.02, 0, 0.7);
    const whiteIn = numInput(fin.white_cut, 0.02, 0.3, 1);
    const contrastIn = numInput(fin.contrast ?? 1.0, 0.1, 0.5, 2.5);
    const sharpenIn = numInput(fin.sharpen ?? 0.0, 0.2, 0, 3);
    const lineStrengthIn = numInput(fin.line_strength ?? 1.0, 0.2, 0, 3);
    const lineCrispBox = h("input", { type: "checkbox", checked: Boolean(fin.line_crisp) });
    // 網點紙（四階）專用
    const sheetLightIn = numInput(fin.sheet_light ?? 0.18, 0.01, 0.02, 0.9);
    const sheetDarkIn = numInput(fin.sheet_dark ?? 0.42, 0.01, 0.02, 0.95);
    const gradationIn = numInput(fin.gradation ?? 1.0, 0.05, 0, 1);
    const whiteLinesIn = numInput(fin.white_lines ?? 0.4, 0.05, 0, 1);
    const sheetRow = h("div", { class: "row" },
      h("label", { class: "field", title: "淺網那一階的網點覆蓋率" }, "淺網濃度（0.02–0.9）", sheetLightIn),
      h("label", { class: "field", title: "深網那一階的網點覆蓋率" }, "深網濃度（0.02–0.95）", sheetDarkIn),
      h("label", { class: "field", title: "原圖是平滑漸層的地方，網點跟著明暗連續變化；0＝只用四階平塗" }, "漸層網（0–1）", gradationIn),
      h("label", { class: "field", title: "實黑裡的主要摺痕、接縫挖成細白線；0＝不挖" }, "實黑白線（0–1）", whiteLinesIn));
    const syncSheet = () => { sheetRow.hidden = toneStyleSel.value !== "sheet"; };
    toneStyleSel.addEventListener("change", syncSheet);
    syncSheet();

    const makeColorPair = (initial) => {
      const hex = /^#[0-9a-fA-F]{6}$/.test(initial || "") ? initial.toUpperCase() : "#141414";
      const text = h("input", { type: "text", value: hex, spellcheck: "false", style: { width: "6.5rem" } });
      const picker = h("input", { type: "color", value: hex, style: { width: "2rem", height: "1.9rem", padding: "0", border: "none", background: "none", cursor: "pointer" } });
      picker.addEventListener("input", () => { text.value = picker.value.toUpperCase(); renderSwatches(); });
      text.addEventListener("input", () => {
        const v = text.value.trim();
        if (/^#[0-9a-fA-F]{6}$/.test(v)) picker.value = v;
        renderSwatches();
      });
      return { text, picker, set: (v) => { const c = /^#[0-9a-fA-F]{6}$/.test(v || "") ? v.toUpperCase() : "#141414"; text.value = c; picker.value = c; } };
    };
    const inkPair = makeColorPair(fin.ink_color || "#141414");
    const paperPair = makeColorPair(fin.paper_color || "#FFFFFF");
    const colorsIn = h("input", { type: "text", class: "grow", value: Array.isArray(fin.colors) ? fin.colors.join(", ") : String(fin.colors || ""), spellcheck: "false", placeholder: "#141414, #555555, #B8B8B8, #FFFFFF" });
    const ditherIn = numInput(fin.dither, 0.01, 0, 0.25);
    const blendIn = numInput(fin.blend, 0.05, 0, 1);
    const descEl = h("p", { class: "muted t2c-small" }, "在組版縮放後、疊上對話框前套用；調整後無需重跑 ComfyUI，直接看頁面預覽或重新輸出頁面即可生效。");
    const swatches = h("div", { class: "row t2c-tight" });
    const presetBar = h("div", { class: "row t2c-tight t2c-presets", style: { flexWrap: "wrap" } }, h("span", { class: "muted t2c-small" }, "載入色表預設中…"));

    const swatchDots = (colors) => h("span", { style: { display: "inline-flex", gap: "2px", verticalAlign: "middle", marginRight: "4px" } },
      (colors || []).slice(0, 6).map((c) => h("span", {
        style: { display: "inline-block", width: "10px", height: "10px", borderRadius: "50%", background: c, border: "1px solid rgba(128,128,128,.45)" },
      })));

    const renderSwatches = () => {
      const codes = modeSel.value === "screentone"
        ? [inkPair.text.value.trim(), paperPair.text.value.trim()]
        : colorsIn.value.split(/[\s,，;；\n]+/).map((s) => s.trim()).filter(Boolean);
      swatches.replaceChildren(...codes.filter((c) => /^#?[0-9a-fA-F]{6}$/.test(c)).map((c) => {
        const hex = c.startsWith("#") ? c.toUpperCase() : `#${c.toUpperCase()}`;
        return h("span", { title: hex, style: { display: "inline-block", width: "18px", height: "18px", borderRadius: "4px", border: "1px solid var(--border)", background: hex } });
      }));
    };

    const toneBox = h("div", { class: "stack t2c-tight" },
      h("div", { class: "row" },
        h("label", { class: "field" }, "網點樣式", toneStyleSel),
        h("label", { class: "field" }, "網格大小（px）", cellIn),
        h("label", { class: "field" }, "角度（°）", angleIn),
        h("label", { class: "field" }, "黑切（0–0.7）", blackIn),
        h("label", { class: "field" }, "白切（0.3–1）", whiteIn)),
      sheetRow,
      h("div", { class: "row" },
        h("label", { class: "field", title: "1.0＝原樣；大於 1 拉開黑白對比（彩圖轉黑白建議 1.2–1.5）" }, "對比強化（0.5–2.5）", contrastIn),
        h("label", { class: "field", title: "轉網點前先做 UnsharpMask 銳化（0＝關閉；彩圖建議 1.0–1.8）" }, "前置銳化（0–3）", sharpenIn),
        h("label", { class: "field", title: "0＝關閉細墨線保護；1.0＝預設；1.5–2.5 更積極壓黑細線" }, "墨線強化（0–3）", lineStrengthIn),
        h("label", { class: "check", title: "把偵測到的墨線做硬邊二值壓黑，去除灰邊、線條更俐落" }, lineCrispBox, "銳利墨線（二值壓黑）")),
      h("div", { class: "row" },
        h("label", { class: "field" }, "墨色", h("div", { class: "row t2c-tight" }, inkPair.picker, inkPair.text)),
        h("label", { class: "field" }, "紙色", h("div", { class: "row t2c-tight" }, paperPair.picker, paperPair.text))));

    // 分區網點：人物／背景（動漫人物去背）、背景分遠近（深度）、人物分皮膚／頭髮／衣服（顏色分群）
    const regDefaults = {
      person: { tone: "same", tone_style: "dots", tone_cell: 4.5, tone_angle: 45, lighten: 0 },
      background: { tone: "custom", tone_style: "dots", tone_cell: 4.0, tone_angle: 75, lighten: 0.25 },
      far: { tone: "custom", tone_style: "dots", tone_cell: 3.5, tone_angle: 75, lighten: 0.55 },
      skin: { tone: "same", tone_style: "dots", tone_cell: 4.5, tone_angle: 45, lighten: 0.5 },
      hair: { tone: "same", tone_style: "dots", tone_cell: 4.5, tone_angle: 45, lighten: 0 },
      clothes: { tone: "same", tone_style: "dots", tone_cell: 4.5, tone_angle: 45, lighten: 0 },
    };
    const reg = fin.regions || {};
    const regEnabled = h("input", { type: "checkbox", checked: Boolean(reg.enabled) });
    const useDepth = h("input", { type: "checkbox", checked: Boolean(reg.use_depth) });
    const depthSplit = numInput(reg.depth_split ?? 0.35, 0.05, 0.05, 0.95);
    const useParts = h("input", { type: "checkbox", checked: Boolean(reg.use_parts) });
    const regionRow = (key, label, toneAria, styleAria) => {
      const r = Object.assign({}, regDefaults[key], reg[key] || {});
      const toneSel = h("select", { "aria-label": toneAria },
        h("option", { value: "same" }, "沿用上面的網點設定"),
        h("option", { value: "custom" }, "這一區自己設定"),
        h("option", { value: "lines" }, "不上網點（只留線稿與實黑）"),
        h("option", { value: "solid" }, "整區塗墨（只留高光）"));
      toneSel.value = r.tone;
      const styleSel = toneStyleSel.cloneNode(true);
      styleSel.setAttribute("aria-label", styleAria);
      styleSel.value = r.tone_style;
      const cell = numInput(r.tone_cell, 0.5, 2, 16);
      const angle = numInput(r.tone_angle, 5, 0, 90);
      const lighten = numInput(r.lighten, 0.05, 0, 0.9);
      const customBits = h("span", { class: "row t2c-tight" },
        h("label", { class: "field" }, "樣式", styleSel),
        h("label", { class: "field" }, "網格（px）", cell),
        h("label", { class: "field" }, "角度（°）", angle));
      const lightenField = h("label", { class: "field", title: "0＝不變；越大中間調越亮、網點越稀（背景常用 0.2–0.4）" }, "淡化（0–0.9）", lighten);
      const sync = () => {
        customBits.hidden = toneSel.value !== "custom";
        lightenField.hidden = toneSel.value === "lines" || toneSel.value === "solid";
      };
      toneSel.addEventListener("change", sync);
      sync();
      return {
        el: h("div", { class: "row", style: { flexWrap: "wrap", alignItems: "flex-end" } },
          h("strong", { style: { minWidth: "3rem" } }, label), h("label", { class: "field" }, "網點", toneSel), customBits, lightenField),
        value: () => ({ tone: toneSel.value, tone_style: styleSel.value, tone_cell: Number(cell.value),
          tone_angle: Number(angle.value), lighten: Number(lighten.value) }),
      };
    };
    const rows = {
      person: regionRow("person", "人物", "人物的網點", "人物的網點樣式"),
      background: regionRow("background", "背景", "背景的網點", "背景的網點樣式"),
      far: regionRow("far", "遠景", "遠景的網點", "遠景的網點樣式"),
      skin: regionRow("skin", "皮膚", "皮膚的網點", "皮膚的網點樣式"),
      hair: regionRow("hair", "頭髮", "頭髮的網點", "頭髮的網點樣式"),
      clothes: regionRow("clothes", "衣服", "衣服的網點", "衣服的網點樣式"),
    };
    const depthBody = h("div", { class: "stack t2c-tight", style: { paddingLeft: "1.2rem" } },
      h("label", { class: "field", title: "深度低於這個值（0＝最遠、1＝最近）的背景算遠景；人物永遠不算遠景" }, "遠景界線（0.05–0.95）", depthSplit),
      rows.far.el);
    const partsBody = h("div", { class: "stack t2c-tight", style: { paddingLeft: "1.2rem" } },
      rows.skin.el, rows.hair.el, rows.clothes.el,
      h("p", { class: "muted t2c-small" },
        "依顏色分群，不是語意分割：同色的頭髮和衣服、膚色系的衣服可能分錯。有臉框偵測模型時會準很多。分錯可以到「組版測試／單圖處理」下載遮罩修正後傳回。"));
    const regBody = h("div", { class: "stack t2c-tight" }, rows.person.el, rows.background.el,
      h("label", { class: "check" }, useDepth, " 背景再分遠近（需要深度模型）"), depthBody,
      h("label", { class: "check" }, useParts, " 人物再分皮膚／頭髮／衣服"), partsBody,
      h("p", { class: "muted t2c-small" },
        "需要在「設定 → 模型」下載「動漫人物去背」。每張生成圖第一次組版時算一次人物遮罩（CPU 約 1–3 秒），存在作品的 build/regions/，之後直接重用；遮罩不準可以用修圖軟體修那張 PNG。背景和人物的網點角度錯開（例如 45° 和 75°），重疊處比較不會出現摩爾紋。"));
    const syncReg = () => {
      regBody.hidden = !regEnabled.checked;
      depthBody.hidden = !useDepth.checked;
      partsBody.hidden = !useParts.checked;
    };
    [regEnabled, useDepth, useParts].forEach((box) => box.addEventListener("change", syncReg));
    syncReg();
    const regionBox = h("div", { class: "stack t2c-tight", style: { borderTop: "1px dashed var(--border)", paddingTop: "8px" } },
      h("label", { class: "check" }, regEnabled, " 人物／背景分開上網點"),
      regBody);
    // 分區網點改放在自己的摺疊區（見下面的 folds）

    const palBox = h("div", { class: "row" },
      h("label", { class: "field grow" }, "色碼清單（逗號分隔 Hex）", colorsIn),
      h("label", { class: "field" }, "抖動（0–0.25）", ditherIn));

    const commonRow = h("div", { class: "row" },
      h("label", { class: "field" }, "套用強度（0–1）", blendIn),
      swatches);

    // 畫風濾鏡（固定濾鏡，網點之前）＋描邊與紙材（網點之後）；模式「關閉」時也能單獨用
    const st = Object.assign({ filter: "none", strength: 1, edge: 0.5, line_width: 1, keep_shading: 0, colors: 10, smooth: 2,
      misregister: 3, cell: 6, threshold: 0.5, ink: "pink_blue", outline: false, paper: "none", paper_strength: 0.5 }, fin.style || {});
    const filterSel = h("select", { "aria-label": "畫風濾鏡" },
      h("option", { value: "none" }, "不用"),
      h("option", { value: "lineart" }, "純線稿"),
      h("option", { value: "cel" }, "賽璐璐平塗"),
      h("option", { value: "pencil" }, "鉛筆素描"),
      h("option", { value: "retro_print" }, "復古印刷（套色錯位）"),
      h("option", { value: "watercolor" }, "水彩"),
      h("option", { value: "ink_wash" }, "水墨"),
      h("option", { value: "woodcut" }, "木刻版畫"),
      h("option", { value: "riso" }, "孔版印刷（Riso 雙色）"),
      h("option", { value: "pixel" }, "像素風"),
      h("option", { value: "dither" }, "點陣（1-bit 黑白）"),
      h("option", { value: "stipple" }, "點描"),
      h("option", { value: "crosshatch" }, "排線"),
      h("option", { value: "pop_art" }, "普普風（大圓點）"));
    filterSel.value = st.filter;
    const fStrength = numInput(st.strength, 0.05, 0, 1);
    const fEdge = numInput(st.edge, 0.05, 0, 1);
    const fWidth = numInput(st.line_width, 1, 1, 4);
    const fKeep = numInput(st.keep_shading, 0.05, 0, 1);
    const fColors = numInput(st.colors, 1, 3, 24);
    const fSmooth = numInput(st.smooth, 1, 0, 6);
    const fMis = numInput(st.misregister, 1, 0, 10);
    const fCell = numInput(st.cell, 1, 2, 32);
    const fThreshold = numInput(st.threshold, 0.05, 0, 1);
    const inkSel = h("select", { "aria-label": "油墨" },
      h("option", { value: "pink_blue" }, "螢光粉＋藍"),
      h("option", { value: "red_teal" }, "紅＋青綠"),
      h("option", { value: "orange_navy" }, "橘＋深藍"),
      h("option", { value: "green_purple" }, "綠＋紫"),
      h("option", { value: "yellow_black" }, "黃＋黑"));
    inkSel.value = st.ink || "pink_blue";
    const outlineBox = h("input", { type: "checkbox", checked: Boolean(st.outline) });
    const paperSel = h("select", { "aria-label": "紙材" },
      h("option", { value: "none" }, "不用"),
      h("option", { value: "newsprint" }, "新聞紙"),
      h("option", { value: "washi" }, "和紙"),
      h("option", { value: "watercolor" }, "水彩紙"),
      h("option", { value: "aged" }, "泛黃舊紙"),
      h("option", { value: "canvas" }, "畫布"),
      h("option", { value: "kraft" }, "牛皮紙"));
    paperSel.value = st.paper;
    const paperStrength = numInput(st.paper_strength, 0.05, 0, 1);
    const fld = (label, input, title) => h("label", { class: "field", title: title || null }, label, input);
    const keepField = fld("保留明暗（0–1）", fKeep, "0＝純黑白線稿；0.3–0.5 再把模式設成網點，就是「線稿＋淡網點」");
    const colorsField = fld("顏色數（3–24）", fColors);
    const smoothField = fld("平滑（0–6）", fSmooth, "越大色塊越乾淨，但細節越少");
    const misField = fld("錯位（px）", fMis, "色版錯開的像素，0＝不錯位");
    const cellField = fld("格子／點大小（2–32 px）", fCell, "像素格、點陣、點描的點、排線與刀痕的間距、普普圓點的大小");
    const thresholdField = fld("黑的比例（0–1）", fThreshold, "越大黑的部分越多；依整張圖的明暗分布算，暗圖亮圖都適用");
    const inkField = fld("油墨", inkSel, "第一色印彩色部分，第二色印暗部");
    const edgeField = fld("線條靈敏度（0–1）", fEdge, "越大抓到越多細線");
    const widthField = fld("線寬（1–4）", fWidth);
    const lineFields = h("div", { class: "row" },
      edgeField,
      widthField,
      fld("濾鏡強度（0–1）", fStrength, "濾鏡結果和原圖混合的比例"));
    const filterExtra = h("div", { class: "row" }, keepField, colorsField, smoothField, misField, cellField, thresholdField, inkField);
    const show = (node, on) => { node.style.display = on ? "" : "none"; };   // .field／.row 有 display，hidden 屬性壓不過
    const syncFilter = () => {
      const f = filterSel.value;
      show(lineFields, f !== "none" || outlineBox.checked);
      show(fStrength.closest("label"), f !== "none");
      const noLines = ["pixel", "dither", "riso"].includes(f) && !outlineBox.checked;   // 這幾種不抓線
      show(edgeField, !noLines);
      show(widthField, !noLines);
      const uses = {
        keep: ["lineart"], colors: ["cel", "watercolor", "ink_wash", "pixel", "pop_art"],
        smooth: ["cel", "watercolor", "ink_wash", "woodcut", "pop_art"], mis: ["retro_print", "riso"],
        cell: ["woodcut", "riso", "pixel", "dither", "stipple", "crosshatch", "pop_art"], threshold: ["woodcut"], ink: ["riso"],
      };
      const pairs = [[keepField, "keep"], [colorsField, "colors"], [smoothField, "smooth"], [misField, "mis"],
        [cellField, "cell"], [thresholdField, "threshold"], [inkField, "ink"]];
      pairs.forEach(([node, key]) => show(node, uses[key].includes(f)));
      show(filterExtra, pairs.some(([, key]) => uses[key].includes(f)));
      show(paperStrength.closest("label"), paperSel.value !== "none");
    };
    [filterSel, outlineBox, paperSel].forEach((x) => x.addEventListener("change", syncFilter));
    const styleBox = h("div", { class: "stack t2c-tight", style: { borderTop: "1px dashed var(--line)", paddingTop: "8px" } },
      h("div", { class: "row" }, fld("畫風濾鏡", filterSel), h("label", { class: "check" }, outlineBox, " 最後再描一次墨線")),
      lineFields,
      filterExtra,
      h("div", { class: "row" }, fld("紙材", paperSel), fld("紙材強度（0–1）", paperStrength)),
      h("p", { class: "muted t2c-small" },
        "順序：畫風濾鏡 → 網點／色表 → 描邊 → 紙材。模式設成「關閉」時只套濾鏡與紙材；純線稿保留一點明暗再開網點，就是傳統的線稿＋網點。"));
    syncFilter();

    let palettes = {};
    const drawPresetBar = () => {
      const entries = Object.entries(palettes);
      if (!entries.length) return;
      presetBar.replaceChildren(...entries.map(([id, p]) => {
        const active = activePreset === id && modeSel.value === p.mode;
        return h("button", {
          class: active ? "btn btn-sm btn-primary" : "btn btn-sm",
          type: "button",
          title: p.description || p.name || id,
          onclick: () => {
            activePreset = id;
            modeSel.value = p.mode || "off";
            toneStyleSel.value = p.tone_style || "dots";
            syncSheet();
            cellIn.value = String(p.tone_cell ?? 4.5);
            angleIn.value = String(p.tone_angle ?? 45);
            blackIn.value = String(p.black_cut ?? 0.18);
            whiteIn.value = String(p.white_cut ?? 0.86);
            contrastIn.value = String(p.contrast ?? 1.0);
            sharpenIn.value = String(p.sharpen ?? 0.0);
            lineStrengthIn.value = String(p.line_strength ?? 1.0);
            lineCrispBox.checked = Boolean(p.line_crisp);
            inkPair.set(p.ink_color || "#141414");
            paperPair.set(p.paper_color || "#FFFFFF");
            colorsIn.value = Array.isArray(p.colors) ? p.colors.join(", ") : String(p.colors || "");
            ditherIn.value = String(p.dither ?? 0.05);
            blendIn.value = String(p.blend ?? 1.0);
            if (p.description) descEl.textContent = p.description;
            syncVisibility();
            if (onchange) onchange();
          },
        }, swatchDots(p.colors || [p.ink_color, p.paper_color].filter(Boolean)), p.name || id);
      }));
    };

    let folds = null;                 // 二層摺疊區（下面建好後才有）
    const syncVisibility = () => {
      const m = modeSel.value;
      if (folds) {
        folds.tone.hidden = m !== "screentone";
        folds.regions.hidden = m !== "screentone";
        folds.palette.hidden = m !== "palette";
        refreshNotes();
      }
      toneBox.hidden = false;
      palBox.hidden = false;
      commonRow.hidden = m === "off";
      renderSwatches();
      drawPresetBar();
    };
    modeSel.addEventListener("change", syncVisibility);
    colorsIn.addEventListener("input", renderSwatches);

    FE.api("/api/finish/palettes", { signal: ctx.signal }).then((reply) => {
      palettes = (reply && reply.palettes) || {};
      drawPresetBar();
    }).catch((err) => {
      if (err.name === "AbortError") return;
      presetBar.replaceChildren(h("span", { class: "muted t2c-small" }, "讀不到預設清單"));
    });

    const value = () => ({
      mode: modeSel.value,
      preset: activePreset || "",
      tone_style: toneStyleSel.value,
      tone_cell: Number(cellIn.value),
      tone_angle: Number(angleIn.value),
      black_cut: Number(blackIn.value),
      white_cut: Number(whiteIn.value),
      contrast: Number(contrastIn.value),
      sharpen: Number(sharpenIn.value),
      line_strength: Number(lineStrengthIn.value),
      line_crisp: Boolean(lineCrispBox.checked),
      ink_color: inkPair.text.value.trim(),
      paper_color: paperPair.text.value.trim(),
      colors: colorsIn.value,
      dither: Number(ditherIn.value),
      blend: Number(blendIn.value),
      sheet_light: Number(sheetLightIn.value),
      sheet_dark: Number(sheetDarkIn.value),
      gradation: Number(gradationIn.value),
      white_lines: Number(whiteLinesIn.value),
      regions: Object.assign({
        enabled: Boolean(regEnabled.checked),
        use_depth: Boolean(useDepth.checked),
        depth_split: Number(depthSplit.value),
        use_parts: Boolean(useParts.checked),
      }, Object.fromEntries(Object.entries(rows).map(([k, row]) => [k, row.value()]))),
      style: {
        filter: filterSel.value, strength: Number(fStrength.value), edge: Number(fEdge.value),
        line_width: Number(fWidth.value), keep_shading: Number(fKeep.value), colors: Number(fColors.value),
        smooth: Number(fSmooth.value), misregister: Number(fMis.value), outline: Boolean(outlineBox.checked),
        cell: Number(fCell.value), threshold: Number(fThreshold.value), ink: inkSel.value,
        paper: paperSel.value, paper_strength: Number(paperStrength.value),
      },
    });

    // 二層摺疊：設定項目很多，分成幾個可收合的小區；開合狀態記在瀏覽器裡
    const fold = (key, title, body, openByDefault) => {
      const stored = FE.store.get("finish.fold." + key, null);
      const det = h("details", { class: "t2c-fold", open: stored === null ? Boolean(openByDefault) : Boolean(stored) },
        h("summary", {}, h("span", { class: "t2c-fold-title" }, title), h("span", { class: "t2c-fold-note" })),
        h("div", { class: "t2c-fold-body" }, body));
      det.addEventListener("toggle", () => FE.store.set("finish.fold." + key, det.open));
      return det;
    };
    const presetFold = fold("presets", "色表預設", presetBar, false);
    const styleFold = fold("style", "畫風濾鏡與紙材", styleBox, filterSel.value !== "none" || paperSel.value !== "none" || outlineBox.checked);
    const toneFold = fold("tone", "網點設定", toneBox, true);
    const regionFold = fold("regions", "分區網點（人物／背景／遠近／皮膚頭髮衣服）", regionBox, regEnabled.checked);
    const palFold = fold("palette", "色碼表", palBox, true);
    styleBox.style.borderTop = "0";
    styleBox.style.paddingTop = "0";
    regionBox.style.borderTop = "0";
    regionBox.style.paddingTop = "0";
    // 收起來時，在標題旁邊顯示目前的重點設定
    const setNote = (det, text) => { det.querySelector(".t2c-fold-note").textContent = text || ""; };
    const refreshNotes = () => {
      setNote(presetFold, activePreset && palettes[activePreset] ? palettes[activePreset].name : "");
      const fl = filterSel.options[filterSel.selectedIndex];
      const pp = paperSel.options[paperSel.selectedIndex];
      setNote(styleFold, [filterSel.value !== "none" ? fl.textContent : "", outlineBox.checked ? "描線" : "",
        paperSel.value !== "none" ? pp.textContent : ""].filter(Boolean).join("・"));
      setNote(toneFold, toneStyleSel.options[toneStyleSel.selectedIndex].textContent + " " + cellIn.value + " px");
      setNote(regionFold, regEnabled.checked ? "開" : "關");
      setNote(palFold, (colorsIn.value.match(/#[0-9a-f]{3,8}/gi) || []).length + " 色");
    };
    const el = h("div", { class: "stack" },
      h("div", { class: "row" }, h("label", { class: "field" }, "模式", modeSel)),
      presetFold,
      styleFold,
      toneFold,
      regionFold,
      palFold,
      commonRow,
      descEl);
    folds = { tone: toneFold, regions: regionFold, palette: palFold };
    syncVisibility();
    el.addEventListener("change", refreshNotes);
    el.addEventListener("input", refreshNotes);
    refreshNotes();
    if (onchange) {
      el.addEventListener("change", () => onchange());
      el.addEventListener("input", (ev) => { if (ev.target && ev.target.type !== "text") onchange(); });
    }
    return { el, value };
  }
  T2C.finishForm = finishForm;

  function finishCard(ctx, data) {
    const form = finishForm(ctx, (data.config && data.config.finish) || {});
    const saveBtn = h("button", { class: "btn btn-primary btn-sm", type: "button" }, "儲存組版後處理");
    saveBtn.addEventListener("click", async () => {
      saveBtn.disabled = true;
      try {
        const payload = form.value();
        await T2C.post("/api/project/finish", { finish: payload }, ctx);
        FE.toast(payload.mode === "off" ? "已關閉組版後處理" : "已儲存組版後處理設定", "ok");
      } catch (err) {
        FE.fail(err);
      } finally {
        saveBtn.disabled = false;
      }
    });
    const finMode = ((data.config || {}).finish || {}).mode || "off";
    return FE.section("組版後處理（網點／限定色碼表）", {
      color: "ok", id: "ms-prj-finish", collapsed: finMode === "off", sub: finMode === "off" ? "" : finMode,
      badge: h("div", { class: "row" },
        h("a", { class: "btn btn-sm", href: "#/finish-lab" }, "到單圖測試調整"),
        saveBtn),
    }, form.el);
  }

  /* ──────────────── 專案專屬 LoRA（疊加／取代 ComfyUI profile） ──────────────── */

  function lorasCard(ctx, data) {
    const cfg = data.config || {};
    let rows = (Array.isArray(cfg.loras) ? cfg.loras : []).map((x) => ({
      name: String(x.name || ""),
      strength: Number(x.strength ?? 1.0),
      on: x.on !== false,
    }));
    let mode = cfg.lora_mode === "replace" ? "replace" : "append";
    let comfyLoras = [];
    const tableHost = h("div");
    const fetchStatus = h("span", { class: "muted t2c-small" });
    const modeSel = h("select", { "aria-label": "專案 LoRA 模式", onchange: () => { mode = modeSel.value; } },
      h("option", { value: "append", selected: mode === "append" }, "疊加在全域 profile LoRA 之後（append）"),
      h("option", { value: "replace", selected: mode === "replace" }, "取代全域 profile LoRA（replace）"));

    const drawTable = () => {
      if (!rows.length) {
        tableHost.replaceChildren(h("p", { class: "muted t2c-small" }, "目前沒有專案專屬 LoRA（直接使用 ComfyUI profile 的設定）。"));
        return;
      }
      const listId = "t2c-proj-loras-datalist";
      const datalist = comfyLoras.length
        ? h("datalist", { id: listId }, comfyLoras.map((n) => h("option", { value: n })))
        : null;
      tableHost.replaceChildren(
        datalist,
        h("div", { class: "table-wrap" }, h("table", { class: "table" },
          h("thead", {}, h("tr", {}, ["啟用", "LoRA 檔名（含子資料夾）", "強度", ""].map((t) => h("th", {}, t)))),
          h("tbody", {}, rows.map((row, idx) => h("tr", {},
            h("td", {}, h("input", { type: "checkbox", checked: row.on, onchange: (e) => { row.on = e.target.checked; } })),
            h("td", {}, h("input", { type: "text", value: row.name, list: comfyLoras.length ? listId : undefined,
              placeholder: "例如 style/manga_ink.safetensors", style: { width: "100%" },
              oninput: (e) => { row.name = e.target.value; } })),
            h("td", {}, h("input", { type: "number", step: "0.05", min: "-2", max: "2", value: String(row.strength),
              style: { width: "5.5rem" }, oninput: (e) => { row.strength = Number(e.target.value); } })),
            h("td", {}, h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => { rows.splice(idx, 1); drawTable(); } }, "刪除"))))))));
    };
    drawTable();

    const saveBtn = h("button", { class: "btn btn-primary btn-sm", type: "button" }, "儲存專案 LoRA");
    saveBtn.addEventListener("click", async () => {
      saveBtn.disabled = true;
      try {
        await T2C.post("/api/project/loras", { loras: rows, lora_mode: mode }, ctx);
        FE.toast("已儲存專案 LoRA 設定", "ok");
      } catch (err) { FE.fail(err); } finally { saveBtn.disabled = false; }
    });

    return FE.section("專案專屬 LoRA", {
      color: "warn", id: "ms-prj-loras", collapsed: !rows.length, sub: rows.length ? String(rows.length) : "",
      badge: saveBtn,
    },
      h("div", { class: "row" }, h("label", { class: "field" }, "套用模式", modeSel)),
      tableHost,
      h("div", { class: "row t2c-tight" },
        h("button", { class: "btn btn-sm", type: "button", onclick: () => { rows.push({ name: "", strength: 1.0, on: true }); drawTable(); } }, "新增 LoRA"),
        h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: async () => {
          fetchStatus.textContent = "抓清單中…";
          try {
            const m = await FE.api("/api/comfy/models", { signal: ctx.signal });
            comfyLoras = (m && m.lora) || [];
            fetchStatus.textContent = m && m.ok ? `✓ 抓到 ${comfyLoras.length} 個 LoRA` : (m && m.message) || "抓不到清單";
            drawTable();
          } catch (err) {
            if (err.name === "AbortError") return;
            fetchStatus.textContent = `✕ ${err.message}`;
          }
        } }, "抓 ComfyUI LoRA 清單"),
        fetchStatus));
  }

  /* ──────────────── 專案嵌字與字型預設 ──────────────── */

  function letteringCard(ctx, data) {
    const letCfg = (data.config && data.config.lettering) || {};
    const vertical = h("input", { type: "checkbox", checked: letCfg.vertical !== false });
    const dialoguePt = h("input", { type: "number", step: "0.5", min: "4", max: "30", value: letCfg.dialogue_pt ?? "", placeholder: "預設 9", style: { width: "6rem" } });
    const narrationPt = h("input", { type: "number", step: "0.5", min: "4", max: "30", value: letCfg.narration_pt ?? "", placeholder: "預設 8.5", style: { width: "6rem" } });
    const fontIn = (key, label) => {
      const inp = h("input", { type: "text", value: letCfg[key] || "", placeholder: "留空＝沿用 config.json 全域字型（例如 NotoSansTC-Regular.otf）", class: "grow" });
      return { inp, row: h("label", { class: "field" }, label, inp) };
    };
    const fDialogue = fontIn("dialogue_font", "對白字型");
    const fShout = fontIn("shout_font", "喊叫字型");
    const fNarration = fontIn("narration_font", "旁白字型");
    const fSfx = fontIn("sfx_font", "狀聲詞字型");

    const saveBtn = h("button", { class: "btn btn-primary btn-sm", type: "button" }, "儲存嵌字與字型");
    saveBtn.addEventListener("click", async () => {
      saveBtn.disabled = true;
      try {
        const payload = {
          vertical: vertical.checked,
          dialogue_pt: dialoguePt.value.trim() === "" ? null : Number(dialoguePt.value),
          narration_pt: narrationPt.value.trim() === "" ? null : Number(narrationPt.value),
          dialogue_font: fDialogue.inp.value.trim(),
          shout_font: fShout.inp.value.trim(),
          narration_font: fNarration.inp.value.trim(),
          sfx_font: fSfx.inp.value.trim(),
        };
        await T2C.post("/api/project/lettering", { lettering: payload }, ctx);
        FE.toast("已儲存專案嵌字與字型設定", "ok");
      } catch (err) { FE.fail(err); } finally { saveBtn.disabled = false; }
    });

    return h("section", { class: "card stack" },
      h("div", { class: "row" },
        h("h2", { class: "card-title grow" }, "嵌字與字型（覆蓋全域預設）"),
        saveBtn),
      h("p", { class: "muted t2c-small" }, "這裡的設定寫入 project.yaml 的 lettering，只影響這部作品；留空欄位會自動沿用「設定」頁的全域字型。"),
      h("div", { class: "row" },
        h("label", { class: "check" }, vertical, "直排（日漫由右至左）"),
        h("label", { class: "field" }, "對白字級（pt）", dialoguePt),
        h("label", { class: "field" }, "旁白字級（pt）", narrationPt)),
      fDialogue.row, fShout.row, fNarration.row, fSfx.row);
  }

  /* ──────────────── 匯入整本切章（/api/import/plan → /api/import/commit） ──────────────── */

  function importDialog(ctx) {
    const file = h("input", { type: "text", class: "grow", spellcheck: "false", placeholder: "小說檔的完整路徑（.txt／.md／.docx）" });
    const mode = h("select", { "aria-label": "切章方式" },
      h("option", { value: "auto" }, "自動判斷"),
      h("option", { value: "chapter" }, "第 N 章標題"),
      h("option", { value: "markdown" }, "Markdown 的 ＃ 標題"));
    const numbering = h("select", { "aria-label": "章號編號" },
      h("option", { value: "auto" }, "自動（標題有章號就用標題的）"),
      h("option", { value: "titles" }, "照標題的章號"),
      h("option", { value: "sequential" }, "從第 1 章連續編號"));
    const conflict = h("select", { "aria-label": "重複匯入" },
      h("option", { value: "skip" }, "跳過（專案裡已經有的章不動）"),
      h("option", { value: "overwrite" }, "覆蓋（先備份舊檔）"));
    const convert = h("input", { type: "checkbox" });
    const preface = h("input", { type: "checkbox" });
    const out = h("div", { class: "stack" }, h("p", { class: "muted" }, "按「預覽」只切章、不寫檔；表格確認過再按「匯入」。"));

    let planned = null;      // 預覽成功的結果；換了任何選項就作廢
    let imported = false;    // 匯入成功：關掉對話框後要刷新頁面

    const previewBtn = h("button", { class: "btn", type: "button" }, "預覽");
    const commitBtn = h("button", { class: "btn btn-primary", type: "button", disabled: true }, "匯入");
    let cancelBtn = null;

    const options = () => ({
      path: file.value.trim(), mode: mode.value, numbering: numbering.value,
      convert: convert.checked, preface_as_chapter: preface.checked,
    });
    const invalidate = () => {
      planned = null;
      commitBtn.disabled = true;
      out.replaceChildren(h("p", { class: "muted" }, "選項改了，請重新按「預覽」。"));
    };
    const browse = async () => {
      const picked = await FE.filepicker.open({ mode: "file", exts: [".txt", ".md", ".docx"], title: "選擇小說檔" });
      if (!picked) return;
      file.value = picked;
      invalidate();
    };
    [file, mode, numbering, convert, preface].forEach((el) => {
      el.addEventListener(el.tagName === "SELECT" ? "change" : "input", invalidate);
    });

    const warningsOf = (list) => (Array.isArray(list) ? list : []).map((w) => ({ level: "warn", message: String(w) }));

    function previewTable(reply) {
      const chapters = Array.isArray(reply.chapters) ? reply.chapters : [];
      const total = chapters.reduce((sum, c) => sum + (Number(c.chars) || 0), 0);
      const heads = Array.isArray(reply.preface) ? reply.preface : [];
      return h("div", { class: "stack" },
        h("p", {}, `共 ${chapters.length} 章、合計 ${total} 字${reply.numbered_by_title ? "（章號照標題上的號碼）" : ""}。`),
        chapters.length
          ? h("div", { class: "table-wrap" }, h("table", { class: "table" },
              h("thead", {}, h("tr", {}, ["章號", "章名", "字數", "旗標"].map((t) => h("th", {}, t)))),
              h("tbody", {}, chapters.map((c) => h("tr", {},
                h("td", { class: "num" }, c.no),
                h("td", {}, c.title || h("span", { class: "muted" }, "（沒有章名）"),
                  c.head ? h("div", { class: "muted t2c-small" }, c.head) : null),
                h("td", { class: "num" }, Number(c.chars) || 0),
                h("td", {}, (Array.isArray(c.flags) && c.flags.length)
                  ? c.flags.map((f) => T2C.chip(f, "warn"))
                  : h("span", { class: "muted" }, "－")))))))
          : h("div", { class: "alert alert-warn" }, "這個檔案切不出章節。換一個「切章方式」再預覽，或確認檔案是 UTF-8 的全文。"),
        heads.length
          ? h("p", { class: "muted t2c-small" },
              `開頭有 ${heads.length} 段文字（合計 ${heads.reduce((n, p) => n + (Number(p.chars) || 0), 0)} 字：${heads.map((p) => p.name).join("、")}），預設不會匯入；要的話勾「把開頭的文字當成一章」。`)
          : null,
        T2C.issues(warningsOf(reply.warnings), { title: "提醒" }));
    }

    function summary(reply) {
      const written = Array.isArray(reply.written) ? reply.written : [];
      const skipped = Array.isArray(reply.skipped) ? reply.skipped : [];
      const replaced = Array.isArray(reply.replaced) ? reply.replaced : [];
      return h("div", { class: "stack" },
        h("div", { class: "alert alert-ok" },
          `寫入 ${written.length} 章（${reply.chars || 0} 字）、跳過 ${skipped.length} 章、覆蓋 ${replaced.length} 章。`),
        skipped.length ? h("p", { class: "muted t2c-small" }, `跳過的章號：${skipped.join("、")}（專案裡已經有了；要換掉請把「重複匯入」改成覆蓋）`) : null,
        replaced.length ? h("p", { class: "muted t2c-small" }, `覆蓋並備份的章號：${replaced.join("、")}`) : null,
        T2C.issues(warningsOf(reply.warnings), { title: "提醒" }));
    }

    async function preview() {
      if (!file.value.trim()) { FE.toast("請先選或貼上小說檔的路徑", "warn"); return; }
      planned = null;
      commitBtn.disabled = true;
      previewBtn.disabled = true;
      out.replaceChildren(h("p", { class: "muted" }, "切章中…"));
      try {
        const reply = await T2C.post("/api/import/plan", options(), ctx);
        planned = reply;
        out.replaceChildren(previewTable(reply));
        commitBtn.disabled = !(Array.isArray(reply.chapters) && reply.chapters.length);
      } catch (error) {
        if (error.name === "AbortError") return;
        out.replaceChildren(h("div", { class: "alert alert-err" }, error.message || String(error)));
      }
      previewBtn.disabled = false;
    }

    async function commit() {
      if (!planned) return;
      commitBtn.disabled = true;
      previewBtn.disabled = true;
      out.replaceChildren(h("p", { class: "muted" }, "寫入 source/…"));
      try {
        const reply = await T2C.post("/api/import/commit", Object.assign(options(), { conflict: conflict.value }), ctx);
        imported = true;
        out.replaceChildren(summary(reply));
        if (cancelBtn) cancelBtn.textContent = "完成";
        FE.toast(`已匯入 ${(Array.isArray(reply.written) ? reply.written : []).length} 章`, "ok");
      } catch (error) {
        if (error.name === "AbortError") return;
        out.replaceChildren(h("div", { class: "alert alert-err" }, error.message || String(error)));
        commitBtn.disabled = false;
        previewBtn.disabled = false;
      }
    }

    previewBtn.addEventListener("click", preview);
    commitBtn.addEventListener("click", commit);

    const close = FE.modal({
      title: "匯入整本切章",
      wide: true,
      body: h("div", { class: "stack" },
        h("p", { class: "muted" }, "把整本小說切成章、寫進這個專案的 source/chNNN.txt。先預覽再匯入；覆蓋時舊檔會先備份。"),
        h("div", { class: "row" }, file, h("button", { class: "btn", type: "button", onclick: browse }, "瀏覽…")),
        h("div", { class: "row" },
          h("label", { class: "row t2c-inline" }, "切章方式", mode),
          h("label", { class: "row t2c-inline" }, "章號編號", numbering),
          h("label", { class: "row t2c-inline" }, "重複匯入", conflict)),
        h("div", { class: "stack t2c-tight" },
          h("label", { class: "check" }, convert, "簡轉繁（轉成台灣繁體）",
            h("span", { class: "muted t2c-small" }, "（沒裝 opencc 時會跳過，並寫在提醒裡）")),
          h("label", { class: "check" }, preface, "把開頭的文字當成一章（書名、簡介、楔子）")),
        out),
      foot: (done) => {
        cancelBtn = h("button", { class: "btn", type: "button", onclick: () => done(false) }, "取消");
        return [cancelBtn, previewBtn, commitBtn];
      },
    });
    close.closed.then(() => { if (imported) FE.route(); });
    return close;
  }

  /* ──────────────── 總覽 ──────────────── */

  function addChapter(chapters) {
    const next = chapters.length ? Math.max(...chapters.map((c) => c.chapter)) + 1 : 1;
    FE.go(FE.hash("chapter", next, { tab: "source" }));
  }

  async function projectOverview(ctx) {
    let data;
    try {
      data = await FE.api("/api/project", { query: { project: T2C.project() }, signal: ctx.signal });
    } catch (error) {
      if (error.name === "AbortError") throw error;
      return h("div", { class: "stack" },
        h("div", { class: "alert alert-err" }, `打不開目前的專案：${error.message}`),
        h("div", { class: "row" }, h("a", { class: "btn", href: "#/projects" }, "換一個專案"), h("a", { class: "btn", href: "#/new" }, "新建專案")));
    }
    const rows = data.chapters.map((c) => h("tr", {},
      h("td", { class: "num" }, h("a", { href: FE.hash("chapter", c.chapter) }, `第 ${c.chapter} 章`)),
      h("td", {}, c.title || h("span", { class: "muted" }, "－"), c.problems.length ? h("div", { class: "t2c-err t2c-small" }, c.problems.join("；")) : null),
      h("td", { class: "num" }, stageCell(c.source_chars, " 字")),
      h("td", { class: "num" }, stageCell(c.plan_pages, " 頁")),
      h("td", { class: "num" }, stageCell(c.script_pages, " 頁")),
      h("td", { class: "num" }, stageCell(c.storyboard_pages, c.storyboard_pages === null ? "" : ` 頁 ${c.panels} 格`)),
      h("td", { class: "num" }, progress(c.rendered, c.panels)),
      h("td", { class: "num" }, progress(c.picked, c.panels)),
      h("td", { class: "num" }, c.pages_out ? `${c.pages_out} 頁` : h("span", { class: "muted" }, "－"))));
    const b = data.bible;
    const drafts = b.drafts.character.length + b.drafts.location.length;
    const SUBTABS = [["overview", "總覽"], ["style", "畫風與出圖"], ["lettering", "嵌字與字型"]];
    const TAB_KEY = "project.subtab";
    let activeTab = FE.store.get(TAB_KEY, "overview");
    if (!SUBTABS.some(([k]) => k === activeTab)) activeTab = "overview";

    const paneOverview = h("div", { class: "stack" },
      h("section", { class: "card stack" },
        h("h2", { class: "card-title" }, "章節與進度"),
        data.chapters.length ? h("div", { class: "table-wrap" }, h("table", { class: "table" },
          h("thead", {}, h("tr", {}, ["章", "標題", "原著", "規劃", "劇本", "分鏡", "已出圖", "已選圖", "頁面"].map((t) => h("th", {}, t)))),
          h("tbody", {}, rows)))
          : h("div", { class: "empty" }, "還沒有章節。按「新增一章」貼上第一章的原著，或按「匯入整本切章…」一次切完整本。")),
      h("section", { class: "card stack" },
        h("div", { class: "row" }, h("h2", { class: "card-title grow" }, "視覺聖經"), h("a", { class: "btn btn-sm", href: "#/bible" }, "開啟")),
        h("p", {}, `角色 ${b.characters.length}：${b.characters.map((c) => c.name).join("、") || "無"}`),
        h("p", {}, `地點 ${b.locations.length}：${b.locations.map((c) => c.name).join("、") || "無"}`),
        drafts ? h("div", { class: "alert alert-warn" }, `有 ${drafts} 張草稿還沒確認入庫（分鏡只會用確認過的卡片）。`) : null));

    function pacingCard(ctx, data) {
      const cur = Object.assign({ bleed_min: 25, bleed_max: 45, break_frame_min: 1, break_frame_max: 3 },
        (data.config && data.config.pacing) || {});
      const curRating = (data.config && data.config.rating) || "all_ages";
      const curStatesFile = (data.config && data.config.outfit_states_file) || "";
      const numIn = (val, min, max) => h("input", { type: "number", min, max, value: String(val), style: "width:76px" });
      const bMin = numIn(cur.bleed_min, 0, 100);
      const bMax = numIn(cur.bleed_max, 0, 100);
      const bfMin = numIn(cur.break_frame_min, 0, 20);
      const bfMax = numIn(cur.break_frame_max, 0, 20);
      const statesFileIn = h("input", {
        type: "text",
        class: "grow",
        value: curStatesFile,
        placeholder: "留空＝僅用內建 outfit_states.json（可指定本機 .json 覆寫或新增狀態）",
      });
      const pickStatesBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          try {
            const res = await FE.api("/api/system/pick-path", {
              method: "POST",
              body: { mode: "file", title: "選擇額外著裝狀態 JSON", filetypes: [["JSON 檔", "*.json"], ["所有檔案", "*.*"]] },
            });
            if (res && res.path) statesFileIn.value = res.path;
          } catch (err) {
            FE.toast("無法開啟選擇視窗：" + (err.message || err), "err");
          }
        },
      }, "選檔案…");
      const ratingSel = h("select", { value: curRating },
        h("option", { value: "all_ages", selected: curRating === "all_ages" }, "全年齡（all_ages：入浴／更衣以霧氣遮擋）"),
        h("option", { value: "ecchi", selected: curRating === "ecchi" }, "微露／殺必死（ecchi：允許衣衫不整、半露）"),
        h("option", { value: "nsfw", selected: curRating === "nsfw" }, "成人向（nsfw：允許未著裝／全裸狀態）"));
      const saveBtn = h("button", {
        class: "btn btn-sm btn-primary",
        type: "button",
        onclick: async () => {
          saveBtn.disabled = true;
          try {
            await T2C.post("/api/project/pacing", {
              rating: ratingSel.value,
              outfit_states_file: statesFileIn.value.trim(),
              pacing: {
                bleed_min: parseInt(bMin.value || "0", 10),
                bleed_max: parseInt(bMax.value || "0", 10),
                break_frame_min: parseInt(bfMin.value || "0", 10),
                break_frame_max: parseInt(bfMax.value || "0", 10),
              },
            }, ctx);
            FE.toast("已儲存分鏡節奏與作品分級設定", "ok");
            FE.route();
          } finally {
            saveBtn.disabled = false;
          }
        },
      }, "儲存範圍");
      return FE.section("分鏡節奏與作品分級", {
        color: "info", id: "ms-prj-pacing", collapsed: true, badge: saveBtn,
      },
        h("p", { class: "muted" }, "控制 AI 改編規劃的出血／破格目標範圍（上下限皆填 0 即停用），並設定劇本／分鏡與生圖的尺度分級。"),
        h("div", { class: "row" }, h("span", {}, "作品內容分級："), ratingSel),
        h("div", { class: "row" }, h("span", {}, "額外著裝狀態 JSON："), statesFileIn, pickStatesBtn),
        h("div", { class: "row" },
          h("span", {}, "出血／疊格頁比例（%）："), bMin, h("span", {}, "～"), bMax, h("span", { class: "muted" }, "%（預設 25–45%）")),
        h("div", { class: "row" },
          h("span", {}, "每章破格頁數："), bfMin, h("span", {}, "～"), bfMax, h("span", { class: "muted" }, "頁（預設 1–3 頁）")));
    }

    const paneStyle = h("div", { class: "stack" },
      styleCard(ctx, data),
      pacingCard(ctx, data),
      finishCard(ctx, data),
      lorasCard(ctx, data));

    const paneLettering = h("div", { class: "stack" }, letteringCard(ctx, data));

    const panes = { overview: paneOverview, style: paneStyle, lettering: paneLettering };
    const tabBtns = {};
    const selectSub = (key) => {
      activeTab = key;
      FE.store.set(TAB_KEY, key);
      for (const [k] of SUBTABS) {
        panes[k].hidden = k !== key;
        panes[k].style.display = k === key ? "" : "none";
        tabBtns[k].className = "t2c-tab" + (k === key ? " is-active" : "");
        tabBtns[k].setAttribute("aria-selected", k === key ? "true" : "false");
      }
    };
    const tabBar = h("div", { class: "t2c-tabs", role: "tablist" }, SUBTABS.map(([k, label]) => {
      const btn = h("button", { class: "t2c-tab", type: "button", role: "tab", onclick: () => selectSub(k) }, label);
      tabBtns[k] = btn;
      return btn;
    }));
    selectSub(activeTab);

    return h("div", { class: "stack" },
      h("div", { class: "row" },
        h("h1", { class: "t2c-title grow" }, `《${data.title}》`),
        h("button", { class: "btn", type: "button", onclick: () => importDialog(ctx) }, "匯入整本切章…"),
        h("button", { class: "btn btn-primary", type: "button", onclick: () => addChapter(data.chapters) }, "新增一章")),
      h("p", { class: "muted t2c-small" }, data.root),
      T2C.comicTabs("project"),
      tabBar,
      paneOverview,
      paneStyle,
      paneLettering);
  }

  /* ──────────────── 四個路由 ──────────────── */

  // 舊的 `#/` 還留著（書籤、文件裡的連結）：直接帶到該去的地方。
  PAGES.home = () => {
    FE.go(T2C.project() ? "#/project" : "#/projects");
  };

  PAGES.projects = (ctx) => {
    ctx.crumbs([{ label: "開啟專案" }]);
    ctx.view(h("div", { class: "stack t2c-page" },
      h("h1", { class: "t2c-title" }, "開啟專案"),
      h("p", { class: "muted" }, "選一個已經存在的漫畫專案資料夾。第一次用可以先", h("a", { href: "#/new" }, "新建專案"), "並複製範例。"),
      openForm(ctx)));
  };

  PAGES.new = (ctx) => {
    ctx.crumbs([{ label: "新建專案" }]);
    ctx.view(h("div", { class: "stack t2c-page" },
      h("h1", { class: "t2c-title" }, "新建專案"),
      h("p", { class: "muted" }, "小說一章 → 改編規劃 → 漫畫劇本 → 分鏡 → MOSS-Image 逐格出圖 → 挑圖 → 嵌字 → 頁面。"),
      createForm(ctx)));
  };

  PAGES.project = async (ctx) => {
    if (!T2C.need(ctx, "總覽")) return;
    ctx.crumbs([{ label: "總覽" }]);
    const view = await projectOverview(ctx);
    if (!ctx.active()) return;
    ctx.view(h("div", { class: "stack t2c-page" }, view));
    T2C.onJobEnd(ctx, (job, r) => { if (r.refresh && r.refresh.length && !FE.dirty.is()) FE.route(); });
  };
})();
