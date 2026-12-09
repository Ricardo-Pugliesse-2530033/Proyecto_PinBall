@echo off
setlocal DisableDelayedExpansion
title Pinball UPV - Retro Arcade
if not exist "%~dp0Pinball_UPV_Visual\Raspberry\pinball.py" goto :extraer
if not exist "%~dp0__main__.py" goto :extraer
where.exe tar.exe >nul 2>&1 || goto :herramientas
where.exe ssh.exe >nul 2>&1 || goto :herramientas
where.exe scp.exe >nul 2>&1 || goto :herramientas
set /p "equipo=Raspberry (usuario@host): "
if not defined equipo exit /b 1
set "envio=pinball_%RANDOM%_%RANDOM%_%RANDOM%.zip"
set "temporal=%TEMP%\%envio%"
if exist "%temporal%" goto :fallo
echo Cierra el pinball anterior con Esc y la prueba de botones con Ctrl+C.
echo Preparando el paquete de esta carpeta...
tar.exe -caf "%temporal%" -C "%~dp0." __main__.py Pinball_UPV_Visual
if errorlevel 1 goto :limpiar_error
echo Copiando a la Raspberry. Escribe la contrasena cuando se solicite.
scp.exe "%temporal%" "%equipo%:./%envio%"
if errorlevel 1 goto :limpiar_error
del "%temporal%"
echo Instalando Pinball Visual y activando el inicio automatico en la Raspberry...
ssh.exe -t "%equipo%" "python3 ./%envio% && rm -f ./%envio%"
if errorlevel 1 goto :fallo
echo.
echo Abre TigerVNC. El acceso del escritorio se llama Pinball Visual.
pause
exit /b 0
:limpiar_error
if exist "%temporal%" del "%temporal%"
:fallo
echo La operacion no termino. Lee el error anterior. Puedes repetir este instalador.
pause
exit /b 1
:extraer
echo En Windows, haz clic derecho en el ZIP y elige Extraer todo.
echo Abre este archivo desde la carpeta extraida, junto a la carpeta Pinball_UPV_Visual.
pause
exit /b 1
:herramientas
echo Se necesitan tar.exe y el cliente OpenSSH de Windows. Comprueba que esten disponibles y vuelve a ejecutar el instalador.
pause
exit /b 1
