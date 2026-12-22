// 統一設定頁（#/settings）：比照 Novel Studio v3.3.0 分頁與互動設計
// 分頁：一般與作品庫 | 雲端與 AI 連線 | 本機引擎與模型庫 | 翻譯與 OCR | 分鏡與出圖 | 嵌字與 QA
(function () {
  "use strict";

  const { h } = FE;

  const feTokenHeaders = () => {
    const token = (document.querySelector('meta[name="fe-token"]') || {}).content || "";
    return token ? { "X-FE-Token": token } : {};
  };

  PAGES.settings = async (ctx) => {
    CS.setProject("", "");
    ctx.crumbs([{ label: "設定" }]);

    const TABS = [
      ["general", "一般與作品庫"],
      ["ai", "雲端與 AI 連線"],
      ["runtime", "本機引擎與模型庫"],
      ["translate", "翻譯與 OCR"],
      ["vision", "分鏡與出圖"],
      ["lettering", "嵌字與 QA"],
    ];

    let activeTab = FE.store.get("settings.tab", "ai");
    if (!TABS.some(([id]) => id === activeTab)) activeTab = "ai";

    // 只先等核心設定就立刻渲染畫面，其餘較慢的掃描／環境檢查／Git 資訊改在背景非同步載入
    const cfgState = await FE.api("/api/system/config");
    if (ctx.active && !ctx.active()) return;

    let state = cfgState;
    let cfg = JSON.parse(JSON.stringify(state.config || {}));
    let ggufList = [];
    let catalogState = { models: [] };
    let doctorState = null;
    let updateInfo = null;
    let updateCheckRes = null;
    const expandedProvs = new Set();
    const fetchedModels = {};
    const testNotes = {};

    const safeRerender = () => {
      if (ctx.active && !ctx.active()) return;
      const tag = (document.activeElement && document.activeElement.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (typeof render === "function") render();
    };
    FE.api("/api/system/llama/models").then((r) => { ggufList = (r && r.models) || []; safeRerender(); }).catch(() => {});
    FE.api("/api/system/models").then((r) => { if (r) catalogState = r; safeRerender(); }).catch(() => {});
    FE.api("/api/system/doctor").then((r) => { doctorState = r || null; safeRerender(); }).catch(() => {});
    FE.api("/api/system/update/info").then((r) => { updateInfo = r || null; safeRerender(); }).catch(() => {});

    function switchTab(id) {
      activeTab = id;
      FE.store.set("settings.tab", id);
      render();
    }

    async function saveAll(silent) {
      if (cfg.comfy && cfg.comfy.profiles && typeof cfg.comfy.profiles === "object") {
        Object.keys(cfg.comfy.profiles).forEach((k) => {
          if (k.startsWith("_")) return;
          const pr = cfg.comfy.profiles[k];
          if (pr && Array.isArray(pr.loras)) {
            pr.loras = pr.loras.filter((x) => x && String(x.name || "").trim());
          }
        });
      }
      const res = await FE.api("/api/system/config", { method: "PUT", body: cfg });
      state = Object.assign(state, res);
      cfg = JSON.parse(JSON.stringify(res.config || cfg));
      if (!silent) CS.toast("設定已儲存（舊檔已備份為 config.json.bak）");
      render();
    }

    function sourceLabel(src) {
      if (src === "keyring") return "Windows 認證管理員";
      if (src === "env") return "系統環境變數";
      if (src === "dotenv") return ".env";
      return "";
    }

    /* ── 分頁 1：一般與作品庫 ── */
    function renderGeneral() {
      const libIn = h("input", {
        type: "text",
        value: cfg.library || "",
        placeholder: "留空＝專案根/projects",
        style: "flex:1",
        oninput: (e) => { cfg.library = e.target.value; },
      });
      const pickLibBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          const p = await CS.pickPath("dir", "選擇作品庫目錄");
          if (p) { cfg.library = p; libIn.value = p; }
        },
      }, "選資料夾…");

      const modIn = h("input", {
        type: "text",
        value: (cfg.models && cfg.models.dir) || "",
        placeholder: "留空＝專案根/models（可指向共用資料夾）",
        style: "flex:1",
        oninput: (e) => { cfg.models = cfg.models || {}; cfg.models.dir = e.target.value; },
      });
      const pickModBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          const p = await CS.pickPath("dir", "選擇共用模型目錄");
          if (p) { cfg.models = cfg.models || {}; cfg.models.dir = p; modIn.value = p; }
        },
      }, "選資料夾…");

      const extraIn = h("textarea", {
        rows: 3,
        placeholder: "每行一個只掃描不下載的外部模型資料夾（例如 E:\\novel-studio\\models）",
        oninput: (e) => {
          cfg.models = cfg.models || {};
          cfg.models.extra_dirs = e.target.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
        },
      }, ((cfg.models && cfg.models.extra_dirs) || []).join("\n"));

      const readSel = h(
        "select",
        { onchange: (e) => { cfg.reading = e.target.value; } },
        h("option", { value: "rtl", selected: cfg.reading !== "ltr" }, "右翻（日式漫畫）"),
        h("option", { value: "ltr", selected: cfg.reading === "ltr" }, "左翻（歐美／條漫）"),
      );

      cfg.update = cfg.update || {};
      const curUpd = (updateInfo && updateInfo.current) || {};
      const curChannel = cfg.update.channel || (updateInfo && updateInfo.channel) || "stable";
      const chSel = h(
        "select",
        {
          onchange: (e) => {
            cfg.update = cfg.update || {};
            cfg.update.channel = e.target.value;
            updateCheckRes = null;
          },
        },
        h("option", { value: "stable", selected: curChannel === "stable" }, "穩定版（main）"),
        h("option", { value: "dev", selected: curChannel === "dev" }, "測試版（dev）"),
      );

      const checkBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          try {
            const ch = (cfg.update && cfg.update.channel) || "stable";
            updateCheckRes = await FE.api("/api/system/update/check?channel=" + encodeURIComponent(ch));
            if (!updateCheckRes.ok) {
              CS.toast(updateCheckRes.error || "檢查更新失敗", "error");
            } else if (updateCheckRes.has_update) {
              CS.toast("發現新版本！");
            } else {
              CS.toast("目前已是最新版本");
            }
          } catch (err) {
            CS.toast("檢查更新失敗：" + (err.message || err), "error");
          }
          render();
        },
      }, "檢查更新");

      const applyBtn = (updateCheckRes && updateCheckRes.has_update)
        ? h("button", {
            class: "btn btn-sm btn-primary",
            type: "button",
            onclick: async () => {
              const ch = (cfg.update && cfg.update.channel) || "stable";
              if (!(await FE.confirm("確定立即更新並重新啟動 Comic Studio？", { ok: "更新並重啟" }))) return;
              try {
                await saveAll(true);
                await FE.api("/api/system/update/apply", {
                  method: "POST",
                  body: { channel: ch, port: Number(location.port || 8010), restart: true },
                });
                CS.toast("更新程序已啟動，數秒後將自動重新整理頁面");
                setTimeout(() => {
                  const timer = setInterval(async () => {
                    try {
                      const r = await fetch("/api/system/update/info", { cache: "no-store" });
                      if (r.ok) {
                        clearInterval(timer);
                        location.reload();
                      }
                    } catch (_) {}
                  }, 1500);
                }, 3000);
              } catch (err) {
                CS.toast("啟動更新失敗：" + (err.message || err), "error");
              }
            },
          }, "一鍵更新並重啟")
        : null;

      const updCard = CS.section(
        "版本與更新",
        { color: "info", id: "set-update" },
        CS.field(
          "目前版本",
          h("div", { class: "cs-row", style: "flex-wrap:wrap;gap:6px" },
            CS.badge(curUpd.version || "dev"),
            curUpd.branch ? CS.badge(curUpd.branch) : null,
            curUpd.dirty ? CS.badge("有未提交修改", "warn") : null,
          ),
        ),
        CS.field("更新通道", h("div", { class: "cs-row" }, chSel, checkBtn, applyBtn)),
        updateCheckRes
          ? h("div", { class: "cs-sub", style: "margin-top:6px" },
              !updateCheckRes.ok
                ? h("div", { style: "color:var(--err, #a02a2a)" }, updateCheckRes.error || "檢查更新失敗")
                : (updateCheckRes.has_update
                    ? h("div", {},
                        h("strong", {}, "有可用更新（" + (updateCheckRes.latest_commit || "") + "）"),
                        ...(updateCheckRes.notes || []).map((line) => h("div", { class: "cs-mono" }, line)),
                      )
                    : h("div", {}, "目前已是最新版本")),
            )
          : null,
      );

      return h(
        "div",
        { style: "display:flex;flex-direction:column;gap:14px" },
        CS.section(
          "一般與作品庫",
          { color: "accent", id: "set-general" },
          CS.field("作品庫目錄（library）", h("div", { class: "cs-row" }, libIn, pickLibBtn), "目前生效：" + ((state.paths && state.paths.library) || "")),
          CS.field("共用模型目錄（models.dir）", h("div", { class: "cs-row" }, modIn, pickModBtn), "目前生效：" + ((state.paths && state.paths.models) || "")),
          CS.field("額外唯讀模型目錄（models.extra_dirs）", extraIn),
          CS.field("預設閱讀方向", readSel),
        ),
        updCard,
      );
    }

    /* ── 分頁 2：雲端與 AI 連線（完全對標 Novel Studio） ── */
    function renderAI() {
      cfg.providers = cfg.providers || [];
      cfg.stage_providers = cfg.stage_providers || {};
      const providers = cfg.providers;
      const secrets = state.secrets || {};

      const defSel = h(
        "select",
        { onchange: (e) => { cfg.default_provider = e.target.value; } },
        ...providers.map((p) =>
          h("option", { value: p.id, selected: cfg.default_provider === p.id }, (p.name || p.id) + "（" + p.id + "）"),
        ),
      );

      const STAGES = [
        ["translate", "漫畫翻譯（c2t）"],
        ["ocr_vl", "多模態 OCR（c2t VLM）"],
        ["adapt", "小說切對話與規劃（t2c）"],
        ["script", "漫畫劇本（t2c）"],
        ["storyboard", "分鏡生成（t2c）"],
        ["bible", "視覺聖經（t2c）"],
        ["qa", "看圖校對（t2c QA）"],
      ];

      const stageDetails = h(
        "details",
        { style: "margin:6px 0 14px" },
        h("summary", { style: "cursor:pointer;font-size:0.9rem;color:var(--fg-muted,#666)" }, "依任務階段指定不同執行者（進階）"),
        h(
          "div",
          { class: "cs-g2", style: "margin-top:10px" },
          ...STAGES.map(([k, label]) =>
            CS.field(
              label,
              h(
                "select",
                { onchange: (e) => { cfg.stage_providers[k] = e.target.value; } },
                h("option", { value: "", selected: !cfg.stage_providers[k] }, "（跟隨預設執行者）"),
                ...providers.map((p) => h("option", { value: p.id, selected: cfg.stage_providers[k] === p.id }, p.name || p.id)),
              ),
            ),
          ),
        ),
      );


      /* 思考強度：adapter 決定怎麼送給該供應商；各階段沒單獨指定就用「預設」。
         DeepSeek 伺服器預設是開著思考，思考內容會佔用最大輸出額度，所以建議關閉或調低。 */
      const REASON_ADAPTERS = [
        ["none", "不處理（用供應商預設）"],
        ["deepseek", "DeepSeek（thinking 開關＋reasoning_effort）"],
        ["openai_effort", "OpenAI 相容（reasoning_effort）"],
        ["gemini_thinking", "Gemini（thinkingBudget）"],
        ["qwen_template", "Qwen／llama.cpp（enable_thinking）"],
      ];
      const REASON_LEVELS = [["off", "關閉"], ["low", "低"], ["medium", "中"], ["high", "高"], ["max", "最高"]];
      const REASON_STAGES = [
        ["annotate", "切對話"], ["adapt", "改編規劃"], ["script", "漫畫劇本"],
        ["storyboard", "分鏡生成"], ["bible", "視覺聖經"], ["qa", "看圖校對"],
      ];
      function reasoningBlock(p) {
        const r = () => (p.reasoning = p.reasoning || { adapter: "none" });
        const lvlSel = (key, blankLabel) => h(
          "select",
          { onchange: (e) => { if (e.target.value) r()[key] = e.target.value; else delete r()[key]; } },
          blankLabel ? h("option", { value: "", selected: !(p.reasoning || {})[key] }, blankLabel) : null,
          ...REASON_LEVELS.map(([v, l]) => h("option", { value: v, selected: ((p.reasoning || {})[key] || (blankLabel ? "" : "off")) === v }, l)),
        );
        return h(
          "details",
          Object.assign({ style: "margin-top:8px" }, (p.reasoning && p.reasoning.adapter && p.reasoning.adapter !== "none") ? { open: true } : {}),
          h("summary", { style: "cursor:pointer;font-size:0.9rem" }, "思考強度與各階段溫度（進階）"),
          h(
            "div",
            { class: "cs-g2", style: "margin-top:8px" },
            CS.field("思考方式（adapter）", h(
              "select",
              { onchange: (e) => { r().adapter = e.target.value; } },
              ...REASON_ADAPTERS.map(([v, l]) => h("option", { value: v, selected: ((p.reasoning || {}).adapter || "none") === v }, l)),
            )),
            CS.field("預設強度", lvlSel("default")),
            ...REASON_STAGES.map(([k, l]) => CS.field(l, lvlSel(k, "（跟隨預設）"))),
          ),
          h("div", { style: "margin-top:10px;font-size:0.9rem" }, "各階段溫度（空白＝用上面的「溫度」；純 JSON 輸出建議 0.1–0.3）"),
          h(
            "div",
            { class: "cs-g2", style: "margin-top:6px" },
            ...REASON_STAGES.map(([k, l]) => CS.field(l + " 溫度", h("input", {
              type: "number", step: 0.1, min: 0, max: 2, placeholder: "跟隨預設",
              value: (p.stage_temperature || {})[k] ?? "",
              oninput: (e) => {
                p.stage_temperature = p.stage_temperature || {};
                if (e.target.value === "") delete p.stage_temperature[k]; else p.stage_temperature[k] = Number(e.target.value);
              },
            }))),
          ),
        );
      }

      const provRows = providers.map((p, idx) => {
        const isOpen = expandedProvs.has(p.id);
        const isLocal = p.id === "llamacpp" || p.id === "local_ocr_llamacpp" || (p.base_url || "").includes("127.0.0.1:8080");
        let keyIn = null;
        const keyInfo = p.key_env ? secrets[p.key_env] : null;
        const keyBadge = p.key_env
          ? CS.badge(
              keyInfo && keyInfo.has_key ? sourceLabel(keyInfo.source) : "未設定 " + p.key_env,
              keyInfo && keyInfo.has_key ? "ok" : "warn",
            )
          : CS.badge("本機免金鑰");

        const testBtn = h("button", {
          class: "btn btn-sm",
          type: "button",
          onclick: async () => {
            const body = { id: p.id, base_url: p.base_url, model: p.model };
            if (keyIn && keyIn.value.trim()) body.api_key = keyIn.value.trim();
            testNotes[p.id] = "測試中…";
            render();
            try {
              const r = await FE.api("/api/system/providers/test", {
                method: "POST",
                body,
              });
              if (r.ok) {
                if (Array.isArray(r.models) && r.models.length) fetchedModels[p.id] = r.models;
                testNotes[p.id] = "✓ " + (r.detail || "連線正常");
                CS.toast(p.name + "：" + (r.detail || "連線正常"));
              } else {
                testNotes[p.id] = "✗ " + (r.error || "連線失敗");
                CS.toast(p.name + "：" + (r.error || "連線失敗"), "error");
              }
            } catch (err) {
              testNotes[p.id] = "✗ " + (err.message || err);
            }
            render();
          },
        }, "測試連線 / 抓模型清單");

        const toggleBtn = h("button", {
          class: "btn btn-sm btn-ghost",
          type: "button",
          onclick: () => {
            if (isOpen) expandedProvs.delete(p.id);
            else expandedProvs.add(p.id);
            render();
          },
        }, isOpen ? "收起" : "展開設定");

        const delBtn = h("button", {
          class: "btn btn-sm btn-ghost",
          type: "button",
          style: "color:var(--err, #a02a2a)",
          onclick: async () => {
            if (!(await FE.confirm("確定刪除供應商「" + (p.name || p.id) + "」？", { danger: true, ok: "刪除" }))) return;
            cfg.providers.splice(idx, 1);
            render();
          },
        }, "刪除");

        const headRow = h(
          "div",
          { class: "cs-prov-head" },
          h(
            "div",
            { class: "cs-row" },
            h("strong", {}, p.name || p.id),
            CS.badge(p.id),
            p.model ? CS.badge(p.model) : null,
            keyBadge,
            testNotes[p.id] ? h("span", { class: "cs-sub" }, testNotes[p.id]) : null,
          ),
          h("div", { class: "cs-row" }, testBtn, toggleBtn, delBtn),
        );

        let bodyNode = null;
        if (isOpen) {
          const dlId = "cs-ml-" + p.id;
          const mList = fetchedModels[p.id] || [];
          const modelIn = h("input", {
            type: "text",
            list: dlId,
            value: p.model || "",
            placeholder: isLocal ? "選填；實際 .gguf 由本機引擎決定" : "模型名稱",
            oninput: (e) => { p.model = e.target.value; },
          });
          const dataList = h("datalist", { id: dlId }, ...mList.map((m) => h("option", { value: m })));

          keyIn = h("input", {
            type: "password",
            placeholder: p.key_env ? "輸入新金鑰後按「存入金鑰庫」（不會存進檔案）" : "本機服務可留空",
            style: "flex:1",
          });
          const saveKeyBtn = p.key_env
            ? h("button", {
                class: "btn btn-sm",
                type: "button",
                onclick: async () => {
                  const res = await FE.api("/api/system/secret", {
                    method: "POST",
                    body: { key_env: p.key_env, value: keyIn.value },
                  });
                  state.secrets = res.secrets || state.secrets;
                  keyIn.value = "";
                  CS.toast("已更新系統金鑰庫：" + p.key_env);
                  render();
                },
              }, "存入金鑰庫")
            : null;

          const localBanner = isLocal
            ? h(
                "div",
                { class: "cs-banner" },
                h("span", {}, "此卡片設定本機連線網址與上下文／輸出預算；實際載入哪顆 .gguf 模型請統一在「本機引擎與模型庫」選擇，執行時會自動啟動。"),
                h("div", {}, h("button", {
                  class: "btn btn-sm",
                  type: "button",
                  onclick: () => switchTab("runtime"),
                }, "前往本機引擎與模型庫選模型 →")),
              )
            : null;

          bodyNode = h(
            "div",
            { class: "cs-prov-body" },
            localBanner,
            h(
              "div",
              { class: "cs-g2" },
              CS.field("顯示名稱", h("input", { type: "text", value: p.name || "", oninput: (e) => { p.name = e.target.value; } })),
              CS.field("網址（Base URL）", h("input", { type: "text", value: p.base_url || "", oninput: (e) => { p.base_url = e.target.value; } })),
              CS.field(isLocal ? "模型別名（選填；實際 .gguf 由本機模型庫決定）" : "模型名稱", h("div", {}, modelIn, dataList)),
              CS.field("API 金鑰", h("div", { class: "cs-row" }, keyIn, saveKeyBtn)),
              CS.field("或用環境變數名稱（key_env）", h("input", { type: "text", value: p.key_env || "", placeholder: "例如 DEEPSEEK_API_KEY", oninput: (e) => { p.key_env = e.target.value; } })),
              CS.field("上下文長度（tokens）", h("input", { type: "number", value: p.context_tokens ?? 32768, oninput: (e) => { p.context_tokens = Number(e.target.value || 0); } })),
              CS.field("最大輸出（tokens）", h("input", { type: "number", value: p.max_output ?? 8192, oninput: (e) => { p.max_output = Number(e.target.value || 0); } })),
              CS.field("溫度（temperature）", h("input", { type: "number", step: 0.1, min: 0, max: 2, value: p.temperature ?? 0.7, oninput: (e) => { p.temperature = Number(e.target.value || 0); } })),
            ),
            h("label", { class: "cs-row", style: "cursor:pointer;margin-top:4px" },
              h("input", { type: "checkbox", checked: p.json_mode !== false, onchange: (e) => { p.json_mode = !!e.target.checked; } }),
              h("span", {}, "支援 JSON 模式（response_format）"),
            ),
            isLocal ? null : reasoningBlock(p),
          );
        }

        return h("div", { class: "cs-prov-row" }, headRow, bodyNode);
      });

      const addProvBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: () => {
          const nid = "custom_" + (cfg.providers.length + 1);
          cfg.providers.push({
            id: nid,
            type: "openai",
            name: "自訂 OpenAI 相容服務",
            base_url: "https://api.openai.com/v1",
            model: "",
            key_env: "CUSTOM_API_KEY",
            context_tokens: 32768,
            max_output: 8192,
            temperature: 0.7,
            json_mode: true,
          });
          expandedProvs.add(nid);
          render();
        },
      }, "＋ 新增 AI 供應商");

      return CS.section(
        "AI 執行者",
        { color: "info", id: "set-runner" },
        h("p", { class: "cs-sub" }, "新輸入的 API 金鑰會存進 Windows 認證管理員（與 Novel Studio 共用服務名 novel-studio），不會寫進任何設定檔。"),
        CS.field("預設執行者", defSel),
        stageDetails,
        ...provRows,
        h("div", { style: "margin-top:8px" }, addProvBtn),
      );
    }

    /* ── 分頁 3：本機引擎與模型庫（對標 Novel Studio） ── */
    function renderRuntime() {
      cfg.llama = cfg.llama || {};
      const ll = state.llama || {};

      const binIn = h("input", { type: "text", value: cfg.llama.server_bin || "", placeholder: "例如：C:\\llama\\llama-server.exe", style: "flex:1", oninput: (e) => { cfg.llama.server_bin = e.target.value; } });
      const pickBinBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          const p = await CS.pickPath("file", "選擇 llama-server 執行檔", [["執行檔", "*.exe"], ["所有檔案", "*.*"]]);
          if (p) { cfg.llama.server_bin = p; binIn.value = p; }
        },
      }, "選檔案…");

      const basaltIn = h("input", { type: "text", value: cfg.llama.basalt_bin || "", placeholder: "選填，例如：D:\\Basalt\\bin\\basalt.exe（執行 .basalt 模型）", style: "flex:1", oninput: (e) => { cfg.llama.basalt_bin = e.target.value; } });
      const pickBasaltBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          const p = await CS.pickPath("file", "選擇 basalt.exe 執行檔", [["執行檔", "*.exe"], ["所有檔案", "*.*"]]);
          if (p) { cfg.llama.basalt_bin = p; basaltIn.value = p; }
        },
      }, "選檔案…");

      const modIn = h("input", { type: "text", value: cfg.llama.model_path || "", placeholder: "留空＝自動使用 models/sakura-1.5b-qwen2.5-v1.0-Q5KS.gguf，支援 .gguf / .basalt", style: "flex:1", oninput: (e) => { cfg.llama.model_path = e.target.value; } });
      const pickGgufBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          const p = await CS.pickPath("file", "選擇本機模型檔（.gguf / .basalt）", [["本機模型", "*.gguf;*.basalt"], ["GGUF 模型", "*.gguf"], ["Basalt 模型", "*.basalt"], ["所有檔案", "*.*"]]);
          if (p) { cfg.llama.model_path = p; modIn.value = p; }
        },
      }, "選檔案…");

      const portIn = h("input", { type: "number", value: cfg.llama.port || 8080, oninput: (e) => { cfg.llama.port = Number(e.target.value || 8080); } });
      const argsIn = h("input", { type: "text", value: cfg.llama.args || "", oninput: (e) => { cfg.llama.args = e.target.value; } });
      const autoChk = h("input", {
        type: "checkbox",
        checked: cfg.llama.auto_start !== false,
        onchange: (e) => { cfg.llama.auto_start = !!e.target.checked; },
      });

      const llamaMsg = h("div", { class: "cs-sub" }, "");

      async function doStartLlama(overrideModelPath) {
        if (overrideModelPath !== undefined) {
          cfg.llama.model_path = overrideModelPath;
          modIn.value = overrideModelPath;
        }
        const isBasalt = /\.basalt$/i.test(cfg.llama.model_path || "");
        const engLabel = isBasalt ? "Basalt" : "llama-server";
        llamaMsg.textContent = "儲存設定並啟動 " + engLabel + " 中（載入模型可能需要數秒）…";
        try {
          await saveAll(true);
          const res = await FE.api("/api/system/llama/start", { method: "POST" });
          state.llama = res.llama;
          CS.toast(engLabel + " 已啟動");
          if (CS.refreshRuntime) CS.refreshRuntime();
          render();
        } catch (err) {
          const msg = (err && err.message) ? err.message : String(err);
          llamaMsg.textContent = "✗ 啟動失敗：" + msg;
          CS.toast("啟動失敗：" + msg, "error");
        }
      }

      const engineLabel = ll.engine === "basalt" ? "Basalt" : "llama-server";
      const engineCard = FE.section(
        "本機推論引擎（llama.cpp / Basalt）",
        {
          color: "accent", id: "ms-set-rt-engine",
          badge: CS.badge(ll.ready ? engineLabel + " 運作中 (" + ll.base_url + ")" : "未啟動", ll.ready ? "ok" : "warn"),
        },
        h("div", { class: "cs-row" },
          h("button", { class: "btn btn-sm btn-primary", type: "button", onclick: () => doStartLlama() }, "啟動本機引擎"),
          h("button", {
            class: "btn btn-sm",
            type: "button",
            onclick: async () => {
              const res = await FE.api("/api/system/llama/stop", { method: "POST" });
              state.llama = res.llama;
              CS.toast("已停止本機引擎並釋放 VRAM");
              if (CS.refreshRuntime) CS.refreshRuntime();
              render();
            },
          }, "停止 / 釋放 VRAM"),
        ),
        llamaMsg,
        h("div", { class: "cs-g2" },
          CS.field("llama-server 執行檔路徑（執行 .gguf）", h("div", { class: "cs-row" }, binIn, pickBinBtn)),
          CS.field("basalt.exe 執行檔路徑（選填，執行 .basalt）", h("div", { class: "cs-row" }, basaltIn, pickBasaltBtn)),
          CS.field("目前指定本機模型（.gguf / .basalt，留空＝Sakura-1.5B）", h("div", { class: "cs-row" }, modIn, pickGgufBtn)),
          CS.field("埠號（port）", portIn),
          CS.field("啟動參數（.basalt 自動優先使用 basalt_config.json）", argsIn),
        ),
        h("label", { class: "cs-row", style: "cursor:pointer" }, autoChk, h("span", {}, "於辨識／翻譯時自動在背景啟動本機推論引擎")),
      );

      // 卡片 2：已掃描本機 .gguf / .basalt 清單（一鍵切換並啟動）
      const rescanBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          const r = await FE.api("/api/system/llama/models");
          ggufList = r.models || [];
          CS.toast("已掃描到 " + ggufList.length + " 個本機模型（.gguf / .basalt）");
          render();
        },
      }, "重新掃描模型");

      const ggufCard = FE.section(
        "已掃描的本機模型庫（GGUF / Basalt：" + ggufList.length + "）",
        { color: "info", id: "ms-set-rt-gguf", collapsed: !ggufList.length, badge: rescanBtn },
        h("p", { class: "cs-sub" }, "自動掃描共用模型目錄（models.dir）、額外唯讀目錄（models.extra_dirs）與 Basalt 模型目錄。點「選用並啟動」即可直接切換模型。"),
        ggufList.length
          ? h("div", {}, ...ggufList.map((m) => {
              const isCur = (cfg.llama.model_path || "").toLowerCase() === m.path.toLowerCase();
              const isBasalt = m.engine === "basalt" || /\.basalt$/i.test(m.name || "");
              const sizeTxt = m.size_mb >= 1024 ? (m.size_mb / 1024).toFixed(2) + " GB" : m.size_mb + " MB";
              return h("div", { class: "cs-model-row" },
                h("div", {},
                  h("strong", {}, m.name),
                  " ",
                  CS.badge(isBasalt ? "Basalt" : "GGUF", isBasalt ? "ok" : undefined),
                  " ",
                  CS.badge(sizeTxt),
                  m.has_config ? CS.badge("basalt_config.json") : null,
                  isCur ? CS.badge("目前指定", "ok") : null,
                  h("div", { class: "cs-sub cs-mono" }, m.path),
                ),
                h("button", {
                  class: "btn btn-sm btn-primary",
                  type: "button",
                  onclick: () => doStartLlama(m.path),
                }, "選用並啟動"),
              );
            }))
          : h("p", { class: "cs-sub" }, "目前目錄下沒有掃描到 .gguf / .basalt 檔，請在下方下載 SakuraLLM-1.5B、填入 basalt.exe 路徑，或於「一般與作品庫」指定外部模型目錄。"),
      );

      // 卡片 3：漫畫離線模型庫（CTD / LaMa / manga-ocr / Sakura / RT-DETRv4 / 臉框）
      const cModels = (catalogState && catalogState.models) || [];
      const hubCard = FE.section(
        "漫畫離線模型庫（CTD / LaMa / manga-ocr / 分鏡 / 臉框）",
        {
          color: "ok", id: "ms-set-rt-hub", collapsed: true,
          badge: h("a", { class: "btn btn-sm", href: "#/models" }, "開啟完整模型中心 →"),
        },
        ...cModels.map((m) =>
          h("div", { class: "cs-model-row" },
            h("div", {},
              h("strong", {}, m.name),
              " ",
              CS.badge(m.installed ? "已安裝 " + m.size_mb + " MB" : "未安裝", m.installed ? "ok" : "warn"),
            ),
            m.installed
              ? h("button", {
                  class: "btn btn-sm btn-ghost",
                  type: "button",
                  onclick: async () => {
                    if (!(await FE.confirm("確定刪除模型「" + m.name + "」？", { danger: true, ok: "刪除" }))) return;
                    await FE.api("/api/system/models/" + encodeURIComponent(m.id), { method: "DELETE" });
                    catalogState = await FE.api("/api/system/models");
                    render();
                  },
                }, "刪除")
              : h("button", {
                  class: "btn btn-sm btn-primary",
                  type: "button",
                  onclick: async () => {
                    const res = await FE.api("/api/system/models/" + encodeURIComponent(m.id) + "/download", { method: "POST" });
                    CS.toast("已開始下載：" + m.name);
                    CS.trackJob(res.job, async () => {
                      catalogState = await FE.api("/api/system/models");
                      render();
                    });
                  },
                }, "下載（" + m.expected_mb + " MB）"),
          ),
        ),
      );

      // 卡片 4：環境診斷與選配資源（ffmpeg / PDF / 動畫管線 / Magi v2）
      const refreshDoctorBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          try {
            doctorState = await FE.api("/api/system/doctor");
            CS.toast("診斷已完成");
          } catch (err) {
            CS.toast("診斷失敗：" + (err.message || err), "error");
          }
          render();
        },
      }, "重新診斷");

      function installPkgBtn(group, label) {
        return h("button", {
          class: "btn btn-sm btn-primary",
          type: "button",
          onclick: async () => {
            try {
              const res = await FE.api("/api/system/packages/install", {
                method: "POST",
                body: { group },
              });
              CS.toast("已開始安裝：" + label);
              CS.trackJob(res.job, async () => {
                doctorState = await FE.api("/api/system/doctor").catch(() => doctorState);
                render();
              });
            } catch (err) {
              CS.toast("安裝啟動失敗：" + (err.message || err), "error");
            }
          },
        }, "一鍵安裝 " + label);
      }

      const docItems = (doctorState && doctorState.items) || [];
      const docCounts = (doctorState && doctorState.counts) || { ok: 0, warn: 0, err: 0 };
      const doctorCard = FE.section(
        "環境診斷與選配資源（" + docCounts.ok + " 正常 / " + docCounts.warn + " 提醒 / " + docCounts.err + " 錯誤）",
        { color: docCounts.err > 0 ? "err" : (docCounts.warn > 0 ? "warn" : "ok"), id: "ms-set-rt-doctor", badge: refreshDoctorBtn },
        h("div", { class: "cs-row", style: "flex-wrap:wrap;gap:8px;margin-bottom:8px" },
          installPkgBtn("video", "動畫轉漫畫套件組（requirements-video.txt）"),
          installPkgBtn("pdf", "PDF 匯入支援（pypdfium2）"),
        ),
        docItems.length
          ? h("div", {}, ...docItems.map((it) =>
              h("div", { class: "cs-model-row" },
                h("div", {},
                  h("strong", {}, it.title || it.id),
                  " ",
                  CS.badge(it.level === "ok" ? "正常" : (it.level === "err" ? "錯誤" : "選配 / 提醒"), it.level === "ok" ? "ok" : (it.level === "err" ? "err" : "warn")),
                  it.detail ? h("div", { class: "cs-sub" }, it.detail) : null,
                  it.fix && it.level !== "ok" ? h("div", { class: "cs-sub cs-mono" }, "修復：" + it.fix) : null,
                ),
              ),
            ))
          : h("p", { class: "cs-sub" }, "尚未取得診斷報告，請點右上角「重新診斷」。"),
      );

      return h("div", { style: "display:flex;flex-direction:column;gap:14px" }, engineCard, ggufCard, hubCard, doctorCard);
    }

    /* ── 分頁 4：翻譯與 OCR（c2t） ── */
    function renderTranslate() {
      cfg.ocr = cfg.ocr || {};
      cfg.magi = cfg.magi || {};
      const openccSel = h(
        "select",
        { onchange: (e) => { cfg.ocr.opencc = e.target.value; } },
        h("option", { value: "s2twp", selected: (cfg.ocr.opencc || "s2twp") === "s2twp" }, "轉台灣繁體（含台灣用語，s2twp）"),
        h("option", { value: "s2t", selected: cfg.ocr.opencc === "s2t" }, "轉標準繁體（s2t）"),
        h("option", { value: "t2s", selected: cfg.ocr.opencc === "t2s" }, "轉簡體中文（t2s）"),
        h("option", { value: "off", selected: cfg.ocr.opencc === "off" }, "不自動轉換"),
      );
      const magiPyIn = h("input", { type: "text", value: cfg.magi.python || "", placeholder: "選填：已有 PyTorch 環境的 python.exe", style: "flex:1", oninput: (e) => { cfg.magi.python = e.target.value; } });
      const pickMagiBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: async () => {
          const p = await CS.pickPath("file", "選擇 Magi v2 用的 python.exe", [["Python", "python*.exe"], ["所有檔案", "*.*"]]);
          if (p) { cfg.magi.python = p; magiPyIn.value = p; }
        },
      }, "選檔案…");

      return h(
        "div",
        { style: "display:flex;flex-direction:column;gap:14px" },
        CS.section("辨識、繁簡轉換與圖片縮放（c2t）", { color: "ok", id: "set-ocr" },
          CS.field("譯文繁簡自動轉換（OpenCC）", openccSel),
          h("label", { class: "cs-row", title: "依原文字數推算每句上限並告訴模型；翻完仍明顯超長的句子，再呼叫一次請模型改短。SakuraLLM 聽不懂長度要求，不套用。" },
            h("input", { type: "checkbox", checked: cfg.ocr.fit_length !== false, onchange: (e) => { cfg.ocr.fit_length = e.target.checked; } }),
            "控制譯文長度，盡量放進原本的對話框"),
          h("div", { class: "cs-g2" },
            CS.field("長邊上限（px）", h("input", { type: "number", step: 100, min: 600, max: 4096, value: cfg.ocr.max_edge ?? 1600, oninput: (e) => { cfg.ocr.max_edge = Number(e.target.value || 1600); } })),
            CS.field("JPEG 品質", h("input", { type: "number", min: 50, max: 100, value: cfg.ocr.jpeg_quality ?? 88, oninput: (e) => { cfg.ocr.jpeg_quality = Number(e.target.value || 88); } })),
            CS.field("預設來源語言", h("input", { type: "text", value: cfg.ocr.default_source_lang || "日文", oninput: (e) => { cfg.ocr.default_source_lang = e.target.value; } })),
            CS.field("預設目標語言", h("input", { type: "text", value: cfg.ocr.default_target_lang || "繁體中文（台灣用語）", oninput: (e) => { cfg.ocr.default_target_lang = e.target.value; } })),
          ),
        ),
        CS.section("自動說話者（選配：Magi v2，CPU）", { color: "warn", id: "set-magi", collapsed: true },
          CS.field("指定現有 PyTorch Python 路徑（選填）", h("div", { class: "cs-row" }, magiPyIn, pickMagiBtn)),
        ),
      );
    }

    /* ── 分頁 5：分鏡與出圖（comicframe + ComfyUI 完整 Profile / 模型 / Preset） ── */
    let comfyLists = null;
    let comfyGuess = null;
    const wfScan = {};      // profile 名稱 → /comfy/workflow/scan 的結果（宣告式佔位符參數）

    function renderVision() {
      cfg.detect = cfg.detect || {};
      cfg.detect.model = cfg.detect.model || {};
      cfg.comfy = cfg.comfy || {};
      cfg.comfy.profiles = cfg.comfy.profiles || {};
      const profiles = Object.keys(cfg.comfy.profiles).filter((k) => !k.startsWith("_"));
      const pingOut = h("span", { class: "cs-sub" }, "");

      const dlUnet = h("datalist", { id: "cs-comfy-unet" }, ...((comfyLists && comfyLists.unet) || []).map((x) => h("option", { value: x })));
      const dlClip = h("datalist", { id: "cs-comfy-clip" }, ...((comfyLists && comfyLists.clip) || []).map((x) => h("option", { value: x })));
      const dlVae = h("datalist", { id: "cs-comfy-vae" }, ...((comfyLists && comfyLists.vae) || []).map((x) => h("option", { value: x })));
      const dlLora = h("datalist", { id: "cs-comfy-lora" }, ...((comfyLists && comfyLists.lora) || []).map((x) => h("option", { value: x })));
      const dlSampler = h("datalist", { id: "cs-comfy-sampler" }, ...((comfyLists && comfyLists.sampler) || []).map((x) => h("option", { value: x })));
      const dlSched = h("datalist", { id: "cs-comfy-sched" }, ...((comfyLists && comfyLists.scheduler) || []).map((x) => h("option", { value: x })));

      const profileCards = profiles.map((pname) => {
        const p = cfg.comfy.profiles[pname] || {};
        p.models = p.models || {};
        p.presets = p.presets || {};
        p.loras = Array.isArray(p.loras) ? p.loras : [];
        const presetNames = Object.keys(p.presets).filter((k) => !k.startsWith("_"));

        const autoPickBtn = h("button", {
          class: "btn btn-sm",
          type: "button",
          disabled: !comfyGuess,
          onclick: () => {
            const g = comfyGuess && comfyGuess[p.kind || "moss"];
            if (!g) { CS.toast("請先按上方「從 ComfyUI 抓模型清單」", "warn"); return; }
            if (g.unet) p.models.unet = g.unet;
            if (g.clip) p.models.clip = g.clip;
            if (g.vae) p.models.vae = g.vae;
            CS.toast("已依 " + (p.kind || "moss") + " 自動帶入模型");
            render();
          },
        }, "依 kind 自動挑模型");

        const delProfileBtn = h("button", {
          class: "btn btn-sm",
          type: "button",
          disabled: profiles.length <= 1,
          onclick: () => {
            if (profiles.length <= 1) return;
            if (!confirm("確定刪除 Profile「" + pname + "」？")) return;
            delete cfg.comfy.profiles[pname];
            if (cfg.comfy.default_profile === pname) {
              cfg.comfy.default_profile = Object.keys(cfg.comfy.profiles).filter((k) => !k.startsWith("_"))[0] || "";
            }
            CS.toast("已刪除 Profile：" + pname);
            render();
          },
        }, "刪除此 Profile");

        const scanBtn = h("button", { class: "btn btn-sm", type: "button", onclick: async () => {
          if (!(p.workflow || "").trim()) { CS.toast("請先填自訂 Workflow 路徑", "warn"); return; }
          try {
            wfScan[pname] = await FE.api("/api/system/comfy/workflow/scan?path=" + encodeURIComponent(p.workflow.trim()), { headers: feTokenHeaders() });
            CS.toast(wfScan[pname].placeholders ? `找到 ${wfScan[pname].params.length} 個佔位符參數` : "沒有佔位符，沿用 KSampler 追溯模式");
          } catch (err) { wfScan[pname] = null; CS.toast(String(err.message || err), "err"); }
          render();
        } }, "解析 workflow 參數");
        const scanned = wfScan[pname];
        const paramRows = scanned && scanned.placeholders ? [h("div", { class: "cs-prov-row", style: "margin-top:8px" },
          h("div", { style: "font-weight:600;margin-bottom:6px" }, "Workflow 參數（{{名稱:預設}}；提示詞、種子、寬高由系統填入）"),
          h("div", { class: "cs-g2" }, ...scanned.params.filter((q) => !scanned.builtin.includes(q.name)).map((q) => {
            p.params = p.params || {};
            const cur = p.params[q.name];
            const label = q.required ? `${q.name}（必填）` : q.default !== null ? `${q.name}（預設 ${q.default}）` : q.name;
            if (q.type === "boolean") {
              return CS.field(label, h("input", { type: "checkbox", checked: cur === undefined ? String(q.default).toLowerCase() === "true" : !!cur, onchange: (e) => { p.params[q.name] = e.target.checked; } }));
            }
            return CS.field(label, h("input", { type: q.type === "number" ? "number" : "text", step: "any", value: cur === undefined ? (q.default ?? "") : cur,
              oninput: (e) => { const v = e.target.value; if (v === "") delete p.params[q.name]; else p.params[q.name] = q.type === "number" ? Number(v) : v; } }));
          })))] : [];

        const loraBlock = h("div", { class: "cs-prov-row", style: "margin-top:8px" },
          h("div", { class: "cs-row", style: "justify-content:space-between;margin-bottom:6px" },
            h("span", { style: "font-weight:600" }, "常駐 LoRA 串聯（接在 Preset LoRA 後，可疊加多顆）"),
            h("button", {
              class: "btn btn-sm",
              type: "button",
              onclick: () => {
                if (p.loras.length >= 8) { CS.toast("單一 Profile 最多 8 顆 LoRA", "warn"); return; }
                p.loras.push({ name: "", strength: 1.0, on: true });
                render();
              },
            }, "＋ 新增 LoRA"),
          ),
          ...(p.loras.length
            ? p.loras.map((lr, idx) => h("div", { class: "cs-row", style: "margin-bottom:6px;gap:6px;align-items:center" },
                h("input", {
                  type: "checkbox",
                  checked: lr.on !== false,
                  onchange: (e) => { lr.on = !!e.target.checked; },
                }),
                h("input", {
                  type: "text",
                  class: "grow",
                  list: "cs-comfy-lora",
                  placeholder: "LoRA 檔名（含子資料夾）",
                  value: lr.name || "",
                  oninput: (e) => { lr.name = e.target.value; },
                }),
                h("input", {
                  type: "number",
                  step: 0.05,
                  min: -4,
                  max: 4,
                  style: "width:78px",
                  value: lr.strength ?? 1.0,
                  oninput: (e) => { lr.strength = Number(e.target.value || 1.0); },
                }),
                h("button", {
                  class: "btn btn-sm",
                  type: "button",
                  title: "移除此 LoRA",
                  onclick: () => { p.loras.splice(idx, 1); render(); },
                }, "×"),
              ))
            : [h("div", { class: "cs-sub" }, "尚未設定常駐 LoRA；需要同時掛 Turbo 與 Edit 或畫風 LoRA 時可按右上方新增。")]),
        );

        const presetRows = presetNames.map((prName) => {
          const pr = p.presets[prName] || {};
          return h("div", { class: "cs-prov-row", style: "margin-top:8px" },
            h("div", { style: "font-weight:600;margin-bottom:6px" }, "Preset：" + prName + (p.default_preset === prName ? "（預設）" : "")),
            h("div", { class: "cs-g2" },
              CS.field("steps", h("input", { type: "number", value: pr.steps ?? 20, oninput: (e) => { pr.steps = Number(e.target.value || 20); } })),
              CS.field("cfg", h("input", { type: "number", step: 0.1, value: pr.cfg ?? 2.0, oninput: (e) => { pr.cfg = Number(e.target.value || 2.0); } })),
              CS.field("sampler", h("input", { type: "text", list: "cs-comfy-sampler", value: pr.sampler || "", oninput: (e) => { pr.sampler = e.target.value; } })),
              CS.field("scheduler", h("input", { type: "text", list: "cs-comfy-sched", value: pr.scheduler || "", oninput: (e) => { pr.scheduler = e.target.value; } })),
              CS.field("LoRA（選填）", h("input", { type: "text", list: "cs-comfy-lora", value: pr.lora || "", oninput: (e) => { pr.lora = e.target.value; } })),
              CS.field("LoRA 強度", h("input", { type: "number", step: 0.1, value: pr.lora_strength ?? 1.0, oninput: (e) => { pr.lora_strength = Number(e.target.value || 1.0); } })),
            ),
          );
        });

        return h("details", { class: "cs-prov-row", open: pname === cfg.comfy.default_profile },
          h("summary", { style: "cursor:pointer;font-weight:600;display:flex;align-items:center;justify-content:space-between;gap:8px" },
            h("span", {}, "Profile：" + pname + "（kind: " + (p.kind || "moss") + "）"),
            CS.badge(p.models.unet || "未設 unet"),
          ),
          h("div", { class: "cs-prov-body" },
            h("div", { class: "cs-row", style: "margin-bottom:10px" }, autoPickBtn, delProfileBtn),
            h("div", { class: "cs-g2" },
              CS.field("模型家族（kind）", h("select", { onchange: (e) => { p.kind = e.target.value; } },
                h("option", { value: "moss", selected: (p.kind || "moss") === "moss" }, "moss（MOSS-Image）"),
                h("option", { value: "anima", selected: p.kind === "anima" }, "anima（Anima）"),
              )),
              CS.field("預設 Preset", h("select", { onchange: (e) => { p.default_preset = e.target.value; } },
                ...presetNames.map((k) => h("option", { value: k, selected: p.default_preset === k }, k)),
              )),
              CS.field("UNET 模型（unet）", h("input", { type: "text", list: "cs-comfy-unet", value: p.models.unet || "", oninput: (e) => { p.models.unet = e.target.value; } })),
              CS.field("CLIP 模型（clip）", h("input", { type: "text", list: "cs-comfy-clip", value: p.models.clip || "", oninput: (e) => { p.models.clip = e.target.value; } })),
              CS.field("VAE 模型（vae）", h("input", { type: "text", list: "cs-comfy-vae", value: p.models.vae || "", oninput: (e) => { p.models.vae = e.target.value; } })),
              CS.field("自訂 Workflow 路徑（留空用內建）", h("div", { class: "cs-row" }, h("input", { type: "text", class: "grow", value: p.workflow || "", oninput: (e) => { p.workflow = e.target.value; } }), scanBtn)),
            ),
            ...paramRows,
            CS.field("負面提示詞（negative）", h("textarea", { rows: 2, oninput: (e) => { p.negative = e.target.value; } }, p.negative || "")),
            loraBlock,
            ...presetRows,
          ),
        );
      });

      const addProfileBtn = h("button", {
        class: "btn btn-sm",
        type: "button",
        onclick: () => {
          const rawId = prompt("輸入新 Profile 代號（例如 moss-edit、anima-style）：");
          const id = String(rawId || "").trim().replace(/\s+/g, "-");
          if (!id) return;
          if (cfg.comfy.profiles[id]) { CS.toast("已存在同名 Profile：" + id, "warn"); return; }
          const kind = id.toLowerCase().includes("anima") ? "anima" : "moss";
          const g = (comfyGuess && comfyGuess[kind]) || {};
          cfg.comfy.profiles[id] = {
            kind,
            workflow: "",
            models: { unet: g.unet || "", clip: g.clip || "", vae: g.vae || "" },
            negative: "",
            default_preset: "final",
            loras: [],
            presets: kind === "anima"
              ? { final: { steps: 28, cfg: 4.5, sampler: "er_sde", scheduler: "simple" }, draft: { steps: 12, cfg: 3.5, sampler: "euler", scheduler: "simple" } }
              : { final: { steps: 25, cfg: 2.5, sampler: "er_sde", scheduler: "simple" }, draft: { steps: 4, cfg: 1, sampler: "euler", scheduler: "simple" } },
          };
          CS.toast("已新增 Profile：" + id);
          render();
        },
      }, "＋ 新增 Profile");

      return h(
        "div",
        { style: "display:flex;flex-direction:column;gap:14px" },
        dlUnet, dlClip, dlVae, dlLora, dlSampler, dlSched,
        FE.section("ComfyUI 出圖後端（t2c）", { color: "accent", id: "ms-set-vis-comfy", sub: cfg.comfy.url || "" },
          h("div", { class: "cs-g2" },
            CS.field("ComfyUI 網址", h("input", { type: "text", value: cfg.comfy.url || "http://127.0.0.1:8188", oninput: (e) => { cfg.comfy.url = e.target.value; } })),
            CS.field("預設出圖 Profile", h(
              "select",
              { onchange: (e) => { cfg.comfy.default_profile = e.target.value; } },
              ...profiles.map((k) => h("option", { value: k, selected: cfg.comfy.default_profile === k }, k)),
            )),
            CS.field("修圖 Workflow（edit_workflow）", h("input", { type: "text", value: cfg.comfy.edit_workflow || "", placeholder: "例如 modules/t2c/data/moss_edit.api.json", oninput: (e) => { cfg.comfy.edit_workflow = e.target.value; } })),
          ),
          h("div", { class: "cs-row" },
            h("button", {
              class: "btn btn-sm",
              type: "button",
              onclick: async () => {
                const r = await FE.api("/api/system/comfy/ping");
                pingOut.textContent = r.ok ? "✓ 連線正常（" + r.url + "）" : "✗ 無法連線：" + (r.error || r.status);
              },
            }, "測試 ComfyUI 連線"),
            h("button", {
              class: "btn btn-sm btn-primary",
              type: "button",
              onclick: async () => {
                pingOut.textContent = "抓取 ComfyUI 模型清單中…";
                try {
                  const r = await FE.api("/api/system/comfy/models?url=" + encodeURIComponent(cfg.comfy.url || ""), {
                    headers: feTokenHeaders(),
                  });
                  comfyLists = r.lists || {};
                  comfyGuess = r.guess || {};
                  CS.toast("已抓回 ComfyUI 模型：UNET " + (comfyLists.unet || []).length + "、CLIP " + (comfyLists.clip || []).length + "、VAE " + (comfyLists.vae || []).length);
                  render();
                } catch (err) {
                  pingOut.textContent = "✗ 抓取失敗：" + (err.message || err);
                }
              },
            }, "從 ComfyUI 抓模型清單"),
            addProfileBtn,
            pingOut,
          ),
          ...profileCards,
        ),
        FE.section("分鏡切格偵測（comicframe）", { color: "info", id: "ms-set-vis-detect", collapsed: true, sub: cfg.detect.engine || "auto" },
          h("div", { class: "cs-g2" },
            CS.field("分鏡偵測引擎", h(
              "select",
              { onchange: (e) => { cfg.detect.engine = e.target.value; } },
              h("option", { value: "auto", selected: cfg.detect.engine === "auto" }, "auto（有模型用模型，無則退回幾何 CV）"),
              h("option", { value: "model", selected: cfg.detect.engine === "model" }, "model（強制使用 RT-DETRv4 模型）"),
              h("option", { value: "cv", selected: cfg.detect.engine === "cv" }, "cv（僅用幾何 CV，極速）"),
            )),
            CS.field("模型信心門檻（conf）", h("input", { type: "number", step: 0.05, min: 0.1, max: 0.95, value: cfg.detect.model.conf ?? 0.5, oninput: (e) => { cfg.detect.model.conf = Number(e.target.value || 0.5); } })),
          ),
        ),
      );
    }

    /* ── 分頁 6：嵌字與 QA ── */
    function renderLettering() {
      cfg.lettering = cfg.lettering || {};
      cfg.qa = cfg.qa || {};
      return CS.section(
        "嵌字與自動校對（QA）",
        { color: "ok", id: "set-lettering" },
        h("div", { class: "cs-g2" },
          CS.field("對話字型路徑（dialogue_font）", h("input", { type: "text", value: cfg.lettering.dialogue_font || "", placeholder: "空白＝自動找 Noto CJK TC / 思源 / 正黑體", oninput: (e) => { cfg.lettering.dialogue_font = e.target.value; } })),
          CS.field("對話字級（pt）", h("input", { type: "number", step: 0.5, value: cfg.lettering.dialogue_pt ?? 9, oninput: (e) => { cfg.lettering.dialogue_pt = Number(e.target.value || 9); } })),
          CS.field("臉框偵測門檻（qa.face_threshold）", h("input", { type: "number", step: 0.01, value: cfg.qa.face_threshold ?? 0.307, oninput: (e) => { cfg.qa.face_threshold = Number(e.target.value || 0.307); } })),
        ),
      );
    }

    function render() {
      const head = h(
        "div",
        { class: "cs-head" },
        h("div", {}, h("h1", {}, "設定"), h("p", { class: "cs-sub" }, "Comic Studio v1.0 · 單一 config.json 與 Windows 認證管理員")),
        h("button", { class: "btn btn-primary", type: "button", onclick: () => saveAll(false) }, "儲存設定"),
      );

      const tabs = h(
        "div",
        { class: "cs-tabs" },
        ...TABS.map(([id, label]) =>
          h("button", {
            class: "cs-tab" + (activeTab === id ? " active" : ""),
            type: "button",
            onclick: () => switchTab(id),
          }, label),
        ),
      );

      let content;
      if (activeTab === "general") content = renderGeneral();
      else if (activeTab === "ai") content = renderAI();
      else if (activeTab === "runtime") content = renderRuntime();
      else if (activeTab === "translate") content = renderTranslate();
      else if (activeTab === "vision") content = renderVision();
      else content = renderLettering();

      ctx.view(h("div", { class: "cs-page" }, head, tabs, content));
    }

    render();
  };
})();
