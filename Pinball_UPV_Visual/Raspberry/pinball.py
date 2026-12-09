#!/usr/bin/env python3
"""Pinball UPV para jugar con los botones y sensores de la ESP32."""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import secrets
import signal
import sys
import time

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
try:
    import pygame
except ImportError as error:
    raise SystemExit(
        f"Falta una dependencia: {error}\n"
        "En la Raspberry ejecuta:\n"
        "sudo apt install python3-pygame python3-serial"
    )

from audio_retro import Audio
from easter_eggs import EasterEgg
from motor import Estado, Partida
from instancia import bloquear
from pantalla_retro import EfectoPuntos, Pantalla, TAMANO, encajar

BASE = Path(__file__).resolve().parent
# COUNT prepara la ronda; PLAY activa el lanzador durante un maximo de 3 s.
# El barrido sigue empezando 2.5 s despues de COUNT.
LANZAR_EN_S = 1.5
MASCARA_LANZADOR = 1 << 2


def leer_configuracion():
    config = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
    if any(type(config.get(eje)) is not int or config[eje] <= 0 for eje in ("ancho", "alto")):
        raise ValueError("Configura un ancho y alto positivos para la ventana.")
    config["bolas"] = 1
    for key in ("volumen_musica", "volumen_efectos"):
        config[key] = max(0.0, min(1.0, float(config[key])))
    return config


def leer_record(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))["record"]
        return max(0, int(value))
    except (OSError, ValueError, TypeError, KeyError):
        return 0


def guardar_record(path, record):
    try:
        old = leer_record(path)
        if record <= old:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporal = path.with_suffix(".tmp")
        temporal.write_text(json.dumps({"record": record}) + "\n", encoding="utf-8")
        temporal.replace(path)
    except OSError:
        logging.exception("No se pudo guardar el récord; la pantalla puede seguir funcionando.")


