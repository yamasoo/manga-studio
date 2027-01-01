// 章節頁的「分鏡」分頁：一頁一張表、一格一列；點一列打開這一格的編輯區（欄位＋框編輯器＋送給 MOSS 的提示詞）。
// 座標一律是比例 [x0, y0, x1, y1]（相對於這一格生成的圖），見 docs/02_資料格式.md 第 5 節。
// 存檔先過 compile_chapter（不過就擋），其他檢查列成提醒（docs/05_介面設計.md 原則 5）。
(function () {
  "use strict";
  const { h, svg } = FE;
  const r3 = (v) => Math.round(v * 1000) / 1000;
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const copy = (v) => JSON.parse(JSON.stringify(v));
  const pid = (page, panel) => panel.id || `p${String(page.page).padStart(3, "0")}_k${panel.slot}`;
  const MIN = 0.03;

  T2C.tabs.storyboard = async (ctx, body, { n, status }) => {
    let data;
    try {
      data = await T2C.get("/api/chapter/storyboard", { chapter: n }, ctx);
    } catch (error) {
      if (error.name === "AbortError") throw error;
      // 版型檔（project.yaml 的 layout.file）壞掉時後端回 400，訊息裡有檔名與第幾格；照原樣顯示。
      body.replaceChildren(h("div", { class: "stack" },
        h("div", { class: "alert alert-err" }, `讀不到分鏡：${error.message}`),
        h("p", { class: "muted" }, "分鏡檔或版型檔（project.yaml 的 layout.file）壞掉時會這樣；修好檔案再重新載入。"),
        h("div", { class: "row" }, h("button", { class: "btn btn-primary", type: "button", onclick: () => FE.route() }, "重新載入"))));
      return;
    }
    const vocab = data.vocab;
    const layout = vocab.layout || { file: "", mode: "", templates: [] };
    const fileName = (path) => String(path || "").split(/[\\/]/).filter(Boolean).pop() || "";
    const pageSel = h("select", {}, h("option", { value: "" }, "整章"),
      ((data.storyboard && data.storyboard.pages) || []).map((p) => h("option", { value: p.page }, `只重做第 ${p.page} 頁`)));
    const generate = async () => {
      const page = pageSel.value ? Number(pageSel.value) : null;
      const exists = !!data.storyboard;
      if (exists && !page && !(await FE.confirm("重新產生整章分鏡會覆蓋目前的分鏡（你改過的也會蓋掉）。挑圖紀錄以格子 id 對應，格子不變就還能用。", { ok: "覆蓋並重新產生", danger: true }))) return;
      T2C.run("/api/task/adapt", { chapter: n, stage: "storyboard", page, force: exists && !page });
    };
    const genRow = h("div", { class: "row" }, data.storyboard ? pageSel : null,
      h("button", { class: data.storyboard ? "btn" : "btn btn-primary", type: "button", onclick: generate }, data.storyboard ? "重新產生" : "產生分鏡"));

    if (!data.storyboard) {
      body.replaceChildren(h("div", { class: "stack" },
        data.compile_error ? h("div", { class: "alert alert-err" }, data.compile_error) : null,
        status && status.script_pages !== null ? h("p", {}, "LLM 依劇本逐頁寫分鏡 JSON（每格的畫面、角色位置、對話框），通過編譯檢查才會存檔。")
          : h("div", { class: "alert alert-warn" }, "還沒有劇本：先到「劇本」分頁產生。"),
        genRow));
      return;
    }

    /* ── 狀態 ── */
    const st = {
      board: copy(data.storyboard),
      issues: data.issues,
      compileError: data.compile_error,
      sel: null,              // {pi, ki}
      item: null,             // 框編輯器裡選中的 {type: "char"|"obj"|"sfx"|"bubble", index}
      picks: {},              // 格 id → 選圖檔名（框編輯器的底圖）
      pickMeta: {},           // 格 id → { image, focus: [fx, fy], zoom }
      prompt: null,
      promptTimer: null,
    };
    try {
      const pn = await T2C.get("/api/chapter/panels", { chapter: n }, ctx);
      for (const p of pn.panels) {
        const name = (p.pick && p.pick.image) || (p.candidates[0] && p.candidates[0].file);
        if (name) {
          st.picks[p.id] = `${pn.renders}/${name}`;
          st.pickMeta[p.id] = {
            image: name,
            focus: (p.pick && Array.isArray(p.pick.focus) && p.pick.focus.length === 2) ? [Number(p.pick.focus[0]), Number(p.pick.focus[1])] : [0.5, 0.5],
            zoom: (p.pick && Number(p.pick.zoom)) ? Number(p.pick.zoom) : 1.0,
            fit_bg: (p.pick && p.pick.fit_bg) ? String(p.pick.fit_bg) : "white",
          };
        }
      }
    } catch (error) { if (error.name === "AbortError") throw error; }

    const charName = (id) => (vocab.characters.find((c) => c.id === id) || { name: id }).name;
    const locName = (id) => (vocab.locations.find((c) => c.id === id) || { name: id }).name;
    const hasCard = (id) => vocab.characters.some((x) => x.id === id);

    /* ── 角色解析的三個一鍵動作（微5／D9、D10）：都只動這一章，成功後重載分頁 ── */
    const characterFix = async (path, body, ok) => {
      try {
        const res = await T2C.post(path, Object.assign({ chapter: n }, body), ctx);
        FE.toast(ok(res), "ok");
        FE.route();
      } catch (error) { FE.fail(error); }
    };
    const remapCharacter = (from, to, remember) => characterFix("/api/chapter/character/remap",
      { from, to, remember_alias: !!remember },
      (res) => `「${from}」→ ${res.card}（改了 ${res.changed.length} 格${res.aliases.length ? "，已記成別名" : ""}${res.other_chapters.length ? `；第 ${res.other_chapters.join("、")} 章也有同樣的寫法` : ""}）`);
    const markExtra = (from) => characterFix("/api/chapter/character/extra", { from },
      (res) => `「${from}」標成臨時角色：${res.changed.length} 格可以出圖與選圖（通用外觀，不佔聖經的位置）`);
    const dropCharacter = (from) => characterFix("/api/chapter/character/drop", { from },
      (res) => `「${from}」已從這一章移除${res.narration.length ? `，${res.narration.length} 個對話框改成旁白` : ""}`);
    const changed = (opts = {}) => {
      FE.dirty.set(true);
      statusEl.textContent = "尚未存檔";
      if (opts.table !== false) drawTables();
      if (opts.editor) drawEditor();
      else if (opts.canvas) drawCanvas();
      schedulePrompt();
    };

    /* ── 骨架 ── */
    const statusEl = h("span", { class: "muted" });
    const issuesEl = h("div");
    const tablesEl = h("div", { class: "stack" });
    const editorEl = h("div", { class: "stack sb-editor" });
    const availLangs = (() => {
      const s = new Set();
      if (st.board.lang) s.add(st.board.lang);
      for (const pg of st.board.pages || []) {
        for (const panel of pg.panels || []) {
          for (const key of ["bubbles", "sfx"]) {
            for (const item of panel[key] || []) {
              if (item && item.i18n && typeof item.i18n === "object") {
                for (const k of Object.keys(item.i18n)) if (k) s.add(k);
              }
            }
          }
        }
      }
      return Array.from(s).sort();
    })();
    const currentLang = (() => {
      if (st.board.lang && availLangs.includes(st.board.lang)) return st.board.lang;
      const votes = {};
      for (const pg of st.board.pages || []) {
        for (const panel of pg.panels || []) {
          for (const key of ["bubbles", "sfx"]) {
            for (const item of panel[key] || []) {
              if (!item || !item.text || !item.i18n || typeof item.i18n !== "object") continue;
              for (const [k, v] of Object.entries(item.i18n)) {
                if (v === item.text) votes[k] = (votes[k] || 0) + 1;
              }
            }
          }
        }
      }
      const best = Object.entries(votes).sort((a, b) => b[1] - a[1])[0];
      return best ? best[0] : (availLangs[0] || "");
    })();
    const langLabel = (code) => ({ "zh-TW": "繁體中文", ja: "日文", en: "English" }[code] || code);
    const langSwitchEl = availLangs.length > 1
      ? h("select", {
          "aria-label": "分鏡台詞語言",
          title: "在已保留的原文與譯文間即時切換整章台詞（不呼叫 LLM）",
          onchange: async (e) => {
            const target = e.target.value;
            try {
              const res = await T2C.post("/api/chapter/storyboard/switch-lang", { chapter: n, lang: target }, ctx);
              FE.toast(`已切換整章台詞為 ${langLabel(res.lang)}（共 ${res.switched} 句）`, "ok");
              FE.route();
            } catch (err) { FE.fail(err); }
          },
        }, availLangs.map((code) => h("option", { value: code, selected: code === currentLang }, langLabel(code))))
      : null;
    if (langSwitchEl && currentLang) langSwitchEl.value = currentLang;
    const translateBtn = h("button", {
      class: "btn",
      type: "button",
      title: "批次翻譯分鏡台詞並保留原文於 i18n 欄位，可隨時切換語言",
      onclick: () => {
        const targetSel = h("select", {},
          h("option", { value: "zh-TW", selected: true }, "繁體中文（zh-TW）"),
          h("option", { value: "ja" }, "日文（ja）"),
          h("option", { value: "en" }, "英文（en）"),
        );
        const sfxChk = h("input", { type: "checkbox" });
        const forceChk = h("input", { type: "checkbox" });
        FE.modal({
          title: "翻譯分鏡台詞（保留原文可切換）",
          body: h("div", { class: "stack t2c-tight" },
            h("p", { class: "muted t2c-small" }, "會先把現有台詞備份到每個對話框的 i18n 欄位，翻譯後可直接用工具列下拉選單在原文與譯文間切換。"),
            h("label", { class: "row t2c-tight" }, h("span", {}, "目標語言"), targetSel),
            h("label", { class: "row t2c-tight t2c-small" }, sfxChk, "同時翻譯狀聲詞（sfx）"),
            h("label", { class: "row t2c-tight t2c-small" }, forceChk, "強制覆蓋已翻譯的句子"),
          ),
          foot: (done) => [
            h("button", { class: "btn", type: "button", onclick: () => done() }, "取消"),
            h("button", {
              class: "btn btn-primary",
              type: "button",
              onclick: async () => {
                done();
                T2C.run("/api/chapter/storyboard/translate", {
                  chapter: n,
                  target_lang: targetSel.value,
                  include_sfx: sfxChk.checked,
                  force: forceChk.checked,
                });
              },
            }, "開始翻譯"),
          ],
        });
      },
    }, "翻譯台詞");

    body.replaceChildren(h("div", { class: "stack" },
      h("div", { class: "row" },
        h("span", { class: "muted grow" }, data.path),
        statusEl,
        langSwitchEl,
        translateBtn,
        h("button", { class: "btn", type: "button", onclick: () => discard() }, "放棄修改"),
        h("button", { class: "btn btn-primary", type: "button", onclick: () => save() }, "存檔"),
        h("a", { class: "btn btn-primary", href: FE.hash("chapter", n, { tab: "panels" }) }, "下一步：出圖 →")),
      layout.file
        ? h("div", { class: "row t2c-tight", title: layout.file },
            T2C.chip(`版型：${fileName(layout.file)}（${layout.mode === "replace" ? "覆寫" : "疊加"}）`, "info"),
            h("span", { class: "muted t2c-small" }, `${layout.file}　專案模板：${(layout.templates || []).join("、") || "（沒有）"}`))
        : null,
      issuesEl,
      h("div", { class: "sb-wrap" }, tablesEl, editorEl),
      h("details", { class: "card card-flat" }, h("summary", {}, "重新產生"), genRow)));
    const sharedPageKey = `chapter.page.${n}`;
    const sbPageKey = `sb.page.${n}`;
    let sbPage = (() => {
      const shared = FE.store.get(sharedPageKey, null);
      if (shared === "all") return "all";
      if (shared !== null && Number.isFinite(Number(shared))) {
        const idx = st.board.pages.findIndex((pg) => pg.page === Number(shared));
        if (idx >= 0) return idx;
      }
      return FE.store.get(sbPageKey, 0);
    })();
    const saveSbPage = (val) => {
      FE.store.set(sbPageKey, val);
      if (val === "all") FE.store.set(sharedPageKey, "all");
      else if (st.board.pages[val]) FE.store.set(sharedPageKey, st.board.pages[val].page);
    };
    drawIssues();
    drawTables();
    drawEditor();

    function drawIssues() {
      // replaceChildren(null) 會留下字串 "null"：先濾掉空值。
      issuesEl.replaceChildren(...[
        st.compileError ? h("div", { class: "alert alert-err" }, `無法編譯：${st.compileError}`) : null,
        T2C.issues(st.issues, { title: "分鏡檢查", open: false }),
      ].filter(Boolean));
    }

    /* ── 表格（支援按頁切換，避免多頁分鏡捲動過長） ── */
    function drawTables() {
      const total = st.board.pages.length;
      if (sbPage !== "all" && (typeof sbPage !== "number" || sbPage < 0 || sbPage >= total)) {
        sbPage = total > 1 ? 0 : "all";
      }
      const showAll = sbPage === "all" || total <= 1;
      const entries = showAll
        ? st.board.pages.map((page, pi) => ({ page, pi }))
        : [{ page: st.board.pages[sbPage], pi: sbPage }];
      // 換頁：「← 上一頁」「下一頁 →」同一列，頁碼選單放在下一行（和 t2vn 的分鏡分頁一樣）。
      const nav = total > 1 ? h("div", { class: "stack t2c-tight sb-pagenav" },
        h("div", { class: "row" },
          h("button", { class: "btn btn-sm", type: "button", disabled: showAll || sbPage <= 0, onclick: () => {
            sbPage -= 1; saveSbPage(sbPage);
            if (st.board.pages[sbPage] && st.board.pages[sbPage].panels.length) select(sbPage, 0); else drawTables();
          } }, "← 上一頁"),
          h("button", { class: "btn btn-sm", type: "button", disabled: showAll || sbPage >= total - 1, onclick: () => {
            sbPage += 1; saveSbPage(sbPage);
            if (st.board.pages[sbPage] && st.board.pages[sbPage].panels.length) select(sbPage, 0); else drawTables();
          } }, "下一頁 →")),
        h("select", { "aria-label": "分鏡頁碼", onchange: (e) => {
          sbPage = e.target.value === "all" ? "all" : Number(e.target.value);
          saveSbPage(sbPage);
          if (sbPage !== "all" && st.board.pages[sbPage] && st.board.pages[sbPage].panels.length) select(sbPage, 0);
          else drawTables();
        } },
          h("option", { value: "all", selected: showAll }, `全部頁（共 ${total} 頁）`),
          ...st.board.pages.map((pg, idx) => h("option", { value: String(idx), selected: !showAll && sbPage === idx },
            `第 ${pg.page} 頁（${pg.template}・${pg.panels.length} 格）`)))) : null;
      tablesEl.replaceChildren(...[nav, ...entries.map(({ page, pi }) => {
        const tpl = vocab.templates[page.template];
        return h("section", { class: "card card-flat stack t2c-tight" },
          h("div", { class: "row" }, h("b", {}, `第 ${page.page} 頁`),
            h("select", { "aria-label": "模板", onchange: (e) => changeTemplate(pi, e.target.value) },
              Object.entries(vocab.templates)
                .filter(([k, t]) => t.panels.length === page.panels.length || k === page.template)
                .map(([k, t]) => {
                  const hasBleed = Array.isArray(t.bleed) && t.bleed.some((b) => Array.isArray(b) && b.length > 0);
                  const hasLayer = Array.isArray(t.layers) && t.layers.some((z) => Number(z) > 0);
                  const flags = [
                    `${t.panels.length} 格`,
                    hasBleed ? "出血" : "",
                    hasLayer ? "疊格" : "",
                    t.source === "project" ? "專案" : "",
                  ].filter(Boolean).join("・");
                  return h("option", { value: k, selected: k === page.template }, `${k}：${t.name}（${flags}）`);
                })),
            h("label", { class: "check t2c-small", title: "日漫回憶篇常用：整頁改黑底白框" },
              h("input", { type: "checkbox", checked: page.bg === "black", onchange: (e) => {
                if (e.target.checked) page.bg = "black"; else delete page.bg;
                changed();
              } }), "回憶黑底"),
            h("span", { class: "grow" }),
            pi === st.board.pages.length - 1 && st.board.pages.length > 1
              ? h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => removeLastPage() }, "刪除這一頁") : null),
          h("div", { class: "sb-pagewrap" }, tpl ? miniPage(page, pi, tpl) : null,
            h("table", { class: "table sb-table" },
              h("thead", {}, h("tr", {}, ["格", "鏡頭", "地點", "畫面", "角色", "台詞"].map((t) => h("th", {}, t)))),
              h("tbody", {}, page.panels.map((panel, ki) => h("tr", {
                class: ["sb-row", st.sel && st.sel.pi === pi && st.sel.ki === ki && "sb-sel"],
                onclick: () => select(pi, ki),
              },
                h("td", { class: "num" }, panel.slot),
                h("td", {}, `${T2C.shot[panel.shot || "medium"] || panel.shot}${panel.angle && panel.angle !== "eye" ? "・" + (T2C.angle[panel.angle] || panel.angle) : ""}`),
                h("td", {}, panel.location ? locName(panel.location) : h("span", { class: "muted" }, "－")),
                h("td", {}, panel.note ? h("div", { class: "sb-note", title: "中文備註（只給人看，不進提示詞）" }, panel.note) : null,
                  h("div", { class: ["sb-scene", panel.note && "muted"] }, panel.scene || h("span", { class: "t2c-err" }, "（缺畫面）"))),
                h("td", {}, (panel.characters || []).map((c) => charName(c.id)).join("、")),
                h("td", { class: "sb-lines" }, (panel.bubbles || []).map((b) => h("div", {}, h("span", { class: "muted" }, `${T2C.kind[b.kind || "speech"]}${b.speaker ? "・" + charName(b.speaker) : ""}${b.offscreen ? "（畫面外）" : ""}：`), String(b.text || "").replace(/\n/g, "／"))))))))));
      }), h("div", { class: "row" }, h("button", { class: "btn btn-sm", type: "button", onclick: addPage }, "＋ 新增一頁"))].filter(Boolean));
    }

    function miniPage(page, pi, tpl) {
      const W = 100, H = 100 * vocab.page.height_mm / vocab.page.width_mm;
      return svg("svg", { class: "sb-mini", viewBox: `0 0 ${W} ${H}`, "aria-label": "格子配置（右翻）" },
        tpl.panels.map((b, i) => {
          const ki = page.panels.findIndex((p) => p.slot === i + 1);
          const sel = st.sel && st.sel.pi === pi && st.sel.ki === ki;
          const shape = tpl.shapes && tpl.shapes[i];          // 斜格：畫多邊形（自訂版型也一樣）
          return svg("g", { class: ["sb-mini-cell", sel && "sb-sel"], onclick: () => ki >= 0 && select(pi, ki) },
            shape ? svg("polygon", { points: shape.map(([x, y]) => `${x * W},${y * H}`).join(" ") })
              : svg("rect", { x: b[0] * W + 1, y: b[1] * H + 1, width: (b[2] - b[0]) * W - 2, height: (b[3] - b[1]) * H - 2 }),
            svg("text", { x: (b[0] + b[2]) / 2 * W, y: (b[1] + b[3]) / 2 * H + 3 }, String(i + 1)));
        }));
    }

    function cutArea() {                                             // 斜格（V3）：這一格被切掉的部分（相對於生成的圖）
      const page = st.board.pages[st.sel.pi];
      const tpl = vocab.templates[page.template];
      const i = current().slot - 1;
      const shape = tpl && tpl.shapes && tpl.shapes[i];
      if (!shape) return null;
      const [x0, y0, x1, y1] = tpl.panels[i];
      return shape.map(([x, y]) => [(x - x0) / (x1 - x0), (y - y0) / (y1 - y0)]);
    }

    async function changeTemplate(pi, key) {
      const page = st.board.pages[pi];
      const count = vocab.templates[key].panels.length;
      if (page.panels.length > count && !(await FE.confirm(`模板「${key}」只有 ${count} 格，第 ${count + 1} 格以後會被刪掉。確定嗎？`, { danger: true, ok: "確定" }))) return drawTables();
      page.template = key;
      page.panels = page.panels.slice(0, count);
      for (let s = page.panels.length + 1; s <= count; s += 1) {
        page.panels.push({ slot: s, id: `p${String(page.page).padStart(3, "0")}_k${s}`, shot: "medium", angle: "eye", scene: "", characters: [], bubbles: [] });
      }
      if (st.sel && st.sel.pi === pi && st.sel.ki >= count) st.sel = null;
      changed({ editor: true });
    }
    function addPage() {
      const no = st.board.pages.length ? Math.max(...st.board.pages.map((p) => p.page)) + 1 : 1;
      st.board.pages.push({ page: no, template: "1", panels: [{ slot: 1, id: `p${String(no).padStart(3, "0")}_k1`, shot: "medium", angle: "eye", scene: "", characters: [], bubbles: [] }] });
      st.sel = { pi: st.board.pages.length - 1, ki: 0 };
      changed({ editor: true });
    }
    async function removeLastPage() {
      if (!(await FE.confirm(`刪除第 ${st.board.pages[st.board.pages.length - 1].page} 頁？（存檔後才生效）`, { danger: true, ok: "刪除" }))) return;
      st.board.pages.pop();
      st.sel = null;
      changed({ editor: true });
    }

    function select(pi, ki) {
      st.sel = { pi, ki };
      st.item = null;
      st.prompt = null;
      drawTables();
      drawEditor();
      schedulePrompt(0);
      if (getComputedStyle(editorEl).position !== "sticky") editorEl.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    function current() { return st.sel ? st.board.pages[st.sel.pi].panels[st.sel.ki] : null; }
    function currentId() { return st.sel ? pid(st.board.pages[st.sel.pi], current()) : ""; }

    /* ── 一格的編輯區 ── */
    var canvasEl = null;     // var：上面先呼叫 drawEditor()，宣告要提升
    var promptEl = null;
    function drawEditor() {
      const panel = current();
      if (!panel) {
        editorEl.replaceChildren(h("div", { class: "empty" }, "點表格的一列，編輯那一格。"));
        return;
      }
      const field = (label, input, hint) => h("label", { class: "field" }, label, input, hint ? h("span", { class: "field-hint" }, hint) : null);
      const select = (value, options, onchange, empty) => h("select", { onchange: (e) => onchange(e.target.value) },
        empty !== undefined ? h("option", { value: "" }, empty) : null,
        options.map(([v, label]) => h("option", { value: v, selected: v === value }, label)));
      const text = (value, oninput, opts = {}) => h(opts.multi ? "textarea" : "input", Object.assign({
        type: opts.multi ? undefined : "text", rows: opts.rows, value: opts.multi ? undefined : value || "",
        oninput: (e) => { oninput(e.target.value); changed(); },
      }, opts.attrs || {}), opts.multi ? value || "" : null);
      const present = (panel.characters || []).map((c) => c.id);

      canvasEl = h("div", { class: "sb-canvas-wrap" });
      promptEl = h("div", { class: "sb-prompt" });
      const lists = h("div", { class: "stack" });
      const LIST_COLORS = { characters: "accent", bubbles: "info", objects: "ok", sfx: "warn" };
      const list = (title, key, row, add) => {
        const items = panel[key] || [];
        return FE.section(title, {
          color: LIST_COLORS[key] || "neutral",
          id: "ms-sb-list-" + key,
          collapsed: (key === "objects" || key === "sfx") && items.length === 0,
          sub: String(items.length),
          badge: h("button", { class: "btn btn-sm", type: "button", onclick: add }, "＋ 新增"),
        },
          items.map((item, i) => h("div", { class: ["sb-item", st.item && st.item.key === key && st.item.index === i && "sb-sel"], onclick: (e) => { if (e.target === e.currentTarget) pickItem(key, i); } },
            row(item, i),
            h("div", { class: "row t2c-tight" },
              i > 0 ? h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "往前", onclick: () => move(key, i, -1) }, "↑") : null,
              h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => pickItem(key, i) }, "在圖上選取"),
              h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => { panel[key].splice(i, 1); st.item = null; changed({ editor: true }); } }, "刪除")))));
      };

      lists.append(
        list("角色", "characters", (c) => {
          const known = hasCard(c.id);
          const remember = h("input", { type: "checkbox" });
          const options = vocab.characters.map((x) => [x.id, `${x.name}（${x.id}）`]);
          if (!known) options.unshift([c.id, `${c.id}（還沒有卡片）`]);      // 不讓下拉顯示空白；真正的修法在下面三顆
          return h("div", { class: "stack t2c-tight" },
            h("div", { class: "sb-grid" },
              field("角色", select(c.id, options, (v) => { c.id = v; c.outfit = "default"; changed({ editor: true }); })),
              field("服裝", select(c.outfit || "default",
                [...((vocab.characters.find((x) => x.id === c.id) || {}).outfits || ["default"]).map((o) => [o, o]), ["none", "不帶服裝（none）"]],
                (v) => { c.outfit = v; changed(); })),
              field("著裝狀態", (() => {
                const uiLang = (FE.i18n && FE.i18n.lang) || "zh-TW";
                const rawStates = (vocab.outfit_states && vocab.outfit_states.length)
                  ? vocab.outfit_states
                  : [
                      { id: "normal", label: "正常穿著" },
                      { id: "disheveled", label: "衣衫不整／半褪" },
                      { id: "partial", label: "部分裸露" },
                      { id: "nude", label: "全裸／未著裝" },
                    ];
                const stateOpts = rawStates.map((st) => {
                  const lbl = st.label && typeof st.label === "object"
                    ? (st.label[uiLang] || st.label["zh-TW"] || st.label.en || st.id)
                    : String(st.label || st.id);
                  return [st.id, lbl];
                });
                const curSt = c.outfit_state || "normal";
                if (!stateOpts.some(([id]) => id === curSt)) stateOpts.push([curSt, curSt]);
                const selEl = select(curSt, stateOpts, (v) => {
                  if (v === "normal") delete c.outfit_state;
                  else c.outfit_state = v;
                  changed();
                });
                if (vocab.outfit_states && vocab.outfit_states.length) selEl.setAttribute("data-i18n-skip", "");
                return selEl;
              })()),
              field("姿勢（英文）", text(c.pose, (v) => { c.pose = v; })),
              field("表情（英文）", text(c.expression, (v) => { c.expression = v; })),
              h("div", { class: "muted t2c-small sb-box" }, `框 ${(c.box || [0.25, 0.1, 0.75, 1]).join(", ")}`)),
            known
              ? (c.extra === true ? h("p", { class: "muted t2c-small" }, "已經有卡片，extra 旗標沒有作用（存檔時會忽略）。") : null)
              : h("div", { class: "stack t2c-tight" },
                  h("div", { class: "row t2c-tight" }, T2C.chip(`探索用：還沒有「${c.id}」的卡片`, "warn")),
                  h("label", { class: "field" }, h("span", { class: "t2c-small" }, "對應到既有卡片…"),
                    select("", vocab.characters.map((x) => [x.id, `${x.name}（${x.id}）`]),
                      (v) => { if (v) remapCharacter(c.id, v, remember.checked); }, "（選一張卡）")),
                  h("label", { class: "row t2c-tight t2c-small" }, remember, "順便記成別名（下一章同樣寫法就對得上）"),
                  h("div", { class: "row t2c-tight" },
                    h("button", { class: "btn btn-sm", type: "button", onclick: () => markExtra(c.id) }, "標為臨時角色"),
                    h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => dropCharacter(c.id) }, "從這一章移除"))));
        },
        () => {
          const free = vocab.characters.find((x) => !present.includes(x.id));
          if (!free) return FE.toast("聖經裡的角色都已經在這一格了", "warn");
          panel.characters = panel.characters || [];
          panel.characters.push({ id: free.id, outfit: "default", pose: "", expression: "", box: [0.3, 0.1, 0.7, 1] });
          st.item = { key: "characters", index: panel.characters.length - 1 };
          changed({ editor: true });
        }),
        list("對話框（依閱讀順序）", "bubbles", (b) => h("div", { class: "sb-grid" },
          field("種類", select(b.kind || "speech", Object.entries(T2C.kind), (v) => {
            b.kind = v;
            if (v === "narration") { delete b.speaker; delete b.offscreen; }
            if (v === "thought") delete b.offscreen;
            changed({ editor: true });
          })),
          (b.kind || "speech") !== "narration"
            ? h("div", { class: "stack t2c-tight" },
                field("說話的人", select(b.speaker || "",
                  (b.offscreen ? vocab.characters.filter((x) => !present.includes(x.id)).map((x) => x.id) : present).map((id) => [id, charName(id)]),
                  (v) => { b.speaker = v; changed(); }, b.offscreen ? "（選一個不在這一格的角色）" : "（選一個在場的角色）")),
                (b.kind || "speech") === "thought" ? null
                  : h("label", { class: "row t2c-tight t2c-small" },
                    h("input", { type: "checkbox", checked: !!b.offscreen, onchange: (e) => {
                      if (e.target.checked) { b.offscreen = true; if (present.includes(b.speaker)) delete b.speaker; }
                      else { delete b.offscreen; if (b.speaker && !present.includes(b.speaker)) delete b.speaker; }
                      changed({ editor: true });
                    } }),
                    "畫面外（人不在這一格，或透過通訊說話）"))
            : h("span"),
          h("div", { class: "sb-span" }, field("台詞", text(b.text, (v) => { b.text = v; }, { multi: true, rows: 2 }), "要換行就直接按 Enter（每行 12 字內；旁白 16 字）")),
          h("div", { class: "muted t2c-small sb-box" }, `位置 ${(b.anchor || [0.5, 0.2]).join(", ")}`)),
        () => {
          panel.bubbles = panel.bubbles || [];
          panel.bubbles.push(present.length ? { kind: "speech", speaker: present[0], text: "", anchor: [0.5, 0.15] } : { kind: "narration", text: "", anchor: [0.85, 0.1] });
          st.item = { key: "bubbles", index: panel.bubbles.length - 1 };
          changed({ editor: true });
        }),
        list("物件", "objects", (o) => h("div", { class: "sb-grid" },
          h("div", { class: "sb-span" }, field("描述（英文）", text(o.caption, (v) => { o.caption = v; }))),
          h("div", { class: "muted t2c-small sb-box" }, `框 ${(o.box || []).join(", ")}`)),
        () => { panel.objects = panel.objects || []; panel.objects.push({ caption: "", box: [0.4, 0.4, 0.6, 0.6] }); st.item = { key: "objects", index: panel.objects.length - 1 }; changed({ editor: true }); }),
        list("狀聲詞", "sfx", (s) => h("div", { class: "sb-grid" },
          field("字", text(s.text, (v) => { s.text = v; })),
          h("div", { class: "muted t2c-small sb-box" }, `框 ${(s.box || []).join(", ")}`)),
        () => { panel.sfx = panel.sfx || []; panel.sfx.push({ text: "", box: [0.7, 0.05, 0.95, 0.4] }); st.item = { key: "sfx", index: panel.sfx.length - 1 }; changed({ editor: true }); }));

      const effKind = typeof panel.effect === "string" ? panel.effect : ((panel.effect && panel.effect.kind) || "none");
      editorEl.replaceChildren(
        h("div", { class: "row" }, h("h3", { class: "t2c-h2 grow" }, `第 ${st.board.pages[st.sel.pi].page} 頁第 ${panel.slot} 格`), h("code", {}, currentId())),
        h("div", { class: "sb-grid" },
          field("鏡頭", select(panel.shot || "medium", vocab.shots.map((k) => [k, `${T2C.shot[k]}（${k}）`]), (v) => { panel.shot = v; changed(); })),
          field("角度", select(panel.angle || "eye", vocab.angles.map((k) => [k, `${T2C.angle[k]}（${k}）`]), (v) => { panel.angle = v; changed(); })),
          field("地點", select(panel.location || "", vocab.locations.map((x) => [x.id, `${x.name}（${x.id}）`]), (v) => { if (v) panel.location = v; else delete panel.location; changed(); }, "（不指定）")),
          field("漫畫效果線", select(effKind, [["none", "無"], ["focus", "放射集中線"], ["speed", "平行速度線"]], (v) => {
            if (v === "none") delete panel.effect;
            else panel.effect = { kind: v, center: [0.5, 0.5], clear: 0.32, density: 1.0 };
            changed();
          })),
          field("破格方向（break_frame）", select(panel.break_frame || "", [
            ["", "無"],
            ["top", "往上破格"],
            ["right", "往右破格"],
            ["left", "往左破格"],
            ["bottom", "往下破格"],
            ["all", "四周留白破格"],
          ], (v) => {
            if (v) panel.break_frame = v;
            else delete panel.break_frame;
            changed();
          })),
          h("label", { class: "check t2c-small", style: "align-self:end;padding-bottom:6px", title: "拿掉黑框並將貼邊外緣延伸至紙邊（出血）" },
            h("input", { type: "checkbox", checked: panel.border === false, onchange: (e) => {
              if (e.target.checked) panel.border = false; else delete panel.border;
              changed();
            } }), "無框出血（bleed）"),
          h("div", { class: "sb-span" }, field("畫面（英文，不寫角色外觀）", text(panel.scene, (v) => { panel.scene = v; }, { multi: true, rows: 3 }))),
          h("div", { class: "sb-span" }, field("中文備註（只給人看，不進提示詞）", text(panel.note || "", (v) => { if (v.trim()) panel.note = v; else delete panel.note; })))),
        canvasEl,
        (() => {
          const cid = currentId();
          const meta = st.pickMeta[cid];
          if (!meta || !meta.image) return null;
          let fx = clamp(Number(meta.focus[0] || 0.5), 0, 1);
          let fy = clamp(Number(meta.focus[1] || 0.5), 0, 1);
          let zoom = clamp(Number(meta.zoom || 1.0), 0.5, 4.0);
          let fitBg = meta.fit_bg || "white";
          const cropUrl = () => `/api/chapter/crop.jpg?${new URLSearchParams({
            project: T2C.project(), chapter: n, panel: cid, image: meta.image,
            fx: fx.toFixed(3), fy: fy.toFixed(3), zoom: zoom.toFixed(2), fit_bg: fitBg, w: 420,
          })}`;
          const prevImg = h("img", {
            src: cropUrl(),
            alt: "裁切預覽",
            title: "點擊畫面設定對焦中心",
            style: "max-width:100%;max-height:220px;border:1px solid var(--line,#d5cfc3);border-radius:6px;cursor:crosshair;display:block",
          });
          const readout = h("span", { class: "muted t2c-small" });
          const fxIn = h("input", { type: "range", min: "0", max: "1", step: "0.01", value: String(fx) });
          const fyIn = h("input", { type: "range", min: "0", max: "1", step: "0.01", value: String(fy) });
          const zIn = h("input", { type: "range", min: "0.5", max: "4", step: "0.05", value: String(zoom) });
          const fitBgSel = select(fitBg, [
            ["white", "純白"],
            ["blur", "模糊延伸"],
            ["blur_dark", "模糊延伸（暗角）"],
            ["edge_grad", "邊緣漸層"],
            ["tone", "網點半色調"],
            ["focus_lines", "集中線"],
            ["black", "純黑"],
          ], (v) => {
            fitBg = v;
            refreshCrop();
          });
          let cropTimer = null;
          const refreshCrop = () => {
            readout.textContent = `X ${fx.toFixed(2)} / Y ${fy.toFixed(2)} / Zoom ${zoom.toFixed(2)}×`;
            clearTimeout(cropTimer);
            cropTimer = setTimeout(() => { prevImg.src = cropUrl(); }, 120);
          };
          fxIn.addEventListener("input", () => { fx = Number(fxIn.value); refreshCrop(); });
          fyIn.addEventListener("input", () => { fy = Number(fyIn.value); refreshCrop(); });
          zIn.addEventListener("input", () => { zoom = Number(zIn.value); refreshCrop(); });
          prevImg.addEventListener("click", (e) => {
            const r = prevImg.getBoundingClientRect();
            if (!r.width || !r.height) return;
            fx = clamp((e.clientX - r.left) / r.width, 0, 1);
            fy = clamp((e.clientY - r.top) / r.height, 0, 1);
            fxIn.value = fx.toFixed(2);
            fyIn.value = fy.toFixed(2);
            refreshCrop();
          });
          refreshCrop();
          return FE.section("人物對焦與縮放（Pan / Zoom）", { color: "neutral", id: "ms-sb-panzoom", collapsed: false },
            h("div", { class: "stack t2c-tight" },
              prevImg,
              h("div", { class: "sb-grid" },
                field("水平焦點 X", fxIn),
                field("垂直焦點 Y", fyIn),
                field("縮放 Zoom", zIn),
                field("留白背景", fitBgSel),
                readout),
              h("div", { class: "row t2c-tight" },
                h("button", {
                  class: "btn btn-sm",
                  type: "button",
                  onclick: () => {
                    fx = 0.5; fy = 0.5; zoom = 1.0; fitBg = "white";
                    fxIn.value = "0.5"; fyIn.value = "0.5"; zIn.value = "1"; fitBgSel.value = "white";
                    refreshCrop();
                  },
                }, "重設"),
                h("button", {
                  class: "btn btn-sm btn-primary",
                  type: "button",
                  onclick: async () => {
                    try {
                      await T2C.post("/api/chapter/pick", {
                        chapter: n, panel: cid, image: meta.image,
                        focus: [r3(fx), r3(fy)], zoom: Math.round(zoom * 100) / 100, fit_bg: fitBg,
                      }, ctx);
                      meta.focus = [r3(fx), r3(fy)];
                      meta.zoom = Math.round(zoom * 100) / 100;
                      meta.fit_bg = fitBg;
                      FE.toast("已儲存這一格的對焦與縮放", "ok");
                    } catch (err) { FE.fail(err); }
                  },
                }, "套用對焦與縮放"))));
        })(),
        lists,
        FE.section("送給 MOSS 的提示詞（依目前的編輯即時編譯）", { color: "neutral", id: "ms-sb-prompt", collapsed: true }, promptEl));
      drawCanvas();
      drawPrompt();
    }

    function move(key, i, d) {
      const list = current()[key];
      [list[i + d], list[i]] = [list[i], list[i + d]];
      st.item = { key, index: i + d };
      changed({ editor: true });
    }
    function pickItem(key, index) {
      st.item = { key, index };
      drawEditor();
    }

    /* ── 框編輯器 ── */
    function aspect() {
      if (st.prompt && st.prompt.id === currentId()) return st.prompt.width / st.prompt.height;
      const page = st.board.pages[st.sel.pi];
      const b = (vocab.templates[page.template] || { panels: [] }).panels[current().slot - 1] || [0, 0, 1, 1];
      return ((b[2] - b[0]) * vocab.page.width_mm) / ((b[3] - b[1]) * vocab.page.height_mm);
    }
    function drawCanvas() {
      if (!canvasEl || !current()) return;
      const panel = current();
      const W = 1000, H = Math.round(1000 / aspect());
      const bg = st.picks[currentId()];
      const root = svg("svg", { class: "sb-canvas", viewBox: `0 0 ${W} ${H}` });
      if (bg) root.append(svg("image", { href: T2C.img(bg, 800), x: 0, y: 0, width: W, height: H, preserveAspectRatio: "none", opacity: 0.55 }));
      else root.append(svg("rect", { x: 0, y: 0, width: W, height: H, class: "sb-bg" }));
      const cut = cutArea();
      if (cut) {                                                     // 多邊形以外會在組版時裁掉：蓋一層灰
        const inside = cut.map(([x, y]) => `${x * W},${y * H}`).join(" L");
        root.append(svg("path", { d: `M0,0H${W}V${H}H0Z M${inside}Z`, class: "sb-cut", "fill-rule": "evenodd" }));
      }
      const boxes = [["characters", "sb-char", (c) => charName(c.id)], ["objects", "sb-obj", (o) => o.caption || "物件"], ["sfx", "sb-sfx", (s) => s.text || "狀聲詞"]];
      for (const [key, cls, label] of boxes) {
        (panel[key] || []).forEach((item, index) => {
          if (key === "characters" && !item.box) item.box = [0.25, 0.1, 0.75, 1];
          if (!item.box) return;
          const [x0, y0, x1, y1] = item.box;
          const sel = st.item && st.item.key === key && st.item.index === index;
          const g = svg("g", { class: [cls, sel && "sb-sel"] },
            svg("rect", { x: x0 * W, y: y0 * H, width: (x1 - x0) * W, height: (y1 - y0) * H, class: "sb-rect" }),
            svg("text", { x: x0 * W + 8, y: y0 * H + 30, class: "sb-label" }, label(item)),
            svg("rect", { x: x1 * W - 14, y: y1 * H - 14, width: 28, height: 28, class: "sb-handle" }));
          g.addEventListener("pointerdown", (e) => startDrag(e, key, index, e.target.classList.contains("sb-handle") ? "resize" : "move", W, H));
          root.append(g);
        });
      }
      (panel.bubbles || []).forEach((b, index) => {
        if (!b.anchor) b.anchor = [0.5, 0.2];
        const sel = st.item && st.item.key === "bubbles" && st.item.index === index;
        const g = svg("g", { class: ["sb-bubble", sel && "sb-sel"] },
          svg("circle", { cx: b.anchor[0] * W, cy: b.anchor[1] * H, r: 22 }),
          svg("text", { x: b.anchor[0] * W, y: b.anchor[1] * H + 9, class: "sb-num" }, String(index + 1)));
        g.addEventListener("pointerdown", (e) => startDrag(e, "bubbles", index, "anchor", W, H));
        root.append(g);
      });
      canvasEl.replaceChildren(root, h("p", { class: "muted t2c-small" },
        bg ? "底圖是目前選的（或第一張）候選圖。" : "還沒有出圖，底圖是空白。",
        " 拖框移動、拖右下角改大小；藍點是對話框的希望位置（數字是閱讀順序）。框只是建議位置，MOSS 不一定照畫。"));
    }

    function startDrag(e, key, index, mode, W, H) {
      e.preventDefault();
      e.stopPropagation();
      const root = e.currentTarget.ownerSVGElement;
      const item = current()[key][index];
      const start = toRatio(root, e, W, H);
      const orig = mode === "anchor" ? item.anchor.slice() : item.box.slice();
      st.item = { key, index };
      root.setPointerCapture && e.target.setPointerCapture && e.target.setPointerCapture(e.pointerId);
      const onMove = (ev) => {
        const p = toRatio(root, ev, W, H);
        const dx = p[0] - start[0], dy = p[1] - start[1];
        if (mode === "anchor") {
          item.anchor = [r3(clamp(orig[0] + dx, 0, 1)), r3(clamp(orig[1] + dy, 0, 1))];
        } else if (mode === "move") {
          const w = orig[2] - orig[0], hgt = orig[3] - orig[1];
          const x0 = clamp(orig[0] + dx, 0, 1 - w), y0 = clamp(orig[1] + dy, 0, 1 - hgt);
          item.box = [r3(x0), r3(y0), r3(x0 + w), r3(y0 + hgt)];
        } else {
          item.box = [orig[0], orig[1], r3(clamp(orig[2] + dx, orig[0] + MIN, 1)), r3(clamp(orig[3] + dy, orig[1] + MIN, 1))];
        }
        drawCanvas();
      };
      const onUp = () => {
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        changed({ editor: true });
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    }
    function toRatio(root, e, W, H) {
      const pt = root.createSVGPoint();
      pt.x = e.clientX;
      pt.y = e.clientY;
      const p = pt.matrixTransform(root.getScreenCTM().inverse());
      return [p.x / W, p.y / H];
    }

    /* ── 提示詞預覽 ── */
    function schedulePrompt(delay = 400) {
      clearTimeout(st.promptTimer);
      if (!st.sel) return;
      st.promptTimer = setTimeout(loadPrompt, delay);
    }
    async function loadPrompt() {
      const id = currentId();
      try {
        const result = await T2C.post("/api/chapter/prompt", { chapter: n, panel: id, storyboard: st.board }, ctx);
        if (id !== currentId()) return;
        const sizeChanged = !st.prompt || st.prompt.width !== result.width || st.prompt.height !== result.height;
        st.prompt = Object.assign(result, { error: "" });
        if (sizeChanged) drawCanvas();
      } catch (error) {
        if (error.name === "AbortError") return;
        st.prompt = { id, error: error.message };
      }
      drawPrompt();
    }
    function drawPrompt() {
      if (!promptEl) return;
      const p = st.prompt;
      if (!p) return promptEl.replaceChildren(h("p", { class: "muted" }, "編譯中…"));
      if (p.error) return promptEl.replaceChildren(h("div", { class: "alert alert-err" }, p.error));
      promptEl.replaceChildren(
        h("p", { class: "muted t2c-small" }, `生圖 ${p.width}×${p.height}　seeds ${p.seeds.join("、")}`),
        h("p", { class: "sb-caption" }, p.layout.summary.caption),
        h("ul", { class: "t2c-small" }, p.layout.items.map((it) => h("li", {}, h("b", {}, `${it.label}　`), it.caption, it.text ? `「${it.text}」` : ""))));
    }

    /* ── 存檔 ── */
    async function save() {
      try {
        const result = await T2C.post("/api/chapter/storyboard", { chapter: n, storyboard: st.board }, ctx);
        st.board = copy(result.storyboard);
        st.issues = result.issues;
        st.compileError = "";
        FE.dirty.set(false);
        statusEl.textContent = "";
        drawIssues();
        drawTables();
        drawEditor();
        const errs = result.issues.filter((i) => i.level === "error").length;
        FE.toast(errs ? `已存檔（${errs} 個檢查問題，見上方）` : "已存檔", errs ? "warn" : "ok");
      } catch (error) { FE.fail(error); }
    }
    async function discard() {
      if (!(await FE.dirty.confirm())) return;
      FE.route();
    }
  };
})();
