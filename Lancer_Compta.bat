@echo off
setlocal
set "APP_DIR=%~dp0"
set "COMPTA_DATA_DIR=%LOCALAPPDATA%\AssociationMusulmaneDauphinoise\ComptaSimpleAssociation\Data"
set "PYTHONNOUSERSITE=1"
if not exist "%COMPTA_DATA_DIR%" mkdir "%COMPTA_DATA_DIR%"
"%APP_DIR%python\python.exe" "%APP_DIR%app\desktop_launcher.py"
if errorlevel 1 pause
