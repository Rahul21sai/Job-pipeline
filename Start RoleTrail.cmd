@echo off
setlocal DisableDelayedExpansion
title RoleTrail
set "JF_HOSTED=0"
set "ROLETRAIL_BROWSER_TAB=1"
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" goto launch

set "bootstrap=py -3.13"
py -3.13 -V >nul 2>&1 && goto setup
set "bootstrap=py -3.12"
py -3.12 -V >nul 2>&1 && goto setup
set "bootstrap=python"
python -V >nul 2>&1 && goto setup
echo Install Python 3.13 for Windows, then open Start RoleTrail again.
goto failed

:setup
%bootstrap% -I "tools\launch_roletrail.py" --setup
if errorlevel 1 goto failed

:launch
if exist "private\local-session.enabled" (
    ".venv\Scripts\python.exe" -I -X utf8 "tools\local_session.py" open
    if errorlevel 1 goto failed
    popd
    exit /b 0
)
".venv\Scripts\python.exe" -I "tools\launch_roletrail.py"
if errorlevel 1 goto failed
popd
exit /b 0

:failed
echo For setup and troubleshooting, see docs\desktop.md.
popd
pause
exit /b 1
