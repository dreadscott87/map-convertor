@echo off
cd /d "%~dp0"
py -3 -m unreal2unity.gui %*
if errorlevel 1 (
  echo Install Python 3.12 from python.org with Tcl/Tk and the Python launcher.
  pause
)
