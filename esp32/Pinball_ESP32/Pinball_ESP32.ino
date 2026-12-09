/*
 * Pinball UPV · ESP32 Dev Module (WROOM-32)
 *
 * Botones activos en LOW: izquierda 18, derecha 19, Start 23.
 * Relés activos en LOW: izquierda 25, derecha 26, lanzador 27.
 * Servos en GPIO17 y GPIO13, con fuente externa de 5 V y GND común.
 * SW-420: señales DO de 3.3 V en GPIO34, 35, 32 y 33.
 * Sensor reflectivo de caída: OUT de 3.3 V en GPIO16, activo en LOW.
 *
 * USB a 115200 baudios. Para pruebas con el monitor serie, usa
 * BOTONES, SENSORES, SERVOS o STOP con terminación de línea.
 * Prueba el control con las electroválvulas sin alimentación ni aire.
 */
#include <Arduino.h>
#if defined(ARDUINO_ARCH_ESP32) && !defined(CONFIG_IDF_TARGET_ESP32)
#error "Este pinout requiere ESP32 clasica WROOM-32: selecciona ESP32 Dev Module."
#endif
#ifndef PINBALL_HOST_TEST
#include <Wire.h>
#include <esp_arduino_version.h>
#endif
#include <esp_random.h>
#include <esp_timer.h>
#include <errno.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

// CONFIGURACION
// ESP32 clásico WROOM-32 / Arduino IDE: ESP32 Dev Module.
// Tres pulsadores secos entre COM/GND y NO/GPIO, con INPUT_PULLUP.
#ifndef PINBALL_HABILITAR_SALIDAS
#define PINBALL_HABILITAR_SALIDAS 1
#endif
constexpr uint8_t PIN_RELES[3] = {25, 26, 27}; // izquierda, derecha, lanzador
constexpr uint8_t PIN_BOTONES[3] = {18, 19, 23}; // izquierda, derecha, Start
constexpr uint32_t ANTIRREBOTE_MS = 25;

struct ServoObstaculo {
  const uint8_t pin;
  const uint8_t canalPwm;
  const uint16_t pulsoReposoUs;
  const uint16_t pulso180Us;
  bool configurado = false;
  uint16_t ultimoPulsoUs = 0;

  constexpr ServoObstaculo(uint8_t pin, uint8_t canalPwm, uint16_t pulsoReposoUs,
                           uint16_t pulso180Us)
      : pin(pin), canalPwm(canalPwm), pulsoReposoUs(pulsoReposoUs),
        pulso180Us(pulso180Us) {}
};

// Arduino-ESP32 2.x usa el canal indicado. En 3.x, LEDC lo asigna al conectar el GPIO.
// Calibra el pulso de 0° y el de 180° de cada servo con el brazo libre.
ServoObstaculo servosObstaculos[] = {
  {17, 0, 1000, 2000}, // Obstáculo 1
  {13, 1, 1000, 2000}, // Obstáculo 2
};
constexpr uint32_t SERVO_FRECUENCIA_HZ = 50;
constexpr uint8_t SERVO_PWM_BITS = 16;
constexpr uint32_t SERVO_TRAMO_MS = 1111; // 5000 ms / 4.5, al milisegundo más cercano.
// La Raspberry pide COUNT a los 1.5 s. El barrido empieza alrededor de los 4 s.
constexpr uint32_t RETARDO_SERVOS_DESDE_COUNT_MS = 2500;

// false corresponde a relés activos en LOW. Usa true si la interfaz invierte la señal.
constexpr bool SALIDA_ACTIVA_EN_ALTO = false;
// Límites de tiempo para las pruebas con relés.
constexpr uint32_t PULSO_LANZADOR_MS = 3000;
constexpr uint32_t MAX_PALETA_MS = 1500;
constexpr uint32_t TIEMPO_SIN_TECLAS_MS = 250;
constexpr uint32_t TIEMPO_SIN_PC_MS = 750;
static_assert(PULSO_LANZADOR_MS > 0 && PULSO_LANZADOR_MS <= 5000, "Revisar pulso");
static_assert(MAX_PALETA_MS > 0 && MAX_PALETA_MS <= 5000, "Revisar limite");

// SW-420 de puntaje (DO). Los ajustes aplican a cada módulo por separado.
constexpr uint8_t PIN_SW420[4] = {34, 35, 32, 33};
constexpr bool SENSOR_HABILITADO[4] = {true, true, true, true}; // false si queda desconectado
constexpr uint16_t PUNTOS_SENSOR[4] = {50, 100, 200, 250};
constexpr uint32_t REARME_MS = 720;         // Silencio continuo necesario tras un golpe.
constexpr uint32_t DURACION_TRUE_MS = 150;  // Tiempo del indicador en el Monitor Serie.
constexpr uint32_t PULSO_MINIMO_US = 1460;  // Duración mínima activa en DO.
constexpr uint32_t VENTANA_VIBRACION_US = 20000; // Descarta golpes casi simultáneos en distintos sensores.
constexpr uint32_t ESPERA_INICIAL_MS = 250; // Mantén quieta la mesa al encender.
constexpr bool POLARIDAD_AUTOMATICA = true;
constexpr uint8_t NIVEL_ACTIVO_MANUAL[4] = {LOW, LOW, LOW, LOW};
constexpr uint8_t PIN_CAIDA = 16;           // OUT del reflectivo, activo LOW.
constexpr uint32_t FILTRO_CAIDA_MS = 5;     // Tiempo mínimo con pelota.
constexpr uint32_t REARME_CAIDA_MS = 20;    // Tiempo mínimo con el canal libre.
constexpr uint8_t MASCARA_CAIDA = 1u << 4;  // Bit de la caída en el protocolo USB.
constexpr uint8_t PUNTOS_POR_SEGUNDO = 5;
constexpr uint32_t BAUDIOS = 115200;
constexpr uint64_t REARME_US = uint64_t(REARME_MS) * 1000;

