@echo off
setlocal
cd /d "%~dp0"

echo ========================================================
echo   Stardew i18n Studio v2.3 - Windows EXE Builder
echo ========================================================
echo.

where py >nul 2>nul
if %errorlevel%==0 (
    set "PY=py -3"
) else (
    set "PY=python"
)

%PY% --version >nul 2>nul
if not %errorlevel%==0 (
    echo [ERROR] Python 3 not found in PATH!
    echo Install Python 3 from https://www.python.org/downloads/
    pause
    exit /b 1
)

echo [1/3] Checking PyInstaller...
%PY% -m PyInstaller --version >nul 2>nul
if not %errorlevel%==0 (
    echo Installing PyInstaller...
    %PY% -m pip install --upgrade pyinstaller
    if not %errorlevel%==0 (
        echo [ERROR] Failed to install PyInstaller.
        pause
        exit /b 1
    )
)

echo [2/3] Building portable Stardew_i18n_Studio.exe ...
set "ICON_OPT="
set "DATA_OPT="
if exist "app.ico" (
    set "ICON_OPT=--icon=app.ico"
    set "DATA_OPT=--add-data=app.ico;."
)

%PY% -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --noconsole ^
    --name "Stardew_i18n_Studio" ^
    %ICON_OPT% ^
    %DATA_OPT% ^
    stardew_i18n_tool.py

if not exist "dist\Stardew_i18n_Studio.exe" (
    echo [ERROR] Build failed! EXE was not created.
    pause
    exit /b 1
)

echo [3/3] Moving EXE to project root and cleaning build junk...
copy /Y "dist\Stardew_i18n_Studio.exe" "Stardew_i18n_Studio.exe" >nul
rmdir /S /Q "build" >nul 2>nul
rmdir /S /Q "dist" >nul 2>nul
del /Q "Stardew_i18n_Studio.spec" >nul 2>nul

echo.
echo ========================================================
echo   DONE! Ready to run: Stardew_i18n_Studio.exe
echo ========================================================
pause
