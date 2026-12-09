"""Prepara el ZIP instalable de Raspberry desde el directorio del proyecto."""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


RAIZ = Path(__file__).resolve().parents[1]
PROGRAMA = RAIZ / 'Pinball_UPV_Visual'
RASPBERRY = PROGRAMA / 'Raspberry'


def crear_paquete(salida):
    fuentes = sorted(
        ruta for ruta in RASPBERRY.rglob('*')
        if ruta.is_file()
        and ruta.suffix not in {'.ino', '.pyc'}
        and not {'datos', '__pycache__', 'pruebas'}.intersection(ruta.relative_to(RASPBERRY).parts)
    )

    with ZipFile(salida, 'w', compression=ZIP_DEFLATED) as archivo:
        for nombre in ('__main__.py', 'INSTALAR_RETRO.cmd'):
            archivo.write(RAIZ / nombre, nombre)

        firmas = []
        for ruta in fuentes:
            datos = ruta.read_bytes()
            archivo.writestr(ruta.relative_to(RAIZ).as_posix(), datos)
            firmas.append(f'{sha256(datos).hexdigest()}  {ruta.relative_to(PROGRAMA).as_posix()}\n')

        archivo.writestr(
            (PROGRAMA / 'SHA256SUMS.txt').relative_to(RAIZ).as_posix(),
            ''.join(firmas),
        )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('salida', type=Path, nargs='?', default=Path('Pinball_UPV_Publico.zip'))
    args = parser.parse_args()
    crear_paquete(args.salida)
