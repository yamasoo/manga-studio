// 局部修圖視窗：在候選圖上畫方框／圓圈／塗鴉（座標一律記原圖像素，視窗縮放不會偏移），寫下要改什麼，
// 送出後由 /api/task/edit 請編輯模型只改標記處，結果存成新候選（服務層 modules/t2c/edit.py）。
(function () {
  "use strict";
  const { h } = FE;
  const SVGNS = "http://www.w3.org/2000/svg";
  const COLORS = [["red", "#ff0000", "紅"], ["orange", "#ff8c00", "橙"], ["green", "#00b400", "綠"],
    ["blue", "#005aff", "藍"], ["purple", "#9600dc", "紫"], ["black", "#000000", "黑"]];
  const SHAPES = [["rect", "方框"], ["ellipse", "圓圈"], ["stroke", "畫筆"]];

  function el(tag, attrs) {
    const node = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    return node;
  }

  /** opts: { chapter, file, url } —— file 是候選圖檔名，url 是看得到圖的網址。 */
  T2C.editImage = async function (opts) {
    let info = { ready: true, warnings: [] };
    try { info = await T2C.get("/api/edit/info", { chapter: opts.chapter, image: opts.file }); } catch (error) { FE.fail(error); return; }
    if (!info.ready) { FE.toast(info.problem || "還沒設定修圖 workflow", "err"); return; }

    const marks = [];
    let shape = "rect", color = "red", draft = null, scale = 1;
    const img = h("img", { src: opts.url, alt: opts.file, class: "t2c-edit-img", draggable: false });
    const layer = el("svg", { class: "t2c-edit-layer" });
    layer.style.cssText = "position:absolute;inset:0;width:100%;height:100%;touch-action:none;cursor:crosshair";
    const stage = h("div", { class: "t2c-edit-stage", style: "position:relative;display:inline-block;max-width:100%" }, img);
    stage.appendChild(layer);
    img.style.cssText = "display:block;max-width:100%;max-height:70vh";

    const colorOf = (name) => (COLORS.find((c) => c[0] === name) || COLORS[0])[1];
    const strokeW = () => Math.max(3, Math.round(Math.max(img.naturalWidth, img.naturalHeight) / 250));
    const point = (ev) => {
      const r = layer.getBoundingClientRect();
      return [(ev.clientX - r.left) * (img.naturalWidth / r.width), (ev.clientY - r.top) * (img.naturalHeight / r.height)];
    };
    function shapeNode(m) {
      const common = { stroke: colorOf(m.color), "stroke-width": m.width, fill: "none", "stroke-linecap": "round", "stroke-linejoin": "round" };
      if (m.shape === "stroke") return el("polyline", Object.assign({ points: m.points.map((p) => p.join(",")).join(" ") }, common));
      const [x0, y0, x1, y1] = m.box;
      if (m.shape === "ellipse") return el("ellipse", Object.assign({ cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, rx: (x1 - x0) / 2, ry: (y1 - y0) / 2 }, common));
      return el("rect", Object.assign({ x: x0, y: y0, width: x1 - x0, height: y1 - y0 }, common));
    }
    function redraw() {
      layer.replaceChildren();
      for (const m of draft ? marks.concat([draft]) : marks) layer.appendChild(shapeNode(m));
      count.textContent = `${marks.length} 個標記`;
    }
    layer.addEventListener("pointerdown", (ev) => {
      if (!img.naturalWidth) return;
      layer.setPointerCapture(ev.pointerId);
      const p = point(ev);
      draft = shape === "stroke" ? { shape, color, width: strokeW(), points: [p] } : { shape, color, width: strokeW(), box: [p[0], p[1], p[0], p[1]], origin: p };
      redraw();
    });
    layer.addEventListener("pointermove", (ev) => {
      if (!draft) return;
      const p = point(ev);
      if (draft.shape === "stroke") draft.points.push(p);
      else draft.box = [Math.min(draft.origin[0], p[0]), Math.min(draft.origin[1], p[1]), Math.max(draft.origin[0], p[0]), Math.max(draft.origin[1], p[1])];
      redraw();
    });
    const finish = () => {
      if (!draft) return;
      const tooSmall = draft.shape === "stroke" ? draft.points.length < 2 : (draft.box[2] - draft.box[0] < 4 || draft.box[3] - draft.box[1] < 4);
      if (!tooSmall) { delete draft.origin; marks.push(draft); }
      draft = null;
      redraw();
    };
    layer.addEventListener("pointerup", finish);
    layer.addEventListener("pointercancel", finish);
    img.addEventListener("load", () => layer.setAttribute("viewBox", `0 0 ${img.naturalWidth} ${img.naturalHeight}`));

    const count = h("span", { class: "muted t2c-small" }, "0 個標記");
    const shapeBtns = SHAPES.map(([key, label]) => h("button", { class: "btn btn-sm", type: "button", onclick: () => { shape = key; sync(); } }, label));
    const colorBtns = COLORS.map(([key, hex, label]) => h("button", { class: "btn btn-sm", type: "button", title: label,
      style: `border-left:12px solid ${hex}`, onclick: () => { color = key; sync(); } }, label));
    const sync = () => {
      SHAPES.forEach(([key], i) => shapeBtns[i].classList.toggle("btn-primary", key === shape));
      COLORS.forEach(([key], i) => colorBtns[i].classList.toggle("btn-primary", key === color));
    };
    sync();
    const request = h("textarea", { rows: 3, class: "grow", placeholder: "要改什麼？例如：把多出來的第六根手指拿掉，或改寫為黑白網點漫畫風格" });
    const denoiseLabel = h("span", { class: "muted t2c-small" }, "0.55");
    const denoiseIn = h("input", {
      type: "range", min: "0.15", max: "0.95", step: "0.05", value: "0.55",
      oninput: () => { denoiseLabel.textContent = Number(denoiseIn.value).toFixed(2); },
    });
    const NOISE_TAG_RE = /^(watermark|sample watermark|signature|username|twitter username|patreon username|patreon logo|fanbox username|pixiv id|web address|artist name|dated|copyright name|logo|company name|text|english text|japanese text|chinese text|subtitle|subtitled|caption|speech bubble|comic|4koma|border|white border|black border|letterboxed|pillarboxed|censored|mosaic censoring|bar censor|convenient censoring|light censor|pixelated|blurry|jpeg artifacts|lowres)$/i;
    const stripNoiseFromPrompt = (txt) => {
      const parts = String(txt || "").split(",").map((s) => s.trim()).filter(Boolean);
      return parts.filter((p) => !NOISE_TAG_RE.test(p)).join(", ");
    };
    const STYLE_PRESETS = [
      ["", "（不套用快捷畫風）", null],
      ["remove_watermark", "去浮水印／字幕文字", { workflow: "edit", denoise: 0.45, cleanNoise: true, text: "remove all watermarks, logos, subtitles, captions, and text overlays cleanly while reconstructing the underlying background and keeping the rest of the image unchanged" }],
      ["remove_mosaic", "去馬賽克／修復模糊遮擋", { workflow: "edit", denoise: 0.55, cleanNoise: true, text: "remove mosaic pixelation and blur artifacts cleanly, restore natural sharp details and smooth textures consistent with the surrounding image, keep composition unchanged" }],
      ["anime_to_real", "動漫轉寫實（電影攝影感）", { workflow: "moss_img2img", denoise: 0.62, text: "convert to realistic cinematic live-action photograph, natural skin and fabric textures, realistic lighting and depth of field, 35mm film grain, preserve exact composition, pose, camera angle, framing, and background" }],
      ["anime_cel", "寫實轉卡漫（賽璐璐）", { workflow: "moss_img2img", denoise: 0.60, text: "convert to vibrant Japanese anime cel-shaded style, clean sharp lineart, flat vivid colors, expressive anime eyes, smooth shading, preserve exact composition, pose, camera angle, framing, and background" }],
      ["manga_bw", "黑白網點漫畫", { workflow: "moss_img2img", denoise: 0.60, text: "black and white Japanese manga panel, crisp ink lineart, screentone halftone shading, dramatic contrast, no color, preserve exact composition, pose, camera angle, framing, and background" }],
      ["watercolor", "水彩繪本風", { workflow: "moss_img2img", denoise: 0.58, text: "soft watercolor storybook illustration, delicate translucent washes, visible paper grain, gentle lighting, hand-painted feel, preserve exact composition, pose, camera angle, framing, and background" }],
      ["impasto", "日系厚塗插畫", { workflow: "moss_img2img", denoise: 0.58, text: "detailed Japanese semi-realistic digital painting, rich impasto brushwork, cinematic rim lighting, atmospheric depth, preserve exact composition, pose, camera angle, framing, and background" }],
      ["sketch", "清爽線稿草圖", { workflow: "moss_img2img", denoise: 0.55, text: "clean monochrome pencil and ink sketch, light cross-hatching, minimal background, expressive loose linework, preserve exact composition, pose, camera angle, framing, and background" }],
    ];
    const sourceSel = h("select", { class: "btn btn-sm" },
      h("option", { value: "original" }, "裁切前原圖"),
      h("option", { value: "cropped" }, "已裁切畫面（依目前格框）"));
    sourceSel.value = "original";
    if (!opts.panel) sourceSel.disabled = true;

    const workflowSel = h("select", { class: "btn btn-sm" },
      h("option", { value: "edit" }, "修圖 Edit LoRA（去馬賽克／局部修補）"),
      h("option", { value: "moss_img2img" }, "MOSS 圖生圖 img2img（改畫風鎖構圖）"),
      h("option", { value: "anima_img2img" }, "Anima 圖生圖 img2img（改畫風鎖構圖）"));
    workflowSel.value = "edit";

    const wfNote = h("div", { class: "muted t2c-small", style: "display:none;padding:6px 8px;border:1px solid var(--border,#ddd);border-radius:6px;line-height:1.5" },
      "• 修圖 Edit LoRA：走 EmptyFlux2LatentImage（固定 denoise 1.0），最適合「去馬賽克、去浮水印、局部小改」，較不適合整張大換畫風。\n• 圖生圖 img2img：走 VAEEncode 鎖住原圖構圖與姿勢，denoise 滑桿會真的生效（建議：0.45–0.55 微調質感、0.55–0.65 改畫風鎖構圖、0.70+ 大幅重繪）。");
    wfNote.style.whiteSpace = "pre-line";
    const wfHelpBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      title: "切換說明：Edit LoRA（去馬賽克／局部修補）vs img2img（鎖構圖改畫風）",
      onclick: () => { wfNote.style.display = wfNote.style.display === "none" ? "block" : "none"; },
    }, "[?]");

    const syncWfUi = () => {
      const isEdit = workflowSel.value === "edit";
      denoiseIn.disabled = isEdit;
      denoiseLabel.textContent = isEdit ? "1.00（Edit LoRA 固定）" : Number(denoiseIn.value).toFixed(2);
    };
    workflowSel.addEventListener("change", syncWfUi);
    syncWfUi();

    const stripNoiseCb = h("input", { type: "checkbox", checked: true });

    const styleSel = h("select", {
      class: "btn btn-sm",
      onchange: () => {
        const found = STYLE_PRESETS.find((x) => x[0] === styleSel.value);
        if (!found || !found[2]) return;
        const { workflow, denoise: d, text, cleanNoise } = found[2];
        if (workflow && workflowSel.value !== workflow) {
          workflowSel.value = workflow;
        }
        denoiseIn.value = String(d);
        syncWfUi();
        let cur = request.value.trim();
        if (cleanNoise && cur) cur = stripNoiseFromPrompt(cur);
        if (!cur) request.value = text;
        else if (!cur.includes(text)) request.value = `${cur}, ${text}`;
      },
    }, STYLE_PRESETS.map(([k, label]) => h("option", { value: k }, label)));

    const engineSel = h("select", { class: "btn btn-sm" },
      h("option", { value: "wd14" }, "WD14 本機（0 VRAM）"),
      h("option", { value: "wd14_llm" }, "WD14 + 文字 LLM 潤飾"),
      h("option", { value: "vision" }, "Vision LLM（stage_providers.qa）"));
    engineSel.value = "wd14";

    const describeBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      title: "依所選引擎與來源畫面反推提示詞，並整合你想調整的內容",
      onclick: async () => {
        describeBtn.disabled = true;
        try {
          const res = await T2C.post("/api/edit/describe", {
            chapter: opts.chapter, image: opts.file, panel: opts.panel || "",
            source_mode: sourceSel.value, engine: engineSel.value,
            strip_noise: stripNoiseCb.checked,
            request: request.value.trim(),
          });
          if (res && res.prompt) {
            request.value = res.prompt;
            const dropped = Array.isArray(res.dropped_noise) ? res.dropped_noise.length : 0;
            const tag = res.engine === "wd14" ? `WD14（${res.rating || "ok"}）` : res.engine === "wd14_llm" ? "WD14 + LLM" : "Vision LLM";
            FE.toast(dropped ? `已由 ${tag} 產生提示詞（已過濾 ${dropped} 個浮水印／雜訊標籤）` : `已由 ${tag} 產生／整合提示詞`, "ok");
          }
        } catch (err) { FE.fail(err); } finally { describeBtn.disabled = false; }
      },
    }, "反推 Prompt");
    const notes = [];
    if (info.is_edit) notes.push(h("p", { class: "t2c-small" }, `這張本身是修圖版；為避免越修越糊，會改從原始出圖版 ${info.base} 重新修（兩次的要求請寫在一起）。`));
    for (const w of info.warnings || []) notes.push(h("p", { class: "muted t2c-small" }, w));

    FE.modal({
      title: `局部修圖 / 智慧重繪：${opts.file}`,
      body: h("div", { class: "stack" },
        h("div", { class: "row t2c-tight" }, ...shapeBtns, h("span", { class: "grow" }), ...colorBtns),
        stage,
        h("div", { class: "row t2c-tight" },
          h("button", { class: "btn btn-sm", type: "button", onclick: () => { marks.pop(); redraw(); } }, "撤回"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => { marks.length = 0; redraw(); } }, "清除"),
          count,
          h("span", { class: "grow" }),
          sourceSel),
        h("div", { class: "row t2c-tight" },
          engineSel,
          describeBtn,
          h("label", { class: "row t2c-tight t2c-small" }, stripNoiseCb, "過濾浮水印／遮擋標籤")),
        h("div", { class: "row t2c-tight" },
          h("span", { class: "t2c-small" }, "工作流程"),
          workflowSel,
          wfHelpBtn),
        wfNote,
        h("div", { class: "row t2c-tight" },
          h("span", { class: "t2c-small" }, "快捷功能／畫風預設"),
          styleSel),
        h("label", { class: "row t2c-tight" }, h("span", { class: "t2c-small" }, "重畫幅度（denoise）"), denoiseIn, denoiseLabel),
        request, ...notes),
      foot: (done) => [
        h("button", { class: "btn", type: "button", onclick: () => done() }, "取消"),
        h("button", { class: "btn btn-primary", type: "button", onclick: () => {
          if (!request.value.trim()) { FE.toast("請寫要改什麼，或先按「看圖反推 Prompt」", "err"); return; }
          done();
          T2C.run("/api/task/edit", {
            chapter: opts.chapter, image: opts.file, panel: opts.panel || "",
            source_mode: sourceSel.value,
            workflow_mode: workflowSel.value,
            request: request.value.trim(), marks,
            denoise: Number(denoiseIn.value),
          });
        } }, marks.length ? "送出局部修圖" : "送出重繪"),
      ],
    });
  };
})();
