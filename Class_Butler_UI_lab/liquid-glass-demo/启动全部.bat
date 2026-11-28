@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PY=D:\tools\python.exe"
set "BACKEND_DIR=..\Class_Butler-main\server"
set "DJANGO_SETTINGS_MODULE=config.settings"
set "DJANGO_DEBUG=1"
set "ALLOWED_HOSTS=127.0.0.1,localhost"
set "DATABASE_URL=sqlite:%~dp0..\ui_demo.sqlite3"
set "CLASS_DEMO_ACCOUNT_FILE=%~dp0..\演示账号.txt"

echo ============================================
echo  班务助手 · 液态玻璃独立演示  一键启动
echo ============================================

rem ---------- 1. 原业务后端 8010 ----------
netstat -ano | findstr /r /c:":8010 .*LISTENING" >nul
if errorlevel 1 (
  echo [1/3] 启动原业务后端与后台提醒 127.0.0.1:8010 ...
  pushd "%BACKEND_DIR%"
  start "班务助手后端 8010" /min "%PY%" manage.py runserver 127.0.0.1:8010 --noreload
  start "班务助手后台提醒 8010" /min "%PY%" manage.py run_web_reminders
  popd
  timeout /t 5 /nobreak >nul
) else (
  echo [1/3] 后端 8010 已在运行，跳过
)

rem ---------- 2. 演示查看器 8020 ----------
netstat -ano | findstr /r /c:":8020 .*LISTENING" >nul
if errorlevel 1 (
  echo [2/3] 启动液态玻璃演示查看器 127.0.0.1:8020 ...
  start "" /b "%PY%" server.py
  timeout /t 3 /nobreak >nul
) else (
  echo [2/3] 查看器 8020 已在运行，跳过
)

rem ---------- 3. 打开浏览器 ----------
echo [3/3] 打开演示页 http://127.0.0.1:8020/__demo__/
start "" "http://127.0.0.1:8020/__demo__/"

echo.
echo 已启动。演示页顶部可切换「演示角色 / 桌面·手机 / 装饰动效」。
echo 关闭演示：结束名为「班务助手后端 8010」的窗口，以及本窗口的 python server.py。
pause
