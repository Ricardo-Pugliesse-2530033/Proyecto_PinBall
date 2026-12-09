#!/usr/bin/env python3
"""Acceso directo al juego y arranque al iniciar el escritorio."""
import argparse
import configparser
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import NamedTemporaryFile
import time

BASE = Path(__file__).resolve().parent
INICIO = "# BEGIN PINBALL_UPV"
FIN = "# END PINBALL_UPV"
ENTRADA_ARRANQUE = "Pinball_Visual_Arranque.desktop"


def ruta_escritorio():
    casa = Path.home()
    if shutil.which("xdg-user-dir"):
        try:
            valor = subprocess.check_output(["xdg-user-dir", "DESKTOP"], text=True).strip()
            if Path(valor).is_absolute() and Path(valor) != casa:
                return Path(valor)
        except (OSError, subprocess.SubprocessError):
            pass
    directorios = Path(os.environ.get("XDG_CONFIG_HOME") or casa / ".config") / "user-dirs.dirs"
    if directorios.is_file():
        for linea in directorios.read_text(encoding="utf-8").splitlines():
            if linea.strip().startswith("XDG_DESKTOP_DIR="):
                try:
                    partes = shlex.split(linea.split("=", 1)[1], comments=True)
                except ValueError:
                    continue
                if partes:
                    ruta = Path(partes[0].replace("${HOME}", str(casa)).replace("$HOME", str(casa)))
                    if ruta.is_absolute() and ruta != casa:
                        return ruta
    return next((casa / n for n in ("Escritorio", "Desktop") if (casa / n).is_dir()), casa / "Desktop")


def carpetas_de_escritorio():
    """PCManFM puede mostrar una carpeta diferente por pantalla en el perfil de la Pi."""
    carpetas = [ruta_escritorio()]
    for nombre in ("Desktop", "Escritorio"):
        otra = Path.home() / nombre
        if otra.is_dir() and otra not in carpetas:
            carpetas.append(otra)
    ajustes = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "pcmanfm"
    perfiles = sorted(p for p in ajustes.glob('*') if p.is_dir())
    for perfil in perfiles:
        for archivo in sorted(perfil.glob("desktop-items-*.conf")):
            cfg = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cfg.read(archivo, encoding="utf-8")
                if not cfg.has_option("*", "folder"):
                    continue
                valor = cfg.get("*", "folder").strip()
                if not valor:
                    print("Este escritorio tiene los iconos ocultos. En Centro de control > Escritorio activa Active Desktop.")
                    continue
                ruta = Path(valor).expanduser()
                if ruta.is_absolute() and ruta.is_dir() and ruta not in carpetas:
                    carpetas.append(ruta)
            except (OSError, ValueError, configparser.Error) as error:
                print(f"No se pudo leer {archivo}: {error}")
    return carpetas


def retirar_lanzadores_anteriores(carpeta):
    anteriores = (
        ("Pinball_Visual_ESP32.desktop", "Jugar", "esp32"),
        ("Pinball_Visual_Botones.desktop", "Panel de botones", "botones"),
        ("Pinball_Visual_Teclado.desktop", "Solo teclado", "teclado"),
    )
    for nombre, titulo, modo in anteriores:
        archivo = carpeta / nombre
        if not archivo.is_file():
            continue
        try:
            lineas = archivo.read_text(encoding="utf-8").splitlines()
        except (FileNotFoundError, UnicodeError):
            continue
        es_del_pinball = (f"Name=Pinball Visual - {titulo}" in lineas and any(
            linea.startswith('Exec=/bin/bash "') and linea.endswith(f'/desde_escritorio.sh" {modo}')
            for linea in lineas))
        if es_del_pinball:
            archivo.unlink(missing_ok=True)


def escribir_acceso(archivo, contenido):
    archivo.parent.mkdir(parents=True, exist_ok=True)
    datos = contenido.encode("utf-8")
    if archivo.is_symlink() or not archivo.is_file() or archivo.read_bytes() != datos:
        with NamedTemporaryFile(dir=archivo.parent, prefix=".pinball-", delete=False) as tmp:
            temporal = Path(tmp.name)
            try:
                tmp.write(datos)
                tmp.flush()
                temporal.chmod(0o755)
                temporal.replace(archivo)
            finally:
                temporal.unlink(missing_ok=True)
    else:
        archivo.chmod(0o755)


