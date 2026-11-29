#!/usr/bin/env sh
# manga-studio 一鍵啟動（macOS／Linux）：建 .venv → 安裝缺少的套件 → 開啟工作台。參數同 start.bat。
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c "import sys" >/dev/null 2>&1; then
  for py in python3.12 python3.13 python3.11 python3.10 python3; do
    if command -v "$py" >/dev/null 2>&1 && "$py" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"; then
      echo "● 用 $py 建立 .venv…"
      rm -rf .venv
      "$py" -m venv .venv
      break
    fi
  done
fi
if [ ! -x .venv/bin/python ]; then
  echo "✗ 找不到 Python 3.10 以上的版本，請先安裝 Python 3.12。"
  exit 1
fi
exec .venv/bin/python tools/bootstrap.py "$@"
