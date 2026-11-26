@echo off
setlocal
title Martin the Cat
cd /d "%~dp0"

set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (python --version >nul 2>&1 && set "PY=python")
if not defined PY goto nopython

%PY% -c "import PySide6, anthropic, docx, openpyxl, pptx, pypdf, PIL" >nul 2>&1
if not errorlevel 1 goto run
echo Installing PySide6, anthropic and the Office file libraries (first run only)...
%PY% -m pip install --user --disable-pip-version-check -r requirements.txt
if errorlevel 1 %PY% -m pip install --disable-pip-version-check -r requirements.txt

:run
echo Starting Martin the Cat. Keep this window open - closing it quits the cat.
%PY% "%~dp0martin_the_cat.py"
if errorlevel 1 pause
exit /b 0

:nopython
echo.
echo Python 3 isn't installed (or isn't on PATH).
echo Install it from https://www.python.org/downloads/ - tick "Add python.exe to PATH" -
echo then double-click this file again.
echo.
pause
exit /b 1