// Protege los estados que comparten las interrupciones y el bucle principal.
static portMUX_TYPE muxSensores = portMUX_INITIALIZER_UNLOCKED;

class Sensores {
 public:
  uint8_t activos = 0, habilitados = 0;
  uint32_t pases[5] = {};

  void iniciar() {
    pinMode(PIN_CAIDA, INPUT_PULLUP);
    caidaCruda = digitalRead(PIN_CAIDA) == LOW;
    if (caidaCruda) activos |= MASCARA_CAIDA;
    for (int i = 0; i < 4; ++i) {
      if (!SENSOR_HABILITADO[i]) continue;
      habilitados |= 1u << i;
      pinMode(PIN_SW420[i], INPUT); // GPIO34 y GPIO35 no tienen pull-up interno.
    }

    delay(ESPERA_INICIAL_MS);
    uint8_t lecturasAltas[4] = {};
    constexpr uint8_t muestrasPolaridad = 9;
    if (POLARIDAD_AUTOMATICA) {
      for (uint8_t muestra = 0; muestra < muestrasPolaridad; ++muestra) {
        for (int i = 0; i < 4; ++i) {
          if (SENSOR_HABILITADO[i] && digitalRead(PIN_SW420[i]) == HIGH) ++lecturasAltas[i];
        }
        if (muestra + 1 < muestrasPolaridad) delay(2);
      }
    }

    for (int i = 0; i < 4; ++i) {
      if (!SENSOR_HABILITADO[i]) continue;
      Entrada& entrada = entradasSW[i];
      entrada.pin = PIN_SW420[i];
      entrada.nivelActivo = NIVEL_ACTIVO_MANUAL[i];
      if (POLARIDAD_AUTOMATICA) {
        entrada.nivelActivo = lecturasAltas[i] > muestrasPolaridad / 2 ? LOW : HIGH;
      }
      entrada.activa = digitalRead(entrada.pin) == entrada.nivelActivo;
      entrada.esperandoReposo = entrada.activa;
      attachInterruptArg(digitalPinToInterrupt(entrada.pin), cambioVibracion, &entrada, CHANGE);
    }
  }

  uint8_t ocupados() const {
    uint8_t mascara = (activos & MASCARA_CAIDA) | (caidaCruda ? MASCARA_CAIDA : 0);
    portENTER_CRITICAL(&muxSensores);
    for (int i = 0; i < 4; ++i) {
      const Entrada& entrada = entradasSW[i];
      if (entrada.activa || entrada.pendiente) mascara |= 1u << i;
    }
    portEXIT_CRITICAL(&muxSensores);
    return mascara;
  }

  uint8_t actualizar(uint32_t ahora) {
    uint8_t flancos = 0;
    portENTER_CRITICAL(&muxSensores);
    const uint64_t ahoraUs = esp_timer_get_time();
    for (Entrada& entrada : entradasSW) {
      if (entrada.midiendoPulso && ahoraUs - entrada.inicioPulsoUs >= PULSO_MINIMO_US) {
        entrada.registrarGolpe(entrada.inicioPulsoUs + PULSO_MINIMO_US);
      }
    }
    for (int i = 0; i < 4; ++i) {
      Entrada& entrada = entradasSW[i];
      if (!entrada.pendiente || ahoraUs - entrada.golpeUs < VENTANA_VIBRACION_US) continue;
      entrada.pendiente = false;
      if (!hayCoincidencia(i)) flancos |= 1u << i;
    }
    portEXIT_CRITICAL(&muxSensores);

    // El indicador true es temporal. Cada evento suma una sola vez.
    for (int i = 0; i < 4; ++i) {
      const uint8_t bit = 1u << i;
      if (flancos & bit) {
        activos |= bit;
        inicioTrueMs[i] = ahora;
      } else if ((activos & bit) && uint32_t(ahora - inicioTrueMs[i]) >= DURACION_TRUE_MS) {
        activos &= ~bit;
      }
    }

    const bool lectura = digitalRead(PIN_CAIDA) == LOW;
    if (lectura != caidaCruda) {
      caidaCruda = lectura;
      cambioCaida = ahora;
    }
    const uint32_t filtroCaidaMs = caidaCruda ? FILTRO_CAIDA_MS : REARME_CAIDA_MS;
    if (uint32_t(ahora - cambioCaida) >= filtroCaidaMs) {
      if (caidaCruda && !(activos & MASCARA_CAIDA)) flancos |= MASCARA_CAIDA;
      activos = (activos & ~MASCARA_CAIDA) | (caidaCruda ? MASCARA_CAIDA : 0);
    }
    for (int i = 0; i < 5; ++i)
      if (flancos & (1u << i)) ++pases[i];
    return flancos;
  }

