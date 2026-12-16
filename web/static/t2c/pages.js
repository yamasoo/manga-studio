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
    const live = FE.store.get("pages.live", true) !== false;
    const toggle = h("input", { type: "checkbox", checked: live, onchange: () => { FE.store.set("pages.live", toggle.checked); FE.route(); } });
    const spreadView = FE.store.get("pages.spread", false) === true;
    const spreadBox = h("input", { type: "checkbox", checked: spreadView, onchange: () => { FE.store.set("pages.spread", spreadBox.checked); FE.route(); } });
    const exported = data.pages.filter((p) => p.png).length;
    const exploreOf = (p) => (Array.isArray(p.explore) ? p.explore : []);
    const exploreCount = data.pages.reduce((sum, p) => sum + exploreOf(p).length, 0);
    /** 這一頁的探索用標示：「探索用：第 2 格 nobody 還沒有卡片」。 */
    const exploreChips = (p) => (exploreOf(p).length ? h("div", { class: "row t2c-tight" }, exploreOf(p).map((row) =>
      h("span", { class: "chip chip-warn", title: "這一格的外觀是猜的；補上卡片後會列成過期，到出圖分頁重畫" },
        `探索用：第 ${row.slot} 格 ${row.explore.join("、")} 還沒有卡片`))) : null);
    const single = FE.store.get("pages.single", false) === true;
    const singleBox = h("input", { type: "checkbox", checked: single, onchange: () => { FE.store.set("pages.single", singleBox.checked); FE.route(); } });
    /** 下載連結：整章或單頁的 PDF／CBZ（右翻）；頁面 PNG 還沒齊就不能按。 */
    const download = (format, label, page) => {
      const q = { project: T2C.project(), chapter: n, format };
      if (page) q.page = page;
      if (single && format === "pdf") q.single = "true";
      if (data.export.ready && gate.ready) {
        return h("a", { class: "btn btn-sm", href: `/api/chapter/export?${new URLSearchParams(q)}`, download: "" }, label);
      }
      const why = !data.export.ready ? data.export.message : "交付前 QA 未通過：請看下方阻擋清單；確定要下載請勾選「覆寫 QA 阻擋」";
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
      const src = live
        ? `/api/letter/preview.jpg?${new URLSearchParams({ project: T2C.project(), chapter: n, page: p.page, _t: cacheBust })}`
        : p.png ? T2C.img(p.png, 900, Math.round(p.mtime)) : "";
      return h("figure", { class: "card card-flat stack t2c-tight pg-page" },
        h("div", { class: "row" }, h("b", { class: "grow" }, `第 ${p.page} 頁`), T2C.chip(`模板 ${p.template}・${p.panels} 格`),
          p.png ? T2C.chip("已輸出", "ok") : T2C.chip("未輸出")),
        exploreChips(p),
        src ? h("a", { href: live ? src : T2C.img(p.png), target: "_blank", rel: "noopener", title: "開大圖" },
          h("img", { class: "pg-img", src, alt: `第 ${p.page} 頁`, loading: "lazy", style: { "aspect-ratio": `${data.size[0]} / ${data.size[1]}` } }))
          : h("div", { class: "empty" }, "還沒有輸出"),
        h("div", { class: "row t2c-tight" },
          h("a", { class: "btn btn-sm", href: FE.hash("chapter", n, { tab: "letter", page: p.page }) }, "嵌字微調"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => T2C.run("/api/task/pages", { chapter: n, page: p.page }) }, "只輸出這一頁"),
          p.png ? pagePdf(p) : null,
          h("button", { class: "btn btn-sm", type: "button", title: "分層 PSD（保留完整未裁切原圖＋分鏡遮罩＋獨立框線與嵌字）", onclick: () => T2C.run("/api/task/export-psd", { chapter: n, page: p.page }) }, "這頁 PSD")));
    };
    const renderSpreads = () => {
      // 日式右翻見開き：第 1 頁單頁起手，之後 (右=偶數頁, 左=奇數頁) 兩兩並排
      const rows = [];
      if (data.pages.length) {
        rows.push(h("div", { class: "pg-spread-wrap stack t2c-tight" },
          h("div", { class: "muted t2c-small" }, "起手單頁（第 1 頁）"),
          h("div", { class: "pg-spread" }, pageCard(data.pages[0]), h("div", { class: "pg-spread-blank" }))));
      }
      for (let i = 1; i < data.pages.length; i += 2) {
        const rightPage = data.pages[i];
        const leftPage = data.pages[i + 1] || null;
        rows.push(h("div", { class: "pg-spread-wrap stack t2c-tight" },
          h("div", { class: "muted t2c-small" }, leftPage
            ? `右翻跨頁：右「第 ${rightPage.page} 頁」→ 左「第 ${leftPage.page} 頁」（翻頁前）`
            : `末頁（第 ${rightPage.page} 頁）`),
          h("div", { class: "pg-spread" },
            leftPage ? pageCard(leftPage) : h("div", { class: "pg-spread-blank" }),
            pageCard(rightPage))));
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
    const gateAlert = gate.blockers.length
      ? h("div", { class: "alert alert-err" },
        h("b", {}, `交付前 QA 未通過（${gate.blockers.length} 項阻擋）`),
        h("ul", {}, gate.blockers.map((b) => h("li", {}, b.message))),
        canOverride ? h("label", { class: "check" }, overrideBox, "我了解風險，仍要下載（覆寫 QA 阻擋）") : null,
        canOverride ? overrideRow : null)
      : null;
    const gateWarnings = (gate.warnings || []).filter((w) => w.stage === "letter").map((w) => w.message);
    body.replaceChildren(h("div", { class: "stack" },
      h("div", { class: "row" },
        h("span", { class: "grow" }, "下載（右翻）：", T2C.chip(gate.ready ? "QA 通過" : "QA 未通過", gate.ready ? "ok" : "warn"),
          h("span", { class: "muted" }, data.export.ready ? "　用已輸出的頁面 PNG 打包，同時存在專案的 out/。" : `　${data.export.message}`)),
        h("label", { class: "check" }, singleBox, "PDF 用單頁檢視開啟"),
        download("pdf", "整章 PDF"), download("cbz", "整章 CBZ"), download("zip", "整章 PNG（ZIP）"),
        h("button", { class: "btn btn-sm", type: "button", title: "每頁各一份分層 PSD（保留完整未裁切原圖＋分鏡遮罩），背景執行並顯示進度，完成後自動下載", onclick: () => T2C.run("/api/task/export-psd", { chapter: n }) }, "整章分層 PSD（ZIP）")),
      data.export.warnings.length ? h("div", { class: "alert alert-warn" }, data.export.warnings.join("；")) : null,
      gateAlert,
      gateWarnings.length ? h("div", { class: "alert alert-warn" }, gateWarnings.join("；")) : null,
      // 頁面還沒輸出齊時 export.warnings 是空的：探索用的提醒另外顯示（輸出時任務也會再提醒一次）
      !data.export.ready && exploreCount ? h("div", { class: "alert alert-warn" },
        `有 ${exploreCount} 格用的是沒有卡片的角色（探索用）：照樣可以輸出，外觀是猜的；補上卡片後這幾格會列成過期。`) : null,
      h("div", { class: "row" },
        h("span", { class: "grow" }, `${data.pages.length} 頁，已輸出 ${exported} 頁。`,
          h("span", { class: "muted" }, "　預覽是用目前的選圖與嵌字即時組的；按「輸出頁面」才會寫成 PNG。")),
        h("label", { class: "check" }, spreadBox, "雙頁攤開（右翻見開き）"),
        h("label", { class: "check" }, toggle, "即時預覽（關掉就看已輸出的 PNG）"),
        h("button", { class: "btn btn-primary", type: "button", onclick: () => T2C.run("/api/task/pages", { chapter: n }) }, "輸出整章頁面")),
      spreadView ? renderSpreads() : h("div", { class: "pg-grid" }, data.pages.map(pageCard))));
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
