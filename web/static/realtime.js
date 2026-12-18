// 即時同步：外部（CLI、AI Agent）改了專案檔案或出圖後，網頁自動更新；使用者有未存編輯時絕不覆蓋。
// 四層，後面的只在前面失靈時補位：
//   1. SSE /api/system/events（連上先 resync，之後專案指紋／任務／外部任務有變就推 state）
//   2. 斷線重連（EventSource 自動重連，重連後第一則 resync 就是全量對齊）
//   3. 低頻 /api/system/revision 輪詢（20 秒；防瀏覽器或代理吃掉 SSE）
//   4. dirty 保護：FE.dirty.is() 為真就暫緩，掛重試計時器，存檔後自動沖刷
// 外部任務（<專案>/.studio/external/，由 python -m studio.cli 登記）顯示在右上角浮窗。
(function () {
  "use strict";
  if (typeof EventSource === "undefined" || !window.FE) return;
  const { h } = FE;
  const project = () => (window.T2C && T2C.project ? T2C.project() : "");
  const POLL_MS = 20000, RETRY_MS = 2000, SETTLE_MS = 1500;
  let es = null, esProject = "", lastRev = null, pending = false, settleTimer = null, retryTimer = null, warned = false;
  let state = { jobs: [], external: [] };
  const badge = h("div", { class: "rt-badge", style: "position:fixed;top:8px;right:8px;z-index:9999;display:none;max-width:320px;padding:6px 10px;border-radius:8px;background:#222;color:#fff;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.3)" });
  document.addEventListener("DOMContentLoaded", () => document.body.appendChild(badge));
  if (document.body) document.body.appendChild(badge);

  const busy = () => (state.external || []).some((t) => t.status === "running") || (state.jobs || []).some((j) => j.status === "running");

  function paint() {
    const running = (state.external || []).filter((t) => t.status === "running");
    badge.style.display = running.length ? "block" : "none";
    badge.textContent = running.length ? `外部任務進行中：${running.map((t) => t.title + (t.note ? "（" + t.note + "）" : "")).join("；")}` : "";
  }

  function refreshNow() {
    clearTimeout(retryTimer);
    if (document.querySelector(".modal-backdrop")) {   // 視窗開著（局部修圖、預覽…）不重新整理，關掉後再補
      retryTimer = setTimeout(refreshNow, RETRY_MS);
      return;
    }
    if (FE.dirty && FE.dirty.is()) {            // 使用者有未存編輯：不覆蓋，等存檔後再沖
      if (!warned) { warned = true; FE.toast("專案檔案在外部有更新；存檔或放棄修改後會自動重新整理", "warn"); }
      retryTimer = setTimeout(refreshNow, RETRY_MS);
      return;
    }
    warned = false;
    pending = false;
    if (FE.route) FE.route();
  }

  // 變更連續發生（出圖一張張落地）時，等安靜下來、也沒有任務在跑才更新
  function schedule() {
    pending = true;
    clearTimeout(settleTimer);
    settleTimer = setTimeout(() => { if (busy()) schedule(); else refreshNow(); }, SETTLE_MS);
  }

  function onState(data, resync) {
    state = { jobs: data.jobs || [], external: data.external || [] };
    paint();
    if (lastRev === null) { lastRev = data.revision; return; }
    if (data.revision !== lastRev) {
      lastRev = data.revision;
      schedule();
    } else if (resync && pending) schedule();
  }

  function connect() {
    const p = project();
    if (es && esProject === p) return;
    if (es) es.close();
    es = null; lastRev = null; esProject = p;
    if (!p) return;
    es = new EventSource(`/api/system/events?project=${encodeURIComponent(p)}`);
    es.addEventListener("resync", (ev) => { try { onState(JSON.parse(ev.data), true); } catch (e) { /* 壞資料略過 */ } });
    es.addEventListener("state", (ev) => { try { onState(JSON.parse(ev.data), false); } catch (e) { /* 壞資料略過 */ } });
  }

  async function poll() {
    const p = project();
    if (!p) return;
    try {
      const data = await FE.api("/api/system/revision", { query: { project: p } });
      if (es && es.readyState === EventSource.OPEN && lastRev === data.revision) return;
      onState(data, false);
    } catch (e) { /* 下次再試 */ }
  }

  // 網頁自己啟動的任務：結束時各頁面自己會更新，不要再被「外部改動」重複整理一次（會把剛開的視窗關掉）
  async function acknowledge() {
    const p = project();
    if (!p) return;
    try {
      const data = await FE.api("/api/system/revision", { query: { project: p } });
      lastRev = data.revision;
      state = { jobs: data.jobs || [], external: data.external || [] };
      clearTimeout(settleTimer);
      pending = false;
      paint();
    } catch (e) { /* 下次輪詢會對齊 */ }
  }
  if (FE.jobs && FE.jobs.onend) FE.jobs.onend(() => acknowledge());

  window.addEventListener("t2c-project", connect);
  setInterval(connect, 3000);          // 專案是存在 FE.store，切換時補一次連線
  setInterval(poll, POLL_MS);
  connect();
})();
