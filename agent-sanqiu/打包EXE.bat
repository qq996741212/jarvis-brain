@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title 三秋 打包EXE
echo ===== 三秋 打包 EXE =====
echo 当前目录: %CD%
echo.

rem 打包前先关掉正在运行的三秋，否则 dist 里的文件被占用会失败
taskkill /im "三秋.exe" /f >nul 2>nul
taskkill /im "三秋-1.0.0.exe" /f >nul 2>nul

where node >nul 2>nul
if errorlevel 1 (
  echo [1/4] 没找到 Node.js，下载便携版 Node 22...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$u='https://nodejs.org/dist/v22.14.0/node-v22.14.0-win-x64.zip'; $z=Join-Path $env:TEMP 'node22.zip'; $d=Join-Path $env:TEMP 'node22'; if(-not (Test-Path $d)){ Invoke-WebRequest $u -OutFile $z; Expand-Archive $z $d -Force }"
  if errorlevel 1 (
    echo [错误] Node 下载失败，请手动安装 nodejs.org 的 LTS 版
    pause
    exit /b 1
  )
  for /d %%D in ("%TEMP%\node22\node-v22*") do set "PATH=%%~fD;!PATH!"
) else (
  for /f "delims=" %%v in ('node --version') do echo [1/4] Node %%v
)

echo [2/4] 安装依赖（第一次要下 Electron，可能几分钟）...
call npm install --no-audit --no-fund
if errorlevel 1 (
  echo [错误] npm install 失败，检查网络
  pause
  exit /b 1
)

echo [3/4] 打包 portable EXE...
call npm run dist
if errorlevel 1 (
  echo [错误] 打包失败，错误信息见上方
  pause
  exit /b 1
)

echo [4/4] 完成，产物在 dist 目录：
dir /b dist\*.exe
echo.
echo 双击 dist 里的 exe 就能用（或桌面上的「三秋」快捷方式）。
pause
