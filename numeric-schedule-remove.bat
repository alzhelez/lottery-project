@echo off
chcp 65001 >nul
setlocal
set "GAME=%~1"
if "%GAME%"=="" set "GAME=4x20"
set "TASK=LotteryAnalyzer\NumericMetaTrain-%GAME%"
schtasks /Delete /F /TN "%TASK%"
if errorlevel 1 (
  echo Не удалось удалить задачу или задача уже отсутствует: %TASK%
  pause
  exit /b 1
)
echo Ежедневное обучение числовой метамодели отключено для %GAME%.
pause
