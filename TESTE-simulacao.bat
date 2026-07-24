@echo off
REM Simulacao: classifica os e-mails dos ultimos 3 dias e manda o boletim no
REM Telegram SEM alterar nada na caixa (nao etiqueta, nao marca como lido).
cd /d "%~dp0"
set DRY_RUN=1
set NOME_BLOCO=Boletim de TESTE
python triagem.py
echo.
echo ================================================
echo Simulacao concluida. Veja o boletim no Telegram.
echo ================================================
pause