 private:
  struct Entrada {
    uint8_t pin = 0, nivelActivo = LOW;
    bool activa = false, esperandoReposo = false, midiendoPulso = false, pendiente = false;
    uint64_t inicioReposoUs = 0, inicioPulsoUs = 0;
    uint64_t golpeUs = UINT64_MAX;

    void registrarGolpe(uint64_t instanteUs);
  };

  // Consultar con muxSensores tomado. Cada canal conserva su marca incluso después de evaluarla.
  bool hayCoincidencia(int canal) const {
    const uint64_t golpeUs = entradasSW[canal].golpeUs;
    for (int i = 0; i < 4; ++i) {
      const uint64_t otroUs = entradasSW[i].golpeUs;
      if (i == canal || otroUs == UINT64_MAX) continue;
      const uint64_t separacionUs = golpeUs < otroUs ? otroUs - golpeUs : golpeUs - otroUs;
      if (separacionUs < VENTANA_VIBRACION_US) return true;
    }
    return false;
  }

  static void cambioVibracion(void* dato);

  Entrada entradasSW[4];
  uint32_t inicioTrueMs[4] = {};
  bool caidaCruda = false;
  uint32_t cambioCaida = 0;
};

void IRAM_ATTR Sensores::Entrada::registrarGolpe(uint64_t instanteUs) {
  golpeUs = instanteUs;
  pendiente = true;
  midiendoPulso = false;
  esperandoReposo = true;
}

// La definición fuera de la clase conserva los literales de la ISR en IRAM con Xtensa.
void IRAM_ATTR Sensores::cambioVibracion(void* dato) {
  Entrada& entrada = *static_cast<Entrada*>(dato);
  const bool activa = digitalRead(entrada.pin) == entrada.nivelActivo;
  portENTER_CRITICAL_ISR(&muxSensores);
  if (activa != entrada.activa) {
    const uint64_t ahoraUs = esp_timer_get_time();
    entrada.activa = activa;
    if (activa) {
      if (!entrada.esperandoReposo || ahoraUs - entrada.inicioReposoUs >= REARME_US) {
        entrada.esperandoReposo = false;
        if (PULSO_MINIMO_US) {
          entrada.inicioPulsoUs = ahoraUs;
          entrada.midiendoPulso = true;
        } else {
          entrada.registrarGolpe(ahoraUs);
        }
      }
    } else {
      if (PULSO_MINIMO_US && entrada.midiendoPulso && ahoraUs - entrada.inicioPulsoUs >= PULSO_MINIMO_US) {
        entrada.registrarGolpe(entrada.inicioPulsoUs + PULSO_MINIMO_US);
      }
      entrada.midiendoPulso = false;
      // Cualquier rebote vuelve a iniciar la ventana de reposo al terminar.
      entrada.inicioReposoUs = ahoraUs;
    }
  }
  portEXIT_CRITICAL_ISR(&muxSensores);
}

struct Marcador {
  uint32_t ronda = 0, inicio = 0, ms = 0, bonos = 0;
  uint8_t ultimoSensor = 0;
  bool final = false, publicar = false;
  uint32_t total() const { return PUNTOS_POR_SEGUNDO * (ms / 1000) + bonos; }
  void iniciar(uint32_t id, uint32_t ahora) {
    *this = Marcador();
    ronda = id;
    inicio = ahora;
    publicar = true;
  }
  void actualizar(uint8_t flancos, uint32_t ahora) {
    if (!ronda || final) return;
    ms = ahora - inicio;
    // Si se confirman a la vez, la caída cierra la ventana de puntuación.
    if (flancos & MASCARA_CAIDA) {
      final = publicar = true;
      return;
    }
    for (int i = 0; i < 4; ++i) {
      if (flancos & (1u << i)) {
        bonos += PUNTOS_SENSOR[i];
        ultimoSensor = i + 1;
        publicar = true;
      }
    }
  }
};

