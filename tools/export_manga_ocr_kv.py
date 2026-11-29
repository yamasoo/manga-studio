"""一次性工具：從官方 kha-white/manga-ocr-base 匯出帶 KV cache 的 manga-ocr 解碼器。

產物：models/manga_ocr_decoder_merged.onnx（約 120 MB）。放進 models/ 後，OCR 會自動改用它；
刪掉就回到原本的解碼器。

這一步需要 PyTorch 與 Optimum，但只在匯出時用一次。建議開一個獨立的虛擬環境，
不要裝進 manga-studio 本身的 .venv（主程式維持免 PyTorch）：

    python -m venv .venv-export
    .venv-export\\Scripts\\pip install optimum-onnx onnxruntime    （舊版 optimum 用 "optimum[exporters]"）
    .venv-export\\Scripts\\python tools\\export_manga_ocr_kv.py

用法：python tools/export_manga_ocr_kv.py [--model kha-white/manga-ocr-base] [--models-dir models]
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET_NAME = "manga_ocr_decoder_merged.onnx"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="kha-white/manga-ocr-base")
    ap.add_argument("--models-dir", default=str(ROOT / "models"))
    args = ap.parse_args()

    out_dir = Path(tempfile.mkdtemp(prefix="manga_ocr_kv_"))
    cmd = [
        sys.executable, "-m", "optimum.exporters.onnx",
        "--model", args.model,
        "--task", "image-to-text-with-past",
        str(out_dir),
    ]
    print("執行：", " ".join(cmd))
    try:
        subprocess.run(cmd, check=True)
    except (subprocess.CalledProcessError, FileNotFoundError) as err:
        raise SystemExit("匯出失敗：%s（請確認已在這個環境安裝 optimum-onnx 與 torch）" % err)

    merged = out_dir / "decoder_model_merged.onnx"
    if not merged.is_file():
        found = ", ".join(sorted(p.name for p in out_dir.glob("*.onnx")))
        raise SystemExit("找不到 decoder_model_merged.onnx，匯出結果只有：%s" % found)
    dst_dir = Path(args.models_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / TARGET_NAME
    shutil.copy2(merged, dst)
    data = merged.with_name(merged.name + "_data")
    if data.is_file():  # 超過 2 GB 才會拆外部權重檔，manga-ocr 解碼器通常不會
        shutil.copy2(data, dst.with_name(dst.name + "_data"))
    shutil.rmtree(out_dir, ignore_errors=True)
    print("完成：%s（%.1f MB）" % (dst, dst.stat().st_size / 1048576))
    print("下一步可執行 python tools/bench_ocr.py <作品ID> 比較速度與結果是否一致。")


if __name__ == "__main__":
    main()
