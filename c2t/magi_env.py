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


def _model_cached(models_dir):
    hub = hf_home(models_dir) / "hub"
    return all((hub / ("models--" + repo.replace("/", "--"))).is_dir() for repo in (MODEL_REPO,) + EXTRA_REPOS)


def status(models_dir):
    py = python_path(models_dir)
    info = {}
    if marker(models_dir).is_file():
        try:
            info = json.loads(marker(models_dir).read_text(encoding="utf-8"))
        except ValueError:
            info = {}
    ready = py.is_file() and _model_cached(models_dir) and bool(info)
    return {
        "ready": ready,
        "env": py.is_file(),
        "model": _model_cached(models_dir),
        "versions": info.get("versions") or {},
        "dir": str(root(models_dir)),
        "approx_gb": APPROX_GB,
    }


def child_env(models_dir):
    env = dict(os.environ)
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


def worker_command(models_dir, job_path, root_dir):
    return [str(python_path(models_dir)), str(Path(root_dir) / "tools" / "magi_worker.py"),
            "--model", MODEL_REPO, "--job", str(job_path)]
