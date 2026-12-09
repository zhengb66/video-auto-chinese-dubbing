@echo off
cd /d "%~dp0"
"%~dp0runtime\python\python.exe" "%~dp0app\diagnose.py"
echo.
pause
