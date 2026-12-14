@echo off
cd /d "%~dp0"
py -3 -m venv .venv-win || goto failed
set "PY=.venv-win\Scripts\python.exe"
"%PY%" -c "import tkinter" || goto failed
"%PY%" -m pip install "pyinstaller>=6.10,<7" || goto failed
"%PY%" -m PyInstaller --clean --noconfirm --onefile --windowed --noupx --name Unreal2Unity --paths . --add-data "unity/*.cs:unity" packaging\launcher.py || goto failed
echo Built "%CD%\dist\Unreal2Unity.exe"
pause
exit /b 0
:failed
echo Build failed. Check the error above.
pause
exit /b 1
