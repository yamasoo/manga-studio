# Manga Studio — ローカル統合漫画ワークベンチ（v2.0）

[繁體中文](README.md) · [English](README.en.md) · [日本語](README.ja.md)

**漫画翻訳・写植（`c2t`）**、**コマ枠検出・テンプレート抽出（`comicframe`）**、**小説の漫画化・組版（`t2c`）** を単一のローカルワークベンチ（単一 FastAPI バックエンド・単一 `.venv`・ビルド不要の `fekit` フロントエンド）に統合したツールです。

## 主な機能

1. **漫画翻訳・写植（`c2t`）**
   - 画像・フォルダ・`.zip` / `.cbz` / `.pdf` の取り込みに対応。
   - 訳文の長さ調整：原文の文字数から各文の上限を見積もってモデルに伝え、それでも長すぎる文だけ一度短くさせます（途中で切ることはありません）。設定でオフにできます。SakuraLLM には適用しません。
   - 完全オフライン処理：CTD テキスト検出 → `manga-ocr` 認識 → `llama.cpp`（Sakura）またはクラウド API 翻訳 → LaMa テキスト消去 → 縦書き／横書き写植。
   - 校正と書き出し：SVG によるドラッグ微調整、フォント切替、TSV 用語集・一括置換、OpenCC 変換、Magi v2 話者自動推定、レイヤー付き PSD・PDF・CBZ・脚本／小説形式の出力。
2. **コマ枠検出・テンプレート抽出（`comicframe`）**
   - `RT-DETRv4` モデルによる DirectML / CUDA GPU 推論、ページ単位のコマ分割、裁ち落とし・重ねコマの自動検出。
   - SVG ワイヤーフレーム上で裁ち落とし・重ねコマを微調整し、`t2c` 用のコマ割りテンプレートとしてワンクリック書き出し可能。
3. **小説の漫画化・組版（`t2c`）**
   - `.txt` / `.md` / `.docx` の章分割取込に加え、**Novel Studio（NS）** の書庫から本文・構造化ビジュアルカード・キャラ設定・挿絵を読み取り専用で無損取込可能。
   - ビジュアル設定集のセクション編集（検証ハイライト付き）と 7 段階の漫画化パイプライン（原作 → 台詞分割 → 構成 → 脚本 → ネーム → ComfyUI 画像生成 → 写植・組版）。
   - 商業漫画の裁ち落とし・全面裁ち落とし・斜めコマ・重ねコマを含む 44 種のコマ割りテンプレートを内蔵。
   - 台詞なしチェック（ページタブの「台詞なしチェック」）：台詞のないページ全体を画像認識モデルに見せて何が見えるかを答えさせ、絵コンテと比べて、動作・感情・順序が伝わっていないコマと絵の直し方を挙げます。設定の画像チェック用に指定したモデルを使い、1ページにつき2回呼び出します。報告だけで、絵コンテの変更や出力の停止はしません。
   - 絵コンテから脚本を逆生成（LLM 不要）：章タブから既存の絵コンテをもとに `script/chNNN.md` をワンクリック生成（アニメ動画取り込み時も既定で自動生成）。
   - 絵コンテの多言語翻訳と即時切替：章全体のセリフをバックグラウンドタスクでバッチ翻訳（タスクパネルに進捗表示）。原文と訳文を各要素の `i18n` に保持し、ドロップダウンで LLM 再呼び出しなしに言語を切り替え、`lang` を自動保存します。
   - 日本語かな自動フォールバックフォント：写植時にひらがな／カタカナを検出すると自動的に日本語フォント（Noto Sans CJK JP、Meiryo、Yu Gothic 等）へフォールバックし、日本語漢字の文字化け（豆腐）を防ぎます。
   - 部分修正／スマート再描画：編集モーダルで Vision LLM によるプロンプト逆生成と `denoise` 強度（`0.15–0.95`）の調整に対応。
   - トリミング余白背景とタブ間ページ同期：拡大率を `0.50×–4.00×` に拡張し、「出図」トリミング画面と「ネーム」Pan/Zoom の両方で余白背景（`white` / `blur` / `black`）を選択して組版ページに反映可能。ネーム・出図・写植の 3 タブで現在ページ（`chapter.page.<n>`）を共有し、写植タブも共通ページャー `T2C.pageNav` に統一。
