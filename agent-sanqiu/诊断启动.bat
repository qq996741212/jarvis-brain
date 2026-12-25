@echo off
chcp 936 >nul
cd /d "%~dp0"
title 三秋 诊断启动
echo ===== 三秋 诊断启动 =====
echo 当前目录: %CD%
echo.
echo [1] Node:
where node 2>nul || echo   没找到 node（打包或 npm start 需要 Node）
node --version 2>nul
echo.
echo [2] Python:
where python 2>nul || echo   没找到 python
py -3 --version 2>nul
python --version 2>nul
echo   提示: 找不到时可以用 set SANQIU_PYTHON=完整路径 指定
echo.
echo [3] 文件:
dir /b
echo.
echo [4] 依赖:
if exist node_modules\electron (
  echo   electron 已装
) else (
  echo   electron 没装，先双击 打包EXE.bat 或运行 npm install
  pause
  exit /b 1
)
echo.
echo [5] 启动 electron 开发模式（关掉这个黑窗口也会关掉三秋）:
call npx electron .
echo electron 退出码: %ERRORLEVEL%
echo.
echo 日志: %APPDATA%\Sanqiu\sanqiu.log
type "%APPDATA%\Sanqiu\sanqiu.log" 2>nul
pause