// CONTROL Y LIMITES
enum class Fase : uint8_t { ESPERA, CUENTA, JUEGO };
inline const char* nombreFase(Fase f);
inline const char* nombreFase(Fase f) {
  return f == Fase::ESPERA ? "WAIT" : f == Fase::CUENTA ? "COUNT" : "PLAY";
}
// Lógica independiente de Arduino para verificar los límites de tiempo.
class Control {
 public:
  Fase fase = Fase::ESPERA;
  uint32_t partida = 0;
  bool vinculado = false;
  bool caidaDuranteCuenta = false;
  bool salidas[3] = {false, false, false}, limite[2] = {false, false};
  void apagarPaletas() {
    for (int i=0; i<2; ++i) { salidas[i]=false; liberado[i]=false; }
  }
  void detener() {
    fase=Fase::ESPERA; partida=0; teclasCrudas=0;
    caidaDuranteCuenta = false;
    apagarPaletas(); salidas[2]=false; teclasVigentes=false;
    for (int i=0; i<2; ++i) limite[i]=false;
  }
  void enlazar(uint32_t ahora) { detener(); vinculado=true; latido=ahora; }
  void latir(uint32_t ahora) { if (vinculado) latido=ahora; }
  void desconectar() { detener(); vinculado=false; }
  const char* ordenar(const char* accion, uint32_t ronda, uint32_t ahora) {
    if (!vinculado) return "NO_LINK";
    if (!strcmp(accion,"STOP")) { detener(); latir(ahora); return "OK"; }
    if (!ronda) return "BAD_ROUND";
    if (!strcmp(accion,"COUNT")) {
      if (fase!=Fase::ESPERA) return "BAD_STATE";
      detener(); partida=ronda; fase=Fase::CUENTA;
      desdeCuenta=ahora;
    } else if (!strcmp(accion,"PLAY")) {
      if (partida!=ronda) return "BAD_ROUND";
      if (fase!=Fase::CUENTA) return "BAD_STATE";
      fase=Fase::JUEGO;
      // No lanzar si la ronda ya termino durante la cuenta.
      if (!caidaDuranteCuenta) { salidas[2]=true; desdeLanzador=ahora; }
      apagarPaletas(); teclasVigentes=false;
    } else return "BAD_ACTION";
    latir(ahora); return "OK";
  }
  void botones(uint8_t mascara) { botonesCrudos=mascara & 3; }
  bool servosEnPartida(uint32_t ahora) const {
    return fase != Fase::ESPERA && !caidaDuranteCuenta &&
           uint32_t(ahora - desdeCuenta) >= RETARDO_SERVOS_DESDE_COUNT_MS;
  }
  void teclas(uint8_t mascara, uint32_t ahora) {
    if (!vinculado || fase!=Fase::JUEGO || mascara>3) return;
    teclasCrudas=mascara; desdeTeclas=ahora; teclasVigentes=true;
  }
  void actualizar(uint32_t ahora) {
    // Restas unsigned: también funcionan cuando millis() da la vuelta.
    if (vinculado && uint32_t(ahora-latido)>=TIEMPO_SIN_PC_MS) desconectar();
    if (!vinculado) return;
    // El pulso empieza al aceptar PLAY; COUNT solo prepara la ronda.
    if (salidas[2] && uint32_t(ahora-desdeLanzador)>=PULSO_LANZADOR_MS) salidas[2]=false;
    if (fase!=Fase::JUEGO) return;
    bool remotasVigentes=teclasVigentes && uint32_t(ahora-desdeTeclas)<TIEMPO_SIN_TECLAS_MS;
    uint8_t presionadas=botonesCrudos | (remotasVigentes ? teclasCrudas : 0);
    for (int i=0; i<2; ++i) {
      uint8_t bit=1u<<i;
      bool presionada=presionadas & bit;
      if (!presionada) {
        salidas[i]=false;
        // Si se perdio una tecla mantenida, esperar una liberacion explicita.
        liberado[i]=remotasVigentes || !(teclasCrudas & bit);
        if (liberado[i]) limite[i]=false;
      } else if (liberado[i] && !limite[i]) {
        if (!salidas[i]) { salidas[i]=true; desdePaleta[i]=ahora; }
        if (uint32_t(ahora-desdePaleta[i])>=MAX_PALETA_MS) {
          salidas[i]=false; limite[i]=true;
        }
      }
    }
  }

  uint8_t mascara() const {
    return (salidas[0]?1:0)|(salidas[1]?2:0)|(salidas[2]?4:0);
  }
  uint8_t limites() const { return (limite[0]?1:0)|(limite[1]?2:0); }
 private:
  uint32_t latido=0, desdeTeclas=0, desdePaleta[2]={0,0}, desdeLanzador=0, desdeCuenta=0;
  uint8_t teclasCrudas=0, botonesCrudos=0;
  bool teclasVigentes=false, liberado[2]={false,false};
};

// ANTIRREBOTE
// Antirrebote independiente por contacto. Un bit 1 significa pulsado.
class Botones {
 public:
  void iniciar(uint8_t mascara, uint32_t ahora) {
    estables = candidatos = mascara & 7;
    for (int i=0; i<3; ++i) cambios[i] = ahora;
  }
  void actualizar(uint8_t mascara, uint32_t ahora) {
    for (int i=0; i<3; ++i) {
      uint8_t bit = 1u << i;
      if ((mascara & bit) != (candidatos & bit)) {
        candidatos ^= bit;
        cambios[i] = ahora;
      }
      if (uint32_t(ahora-cambios[i]) >= ANTIRREBOTE_MS) {
        estables = (estables & ~bit) | (candidatos & bit);
      }
    }
  }
  uint8_t mascara() const { return estables; }
 private:
  uint8_t estables=0, candidatos=0;
  uint32_t cambios[3]={0,0,0};
};

// DECLARACIONES PARA ARDUINO IDE
uint8_t leerBotones();
void escribirSalidas();
void perderEnlace();
bool numero(const char* s, uint32_t& resultado);
void procesar(char* linea);
void recibir();
bool transmitir(const char* linea);
void setup();
void loop();

