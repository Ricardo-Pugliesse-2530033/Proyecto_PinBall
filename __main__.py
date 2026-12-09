"""Instala Pinball Visual a partir del ZIP o del paquete enviado por Windows."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path, PurePosixPath
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

RAIZ = 'Pinball_UPV_Visual'


def instalar_paquete(archivo, destino):
    if destino.is_symlink() or (destino.exists() and not destino.is_dir()):
        raise ValueError(f'Elige una carpeta de instalación válida: {destino}')
    sys.path.insert(0, str(archivo) + '/' + RAIZ + '/Raspberry')
    from instancia import bloquear
    try:
        bloqueo = bloquear(destino/'Raspberry', instalando=True)
    except BlockingIOError:
        raise ValueError('Cierra la prueba anterior con Ctrl+C o el juego con Esc y repite la instalación.')
    with bloqueo, zipfile.ZipFile(archivo) as z, tempfile.TemporaryDirectory(dir=destino.parent) as tmp:
        nuevo = Path(tmp)/RAIZ
        lista = z.read(RAIZ+'/SHA256SUMS.txt')
        for linea in lista.decode('utf-8').splitlines():
            firma, nombre = linea.split('  ', 1)
            rel = PurePosixPath(nombre)
            if not rel.parts or rel.is_absolute() or '..' in rel.parts or chr(92) in nombre:
                raise ValueError('Ruta incorrecta en la lista de archivos')
            datos = z.read(f'{RAIZ}/{nombre}')
            if sha256(datos).hexdigest() != firma:
                raise ValueError(f'Archivo dañado: {nombre}')
            ruta = nuevo/rel
            ruta.parent.mkdir(exist_ok=True, parents=True)
            ruta.write_bytes(datos)
        (nuevo/'SHA256SUMS.txt').write_bytes(lista)
        respaldo = None
        if destino.exists():
            datos_previos = destino/'Raspberry/datos'
            if datos_previos.is_dir():
                shutil.copytree(datos_previos, nuevo/'Raspberry/datos', symlinks=True)
            config_previa = destino/'Raspberry/config.json'
            if config_previa.is_file():
                ajustes = json.loads(config_previa.read_text(encoding='utf-8'))
                if not isinstance(ajustes, dict):
                    raise ValueError('La configuración anterior debe ser un objeto JSON.')
                archivo_config = nuevo/'Raspberry/config.json'
                valores = json.loads(archivo_config.read_text(encoding='utf-8'))
                for clave in ('volumen_musica', 'volumen_efectos'):
                    ajustes[clave] = valores[clave]
                archivo_config.write_text(
                    json.dumps(ajustes, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            respaldo = destino.with_name(destino.name + '_respaldo_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
            destino.rename(respaldo)
        try:
            nuevo.rename(destino)
        except BaseException:
            if respaldo:
                respaldo.rename(destino)
            raise
        if respaldo:
            print('Copia anterior:', respaldo)
    print('Archivos verificados e instalados en', destino, flush=True)
    subprocess.run(['/bin/bash', str(destino/'Raspberry/instalar.sh')], check=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--destino', type=Path, default=Path.home()/RAIZ)
    args = p.parse_args()
    if os.name != 'posix' or os.geteuid() == 0:
        sys.exit('Instala desde Windows con INSTALAR_RETRO.cmd o ejecuta Python en la Raspberry con tu usuario habitual.')
    try:
        instalar_paquete(Path(sys.argv[0]).resolve(), args.destino.absolute())
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        sys.exit(f'No se completó la instalación: {error}')
