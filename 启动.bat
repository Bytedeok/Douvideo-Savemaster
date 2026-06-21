@echo off
chcp 65001 >nul
title 逗音无水印下载

cd /d "%~dp0"

echo 正在启动服务，请稍候...

REM 监听 0.0.0.0 让局域网内的手机也能访问
start "" /b cmd /c "uvicorn main:app --host 0.0.0.0 --port 8000 > server.log 2>&1"

timeout /t 2 /nobreak >nul

REM 获取本机局域网 IP
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /i "IPv4" ^| findstr /v "127.0.0.1"') do (
    set IP=%%a
    goto :found
)
:found
set IP=%IP: =%

echo.
echo ================================================
echo   电脑浏览器访问：http://localhost:8000
echo   手机浏览器访问：http://%IP%:8000
echo   （手机需和电脑连同一个 WiFi）
echo ================================================
echo.
echo   关闭此窗口即可停止服务
echo.

start "" "http://localhost:8000"

pause
taskkill /f /im python.exe /t >nul 2>&1
