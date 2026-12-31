@echo off
setlocal
cd /d "%~dp0"

rem Installs the pinned dependencies into .venv. Requires Python 3.11, 3.12 or 3.13.
if exist ".venv\Scripts\python.exe" goto install

for %%V in (3.12 3.13 3.11) do (
    py -%%V -c "pass" >nul 2>&1 && py -%%V -m venv .venv && goto install
)
python -c "import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,13) else 1)" >nul 2>&1 && python -m venv .venv && goto install
echo [ERROR] No Python 3.11-3.13 could create a virtual environment.
echo         Install or repair one, for example: winget install Python.Python.3.12
exit /b 1

:install
".venv\Scripts\python.exe" -m pip install --require-hashes -r requirements.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 goto failed

echo.
echo Installed. Usage:  .venv\Scripts\python.exe -m osiptel run rucs\your_file.csv
exit /b 0

:failed
echo [ERROR] Installation failed.
exit /b 1
