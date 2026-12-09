"""Inventario de puertos USB serie y selección persistente para el pinball."""
from dataclasses import dataclass, field
import errno
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

BASE = Path(__file__).resolve().parent


@dataclass
class Puerto:
    device: str
    description: str = ''
    hwid: str = ''
    usb: bool = False
    alias: list = field(default_factory=list)

    @property
    def preferido(self):
        return self.alias[0] if self.alias else self.device


def inventario(infos, dev=None):
    """Combina pySerial y los nodos del kernel. Un alias cuenta como el mismo puerto."""
    encontrados = {}
    for p in infos:
        real = os.path.realpath(p.device)
        hwid = p.hwid or ''
        es_usb = (p.vid is not None or 'USB' in hwid.upper()
                  or bool(re.fullmatch(r'tty(?:USB|ACM)\d+', Path(p.device).name)))
        encontrados[real] = Puerto(p.device, p.description or '', hwid, es_usb)
    if dev is not None:
        dev = Path(dev)
        for patron in ('ttyUSB[0-9]*', 'ttyACM[0-9]*', 'serial/by-id/*', 'serial/by-path/*'):
            for ruta in sorted(dev.glob(patron)):
                if not ruta.is_char_device():
                    continue
                real = os.path.realpath(ruta)
                # Los alias by-path también pueden pertenecer al UART integrado.
                if not (re.fullmatch(r'tty(?:USB|ACM)\d+', ruta.name)
                        or re.fullmatch(r'tty(?:USB|ACM)\d+', Path(real).name)
                        or (ruta.is_symlink() and 'usb' in ruta.name.lower())):
                    continue
                puerto = encontrados.setdefault(real, Puerto(str(ruta) if ruta.parent == dev else real))
                puerto.usb = True
                if ruta.parent.name in ('by-id', 'by-path'):
                    puerto.alias.append(str(ruta))
    return sorted(encontrados.values(), key=lambda p: p.device)


def puertos_disponibles():
    from serial.tools import list_ports
    return inventario(list_ports.comports(), '/dev' if sys.platform.startswith('linux') else None)


def elegir_puerto(puerto='auto'):
    if puerto and puerto != 'auto':
        return puerto
    candidatos = [p for p in puertos_disponibles() if p.usb]
    if len(candidatos) == 1:
        return candidatos[0].preferido
    if not candidatos:
        raise OSError('Sin puerto USB serie. Conecta la ESP32 a la Raspberry con un cable de datos.')
    nombres = ', '.join(p.device for p in candidatos)
    raise OSError('Varios puertos USB: ' + nombres + '. Selecciona con probar_usb.py --elegir.')


def leer_puerto(base=BASE):
    archivo = base / 'config.json'
    if not archivo.is_file():
        return 'auto'
    return json.loads(archivo.read_text(encoding='utf-8')).get('control', {}).get('puerto') or 'auto'


def guardar_puerto(puerto, base=BASE):
    archivo = base / 'config.json'
    datos = json.loads(archivo.read_text(encoding='utf-8'))
    datos.setdefault('control', {})['puerto'] = puerto
    with NamedTemporaryFile('w', encoding='utf-8', dir=base, delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(datos, f, ensure_ascii=False, indent=2)
            f.write('\n')
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.chmod(archivo.stat().st_mode & 0o777)
        temp.replace(archivo)
    finally:
        temp.unlink(missing_ok=True)


def mensaje_apertura(error, puerto):
    codigo = getattr(error, 'errno', None)
    if codigo in (errno.EACCES, errno.EPERM):
        return f'Permiso denegado en {puerto}. Ejecuta instalar.sh y vuelve a iniciar sesión si agregó dialout.'
    if codigo in (errno.EAGAIN, errno.EBUSY) or 'exclusively lock' in str(error):
        return f'Puerto ocupado: {puerto}. Cierra el otro pinball, la prueba o el monitor serie.'
    if codigo in (errno.ENOENT, errno.ENODEV, errno.ENXIO):
        return f'Puerto ausente: {puerto}. Reconecta la placa o usa probar_usb.py --elegir.'
    return f'Error al abrir {puerto}: {error}'
