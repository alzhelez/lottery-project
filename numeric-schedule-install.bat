@echo off
rem Ежедневное инкрементальное обучение числовой метамодели в 23:45.
rem Использование: numeric-schedule-install.bat [slug игры], по умолчанию 4x20.
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
set "GAME=%~1"
if "%GAME%"=="" set "GAME=4x20"
if not exist "%ROOT%.venv\Scripts\pythonw.exe" (
  echo [ОШИБКА] Не найдено Python-окружение. Сначала запустите setup.bat.
  pause
  exit /b 1
)
set "TASK=LotteryAnalyzer\NumericMetaTrain-%GAME%"
schtasks /Create /F /SC DAILY /ST 23:45 /TN "%TASK%" /TR "\"%ROOT%.venv\Scripts\pythonw.exe\" \"%ROOT%python\lp.py\" numeric-scheduled --game %GAME%"
if errorlevel 1 (
  echo [ОШИБКА] Не удалось создать задачу Планировщика Windows.
  pause
  exit /b 1
)
echo.
echo Готово: числовая метамодель игры %GAME% будет обновляться ежедневно в 23:45.
echo Обучение добавляет только новые тиражи, использует контрольные точки и не запускается параллельно с другим обучением.
echo Журнал: data\results\%GAME%\numeric_meta_schedule.log
echo Удалить задачу: numeric-schedule-remove.bat %GAME%
pause
