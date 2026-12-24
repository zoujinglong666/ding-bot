@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================
echo   DingTalk AI Bot - restart launcher
echo ============================================

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] python not found in PATH
    pause
    exit /b 1
)

rem Kill existing app.runtime.reply_bot instances before starting:
rem two instances subscribe to the same event stream and reply twice
rem (see docs/PITFALLS.md pitfall 28). reply_bot.lock is released by OS.
echo [INFO] Stopping old service...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$procs = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('python.exe','pythonw.exe') -and $_.CommandLine -like '*-m app.runtime.reply_bot*' }); foreach ($p in $procs) { Write-Host ('[INFO] Killed old PID=' + $p.ProcessId); Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }; $left = @(); for ($i=0; $i -lt 10; $i++) { $left = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('python.exe','pythonw.exe') -and $_.CommandLine -like '*-m app.runtime.reply_bot*' }); if (-not $left) { break }; Start-Sleep -Milliseconds 500 }; if ($left) { Write-Host '[ERROR] old service still running'; exit 1 }"
if errorlevel 1 (
    echo [ERROR] failed to stop old service, aborting
    pause
    exit /b 1
)
if not defined NO_PROXY set "NO_PROXY=localhost,127.0.0.1"

echo [INFO] Starting bot, press Ctrl+C to stop...
echo.
python -X utf8 -u -m app.runtime.reply_bot

echo.
echo [INFO] Service exited (code %errorlevel%)
pause
