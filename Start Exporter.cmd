@echo off
setlocal EnableExtensions DisableDelayedExpansion
title MonkeyC Multicore Exporter - Setup
set "MODE="
if /i "%~1"=="--check" set "MODE=--check"
if not exist "%~dp0check_setup.py" (
    echo Missing check_setup.py. Extract the entire ZIP into one folder.
    goto failed
)
echo Checking Python, Tk, Java and the Connect IQ SDK...
set "PYTHON="
py.exe -3 -I -B -c "import sys,tkinter;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>&1
if not errorlevel 1 set "PYTHON=py.exe -3"
if defined PYTHON goto ready
python.exe -I -B -c "import sys,tkinter;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>&1
if not errorlevel 1 set "PYTHON=python.exe"
if defined PYTHON goto ready
echo Python 3.10 or later with Tcl/Tk is required.
echo Install from https://www.python.org/downloads/windows/
echo Enable Tcl/Tk and the Python launcher or add Python to PATH.
goto failed

:ready
%PYTHON% -I -B "%~dp0check_setup.py" %MODE%
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
if not defined MODE pause
exit /b 1
