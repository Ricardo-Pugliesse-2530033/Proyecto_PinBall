"""Pantallas de estrellas y datos en vivo del Pinball UPV."""
from functools import lru_cache
import logging
from zipfile import BadZipFile

import pygame
from easter_eggs import Reproduccion
from motor import Estado

TAMANO = (1280, 720)
FONDO = (8, 13, 43)
CREMA = (255, 244, 190)
MENTA = (67, 243, 175)
FUCSIA = (251, 7, 147)
COBALTO = (18, 69, 255)
AMBAR = (255, 186, 72)
USB_CONECTADO = (41, 129, 255)
USB_DESCONECTADO = (255, 147, 39)
POSICION_USB = (24, TAMANO[1] - 24)
ERRORES_VIDEO = (OSError, BadZipFile, ValueError, KeyError, pygame.error)

# Segmentos del marcador. Los vértices se dan respecto a una altura de 100.
SEGMENTOS = {
    'a': ((11, 0), (49, 0), (55, 6), (49, 12), (11, 12), (5, 6)),
    'b': ((51, 14), (57, 8), (57, 43), (51, 49), (46, 44), (46, 19)),
    'c': ((51, 51), (57, 57), (57, 92), (51, 86), (46, 81), (46, 56)),
    'd': ((11, 88), (49, 88), (55, 94), (49, 100), (11, 100), (5, 94)),
    'e': ((3, 57), (9, 51), (14, 56), (14, 81), (9, 86), (3, 92)),
    'f': ((3, 8), (9, 14), (14, 19), (14, 44), (9, 49), (3, 43)),
    'g': ((11, 44), (49, 44), (55, 50), (49, 56), (11, 56), (5, 50)),
}
DIGITOS = ('abcdef', 'bc', 'abged', 'abgcd', 'fgbc', 'afgcd',
          'afgecd', 'abc', 'abcdefg', 'abfgcd')

def encajar(origen, destino):
    escala = min(destino[0] / origen[0], destino[1] / origen[1])
    return max(1, round(origen[0] * escala)), max(1, round(origen[1] * escala))


