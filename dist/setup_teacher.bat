@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

echo ============================================================
echo     Подготовка ПК преподавателя для WebMonitor
echo ============================================================
echo.

:: 1. Проверка прав администратора (нужны только для брандмауэра и проверки службы PostgreSQL)
net session >nul 2>&1
if errorlevel 1 (
    echo [ИНФО] Для настройки брандмауэра нужны права администратора.
    echo        Запрашиваем запуск от имени администратора...
    if "%~1"=="" (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" >nul 2>&1
    ) else (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs" >nul 2>&1
    )
    if errorlevel 1 (
        echo.
        echo [ВНИМАНИЕ] Нажмите правой кнопкой мыши по setup_teacher.bat
        echo            и выберите "Запуск от имени администратора".
        pause
    )
    exit /b 0
)

:: 2. Проверка службы PostgreSQL (ничего не удаляет и не перенастраивает)
echo [1/4] Проверка службы PostgreSQL...
set "PG_SVC="
for /f "tokens=2 delims=:" %%A in ('sc query type^= service state^= all ^| findstr /I "SERVICE_NAME:.*postgres"') do (
    set "PG_SVC=%%A"
)
if defined PG_SVC (
    set "PG_SVC=!PG_SVC: =!"
    sc query "!PG_SVC!" | findstr /I "RUNNING" >nul 2>&1
    if errorlevel 1 (
        echo       Найдена служба !PG_SVC!, сейчас остановлена. Пробуем запустить...
        net start "!PG_SVC!" >nul 2>&1
        if errorlevel 1 (
            echo       [ВНИМАНИЕ] Не удалось автоматически запустить !PG_SVC!. Запустите её вручную в services.msc.
        ) else (
            echo       [OK] Служба !PG_SVC! успешно запущена.
        )
    ) else (
        echo       [OK] Служба !PG_SVC! уже работает.
    )
) else (
    echo       [ВНИМАНИЕ] Служба PostgreSQL не найдена на этом ПК.
    echo                  Если БД расположена на другом сервере — это нормально.
)
echo.

:: 3. Выбор порта для локальной сети
set "SERVER_PORT=%~1"
if "%SERVER_PORT%"=="" (
    set /p SERVER_PORT="Введите порт сервера WebMonitor (Enter = 8000): "
)
if "%SERVER_PORT%"=="" set "SERVER_PORT=8000"

:: Проверка, что порт — число
set /a "CHECK_PORT=%SERVER_PORT%" 2>nul
if not "%CHECK_PORT%"=="%SERVER_PORT%" (
    echo [ОШИБКА] Порт должен быть числом (например, 8000 или 8001).
    pause
    exit /b 1
)
if %CHECK_PORT% LSS 1 (
    echo [ОШИБКА] Порт должен быть в диапазоне 1..65535.
    pause
    exit /b 1
)
if %CHECK_PORT% GTR 65535 (
    echo [ОШИБКА] Порт должен быть в диапазоне 1..65535.
    pause
    exit /b 1
)

:: 4. Настройка брандмауэра Windows (удаляет только старое правило WebMonitor, чужие не трогает)
echo.
echo [2/4] Открытие порта TCP %SERVER_PORT% и UDP 45888 (автопоиск) в брандмауэре Windows...
netsh advfirewall firewall delete rule name="WebMonitor" >nul 2>&1
netsh advfirewall firewall add rule name="WebMonitor" dir=in action=allow protocol=TCP localport=%SERVER_PORT% >nul 2>&1
if errorlevel 1 (
    echo       [ОШИБКА] Не удалось добавить правило брандмауэра для порта %SERVER_PORT%.
) else (
    echo       [OK] Входящий порт TCP %SERVER_PORT% открыт (правило "WebMonitor").
)

netsh advfirewall firewall delete rule name="WebMonitorDiscovery" >nul 2>&1
netsh advfirewall firewall add rule name="WebMonitorDiscovery" dir=in action=allow protocol=UDP localport=45888 >nul 2>&1
if not errorlevel 1 (
    echo       [OK] Порт автопоиска UDP 45888 открыт (правило "WebMonitorDiscovery").
)

if exist "%~dp0WebMonitorTeacher.exe" (
    netsh advfirewall firewall delete rule name="WebMonitorTeacher" >nul 2>&1
    netsh advfirewall firewall add rule name="WebMonitorTeacher" dir=in action=allow program="%~dp0WebMonitorTeacher.exe" >nul 2>&1
    if not errorlevel 1 (
        echo       [OK] Приложению WebMonitorTeacher.exe разрешён доступ в сеть.
    )
)

:: 5. Проверка, не занят ли порт другой программой
echo.
echo [3/4] Проверка доступности порта %SERVER_PORT%...
netstat -ano | findstr /R /C:":%SERVER_PORT% .*LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo       [ВНИМАНИЕ] Порт %SERVER_PORT% сейчас уже слушается каким-то процессом.
    echo                  Если WebMonitorTeacher ещё не запущен — выберите другой порт (например 8001).
) else (
    echo       [OK] Порт %SERVER_PORT% свободен.
)

:: 6. Вывод локальных IP-адресов преподавателя (работает на Windows 7 и Windows 10/11)
echo.
echo [4/4] Ваши локальные IPv4-адреса (для ввода на ПК студентов):
for /f "tokens=2 delims=:" %%I in ('ipconfig ^| findstr /I "IPv4"') do (
    set "IP_VAL=%%I"
    set "IP_VAL=!IP_VAL: =!"
    echo       - !IP_VAL!   (для setup.bat: setup.bat !IP_VAL! %SERVER_PORT%)
)

echo.
echo ============================================================
echo [ГОТОВО] ПК преподавателя настроен на порт %SERVER_PORT%.
echo          В приложении WebMonitorTeacher проверьте, что через
echo          кнопку "Порт" выбран этот же порт (%SERVER_PORT%).
echo ============================================================
echo.

if exist "%~dp0WebMonitorTeacher.exe" (
    set "RUN_NOW="
    set /p RUN_NOW="Запустить WebMonitorTeacher.exe прямо сейчас? (Y/N, Enter = N): "
    if /I "!RUN_NOW!"=="Y" (
        start "" "%~dp0WebMonitorTeacher.exe"
    )
)

pause
endlocal
