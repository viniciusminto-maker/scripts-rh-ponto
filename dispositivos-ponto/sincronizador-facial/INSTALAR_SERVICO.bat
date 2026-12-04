@echo off
REM Instala o serviço automático no Agendador de Tarefas do Windows.
REM Roda em segundo plano (sem janela) ao iniciar o Windows e a cada hora.
chcp 65001 >nul
cd /d "%~dp0"

set TAREFA=MyDhas_Facial_Device
set PASTA=%~dp0
set PYW=pythonw

REM tenta localizar o pythonw
where pythonw >nul 2>nul
if errorlevel 1 (
  echo [ERRO] pythonw nao encontrado no PATH. Instale o Python e marque "Add to PATH".
  pause
  exit /b 1
)

echo Criando tarefa agendada "%TAREFA%"...
REM /SC ONLOGON -> inicia no login do usuario; roda em segundo plano via pythonw
schtasks /Create /TN "%TAREFA%" /TR "pythonw \"%PASTA%SERVICO_AUTO.py\"" /SC ONLOGON /RL LIMITED /F

if errorlevel 1 (
  echo [ERRO] Falha ao criar a tarefa. Rode este .bat como Administrador.
  pause
  exit /b 1
)

echo.
echo [OK] Servico instalado! Iniciando agora...
schtasks /Run /TN "%TAREFA%"
echo.
echo - Para ver o andamento: abra servico_log.txt nesta pasta.
echo - Para parar/remover: rode DESINSTALAR_SERVICO.bat
pause
