// 獨立「匯入動畫」頁（#/import-video）：區間切鏡 → Contact Sheet 鏡頭抽選 → 橫格對焦匯出專案
(function () {
  "use strict";

  const { h } = FE;

  function fmtSec(sec) {
    const s = Math.max(0, Math.round(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return String(m).padStart(2, "0") + ":" + String(r).padStart(2, "0");
  }

  function skipReasonLabel(reason) {
    if (reason === "dark") return "過暗";
    if (reason === "bright") return "過白";
    if (reason === "duplicate") return "重複幀";
    if (reason === "short") return "過短";
    return "";
  }

  PAGES["import-video"] = async (ctx) => {
    CS.setProject("", "");
    ctx.crumbs([{ label: "匯入動畫" }]);

    const [capRes, projRes, sessRes] = await Promise.all([
      FE.api("/api/video/capabilities").catch(() => ({ capabilities: {} })),
      FE.api("/api/projects").catch(() => ({ projects: [] })),
      FE.api("/api/video/sessions").catch(() => ({ sessions: [] })),
    ]);
    if (ctx.active && !ctx.active()) return;

    const caps = capRes.capabilities || {};
    const existing = projRes.projects || [];
    let sessions = sessRes.sessions || [];
    let currentSid = "";
    let currentManifest = null;
    let selectedSet = new Set();

    // ── 能力徽章 ──
    const capRow = h(
      "div",
      { class: "cs-badges", style: "margin-top:6px" },
      CS.badge(caps.ffmpeg ? "ffmpeg 就緒" : "缺少 ffmpeg", caps.ffmpeg ? "ok" : "err"),
      CS.badge(caps.cv2 ? "OpenCV 清晰度／對焦" : "純 ffmpeg 模式", caps.cv2 ? "ok" : ""),
      CS.badge(caps.scenedetect ? "PySceneDetect 就緒" : "切鏡：ffmpeg 內建", caps.scenedetect ? "ok" : ""),
      CS.badge(caps.yt_dlp ? "yt-dlp 已安裝" : "線上網址：需 yt-dlp", caps.yt_dlp ? "ok" : ""),
      CS.badge(caps.faster_whisper ? "faster-whisper 已安裝" : "語音辨識：需 faster-whisper", caps.faster_whisper ? "ok" : ""),
    );

    const head = h(
      "div",
      { class: "cs-head" },
      h(
        "div",
        {},
        h("h1", {}, "匯入動畫（轉漫畫）"),
        h("p", { class: "cs-sub" }, "將動畫影片依時間區間切鏡並對齊字幕，透過鏡頭抽選器過濾廢片，再以 16:9 橫格與主體對焦匯出至漫畫專案。"),
        capRow,
      ),
    );

    // ── 步驟 1：選擇動畫來源與切鏡區間 ──
    let sourceMode = "local"; // "local" | "url"

    const videoPathIn = h("input", {
      type: "text",
      placeholder: "本機影片完整路徑（支援 .mp4 / .mkv / .mov / .webm）",
      style: "flex:1",
    });
    const subPathIn = h("input", {
      type: "text",
      placeholder: "外掛字幕路徑（選填，支援 .srt / .ass / .ssa / .vtt）",
      style: "flex:1",
    });
    const subTrackSel = h(
      "select",
      {},
      h("option", { value: "" }, "不使用內封字幕軌（或改用外掛字幕）"),
    );
    const probeInfoEl = h("div", { class: "cs-sub", "data-i18n-skip": "" }, "");

    const uploadVideoIn = h("input", { type: "file", accept: ".mp4,.mkv,.mov,.webm,.avi" });
    const uploadSubIn = h("input", { type: "file", accept: ".srt,.ass,.ssa,.vtt" });

    // 線上網址（yt-dlp）控制項
    const urlIn = h("input", {
      type: "text",
      placeholder: "貼上 YouTube 或其他影音網址（https://...）",
      style: "flex:1",
    });
    const urlSubSel = h(
      "select",
      {},
      h("option", { value: "" }, "不下載線上字幕（或先按「解析網址」）"),
    );
    const urlHeightSel = h(
      "select",
      {},
      h("option", { value: "1080", selected: true }, "最高 1080p（推薦）"),
      h("option", { value: "720" }, "最高 720p（較快）"),
      h("option", { value: "480" }, "最高 480p（最省空間）"),
    );
    const urlProbeInfoEl = h("div", { class: "cs-sub", "data-i18n-skip": "" }, "");
    const urlChaptersWrap = h("div", { class: "cs-row", style: "flex-wrap:wrap;gap:6px;margin-top:4px" });

    async function probeOnlineUrl() {
      const u = urlIn.value.trim();
      if (!u) { CS.toast("請先貼上影片網址", "warn"); return; }
      urlProbeBtn.disabled = true;
      try {
        const res = await FE.api("/api/video/url-probe", { method: "POST", body: { url: u } });
        const v = res.video || {};
        if (!ingestTitleIn.value.trim() && v.title) ingestTitleIn.value = v.title;
        urlProbeInfoEl.textContent =
          (v.title || "") +
          (v.duration_sec ? " · " + fmtSec(v.duration_sec) : "") +
          (v.uploader ? " · " + v.uploader : "");

        const subs = v.subtitles || [];
        const autos = v.automatic_captions || [];
        const opts = [h("option", { value: "" }, (subs.length || autos.length) ? "不下載字幕" : "此影片無可用線上字幕")];
        for (const s of subs) {
          opts.push(h("option", { value: "sub:" + s.lang, "data-i18n-skip": "" }, "[官方] " + s.label));
        }
        for (const s of autos) {
          opts.push(h("option", { value: "auto:" + s.lang, "data-i18n-skip": "" }, "[自動] " + s.label));
        }
        urlSubSel.replaceChildren(...opts);
        if (subs.length) urlSubSel.value = "sub:" + subs[0].lang;
        else if (autos.length) urlSubSel.value = "auto:" + autos[0].lang;

        urlChaptersWrap.replaceChildren();
        const chs = v.chapters || [];
        if (chs.length) {
          urlChaptersWrap.appendChild(h("span", { class: "cs-sub" }, "章節快選："));
          for (const ch of chs.slice(0, 20)) {
            urlChaptersWrap.appendChild(
              h("button", {
                class: "btn btn-sm btn-ghost",
                type: "button",
                "data-i18n-skip": "",
                onclick: () => {
                  startIn.value = fmtSec(ch.start_sec);
                  endIn.value = fmtSec(ch.end_sec);
                  if (ch.title) ingestTitleIn.value = ch.title;
                },
              }, (ch.title || "Chapter") + " (" + fmtSec(ch.start_sec) + "–" + fmtSec(ch.end_sec) + ")"),
            );
          }
        }
        CS.toast("網址解析完成");
      } catch (err) {
        CS.toast("網址解析失敗：" + (err.message || err), "error");
      } finally {
        urlProbeBtn.disabled = false;
      }
    }

    const urlProbeBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: probeOnlineUrl,
    }, "解析網址");

    // ASR 語音辨識與底部硬字幕 OCR 控制項（無字幕時選配）
    const asrChk = h("input", { type: "checkbox" });
    const hardsubOcrChk = h("input", { type: "checkbox" });
    const asrModelSel = h(
      "select",
      {},
      h("option", { value: "small", selected: true }, "small（速度與準度平衡）"),
      h("option", { value: "tiny" }, "tiny（最快）"),
      h("option", { value: "base" }, "base（輕量）"),
      h("option", { value: "medium" }, "medium（較準）"),
      h("option", { value: "large-v3" }, "large-v3（最高精度）"),
    );
    const asrLangSel = h(
      "select",
      {},
      h("option", { value: "" }, "自動偵測語言"),
      h("option", { value: "ja" }, "日文（ja）"),
      h("option", { value: "zh" }, "中文（zh）"),
      h("option", { value: "en" }, "英文（en）"),
    );

    const startIn = h("input", { type: "text", placeholder: "選填，例如 01:30 或 90" });
    const endIn = h("input", { type: "text", placeholder: "選填，例如 05:00 或 300" });
    const ingestTitleIn = h("input", { type: "text", placeholder: "留空自動以檔名命名" });

    const backendSel = h(
      "select",
      {},
      h("option", { value: "auto" }, "自動（優先 PySceneDetect，否則 ffmpeg）"),
      h("option", { value: "ffmpeg" }, "ffmpeg 場景切換偵測"),
      h("option", { value: "scenedetect" }, "PySceneDetect（需先安裝）"),
    );
    const faceSel = h(
      "select",
      {},
      h("option", { value: "auto" }, caps.face_yolo ? "自動（YOLO 動漫臉框）" : "自動（YOLO 未就緒，用 OpenCV）"),
      h("option", { value: "yolo" }, "YOLO 動漫臉框（較準，需 onnxruntime＋模型）"),
      h("option", { value: "cascade" }, "OpenCV cascade（輕量，動漫臉較不準）"),
      h("option", { value: "off" }, "不偵測臉（只用邊緣／中心對焦）"),
    );
    faceSel.title = caps.face_yolo
      ? "YOLO 已就緒"
      : "YOLO 不能用：" + (caps.face_yolo_hint || "未知原因") + "；目前 cascade：" + (caps.face_cascade || "無");
    const ffmpegThIn = h("input", { type: "number", value: "0.30", min: "0.05", max: "0.95", step: "0.05" });
    const sceneThIn = h("input", { type: "number", value: "27", min: "5", max: "60", step: "1" });
    const maxSceneIn = h("input", { type: "number", value: "0", min: "0", max: "120", step: "1" });
    // 影片類型預設：只是填好下面三個欄位，仍可手動微調
    const KIND_PRESETS = {
      anime: { ffmpeg: 0.30, threshold: 27, maxScene: 0 },
      live: { ffmpeg: 0.15, threshold: 15, maxScene: 8 },
      cg3d: { ffmpeg: 0.18, threshold: 18, maxScene: 10 },
    };
    const kindSel = h(
      "select",
      { onchange: () => {
        const pr = KIND_PRESETS[kindSel.value];
        if (!pr) return;
        ffmpegThIn.value = String(pr.ffmpeg);
        sceneThIn.value = String(pr.threshold);
        maxSceneIn.value = String(pr.maxScene);
      } },
      h("option", { value: "anime" }, "2D 動畫（硬切多，預設）"),
      h("option", { value: "live" }, "真人影片（連續運鏡，門檻較低＋長鏡頭強制切分）"),
      h("option", { value: "cg3d" }, "3D 動畫／CG（同上，略寬鬆）"),
    );
    const minSceneIn = h("input", { type: "number", value: "0.6", min: "0.1", max: "10", step: "0.1" });
    const maxWidthIn = h("input", { type: "number", value: "1280", min: "0", max: "3840", step: "160" });
    const skipStylesIn = h("input", { type: "text", value: "OP,ED", placeholder: "例如：OP,ED,Sign" });
    const hardsubChk = h("input", { type: "checkbox" });
    const cropTopIn = h("input", { type: "number", value: "0", min: "0", max: "35", step: "1" });
    const cropBottomIn = h("input", { type: "number", value: "0", min: "0", max: "35", step: "1" });
    const cropLeftIn = h("input", { type: "number", value: "0", min: "0", max: "35", step: "1" });
    const cropRightIn = h("input", { type: "number", value: "0", min: "0", max: "35", step: "1" });
    const cropPresetBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: () => {
        cropTopIn.value = "10";
        cropBottomIn.value = "14";
        cropLeftIn.value = "4";
        cropRightIn.value = "0";
        CS.toast("已套用動畫台標＋硬字幕安全裁切預設");
      },
    }, "套用動畫台標＋硬字幕預設（上 10% / 下 14% / 左 4% / 右 0%）");
    const cropResetBtn = h("button", {
      class: "btn btn-sm btn-ghost",
      type: "button",
      onclick: () => {
        cropTopIn.value = "0";
        cropBottomIn.value = "0";
        cropLeftIn.value = "0";
        cropRightIn.value = "0";
      },
    }, "歸零");

    function isHttpUrl(val) {
      return /^https?:\/\//i.test(String(val || "").trim());
    }

    async function probeLocalVideo() {
      const vp = videoPathIn.value.trim();
      if (!vp) { CS.toast("請先選擇本機影片檔", "warn"); return; }
      if (isHttpUrl(vp)) {
        urlIn.value = vp;
        videoPathIn.value = "";
        setSourceMode("url");
        CS.toast("偵測到線上網址，已自動切換至「線上網址」分頁並開始解析");
        await probeOnlineUrl();
        return;
      }
      try {
        const res = await FE.api("/api/video/probe", { method: "POST", body: { video_path: vp } });
        const v = res.video || {};
        const tracks = (v.subtitle_tracks || []).filter((t) => t.text_capable !== false);
        subTrackSel.replaceChildren(
          h("option", { value: "" }, tracks.length ? "不使用內封字幕軌" : "未偵測到可抽取的內封文字字幕軌"),
          ...tracks.map((t) => {
            const label = "#" + t.stream_index + " " + (t.language || "und") + (t.title ? " · " + t.title : "") + " (" + t.codec + ")";
            return h("option", { value: String(t.stream_index), "data-i18n-skip": "" }, label);
          }),
        );
        probeInfoEl.textContent =
          (v.width && v.height ? v.width + "×" + v.height + " · " : "") +
          fmtSec(v.duration_sec) +
          " · " + tracks.length + " sub tracks";
        if (!ingestTitleIn.value.trim() && v.name) {
          ingestTitleIn.value = v.name.replace(/\.[^.]+$/, "");
        }
        CS.toast("影片探測完成");
      } catch (err) {
        CS.toast("探測失敗：" + (err.message || err), "error");
      }
    }

    const pickVideoBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: async () => {
        const p = await CS.pickPath("file", "選擇動畫影片檔", [
          ["影片檔", "*.mp4;*.mkv;*.mov;*.webm;*.avi"],
          ["所有檔案", "*.*"],
        ]);
        if (p) {
          videoPathIn.value = p;
          if (!ingestTitleIn.value.trim()) ingestTitleIn.value = p.split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
          probeLocalVideo();
        }
      },
    }, "選影片檔…");

    const probeBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: probeLocalVideo,
    }, "探測資訊與字幕軌");

    const pickSubBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: async () => {
        const p = await CS.pickPath("file", "選擇外掛字幕檔", [
          ["字幕檔", "*.srt;*.ass;*.ssa;*.vtt"],
          ["所有檔案", "*.*"],
        ]);
        if (p) subPathIn.value = p;
      },
    }, "選字幕檔…");

    async function waitJob(job) {
      CS.trackJob(job);
      for (;;) {
        const j = await FE.api("/api/jobs/" + encodeURIComponent(job.id));
        if (j.status === "done") return j.result || {};
        if (j.status === "stopped") throw new Error("已停止切鏡任務");
        if (j.status === "error") throw new Error(j.error || "切鏡失敗");
        await new Promise((resolve) => setTimeout(resolve, 700));
      }
    }

    let ingesting = false;
    const startIngestBtn = h("button", {
      class: "btn btn-primary",
      type: "button",
      onclick: async () => {
        if (ingesting) return;
        const localPath = videoPathIn.value.trim();
        const upVideo = uploadVideoIn.files && uploadVideoIn.files[0];
        const onlineUrl = urlIn.value.trim();
        if (sourceMode === "url") {
          if (!onlineUrl) {
            CS.toast("請先貼上影片網址", "warn");
            return;
          }
        } else if (!localPath && !upVideo) {
          CS.toast("請先選擇本機影片路徑或上傳影片檔", "warn");
          return;
        }
        ingesting = true;
        startIngestBtn.disabled = true;
        try {
          let res;
          if (sourceMode === "url") {
            const rawSub = urlSubSel.value || "";
            let subLang = "";
            let subAuto = false;
            if (rawSub.startsWith("sub:")) {
              subLang = rawSub.slice(4);
              subAuto = false;
            } else if (rawSub.startsWith("auto:")) {
              subLang = rawSub.slice(5);
              subAuto = true;
            }
            res = await FE.api("/api/video/ingest-url", {
              method: "POST",
              body: {
                url: onlineUrl,
                title: ingestTitleIn.value.trim(),
                start: startIn.value.trim() || null,
                end: endIn.value.trim() || null,
                sub_path: urlLocalSubIn.value.trim(),
                sub_lang: urlLocalSubIn.value.trim() ? "" : subLang,
                sub_auto: urlLocalSubIn.value.trim() ? false : subAuto,
                max_height: Number(urlHeightSel.value) || 1080,
                backend: backendSel.value,
                ffmpeg_threshold: Number(ffmpegThIn.value) || 0.3,
                threshold: Number(sceneThIn.value) || 27,
                max_scene_sec: Number(maxSceneIn.value) || 0,
                min_scene_sec: Number(minSceneIn.value) || 0.6,
                max_width: Number(maxWidthIn.value) || 0,
                skip_styles: skipStylesIn.value.trim(),
                crop_hardsub: hardsubChk.checked,
                crop_top_pct: Number(cropTopIn.value) || 0,
                crop_bottom_pct: Number(cropBottomIn.value) || 0,
                crop_left_pct: Number(cropLeftIn.value) || 0,
                crop_right_pct: Number(cropRightIn.value) || 0,
                use_asr: asrChk.checked,
                asr_model: asrModelSel.value,
                asr_language: asrLangSel.value,
                use_hardsub_ocr: hardsubOcrChk.checked,
                face_detector: faceSel.value,
              },
            });
          } else if (localPath) {
            res = await FE.api("/api/video/ingest", {
              method: "POST",
              body: {
                video_path: localPath,
                sub_path: subPathIn.value.trim(),
                sub_stream_index: subTrackSel.value === "" ? null : Number(subTrackSel.value),
                title: ingestTitleIn.value.trim(),
                start: startIn.value.trim() || null,
                end: endIn.value.trim() || null,
                backend: backendSel.value,
                ffmpeg_threshold: Number(ffmpegThIn.value) || 0.3,
                threshold: Number(sceneThIn.value) || 27,
                max_scene_sec: Number(maxSceneIn.value) || 0,
                min_scene_sec: Number(minSceneIn.value) || 0.6,
                max_width: Number(maxWidthIn.value) || 0,
                skip_styles: skipStylesIn.value.trim(),
                crop_hardsub: hardsubChk.checked,
                crop_top_pct: Number(cropTopIn.value) || 0,
                crop_bottom_pct: Number(cropBottomIn.value) || 0,
                crop_left_pct: Number(cropLeftIn.value) || 0,
                crop_right_pct: Number(cropRightIn.value) || 0,
                use_asr: asrChk.checked,
                asr_model: asrModelSel.value,
                asr_language: asrLangSel.value,
                use_hardsub_ocr: hardsubOcrChk.checked,
                face_detector: faceSel.value,
              },
            });
          } else {
            const fd = new FormData();
            fd.append("video", upVideo);
            if (uploadSubIn.files && uploadSubIn.files[0]) fd.append("subtitle", uploadSubIn.files[0]);
            fd.append("title", ingestTitleIn.value.trim());
            fd.append("start", startIn.value.trim());
            fd.append("end", endIn.value.trim());
            fd.append("backend", backendSel.value);
            fd.append("ffmpeg_threshold", String(Number(ffmpegThIn.value) || 0.3));
            fd.append("threshold", String(Number(sceneThIn.value) || 27));
            fd.append("max_scene_sec", String(Number(maxSceneIn.value) || 0));
            fd.append("min_scene_sec", String(Number(minSceneIn.value) || 0.6));
            fd.append("max_width", String(Number(maxWidthIn.value) || 0));
            fd.append("skip_styles", skipStylesIn.value.trim());
            fd.append("crop_hardsub", hardsubChk.checked ? "true" : "false");
            fd.append("crop_top_pct", String(Number(cropTopIn.value) || 0));
            fd.append("crop_bottom_pct", String(Number(cropBottomIn.value) || 0));
            fd.append("crop_left_pct", String(Number(cropLeftIn.value) || 0));
            fd.append("crop_right_pct", String(Number(cropRightIn.value) || 0));
            fd.append("use_asr", asrChk.checked ? "true" : "false");
            fd.append("asr_model", asrModelSel.value);
            fd.append("asr_language", asrLangSel.value);
            fd.append("use_hardsub_ocr", hardsubOcrChk.checked ? "true" : "false");
            fd.append("face_detector", faceSel.value);
            res = await FE.api("/api/video/ingest-upload", { method: "POST", body: fd });
          }
          CS.toast("已送出動畫切鏡任務，進度會顯示在右側任務面板");
          const result = await waitJob(res.job);
          CS.toast("切鏡完成，已載入鏡頭抽選器");
          if (result.scene_warning) CS.toast("⚠ " + result.scene_warning, "error");
          await refreshSessions(result.session_id || res.session_id);
        } catch (err) {
          CS.toast("動畫切鏡失敗：" + (err.message || err), "error");
        } finally {
          ingesting = false;
          startIngestBtn.disabled = false;
        }
      },
    }, "開始切鏡與字幕對齊");

    const localSourcePane = h(
      "div",
      {},
      CS.field("本機動畫影片（推薦：直接讀取不需上傳）", h("div", { class: "cs-row" }, videoPathIn, pickVideoBtn, probeBtn)),
      probeInfoEl,
      h("div", { class: "cs-grid" },
        CS.field("外掛字幕檔（選填）", h("div", { class: "cs-row" }, subPathIn, pickSubBtn)),
        CS.field("或選用影片內封字幕軌（.mkv / .mp4）", subTrackSel),
      ),
      h("details", { style: "margin:4px 0" },
        h("summary", { class: "cs-sub", style: "cursor:pointer" }, "改由瀏覽器上傳影片與字幕檔（適合較小片段）"),
        h("div", { class: "cs-grid", style: "margin-top:8px" },
          CS.field("上傳影片檔", uploadVideoIn),
          CS.field("上傳字幕檔（選填）", uploadSubIn),
        ),
      ),
      h("details", { style: "margin:4px 0" },
        h("summary", { class: "cs-sub", style: "cursor:pointer;display:inline-flex;align-items:center;gap:4px" }, "[?] 如何使用 Chrome 油猴腳本下載 X 影片？"),
        h("ol", { class: "cs-sub", style: "margin:4px 0 0;padding:8px 10px 8px 26px;border:1px solid var(--line,#d5cfc3);border-radius:6px;line-height:1.6" },
          h("li", {}, "在 Chrome 安裝 Tampermonkey 擴充功能，並匯入專案中的 ", h("code", { "data-i18n-skip": "" }, "tools/x_video_dl.user.js"), "。"),
          h("li", {}, "打開含有影片的 X（Twitter）推文頁面並播放或重新整理一次。"),
          h("li", {}, "點擊右下角出現的「X 影片」按鈕，按「下載 MP4」（若只有 HLS 串流可改按「複製 yt-dlp」下載）。"),
          h("li", {}, "回到本頁上方「選擇影片…」選取剛下載的 .mp4 即可開始切鏡。"),
        ),
      ),
    );

    const urlCookiesSel = h(
      "select",
      {},
      h("option", { value: "", selected: true }, "不使用瀏覽器 Cookie"),
      h("option", { value: "chrome" }, "Chrome Cookie（遇 429 可試）"),
      h("option", { value: "edge" }, "Edge Cookie（遇 429 可試）"),
      h("option", { value: "firefox" }, "Firefox Cookie（遇 429 可試）"),
    );
    const urlSubResultEl = h("div", { class: "cs-row", style: "flex-wrap:wrap;gap:8px;align-items:center" });
    const urlSubOnlyBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: async () => {
        const u = urlIn.value.trim();
        if (!u) { CS.toast("請先貼上影片網址", "warn"); return; }
        const selVal = urlSubSel.value || "";
        if (!selVal) { CS.toast("請先按「解析網址」並選擇字幕語系", "warn"); return; }
        const subAuto = selVal.startsWith("auto:");
        const subLang = selVal.replace(/^(sub|auto):/, "");
        urlSubOnlyBtn.disabled = true;
        urlSubResultEl.replaceChildren();
        try {
          const res = await FE.api("/api/video/url-subtitles", {
            method: "POST",
            body: {
              url: u,
              sub_lang: subLang,
              sub_auto: subAuto,
              title: ingestTitleIn.value.trim() || "subtitle",
              cookies_from_browser: urlCookiesSel.value || "",
            },
          });
          const p = res.sub_path || "";
          CS.toast("字幕已下載：" + (res.name || p));
          urlSubResultEl.appendChild(h("span", { class: "cs-sub cs-mono", "data-i18n-skip": "" }, "已存至：" + p));
          urlSubResultEl.appendChild(h("button", {
            class: "btn btn-sm btn-primary",
            type: "button",
            onclick: () => {
              subPathIn.value = p;
              setSourceMode("local");
              CS.toast("已填入本機「外掛字幕檔」");
            },
          }, "套用到本機外掛字幕"));
        } catch (err) {
          CS.toast("純抓字幕失敗：" + (err.message || err), "error");
        } finally {
          urlSubOnlyBtn.disabled = false;
        }
      },
    }, "純抓字幕");

    const urlLocalSubIn = h("input", { type: "text", placeholder: "選填：選取 Chrome 油猴腳本或本機抓好的 .srt / .vtt / .ass" });
    const urlPickSubBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: async () => {
        const p = await CS.pickPath("file", "選擇外掛字幕檔", [
          ["字幕檔", "*.srt;*.ass;*.ssa;*.vtt"],
          ["所有檔案", "*.*"],
        ]);
        if (p) {
          urlLocalSubIn.value = p;
          subPathIn.value = p;
          CS.toast("已選取本機外掛字幕，切鏡時會略過線上抓字幕");
        }
      },
    }, "選字幕檔…");
    const urlClearSubBtn = h("button", {
      class: "btn btn-sm btn-ghost",
      type: "button",
      onclick: () => { urlLocalSubIn.value = ""; },
    }, "清除");
    const urlSubHelpToggle = h("details", { style: "margin:2px 0 4px" },
      h("summary", { class: "cs-sub", style: "cursor:pointer;display:inline-flex;align-items:center;gap:4px" }, "[?] 如何使用 Chrome 油猴腳本抓字幕？"),
      h("ol", { class: "cs-sub", style: "margin:4px 0 0;padding:8px 10px 8px 26px;border:1px solid var(--line,#d5cfc3);border-radius:6px;line-height:1.6" },
        h("li", {}, "在 Chrome 安裝 Tampermonkey 擴充功能，並匯入專案中的 ", h("code", { "data-i18n-skip": "" }, "tools/youtube_sub_dl.user.js"), "。"),
        h("li", {}, "打開 YouTube 影片播放頁並開啟 CC 字幕（若頁面沒抓到可重整一次並播放數秒）。"),
        h("li", {}, "點擊右下角的字幕下載按鈕匯出 UTF-8 .srt 檔案。"),
        h("li", {}, "回到本頁上方按「選字幕檔…」選取該 .srt；系統會自動略過 yt-dlp 線上抓字幕（避開 429 限流）並清理重疊時間軸。"),
      ),
    );
    const urlSourcePane = h(
      "div",
      { style: "display:none" },
      !caps.yt_dlp
        ? h("div", { class: "cs-row", style: "gap:8px;align-items:center" },
            h("p", { class: "cs-sub", style: "color:var(--warn, #b45309);margin:0" }, "目前環境尚未安裝 yt-dlp，請前往設定頁一鍵安裝動畫轉漫畫套件組，或手動執行 pip install -r requirements-video.txt。"),
            h("a", { class: "btn btn-sm", href: "#/settings" }, "前往設定安裝 →"),
          )
        : null,
      CS.field("線上影片網址（YouTube 等 yt-dlp 支援平台）", h("div", { class: "cs-row" }, urlIn, urlProbeBtn)),
      urlProbeInfoEl,
      urlChaptersWrap,
      h("div", { class: "cs-grid" },
        CS.field("線上字幕語系（優先官方字幕）", h("div", { class: "cs-row" }, urlSubSel, urlSubOnlyBtn)),
        CS.field("下載畫質上限", urlHeightSel),
      ),
      CS.field("純抓字幕 Cookie（遇 429 限流時選配）", urlCookiesSel),
      CS.field("直接選用本機外掛字幕（選填，優先於上方線上字幕）", h("div", { class: "cs-row" }, urlLocalSubIn, urlPickSubBtn, urlClearSubBtn)),
      urlSubHelpToggle,
      urlSubResultEl,
    );

    const tabLocalBtn = h("button", {
      class: "btn btn-sm btn-primary",
      type: "button",
      onclick: () => setSourceMode("local"),
    }, "本機影片");
    const tabUrlBtn = h("button", {
      class: "btn btn-sm",
      type: "button",
      onclick: () => setSourceMode("url"),
    }, "線上網址（YouTube 等）");

    function setSourceMode(mode) {
      sourceMode = mode;
      localSourcePane.style.display = mode === "local" ? "" : "none";
      urlSourcePane.style.display = mode === "url" ? "" : "none";
      tabLocalBtn.className = "btn btn-sm" + (mode === "local" ? " btn-primary" : "");
      tabUrlBtn.className = "btn btn-sm" + (mode === "url" ? " btn-primary" : "");
    }

    const asrBox = h(
      "div",
      { style: "margin-top:6px;padding:8px 10px;border:1px solid var(--line, #d5cfc3);border-radius:8px" },
      h("label", { class: "cs-row" }, asrChk, h("strong", {}, "無字幕時啟用語音辨識（faster-whisper）")),
      !caps.faster_whisper
        ? h("div", { class: "cs-sub", style: "margin-top:4px" }, "尚未安裝 faster-whisper，需要時請執行 pip install faster-whisper。")
        : null,
      h("div", { class: "cs-grid", style: "margin-top:6px" },
        CS.field("語音辨識模型", asrModelSel),
        CS.field("語音語言", asrLangSel),
      ),
      h("label", { class: "cs-row", style: "margin-top:6px" }, hardsubOcrChk, h("span", {}, "無字幕時掃描底部硬字幕（Vision OCR，並自動裁除底部字幕條）")),
    );

    const step1Card = CS.section(
      "步驟 1：選擇動畫來源與切鏡區間",
      { color: "accent", id: "imp-video-source" },
      h("div", { class: "cs-row", style: "margin-bottom:8px" }, tabLocalBtn, tabUrlBtn),
      localSourcePane,
      urlSourcePane,
      asrBox,
      h("div", { class: "cs-grid-3", style: "margin-top:8px" },
        CS.field("片段起始時間（選填）", startIn),
        CS.field("片段結束時間（選填）", endIn),
        CS.field("工作階段／章節名稱", ingestTitleIn),
      ),
      h("div", { class: "cs-grid-3" },
        CS.field("影片類型（套用切鏡預設）", kindSel),
        CS.field("PySceneDetect 閾值（越小越敏感）", sceneThIn),
        CS.field("最長鏡頭秒數（0＝不限；超過就強制切分）", maxSceneIn),
      ),
      h("div", { class: "cs-grid-3" },
        CS.field("切鏡偵測後端", backendSel),
        CS.field("ffmpeg 場景閾值（越小越敏感）", ffmpegThIn),
        CS.field("最短鏡頭秒數", minSceneIn),
      ),
      h("div", { class: "cs-grid-3" },
        CS.field("關鍵幀最大寬度（0＝原尺寸）", maxWidthIn),
        CS.field("略過 ASS 樣式（逗號分隔）", skipStylesIn),
        CS.field("底部硬字幕避讓", h("label", { class: "cs-row", style: "padding-top:6px" }, hardsubChk, h("span", {}, "自動上移對焦並裁切底部字幕"))),
      ),
      h("div", { class: "cs-grid-3" },
        CS.field("臉部偵測器（對焦與氣泡避臉）", faceSel),
      ),
      h("div", { style: "margin-top:8px;padding:8px 10px;border:1px solid var(--line, #d5cfc3);border-radius:8px" }, 
        h("div", { class: "cs-row", style: "flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:6px" },
          h("strong", {}, "四邊安全裁切（避開左上台標與底部硬字幕）"),
          cropPresetBtn,
          cropResetBtn,
        ),
        h("div", { style: "display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px" },
          CS.field("上裁切（%）", cropTopIn),
          CS.field("下裁切（%）", cropBottomIn),
          CS.field("左裁切（%）", cropLeftIn),
          CS.field("右裁切（%）", cropRightIn),
        ),
      ),
      h("div", { class: "cs-row", style: "margin-top:8px" }, startIngestBtn),
    );

    // ── 步驟 2：鏡頭抽選器（Contact Sheet） ──
    const sessionSel = h("select", {
      style: "flex:1",
      onchange: () => loadSession(sessionSel.value),
    });
    const selStatsEl = h("span", { class: "cs-sub", "data-i18n-skip": "" }, "尚未載入工作階段");
    const budgetIn = h("input", { type: "number", value: "16", min: "1", max: "400", style: "width:90px" });
    const gridWrap = h("div", {
      style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px;margin-top:10px",
    });

    function updateSelStats() {
      const scenes = (currentManifest && currentManifest.scenes) || [];
      if (!scenes.length) {
        selStatsEl.textContent = "0 / 0";
        return;
      }
      const perPage = Math.max(1, Math.min(6, Number(panelsPerPageSel.value) || 4));
      const estPages = Math.ceil(selectedSet.size / perPage);
      selStatsEl.textContent = selectedSet.size + " / " + scenes.length + " (~" + estPages + "p)";
    }

    function renderGrid() {
      gridWrap.replaceChildren();
      const scenes = (currentManifest && currentManifest.scenes) || [];
      if (!scenes.length) {
        gridWrap.appendChild(h("div", { class: "cs-sub" }, "切鏡完成後會在此顯示每個鏡頭的縮圖與對齊台詞，可自由勾選刪減廢片。"));
        updateSelStats();
        return;
      }

      for (const sc of scenes) {
        const idx = Number(sc.index);
        const isSel = selectedSet.has(idx);
        const frameFile = String(sc.frame || "").split("/").pop();
        const imgUrl = frameFile
          ? "/api/video/sessions/" + encodeURIComponent(currentSid) + "/frame/" + encodeURIComponent(frameFile) + "?w=360"
          : "";

        const badges = [];
        if (sc.focus_source === "face") badges.push(CS.badge("人臉對焦", "ok"));
        if (sc.wide_required) badges.push(CS.badge("雙人寬格", "warn"));
        const reasonTxt = skipReasonLabel(sc.skip_reason);
        if (reasonTxt) badges.push(CS.badge(reasonTxt, "err"));

        const subText = (sc.text || "").trim();
        const card = h(
          "div",
          {
            style:
              "border:2px solid " + (isSel ? "var(--accent, #8a3b2e)" : "var(--line, #d5cfc3)") +
              ";border-radius:8px;overflow:hidden;cursor:pointer;background:var(--bg-card, #fff)" +
              ";opacity:" + (isSel ? "1" : "0.52") + ";transition:opacity .15s,border-color .15s",
            onclick: () => {
              if (selectedSet.has(idx)) selectedSet.delete(idx);
              else selectedSet.add(idx);
              renderGrid();
            },
          },
          imgUrl
            ? h("img", {
                src: imgUrl,
                loading: "lazy",
                alt: "#" + idx,
                style: "width:100%;aspect-ratio:16/9;object-fit:cover;display:block;background:#111",
              })
            : h("div", { style: "width:100%;aspect-ratio:16/9;background:#222" }),
          h(
            "div",
            { style: "padding:6px 8px;display:flex;flex-direction:column;gap:4px" },
            h(
              "div",
              { class: "cs-row", style: "justify-content:space-between;font-size:0.82rem" },
              h("strong", { "data-i18n-skip": "" }, (isSel ? "☑ " : "☐ ") + "#" + idx),
              h("span", { class: "cs-sub cs-mono", "data-i18n-skip": "" }, fmtSec(sc.start_sec) + "–" + fmtSec(sc.end_sec)),
            ),
            badges.length ? h("div", { class: "cs-badges" }, ...badges) : null,
            subText
              ? h("div", {
                  class: "cs-sub",
                  "data-i18n-skip": "",
                  style: "font-size:0.8rem;line-height:1.35;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden",
                  title: subText,
                }, subText)
              : h("div", { class: "cs-sub", style: "font-size:0.78rem;opacity:0.65" }, "（無台詞）"),
          ),
        );
        gridWrap.appendChild(card);
      }
      updateSelStats();
    }

    async function loadSession(sid) {
      currentSid = sid || "";
      currentManifest = null;
      selectedSet = new Set();
      if (!currentSid) {
        renderGrid();
        return;
      }
      try {
        const res = await FE.api("/api/video/sessions/" + encodeURIComponent(currentSid));
        currentManifest = res.manifest || null;
        const scenes = (currentManifest && currentManifest.scenes) || [];
        for (const sc of scenes) {
          if (sc.recommended !== false) selectedSet.add(Number(sc.index));
        }
        if (!exportTitleIn.value.trim() && currentManifest && currentManifest.title) {
          exportTitleIn.value = currentManifest.title;
        }
        renderGrid();
      } catch (err) {
        CS.toast("讀取工作階段失敗：" + (err.message || err), "error");
        renderGrid();
      }
    }

    async function refreshSessions(preferSid) {
      const r = await FE.api("/api/video/sessions").catch(() => ({ sessions: [] }));
      sessions = r.sessions || [];
      sessionSel.replaceChildren(
        h("option", { value: "" }, sessions.length ? "選擇已切鏡的工作階段…" : "尚無切鏡工作階段"),
        ...sessions.map((s) =>
          h("option", { value: s.session_id, "data-i18n-skip": "" },
            s.title + " (" + s.scene_count + " scenes / " + s.recommended_count + " rec) · " + s.session_id),
        ),
      );
      const nextSid = preferSid || (sessions[0] ? sessions[0].session_id : "");
      if (nextSid && sessions.some((s) => s.session_id === nextSid)) {
        sessionSel.value = nextSid;
        await loadSession(nextSid);
      } else {
        await loadSession("");
      }
    }

    const step2Card = CS.section(
      "步驟 2：鏡頭抽選器（Contact Sheet）",
      { color: "info", id: "imp-video-sheet" },
      h(
        "div",
        { class: "cs-row" },
        sessionSel,
        h("button", { class: "btn btn-sm", type: "button", onclick: () => refreshSessions(currentSid) }, "重新整理"),
        h("button", {
          class: "btn btn-sm btn-ghost",
          type: "button",
          onclick: async () => {
            if (!currentSid) return;
            if (!(await FE.confirm("確定刪除這個切鏡工作階段？（不影響已匯出的專案）", { danger: true, ok: "刪除" }))) return;
            await FE.api("/api/video/sessions/" + encodeURIComponent(currentSid), { method: "DELETE" });
            CS.toast("已刪除切鏡工作階段");
            await refreshSessions("");
          },
        }, "刪除此工作階段"),
      ),
      h(
        "div",
        { class: "cs-row", style: "margin-top:8px;flex-wrap:wrap" },
        h("button", {
          class: "btn btn-sm",
          type: "button",
          onclick: () => {
            selectedSet = new Set();
            for (const sc of (currentManifest && currentManifest.scenes) || []) {
              if (sc.recommended !== false) selectedSet.add(Number(sc.index));
            }
            renderGrid();
          },
        }, "套用智慧預篩"),
        h("button", {
          class: "btn btn-sm",
          type: "button",
          onclick: () => {
            selectedSet = new Set(((currentManifest && currentManifest.scenes) || []).map((s) => Number(s.index)));
            renderGrid();
          },
        }, "全選"),
        h("button", {
          class: "btn btn-sm btn-ghost",
          type: "button",
          onclick: () => {
            selectedSet = new Set();
            renderGrid();
          },
        }, "全不選"),
        h("span", { class: "cs-sub", style: "margin-left:8px" }, "目標格數："),
        budgetIn,
        h("button", {
          class: "btn btn-sm",
          type: "button",
          onclick: async () => {
            if (!currentSid) { CS.toast("請先選擇工作階段", "warn"); return; }
            const res = await FE.api("/api/video/sessions/" + encodeURIComponent(currentSid) + "/select-budget", {
              method: "POST",
              body: { target_panels: Math.max(1, Number(budgetIn.value) || 16) },
            });
            selectedSet = new Set((res.selected_indices || []).map(Number));
            renderGrid();
          },
        }, "依預算自動挑選"),
        h("span", { style: "margin-left:auto" }, selStatsEl),
      ),
      gridWrap,
    );

    // ── 步驟 3：排頁設定與匯出專案 ──
    const targetSel = h(
      "select",
      { onchange: () => { exportTitleRow.style.display = targetSel.value === "__new__" ? "" : "none"; } },
      h("option", { value: "__new__" }, "新建專案"),
      ...existing.map((p) => h("option", { value: p.id }, "匯入至既有專案：" + p.title)),
    );
    const exportTitleIn = h("input", { type: "text", placeholder: "留空沿用工作階段名稱" });
    const exportTitleRow = CS.field("作品名稱（新建專案時使用）", exportTitleIn);
    const chapterIn = h("input", { type: "number", value: "1", min: "1", max: "999" });
    const styleSel = h(
      "select",
      {},
      h("option", { value: "jp_bw" }, "日式黑白頁漫"),
      h("option", { value: "jp_color" }, "日式彩色頁漫"),
      h("option", { value: "us_color" }, "美式著色"),
    );
    const panelsPerPageSel = h(
      "select",
      { onchange: updateSelStats },
      h("option", { value: "6" }, "每頁最多 6 格"),
      h("option", { value: "5" }, "每頁最多 5 格"),
      h("option", { value: "4", selected: true }, "每頁最多 4 格"),
      h("option", { value: "3" }, "每頁最多 3 格"),
      h("option", { value: "2" }, "每頁最多 2 格"),
      h("option", { value: "1" }, "每頁 1 格"),
    );
    const layoutModeSel = h(
      "select",
      {},
      h("option", { value: "wide", selected: true }, "橫格優先（3h / 4w / 2h，適合 16:9 動畫）"),
      h("option", { value: "smart" }, "權重智慧排頁（依台詞與張力動態配格）"),
      h("option", { value: "llm" }, "LLM 智慧排頁與拆氣泡（自動配模板與語氣）"),
      h("option", { value: "classic" }, "經典四格（4a / 3a / 2h）"),
    );
    const mergeSubsSel = h(
      "select",
      {},
      h("option", { value: "prev", selected: true }, "併入上一鏡（刪鏡不掉詞）"),
      h("option", { value: "next" }, "併入下一鏡"),
      h("option", { value: "drop" }, "略過未選鏡頭的台詞"),
    );
    const exportHardsubChk = h("input", { type: "checkbox" });
    const splitTwoShotChk = h("input", { type: "checkbox" });
    const refineBubblesChk = h("input", { type: "checkbox", checked: true });

    let exporting = false;
    const exportBtn = h("button", {
      class: "btn btn-primary",
      type: "button",
      onclick: async () => {
        if (exporting) return;
        if (!currentSid || !currentManifest) {
          CS.toast("請先完成切鏡或選擇一個工作階段", "warn");
          return;
        }
        if (!selectedSet.size) {
          CS.toast("請至少勾選 1 個鏡頭再匯出", "warn");
          return;
        }
        exporting = true;
        exportBtn.disabled = true;
        try {
          const res = await FE.api("/api/video/sessions/" + encodeURIComponent(currentSid) + "/export", {
            method: "POST",
            body: {
              project_id: targetSel.value,
              title: exportTitleIn.value.trim(),
              chapter: Math.max(1, Number(chapterIn.value) || 1),
              style: styleSel.value,
              reading: "rtl",
              panels_per_page: Number(panelsPerPageSel.value) || 4,
              layout_mode: layoutModeSel.value,
              selected_indices: Array.from(selectedSet).sort((a, b) => a - b),
              merge_unselected_subs: mergeSubsSel.value,
              crop_hardsub: exportHardsubChk.checked || hardsubChk.checked,
              split_two_shot: splitTwoShotChk.checked,
              refine_bubbles: refineBubblesChk.checked,
            },
          });
          const ex = res.export || {};
          if (ex.llm_fallback_reason) {
            CS.toast("LLM 排頁未就緒，已自動改用規則智慧排頁", "warn");
          }
          CS.toast("匯出完成（共 " + (ex.pages || 0) + " 頁 / " + (ex.panels || 0) + " 格）", "ok");
          if (res.project) CS.openProject(res.project);
        } catch (err) {
          CS.toast("匯出失敗：" + (err.message || err), "error");
        } finally {
          exporting = false;
          exportBtn.disabled = false;
        }
      },
    }, "匯出至專案並開啟");

    const step3Card = CS.section(
      "步驟 3：排頁設定與匯出至漫畫專案",
      { color: "ok", id: "imp-video-export" },
      h("div", { class: "cs-grid" },
        CS.field("匯入到", targetSel),
        CS.field("匯出章節編號", chapterIn),
      ),
      exportTitleRow,
      h("div", { class: "cs-grid-3" },
        CS.field("版型適配模式", layoutModeSel),
        CS.field("每頁格數上限", panelsPerPageSel),
        CS.field("漫畫畫風", styleSel),
      ),
      h("div", { class: "cs-grid" },
        CS.field("未勾選鏡頭的台詞處理", mergeSubsSel),
        CS.field("硬字幕裁切", h("label", { class: "cs-row", style: "padding-top:6px" }, exportHardsubChk, h("span", {}, "匯出時強制裁除底部 15% 硬字幕"))),
      ),
      h("div", { class: "cs-grid" },
        CS.field("雙人遠景分鏡", h("label", { class: "cs-row", style: "padding-top:6px" }, splitTwoShotChk, h("span", {}, "雙人遠景自動一鏡拆兩格（左右特寫）"))),
        CS.field("對白氣泡最佳化", h("label", { class: "cs-row", style: "padding-top:6px" }, refineBubblesChk, h("span", {}, "自動拆分過長台詞並標記語氣類型"))),
      ),
      h("div", { class: "cs-row", style: "margin-top:8px" }, exportBtn),
    );

    ctx.view(h("div", { class: "cs-page" }, head, step1Card, step2Card, step3Card));
    await refreshSessions(sessions[0] ? sessions[0].session_id : "");
  };
})();
