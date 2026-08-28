@echo off
setlocal
cd /d %~dp0

echo.
echo ========================================
echo       VITRAL INTELLIGENCE - V1
echo ========================================
echo.

where python >nul 2>nul
if errorlevel 1 goto :nopython

if not exist .venv (
  echo [1/3] Preparando ambiente do aplicativo...
  python -m venv .venv
  if errorlevel 1 goto :error
)

call .venv\Scripts\activate

echo [2/3] Conferindo dependencias...
python -m pip install -r requirements.txt --disable-pip-version-check
if errorlevel 1 goto :error

echo [3/3] Iniciando Vitral Intelligence...
echo.
echo O painel abrira em: http://127.0.0.1:8000
echo Para encerrar, feche esta janela ou pressione CTRL+C.
echo.
start "" cmd /c "timeout /t 3 /nobreak >nul & start \"\" http://127.0.0.1:8000"
python run_local.py
goto :end

:nopython
echo Python nao foi encontrado neste computador.
echo Instale Python 3.11 ou superior e marque a opcao "Add Python to PATH".
echo Depois execute este arquivo novamente.
pause
goto :end

:error
echo.
echo Nao foi possivel iniciar o aplicativo. Copie a mensagem acima para o suporte tecnico.
pause

:end
endlocal
