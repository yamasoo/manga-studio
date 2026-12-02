@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Comic Studio
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1

rem NOTE: keep this file pure ASCII with CRLF line endings.
set "VENV=%~dp0.venv"

if not exist "%VENV%\Scripts\python.exe" (
  echo [Comic Studio] Creating virtualenv: %VENV%
  where py >nul 2>nul && (py -3 -m venv "%VENV%") || (python -m venv "%VENV%")
  if not exist "%VENV%\Scripts\python.exe" (
    echo [ERROR] Python 3.10+ not found. Please install Python first.
    pause
    exit /b 1
  )
  "%VENV%\Scripts\python.exe" -m pip install --upgrade pip >nul
)

set "STAMP=%VENV%\requirements.installed"
fc /b requirements.txt "%STAMP%" >nul 2>nul
if errorlevel 1 (
  echo [Comic Studio] Installing requirements...
  "%VENV%\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo [ERROR] Package install failed. Check your network and try again.
    pause
    exit /b 1
  )
  copy /y requirements.txt "%STAMP%" >nul
)

"%VENV%\Scripts\python.exe" run.py %*
if errorlevel 1 pause
