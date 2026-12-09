#!/usr/bin/env python3
"""Identifica el puerto USB, el protocolo del pinball y la recepción de BTN en reposo."""
from pathlib import Path
import argparse
import contextlib
import io
import logging
import os
import shutil
import subprocess
import time

from enlace_esp32 import EnlaceESP32
from instancia import bloquear
from puertos_usb import guardar_puerto, leer_puerto, puertos_disponibles

BASE = Path(__file__).resolve().parent


def listar():
    puertos = puertos_disponibles()
    print('Puerto configurado:', leer_puerto())
    for p in puertos:
        clase = 'USB serie' if p.usb else 'Otro puerto'
        print(f'{clase}: {p.device}  {p.description}  {p.hwid}')
        if p.alias:
            print('  Ruta persistente:', p.preferido)
    if not any(p.usb for p in puertos):
        print('Sin puerto USB serie. Conecta la ESP32 a un USB de datos de la Raspberry.')
    return [p for p in puertos if p.usb]


def seleccionar():
    puertos = listar()
    print('0) Detección automática')
    for n, p in enumerate(puertos, 1):
        print(f'{n}) {p.device}  {p.description}')
    respuesta = input('Elige el puerto de tu ESP32 (Enter conserva la selección): ').strip()
    if not respuesta:
        return
    if not respuesta.isdecimal() or not 0 <= int(respuesta) <= len(puertos):
        raise ValueError('Selecciona uno de los números mostrados.')
    numero = int(respuesta)
    elegido = 'auto' if numero == 0 else puertos[numero-1].preferido
    guardar_puerto(elegido)
    print('Puerto guardado para la prueba y el juego:', elegido)


def diagnosticar(puerto, segundos, informe):
    print('Prueba USB en reposo. Durante la identificación no se ordena ningún movimiento.', flush=True)
    enlace = EnlaceESP32(puerto)
    anterior = None
    fin = time.monotonic() + segundos if segundos else None
    try:
        while fin is None or time.monotonic() < fin:
            enlace.poll()
            if enlace.mensaje != anterior:
                print(enlace.mensaje, flush=True)
                anterior = enlace.mensaje
            if informe and enlace.botones_disponibles:
                if enlace.con_puntaje and enlace.sensores is None:
                    time.sleep(.02)
                    continue
                print('Resultado: enlace PB2 y trama BTN recibida.')
                if enlace.con_puntaje:
                    print('Puntaje y sensores conectados. Abre Pinball Visual para probar una partida.')
                else:
                    print('Firmware anterior. Actualiza la ESP32 con el firmware de juego.')
                return True
            if informe and enlace.firmware_v1:
                break
            time.sleep(.02)
        if informe:
            print('Resultado:', enlace.mensaje)
            if enlace.listo and not enlace.botones_disponibles:
                print('La placa respondió como PB2. Para recibir pulsadores verifica el sketch de botones.')
            if enlace.con_puntaje and enlace.sensores is None:
                print('El firmware anuncia puntaje pero faltan las lecturas de sensores.')
        return (enlace.botones_disponibles and (not enlace.con_puntaje or enlace.sensores is not None)
                if informe else enlace.listo)
    finally:
        enlace.cerrar()


def ejecutar(args):
    if args.elegir:
        seleccionar()
        return 0
    if args.listar or args.informe:
        if args.informe:
            for comando in (['id', '-nG'], ['lsusb']):
                if shutil.which(comando[0]):
                    p = subprocess.run(comando, capture_output=True, text=True, errors='replace')
                    print(f'{" ".join(comando)}: {p.stdout.strip() or p.stderr.strip()}')
        listar()
        if args.listar:
            return 0
    try:
        with bloquear(BASE):
            listo = diagnosticar(args.puerto, args.segundos if args.segundos is not None else (6 if args.informe else 0), args.informe)
            if args.informe and not listo:
                return 3
    except BlockingIOError:
        print('Hay otro pinball abierto. Cierra el juego (Esc) o la prueba de botones (Ctrl+C) y repite.')
        return 2
    return 0


def main():
    logging.basicConfig(level=logging.ERROR, format='%(message)s')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--puerto', help='Ruta expresa del puerto para esta prueba')
    acciones = parser.add_mutually_exclusive_group()
    acciones.add_argument('--listar', action='store_true')
    acciones.add_argument('--elegir', action='store_true', help='Guardar el puerto para el juego y las pruebas')
    acciones.add_argument('--informe', action='store_true', help='Diagnóstico de seis segundos y archivo de texto')
    parser.add_argument('--segundos', type=float)
    args = parser.parse_args()
    if args.segundos is not None and (args.segundos < 0 or (args.informe and not args.segundos)):
        parser.error('Indica una duración válida.')
    if not args.informe:
        return ejecutar(args)
    registro = BASE / 'datos/informe_usb.txt'
    registro.parent.mkdir(exist_ok=True)
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer):
            print(time.strftime('%Y-%m-%d %H:%M:%S'), os.uname().nodename if hasattr(os, 'uname') else '')
            try:
                estado = ejecutar(args)
            except ImportError as error:
                print(f'Falta la dependencia {error.name}. Ejecuta bash ~/Pinball_UPV_Visual/Raspberry/instalar.sh.')
                estado = 2
            except (OSError, ValueError) as error:
                print(f'No se pudo completar el diagnóstico: {error}')
                estado = 2
    finally:
        contenido = buffer.getvalue()
        print(contenido, end='')
        registro.write_text(contenido, encoding='utf-8')
        print('Informe guardado en:', registro)
    return estado


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, ImportError) as error:
        raise SystemExit(str(error))
