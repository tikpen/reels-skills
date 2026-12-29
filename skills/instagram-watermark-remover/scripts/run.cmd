@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "pythonExe=%IG_PYTHON%"
if defined pythonExe if exist "%pythonExe%" goto run
set "pythonExe=%USERPROFILE%\.venvs\ig-reels\Scripts\python.exe"
if exist "%pythonExe%" goto run
set "pythonExe=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%pythonExe%" goto run
set "pythonExe="
for %%P in (py.exe) do set "pythonExe=%%~$PATH:P"
if defined pythonExe goto pylauncher
for %%P in (python.exe) do set "pythonExe=%%~$PATH:P"
if defined pythonExe goto run
echo Python 3 was not found. Install Python from https://www.python.org/downloads/windows/ and try again.
exit /b 2

:pylauncher
"%pythonExe%" -3 -I -B -X utf8 "%~dp0launch.py" %*
exit /b %errorlevel%

:run
"%pythonExe%" -I -B -X utf8 "%~dp0launch.py" %*
exit /b %errorlevel%
