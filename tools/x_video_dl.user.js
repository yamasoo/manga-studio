// ==UserScript==
// @name         X (Twitter) 影片下載器（Manga Studio 用 MP4）
// @namespace    https://github.com/yamasoo/manga-studio
// @version      1.2.0
// @description  攔截 X / Twitter 影片資訊（video_info.variants），移至左下角避免遮擋，支援 syndication + vxtwitter 自動補抓 MP4 與複製 yt-dlp
// @match        https://x.com/*
// @match        https://twitter.com/*
// @run-at       document-start
// @grant        GM_download
// @grant        GM_setClipboard
// @grant        GM_xmlhttpRequest
// @connect      video.twimg.com
// @connect      cdn.syndication.twimg.com
// @connect      api.vxtwitter.com
// ==/UserScript==

(function () {
  "use strict";

  const videos = new Map(); // key: mediaKey -> { key, user, tweetId, mp4Url, m3u8Url, bitrate, sizeLabel, at }
  const autoTried = new Set();
  let panelOpen = false;
  let statusMsg = "";
  let uiRoot = null;
  let badgeBtn = null;
  let listBox = null;
  let lastUrl = location.href;

  function safeCopy(text, btn) {
    try {
      if (typeof GM_setClipboard === "function") {
        GM_setClipboard(text, "text");
      } else if (navigator.clipboard) {
        navigator.clipboard.writeText(text);
      }
    } catch (_) {}
    if (btn) {
      const old = btn.textContent;
      btn.textContent = "已複製";
      setTimeout(() => { btn.textContent = old; }, 1200);
    }
  }

  function parseResFromUrl(url) {
    const m = String(url || "").match(/\/(\d{3,4}x\d{3,4})\//);
    return m ? m[1] : "";
  }

  function parseTweetFromUrl(urlStr) {
    const m = String(urlStr || "").match(/(?:x\.com|twitter\.com)\/([^/?#]+)\/status\/(\d+)/i)
      || String(urlStr || "").match(/^\/([^/?#]+)\/status\/(\d+)/i);
    if (m) return { user: m[1], tweetId: m[2] };
    const idOnly = String(urlStr || "").match(/\/status\/(\d+)/i);
    if (idOnly) return { user: "i", tweetId: idOnly[1] };
    return null;
  }

  function collectDomTweetLinks() {
    const found = new Map();
    const cur = parseTweetFromUrl(location.href);
    if (cur) found.set(cur.tweetId, cur);
    const links = document.querySelectorAll('a[href*="/status/"]');
    for (const a of links) {
      const href = a.getAttribute("href") || "";
      if (href.includes("/video/") || a.closest("article")?.querySelector("video")) {
        const info = parseTweetFromUrl(href);
        if (info && !found.has(info.tweetId)) found.set(info.tweetId, info);
      }
    }
    return Array.from(found.values());
  }

  function pickBestVariants(variants) {
    if (!Array.isArray(variants)) return null;
    let bestMp4 = null;
    let m3u8Url = "";
    for (const v of variants) {
      if (!v) continue;
      const u = v.url || v.src || "";
      if (!u) continue;
      const ct = String(v.content_type || v.type || "");
      if (ct.includes("mpegURL") || String(u).includes(".m3u8")) {
        if (!m3u8Url) m3u8Url = String(u);
      } else if (ct === "video/mp4" || String(u).includes(".mp4")) {
        const br = Number(v.bitrate || 0);
        if (!bestMp4 || br > Number(bestMp4.bitrate || 0)) {
          bestMp4 = { url: String(u), bitrate: br };
        }
      }
    }
    if (!bestMp4 && !m3u8Url) return null;
    return { bestMp4, m3u8Url };
  }

  function addVideoItem(key, user, tweetId, picked) {
    const mp4Url = picked.bestMp4 ? picked.bestMp4.url : "";
    const m3u8Url = picked.m3u8Url || "";
    const fallback = parseTweetFromUrl(location.href) || { user: "x", tweetId: "" };
    if (!videos.has(key)) {
      videos.set(key, {
        key,
        user: user || fallback.user || "x",
        tweetId: tweetId || fallback.tweetId || key.slice(-8),
        mp4Url,
        m3u8Url,
        bitrate: picked.bestMp4 ? picked.bestMp4.bitrate : 0,
        sizeLabel: parseResFromUrl(mp4Url),
        at: Date.now(),
      });
      updateUI();
    }
  }

  function scanObject(obj, ctx, depth) {
    if (!obj || typeof obj !== "object" || depth > 24) return;
    if (Array.isArray(obj)) {
      for (const item of obj) scanObject(item, ctx, depth + 1);
      return;
    }

    let nextCtx = ctx;
    if (typeof obj.rest_id === "string" && /^\d{10,}$/.test(obj.rest_id)) {
      nextCtx = { ...nextCtx, tweetId: obj.rest_id };
    } else if (typeof obj.id_str === "string" && /^\d{10,}$/.test(obj.id_str) && !nextCtx.tweetId) {
      nextCtx = { ...nextCtx, tweetId: obj.id_str };
    }
    if (obj.screen_name && typeof obj.screen_name === "string") {
      nextCtx = { ...nextCtx, user: obj.screen_name };
    }

    if (obj.video_info && Array.isArray(obj.video_info.variants)) {
      const picked = pickBestVariants(obj.video_info.variants);
      if (picked) {
        const key = String(obj.id_str || obj.media_key || (picked.bestMp4 && picked.bestMp4.url) || picked.m3u8Url);
        addVideoItem(key, nextCtx.user, nextCtx.tweetId, picked);
      }
    }
    if (obj.video && Array.isArray(obj.video.variants)) {
      const picked = pickBestVariants(obj.video.variants);
      if (picked) {
        const key = String(obj.id_str || (picked.bestMp4 && picked.bestMp4.url) || picked.m3u8Url);
        addVideoItem(key, nextCtx.user, nextCtx.tweetId, picked);
      }
    }

    for (const k of Object.keys(obj)) {
      const val = obj[k];
      if (val && typeof val === "object") {
        scanObject(val, nextCtx, depth + 1);
      }
    }
  }

  function inspectJsonText(url, text) {
    if (!url || !text) return;
    if (!url.includes("/graphql/") && !url.includes("/i/api/")) return;
    if (!text.includes("video_info") && !text.includes("variants")) return;
    try {
      const data = JSON.parse(text);
      scanObject(data, { user: "", tweetId: "" }, 0);
    } catch (_) {}
  }

  function resolveByVxTwitter(tweetInfo, btn, done) {
    const vxUrl = `https://api.vxtwitter.com/${tweetInfo.user || "i"}/status/${tweetInfo.tweetId}`;
    statusMsg = "嘗試 vxtwitter 備援解析…";
    renderList();
    GM_xmlhttpRequest({
      method: "GET",
      url: vxUrl,
      headers: { Accept: "application/json" },
      onload: (resp) => {
        const before = videos.size;
        if (resp.status >= 200 && resp.status < 300) {
          try {
            const data = JSON.parse(resp.responseText);
            const author = data.user_screen_name || tweetInfo.user;
            const media = Array.isArray(data.media_extended) ? data.media_extended : [];
            for (const m of media) {
              if (!m || !m.url) continue;
              if (m.type === "video" || m.type === "gif" || String(m.url).includes(".mp4")) {
                addVideoItem(String(m.url), author, tweetInfo.tweetId, {
                  bestMp4: { url: String(m.url), bitrate: 0 },
                  m3u8Url: "",
                });
              }
            }
          } catch (_) {}
        }
        if (videos.size > before) {
          statusMsg = `已解析到 ${videos.size - before} 部 MP4（可直接下載）`;
        } else {
          statusMsg = `未取得直連 MP4（vxtwitter HTTP ${resp.status}），請改按「複製 yt-dlp」`;
        }
        if (btn) btn.disabled = false;
        renderList();
        if (done) done();
      },
      onerror: () => {
        statusMsg = "備援解析連線失敗，請改按「複製 yt-dlp」";
        if (btn) btn.disabled = false;
        renderList();
        if (done) done();
      },
    });
  }

  // 主動補抓單一推文 MP4：先試 X 公開 syndication API，無結果再自動改試 vxtwitter API
  function resolveTweet(tweetInfo, btn) {
    if (!tweetInfo || !tweetInfo.tweetId) return;
    if (typeof GM_xmlhttpRequest !== "function") {
      statusMsg = "缺少 GM_xmlhttpRequest 權限，請改用「複製 yt-dlp」";
      renderList();
      return;
    }
    if (btn) btn.disabled = true;
    statusMsg = `解析推文 ${tweetInfo.tweetId} 中…`;
    renderList();
    const apiUrl = `https://cdn.syndication.twimg.com/tweet-result?id=${tweetInfo.tweetId}&token=a`;
    GM_xmlhttpRequest({
      method: "GET",
      url: apiUrl,
      headers: { Accept: "application/json" },
      onload: (resp) => {
        const before = videos.size;
        if (resp.status >= 200 && resp.status < 300) {
          try {
            const data = JSON.parse(resp.responseText);
            const author = (data.user && data.user.screen_name) || tweetInfo.user;
            scanObject(data, { user: author, tweetId: tweetInfo.tweetId }, 0);
          } catch (_) {}
        }
        if (videos.size > before) {
          statusMsg = `已解析到 ${videos.size - before} 部影片（可直接下載）`;
          if (btn) btn.disabled = false;
          renderList();
        } else {
          resolveByVxTwitter(tweetInfo, btn);
        }
      },
      onerror: () => {
        resolveByVxTwitter(tweetInfo, btn);
      },
    });
  }

  // 攔截 fetch
  const origFetch = window.fetch;
  window.fetch = async function (...args) {
    const resp = await origFetch.apply(this, args);
    try {
      const reqUrl = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
      if (reqUrl.includes("/graphql/") || reqUrl.includes("/i/api/")) {
        resp.clone().text().then((txt) => inspectJsonText(reqUrl, txt)).catch(() => {});
      }
    } catch (_) {}
    return resp;
  };

  // 攔截 XMLHttpRequest
  const origOpen = XMLHttpRequest.prototype.open;
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.__msXUrl = String(url || "");
    return origOpen.call(this, method, url, ...rest);
  };
  XMLHttpRequest.prototype.send = function (...args) {
    this.addEventListener("load", function () {
      try {
        if (this.responseType === "" || this.responseType === "text") {
          inspectJsonText(this.__msXUrl, this.responseText);
        }
      } catch (_) {}
    });
    return origSend.apply(this, args);
  };

  function downloadMp4(item, btn) {
    if (!item.mp4Url) return;
    const filename = `x_${item.user}_${item.tweetId}.mp4`.replace(/[\\/:*?"<>|]/g, "_");
    if (typeof GM_download === "function") {
      const old = btn.textContent;
      btn.textContent = "下載中…";
      btn.disabled = true;
      GM_download({
        url: item.mp4Url,
        name: filename,
        onload: () => { btn.textContent = "已完成"; btn.disabled = false; setTimeout(() => { btn.textContent = old; }, 1500); },
        onerror: () => {
          btn.textContent = old;
          btn.disabled = false;
          window.open(item.mp4Url, "_blank", "noopener");
        },
      });
    } else {
      window.open(item.mp4Url, "_blank", "noopener");
    }
  }

  function ensureUI() {
    if (uiRoot || !document.body) return;
    uiRoot = document.createElement("div");
    // 放在左下角，避開 X 右下角的 Grok / Explore 懸浮按鈕
    uiRoot.style.cssText = "position:fixed;left:18px;bottom:18px;z-index:999999;font-family:system-ui,-apple-system,sans-serif;font-size:13px;";

    badgeBtn = document.createElement("button");
    badgeBtn.type = "button";
    badgeBtn.style.cssText = "background:#1d9bf0;color:#fff;border:none;border-radius:999px;padding:8px 14px;cursor:pointer;font-weight:600;box-shadow:0 4px 12px rgba(0,0,0,.25);";
    badgeBtn.addEventListener("click", () => {
      panelOpen = !panelOpen;
      if (panelOpen && videos.size === 0) {
        const cur = parseTweetFromUrl(location.href);
        if (cur && !autoTried.has(cur.tweetId)) {
          autoTried.add(cur.tweetId);
          resolveTweet(cur, null);
        }
      }
      renderList();
    });

    listBox = document.createElement("div");
    listBox.style.cssText = "display:none;position:absolute;left:0;bottom:44px;width:340px;max-height:440px;overflow:auto;background:#15202b;color:#f7f9f9;border:1px solid #38444d;border-radius:10px;padding:10px;box-shadow:0 8px 24px rgba(0,0,0,.35);";

    uiRoot.appendChild(listBox);
    uiRoot.appendChild(badgeBtn);
    document.body.appendChild(uiRoot);
  }

  function mkBtn(text, primary, onClick) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    b.style.cssText = `background:${primary ? "#1d9bf0" : "#2f3336"};color:#fff;border:none;border-radius:6px;padding:4px 9px;cursor:pointer;font-size:12px;`;
    b.addEventListener("click", onClick);
    return b;
  }

  function renderList() {
    if (!listBox || !badgeBtn) return;
    listBox.style.display = panelOpen ? "block" : "none";
    if (!panelOpen) return;

    listBox.innerHTML = "";
    const head = document.createElement("div");
    head.style.cssText = "display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;font-weight:600;";
    head.textContent = `X 影片（已抓 ${videos.size}）`;
    const clearBtn = document.createElement("button");
    clearBtn.type = "button";
    clearBtn.textContent = "清空";
    clearBtn.style.cssText = "background:transparent;color:#8b98a5;border:1px solid #38444d;border-radius:6px;padding:2px 8px;cursor:pointer;font-size:11px;";
    clearBtn.addEventListener("click", () => { videos.clear(); statusMsg = ""; autoTried.clear(); renderList(); updateUI(); });
    head.appendChild(clearBtn);
    listBox.appendChild(head);

    // 貼上任意推文 / video 連結直接解析
    const manualRow = document.createElement("div");
    manualRow.style.cssText = "display:flex;gap:6px;margin-bottom:6px;";
    const urlInput = document.createElement("input");
    urlInput.type = "text";
    urlInput.placeholder = "貼上 .../status/ID/video/1 連結";
    urlInput.style.cssText = "flex:1;min-width:0;background:#192734;color:#f7f9f9;border:1px solid #38444d;border-radius:6px;padding:4px 6px;font-size:12px;";
    const cur = parseTweetFromUrl(location.href);
    if (cur) urlInput.value = `https://x.com/${cur.user}/status/${cur.tweetId}`;
    const goBtn = mkBtn("解析", true, () => {
      const info = parseTweetFromUrl(urlInput.value.trim());
      if (info) resolveTweet(info, goBtn);
    });
    manualRow.appendChild(urlInput);
    manualRow.appendChild(goBtn);
    listBox.appendChild(manualRow);

    if (statusMsg) {
      const stEl = document.createElement("div");
      stEl.style.cssText = "font-size:11px;color:#8ecdf8;margin-bottom:6px;line-height:1.4;";
      stEl.textContent = statusMsg;
      listBox.appendChild(stEl);
    }

    // 已攔截或解析到的直連影片（放最前面方便直接下載）
    const items = Array.from(videos.values()).sort((a, b) => b.at - a.at);
    if (items.length) {
      const sec = document.createElement("div");
      sec.style.cssText = "font-size:11px;color:#8b98a5;margin:6px 0 4px;";
      sec.textContent = "可下載影片";
      listBox.appendChild(sec);
    }
    for (const item of items) {
      const card = document.createElement("div");
      card.style.cssText = "border:1px solid #1d9bf0;border-radius:8px;padding:8px;margin-bottom:8px;background:#192734;";

      const title = document.createElement("div");
      title.style.cssText = "font-size:12px;color:#e7e9ea;margin-bottom:4px;word-break:break-all;";
      const meta = [item.sizeLabel, item.bitrate ? `${Math.round(item.bitrate / 1000)} kbps` : ""].filter(Boolean).join(" · ");
      title.textContent = `@${item.user} / ${item.tweetId}${meta ? `（${meta}）` : ""}`;
      card.appendChild(title);

      const row = document.createElement("div");
      row.style.cssText = "display:flex;flex-wrap:wrap;gap:6px;";

      if (item.mp4Url) {
        const dlBtn = mkBtn("下載 MP4", true, () => downloadMp4(item, dlBtn));
        const cpBtn = mkBtn("複製 MP4", false, () => safeCopy(item.mp4Url, cpBtn));
        row.appendChild(dlBtn);
        row.appendChild(cpBtn);
      }
      if (item.m3u8Url) {
        const hlsBtn = mkBtn("複製 yt-dlp", false, () => {
          const outName = `x_${item.user}_${item.tweetId}.mp4`;
          safeCopy(`yt-dlp -o "${outName}" "${item.m3u8Url}"`, hlsBtn);
        });
        row.appendChild(hlsBtn);
      }

      card.appendChild(row);
      listBox.appendChild(card);
    }

    // DOM 偵測到的推文
    const domTweets = collectDomTweetLinks();
    if (domTweets.length) {
      const sec = document.createElement("div");
      sec.style.cssText = "font-size:11px;color:#8b98a5;margin:6px 0 4px;";
      sec.textContent = "頁面推文";
      listBox.appendChild(sec);
      for (const t of domTweets.slice(0, 6)) {
        const card = document.createElement("div");
        card.style.cssText = "border:1px dashed #38444d;border-radius:8px;padding:6px 8px;margin-bottom:6px;background:#192734;";
        const title = document.createElement("div");
        title.style.cssText = "font-size:12px;color:#e7e9ea;margin-bottom:4px;word-break:break-all;";
        title.textContent = `@${t.user} / ${t.tweetId}`;
        card.appendChild(title);
        const row = document.createElement("div");
        row.style.cssText = "display:flex;flex-wrap:wrap;gap:6px;";
        const parseBtn = mkBtn("解析 MP4", true, () => resolveTweet(t, parseBtn));
        const ytdlpBtn = mkBtn("複製 yt-dlp", false, () => {
          safeCopy(`yt-dlp "https://x.com/${t.user}/status/${t.tweetId}"`, ytdlpBtn);
        });
        row.appendChild(parseBtn);
        row.appendChild(ytdlpBtn);
        card.appendChild(row);
        listBox.appendChild(card);
      }
    }
  }

  function updateUI() {
    if (!document.body) {
      window.addEventListener("DOMContentLoaded", updateUI, { once: true });
      return;
    }
    ensureUI();
    if (!uiRoot || !badgeBtn) return;
    const hasTweetOrVideo = Boolean(parseTweetFromUrl(location.href)) || Boolean(document.querySelector("video"));
    if (videos.size === 0 && !hasTweetOrVideo) {
      uiRoot.style.display = "none";
      return;
    }
    uiRoot.style.display = "block";
    badgeBtn.textContent = videos.size > 0 ? `X 影片 (${videos.size})` : "X 影片";
    renderList();
  }

  setInterval(() => {
    if (location.href !== lastUrl) {
      lastUrl = location.href;
      updateUI();
    } else if (!uiRoot) {
      updateUI();
    }
  }, 1000);
  window.addEventListener("DOMContentLoaded", updateUI, { once: true });
})();
