@echo off
setlocal EnableExtensions
chcp 65001 >nul
title QQ / WeChat sticker to GIF

if "%~1"=="" goto :usage

set "PY_EXE="
set "PY_ARGS="
py -3 -c "import PIL, cryptography" >nul 2>nul
if not errorlevel 1 (
  set "PY_EXE=py"
  set "PY_ARGS=-3"
  goto :run
)
python -c "import PIL, cryptography" >nul 2>nul
if not errorlevel 1 (
  set "PY_EXE=python"
  goto :run
)
if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" (
  "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" -c "import PIL, cryptography" >nul 2>nul
  if not errorlevel 1 set "PY_EXE=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
)
if not defined PY_EXE goto :no_python

:run
"%PY_EXE%" %PY_ARGS% "%~dp0convert_to_gif.py" %*
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" echo Converter returned exit code %RC%.
pause
exit /b %RC%

:usage
echo Usage: drag a sticker folder (or image file) onto this run.bat,
echo or run it from a terminal:
echo     run.bat "C:\path\to\CustomEmotion"
echo.
echo You can also run the Python script directly:
echo     python convert_to_gif.py "C:\path\to\CustomEmotion"
pause
exit /b 1

:no_python
echo Python with Pillow and cryptography was not found. Install Python 3.9+ and run:
echo     python -m pip install -r requirements.txt
pause
exit /b 1
