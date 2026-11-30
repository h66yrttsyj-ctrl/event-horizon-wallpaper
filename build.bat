@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python launcher "py" was not found. Install Python 3.10+ 64-bit first.
  pause
  exit /b 1
)
py -m pip install --upgrade pyinstaller numpy pillow glfw moderngl
if errorlevel 1 goto :error
py -m PyInstaller --noconfirm --clean --onefile --windowed --name EventHorizon ^
  --icon assets\icon.ico --add-data "assets;assets" --version-file version_info.txt ^
  --hidden-import live_wallpaper --collect-all glfw --collect-all moderngl ^
  --collect-all glcontext app.py
if errorlevel 1 goto :error
echo.
echo Built: dist\EventHorizon.exe
pause
exit /b 0
:error
echo.
echo Build failed.
pause
exit /b 1
