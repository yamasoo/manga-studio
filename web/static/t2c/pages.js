// 章節頁的「頁面」分頁：每頁即時預覽（組版＋嵌字，不寫檔）、到嵌字頁微調、「輸出頁面」任務（寫 pages/chNNN/）。
// P4（D30）：用了沒有卡片的角色的格（探索用）照樣進頁面，頁面上標「探索用」，輸出與下載時提醒、不阻擋。
(function () {
  "use strict";
  const { h } = FE;

  T2C.tabs.pages = async (ctx, body, { n }) => {
    let data;
    try {
      data = await T2C.get("/api/chapter/pages", { chapter: n }, ctx);
    } catch (error) {
      if (error.name === "AbortError") throw error;
      body.replaceChildren(h("div", { class: "alert alert-err" }, error.message));
      return;
    }
    let gate;
    try {
      gate = await T2C.get("/api/create/qa-gate", { chapter: n }, ctx);
    } catch (error) {
      if (error.name === "AbortError") throw error;
      gate = { ready: Boolean(data.export.ready), blockers: [], warnings: [{ stage: "qa", message: `無法取得 QA 閘門狀態：${error.message}` }] };
    }
    const finalMode = data.mode === "final";
    let silent = { ready: false, reason: "", pages: {} };
    if (!finalMode) {
      try {
        silent = await T2C.get("/api/silent-read", { chapter: n }, ctx);
      } catch (error) {
        if (error.name === "AbortError") throw error;
        silent.reason = error.message;                   // 讀不到結果不影響頁面分頁
      }
    }
    const SILENT_VERDICT = { clear: ["無字看得懂", "ok"], partial: ["無字部分看懂", "warn"], lost: ["無字看不懂", "err"] };
    /** 無字讀懂度的結果：模型寫的內容原樣顯示，不翻譯。 */
    const silentBlock = (p) => {
      const r = silent.pages[String(p.page)];
      if (!r) return null;
      const own = (text) => h("div", { "data-i18n-skip": "" }, text);
      const [label, tone] = SILENT_VERDICT[r.verdict] || SILENT_VERDICT.partial;
      return h("details", { class: "t2c-small" },
        h("summary", {}, T2C.chip(label, tone), r.stale ? T2C.chip("檢查後改過", "warn") : null),
        r.summary ? own(r.summary) : null,
        h("div", { class: "muted" }, "讀者只看畫面時讀到："), own(r.seen.story),
        r.items.length ? h("ul", {}, r.items.map((x) => h("li", {},
          x.slot ? h("b", {}, `第 ${x.slot} 格 `) : null, h("span", { "data-i18n-skip": "" }, x.issue),
          x.fix ? h("div", { class: "muted", "data-i18n-skip": "" }, "→ " + x.fix) : null))) : null);
    };
    const silentButton = (label, body) => h("button", {
      class: "btn btn-sm", type: "button", disabled: !silent.ready,
      title: silent.ready ? "把沒有台詞的整頁給看圖模型看，再和分鏡比對。每頁呼叫模型兩次，不會改分鏡。" : silent.reason,
      onclick: () => T2C.run("/api/task/silent-read", Object.assign({ chapter: n }, body)),
    }, label);
    const projectId = CS.currentPid || String(T2C.project() || "").split(/[\\/]/).filter(Boolean).pop() || "";
    const live = !finalMode && FE.store.get("pages.live", true) !== false;
    const toggle = h("input", { type: "checkbox", checked: live, onchange: () => { FE.store.set("pages.live", toggle.checked); FE.route(); } });
    const spreadView = FE.store.get("pages.spread", false) === true;
    const spreadBox = h("input", { type: "checkbox", checked: spreadView, onchange: () => { FE.store.set("pages.spread", spreadBox.checked); FE.store.set("pages.page", 1); FE.route(); } });
    // 頁面分頁：一次只渲染 24 頁（見開き 12 組），避免大書一次抓上百張預覽圖
    const PAGE_SIZE = 24;
    const SPREAD_GROUPS_PER_PAGE = 12;
    const spreadGroups = [];
    if (spreadView && data.pages.length) {
      spreadGroups.push({ first: true, right: data.pages[0], left: null });
      for (let i = 1; i < data.pages.length; i += 2) {
        spreadGroups.push({ first: false, right: data.pages[i], left: data.pages[i + 1] || null });
      }
    }
    const pageCount = spreadView
      ? Math.max(1, Math.ceil(spreadGroups.length / SPREAD_GROUPS_PER_PAGE))
      : Math.max(1, Math.ceil(data.pages.length / PAGE_SIZE));
    const pageNum = Math.min(pageCount, Math.max(1, parseInt(FE.store.get("pages.page", 1), 10) || 1));
    const visiblePages = data.pages.slice((pageNum - 1) * PAGE_SIZE, (pageNum - 1) * PAGE_SIZE + PAGE_SIZE);
    const visibleGroups = spreadGroups.slice((pageNum - 1) * SPREAD_GROUPS_PER_PAGE, (pageNum - 1) * SPREAD_GROUPS_PER_PAGE + SPREAD_GROUPS_PER_PAGE);
    const shownPages = spreadView ? visibleGroups.flatMap((g) => [g.right, g.left].filter(Boolean)) : visiblePages;
    const goPage = (next) => { FE.store.set("pages.page", Math.min(pageCount, Math.max(1, next))); FE.route(); };
    const exported = data.pages.filter((p) => p.png).length;
    const exploreOf = (p) => (Array.isArray(p.explore) ? p.explore : []);
    const exploreCount = data.pages.reduce((sum, p) => sum + exploreOf(p).length, 0);
    /** 這一頁的探索用標示：「探索用：第 2 格 nobody 還沒有卡片」。 */
    const exploreChips = (p) => (exploreOf(p).length ? h("div", { class: "row t2c-tight" }, exploreOf(p).map((row) =>
      h("span", { class: "chip chip-warn", title: "這一格的外觀是猜的；補上卡片後會列成過期，到出圖分頁重畫" },
        `探索用：第 ${row.slot} 格 ${row.explore.join("、")} 還沒有卡片`))) : null);
    const single = !finalMode && FE.store.get("pages.single", false) === true;
    const singleBox = h("input", { type: "checkbox", checked: single, onchange: () => { FE.store.set("pages.single", singleBox.checked); FE.route(); } });
    /** 下載連結：整章或單頁的 PDF／CBZ（右翻）；頁面 PNG 還沒齊就不能按。 */
    const download = (format, label, page) => {
      const q = { project: T2C.project(), chapter: n, format };
      if (page) q.page = page;
      if (single && format === "pdf") q.single = "true";
      if (data.export.ready && gate.ready) {
        return h("a", { class: "btn btn-sm", href: `/api/chapter/export?${new URLSearchParams(q)}`, download: "" }, label);
      }
      const why = !data.export.ready ? data.export.message
        : finalMode ? "定稿成品頁還沒有齊：請到「漫畫翻譯與嵌字」重新嵌字"
        : "交付前 QA 未通過：請看下方阻擋清單；確定要下載請勾選「覆寫 QA 阻擋」";
      return h("button", { class: "btn btn-sm", type: "button", disabled: true, title: why }, label);
    };
    const cacheBust = String(Date.now());
    const pageExportUrl = (page) => `/api/chapter/export?${new URLSearchParams({ project: T2C.project(), chapter: n, format: "pdf", page })}`;
    const overridePageUrl = (format, page) => `/api/create/export/${encodeURIComponent(format)}?${new URLSearchParams({ project: T2C.project(), chapter: n, page, override: "1" })}`;
    const clickDownload = (url) => {
      const a = h("a", { href: url, download: "" });
      document.body.appendChild(a);
      a.click();
      a.remove();
    };
    /** 單頁 PDF：先問這一頁的 QA 閘門；被擋時要使用者明確確認才用 override=1 下載。 */
    const pagePdf = (p) => h("a", {
      class: "btn btn-sm", download: "", href: pageExportUrl(p.page),
      onclick: async (event) => {
        event.preventDefault();
        let g;
        try {
          g = await T2C.get("/api/create/qa-gate", { chapter: n, page: p.page }, ctx);
        } catch (error) {
          FE.toast(`無法取得第 ${p.page} 頁的 QA 狀態：${error.message}`, "warn");
          return;
        }
        if (g.ready) { clickDownload(pageExportUrl(p.page)); return; }
        if (g.blockers.some((b) => b.code === "missing_page")) { FE.toast(`第 ${p.page} 頁還沒有輸出頁面`, "warn"); return; }
        const text = g.blockers.map((b) => b.message).join("\n");
        if (window.confirm(`第 ${p.page} 頁的交付前 QA 未通過：\n${text}\n\n仍要下載（覆寫 QA 阻擋）嗎？`)) {
          clickDownload(overridePageUrl("pdf", p.page));
        }
      },
    }, "這頁 PDF");
    const pageCard = (p) => {
      const src = finalMode
        ? (p.png ? T2C.img(p.png, 900, Math.round(p.mtime || 0)) : "")
        : live
          ? `/api/letter/preview.jpg?${new URLSearchParams({ project: T2C.project(), chapter: n, page: p.page, _t: cacheBust })}`
          : p.png ? T2C.img(p.png, 900, Math.round(p.mtime)) : "";
      const encPid = encodeURIComponent(projectId);
      return h("figure", { class: "card card-flat stack t2c-tight pg-page" },
        h("div", { class: "row" }, h("b", { class: "grow" }, `第 ${p.page} 頁`),
          finalMode ? T2C.chip("定稿成品", p.png ? "ok" : "") : T2C.chip(`模板 ${p.template}・${p.panels} 格`),
          finalMode ? null : (p.png ? T2C.chip("已輸出", "ok") : T2C.chip("未輸出"))),
        finalMode ? null : exploreChips(p),
        finalMode ? null : silentBlock(p),
        src ? h("a", { href: finalMode ? src : (live ? src : T2C.img(p.png)), target: "_blank", rel: "noopener", title: "開大圖" },
          h("img", { class: "pg-img", src, alt: `第 ${p.page} 頁`, loading: "lazy", style: { "aspect-ratio": `${data.size[0]} / ${data.size[1]}` } }))
          : h("div", { class: "empty" }, "還沒有輸出"),
        h("div", { class: "row t2c-tight" },
          finalMode
            ? h("a", { class: "btn btn-sm", href: "#/translate/" + encPid + "/page/" + p.page }, "到翻譯頁微調")
            : h("a", { class: "btn btn-sm", href: FE.hash("chapter", n, { tab: "letter", page: p.page }) }, "嵌字微調"),
          finalMode
            ? (p.png ? h("a", { class: "btn btn-sm", href: "/api/translate/" + encPid + "/pages/" + p.page + "/rendered", download: "p" + String(p.page).padStart(3, "0") + ".png" }, "下載 PNG") : null)
            : h("button", { class: "btn btn-sm", type: "button", onclick: () => T2C.run("/api/task/pages", { chapter: n, page: p.page }) }, "只輸出這一頁"),
          finalMode ? null : silentButton("無字檢查", { page: p.page }),
          finalMode ? null : (p.png ? pagePdf(p) : null),
          finalMode
            ? (p.png ? h("a", { class: "btn btn-sm", href: "/api/translate/" + encPid + "/pages/" + p.page + "/psd", target: "_blank", rel: "noopener" }, "這頁 PSD") : null)
            : h("button", { class: "btn btn-sm", type: "button", title: "分層 PSD（保留完整未裁切原圖＋分鏡遮罩＋獨立框線與嵌字）", onclick: () => T2C.run("/api/task/export-psd", { chapter: n, page: p.page }) }, "這頁 PSD")));
    };
    const renderSpreads = (groups) => {
      // 日式右翻見開き：第 1 頁單頁起手，之後 (右=偶數頁, 左=奇數頁) 兩兩並排
      const rows = [];
      for (const g of groups) {
        if (g.first) {
          rows.push(h("div", { class: "pg-spread-wrap stack t2c-tight" },
            h("div", { class: "muted t2c-small" }, "起手單頁（第 1 頁）"),
            h("div", { class: "pg-spread" }, pageCard(g.right), h("div", { class: "pg-spread-blank" }))));
          continue;
        }
        rows.push(h("div", { class: "pg-spread-wrap stack t2c-tight" },
          h("div", { class: "muted t2c-small" }, g.left
            ? `右翻跨頁：右「第 ${g.right.page} 頁」→ 左「第 ${g.left.page} 頁」（翻頁前）`
            : `末頁（第 ${g.right.page} 頁）`),
          h("div", { class: "pg-spread" },
            g.left ? pageCard(g.left) : h("div", { class: "pg-spread-blank" }),
            pageCard(g.right))));
      }
      return h("div", { class: "stack" }, rows);
    };
    const overrideUrl = (format) => {
      const q = { project: T2C.project(), chapter: n, override: "1" };
      if (single && format === "pdf") q.single = "true";
      return `/api/create/export/${encodeURIComponent(format)}?${new URLSearchParams(q)}`;
    };
    const overrideBox = h("input", { type: "checkbox" });
    const overrideRow = h("div", { class: "row t2c-tight", hidden: true },
      h("a", { class: "btn btn-sm", href: overrideUrl("pdf"), download: "" }, "覆寫下載 PDF"),
      h("a", { class: "btn btn-sm", href: overrideUrl("cbz"), download: "" }, "覆寫下載 CBZ"),
      h("a", { class: "btn btn-sm", href: overrideUrl("zip"), download: "" }, "覆寫下載 PNG（ZIP）"));
    overrideBox.addEventListener("change", () => { overrideRow.hidden = !overrideBox.checked; });
    const canOverride = data.export.ready && gate.blockers.length > 0
      && !gate.blockers.some((b) => b.code === "missing_page");
    const warnText = (list) => (list || []).map((w) => (typeof w === "string" ? w : (w && w.message) || "")).filter(Boolean).join("；");
    const gateFix = (b) => {
      if (finalMode) {
        if (b.stage === "frames") return h("a", { href: "#/frames/" + encodeURIComponent(projectId) }, "去分鏡偵測");
        if (b.stage === "pages") return h("a", { href: "#/translate/" + encodeURIComponent(projectId) }, "去翻譯頁重嵌");
        return null;
      }
      if (b.stage === "pages") return h("a", { href: FE.hash("chapter", n, { tab: "pages" }) }, "輸出頁面");
      if (b.stage === "letter") return h("a", { href: FE.hash("chapter", n, { tab: "letter", page: b.page || 1 }) }, "去嵌字頁調整");
      return null;
    };
    const gateSection = gate.blockers.length
      ? FE.section(`交付前 QA 未通過（${gate.blockers.length} 項阻擋）`, { color: "err", id: "t2c-pages-gate", collapsed: true },
        h("p", { class: "t2c-small" }, finalMode
          ? "定稿成品直通：成品頁直接來自「漫畫翻譯與嵌字」，缺頁時請到翻譯頁重新嵌字。"
          : "怎麼改：對話框壓到臉或超出格子→到嵌字頁拖動；閱讀順序不對→到分鏡頁改對話框錨點或先後順序。修完按「輸出頁面」再試。"),
        h("ul", {}, gate.blockers.map((b) => h("li", {}, b.message, " ", gateFix(b)))))
      : null;
    const overrideBlock = canOverride
      ? [h("label", { class: "check" }, overrideBox, "我了解風險，仍要下載（覆寫 QA 阻擋）"), overrideRow]
      : [];
    const gateWarnRows = (gate.warnings || []).filter((w) => w && (finalMode || w.stage === "letter"));
    const gateWarnBlock = gateWarnRows.length
      ? h("div", { class: "alert alert-warn t2c-small" },
        h("ul", {}, gateWarnRows.map((w) => h("li", {}, w.message, " ", gateFix(w)))))
      : null;
    body.replaceChildren(h("div", { class: "stack" },
      h("div", { class: "row" },
        h("span", { class: "grow" }, "下載（右翻）：", T2C.chip(gate.ready ? "QA 通過" : "QA 未通過", gate.ready ? "ok" : "warn"),
          h("span", { class: "muted" }, data.export.ready
            ? (finalMode ? "　用「漫畫翻譯與嵌字」的定稿成品頁打包，同時存在專案的 out/。" : "　用已輸出的頁面 PNG 打包，同時存在專案的 out/。")
            : `　${data.export.message}`)),
        finalMode ? null : h("label", { class: "check" }, singleBox, "PDF 用單頁檢視開啟"),
        download("pdf", "整章 PDF"), download("cbz", "整章 CBZ"), download("zip", "整章 PNG（ZIP）"),
        finalMode
          ? h("a", { class: "btn btn-sm", href: "/api/translate/" + encodeURIComponent(projectId) + "/export/psd-zip", target: "_blank", rel: "noopener", title: "每頁各一份分層 PSD（來自翻譯與嵌字模組）" }, "整章分層 PSD（ZIP）")
          : h("button", { class: "btn btn-sm", type: "button", title: "每頁各一份分層 PSD（保留完整未裁切原圖＋分鏡遮罩），背景執行並顯示進度，完成後自動下載", onclick: () => T2C.run("/api/task/export-psd", { chapter: n }) }, "整章分層 PSD（ZIP）")),
      (data.export.warnings || []).length ? h("div", { class: "alert alert-warn" }, warnText(data.export.warnings)) : null,
      gateSection,
      ...overrideBlock,
      gateWarnBlock,
      // 頁面還沒輸出齊時 export.warnings 是空的：探索用的提醒另外顯示（輸出時任務也會再提醒一次）
      !finalMode && !data.export.ready && exploreCount ? h("div", { class: "alert alert-warn" },
        `有 ${exploreCount} 格用的是沒有卡片的角色（探索用）：照樣可以輸出，外觀是猜的；補上卡片後這幾格會列成過期。`) : null,
      h("div", { class: "row" },
        h("span", { class: "grow" }, finalMode
          ? `${data.pages.length} 頁定稿成品（來自漫畫翻譯與嵌字；不經分鏡、組版與嵌字）。`
          : `${data.pages.length} 頁，已輸出 ${exported} 頁。`,
          finalMode ? null : h("span", { class: "muted" }, "　預覽是用目前的選圖與嵌字即時組的；按「輸出頁面」才會寫成 PNG。")),
        h("label", { class: "check" }, spreadBox, "雙頁攤開（右翻見開き）"),
        finalMode ? null : h("label", { class: "check" }, toggle, "即時預覽（關掉就看已輸出的 PNG）"),
        finalMode ? null : silentButton("整章無字檢查", {}),
        finalMode ? null : h("button", { class: "btn btn-primary", type: "button", onclick: () => T2C.run("/api/task/pages", { chapter: n }) }, "輸出整章頁面")),
      (() => {
        const makePagerBar = () => {
          if (pageCount <= 1) return null;
          const jumpIn = h("input", {
            type: "number",
            min: "1",
            max: String(data.pages.length),
            placeholder: "頁碼",
            style: "width:72px",
            onkeydown: (e) => {
              if (e.key === "Enter") {
                const target = parseInt(jumpIn.value, 10);
                if (target >= 1 && target <= data.pages.length) {
                  const idx = spreadView
                    ? Math.max(0, spreadGroups.findIndex((g) => (g.right && g.right.page === target) || (g.left && g.left.page === target)))
                    : target - 1;
                  const perBatch = spreadView ? SPREAD_GROUPS_PER_PAGE : PAGE_SIZE;
                  goPage(Math.floor(idx / perBatch) + 1);
                }
              }
            },
          });
          const jumpBtn = h("button", {
            class: "btn btn-sm",
            type: "button",
            onclick: () => {
              const target = parseInt(jumpIn.value, 10);
              if (!(target >= 1 && target <= data.pages.length)) return;
              const idx = spreadView
                ? Math.max(0, spreadGroups.findIndex((g) => (g.right && g.right.page === target) || (g.left && g.left.page === target)))
                : target - 1;
              const perBatch = spreadView ? SPREAD_GROUPS_PER_PAGE : PAGE_SIZE;
              goPage(Math.floor(idx / perBatch) + 1);
            },
          }, "跳頁");
          return h("div", { class: "row t2c-tight" },
            h("button", { class: "btn btn-sm", type: "button", disabled: pageNum <= 1, onclick: () => goPage(pageNum - 1) }, "← 上一頁"),
            h("span", { class: "muted t2c-small" }, `第 ${shownPages[0].page}–${shownPages[shownPages.length - 1].page} 頁（共 ${data.pages.length} 頁；第 ${pageNum}/${pageCount} 批）`),
            h("button", { class: "btn btn-sm", type: "button", disabled: pageNum >= pageCount, onclick: () => goPage(pageNum + 1) }, "下一頁 →"),
            h("span", { class: "row t2c-tight", style: "margin-left:auto" }, jumpIn, jumpBtn));
        };
        // 上下皆顯示分頁列，避免大量 QA 項目把分頁按鈕推到底部看不到
        return h("div", { class: "stack" },
          makePagerBar(),
          spreadView ? renderSpreads(visibleGroups) : h("div", { class: "pg-grid" }, visiblePages.map(pageCard)),
          makePagerBar());
      })()));
    T2C.onJobEnd(ctx, (job, res) => {
      if (job.kind === "export_psd" && res && res.download_url) {
        FE.toast("分層 PSD 匯出完成，開始下載：" + (res.file || ""), "ok");
        const a = h("a", { href: res.download_url, download: res.file || "" });
        document.body.appendChild(a);
        a.click();
        a.remove();
      }
    });
  };
})();
