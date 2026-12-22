// 章節頁的「出圖」分頁：一格一張卡片，列出候選縮圖。點縮圖＝選圖（立刻寫 picks/）；裁切（焦點、放大）；
// 出圖任務：整章／整頁／一格「畫到 N 張」（前 N 個固定 seed，已有的跳過）、「再加 N 張」（新 seed，見 docs/05_介面設計.md 第 3 節）、同 seed 重畫。
// 1.23.0：每一格可以展開「提示詞」，看實際送出的正向／負向提示詞，追加或整段取代（寫進分鏡那一格的 prompt 欄位）。
// 版面照 t2vn 的出圖分頁：上面一張卡放出圖設定（profile、預設、候選張數，出圖與補圖共用）與整章動作，
// 下面一張卡是頁碼按鈕、篩選按鈕、這一頁的補圖與加畫，以及每一格。
// V6b 看圖校對：候選圖帶 qa（{score, issues}）時，縮圖下面標分數與問題，可以依分數排序、篩出有問題的格。
(function () {
  "use strict";
  const { h, svg } = FE;
  const THUMB = 220;
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const r3 = (v) => Math.round(v * 1000) / 1000;
  // 探索用：這一格有角色還沒有卡片，後端照「猜的」外觀出圖。P4（D30）起照樣可以選圖、進頁面，只標示；
  // 選圖紀錄記下當時沒有卡片的角色（pick.explore），補上卡片後這一格列成過期（stale_reasons 會寫理由）。
  const exploreOf = (p) => (Array.isArray(p.explore) ? p.explore : []);
  // 看圖校對（V6b）：分數 ≥80 綠、50–79 黃、<50 紅；沒校對過是 null。
  const scoreOf = (c) => (c && c.qa && typeof c.qa.score === "number" ? c.qa.score : null);
  const issuesOf = (c) => (c && c.qa && Array.isArray(c.qa.issues) ? c.qa.issues : []);
  const scoreKind = (v) => (v >= 80 ? "ok" : v >= 50 ? "warn" : "err");
  /** 依分數由高到低；沒校對過的排後面、維持原順序（和 t2c/qa.py 的 rank 同一套）。 */
  const ranked = (cands) => cands.map((c, i) => [c, i]).sort((a, b) => {
    const sa = scoreOf(a[0]), sb = scoreOf(b[0]);
    if (sa === null || sb === null) return (sa === null) - (sb === null) || a[1] - b[1];
    return sb - sa || a[1] - b[1];
  }).map(([c]) => c);
  /** 組版會用的那張：已選的，沒選就是第一張（和 compose.default_candidate 大致相同）。 */
  const usedOf = (p) => (p.pick ? p.candidates.find((c) => c.file === p.pick.image) : p.candidates[0]) || null;
  const flagged = (p) => issuesOf(usedOf(p)).some((i) => i.code !== "color_soft");

  /** compose.crop_window 的同一套算法（比例）：回傳 [x0, y0, x1, y1]。 */
  function cropWindow(src, cell, focus, zoom) {
    const scale = Math.max(cell[0] / src[0], cell[1] / src[1]) * zoom;
    const cw = cell[0] / scale, ch = cell[1] / scale;
    const left = clamp(focus[0] * src[0] - cw / 2, 0, src[0] - cw);
    const top = clamp(focus[1] * src[1] - ch / 2, 0, src[1] - ch);
    return [left / src[0], top / src[1], (left + cw) / src[0], (top + ch) / src[1]];
  }

  T2C.tabs.panels = async (ctx, body, { n }) => {
    // 出圖 profile（N4）：project.yaml 的 comfy_profile 是這一章的預設，介面可以臨時換一組；
    // 換了就要重新抓一次資料，presets／default_preset 才是那一組的。
    const presetKey = "render.preset";
    const profileKey = "render.profile";
    const storedProfile = FE.store.get(profileKey, "");
    let data;
    try {
      data = await T2C.get("/api/chapter/panels", { chapter: n, profile: storedProfile || "" }, ctx);
    } catch (error) {
      if (error.name === "AbortError") throw error;
      if (storedProfile && /找不到出圖 profile/.test(error.message || "")) {
        FE.store.remove(profileKey);
        try {
          data = await T2C.get("/api/chapter/panels", { chapter: n, profile: "" }, ctx);
        } catch (retryErr) {
          if (retryErr.name === "AbortError") throw retryErr;
          error = retryErr;
        }
      }
      if (!data) {
        const isProfileErr = /找不到出圖 profile|comfy\.default_profile/.test(error.message || "");
        body.replaceChildren(h("div", { class: "stack" }, h("div", { class: "alert alert-err" }, error.message),
          h("p", {}, isProfileErr ? "請到「設定」→「出圖」檢查預設 profile 與 comfy.profiles。" : "先到「分鏡」分頁把分鏡修到能編譯。")));
        return;
      }
    }
    const storedPreset = FE.store.get(presetKey, "");
    const presetValue = data.presets.includes(storedPreset) ? storedPreset : data.default_preset;
    const preset = h("select", { "aria-label": "出圖預設", onchange: () => FE.store.set(presetKey, preset.value) },
      data.presets.map((p) => h("option", { value: p, selected: p === presetValue }, p === data.default_preset ? `${p}（預設）` : p)));
    const profiles = data.profiles || [];
    // 顯示文字來自 data.profile_info（[{name, kind, unet}]）：一組 profile＝ComfyUI 上的一組模型。
    // value 仍是 profile 名稱，送出與 FE.store 的行為不變。
    const profileInfo = data.profile_info || [];
    const infoOf = (name) => profileInfo.find((x) => x.name === name) || null;
    const unetOf = (x) => (x && x.unet) || "沒有指定模型";
    const kindLabel = (k) => ({ anima: "Anima", moss: "MOSS-Image" }[String(k || "").toLowerCase()] || k || "");
    const profileText = (name) => {
      const x = infoOf(name);
      const text = x ? `${name}（${kindLabel(x.kind)}）· ${unetOf(x)}` : name;
      return name === data.project_profile ? `${text}（這一章）` : text;
    };
    const profile = h("select", { "aria-label": "出圖 profile",
      title: `這一章預設用 ${data.project_profile}；同一臺 ComfyUI 一次只掛一組模型，換 profile 請先在 ComfyUI 換模型。`,
      onchange: () => {
        FE.toast(`${profile.value}：請先在 ComfyUI 換成這一組的模型（${unetOf(infoOf(profile.value))}）`, "warn");
        FE.store.set(profileKey, profile.value);
        FE.route();
      } },
      profiles.map((p) => h("option", { value: p, selected: p === data.profile }, profileText(p))));
    // 候選張數（「畫到 N 張」的 N）：留空＝project.yaml 的 candidates。和 profile／預設一樣，整章、這一頁、這一格都套用；
    // 加畫（more）與同 seed 重畫不看它。值記在瀏覽器，換頁、重新整理都還在。
    const candKey = "render.candidates";
    const candidates = h("input", { type: "number", min: 1, max: 12, step: 1, class: "t2c-num", value: FE.store.get(candKey, ""),
      placeholder: `專案設定（${data.candidates || 1}）`, "aria-label": "候選張數",
      title: "每格要有幾張候選；留空＝專案設定（project.yaml 的 candidates）。整章、這一頁、這一格的「畫到 N 張」都用這個值；「再加 N 張」不受影響。",
      oninput: () => { FE.store.set(candKey, candidates.value); draw(); } });
    const candValue = () => {
      const v = Number(candidates.value);
      return Number.isInteger(v) && v >= 1 && v <= 12 ? v : null;
    };
    /** 「畫到 N 張」的 N：候選張數欄位，留空＝專案設定。 */
    const target = () => candValue() || data.candidates || 1;
    const promptOpenKey = `render.prompt_open.${n}`;
    const promptOpen = new Set(FE.store.get(promptOpenKey, []));
    // body2 的 profile 會蓋掉下拉的（候選圖的「重畫」要用那一張自己的 profile）。
    const render = (body2) => {
      const payload = Object.assign({ chapter: n, preset: preset.value || null, profile: profile.value || null }, body2);
      if (!payload.more && payload.seed === undefined && candValue()) payload.candidates = candValue();
      return T2C.run("/api/task/render", payload);
    };
    const rendered = data.panels.filter((p) => p.candidates.length).length;
    const picked = data.panels.filter((p) => p.pick).length;
    const unpicked = data.panels.filter((p) => p.candidates.length && !p.pick);
    const anyScore = data.panels.some((p) => p.candidates.some((c) => scoreOf(c) !== null));
    const sortKey = "render.qasort";
    let sortByScore = FE.store.get(sortKey, true) !== false;

    // 未選圖的格：校對過就選最高分，沒校對過選第 1 張。
    async function pickAll() {
      try {
        let best = 0;
        for (const p of unpicked) {
          const top = ranked(p.candidates)[0];
          if (scoreOf(top) !== null) best += 1;
          await T2C.post("/api/chapter/pick", { chapter: n, panel: p.id, image: top.file }, ctx);
        }
        FE.toast(best ? `已替 ${unpicked.length} 格選圖（${best} 格依校對分數選最高分）` : `已替 ${unpicked.length} 格先選第 1 張`, "ok");
        FE.route();
      } catch (error) { FE.fail(error); }
    }

    // 看圖校對列（V6b）：狀態、校對按鈕。/api/qa/status 失敗不影響出圖頁。
    const reviewRow = h("div", { class: "row t2c-small pn-review" });
    (async () => {
      let info;
      try {
        info = (await T2C.get("/api/qa/status", { chapter: n }, ctx)).review;
      } catch (error) {
        if (error.name === "AbortError") return;
        reviewRow.replaceChildren(h("span", { class: "muted" }, `看圖校對：讀不到狀態（${error.message}）`));
        return;
      }
      if (!info) return;
      const run = (body) => T2C.run("/api/task/qa_review", Object.assign({ chapter: n }, body));
      const done = info.vision ? info.vision_done : info.color_done;
      reviewRow.replaceChildren(...[                   // replaceChildren 會把 null 印成字，先濾掉
        h("span", { class: "muted" }, "看圖校對："),
        info.vision
          ? h("span", { title: info.local ? "本機模型：校對前會請 ComfyUI 卸下模型；出圖批次跑完再校對" : "" },
            `${info.provider}${info.local ? "（本機）" : ""}，已校對 ${done}／${info.total} 張`)
          : h("span", { class: "muted", title: info.reason }, `沒有看圖模型，只做彩色檢查（已檢查 ${info.color_done}／${info.total} 張）`),
        info.total ? h("button", { class: "btn btn-sm", type: "button", title: "只校對每一格選定（或組版會暫用）的圖",
          onclick: () => run({ picks_only: true }) }, "校對選定的圖") : null,
        info.total ? h("button", { class: "btn btn-sm", type: "button", title: "校對這一章所有候選圖；校對過、圖沒換的會略過",
          onclick: () => run({}) }, "校對全部候選") : null,
        info.total && info.vision ? h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "不呼叫看圖模型，只量彩色殘留（很快）",
          onclick: () => run({ color_only: true }) }, "只做彩色檢查") : null,
        info.vision ? null : h("a", { class: "btn btn-sm btn-ghost", href: "#/settings", title: info.reason }, "指定看圖模型…"),
      ].filter(Boolean));
    })();

    /* ── 頁碼按鈕（第 N 頁 已選／格數）＋篩選按鈕＋這一頁的補圖、加畫：版面照 t2vn 的出圖分頁 ── */
    const filterKey = "render.filter";
    const FILTERS = [
      ["", "全部"],
      ["unpicked", "只看未選圖"],
      ["empty", "只看缺圖（0 候選）"],
      ["stale", "只看過期"],
      ["explore", "只看探索用"],
      ["picked", "只看已選"],
      ["flagged", "只看有問題"],
    ];
    const counts = {
      "": data.panels.length,
      unpicked: data.panels.filter((p) => !p.pick).length,
      empty: data.panels.filter((p) => !p.candidates.length).length,
      stale: data.panels.filter((p) => p.stale).length,
      explore: data.panels.filter((p) => exploreOf(p).length).length,
      picked,
      flagged: data.panels.filter(flagged).length,
    };
    const stored = FE.store.get(filterKey, "");
    let filter = FILTERS.some(([value]) => value === stored) ? stored : "";
    const matches = (p) => (
      filter === "unpicked" ? !p.pick
        : filter === "empty" ? !p.candidates.length
          : filter === "stale" ? !!p.stale
            : filter === "explore" ? exploreOf(p).length > 0
              : filter === "picked" ? !!p.pick
                : filter === "flagged" ? flagged(p)
                  : true
    );
    const pages = data.pages.slice();
    const pageKey = `chapter.page.${n}`;
    let activePage = FE.store.get(pageKey, null);
    if (activePage === null) activePage = FE.store.get(`render.page.${n}`, null);
    if (activePage !== "all" && !pages.includes(Number(activePage))) {
      const firstOpen = pages.find((pg) => data.panels.some((p) => p.page === pg && !p.pick));
      activePage = pages.length > 1 ? (firstOpen !== undefined ? firstOpen : pages[0]) : "all";
    } else if (activePage !== "all") {
      activePage = Number(activePage);
    }
    const morePerPageKey = "render.pagemore";
    let pageMore = Math.min(8, Math.max(1, Number(FE.store.get(morePerPageKey, 1)) || 1));
    const pageBar = h("div", { class: "row pn-pagebar" });
    const filterBar = h("div", { class: "row pn-filterbar" });
    const listHost = h("div", { class: "stack" });

    function setPage(pg) { activePage = pg; FE.store.set(pageKey, pg); draw(); }

    function draw() {
      pageBar.replaceChildren(...(pages.length > 1 ? [
        ...pages.map((pg) => {
          const rows = data.panels.filter((p) => p.page === pg);
          const done = rows.filter((p) => p.pick).length;
          const full = rows.length > 0 && done === rows.length;
          return h("button", { class: ["btn btn-sm", activePage === pg && "btn-primary", activePage !== pg && full && "pn-page-done"],
            type: "button", "aria-pressed": activePage === pg ? "true" : "false",
            title: `第 ${pg} 頁：已選 ${done}／${rows.length} 格`, onclick: () => setPage(pg) },
          `第 ${pg} 頁 ${done}/${rows.length}${full ? " ✓" : ""}`);
        }),
        h("button", { class: ["btn btn-sm", activePage === "all" ? "btn-primary" : "btn-ghost"], type: "button",
          onclick: () => setPage("all") }, `全部（${data.panels.length} 格）`),
      ] : []));

      const single = activePage !== "all" && pages.length > 1;
      const moreInput = h("input", { type: "number", min: 1, max: 8, step: 1, class: "t2c-num", value: pageMore, "aria-label": "每格再加幾張",
        oninput: () => {
          const v = Number(moreInput.value);
          if (Number.isInteger(v) && v >= 1 && v <= 8) { pageMore = v; FE.store.set(morePerPageKey, v); }
        } });
      const moreBtn = h("button", { class: "btn btn-sm btn-primary", type: "button", title: "這一頁每一格都再多畫幾張（新 seed，舊的候選留著）",
        onclick: () => render({ page: activePage, more: pageMore }) }, `第 ${activePage} 頁每格再加`);
      filterBar.replaceChildren(
        ...FILTERS.filter(([value]) => !value || counts[value]).map(([value, label]) => h("button", {
          class: ["btn btn-sm", filter === value ? "btn-primary" : "btn-ghost"], type: "button",
          title: value === "stale" ? "過期＝卡片的外觀改了、這一格要重畫" : value === "explore" ? "探索用＝有角色還沒有卡片：可以選圖，外觀是猜的，補上卡片後會列成過期"
            : value === "flagged" ? "看圖校對：選定（或組版會暫用）的那張有問題" : "",
          onclick: () => { filter = value; FE.store.set(filterKey, filter); draw(); },
        }, value ? `${label}（${counts[value]}）` : label)),
        ...(anyScore ? [h("label", { class: "row t2c-inline t2c-small", title: "候選圖依看圖校對的分數由高到低排；沒校對過的排後面" },
          h("input", { type: "checkbox", checked: sortByScore, onchange: (e) => { sortByScore = e.target.checked; FE.store.set(sortKey, sortByScore); draw(); } }),
          "依校對分數排序")] : []),
        ...(single ? [
          h("span", { class: "grow" }),
          h("button", { class: "btn btn-sm", type: "button", title: `這一頁每一格畫到 ${target()} 張（固定的前 ${target()} 個 seed，已經有的不重畫）`,
            onclick: () => render({ page: activePage }) }, `第 ${activePage} 頁畫到 ${target()} 張`),
          moreBtn, h("label", { class: "row t2c-inline" }, moreInput, "張"),
        ] : []));

      const draftBtn = (pg) => h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "實驗性：只花一次出圖，預覽這一頁的格數節奏與構圖（不進候選、不影響選圖）；成品仍以逐格出圖為準",
        onclick: () => T2C.run("/api/task/page_draft", { chapter: n, page: pg }) }, "整頁試稿（實驗）");
      const shownPages = single ? [activePage] : pages;
      const sections = shownPages.map((pg) => {
        const rows = data.panels.filter((p) => p.page === pg && matches(p));
        if (!rows.length) return null;
        return h("section", { class: "stack t2c-tight" },
          single ? h("div", { class: "row" }, h("span", { class: "grow" }), draftBtn(pg))
            : h("div", { class: "row" }, h("h2", { class: "t2c-h2 grow" }, `第 ${pg} 頁`), draftBtn(pg),
              h("button", { class: "btn btn-sm", type: "button", title: `這一頁每一格畫到 ${target()} 張（已經有的不重畫）`,
                onclick: () => render({ page: pg }) }, `畫到 ${target()} 張`)),
          h("div", { class: "pn-grid" }, rows.map((p) => panelCard(p))));
      }).filter(Boolean);
      listHost.replaceChildren(...(sections.length ? sections
        : [h("div", { class: "empty" }, filter ? "這一頁沒有符合篩選條件的格子。" : "這一章還沒有格子。")]));
    }

    // 上面一張卡：這一章的狀態、出圖設定（profile → 預設 → 候選張數，出圖與補圖共用）、整章的動作。
    // 下面一張卡：頁碼、篩選、這一頁的補圖與加畫、每一格。
    body.replaceChildren(h("div", { class: "stack" },
      FE.section(`第 ${n} 章 · 出圖`, {
        color: "accent", id: "ms-pn-controls",
        sub: `已出圖 ${rendered}／${data.panels.length} 格，已選圖 ${picked}／${data.panels.length} 格`,
      },
        h("div", { class: "pn-controls stack t2c-tight" },
          h("b", { class: "t2c-small" }, "出圖設定（整章、這一頁、這一格出圖都用這一組）"),
          h("div", { class: "row pn-settings" },
            profiles.length ? h("label", { class: "field" }, h("span", { class: "t2c-small" }, "出圖 profile（哪一組模型）"), profile) : null,
            data.presets.length ? h("label", { class: "field" }, h("span", { class: "t2c-small" }, "出圖預設（步數／cfg）"), preset) : null,
            h("label", { class: "field pn-cand-field" }, h("span", { class: "t2c-small" }, "候選張數（留空＝專案設定）"), candidates)),
          profiles.length ? h("p", { class: "muted t2c-small" }, "同一臺 ComfyUI 一次只掛一組模型；換 profile 請先在 ComfyUI 換模型。") : null),
        h("div", { class: "row" },
          h("button", { class: "btn btn-primary", type: "button", title: "整章每一格畫到候選張數（固定的前 N 個 seed，已經有的不重畫）", onclick: () => render({}) }, "整章出圖（每格畫到候選張數）"),
          h("button", { class: "btn", type: "button", disabled: !unpicked.length, onclick: pickAll,
            title: "把還沒選圖、但已經有候選圖的格子先選一張：校對過的選最高分，沒校對過的選第 1 張（之後隨時可換）" },
          unpicked.length ? `未選圖先選${anyScore ? "最高分" : "第 1 張"}（${unpicked.length} 格）` : `未選圖先選${anyScore ? "最高分" : "第 1 張"}`),
          h("span", { class: "grow" }),
          h("a", { class: "btn", href: FE.hash("chapter", n, { tab: "letter" }) }, "下一步：嵌字 →")),
        reviewRow,
        h("p", { class: "muted t2c-small" }, "出完在下面每格挑一張（點縮圖就是選它；沒選的格組版時暫用第一張）；組版與下載在「頁面與輸出」分頁。"),
        h("p", { class: "muted t2c-small" }, "「畫到 N 張」：每格有一串固定的 seed，畫齊前 N 張，已經有的跳過（再按一次不會多畫）。「再加 N 張」：一定再多畫 N 張新的。")),
      h("section", { class: "card stack" }, pageBar, filterBar, listHost)));
    draw();

    // 整頁試稿（實驗）：任務結束後把圖放在視窗裡看；圖在 build/draft/，不是候選
    T2C.onJobEnd(ctx, (job, r) => {
      if (!r.draft) return;
      FE.modal({ title: "整頁試稿（實驗：只看格數節奏與構圖，成品以逐格出圖為準）",
        body: h("img", { src: T2C.img(r.draft), alt: r.draft, style: "max-width:100%;max-height:75vh;display:block;margin:auto" }),
        foot: (done) => [h("button", { class: "btn", type: "button", onclick: () => done() }, "關閉")] });
    }, n);

    /* ── 這一格的提示詞（1.23.0）── */

    function promptBlock(p) {
      const edited = Array.isArray(p.prompt_edit) ? p.prompt_edit : [];
      const host = h("div", { class: "stack t2c-tight" });
      const details = h("details", { class: "pn-prompt", open: promptOpen.has(p.id) },
        h("summary", {}, "提示詞", edited.length ? h("span", { class: "chip chip-warn", title: `手動改了：${edited.join("、")}` }, "已手動修改") : null),
        host);
      const load = () => loadPrompt(p, host);
      details.addEventListener("toggle", () => {
        if (details.open) promptOpen.add(p.id); else promptOpen.delete(p.id);
        FE.store.set(promptOpenKey, Array.from(promptOpen));
        if (details.open && !host.childElementCount) load();
      });
      if (details.open) load();
      return details;
    }

    async function loadPrompt(p, host) {
      host.replaceChildren(h("p", { class: "muted t2c-small" }, "讀取中…"));
      let info;
      try {
        info = await T2C.get("/api/chapter/panel_prompt", { chapter: n, panel: p.id, profile: profile.value || "" }, ctx);
      } catch (error) {
        if (error.name === "AbortError") throw error;
        host.replaceChildren(h("div", { class: "alert alert-err" }, error.message));
        return;
      }
      drawPrompt(p, host, info);
    }

    function drawPrompt(p, host, info) {
      const area = (value, rows, attrs) => {
        const el = h("textarea", Object.assign({ rows, spellcheck: "false", class: "pn-prompt-text" }, attrs || {}));
        el.value = value || "";
        return el;
      };
      const pretty = (text) => { try { return JSON.stringify(JSON.parse(text), null, 2); } catch (e) { return text; } };
      const isMoss = (info.format || info.kind) === "moss";      // P3：依 profile 的提示詞格式（不是 kind）
      const add = area(info.edit.add, 2, { placeholder: isMoss ? "接在自動產生的描述後面，例如：dramatic rim light, low angle" : "接在最後一行後面，例如：dramatic rim light, @artist name" });
      const negAdd = area(info.edit.negative_add, 2, { placeholder: "接在負向提示詞後面，例如：extra fingers, blurry" });
      const replace = area(info.edit.replace, 8, { placeholder: "留空＝不取代。填了就原樣送出這一段，不再跟著視覺聖經與分鏡變" });
      const negReplace = area(info.edit.negative_replace, 2, { placeholder: "留空＝不取代" });
      const save = async (edit) => {
        try {
          await T2C.post("/api/chapter/panel_prompt", { chapter: n, panel: p.id, profile: profile.value || null, edit }, ctx);
          FE.toast(Object.values(edit).some((v) => v && v.trim()) ? `已存 ${p.id} 的提示詞（下次畫這一格就用新的）` : `已還原 ${p.id} 的提示詞`, "ok");
          FE.route();
        } catch (error) { if (error.name !== "AbortError") FE.fail(error); }
      };
      const current = () => ({ add: add.value, negative_add: negAdd.value, replace: replace.value, negative_replace: negReplace.value });
      host.replaceChildren(
        h("p", { class: "muted t2c-small" },
          `profile ${info.profile}（${info.kind === "anima" ? "Anima" : info.kind === "moss" ? "MOSS-Image" : info.kind}）· 格式：${isMoss ? "MOSS 的 JSON" : "Anima 的標籤＋句子"} · ${info.width}×${info.height} · seed ${info.seeds.join("、")}`),
        ...(info.warnings || []).map((w) => h("div", { class: "alert alert-warn t2c-small" }, w)),
        ...(info.validation || []).map((v) => h("div", { class: ["alert t2c-small", v.level === "error" ? "alert-err" : "alert-warn"] }, `${v.level === "error" ? "預檢錯誤" : "預檢警告"}：${v.path ? v.path + " — " : ""}${v.message}`)),
        h("label", { class: "field" }, h("span", { class: "t2c-small" }, "實際送出：正向（唯讀）"),
          area(pretty(info.positive), 6, { readonly: true })),
        h("label", { class: "field" }, h("span", { class: "t2c-small" }, "實際送出：負向（唯讀）"),
          area(info.negative, 2, { readonly: true })),
        h("label", { class: "field" }, h("span", { class: "t2c-small" }, "追加：正向"), add),
        h("label", { class: "field" }, h("span", { class: "t2c-small" }, "追加：負向"), negAdd),
        h("details", { open: !!(info.edit.replace || info.edit.negative_replace) },
          h("summary", { class: "t2c-small" }, "整段取代（進階）"),
          h("div", { class: "stack t2c-tight" },
            h("div", { class: "row t2c-tight" },
              h("span", { class: "t2c-small grow" }, isMoss ? "正向（MOSS-Image 要 JSON：summary＋items）" : "正向"),
              h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "把自動產生的提示詞放進來當起點",
                onclick: () => { replace.value = pretty(info.auto_positive); } }, "複製自動產生的")),
            replace,
            h("span", { class: "t2c-small" }, "負向"), negReplace)),
        h("div", { class: "row t2c-tight" },
          h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: () => save(current()) }, "存這一格的提示詞"),
          h("button", { class: "btn btn-sm", type: "button", disabled: !Object.values(info.edit).some((v) => v),
            onclick: async () => { if (await FE.confirm(`清掉 ${p.id} 的所有手動修改，回到自動產生的提示詞？`, { ok: "還原" })) save({}); } }, "還原成自動產生的"),
          h("span", { class: "muted t2c-small" }, "存了之後這一格會列成「過期」，提醒舊的候選圖是用舊提示詞畫的。")));
    }

    function panelCard(p) {
      const chosen = p.pick && p.pick.image;
      const explore = exploreOf(p);
      const exploring = explore.length > 0;       // 探索用：可以選圖（P4），只標示
      const order = sortByScore ? ranked(p.candidates) : p.candidates;
      const thumbs = order.map((c) => h("figure", { class: ["pn-cand", c.file === chosen && "pn-picked"] },
        h("button", { class: "pn-thumb", type: "button",
          title: `選這張（seed ${c.seed}${c.preset ? "，" + c.preset : ""}${c.profile ? "，profile " + c.profile : ""}）`
            + (exploring ? `\n探索用：${explore.join("、")} 還沒有卡片，外觀是猜的；補上卡片後這一格會列成過期` : ""),
          onclick: () => choose(p, c.file) },
          h("img", { src: T2C.img(`${data.renders}/${c.file}`, THUMB), alt: c.file, loading: "lazy" })),
        qaLine(c),
        h("figcaption", { class: "row t2c-tight" },
          h("span", { class: "grow t2c-small" }, `s${c.seed}`, c.preset ? h("span", { class: "chip" }, c.preset) : null,
            c.profile ? h("span", { class: "chip chip-info", title: `出圖 profile：${c.profile}` }, c.profile) : null,
            c.edit ? h("span", { class: "chip chip-info", title: "局部修圖的結果（來源與標記記在 build/edit/）" }, "修圖版") : null,
            c.file === chosen ? T2C.chip("已選", "ok") : null),
          h("a", { class: "btn btn-sm btn-ghost", href: T2C.img(`${data.renders}/${c.file}`), target: "_blank", rel: "noopener", title: "看原圖" }, "原圖"),
          h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "在圖上畫標記，請編輯模型只改標記處（存成新候選）",
            onclick: () => T2C.editImage({ chapter: n, file: c.file, panel: p.id, url: T2C.img(`${data.renders}/${c.file}`) }) }, "修圖"),
          c.edit ? null : h("button", { class: "btn btn-sm btn-ghost", type: "button", title: "用同一個 seed 重畫（覆蓋這張）",
            onclick: async () => { if (await FE.confirm(`用 seed ${c.seed} 重畫並覆蓋 ${c.file}？`, { ok: "重畫" })) render({ panel: p.id, seed: c.seed, preset: c.preset || null, profile: c.profile || null }); } }, "重畫"),
          h("button", { class: "btn btn-sm btn-ghost", type: "button", disabled: c.file === chosen,
            title: c.file === chosen ? "已選中的那張不能刪；先改選別張" : "刪掉這張候選圖",
            onclick: async () => {
              if (c.file === chosen) return;
              if (!(await FE.confirm(`刪掉 ${c.file}？不能復原。`, { danger: true, ok: "刪除" }))) return;
              try {
                await T2C.post("/api/chapter/renders/delete", { chapter: n, names: [c.file] }, ctx);
                FE.toast("已刪除 1 張候選圖", "ok");
                FE.route();
              } catch (error) { FE.fail(error); }
            } }, "✕"))));
      return h("article", { class: ["card card-flat stack t2c-tight pn-card", !p.candidates.length && "pn-empty"] },
        h("div", { class: "row" }, h("b", {}, `第 ${p.page} 頁第 ${p.slot} 格`), h("code", { class: "t2c-small" }, p.id),
          h("span", { class: "muted t2c-small grow" }, `${p.gen_size[0]}×${p.gen_size[1]}`),
          p.stale ? h("span", { class: "chip chip-warn", title: (p.stale_reasons || []).join("\n") }, "過期：要重畫") : null,
          p.precheck && p.precheck.errors ? h("span", { class: "chip chip-err", title: "MOSS Layout JSON 預檢有錯，出圖會被擋下；到「提示詞」看哪個欄位" }, `預檢錯誤 ${p.precheck.errors}`) : null,
          p.precheck && !p.precheck.errors && p.precheck.warns ? h("span", { class: "chip chip-warn", title: "預檢警告：不擋出圖，但可能出廢圖；到「提示詞」看細節" }, `預檢警告 ${p.precheck.warns}`) : null,
          p.pick ? h("button", { class: "btn btn-sm", type: "button", onclick: () => cropDialog(p) }, `裁切${p.pick.zoom > 1 || p.pick.focus[0] !== 0.5 || p.pick.focus[1] !== 0.5 ? "（已調）" : ""}`) : null),
        exploring ? h("div", { class: "row t2c-tight" }, explore.map((cid) => T2C.chip(`探索用：還沒有 ${cid} 的卡片`, "warn"))) : null,
        exploring ? h("ul", { class: "t2c-small muted" }, (p.unresolved || []).map((row) => h("li", {},
          `「${row.id}」還沒有卡片`,
          row.suggest && row.suggest.length ? `：你是不是要對應到${row.suggest.map((x) => `「${x}」`).join(" 或 ")}？` : ""))) : null,
        exploring ? h("p", { class: "t2c-small muted" }, "探索用：這幾個角色的外觀是猜的。可以先選圖、進頁面；補上卡片（或到「分鏡」分頁對應到既有卡片、標為臨時角色）之後，這一格會自動列成過期，再重畫。") : null,
        exploring ? h("a", { class: "btn btn-sm", href: FE.hash("chapter", n, { tab: "storyboard" }) }, "到分鏡頁修角色 →") : null,
        p.stale && (p.stale_reasons || []).length ? h("ul", { class: "t2c-small muted" }, p.stale_reasons.map((t) => h("li", {}, t))) : null,
        h("p", { class: "t2c-small pn-scene" }, p.scene),
        p.lines.length ? h("p", { class: "t2c-small muted" }, p.lines.map((t) => `「${t.replace(/\n/g, "")}」`).join("")) : null,
        p.candidates.length ? h("div", { class: "pn-cands" }, thumbs) : h("div", { class: "empty" }, "還沒有出圖"),
        h("div", { class: "row t2c-tight" },
          h("button", { class: ["btn btn-sm", p.candidates.length < target() && "btn-primary"], type: "button",
            title: `這一格畫到 ${target()} 張（固定的前 ${target()} 個 seed，已經有的不重畫）`, onclick: () => render({ panel: p.id }) }, `畫到 ${target()} 張`),
          h("button", { class: "btn btn-sm", type: "button", title: "這一格再多畫一張（新 seed，舊的候選留著）", onclick: () => render({ panel: p.id, more: 1 }) }, "再加 1 張")),
        promptBlock(p));
    }

    /** 縮圖下面一行：校對分數＋問題（沒校對過就不顯示）。 */
    function qaLine(c) {
      const score = scoreOf(c);
      if (score === null) return null;
      const issues = issuesOf(c);
      const what = (c.qa.checked || []).includes("vision") ? `看圖校對${c.qa.model ? "（" + c.qa.model + "）" : ""}` : "只做了彩色檢查";
      return h("div", { class: "row t2c-tight pn-qa", title: `${what}：${issues.length ? issues.map((i) => i.text).join("、") : "沒發現問題"}` },
        h("span", { class: `chip chip-${scoreKind(score)}` }, `${score} 分`),
        ...issues.map((i) => T2C.chip(i.text.length > 14 ? i.text.slice(0, 13) + "…" : i.text, i.code === "color_soft" ? "info" : "warn")));
    }

    async function choose(p, file) {
      try {
        await T2C.post("/api/chapter/pick", { chapter: n, panel: p.id, image: file }, ctx);
        FE.route();
      } catch (error) { FE.fail(error); }
    }

    /* ── 裁切 ── */
    function cropDialog(p) {
      const st = { focus: p.pick.focus.slice(), zoom: p.pick.zoom, fit_bg: p.pick.fit_bg || "white", src: null };
      const imgUrl = T2C.img(`${data.renders}/${p.pick.image}`, 900);
      const img = h("img", { src: imgUrl, class: "pn-crop-img", alt: p.pick.image, draggable: "false" });
      const overlay = svg("svg", { class: "pn-crop-overlay", viewBox: "0 0 1000 1000", preserveAspectRatio: "none" });
      const stage = h("div", { class: "pn-crop-stage" }, img, overlay);
      const preview = h("img", { class: "pn-crop-preview", alt: "裁切後" });
      const zoom = h("input", { type: "range", min: 0.5, max: 4, step: 0.05, value: st.zoom, oninput: () => { st.zoom = Number(zoom.value); zoomLabel.textContent = `${st.zoom.toFixed(2)}×`; draw(); } });
      const zoomLabel = h("span", {}, `${st.zoom.toFixed(2)}×`);
      const fitBgSel = h("select", { value: st.fit_bg, onchange: () => { st.fit_bg = fitBgSel.value; draw(); } },
        h("option", { value: "white" }, "純白"),
        h("option", { value: "blur" }, "模糊延伸"),
        h("option", { value: "blur_dark" }, "模糊延伸（暗角）"),
        h("option", { value: "edge_grad" }, "邊緣漸層"),
        h("option", { value: "tone" }, "網點半色調"),
        h("option", { value: "focus_lines" }, "集中線"),
        h("option", { value: "black" }, "純黑"));
      fitBgSel.value = st.fit_bg;
      let timer = null;
      function draw() {
        if (!st.src) return;
        const [x0, y0, x1, y1] = cropWindow(st.src, p.cell_size, st.focus, st.zoom);
        overlay.replaceChildren(
          svg("path", { class: "pn-crop-shade", d: `M0 0H1000V1000H0Z M${x0 * 1000} ${y0 * 1000}V${y1 * 1000}H${x1 * 1000}V${y0 * 1000}Z`, "fill-rule": "evenodd" }),
          svg("rect", { class: "pn-crop-rect", x: x0 * 1000, y: y0 * 1000, width: (x1 - x0) * 1000, height: (y1 - y0) * 1000 }),
          svg("circle", { class: "pn-crop-focus", cx: st.focus[0] * 1000, cy: st.focus[1] * 1000, r: 8 }));
        clearTimeout(timer);
        timer = setTimeout(() => {
          preview.src = `/api/chapter/crop.jpg?${new URLSearchParams({ project: T2C.project(), chapter: n, panel: p.id, image: p.pick.image, fx: st.focus[0], fy: st.focus[1], zoom: st.zoom, fit_bg: st.fit_bg, w: 420 })}`;
        }, 150);
      }
      img.addEventListener("load", () => { st.src = [img.naturalWidth, img.naturalHeight]; draw(); });
      const setFocus = (e) => {
        const r = overlay.getBoundingClientRect();
        st.focus = [r3(clamp((e.clientX - r.left) / r.width, 0, 1)), r3(clamp((e.clientY - r.top) / r.height, 0, 1))];
        draw();
      };
      overlay.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        setFocus(e);
        const move = (ev) => setFocus(ev);
        const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", up);
      });
      FE.modal({
        title: `裁切：第 ${p.page} 頁第 ${p.slot} 格`,
        wide: true,
        body: h("div", { class: "pn-crop" },
          h("div", { class: "stack" }, stage, h("p", { class: "muted t2c-small" }, "點或拖曳選焦點（框會盡量以它為中心）；框外的部分不會出現在頁面上。")),
          h("div", { class: "stack" }, h("b", {}, "格子裡的樣子"), preview,
            h("label", { class: "row t2c-inline" }, "放大", zoom, zoomLabel),
            h("label", { class: "row t2c-inline" }, "留白背景", fitBgSel))),
        foot: (done) => [
          h("button", { class: "btn", type: "button", onclick: () => { st.focus = [0.5, 0.5]; st.zoom = 1; st.fit_bg = "white"; zoom.value = 1; zoomLabel.textContent = "1.00×"; fitBgSel.value = "white"; draw(); } }, "回到預設"),
          h("button", { class: "btn", type: "button", onclick: () => done(null) }, "取消"),
          h("button", { class: "btn btn-primary", type: "button", onclick: async () => {
            try {
              await T2C.post("/api/chapter/pick", { chapter: n, panel: p.id, focus: st.focus, zoom: st.zoom, fit_bg: st.fit_bg }, ctx);
              done(true);
              FE.route();
            } catch (error) { FE.fail(error); }
          } }, "存檔"),
        ],
      });
    }
  };
})();
