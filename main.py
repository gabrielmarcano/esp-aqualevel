import network
import espnow
import struct
import machine
import time
import sys
from machine import Pin, WDT

# ======================================================================
# CONFIG  ([VERIFY] = depends on opening the Press Control on the bench)
# ======================================================================

# --- Tank level calibration (two-point, measure on site) ---
FULL_DISTANCE_MM = 300      # sensor->water when FULL (air-gap offset) -> 100%
EMPTY_DISTANCE_MM = 2000    # sensor->bottom when EMPTY -> 0%

# --- Control setpoints / timing ---
START_FILL_PCT = 40         # start filling at/below this level
STOP_FILL_PCT = 95          # stop filling at/above this level
MIN_OFF_S = 120             # forced rest after the pump stops (anti short-cycle)
LOOP_S = 1                  # control loop period
MAX_FILL_S = 30 * 60        # safety: max continuous fill before backoff
DRY_BACKOFF_S = (600, 1200, 2400, 3600)  # 10/20/40/60 min; last value repeats

# --- Sensor reading ---
SAMPLES = 5
READ_TIMEOUT_MS = 1000
SENSOR_FAULTS_TO_TRIP = 3   # consecutive failed measurements -> FAULT

# --- Pump control interface [VERIFY] ---
PUMP_PIN = 25               # GPIO -> relay-coil driver/veto (via transistor)
PUMP_ACTIVE_HIGH = True     # True: GPIO high = pump allowed/on

# --- Press Control "Failure" LED sense (optional; None to disable) [VERIFY] ---
FAILURE_PIN = 26            # GPIO <- Failure LED (opto/divider); set None to skip
FAILURE_ACTIVE_HIGH = True  # True: GPIO high = Failure asserted (dry run)

# --- Telemetry (ESP-NOW broadcast to the indoor gateway) ---
CHANNEL = 3
MAC_STRING = "C8:F0:9E:A7:B5:9D"
TELEMETRY_S = 5             # send state at least this often

# --- Watchdog ---
WDT_TIMEOUT_MS = 8000

# --- Platform / UART (A02YYUW) ---
IS_ESP8266 = sys.platform == "esp8266"
ESP32_UART_ID = 2
ESP32_UART_TX = 17
ESP32_UART_RX = 16

# State codes (kept stable for the gateway/telemetry decoder)
ST_BOOT, ST_LOCKOUT, ST_IDLE, ST_FILLING, ST_FAULT, ST_DRY_BACKOFF = range(6)
_STATE_NAME = {
    ST_BOOT: "BOOT", ST_LOCKOUT: "LOCKOUT", ST_IDLE: "IDLE",
    ST_FILLING: "FILLING", ST_FAULT: "FAULT", ST_DRY_BACKOFF: "DRY_BACKOFF",
}


# ======================================================================
# Hardware setup
# ======================================================================

# Pump output, forced to the safe (off) level at construction
pump_pin = Pin(PUMP_PIN, Pin.OUT, value=(0 if PUMP_ACTIVE_HIGH else 1))

# Failure-LED input (optional)
fail_in = None if FAILURE_PIN is None else Pin(FAILURE_PIN, Pin.IN)


def set_pump(on):
    """Allow/veto the pump. Fail-safe level is applied as the 'off' state."""
    pump_pin.value(1 if (bool(on) == PUMP_ACTIVE_HIGH) else 0)


def read_failure():
    """True if the Press Control flags Failure (dry run), or None if not wired."""
    if fail_in is None:
        return None
    return (fail_in.value() == 1) == FAILURE_ACTIVE_HIGH


def wifi_reset():  # AP off, STA on and disconnected
    sta = network.WLAN(network.WLAN.IF_STA)
    sta.active(False)
    ap = network.WLAN(network.WLAN.IF_AP)
    ap.active(False)
    sta.active(True)
    while not sta.active():
        time.sleep(0.1)
    sta.disconnect()  # For ESP8266
    while sta.isconnected():
        time.sleep(0.1)
    return sta, ap


peer = bytes([int(p, 16) for p in MAC_STRING.split(":")])
sta, ap = wifi_reset()
sta.config(channel=CHANNEL)

e = espnow.ESPNow()
e.active(True)
e.add_peer(peer)

# UART at 9600 baud (A02YYUW)
if IS_ESP8266:
    uart = machine.UART(0, baudrate=9600)
    uart.init(9600, bits=8, parity=None, stop=1)
