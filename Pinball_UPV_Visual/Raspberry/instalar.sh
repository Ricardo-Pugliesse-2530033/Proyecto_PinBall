#!/bin/sh
set -eu
cd "$(dirname "$0")"
case "${1:-}" in
  --solo-usb|'') modulos='import pygame, serial'; paquetes='python3-pygame python3-serial' ;;
  *) echo 'Uso: bash instalar.sh [--solo-usb]' >&2; exit 2 ;;
esac
if [ "$(id -u)" -eq 0 ]; then
    echo 'Ejecuta bash instalar.sh como el usuario del escritorio.' >&2
    exit 1
fi
/usr/bin/python3 configurar.py accesos
if ! PYGAME_HIDE_SUPPORT_PROMPT=1 /usr/bin/python3 -c "$modulos" 2>/dev/null; then
    # Cada palabra de paquetes es un nombre fijo de un paquete de Debian.
    if ! sudo apt-get install -y $paquetes; then
        sudo apt-get update
        sudo apt-get install -y $paquetes
    fi
    PYGAME_HIDE_SUPPORT_PROMPT=1 /usr/bin/python3 -c "$modulos"
fi
for puerto in /dev/ttyUSB* /dev/ttyACM*; do
    [ -c "$puerto" ] || continue
    if [ ! -r "$puerto" ] || [ ! -w "$puerto" ]; then
        if [ "$(stat -c %G "$puerto")" = dialout ]; then
            case " $(id -nG) " in
                *" dialout "*) echo "Revisa los permisos de $puerto con ls -l." ;;
                *)
                    sudo usermod -aG dialout "$(id -un)"
                    echo 'Se agregó dialout. Cierra tu sesión y entra de nuevo antes de probar el USB.'
                    break ;;
            esac
        fi
    fi
done
if [ "${1:-}" != "--solo-usb" ]; then
    /usr/bin/python3 configurar.py autoinicio
    if /bin/sh ./volumen_100.sh; then
        echo 'Salida de audio de la Raspberry al 100 %.'
    else
        echo 'La salida de audio se ajustará al abrir Pinball Visual en el escritorio.'
    fi
    if grep -aq '^Raspberry Pi 5 Model B' /sys/firmware/devicetree/base/model 2>/dev/null; then
        if ! sudo /usr/bin/python3 "$PWD/USB_Pi5_17s.py" instalar; then
            echo 'El juego se instaló. Revisa el mensaje anterior para aplicar el retardo USB.' >&2
        fi
    fi
    echo '«Pinball Visual» abre el juego. En el próximo inicio del escritorio se abrirá automáticamente.'
fi
