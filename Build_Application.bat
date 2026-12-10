@echo off
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (set "PY=python") else (set "PY=py -3")
%PY% -m venv .buildenv
if errorlevel 1 goto fail
.buildenv\Scripts\python.exe -m pip install PySide6 pyinstaller
if errorlevel 1 goto fail
.buildenv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --windowed --name CacheSimulator --icon cache.ico cache_simulator.py
if errorlevel 1 goto fail
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([IO.Path]::Combine([Environment]::GetFolderPath('Desktop'),'Cache Simulator.lnk')); $s.TargetPath=(Join-Path (Get-Location) 'dist\CacheSimulator.exe'); $s.WorkingDirectory=(Join-Path (Get-Location) 'dist'); $s.Save()"
echo Application created in dist\CacheSimulator.exe
pause
exit /b 0
:fail
echo Build failed. Check the error above and ensure Python is installed.
pause
exit /b 1
