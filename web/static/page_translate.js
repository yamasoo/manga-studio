// 漫畫翻譯與無痕嵌字完整版：
// 1. #/translate/:id            列表/卡片雙視圖、區間批次、術語表/尋找取代、角色圖鑑(Magi v2)、全書繁簡互換、CBZ/PDF/分層PSD匯出
// 2. #/translate/:id/page/:page 單頁檢視 + SVG 互動拖曳/縮放嵌字畫布、字體/旋轉/圖層順序/拆框/純白遮罩框、即時預覽與存檔
(function () {
  "use strict";

  const { h, svg } = FE;

  /* ── 總覽頁 ── */
  PAGES["translate/:id"] = async (ctx) => {
    const pid = ctx.params.id;
    let viewMode = FE.store.get("translate.view", "list");
    if (viewMode !== "list" && viewMode !== "card") viewMode = "list";

    async function render() {
      const pRes = await FE.api("/api/projects/" + encodeURIComponent(pid));
      if (ctx.active && !ctx.active()) return;
      const p = pRes.project;
      CS.setProject(p.id, p.title, p.kind);
      if (window.T2C && typeof window.T2C.setProject === "function" && p.path) window.T2C.setProject(p.path);
      ctx.crumbs([
        { label: "作品櫃", href: "#/" },
        { label: p.title, href: "#/project/" + encodeURIComponent(pid) },
        { label: "翻譯與嵌字" },
      ]);

      let tRes = { pages: [], glossary_count: 0 };
      try {
        tRes = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/overview");
      } catch (_) {}
      let finRes = null;
      try {
        finRes = await FE.api("/api/project", { query: { project: pid }, signal: ctx.signal });
      } catch (_) {}
      if (ctx.active && !ctx.active()) return;
      const finCfg = (finRes && finRes.config && finRes.config.finish) || { mode: "off" };
      const finLabel = finCfg.mode === "screentone" ? "網點" : finCfg.mode === "palette" ? "限定色表" : "關";

      const pages = tRes.pages || [];
      const ocrDone = pages.filter((x) => x.has_ocr).length;
      const cleanDone = pages.filter((x) => x.has_clean).length;
      const renDone = pages.filter((x) => x.has_rendered).length;

      async function convertAll(mode, label) {
        if (!(await FE.confirm("確定將全書已辨識頁面的譯文「" + label + "」？（覆蓋前自動備份）", { ok: "確定" }))) return;
        const r = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/convert-chinese", {
          method: "POST",
          body: { mode },
        });
        CS.toast("已轉換 " + r.pages_converted + " 頁（請視需要重新嵌字）");
        render();
      }

      async function openGlossaryModal() {
        const [gRes, sRes] = await Promise.all([
          FE.api("/api/translate/" + encodeURIComponent(pid) + "/glossary"),
          FE.api("/api/translate/" + encodeURIComponent(pid) + "/speakers"),
        ]);
        const gArea = h("textarea", { rows: 8, class: "cs-mono", style: "width:100%", placeholder: "每行一條：原文\t譯文\t備註（也支援 原文->譯文）" }, gRes.tsv || "");
        const findIn = h("input", { type: "text", placeholder: "尋找文字" });
        const replIn = h("input", { type: "text", placeholder: "取代為" });
        const targetSel = h("select", {},
          h("option", { value: "translation" }, "譯文（translation）"),
          h("option", { value: "speaker" }, "說話者（speaker）"),
          h("option", { value: "original" }, "原文（original）"),
        );
        const spList = (sRes.speakers || []).map((s) => CS.badge(s.name + " (" + s.count + ")"));

        FE.modal({
          title: "術語表 / 尋找取代 / 說話者",
          body: h("div", { style: "display:flex;flex-direction:column;gap:12px" },
            CS.field("專案術語表（Sakura 翻譯自動引用）", gArea),
            h("div", { class: "cs-row" },
              h("button", {
                class: "btn btn-sm btn-primary",
                type: "button",
                onclick: async () => {
                  const r = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/glossary", {
                    method: "PUT",
                    body: { text: gArea.value },
                  });
                  CS.toast("術語表已儲存（" + r.count + " 條）");
                },
              }, "儲存術語表"),
              h("a", { class: "btn btn-sm", href: "/api/translate/" + encodeURIComponent(pid) + "/glossary.tsv", target: "_blank" }, "下載 TSV"),
            ),
            h("hr", { style: "border:none;border-top:1px solid var(--line,#ddd)" }),
            h("strong", {}, "全書尋找取代"),
            h("div", { class: "cs-row" }, targetSel, findIn, replIn,
              h("button", {
                class: "btn btn-sm btn-primary",
                type: "button",
                onclick: async () => {
                  const r = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/replace", {
                    method: "POST",
                    body: { target: targetSel.value, find: findIn.value, replace: replIn.value },
                  });
                  CS.toast("已取代 " + r.hits + " 處（影響 " + r.pages_changed + " 頁）");
                },
              }, "執行取代"),
            ),
            spList.length ? h("div", {}, h("div", { class: "cs-sub", style: "margin-bottom:4px" }, "目前全書說話者："), h("div", { class: "cs-badges" }, ...spList)) : null,
          ),
          foot: (close) => [h("button", { class: "btn", type: "button", onclick: () => close() }, "關閉")],
        });
      }

      async function openCastModal() {
        const [mSt, cRes] = await Promise.all([
          FE.api("/api/translate/magi/status"),
          FE.api("/api/translate/" + encodeURIComponent(pid) + "/cast"),
        ]);
        const spIn = h("input", { type: "number", min: 1, value: 1, style: "width:70px" });
        const epIn = h("input", { type: "number", min: 1, value: Math.min(20, Math.max(1, pages.length)), style: "width:70px" });
        const groups = cRes.groups || [];

        const groupRows = groups.map((g) => {
          const nameIn = h("input", { type: "text", value: g.name || "", placeholder: "輸入角色名字", style: "width:150px" });
          const memberKeys = (g.members || []).map((m) => m.key);
          return h("div", { class: "cs-prov-row" },
            h("div", { class: "cs-row", style: "justify-content:space-between;margin-bottom:6px" },
              h("div", { class: "cs-row" },
                nameIn,
                h("button", {
                  class: "btn btn-sm btn-primary",
                  type: "button",
                  onclick: async () => {
                    await FE.api("/api/translate/" + encodeURIComponent(pid) + "/cast/label", {
                      method: "POST",
                      body: { keys: memberKeys, name: nameIn.value.trim() },
                    });
                    CS.toast("已儲存角色命名");
                  },
                }, "命名整組"),
                CS.badge(memberKeys.length + " 張臉"),
              ),
            ),
            h("div", { class: "cs-row" },
              ...(g.members || []).slice(0, 8).map((m) =>
                h("img", { src: m.face_url, alt: m.key, style: "width:54px;height:54px;object-fit:cover;border-radius:6px;border:1px solid var(--line,#ddd)" }),
              ),
            ),
          );
        });

        FE.modal({
          title: "角色圖鑑（Magi v2 自動說話者）",
          body: h("div", { style: "display:flex;flex-direction:column;gap:10px;max-height:70vh;overflow:auto" },
            h("div", { class: "cs-row" },
              CS.badge(mSt.ready ? "Magi v2 就緒" : "尚未安裝 Magi v2（約 5 GB）", mSt.ready ? "ok" : "warn"),
              !mSt.ready
                ? h("button", {
                    class: "btn btn-sm btn-primary",
                    type: "button",
                    onclick: async () => {
                      const r = await FE.api("/api/translate/magi/install", { method: "POST" });
                      CS.toast("已開始安裝 Magi v2 元件");
                      CS.trackJob(r.job);
                    },
                  }, "下載並安裝 Magi v2")
                : null,
            ),
            h("div", { class: "cs-row" },
              h("span", {}, "偵測第"), spIn, h("span", {}, "～"), epIn, h("span", {}, "頁"),
              h("button", {
                class: "btn btn-sm btn-primary",
                type: "button",
                disabled: !mSt.ready,
                onclick: async () => {
                  const r = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/cast/detect", {
                    method: "POST",
                    body: { start_page: Number(spIn.value || 1), end_page: Number(epIn.value || 20) },
                  });
                  CS.toast("已啟動 Magi v2 角色偵測");
                  CS.trackJob(r.job);
                },
              }, "偵測角色"),
              h("button", {
                class: "btn btn-sm",
                type: "button",
                disabled: !cRes.detected,
                onclick: async () => {
                  const r = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/cast/apply", {
                    method: "POST",
                    body: { overwrite: false },
                  });
                  CS.toast("已自動填入 " + r.changed + " 處說話者（待確認 " + r.review + " 處）");
                },
              }, "套用至空白說話者"),
            ),
            ...(groupRows.length ? groupRows : [h("p", { class: "cs-sub" }, "尚未偵測到角色分組。")]),
          ),
          foot: (close) => [h("button", { class: "btn", type: "button", onclick: () => close() }, "關閉")],
        });
      }

      async function openFinishModal() {
        let cfg = null;
        try {
          cfg = await FE.api("/api/project", { query: { project: pid }, signal: ctx.signal });
        } catch (err) {
          if (err.name === "AbortError") return;
          CS.toast("讀不到組版後處理設定：" + (err.message || err), "warn");
          return;
        }
        const form = T2C.finishForm(ctx, (cfg && cfg.config && cfg.config.finish) || { mode: "off" }, {});
        FE.modal({
          title: "組版後處理（網點／限定色碼表）",
          body: h("div", { class: "stack" },
            h("p", { class: "cs-sub" }, "這部作品的組版後處理設定（與小說轉漫共用，寫在 project.yaml）。翻譯嵌字輸出時先套在底圖，再畫字。"),
            form.el,
            h("p", { class: "cs-sub" }, "存檔後既有成品頁不會自動更新；要重新嵌字才會套用（勾「已有成品圖也重新嵌字」再跑，或到單頁按「一鍵本頁」）。"),
          ),
          foot: (close) => [
            h("a", { class: "btn btn-sm", href: "#/finish-lab" }, "到單圖測試調整"),
            h("button", { class: "btn", type: "button", onclick: () => close() }, "取消"),
            h("button", {
              class: "btn btn-primary",
              type: "button",
              onclick: async (event) => {
                const btn = event.currentTarget;
                btn.disabled = true;
                try {
                  const saved = await FE.api("/api/project/finish", { method: "POST", body: { project: pid, finish: form.value() } });
                  close();
                  CS.toast(saved && saved.finish && saved.finish.mode === "off" ? "已關閉組版後處理" : "已儲存組版後處理設定", "ok");
                  if (await FE.confirm("要現在把全部頁面重新嵌字，套用新的組版後處理嗎？", { ok: "全部重嵌" })) {
                    const res = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/run-all", { method: "POST", body: { force: true } });
                    CS.toast("已開始重新嵌字（全部頁面）");
                    CS.trackJob(res.job, () => render());
                  }
                  render();
                } catch (err) {
                  FE.fail(err);
                  btn.disabled = false;
                }
              },
            }, "儲存"),
          ],
        });
      }

      const listBtn = h("button", {
        class: "btn btn-sm" + (viewMode === "list" ? " btn-primary" : ""),
        type: "button",
        onclick: () => { viewMode = "list"; FE.store.set("translate.view", "list"); render(); },
      }, "☰ 列表");
      const cardBtn = h("button", {
        class: "btn btn-sm" + (viewMode === "card" ? " btn-primary" : ""),
        type: "button",
        onclick: () => { viewMode = "card"; FE.store.set("translate.view", "card"); render(); },
      }, "▦ 卡片");

      const head = h("div", { class: "cs-head" },
        h("div", {},
          h("h1", {}, "漫畫翻譯與嵌字 — " + p.title),
          h("p", { class: "cs-sub" }, "共 " + pages.length + " 頁 ｜ ① 已辨識 " + ocrDone + " 頁 ｜ ② 已擦字 " + cleanDone + " 頁 ｜ ③ 已存成品 " + renDone + " 頁 ｜ 組版後處理：" + finLabel),
        ),
      );

      const viewSection = CS.section("外觀", { id: "tr-view" },
        h("div", { class: "cs-row" },
          h("span", { class: "cs-sub" }, "檢視方式："), listBtn, cardBtn));

      const startIn = h("input", { type: "number", min: 1, max: Math.max(1, pages.length), value: 1, style: "width:76px" });
      const endIn = h("input", { type: "number", min: 1, max: Math.max(1, pages.length), value: Math.max(1, pages.length), style: "width:76px" });
      const forceChk = h("input", { type: "checkbox" });
      const batchRow = pages.length
        ? h("div", { class: "cs-row" },
            h("span", {}, "⚡ 自動完成第"), startIn, h("span", {}, "～"), endIn, h("span", {}, "頁"),
            h("label", { class: "cs-row", style: "cursor:pointer;margin-left:8px" }, forceChk, h("span", { class: "cs-sub" }, "已有成品圖也重新嵌字")),
            h("button", {
              class: "btn btn-sm btn-primary",
              type: "button",
              onclick: async () => {
                const res = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/run-all", {
                  method: "POST",
                  body: { start_page: Number(startIn.value || 1), end_page: Number(endIn.value || pages.length), force: !!forceChk.checked },
                });
                CS.toast("已啟動區間翻譯與嵌字");
                CS.trackJob(res.job, () => render());
              },
            }, "開始"),
          )
        : h("p", { class: "cs-sub" }, "尚未匯入原圖，沒有可批次處理的頁面。");

      function trackJobUntilDone(job, onDone) {
        CS.trackJob(job);
        const started = Date.now();
        const tick = async () => {
          try {
            const reply = await FE.api("/api/jobs/" + encodeURIComponent(job.id));
            const status = (reply.job || reply).status;
            if (status === "done" || status === "error" || status === "stopped") {
              if (status === "done" && onDone) onDone(reply.job || reply);
              return;
            }
          } catch (_) { /* 暫時讀不到就再試 */ }
          if (Date.now() - started < 4 * 3600 * 1000) setTimeout(tick, 900);
        };
        setTimeout(tick, 900);
      }

      async function openRetranslateModal() {
        let glossaryCount = 0;
        try {
          const g = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/glossary", { signal: ctx.signal });
          glossaryCount = (g.entries || []).length;
        } catch (err) {
          if (err.name === "AbortError") return;
        }
        if (!glossaryCount) { CS.toast("還沒有術語表：先到「術語表／尋找取代」建立詞條", "warn"); return; }
        const ok = await FE.confirm("要用目前的術語表（" + glossaryCount + " 條）重新翻譯全部 " + pages.length + " 頁嗎？會保留辨識結果與座標，只重新翻譯並重新嵌字（需要呼叫翻譯模型，較花時間）。", { ok: "重新翻譯" });
        if (!ok) return;
        const res = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/retranslate", { method: "POST", body: {} });
        CS.toast("已開始重新翻譯（套用術語表）");
        trackJobUntilDone(res.job, () => render());
      }

      const toolsSection = CS.section("事前處理", { color: "info", id: "tr-tools" },
        h("p", { class: "cs-sub" }, "翻譯與校對的工具；區間批次會把還沒辨識的頁跑完，再重新嵌字。"),
        h("div", { class: "cs-row" },
          h("button", { class: "btn btn-sm", type: "button", onclick: openGlossaryModal }, "術語表／尋找取代"),
          h("button", { class: "btn btn-sm", type: "button", onclick: openCastModal }, "角色圖鑑"),
          h("button", { class: "btn btn-sm", type: "button", title: "組版後處理（網點／限定色碼表）：輸出時先套在底圖再畫字", onclick: openFinishModal }, "組版後處理"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => convertAll("tw", "全書轉台灣繁體") }, "全書轉繁中"),
          h("button", { class: "btn btn-sm", type: "button", onclick: () => convertAll("sc", "全書轉簡體") }, "全書轉簡中"),
          h("button", { class: "btn btn-sm", type: "button", title: "用既有 OCR 原文重新翻譯（套用目前的術語表），並重新嵌字", onclick: openRetranslateModal }, "套用術語表重新翻譯"),
          h("button", {
            class: "btn btn-sm btn-primary",
            type: "button",
            onclick: async () => {
              const res = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/run-all", { method: "POST", body: {} });
              CS.toast("已啟動全書翻譯與嵌字流水線（斷點續跑）");
              CS.trackJob(res.job, () => render());
            },
          }, "⚡ 全書一鍵完成"),
        ),
        batchRow);

      const encPid = encodeURIComponent(pid);
      const exportLink = (path, label, title) => h("a", {
        class: "btn btn-sm", href: "/api/translate/" + encPid + "/" + path, target: "_blank", rel: "noopener", title: title || "",
      }, label);
      const jpgQuality = h("select", { "aria-label": "JPG 品質", title: "JPG 壓縮品質：越低檔案越小" },
        h("option", { value: "75" }, "較小（75）"),
        h("option", { value: "85", selected: true }, "標準（85）"),
        h("option", { value: "92" }, "高（92）"),
        h("option", { value: "95" }, "最高（95）"));
      const jpgLink = exportLink("export/images?format=jpg&quality=85", "JPG 壓縮包", "全書成品頁轉成壓縮 JPG 並打包成 ZIP，適合分享");
      jpgQuality.addEventListener("change", () => { jpgLink.href = "/api/translate/" + encPid + "/export/images?format=jpg&quality=" + encodeURIComponent(jpgQuality.value); });
      const exportSection = CS.section("事後匯出", { color: "accent", id: "tr-export" },
        h("p", { class: "cs-sub" }, "把已完成嵌字的成品頁（全書）打包。JPG 壓縮包適合分享；PNG 無損；分層 PSD 適合再修改。"),
        h("div", { class: "cs-row" },
          exportLink("export/pdf", "整本 PDF"),
          exportLink("export/cbz", "整本 CBZ"),
          h("label", { class: "cs-row", style: "flex-wrap:nowrap;flex:0 0 auto" }, h("span", { class: "cs-sub", style: "white-space:nowrap" }, "JPG 品質"), jpgQuality),
          jpgLink,
          exportLink("export/images?format=png", "PNG 壓縮包", "全書成品頁原尺寸 PNG 打包成 ZIP（無損）"),
          exportLink("export/psd-zip", "分層 PSD（ZIP）", "每頁一份分層 PSD（文字可再編輯）"),
        ),
        h("div", { class: "cs-row" },
          exportLink("export/script", "匯出劇本（Markdown）"),
          exportLink("export/script?bilingual=1", "匯出劇本（日中對照）"),
          exportLink("export/novel", "匯出譯文（小說 TXT）"),
          h("a", { class: "btn btn-sm", href: FE.hash("chapter", 1, { tab: "pages" }), title: "到「頁面與輸出」看定稿成品（沒有分鏡時直接顯示這裡的成品頁）" }, "成品頁與輸出"),
        ));

      function runSinglePage(pageNo) {
        return async () => {
          const res = await FE.api("/api/translate/" + encodeURIComponent(pid) + "/pages/" + pageNo + "/pipeline", { method: "POST" });
          CS.toast("開始處理第 " + pageNo + " 頁");
          CS.trackJob(res.job, () => render());
        };
      }

      const pageHref = (pageNo) => "#/translate/" + encodeURIComponent(pid) + "/page/" + pageNo;
      const dlHref = (pageNo) => "/api/translate/" + encodeURIComponent(pid) + "/pages/" + pageNo + "/rendered";
      const psdHref = (pageNo) => "/api/translate/" + encodeURIComponent(pid) + "/pages/" + pageNo + "/psd";

      let body;
      if (!pages.length) {
        body = h("div", { class: "cs-card" }, h("p", { class: "cs-sub" }, "尚未匯入原圖。請先至「匯入漫畫」上傳漫畫頁至 source/pages/。"));
      } else if (viewMode === "list") {
        body = h("table", { class: "cs-table" },
          h("thead", {},
            h("tr", {},
              h("th", {}, "頁碼"),
              h("th", {}, "① 辨識翻譯"),
              h("th", {}, "② 無痕擦字"),
              h("th", {}, "③ 成品存檔"),
              h("th", {}, "單頁操作"),
            ),
          ),
          h("tbody", {},
            ...pages.map((pg) =>
              h("tr", {},
                h("td", {},
                  h("a", { href: pageHref(pg.index), style: "font-weight:600" }, "第 " + pg.index + " 頁"),
                  h("div", { class: "cs-sub cs-mono" }, pg.file),
                ),
                h("td", {}, CS.badge(pg.has_ocr ? "✓ 已辨識（" + pg.block_count + " 框）" : "未辨識", pg.has_ocr ? "ok" : "")),
                h("td", {}, CS.badge(pg.has_clean ? "✓ 已擦字" : "未擦字", pg.has_clean ? "ok" : "")),
                h("td", {}, CS.badge(pg.has_rendered ? "✓ 已存檔" : "未出圖", pg.has_rendered ? "ok" : "")),
                h("td", {},
                  h("div", { class: "cs-row" },
                    h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: runSinglePage(pg.index) }, "⚡ 一鍵本頁"),
                    h("a", { class: "btn btn-sm", href: pageHref(pg.index) }, "校對／嵌字微調"),
                    pg.has_rendered ? h("a", { class: "btn btn-sm btn-ghost", href: dlHref(pg.index), download: "p" + String(pg.index).padStart(3, "0") + ".png" }, "PNG") : null,
                    pg.has_ocr ? h("a", { class: "btn btn-sm btn-ghost", href: psdHref(pg.index), target: "_blank" }, "PSD") : null,
                  ),
                ),
              ),
            ),
          ),
        );
      } else {
        const bust = "?t=" + Date.now();
        body = h("div", { class: "cs-grid" },
          ...pages.map((pg) => {
            const imgUrl = pg.has_rendered
              ? dlHref(pg.index) + "?w=640" + (pg.mtime ? "&v=" + encodeURIComponent(Math.round(pg.mtime)) : bust)
              : "/api/projects/" + encodeURIComponent(pid) + "/source/pages/" + encodeURIComponent(pg.file) + "?w=640";
            return h("div", { class: "cs-card" },
              h("div", { class: "cs-card-title" },
                h("a", { href: pageHref(pg.index) }, "第 " + pg.index + " 頁（" + pg.file + "）"),
                CS.badge(pg.has_rendered ? "已完成" : pg.has_ocr ? "已辨識" : "待處理", pg.has_rendered ? "ok" : ""),
              ),
              h("a", { href: pageHref(pg.index) },
                h("img", { src: imgUrl, alt: pg.file, loading: "lazy", style: "width:100%;height:220px;object-fit:contain;border-radius:6px;background:rgba(0,0,0,0.04)" }),
              ),
              h("div", { class: "cs-badges" },
                CS.badge("① OCR：" + (pg.has_ocr ? pg.block_count + " 框" : "未跑"), pg.has_ocr ? "ok" : ""),
                CS.badge("② 擦字：" + (pg.has_clean ? "完成" : "未跑"), pg.has_clean ? "ok" : ""),
                CS.badge("③ 嵌字：" + (pg.has_rendered ? "完成" : "未跑"), pg.has_rendered ? "ok" : ""),
              ),
              h("div", { class: "cs-row" },
                h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: runSinglePage(pg.index) }, "⚡ 一鍵本頁"),
                h("a", { class: "btn btn-sm", href: pageHref(pg.index) }, "校對／嵌字"),
                pg.has_ocr ? h("a", { class: "btn btn-sm btn-ghost", href: psdHref(pg.index), target: "_blank" }, "PSD") : null,
              ),
            );
          }),
        );
      }

      ctx.view(h("div", { class: "cs-page" }, head, viewSection, toolsSection, exportSection, body));
    }

    await render();
  };

  /* ── 單頁檢視與 SVG 互動嵌字微調（#/translate/:id/page/:page） ── */
  PAGES["translate/:id/page/:page"] = async (ctx) => {
    const pid = ctx.params.id;
    const pageNo = Number(ctx.params.page || 1);
    let imgLayer = "rendered";
    let showSvgBoxes = FE.store.get("translate.svgboxes", false) === true;
    let selectedIdx = -1;
    let previewBlobUrl = "";

    const [pRes, ovRes, ocrRes, fontsRes] = await Promise.all([
      FE.api("/api/projects/" + encodeURIComponent(pid)),
      FE.api("/api/translate/" + encodeURIComponent(pid) + "/overview"),
      FE.api("/api/translate/" + encodeURIComponent(pid) + "/pages/" + pageNo + "/ocr"),
      FE.api("/api/translate/fonts").catch(() => ({ fonts: [] })),
    ]);
    if (ctx.active && !ctx.active()) return;

    const p = pRes.project;
    const pages = ovRes.pages || [];
    const fonts = fontsRes.fonts || [{ id: "auto", name: "自動" }];
    const curMeta = pages.find((x) => x.index === pageNo) || { index: pageNo, file: "p" + String(pageNo).padStart(3, "0") + ".png" };
    let ocrData = JSON.parse(JSON.stringify(ocrRes.data || { page: pageNo, panels: [] }));
    if (!ocrData.panels || !ocrData.panels.length) ocrData.panels = [{ slot: 1, items: [] }];
    if (!curMeta.has_rendered && imgLayer === "rendered") imgLayer = curMeta.has_clean ? "clean" : "source";

    CS.setProject(p.id, p.title, p.kind);
    if (window.T2C && typeof window.T2C.setProject === "function" && p.path) window.T2C.setProject(p.path);
    ctx.crumbs([
      { label: "作品櫃", href: "#/" },
      { label: p.title, href: "#/project/" + encodeURIComponent(pid) },
      { label: "翻譯與嵌字", href: "#/translate/" + encodeURIComponent(pid) },
      { label: "第 " + pageNo + " 頁" },
    ]);

    function flatItems() {
      const out = [];
      (ocrData.panels || []).forEach((panel, pi) => {
        (panel.items || []).forEach((item, ii) => {
          out.push({ panel, pi, item, ii });
        });
      });
      return out;
    }

    async function doPreview() {
      const resp = await fetch("/api/translate/" + encodeURIComponent(pid) + "/pages/" + pageNo + "/typeset/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-FE-Token": (document.querySelector('meta[name="fe-token"]') || {}).content || "" },
        body: JSON.stringify(ocrData),
      });
      if (!resp.ok) { CS.toast("預覽失敗", "error"); return; }
      const blob = await resp.blob();
      if (previewBlobUrl) URL.revokeObjectURL(previewBlobUrl);
      previewBlobUrl = URL.createObjectURL(blob);
      imgLayer = "preview";
      render();
    }

    async function doSave() {
      await FE.api("/api/translate/" + encodeURIComponent(pid) + "/pages/" + pageNo + "/typeset/save", {
        method: "POST",
        body: ocrData,
      });
      curMeta.has_rendered = true;
      if (previewBlobUrl) { URL.revokeObjectURL(previewBlobUrl); previewBlobUrl = ""; }
      imgLayer = "rendered";
      CS.toast("已儲存微調並重新輸出成品 PNG");
      render();
    }

    function render() {
      const scroller = document.querySelector(".fe-main") || document.scrollingElement;
      const prevScroll = scroller ? scroller.scrollTop : window.scrollY;
      const items = flatItems();
      const bust = "?t=" + Date.now();
      const imgUrls = {
        preview: previewBlobUrl,
        rendered: "/api/translate/" + encodeURIComponent(pid) + "/pages/" + pageNo + "/rendered" + bust,
        clean: "/api/translate/" + encodeURIComponent(pid) + "/pages/" + pageNo + "/clean" + bust,
        source: "/api/projects/" + encodeURIComponent(pid) + "/source/pages/" + encodeURIComponent(curMeta.file),
      };

      const prevNo = pageNo > 1 ? pageNo - 1 : null;
      const nextNo = pageNo < pages.length ? pageNo + 1 : null;

      const head = h("div", { class: "cs-head" },
        h("div", {},
          h("h1", {}, "第 " + pageNo + " 頁校對與 SVG 嵌字微調 — " + p.title),
          h("p", { class: "cs-sub cs-mono" }, curMeta.file + "（共 " + pages.length + " 頁）"),
        ),
        h("div", { class: "cs-row" },
          h("a", { class: "btn btn-sm", href: "#/translate/" + encodeURIComponent(pid) }, "← 返回頁表"),
          prevNo ? h("a", { class: "btn btn-sm", href: "#/translate/" + encodeURIComponent(pid) + "/page/" + prevNo }, "← 上一頁") : null,
          nextNo ? h("a", { class: "btn btn-sm", href: "#/translate/" + encodeURIComponent(pid) + "/page/" + nextNo }, "下一頁 →") : null,
          h("a", { class: "btn btn-sm", href: "/api/translate/" + encodeURIComponent(pid) + "/pages/" + pageNo + "/psd", target: "_blank" }, "下載分層 PSD"),
        ),
      );

      // 輕量就地更新選取樣式，避免重建 DOM 導致頁面跳回頂部或輸入框失焦
      const svgRefs = [];
      const cardRefs = [];

      function updateSelection(newIdx, scrollCard) {
        selectedIdx = newIdx;
        cardRefs.forEach((cardEl, i) => {
          if (!cardEl) return;
          const isSel = i === selectedIdx;
          cardEl.style.borderColor = isSel ? "var(--accent,#8a3b2e)" : "";
          cardEl.style.boxShadow = isSel ? "0 0 0 1px var(--accent,#8a3b2e)" : "";
        });
        svgRefs.forEach((ref, i) => {
          if (!ref) return;
          const isSel = i === selectedIdx;
          const stroke = ref.item.kind === "mask" ? "#6b7280" : (isSel ? "#dc2626" : "#2563eb");
          ref.box.setAttribute("stroke", stroke);
          ref.box.setAttribute("stroke-width", isSel ? "4" : "2.5");
          ref.box.setAttribute("fill", isSel ? "rgba(220,38,38,0.12)" : "rgba(37,99,235,0.08)");
          ref.lbl.setAttribute("fill", stroke);
          ref.handle.setAttribute("fill", stroke);
        });
        if (scrollCard && cardRefs[newIdx]) {
          cardRefs[newIdx].scrollIntoView({ block: "nearest", behavior: "smooth" });
        }
      }

      // 左側：底圖 ＋ 互動 SVG 編輯層（可拖曳移動與右下角縮放）
      const activeSrc = imgUrls[imgLayer] || imgUrls.source;
      const stageWrap = h("div", { style: "position:relative;display:inline-block;width:100%" },
        h("img", { class: "cs-stage-img", src: activeSrc, alt: curMeta.file, style: "width:100%;height:auto;max-height:none" }),
      );

      if (showSvgBoxes) {
        const svgOverlay = svg("svg", {
          viewBox: "0 0 1000 1000",
          preserveAspectRatio: "none",
          style: "position:absolute;inset:0;width:100%;height:100%;touch-action:none",
        });

        function attachDrag(el, item, mode, idx, ref) {
          el.addEventListener("pointerdown", (ev) => {
            ev.stopPropagation();
            ev.preventDefault();
            updateSelection(idx, false);
            const rect = svgOverlay.getBoundingClientRect();
            const startX = ev.clientX, startY = ev.clientY;
            const orig = (item.bbox || [100, 100, 260, 260]).slice();

            function onMove(mv) {
              const dx = ((mv.clientX - startX) / rect.width) * 1000;
              const dy = ((mv.clientY - startY) / rect.height) * 1000;
              if (mode === "move") {
                const hSpan = orig[2] - orig[0], wSpan = orig[3] - orig[1];
                const ny0 = Math.max(0, Math.min(1000 - hSpan, Math.round(orig[0] + dy)));
                const nx0 = Math.max(0, Math.min(1000 - wSpan, Math.round(orig[1] + dx)));
                item.bbox = [ny0, nx0, ny0 + hSpan, nx0 + wSpan];
              } else {
                const ny1 = Math.max(orig[0] + 20, Math.min(1000, Math.round(orig[2] + dy)));
                const nx1 = Math.max(orig[1] + 20, Math.min(1000, Math.round(orig[3] + dx)));
                item.bbox = [orig[0], orig[1], ny1, nx1];
              }
              const [y0, x0, y1, x1] = item.bbox;
              ref.box.setAttribute("x", String(x0));
              ref.box.setAttribute("y", String(y0));
              ref.box.setAttribute("width", String(Math.max(10, x1 - x0)));
              ref.box.setAttribute("height", String(Math.max(10, y1 - y0)));
              ref.lbl.setAttribute("x", String(x0 + 6));
              ref.lbl.setAttribute("y", String(y0 + 22));
              ref.handle.setAttribute("x", String(x1 - 14));
              ref.handle.setAttribute("y", String(y1 - 14));
            }
            function onUp() {
              window.removeEventListener("pointermove", onMove);
              window.removeEventListener("pointerup", onUp);
            }
            window.addEventListener("pointermove", onMove);
            window.addEventListener("pointerup", onUp);
          });
        }

        items.forEach(({ item }, idx) => {
          const b = item.bbox;
          if (!Array.isArray(b) || b.length !== 4) {
            svgRefs[idx] = null;
            return;
          }
          const [y0, x0, y1, x1] = b;
          const isSel = idx === selectedIdx;
          const stroke = item.kind === "mask" ? "#6b7280" : (isSel ? "#dc2626" : "#2563eb");
          const box = svg("rect", {
            x: x0, y: y0, width: Math.max(10, x1 - x0), height: Math.max(10, y1 - y0),
            fill: isSel ? "rgba(220,38,38,0.12)" : "rgba(37,99,235,0.08)",
            stroke, "stroke-width": isSel ? 4 : 2.5,
            style: "cursor:move",
          });
          const lbl = svg("text", { x: x0 + 6, y: y0 + 22, "font-size": 22, fill: stroke, "font-weight": "700", "pointer-events": "none" }, "#" + (idx + 1));
          const handle = svg("rect", {
            x: x1 - 14, y: y1 - 14, width: 16, height: 16,
            fill: stroke, stroke: "#fff", "stroke-width": 2,
            style: "cursor:nwse-resize",
          });
          const ref = { box, lbl, handle, item };
          svgRefs[idx] = ref;
          box.addEventListener("click", () => { updateSelection(idx, true); });
          attachDrag(box, item, "move", idx, ref);
          attachDrag(handle, item, "resize", idx, ref);
          svgOverlay.append(box, lbl, handle);
        });
        stageWrap.append(svgOverlay);
      }

      const layerBtns = [
        ["rendered", "嵌字成品", !curMeta.has_rendered],
        ["clean", "無字底圖", !curMeta.has_clean],
        ["source", "原圖", false],
      ].map(([k, label, disabled]) =>
        h("button", {
          class: "btn btn-sm" + (imgLayer === k ? " btn-primary" : ""),
          type: "button",
          disabled,
          onclick: () => { imgLayer = k; render(); },
        }, label),
      );

      const leftPane = h("div", { class: "cs-card", style: "position:sticky;top:16px;align-self:start" },
        h("div", { class: "cs-row", style: "justify-content:space-between" },
          h("div", { class: "cs-row" }, ...layerBtns,
            h("label", { class: "cs-row", style: "cursor:pointer;margin-left:6px" },
              h("input", { type: "checkbox", checked: showSvgBoxes, onchange: (e) => { showSvgBoxes = !!e.target.checked; FE.store.set("translate.svgboxes", showSvgBoxes); render(); } }),
              h("span", { class: "cs-sub" }, "SVG 框線拖曳"),
            ),
          ),
          curMeta.has_rendered
            ? h("a", { class: "btn btn-sm", href: imgUrls.rendered, download: "p" + String(pageNo).padStart(3, "0") + ".png" }, "下載 PNG")
            : null,
        ),
        stageWrap,
      );

      const KINDS = [
        ["speech", "對話"],
        ["thought", "內心"],
        ["narration", "旁白"],
        ["sfx", "狀聲詞"],
        ["sign", "告示"],
        ["mask", "純白遮罩框"],
      ];

      const addMaskBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: () => {
          ocrData.panels[0].items.push({ kind: "mask", speaker: "", original: "", translation: "", bbox: [120, 120, 260, 260] });
          selectedIdx = flatItems().length - 1;
          render();
        },
      }, "＋ 純白遮罩框");

      const itemCards = items.length
        ? items.map(({ panel, item, ii }, idx) => {
            item.layout = item.layout || {};
            const isSel = idx === selectedIdx;
            const cardEl = h("div", {
              class: "cs-prov-row",
              style: isSel ? "border-color:var(--accent,#8a3b2e);box-shadow:0 0 0 1px var(--accent,#8a3b2e)" : "",
              onclick: () => { if (selectedIdx !== idx) updateSelection(idx, false); },
              onfocusin: () => { if (selectedIdx !== idx) updateSelection(idx, false); },
            },
              h("div", { class: "cs-row", style: "justify-content:space-between;margin-bottom:6px" },
                h("strong", {}, "#" + (idx + 1)),
                h("div", { class: "cs-row" },
                  h("select", { onchange: (e) => { item.kind = e.target.value; render(); } },
                    ...KINDS.map(([v, l]) => h("option", { value: v, selected: (item.kind || "speech") === v }, l)),
                  ),
                  h("select", {
                    title: "字體",
                    onchange: (e) => { item.layout.font = e.target.value; },
                  }, ...fonts.map((f) => h("option", { value: f.id, selected: (item.layout.font || "auto") === f.id }, f.name))),
                  h("input", {
                    type: "number",
                    title: "旋轉角度",
                    placeholder: "角度",
                    value: item.layout.rotate || 0,
                    style: "width:58px",
                    oninput: (e) => { item.layout.rotate = Number(e.target.value || 0); },
                  }),
                  h("button", {
                    class: "btn btn-sm btn-ghost",
                    type: "button",
                    title: "上移圖層",
                    disabled: ii === 0,
                    onclick: (e) => {
                      e.stopPropagation();
                      const arr = panel.items;
                      [arr[ii - 1], arr[ii]] = [arr[ii], arr[ii - 1]];
                      render();
                    },
                  }, "↑"),
                  h("button", {
                    class: "btn btn-sm btn-ghost",
                    type: "button",
                    title: "下移圖層",
                    disabled: ii >= panel.items.length - 1,
                    onclick: (e) => {
                      e.stopPropagation();
                      const arr = panel.items;
                      [arr[ii], arr[ii + 1]] = [arr[ii + 1], arr[ii]];
                      render();
                    },
                  }, "↓"),
                  h("button", {
                    class: "btn btn-sm btn-ghost",
                    type: "button",
                    title: "拆成兩框",
                    onclick: (e) => {
                      e.stopPropagation();
                      const b = (item.bbox || [100, 100, 300, 300]).slice();
                      const midX = Math.round((b[1] + b[3]) / 2);
                      item.bbox = [b[0], b[1], b[2], midX];
                      panel.items.splice(ii + 1, 0, {
                        kind: item.kind || "speech",
                        speaker: item.speaker || "",
                        original: "",
                        translation: "",
                        bbox: [b[0], midX, b[2], b[3]],
                      });
                      render();
                    },
                  }, "✂"),
                  h("button", {
                    class: "btn btn-sm btn-ghost",
                    type: "button",
                    title: "刪除此框",
                    onclick: (e) => {
                      e.stopPropagation();
                      panel.items.splice(ii, 1);
                      render();
                    },
                  }, "✕"),
                ),
              ),
              item.kind !== "mask"
                ? h("div", {},
                    h("div", { class: "cs-row", style: "margin-bottom:6px" },
                      h("input", {
                        type: "text",
                        placeholder: "說話者",
                        value: item.speaker || "",
                        style: "width:130px",
                        oninput: (e) => { item.speaker = e.target.value; },
                      }),
                      item.original ? h("span", { class: "cs-sub" }, "原文：" + item.original) : null,
                    ),
                    h("textarea", {
                      rows: 2,
                      style: "width:100%",
                      placeholder: "譯文…",
                      oninput: (e) => { item.translation = e.target.value; },
                    }, item.translation || ""),
                  )
                : h("div", { class: "cs-sub" }, "純白遮罩框（拖曳左側框覆蓋雜訊）"),
            );
            cardRefs[idx] = cardEl;
            return cardEl;
          })
        : [h("p", { class: "cs-sub" }, "本頁尚無對話框。")];

      const rightPane = CS.section("文字校對與微調（" + items.length + " 框）",
        {
          color: "ok", id: "tr-edit",
          badge: h("div", { class: "cs-row" },
            addMaskBtn,
            h("button", { class: "btn btn-sm", type: "button", onclick: doPreview }, "預覽嵌字"),
            h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: doSave }, "儲存並重嵌"),
          ),
        },
        ...itemCards,
      );

      ctx.view(h("div", { class: "cs-page" }, head, h("div", { class: "cs-split" }, leftPane, rightPane)));
      if (prevScroll > 0) {
        if (scroller) scroller.scrollTop = prevScroll;
        else window.scrollTo(0, prevScroll);
      }
    }

    render();
  };
})();
