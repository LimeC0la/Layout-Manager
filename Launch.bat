@echo off
:: Layout Manager Launcher
:: Place this file in C:\LayoutManager\ alongside layout_manager.py
:: Double-click to launch - no terminal window will appear.

cd /d "%~dp0"

where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw layout_manager.py
    exit /b 0
)

where pyw >nul 2>&1
if %errorlevel%==0 (
    start "" pyw layout_manager.py
    exit /b 0
)

if exist "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" (
    start "" "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe" layout_manager.py
    exit /b 0
)

echo Python (pythonw) was not found. Please install Python 3 or reopen File Explorer.
pause