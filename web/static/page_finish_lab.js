// 組版測試／單圖處理（#/finish-lab）：上傳一張圖，調網點／限定色碼表與分區設定，看結果與遮罩。
// 處理流程和組版完全一樣（裁成格子大小 → 遮罩同樣裁切 → 後處理）；調好可以存進某個作品。
(function () {
  "use strict";

  const { h } = FE;

  const ASPECTS = [
    ["", "照原圖比例"],
    ["1:1", "1:1 方格"],
    ["3:4", "3:4 直格"],
    ["4:3", "4:3 橫格"],
    ["9:16", "9:16 長直格"],
    ["16:9", "16:9 寬格"],
    ["1:2", "1:2 細長直格"],
    ["2:1", "2:1 細長橫格"],
  ];
  const VIEWS = [
    ["result", "處理結果"],
    ["original", "裁切後原圖"],
    ["restyled", "重繪後"],
    ["person", "人物遮罩"],
    ["depth", "深度"],
    ["parts", "皮膚／頭髮／衣服"],
  ];
  const MASK_KINDS = [["person", "人物遮罩"], ["depth", "深度"], ["parts", "皮膚／頭髮／衣服"]];
  // 畫風描述的起手式（英文提示詞；點了會填進畫風描述，可以再自己改）
  const STYLE_EXAMPLES = [
    ["劇畫", "gekiga style, realistic proportions, heavy ink shading, dramatic shadows, detailed linework"],
    ["少女漫畫", "shoujo manga style, delicate thin lines, sparkling eyes, soft screentone, flowers in background"],
    ["美漫墨線", "american comic book style, bold ink outlines, heavy black shadows, flat colors"],
    ["水彩繪本", "watercolor illustration, soft washes, visible paper texture, storybook style"],
    ["80 年代動畫", "1980s retro anime style, cel shading, film grain, muted colors"],
    ["鉛筆素描", "pencil sketch, rough lines, monochrome, cross hatching, sketchbook"],
  ];

  function readFile(file) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(r.result);
      r.onerror = () => reject(r.error || new Error("讀檔失敗"));
      r.readAsDataURL(file);
    });
  }

  PAGES["finish-lab"] = async (ctx) => {
    CS.setProject("", "", "mixed");
    ctx.crumbs([{ label: "組版測試／單圖處理" }]);

    const state = {
      images: [],
      current: FE.store.get("finishlab.image", ""),
      view: "result",
      compare: false,
      actual: false,
      auto: FE.store.get("finishlab.auto", true) !== false,
      dirty: false,
      finish: FE.store.get("finishlab.finish", null) || { mode: "screentone" },
      restyle: FE.store.get("finishlab.restyle", null) || {},
      useRestyle: FE.store.get("finishlab.useRestyle", false) === true,
      seq: 0,
    };

    // ---- 上方工具列：自動更新／立即更新／下載／匯出 ------------------------------------
    const autoBox = h("input", { type: "checkbox", checked: state.auto });
    const refreshBtn = h("button", {
      class: "btn btn-sm", type: "button", title: "用目前的設定馬上重新處理一次",
      onclick: () => schedule(0, true),
    }, "⟳ 立即更新");
    const dirtyEl = h("span", { class: "fl-dirty", hidden: true }, "設定有變更，按「立即更新」才會重新處理");
    autoBox.addEventListener("change", () => {
      state.auto = autoBox.checked;
      FE.store.set("finishlab.auto", state.auto);
      if (state.auto && state.dirty) schedule(0, true);
    });
    const sliderBtn = h("button", {
      class: "btn btn-sm", type: "button",
      title: "用目前的設定產生一張原圖／結果的拖拉對照（只在按下時產生，之後改設定不會跟著變）",
      onclick: () => openSlider(),
    }, "⇆ 拖拉對比");
    const downloadBtn = h("a", { class: "btn btn-sm", download: "finish.png", href: "#", hidden: true }, "下載這張結果");
    const workflowBtn = h("button", {
      class: "btn btn-sm", type: "button",
      title: "用目前的設定產生 ComfyUI workflow（要先在 ComfyUI 安裝 ComfyUI-Manga-Screentone 節點包）",
      onclick: async () => {
        try {
          const res = await FE.api("/api/finish_lab/workflow", { method: "POST", body: { id: state.current, finish: form.value() } });
          const blob = new Blob([JSON.stringify(res.workflow, null, 2)], { type: "application/json" });
          const url = URL.createObjectURL(blob);
          const a = h("a", { href: url, download: res.filename || "workflow.json" });
          document.body.append(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 2000);
          FE.toast("已匯出 workflow：拖進 ComfyUI 後，在 Load Image 換成你的圖", "ok");
        } catch (err) {
          FE.fail(err);
        }
      },
    }, "匯出 ComfyUI workflow");

    // ---- 左欄：測試圖 ---------------------------------------------------------------
    const thumbsEl = h("div", { class: "fl-thumbs" });
    const fileIn = h("input", { type: "file", accept: "image/*", multiple: true, hidden: true });
    const dropZone = h("button", { class: "fl-drop", type: "button", onclick: () => fileIn.click() },
      h("strong", {}, "＋ 上傳圖片"), h("span", {}, "把圖片拖到這裡"));

    async function upload(files) {
      let last = null;
      for (const file of Array.from(files || [])) {
        if (!/^image\//.test(file.type)) continue;
        try {
          const data = await readFile(file);
          const res = await FE.api("/api/finish_lab/upload", { method: "POST", body: { name: file.name, data } });
          last = res.image;
        } catch (err) {
          FE.fail(err);
        }
      }
      await loadImages();
      if (last) select(last.id);
    }
    fileIn.addEventListener("change", () => { upload(fileIn.files); fileIn.value = ""; });
    ["dragover", "dragenter"].forEach((ev) => dropZone.addEventListener(ev, (e) => { e.preventDefault(); dropZone.classList.add("over"); }));
    ["dragleave", "drop"].forEach((ev) => dropZone.addEventListener(ev, () => dropZone.classList.remove("over")));
    dropZone.addEventListener("drop", (e) => { e.preventDefault(); upload(e.dataTransfer && e.dataTransfer.files); });

    function drawList() {
      if (!state.images.length) {
        thumbsEl.replaceChildren(h("p", { class: "fl-note" }, "還沒有測試圖。上傳一張生成圖或漫畫格來試網點效果。"));
        return;
      }
      thumbsEl.replaceChildren(...state.images.map((img) => {
        const del = h("button", {
          class: "fl-thumb-del", type: "button", title: "刪除這張測試圖", "aria-label": "刪除這張測試圖",
          onclick: async (e) => {
            e.stopPropagation();
            if (!(await FE.confirm("刪除這張測試圖和它的遮罩？", { danger: true, ok: "刪除" }))) return;
            await FE.api("/api/finish_lab/image?id=" + encodeURIComponent(img.id), { method: "DELETE" });
            if (state.current === img.id) state.current = "";
            await loadImages();
            schedule(0, true);
          },
        }, "✕");
        return h("div", {
          class: "fl-thumb" + (img.id === state.current ? " active" : ""), title: img.name + "（" + img.width + "×" + img.height + "）",
          role: "button", tabindex: "0",
          onclick: () => select(img.id),
          onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(img.id); } },
        },
          h("img", { src: "/api/finish_lab/thumb?id=" + encodeURIComponent(img.id) + "&size=240", alt: img.name, loading: "lazy" }),
          h("span", { class: "fl-thumb-name" }, img.name),
          del);
      }));
    }

    async function loadImages() {
      const res = await FE.api("/api/finish_lab/images", { signal: ctx.signal });
      state.images = res.images || [];
      if (state.current && !state.images.some((i) => i.id === state.current)) state.current = "";
      if (!state.current && state.images.length) state.current = state.images[0].id;
      drawList();
    }

    function select(id) {
      state.current = id;
      FE.store.set("finishlab.image", id);
      drawList();
      schedule(0, true);
    }

    // ---- 右欄：格子（組版測試） ------------------------------------------------------
    const num = (val, step, min, max) => h("input", { type: "number", value: String(val), step: String(step), min: String(min), max: String(max) });
    const widthIn = num(FE.store.get("finishlab.width", 1000), 50, 0, 6000);
    const aspectSel = h("select", { "aria-label": "格子比例" }, ASPECTS.map(([v, label]) => h("option", { value: v }, label)));
    aspectSel.value = FE.store.get("finishlab.aspect", "");
    const focusX = num(0.5, 0.05, 0, 1);
    const focusY = num(0.5, 0.05, 0, 1);
    const zoomIn = num(1, 0.1, 1, 4);
    const panelBox = h("div", { class: "stack" },
      h("div", { class: "fl-fields" },
        h("label", { class: "field", title: "網點的大小是以像素算的，所以要用接近實際格子的寬度來看（0＝原圖寬）" }, "格子寬度（px）", widthIn),
        h("label", { class: "field" }, "格子比例", aspectSel),
        h("label", { class: "field", title: "裁切中心，0＝最左、1＝最右" }, "焦點 X", focusX),
        h("label", { class: "field", title: "裁切中心，0＝最上、1＝最下" }, "焦點 Y", focusY),
        h("label", { class: "field" }, "放大（1–4）", zoomIn)),
      h("p", { class: "fl-note" }, "和組版一樣先把圖 cover 裁成格子大小，再套後處理。網點的網格大小是固定像素，同一張圖放在大格、小格看起來會不同。"));
    const panelChanged = () => {
      FE.store.set("finishlab.width", Number(widthIn.value));
      FE.store.set("finishlab.aspect", aspectSel.value);
      schedule();
    };
    panelBox.addEventListener("change", panelChanged);
    panelBox.addEventListener("input", panelChanged);

    // ---- 右欄：事後重繪（AI 換畫風） ------------------------------------------------
    const rs = Object.assign({ profile: "", preset: "", style_prompt: "", negative: "", denoise: 0.45, seed: 0,
      lora: "", lora_strength: 0.8 }, state.restyle);
    const useRestyleBox = h("input", { type: "checkbox", checked: state.useRestyle });
    const profileSel = h("select", { "aria-label": "出圖 profile" }, h("option", { value: "" }, "（預設 profile）"));
    const presetSel = h("select", { "aria-label": "出圖預設" }, h("option", { value: "" }, "（profile 的預設）"));
    const styleIn = h("textarea", { rows: 3, placeholder: "畫風描述（英文提示詞效果較好），例如：gekiga style, heavy ink shading" });
    styleIn.value = rs.style_prompt || "";
    const negIn = h("input", { type: "text", placeholder: "追加的負向提示詞（選填）" });
    negIn.value = rs.negative || "";
    const denoiseIn = num(rs.denoise, 0.05, 0.05, 1);
    const seedIn = num(rs.seed, 1, 0, 2147483647);
    const loraSel = h("select", { "aria-label": "畫風 LoRA" }, h("option", { value: "" }, "（不用）"));
    const loraStrIn = num(rs.lora_strength, 0.05, -2, 2);
    const rsStatus = h("div", { class: "fl-note" });
    const exampleBar = h("div", { class: "fl-chips" }, STYLE_EXAMPLES.map(([label, text]) => h("button", {
      class: "fl-chip", type: "button", title: text,
      onclick: () => { styleIn.value = text; restyleChanged(); },
    }, label)));
    const packSel = h("select", { "aria-label": "畫風包（100 種）" }, h("option", { value: "" }, "— 從畫風包套用（100 種）—"));
    let packItems = {};
    let profileInfo = [];
    const curKind = () => {
      const p = profileInfo.find((x) => x.name === (profileSel.value || profileSel.dataset.def));
      return (p && p.kind) || "moss";
    };
    packSel.addEventListener("change", () => {
      const item = packItems[packSel.value];
      if (!item) return;
      styleIn.value = curKind() === "anima" ? item.anima_tags : item.moss_prompt;
      restyleChanged();
    });
    const fillPresets = () => {
      const p = profileInfo.find((x) => x.name === (profileSel.value || profileSel.dataset.def)) || { presets: [] };
      const keep = presetSel.value || rs.preset || "";
      presetSel.replaceChildren(h("option", { value: "" }, "（profile 的預設）"), ...p.presets.map((n) => h("option", { value: n }, n)));
      presetSel.value = p.presets.includes(keep) ? keep : "";
    };
    FE.api("/api/finish_lab/restyle/options", { signal: ctx.signal }).then((opt) => {
      profileInfo = opt.profiles || [];
      profileSel.dataset.def = opt.default_profile || "";
      profileInfo.forEach((p) => profileSel.append(h("option", { value: p.name }, p.name + (p.kind ? "（" + p.kind + "）" : ""))));
      profileSel.value = rs.profile || "";
      fillPresets();
      (opt.loras || []).forEach((n) => loraSel.append(h("option", { value: n }, n)));
      if (rs.lora && !(opt.loras || []).includes(rs.lora)) loraSel.append(h("option", { value: rs.lora }, rs.lora));
      loraSel.value = rs.lora || "";
      packItems = {};
      const groups = (opt.style_pack && opt.style_pack.groups) || [];
      groups.forEach((g) => {
        const og = h("optgroup", { label: g.name });
        (g.items || []).forEach((it) => {
          packItems[it.id] = it;
          og.append(h("option", { value: it.id }, `${it.zh}（${it.opening}）`));
        });
        packSel.append(og);
      });
      if (!opt.comfy_ok) rsStatus.replaceChildren(h("div", { class: "fl-warn" }, "⚠ 連不到 ComfyUI，LoRA 清單是空的；重繪前請先開 ComfyUI"));
    }).catch(() => {});
    const restyleValue = () => ({
      profile: profileSel.value, preset: presetSel.value, style_prompt: styleIn.value, negative: negIn.value,
      denoise: Number(denoiseIn.value), seed: Number(seedIn.value) || 0,
      lora: loraSel.value, lora_strength: Number(loraStrIn.value), use_panel_prompt: false,
    });
    function restyleChanged() {
      state.restyle = restyleValue();
      FE.store.set("finishlab.restyle", state.restyle);
      if (state.useRestyle) schedule();
    }
    profileSel.addEventListener("change", fillPresets);
    const runRestyle = async (force) => {
      if (!state.current) { FE.toast("先選一張圖", "warn"); return; }
      if (!styleIn.value.trim()) { FE.toast("請先寫畫風描述", "warn"); styleIn.focus(); return; }
      restyleChanged();
      try {
        const res = await FE.api("/api/finish_lab/restyle", { method: "POST", body: { id: state.current, restyle: state.restyle, force } });
        FE.toast("已送出重繪，進度在右邊的任務欄", "ok");
        CS.trackJob(res.job, () => {
          if (!ctx.active()) return;
          if (!state.useRestyle) { state.useRestyle = true; useRestyleBox.checked = true; FE.store.set("finishlab.useRestyle", true); }
          schedule(0, true);
        });
      } catch (err) {
        FE.fail(err);
      }
    };
    useRestyleBox.addEventListener("change", () => {
      state.useRestyle = useRestyleBox.checked;
      FE.store.set("finishlab.useRestyle", state.useRestyle);
      schedule(0, true);
    });
    const restyleBox = h("div", { class: "stack" },
      h("label", { class: "check" }, useRestyleBox, " 預覽與網點都用重繪後的圖"),
      h("label", { class: "field" }, "畫風描述", styleIn),
      exampleBar,
      h("label", { class: "field" }, "畫風包快速套用（依所選 profile 自動切換 MOSS 自然語言／Anima 標籤）", packSel),
      h("div", { class: "fl-fields" },
        h("label", { class: "field", title: "越低越像原圖：0.25–0.35 只改筆觸質感，0.4–0.55 換畫風但構圖不變，0.6 以上臉和服裝容易跑掉" }, "重繪強度", denoiseIn),
        h("label", { class: "field", title: "0＝依原圖自動決定（同一張圖每次一樣）" }, "Seed（0＝自動）", seedIn),
        h("label", { class: "field" }, "LoRA 強度", loraStrIn)),
      h("label", { class: "field" }, "畫風 LoRA（選填）", loraSel),
      h("div", { class: "fl-fields fl-fields-2" },
        h("label", { class: "field" }, "出圖 profile", profileSel),
        h("label", { class: "field" }, "出圖預設", presetSel)),
      h("label", { class: "field" }, "追加負向提示詞", negIn),
      h("div", { class: "row fl-tight" },
        h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: () => runRestyle(false) }, "▶ 重繪這張"),
        h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "忽略快取，用同樣的設定重新送一次 ComfyUI", onclick: () => runRestyle(true) }, "重新重繪")),
      h("p", { class: "fl-note" }, "用出圖 profile 的模型做低強度 img2img：構圖保留、換筆觸與畫風。重繪很慢，只有按「重繪這張」才會送出；同一張圖、同一組設定會用快取。重繪完成後才會套上下面的網點設定。"),
      rsStatus);
    restyleBox.addEventListener("input", (e) => { if (e.target !== useRestyleBox) restyleChanged(); });
    restyleBox.addEventListener("change", (e) => { if (e.target !== useRestyleBox && e.target !== packSel) restyleChanged(); });

    // ---- 右欄：後處理設定（和專案設定頁同一個表單） -----------------------------------
    const formHolder = h("div", { class: "fl-form" });
    let form = null;
    function buildForm(initial) {
      form = T2C.finishForm(ctx, initial, { onchange: () => schedule() });
      formHolder.replaceChildren(form.el);
    }
    buildForm(state.finish);

    // ---- 右欄：套用到作品 -----------------------------------------------------------
    const projSel = h("select", { "aria-label": "作品" }, h("option", { value: "" }, "（選一部作品）"));
    const loadBtn = h("button", { class: "btn btn-sm", type: "button" }, "載入這部作品的設定");
    const saveBtn = h("button", { class: "btn btn-sm btn-primary", type: "button" }, "存進這部作品");
    loadBtn.addEventListener("click", async () => {
      if (!projSel.value) { FE.toast("先選一部作品", "warn"); return; }
      try {
        const data = await FE.api("/api/project", { query: { project: projSel.value }, signal: ctx.signal });
        buildForm((data.config && data.config.finish) || {});
        FE.toast("已載入作品的組版後處理設定", "ok");
        schedule(0, true);
      } catch (err) {
        FE.fail(err);
      }
    });
    saveBtn.addEventListener("click", async () => {
      if (!projSel.value) { FE.toast("先選一部作品", "warn"); return; }
      if (!(await FE.confirm("用目前的設定取代這部作品的組版後處理設定？", { ok: "存進作品" }))) return;
      saveBtn.disabled = true;
      try {
        await FE.api("/api/project/finish", { body: { project: projSel.value, finish: form.value() } });
        FE.toast("已存進作品；重新組版或看頁面預覽就會生效", "ok");
      } catch (err) {
        FE.fail(err);
      } finally {
        saveBtn.disabled = false;
      }
    });
    FE.api("/api/projects", { signal: ctx.signal }).then((res) => {
      const usable = res.projects || [];
      usable.forEach((p) => projSel.append(h("option", { value: p.id }, p.title || p.id)));
      const cur = CS.currentPid || "";
      if (cur && usable.some((p) => p.id === cur)) projSel.value = cur;
    }).catch(() => {});

    // ---- 右欄：遮罩工具 -------------------------------------------------------------
    const maskKind = h("select", { "aria-label": "遮罩種類" }, MASK_KINDS.map(([v, label]) => h("option", { value: v }, label)));
    const maskFile = h("input", { type: "file", accept: "image/png,image/*", hidden: true });
    const statusBox = h("div", { class: "stack fl-tight" });
    const maskTools = h("div", { class: "stack" },
      h("div", { class: "row fl-tight" },
        h("label", { class: "field grow" }, "遮罩種類", maskKind)),
      h("div", { class: "row fl-tight" },
        h("button", {
          class: "btn btn-sm", type: "button",
          onclick: () => {
            if (!state.current) return;
            window.open("/api/finish_lab/mask?id=" + encodeURIComponent(state.current) + "&kind=" + maskKind.value, "_blank");
          },
        }, "下載原尺寸遮罩"),
        h("button", { class: "btn btn-sm", type: "button", onclick: () => state.current && maskFile.click() }, "上傳修正後的遮罩"),
        h("button", {
          class: "btn btn-sm btn-ghost", type: "button",
          onclick: async () => {
            if (!state.current) return;
            await FE.api("/api/finish_lab/masks/reset", { method: "POST", body: { id: state.current, kinds: [maskKind.value] } });
            FE.toast("已清掉這個遮罩，下次預覽時重算", "ok");
            schedule(0, true);
          },
        }, "重算"), maskFile),
      h("p", { class: "fl-note" },
        "人物遮罩：白＝人物、黑＝背景。深度：越白越近。皮膚／頭髮／衣服用四個顏色：黑＝非人物、膚色 #FFC4A0＝皮膚、棕 #78461E＝頭髮、藍 #3C6EDC＝衣服。用修圖軟體修好後傳回，之後的預覽就用修過的。"),
      statusBox);
    maskFile.addEventListener("change", async () => {
      const file = maskFile.files && maskFile.files[0];
      maskFile.value = "";
      if (!file || !state.current) return;
      try {
        const data = await readFile(file);
        await FE.api("/api/finish_lab/mask", { method: "POST", body: { id: state.current, kind: maskKind.value, data } });
        FE.toast("已換上修正後的遮罩", "ok");
        schedule(0, true);
      } catch (err) {
        FE.fail(err);
      }
    });
    FE.api("/api/finish_lab/status", { signal: ctx.signal }).then((st) => {
      const lines = [];
      if (!st.onnx) lines.push("沒有安裝 onnxruntime／numpy：分區遮罩都不能算（pip install onnxruntime numpy）");
      else {
        if (!st.person_model) lines.push("還沒下載「動漫人物去背」模型（設定 → 模型）：人物／背景分區不能用");
        if (!st.depth_model) lines.push("還沒下載「深度估計 Depth Anything V2 Small」模型（設定 → 模型）：遠近分區不能用");
      }
      if (!st.parts) lines.push("沒有安裝 opencv-python-headless：皮膚／頭髮／衣服分區不能用");
      statusBox.replaceChildren(...lines.map((l) => h("div", { class: "fl-warn" }, "⚠ " + l)));
    }).catch(() => {});

    // ---- 中間：預覽 -----------------------------------------------------------------
    const viewBar = h("div", { class: "fl-seg", role: "tablist" });
    const compareBox = h("input", { type: "checkbox" });
    const actualBox = h("input", { type: "checkbox" });
    const statusEl = h("span", { class: "fl-status" });
    const warnEl = h("div", { class: "fl-warns" });
    const stage = h("div", { class: "fl-stage" });

    function drawViewBar() {
      viewBar.replaceChildren(...VIEWS.map(([v, label]) => h("button", {
        class: "fl-seg-btn" + (state.view === v ? " active" : ""), type: "button", role: "tab",
        "aria-selected": state.view === v ? "true" : "false",
        onclick: () => { state.view = v; drawViewBar(); schedule(0, true); },
      }, label)));
    }
    drawViewBar();
    compareBox.addEventListener("change", () => { state.compare = compareBox.checked; schedule(0, true); });
    actualBox.addEventListener("change", () => { state.actual = actualBox.checked; drawStage(state.last, state.lastOrig); });

    function imgNode(src, caption) {
      return h("figure", { class: "fl-fig" },
        h("img", { src, alt: caption }),
        h("figcaption", {}, caption));
    }

    function drawStage(main, orig) {
      stage.classList.toggle("actual", state.actual);
      stage.classList.toggle("compare", Boolean(state.compare && orig));
      if (!main) {
        stage.replaceChildren(h("div", { class: "fl-empty" }, state.current ? "處理中…" : "先在左邊上傳或選一張圖。"));
        return;
      }
      const label = (VIEWS.find(([v]) => v === state.view) || ["", ""])[1];
      const nodes = [];
      if (state.compare && orig) nodes.push(imgNode(orig, "裁切後原圖"));
      nodes.push(imgNode(main, label));
      stage.replaceChildren(...nodes);
    }

    function setDirty(on) {
      state.dirty = on;
      dirtyEl.hidden = !on;
      refreshBtn.classList.toggle("btn-primary", on);
    }

    let timer = null;
    // delay：毫秒（不給＝輸入中的去抖動）；force：不管「自動更新」有沒有打開都處理（換圖、換檢視、按按鈕）
    function schedule(delay, force) {
      clearTimeout(timer);
      if (!force && !state.auto) {
        setDirty(true);
        return;
      }
      timer = setTimeout(refresh, delay == null ? 350 : delay);
    }

    async function preview(view) {
      return FE.api("/api/finish_lab/preview", {
        method: "POST",
        body: {
          id: state.current, view, finish: form.value(), use_restyle: state.useRestyle, restyle: restyleValue(),
          width: Number(widthIn.value), aspect: aspectSel.value,
          focus_x: Number(focusX.value), focus_y: Number(focusY.value), zoom: Number(zoomIn.value),
        },
        signal: ctx.signal,
      });
    }

    async function refresh() {
      if (ctx.active && !ctx.active()) return;
      setDirty(false);
      state.finish = form.value();
      FE.store.set("finishlab.finish", state.finish);
      if (!state.current) { drawStage(null); downloadBtn.hidden = true; return; }
      const seq = ++state.seq;
      statusEl.textContent = "處理中…";
      stage.classList.add("busy");
      refreshBtn.disabled = true;
      try {
        const [main, orig] = await Promise.all([
          preview(state.view),
          state.compare && state.view !== "original" ? preview("original") : Promise.resolve(null),
        ]);
        if (seq !== state.seq) return;
        state.last = main.image;
        state.lastOrig = orig && orig.image;
        if (main.image) {
          drawStage(state.last, state.lastOrig);
          statusEl.textContent = main.width + "×" + main.height + " px · " + main.ms + " ms";
        } else {
          stage.replaceChildren(h("div", { class: "fl-empty" }, "這張圖還沒有可以顯示的結果（見上面的提示）"));
          statusEl.textContent = "";
        }
        const warns = (main.warnings || []).concat((orig && orig.warnings) || []);
        if (state.view === "result" && state.finish.mode === "screentone" && state.finish.regions && state.finish.regions.enabled && !main.regions_active) {
          warns.push("分區已打開，但每一區都是「沿用、不淡化」，結果和不分區一樣");
        }
        warnEl.replaceChildren(...[...new Set(warns)].map((w) => h("div", { class: "fl-warn" }, "⚠ " + w)));
        downloadBtn.hidden = !main.image;
        downloadBtn.href = main.image || "#";
        const cur = state.images.find((i) => i.id === state.current);
        const stem = cur ? cur.name.replace(/\.[^.]+$/, "") : "image";
        downloadBtn.setAttribute("download", stem + "." + state.view + ".png");
      } catch (err) {
        if (err.name === "AbortError") return;
        statusEl.textContent = "";
        warnEl.replaceChildren(h("div", { class: "fl-error" }, "✕ " + (err.message || err)));
      } finally {
        if (seq === state.seq) {
          stage.classList.remove("busy");
          refreshBtn.disabled = false;
        }
      }
    }

    // ---- 拖拉對比（按下按鈕時才產生一次，是當下設定的快照） ----------------------------
    async function openSlider() {
      if (!state.current) { FE.toast("先選一張圖", "warn"); return; }
      sliderBtn.disabled = true;
      const old = sliderBtn.textContent;
      sliderBtn.textContent = "產生對比中…";
      let before, after;
      try {
        [before, after] = await Promise.all([preview("original"), preview("result")]);
      } catch (err) {
        FE.fail(err);
        return;
      } finally {
        sliderBtn.disabled = false;
        sliderBtn.textContent = old;
      }
      if (!after.image) { FE.toast("沒有產生結果", "warn"); return; }

      const box = h("div", { class: "fl-cmp", style: { aspectRatio: after.width + " / " + after.height, "--x": "50%", "--ar": String(after.width / after.height) } },
        h("img", { src: after.image, alt: "處理結果", draggable: "false" }),
        h("img", { class: "fl-cmp-before", src: before.image, alt: "裁切後原圖", draggable: "false" }),
        h("div", { class: "fl-cmp-bar" }), h("div", { class: "fl-cmp-knob" }, "⇆"),
        h("span", { class: "fl-cmp-tag l" }, "原圖"), h("span", { class: "fl-cmp-tag r" }, "處理後"));
      const range = h("input", { type: "range", min: "0", max: "100", value: "50", step: "0.1", "aria-label": "原圖／處理後的分界位置" });
      const setX = (pct) => {
        pct = Math.max(0, Math.min(100, pct));
        box.style.setProperty("--x", pct + "%");
        range.value = String(pct);
      };
      const fromEvent = (e) => {
        const r = box.getBoundingClientRect();
        setX((e.clientX - r.left) / r.width * 100);
      };
      let dragging = false;
      box.addEventListener("pointerdown", (e) => { dragging = true; box.setPointerCapture(e.pointerId); fromEvent(e); });
      box.addEventListener("pointermove", (e) => { if (dragging) fromEvent(e); });
      box.addEventListener("pointerup", () => { dragging = false; });
      range.addEventListener("input", () => setX(Number(range.value)));

      const close = () => {
        overlay.remove();
        document.removeEventListener("keydown", onKey);
      };
      const onKey = (e) => {
        if (e.key === "Escape") close();
        if (e.key === "ArrowLeft") setX(Number(range.value) - 2);
        if (e.key === "ArrowRight") setX(Number(range.value) + 2);
      };
      const cur = state.images.find((i) => i.id === state.current);
      const overlay = h("div", { class: "fl-cmp-overlay", role: "dialog", "aria-modal": "true", "aria-label": "拖拉對比",
        onclick: (e) => { if (e.target === overlay) close(); } },
        h("div", { class: "fl-cmp-wrap" },
          h("div", { class: "fl-cmp-head" },
            h("strong", {}, cur ? cur.name : ""),
            h("span", { class: "fl-cmp-meta" }, after.width + "×" + after.height + " px"),
            h("span", { class: "fl-cmp-meta" }, "按下時的設定快照；改設定後請重新按「拖拉對比」"),
            h("span", { class: "grow" }),
            h("button", { class: "btn btn-sm", type: "button", onclick: close, "aria-label": "關閉" }, "✕ 關閉")),
          box, range,
          h("p", { class: "fl-cmp-hint" }, "拖動中間的線，或用 ← → 鍵移動；按 Esc 關閉。")));
      document.body.append(overlay);
      document.addEventListener("keydown", onKey);
    }

    // ---- 版面 -----------------------------------------------------------------------
    const section = (key, title, body, open) => {
      const det = h("details", { class: "fl-sec", open: FE.store.get("finishlab.sec." + key, open) !== false },
        h("summary", {}, title), h("div", { class: "fl-sec-body" }, body));
      det.addEventListener("toggle", () => FE.store.set("finishlab.sec." + key, det.open));
      return det;
    };

    const top = h("div", { class: "fl-top" },
      h("div", { class: "fl-title" },
        h("h1", {}, "組版測試／單圖處理"),
        h("p", { class: "cs-sub" }, "上傳一張圖，調網點、限定色碼表與人物／背景／遠近／皮膚頭髮衣服分區，馬上看結果；調好可以下載，或把設定存進作品。")),
      h("div", { class: "fl-actions" },
        h("label", { class: "check", title: "調整設定後自動重新處理（大圖或分區較慢時可以關掉，改按「立即更新」）" }, autoBox, " 自動更新"),
        refreshBtn, sliderBtn, downloadBtn, workflowBtn));

    const left = h("aside", { class: "fl-side" }, dropZone, fileIn, thumbsEl);

    const middle = h("section", { class: "fl-main" },
      h("div", { class: "fl-bar" },
        viewBar,
        h("div", { class: "fl-bar-opts" },
          h("label", { class: "check" }, compareBox, " 和原圖並排"),
          h("label", { class: "check", title: "以實際像素顯示，才看得清楚網點" }, actualBox, " 實際像素"))),
      h("div", { class: "fl-bar fl-bar-sub" }, statusEl, dirtyEl),
      warnEl,
      stage);

    const right = h("aside", { class: "fl-panel" },
      section("panel", "格子（組版測試）", panelBox, true),
      section("restyle", "事後重繪（AI 換畫風）", restyleBox, false),
      section("finish", "組版後處理", formHolder, true),
      section("mask", "遮罩（手動修正）", maskTools, false),
      section("apply", "套用到作品", h("div", { class: "stack" },
        h("p", { class: "muted fl-tight" }, "小說轉漫：用在組版階段。漫畫翻譯／嵌字：可選擇啟用，譯嵌輸出時先套在底圖，文字保持清晰。預設關閉（off）。"),
        projSel, h("div", { class: "row fl-tight" }, loadBtn, saveBtn)), false));

    ctx.view(h("div", { class: "fl-page" }, top, h("div", { class: "fl-grid" }, left, middle, right)));
    drawStage(null);
    await loadImages();
    schedule(0, true);
  };
})();
