@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "POWERSHELL_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%POWERSHELL_EXE%" (
    echo Windows PowerShell est introuvable : "%POWERSHELL_EXE%"
    pause
    exit /b 1
)
"%POWERSHELL_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%install.ps1" -Payload "%SCRIPT_DIR%ComptaPostgreSQL.zip"
set "INSTALL_EXIT_CODE=%ERRORLEVEL%"
if not "%INSTALL_EXIT_CODE%"=="0" (
    echo.
    echo Echec de l'installation. Relevez le message d'erreur ci-dessus.
    pause
)
exit /b %INSTALL_EXIT_CODE%