@lru_cache(maxsize=128)
def glifo_digital(caracter, alto, color):
    unidad = alto / 100
    ancho = max(1, round((23 if caracter == ':' else 69) * unidad))
    imagen = pygame.Surface((ancho, alto), pygame.SRCALPHA)
    if caracter == ':':
        radio = max(1, round(alto * .064))
        for y in (.35, .65):
            pygame.draw.circle(imagen, color, (ancho // 2, round(alto * y)), radio)
    else:
        for segmento in DIGITOS[int(caracter)]:
            puntos = [(round((x + (100 - y) * .10) * unidad), round(y * unidad))
                      for x, y in SEGMENTOS[segmento]]
            pygame.draw.polygon(imagen, color, puntos)
    return imagen


class EfectoPuntos:
    DURACION_CONTEO = .28
    DURACION_DESTELLO = 1.15
    DURACION_TIC = .36

    def __init__(self):
        self.reiniciar()

    def reiniciar(self):
        self.instante = self.instante_tiempo = None
        self.base_tiempo = self.incremento_tiempo = 0
        self.desde = self.hasta = self.incremento = 0

    def actualizar_tiempo(self, puntos, ahora):
        if puntos > self.base_tiempo:
            self.incremento_tiempo = puntos - self.base_tiempo
            self.instante_tiempo = ahora
        self.base_tiempo = puntos

    def transcurrido(self, ahora):
        return float('inf') if self.instante is None else max(0, ahora - self.instante)

    def bonos_visibles(self, acumulados, ahora):
        t = self.transcurrido(ahora) / self.DURACION_CONTEO
        if t >= 1.0 or acumulados != self.hasta:
            return acumulados
        avance = 1 - (1 - t) ** 3
        return self.desde + int((self.hasta - self.desde) * avance)

    def iniciar(self, anterior, acumulados, ahora):
        if acumulados <= anterior:
            return
        self.desde = self.bonos_visibles(anterior, ahora)
        suma_previa = self.incremento if self.transcurrido(ahora) <= .14 else 0
        self.incremento = suma_previa + acumulados - anterior
        self.hasta = acumulados
        self.instante = ahora


class Pantalla:
    CAJA_PUNTAJE = pygame.Rect(256, 209, 724, 194)
    CAJA_TIEMPO = pygame.Rect(225, 510, 332, 104)
    CAJA_RECORD = pygame.Rect(646, 510, 366, 104)
    VENTANA_VIDEO = pygame.Rect(36, 25, 1208, 590)

    def __init__(self, assets):
        self.lienzo = pygame.Surface(TAMANO).convert()
        self.fuente_rotulo = pygame.font.Font(None, 44)
        self.fuente_rotulo.set_bold(True)
        self.fuente_rotulo.set_italic(True)
        self.fuente_bono = pygame.font.Font(None, 66)
        self.fuente_bono.set_bold(True)
        self.fuente_bono.set_italic(True)
        self.fuente_aviso = pygame.font.Font(None, 23)
        self.fondos = {}
        for nombre in ('inicio', 'cuenta', 'marcador', 'resultado'):
            ruta = assets / 'estrellas' / f'{nombre}.png'
            if ruta.is_file():
                imagen = pygame.image.load(str(ruta)).convert()
                self.fondos[nombre] = pygame.transform.smoothscale(imagen, TAMANO)
            else:
                self.fondos[nombre] = self.fondo_basico(nombre)
        self.gatitos = None
        try:
            self.gatitos = Reproduccion(assets / 'cuenta_gatitos.zip', 0.0)
        except FileNotFoundError:
            pass
        except ERRORES_VIDEO as error:
            logging.warning('La cuenta usará números en pantalla. No se pudo abrir el video: %s', error)
        self.ultimo_cuadro = self.video_escalado = None

    def fondo_basico(self, nombre):
        fondo = pygame.Surface(TAMANO).convert()
        fondo.fill(FONDO)
        marco = fondo.get_rect().inflate(-124, -86)
        pygame.draw.rect(fondo, MENTA, marco, width=3, border_radius=22)
        titulos = {
            'inicio': 'PINBALL UPV',
            'cuenta': 'CUENTA REGRESIVA',
            'marcador': 'PUNTAJE',
            'resultado': 'FIN DE PARTIDA',
        }
        rotulos = [(titulos[nombre], 640, 124)]
        if nombre == 'inicio':
            rotulos.append(('PULSA START', 640, 410))
        elif nombre == 'marcador':
            rotulos.extend((('TIEMPO', self.CAJA_TIEMPO.centerx, 476),
                            ('RÉCORD', self.CAJA_RECORD.centerx, 476)))
        for texto, x, y in rotulos:
            imagen = self.fuente_rotulo.render(texto, True, MENTA)
            fondo.blit(imagen, imagen.get_rect(center=(x, y)))
        return fondo

    def digital(self, texto, caja, color=CREMA):
        unidades = sum(23 if c == ':' else 69 for c in texto) + 5 * (len(texto) - 1)
        alto = max(1, min(caja.height, (caja.width - len(texto)) * 100 // unidades))
        glifos = [glifo_digital(c, alto, color) for c in texto]
        espacio = max(1, round(alto * .05))
        ancho = sum(g.get_width() for g in glifos) + espacio * (len(glifos) - 1)
        x, y = caja.centerx - ancho // 2, caja.centery - alto // 2
        for glifo in glifos:
            self.lienzo.blit(glifo, (x, y))
            x += glifo.get_width() + espacio

    def rotulo(self, texto, centro, color=MENTA, ancho_max=760):
        imagen = self.fuente_rotulo.render(texto, True, color)
        if imagen.get_width() > ancho_max:
            imagen = pygame.transform.smoothscale(imagen, encajar(imagen.get_size(), (ancho_max, 44)))
        self.lienzo.blit(imagen, imagen.get_rect(center=centro))

    def inicio(self):
        self.lienzo.blit(self.fondos['inicio'], (0, 0))

    def cuenta(self, numero, transcurrido=0.0):
        self.lienzo.blit(self.fondos['cuenta'], (0, 0))
        if self.gatitos is not None:
            try:
                cuadro = self.gatitos.cuadro(transcurrido)
            except ERRORES_VIDEO as error:
                logging.warning('La cuenta sigue con números. Falló un fotograma: %s', error)
                self.cerrar()
            else:
                # El clip ya incluye 5, 4, 3, 2, 1 y «¡YA!».
                marco = cuadro.get_rect(center=(TAMANO[0] // 2, 380))
                pygame.draw.rect(self.lienzo, FONDO, marco.inflate(12, 12), border_radius=5)
                pygame.draw.rect(self.lienzo, MENTA, marco.inflate(6, 6), 2, border_radius=4)
                self.lienzo.blit(cuadro, marco)
                return
        self.digital(str(numero), pygame.Rect(390, 140, 500, 440), MENTA)

    def cerrar(self):
        if self.gatitos is not None:
            self.gatitos.cerrar()
            self.gatitos = None

    def marcador(self, partida, ahora, efecto, record_antes):
        self.lienzo.blit(self.fondos['marcador'], (0, 0))
        bonos = efecto.bonos_visibles(partida.puntos_extra, ahora)
        total = partida.puntos - partida.puntos_extra + bonos
        tic = efecto.instante_tiempo is not None and ahora - efecto.instante_tiempo < efecto.DURACION_TIC
        self.digital(f'{total:06d}', self.CAJA_PUNTAJE, MENTA if tic else CREMA)
        if tic:
            imagen = self.fuente_rotulo.render(f'+{efecto.incremento_tiempo}', True, MENTA)
            self.lienzo.blit(imagen, imagen.get_rect(center=(1133, 387)))
        segundos = int(partida.tiempo_juego(ahora))
        self.digital(f'{segundos // 60:02d}:{segundos % 60:02d}', self.CAJA_TIEMPO)
        self.digital(f'{max(record_antes, total):06d}', self.CAJA_RECORD)
        self.dibujar_bono(efecto, ahora)

    def dibujar_bono(self, efecto, ahora):
        fase = efecto.transcurrido(ahora) / efecto.DURACION_DESTELLO
        if fase >= 1:
            return
        entrada = min(1.0, fase / .16)
        placa = pygame.Surface((198, 84), pygame.SRCALPHA)
        borde = ((15, 0), (184, 0), (197, 13), (197, 70),
                 (184, 83), (15, 83), (0, 68), (0, 15))
        pygame.draw.polygon(placa, (25, 17, 44), borde)
        pygame.draw.polygon(placa, AMBAR, borde, 3)
        pygame.draw.rect(placa, (79, 52, 68), (17, 70, 164, 4), border_radius=2)
        pygame.draw.rect(placa, AMBAR, (17, 70, round(164 * (1 - fase)), 4), border_radius=2)
        texto = self.fuente_bono.render(f'+{efecto.incremento}', True, CREMA)
        if texto.get_width() > 172:
            texto = pygame.transform.smoothscale(texto, encajar(texto.get_size(), (172, 54)))
        placa.blit(texto, texto.get_rect(center=(99, 36)))
        placa.set_alpha(round(255 * min(1.0, (1.0 - fase) / .22)))
        self.lienzo.blit(placa, (1034 + round(22 * (1 - entrada)**3), 275 - round(12 * fase)))

    def resultado(self, partida, record_antes):
        self.lienzo.blit(self.fondos['resultado'], (0, 0))
        self.digital(f'{partida.puntos:06d}', pygame.Rect(254, 275, 772, 171))
        etiqueta = 'NUEVO RÉCORD' if partida.puntos > record_antes else 'RÉCORD'
        self.rotulo(f'{etiqueta}  {partida.record:06d}', (640, 483))

    def easter_egg(self, partida, ahora, cuadro):
        self.lienzo.fill(FONDO)
        if cuadro is not self.ultimo_cuadro:
            tamano = encajar(cuadro.get_size(), self.VENTANA_VIDEO.size)
            self.video_escalado = pygame.transform.smoothscale(cuadro, tamano)
            self.ultimo_cuadro = cuadro
        self.lienzo.blit(self.video_escalado, self.video_escalado.get_rect(center=self.VENTANA_VIDEO.center))
        segundos = int(partida.tiempo_juego(ahora))
        self.rotulo('PUNTAJE', (155, 652), ancho_max=170)
        self.digital(f'{partida.puntos:06d}', pygame.Rect(260, 632, 285, 50))
        self.digital(f'{segundos // 60:02d}:{segundos % 60:02d}', pygame.Rect(600, 632, 210, 50))
        if partida.estado == Estado.FIN:
            self.rotulo('FIN DE PARTIDA', (1030, 652), FUCSIA, ancho_max=330)

    def aviso(self, texto):
        if texto:
            imagen = self.fuente_aviso.render(texto, True, CREMA)
            rect = imagen.get_rect(bottomright=(TAMANO[0] - 24, TAMANO[1] - 17))
            pygame.draw.rect(self.lienzo, FONDO, rect.inflate(14, 8), border_radius=4)
            self.lienzo.blit(imagen, rect)

    def indicador_esp32(self, conectada):
        pygame.draw.circle(self.lienzo, FONDO, POSICION_USB, 10)
        color = USB_CONECTADO if conectada else USB_DESCONECTADO
        pygame.draw.circle(self.lienzo, color, POSICION_USB, 6)

    def presentar(self, ventana):
        ancho, alto = ventana.get_size()
        size = encajar(TAMANO, (ancho, alto))
        ventana.fill((0, 0, 0))
        imagen = self.lienzo if size == TAMANO else pygame.transform.smoothscale(self.lienzo, size)
        ventana.blit(imagen, ((ancho - size[0]) // 2, (alto - size[1]) // 2))
        pygame.display.flip()
