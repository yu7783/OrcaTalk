@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_llm.ps1" -ModelPath "%~1"
if errorlevel 1 pause
