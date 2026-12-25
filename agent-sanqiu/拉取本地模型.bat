@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 拉取 jarvis-brain 本地模型
echo 会从 GitHub Release 下载公开版 GGUF（约 1.11 GB），校验后注册到本机 Ollama。
echo 最新两版仅作者自用，不提供下载；本脚本按 models.json 拉取当前公开版。
echo.
where python >nul 2>nul
if errorlevel 1 (
  echo 没找到 python，请先装 Python 3.10+ 并勾选 Add python.exe to PATH。
  pause
  exit /b 1
)
python fetch_model.py %*
echo.
pause