def entrada_escritorio():
    # Dos capas de escape: valor .desktop y argumento entrecomillado de Exec.
    lanzador = str(BASE / "desde_escritorio.sh")
    for caracter in ('\\', '"', chr(96), '$'):
        lanzador = lanzador.replace(caracter, '\\' + caracter)
    lanzador = lanzador.replace('\\', '\\\\').replace('%', '%%')
    icono = str(BASE / "assets/icono.svg").replace('\\', '\\\\')
    return (
        "[Desktop Entry]\nType=Application\nName=Pinball Visual\n"
        "Comment=Jugar con los botones de la mesa\n"
        f'Exec=/bin/bash "{lanzador}" jugar\nIcon={icono}\n'
        "Terminal=false\nCategories=Game;\nStartupNotify=false\n"
    )


def crear_accesos():
    (BASE / "datos").mkdir(exist_ok=True)
    escritorios = carpetas_de_escritorio()
    menu = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "applications"
    contenido = entrada_escritorio()
    fallos = []
    for carpeta in dict.fromkeys([menu, *escritorios]):
        try:
            archivo = carpeta / "Pinball_Visual.desktop"
            escribir_acceso(archivo, contenido)
            retirar_lanzadores_anteriores(carpeta)
            print("Acceso en el escritorio:" if carpeta in escritorios else "Acceso en Juegos:", archivo)
        except OSError as error:
            fallos.append(f"{carpeta}: {error}")
    if fallos:
        raise SystemExit("No se pudo completar la actualización de accesos en:\n" + "\n".join(fallos))


def sin_bloque_propio(texto):
    salida, dentro = [], False
    for linea in texto.splitlines(keepends=True):
        if linea.strip() == INICIO:
            dentro = True
            continue
        if linea.strip() == FIN:
            dentro = False
            continue
        if not dentro:
            salida.append(linea)
    if dentro:
        raise RuntimeError("Hay un bloque Pinball incompleto. Revisa el archivo autostart antes de editarlo.")
    return "".join(salida)


def configurar_labwc(archivo, activar):
    if not activar and not archivo.exists():
        return
    if archivo.exists():
        texto = archivo.read_text(encoding="utf-8")
    else:
        texto = "#!/bin/sh\n"
        for ruta in os.environ.get("XDG_CONFIG_DIRS", "/etc/xdg").split(":"):
            candidato = Path(ruta) / "labwc/autostart"
            if candidato.is_file():
                texto = candidato.read_text(encoding="utf-8")
                break
    nuevo = sin_bloque_propio(texto)
    if activar:
        # Retira únicamente el arranque del prototipo anterior si estaba instalado.
        nuevo = "".join(
            linea for linea in nuevo.splitlines(keepends=True)
            if linea.strip() != "# PINBALL_INICIO_V1"
            and not (linea.lstrip().startswith("/bin/sh ")
                     and "/Pinball_inicio/raspberry/iniciar.sh" in linea)
        )
        lanzador = shlex.quote(str(BASE / "desde_escritorio.sh"))
        nuevo = nuevo.rstrip() + f"\n\n{INICIO}\n/bin/bash {lanzador} jugar &\n{FIN}\n"
    if nuevo == texto and archivo.exists():
        return
    if archivo.exists():
        respaldo = archivo.with_name(f"autostart.pinball-respaldo-{time.time_ns()}")
        shutil.copy2(archivo, respaldo)
    escribir_acceso(archivo, nuevo)


def cambiar_autoinicio(activar):
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    labwc = config / "labwc/autostart"
    xdg = config / "autostart" / ENTRADA_ARRANQUE
    if activar and shutil.which("labwc"):
        configurar_labwc(labwc, True)
        xdg.unlink(missing_ok=True)
    else:
        configurar_labwc(labwc, False)
        if activar:
            escribir_acceso(xdg, entrada_escritorio())
        else:
            xdg.unlink(missing_ok=True)
    print("Autoinicio activado. Pinball se abrirá al iniciar el escritorio."
          if activar else "Autoinicio desactivado para el próximo inicio de sesión.")


def main():
    if os.geteuid() == 0:
        raise SystemExit("Ejecuta sin sudo desde tu usuario habitual del escritorio.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("accion", choices=("accesos", "autoinicio", "autoinicio_esp32", "quitar_autoinicio"))
    args = parser.parse_args()
    if args.accion == "accesos":
        crear_accesos()
    else:
        cambiar_autoinicio(args.accion != "quitar_autoinicio")


if __name__ == "__main__":
    main()
