@echo off
setlocal EnableExtensions
chcp 65001 >nul

set "PY_EXE="
set "PYW_EXE="
set "PY_ARGS="

py -3 -c "import PIL, tkinter, cryptography" >nul 2>nul
if not errorlevel 1 (
  set "PY_EXE=py"
  set "PY_ARGS=-3"
  where pyw >nul 2>nul
  if not errorlevel 1 set "PYW_EXE=pyw"
  goto :launch
)
python -c "import PIL, tkinter, cryptography" >nul 2>nul
if not errorlevel 1 (
  set "PY_EXE=python"
  where pythonw >nul 2>nul
  if not errorlevel 1 set "PYW_EXE=pythonw"
  goto :launch
)
if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" (
  "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" -c "import PIL, tkinter, cryptography" >nul 2>nul
  if not errorlevel 1 (
    set "PY_EXE=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
    if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe" set "PYW_EXE=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe"
    goto :launch
  )
)
echo Python with Pillow, cryptography and tkinter was not found. Install Python 3.9+ and run:
echo     python -m pip install -r requirements.txt
pause
exit /b 1

:launch
if defined PYW_EXE (
  start "" "%PYW_EXE%" %PY_ARGS% "%~dp0sticker_gif_gui.py" %*
) else (
  start "" "%PY_EXE%" %PY_ARGS% "%~dp0sticker_gif_gui.py" %*
)
exit /b 0
