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
    const describeBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      title: "使用 Vision LLM 依目前畫面反推提示詞，並整合你想調整的內容",
      onclick: async () => {
        describeBtn.disabled = true;
        try {
          const res = await T2C.post("/api/edit/describe", {
            chapter: opts.chapter, image: opts.file, request: request.value.trim(),
          });
          if (res && res.prompt) {
            request.value = res.prompt;
            FE.toast("已由 Vision LLM 產生／整合提示詞", "ok");
          }
        } catch (err) { FE.fail(err); } finally { describeBtn.disabled = false; }
      },
    }, "看圖反推 Prompt（Vision LLM）");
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
          describeBtn),
        h("label", { class: "row t2c-tight" }, h("span", { class: "t2c-small" }, "重畫幅度（denoise）"), denoiseIn, denoiseLabel),
        request, ...notes),
      foot: (done) => [
        h("button", { class: "btn", type: "button", onclick: () => done() }, "取消"),
        h("button", { class: "btn btn-primary", type: "button", onclick: () => {
          if (!request.value.trim()) { FE.toast("請寫要改什麼，或先按「看圖反推 Prompt」", "err"); return; }
          done();
          T2C.run("/api/task/edit", {
            chapter: opts.chapter, image: opts.file,
            request: request.value.trim(), marks,
            denoise: Number(denoiseIn.value),
          });
        } }, marks.length ? "送出局部修圖" : "送出重繪"),
      ],
    });
  };
})();
