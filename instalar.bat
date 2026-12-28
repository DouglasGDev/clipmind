@echo off
rem Instala o ClipMind: detecta a placa de video e baixa o que esta maquina precisa.
cd /d "%~dp0"
python -m engine.instalar %*
pause
