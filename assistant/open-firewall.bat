@echo off
chcp 65001 >nul
echo Добавляю правило брандмауэра для порта 8765 (телефон должен быть в той же Wi-Fi сети).
echo Требуются права администратора: закройте это окно и запустите файл правой кнопкой -> "Запуск от имени администратора".
echo.
netsh advfirewall firewall delete rule name="Assistant PWA 8765" >nul 2>&1
netsh advfirewall firewall add rule name="Assistant PWA 8765" dir=in action=allow protocol=TCP localport=8765
if errorlevel 1 (
  echo.
  echo Не удалось. Запустите файл от имени администратора.
) else (
  echo.
  echo Готово: порт 8765 открыт для входящих подключений.
)
pause
