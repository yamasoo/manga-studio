// 作品櫃（首頁 #/）：支援卡片/列表雙視圖、自動封面圖、類型標記（小說轉漫 / 漫畫譯嵌）、新建與舊專案匯入
(function () {
  "use strict";

  const { h } = FE;

  // t2x-suite 深連結：#/open?pid=<專案ID> 直接開專案；#/open?ns=<Novel Studio 書資料夾名或完整路徑>
  // 已匯入過就開那個專案，沒有就帶到「匯入小說」並預填書資料夾。
  PAGES.open = async (ctx) => {
    ctx.crumbs([{ label: "作品櫃", href: "#/" }, { label: "開啟中…" }]);
    const q = ctx.query || {};
    const pid = String(q.pid || "").trim();
    const ns = String(q.ns || "").trim();
    try {
      if (pid) {
        const res = await FE.api("/api/projects/" + encodeURIComponent(pid));
        if (ctx.active && !ctx.active()) return;
        CS.openProject(res.project);
        return;
      }
      if (ns) {
        const res = await FE.api("/api/projects/find?ns=" + encodeURIComponent(ns));
        if (ctx.active && !ctx.active()) return;
        const hits = res.projects || [];
        if (hits.length === 1) {
          CS.openProject(hits[0]);
          return;
        }
        if (hits.length > 1) {
          ctx.view(h("div", { class: "cs-page" },
            h("h1", {}, "這本書有 " + hits.length + " 個漫畫專案"),
            h("div", { class: "cs-card" }, ...hits.map((p) => h("div", { class: "cs-row", style: "margin:6px 0" },
              h("a", { href: "#", onclick: (e) => { e.preventDefault(); CS.openProject(p); } }, p.title || p.id),
              h("span", { class: "cs-sub" }, p.id))))));
          return;
        }
        FE.store.set("cs.prefill_ns", res.suggest_path || ns);
        CS.toast("這本書還沒有漫畫專案，請確認資料夾後按匯入");
        location.hash = "#/import-novel";
        return;
      }
    } catch (err) {
      CS.toast("開啟失敗：" + (err.message || err), "error");
    }
    location.hash = "#/";
  };

  PAGES.home = async (ctx) => {
    CS.setProject("", "", "mixed");
    ctx.crumbs([{ label: "作品櫃" }]);
    let viewMode = FE.store.get("shelf.view", "card");
    if (viewMode !== "card" && viewMode !== "list") viewMode = "card";

    function coverEl(p, w, ht) {
      if (p.cover_url) {
        return h("img", {
          src: p.cover_url,
          alt: p.title,
          loading: "lazy",
          style: "width:" + w + "px;height:" + ht + "px;object-fit:cover;border-radius:6px;border:1px solid var(--line,#ddd);flex-shrink:0;background:rgba(0,0,0,0.04)",
        });
      }
      const ch = (p.title || "漫").slice(0, 1);
      const bg = p.kind === "novel" ? "linear-gradient(135deg,#2c4f8c,#3d7c68)" : "linear-gradient(135deg,#8a3b2e,#b45309)";
      return h("div", {
        style: "width:" + w + "px;height:" + ht + "px;border-radius:6px;flex-shrink:0;display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700;font-size:" + Math.round(w * 0.42) + "px;background:" + bg,
      }, ch);
    }

    function statBadges(p) {
      const st = p.stats || {};
      if (p.kind === "novel") {
        return [
          CS.badge("小說 " + (st.source_novels || 0) + " 章"),
          CS.badge("分鏡 " + (st.create_storyboards || 0), st.create_storyboards ? "ok" : ""),
          CS.badge("成頁 " + (st.create_composed || 0) + " 頁", st.create_composed ? "ok" : ""),
        ];
      }
      if (p.kind === "comic") {
        return [
          CS.badge("原圖 " + (st.source_pages || 0) + " 頁"),
          CS.badge("譯嵌 " + (st.translate_rendered || 0) + " 頁", st.translate_rendered ? "ok" : ""),
          CS.badge("分鏡 " + (st.frames_detected || 0) + " 檔", st.frames_detected ? "ok" : ""),
        ];
      }
      return [
        CS.badge("原圖 " + (st.source_pages || 0) + " 頁"),
        CS.badge("小說 " + (st.source_novels || 0) + " 章"),
        CS.badge("譯嵌 " + (st.translate_rendered || 0) + " 頁", st.translate_rendered ? "ok" : ""),
      ];
    }

    async function render() {
      const data = await FE.api("/api/projects");
      if (ctx.active && !ctx.active()) return;
      const projects = data.projects || [];

      const createBtn = h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: openCreateModal }, "＋ 新建漫畫專案");
      const importBtn = h("button", { class: "btn btn-sm", type: "button", onclick: openLegacyModal }, "匯入舊專案");
      const sampleBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          const res = await FE.api("/api/projects/from-sample", { method: "POST", body: {} });
          CS.toast("已複製範例專案：" + res.project.title);
          CS.openProject(res.project);
        },
      }, "複製範例《屋頂的便當》");

      const cardBtn = h("button", {
        class: "btn btn-sm" + (viewMode === "card" ? " btn-primary" : ""),
        type: "button",
        onclick: () => { viewMode = "card"; FE.store.set("shelf.view", "card"); render(); },
      }, "▦ 卡片");
      const listBtn = h("button", {
        class: "btn btn-sm" + (viewMode === "list" ? " btn-primary" : ""),
        type: "button",
        onclick: () => { viewMode = "list"; FE.store.set("shelf.view", "list"); render(); },
      }, "☰ 列表");

      const head = h("div", { class: "cs-head" },
        h("div", {},
          h("h1", {}, "作品櫃"),
          h("p", { class: "cs-sub cs-mono" }, "作品庫位置：" + (data.library || "")),
        ),
        h("div", { class: "cs-row" }, cardBtn, listBtn, sampleBtn, importBtn, createBtn),
      );

      async function onDelete(p) {
        if (!(await FE.confirm("確定刪除專案「" + p.title + "」？（將移除磁碟上該資料夾）", { danger: true, ok: "刪除" }))) return;
        await FE.api("/api/projects/" + encodeURIComponent(p.id), { method: "DELETE" });
        CS.toast("已刪除專案");
        render();
      }

      let body;
      if (!projects.length) {
        body = h("div", { class: "cs-card" },
          h("div", { class: "cs-card-title" }, "還沒有任何漫畫專案"),
          h("p", { class: "cs-sub" }, "請由左側「匯入漫畫（譯嵌／分鏡）」、「匯入小說（轉漫畫）」或「匯入動畫（轉漫畫）」建立作品，或匯入舊專案資料夾。"),
          h("div", { class: "cs-row" },
            h("a", { class: "btn btn-primary", href: "#/import-comic" }, "匯入漫畫"),
            h("a", { class: "btn btn-primary", href: "#/import-novel" }, "匯入小說"),
            h("a", { class: "btn btn-primary", href: "#/import-video" }, "匯入動畫"),
            h("button", { class: "btn", type: "button", onclick: openLegacyModal }, "匯入舊專案"),
          ),
        );
      } else if (viewMode === "list") {
        body = h("table", { class: "cs-table" },
          h("thead", {},
            h("tr", {},
              h("th", {}, "作品"),
              h("th", {}, "類型"),
              h("th", {}, "進度"),
              h("th", {}, "操作"),
            ),
          ),
          h("tbody", {},
            ...projects.map((p) => {
              const openFn = (e) => { e.preventDefault(); CS.openProject(p); };
              return h("tr", {},
                h("td", {},
                  h("div", { class: "cs-row" },
                    h("a", { href: "#", onclick: openFn }, coverEl(p, 42, 58)),
                    h("div", {},
                      h("a", { href: "#", onclick: openFn, style: "font-weight:600", "data-i18n-skip": "" }, p.title),
                      h("div", { class: "cs-sub cs-mono", "data-i18n-skip": "" }, p.id),
                    ),
                  ),
                ),
                h("td", {}, CS.kindBadge(p.kind)),
                h("td", {}, h("div", { class: "cs-badges" }, ...statBadges(p))),
                h("td", {},
                  h("div", { class: "cs-row" },
                    h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: openFn }, p.kind === "novel" ? "開啟小說轉漫" : "開啟專案"),
                    h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => onDelete(p) }, "刪除"),
                  ),
                ),
              );
            }),
          ),
        );
      } else {
        body = h("div", { class: "cs-grid" },
          ...projects.map((p) => {
            const openFn = (e) => { e.preventDefault(); CS.openProject(p); };
            return h("div", { class: "cs-card" },
              h("div", { style: "display:flex;gap:12px;align-items:flex-start" },
                h("a", { href: "#", onclick: openFn }, coverEl(p, 78, 110)),
                h("div", { style: "flex:1;min-width:0;display:flex;flex-direction:column;gap:8px" },
                  h("div", { class: "cs-row" },
                    CS.kindBadge(p.kind),
                    p.source && p.source.kind === "video_ingest" ? CS.badge("動畫轉漫") : null,
                    CS.badge(p.reading === "ltr" ? "左翻" : "右翻"),
                  ),
                  h("a", { href: "#", onclick: openFn, style: "font-weight:700;font-size:1.02rem;word-break:break-word", "data-i18n-skip": "" }, p.title),
                  h("div", { class: "cs-badges" }, ...statBadges(p)),
                ),
              ),
              h("div", { class: "cs-row" },
                h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: openFn }, p.kind === "novel" ? "開啟小說轉漫" : "開啟專案"),
                h("button", { class: "btn btn-sm btn-ghost", type: "button", onclick: () => onDelete(p) }, "刪除"),
              ),
            );
          }),
        );
      }

      ctx.view(h("div", { class: "cs-page" }, head, body));
    }

    function openCreateModal() {
      const titleInput = h("input", { type: "text", placeholder: "例如：屋頂的便當" });
      const kindSel = h("select", {},
        h("option", { value: "novel" }, "小說轉漫畫（原著小說 → 劇本 → 分鏡 → 出圖）"),
        h("option", { value: "comic" }, "漫畫譯嵌／分鏡（原圖／ZIP → 翻譯嵌字或分鏡切格）"),
        h("option", { value: "mixed" }, "複合專案（同時顯示全部模組）"),
      );
      const readingSel = h("select", {},
        h("option", { value: "rtl" }, "右翻（日式漫畫）"),
        h("option", { value: "ltr" }, "左翻（歐美／條漫）"),
      );
      const styleSel = h("select", {},
        h("option", { value: "jp_bw" }, "日式黑白頁漫"),
        h("option", { value: "jp_color" }, "日式彩色頁漫"),
        h("option", { value: "us_color" }, "美式著色"),
      );

      FE.modal({
        title: "新建漫畫專案（comic.json）",
        body: h("div", {},
          CS.field("專案類型", kindSel),
          CS.field("作品名稱", titleInput),
          CS.field("閱讀方向", readingSel),
          CS.field("創作畫風（供小說轉漫使用）", styleSel),
        ),
        foot: (close) => [
          h("button", { class: "btn", type: "button", onclick: () => close() }, "取消"),
          h("button", {
            class: "btn btn-primary",
            type: "button",
            onclick: async () => {
              const title = titleInput.value.trim();
              if (!title) { CS.toast("請輸入作品名稱", "warn"); return; }
              const res = await FE.api("/api/projects", {
                method: "POST",
                body: { title, kind: kindSel.value, reading: readingSel.value, style: styleSel.value },
              });
              close();
              CS.toast("已建立專案：" + res.project.title);
              location.hash = "#/project/" + encodeURIComponent(res.project.id);
            },
          }, "建立"),
        ],
      });
    }

    function openLegacyModal() {
      const pathInput = h("input", { type: "text", placeholder: "例如：E:\\comics2text\\works\\demo", style: "flex:1" });
      const pickBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          const p = await CS.pickPath("dir", "選擇舊專案資料夾");
          if (p) pathInput.value = p;
        },
      }, "選資料夾…");
      const titleInput = h("input", { type: "text", placeholder: "留空則沿用原作品名稱" });

      FE.modal({
        title: "無損匯入舊專案",
        body: h("div", {},
          CS.field("舊專案資料夾路徑", h("div", { class: "cs-row" }, pathInput, pickBtn), "支援 comics2text (work.json)、comic frame / text2comics (project.yaml)。原資料夾只讀不改。"),
          CS.field("新專案名稱（選填）", titleInput),
        ),
        foot: (close) => [
          h("button", { class: "btn", type: "button", onclick: () => close() }, "取消"),
          h("button", {
            class: "btn btn-primary",
            type: "button",
            onclick: async () => {
              const src = pathInput.value.trim();
              if (!src) { CS.toast("請輸入舊專案資料夾路徑", "warn"); return; }
              const res = await FE.api("/api/projects/import-legacy", {
                method: "POST",
                body: { source_dir: src, title: titleInput.value.trim() },
              });
              close();
              CS.toast("匯入成功（來源類型：" + res.kind + "）");
              location.hash = "#/project/" + encodeURIComponent(res.project.id);
            },
          }, "開始匯入"),
        ],
      });
    }

    await render();
    // #/new 導向 #/?new=1：直接開啟統一的新建專案對話框。
    if (ctx.query && (ctx.query.new === "1" || ctx.query.new === "true")) openCreateModal();
  };
})();
