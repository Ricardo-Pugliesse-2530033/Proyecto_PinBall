"""USB-UART PB2 + BTN: botones físicos ESP32 y teclado de Raspberry."""
from __future__ import annotations
from collections import deque
from dataclasses import dataclass
from functools import partial
import logging
import os
import re
import secrets
import time
from puertos_usb import elegir_puerto, leer_puerto, mensaje_apertura, puertos_disponibles

FASES = {'WAIT', 'COUNT', 'PLAY'}
ACCIONES = {'COUNT', 'PLAY', 'STOP'}
ESPERA_SALUDO_S = 8.0
ESPERA_BOTONES_S = 4.0


def abrir_serie(clase, *, port, **opciones):
    # En DevKit, DTR/RTS también controlan GPIO0/EN. Dejarlos inactivos antes de abrir.
    serie = clase(port=None, **opciones)
    try:
        serie.dtr = False
        serie.rts = False
        serie.port = port
        serie.open()
        return serie
    except BaseException:
        serie.close()
        raise


def entero(texto, maximo=0xFFFFFFFF):
    if not texto.isascii() or not texto.isdecimal() or int(texto) > maximo:
        raise ValueError('Número de protocolo inválido')
    return int(texto)


@dataclass
class Orden:
    identificador: int
    accion: str
    ronda: int
    envio: float = -1.0
    intentos: int = 0


