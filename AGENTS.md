# AGENTS.md — 給 AI Agent 的導航（Claude Code／Gemini CLI／Codex…）

先讀這頁，再決定要開哪個檔。不要整個目錄翻一遍。

## 這是什麼
三合一漫畫工作台（Python／FastAPI／無建置前端 `fekit`）：`c2t` 漫畫翻譯嵌字、`comicframe` 切格、`t2c` 小說轉漫畫（逐格出圖 → 組版 → 網點 → 嵌字 → PSD／PDF／CBZ）。

## 專案資料夾（`comic.json` 專案）
| 路徑 | 內容 | Agent 可以… |
|---|---|---|
| `source/` | 原著（小說章節、漫畫頁） | **唯讀**，不要改 |
| `bible/characters|locations/*.md` | 視覺聖經卡片（角色外觀的唯一來源） | 可改；改完跑 `status` 看哪些格過期 |
| `create/script/chNNN.md`、`create/storyboard/chNNN.json` | 劇本、分鏡 | 可改（分鏡是 JSON，改完用 `compile` 預檢） |
| `create/renders/chNNN/` | 出圖候選（`<格>_s<seed>.png`、修圖版 `__editNN.png`） | 只加不刪；刪候選請用網頁或 API |
| `build/`、`.studio/` | 編譯快取、任務紀錄、外部任務登記 | 不要手改 |
| `project.yaml` | 畫風、分級、profile、`prompt_dialect` | 可改 |

## 標準操作順序
1. `python -m studio.cli doctor` — ComfyUI、模型、字型是否就緒（結束碼 3 = 有 ERR）。
2. `python -m studio.cli --project <專案> status` — 進度摘要。
3. `... chapter summary --chapter N` — 分鏡精簡大綱（省 token，先看這個再開 JSON）。
4. 改分鏡／卡片後 `... compile --chapter N [--full]` — 看 MOSS Layout JSON 預檢（error 會擋下出圖）與黑白溢色等警告。
5. `... render --chapter N [--page P] [--panel ID] [--candidates K]` — 出圖；網頁右上角會顯示「外部任務進行中」，結束後自動更新。
6. `... edit --chapter N --image <候選檔名> --request "…" --marks marks.json` — 局部修圖（需先設 `comfy.edit_workflow`）。

所有指令都有 `--json`（機器可讀）。`--project` 也可用環境變數 `MANGA_STUDIO_PROJECT`。

## 不能破的規則
- 角色外觀只來自視覺聖經，逐字貼進每一格；分鏡只寫角色 id，不寫外觀。
- 台詞不交給 MOSS 畫（`NO_LETTERING`），由 `modules/t2c/letter.py` 嵌字；狀聲詞才可選 `sfx_mode: moss`。
- 逐格出圖＋後期組版是主線；不要改成整頁一次出圖。
- GPL 專案（manga-image-translator、PanelCleaner）只能當參考，不能複製程式碼進這個 MIT repo。
- 改 UI 字串要同步 `web/static/locales/en.json`、`ja.json`：加完先跑 `python tools/check_i18n.py --sort`（依鍵排序，避免分支同時加翻譯時衝突），再跑 `--strict` 要過。

## 要改程式時查哪裡
| 想做的事 | 看這裡 |
|---|---|
| 提示詞句式、鏡頭詞、黑白防呆 | `modules/t2c/data/prompt_dialect.json`、`modules/t2c/dialect.py`、`modules/t2c/compile.py` |
| MOSS Layout JSON 預檢 | `compile.validate_moss_doc()` |
| ComfyUI workflow、`{{佔位符}}`、profile | `modules/t2c/comfy.py`（模組說明有完整規則） |
| 局部修圖 | `modules/t2c/edit.py`、`web/static/t2c/edit_modal.js` |
| 診斷、外部任務、即時同步 | `studio/doctor.py`、`studio/events.py`、`web/static/realtime.js`、`server/system_api.py` |
| 角色卡檢查 | `modules/t2c/bible_check.py` |

## 測試
`python -m pytest -q tests`。嵌字相關測試需要中文字型（`apt-get install fonts-noto-cjk`），沒有時會自動略過並說明原因。