// USB Y GPIO
#if !defined(CONFIG_IDF_TARGET_ESP32) && !defined(PINBALL_HOST_TEST)
#error "Selecciona ESP32 Dev Module (ESP32 clasico WROOM-32), no S3/C3"
#endif
Control control;
Sensores sensores;
Marcador marcador;
uint32_t ultimoMarcadorTx = 0, ultimoSensoresTx = 0;
bool diagnosticoPendiente = true, enviarMarcador = false;
uint8_t ocupadosAlInicio = 0;
Botones botones;
uint32_t secuenciaBotones=0, ultimoBotonesTx=0;
uint8_t mascaraPublicada=255;
enum class Monitor : uint8_t { APAGADO, BOTONES, SENSORES, SERVOS };
Monitor monitor = Monitor::APAGADO;
uint8_t ultimaLecturaMonitor=255;
uint8_t leerBotones() {
  uint8_t mascara=0;
  for (int i=0; i<3; ++i)
    if (digitalRead(PIN_BOTONES[i])==LOW) mascara |= 1u<<i;
  return mascara;
}
uint32_t sesion=0, arranque=0, ultimoComando=0, ultimaTecla=0;
uint32_t ultimaRonda=0, ultimoAnuncio=0;
char ultimaRespuesta[128]="", ultimaOrden[16]="", respuesta[128]="", rx[128];
size_t longitudRx=0;
bool descartarRx=false;
#if PINBALL_HABILITAR_SALIDAS
void escribirServos() {
  constexpr uint32_t cicloMs = 2 * SERVO_TRAMO_MS;
  constexpr uint32_t periodoMs = 1000 / SERVO_FRECUENCIA_HZ;
  constexpr uint32_t periodoUs = 1000000UL / SERVO_FRECUENCIA_HZ;
  constexpr uint32_t pasos = 1UL << SERVO_PWM_BITS;
  static bool barridoActivo = false;
  static uint32_t inicioCiclo = 0;

  const uint32_t ahora = millis();
  const bool mover = control.servosEnPartida(ahora) || monitor == Monitor::SERVOS;
  uint32_t recorridoMs = 0;
  if (mover) {
    if (!barridoActivo) inicioCiclo = ahora;
    const uint32_t faseMs = uint32_t(ahora - inicioCiclo) % cicloMs;
    inicioCiclo = ahora - faseMs; // Mantiene la fase cuando millis() se desborda.
    // Cada tramo tiene su propia muestra inicial para mandar ambos extremos.
    const bool vuelta = faseMs >= SERVO_TRAMO_MS;
    const uint32_t tramoMs = vuelta ? faseMs - SERVO_TRAMO_MS : faseMs;
    const uint32_t muestraMs = tramoMs - tramoMs % periodoMs;
    recorridoMs = vuelta ? SERVO_TRAMO_MS - muestraMs : muestraMs;
  }
  barridoActivo = mover;

  for (ServoObstaculo& servo : servosObstaculos) {
    if (!servo.configurado) continue;
    const int32_t rangoUs = int32_t(servo.pulso180Us) - servo.pulsoReposoUs;
    const uint16_t pulsoUs = servo.pulsoReposoUs +
        rangoUs * int32_t(recorridoMs) / int32_t(SERVO_TRAMO_MS);
    if (servo.ultimoPulsoUs == pulsoUs) continue;
    const uint32_t duty = (uint32_t(pulsoUs) * pasos + periodoUs / 2) / periodoUs;
#if defined(PINBALL_HOST_TEST) || ESP_ARDUINO_VERSION_MAJOR >= 3
    if (!ledcWrite(servo.pin, duty)) continue;
#else
    ledcWrite(servo.canalPwm, duty);
#endif
    servo.ultimoPulsoUs = pulsoUs;
  }
}
#endif