class Aplicacion:
    def __init__(self, ventana=False, sin_sonido=False, sin_ayuda=False, record_path=None,
                 puerto=None, enlace=None):
        self.config = leer_configuracion()
        try:
            from enlace_esp32 import EnlaceESP32
            self.enlace = enlace if enlace is not None else EnlaceESP32(puerto)
        except ImportError as error:
            raise RuntimeError('Falta pySerial: sudo apt install python3-serial') from error
        self.ronda_usb = 0
        self.pidio_lanzador = False
        self.pidiendo_juego = False
        self.aviso_control, self.aviso_hasta = '', 0.0
        self.ultimos_limites = 0
        pygame.display.init()
        pygame.font.init()
        pygame.key.set_repeat(0)
        self.modo_ventana = ventana
        self.ventana = self.crear_ventana()
        pygame.display.set_caption('Pinball UPV')
        self.pantalla = Pantalla(BASE / 'assets')
        self.audio = Audio(self.config, sin_sonido)
        self.record_path = Path(record_path) if record_path else BASE / 'datos/record.json'
        self.record_antes = leer_record(self.record_path)
        self.partida = Partida(record=self.record_antes)
        if self.pantalla.gatitos is not None:
            self.partida.duracion_video = self.pantalla.gatitos.hasta - self.pantalla.gatitos.inicio
        self.partida.entro_en = time.monotonic()
        self.secreto = EasterEgg(BASE / 'assets' / 'easter_eggs')
        self.efecto = EfectoPuntos()
        self.ayuda = not sin_ayuda
        self.ejecutando = True

    def crear_ventana(self):
        pygame.mouse.set_visible(self.modo_ventana)
        if self.modo_ventana:
            info = pygame.display.Info()
            espacio = (min(self.config['ancho'], max(320, info.current_w-24)),
                       min(self.config['alto'], max(200, info.current_h-60)))
            return pygame.display.set_mode(encajar(TAMANO, espacio), pygame.RESIZABLE)
        return pygame.display.set_mode((0, 0), pygame.FULLSCREEN)

    def aviso(self, texto, ahora):
        self.aviso_control, self.aviso_hasta = texto, ahora + 4.0

    def reiniciar_secreto(self, ahora):
        self.secreto.reiniciar()
        self.audio.detener_secreto(ahora)

    def cambiar(self, cambio, ahora, bonos_antes=0):
        if not cambio:
            return
        if cambio == 'CUENTA':
            self.record_antes = self.partida.record
            self.reiniciar_secreto(ahora)
            self.pidio_lanzador = False
            self.pidiendo_juego = False
            self.ronda_usb = secrets.randbelow(0xFFFFFFFF) + 1
        elif cambio in ('FIN', 'ESPERA'):
            if cambio == 'ESPERA':
                self.reiniciar_secreto(ahora)
            self.enlace.ordenar('STOP')
            self.ronda_usb = 0
            self.pidio_lanzador = False
            self.pidiendo_juego = False
            guardar_record(self.record_path, self.partida.record)
        if cambio == 'PUNTOS':
            self.efecto.iniciar(bonos_antes, self.partida.puntos_extra, ahora)
        else:
            self.efecto.reiniciar()
        self.audio.evento(cambio, ahora)
        logging.info('%s · puntos=%s · pelota=%s', cambio, self.partida.puntos, self.partida.bolas)

    def accion(self, accion, ahora, valor=0):
        bonos_antes = self.partida.puntos_extra
        self.cambiar(self.partida.actuar(accion, ahora, valor), ahora, bonos_antes)

    def listo_para_inicio(self):
        return (self.enlace.listo and self.enlace.fase == 'WAIT'
                and not self.enlace.tiene_orden('STOP'))

    def leer_esp32(self, ahora):
        for evento in self.enlace.poll(ahora):
            if evento['tipo'] in ('DESCONECTADO', 'CONECTADO'):
                self.secreto.ultima_mascara = None
                self.reiniciar_secreto(ahora)
                if self.partida.estado in (Estado.CUENTA, Estado.JUEGO):
                    self.accion('VOLVER', ahora)
                self.ronda_usb, self.pidiendo_juego = 0, False
                self.aviso_hasta = 0.0
            elif evento['tipo'] == 'BOTONES':
                audio = self.secreto.recibir_botones(
                    evento['mascara'], ahora, self.partida.estado == Estado.JUEGO
                )
                if audio is not None:
                    self.audio.iniciar_secreto(audio, ahora)
            elif evento['tipo'] == 'BOTON_START':
                if self.partida.estado in (Estado.ESPERA, Estado.FIN) and self.listo_para_inicio():
                    self.accion('INICIAR', ahora)
            elif (evento['tipo'] == 'CONFIRMADO' and evento['accion'] == 'PLAY'
                    and evento['ronda'] == self.ronda_usb
                    and self.partida.estado == Estado.CUENTA and self.pidiendo_juego):
                self.cambiar(self.partida.empezar_juego(ahora, self.enlace.con_puntaje), ahora)
            elif evento['tipo'] == 'MARCADOR':
                bonos_antes = self.partida.puntos_extra
                self.cambiar(self.partida.recibir_marcador(evento, self.ronda_usb, ahora),
                             ahora, bonos_antes)
        if self.enlace.mascara_limites and self.enlace.mascara_limites != self.ultimos_limites:
            self.aviso('Límite de paleta. Suelta el botón y vuelve a pulsar.', ahora)
        self.ultimos_limites = self.enlace.mascara_limites

    def avanzar(self, ahora):
        if self.secreto.finalizar(ahora):
            self.audio.detener_secreto(ahora)
        # Deja visible el resultado hasta el siguiente Start físico.
        if self.partida.estado != Estado.FIN:
            self.partida.avanzar(ahora, autorizar=False)
        if self.partida.estado == Estado.CUENTA and self.enlace.listo:
            transcurrido = ahora - self.partida.entro_en
            termino_cuenta = transcurrido >= self.partida.duracion_video
            if not self.pidio_lanzador and termino_cuenta:
                self.accion('VOLVER', ahora)
                logging.info('Cuenta cancelada antes de activar el lanzador.')
            elif not self.pidio_lanzador and transcurrido >= LANZAR_EN_S and self.listo_para_inicio():
                # COUNT prepara la ronda y los servos; el lanzador espera PLAY.
                self.pidio_lanzador = self.enlace.ordenar('COUNT', self.ronda_usb)
            elif (termino_cuenta and not self.pidiendo_juego and self.enlace.fase == 'COUNT'
                    and self.enlace.ronda == self.ronda_usb and not self.enlace.tiene_orden('COUNT')
                    and not (self.enlace.mascara_salidas & MASCARA_LANZADOR)):
                self.pidiendo_juego = self.enlace.ordenar('PLAY', self.ronda_usb)
        if self.partida.estado == Estado.JUEGO:
            self.efecto.actualizar_tiempo(self.partida.puntos - self.partida.puntos_extra, ahora)
        self.audio.actualizar(ahora)

    def entrada(self, evento, ahora):
        if evento.type == pygame.QUIT:
            self.ejecutando = False
            return
        if evento.type != pygame.KEYDOWN:
            return
        tecla = evento.key
        if tecla == pygame.K_ESCAPE:
            self.ejecutando = False
        elif tecla == pygame.K_F11:
            if self.partida.estado in (Estado.CUENTA, Estado.JUEGO):
                self.accion('VOLVER', ahora)
            self.modo_ventana = not self.modo_ventana
            self.ventana = self.crear_ventana()
        elif tecla in (pygame.K_m, ord('M')):
            self.audio.silenciado = not self.audio.silenciado
            self.audio.aplicar_volumen(ahora)
        elif tecla in (pygame.K_PLUS, pygame.K_EQUALS, pygame.K_KP_PLUS,
                       pygame.K_MINUS, pygame.K_KP_MINUS):
            paso = -.05 if tecla in (pygame.K_MINUS, pygame.K_KP_MINUS) else .05
            self.audio.volumen = max(0.0, min(1.0, self.audio.volumen + paso))
            self.audio.aplicar_volumen(ahora)

    def dibujar(self, ahora):
        estado = self.partida.estado
        if estado in (Estado.JUEGO, Estado.FIN) and self.secreto.visible(ahora):
            self.pantalla.easter_egg(self.partida, ahora, self.secreto.cuadro(ahora))
        elif estado == Estado.ESPERA:
            self.pantalla.inicio()
        elif estado == Estado.CUENTA:
            transcurrido = max(0.0, ahora - self.partida.entro_en)
            self.pantalla.cuenta(self.partida.cuenta_actual(ahora), transcurrido)
        elif estado == Estado.FIN:
            self.pantalla.resultado(self.partida, self.record_antes)
        else:
            self.pantalla.marcador(self.partida, ahora, self.efecto, self.record_antes)
        self.pantalla.aviso(self.ayuda_visible(ahora))
        self.pantalla.indicador_esp32(self.enlace.listo)
        self.pantalla.presentar(self.ventana)

    def ayuda_visible(self, ahora):
        if ahora < self.aviso_hasta:
            return self.aviso_control
        if self.audio.silenciado or not self.audio.disponible or not self.ayuda:
            return ''
        return 'M SILENCIO   ·   ESC SALIR'

    def ejecutar(self, frame_hook=None):
        reloj = pygame.time.Clock()
        try:
            while self.ejecutando:
                ahora = time.monotonic()
                for evento in pygame.event.get():
                    self.entrada(evento, ahora)
                if not self.ejecutando:
                    break
                ahora = time.monotonic()
                self.leer_esp32(ahora)
                self.avanzar(ahora)
                self.dibujar(ahora)
                if frame_hook is not None:
                    frame_hook(self, ahora)
                reloj.tick(60)
        finally:
            self.cerrar()

    def cerrar(self):
        guardar_record(self.record_path, self.partida.record)
        self.enlace.cerrar()
        self.reiniciar_secreto(time.monotonic())
        self.audio.detener()
        self.pantalla.cerrar()
        pygame.quit()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ventana", "--windowed", action="store_true", help="Abrir una ventana de prueba")
    parser.add_argument("--sin-sonido", "--mute", action="store_true", help="Comenzar con audio silenciado")
    parser.add_argument("--sin-ayuda", action="store_true", help="Ocultar la línea de controles de prueba")
    parser.add_argument("--esp32", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--puerto", help="USB de la ESP32; por defecto detección automática")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    bloqueo = None
    try:
        try:
            bloqueo = bloquear(BASE)
        except BlockingIOError:
            logging.error("Hay un pinball o una prueba abierta. Cierra el juego con Esc o la prueba con Ctrl+C.")
            return 2
        app = Aplicacion(args.ventana, args.sin_sonido, args.sin_ayuda,
                         puerto=args.puerto)
        def pedir_salida(_senal, _marco):
            app.ejecutando = False

        signal.signal(signal.SIGINT, pedir_salida)
        signal.signal(signal.SIGTERM, pedir_salida)
        app.ejecutar()
    except (OSError, ValueError, RuntimeError, pygame.error):
        logging.exception("No se pudo abrir la interfaz. Revisa este mensaje y las dependencias.")
        pygame.quit()
        return 1
    finally:
        if bloqueo is not None:
            bloqueo.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
