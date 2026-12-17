@echo off
setlocal
cd /d "%~dp0"
call "%~dp0start.bat" --page esp --esp-target C5 %*