class EnlaceESP32:
    def __init__(self, puerto=None, serial_factory=None):
        if serial_factory is None:
            import serial
            serial_factory = partial(abrir_serie, serial.Serial)
        self.factory = serial_factory
        self.puerto = puerto or leer_puerto()
        self.puerto_de_config = puerto is None
        self.dispositivo = ''
        self.ultimo_marcador = None
        self.con_puntaje = False
        self.sensores = None
        self.firmware_v1 = False
        self.consultado_v1 = False
        self.identificado_en = self.ultimo_btn = 0.0
        self.serie = None
        self.listo = False
        self.mensaje = 'Conectando ESP32 clásica por USB…'
        self.salidas_habilitadas = False
        self.salidas_activas_altas = True
        self.mascara_salidas = self.mascara_limites = 0
        self.mascara_botones = self.secuencia_botones = 0
        self.botones_disponibles = self.start_rearmado = False
        self.fase, self.ronda = 'WAIT', 0
        self.sesion = self.arranque = self.ultimo_id = self.secuencia_teclas = 0
        self.mascara_teclas = self.ronda_teclas = 0
        self.ordenes = deque()
        self.pendiente = None
        self.recibidos = []
        self.rx = bytearray()
        self.descartar = False
        self.reintentar = 0.0
        self.inicio = self.ultimo_rx = self.ultimo_ping = self.ultimo_hello = -1.0
        self.ultimo_teclas = -1.0
        self.teclas_cambiaron = True

    def teclas(self, mascara, ronda=0):
        if mascara not in range(4):
            raise ValueError('Máscara de paletas inválida')
        if (mascara, ronda) != (self.mascara_teclas, self.ronda_teclas):
            self.teclas_cambiaron = True
        self.mascara_teclas, self.ronda_teclas = mascara, ronda

    def ordenar(self, accion, ronda=0):
        if accion not in ACCIONES or not 0 <= ronda <= 0xFFFFFFFF:
            raise ValueError('Orden USB inválida')
        if not self.listo:
            return False
        if accion == 'STOP':
            self.ordenes.clear()
            self.pendiente = None
            self.teclas(0, 0)
        if len(self.ordenes) >= 8 or self.ultimo_id == 0xFFFFFFFF:
            self._perder('Demasiadas órdenes pendientes', time.monotonic())
            return False
        self.ultimo_id += 1
        self.ordenes.append(Orden(self.ultimo_id, accion, ronda))
        return True

    def tiene_orden(self, accion):
        return ((self.pendiente is not None and self.pendiente.accion == accion)
                or any(o.accion == accion for o in self.ordenes))

    def _escribir(self, texto):
        datos = texto.encode('ascii')
        if self.serie.write(datos) != len(datos):
            raise OSError('Escritura USB incompleta')

    def _abrir(self, ahora):
        preferencia = self.puerto
        ruta_usb = re.fullmatch(r'/dev/(?:tty(?:USB|ACM)\d+|serial/by-(?:id|path)/[^/]+)', preferencia)
        if self.puerto_de_config and ruta_usb and not os.path.exists(preferencia):
            preferencia = 'auto'
        puerto = elegir_puerto(preferencia)
        opciones = dict(port=puerto, baudrate=115200, timeout=0, write_timeout=0.08)
        if os.name == 'posix':
            opciones['exclusive'] = True
        try:
            self.serie = self.factory(**opciones)
        except OSError as error:
            raise OSError(mensaje_apertura(error, puerto)) from error
        self.dispositivo = os.path.realpath(puerto) if os.name == 'posix' else puerto
        self.firmware_v1 = self.consultado_v1 = False
        self.mascara_botones = self.secuencia_botones = 0
        self.botones_disponibles = self.start_rearmado = False
        self.sesion = secrets.randbelow(0xFFFFFFFF) + 1
        self.arranque = self.ultimo_id = self.secuencia_teclas = 0
        self.teclas(0, 0)
        self.ordenes.clear()
        self.pendiente = None
        self.rx.clear()
        self.descartar = False
        self.inicio = self.ultimo_rx = ahora
        self.ultimo_ping = self.ultimo_hello = self.ultimo_teclas = -1.0
        self.mensaje = f'USB {self.dispositivo} abierto. Identificando el firmware PB2…'

    def _perder(self, motivo, ahora):
        estaba_abierto = self.serie is not None
        if self.serie is not None:
            try:
                self.serie.close()
            except OSError:
                pass
        self.serie, self.listo = None, False
        self.ordenes.clear()
        self.pendiente = None
        self.rx.clear()
        self.mascara_salidas = self.mascara_limites = 0
        self.mascara_botones = self.secuencia_botones = 0
        self.botones_disponibles = self.start_rearmado = False
        self.con_puntaje = False
        self.sensores = None
        self.fase, self.ronda = 'WAIT', 0
        self.teclas(0, 0)
        self.reintentar = ahora + 1.0
        if motivo != self.mensaje:
            logging.warning('ESP32: %s', motivo)
        self.mensaje = motivo
        if estaba_abierto:
            self.recibidos.append({'tipo': 'DESCONECTADO', 'motivo': motivo})

    def _linea(self, linea, ahora):
        c = linea.split()
        if not c:
            return
        if not self.listo and c == ['ERR', 'UNKNOWN_COMMAND'] and not self.consultado_v1:
            # El prototipo de diagnóstico contesta al HELLO sin argumentos.
            self.consultado_v1 = True
            self._escribir('HELLO\n')
            return
        if not self.listo and c == ['HELLO', 'PINBALL_LINK_V1', 'DIAG']:
            self.firmware_v1 = True
            self.mensaje = f'USB {self.dispositivo}: firmware de diagnóstico V1. Carga el firmware de juego en la ESP32.'
            return
        if c[0] == 'READY' and (len(c) == 6 or c[6:] == ['SCORE']) and not self.listo:
            if entero(c[1]) != 2 or entero(c[2]) != self.sesion or not entero(c[3]):
                return
            self.ultimo_marcador = None
            self.con_puntaje = c[6:] == ['SCORE']
            self.sensores = None
            self.arranque = entero(c[3])
            self.salidas_habilitadas = bool(entero(c[4], 1))
            self.salidas_activas_altas = bool(entero(c[5], 1))
            self.listo = True
            self.identificado_en = ahora
            self.fase, self.ronda = 'WAIT', 0
            self.ultimo_rx = ahora
            self.mensaje = f'PB2 conectado en {self.dispositivo}. Esperando los botones.'
            self.recibidos.append({'tipo': 'CONECTADO'})
            return
        if c[0] == 'BOOT' and len(c) == 3 and self.listo:
            self._perder('ESP32 reiniciada o permiso vencido. Reconectando USB.', ahora)
            return
        if not self.listo or len(c) < 2 or entero(c[1]) != self.sesion:
            return
        if c[0] == 'BTN' and len(c) == 5:
            if entero(c[2]) != self.arranque:
                return
            secuencia, mascara = entero(c[3]), entero(c[4], 7)
            if secuencia <= self.secuencia_botones:
                return
            primera = not self.botones_disponibles
            anterior = self.mascara_botones
            self.secuencia_botones, self.mascara_botones = secuencia, mascara
            self.botones_disponibles = True
            self.ultimo_btn = ahora
            if primera:
                self.mensaje = f'ESP32 conectada en {self.dispositivo}. Botones listos.'
                logging.info('%s', self.mensaje)
            self.ultimo_rx = ahora
            if primera or mascara != anterior:
                self.recibidos.append({'tipo': 'BOTONES', 'mascara': mascara})
            # Un Start mantenido al conectar nunca arranca automaticamente.
            if not mascara & 4:
                self.start_rearmado = True
            elif not primera and not anterior & 4 and self.start_rearmado:
                self.start_rearmado = False
                self.recibidos.append({'tipo': 'BOTON_START'})
        elif c[0] == 'SNS' and len(c) == 13 and self.con_puntaje:
            self.sensores = (entero(c[2], 31), entero(c[3], 15), tuple(entero(n) for n in c[4:9]),
                             tuple(entero(n, 4095) for n in c[9:13]))
            self.ultimo_rx = ahora
        elif c[0] == 'SCR' and len(c) == 8 and self.con_puntaje:
            ronda, ms, bonos = (entero(n) for n in c[2:5])
            hall, valor, fin = entero(c[5], 4), entero(c[6], 65535), entero(c[7], 1)
            if ronda and valor <= bonos and bool(hall) == bool(valor):
                if ronda == self.ronda:
                    self.ultimo_marcador = ahora
                self.recibidos.append(dict(tipo='MARCADOR', ronda=ronda, ms=ms, bonos=bonos,
                                           hall=hall, valor=valor, fin=bool(fin)))
                self.ultimo_rx = ahora
        elif c[0] == 'STAT' and len(c) == 7:
            if entero(c[2]) != self.arranque or c[3] not in FASES:
                return
            ronda, salidas, limites = entero(c[4]), entero(c[5], 7), entero(c[6], 3)
            self.fase, self.ronda = c[3], ronda
            self.mascara_salidas, self.mascara_limites = salidas, limites
            self.ultimo_rx = ahora
        elif c[0] == 'ACK' and len(c) == 6:
            identificador, ronda = entero(c[2]), entero(c[5])
            if c[4] not in FASES or self.pendiente is None or identificador != self.pendiente.identificador:
                return
            orden = self.pendiente
            esperada = {'STOP': 'WAIT', 'COUNT': 'COUNT', 'PLAY': 'PLAY'}[orden.accion]
            if c[3] != 'OK' or c[4] != esperada or ronda != (0 if orden.accion == 'STOP' else orden.ronda):
                self._perder(f'Respuesta inválida de {orden.accion}: {c[3]}', ahora)
                return
            self.pendiente = None
            self.ultimo_marcador = ahora if orden.accion == 'PLAY' else None
            self.fase, self.ronda = c[4], ronda
            self.ultimo_rx = ahora
            self.recibidos.append({'tipo': 'CONFIRMADO', 'accion': orden.accion, 'ronda': orden.ronda})

    def poll(self, ahora=None):
        ahora = time.monotonic() if ahora is None else ahora
        self.recibidos = []
        if self.serie is None:
            if ahora < self.reintentar:
                return []
            try:
                self._abrir(ahora)
            except (OSError, ValueError) as error:
                self._perder(str(error), ahora)
                return self.recibidos
        try:
            datos = self.serie.read(min(4096, max(0, self.serie.in_waiting)))
            for b in datos:
                if self.serie is None:
                    break
                if b == 13:
                    continue
                if b == 10:
                    if not self.descartar:
                        try:
                            self._linea(self.rx.decode('ascii'), ahora)
                        except (ValueError, UnicodeError):
                            pass
                    self.rx.clear()
                    self.descartar = False
                elif 32 <= b <= 126 and not self.descartar and len(self.rx) < 127:
                    self.rx.append(b)
                else:
                    self.descartar = True
                    self.rx.clear()
            if self.serie is None:
                return self.recibidos
            if not self.listo:
                # Dejar arrancar la placa antes de volver a abrir el puerto.
                if not self.firmware_v1 and ahora - self.inicio >= ESPERA_SALUDO_S:
                    self._perder(f'USB {self.dispositivo}: sin respuesta PB2 a 115200. Reabriendo el puerto.', ahora)
                    return self.recibidos
                if ahora - self.ultimo_hello >= .4:
                    self._escribir(f'HELLO {self.sesion} 2\n')
                    self.ultimo_hello = ahora
                return self.recibidos
            if (self.con_puntaje and not self.botones_disponibles
                    and ahora - self.identificado_en >= ESPERA_BOTONES_S):
                self._perder(f'USB {self.dispositivo}: PB2 sin botones. Reabriendo el puerto.', ahora)
                return self.recibidos
            if not self.botones_disponibles and ahora - self.identificado_en >= 2:
                self.mensaje = f'PB2 conectado en {self.dispositivo}, sin mensajes BTN. Revisa el firmware de botones.'
            if self.botones_disponibles and ahora - self.ultimo_btn >= 1.0:
                self._perder('Lectura de botones interrumpida. Reconectando USB.', ahora)
                return self.recibidos
            if (self.con_puntaje and self.ultimo_marcador is not None
                    and ahora - self.ultimo_marcador >= 1.0 and not self.tiene_orden('STOP')):
                self._perder('Se interrumpió el marcador de la ESP32. Reconectando USB.', ahora)
                return self.recibidos
            if ahora - self.ultimo_rx >= 1.0:
                self._perder('Se perdió el USB. Partida cancelada.', ahora)
                return self.recibidos
            if ahora - self.ultimo_ping >= .2:
                self._escribir(f'PING {self.sesion}\n')
                self.ultimo_ping = ahora
            if self.pendiente is None and self.ordenes:
                self.pendiente = self.ordenes.popleft()
            orden = self.pendiente
            if orden is not None and (orden.envio < 0 or ahora - orden.envio >= .15):
                if orden.intentos >= 4:
                    self._perder(f'Sin confirmación de {orden.accion}. Partida cancelada.', ahora)
                else:
                    self._escribir(f'DO {self.sesion} {orden.identificador} {orden.accion} {orden.ronda}\n')
                    orden.envio = ahora
                    orden.intentos += 1
            if (self.listo and self.fase == 'PLAY' and self.ronda_teclas == self.ronda
                    and self.ronda and not self.tiene_orden('STOP')
                    and (self.teclas_cambiaron or ahora - self.ultimo_teclas >= .05)):
                if self.secuencia_teclas == 0xFFFFFFFF:
                    self._perder('Renovar sesión de teclado', ahora)
                else:
                    self.secuencia_teclas += 1
                    self._escribir(f'KEY {self.sesion} {self.ronda} {self.secuencia_teclas} {self.mascara_teclas}\n')
                    self.ultimo_teclas, self.teclas_cambiaron = ahora, False
        except (OSError, ValueError) as error:
            self._perder(f'USB: {error}', ahora)
        return self.recibidos

    def cerrar(self):
        if self.serie is not None:
            try:
                if self.listo:
                    self.ultimo_id += 1
                    self._escribir(f'DO {self.sesion} {self.ultimo_id} STOP 0\n')
            except (OSError, ValueError):
                pass
            finally:
                try:
                    self.serie.close()
                except OSError:
                    pass
                self.serie = None
        self.listo = False
