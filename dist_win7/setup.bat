@echo off
chcp 65001 >nul
echo ==============================================
echo        Установка агента WebMonitor
echo ==============================================

:: 1. Завершаем старый процесс агента перед перезаписью файла
taskkill /F /IM WebMonitorAgent.exe 2>nul

:: 2. Создаем рабочую папку в профиле текущего пользователя
set "TARGET_DIR=%LOCALAPPDATA%\WebMonitor"
if not exist "%TARGET_DIR%" mkdir "%TARGET_DIR%"

:: 3. Копируем исполняемый файл с флешки на локальный диск
copy /Y "%~dp0WebMonitorAgent.exe" "%TARGET_DIR%\WebMonitorAgent.exe" >nul
if errorlevel 1 (
    echo [ОШИБКА] Не удалось скопировать WebMonitorAgent.exe. Проверьте наличие файла рядом с батником.
    pause
    exit /b 1
)

:: 4. Определение IP и порта сервера преподавателя
set "TEACHER_IP=%~1"
if "%TEACHER_IP%"=="" (
    echo.
    set /p TEACHER_IP="Введите IP преподавателя (указан в приложении или через ipconfig): "
)

set "TEACHER_PORT=%~2"
if "%TEACHER_PORT%"=="" (
    set /p TEACHER_PORT="Введите порт сервера преподавателя (Enter = 8000): "
)
if "%TEACHER_PORT%"=="" set "TEACHER_PORT=8000"

set "SERVER_URL=http://%TEACHER_IP%:%TEACHER_PORT%"

:: 5. Запись переменной (и для текущего сеанса, и в реестр на будущее)
set "MONITOR_SERVER_URL=%SERVER_URL%"
setx MONITOR_SERVER_URL "%SERVER_URL%" >nul

:: 6. Регистрация в автозагрузке и мгновенный запуск с явным указанием URL
"%TARGET_DIR%\WebMonitorAgent.exe" --install
start "" "%TARGET_DIR%\WebMonitorAgent.exe" --server-url "%SERVER_URL%"

echo.
echo ==============================================
echo [OK] Агент запущен и настроен на: %SERVER_URL%
echo ==============================================
timeout /t 3