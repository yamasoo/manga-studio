// Comic Studio 前端進入點：掛載 fekit 外殼、和田三造主題、即時 VRAM/llama 狀態列、統一側邊欄導覽與右側任務面板
(async function () {
  "use strict";

  const { h } = FE;

  // 多語系初始化：優先序 ?lang=（t2x-suite 跨埠同步）→ FE.store → 伺服器預設（T2X_LANG / config.json）→ zh-TW
  if (FE.i18n && typeof FE.i18n.init === "function") {
    const supportedLangs = ["zh-TW", "en", "ja"];
    const urlParams = new URLSearchParams(window.location.search);
    const queryLang = urlParams.get("lang");
    if (queryLang && supportedLangs.includes(queryLang)) {
      FE.store.set("lang", queryLang);
      urlParams.delete("lang");
      const qs = urlParams.toString();
      window.history.replaceState(null, "", window.location.pathname + (qs ? "?" + qs : "") + window.location.hash);
    }
    const storedLang = FE.store.get("lang", null);
    const metaLang = (document.querySelector('meta[name="fe-default-lang"]') || {}).content || "";
    const initOpts = { base: "/static/locales" };
    if (!storedLang && metaLang && supportedLangs.includes(metaLang)) {
      initOpts.lang = metaLang;
    }
    await FE.i18n.init(initOpts);
  }

  if (window.NSThemes && typeof window.NSThemes.init === "function") {
    window.NSThemes.init();
  }

  function nav(route) {
    const pid = CS.currentPid;
    const items = [
      { group: "工作台" },
      { label: "作品櫃", href: "#/", page: "home" },
      { label: "匯入漫畫（譯嵌／分鏡）", href: "#/import-comic", page: "import-comic" },
      { label: "匯入小說（轉漫畫）", href: "#/import-novel", page: "import-novel" },
      { label: "匯入動畫（轉漫畫）", href: "#/import-video", page: "import-video" },
      { label: "組版測試／單圖處理", href: "#/finish-lab", page: "finish-lab" },
    ];
    if (pid) {
      const enc = encodeURIComponent(pid);
      const pg = String((route && route.page) || "");
      const qTab = (route && route.query && route.query.tab) || "";
      const kind = CS.currentKind || "mixed";
      if (kind === "novel" || kind === "mixed") {
        const chHref = (tab) => "#/chapter/1" + (tab ? "?tab=" + tab : "");
        items.push(
          { group: "小說轉漫畫 · " + (CS.currentTitle || pid) },
          { label: "專案與設定", href: "#/project", active: () => pg === "project" },
          { label: "故事企劃", href: "#/story", active: () => pg === "story" },
          { label: "視覺聖經", href: "#/bible", active: () => pg.indexOf("bible") === 0 },
          { label: "分鏡版型", href: "#/layouts", active: () => pg === "layouts" },
          { label: "章節與劇本", href: chHref(""), active: () => pg === "chapter/:n" && (!qTab || ["source", "annotate", "plan", "script"].includes(qTab)) },
          { label: "分鏡", href: chHref("storyboard"), active: () => pg === "chapter/:n" && qTab === "storyboard" },
          { label: "出圖", href: chHref("panels"), active: () => pg === "chapter/:n" && qTab === "panels" },
          { label: "嵌字", href: chHref("letter"), active: () => pg === "letter" || (pg === "chapter/:n" && qTab === "letter") },
          { label: "頁面與輸出", href: chHref("pages"), active: () => pg === "chapter/:n" && qTab === "pages" },
        );
      }
      if (kind === "comic" || kind === "mixed") {
        items.push(
          { group: (kind === "comic" ? "漫畫工具箱 · " + (CS.currentTitle || pid) : "漫畫工具箱（翻譯／分鏡）") },
          ...(kind === "comic" ? [{ label: "專案總覽", href: "#/project/" + enc, active: () => pg === "project/:id" }] : []),
          { label: "漫畫翻譯與嵌字", href: "#/translate/" + enc, active: () => pg.indexOf("translate") === 0 },
          { label: "分鏡切格偵測", href: "#/frames/" + enc, active: () => pg.indexOf("frames") === 0 },
        );
      }
    }
    items.push(
      { group: "系統" },
      { label: "模型中心", href: "#/models", page: "models" },
      { label: "任務紀錄", href: "#/jobs", page: "jobs" },
      { label: "設定", href: "#/settings", page: "settings" },
    );
    return items;
  }

  // 頂部即時狀態膠囊（對標 Novel Studio：模型名 + VRAM + 釋放 VRAM 按鈕）
  const runtimePill = h("a", {
    class: "cs-pill",
    href: "#/settings",
    title: "本機引擎與顯存狀態（點擊前往設定）",
  }, "○ 未啟動 · VRAM —");

  const releaseBtn = h("button", {
    class: "btn btn-sm btn-ghost",
    type: "button",
    title: "停止本機 llama-server 並釋放 VRAM",
    onclick: async () => {
      try {
        await FE.api("/api/system/llama/stop", { method: "POST" });
        CS.toast("已停止 llama-server 並釋放 VRAM");
        refreshRuntime();
      } catch (err) {
        CS.toast("釋放失敗：" + (err.message || err), "error");
      }
    },
  }, "釋放 VRAM");

  async function refreshRuntime() {
    try {
      const rt = await FE.api("/api/system/runtime");
      const ll = rt.llama || {};
      const dot = ll.ready ? "● " : "○ ";
      const mName = ll.ready ? (ll.model || (":" + ll.port)) : "llama 未啟動";
      const shortM = mName.length > 26 ? mName.slice(0, 24) + "…" : mName;
      const vramTxt = rt.gpu ? (rt.gpu.used_gb + "/" + rt.gpu.total_gb + "G") : "CPU";
      runtimePill.textContent = dot + shortM + " · " + vramTxt;
      runtimePill.title = (rt.gpu ? rt.gpu.name + " (" + vramTxt + ") | " : "") + mName;
      releaseBtn.style.display = ll.running || ll.ready ? "" : "none";
    } catch (_) {}
  }

  CS.refreshRuntime = refreshRuntime;

  const topControls = [runtimePill, releaseBtn];
  if (window.NSThemes && typeof window.NSThemes.button === "function") {
    topControls.push(window.NSThemes.button("btn btn-sm btn-ghost"));
  }
  if (FE.i18n && typeof FE.i18n.select === "function") {
    topControls.push(FE.i18n.select({ class: "btn btn-sm btn-ghost", style: "width:auto" }));
  }

  const shell = FE.shell.mount({
    brand: { label: "Comic Studio", mark: "漫" },
    nav: (route) => nav(route),
    panel: (el, sh) => {
      CS.panel = FE.jobs.panel({
        root: el,
        onreveal: () => sh.toggle("panel", true),
        onchange: (job) => {
          if (!job) { sh.badge("panel", null); return; }
          if (job.status === "running" || job.status === "queued") sh.badge("panel", "busy");
          else if (job.status === "done") sh.badge("panel", "ok");
          else if (job.status === "error") sh.badge("panel", "err");
          else sh.badge("panel", "warn");
        },
      });
      // 讓原版 text2comics 共用同一個右側任務面板
      if (window.T2C) window.T2C.panel = CS.panel;
    },
    panel_label: "任務",
    slots: {
      top: h("div", { class: "cs-row" }, ...topControls),
      // 左下角：專案網址與回報問題（同 Novel Studio）
      nav_foot: h("div", { class: "nav-foot-links" },
        h("a", { href: "https://github.com/yamasoo/manga-studio", target: "_blank", rel: "noopener", title: "GitHub 專案" }, "GitHub"),
        h("a", { href: "https://github.com/yamasoo/manga-studio/issues/new", target: "_blank", rel: "noopener", title: "回報問題" }, "回報問題")),
    },
  });

  CS.shell = shell;
  CS.panel.resume().catch(() => {});
  refreshRuntime();
  setInterval(refreshRuntime, 10000);
})().catch((err) => {
  console.error(err);
  FE.fail(err);
});
