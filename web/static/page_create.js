// 小說轉漫畫完整內頁（對標原 text2comics）：
// 1. #/create/:id                     章節與劇本總表（點任一章進入七分頁）
// 2. #/create/:id/bible               視覺聖經（角色/地點正式卡、草稿確認入庫、編輯與新建）
// 3. #/create/:id/layouts             分鏡版型總覽（SVG 繪製每組版面格與閱讀序）
// 4. #/create/:id/chapter/:ch         單章七階段（原著/切對話/規劃/劇本/分鏡/出圖/頁面與輸出）
//    以及左欄快捷入口 /storyboard、/panels、/pages
(function () {
  "use strict";

  const { h, svg } = FE;

  /* ── 1. 章節與劇本總表（#/create/:id） ── */
  PAGES["create/:id"] = async (ctx) => {
    const pid = ctx.params.id;

    async function render() {
      const [pRes, cRes] = await Promise.all([
        FE.api("/api/projects/" + encodeURIComponent(pid)),
        FE.api("/api/create/" + encodeURIComponent(pid) + "/overview"),
      ]);
      if (ctx.active && !ctx.active()) return;
      const p = pRes.project;
      CS.setProject(p.id, p.title, p.kind);
      ctx.crumbs([
        { label: "作品櫃", href: "#/" },
        { label: p.title, href: "#/project/" + encodeURIComponent(pid) },
        { label: "章節與劇本" },
      ]);

      const chapters = cRes.chapters || [];
      const head = h(
        "div",
        { class: "cs-head" },
        h("div", {},
          h("h1", {}, "小說轉漫畫：章節與劇本 — " + p.title),
          h("p", { class: "cs-sub" }, "共 " + chapters.length + " 章 ｜ 角色卡 " + (cRes.characters || []).length + " ｜ 地點卡 " + (cRes.locations || []).length + " ｜ 畫風 " + (p.style || "jp_bw")),
        ),
        h("div", { class: "cs-row" },
          h("a", { class: "btn btn-sm", href: "#/create/" + encodeURIComponent(pid) + "/bible" }, "視覺聖經"),
          h("a", { class: "btn btn-sm", href: "#/create/" + encodeURIComponent(pid) + "/layouts" }, "分鏡版型"),
          h("a", { class: "btn btn-sm btn-primary", href: "#/import-novel" }, "＋ 匯入小說切章"),
        ),
      );

      const chHref = (ch, sub) => "#/create/" + encodeURIComponent(pid) + "/chapter/" + ch + (sub ? "/" + sub : "");

      const body = chapters.length
        ? h(
            "table",
            { class: "cs-table" },
            h("thead", {},
              h("tr", {},
                h("th", {}, "章節"),
                h("th", {}, "原著"),
                h("th", {}, "切對話"),
                h("th", {}, "規劃"),
                h("th", {}, "劇本"),
                h("th", {}, "分鏡"),
                h("th", {}, "成頁"),
                h("th", {}, "操作"),
              ),
            ),
            h("tbody", {},
              ...chapters.map((ch) =>
                h("tr", {},
                  h("td", {}, h("a", { href: chHref(ch.chapter), style: "font-weight:600" }, "第 " + ch.chapter + " 章")),
                  h("td", {}, CS.badge(ch.has_novel ? ch.novel_chars + " 字" : "無", ch.has_novel ? "ok" : "")),
                  h("td", {}, CS.badge(ch.has_scenes ? "✓" : "—", ch.has_scenes ? "ok" : "")),
                  h("td", {}, CS.badge(ch.has_plan ? "✓" : "—", ch.has_plan ? "ok" : "")),
                  h("td", {}, CS.badge(ch.has_script ? "✓" : "—", ch.has_script ? "ok" : "")),
                  h("td", {}, CS.badge(ch.has_storyboard ? ch.page_count + " 頁 / " + ch.panel_count + " 格" : "—", ch.has_storyboard ? "ok" : "")),
                  h("td", {}, CS.badge(ch.has_composed ? ch.composed_count + " 頁" : "—", ch.has_composed ? "ok" : "")),
                  h("td", {},
                    h("div", { class: "cs-row" },
                      h("a", { class: "btn btn-sm btn-primary", href: chHref(ch.chapter) }, "進入七階段"),
                      h("a", { class: "btn btn-sm", href: chHref(ch.chapter, "storyboard") }, "分鏡"),
                      h("a", { class: "btn btn-sm", href: chHref(ch.chapter, "pages") }, "頁面"),
                    ),
                  ),
                ),
              ),
            ),
          )
        : h("div", { class: "cs-card" }, h("p", { class: "cs-sub" }, "尚未匯入原著小說。請點右上角「＋ 匯入小說切章」匯入 .txt / .md / .docx。"));

      ctx.view(h("div", { class: "cs-page" }, head, body));
    }

    await render();
  };

  /* ── 2. 視覺聖經（#/create/:id/bible） ── */
  PAGES["create/:id/bible"] = async (ctx) => {
    const pid = ctx.params.id;
    let editing = null; // { kind, id, draft, markdown }

    async function render() {
      const [pRes, bRes] = await Promise.all([
        FE.api("/api/projects/" + encodeURIComponent(pid)),
        FE.api("/api/create/" + encodeURIComponent(pid) + "/bible"),
      ]);
      if (ctx.active && !ctx.active()) return;
      const p = pRes.project;
      CS.setProject(p.id, p.title, p.kind);
      ctx.crumbs([
        { label: "作品櫃", href: "#/" },
        { label: p.title, href: "#/project/" + encodeURIComponent(pid) },
        { label: "視覺聖經" },
      ]);

      async function openCard(kind, cid, draft) {
        const res = await FE.api("/api/create/" + encodeURIComponent(pid) + "/bible/" + kind + "/" + encodeURIComponent(cid) + (draft ? "?draft=true" : ""));
        editing = { kind, id: cid, draft: !!draft, markdown: res.markdown || "" };
        render();
      }

      function openNewModal() {
        const kindSel = h("select", {},
          h("option", { value: "character" }, "角色卡片"),
          h("option", { value: "location" }, "地點卡片"),
        );
        const idIn = h("input", { type: "text", placeholder: "英文 ID（例如：yukikaze、rooftop）" });
        const nameIn = h("input", { type: "text", placeholder: "顯示名稱（例如：雪風、學校屋頂）" });
        const lookIn = h("textarea", { rows: 3, placeholder: "英文固定外觀描述（look_en，生圖時逐字使用）" });
        FE.modal({
          title: "新增視覺聖經卡片",
          body: h("div", {},
            CS.field("類型", kindSel),
            CS.field("英文 ID", idIn),
            CS.field("名稱", nameIn),
            CS.field("英文外觀描述（look_en）", lookIn),
          ),
          foot: (close) => [
            h("button", { class: "btn", type: "button", onclick: () => close() }, "取消"),
            h("button", {
              class: "btn btn-primary",
              type: "button",
              onclick: async () => {
                await FE.api("/api/create/" + encodeURIComponent(pid) + "/bible/new", {
                  method: "POST",
                  body: { kind: kindSel.value, id: idIn.value.trim(), name: nameIn.value.trim(), look_en: lookIn.value.trim() },
                });
                close();
                CS.toast("已建立卡片");
                render();
              },
            }, "建立"),
          ],
        });
      }

      const head = h(
        "div",
        { class: "cs-head" },
        h("div", {}, h("h1", {}, "視覺聖經 — " + p.title), h("p", { class: "cs-sub" }, "角色與地點的固定英文外觀（bible/characters/、bible/locations/），確保跨頁跨格長得一樣。")),
        h("div", { class: "cs-row" },
          h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: openNewModal }, "＋ 新增角色／地點卡"),
        ),
      );

      function cardList(title, items, kind, isDraft) {
        return h("div", { class: "cs-card" },
          h("div", { class: "cs-card-title" }, title, CS.badge(items.length + " 張")),
          items.length
            ? h("div", {},
                ...items.map((c) =>
                  h("div", { class: "cs-model-row" },
                    h("div", {},
                      h("strong", {}, c.name),
                      " ",
                      CS.badge(c.id),
                      c.look_en ? h("div", { class: "cs-sub" }, c.look_en.slice(0, 100)) : null,
                    ),
                    h("div", { class: "cs-row" },
                      h("button", { class: "btn btn-sm", type: "button", onclick: () => openCard(kind, c.id, isDraft) }, "編輯"),
                      isDraft
                        ? h("button", {
                            class: "btn btn-sm btn-primary",
                            type: "button",
                            onclick: async () => {
                              await FE.api("/api/create/" + encodeURIComponent(pid) + "/bible/accept", {
                                method: "POST",
                                body: { id: c.id, kind },
                              });
                              CS.toast("已確認入庫：" + c.name);
                              render();
                            },
                          }, "確認入庫")
                        : null,
                    ),
                  ),
                ),
              )
            : h("p", { class: "cs-sub" }, "尚無卡片"),
        );
      }

      let editorNode = null;
      if (editing) {
        const mdArea = h("textarea", {
          rows: 14,
          class: "cs-mono",
          style: "width:100%",
          oninput: (e) => { editing.markdown = e.target.value; },
        }, editing.markdown);
        editorNode = h("div", { class: "cs-card", style: "margin-bottom:16px" },
          h("div", { class: "cs-card-title" },
            "編輯卡片：" + editing.kind + " / " + editing.id + (editing.draft ? "（草稿）" : ""),
            h("div", { class: "cs-row" },
              h("button", { class: "btn btn-sm", type: "button", onclick: () => { editing = null; render(); } }, "關閉"),
              h("button", {
                class: "btn btn-sm btn-primary",
                type: "button",
                onclick: async () => {
                  await FE.api("/api/create/" + encodeURIComponent(pid) + "/bible/" + editing.kind + "/" + encodeURIComponent(editing.id), {
                    method: "PUT",
                    body: { markdown: editing.markdown, draft: editing.draft },
                  });
                  CS.toast("卡片已儲存（已自動備份舊檔）");
                  render();
                },
              }, "儲存卡片"),
            ),
          ),
          mdArea,
        );
      }

      ctx.view(h("div", { class: "cs-page" },
        head,
        editorNode,
        h("div", { class: "cs-grid" },
          cardList("正式角色卡", bRes.characters || [], "character", false),
          cardList("正式地點卡", bRes.locations || [], "location", false),
        ),
        ((bRes.draft_characters || []).length || (bRes.draft_locations || []).length)
          ? h("div", { class: "cs-grid", style: "margin-top:14px" },
              cardList("待確認角色草稿", bRes.draft_characters || [], "character", true),
              cardList("待確認地點草稿", bRes.draft_locations || [], "location", true),
            )
          : null,
      ));
    }

    await render();
  };

  /* ── 3. 分鏡版型總覽（#/create/:id/layouts） ── */
  PAGES["create/:id/layouts"] = async (ctx) => {
    const pid = ctx.params.id;
    const [pRes, lRes] = await Promise.all([
      FE.api("/api/projects/" + encodeURIComponent(pid)),
      FE.api("/api/create/" + encodeURIComponent(pid) + "/layouts"),
    ]);
    if (ctx.active && !ctx.active()) return;
    const p = pRes.project;
    CS.setProject(p.id, p.title);
    ctx.crumbs([
      { label: "作品櫃", href: "#/" },
      { label: p.title, href: "#/project/" + encodeURIComponent(pid) },
      { label: "分鏡版型" },
    ]);

    const templates = lRes.templates || {};
    const names = Object.keys(templates);

    function drawMiniTemplate(tpl) {
      const panels = tpl.panels || [];
      const w = 140, ht = 198;
      const rects = [];
      panels.forEach((box, idx) => {
        const [x0, y0, x1, y1] = box;
        const rx = x0 * w, ry = y0 * ht, rw = (x1 - x0) * w, rh = (y1 - y0) * ht;
        rects.push(svg("rect", {
          x: rx.toFixed(1), y: ry.toFixed(1), width: Math.max(2, rw).toFixed(1), height: Math.max(2, rh).toFixed(1),
          fill: "var(--bg-sunken, #f3efe6)", stroke: "var(--fg, #333)", "stroke-width": "1.5",
        }));
        rects.push(svg("text", {
          x: (rx + rw / 2).toFixed(1), y: (ry + rh / 2 + 4).toFixed(1),
          "text-anchor": "middle", "font-size": "12", fill: "var(--accent, #8a3b2e)", "font-weight": "700",
        }, String(idx + 1)));
      });
      return svg("svg", { width: String(w), height: String(ht), viewBox: "0 0 " + w + " " + ht, style: "display:block;margin:0 auto;border:1px solid var(--line,#ccc);background:#fff" }, ...rects);
    }

    const head = h("div", { class: "cs-head" },
      h("div", {}, h("h1", {}, "分鏡版型 — " + p.title), h("p", { class: "cs-sub" }, "共 " + names.length + " 組可用版面模板（數字為右翻閱讀順序 slot）。")),
    );

    const grid = h("div", { class: "cs-thumbs" },
      ...names.map((k) => {
        const tpl = templates[k];
        return h("div", { class: "cs-card", style: "padding:10px;align-items:center" },
          drawMiniTemplate(tpl),
          h("div", { style: "font-weight:600;margin-top:4px" }, k + "（" + (tpl.panels || []).length + " 格）"),
          h("div", { class: "cs-sub" }, tpl.name || ""),
        );
      }),
    );

    ctx.view(h("div", { class: "cs-page" }, head, grid));
  };

  /* ── 4. 單章工作台（對標原 text2comics：進度條 ＋ 橫向 6 大階段 ＋ 次級子分頁 ＋ 上下兩段分頁式出圖） ── */
  async function renderChapterWorkspace(ctx, initialMain, initialSub) {
    const pid = ctx.params.id;
    const ch = Number(ctx.params.ch || 1);
    let mainTab = initialMain || "chapter"; // chapter | storyboard | panels | letter | pages
    let chapterSub = initialSub || "source"; // source | scenes | plan | script
    let selectedPage = 1; // 0 表示全部
    let panelFilter = "all"; // all | unpicked | picked

    const MAIN_TABS = [
      ["project", "專案"],
      ["chapter", "章節"],
      ["storyboard", "分鏡"],
      ["panels", "出圖"],
      ["letter", "嵌字"],
      ["pages", "頁面與輸出"],
    ];

    const CHAPTER_SUBS = [
      ["source", "原著"],
      ["scenes", "切對話"],
      ["plan", "規劃"],
      ["script", "劇本"],
    ];

    async function render() {
      const [pRes, ovRes, dRes] = await Promise.all([
        FE.api("/api/projects/" + encodeURIComponent(pid)),
        FE.api("/api/create/" + encodeURIComponent(pid) + "/overview"),
        FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/detail"),
      ]);
      if (ctx.active && !ctx.active()) return;
      const p = pRes.project;
      const chapters = ovRes.chapters || [];
      CS.setProject(p.id, p.title, p.kind);
      ctx.crumbs([
        { label: "作品櫃", href: "#/" },
        { label: p.title, href: "#/project/" + encodeURIComponent(pid) },
        { label: "章節與劇本", href: "#/create/" + encodeURIComponent(pid) },
        { label: "第 " + ch + " 章" },
      ]);

      const renders = dRes.renders || [];
      const picks = dRes.picks || {};
      const composed = dRes.composed || [];
      const sbPages = (dRes.storyboard && dRes.storyboard.pages) || [];

      const byPanel = {};
      renders.forEach((r) => { (byPanel[r.panel_id] = byPanel[r.panel_id] || []).push(r); });
      const allPanels = [];
      sbPages.forEach((pg) => {
        (pg.panels || []).forEach((pl) => {
          const plId = pl.id || ("p" + String(pg.page || 1).padStart(3, "0") + "_k" + pl.slot);
          allPanels.push({
            id: plId,
            page: Number(pg.page || 1),
            slot: pl.slot,
            scene: pl.scene || "",
            bubbles: pl.bubbles || [],
            hasPromptEdit: !!(pl.prompt && Object.keys(pl.prompt).length),
          });
        });
      });

      const renderedPanelsCount = allPanels.filter((pl) => (byPanel[pl.id] || []).length > 0).length;
      const pickedPanelsCount = allPanels.filter((pl) => !!(picks[pl.id] && picks[pl.id].image)).length;
      if (selectedPage > 0 && sbPages.length && !sbPages.some((pg) => Number(pg.page) === selectedPage)) {
        selectedPage = Number(sbPages[0].page || 1);
      }

      const chSel = h("select", {
        onchange: (e) => { location.hash = "#/create/" + encodeURIComponent(pid) + "/chapter/" + e.target.value; },
      }, ...(chapters.length ? chapters : [{ chapter: ch }]).map((c) =>
        h("option", { value: c.chapter, selected: c.chapter === ch }, "第 " + c.chapter + " 章"),
      ));

      function runAdapt(stage, extraBody) {
        return async () => {
          const res = await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/adapt", {
            method: "POST",
            body: Object.assign({ stage, force: true }, extraBody || {}),
          });
          CS.toast("已啟動 AI 任務：" + stage);
          CS.trackJob(res.job, () => render());
        };
      }

      // 頂部標題 ＋ 進度膠囊條（對標圖 3）
      const head = h("div", { class: "cs-head", style: "margin-bottom:10px" },
        h("div", {},
          h("h1", {}, "第 " + ch + " 章 — " + p.title),
          h("div", { class: "cs-badges", style: "margin-top:8px" },
            CS.badge((dRes.source ? "✓ " : "") + "原著", dRes.source ? "ok" : ""),
            CS.badge((dRes.plan ? "✓ " : "") + "規劃", dRes.plan ? "ok" : ""),
            CS.badge((dRes.script ? "✓ " : "") + "劇本", dRes.script ? "ok" : ""),
            CS.badge((dRes.storyboard ? "✓ " : "") + "分鏡", dRes.storyboard ? "ok" : ""),
            CS.badge("出圖 " + renderedPanelsCount + " / " + allPanels.length, renderedPanelsCount && renderedPanelsCount === allPanels.length ? "ok" : ""),
            CS.badge("選圖 " + pickedPanelsCount + " / " + allPanels.length, pickedPanelsCount && pickedPanelsCount === allPanels.length ? "ok" : ""),
            CS.badge("頁面 " + composed.length, composed.length ? "ok" : ""),
          ),
        ),
        h("div", { class: "cs-row" },
          h("span", { class: "cs-sub" }, "章節："),
          chSel,
          h("a", { class: "btn btn-sm", href: "#/create/" + encodeURIComponent(pid) }, "← 章節總表"),
        ),
      );

      // 主橫向分頁列（對標圖 3 / 圖 4：專案 | 章節 | 分鏡 | 出圖 | 嵌字 | 頁面與輸出）
      const mainTabsBar = h("div", { class: "cs-tabs" },
        ...MAIN_TABS.map(([id, label]) =>
          h("button", {
            class: "cs-tab" + (mainTab === id ? " active" : ""),
            type: "button",
            onclick: () => {
              if (id === "project") { location.hash = "#/project/" + encodeURIComponent(pid); return; }
              mainTab = id;
              render();
            },
          }, label),
        ),
      );

      // 次級子分頁（章節底下的 原著 / 切對話 / 規劃 / 劇本）
      const subTabsBar = mainTab === "chapter"
        ? h("div", { class: "cs-subtabs" },
            ...CHAPTER_SUBS.map(([id, label]) =>
              h("button", {
                class: "cs-subtab" + (chapterSub === id ? " active" : ""),
                type: "button",
                onclick: () => { chapterSub = id; render(); },
              }, label),
            ),
          )
        : null;

      let pane;
      if (mainTab === "chapter" && chapterSub === "source") {
        let srcText = dRes.source || "";
        pane = h("div", { class: "cs-card" },
          h("div", { class: "cs-card-title" }, "原著小說（source/novel/ch" + String(ch).padStart(3, "0") + ".txt｜" + srcText.length + " 字）",
            h("button", {
              class: "btn btn-sm btn-primary",
              type: "button",
              onclick: async () => {
                await FE.api("/api/projects/" + encodeURIComponent(pid) + "/source/novel", {
                  method: "POST",
                  body: { chapter: ch, text: srcText },
                });
                CS.toast("原著已儲存");
                render();
              },
            }, "儲存原著"),
          ),
          h("textarea", { rows: 18, style: "width:100%", oninput: (e) => { srcText = e.target.value; } }, srcText),
        );
      } else if (mainTab === "chapter" && chapterSub === "scenes") {
        pane = h("div", { class: "cs-card" },
          h("div", { class: "cs-card-title" }, "切對話（scenes）",
            h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: runAdapt("annotate") }, "AI 產生切對話"),
          ),
          dRes.scenes
            ? h("pre", { class: "cs-mono", style: "max-height:60vh;overflow:auto;white-space:pre-wrap" }, JSON.stringify(dRes.scenes, null, 2))
            : h("p", { class: "cs-sub" }, "尚未產生切對話。按右上角「AI 產生切對話」把原著切成場與逐字對話。"),
        );
      } else if (mainTab === "chapter" && chapterSub === "plan") {
        let planStr = dRes.plan ? JSON.stringify(dRes.plan, null, 2) : "";
        const wantIn = h("input", { type: "number", min: 1, max: 60, placeholder: "自動頁數", style: "width:100px" });
        pane = h("div", { class: "cs-card" },
          h("div", { class: "cs-card-title" }, "改編規劃（plan）",
            h("div", { class: "cs-row" },
              wantIn,
              h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: () => runAdapt("plan", wantIn.value ? { want_pages: Number(wantIn.value) } : {})() }, "AI 產生規劃"),
              h("button", {
                class: "btn btn-sm",
                type: "button",
                disabled: !planStr,
                onclick: async () => {
                  await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/plan", {
                    method: "PUT",
                    body: JSON.parse(planStr),
                  });
                  CS.toast("規劃已儲存");
                },
              }, "儲存 JSON"),
            ),
          ),
          h("textarea", { rows: 18, class: "cs-mono", style: "width:100%", placeholder: "尚未產生規劃…", oninput: (e) => { planStr = e.target.value; } }, planStr),
        );
      } else if (mainTab === "chapter" && chapterSub === "script") {
        let scrText = dRes.script || "";
        pane = h("div", { class: "cs-card" },
          h("div", { class: "cs-card-title" }, "漫畫劇本（script Markdown）",
            h("div", { class: "cs-row" },
              h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: runAdapt("script") }, "AI 產生劇本"),
              h("button", {
                class: "btn btn-sm",
                type: "button",
                onclick: async () => {
                  await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/script", {
                    method: "PUT",
                    body: { text: scrText },
                  });
                  CS.toast("劇本已儲存");
                },
              }, "儲存劇本"),
            ),
          ),
          h("textarea", { rows: 18, style: "width:100%", placeholder: "尚未產生劇本…", oninput: (e) => { scrText = e.target.value; } }, scrText),
        );
      } else if (mainTab === "storyboard") {
        let sbStr = dRes.storyboard ? JSON.stringify(dRes.storyboard, null, 2) : "";
        pane = h("div", { class: "cs-card" },
          h("div", { class: "cs-card-title" }, "分鏡 JSON（storyboard）",
            h("div", { class: "cs-row" },
              h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: runAdapt("storyboard") }, "AI 產生分鏡"),
              h("button", {
                class: "btn btn-sm",
                type: "button",
                disabled: !sbStr,
                onclick: async () => {
                  await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/storyboard", {
                    method: "PUT",
                    body: JSON.parse(sbStr),
                  });
                  const r = await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/compile", { method: "POST" });
                  CS.toast("分鏡已儲存並編譯完成（" + (r.panels || 0) + " 格）");
                },
              }, "儲存並編譯檢查"),
              h("button", { class: "btn btn-sm", type: "button", onclick: () => { mainTab = "panels"; render(); } }, "下一步：出圖 →"),
            ),
          ),
          h("textarea", { rows: 18, class: "cs-mono", style: "width:100%", placeholder: "尚未產生分鏡…", oninput: (e) => { sbStr = e.target.value; } }, sbStr),
        );
      } else if (mainTab === "panels") {
        /* ── 出圖：上下兩部分設計（對標圖 1 + 圖 2） ── */
        const comfyInfo = dRes.comfy || { default_profile: "moss", profiles: {} };
        const profNames = Object.keys(comfyInfo.profiles || {});
        let selProf = comfyInfo.default_profile || profNames[0] || "moss";
        const presetsOf = (name) => (comfyInfo.profiles[name] && comfyInfo.profiles[name].presets) || ["final", "draft"];
        let selPreset = (comfyInfo.profiles[selProf] && comfyInfo.profiles[selProf].default_preset) || presetsOf(selProf)[0] || "final";

        const presetSel = h("select", { onchange: (e) => { selPreset = e.target.value; } },
          ...presetsOf(selProf).map((k) => h("option", { value: k, selected: k === selPreset }, k)),
        );
        const profSel = h("select", {
          onchange: (e) => {
            selProf = e.target.value;
            const list = presetsOf(selProf);
            selPreset = (comfyInfo.profiles[selProf] && comfyInfo.profiles[selProf].default_preset) || list[0] || "final";
            presetSel.replaceChildren(...list.map((k) => h("option", { value: k, selected: k === selPreset }, k)));
          },
        }, ...(profNames.length ? profNames : ["moss", "anima"]).map((k) => h("option", { value: k, selected: k === selProf }, k)));

        const candCountIn = h("input", { type: "number", min: 1, max: 12, value: 3, placeholder: "專案設定", style: "width:96px" });

        async function runRender(opts) {
          const payload = Object.assign({ profile: selProf, preset: selPreset }, opts || {});
          const res = await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/render", {
            method: "POST",
            body: payload,
          });
          CS.toast(payload.panel_id
            ? (payload.more ? "補畫 " + payload.panel_id + " +" + payload.more + " 張" : "開始出圖：" + payload.panel_id)
            : (payload.page ? "已啟動第 " + payload.page + " 頁出圖" : "已啟動整章 ComfyUI 出圖"));
          CS.trackJob(res.job, () => render());
        }

        const autoPickBtn = h("button", {
          class: "btn btn-sm",
          type: "button",
          onclick: async () => {
            let count = 0;
            for (const pl of allPanels) {
              const cands = byPanel[pl.id] || [];
              if (!picks[pl.id] && cands.length) {
                await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/pick", {
                  method: "POST",
                  body: { panel_id: pl.id, image: cands[0].file },
                });
                count++;
              }
            }
            CS.toast(count ? "已為 " + count + " 格自動選取第一張候選" : "所有有圖的格都已選完");
            if (count) render();
          },
        }, "未選圖先選第一張");

        // 上半部：整章出圖控制卡（對標圖 1）
        const topControlCard = h("div", { class: "cs-card", style: "margin-bottom:14px" },
          h("div", { class: "cs-card-title" },
            "第 " + ch + " 章 · 出圖",
            h("span", { class: "cs-sub" }, "已出圖 " + renderedPanelsCount + " / " + allPanels.length + " 格 · 已選圖 " + pickedPanelsCount + " / " + allPanels.length + " 格"),
          ),
          h("div", { class: "cs-grid-3" },
            CS.field("出圖 profile（哪一組模型）", profSel),
            CS.field("出圖預設（步數 / cfg）", presetSel),
            CS.field("候選張數（每格畫到 N 張）", candCountIn),
          ),
          h("div", { class: "cs-row", style: "justify-content:space-between" },
            h("div", { class: "cs-row" },
              h("button", {
                class: "btn btn-primary",
                type: "button",
                disabled: !allPanels.length,
                onclick: () => runRender({ candidates: Number(candCountIn.value || 3) }),
              }, "整章出圖（每格畫到候選張數）"),
              autoPickBtn,
            ),
            h("button", { class: "btn", type: "button", onclick: () => { mainTab = "pages"; render(); } }, "下一步：頁面與輸出 →"),
          ),
          h("p", { class: "cs-sub", style: "margin:0" }, "「畫到 N 張」：畫齊前 N 張，已有的跳過；「再加 N 張」：一定再多畫 N 張新 seed。點縮圖即選為定案圖。"),
        );

        // 下半部：一次一頁的分頁檢視卡（對標圖 2）
        const pagePills = sbPages.map((pg) => {
          const pno = Number(pg.page || 1);
          const pPanels = allPanels.filter((pl) => pl.page === pno);
          const pPicked = pPanels.filter((pl) => !!(picks[pl.id] && picks[pl.id].image)).length;
          const okMark = pPanels.length && pPicked === pPanels.length ? " ✓" : "";
          return h("button", {
            class: "cs-page-pill" + (selectedPage === pno ? " active" : ""),
            type: "button",
            onclick: () => { selectedPage = pno; render(); },
          }, "第 " + pno + " 頁 " + pPicked + "/" + pPanels.length + okMark);
        });
        pagePills.push(
          h("button", {
            class: "cs-page-pill" + (selectedPage === 0 ? " active" : ""),
            type: "button",
            onclick: () => { selectedPage = 0; render(); },
          }, "全部（" + allPanels.length + " 格）"),
        );

        const pageMoreIn = h("input", { type: "number", min: 1, max: 6, value: 1, style: "width:52px" });

        let visiblePanels = selectedPage === 0 ? allPanels : allPanels.filter((pl) => pl.page === selectedPage);
        if (panelFilter === "unpicked") visiblePanels = visiblePanels.filter((pl) => !(picks[pl.id] && picks[pl.id].image));
        else if (panelFilter === "picked") visiblePanels = visiblePanels.filter((pl) => !!(picks[pl.id] && picks[pl.id].image));

        async function openPromptEditor(panelId, hostEl) {
          if (hostEl.dataset.open === "1") { hostEl.replaceChildren(); hostEl.dataset.open = "0"; return; }
          hostEl.replaceChildren(h("p", { class: "cs-sub" }, "讀取提示詞中…"));
          hostEl.dataset.open = "1";
          const pr = await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/panel-prompt?panel=" + encodeURIComponent(panelId) + "&profile=" + encodeURIComponent(selProf));
          const edit = Object.assign({ add: "", negative_add: "", replace: "", negative_replace: "" }, pr.edit || {});
          const addIn = h("textarea", { rows: 2, placeholder: "追加正向詞", oninput: (e) => { edit.add = e.target.value; } }, edit.add || "");
          const negAddIn = h("textarea", { rows: 2, placeholder: "追加負向詞", oninput: (e) => { edit.negative_add = e.target.value; } }, edit.negative_add || "");
          const repIn = h("textarea", { rows: 2, placeholder: "完全取代正向（留空用自動編譯）", oninput: (e) => { edit.replace = e.target.value; } }, edit.replace || "");

          hostEl.replaceChildren(
            h("div", { class: "cs-prov-body" },
              h("details", { style: "margin-bottom:6px" },
                h("summary", { style: "cursor:pointer;font-size:0.82rem;color:var(--fg-muted,#666)" }, "檢視實際提示詞"),
                h("pre", { class: "cs-mono", style: "max-height:140px;overflow:auto;white-space:pre-wrap" }, pr.compiled_prompt || "（空）"),
              ),
              CS.field("正向追加（add）", addIn),
              CS.field("負向追加（negative_add）", negAddIn),
              CS.field("完全取代（replace）", repIn),
              h("div", { class: "cs-row" },
                h("button", {
                  class: "btn btn-sm btn-primary",
                  type: "button",
                  onclick: async () => {
                    await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/panel-prompt", {
                      method: "POST",
                      body: { panel: panelId, profile: selProf, edit },
                    });
                    CS.toast("已儲存 " + panelId + " 提示詞");
                    hostEl.dataset.open = "0";
                    openPromptEditor(panelId, hostEl);
                  },
                }, "儲存"),
                h("button", {
                  class: "btn btn-sm btn-ghost",
                  type: "button",
                  onclick: async () => {
                    await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/panel-prompt", {
                      method: "POST",
                      body: { panel: panelId, profile: selProf, edit: {} },
                    });
                    CS.toast("已還原自動編譯");
                    hostEl.dataset.open = "0";
                    openPromptEditor(panelId, hostEl);
                  },
                }, "還原"),
              ),
            ),
          );
        }

        const panelGrid = visiblePanels.length
          ? h("div", { class: "cs-grid-3" },
              ...visiblePanels.map((pl) => {
                const cands = byPanel[pl.id] || [];
                const pickedImg = picks[pl.id] && picks[pl.id].image;
                const moreIn = h("input", { type: "number", min: 1, max: 6, value: 1, style: "width:48px" });
                const promptHost = h("div", {});
                const bubbleLines = (pl.bubbles || []).map((b) => b.text).filter(Boolean).join(" / ");

                return h("div", { class: "cs-card", style: "padding:12px" },
                  h("div", { class: "cs-row", style: "justify-content:space-between" },
                    h("div", { class: "cs-row" },
                      h("strong", {}, "第 " + pl.page + " 頁第 " + pl.slot + " 格"),
                      CS.badge(pl.id),
                    ),
                    pickedImg ? CS.badge("已選", "ok") : CS.badge("未選", "warn"),
                  ),
                  pl.scene ? h("div", { class: "cs-sub", style: "font-size:0.82rem;line-height:1.35" }, pl.scene) : null,
                  bubbleLines ? h("div", { class: "cs-sub", style: "font-size:0.82rem;color:var(--fg,#333)" }, "「" + bubbleLines + "」") : null,
                  cands.length
                    ? h("div", { class: "cs-panel-thumbs" },
                        ...cands.map((c) => {
                          const isPicked = pickedImg === c.file;
                          return h("div", { style: "position:relative;border-radius:6px;" + (isPicked ? "outline:3px solid var(--ok,#059669)" : "border:1px solid var(--line,#ddd)") },
                            h("img", {
                              src: c.url,
                              alt: c.file,
                              loading: "lazy",
                              style: "cursor:pointer",
                              onclick: async () => {
                                await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/pick", {
                                  method: "POST",
                                  body: { panel_id: pl.id, image: c.file },
                                });
                                CS.toast("已選為 " + pl.id + " 定案圖");
                                render();
                              },
                            }),
                            h("div", { class: "cs-row", style: "justify-content:space-between;padding:3px 5px" },
                              h("span", { class: "cs-mono", style: "font-size:0.7rem;overflow:hidden;text-overflow:ellipsis" }, (isPicked ? "✓ " : "") + c.file.replace(pl.id + "_", "")),
                              h("button", {
                                class: "btn btn-sm btn-ghost",
                                type: "button",
                                style: "padding:0 4px;font-size:0.7rem",
                                onclick: async () => {
                                  if (!confirm("刪除候選圖 " + c.file + "？")) return;
                                  await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/renders/" + encodeURIComponent(c.file), { method: "DELETE" });
                                  render();
                                },
                              }, "✕"),
                            ),
                          );
                        }),
                      )
                    : h("p", { class: "cs-sub" }, "尚未出圖"),
                  h("div", { class: "cs-row", style: "margin-top:auto;padding-top:6px" },
                    h("button", { class: "btn btn-sm", type: "button", onclick: () => openPromptEditor(pl.id, promptHost) }, pl.hasPromptEdit ? "提示詞 ✓" : "提示詞"),
                    moreIn,
                    h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: () => runRender({ panel_id: pl.id, more: Number(moreIn.value || 1) }) }, "＋再加"),
                  ),
                  promptHost,
                );
              }),
            )
          : h("p", { class: "cs-sub" }, "目前篩選條件下沒有分鏡格。");

        const bottomPagerCard = h("div", { class: "cs-card" },
          h("div", { class: "cs-row" }, ...pagePills),
          h("div", { class: "cs-row", style: "justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--line,#e5e7eb)" },
            h("div", { class: "cs-row" },
              ...[["all", "全部"], ["unpicked", "只看未選"], ["picked", "只看已選"]].map(([k, l]) =>
                h("button", {
                  class: "cs-page-pill" + (panelFilter === k ? " active" : ""),
                  type: "button",
                  onclick: () => { panelFilter = k; render(); },
                }, l),
              ),
            ),
            selectedPage > 0
              ? h("div", { class: "cs-row" },
                  h("button", {
                    class: "btn btn-sm",
                    type: "button",
                    onclick: () => runRender({ page: selectedPage, candidates: Number(candCountIn.value || 3) }),
                  }, "第 " + selectedPage + " 頁畫到 " + (candCountIn.value || 3) + " 張"),
                  h("button", {
                    class: "btn btn-sm btn-primary",
                    type: "button",
                    onclick: () => runRender({ page: selectedPage, more: Number(pageMoreIn.value || 1) }),
                  }, "第 " + selectedPage + " 頁每格再加"),
                  pageMoreIn,
                  h("span", { class: "cs-sub" }, "張"),
                )
              : null,
          ),
          panelGrid,
        );

        pane = h("div", {}, topControlCard, bottomPagerCard);
      } else if (mainTab === "letter") {
        pane = h("div", { class: "cs-card" },
          h("div", { class: "cs-card-title" }, "嵌字設定與預覽（第 " + ch + " 章）",
            h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: () => { mainTab = "pages"; render(); } }, "前往頁面與輸出組版 →"),
          ),
          h("p", { class: "cs-sub" }, "組版時會依設定頁「嵌字與 QA」的字型、字級與臉框避讓自動將分鏡裡的台詞疊上。若要修改台詞內容，請切回「分鏡」修改 bubbles[].text 後再重新輸出頁面。"),
        );
      } else {
        pane = h("div", { class: "cs-card" },
          h("div", { class: "cs-card-title" }, "頁面組版與輸出（" + composed.length + " 頁成品）",
            h("div", { class: "cs-row" },
              h("button", {
                class: "btn btn-sm btn-primary",
                type: "button",
                onclick: async () => {
                  const res = await FE.api("/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/compose", { method: "POST" });
                  CS.toast("已啟動組版與嵌字");
                  CS.trackJob(res.job, () => render());
                },
              }, "輸出組版頁面"),
              h("a", { class: "btn btn-sm", href: "/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/export/cbz", target: "_blank" }, "下載 CBZ"),
              h("a", { class: "btn btn-sm", href: "/api/create/" + encodeURIComponent(pid) + "/chapters/" + ch + "/export/pdf", target: "_blank" }, "下載 PDF"),
            ),
          ),
          composed.length
            ? h("div", { class: "cs-thumbs" },
                ...composed.map((c) =>
                  h("div", { class: "cs-thumb" },
                    h("img", { src: c.url, alt: c.file, loading: "lazy" }),
                    h("div", { class: "cs-thumb-cap cs-mono" }, c.file),
                  ),
                ),
              )
            : h("p", { class: "cs-sub" }, "尚未輸出組版成品頁。請先完成選圖再按「輸出組版頁面」。"),
        );
      }

      ctx.view(h("div", { class: "cs-page" }, head, mainTabsBar, subTabsBar, pane));
    }

    await render();
  }

  PAGES["create/:id/chapter/:ch"] = (ctx) => renderChapterWorkspace(ctx, "chapter", "source");
  PAGES["create/:id/chapter/:ch/storyboard"] = (ctx) => renderChapterWorkspace(ctx, "storyboard", "source");
  PAGES["create/:id/chapter/:ch/panels"] = (ctx) => renderChapterWorkspace(ctx, "panels", "source");
  PAGES["create/:id/chapter/:ch/pages"] = (ctx) => renderChapterWorkspace(ctx, "pages", "source");
})();
