// ==UserScript==
// @name         YouTube 字幕下載器（Manga Studio 用 SRT）
// @namespace    https://github.com/yamasoo/manga-studio
// @version      1.0.0
// @description  直接從已開啟的 YouTube 頁面擷取字幕（優先攔截播放器已載入的 timedtext，避開 yt-dlp 429/403），一鍵匯出為 .srt
// @match        https://www.youtube.com/watch*
// @run-at       document-start
// @grant        none
// ==/UserScript==

(function () {
  "use strict";

  const captured = new Map(); // key: langLabel -> { url, body, fmt }

  function pad(n, len = 2) {
    return String(Math.floor(n)).padStart(len, "0");
  }

  function msToSrtTime(ms) {
    const t = Math.max(0, Math.round(ms));
    const h = Math.floor(t / 3600000);
    const m = Math.floor((t % 3600000) / 60000);
    const s = Math.floor((t % 60000) / 1000);
    const r = t % 1000;
    return `${pad(h)}:${pad(m)}:${pad(s)},${pad(r, 3)}`;
  }

  function parseLangFromUrl(url) {
    try {
      const u = new URL(url, location.origin);
      return u.searchParams.get("tlang") || u.searchParams.get("lang") || "sub";
    } catch (_) {
      return "sub";
    }
  }

  function recordTimedText(url, bodyText) {
    if (!url || !url.includes("/api/timedtext") || !bodyText) return;
    const lang = parseLangFromUrl(url);
    const fmt = url.includes("fmt=json3") || bodyText.trim().startsWith("{") ? "json3" : "xml";
    captured.set(lang, { url, body: bodyText, fmt, at: Date.now() });
    updateBadge();
  }

  // 攔截 fetch
  const origFetch = window.fetch;
  window.fetch = async function (...args) {
    const resp = await origFetch.apply(this, args);
    try {
      const reqUrl = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
      if (reqUrl.includes("/api/timedtext")) {
        resp.clone().text().then((txt) => recordTimedText(reqUrl, txt)).catch(() => {});
      }
    } catch (_) {}
    return resp;
  };

  // 攔截 XMLHttpRequest
  const origOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this._ytSubUrl = typeof url === "string" ? url : String(url || "");
    return origOpen.call(this, method, url, ...rest);
  };
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (...args) {
    this.addEventListener("load", () => {
      try {
        if (this._ytSubUrl && this._ytSubUrl.includes("/api/timedtext")) {
          recordTimedText(this._ytSubUrl, this.responseText);
        }
      } catch (_) {}
    });
    return origSend.apply(this, args);
  };

  function json3ToSrt(text) {
    const data = JSON.parse(text);
    const events = data.events || [];
    const lines = [];
    let idx = 1;
    for (const ev of events) {
      if (!ev.segs) continue;
      const content = ev.segs.map((s) => s.utf8 || "").join("").replace(/\r?\n/g, "\n").trim();
      if (!content) continue;
      const start = Number(ev.tStartMs || 0);
      const dur = Number(ev.dDurationMs || 2000);
      lines.push(`${idx}\n${msToSrtTime(start)} --> ${msToSrtTime(start + dur)}\n${content}\n`);
      idx++;
    }
    return lines.join("\n");
  }

  function xmlToSrt(text) {
    const doc = new DOMParser().parseFromString(text, "text/xml");
    const ps = Array.from(doc.querySelectorAll("p"));
    const lines = [];
    let idx = 1;
    if (ps.length) {
      for (const p of ps) {
        const content = (p.textContent || "").trim();
        if (!content) continue;
        const start = Number(p.getAttribute("t") || 0);
        const dur = Number(p.getAttribute("d") || 2000);
        lines.push(`${idx}\n${msToSrtTime(start)} --> ${msToSrtTime(start + dur)}\n${content}\n`);
        idx++;
      }
      return lines.join("\n");
    }
    const texts = Array.from(doc.querySelectorAll("text"));
    for (const t of texts) {
      const content = (t.textContent || "").trim();
      if (!content) continue;
      const start = Number(t.getAttribute("start") || 0) * 1000;
      const dur = Number(t.getAttribute("dur") || 2) * 1000;
      lines.push(`${idx}\n${msToSrtTime(start)} --> ${msToSrtTime(start + dur)}\n${content}\n`);
      idx++;
    }
    return lines.join("\n");
  }

  function downloadFile(name, content) {
    const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
  }

  function safeTitle() {
    const raw = (document.title || "youtube").replace(/\s*-\s*YouTube\s*$/i, "").trim();
    return raw.replace(/[\\/:*?"<>|]+/g, "_").slice(0, 80) || "youtube";
  }

  function getTrackList() {
    try {
      const pr = window.ytInitialPlayerResponse;
      return (
        (pr &&
          pr.captions &&
          pr.captions.playerCaptionsTracklistRenderer &&
          pr.captions.playerCaptionsTracklistRenderer.captionTracks) ||
        []
      );
    } catch (_) {
      return [];
    }
  }

  async function downloadEntry(lang, entry) {
    let srt = "";
    if (entry.body) {
      srt = entry.fmt === "json3" ? json3ToSrt(entry.body) : xmlToSrt(entry.body);
    } else if (entry.url) {
      const u = new URL(entry.url, location.origin);
      u.searchParams.set("fmt", "json3");
      const r = await origFetch(u.toString(), { credentials: "include" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const txt = await r.text();
      srt = json3ToSrt(txt);
    }
    if (!srt.trim()) throw new Error("字幕內容為空");
    downloadFile(`${safeTitle()}.${lang}.srt`, srt);
  }

  let btn = null;
  let panel = null;

  function updateBadge() {
    if (!btn) return;
    btn.textContent = captured.size > 0 ? `⬇ 下載字幕 SRT (${captured.size})` : "⬇ 下載字幕 SRT";
  }

  function renderPanel() {
    if (!panel) return;
    panel.innerHTML = "";

    const head = document.createElement("div");
    head.style.cssText = "font-weight:bold;margin-bottom:6px;display:flex;justify-content:space-between;align-items:center;";
    head.innerHTML = `<span>YouTube 字幕下載（SRT）</span>`;
    const closeBtn = document.createElement("button");
    closeBtn.textContent = "×";
    closeBtn.style.cssText = "cursor:pointer;border:none;background:none;font-size:16px;color:#333;";
    closeBtn.onclick = () => { panel.style.display = "none"; };
    head.appendChild(closeBtn);
    panel.appendChild(head);

    if (captured.size > 0) {
      const capLabel = document.createElement("div");
      capLabel.textContent = "已從播放器攔截（最推薦，免重抓）：";
      capLabel.style.cssText = "font-size:12px;color:#15803d;margin:4px 0;";
      panel.appendChild(capLabel);
      for (const [lang, entry] of captured.entries()) {
        const b = document.createElement("button");
        b.textContent = `下載 ${lang}.srt`;
        b.style.cssText = "display:block;width:100%;margin:4px 0;padding:6px 8px;cursor:pointer;border:1px solid #16a34a;background:#f0fdf4;color:#14532d;border-radius:6px;text-align:left;";
        b.onclick = () => downloadEntry(lang, entry).catch((e) => alert("匯出失敗：" + e.message));
        panel.appendChild(b);
      }
    } else {
      const tip = document.createElement("div");
      tip.textContent = "尚未攔截到字幕：請在播放器點「開啟/切換字幕」，此處就會自動出現已載入的字幕軌。";
      tip.style.cssText = "font-size:12px;color:#555;margin:4px 0 8px;line-height:1.4;";
      panel.appendChild(tip);
    }

    const tracks = getTrackList();
    if (tracks.length) {
      const tLabel = document.createElement("div");
      tLabel.textContent = "頁面偵測到的原始字幕軌（備援）：";
      tLabel.style.cssText = "font-size:12px;color:#555;margin:8px 0 4px;";
      panel.appendChild(tLabel);
      for (const tr of tracks) {
        const lang = tr.languageCode || "sub";
        const name = (tr.name && (tr.name.simpleText || (tr.name.runs || []).map((r) => r.text).join(""))) || lang;
        const b = document.createElement("button");
        b.textContent = `${name} (${lang})`;
        b.style.cssText = "display:block;width:100%;margin:3px 0;padding:5px 8px;cursor:pointer;border:1px solid #ccc;background:#fff;color:#222;border-radius:6px;text-align:left;";
        b.onclick = () => downloadEntry(lang, { url: tr.baseUrl }).catch((e) => alert("抓取失敗（請改用播放器開字幕攔截）：" + e.message));
        panel.appendChild(b);
      }
    }
  }

  function mountUI() {
    if (document.getElementById("ms-yt-sub-btn")) return;
    if (!document.body) return;

    btn = document.createElement("button");
    btn.id = "ms-yt-sub-btn";
    btn.textContent = "⬇ 下載字幕 SRT";
    btn.style.cssText = "position:fixed;right:18px;bottom:18px;z-index:99999;padding:8px 12px;background:#1f2937;color:#fff;border:1px solid #374151;border-radius:999px;font-size:13px;cursor:pointer;box-shadow:0 4px 12px rgba(0,0,0,.25);";
    btn.onclick = () => {
      if (panel.style.display === "none") {
        renderPanel();
        panel.style.display = "block";
      } else {
        panel.style.display = "none";
      }
    };

    panel = document.createElement("div");
    panel.id = "ms-yt-sub-panel";
    panel.style.cssText = "display:none;position:fixed;right:18px;bottom:60px;z-index:99999;width:270px;max-height:360px;overflow:auto;background:#fff;color:#111;border:1px solid #d1d5db;border-radius:10px;padding:10px;font-size:13px;box-shadow:0 8px 24px rgba(0,0,0,.2);";

    document.body.appendChild(btn);
    document.body.appendChild(panel);
    updateBadge();
  }

  document.addEventListener("yt-navigate-finish", () => {
    captured.clear();
    updateBadge();
    if (panel) panel.style.display = "none";
  });

  const timer = setInterval(() => {
    if (document.body) {
      mountUI();
      clearInterval(timer);
    }
  }, 500);
})();
