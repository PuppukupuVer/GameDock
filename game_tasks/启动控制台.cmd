@echo off
setlocal
cd /d "%~dp0"
if defined GAMEDOCK_PYTHONW set "PY=%GAMEDOCK_PYTHONW%"
if not exist "%PY%" set "PY=pythonw.exe"
start "" "%PY%" "%~dp0panel.py"
