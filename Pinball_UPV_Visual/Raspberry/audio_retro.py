"""La cuenta, las pistas de cada ronda y los efectos arcade."""
import array
import logging
import math
import random
from pathlib import Path

import pygame

ASSETS = Path(__file__).resolve().parent / 'assets'
MUESTREO = 44100
# Compensa la diferencia de nivel entre los cinco MP3 originales.
GANANCIA_PISTA = {'01.mp3': 1.40, '02.mp3': 1.15, '03.mp3': .60,
                  '04.mp3': .72, '05.mp3': 1.00}


def sintetizar(notas, pico):
    muestras = array.array('h')
    for frecuencia, segundos in notas:
        cantidad = round(MUESTREO * segundos)
        if frecuencia == 0:
            muestras.extend(array.array('h', [0]) * (2 * cantidad))
            continue
        for i in range(cantidad):
            fase = math.tau * frecuencia * i / MUESTREO
            onda = (math.sin(fase) + .25 * math.sin(2 * fase)
                    + .18 * math.sin(3 * fase)) / 1.43
            ataque = min(1.0, i / (MUESTREO * .004))
            caida = (1 - i / cantidad) ** 1.4
            muestra = round(32767 * pico * onda * ataque * caida)
            muestras.extend((muestra, muestra))
    return pygame.mixer.Sound(buffer=muestras)


class Audio:
    def __init__(self, config, silenciado=False):
        self.disponible = False
        self.silenciado = silenciado
        self.volumen = config['volumen_musica']
        self.volumen_efectos = config['volumen_efectos']
        self.pistas = sorted((ASSETS / 'musica').glob('*.mp3'))
        self.pista = self.ultima_pista = None
        self.inicio_musica = 0.0
        self.instante_bono = None
        self.nivel_musica = None
        self.secreto_activo = False
        try:
            pygame.mixer.init(MUESTREO, -16, 2, 1024, allowedchanges=0)
            self.canal_cuenta = pygame.mixer.Channel(0)
            self.canal_efecto = pygame.mixer.Channel(1)
            self.canal_secreto = pygame.mixer.Channel(2)
            ruta_intro = ASSETS / 'cuenta_audio.wav'
            if ruta_intro.is_file():
                self.intro = pygame.mixer.Sound(str(ruta_intro))
            else:
                pulsos = ((440, .12), (0, .88)) * 5 + ((880, .22),)
                self.intro = sintetizar(pulsos, .65)
            self.bono = sintetizar(((740, .064), (988, .066), (1319, .18)), .88)
            ruta_fin = ASSETS / 'game_over.wav'
            if ruta_fin.is_file():
                try:
                    self.fin = pygame.mixer.Sound(str(ruta_fin))
                except (OSError, pygame.error):
                    logging.warning('No se pudo cargar game_over.wav; se usará el tono de respaldo.')
                    self.fin = sintetizar(((415, .12), (311, .13), (208, .36)), .72)
            else:
                self.fin = sintetizar(((415, .12), (311, .13), (208, .36)), .72)
            for sonido in (self.intro, self.bono, self.fin):
                sonido.set_volume(self.volumen_efectos)
            self.disponible = True
            self.aplicar_volumen(0.0)
        except (OSError, pygame.error):
            logging.exception('No se pudo abrir la salida de audio.')
            pygame.mixer.quit()

    def aplicar_volumen(self, ahora):
        if self.disponible:
            ganancia = 0.0 if self.silenciado else 1.0
            self.canal_cuenta.set_volume(ganancia)
            self.canal_efecto.set_volume(ganancia)
            self.canal_secreto.set_volume(ganancia)
            self.actualizar(ahora)

    def actualizar(self, ahora):
        if not self.pista:
            return
        entrada = min(1.0, max(0.0, (ahora - self.inicio_musica) / .34))
        atenuacion = 1.0
        if self.instante_bono is not None:
            regreso = min(1.0, max(0.0, (ahora - self.instante_bono - .25) / .32))
            atenuacion = .27 + .73 * regreso
        gain = self.volumen * GANANCIA_PISTA.get(self.pista.name, 1.0)
        nivel = 0 if self.silenciado or self.secreto_activo else round(128 * min(1.0, gain * entrada * atenuacion))
        if nivel != self.nivel_musica:
            pygame.mixer.music.set_volume(nivel / 128)
            self.nivel_musica = nivel

    def iniciar_musica(self, ahora):
        if not self.pistas:
            return
        disponibles = [pista for pista in self.pistas if pista != self.ultima_pista]
        random.shuffle(disponibles)
        if self.ultima_pista is not None:
            disponibles.append(self.ultima_pista)
        for pista in disponibles:
            try:
                pygame.mixer.music.load(str(pista))
                pygame.mixer.music.set_volume(0.0)
                pygame.mixer.music.play(loops=-1)
            except (OSError, pygame.error) as error:
                logging.warning('No se pudo reproducir %s: %s', pista.name, error)
                continue
            self.pista = self.ultima_pista = pista
            self.inicio_musica = ahora
            self.nivel_musica = 0
            logging.info('Pista de esta partida: %s', pista.name)
            return
        logging.warning('No hay pistas MP3 reproducibles en assets/musica.')

    def tocar(self, canal, sonido):
        canal.play(sonido)
        canal.set_volume(0.0 if self.silenciado else 1.0)

    def iniciar_secreto(self, ruta, ahora):
        if not self.disponible:
            return
        try:
            sonido = pygame.mixer.Sound(str(ruta))
            sonido.set_volume(self.volumen_efectos)
            self.canal_cuenta.stop()
            self.tocar(self.canal_secreto, sonido)
        except (OSError, pygame.error) as error:
            logging.warning('No se pudo reproducir el audio del video. %s', error)
            return
        self.secreto_activo = True
        self.actualizar(ahora)

    def detener_secreto(self, ahora):
        if self.secreto_activo:
            self.canal_secreto.stop()
            self.secreto_activo = False
            self.actualizar(ahora)

    def evento(self, cambio, ahora):
        if not self.disponible:
            return
        if cambio in ('CUENTA', 'FIN', 'ESPERA'):
            self.detener()
        if cambio == 'CUENTA':
            self.tocar(self.canal_cuenta, self.intro)
        elif cambio == 'JUEGO':
            self.canal_cuenta.stop()
            self.iniciar_musica(ahora)
        elif cambio == 'PUNTOS':
            self.instante_bono = ahora
            self.actualizar(ahora)
            self.tocar(self.canal_efecto, self.bono)
        elif cambio == 'FIN':
            self.tocar(self.canal_efecto, self.fin)

    def detener(self):
        if self.disponible:
            pygame.mixer.music.stop()
            self.canal_cuenta.stop()
            self.canal_efecto.stop()
        self.pista = None
        self.instante_bono = None
