@echo off
rem Double-click to update, or point Windows Task Scheduler at this file.
cd /d "%~dp0"
set PY=python
if exist "..\.venv\Scripts\python.exe" set PY=..\.venv\Scripts\python.exe
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
if not exist data mkdir data
"%PY%" update_games.py %* >> data\update.log 2>&1
