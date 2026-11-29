@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "VENV_PY=.venv\Scripts\python.exe"

rem ── manga-studio 一鍵啟動：找 Python → 建 .venv → 安裝缺少的套件 → 開啟工作台 ──
rem 參數：--with-pdf 一併安裝 PDF 匯入支援；--reinstall 重裝套件；--port 8020、--no-open 會轉給 run.py

if not exist "%VENV_PY%" goto create_venv
"%VENV_PY%" -c "import sys" >nul 2>&1
if not errorlevel 1 goto run
echo ！ 專案的 .venv 無法執行（可能原本的 Python 被移除或升級），改名成 .venv.broken 後重建。
if exist ".venv.broken" rmdir /s /q ".venv.broken"
move ".venv" ".venv.broken" >nul
if exist ".venv" goto venv_fail

:create_venv
call :find_python
if not defined BASE_PY goto no_python
echo ● 用 %BASE_PY% 建立專案專用的 Python 環境（.venv）…
%BASE_PY% -m venv .venv
if errorlevel 1 goto venv_fail
if not exist "%VENV_PY%" goto venv_fail

:run
"%VENV_PY%" tools\bootstrap.py %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo 啟動沒有成功，請看上面的訊息。
  pause
)
exit /b %RC%

:find_python
set "BASE_PY="
rem 優先用 Python 啟動器 py 挑 3.12 → 3.13 → 3.11 → 3.10（太新的版本有些套件還沒有）
for %%V in (3.12 3.13 3.11 3.10) do (
  if not defined BASE_PY (
    py -%%V -c "import sys" >nul 2>&1 && set "BASE_PY=py -%%V"
  )
)
if defined BASE_PY exit /b 0
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "BASE_PY=py -3"
if defined BASE_PY exit /b 0
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "BASE_PY=python"
exit /b 0

:no_python
echo.
echo ✗ 找不到 Python 3.10 以上的版本。
echo.
echo   安裝方式（擇一）：
echo   1. 在「命令提示字元」執行：  winget install -e --id Python.Python.3.12
echo   2. 到 https://www.python.org/downloads/ 下載 Python 3.12，
echo      安裝時記得勾選「Add python.exe to PATH」。
echo.
echo   裝好後關掉這個視窗，再重新執行 start.bat。
echo.
pause
exit /b 1

:venv_fail
echo.
echo ✗ 建立 .venv 失敗。請確認專案資料夾可以寫入（不要放在需要系統管理員權限的位置），
echo   刪除 .venv 資料夾後再執行一次 start.bat。
echo.
pause
exit /b 1
