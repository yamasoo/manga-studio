// Comic Studio 共用前端命名空間與輔助函式（嚴格純 DOM，不使用 innerHTML）
(function () {
  "use strict";

  const { h } = FE;

  const CS = (window.CS = {
    shell: null,
    panel: null,
    currentPid: "",
    currentTitle: "",
    currentKind: "mixed",

    setProject(pid, title, kind) {
      CS.currentPid = pid || "";
      CS.currentTitle = title || pid || "";
      CS.currentKind = kind || "mixed";
      if (CS.shell && typeof CS.shell.refresh === "function") {
        CS.shell.refresh();
      }
    },

    openProject(p) {
      if (!p) return;
      CS.setProject(p.id, p.title, p.kind || "mixed");
      if (p.kind === "novel") {
        if (window.T2C && typeof window.T2C.setProject === "function") {
          window.T2C.setProject(p.path);
        }
        location.hash = "#/project";
      } else {
        location.hash = "#/project/" + encodeURIComponent(p.id);
      }
    },

    kindBadge(kind) {
      if (kind === "novel") return h("span", { class: "cs-badge", style: "background:rgba(44,79,140,0.16);color:#2c4f8c;font-weight:600" }, "小說轉漫");
      if (kind === "comic") return h("span", { class: "cs-badge", style: "background:rgba(138,59,46,0.16);color:#8a3b2e;font-weight:600" }, "漫畫譯嵌・分鏡");
      return h("span", { class: "cs-badge" }, "複合");
    },

    badge(text, cls) {
      return h("span", { class: "cs-badge" + (cls ? " " + cls : "") }, text);
    },

    // 可摺疊色塊區塊：沿用 CONFIG 頁的 FE.section 樣式；展開狀態以 id 存於 localStorage
    section(title, opts, ...children) {
      const o = Object.assign({}, opts || {});
      if (o.id && !String(o.id).startsWith("ms-")) o.id = "ms-" + o.id;
      return FE.section(title, o, ...children);
    },

    field(label, control, hint) {
      const nodes = [h("label", {}, label), control];
      if (hint) nodes.push(h("small", { class: "cs-sub" }, hint));
      return h("div", { class: "cs-field" }, ...nodes);
    },

    trackJob(job, onDone) {
      if (CS.panel && job) {
        CS.panel.attach(job, { ondone: onDone });
      }
    },

    toast(msg, kind) {
      if (FE.toast) FE.toast(msg, kind || "info");
      else console.log("[CS]", msg);
    },

    async pickPath(mode, title, filetypes) {
      try {
        const res = await FE.api("/api/system/pick-path", {
          method: "POST",
          body: { mode: mode || "file", title: title || "", filetypes: filetypes || null },
        });
        return res.path || "";
      } catch (err) {
        CS.toast("無法開啟選擇視窗：" + (err.message || err), "error");
        return "";
      }
    },
  });
})();
