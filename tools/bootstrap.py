"""manga-studio 啟動前檢查：由 start.bat（或 start.sh）用 .venv 裡的 Python 呼叫。

1. 確認 Python 版本與相依套件；requirements.txt 改過、或有套件匯入失敗才執行 pip install，
   已經裝好就直接略過（第二次起幾乎不花時間）。
2. 選配套件只在要求時安裝：--with-pdf（直接匯入 PDF 漫畫用的 pypdfium2）。
3. 檢查完成後啟動工作台（python run.py），其餘參數原樣轉給 run.py，例如 --port 8020、--no-open。

自己的參數：
    --with-pdf      一併安裝 PDF 匯入支援
    --reinstall     不管記錄，重新安裝一次相依套件
    --skip-install  完全不檢查套件（離線時用）
    --check         只檢查、不啟動
"""
import hashlib
import importlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQ = ROOT / "requirements.txt"
STAMP = Path(sys.prefix) / "manga-studio-deps.txt"
MIN_PY = (3, 10)
# 匯入名稱 → 用途（任何一個匯入失敗就重新安裝）
CORE_IMPORTS = {
    "fastapi": "網頁伺服器", "uvicorn": "網頁伺服器", "PIL": "圖片處理", "numpy": "數值運算",
    "onnxruntime": "本機辨識模型", "cv2": "圖片處理（OpenCV）", "opencc": "繁簡轉換",
    "keyring": "API 金鑰保管", "httpx": "連線翻譯服務",
}
EXTRAS = {"pdf": (["pypdfium2>=4.30"], "pypdfium2", "直接匯入 PDF 漫畫")}
OWN_FLAGS = {"--with-pdf", "--reinstall", "--skip-install", "--check"}


def say(msg=""):
    print(msg, flush=True)


def in_venv():
    return sys.prefix != getattr(sys, "base_prefix", sys.prefix)


def wanted_hash(extras):
    h = hashlib.sha256(REQ.read_bytes())
    h.update(("|%d.%d|" % sys.version_info[:2]).encode())
    h.update(",".join(sorted(extras)).encode())
    return h.hexdigest()


def stamp_extras():
    if not STAMP.is_file():
        return set()
    lines = STAMP.read_text(encoding="utf-8").splitlines()
    return {x for x in (lines[1] if len(lines) > 1 else "").split(",") if x}


def missing_imports(names):
    bad = []
    for name in names:
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 — 任何匯入錯誤都當作沒裝好
            bad.append(name)
    return bad


def pip(args):
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *args]
    say("  > pip install " + " ".join(args))
    return subprocess.call(cmd, cwd=str(ROOT))


def ensure_deps(extras, reinstall=False):
    extras = set(extras) | stamp_extras()          # 裝過的選配套件之後照樣保留檢查
    want = wanted_hash(extras)
    have = STAMP.read_text(encoding="utf-8").splitlines()[0] if STAMP.is_file() else ""
    need = [n for n in CORE_IMPORTS]
    need += [EXTRAS[e][1] for e in extras]
    bad = missing_imports(need)
    if have == want and not bad and not reinstall:
        say("✓ 相依套件已安裝，略過")
        return True
    bad_core = [n for n in bad if n in CORE_IMPORTS]
    if bad_core and have:
        say("！ 這些套件無法載入，重新安裝：%s" % "、".join("%s（%s）" % (n, CORE_IMPORTS[n]) for n in bad_core))
    elif not have:
        say("● 第一次啟動：安裝相依套件（約 300 MB，需要幾分鐘，只要做一次）…")
    elif have != want and not bad:
        say("● requirements.txt 有更新，同步安裝相依套件…")
    if pip(["--upgrade", "pip"]) != 0:
        say("！ pip 更新失敗，繼續用目前版本安裝")
    if pip(["-r", str(REQ)]) != 0:
        return fail_install()
    for e in sorted(extras):
        pkgs, _mod, label = EXTRAS[e]
        say("● 安裝選配：%s" % label)
        if pip(pkgs) != 0:
            return fail_install()
    importlib.invalidate_caches()
    bad = missing_imports(need)
    if bad:
        say("✗ 安裝完仍無法載入：%s" % "、".join(bad))
        return fail_install()
    STAMP.write_text(want + "\n" + ",".join(sorted(extras)) + "\n", encoding="utf-8")
    say("✓ 相依套件安裝完成")
    return True


def fail_install():
    say("")
    say("✗ 套件安裝失敗。常見原因：")
    say("  1. 沒有網路，或公司網路需要設定 Proxy（可先設定環境變數 HTTPS_PROXY 再重跑）。")
    say("  2. Python 版本太新，部分套件（例如 onnxruntime）還沒有對應版本：請改裝 Python 3.12，")
    say("     刪除專案裡的 .venv 資料夾後重新執行 start.bat。")
    say("  3. 防毒軟體攔截：把專案資料夾加入例外後重試。")
    say("  修好後再執行一次即可，已經裝好的部分會略過。")
    return False


def notes():
    cfg = ROOT / "config.json"
    if not cfg.is_file():
        say("・ 還沒有 config.json：第一次會用 config.example.json 的預設值，在「設定」頁按儲存後就會建立。")
    models = ROOT / "models"
    if not models.is_dir() or not any(models.glob("*.onnx")):
        say("・ 還沒下載本機模型：開啟後到「設定」頁按「一鍵下載全部本機模型」。")


def main(argv):
    own = [a for a in argv if a in OWN_FLAGS]
    rest = [a for a in argv if a not in OWN_FLAGS]
    say("manga-studio 啟動檢查（Python %d.%d.%d）" % sys.version_info[:3])
    if sys.version_info < MIN_PY:
        say("✗ 需要 Python %d.%d 以上，目前是 %d.%d。" % (MIN_PY + sys.version_info[:2]))
        return 1
    if not in_venv():
        say("！ 目前不是在專案的 .venv 裡執行，套件會裝進這個 Python：%s" % sys.executable)
    if "--skip-install" not in own:
        extras = {"pdf"} if "--with-pdf" in own else set()
        if not ensure_deps(extras, reinstall="--reinstall" in own):
            return 1
    notes()
    if "--check" in own:
        say("✓ 檢查完成（--check：不啟動）")
        return 0
    say("")
    return subprocess.call([sys.executable, str(ROOT / "run.py"), *rest], cwd=str(ROOT))


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(0)
