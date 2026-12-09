# Pinball UPV · Edición pública

Software para una mesa de pinball con paletas neumáticas. La Raspberry Pi muestra la cuenta regresiva, el puntaje y el récord. La ESP32 lee los botones y sensores, controla los relés y gobierna los dos servos. Ambas placas se comunican por USB a 115200 baudios.

## Requisitos

- Raspberry Pi 5 con Raspberry Pi OS, escritorio y Python 3.10 o posterior.
- ESP32 Dev Module (ESP32 WROOM-32) y un cable USB de datos.
- Arduino IDE con el paquete de placas Arduino-ESP32.

## Instalar el juego

En la terminal de Raspberry Pi OS, desde la carpeta del repositorio:

```bash
python3 scripts/empaquetar_raspberry.py
python3 Pinball_UPV_Publico.zip
```

El instalador comprueba el contenido del ZIP, conserva las partidas y los ajustes de pantalla y control, y configura el inicio automático en el escritorio. Puede pedir permisos de administrador para instalar las dependencias del sistema. En Raspberry Pi 5 configura una pausa USB de 10 segundos durante el arranque. El juego vuelve a buscar la ESP32 si se interrumpe la comunicación y ajusta la salida de audio al 100 % al abrirse.

## Programar la ESP32

Abre `esp32/Pinball_ESP32/Pinball_ESP32.ino` en Arduino IDE. Selecciona **ESP32 Dev Module**, el puerto de la placa y pulsa **Subir**. Luego conecta la ESP32 a la Raspberry por USB.

| Componente | GPIO |
| --- | --- |
| Botones izquierda, derecha y Start | 18, 19, 23 |
| Salidas de relé izquierda, derecha y lanzador | 25, 26, 27 |
| Servos 1 y 2 | 17, 13 |
| Entradas SW-420 | 34, 35, 32, 33 |
| Sensor reflectivo de caída (activo en LOW) | 16 |

Los contactos de los botones cierran a GND. Las señales de entrada del ESP32 son de 3.3 V. Los servos usan una fuente externa de 5 V y GND común con la placa. El firmware suministrado usa relés activos en LOW.

Para probar el control en banco, deja las electroválvulas sin alimentación y desconecta el aire. Abre el Monitor Serie a 115200 baudios con terminación de línea. `BOTONES`, `SENSORES` y `SERVOS` activan las pruebas individuales. `STOP` finaliza la prueba de los servos. Cierra el monitor antes de conectar la placa al juego.

## Filtro de vibración

El firmware descarta pulsos SW-420 inferiores a 1460 µs y golpes coincidentes entre distintos sensores dentro de 20 ms. Cada canal requiere 720 ms de reposo continuo para rearmarse. Actualiza el firmware y `pinball.py` juntos para conservar la sincronización.

## Jugar

Abre **Pinball Visual** en el escritorio de la Raspberry. Cuando el enlace con la ESP32 esté listo, pulsa Start. Los servos arrancan aproximadamente 4 s después de Start, barren de 0° a 180° y regresan en 1.111 s por tramo. El lanzador se activa al finalizar la cuenta (orden `PLAY`) durante un máximo de 3 s. Con el video de 7 s, el inicio se sincroniza con su duración; sin video se utiliza la cuenta de 5.25 s. Al caer la bola, los servos vuelven a 0°. Pulsa **Esc** para cerrar, **F11** para alternar pantalla completa y **M** para silenciar.

Para revisar la comunicación, cierra el juego y ejecuta:

```bash
python3 ~/Pinball_UPV_Visual/Raspberry/probar_usb.py --informe
```

## Archivos

| Ruta | Contenido |
| --- | --- |
| `Pinball_UPV_Visual/Raspberry/` | Interfaz, lógica de juego, audio y enlace USB |
| `esp32/Pinball_ESP32/` | Firmware de la ESP32 |
| `scripts/empaquetar_raspberry.py` | Construcción del ZIP instalable |

La edición pública usa la cuenta numérica, los tonos y los fondos del programa. Si tienes permiso para usar tus propios recursos, puedes añadirlos a `Pinball_UPV_Visual/Raspberry/assets/` antes de empaquetar. El código busca `cuenta_audio.wav`, `cuenta_gatitos.zip`, pistas MP3 en `musica/`, y clips con su catálogo en `easter_eggs/`. El archivo `docs/catalogo-easter-eggs.json` contiene las nueve combinaciones públicas; cópialo como `assets/easter_eggs/catalogo.json` junto con tus recursos autorizados si deseas habilitarlas. El audio `game_over.wav` es opcional y tiene un tono de respaldo.

## Licencia

El código y los recursos incluidos en este repositorio se distribuyen bajo la [licencia MIT](LICENSE). Los recursos multimedia externos conservan sus propias condiciones.