void escribirSalidas() {
#if PINBALL_HABILITAR_SALIDAS
  for (int i=0; i<3; ++i)
    digitalWrite(PIN_RELES[i], control.salidas[i]==SALIDA_ACTIVA_EN_ALTO ? HIGH:LOW);
  escribirServos();
#endif
}
void perderEnlace() { control.desconectar(); escribirSalidas(); marcador = Marcador(); sesion=0; respuesta[0]=0; }
bool numero(const char* s, uint32_t& resultado) {
  if (!s || !*s) return false;
  for (const char* p=s; *p; ++p) if (*p<'0' || *p>'9') return false;
  errno=0; char* fin=nullptr; unsigned long long valor=strtoull(s,&fin,10);
  if (errno || *fin || valor>UINT32_MAX) return false;
  resultado=uint32_t(valor); return true;
}
void procesar(char* linea) {
  if (!sesion && !strcmp(linea, "SERVOS")) {
    monitor = Monitor::SERVOS;
    ultimaLecturaMonitor = 255;
    return;
  }
  if (!sesion && !strcmp(linea, "STOP")) {
    monitor = Monitor::APAGADO;
    return;
  }
  if (!sesion && (!strcmp(linea, "BOTONES") || !strcmp(linea, "SENSORES"))) {
    monitor = !strcmp(linea, "BOTONES") ? Monitor::BOTONES : Monitor::SENSORES;
    ultimaLecturaMonitor=255;
    return;
  }
  char* campos[7]; size_t n=0; char* contexto=nullptr;
  for (char* p=strtok_r(linea," ",&contexto); p; p=strtok_r(nullptr," ",&contexto)) {
    if (n==7) return;
    campos[n++]=p;
  }
  if (n<2) return;
  uint32_t token=0;
  if (!numero(campos[1],token) || !token) return;
  uint32_t ahora=millis();
  if (!strcmp(campos[0],"HELLO") && n==3 && !strcmp(campos[2],"2")) {
    if (token!=sesion || !control.vinculado) {
      monitor = Monitor::APAGADO;
      perderEnlace(); sesion=token; control.enlazar(ahora);
      ultimoComando=ultimaTecla=0; ultimaRespuesta[0]=0;
      secuenciaBotones=0; mascaraPublicada=255; diagnosticoPendiente=true;
    }
    snprintf(respuesta,sizeof(respuesta),"READY 2 %lu %lu %d %d SCORE\n",
      (unsigned long)sesion,(unsigned long)arranque,
      PINBALL_HABILITAR_SALIDAS?1:0,SALIDA_ACTIVA_EN_ALTO?1:0);
    return;
  }
  if (token!=sesion || !control.vinculado) return;
  if (!strcmp(campos[0],"PING") && n==2) {
    control.latir(ahora);
    if (!respuesta[0]) snprintf(respuesta,sizeof(respuesta),
      "STAT %lu %lu %s %lu %u %u\n",(unsigned long)sesion,
      (unsigned long)arranque,nombreFase(control.fase),
      (unsigned long)control.partida,control.mascara(),control.limites());
    return;
  }
  if (!strcmp(campos[0],"KEY") && n==5) {
    uint32_t ronda=0,secuencia=0,mascara=0;
    if (numero(campos[2],ronda) && numero(campos[3],secuencia) &&
        numero(campos[4],mascara) && ronda && ronda==control.partida &&
        secuencia>ultimaTecla && mascara<=3 && control.fase==Fase::JUEGO) {
      ultimaTecla=secuencia; control.teclas(uint8_t(mascara),ahora);
      control.actualizar(ahora); escribirSalidas();
    }
    return;
  }
  uint32_t id=0,ronda=0;
  if (strcmp(campos[0],"DO") || n!=5 || !numero(campos[2],id) || !id || !numero(campos[4],ronda)) return;
  if (id==ultimoComando) {
    if (!strcmp(campos[3],ultimaOrden) && ronda==ultimaRonda)
      snprintf(respuesta,sizeof(respuesta),"%s",ultimaRespuesta);
    return; // No se vuelve a disparar el lanzador al repetir su confirmación.
  }
  if (id<ultimoComando) return;
  const char* resultado=control.ordenar(campos[3],ronda,ahora);
  if (!strcmp(resultado, "OK")) {
    enviarMarcador = !strcmp(campos[3], "PLAY");
    if (enviarMarcador) {
      marcador.iniciar(ronda, ahora);
      // La caída se arma con COUNT; conserva un flanco pendiente al recibir PLAY.
      ocupadosAlInicio = (ocupadosAlInicio & MASCARA_CAIDA) |
                         (sensores.ocupados() & ~MASCARA_CAIDA);
    } else if (!strcmp(campos[3], "COUNT")) {
      marcador = Marcador();
      ocupadosAlInicio = sensores.ocupados() & MASCARA_CAIDA;
    } else if (!strcmp(campos[3], "STOP") && !marcador.final) {
      marcador = Marcador();
    }
  }
  escribirSalidas(); ultimoComando=id; ultimaRonda=ronda;
  snprintf(ultimaOrden,sizeof(ultimaOrden),"%s",campos[3]);
  snprintf(ultimaRespuesta,sizeof(ultimaRespuesta),"ACK %lu %lu %s %s %lu\n",
    (unsigned long)sesion,(unsigned long)id,resultado,nombreFase(control.fase),(unsigned long)control.partida);
  snprintf(respuesta,sizeof(respuesta),"%s",ultimaRespuesta);
}
void recibir() {
  for (int i=0; i<96 && Serial.available(); ++i) {
    char c=char(Serial.read());
    if (c=='\r') continue;
    if (c=='\n') {
      if (!descartarRx) { rx[longitudRx]=0; procesar(rx); }
      longitudRx=0; descartarRx=false;
    } else if (c>=32 && c<=126 && !descartarRx) {
      if (longitudRx+1<sizeof(rx)) rx[longitudRx++]=c;
      else { descartarRx=true; longitudRx=0; }
    } else descartarRx=true;
  }
}
bool transmitir(const char* linea) {
  size_t largo=strlen(linea);
  if (Serial.availableForWrite()<int(largo)) return false;
  return Serial.write((const uint8_t*)linea,largo)==largo;
}
// SSD1306 128x64 opcional en GPIO21/22. Un bloque I2C por vuelta deja
// tiempo entre transferencias para atender sensores, contactos y el puerto USB.
#ifndef PINBALL_HOST_TEST
uint8_t direccionOLED = 0, imagenOLED[1024] = {};
size_t cursorOLED = sizeof(imagenOLED);
bool escribirOLED(uint8_t tipo, const uint8_t* datos, size_t largo) {
  Wire.beginTransmission(direccionOLED);
  Wire.write(tipo);
  Wire.write(datos, largo);
  return Wire.endTransmission() == 0;
}
void iniciarOLED() {
  Wire.begin(21, 22);
  Wire.setClock(400000);
  Wire.setTimeOut(5);
  for (uint8_t dir = 0x3C; dir <= 0x3D; ++dir) {
    Wire.beginTransmission(dir);
    if (Wire.endTransmission() == 0) { direccionOLED = dir; break; }
  }
  if (!direccionOLED) return;
  const uint8_t inicio[] = {0xAE,0xD5,0x80,0xA8,0x3F,0xD3,0,0x40,0x8D,0x14,
    0x20,0,0xA1,0xC8,0xDA,0x12,0x81,0xCF,0xD9,0xF1,0xDB,0x40,0xA4,0xA6,0xAF};
  if (!escribirOLED(0, inicio, sizeof(inicio))) direccionOLED = 0;
}
void textoOLED(const char* texto, int y, int escala) {
  const char alfabeto[] = "0123456789: ACDEFGIJMNOPRSTUV";
  static const uint8_t filas[][5] = {
    {7,5,5,5,7},{2,6,2,2,7},{7,1,7,4,7},{7,1,7,1,7},{5,5,7,1,1},
    {7,4,7,1,7},{7,4,7,5,7},{7,1,2,2,2},{7,5,7,5,7},{7,5,7,1,7},
    {0,2,0,2,0},{0,0,0,0,0},{2,5,7,5,5},{7,4,4,4,7},{6,5,5,5,6},
    {7,4,6,4,7},{7,4,6,4,4},{7,4,5,5,7},{7,2,2,2,7},{1,1,1,5,7},
    {5,7,7,5,5},{5,7,7,7,5},{7,5,5,5,7},{7,5,7,4,4},{7,5,6,5,5},
    {7,4,7,1,7},{7,2,2,2,2},{5,5,5,5,7},{5,5,5,5,2}
  };
  int x = (128 - (int(strlen(texto)) * 4 - 1) * escala) / 2;
  for (; *texto; ++texto, x += 4 * escala) {
    const char* letra = strchr(alfabeto, *texto);
    if (!letra) continue;
    for (int dy = 0; dy < 5 * escala; ++dy) {
      const int py = y + dy;
      for (int dx = 0; dx < 3 * escala; ++dx) {
        const int px = x + dx;
        if (px >= 0 && px < 128 && py < 64 &&
            (filas[letra - alfabeto][dy / escala] & (4 >> (dx / escala))))
          imagenOLED[(py / 8) * 128 + px] |= 1u << (py % 8);
      }
    }
  }
}
void actualizarOLED() {
  if (!direccionOLED) return;
  static uint32_t ultimosPuntos = UINT32_MAX, ultimoSegundo = UINT32_MAX;
  static int ultimaFase = -1;
  if (cursorOLED == sizeof(imagenOLED)) {
    const int fase = marcador.final ? 3 : int(control.fase);
    const uint32_t puntos = marcador.total(), segundo = marcador.ms / 1000;
    if (ultimaFase == fase && puntos == ultimosPuntos && segundo == ultimoSegundo) return;
    ultimaFase = fase; ultimosPuntos = puntos; ultimoSegundo = segundo;
    memset(imagenOLED, 0, sizeof(imagenOLED));
    char valor[16];
    snprintf(valor, sizeof(valor), "%lu", (unsigned long)puntos);
    const char* titulo = fase == 3 ? "GAME OVER" : fase == 2 ? "PUNTOS" : fase == 1 ? "CUENTA" : "START";
    textoOLED(titulo, 2, 2);
    textoOLED(valor, 19, strlen(valor) <= 8 ? 4 : 3);
    snprintf(valor, sizeof(valor), "%02lu:%02lu", (unsigned long)(segundo / 60), (unsigned long)(segundo % 60));
    textoOLED(valor, 50, 2);
    const uint8_t ventana[] = {0x21,0,127,0x22,0,7};
    if (!escribirOLED(0, ventana, sizeof(ventana))) direccionOLED = 0;
    cursorOLED = 0;
    return;
  }
  if (!escribirOLED(0x40, imagenOLED + cursorOLED, 16)) direccionOLED = 0;
  cursorOLED += 16;
}
#else
void iniciarOLED() {}
void actualizarOLED() {}
#endif

