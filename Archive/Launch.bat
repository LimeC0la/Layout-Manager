@echo off
:: Layout Manager Launcher
:: Place this file in C:\LayoutManager\ alongside layout_manager.py
:: Double-click to launch - no terminal window will appear.

cd /d "%~dp0"
start "" pythonw layout_manager.py