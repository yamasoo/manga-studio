/* comics2text 前端：作品總覽、漫畫匯入、左圖右文 OCR 校對、劇本匯出、VLM 設定。 */
(function () {
  "use strict";

  const { h, svg, PAGES } = FE;
  const KINDS = [
    ["speech", "對話"],
    ["thought", "內心"],
    ["narration", "旁白"],
    ["sfx", "狀聲詞"],
    ["sign", "告示"],
    ["mask", "純白遮罩"],
  ];

  function feToken() {
    const el = document.querySelector('meta[name="fe-token"]');
    return el ? el.getAttribute("content") || "" : "";
  }

  let jobPanel = null;

  /* 說話者候選清單（全書已用過的名字＋術語表角色），給說話者輸入框的 <datalist> */
  async function speakerDatalist(workId, ctx) {
    const listId = "c2t-speakers";
    const el = h("datalist", { id: listId });
    try {
      const res = await FE.api(`/api/works/${encodeURIComponent(workId)}/speakers`, { signal: ctx.signal });
      el.replaceChildren(...(res.speakers || []).map((n) => h("option", { value: n })));
    } catch (err) {
      /* 候選清單只是輔助，失敗就留空 */
    }
    return el;
  }

  async function startJob(path, body) {
    try {
      const job = await FE.api(path, { body });
      if (jobPanel) jobPanel.attach(job);
      FE.toast(`已開始：${job.title || "任務"}`, "info");
    } catch (err) {
      FE.fail(err);
    }
  }

  /* ── 作品列表（首頁） ── */
  PAGES.home = () => FE.go("#/works");

  PAGES.works = async (ctx) => {
    ctx.crumbs([{ label: "作品列表" }]);
    const data = await FE.api("/api/works", { signal: ctx.signal });
    const works = data.works || [];
    ctx.view(h("div", { class: "stack c2t-page" },
      h("div", { class: "row" },
        h("h1", { class: "c2t-title grow" }, "漫畫轉文字與翻譯"),
        h("a", { class: "btn btn-primary", href: "#/import" }, "＋ 匯入漫畫檔")),
      works.length
        ? h("div", { class: "stack" }, works.map((w) => h("section", { class: "card row" },
            h("div", { class: "stack c2t-tight grow" },
              h("b", {}, w.title),
              h("div", { class: "muted c2t-small" },
                `${w.page_count} 頁（已辨識 ${w.ocr_done} 頁／已出圖 ${w.rendered_done || 0} 頁）｜ ${w.source_lang} → ${w.target_lang} ｜ ${w.reading === "ltr" ? "左翻" : "右翻"}`)),
            h("a", { class: "btn btn-sm btn-primary", href: `#/work/${encodeURIComponent(w.id)}` }, "開啟作品"),
            h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(w.id)}/export` }, "匯出劇本"))))
        : h("section", { class: "card stack" },
            h("p", { class: "muted" }, "還沒有匯入任何漫畫。支援 .cbz、.zip、.pdf 或圖片資料夾。"),
            h("div", { class: "row" }, h("a", { class: "btn btn-primary", href: "#/import" }, "匯入第一部漫畫")))));
  };

  /* ── 匯入漫畫 ── */
  PAGES.import = (ctx) => {
    ctx.crumbs([{ label: "作品列表", href: "#/works" }, { label: "匯入漫畫" }]);
    const srcIn = h("input", { type: "text", class: "grow", spellcheck: "false", placeholder: "完整路徑：.cbz / .zip / .pdf / 圖片資料夾" });
    const titleIn = h("input", { type: "text", class: "grow", placeholder: "留空自動以檔名／資料夾名命名" });
    const srcLang = h("select", {}, ["日文", "英文", "韓文", "簡體中文", "繁體中文"].map((v) => h("option", { value: v }, v)));
    const tgtLang = h("input", { type: "text", value: "繁體中文（台灣用語）", style: "width:220px" });
    const reading = h("select", {},
      h("option", { value: "rtl" }, "日式右翻（由右到左）"),
      h("option", { value: "ltr" }, "美漫／韓漫左翻（由左到右）"));

    const browse = async (dirsOnly) => {
      try {
        const picked = await FE.filepicker.open({
          title: dirsOnly ? "選擇圖片資料夾" : "選擇漫畫檔（.cbz / .zip / .pdf）",
          dirsOnly,
          start: srcIn.value.trim(),
        });
        if (picked) srcIn.value = picked;
      } catch (err) {
        FE.fail(err);
      }
    };

    const submit = async () => {
      const source_path = srcIn.value.trim();
      if (!source_path) { FE.toast("請先選擇或輸入漫畫檔路徑", "warn"); return; }
      try {
        const res = await FE.api("/api/works/import", {
          body: {
            source_path,
            title: titleIn.value.trim(),
            source_lang: srcLang.value,
            target_lang: tgtLang.value.trim(),
            reading: reading.value,
          },
          signal: ctx.signal,
        });
        FE.toast(`匯入完成（共 ${res.work.pages.length} 頁）`, "ok");
        FE.go(`#/work/${encodeURIComponent(res.work.id)}`);
      } catch (err) {
        FE.fail(err);
      }
    };

    ctx.view(h("div", { class: "stack c2t-page" },
      h("h1", { class: "c2t-title" }, "匯入漫畫檔"),
      h("section", { class: "card stack" },
        h("label", { class: "field" }, "漫畫檔案或圖片資料夾",
          h("div", { class: "row c2t-tight" },
            srcIn,
            h("button", { class: "btn btn-sm", type: "button", onclick: () => browse(false) }, "選檔案…"),
            h("button", { class: "btn btn-sm", type: "button", onclick: () => browse(true) }, "選資料夾…"))),
        h("label", { class: "field" }, "作品名稱（選填）", titleIn),
        h("div", { class: "row" },
          h("label", { class: "field" }, "來源語言", srcLang),
          h("label", { class: "field" }, "翻譯目標語言", tgtLang),
          h("label", { class: "field" }, "閱讀方向", reading)),
        h("p", { class: "muted c2t-small" }, "提示：匯入 PDF 需先在虛擬環境安裝 pypdfium2（pip install pypdfium2）；CBZ／ZIP 與圖片資料夾開箱即用。"),
        h("div", { class: "row" },
          h("button", { class: "btn btn-primary", type: "button", onclick: submit }, "匯入並開始校對"),
          h("a", { class: "btn", href: "#/works" }, "取消")))));
  };

  /* ── 作品分頁總覽頁（一頁一列＋全書動作） ── */
  PAGES["work/:id"] = async (ctx) => {
    const workId = decodeURIComponent(ctx.params.id);
    const wData = await FE.api(`/api/works/${encodeURIComponent(workId)}`, { signal: ctx.signal });
    const work = wData.work;
    const pages = work.pages || [];
    const ocrSet = new Set(work.ocr_done_pages || []);
    const cleanSet = new Set(work.clean_done_pages || []);
    const renSet = new Set(work.rendered_done_pages || []);

    ctx.crumbs([
      { label: "作品列表", href: "#/works" },
      { label: work.title },
    ]);

    const badge = (ok, yesText, noText) => h("span", { class: ok ? "c2t-badge c2t-badge-ok" : "c2t-badge" }, ok ? yesText : noText);

    const convertAll = async (mode, label) => {
      try {
        const res = await FE.api(`/api/works/${encodeURIComponent(workId)}/convert_chinese`, { body: { mode }, signal: ctx.signal });
        FE.toast(`已將 ${res.converted_pages} 頁譯文轉為${label}`, "ok");
      } catch (err) {
        FE.fail(err);
      }
    };

    const firstPno = pages.length ? pages[0].page : 1;
    const lastPno = pages.length ? pages[pages.length - 1].page : 1;
    const rangeFrom = h("input", { type: "number", min: firstPno, max: lastPno, value: String(firstPno), style: "width:80px" });
    const rangeTo = h("input", { type: "number", min: firstPno, max: lastPno, value: String(lastPno), style: "width:80px" });
    const rangeRetype = h("input", { type: "checkbox" });
    const runRange = () => {
      const start = Number(rangeFrom.value), end = Number(rangeTo.value);
      if (!Number.isInteger(start) || !Number.isInteger(end) || start < firstPno || end > lastPno || start > end) {
        FE.toast(`請輸入 ${firstPno}～${lastPno} 之間的頁碼，起始頁不可大於結束頁`, "warn");
        return;
      }
      startJob("/api/task/book_auto", { work_id: workId, force: false, start, end, retypeset: rangeRetype.checked });
    };

    ctx.view(h("div", { class: "stack c2t-page" },
      h("div", { class: "row", style: "flex-wrap:wrap" },
        h("div", { class: "stack c2t-tight grow" },
          h("h1", { class: "c2t-title" }, work.title),
          h("div", { class: "muted c2t-small" },
            `共 ${pages.length} 頁｜① 已辨識 ${ocrSet.size} 頁｜② 已無痕擦字 ${cleanSet.size} 頁｜③ 已存成品 ${renSet.size} 頁｜${work.source_lang} → ${work.target_lang}`)),
        h("a", { class: "btn btn-sm", href: "#/works" }, "← 作品列表")),
      h("section", { class: "card row", style: "flex-wrap:wrap" },
        h("button", {
          class: "btn btn-primary btn-sm",
          type: "button",
          onclick: () => startJob("/api/task/book_auto", { work_id: workId, force: false }),
        }, "⚡ 全書一鍵完成（斷點續跑）"),
        h("button", {
          class: "btn btn-sm c2t-btn-step",
          type: "button",
          onclick: () => startJob("/api/task/ocr", { work_id: workId, force: false }),
        }, "全書一鍵辨識"),
        h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(workId)}/terms` }, "術語表／尋找取代／說話者"),
        h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(workId)}/export` }, "匯出全書劇本"),
        h("a", { class: "btn btn-sm", href: `/api/works/${encodeURIComponent(workId)}/export/cbz`, download: "" }, "下載翻譯漫畫（.cbz）"),
        h("span", { class: "grow" }),
        h("button", { class: "btn btn-sm", type: "button", onclick: () => convertAll("tw", "繁體中文（台灣用語）") }, "全書轉繁中"),
        h("button", { class: "btn btn-sm", type: "button", onclick: () => convertAll("sc", "簡體中文") }, "全書轉簡中")),
      h("section", { class: "card stack c2t-tight" },
        h("div", { class: "row", style: "flex-wrap:wrap; align-items:center" },
          h("span", {}, "⚡ 自動完成第"), rangeFrom, h("span", {}, "～"), rangeTo, h("span", {}, "頁"),
          h("label", { class: "row c2t-small", style: "gap:4px; align-items:center" }, rangeRetype, "已有成品圖的頁也用現有譯文重新嵌字"),
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: runRange }, "開始")),
        h("div", { class: "muted c2t-small" },
          "分段續跑：已辨識的頁沿用現有譯文與框（含手動修改），已擦字的頁不再重擦，只補還沒做的步驟。")),
      h("section", { class: "card", style: "padding:0; overflow:auto" },
        h("table", { class: "c2t-table" },
          h("thead", {},
            h("tr", {},
              h("th", {}, "頁碼"),
              h("th", {}, "① 辨識翻譯"),
              h("th", {}, "② 無痕擦字"),
              h("th", {}, "③ 成品存檔"),
              h("th", {}, "單頁操作"))),
          h("tbody", {}, pages.map((p) => {
            const pno = p.page;
            const hasOcr = ocrSet.has(pno);
            const hasClean = cleanSet.has(pno);
            const hasRen = renSet.has(pno);
            return h("tr", {},
              h("td", {}, h("b", {}, `第 ${pno} 頁`), p.source ? h("div", { class: "muted c2t-small" }, p.source) : null),
              h("td", {}, badge(hasOcr, "✓ 已辨識", "未辨識")),
              h("td", {}, badge(hasClean, "✓ 已擦字", "未擦字")),
              h("td", {}, badge(hasRen, "✓ 已存檔", "未出圖")),
              h("td", {},
                h("div", { class: "row c2t-tight", style: "flex-wrap:wrap" },
                  h("button", {
                    class: "btn btn-sm c2t-btn-step",
                    type: "button",
                    onclick: () => startJob("/api/task/page_auto", { work_id: workId, page: pno }),
                  }, "⚡ 一鍵完成本頁"),
                  h("button", {
                    class: "btn btn-sm",
                    type: "button",
                    onclick: () => startJob("/api/task/ocr", { work_id: workId, page: pno, force: true }),
                  }, "辨識這一頁"),
                  h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(workId)}/proof?page=${pno}` }, "文字校對"),
                  h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(workId)}/typeset?page=${pno}` }, "嵌字改圖"),
                  h("a", {
                    class: "btn btn-sm btn-ghost",
                    href: `/api/works/${encodeURIComponent(workId)}/page/${pno}/typeset`,
                    download: `${workId}_p${String(pno).padStart(3, "0")}.png`,
                  }, "下載 PNG"))));
          }))))));
  };

  /* ── 術語表與全書尋找取代 ── */
  PAGES["work/:id/terms"] = async (ctx) => {
    const workId = decodeURIComponent(ctx.params.id);
    const base = `/api/works/${encodeURIComponent(workId)}`;
    const [wData, gData] = await Promise.all([
      FE.api(base, { signal: ctx.signal }),
      FE.api(`${base}/glossary`, { signal: ctx.signal }),
    ]);
    const work = wData.work;
    ctx.crumbs([
      { label: "作品列表", href: "#/works" },
      { label: work.title, href: `#/work/${encodeURIComponent(workId)}` },
      { label: "術語表／尋找取代／說話者" },
    ]);

    const countEl = h("span", { class: "muted c2t-small" }, `目前 ${(gData.entries || []).length} 條`);
    const tsvEl = h("textarea", {
      rows: 14,
      spellcheck: false,
      style: "width:100%; font-family:monospace",
      placeholder: "每行一條：原文<Tab>譯文<Tab>備註（也可貼 Sakura 格式：原文->譯文 #備註）",
    }, gData.tsv || "");
    const saveGlossary = async () => {
      try {
        const res = await FE.api(`${base}/glossary`, { body: { tsv: tsvEl.value }, signal: ctx.signal });
        countEl.textContent = `目前 ${res.count} 條`;
        FE.toast(`已儲存術語表（${res.count} 條），之後的辨識翻譯會自動套用`, "ok");
      } catch (err) {
        FE.fail(err);
      }
    };

    const findEl = h("input", { type: "text", placeholder: "要找的文字", style: "flex:1; min-width:140px; width:auto" });
    const replEl = h("input", { type: "text", placeholder: "取代成（可留空＝刪除）", style: "flex:1; min-width:140px; width:auto" });
    const fieldEl = h("select", { style: "width:auto" },
      h("option", { value: "translation" }, "譯文"),
      h("option", { value: "original" }, "原文"),
      h("option", { value: "speaker" }, "說話者"));
    const resultEl = h("div", { class: "muted c2t-small" });
    const runReplace = async (dry) => {
      try {
        const res = await FE.api(`${base}/replace`, {
          body: { find: findEl.value, replace: replEl.value, field: fieldEl.value, dry_run: dry },
          signal: ctx.signal,
        });
        const pagesTxt = (res.pages || []).map((p) => `第 ${p.page} 頁 ×${p.count}`).join("、") || "沒有找到";
        let msg = `${dry ? "預覽" : "已取代"}：共 ${res.total} 處（${pagesTxt}）`;
        if (!dry && (res.stale_rendered || []).length) {
          msg += `。其中 ${res.stale_rendered.length} 頁已有成品圖，需重新嵌字或「全書一鍵完成（強制）」才會更新圖片`;
        }
        resultEl.textContent = msg;
        if (!dry && res.total) FE.toast(`已取代 ${res.total} 處`, "ok");
      } catch (err) {
        FE.fail(err);
      }
    };

    /* 全書說話者總表：名字、句數、出現頁碼（點了跳到嵌字頁），可整批改名 */
    const speakersHost = h("div", { class: "stack c2t-tight" });
    const drawSpeakers = async () => {
      let sp;
      try {
        sp = await FE.api(`${base}/speakers`, { signal: ctx.signal });
      } catch (err) {
        if (err && err.name === "AbortError") return;
        FE.fail(err);
        return;
      }
      const lines = sp.lines || 0;
      const named = lines - (sp.unnamed || 0);
      const summary = h("div", { class: "muted c2t-small" },
        `全書對話／心聲共 ${lines} 句，已標說話者 ${named} 句、未標 ${sp.unnamed || 0} 句。本機辨識不會判斷說話者，需在校對或嵌字頁手動填，或用下方的 Magi 自動分群後一次填入；填過的名字會出現在下拉選單裡。`);
      const rows = (sp.speakers || []).map((name) => {
        const count = (sp.counts || {})[name] || 0;
        const pnos = (sp.pages || {})[name] || [];
        const newName = h("input", { type: "text", value: name, "aria-label": `${name} 改名為`, style: "width:120px" });
        const rename = async () => {
          const to = newName.value.trim();
          if (!to || to === name) return;
          try {
            const res = await FE.api(`${base}/replace`, {
              body: { find: name, replace: to, field: "speaker", whole: true }, signal: ctx.signal,
            });
            FE.toast(`已把 ${res.total} 句的說話者「${name}」改成「${to}」`, "ok");
            drawSpeakers();
          } catch (err) {
            FE.fail(err);
          }
        };
        const shown = pnos.slice(0, 40);
        return h("tr", {},
          h("td", {}, h("b", {}, name), (sp.from_glossary || []).includes(name) ? h("div", { class: "muted c2t-small" }, "術語表角色（尚未使用）") : null),
          h("td", {}, String(count)),
          h("td", {}, shown.length
            ? h("div", { class: "row c2t-tight", style: "flex-wrap:wrap; gap:4px" },
                ...shown.map((pno) => h("a", { class: "c2t-chip", href: `#/work/${encodeURIComponent(workId)}/typeset?page=${pno}` }, `p${pno}`)),
                pnos.length > shown.length ? h("span", { class: "muted c2t-small" }, `…等 ${pnos.length} 頁`) : null)
            : h("span", { class: "muted c2t-small" }, "—")),
          h("td", {}, count ? h("div", { class: "row c2t-tight" }, newName,
            h("button", { class: "btn btn-sm", type: "button", onclick: rename }, "全部改名")) : null));
      });
      speakersHost.replaceChildren(summary, rows.length
        ? h("div", { style: "overflow:auto" }, h("table", { class: "c2t-table" },
            h("thead", {}, h("tr", {}, h("th", {}, "說話者"), h("th", {}, "句數"), h("th", {}, "出現頁碼（點了跳到嵌字頁）"), h("th", {}, "改名"))),
            h("tbody", {}, ...rows)))
        : h("div", { class: "muted" }, "目前還沒有任何說話者。可在術語表備註寫「角色／主角／配角」把人名列為候選。"));
    };
    drawSpeakers();

    /* Magi v2：全書角色分群 → 替每群取名 → 一鍵填進說話者 */
    const wPages = (work.pages || []).map((p) => p.page);
    const firstP = wPages.length ? wPages[0] : 1;
    const lastP = wPages.length ? wPages[wPages.length - 1] : 1;
    const magiFrom = h("input", { type: "number", min: firstP, max: lastP, value: String(firstP), style: "width:80px" });
    const magiTo = h("input", { type: "number", min: firstP, max: lastP, value: String(lastP), style: "width:80px" });
    const magiForce = h("input", { type: "checkbox" });
    const magiSim = h("input", { type: "number", min: 0.3, max: 0.99, step: 0.01, value: "0.72", style: "width:80px" });
    const magiOverwrite = h("input", { type: "checkbox" });
    const magiHost = h("div", { class: "stack c2t-tight" });
    const runMagi = () => {
      const start = Number(magiFrom.value), end = Number(magiTo.value);
      if (!Number.isInteger(start) || !Number.isInteger(end) || start < firstP || end > lastP || start > end) {
        FE.toast(`請輸入 ${firstP}～${lastP} 之間的頁碼，起始頁不可大於結束頁`, "warn");
        return;
      }
      startJob("/api/task/magi/speakers", { work_id: workId, start, end, force: magiForce.checked });
    };
    let magiNames = {};
    const applyMagi = async (ids) => {
      const names = {};
      ids.forEach((id) => { if ((magiNames[id] || "").trim()) names[id] = magiNames[id].trim(); });
      if (!Object.keys(names).length) { FE.toast("請先替角色填名字", "warn"); return; }
      try {
        const res = await FE.api(`${base}/magi/apply`, { body: { names, overwrite: magiOverwrite.checked }, signal: ctx.signal });
        FE.toast(res.total ? `已填入 ${res.total} 句說話者（${res.pages.length} 頁）` : "沒有需要填的句子（已有說話者的句子預設不覆蓋）", res.total ? "ok" : "info");
        drawSpeakers();
        drawMagi();
      } catch (err) {
        FE.fail(err);
      }
    };
    const drawMagi = async (res) => {
      if (!res) {
        try {
          res = await FE.api(`${base}/magi`, { signal: ctx.signal });
        } catch (err) {
          if (err && err.name === "AbortError") return;
          FE.fail(err);
          return;
        }
      }
      if (res.similarity) magiSim.value = String(res.similarity);
      const chars = res.characters || [];
      const done = (res.pages_done || []).length;
      if (!done) {
        magiHost.replaceChildren(h("div", { class: "muted c2t-small" }, "還沒有 Magi 結果。先在「設定」頁下載 Magi v2 模型與執行環境，再按上面的「用 Magi 辨識說話者」。"));
        return;
      }
      const withLines = chars.filter((c) => c.lines > 0);
      const stamp = Date.now();
      magiNames = {};
      const rows = withLines.map((c) => {
        magiNames[c.id] = c.suggest || "";
        const nameIn = h("input", {
          type: "text", list: "c2t-speakers-magi", value: c.suggest || "", placeholder: c.label,
          "aria-label": `${c.label} 的名字`, style: "width:120px",
          oninput: (e) => { magiNames[c.id] = e.target.value; },
        });
        const named = Object.entries(c.names || {}).map(([n, k]) => `${n}×${k}`).join("、");
        const shown = c.pages.slice(0, 24);
        return h("tr", {},
          h("td", {}, h("img", { src: `${base}/magi/char/${c.id}/thumb?v=${stamp}`, alt: c.label, loading: "lazy", style: "width:90px; height:90px; object-fit:contain; display:block" })),
          h("td", {}, h("b", {}, c.label), h("div", { class: "muted c2t-small" }, `出現 ${c.appearances} 次`)),
          h("td", {}, `${c.lines} 句`, h("div", { class: "muted c2t-small" }, c.unnamed ? `未標 ${c.unnamed} 句` : "都已標"), named ? h("div", { class: "muted c2t-small" }, `已標：${named}`) : null),
          h("td", { style: "min-width:200px" }, h("div", { class: "row c2t-tight", style: "flex-wrap:wrap; gap:4px" },
            ...shown.map((pno) => h("a", { class: "c2t-chip", href: `#/work/${encodeURIComponent(workId)}/typeset?page=${pno}` }, `p${pno}`)),
            c.pages.length > shown.length ? h("span", { class: "muted c2t-small" }, `…等 ${c.pages.length} 頁`) : null)),
          h("td", {}, h("div", { class: "row c2t-tight" }, nameIn,
            h("button", { class: "btn btn-sm", type: "button", onclick: () => applyMagi([c.id]) }, "填入"))));
      });
      const others = chars.length - withLines.length;
      magiHost.replaceChildren(
        h("datalist", { id: "c2t-speakers-magi" }),
        h("div", { class: "muted c2t-small" },
          `已辨識 ${done} 頁，分出 ${chars.length} 個角色（${withLines.length} 個有台詞${others ? `，另 ${others} 個只出場沒說話` : ""}），` +
          `${res.linked_lines || 0} 句台詞對到角色、${res.unlinked_lines || 0} 句對到對話框但看不出是誰。名字欄會預填該群已標過最多的說話者。`),
        rows.length
          ? h("div", { style: "overflow:auto" }, h("table", { class: "c2t-table" },
              h("thead", {}, h("tr", {}, h("th", {}, "代表圖"), h("th", {}, "角色"), h("th", {}, "台詞"), h("th", {}, "出現頁碼"), h("th", {}, "名字"))),
              h("tbody", {}, ...rows)))
          : h("div", { class: "muted" }, "沒有角色對到台詞。請確認這些頁已經辨識過（OCR 框要在）。"),
        rows.length ? h("div", { class: "row c2t-tight", style: "flex-wrap:wrap" },
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => applyMagi(withLines.map((c) => c.id)) }, "全部填入說話者"),
          h("label", { class: "row c2t-small", style: "gap:4px; align-items:center" }, magiOverwrite, "覆蓋已有的說話者（預設只填空白的）")) : null);
      FE.api(`${base}/speakers`, { signal: ctx.signal }).then((sp) => {
        const dl = magiHost.querySelector("#c2t-speakers-magi");
        if (dl) dl.replaceChildren(...(sp.speakers || []).map((n) => h("option", { value: n })));
      }).catch(() => {});
    };
    const regroupMagi = async () => {
      try {
        const res = await FE.api(`${base}/magi/regroup`, { body: { similarity: Number(magiSim.value) }, signal: ctx.signal });
        FE.toast(`已重新分群：${(res.characters || []).length} 個角色`, "ok");
        drawMagi(res);
      } catch (err) {
        FE.fail(err);
      }
    };
    drawMagi();

    ctx.view(h("div", { class: "stack c2t-page" },
      h("div", { class: "row" },
        h("h1", { class: "c2t-title grow" }, "術語表／尋找取代／說話者"),
        h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(workId)}` }, "← 回作品")),
      h("section", { class: "card stack" },
        h("div", { class: "row" },
          h("b", { class: "grow" }, "作品術語表（人名、專有名詞的固定譯法）"),
          countEl),
        h("div", { class: "muted c2t-small" }, "翻譯時只會把本頁原文真的出現的詞條送給模型；SakuraLLM 會使用官方術語表格式。改完按儲存，已翻好的頁面不會自動重翻。"),
        tsvEl,
        h("div", { class: "row c2t-tight" },
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: saveGlossary }, "儲存術語表"),
          h("a", { class: "btn btn-sm", href: `${base}/glossary.tsv`, download: "glossary.tsv" }, "下載 TSV"))),
      h("section", { class: "card stack" },
        h("b", {}, "全書尋找取代"),
        h("div", { class: "row c2t-tight", style: "flex-wrap:wrap" },
          fieldEl, findEl, h("span", {}, "→"), replEl,
          h("button", { class: "btn btn-sm", type: "button", onclick: () => runReplace(true) }, "預覽"),
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => runReplace(false) }, "全部取代")),
        resultEl),
      h("section", { class: "card stack", id: "speakers" },
        h("div", { class: "row" },
          h("b", { class: "grow" }, "全書說話者"),
          h("button", { class: "btn btn-sm", type: "button", onclick: drawSpeakers }, "重新整理")),
        speakersHost),
      h("section", { class: "card stack", id: "magi" },
        h("div", { class: "row" },
          h("b", { class: "grow" }, "Magi 自動找說話者（實驗，CPU）"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => drawMagi() }, "重新整理")),
        h("div", { class: "row c2t-tight", style: "flex-wrap:wrap; align-items:center" },
          h("span", {}, "第"), magiFrom, h("span", {}, "～"), magiTo, h("span", {}, "頁"),
          h("label", { class: "row c2t-small", style: "gap:4px; align-items:center" }, magiForce, "已辨識過的頁也重跑"),
          h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: runMagi }, "用 Magi 辨識說話者"),
          h("span", { class: "grow" }),
          h("label", { class: "row c2t-small", style: "gap:4px; align-items:center" }, "分群相似度", magiSim),
          h("button", { class: "btn btn-sm", type: "button", onclick: regroupMagi }, "重新分群")),
        magiHost)));
  };

  /* ── 左圖右文校對頁 ── */
  PAGES["work/:id/proof"] = async (ctx) => {
    const workId = decodeURIComponent(ctx.params.id);
    const wData = await FE.api(`/api/works/${encodeURIComponent(workId)}`, { signal: ctx.signal });
    const work = wData.work;
    const pages = work.pages || [];
    const doneSet = new Set(work.ocr_done_pages || []);
    const pageKey = `c2t.page.${workId}`;
    let pageNo = Number(ctx.query.page || FE.store.get(pageKey, 1) || 1);
    if (!pages.some((p) => p.page === pageNo)) pageNo = pages.length ? pages[0].page : 1;
    FE.store.set(pageKey, pageNo);

    ctx.crumbs([
      { label: "作品列表", href: "#/works" },
      { label: work.title, href: `#/work/${encodeURIComponent(workId)}` },
      { label: `文字校對（第 ${pageNo} 頁）` },
    ]);

    const [ocrData, fontData] = await Promise.all([
      FE.api(`/api/works/${encodeURIComponent(workId)}/page/${pageNo}/ocr`, { signal: ctx.signal }),
      FE.api("/api/fonts", { signal: ctx.signal }).catch(() => ({ fonts: [{ id: "auto", label: "字體：依種類自動" }] })),
    ]);
    const fontChoices = (fontData && Array.isArray(fontData.fonts) && fontData.fonts.length)
      ? fontData.fonts : [{ id: "auto", label: "字體：依種類自動" }];
    const draft = {
      page: pageNo,
      scene: ocrData.scene || "",
      panels: JSON.parse(JSON.stringify(ocrData.panels || [])),
    };

    const convertPage = async (mode, label) => {
      try {
        await FE.api(`/api/works/${encodeURIComponent(workId)}/page/${pageNo}/ocr`, { body: draft, signal: ctx.signal });
        await FE.api(`/api/works/${encodeURIComponent(workId)}/convert_chinese`, { body: { mode, page: pageNo }, signal: ctx.signal });
        FE.dirty.set(false);
        FE.toast(`第 ${pageNo} 頁已轉為${label}`, "ok");
        FE.route();
      } catch (err) {
        FE.fail(err);
      }
    };

    const pageSel = h("select", { "aria-label": "切換頁碼", onchange: () => {
      FE.go(`#/work/${encodeURIComponent(workId)}/proof?page=${pageSel.value}`);
    } }, pages.map((p) => h("option", { value: String(p.page), selected: p.page === pageNo },
      `第 ${p.page} 頁${doneSet.has(p.page) ? " ✓" : ""}`)));

    const idx = pages.findIndex((p) => p.page === pageNo);
    const imgUrl = `/api/works/${encodeURIComponent(workId)}/page/${pageNo}/image`;
    const panelsHost = h("div", { class: "stack" });

    const savePage = async () => {
      try {
        await FE.api(`/api/works/${encodeURIComponent(workId)}/page/${pageNo}/ocr`, { body: draft, signal: ctx.signal });
        FE.toast(`第 ${pageNo} 頁校對已存檔`, "ok");
      } catch (err) {
        FE.fail(err);
      }
    };

    const drawPanels = () => {
      const sceneIn = h("input", { type: "text", class: "grow", value: draft.scene, placeholder: "整頁場景簡述（選填）", oninput: (e) => { draft.scene = e.target.value; } });
      panelsHost.replaceChildren(
        h("div", { class: "card stack c2t-tight" },
          h("div", { class: "row" },
            h("b", {}, `第 ${pageNo} 頁辨識結果`),
            h("span", { class: "muted c2t-small grow" }, ocrData.exists ? "已辨識（可直接編輯並存檔）" : "尚未辨識：按上方「辨識這一頁」或「整本批次辨識」"),
            h("button", { class: "btn btn-sm", type: "button", onclick: () => {
              draft.panels.push({ slot: draft.panels.length + 1, scene: "", items: [{ kind: "speech", speaker: "", original: "", translation: "" }] });
              drawPanels();
            } }, "＋ 新增一格")),
          h("label", { class: "field" }, "整頁場景簡述", sceneIn)),
        ...draft.panels.map((panel, pi) => h("div", { class: "c2t-panel-card stack c2t-tight" },
          h("div", { class: "row" },
            h("b", {}, `第 ${panel.slot || pi + 1} 格`),
            h("input", { type: "text", class: "grow", value: panel.scene || "", placeholder: "這一格的畫面與動作簡述", oninput: (e) => { panel.scene = e.target.value; } }),
            h("button", { class: "btn btn-sm", type: "button", onclick: () => {
              panel.items = panel.items || [];
              panel.items.push({ kind: "speech", speaker: "", original: "", translation: "" });
              drawPanels();
            } }, "＋ 台詞"),
            h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => { draft.panels.splice(pi, 1); drawPanels(); } }, "刪格")),
          ...(panel.items || []).map((item, ii) => h("div", { class: "c2t-item-row stack c2t-tight" },
            h("div", { class: "row c2t-tight" },
              h("select", { onchange: (e) => { item.kind = e.target.value; } },
                KINDS.map(([k, lbl]) => h("option", { value: k, selected: item.kind === k }, lbl))),
              h("input", { type: "text", list: "c2t-speakers", value: item.speaker || "", placeholder: "說話者（旁白／狀聲詞留空）", style: "width:150px", oninput: (e) => { item.speaker = e.target.value; } }),
              item.review ? h("span", { class: "c2t-small", style: "color:var(--danger, #c0392b)", title: "機器翻譯輸出異常，已保留原文，請人工校對" }, "⚠ 待校對") : null,
              h("span", { class: "grow" }),
              h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => { panel.items.splice(ii, 1); drawPanels(); } }, "刪除")),
            h("textarea", { rows: 2, placeholder: "原文（OCR）", oninput: (e) => { item.original = e.target.value; } }, item.original || ""),
            h("textarea", { rows: 2, placeholder: "繁體中文翻譯", oninput: (e) => { item.translation = e.target.value; delete item.review; } }, item.translation || ""))))));
    };
    drawPanels();

    const speakerList = await speakerDatalist(workId, ctx);
    ctx.view(h("div", { class: "stack c2t-page" },
      speakerList,
      h("div", { class: "row" },
        h("h1", { class: "c2t-title grow" }, `${work.title}（${doneSet.size}/${pages.length} 頁已辨識）`),
        h("button", { class: "btn btn-sm", type: "button", disabled: idx <= 0, onclick: () => FE.go(`#/work/${encodeURIComponent(workId)}/proof?page=${pages[idx - 1].page}`) }, "← 上一頁"),
        pageSel,
        h("button", { class: "btn btn-sm", type: "button", disabled: idx < 0 || idx >= pages.length - 1, onclick: () => FE.go(`#/work/${encodeURIComponent(workId)}/proof?page=${pages[idx + 1].page}`) }, "下一頁 →")),
      h("div", { class: "row" },
        h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: () => startJob("/api/task/ocr", { work_id: workId, page: pageNo, force: true }) }, "辨識這一頁"),
        h("button", { class: "btn btn-sm", type: "button", onclick: savePage }, "儲存本頁修改"),
        h("span", { class: "grow" }),
        h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(workId)}/typeset?page=${pageNo}` }, "嵌字改圖 →"),
        h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(workId)}` }, "← 回作品總覽")),
      h("div", { class: "c2t-split" },
        h("div", { class: "c2t-img-pane" },
          h("a", { href: imgUrl, target: "_blank", rel: "noopener", title: "開原圖" },
            h("img", { src: imgUrl, alt: `第 ${pageNo} 頁` }))),
        panelsHost)));
  };

  /* ── 匯出頁 ── */
  PAGES["work/:id/export"] = async (ctx) => {
    const workId = decodeURIComponent(ctx.params.id);
    const wData = await FE.api(`/api/works/${encodeURIComponent(workId)}`, { signal: ctx.signal });
    const work = wData.work;
    ctx.crumbs([
      { label: "作品列表", href: "#/works" },
      { label: work.title, href: `#/work/${encodeURIComponent(workId)}` },
      { label: "匯出" },
    ]);

    const FORMATS = [
      ["script_md", "劇本 Markdown（相容 text2comics / t2vn）"],
      ["bilingual_md", "雙語對照 Markdown（繁中｜原文）"],
      ["novel_txt", "純文字小說草稿（.txt）"],
      ["json", "結構化 JSON（.json）"],
    ];
    let fmt = "script_md";
    const preview = h("textarea", { class: "c2t-export-pre", readonly: true });
    const dlLink = h("a", { class: "btn btn-primary btn-sm", download: "" }, "下載檔案");
    const fmtSel = h("select", { onchange: () => { fmt = fmtSel.value; loadPreview(); } },
      FORMATS.map(([k, lbl]) => h("option", { value: k }, lbl)));

    const loadPreview = async () => {
      dlLink.href = `/api/works/${encodeURIComponent(workId)}/export?format=${encodeURIComponent(fmt)}&download=true`;
      const res = await fetch(`/api/works/${encodeURIComponent(workId)}/export?format=${encodeURIComponent(fmt)}`, { signal: ctx.signal });
      preview.value = await res.text();
    };

    ctx.view(h("div", { class: "stack c2t-page" },
      h("div", { class: "row" },
        h("h1", { class: "c2t-title grow" }, `匯出：${work.title}`),
        h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(workId)}` }, "← 回到校對")),
      h("section", { class: "card stack" },
        h("div", { class: "row" },
          fmtSel,
          dlLink,
          h("a", { class: "btn btn-sm", href: `/api/works/${encodeURIComponent(workId)}/export/cbz`, download: "" }, "下載翻譯漫畫（.cbz）"),
          h("button", { class: "btn btn-sm", type: "button", onclick: async () => {
            await navigator.clipboard.writeText(preview.value);
            FE.toast("已複製到剪貼簿", "ok");
          } }, "複製全文")),
        preview)));
    await loadPreview();
  };

  /* ── 嵌字改圖頁（參考 t2c/letter.js：SVG 拖曳與縮放＋即時預覽） ── */
  PAGES["work/:id/typeset"] = async (ctx) => {
    const workId = decodeURIComponent(ctx.params.id);
    const wData = await FE.api(`/api/works/${encodeURIComponent(workId)}`, { signal: ctx.signal });
    const work = wData.work;
    const pages = work.pages || [];
    const doneSet = new Set(work.ocr_done_pages || []);
    const cleanSet = new Set(work.clean_done_pages || []);
    const pageKey = `c2t.page.${workId}`;
    let pageNo = Number(ctx.query.page || FE.store.get(pageKey, 1) || 1);
    if (!pages.some((p) => p.page === pageNo)) pageNo = pages.length ? pages[0].page : 1;
    FE.store.set(pageKey, pageNo);

    ctx.crumbs([
      { label: "作品列表", href: "#/works" },
      { label: work.title, href: `#/work/${encodeURIComponent(workId)}?page=${pageNo}` },
      { label: `嵌字改圖（第 ${pageNo} 頁）` },
    ]);

    const [ocrData, fontData] = await Promise.all([
      FE.api(`/api/works/${encodeURIComponent(workId)}/page/${pageNo}/ocr`, { signal: ctx.signal }),
      FE.api("/api/fonts", { signal: ctx.signal }).catch(() => ({ fonts: [{ id: "auto", label: "字體：依種類自動" }] })),
    ]);
    const fontChoices = (fontData && Array.isArray(fontData.fonts) && fontData.fonts.length)
      ? fontData.fonts : [{ id: "auto", label: "字體：依種類自動" }];
    const draft = {
      page: pageNo,
      scene: ocrData.scene || "",
      panels: JSON.parse(JSON.stringify(ocrData.panels || [])),
    };

    const flatItems = () => {
      const list = [];
      (draft.panels || []).forEach((p, pi) => {
        (p.items || []).forEach((it, ii) => {
          list.push({ id: `${pi}-${ii}`, pi, ii, slot: p.slot || pi + 1, item: it });
        });
      });
      return list;
    };

    let selId = (flatItems().find((x) => Array.isArray(x.item.bbox)) || flatItems()[0] || {}).id || null;
    let showGuides = FE.store.get("c2t.ts.guides", true) !== false;
    let viewMode = "typeset_clean"; // typeset_clean | typeset_orig | clean_only | orig_only
    let previewTimer = null;
    let previewSeq = 0;
    let blobUrl = null;
    const hasClean = cleanSet.has(pageNo);

    const origUrl = `/api/works/${encodeURIComponent(workId)}/page/${pageNo}/image`;
    const cleanUrl = `/api/works/${encodeURIComponent(workId)}/page/${pageNo}/clean`;
    const imgEl = h("img", { src: origUrl, alt: `第 ${pageNo} 頁嵌字預覽`, draggable: "false" });
    const overlay = svg("svg", { class: "c2t-ts-svg", viewBox: "0 0 1000 1000", preserveAspectRatio: "none" });
    const statusEl = h("span", { class: "muted c2t-small" }, "");
    const listHost = h("div", { class: "stack c2t-tight" });

    /* 文字框卡片：常用欄位常駐，其餘收在「⋯ 進階」；展開狀態記在本機 */
    const advKey = `c2t.ts.adv.${workId}.${pageNo}`;
    const advOpen = new Set(FE.store.get(advKey, []) || []);
    const toggleAdvId = (id) => {
      if (advOpen.has(id)) advOpen.delete(id); else advOpen.add(id);
      FE.store.set(advKey, [...advOpen]);
    };
    const autoGrow = (el) => {
      if (!el || !el.isConnected) return;
      el.style.height = "auto";
      el.style.height = `${Math.min(320, el.scrollHeight + 2)}px`;
    };
    const BG_LABEL = {
      ellipse: "取色橢圓", rect: "取色矩形", white_ellipse: "白橢圓", white_rect: "白矩形",
      bubble: "白底黑邊", box: "白底方框", outline: "描邊", none: "透明無底",
    };
    const advMarks = (it, fonts) => {
      const lay = it.layout || {};
      const out = [];
      if (lay.scale && Number(lay.scale) !== 1) out.push(`字級 ×${Number(lay.scale).toFixed(2)}`);
      if (Number(lay.angle || 0)) out.push(`旋轉 ${Number(lay.angle)}°`);
      if (lay.vertical === true) out.push("直排");
      if (lay.vertical === false) out.push("橫排");
      if (lay.bg && lay.bg !== "auto" && lay.bg !== "none") out.push(BG_LABEL[lay.bg] || lay.bg);  // 透明無底是擦字後的常態，不標
      if (lay.font && lay.font !== "auto") {
        const f = (fonts || []).find((x) => x.id === lay.font);
        out.push(f ? f.label.replace(/^字體：/, "") : lay.font);
      }
      if (lay.fg === "white") out.push("白字");
      if (lay.fg === "black") out.push("黑字");
      if (lay.skip) out.push("略過不貼");
      return out;
    };
    const scrollToCard = (id) => {
      requestAnimationFrame(() => {
        const el = listHost.querySelector(`[data-item="${id}"]`);
        if (el) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
      });
    };

    ctx.signal.addEventListener("abort", () => {
      clearTimeout(previewTimer);
      if (blobUrl) { URL.revokeObjectURL(blobUrl); blobUrl = null; }
    });

    const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, Math.round(v)));

    const svgCoords = (ev) => {
      const rect = overlay.getBoundingClientRect();
      const x = ((ev.clientX - rect.left) / Math.max(rect.width, 1)) * 1000;
      const y = ((ev.clientY - rect.top) / Math.max(rect.height, 1)) * 1000;
      return [x, y];
    };

    const refreshPreview = async () => {
      if (viewMode === "orig_only") {
        imgEl.src = origUrl;
        statusEl.textContent = "對照原圖中";
        return;
      }
      if (viewMode === "clean_only") {
        if (!hasClean) {
          imgEl.src = origUrl;
          statusEl.textContent = "本頁尚未產生無痕底圖（請先按「CTD＋LaMa 無痕擦字」）";
          return;
        }
        imgEl.src = `${cleanUrl}?t=${Date.now()}`;
        statusEl.textContent = "檢視 LaMa 無痕擦字底圖";
        return;
      }
      const useClean = viewMode === "typeset_clean";
      const seq = ++previewSeq;
      statusEl.textContent = "渲染預覽中…";
      try {
        const res = await fetch(`/api/works/${encodeURIComponent(workId)}/page/${pageNo}/typeset/preview?use_clean=${useClean ? "true" : "false"}`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-FE-Token": feToken() },
          body: JSON.stringify(draft),
          signal: ctx.signal,
        });
        if (!res.ok) throw new Error(`預覽失敗（HTTP ${res.status}）`);
        const blob = await res.blob();
        if (seq !== previewSeq || !ctx.active()) return;
        const nextUrl = URL.createObjectURL(blob);
        imgEl.src = nextUrl;
        if (blobUrl) URL.revokeObjectURL(blobUrl);
        blobUrl = nextUrl;
        statusEl.textContent = (useClean && hasClean) ? "預覽已更新（無痕擦字底圖）" : "預覽已更新（原圖底圖）";
      } catch (err) {
        if (err && err.name === "AbortError") return;
        statusEl.textContent = "預覽失敗";
        FE.fail(err);
      }
    };

    /* 復原／重做：每次編輯後 400ms 存一份快照（連續打字或拖曳只算一步），最多 100 步，換頁即清空 */
    const HISTORY_MAX = 100;
    const snap = () => JSON.stringify(draft.panels || []);
    const history = [snap()];
    let histPos = 0;
    let histTimer = null;
    const undoBtn = h("button", { class: "btn btn-sm", type: "button", title: "復原（Ctrl+Z）", disabled: true, onclick: () => undo() }, "↶ 復原");
    const redoBtn = h("button", { class: "btn btn-sm", type: "button", title: "重做（Ctrl+Shift+Z／Ctrl+Y）", disabled: true, onclick: () => redo() }, "↷ 重做");
    const syncHistBtns = () => {
      undoBtn.disabled = histPos <= 0 && !histTimer;
      redoBtn.disabled = histPos >= history.length - 1;
    };
    const commitHistory = () => {
      clearTimeout(histTimer);
      histTimer = null;
      const cur = snap();
      if (cur !== history[histPos]) {
        history.splice(histPos + 1);
        history.push(cur);
        if (history.length > HISTORY_MAX + 1) history.shift();
        histPos = history.length - 1;
      }
      syncHistBtns();
    };
    const restoreHistory = (pos) => {
      histPos = pos;
      draft.panels = JSON.parse(history[histPos]);
      const ids = flatItems().map((x) => x.id);
      if (!ids.includes(selId)) selId = ids[0] || null;
      FE.dirty.set(true);
      drawOverlay();
      drawList();
      clearTimeout(previewTimer);
      previewTimer = setTimeout(refreshPreview, 150);
      syncHistBtns();
    };
    const undo = () => {
      commitHistory();
      if (histPos > 0) restoreHistory(histPos - 1);
    };
    const redo = () => {
      commitHistory();
      if (histPos < history.length - 1) restoreHistory(histPos + 1);
    };
    const onHistKey = (e) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "TEXTAREA" || tag === "INPUT") return; // 文字欄位保留瀏覽器原生的逐字復原
      const k = e.key.toLowerCase();
      if (k === "z" && !e.shiftKey) { e.preventDefault(); undo(); }
      else if ((k === "z" && e.shiftKey) || k === "y") { e.preventDefault(); redo(); }
    };
    document.addEventListener("keydown", onHistKey);
    ctx.signal.addEventListener("abort", () => {
      document.removeEventListener("keydown", onHistKey);
      clearTimeout(histTimer);
    });

    const schedulePreview = () => {
      FE.dirty.set(true);
      clearTimeout(previewTimer);
      previewTimer = setTimeout(refreshPreview, 150);
      clearTimeout(histTimer);
      histTimer = setTimeout(commitHistory, 400);
      syncHistBtns();
    };

    const startDrag = (ev, entry, mode) => {
      ev.preventDefault();
      ev.stopPropagation();
      selId = entry.id;
      const b = entry.item.bbox;
      if (!b) return;
      const [sx, sy] = svgCoords(ev);
      const init = b.slice();
      const initAngle = Number((entry.item.layout || {}).angle || 0);
      const bw = init[3] - init[1];
      const bh = init[2] - init[0];
      const centerX = (init[1] + init[3]) / 2;
      const centerY = (init[0] + init[2]) / 2;
      drawOverlay();
      drawList();

      const onMove = (me) => {
        const [cx, cy] = svgCoords(me);
        if (mode === "rotate") {
          const deg = Math.round((Math.atan2(cy - centerY, cx - centerX) * 180) / Math.PI + 90);
          const norm = ((deg + 180) % 360 + 360) % 360 - 180;
          ensureLayout(entry.item).angle = norm;
          drawOverlay();
          return;
        }
        const dx = cx - sx;
        const dy = cy - sy;
        if (mode === "move") {
          const x0 = clamp(init[1] + dx, 0, 1000 - bw);
          const y0 = clamp(init[0] + dy, 0, 1000 - bh);
          entry.item.bbox = [y0, x0, y0 + bh, x0 + bw];
        } else {
          const x1 = clamp(init[3] + dx, init[1] + 24, 1000);
          const y1 = clamp(init[2] + dy, init[0] + 24, 1000);
          entry.item.bbox = [init[0], init[1], y1, x1];
        }
        drawOverlay();
      };
      const onUp = () => {
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        drawList();
        scrollToCard(entry.id);
        const moved = JSON.stringify(entry.item.bbox) !== JSON.stringify(init)
          || Number((entry.item.layout || {}).angle || 0) !== initAngle;
        if (moved) schedulePreview();
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    };

    const drawOverlay = () => {
      if (!showGuides) {
        overlay.replaceChildren();
        return;
      }
      const nodes = [];
      flatItems().forEach((entry, idx) => {
        const b = entry.item.bbox;
        if (!Array.isArray(b) || b.length !== 4) return;
        const [y0, x0, y1, x1] = b;
        const cx = (x0 + x1) / 2;
        const cy = (y0 + y1) / 2;
        const angle = (entry.item.layout && Number(entry.item.layout.angle)) || 0;
        const isSel = entry.id === selId;
        const isSkip = !!(entry.item.layout && entry.item.layout.skip);
        const isMask = entry.item.kind === "mask";

        const g = svg("g", angle ? { transform: `rotate(${angle} ${cx} ${cy})` } : {});
        const rect = svg("rect", {
          x: x0, y: y0, width: Math.max(1, x1 - x0), height: Math.max(1, y1 - y0),
          class: ["c2t-ts-box", isSel && "is-sel", isSkip && "is-skip"].filter(Boolean).join(" "),
        });
        rect.addEventListener("pointerdown", (e) => startDrag(e, entry, "move"));
        g.append(rect);

        const badge = svg("rect", {
          x: x0, y: Math.max(0, y0 - 26), width: 34, height: 26, rx: 4,
          fill: isSel ? "#1f6feb" : (isSkip ? "#777" : (isMask ? "#555" : "#9a3b26")),
        });
        const label = svg("text", { x: x0 + 17, y: Math.max(19, y0 - 7), "text-anchor": "middle", class: "c2t-ts-tag" }, String(idx + 1));
        g.append(badge, label);

        if (isSel) {
          const handle = svg("rect", {
            x: x1 - 14, y: y1 - 14, width: 20, height: 20, rx: 3,
            class: "c2t-ts-handle",
          });
          handle.addEventListener("pointerdown", (e) => startDrag(e, entry, "resize"));
          const stemY = Math.max(14, y0 - 34);
          const rotLine = svg("line", { x1: cx, y1: y0, x2: cx, y2: stemY, stroke: "#1f6feb", "stroke-width": 2, "vector-effect": "non-scaling-stroke" });
          const rotHandle = svg("circle", {
            cx, cy: stemY, r: 10, fill: "#1f6feb", stroke: "#fff", "stroke-width": 2,
            style: "cursor:grab", "vector-effect": "non-scaling-stroke",
          });
          rotHandle.addEventListener("pointerdown", (e) => startDrag(e, entry, "rotate"));
          g.append(rotLine, rotHandle, handle);
        }
        nodes.push(g);
      });
      overlay.replaceChildren(...nodes);
    };

    const ensureLayout = (item) => {
      if (!item.layout || typeof item.layout !== "object") item.layout = {};
      return item.layout;
    };

    const ensurePanel = () => {
      if (!draft.panels.length) draft.panels.push({ slot: 1, scene: "", items: [] });
      return draft.panels[draft.panels.length - 1];
    };

    const addCustomItem = (kind) => {
      const panel = ensurePanel();
      panel.items = panel.items || [];
      const count = flatItems().length;
      const offset = (count % 6) * 35;
      const item = kind === "mask"
        ? { kind: "mask", speaker: "", original: "", translation: "", bbox: [150 + offset, 320 + offset, 290 + offset, 500 + offset], layout: { bg: "white_ellipse" } }
        : { kind: "speech", speaker: "", original: "", translation: "新台詞", bbox: [150 + offset, 320 + offset, 330 + offset, 480 + offset], layout: { bg: "bubble" } };
      panel.items.push(item);
      const pi = draft.panels.length - 1;
      const ii = panel.items.length - 1;
      selId = `${pi}-${ii}`;
      drawOverlay();
      drawList();
      schedulePreview();
    };

    const moveItem = (flatIdx, delta) => {
      const items = flatItems();
      const targetIdx = flatIdx + delta;
      if (targetIdx < 0 || targetIdx >= items.length) return;
      const a = items[flatIdx];
      const b = items[targetIdx];
      draft.panels[a.pi].items[a.ii] = b.item;
      draft.panels[b.pi].items[b.ii] = a.item;
      selId = `${b.pi}-${b.ii}`;
      drawOverlay();
      drawList();
      schedulePreview();
    };

    const removeItem = (entry) => {
      draft.panels[entry.pi].items.splice(entry.ii, 1);
      const next = flatItems()[0];
      selId = next ? next.id : null;
      drawOverlay();
      drawList();
      schedulePreview();
    };

    const splitTextSmart = (text) => {
      const s = String(text || "").trim();
      if (s.length < 2) return [s, ""];
      const mid = Math.floor(s.length / 2);
      const punct = /[…⋯。！？，、\n]/;
      let best = -1;
      let bestDist = 1e9;
      for (let i = 1; i < s.length - 1; i += 1) {
        if (punct.test(s[i])) {
          const d = Math.abs(i - mid);
          if (d < bestDist) { bestDist = d; best = i + 1; }
        }
      }
      const cut = best > 0 ? best : mid;
      return [s.slice(0, cut).trim(), s.slice(cut).trim()];
    };

    const splitItem = (entry) => {
      const it = entry.item;
      const b = it.bbox;
      if (!Array.isArray(b) || b.length !== 4) return;
      const [y0, x0, y1, x1] = b;
      const bw = x1 - x0;
      const bh = y1 - y0;
      const rtl = work.reading !== "ltr";
      let b1, b2;
      if (bh >= bw * 1.1) {
        // 連體雙球／縱長對話框：拆成上下兩半並依閱讀方向微錯位
        const ym = Math.round((y0 + y1) / 2);
        const shift = Math.round(bw * 0.14);
        b1 = rtl ? [y0, Math.min(x1 - 24, x0 + shift), ym, x1] : [y0, x0, ym, Math.max(x0 + 24, x1 - shift)];
        b2 = rtl ? [ym, x0, y1, Math.max(x0 + 24, x1 - shift)] : [ym, Math.min(x1 - 24, x0 + shift), y1, x1];
      } else {
        const xm = Math.round((x0 + x1) / 2);
        b1 = rtl ? [y0, xm, y1, x1] : [y0, x0, y1, xm];
        b2 = rtl ? [y0, x0, y1, xm] : [y0, xm, y1, x1];
      }
      const [t1, t2] = splitTextSmart(it.translation);
      const [o1, o2] = splitTextSmart(it.original);
      it.bbox = b1;
      it.translation = t1;
      it.original = o1;
      const clone = {
        kind: it.kind,
        speaker: it.speaker || "",
        original: o2,
        translation: t2,
        bbox: b2,
        layout: it.layout ? JSON.parse(JSON.stringify(it.layout)) : {},
      };
      draft.panels[entry.pi].items.splice(entry.ii + 1, 0, clone);
      selId = `${entry.pi}-${entry.ii + 1}`;
      drawOverlay();
      drawList();
      schedulePreview();
      FE.toast("已拆分為兩個獨立框，可直接拖曳調整位置", "ok");
    };

    const drawList = () => {
      const items = flatItems();
      if (!items.length) {
        listHost.replaceChildren(h("div", { class: "card stack" },
          h("p", { class: "muted" }, "本頁尚無文字或遮罩框。可點上方「重新辨識（含座標）」，或按「＋ 純白遮罩框」／「＋ 文字框」手動加入。")));
        return;
      }
      const noBoxCount = items.filter((x) => !Array.isArray(x.item.bbox)).length;
      listHost.replaceChildren(...[
        noBoxCount ? h("div", { class: "alert alert-warn c2t-small" },
          `本頁有 ${noBoxCount} 則台詞缺少座標（可能是舊版辨識）。可按「重新辨識（含座標）」自動偵測，或點下方「＋ 放上畫面」手動拖曳位置。`) : null,
        ...items.map((entry, idx) => {
          const it = entry.item;
          const lay = it.layout || {};
          const isSel = entry.id === selId;
          const hasBox = Array.isArray(it.bbox) && it.bbox.length === 4;
          const scaleVal = lay.scale || 1.0;
          const angleVal = Number(lay.angle || 0);
          const dirVal = lay.vertical === true ? "v" : (lay.vertical === false ? "h" : "auto");
          const bgVal = lay.bg || "auto";
          const fgVal = lay.fg || "auto";
          const fontVal = lay.font || "auto";
          const isOpen = advOpen.has(entry.id);
          const marks = advMarks(it, fontChoices);
          const toggleAdv = (e) => {
            e.stopPropagation();
            toggleAdvId(entry.id);
            drawList();
          };

          const ta = it.kind !== "mask"
            ? h("textarea", {
                rows: 2,
                class: "c2t-ts-text",
                placeholder: "譯文（修改後即時更新預覽）",
                oninput: (e) => { it.translation = e.target.value; delete it.review; autoGrow(e.target); schedulePreview(); },
              }, it.translation || "")
            : null;
          if (ta) requestAnimationFrame(() => autoGrow(ta));

          return h("div", {
            class: ["c2t-panel-card stack c2t-tight", isSel && "c2t-ts-card-sel"].filter(Boolean).join(" "),
            "data-item": entry.id,
            onclick: () => { if (selId !== entry.id) { selId = entry.id; drawOverlay(); drawList(); } },
          },
            h("div", { class: "row c2t-tight c2t-ts-head" },
              h("b", {}, `#${idx + 1}`),
              h("select", {
                "aria-label": "種類",
                class: "c2t-ts-kind",
                onclick: (e) => e.stopPropagation(),
                onchange: (e) => {
                  it.kind = e.target.value;
                  drawOverlay();
                  drawList();
                  schedulePreview();
                },
              }, KINDS.map(([k, lbl]) => h("option", { value: k, selected: it.kind === k }, lbl))),
              it.kind !== "mask" ? h("input", {
                type: "text",
                list: "c2t-speakers",
                value: it.speaker || "",
                placeholder: "說話者",
                "aria-label": "說話者",
                class: "c2t-ts-speaker",
                onclick: (e) => e.stopPropagation(),
                oninput: (e) => { it.speaker = e.target.value; FE.dirty.set(true); clearTimeout(histTimer); histTimer = setTimeout(commitHistory, 400); syncHistBtns(); },
              }) : null,
              h("span", { class: "grow" }),
              h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "上移順序（往底層）", disabled: idx === 0, onclick: (e) => { e.stopPropagation(); moveItem(idx, -1); } }, "↑"),
              h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "下移順序（往頂層）", disabled: idx === items.length - 1, onclick: (e) => { e.stopPropagation(); moveItem(idx, 1); } }, "↓"),
              hasBox && it.kind !== "mask"
                ? h("button", {
                    class: "btn btn-sm btn-ghost",
                    type: "button",
                    title: "將連體或變形對話框拆成兩個獨立框",
                    onclick: (e) => { e.stopPropagation(); splitItem(entry); },
                  }, "✂ 拆框") : null,
              !hasBox
                ? h("button", {
                    class: "btn btn-sm btn-primary",
                    type: "button",
                    onclick: (e) => {
                      e.stopPropagation();
                      const offset = (idx % 5) * 40;
                      it.bbox = [120 + offset, 350 + (idx % 3) * 60, 300 + offset, 520 + (idx % 3) * 60];
                      selId = entry.id;
                      drawOverlay();
                      drawList();
                      schedulePreview();
                    },
                  }, "＋ 放上畫面") : null,
              h("button", {
                class: ["btn btn-sm btn-ghost", isOpen && "is-on"].filter(Boolean).join(" "),
                type: "button",
                title: isOpen ? "收起進階設定" : "展開進階設定（字級、旋轉、排向、底色、字體、字色…）",
                "aria-expanded": isOpen ? "true" : "false",
                onclick: toggleAdv,
              }, isOpen ? "▴ 收起" : "⋯ 進階")),
            ta || h("div", { class: "muted c2t-small" }, "純白遮罩框（遮蓋原圖殘字用；用 ↑↓ 可調到文字框下方）"),
            (!isOpen && marks.length)
              ? h("div", { class: "row c2t-tight c2t-ts-marks", onclick: toggleAdv, title: "這個框改過的進階設定，點一下展開" },
                  ...marks.map((m) => h("span", { class: "c2t-chip" }, m)))
              : null,
            isOpen ? h("div", { class: "row c2t-tight c2t-ts-adv", style: "flex-wrap:wrap" },
              it.kind !== "mask" ? h("label", { class: "row c2t-tight c2t-small" }, `字級 ×${Number(scaleVal).toFixed(2)}`,
                h("input", {
                  type: "range", min: "0.5", max: "2.0", step: "0.05", value: String(scaleVal), style: "width:82px",
                  oninput: (e) => {
                    const v = Number(e.target.value);
                    const l = ensureLayout(it);
                    if (v === 1) delete l.scale; else l.scale = v;
                    e.target.previousSibling.textContent = `字級 ×${v.toFixed(2)}`;
                    schedulePreview();
                  },
                }),
                scaleVal !== 1 ? h("button", {
                  class: "btn btn-sm btn-ghost", type: "button", title: "字級回到自動（×1）",
                  onclick: (e) => { e.stopPropagation(); delete ensureLayout(it).scale; drawList(); schedulePreview(); },
                }, "×1") : null) : null,
              h("label", { class: "row c2t-tight c2t-small" }, `旋轉 ${angleVal}°`,
                h("input", {
                  type: "range", min: "-180", max: "180", step: "1", value: String(angleVal), style: "width:88px",
                  oninput: (e) => {
                    const v = Number(e.target.value);
                    const l = ensureLayout(it);
                    if (v === 0) delete l.angle; else l.angle = v;
                    e.target.previousSibling.textContent = `旋轉 ${v}°`;
                    drawOverlay();
                    schedulePreview();
                  },
                }),
                angleVal ? h("button", {
                  class: "btn btn-sm btn-ghost", type: "button",
                  onclick: (e) => { e.stopPropagation(); delete ensureLayout(it).angle; drawOverlay(); drawList(); schedulePreview(); },
                }, "0°") : null),
              it.kind !== "mask" ? h("select", {
                "aria-label": "排向",
                onchange: (e) => {
                  const l = ensureLayout(it);
                  if (e.target.value === "auto") delete l.vertical;
                  else l.vertical = e.target.value === "v";
                  schedulePreview();
                },
              },
                h("option", { value: "auto", selected: dirVal === "auto" }, "排向：自動"),
                h("option", { value: "v", selected: dirVal === "v" }, "直排"),
                h("option", { value: "h", selected: dirVal === "h" }, "橫排")) : null,
              h("select", {
                "aria-label": "框與底色",
                onchange: (e) => {
                  const l = ensureLayout(it);
                  if (e.target.value === "auto") delete l.bg;
                  else l.bg = e.target.value;
                  schedulePreview();
                },
              },
                h("option", { value: "auto", selected: bgVal === "auto" }, "底色：自動"),
                h("option", { value: "ellipse", selected: bgVal === "ellipse" }, "自動取色橢圓"),
                h("option", { value: "rect", selected: bgVal === "rect" }, "自動取色矩形"),
                h("option", { value: "white_ellipse", selected: bgVal === "white_ellipse" }, "純白橢圓"),
                h("option", { value: "white_rect", selected: bgVal === "white_rect" }, "純白矩形"),
                h("option", { value: "bubble", selected: bgVal === "bubble" }, "白底黑邊對話框"),
                h("option", { value: "box", selected: bgVal === "box" }, "白底黑邊方框"),
                h("option", { value: "outline", selected: bgVal === "outline" }, "描邊不塗底"),
                h("option", { value: "none", selected: bgVal === "none" }, "透明無底")),
              it.kind !== "mask" ? h("select", {
                "aria-label": "字體",
                onchange: (e) => {
                  const l = ensureLayout(it);
                  if (e.target.value === "auto") delete l.font;
                  else l.font = e.target.value;
                  schedulePreview();
                },
              }, fontChoices.map((f) => h("option", { value: f.id, selected: fontVal === f.id }, f.label))) : null,
              it.kind !== "mask" ? h("select", {
                "aria-label": "字色",
                onchange: (e) => {
                  const l = ensureLayout(it);
                  if (e.target.value === "auto") delete l.fg;
                  else l.fg = e.target.value;
                  schedulePreview();
                },
              },
                h("option", { value: "auto", selected: fgVal === "auto" }, "字色：自動"),
                h("option", { value: "black", selected: fgVal === "black" }, "黑字"),
                h("option", { value: "white", selected: fgVal === "white" }, "白字")) : null,
              hasBox ? h("label", { class: "row c2t-tight c2t-small" },
                h("input", {
                  type: "checkbox", checked: !!lay.skip,
                  onchange: (e) => { ensureLayout(it).skip = e.target.checked; drawOverlay(); schedulePreview(); },
                }), "略過不貼") : null,
              hasBox ? h("button", {
                class: "btn btn-sm btn-ghost",
                type: "button",
                onclick: (e) => { e.stopPropagation(); delete it.bbox; drawOverlay(); drawList(); schedulePreview(); },
              }, "移出畫面") : null,
              h("button", { class: "btn btn-sm btn-ghost c2t-danger", type: "button", onclick: (e) => { e.stopPropagation(); removeItem(entry); } }, "刪除")) : null);
        }),
      ].filter(Boolean));
    };

    const saveTypeset = async () => {
      try {
        const useClean = viewMode !== "typeset_orig";
        await FE.api(`/api/works/${encodeURIComponent(workId)}/page/${pageNo}/typeset/save?use_clean=${useClean ? "true" : "false"}`, { body: draft, signal: ctx.signal });
        FE.dirty.set(false);
        FE.toast(`第 ${pageNo} 頁嵌字設定與成品圖已存檔`, "ok");
      } catch (err) {
        FE.fail(err);
      }
    };

    const convertPage = async (mode, label) => {
      try {
        await FE.api(`/api/works/${encodeURIComponent(workId)}/page/${pageNo}/ocr`, { body: draft, signal: ctx.signal });
        await FE.api(`/api/works/${encodeURIComponent(workId)}/convert_chinese`, { body: { mode, page: pageNo }, signal: ctx.signal });
        FE.dirty.set(false);
        FE.toast(`第 ${pageNo} 頁已轉為${label}`, "ok");
        FE.route();
      } catch (err) {
        FE.fail(err);
      }
    };

    const pageSel = h("select", { "aria-label": "切換頁碼", onchange: () => {
      FE.go(`#/work/${encodeURIComponent(workId)}/typeset?page=${pageSel.value}`);
    } }, pages.map((p) => h("option", { value: String(p.page), selected: p.page === pageNo },
      `第 ${p.page} 頁${doneSet.has(p.page) ? " ✓" : ""}${cleanSet.has(p.page) ? " ✦" : ""}`)));
    const idx = pages.findIndex((p) => p.page === pageNo);
    const goPage = (delta) => {
      const target = pages[idx + delta];
      if (target) FE.go(`#/work/${encodeURIComponent(workId)}/typeset?page=${target.page}`);
    };
    const onPageKey = (e) => {
      if (e.key !== "PageUp" && e.key !== "PageDown") return;
      if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT") return;
      e.preventDefault();
      goPage(e.key === "PageUp" ? -1 : 1);
    };
    document.addEventListener("keydown", onPageKey);
    ctx.signal.addEventListener("abort", () => document.removeEventListener("keydown", onPageKey));

    const viewSel = h("select", {
      "aria-label": "預覽模式",
      onchange: (e) => { viewMode = e.target.value; refreshPreview(); },
    },
      h("option", { value: "typeset_clean", selected: true }, hasClean ? "嵌字預覽（無痕擦字底圖 ✦）" : "嵌字預覽（自動）"),
      h("option", { value: "typeset_orig" }, "嵌字預覽（原圖底圖）"),
      h("option", { value: "clean_only", disabled: !hasClean }, hasClean ? "只看 LaMa 無痕擦字底圖" : "只看無痕底圖（未產生）"),
      h("option", { value: "orig_only" }, "對照原圖"));

    const speakerList = await speakerDatalist(workId, ctx);
    ctx.view(h("div", { class: "stack c2t-page" },
      speakerList,
      h("h1", { class: "c2t-title" }, `嵌字改圖：${work.title}`),
      h("div", { class: "row c2t-tight", style: "flex-wrap:wrap" },
        h("button", { class: "btn btn-sm", type: "button", title: "上一頁（PageUp）", disabled: idx <= 0, onclick: () => goPage(-1) }, "← 上一頁"),
        h("button", { class: "btn btn-sm", type: "button", title: "下一頁（PageDown）", disabled: idx < 0 || idx >= pages.length - 1, onclick: () => goPage(1) }, "下一頁 →"),
        h("span", { class: "muted c2t-small" }, `第 ${pageNo} 頁／共 ${pages.length} 頁（可用 PageUp／PageDown 換頁）`)),
      pageSel,
      h("div", { class: "row", style: "flex-wrap:wrap" },
        h("button", { class: "btn btn-sm c2t-btn-step", type: "button", onclick: () => startJob("/api/task/ocr", { work_id: workId, page: pageNo, force: true }) }, "1. 辨識本頁"),
        h("button", { class: "btn btn-sm c2t-btn-step", type: "button", onclick: () => startJob("/api/task/clean", { work_id: workId, page: pageNo, force: true, align_ocr: true }) }, "2. 本頁無痕擦字"),
        h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: saveTypeset }, "3. 儲存本頁嵌字"),
        undoBtn,
        redoBtn,
        h("button", { class: "btn btn-sm", type: "button", onclick: () => addCustomItem("mask") }, "＋ 純白遮罩框"),
        h("button", { class: "btn btn-sm", type: "button", onclick: () => addCustomItem("speech") }, "＋ 文字框"),
        h("button", { class: "btn btn-sm", type: "button", onclick: () => convertPage("tw", "繁體中文") }, "轉繁中"),
        h("button", { class: "btn btn-sm", type: "button", onclick: () => convertPage("sc", "簡體中文") }, "轉簡中"),
        viewSel,
        h("label", { class: "row c2t-tight c2t-small" },
          h("input", { type: "checkbox", checked: showGuides, onchange: (e) => { showGuides = e.target.checked; FE.store.set("c2t.ts.guides", showGuides); drawOverlay(); } }), "顯示框線"),
        statusEl,
        h("span", { class: "grow" }),
        h("a", { class: "btn btn-sm", href: `/api/works/${encodeURIComponent(workId)}/page/${pageNo}/typeset`, download: `${workId}_p${String(pageNo).padStart(3, "0")}.png` }, "下載本頁 PNG"),
        h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(workId)}/proof?page=${pageNo}` }, "文字校對"),
        h("a", { class: "btn btn-sm", href: `#/work/${encodeURIComponent(workId)}` }, "← 回作品總覽")),
      h("div", { class: "c2t-split" },
        h("div", { class: "c2t-img-pane" },
          h("div", { class: "c2t-ts-stage" }, imgEl, overlay)),
        listHost)));

    drawOverlay();
    drawList();
    await refreshPreview();
  };

  /* ── 設定頁 ── */
  PAGES.settings = async (ctx) => {
    ctx.crumbs([{ label: "設定" }]);
    const [data, vstat, lstat] = await Promise.all([
      FE.api("/api/settings", { signal: ctx.signal }),
      FE.api("/api/vision/models", { signal: ctx.signal }),
      FE.api("/api/llama/status", { signal: ctx.signal }),
    ]);
    const draft = JSON.parse(JSON.stringify(data.settings || {}));
    draft.providers = Array.isArray(draft.providers) ? draft.providers : [];
    draft.ocr = draft.ocr || {};
    draft.llama = Object.assign({
      server_bin: "",
      model_path: "",
      host: "127.0.0.1",
      port: 8080,
      args: "-ngl 99 -c 8192 -fa on -np 1",
      auto_start: true,
    }, draft.llama || {});
    draft.magi = Object.assign({ python: "", threads: 0, similarity: 0.72 }, draft.magi || {});

    const defSel = h("select", { onchange: (e) => { draft.default_provider = e.target.value; } },
      draft.providers.map((p) => h("option", { value: p.id, selected: p.id === draft.default_provider }, `${p.name || p.id}（${p.id}）`)));

    const save = async () => {
      try {
        await FE.api("/api/settings", { body: { settings: draft }, signal: ctx.signal });
        FE.toast("設定已儲存", "ok");
        FE.route();
      } catch (err) {
        FE.fail(err);
      }
    };

    const probe = async (p, modelIn, modelsBox) => {
      try {
        const res = await FE.api("/api/llm/probe", { body: { provider: p.id, base_url: p.base_url }, signal: ctx.signal });
        FE.toast(res.ok ? `連線成功（${res.count} 個模型，${res.ms}ms）` : `連線失敗：${res.message}`, res.ok ? "ok" : "err");
        if (modelsBox) {
          if (res.ok && Array.isArray(res.models) && res.models.length) {
            modelsBox.replaceChildren(
              h("span", { class: "muted c2t-small" }, "可用模型（點選填入）："),
              ...res.models.map((m) => h("button", {
                class: "btn btn-sm",
                type: "button",
                onclick: () => {
                  p.model = m;
                  if (modelIn) modelIn.value = m;
                  FE.toast(`已填入模型：${m}（記得按右上角「儲存設定」）`, "info");
                },
              }, m)));
          } else {
            modelsBox.replaceChildren();
          }
        }
      } catch (err) {
        FE.fail(err);
      }
    };

    const storeKey = async (pid, secret) => {
      const val = String(secret || "").trim();
      if (!val) { FE.toast("請先輸入 API 金鑰", "warn"); return; }
      try {
        const res = await FE.api("/api/llm/key", { body: { provider: pid, secret: val }, signal: ctx.signal });
        const where = res.storage === "keyring" ? "系統金鑰庫" : "專案 .env（不進版控）";
        FE.toast(`金鑰已存入${where}`, "ok");
        FE.route();
      } catch (err) {
        FE.fail(err);
      }
    };

    const keyLabel = (p, ks) => {
      if (!p.key_env) return "本機免金鑰";
      if (ks.source === "env") return "✓ 已有金鑰（環境變數）";
      if (ks.source === "dotenv") return "✓ 已有金鑰（.env）";
      if (ks.source === "keyring") return "✓ 已有金鑰（系統金鑰庫）";
      if (ks.env_set || ks.keyring) return "✓ 已有金鑰";
      return `⚠ 缺少 ${p.key_env}`;
    };

    const llamaBinIn = h("input", {
      type: "text", class: "grow", spellcheck: "false",
      value: draft.llama.server_bin || "",
      placeholder: "例如 C:\\llama.cpp\\llama-server.exe（每位使用者依實際安裝位置填寫）",
      oninput: (e) => { draft.llama.server_bin = e.target.value.trim(); },
    });
    const llamaModelIn = h("input", {
      type: "text", class: "grow", spellcheck: "false",
      value: draft.llama.model_path || "",
      placeholder: "留空自動使用內建預設模型：models/sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf",
      oninput: (e) => { draft.llama.model_path = e.target.value.trim(); },
    });
    const pickFileInto = async (inputEl, title, onPick) => {
      try {
        const picked = await FE.filepicker.open({ title, dirsOnly: false, start: inputEl.value.trim() });
        if (picked) { inputEl.value = picked; onPick(picked); }
      } catch (err) {
        FE.fail(err);
      }
    };
    const startLlama = async () => {
      try {
        await FE.api("/api/settings", { body: { settings: draft }, signal: ctx.signal });
        FE.toast("正在啟動 llama-server（載入模型需要數秒）…", "info");
        await FE.api("/api/llama/start", { body: {}, signal: ctx.signal });
        FE.toast("llama-server 已啟動就緒", "ok");
        FE.route();
      } catch (err) {
        FE.fail(err);
      }
    };
    const stopLlama = async () => {
      try {
        await FE.api("/api/llama/stop", { body: {}, signal: ctx.signal });
        FE.toast("已停止由本工具啟動的 llama-server", "ok");
        FE.route();
      } catch (err) {
        FE.fail(err);
      }
    };

    /* 每個區塊可摺疊：標題列直接顯示狀態；有問題（⚠）的區塊預設展開，其餘收起，展開狀態記在本機 */
    const foldState = FE.store.get("c2t.settings.open", {}) || {};
    const fold = (key, cls, title, status, warn, ...children) => {
      const el = h("details", { class: `${cls} c2t-fold` },
        h("summary", {},
          h("h2", { class: "card-title" }, title),
          h("span", { class: warn ? "c2t-small c2t-warn" : "muted c2t-small" }, status)),
        h("div", { class: "stack" }, ...children));
      el.open = key in foldState ? !!foldState[key] : !!warn;
      el.addEventListener("toggle", () => {
        foldState[key] = el.open;
        FE.store.set("c2t.settings.open", foldState);
      });
      return el;
    };
    /* Magi v2 說話者辨識：檢查 torch 環境要幾秒，先畫外框，狀態回來再補 */
    const magiStatus = h("span", { class: "muted c2t-small" }, "檢查中…");
    const magiBody = h("div", { class: "stack c2t-tight" }, h("div", { class: "muted c2t-small" }, "正在檢查 Magi 模型與 Python 環境…"));
    const magiPyIn = h("input", {
      type: "text", class: "grow", spellcheck: "false",
      value: draft.magi.python || "",
      placeholder: "留空＝自動使用 models/magi-venv（按下方「建立執行環境」）；也可指定已裝 torch 的 python.exe",
      oninput: (e) => { draft.magi.python = e.target.value.trim(); },
    });
    const drawMagi = async (refresh) => {
      let ms;
      try {
        ms = await FE.api(`/api/magi/status${refresh ? "?refresh=1" : ""}`, { signal: ctx.signal });
      } catch (err) {
        if (err && err.name === "AbortError") return;
        magiStatus.textContent = "⚠ 無法取得狀態";
        return;
      }
      const rt = ms.runtime || {};
      const warn = !ms.ready;
      magiStatus.className = warn ? "c2t-small c2t-warn" : "muted c2t-small";
      magiStatus.textContent = ms.ready ? "✓ 可用（CPU）" : (!ms.model_ready ? "未下載模型（選用）" : "⚠ 缺少 torch 執行環境");
      const vers = rt.versions || {};
      magiBody.replaceChildren(
        h("div", { class: "muted c2t-small" },
          "選用的實驗功能：用 Magi v2 偵測每格裡的角色，判斷每個對話框是誰說的，再把全書同一個角色分成一群，到「術語表／尋找取代／說話者」頁替每群取名，一鍵填進說話者欄。只用 CPU，每頁約 3 秒。"),
        h("div", { class: "row c2t-small" },
          h("b", { class: "grow" }, "Magi v2 模型（ragavsachdeva/magiv2，固定版本）"),
          h("span", { class: "muted" }, ms.model_ready
            ? (ms.model_source === "hf_cache" ? "✓ 使用 Hugging Face 快取裡已下載的同版本" : "✓ 已下載到 models/magiv2")
            : `⚠ 未下載（約 ${ms.expected_mb} MB）`)),
        h("div", { class: "row c2t-small" },
          h("b", { class: "grow" }, "Python 執行環境（torch CPU 版＋transformers）"),
          h("span", { class: rt.ok ? "muted" : "c2t-warn" }, rt.ok
            ? `✓ torch ${vers.torch || "?"}｜transformers ${vers.transformers || "?"}（${rt.source === "config" ? "設定指定" : rt.source === "venv" ? "models/magi-venv" : "目前的 Python"}）`
            : `⚠ ${rt.message || "未就緒"}`)),
        h("div", { class: "row", style: "flex-wrap:wrap" },
          h("button", {
            class: ms.model_ready ? "btn btn-sm" : "btn btn-sm btn-primary",
            type: "button",
            onclick: () => startJob("/api/task/magi/download", {}),
          }, ms.model_ready ? "檢查／補齊模型檔" : `下載 Magi v2 模型（約 ${(ms.expected_mb / 1024).toFixed(1)} GB）`),
          h("button", {
            class: rt.ok ? "btn btn-sm" : "btn btn-sm btn-primary",
            type: "button",
            onclick: () => startJob("/api/task/magi/setup", {}),
          }, ms.venv_exists ? "更新執行環境（models/magi-venv）" : "建立執行環境（下載 CPU 版 torch 等，約 1 GB）"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => drawMagi(true) }, "重新檢查"),
          h("span", { class: "grow" })),
        h("label", { class: "field" }, "指定 Python（選填，改完按右上角「儲存設定」）",
          h("div", { class: "row c2t-tight" },
            magiPyIn,
            h("button", { class: "btn btn-sm", type: "button", onclick: () => pickFileInto(magiPyIn, "選擇已安裝 torch 的 python.exe", (p) => { draft.magi.python = p; }) }, "選檔案…"))),
        h("div", { class: "row", style: "flex-wrap:wrap" },
          h("label", { class: "field" }, "CPU 執行緒（0＝自動）",
            h("input", { type: "number", min: 0, value: String(draft.magi.threads || 0), style: "width:100px", oninput: (e) => { draft.magi.threads = Math.max(0, Number(e.target.value) || 0); } })),
          h("label", { class: "field" }, "角色分群相似度（0.3～0.99，越高分得越細）",
            h("input", { type: "number", min: 0.3, max: 0.99, step: 0.01, value: String(draft.magi.similarity || 0.72), style: "width:100px", oninput: (e) => { draft.magi.similarity = Number(e.target.value) || 0.72; } }))),
        rt.python ? h("div", { class: "muted c2t-small" }, `使用中的 Python：${rt.python}`) : null);
    };
    drawMagi(false);

    const defProv = draft.providers.find((p) => p.id === draft.default_provider) || draft.providers[0] || {};
    const missingKeys = draft.providers.filter((p) => {
      const ks = (data.keys || []).find((k) => k.id === p.id) || {};
      return p.key_env && !(ks.env_set || ks.keyring);
    });
    const missingModels = Object.values(vstat.models || {}).filter((m) => !m.exists);
    const CHINESE_LABEL = { tw: "轉台灣繁體", hk: "轉通用繁體", sc: "轉簡體", none: "不轉換" };

    ctx.view(h("div", { class: "stack c2t-page" },
      h("div", { class: "row" },
        h("h1", { class: "c2t-title grow" }, "VLM 與辨識設定"),
        h("button", { class: "btn btn-primary btn-sm", type: "button", onclick: save }, "儲存設定")),
      fold("providers", "card stack", "預設多模態模型",
        `預設：${defProv.name || defProv.id || "未設定"}｜共 ${draft.providers.length} 個${missingKeys.includes(defProv) ? "｜⚠ 預設的缺金鑰" : (missingKeys.length ? `｜備用的 ${missingKeys.length} 個未設金鑰` : "")}`,
        missingKeys.includes(defProv),
        h("div", { class: "row" }, h("span", {}, "預設 provider："), defSel),
        ...draft.providers.map((p) => {
          const ks = (data.keys || []).find((k) => k.id === p.id) || {};
          const hasKey = !!(ks.env_set || ks.keyring);
          const keyIn = p.key_env ? h("input", {
            type: "password",
            class: "grow",
            autocomplete: "off",
            spellcheck: "false",
            placeholder: hasKey ? "已設定（輸入新金鑰可覆蓋）" : `貼上 ${p.key_env} 後按「儲存金鑰」`,
            onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); storeKey(p.id, keyIn.value); } },
          }) : null;
          const modelIn = h("input", { type: "text", value: p.model || "", style: "width:220px", oninput: (e) => { p.model = e.target.value.trim(); } });
          const modelsBox = h("div", { class: "row c2t-tight", style: "flex-wrap:wrap" });
          const pKey = `prov.${p.id}`;
          const pWarn = !!(p.key_env && !hasKey) && p.id === draft.default_provider;
          const card = h("details", { class: "c2t-panel-card c2t-fold" },
            h("summary", {},
              h("b", {}, `${p.name || p.id}（${p.type || "openai"}）`),
              h("span", { class: "muted c2t-small grow" }, p.model || ""),
              h("span", { class: (p.key_env && !hasKey) ? "c2t-small c2t-warn" : "muted c2t-small" }, keyLabel(p, ks)),
              p.id === draft.default_provider ? h("span", { class: "c2t-chip" }, "預設") : null),
            h("div", { class: "stack c2t-tight" },
            h("div", { class: "row" },
              h("span", { class: "grow" }),
              h("button", { class: "btn btn-sm", type: "button", onclick: () => probe(p, modelIn, modelsBox) }, "測試連線")),
            h("div", { class: "row" },
              h("label", { class: "field grow" }, "base_url", h("input", { type: "text", value: p.base_url || "", oninput: (e) => { p.base_url = e.target.value.trim(); } })),
              h("label", { class: "field" }, "model", modelIn)),
            modelsBox,
            p.key_env
              ? h("label", { class: "field" }, `API 金鑰（${p.key_env}）`,
                  h("div", { class: "row c2t-tight" },
                    keyIn,
                    h("button", { class: "btn btn-sm", type: "button", onclick: () => storeKey(p.id, keyIn.value) }, "儲存金鑰")))
              : null));
          card.open = pKey in foldState ? !!foldState[pKey] : pWarn;
          card.addEventListener("toggle", () => { foldState[pKey] = card.open; FE.store.set("c2t.settings.open", foldState); });
          return card;
        })),
      fold("llama", "card stack", "本機 llama.cpp 翻譯伺服器（預設 SakuraLLM-1.5B）",
        (lstat.ready
          ? (lstat.managed ? `✓ 執行中（本工具管理，PID ${lstat.pid}）` : `✓ 執行中（外部服務，port ${lstat.port}）`)
          : "未啟動") + (draft.llama.server_bin ? "" : "｜⚠ 尚未設定 llama-server 路徑"),
        !draft.llama.server_bin,
        h("div", { class: "row", style: "flex-wrap:wrap" },
          h("span", { class: "grow" }),
          !lstat.ready
            ? h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: startLlama }, "啟動 llama-server")
            : null,
          lstat.managed
            ? h("button", { class: "btn btn-sm", type: "button", onclick: stopLlama }, "停止 llama-server")
            : null),
        h("label", { class: "field" }, "llama-server 執行檔路徑（必填一次，依你電腦實際安裝位置）",
          h("div", { class: "row c2t-tight" },
            llamaBinIn,
            h("button", { class: "btn btn-sm", type: "button", onclick: () => pickFileInto(llamaBinIn, "選擇 llama-server 執行檔", (p) => { draft.llama.server_bin = p; }) }, "選檔案…"))),
        h("label", { class: "field" }, "翻譯模型 .gguf 路徑（留空自動用 SakuraLLM-1.5B）",
          h("div", { class: "row c2t-tight" },
            llamaModelIn,
            h("button", { class: "btn btn-sm", type: "button", onclick: () => pickFileInto(llamaModelIn, "選擇 .gguf 翻譯模型", (p) => { draft.llama.model_path = p; }) }, "選檔案…"),
            h("button", { class: "btn btn-sm", type: "button", onclick: () => startJob("/api/task/vision/download", { models: ["sakura_1_5b"] }) }, "下載 SakuraLLM-1.5B（1.1 GB）"))),
        h("div", { class: "row", style: "flex-wrap:wrap" },
          h("label", { class: "field" }, "埠號（port）",
            h("input", { type: "number", value: String(draft.llama.port || 8080), style: "width:100px", oninput: (e) => { draft.llama.port = Number(e.target.value) || 8080; } })),
          h("label", { class: "field grow" }, "啟動參數（args）",
            h("input", { type: "text", value: draft.llama.args || "", spellcheck: "false", oninput: (e) => { draft.llama.args = e.target.value; } })),
          h("label", { class: "row c2t-tight c2t-small", style: "margin-top:18px" },
            h("input", { type: "checkbox", checked: draft.llama.auto_start !== false, onchange: (e) => { draft.llama.auto_start = e.target.checked; } }),
            "辨識時若未開機自動啟動"))),
      fold("vision", "card stack", "本機漫畫視覺與 OCR 引擎（CTD ＋ LaMa ＋ manga-ocr ＋ SakuraLLM）",
        !vstat.runtime ? "⚠ 未安裝 onnxruntime" : (missingModels.length ? `⚠ ${missingModels.length} 個模型未下載` : "✓ 模型已就緒"),
        !vstat.runtime || missingModels.length > 0,
        h("div", { class: "row", style: "flex-wrap:wrap" },
          h("span", { class: "grow" }),
          h("button", {
            class: "btn btn-sm btn-primary",
            type: "button",
            disabled: !vstat.runtime,
            onclick: () => startJob("/api/task/vision/download", {}),
          }, vstat.all_ready ? "檢查／補齊全部本機模型" : "一鍵下載全部本機模型（含 SakuraLLM-1.5B）")),
        h("p", { class: "muted c2t-small" },
          vstat.runtime
            ? `ONNX Runtime 已就緒｜模型目錄：${vstat.models_dir}（已下載的檔案會自動略過；下載完成後可搭配「本機 CTD＋manga-ocr ＋ llama.cpp 翻譯」全離線使用）`
            : "⚠ 未安裝 onnxruntime / opencv-python-headless，請先執行 pip install -r requirements.txt"),
        ...Object.values(vstat.models || {}).map((m) => h("div", { class: "row c2t-small" },
          h("b", { class: "grow" }, m.name),
          h("span", { class: "muted" }, m.exists ? `✓ 已下載（${m.size_mb} MB）` : `⚠ 未下載（約 ${m.expected_mb} MB）`)))),
      (() => {
        const el = h("details", { class: "card stack c2t-fold" },
          h("summary", {}, h("h2", { class: "card-title" }, "Magi v2 說話者辨識（實驗，CPU）"), magiStatus),
          magiBody);
        el.open = "magi" in foldState ? !!foldState.magi : false;
        el.addEventListener("toggle", () => { foldState.magi = el.open; FE.store.set("c2t.settings.open", foldState); });
        return el;
      })(),
      fold("ocr", "card stack", "辨識、繁簡轉換與圖片縮放",
        `${CHINESE_LABEL[draft.ocr.chinese_mode || "tw"] || draft.ocr.chinese_mode}｜長邊 ${draft.ocr.max_edge || 1600}px｜JPEG ${draft.ocr.jpeg_quality || 88}`,
        false,
        h("div", { class: "row", style: "flex-wrap:wrap" },
          h("label", { class: "field" }, "譯文繁簡自動轉換",
            h("select", {
              onchange: (e) => { draft.ocr.chinese_mode = e.target.value; },
            },
              h("option", { value: "tw", selected: (draft.ocr.chinese_mode || "tw") === "tw" }, "自動轉繁體中文（台灣用語）"),
              h("option", { value: "hk", selected: draft.ocr.chinese_mode === "hk" }, "自動轉通用繁體中文"),
              h("option", { value: "sc", selected: draft.ocr.chinese_mode === "sc" }, "自動轉簡體中文"),
              h("option", { value: "none", selected: draft.ocr.chinese_mode === "none" }, "不轉換（保留模型原始輸出）"))),
          h("label", { class: "field" }, "長邊上限（px）", h("input", { type: "number", value: String(draft.ocr.max_edge || 1600), style: "width:120px", oninput: (e) => { draft.ocr.max_edge = Number(e.target.value); } })),
          h("label", { class: "field" }, "JPEG 品質", h("input", { type: "number", value: String(draft.ocr.jpeg_quality || 88), style: "width:100px", oninput: (e) => { draft.ocr.jpeg_quality = Number(e.target.value); } }))))));
  };

  /* ── 掛載外殼與主題 ── */
  if (window.T2Themes) T2Themes.init();
  const topSlot = h("div", { class: "row c2t-tight" },
    window.T2Themes ? T2Themes.button("chip") : null);

  FE.shell.mount({
    brand: { label: "manga-studio", mark: "漫" },
    nav: () => [
      { label: "作品列表", href: "#/works", page: "works" },
      { label: "匯入漫畫", href: "#/import", page: "import" },
      { group: "系統" },
      { label: "設定", href: "#/settings", page: "settings" },
    ],
    panel: (el, sh) => {
      jobPanel = FE.jobs.panel({
        root: el,
        onreveal: () => sh.toggle("panel", true),
        onchange: (job) => {
          if (!job) sh.badge("panel", null);
          else if (job.status === "running" || job.status === "queued") sh.badge("panel", "busy");
          else sh.badge("panel", job.status === "done" ? "ok" : job.status === "error" ? "err" : "warn");
        },
        onend: (job) => {
          if (job && job.status === "done") FE.route();
        },
      });
    },
    panel_label: "任務",
    slots: { top: topSlot },
  });
  if (jobPanel) jobPanel.resume().catch(FE.fail);
})();
