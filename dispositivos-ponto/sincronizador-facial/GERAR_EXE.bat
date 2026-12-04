@echo off
cd /d "%~dp0"
echo ============================================================
echo   Gerando MyDhasFacialDevice.exe
echo ============================================================

set PY=
where python >/dev/null 2>/dev/null && set PY=python
if "%PY%"=="" (where py >/dev/null 2>/dev/null && set PY=py)
if "%PY%"=="" (
  echo [ERRO] Python nao encontrado no PATH.
  echo Instale em python.org e marque "Add Python to PATH".
  pause
  exit /b 1
)
echo Usando: %PY%

echo.
echo [1/2] Instalando dependencias...
%PY% -m pip install --upgrade pip
%PY% -m pip install pyinstaller requests pillow

echo.
echo [2/2] Compilando (pode levar 1-2 minutos)...
%PY% -m PyInstaller --onefile --noconsole --clean --name MyDhasFacialDevice --collect-submodules requests --collect-submodules PIL SINCRONIZADOR_UNIFICADO.py
if errorlevel 1 (
  echo [ERRO] Falha ao compilar. Veja as mensagens acima.
  pause
  exit /b 1
)

copy /Y "dist\MyDhasFacialDevice.exe" "MyDhasFacialDevice.exe" >nul

echo.
echo ============================================================
echo   PRONTO! Gerado: MyDhasFacialDevice.exe nesta pasta
echo ============================================================
echo - 2 cliques no MyDhasFacialDevice.exe para abrir o app.
echo - Botao "Instalar servico (30min)" agenda execucao a cada 30 min.
echo - Config fica em sincronizador_config.json ao lado do exe.
echo - Pode apagar as pastas build e dist e o arquivo .spec.
pause
