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

    return h("section", { class: "card stack" },
      h("div", { class: "row" }, h("h2", { class: "card-title grow" }, "畫風"), preset),
      h("p", {}, "畫風：", current, custom),
      note,
      h("p", { class: "muted t2c-small" }, "畫風改了要在分鏡／編劇本之前改；已畫好的圖不會重畫。"));
  }

  /* ──────────────── 總覽的組版後處理（網點／限定色碼表） ──────────────── */

  function finishCard(ctx, data) {
    const fin = Object.assign({
      mode: "off", preset: "", tone_style: "dots", tone_cell: 4.5, tone_angle: 45,
      black_cut: 0.18, white_cut: 0.86, contrast: 1.0, sharpen: 0.0, line_strength: 1.0, line_crisp: false,
      ink_color: "#141414", paper_color: "#FFFFFF",
      colors: ["#141414", "#555555", "#B8B8B8", "#FFFFFF"], dither: 0.05, blend: 1.0,
    }, (data.config && data.config.finish) || {});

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
      h("option", { value: "flat" }, "連續灰階（Flat）"));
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
    const colorsIn = h("input", { type: "text", class: "grow", value: (fin.colors || []).join(", "), spellcheck: "false", placeholder: "#141414, #555555, #B8B8B8, #FFFFFF" });
    const ditherIn = numInput(fin.dither, 0.01, 0, 0.25);
    const blendIn = numInput(fin.blend, 0.05, 0, 1);
    const descEl = h("p", { class: "muted t2c-small" }, "在組版縮放後、疊上對話框前套用；調整後無需重跑 ComfyUI，直接看頁面預覽或重新輸出頁面即可生效。");
    const swatches = h("div", { class: "row t2c-tight" });
    const presetBar = h("div", { class: "row t2c-tight", style: { flexWrap: "wrap" } }, h("span", { class: "muted t2c-small" }, "載入色表預設中…"));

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
      h("div", { class: "row" },
        h("label", { class: "field", title: "1.0＝原樣；大於 1 拉開黑白對比（彩圖轉黑白建議 1.2–1.5）" }, "對比強化（0.5–2.5）", contrastIn),
        h("label", { class: "field", title: "轉網點前先做 UnsharpMask 銳化（0＝關閉；彩圖建議 1.0–1.8）" }, "前置銳化（0–3）", sharpenIn),
        h("label", { class: "field", title: "0＝關閉細墨線保護；1.0＝預設；1.5–2.5 更積極壓黑細線" }, "墨線強化（0–3）", lineStrengthIn),
        h("label", { class: "check", title: "把偵測到的墨線做硬邊二值壓黑，去除灰邊、線條更俐落" }, lineCrispBox, "銳利墨線（二值壓黑）")),
      h("div", { class: "row" },
        h("label", { class: "field" }, "墨色", h("div", { class: "row t2c-tight" }, inkPair.picker, inkPair.text)),
        h("label", { class: "field" }, "紙色", h("div", { class: "row t2c-tight" }, paperPair.picker, paperPair.text))));

    const palBox = h("div", { class: "row" },
      h("label", { class: "field grow" }, "色碼清單（逗號分隔 Hex）", colorsIn),
      h("label", { class: "field" }, "抖動（0–0.25）", ditherIn));

    const commonRow = h("div", { class: "row" },
      h("label", { class: "field" }, "套用強度（0–1）", blendIn),
      swatches);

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
            colorsIn.value = (p.colors || []).join(", ");
            ditherIn.value = String(p.dither ?? 0.05);
            blendIn.value = String(p.blend ?? 1.0);
            if (p.description) descEl.textContent = p.description;
            syncVisibility();
          },
        }, swatchDots(p.colors || [p.ink_color, p.paper_color].filter(Boolean)), p.name || id);
      }));
    };

    const syncVisibility = () => {
      const m = modeSel.value;
      toneBox.hidden = m !== "screentone";
      palBox.hidden = m !== "palette";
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

    const saveBtn = h("button", { class: "btn btn-primary btn-sm", type: "button" }, "儲存組版後處理");
    saveBtn.addEventListener("click", async () => {
      saveBtn.disabled = true;
      try {
        const payload = {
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
        };
        await T2C.post("/api/project/finish", { finish: payload }, ctx);
        FE.toast(payload.mode === "off" ? "已關閉組版後處理" : "已儲存組版後處理設定", "ok");
      } catch (err) {
        FE.fail(err);
      } finally {
        saveBtn.disabled = false;
      }
    });

    syncVisibility();
    return h("section", { class: "card stack" },
      h("div", { class: "row" },
        h("h2", { class: "card-title grow" }, "組版後處理（網點／限定色碼表）"),
        saveBtn),
      h("div", { class: "row" }, h("label", { class: "field" }, "模式", modeSel)),
      h("div", { class: "stack t2c-tight" },
        h("span", { class: "muted t2c-small" }, "快速套用主流漫畫／藝術色表預設："),
        presetBar),
      toneBox,
      palBox,
      commonRow,
      descEl);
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

    return h("section", { class: "card stack" },
      h("div", { class: "row" },
        h("h2", { class: "card-title grow" }, "專案專屬 LoRA"),
        saveBtn),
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
      return h("section", { class: "card stack" },
        h("div", { class: "row" }, h("h2", { class: "card-title grow" }, "分鏡節奏與作品分級"), saveBtn),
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
