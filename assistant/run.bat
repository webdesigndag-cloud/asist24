@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PY=C:\Users\user\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"

echo Запуск ассистента...
"%PY%" app.py %*
if errorlevel 1 (
  echo.
  echo Сервер завершился с ошибкой. Скопируйте текст выше.
  pause
)