else:
    uart = machine.UART(
        ESP32_UART_ID, baudrate=9600, bits=8, parity=None, stop=1,
        tx=ESP32_UART_TX, rx=ESP32_UART_RX,
    )


# ======================================================================
# Sensor
# ======================================================================

def median(values):
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2


def read_distance_mm(timeout_ms=READ_TIMEOUT_MS):
    """One framed A02YYUW read in mm, or None if no valid packet in timeout_ms."""
    deadline = time.ticks_add(time.ticks_ms(), timeout_ms)
    while time.ticks_diff(deadline, time.ticks_ms()) > 0:
        if uart.any():
            if uart.read(1) == b"\xff":
                data = uart.read(3)
                if data and len(data) == 3:
                    h, l, chk = data[0], data[1], data[2]
                    if ((0xFF + h + l) & 0xFF) == chk:
                        return (h << 8) | l
        else:
            time.sleep_ms(10)
    return None


def get_level_pct():
    """Median of SAMPLES reads -> fill percentage (0-100), or None on failure."""
    readings = []
    for _ in range(SAMPLES):
        d = read_distance_mm()
        if d is not None:
            readings.append(d)
    if not readings:
        return None
    distance = median(readings)
    span = EMPTY_DISTANCE_MM - FULL_DISTANCE_MM
    pct = (EMPTY_DISTANCE_MM - distance) / span * 100
    return max(0, min(100, pct))


# ======================================================================
# Telemetry
# ======================================================================

def send_state(level, pump_on, state, flags):
    """Fire-and-forget ESP-NOW broadcast. Never blocks/raises into control."""
    try:
        pkt = struct.pack(
            "<BfBBB", 0xA1,
            -1.0 if level is None else float(level),
            1 if pump_on else 0, state, flags,
        )
        e.send(peer, pkt)
    except Exception:
        pass


# ======================================================================
# Control loop
# ======================================================================

wdt = WDT(timeout=WDT_TIMEOUT_MS)

set_pump(False)
state = ST_LOCKOUT          # start locked out so we never slam the pump on at boot
last_stop_ms = time.ticks_ms()
fill_start_ms = 0
backoff_until_ms = 0
backoff_idx = 0
fault_count = 0
last_tx_ms = -10 ** 9

print("AquaLevel controller starting...")

while True:
    wdt.feed()
    now = time.ticks_ms()

    level = get_level_pct()
    fault_count = 0 if level is not None else (fault_count + 1)
    sensor_fault = fault_count >= SENSOR_FAULTS_TO_TRIP
    failure = read_failure()

    # --- Global fail-safe: lost sensor -> pump off, FAULT ---
    if sensor_fault and state != ST_FAULT:
        set_pump(False)
        last_stop_ms = now
        state = ST_FAULT

    # --- State machine ---
    if state == ST_FAULT:
        if not sensor_fault:
            state = ST_LOCKOUT          # recovered; rest before refilling
            last_stop_ms = now

    elif state == ST_LOCKOUT:
        if time.ticks_diff(now, last_stop_ms) >= MIN_OFF_S * 1000:
            state = ST_IDLE

    elif state == ST_DRY_BACKOFF:
        if time.ticks_diff(now, backoff_until_ms) >= 0:
            state = ST_IDLE

    elif state == ST_IDLE:
        if level is not None and level <= START_FILL_PCT:
            set_pump(True)
            fill_start_ms = now
            state = ST_FILLING

    elif state == ST_FILLING:
        reason = None
        if level is not None and level >= STOP_FILL_PCT:
            reason = "full"
        elif failure is True:
            reason = "dry"
        elif time.ticks_diff(now, fill_start_ms) >= MAX_FILL_S * 1000:
            reason = "timeout"

        if reason is not None:
            set_pump(False)
            last_stop_ms = now
            if reason == "full":
                backoff_idx = 0
                state = ST_LOCKOUT
            else:                       # dry / timeout -> escalating backoff
                d = DRY_BACKOFF_S[min(backoff_idx, len(DRY_BACKOFF_S) - 1)]
                backoff_until_ms = time.ticks_add(now, d * 1000)
                backoff_idx += 1
                state = ST_DRY_BACKOFF

    # --- Telemetry ---
    pump_on = state == ST_FILLING
    flags = ((1 if failure else 0)
             | (2 if sensor_fault else 0)
             | (4 if state == ST_DRY_BACKOFF else 0))
    if time.ticks_diff(now, last_tx_ms) >= TELEMETRY_S * 1000:
        send_state(level, pump_on, state, flags)
        last_tx_ms = now

    time.sleep(LOOP_S)
