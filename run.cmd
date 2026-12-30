@echo off
cd /d "%~dp0"
if "%~1"=="" (
    echo Drag an MP4 onto run.cmd to compress it.
) else (
    python shrink.py "%~1"
)
pause
