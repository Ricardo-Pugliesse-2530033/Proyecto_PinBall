#!/usr/bin/env python3
"""Reinicia la alimentación de los cuatro USB-A al arrancar Raspberry Pi OS."""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


RETRASO_S = 10
SYSFS = Path("/sys")
ESTADO = Path("/run/usb-pi5-delay/puertos.json")
INSTALADO = Path("/usr/local/sbin/USB_Pi5_17s.py")
SERVICIO = "usb-pi5-delay.service"
UNIDAD = Path("/etc/systemd/system") / SERVICIO
CONTROLADORES = {"1f00200000.usb", "1f00300000.usb"}

UNIDAD_TEXTO = f"""[Unit]
Description=Pausa de {RETRASO_S} s de los cuatro puertos USB-A de la Raspberry Pi 5
After=systemd-udev-trigger.service
Before=display-manager.service

[Service]
Type=oneshot
RemainAfterExit=yes
RuntimeDirectory=usb-pi5-delay
RuntimeDirectoryMode=0700
ExecStart=/usr/bin/python3 -u {INSTALADO} ciclo
ExecStopPost=/usr/bin/python3 -u {INSTALADO} recuperar
TimeoutStartSec={RETRASO_S + 35}s
TimeoutStopSec=15s

[Install]
WantedBy=multi-user.target
"""


def verificar_modelo():
    modelo = (SYSFS / "firmware/devicetree/base/model").read_text().rstrip("\0\n")
    if not modelo.startswith("Raspberry Pi 5 Model B"):
        raise RuntimeError(f"Este instalador es para Raspberry Pi 5 Model B. Detectado: {modelo}.")


def detectar_puertos():
    """Busca las dos raíces xHCI del RP1 y sus cuatro hubs lógicos."""
    hubs = {}
    for enlace in sorted((SYSFS / "bus/usb/devices").glob("usb[0-9]*")):
        if not re.fullmatch(r"usb[0-9]+", enlace.name):
            continue
        hub = enlace.resolve()
        controlador = next((p.name for p in hub.parents if p.name in CONTROLADORES), None)
        if controlador:
            hubs.setdefault(controlador, []).append(hub)
    if hubs.keys() != CONTROLADORES or any(len(grupo) != 2 for grupo in hubs.values()):
        raise RuntimeError("El kernel aún no expone los cuatro hubs del RP1.")

    raices = []
    puertos = []
    for grupo in hubs.values():
        for hub in grupo:
            bus = hub.name[3:]
            cantidad = int((hub / "maxchild").read_text())
            raiz = hub / f"{bus}-0:1.0"
            entradas = [raiz / f"{hub.name}-port{n}" / "disable" for n in range(1, cantidad + 1)]
            if not entradas or not all(entrada.is_file() for entrada in entradas):
                raise RuntimeError(f"{hub.name} no expone el control disable de sus puertos.")
            raices.append(hub)
            puertos.extend(entradas)
    return raices, puertos


def verificar_discos(raices):
    """Evita cortar un disco USB con volúmenes montados o swap activo."""
    salida = subprocess.check_output(
        ["lsblk", "--json", "--tree", "--output", "NAME,KNAME,MOUNTPOINTS"], text=True
    )
    pendientes = [(nodo, False) for nodo in json.loads(salida)["blockdevices"]]
    while pendientes:
        nodo, ancestro_usb = pendientes.pop()
        ruta = (SYSFS / "class/block" / nodo["kname"]).resolve()
        es_usb = ancestro_usb or any(raiz in ruta.parents for raiz in raices)
        if es_usb and any(nodo.get("mountpoints") or []):
            raise RuntimeError(
                f"USB-A en uso por el disco {nodo['name']}. Se omitió el corte."
            )
        pendientes.extend((hijo, es_usb) for hijo in nodo.get("children", []))


def leer_estado(puerto):
    valor = puerto.read_text().strip()
    if valor not in ("0", "1"):
        raise RuntimeError(f"Estado inesperado en {puerto.parent.name}: {valor!r}.")
    return valor


def establecer_estado(puerto, valor):
    puerto.write_text(valor + "\n")
    if leer_estado(puerto) != valor:
        raise RuntimeError(f"El kernel no confirmó el cambio en {puerto.parent.name}.")


def restaurar(habilitar_todos=False):
    if not ESTADO.is_file():
        return
    fallos = []
    for ruta, anterior in json.loads(ESTADO.read_text()):
        puerto = Path(ruta)
        try:
            establecer_estado(puerto, "0" if habilitar_todos else anterior)
        except (OSError, RuntimeError) as error:
            fallos.append(f"{puerto.parent.name}: {error}")
    if fallos:
        raise RuntimeError("Error al restaurar USB. " + " | ".join(fallos))
    ESTADO.unlink()


def ejecutar_ciclo():
    verificar_modelo()
    limite = time.monotonic() + 6
    while True:
        try:
            raices, puertos = detectar_puertos()
            break
        except (OSError, RuntimeError):
            if time.monotonic() >= limite:
                raise
            time.sleep(0.25)

    restaurar()
    verificar_discos(raices)
    datos = [(str(puerto), leer_estado(puerto)) for puerto in puertos]
    temporal = ESTADO.with_suffix(".tmp")
    temporal.write_text(json.dumps(datos))
    temporal.replace(ESTADO)

    terminado = False
    try:
        for puerto in puertos:
            establecer_estado(puerto, "1")
        print(f"Cuatro USB-A deshabilitados. Esperando {RETRASO_S} s.")
        time.sleep(RETRASO_S)
        terminado = True
    finally:
        restaurar(habilitar_todos=terminado)
    print("Cuatro USB-A habilitados.")


def instalar():
    verificar_modelo()
    raices, puertos = detectar_puertos()
    verificar_discos(raices)
    for puerto in puertos:
        leer_estado(puerto)
    origen = Path(__file__).resolve()
    if origen != INSTALADO:
        subprocess.run(["install", "-D", "-m", "0755", str(origen), str(INSTALADO)], check=True)
    UNIDAD.write_text(UNIDAD_TEXTO)
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", SERVICIO], check=True)
    print(f"Instalado. El siguiente arranque aplicará un corte de {RETRASO_S} s en Linux.")


def quitar():
    if UNIDAD.is_file():
        subprocess.run(["systemctl", "disable", "--now", SERVICIO], check=True)
        UNIDAD.unlink()
        subprocess.run(["systemctl", "daemon-reload"], check=True)
    INSTALADO.unlink(missing_ok=True)
    print("Servicio retirado.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("accion", choices=("instalar", "quitar", "ciclo", "recuperar"))
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.exit(1, "Ejecuta el comando con sudo.\n")
    acciones = {
        "instalar": instalar,
        "quitar": quitar,
        "ciclo": ejecutar_ciclo,
        "recuperar": restaurar,
    }
    try:
        acciones[args.accion]()
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"USB Pi 5. {error}\n")


if __name__ == "__main__":
    main()