4. **アニメの漫画化（動画インポート）**
   - ローカル動画と YouTube URL の取り込みに対応（`requirements-video.txt`）。キーフレーム検出・4 辺安全クロップ・字幕整形を行い、URL モードではローカル字幕ファイル選択（`tools/youtube_sub_dl.user.js` 併用でレート制限回避）に対応。
   - 1 ページ最大 **6 コマ**のスマートテンプレートローテーション（`5a`/`5b`/`5c`、`6a`/`6ab`/`6b`）に対応し、書き出し時にページ PNG と脚本を自動生成。
   - 環境診断・パッケージ導入（設定／モデル）およびデュアルチャンネル UI 自己更新機能を内蔵。

## クイックスタート（Windows）

`start.bat` をダブルクリックすると、`.venv` の作成・依存パッケージのインストール・ブラウザ起動（既定 `http://127.0.0.1:8010/`）まで自動で行います。

手動で起動する場合：
```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

> **Windows GPU アクセラレーション（推奨）**：コマ枠検出や ONNX モデルを GPU で高速化するには、`onnxruntime` の代わりに `onnxruntime-directml`（CUDA 環境では `onnxruntime-gpu`）をインストールしてください。

## 統一プロジェクト構成（`comic.json` v1）

```text
<プロジェクトフォルダ>/
├── comic.json                 # プロジェクトメタ情報（種別・開き方向・言語・画風・ComfyUI profile）
├── source/
│   ├── novel/                 # 原作小説の章ファイル（ch001.txt / .md）
│   └── pages/                 # 元漫画ページ（p001.png...、翻訳・コマ検出で読取専用共有）
├── bible/                     # モジュール共通のキャラ／場所カード、glossary.json、drafts/
├── translate/                 # 翻訳・写植の出力（ocr / mask / clean / cast / rendered）
├── frames/                    # コマ枠検出の出力（detected / overlays / templates）
├── create/                    # 小説漫画化の出力（script / storyboard / build / renders / composed）
└── .studio/                   # バックアップ（最新 30 件）とジョブ履歴（jobs/）
```

## 旧プロジェクトの読取専用無損取込

既存の **`comics2text`**、**`comic frame`**、**`text2comics`**、**Novel Studio** プロジェクトフォルダを読み取り専用で無損取込できます（元フォルダは一切変更・削除しません）。

## T2VN からの旧漫画プロジェクト移行

[text_2_visual_novel](https://github.com/yamasoo/text_2_visual_novel)（T2VN）に以前内蔵されていた漫画機能は Manga Studio へ移行されました。`tools/import_t2vn_comics.py` を使うと、T2VN 内の旧漫画プロジェクト（`<T2VN works>/<book_id>/comic/<project_id>/`）を丸ごとライブラリへコピーできます：

```powershell
# Manga Studio フォルダで実行（第1引数は T2VN の works フォルダ）
.venv\Scripts\python.exe tools\import_t2vn_comics.py "<T2VN フォルダ>\works" --dry-run   # 事前確認のみ
.venv\Scripts\python.exe tools\import_t2vn_comics.py "<T2VN フォルダ>\works"             # 本番コピー
.venv\Scripts\python.exe tools\import_t2vn_comics.py "<T2VN フォルダ>\works" --book <book_id>   # 1作品のみ
```

- **完全コピー**：ネーム・生成画像・選定画像（`picks/`）・写植（`letters/`）・`plan/`・`scenes/`・独自テンプレート・`project.yaml`・`settings.json` をそのまま引き継ぎます。
- **読取専用・再実行可能**：T2VN 側のデータは一切変更・削除せず、移行済みプロジェクトは自動でスキップします。

## テスト実行

```powershell
.venv\Scripts\python.exe -m pytest tests -q
```
