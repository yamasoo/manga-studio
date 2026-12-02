// 分鏡切格與偵測頁面（#/frames/:id）：支援挑頁拆格、GPU 加速偵測、人類可讀 SVG 版型卡、出血邊微調與規範命名匯出
(function () {
  "use strict";

  const { h, svg } = FE;
  const EDGES = [
    ["top", "上"],
    ["right", "右"],
    ["bottom", "下"],
    ["left", "左"],
  ];

  // 繪製人類可讀的 SVG 版型線框圖（標示閱讀順序 ①②③、出血紅線、疊格陰影）
  function buildLayoutSvg(panels, widthPx, heightPx) {
    const W = 180, H = 252;
    const M = 14; // 內框留白，讓出血邊能視覺化延伸到紙邊
    const iw = W - M * 2, ih = H - M * 2;
    const el = svg("svg", {
      viewBox: `0 0 ${W} ${H}`,
      style: `width:${widthPx || 160}px;height:${heightPx || 224}px;background:#fff;border:1px solid var(--border,#d6d0c4);border-radius:6px;display:block;flex-shrink:0`,
    });
    // 頁面內框參考虛線
    el.append(svg("rect", {
      x: M, y: M, width: iw, height: ih,
      fill: "none", stroke: "#e5e0d5", "stroke-width": 1, "stroke-dasharray": "3,3",
    }));

    const ordered = panels.map((p, idx) => ({ p, idx })).sort((a, b) => ((a.p.z || 0) - (b.p.z || 0)) || (a.idx - b.idx));
    ordered.forEach(({ p, idx }) => {
      const b = p.norm_box || p.box || [0, 0, 1, 1];
      const bleed = new Set(p.bleed || []);
      const z = Number(p.z || 0);
      const x0 = bleed.has("left") ? 0 : M + b[0] * iw;
      const y0 = bleed.has("top") ? 0 : M + b[1] * ih;
      const x1 = bleed.has("right") ? W : M + b[2] * iw;
      const y1 = bleed.has("bottom") ? H : M + b[3] * ih;
      const rw = Math.max(8, x1 - x0), rh = Math.max(8, y1 - y0);

      if (z > 0) {
        el.append(svg("rect", {
          x: x0 - 3, y: y0 - 3, width: rw + 6, height: rh + 6,
          fill: "#ffffff", stroke: "none",
        }));
      }
      el.append(svg("rect", {
        x: x0, y: y0, width: rw, height: rh,
        fill: z > 0 ? "rgba(234,179,8,0.16)" : (bleed.size ? "rgba(220,38,38,0.10)" : "rgba(37,99,235,0.08)"),
        stroke: z > 0 ? "#b45309" : "#334155",
        "stroke-width": 1.6,
      }));
      // 標示出血紅線（貼到紙邊的那幾條邊）
      if (bleed.has("top")) el.append(svg("line", { x1: x0, y1: 1.5, x2: x1, y2: 1.5, stroke: "#dc2626", "stroke-width": 3 }));
      if (bleed.has("bottom")) el.append(svg("line", { x1: x0, y1: H - 1.5, x2: x1, y2: H - 1.5, stroke: "#dc2626", "stroke-width": 3 }));
      if (bleed.has("left")) el.append(svg("line", { x1: 1.5, y1: y0, x2: 1.5, y2: y1, stroke: "#dc2626", "stroke-width": 3 }));
      if (bleed.has("right")) el.append(svg("line", { x1: W - 1.5, y1: y0, x2: W - 1.5, y2: y1, stroke: "#dc2626", "stroke-width": 3 }));

      const cx = x0 + rw / 2, cy = y0 + rh / 2;
      el.append(svg("circle", { cx, cy, r: 10, fill: z > 0 ? "#b45309" : (bleed.size ? "#dc2626" : "#1e3a8a") }));
      el.append(svg("text", {
        x: cx, y: cy + 4, "text-anchor": "middle",
        "font-size": 11, "font-weight": "700", fill: "#fff",
      }, String(idx + 1)));
    });
    return el;
  }

  PAGES["frames/:id"] = async (ctx) => {
    const pid = ctx.params.id;
    const selectedPages = new Set();
    let pickerPage = 0;
    const PICKER_PER_PAGE = 24;
    let showPicker = true;

    async function render() {
      const [pRes, srcRes, allProjRes, tplRes] = await Promise.all([
        FE.api("/api/projects/" + encodeURIComponent(pid)),
        FE.api("/api/projects/" + encodeURIComponent(pid) + "/source/pages"),
        FE.api("/api/projects"),
        FE.api("/api/frames/" + encodeURIComponent(pid) + "/templates").catch(() => ({ templates: [] })),
      ]);
      if (ctx.active && !ctx.active()) return;
      const p = pRes.project;
      const srcPages = srcRes.pages || [];
      const novelProjects = (allProjRes.projects || []).filter((x) => x.kind === "novel" || x.kind === "mixed");
      const exportedTemplates = tplRes.templates || [];

      CS.setProject(p.id, p.title, p.kind);
      ctx.crumbs([
        { label: "作品櫃", href: "#/" },
        { label: p.title, href: "#/project/" + encodeURIComponent(pid) },
        { label: "分鏡偵測" },
      ]);

      let fRes = { detected: false, pages: [] };
      try {
        fRes = await FE.api("/api/frames/" + encodeURIComponent(pid) + "/chapters/1");
      } catch (_) {}
      if (ctx.active && !ctx.active()) return;
      const detectedPages = fRes.pages || [];
      const detectedSet = new Set(detectedPages.map((x) => x.page));

      const rangeInput = h("input", {
        type: "text",
        placeholder: "輸入頁碼，例如：6, 12-15（或直接點下方縮圖）",
        style: "width:300px",
        value: Array.from(selectedPages).sort((a, b) => a - b).join(", "),
      });

      async function startDetect(pagesArg) {
        const res = await FE.api("/api/frames/" + encodeURIComponent(pid) + "/detect", {
          method: "POST",
          body: { chapter: 1, pages: pagesArg || null },
        });
        CS.toast(pagesArg ? "已啟動挑頁分鏡偵測（GPU 加速）" : "已啟動整本分鏡偵測");
        CS.trackJob(res.job, () => render());
      }

      const detectSelectedBtn = h("button", {
        class: "btn btn-primary",
        type: "button",
        onclick: () => {
          const spec = rangeInput.value.trim();
          if (!spec && !selectedPages.size) {
            CS.toast("請先點選感興趣的頁面，或在輸入框填入頁碼（例如 6, 12-15）", "warn");
            return;
          }
          startDetect(spec || Array.from(selectedPages).sort((a, b) => a - b));
        },
      }, "只拆選定頁面");

      const detectAllBtn = h("button", {
        class: "btn",
        type: "button",
        onclick: () => startDetect(null),
      }, "整本偵測（" + srcPages.length + " 頁）");

      const toT2cBtn = h("button", {
        class: "btn",
        type: "button",
        disabled: !fRes.detected,
        onclick: async () => {
          const res = await FE.api("/api/frames/" + encodeURIComponent(pid) + "/to-storyboard", {
            method: "POST",
            body: { chapter: 1 },
          });
          CS.toast("已轉換至 create/storyboard/" + res.file + "（" + res.pages + " 頁）");
        },
      }, "匯出分鏡檔");

      const head = h(
        "div",
        { class: "cs-head" },
        h("div", {},
          h("h1", {}, "分鏡切格與版型萃取 — " + p.title),
          h("p", { class: "cs-sub" }, "挑選感興趣的頁面拆分（DirectML GPU 加速），直接轉成人類可讀版型與出血模板"),
        ),
        h("div", { class: "cs-row" }, toT2cBtn, detectAllBtn),
      );

      // ── 挑頁選擇區（縮圖點選＋頁碼區間） ──
      const totalPickerPages = Math.max(1, Math.ceil(srcPages.length / PICKER_PER_PAGE));
      if (pickerPage >= totalPickerPages) pickerPage = totalPickerPages - 1;
      const sliceStart = pickerPage * PICKER_PER_PAGE;
      const slicePages = srcPages.slice(sliceStart, sliceStart + PICKER_PER_PAGE);

      const pickerGrid = h(
        "div",
        { class: "cs-thumbs", style: "margin-top:10px" },
        ...slicePages.map((pg, i) => {
          const pno = sliceStart + i + 1;
          const isSel = selectedPages.has(pno);
          const isDone = detectedSet.has(pno);
          return h("div", {
            class: "cs-thumb",
            style: "cursor:pointer;position:relative;" + (isSel ? "outline:3px solid var(--accent,#2563eb);background:rgba(37,99,235,0.06)" : ""),
            onclick: () => {
              if (selectedPages.has(pno)) selectedPages.delete(pno);
              else selectedPages.add(pno);
              rangeInput.value = Array.from(selectedPages).sort((a, b) => a - b).join(", ");
              render();
            },
          },
            h("img", { src: pg.url, alt: pg.file, loading: "lazy" }),
            h("div", { class: "cs-thumb-cap cs-mono" },
              (isSel ? "✓ " : "") + "p" + String(pno).padStart(3, "0") + (isDone ? "（已拆）" : ""),
            ),
          );
        }),
      );

      const pickerCard = h("div", { class: "cs-card" },
        h("div", { class: "cs-card-title" },
          "① 挑選要拆分鏡的頁面（已選 " + selectedPages.size + " 頁／共 " + srcPages.length + " 頁）",
          h("div", { class: "cs-row" },
            h("button", {
              class: "btn btn-sm btn-ghost",
              type: "button",
              onclick: () => { showPicker = !showPicker; render(); },
            }, showPicker ? "收合縮圖" : "展開挑頁縮圖"),
          ),
        ),
        h("div", { class: "cs-row" },
          rangeInput,
          detectSelectedBtn,
          selectedPages.size
            ? h("button", {
                class: "btn btn-sm",
                type: "button",
                onclick: () => { selectedPages.clear(); render(); },
              }, "清除選取")
            : null,
        ),
        showPicker && srcPages.length
          ? h("div", {},
              totalPickerPages > 1
                ? h("div", { class: "cs-row", style: "margin-top:8px" },
                    h("button", {
                      class: "btn btn-sm",
                      type: "button",
                      disabled: pickerPage <= 0,
                      onclick: () => { pickerPage = Math.max(0, pickerPage - 1); render(); },
                    }, "← 上 24 頁"),
                    h("span", { class: "cs-sub" }, "第 " + (sliceStart + 1) + "–" + Math.min(srcPages.length, sliceStart + PICKER_PER_PAGE) + " 頁"),
                    h("button", {
                      class: "btn btn-sm",
                      type: "button",
                      disabled: pickerPage >= totalPickerPages - 1,
                      onclick: () => { pickerPage = Math.min(totalPickerPages - 1, pickerPage + 1); render(); },
                    }, "下 24 頁 →"),
                  )
                : null,
              pickerGrid,
            )
          : null,
      );

      // ── 匯出成版型模板對話框 ──
      function openExportModal(pg, panelsState) {
        const n = panelsState.length;
        const seq = exportedTemplates.filter((t) => (t.panels || []).length === n).length + 1;
        const hasBleed = panelsState.some((x) => (x.bleed || []).length > 0);
        const hasOverlap = panelsState.some((x) => Number(x.z || 0) > 0);
        const tags = [];
        if (hasBleed) tags.push("出血");
        if (hasOverlap) tags.push("疊格");
        const defaultName = n + "格-" + String(seq).padStart(2, "0") + "-來自《" + p.title + "》p" + String(pg.page).padStart(3, "0") + (tags.length ? "（" + tags.join("・") + "）" : "");

        const nameIn = h("input", { type: "text", value: defaultName, style: "width:100%" });
        const targetSel = h("select", { style: "width:100%" },
          h("option", { value: "" }, "只存在此漫畫的版型紀錄中（frames/templates/）"),
          ...novelProjects.map((np) => h("option", { value: np.id }, "同步存入小說轉漫專案：《" + np.title + "》")),
        );

        FE.modal({
          title: "存成人類可讀版型模板（第 " + pg.page + " 頁）",
          body: h("div", { class: "cs-row", style: "align-items:flex-start;gap:16px" },
            buildLayoutSvg(panelsState, 150, 210),
            h("div", { style: "flex:1;display:flex;flex-direction:column;gap:10px" },
              CS.field("版型名稱（格數-序號-來自作品）", nameIn),
              CS.field("同時加入小說轉漫專案版型庫", targetSel),
              h("p", { class: "cs-sub" }, "存入後即可在小說轉漫的「分鏡版型」直接套用，支援單邊出血與疊格組版。"),
            ),
          ),
          foot: (close) => [
            h("button", { class: "btn", type: "button", onclick: () => close() }, "取消"),
            h("button", {
              class: "btn btn-primary",
              type: "button",
              onclick: async () => {
                const overrides = {};
                panelsState.forEach((panel, idx) => {
                  overrides[String(idx)] = { bleed: panel.bleed || [], z: Number(panel.z || 0) };
                });
                const res = await FE.api("/api/frames/" + encodeURIComponent(pid) + "/export-template", {
                  method: "POST",
                  body: {
                    chapter: 1,
                    page: pg.page,
                    name: nameIn.value.trim(),
                    target_project_id: targetSel.value,
                    overrides,
                  },
                });
                close();
                CS.toast("已存入版型：「" + res.name + "」");
                render();
              },
            }, "確認存入版型"),
          ],
        });
      }

      // ── ② 已拆分的頁面（人類可讀 SVG 版型卡＋出血邊微調） ──
      const resultCards = detectedPages.map((pg) => {
        const panelsState = (pg.panels || []).map((x) => ({
          norm_box: x.norm_box || x.box || [0, 0, 1, 1],
          bleed: (x.bleed || []).slice(),
          z: Number(x.z || 0),
        }));
        const svgSlot = h("div", {});
        function refreshSvg() {
          svgSlot.replaceChildren(buildLayoutSvg(panelsState, 160, 224));
        }
        refreshSvg();

        const panelRows = panelsState.map((panel, idx) => {
          const bleedSet = new Set(panel.bleed);
          const edgeBtns = EDGES.map(([edgeKey, edgeLbl]) => {
            const btn = h("button", {
              class: "btn btn-sm" + (bleedSet.has(edgeKey) ? " btn-primary" : ""),
              type: "button",
              style: "padding:2px 6px;min-width:26px",
              onclick: () => {
                if (bleedSet.has(edgeKey)) bleedSet.delete(edgeKey);
                else bleedSet.add(edgeKey);
                panel.bleed = Array.from(bleedSet);
                btn.className = "btn btn-sm" + (bleedSet.has(edgeKey) ? " btn-primary" : "");
                refreshSvg();
              },
            }, edgeLbl);
            return btn;
          });
          const zBtn = h("button", {
            class: "btn btn-sm" + (panel.z > 0 ? " btn-primary" : ""),
            type: "button",
            style: "padding:2px 8px",
            title: "標記為疊在底層大格之上的畫中畫小格",
            onclick: () => {
              panel.z = panel.z > 0 ? 0 : 1;
              zBtn.className = "btn btn-sm" + (panel.z > 0 ? " btn-primary" : "");
              refreshSvg();
            },
          }, "疊格");

          return h("div", { class: "cs-row", style: "justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border,#e5e0d5)" },
            h("strong", { style: "min-width:52px" }, "第 " + (idx + 1) + " 格"),
            h("div", { class: "cs-row", style: "gap:4px" },
              h("span", { class: "cs-sub" }, "出血："),
              ...edgeBtns,
              zBtn,
            ),
          );
        });

        return h("div", { class: "cs-card", style: "margin-top:12px" },
          h("div", { class: "cs-card-title" },
            "p" + String(pg.page).padStart(3, "0") + " — " + panelsState.length + " 格・" + (pg.bubbles || []).length + " 對話框",
            h("div", { class: "cs-row" },
              pg.has_bleed ? CS.badge("含出血", "warn") : null,
              pg.has_overlap ? CS.badge("含疊格", "ok") : null,
              h("button", {
                class: "btn btn-sm btn-primary",
                type: "button",
                onclick: () => openExportModal(pg, panelsState),
              }, "存成版型模板"),
            ),
          ),
          h("div", { class: "cs-row", style: "align-items:flex-start;gap:16px;flex-wrap:wrap" },
            h("img", {
              src: pg.overlay_url + "?t=" + Date.now(),
              alt: pg.id,
              loading: "lazy",
              style: "width:160px;height:224px;object-fit:contain;background:#f7f4ec;border:1px solid var(--border,#d6d0c4);border-radius:6px",
            }),
            svgSlot,
            h("div", { style: "flex:1;min-width:240px" },
              h("div", { class: "cs-sub", style: "margin-bottom:6px" }, "點擊「上／右／下／左」可微調單邊出血（紅線），點「疊格」可標記畫中畫："),
              ...panelRows,
            ),
          ),
        );
      });

      const resultsSection = h("div", { style: "margin-top:16px" },
        h("h2", { style: "font-size:16px;margin:0 0 8px" }, "② 拆分結果與人類可讀版型（" + detectedPages.length + " 頁）"),
        detectedPages.length
          ? h("div", {}, ...resultCards)
          : h("div", { class: "cs-card" }, h("p", { class: "cs-sub" }, "尚未拆分任何頁面。請在上方挑選 1 至數頁感興趣的漫畫頁，按「只拆選定頁面」即可快速萃取版型。")),
      );

      // ── ③ 已存版型清單 ──
      const savedSection = exportedTemplates.length
        ? h("div", { class: "cs-card", style: "margin-top:16px" },
            h("div", { class: "cs-card-title" }, "③ 本作品已萃取的版型模板（" + exportedTemplates.length + " 組）"),
            h("div", { class: "cs-thumbs" },
              ...exportedTemplates.map((tpl) => {
                const pseudoPanels = (tpl.panels || []).map((box, i) => ({
                  norm_box: box,
                  bleed: (tpl.bleed || [])[i] || [],
                  z: (tpl.layers || [])[i] || 0,
                }));
                return h("div", { class: "cs-thumb", style: "padding:8px;align-items:center;display:flex;flex-direction:column;gap:6px" },
                  buildLayoutSvg(pseudoPanels, 120, 168),
                  h("div", { class: "cs-thumb-cap", style: "white-space:normal;text-align:center" }, tpl.name || tpl.key),
                );
              }),
            ),
          )
        : null;

      ctx.view(h("div", { class: "cs-page" }, head, pickerCard, resultsSection, savedSection));
    }

    await render();
  };
})();
