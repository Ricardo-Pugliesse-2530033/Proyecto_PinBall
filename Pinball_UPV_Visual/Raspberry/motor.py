"""Una pelota por partida; cinco puntos por segundo y bonos por sensor."""
from dataclasses import dataclass
from enum import Enum

PUNTOS_POR_SEGUNDO = 5
CUENTA_INICIAL = 5
TIEMPO_CERO_S = .25

class Estado(str, Enum):
    ESPERA = 'ESPERA'
    CUENTA = 'CUENTA'
    JUEGO = 'JUEGO'
    FIN = 'FIN'

@dataclass
class Partida:
    duracion_video: float = CUENTA_INICIAL + TIEMPO_CERO_S
    bolas_iniciales: int = 1
    record: int = 0
    estado: Estado = Estado.ESPERA
    puntos: int = 0
    bolas: int = 0
    entro_en: float = 0.0
    inicio_juego: float = 0.0
    puntos_extra: int = 0
    ultimo_mensaje: str = '¡A JUGAR!'
    ms_esp32: int | None = None

    def __post_init__(self):
        self.bolas_iniciales = 1

    def cuenta_actual(self, ahora):
        if self.estado != Estado.CUENTA:
            return None
        segundos = int(max(0, ahora - self.entro_en))
        return max(0, CUENTA_INICIAL - segundos)

    def tiempo_juego(self, ahora):
        if self.ms_esp32 is not None and self.estado in (Estado.JUEGO, Estado.FIN):
            return self.ms_esp32 / 1000
        if self.estado == Estado.JUEGO:
            return max(0.0, ahora - self.inicio_juego)
        if self.estado == Estado.FIN:
            return max(0.0, self.entro_en - self.inicio_juego)
        return 0.0

    def actualizar_puntos(self, ahora):
        if self.estado == Estado.JUEGO:
            segundos = self.ms_esp32 // 1000 if self.ms_esp32 is not None else int(self.tiempo_juego(ahora))
            self.puntos = PUNTOS_POR_SEGUNDO * segundos + self.puntos_extra
            self.record = max(self.record, self.puntos)

    def empezar_juego(self, ahora, desde_esp32=False):
        if self.estado != Estado.CUENTA:
            return None
        self.ms_esp32 = 0 if desde_esp32 else None
        self.estado = Estado.JUEGO
        self.entro_en = self.inicio_juego = ahora
        return 'JUEGO'

    def recibir_marcador(self, evento, ronda, ahora):
        if (self.estado != Estado.JUEGO or self.ms_esp32 is None or evento['ronda'] != ronda
                or evento['ms'] < self.ms_esp32 or evento['bonos'] < self.puntos_extra):
            return None
        hubo_golpe = evento['bonos'] > self.puntos_extra
        self.ms_esp32 = evento['ms']
        self.puntos_extra = evento['bonos']
        self.actualizar_puntos(ahora)
        if evento['fin']:
            return self.actuar('FIN', ahora)
        if hubo_golpe:
            self.ultimo_mensaje = f"Hall {evento['hall']}   +{evento['valor']} puntos"
            return 'PUNTOS'
        return None

    def actuar(self, accion, ahora, valor=0):
        self.actualizar_puntos(ahora)
        if accion == 'INICIAR' and self.estado in (Estado.ESPERA, Estado.FIN):
            self.ms_esp32 = None
            self.puntos = self.puntos_extra = 0
            self.bolas = 1
            self.estado = Estado.CUENTA
            self.entro_en = ahora
            self.ultimo_mensaje = '¡A JUGAR!'
            return 'CUENTA'
        if accion == 'VOLVER' and self.estado != Estado.ESPERA:
            self.estado = Estado.ESPERA
            self.entro_en = ahora
            self.bolas = 0
            return 'ESPERA'
        if self.estado != Estado.JUEGO:
            return None
        if accion == 'PUNTOS' and type(valor) is int and valor > 0:
            self.puntos_extra += valor
            self.actualizar_puntos(ahora)
            self.ultimo_mensaje = f'+{valor} PUNTOS'
            return 'PUNTOS'
        if accion in ('BOLA', 'FIN'):
            self.bolas = 0
            self.estado = Estado.FIN
            self.entro_en = ahora
            self.ultimo_mensaje = 'PARTIDA TERMINADA'
            return 'FIN'
        return None

    def avanzar(self, ahora, autorizar=True):
        self.actualizar_puntos(ahora)
        if self.estado == Estado.CUENTA and ahora - self.entro_en >= self.duracion_video and autorizar:
            return self.empezar_juego(ahora)
        if self.estado == Estado.FIN and ahora - self.entro_en >= 8.0:
            self.estado = Estado.ESPERA
            self.entro_en = ahora
            return 'ESPERA'
        return None
