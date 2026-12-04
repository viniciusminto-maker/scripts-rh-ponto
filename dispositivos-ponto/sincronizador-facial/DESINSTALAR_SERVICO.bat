@echo off
chcp 65001 >nul
set TAREFA=MyDhas_Facial_Device
echo Parando e removendo a tarefa "%TAREFA%"...
schtasks /End /TN "%TAREFA%" >nul 2>nul
schtasks /Delete /TN "%TAREFA%" /F
echo [OK] Servico removido.
pause
