"""Impide que dos copias del juego y su diagnóstico usen la misma placa."""
from contextlib import ExitStack
from pathlib import Path
import os


def bloquear(base, instalando=False):
    recursos = ExitStack()
    try:
        import fcntl
    except ImportError:  # Interfaz de prueba en Windows.
        return recursos
    cache = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
    rutas = [cache / 'pinball-upv' / 'aplicacion.lock']
    # Compatibilidad con el bloqueo de versiones anteriores instaladas en esta ruta.
    if not instalando or base.is_dir():
        rutas.append(base / 'datos' / 'aplicacion.lock')
    try:
        for ruta in rutas:
            ruta.parent.mkdir(parents=True, exist_ok=True)
            archivo = recursos.enter_context(ruta.open('a'))
            fcntl.flock(archivo.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        recursos.close()
        raise
    return recursos
