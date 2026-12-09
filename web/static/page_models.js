// 統一模型中心（#/models）：集中管理 c2t / comicframe / t2c 全部離線模型下載與刪除
(function () {
  "use strict";

  const { h } = FE;
  const MOD_LABELS = {
    translate: "漫畫翻譯與嵌字（c2t）",
    frames: "分鏡切格與偵測（comicframe）",
    create: "小說轉漫與臉框避讓（t2c）",
  };

  PAGES.models = async (ctx) => {
    CS.setProject("", "");
    ctx.crumbs([{ label: "模型中心" }]);

    async function render() {
      const data = await FE.api("/api/system/models");
      if (ctx.active && !ctx.active()) return;
      const models = data.models || [];

      const head = h(
        "div",
        { class: "cs-head" },
        h(
          "div",
          {},
          h("h1", {}, "模型中心"),
          h("p", { class: "cs-sub cs-mono" }, "模型資料夾：" + (data.models_dir || "")),
        ),
        h(
          "div",
          { class: "cs-badges" },
          CS.badge(data.runtime ? "ONNX Runtime 就緒" : "缺少 ONNX Runtime", data.runtime ? "ok" : "warn"),
        ),
      );

      const groups = [
        ["translate", "accent"],
        ["frames", "info"],
        ["create", "ok"],
      ];
      const sections = groups.map(([mod, color]) => {
        const list = models.filter((m) => m.module === mod);
        const installed = list.filter((m) => m.installed).length;
        return FE.section(MOD_LABELS[mod] || mod, {
          color, id: "ms-models-" + mod, sub: `${installed}/${list.length}`,
        },
          h(
            "div",
            { class: "cs-grid" },
            ...list.map((m) => {
              const dlBtn = h(
                "button",
                {
                  class: "btn btn-sm btn-primary",
                  type: "button",
                  onclick: async () => {
                    const res = await FE.api("/api/system/models/" + encodeURIComponent(m.id) + "/download", {
                      method: "POST",
                    });
                    CS.toast("已開始下載：" + m.name);
                    CS.trackJob(res.job, () => render());
                  },
                },
                m.part_mb > 0 ? "續傳下載（" + m.part_mb + " MB）" : "下載（約 " + m.expected_mb + " MB）",
              );

              const delBtn = h(
                "button",
                {
                  class: "btn btn-sm btn-ghost",
                  type: "button",
                  onclick: async () => {
                    if (!(await FE.confirm("確定刪除模型檔「" + m.name + "」？", { danger: true, ok: "刪除" }))) return;
                    await FE.api("/api/system/models/" + encodeURIComponent(m.id), { method: "DELETE" });
                    CS.toast("已刪除模型");
                    render();
                  },
                },
                "刪除",
              );

              return h(
                "div",
                { class: "cs-card" },
                h(
                  "div",
                  { class: "cs-card-title" },
                  h("span", {}, m.name),
                  CS.badge(m.installed ? "已安裝 " + m.size_mb + " MB" : "未安裝", m.installed ? "ok" : "warn"),
                ),
                h("p", { class: "cs-sub" }, m.notes || ""),
                h("div", { class: "cs-sub cs-mono" }, m.relpath),
                h("div", { class: "cs-row" }, m.installed ? delBtn : dlBtn),
              );
            }),
          ),
        );
      });

      ctx.view(h("div", { class: "cs-page" }, head, ...sections));
    }

    await render();
  };
})();
