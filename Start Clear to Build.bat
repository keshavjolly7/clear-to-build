@echo off
cd /d "%~dp0"
title Clear to Build
python -m ctb.server --open
if errorlevel 1 pause
