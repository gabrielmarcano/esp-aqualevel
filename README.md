<h1 align="center">AquaLevel</h1>
<p align="center">
  Ultrasonic water-tank level monitor for ESP8266 / ESP32 — MicroPython + ESP-NOW
</p>

<div align="center">

<!-- [![Build](https://img.shields.io/github/actions/workflow/status/gabrielmarcano/esp32-roaster/build.yml?logo=github)](https://github.com/gabrielmarcano/esp32-roaster/blob/master/.github/workflows/build.yml) -->
<!-- [![OTA Update](https://img.shields.io/github/actions/workflow/status/gabrielmarcano/esp32-roaster/ota-update.yml?logo=github&label=OTA)](https://github.com/gabrielmarcano/esp32-roaster/blob/master/.github/workflows/ota-update.yml) -->
<!-- [![GitHub release](https://img.shields.io/github/v/release/gabrielmarcano/esp32-roaster?filter=*alpha&logo=github)](https://github.com/gabrielmarcano/esp32-roaster/releases) -->

[![python](https://img.shields.io/badge/Python-3.13-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org)
[![micropython](https://img.shields.io/badge/built%20for-MicroPython-3776AB?logo=micropython)](https://micropython.org/)

</div>

<p align="center">
  <b>English</b> · <a href="README.es.md">Español</a>
</p>

## Contents

- [Summary](#summary)
- [Calibration](#calibration)
- [Deployment](#Deployment)
- [Wiring](#wiring)
- [Resources](#resources)

## Summary

This project measures the fill level of an underground water tank using an A02YYUW ultrasonic distance sensor and an ESP8266 (or ESP32) running MicroPython. The board reads the distance to the water surface over UART — taking several samples and using the median to reject noise — then converts that distance into a fill percentage using a two-point calibration, and transmits the percentage to a receiver over the ESP-NOW protocol. After sending a reading, the device enters deep sleep for 15 minutes to conserve battery before waking to take the next measurement.

## Calibration

The sensor reports the distance from the tank lid (where it's mounted) down to the water surface. Because the sensor sits above the maximum water level, a full tank is **not** distance `0` — it's a fixed air gap. The level is therefore derived from a two-point calibration, set via two constants in `main.py`:

```
  ┌──────────────────────┐  ← tank lid + sensor (distance = 0)
  │   air gap (offset)   │
  │~~~~~~~~~~~~~~~~~~~~~~~~│  ← water surface when FULL  →  FULL_DISTANCE_MM  (100%)
  │      water column     │
  │~~~~~~~~~~~~~~~~~~~~~~~~│  ← actual water surface     →  measured distance
  │                       │
  └──────────────────────┘  ← tank bottom floor         →  EMPTY_DISTANCE_MM (0%)
```

- `FULL_DISTANCE_MM` — measured distance when the tank is full (the air-gap offset between the sensor and the highest water level).
- `EMPTY_DISTANCE_MM` — measured distance when the tank is empty (sensor to the bottom floor).

Measure both with a tape measure (or read the sensor at known levels) and update the constants. The fill percentage is then a linear interpolation between them, clamped to 0–100%.

Two more reading constants can be tuned: `SAMPLES` (number of readings per measurement; the median is used to reject spikes from foam/ripples/echoes) and `READ_TIMEOUT_MS` (how long to wait for a valid sensor frame before giving up).

## Deployment

The ESP8266 and ESP32 microcontrollers were programmed using MicroPython and deployed via the `mpremote` tool. To transfer the main script to the device, the following command was used, specifying the appropriate serial port for each board:

```bash
mpremote connect /dev/cu.usbserial-100 fs cp main.py :
```

Change the port to your specific device. See the list of connected devices with:

```bash
mpremote connect list
```

## Wiring

The A02YYUW sensor outputs distance readings over UART. The firmware detects the chip at runtime (`sys.platform`) and selects the UART accordingly, so the wiring differs per board.

### ESP8266

Uses hardware UART0 (TX=GPIO1, RX=GPIO3) — the sensor's data line goes to the RX pin.

| ESP8266     | A02YYUW           |
| ----------- | ----------------- |
| 5V / VIN    | VCC (red)         |
| GND         | GND (black)       |
| RX / GPIO3  | TX / data (white) |

> Note: UART0 RX is GPIO3 and TX is GPIO1 — the same pins used for the USB serial console, so disconnect the sensor when flashing or using the REPL over USB.

### ESP32

Uses UART2 on dedicated pins (configurable via `ESP32_UART_TX` / `ESP32_UART_RX` in `main.py`), leaving UART0 free for the USB REPL.

| ESP32       | A02YYUW           |
| ----------- | ----------------- |
| 5V / VIN    | VCC (red)         |
| GND         | GND (black)       |
| GPIO16 (RX) | TX / data (white) |

## Resources

### MicroPython

Implementation of the Python 3 programming language optimised to run on microcontrollers.

https://docs.micropython.org/en/latest/

### ESP-NOW

MicroPython ESP-NOW protocol library for ESP devices.

https://docs.micropython.org/en/latest/library/espnow.html

### mpremote

MicroPython tool for remotely interact with devices over a serial connection.

https://docs.micropython.org/en/latest/reference/mpremote.html
