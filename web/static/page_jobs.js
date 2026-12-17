// 任務歷史紀錄頁（#/jobs）：永久保存於 .studio/jobs/，重啟後仍可回看完整 log 與錯誤
(function () {
  "use strict";

  const { h } = FE;

  PAGES.jobs = async (ctx) => {
    CS.setProject("", "", "mixed");
    ctx.crumbs([{ label: "任務紀錄" }]);

    let selectedId = "";
    let detail = null;

    function fmtTime(ts) {
      if (!ts) return "—";
      try {
        return new Date(ts * 1000).toLocaleString();
      } catch (_) {
        return String(ts);
      }
    }

    function statusBadge(st) {
      if (st === "done") return CS.badge("完成", "ok");
      if (st === "error") return CS.badge("失敗", "warn");
      if (st === "cancelled" || st === "stopped") return CS.badge("已停止");
      return CS.badge(st || "—");
    }

    async function render() {
      const res = await FE.api("/api/system/jobs/history?limit=60");
      if (ctx.active && !ctx.active()) return;
      const list = res.jobs || [];

      const head = h("div", { class: "cs-head" },
        h("div", {},
          h("h1", {}, "任務紀錄（永久落盤）"),
          h("p", { class: "cs-sub" }, "每次背景任務結束後自動存於 .studio/jobs/（保留最新 100 筆），重啟工作台仍可回看完整日誌與錯誤。"),
        ),
        h("button", { class: "btn btn-sm", type: "button", onclick: render }, "重新整理"),
      );

      let detailNode = null;
      if (detail) {
        const logs = (detail.log || []).map((entry) => {
          const text = typeof entry === "string" ? entry : (entry.text || JSON.stringify(entry));
          const lv = (entry && entry.level) || "info";
          const color = lv === "warn" ? "#b45309" : lv === "err" || lv === "error" ? "#a02a2a" : "inherit";
          return h("div", { class: "cs-mono", style: "font-size:0.82rem;color:" + color + ";white-space:pre-wrap" }, text);
        });
        const streamText = (detail.stream || [])
          .filter((s) => s && (s.type === "write" || s.type === "think") && s.text)
          .map((s) => s.text)
          .join("");

        detailNode = CS.section(detail.title + "（" + detail.id + "）",
          {
            color: "info", id: "jobs-detail",
            badge: h("div", { class: "cs-row" },
              statusBadge(detail.status),
              h("button", { class: "btn btn-sm", type: "button", onclick: () => { selectedId = ""; detail = null; render(); } }, "關閉"),
            ),
          },
          detail.error ? h("div", { class: "cs-banner", style: "background:rgba(160,42,42,0.1);border-color:rgba(160,42,42,0.3)" }, "錯誤：" + (typeof detail.error === "string" ? detail.error : JSON.stringify(detail.error))) : null,
          h("div", { class: "cs-sub" }, "結束時間：" + fmtTime(detail.ended_at) + (detail.note ? " ｜ " + detail.note : "")),
          logs.length
            ? h("div", { style: "max-height:280px;overflow:auto;padding:8px;border:1px solid var(--line,#ddd);border-radius:6px;background:var(--bg-sunken,rgba(0,0,0,0.02))" }, ...logs)
            : h("p", { class: "cs-sub" }, "無日誌內容"),
          streamText
            ? h("details", { style: "margin-top:8px" },
                h("summary", { style: "cursor:pointer;font-size:0.86rem" }, "展開模型串流輸出（" + streamText.length + " 字）"),
                h("pre", { class: "cs-mono", style: "max-height:300px;overflow:auto;white-space:pre-wrap;margin-top:6px" }, streamText),
              )
            : null,
        );
      }

      const table = list.length
        ? h("table", { class: "cs-table" },
            h("thead", {},
              h("tr", {},
                h("th", {}, "任務"),
                h("th", {}, "狀態"),
                h("th", {}, "結束時間"),
                h("th", {}, "摘要／錯誤"),
                h("th", {}, "操作"),
              ),
            ),
            h("tbody", {},
              ...list.map((j) =>
                h("tr", {},
                  h("td", {}, h("strong", {}, j.title), h("div", { class: "cs-sub cs-mono" }, j.id)),
                  h("td", {}, statusBadge(j.status)),
                  h("td", { class: "cs-sub" }, fmtTime(j.ended_at)),
                  h("td", { class: "cs-sub" }, j.error ? (typeof j.error === "string" ? j.error : JSON.stringify(j.error)).slice(0, 80) : (j.note || "")),
                  h("td", {},
                    h("button", {
                      class: "btn btn-sm" + (selectedId === j.id ? " btn-primary" : ""),
                      type: "button",
                      onclick: async () => {
                        const d = await FE.api("/api/system/jobs/history/" + encodeURIComponent(j.id));
                        selectedId = j.id;
                        detail = d.job;
                        render();
                      },
                    }, "檢視 Log"),
                  ),
                ),
              ),
            ),
          )
        : h("p", { class: "cs-sub" }, "尚無歷史任務紀錄。");

      const historySec = CS.section("歷史任務", { color: "ok", id: "jobs-history", badge: CS.badge(list.length + " 筆") }, table);

      ctx.view(h("div", { class: "cs-page" }, head, detailNode, historySec));
    }

    await render();
  };
})();
