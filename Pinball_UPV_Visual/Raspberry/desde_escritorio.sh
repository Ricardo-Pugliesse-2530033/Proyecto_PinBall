#!/bin/bash
# El acceso abre la ventana directamente y registra los errores de arranque.
set -o pipefail
cd -- "$(dirname -- "$0")" || exit 1
case "${1:-jugar}" in
    jugar|menu|esp32) ;;
    *) exit 2 ;;
esac
mkdir -p datos || exit 1
/bin/sh ./iniciar.sh --sin-ayuda 2>&1 | tee datos/escritorio-jugar.log
estado=${PIPESTATUS[0]}
if [ "$estado" != 0 ]; then
    detalle=$(tail -n 4 datos/escritorio-jugar.log)
    mensaje="No se pudo abrir Pinball Visual.
$detalle
Registro: $PWD/datos/escritorio-jugar.log"
    if command -v zenity >/dev/null 2>&1; then
        zenity --error --no-markup --text="$mensaje"
    elif command -v xmessage >/dev/null 2>&1; then
        xmessage -center "$mensaje"
    elif command -v notify-send >/dev/null 2>&1; then
        notify-send 'Pinball Visual' "$mensaje"
    fi
fi
exit "$estado"
