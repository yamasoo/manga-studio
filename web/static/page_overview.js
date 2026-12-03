// 專案總覽（#/project/:id）：依專案類型（novel / comic / mixed）乾淨區分顯示的模組與素材區
(function () {
  "use strict";

  const { h } = FE;

  PAGES["project/:id"] = async (ctx) => {
    const pid = ctx.params.id;

    async function render() {
      const data = await FE.api("/api/projects/" + encodeURIComponent(pid));
      if (ctx.active && !ctx.active()) return;
      const p = data.project;
      const st = p.stats || {};
      const kind = p.kind || "mixed";
      CS.setProject(p.id, p.title, kind);
      ctx.crumbs([{ label: "作品櫃", href: "#/" }, { label: p.title }]);

      const showComic = kind === "comic" || kind === "mixed";
      const showNovel = kind === "novel" || kind === "mixed";

      let pages = [];
      if (showComic) {
        const pagesRes = await FE.api("/api/projects/" + encodeURIComponent(pid) + "/source/pages");
        if (ctx.active && !ctx.active()) return;
        pages = pagesRes.pages || [];
      }

      const toggleKindBtn = kind !== "mixed"
        ? h("button", {
            class: "btn btn-sm btn-ghost",
            type: "button",
            onclick: async () => {
              await FE.api("/api/projects/" + encodeURIComponent(pid), { method: "PATCH", body: { kind: "mixed" } });
              CS.toast("已切換為複合模式（顯示全部模組）");
              render();
            },
          }, "顯示全部模組")
        : null;

      const head = h("div", { class: "cs-head" },
        h("div", {},
          h("div", { class: "cs-row" }, h("h1", { "data-i18n-skip": "" }, p.title), CS.kindBadge(kind)),
          h("p", { class: "cs-sub cs-mono", "data-i18n-skip": "" }, p.path),
        ),
        h("div", { class: "cs-row" }, toggleKindBtn, h("a", { class: "btn btn-sm", href: "#/" }, "← 作品櫃")),
      );

      // 依專案類型只呈現對應的功能卡
      const modList = [];
      if (showComic) {
        modList.push(
          h("div", { class: "cs-card" },
            h("div", { class: "cs-card-title" }, "① 漫畫翻譯與嵌字", CS.badge("c2t")),
            h("p", { class: "cs-sub" }, "CTD 文字偵測、manga-ocr 辨識、Sakura/API 翻譯、LaMa 無痕擦字與繁中嵌字。"),
            h("div", { class: "cs-badges" },
              CS.badge("OCR " + (st.translate_ocr || 0)),
              CS.badge("擦字 " + (st.translate_clean || 0)),
              CS.badge("成品 " + (st.translate_rendered || 0), st.translate_rendered ? "ok" : ""),
            ),
            h("a", { class: "btn btn-primary btn-sm", href: "#/translate/" + encodeURIComponent(pid) }, "進入翻譯嵌字"),
          ),
          h("div", { class: "cs-card" },
            h("div", { class: "cs-card-title" }, "② 分鏡切格與偵測", CS.badge("comicframe")),
            h("p", { class: "cs-sub" }, "RT-DETRv4 或幾何 CV 切格與對話框偵測、疊框預覽，並可一鍵轉成小說轉漫分鏡。"),
            h("div", { class: "cs-badges" },
              CS.badge("已偵測 " + (st.frames_detected || 0) + " 檔"),
              CS.badge("預覽圖 " + (st.frames_overlays || 0)),
            ),
            h("a", { class: "btn btn-primary btn-sm", href: "#/frames/" + encodeURIComponent(pid) }, "進入分鏡偵測"),
          ),
        );
      }
      if (showNovel) {
        modList.push(
          h("div", { class: "cs-card" },
            h("div", { class: "cs-card-title" }, "③ 小說轉漫與出圖", CS.badge("t2c")),
            h("p", { class: "cs-sub" }, "視覺聖經、七階段改編（原著→切對話→規劃→劇本→分鏡→ComfyUI 出圖→組版嵌字）。"),
            h("div", { class: "cs-badges" },
              CS.badge("角色卡 " + (st.bible_characters || 0)),
              CS.badge("分鏡 " + (st.create_storyboards || 0)),
              CS.badge("成頁 " + (st.create_composed || 0), st.create_composed ? "ok" : ""),
            ),
            h("div", { class: "cs-row" },
              h("a", { class: "btn btn-primary btn-sm", href: "#/create/" + encodeURIComponent(pid) }, "進入章節與劇本"),
              h("a", { class: "btn btn-sm", href: "#/create/" + encodeURIComponent(pid) + "/bible" }, "視覺聖經"),
            ),
          ),
        );
      }
      const modCards = h("div", { class: "cs-grid-3" }, ...modList);

      // 依專案類型只呈現對應的素材卡
      const srcCards = [];
      if (showComic) {
        const fileInput = h("input", { type: "file", multiple: true, accept: ".png,.jpg,.jpeg,.webp,.zip,.cbz" });
        const uploadBtn = h("button", {
          class: "btn btn-sm btn-primary",
          type: "button",
          onclick: async () => {
            if (!fileInput.files || !fileInput.files.length) { CS.toast("請先選擇圖片或 ZIP/CBZ", "warn"); return; }
            const fd = new FormData();
            for (const f of fileInput.files) fd.append("files", f);
            const res = await FE.api("/api/projects/" + encodeURIComponent(pid) + "/source/pages", { method: "POST", body: fd });
            CS.toast("已匯入 " + res.added + " 頁原圖");
            render();
          },
        }, "上傳至 source/pages/");

        const pathSrcIn = h("input", { type: "text", placeholder: "或貼上本機資料夾 / .cbz / .zip / .pdf 路徑", style: "flex:1" });
        const pathSrcBtn = h("button", {
          class: "btn btn-sm",
          type: "button",
          onclick: async () => {
            const sp = pathSrcIn.value.trim();
            if (!sp) { CS.toast("請輸入本機路徑", "warn"); return; }
            const res = await FE.api("/api/projects/" + encodeURIComponent(pid) + "/source/pages-path", {
              method: "POST",
              body: { source_path: sp },
            });
            CS.toast("已從路徑匯入 " + res.added + " 頁原圖");
            render();
          },
        }, "從路徑匯入");

        srcCards.push(
          h("div", { class: "cs-card" },
            h("div", { class: "cs-card-title" }, "原始漫畫頁（source/pages/）", CS.badge(pages.length + " 頁")),
            h("p", { class: "cs-sub" }, "匯入一次即可同時提供「翻譯嵌字」與「分鏡偵測」使用，原圖永遠唯讀。"),
            h("div", { class: "cs-row" }, fileInput, uploadBtn),
            h("div", { class: "cs-row" }, pathSrcIn, pathSrcBtn),
            pages.length
              ? h("div", { class: "cs-thumbs" },
                  ...pages.slice(0, 8).map((pg) =>
                    h("div", { class: "cs-thumb" },
                      h("img", { src: pg.url, alt: pg.file, loading: "lazy" }),
                      h("div", { class: "cs-thumb-cap cs-mono" }, pg.file),
                    ),
                  ),
                )
              : h("p", { class: "cs-sub" }, "尚未匯入原圖。"),
          ),
        );
      }

      if (showNovel) {
        const chInput = h("input", { type: "number", min: 1, value: 1, style: "width:90px" });
        const novelArea = h("textarea", { rows: 4, placeholder: "貼上本章原著小說內容…" });
        const saveNovelBtn = h("button", {
          class: "btn btn-sm btn-primary",
          type: "button",
          onclick: async () => {
            const res = await FE.api("/api/projects/" + encodeURIComponent(pid) + "/source/novel", {
              method: "POST",
              body: { chapter: Number(chInput.value || 1), text: novelArea.value },
            });
            CS.toast("已儲存 " + res.file + "（" + res.chars + " 字）");
            render();
          },
        }, "儲存原著章節");

        const bookFileIn = h("input", { type: "file", multiple: true, accept: ".txt,.md,.docx" });
        const bookPreviewOut = h("div", { class: "cs-sub" }, "");
        const bookPreviewBtn = h("button", {
          class: "btn btn-sm",
          type: "button",
          onclick: async () => {
            if (!bookFileIn.files || !bookFileIn.files.length) { CS.toast("請先選擇 .txt / .md / .docx", "warn"); return; }
            const fd = new FormData();
            for (const f of bookFileIn.files) fd.append("files", f);
            const res = await FE.api("/api/projects/" + encodeURIComponent(pid) + "/source/novel-import?preview_only=true", { method: "POST", body: fd });
            const chs = res.chapters || [];
            bookPreviewOut.textContent = "預覽切出 " + chs.length + " 章：" + chs.slice(0, 5).map((c) => "第" + c.no + "章(" + c.chars + "字)").join("、") + (chs.length > 5 ? "…" : "");
          },
        }, "預覽切章");
        const bookCommitBtn = h("button", {
          class: "btn btn-sm btn-primary",
          type: "button",
          onclick: async () => {
            if (!bookFileIn.files || !bookFileIn.files.length) { CS.toast("請先選擇 .txt / .md / .docx", "warn"); return; }
            const fd = new FormData();
            for (const f of bookFileIn.files) fd.append("files", f);
            const res = await FE.api("/api/projects/" + encodeURIComponent(pid) + "/source/novel-import", { method: "POST", body: fd });
            CS.toast("已匯入整本小說（" + res.written + " 章）");
            render();
          },
        }, "匯入整本切章");

        srcCards.push(
          h("div", { class: "cs-card" },
            h("div", { class: "cs-card-title" }, "原著小說（source/novel/）", CS.badge((st.source_novels || 0) + " 章")),
            h("p", { class: "cs-sub" }, "支援整本 .txt / .md / .docx 預覽切章，或直接貼上單章；覆蓋前自動備份。"),
            h("div", { class: "cs-row" }, bookFileIn, bookPreviewBtn, bookCommitBtn),
            bookPreviewOut,
            h("div", { class: "cs-row" }, h("span", {}, "單章貼上：第"), chInput, h("span", {}, "章"), saveNovelBtn),
            novelArea,
          ),
        );
      }

      const isComicOnly = showComic && !showNovel;
      const sourceBox = h("div", { class: srcCards.length > 1 ? "cs-grid" : "", style: isComicOnly ? "" : "margin-top:16px" }, ...srcCards);
      if (isComicOnly) {
        modCards.style.marginTop = "16px";
        ctx.view(h("div", { class: "cs-page" }, head, sourceBox, modCards));
      } else {
        ctx.view(h("div", { class: "cs-page" }, head, modCards, sourceBox));
      }
    }

    await render();
  };
})();