void setup() {
  for (int i=0; i<3; ++i) pinMode(PIN_BOTONES[i], INPUT_PULLUP);
  botones.iniciar(leerBotones(),millis());
#if PINBALL_HABILITAR_SALIDAS
  for (int i=0; i<3; ++i) {
    const uint8_t reposo = SALIDA_ACTIVA_EN_ALTO ? LOW : HIGH;
    // Registrar el GPIO y precargar el nivel antes de habilitar el driver de salida.
    pinMode(PIN_RELES[i], INPUT);
    digitalWrite(PIN_RELES[i], reposo);
    pinMode(PIN_RELES[i], OUTPUT);
    digitalWrite(PIN_RELES[i], reposo);
  }
  for (ServoObstaculo& servo : servosObstaculos) {
#if defined(PINBALL_HOST_TEST) || ESP_ARDUINO_VERSION_MAJOR >= 3
    servo.configurado = ledcAttach(servo.pin, SERVO_FRECUENCIA_HZ, SERVO_PWM_BITS);
#else
    servo.configurado = ledcSetup(servo.canalPwm, SERVO_FRECUENCIA_HZ, SERVO_PWM_BITS) > 0;
    if (servo.configurado) {
      ledcAttachPin(servo.pin, servo.canalPwm);
    }
#endif
  }
  escribirServos();
#endif
  Serial.begin(BAUDIOS);
  sensores.iniciar();
  iniciarOLED();
  arranque=esp_random(); if (!arranque) arranque=1;
}
void loop() {
  uint32_t ahora=millis();
  const uint8_t activosPrevios = sensores.activos;
  const uint8_t flancos = sensores.actualizar(ahora);
  if (flancos || activosPrevios != sensores.activos) diagnosticoPendiente = true;
  if (control.fase == Fase::CUENTA || control.fase == Fase::JUEGO) {
    const uint8_t flancosRonda = flancos & ~ocupadosAlInicio;
    ocupadosAlInicio &= sensores.ocupados();
    if (control.fase == Fase::CUENTA) {
      if (flancosRonda & MASCARA_CAIDA) control.caidaDuranteCuenta = true;
    } else {
      // Una caída durante la cuenta da 0 puntos. El ACK de PLAY ya está preparado.
      if (control.caidaDuranteCuenta) marcador.actualizar(MASCARA_CAIDA, marcador.inicio);
      else marcador.actualizar(flancosRonda, ahora);
      if (marcador.final) control.detener();
    }
  }
  botones.actualizar(leerBotones(),ahora);
  control.botones(botones.mascara());
  control.actualizar(ahora); // Vencer permiso antes de leer nuevos mensajes.
  if (sesion && !control.vinculado) perderEnlace();
  escribirSalidas(); recibir(); control.actualizar(millis()); escribirSalidas();
  if (respuesta[0]) { if (transmitir(respuesta)) respuesta[0]=0; }
  else if (sesion && control.vinculado &&
           (botones.mascara()!=mascaraPublicada || uint32_t(ahora-ultimoBotonesTx)>=50)) {
    if (secuenciaBotones==UINT32_MAX) { perderEnlace(); return; }
    char linea[96];
    snprintf(linea,sizeof(linea),"BTN %lu %lu %lu %u\n",
      (unsigned long)sesion,(unsigned long)arranque,
      (unsigned long)(secuenciaBotones+1),botones.mascara());
    if (transmitir(linea)) {
      ++secuenciaBotones; mascaraPublicada=botones.mascara(); ultimoBotonesTx=ahora;
    }
  }
  else if (sesion && enviarMarcador && marcador.ronda && (marcador.publicar || uint32_t(ahora - ultimoMarcadorTx) >= 100)) {
    char linea[112];
    snprintf(linea, sizeof(linea), "SCR %lu %lu %lu %lu %u %u %u\n",
      (unsigned long)sesion, (unsigned long)marcador.ronda, (unsigned long)marcador.ms,
      (unsigned long)marcador.bonos, unsigned(marcador.ultimoSensor),
      unsigned(marcador.ultimoSensor ? PUNTOS_SENSOR[marcador.ultimoSensor - 1] : 0),
      unsigned(marcador.final));
    if (transmitir(linea)) {
      marcador.publicar = false;
      ultimoMarcadorTx = ahora;
    }
  }
  else if (sesion && (diagnosticoPendiente || uint32_t(ahora - ultimoSensoresTx) >= 250)) {
    char linea[112];
    // Campos de amplitud analógica reservados en PB2, siempre cero con SW-420.
    snprintf(linea, sizeof(linea), "SNS %lu %u %u %lu %lu %lu %lu %lu 0 0 0 0\n",
      (unsigned long)sesion, unsigned(sensores.activos), unsigned(sensores.habilitados),
      (unsigned long)sensores.pases[0], (unsigned long)sensores.pases[1],
      (unsigned long)sensores.pases[2], (unsigned long)sensores.pases[3],
      (unsigned long)sensores.pases[4]);
    if (transmitir(linea)) {
      diagnosticoPendiente = false;
      ultimoSensoresTx = ahora;
    }
  }
  else if (!sesion && monitor == Monitor::BOTONES) {
    const uint8_t m=botones.mascara();
    if (m!=ultimaLecturaMonitor) {
      char linea[64];
      snprintf(linea,sizeof(linea),"IZQUIERDA=%u  DERECHA=%u  START=%u\n",
        unsigned(m & 1u), unsigned((m >> 1) & 1u), unsigned((m >> 2) & 1u));
      if (transmitir(linea)) ultimaLecturaMonitor=m;
    }
  }
  else if (!sesion && monitor == Monitor::SENSORES) {
    const uint8_t m = sensores.activos;
    if (m != ultimaLecturaMonitor) {
      char linea[80];
      snprintf(linea, sizeof(linea), "SW1=%s  SW2=%s  SW3=%s  SW4=%s  CAIDA=%s\n",
        m & 1u ? "true" : "false", m & 2u ? "true" : "false",
        m & 4u ? "true" : "false", m & 8u ? "true" : "false", m & MASCARA_CAIDA ? "true" : "false");
      if (transmitir(linea)) ultimaLecturaMonitor = m;
    }
  }
  else if (!sesion && monitor == Monitor::SERVOS) {
    if (ultimaLecturaMonitor == 255) {
#if PINBALL_HABILITAR_SALIDAS
      const ServoObstaculo& primero = servosObstaculos[0];
      const ServoObstaculo& segundo = servosObstaculos[1];
      char linea[64];
      snprintf(linea, sizeof(linea), "PWM GPIO%u=%s  GPIO%u=%s\n",
        unsigned(primero.pin), primero.configurado ? "OK" : "ERROR",
        unsigned(segundo.pin), segundo.configurado ? "OK" : "ERROR");
      if (transmitir(linea)) ultimaLecturaMonitor = 0;
#else
      if (transmitir("SERVOS DESHABILITADOS\n")) ultimaLecturaMonitor = 0;
#endif
    }
  }
  else if (!sesion && uint32_t(ahora-ultimoAnuncio)>=500) {
    char linea[64]; snprintf(linea,sizeof(linea),"BOOT 2 %lu\n",(unsigned long)arranque);
    if (transmitir(linea)) ultimoAnuncio=ahora;
  }
  actualizarOLED();
}
