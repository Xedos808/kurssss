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

:: 4. Определение IP преподавателя
set "TEACHER_IP=%~1"
if "%TEACHER_IP%"=="" (
    echo.
    set /p TEACHER_IP="Введите IP преподавателя (узнайте через ipconfig на его ПК): "
)

set "SERVER_URL=http://%TEACHER_IP%:8000"

:: 5. Запись системной переменной адреса сервера
setx MONITOR_SERVER_URL "%SERVER_URL%" >nul

:: 6. Регистрация в автозагрузке Windows и запуск
"%TARGET_DIR%\WebMonitorAgent.exe" --install
start "" "%TARGET_DIR%\WebMonitorAgent.exe"

echo.
echo ==============================================
echo [OK] Агент запущен и настроен на: %SERVER_URL%
echo ==============================================
timeout /t 3