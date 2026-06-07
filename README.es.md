<h1 align="center">AquaLevel</h1>
<p align="center">
  Monitor de nivel de tanques de agua por ultrasonido para ESP8266 / ESP32 — MicroPython + ESP-NOW
</p>

<div align="center">

<!-- [![Build](https://img.shields.io/github/actions/workflow/status/gabrielmarcano/esp32-roaster/build.yml?logo=github)](https://github.com/gabrielmarcano/esp32-roaster/blob/master/.github/workflows/build.yml) -->
<!-- [![OTA Update](https://img.shields.io/github/actions/workflow/status/gabrielmarcano/esp32-roaster/ota-update.yml?logo=github&label=OTA)](https://github.com/gabrielmarcano/esp32-roaster/blob/master/.github/workflows/ota-update.yml) -->
<!-- [![GitHub release](https://img.shields.io/github/v/release/gabrielmarcano/esp32-roaster?filter=*alpha&logo=github)](https://github.com/gabrielmarcano/esp32-roaster/releases) -->

[![python](https://img.shields.io/badge/Python-3.13-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org)
[![micropython](https://img.shields.io/badge/built%20for-MicroPython-3776AB?logo=micropython)](https://micropython.org/)

</div>

<p align="center">
  <a href="README.md">English</a> · <b>Español</b>
</p>

## Contenido

- [Resumen](#resumen)
- [Cómo funciona](#cómo-funciona)
- [Calibración](#calibración)
- [Despliegue](#despliegue)
- [Conexiones](#conexiones)
- [Recursos](#recursos)

## Resumen

Este proyecto mide el nivel de llenado de un tanque de agua subterráneo usando un sensor ultrasónico de distancia A02YYUW y un ESP8266 (o ESP32) con MicroPython. La placa lee por UART la distancia hasta la superficie del agua —tomando varias muestras y usando la mediana para descartar ruido—, convierte esa distancia en un porcentaje de llenado mediante una calibración de dos puntos, y transmite el porcentaje a un receptor usando el protocolo ESP-NOW. Tras enviar una lectura, el dispositivo entra en *deep sleep* durante 15 minutos para ahorrar batería antes de despertar y tomar la siguiente medición.

## Cómo funciona

Todo el firmware vive en `main.py`. En cada ciclo de encendido el dispositivo ejecuta la siguiente secuencia y luego se duerme:

### 1. Inicialización de la radio (ESP-NOW)

`wifi_reset()` deja la interfaz WiFi en un estado conocido: apaga el modo AP, activa el modo estación (STA) y se desconecta de cualquier red previa (importante en el ESP8266, que recuerda la última conexión). Después se fija el **canal** WiFi con `sta.config(channel=CHANNEL)`: ESP-NOW exige que emisor y receptor estén en el **mismo canal**. Finalmente se inicializa ESP-NOW y se registra el receptor (*peer*) a partir de su dirección MAC.

### 2. Configuración del UART según la placa

El sensor A02YYUW envía sus lecturas por UART a **9600 baudios (8N1)**. El firmware detecta el chip en tiempo de ejecución con `sys.platform`:

- **ESP8266:** usa `UART0` con sus pines por defecto (TX=GPIO1, RX=GPIO3), que comparte con la consola REPL por USB.
- **ESP32:** usa un UART dedicado (UART2 con pines configurables) para no interferir con el REPL en UART0.

### 3. Lectura de la distancia con filtrado

El A02YYUW emite datos continuamente en tramas de **4 bytes**:

```
┌──────┬─────────┬─────────┬──────────┐
│ 0xFF │ H_DATA  │ L_DATA  │ CHECKSUM │   ← trama de 4 bytes
└──────┴─────────┴─────────┴──────────┘
```

`read_distance_mm()` sincroniza con el flujo de bytes y valida cada trama:

1. **Buscar la cabecera** — lee byte a byte hasta encontrar `0xFF`.
2. **Leer los 3 bytes siguientes** — byte alto, byte bajo y checksum.
3. **Validar el checksum** — `(0xFF + H_DATA + L_DATA) & 0xFF` debe coincidir con el checksum recibido; las tramas corruptas se descartan y se sigue buscando.
4. **Componer la distancia** — `distancia = (H_DATA << 8) | L_DATA`, devuelta en **milímetros**. Es la distancia desde el sensor (tapa del tanque) hasta la **superficie del agua**, es decir, el espacio de aire que hay por encima del agua.

Esta función tiene un **timeout** (`READ_TIMEOUT_MS`): si no llega una trama válida a tiempo devuelve `None` en lugar de bloquearse para siempre cuando el sensor está en silencio.

Sobre esa base, `get_distance_mm()` toma **varias muestras** (`SAMPLES`) y devuelve la **mediana**. La mediana descarta valores atípicos (espuma, olas, ecos) mucho mejor que una sola lectura o que un promedio. Si ninguna muestra es válida, devuelve `None`.

### 4. Conversión de distancia a porcentaje

`calculate_percentage()` traduce la distancia medida a un porcentaje de llenado usando la **calibración de dos puntos** (ver [Calibración](#calibración)):

```
span      = EMPTY_DISTANCE_MM - FULL_DISTANCE_MM      # altura real de la columna de agua
porcentaje = (EMPTY_DISTANCE_MM - distancia) / span * 100
porcentaje = max(0, min(100, porcentaje))             # acotado a 0–100 %
```

Cuanto más **cerca** está el agua del sensor (distancia pequeña), más **lleno** está el tanque. El acotado a 0–100 % protege frente a lecturas fuera del rango calibrado.

### 5. Envío y *deep sleep*

El porcentaje se empaqueta como un `float` de 4 bytes con `struct.pack("f", porcentaje)` y se envía por **ESP-NOW** al receptor. Después el dispositivo llama a `machine.deepsleep(900000)` (15 minutos, en milisegundos; funciona igual en ESP8266 y ESP32). Toma **una** lectura por despertar para maximizar la duración de la batería.

> En `main.py` hay además un bucle continuo comentado, útil para depurar lecturas sin que la placa se duerma.

## Calibración

El sensor reporta la distancia desde la tapa del tanque (donde está montado) hasta la superficie del agua. Como el sensor está **por encima** del nivel máximo del agua, un tanque lleno **no** equivale a una distancia de `0`, sino a un hueco de aire fijo. Por eso el nivel se obtiene de una calibración de dos puntos, definida con dos constantes en `main.py`:

```
  ┌──────────────────────┐  ← tapa del tanque + sensor (distancia = 0)
  │   hueco de aire (offset)
  │~~~~~~~~~~~~~~~~~~~~~~~~│  ← superficie con tanque LLENO  →  FULL_DISTANCE_MM  (100%)
  │   columna de agua     │
  │~~~~~~~~~~~~~~~~~~~~~~~~│  ← superficie real del agua     →  distancia medida
  │                       │
  └──────────────────────┘  ← fondo del tanque              →  EMPTY_DISTANCE_MM (0%)
```

- `FULL_DISTANCE_MM` — distancia medida con el tanque lleno (el *offset* de aire entre el sensor y el nivel máximo del agua).
- `EMPTY_DISTANCE_MM` — distancia medida con el tanque vacío (del sensor al fondo).

Mide ambas con un flexómetro (o lee el sensor a niveles conocidos) y actualiza las constantes. El porcentaje de llenado es entonces una interpolación lineal entre ambas, acotada a 0–100 %.

Hay dos constantes más que puedes ajustar: `SAMPLES` (número de lecturas por medición; se usa la mediana para descartar picos por espuma/olas/ecos) y `READ_TIMEOUT_MS` (cuánto esperar una trama válida del sensor antes de rendirse).

## Despliegue

Los microcontroladores ESP8266 y ESP32 se programaron con MicroPython y se desplegaron con la herramienta `mpremote`. Para transferir el script principal al dispositivo se usó el siguiente comando, indicando el puerto serie correspondiente a cada placa:

```bash
mpremote connect /dev/cu.usbserial-100 fs cp main.py :
```

Cambia el puerto por el de tu dispositivo. Consulta la lista de dispositivos conectados con:

```bash
mpremote connect list
```

## Conexiones

El sensor A02YYUW entrega las lecturas de distancia por UART. El firmware detecta el chip en tiempo de ejecución (`sys.platform`) y selecciona el UART correspondiente, por lo que las conexiones cambian según la placa.

### ESP8266

Usa el UART0 por hardware (TX=GPIO1, RX=GPIO3) — la línea de datos del sensor va al pin RX.

| ESP8266     | A02YYUW            |
| ----------- | ------------------ |
| 5V / VIN    | VCC (rojo)         |
| GND         | GND (negro)        |
| RX / GPIO3  | TX / datos (blanco) |

> Nota: el RX del UART0 es GPIO3 y el TX es GPIO1 —los mismos pines de la consola serie por USB—, así que desconecta el sensor al flashear o al usar el REPL por USB.

### ESP32

Usa el UART2 en pines dedicados (configurables con `ESP32_UART_TX` / `ESP32_UART_RX` en `main.py`), dejando el UART0 libre para el REPL por USB.

| ESP32       | A02YYUW            |
| ----------- | ------------------ |
| 5V / VIN    | VCC (rojo)         |
| GND         | GND (negro)        |
| GPIO16 (RX) | TX / datos (blanco) |

## Recursos

### MicroPython

Implementación del lenguaje de programación Python 3 optimizada para correr en microcontroladores.

https://docs.micropython.org/en/latest/

### ESP-NOW

Librería del protocolo ESP-NOW de MicroPython para dispositivos ESP.

https://docs.micropython.org/en/latest/library/espnow.html

### mpremote

Herramienta de MicroPython para interactuar de forma remota con dispositivos a través de una conexión serie.

https://docs.micropython.org/en/latest/reference/mpremote.html
