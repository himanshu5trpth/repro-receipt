@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
python "%SCRIPT_DIR%repro-receipt\scripts\repro.py" %*
exit /b %ERRORLEVEL%
