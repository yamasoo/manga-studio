"""選配元件「自動說話者」（Magi v2）的獨立環境：安裝、狀態與呼叫。

主程式維持只用 ONNX；Magi 需要 PyTorch，所以裝在 models/magi/ 底下自己的 venv，
模型與 TrOCR 處理器快取放在 models/magi/hf（HF_HOME），用 subprocess 呼叫 tools/magi_worker.py。
全部在 CPU 上跑；Magi v2 授權僅限個人、研究、非商業用途。
"""
import json
import os
import subprocess
import sys
from pathlib import Path

MODEL_REPO = "ragavsachdeva/magiv2"
EXTRA_REPOS = ("microsoft/trocr-base-printed",)  # Magi 載入時會一併讀取這個處理器設定
TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
# transformers 4.5x 起以 meta device 載入，Magi 偵測器的 ResNet 骨幹權重會被略過；固定在已知正常的版本
PIP_PACKAGES = [
    "transformers==4.44.2", "timm>=0.9,<1.1", "einops", "shapely", "pulp", "scipy",
    "numpy", "pillow", "huggingface_hub>=0.23,<1.0", "safetensors",
]
APPROX_GB = 5


class MagiError(Exception):
    pass


def root(models_dir):
    return Path(models_dir) / "magi"


def env_dir(models_dir):
    return root(models_dir) / "venv"


def hf_home(models_dir):
    return root(models_dir) / "hf"


def python_path(models_dir):
    d = env_dir(models_dir)
    return d / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def marker(models_dir):
    return root(models_dir) / "installed.json"


def _cached_in(hub):
    hub = Path(hub)
    return all((hub / ("models--" + repo.replace("/", "--"))).is_dir() for repo in (MODEL_REPO,) + EXTRA_REPOS)


def _default_hf_hub():
    """使用者原本的 Hugging Face 快取（HF_HOME 或 ~/.cache/huggingface）；以前下載過 Magi 就直接沿用。"""
    if os.environ.get("HF_HOME"):
        return Path(os.environ["HF_HOME"]) / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def model_source(models_dir):
    """'local'：models/magi/hf；'hf_cache'：使用者原本的快取；None：還沒下載。"""
    if _cached_in(hf_home(models_dir) / "hub"):
        return "local"
    if _cached_in(_default_hf_hub()):
        return "hf_cache"
    return None


def _model_cached(models_dir):
    return model_source(models_dir) is not None


def custom_python(cfg):
    """設定 magi.python：指定一個已經裝好 torch／transformers 的 python 執行檔（可省掉建環境）。"""
    raw = str(((cfg or {}).get("magi") or {}).get("python") or "").strip().strip('"')
    if not raw:
        return None
    py = Path(raw).expanduser()
    return py if py.is_file() else None


def active_python(models_dir, cfg=None):
    return custom_python(cfg) or python_path(models_dir)


def status(models_dir, cfg=None):
    custom = custom_python(cfg)
    py = custom or python_path(models_dir)
    info = {}
    if marker(models_dir).is_file():
        try:
            info = json.loads(marker(models_dir).read_text(encoding="utf-8"))
        except ValueError:
            info = {}
    env_ok = py.is_file() and (bool(custom) or bool(info))
    source = model_source(models_dir)
    return {
        "ready": env_ok and source is not None,
        "env": py.is_file(),
        "python": "custom" if custom else "venv",
        "model": source is not None,
        "model_source": source,
        "versions": {} if custom else (info.get("versions") or {}),
        "dir": str(root(models_dir)),
        "approx_gb": APPROX_GB,
    }


def child_env(models_dir):
    env = dict(os.environ)
    # 使用者原本的快取已經有模型就沿用，不再另外下載一份；否則下載到 models/magi/hf
    if model_source(models_dir) != "hf_cache":
        env["HF_HOME"] = str(hf_home(models_dir))
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.pop("PYTHONPATH", None)
    return env


def install_steps(models_dir, base_python=None):
    """安裝步驟：[(說明, 指令)]。每步都可重跑（已裝好的會很快略過）。"""
    py = str(python_path(models_dir))
    download = (
        "import sys;from huggingface_hub import snapshot_download as d;"
        "[print('下載',r,flush=True) or d(r) for r in sys.argv[1:]]"
    )
    return [
        ("建立獨立 Python 環境", [base_python or sys.executable, "-m", "venv", str(env_dir(models_dir))]),
        ("更新 pip", [py, "-m", "pip", "install", "--upgrade", "pip"]),
        ("安裝 PyTorch（CPU 版）", [py, "-m", "pip", "install", "torch", "--index-url", TORCH_INDEX]),
        ("安裝 Magi 相依套件", [py, "-m", "pip", "install", *PIP_PACKAGES]),
        ("下載 Magi v2 模型（約 2 GB）與 TrOCR 處理器", [py, "-c", download, MODEL_REPO, *EXTRA_REPOS]),
    ]


def write_marker(models_dir):
    py = str(python_path(models_dir))
    code = ("import json,torch,transformers,timm;"
            "print(json.dumps({'torch':torch.__version__,'transformers':transformers.__version__,'timm':timm.__version__}))")
    out = subprocess.run([py, "-c", code], capture_output=True, text=True, env=child_env(models_dir), timeout=300)
    if out.returncode != 0:
        raise MagiError("安裝完成但無法載入 PyTorch：%s" % (out.stderr.strip()[-400:] or out.stdout.strip()[-400:]))
    versions = json.loads(out.stdout.strip().splitlines()[-1])
    marker(models_dir).write_text(json.dumps({"versions": versions}, ensure_ascii=False), encoding="utf-8")
    return versions


def run_streaming(cmd, env=None, on_line=None, should_stop=None, cwd=None):
    """執行指令並逐行回報輸出；should_stop() 為真時中止。回傳 (returncode, 最後幾行輸出)。"""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=cwd,
                            text=True, encoding="utf-8", errors="replace", bufsize=1)
    tail = []
    try:
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            tail = (tail + [line])[-30:]
            if on_line:
                on_line(line)
            if should_stop and should_stop():
                proc.terminate()
                break
    finally:
        rc = proc.wait()
    return rc, tail


def worker_command(models_dir, job_path, root_dir, cfg=None):
    return [str(active_python(models_dir, cfg)), str(Path(root_dir) / "tools" / "magi_worker.py"),
            "--model", MODEL_REPO, "--job", str(job_path)]
