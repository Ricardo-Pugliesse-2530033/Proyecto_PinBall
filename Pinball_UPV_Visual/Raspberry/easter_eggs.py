"""Combinaciones de botones físicos y reproducción de videos del pinball."""
from bisect import bisect_right
from collections import deque
from io import BytesIO
import json
import logging
from zipfile import BadZipFile, ZipFile

import pygame


class Reproduccion:
    def __init__(self, ruta, ahora):
        self.archivo = ZipFile(ruta)
        try:
            datos = json.loads(self.archivo.read('cuadros.json'))
            self.tiempos, self.nombres = zip(*datos['cuadros'])
            self.inicio = ahora
            self.hasta = ahora + float(datos['duracion'])
            self.ultimo = None
            self.superficie = self.cuadro(ahora)
        except BaseException:
            self.archivo.close()
            raise

    def cuadro(self, ahora):
        indice = max(0, bisect_right(self.tiempos, ahora - self.inicio) - 1)
        nombre = self.nombres[indice]
        if nombre != self.ultimo:
            self.superficie = pygame.image.load(
                BytesIO(self.archivo.read(nombre)), 'cuadro.jpg'
            ).convert()
            self.ultimo = nombre
        return self.superficie

    def cerrar(self):
        self.archivo.close()


class EasterEgg:
    def __init__(self, carpeta):
        self.carpeta = carpeta
        try:
            catalogo = json.loads((carpeta / 'catalogo.json').read_text(encoding='utf-8'))
        except FileNotFoundError:
            catalogo = []
        self.combinaciones = {
            tuple(map(tuple, entrada['combinacion'])): entrada for entrada in catalogo
        }
        if () in self.combinaciones or len(self.combinaciones) != len(catalogo):
            raise ValueError('Hay combinaciones vacías o duplicadas en el catálogo de videos.')
        self.grupos = deque(maxlen=max(map(len, self.combinaciones), default=1))
        self.ultima_mascara = None
        self.reproduccion = None

    def reiniciar(self):
        self.grupos.clear()
        if self.reproduccion is not None:
            self.reproduccion.cerrar()
            self.reproduccion = None

    def visible(self, ahora):
        return self.reproduccion is not None and ahora < self.reproduccion.hasta

    def finalizar(self, ahora):
        if self.reproduccion is not None and not self.visible(ahora):
            self.reiniciar()
            return True
        return False

    def recibir_botones(self, mascara, ahora, en_juego):
        anterior = self.ultima_mascara
        self.ultima_mascara = mascara
        if not self.combinaciones or anterior is None or not en_juego or self.reproduccion is not None:
            return None
        pulsado = mascara & ~anterior
        if not pulsado:
            return None
        if pulsado != mascara or mascara not in (1, 2, 4):
            self.grupos.clear()
            return None

        # Un grupo completo exige la cantidad exacta de pulsaciones consecutivas.
        if self.grupos and self.grupos[-1][0] == pulsado:
            _, cantidad = self.grupos[-1]
            self.grupos[-1] = (pulsado, cantidad + 1)
        else:
            self.grupos.append((pulsado, 1))

        grupos = tuple(self.grupos)
        for combinacion, entrada in self.combinaciones.items():
            if grupos[-len(combinacion):] != combinacion:
                continue
            self.grupos.clear()
            try:
                self.reproduccion = Reproduccion(self.carpeta / entrada['video'], ahora)
            except (OSError, BadZipFile, ValueError, KeyError, pygame.error) as error:
                logging.warning('No se pudo abrir el video de %s. %s', entrada['nombre'], error)
                return None
            return self.carpeta / entrada['audio']
        return None

    def cuadro(self, ahora):
        return self.reproduccion.cuadro(ahora)
