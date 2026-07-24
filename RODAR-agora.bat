@echo off
REM Execucao REAL: classifica, ETIQUETA no Gmail e marca ruido como lido,
REM depois manda o boletim no Telegram. Use so depois de aprovar a simulacao.
cd /d "%~dp0"
set NOME_BLOCO=Boletim (manual)
python triagem.py
echo.
echo ================================================
echo Triagem real concluida. Veja o Gmail e o Telegram.
echo ================================================
pause
