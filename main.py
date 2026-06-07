import network
import espnow
import struct
import machine
import time
import sys

# Two-point calibration (measure with a tape measure and adjust):
#   FULL_DISTANCE_MM  = sensor->water distance when the tank is FULL  (100%, the air-gap "offset")
#   EMPTY_DISTANCE_MM = sensor->bottom distance when the tank is EMPTY (0%)
FULL_DISTANCE_MM = 300
EMPTY_DISTANCE_MM = 2000

# Sensor reading
SAMPLES = 5  # Number of reads per measurement (the median is used)
READ_TIMEOUT_MS = 1000  # Max time to wait for a valid packet

CHANNEL = 3  # Receiver's channel
MAC_STRING = "C8:F0:9E:A7:B5:9D"  # Receiver's MAC

# Platform detection for ESP8266 vs ESP32 differences
IS_ESP8266 = sys.platform == "esp8266"

# UART pins for the ESP32 (the ESP8266 uses UART0 with its default pins)
ESP32_UART_ID = 2
ESP32_UART_TX = 17
ESP32_UART_RX = 16

# peer in byte format = b"\xaa\xbb\xcc\xdd\xee\xff"
peer = bytes([int(p, 16) for p in MAC_STRING.split(":")])


def wifi_reset():  # Reset wifi to AP_IF off, STA_IF on and disconnected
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


sta, ap = wifi_reset()
sta.config(channel=CHANNEL)

e = espnow.ESPNow()
e.active(True)
e.add_peer(peer)

# UART at 9600 baud (A02YYUW)
if IS_ESP8266:
    # ESP8266: UART0 on TX=GPIO1 and RX=GPIO3 (shared with the USB REPL)
    uart = machine.UART(0, baudrate=9600)
    uart.init(9600, bits=8, parity=None, stop=1)
else:
    # ESP32: dedicated UART so it doesn't interfere with the REPL on UART0
    uart = machine.UART(
        ESP32_UART_ID,
        baudrate=9600,
        bits=8,
        parity=None,
        stop=1,
        tx=ESP32_UART_TX,
        rx=ESP32_UART_RX,
    )


def median(values):
    """Return the median of a list of numbers."""
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2


def read_distance_mm(timeout_ms=READ_TIMEOUT_MS):
    """
    Read the UART bus until a valid A02YYUW data packet is found and return
    the distance in millimeters, or None if no valid packet arrives within
    timeout_ms (prevents the read from blocking forever).
    """
    # The sensor sends data continuously.
    # Read byte by byte until we find the header (0xFF).
    deadline = time.ticks_add(time.ticks_ms(), timeout_ms)
    while time.ticks_diff(deadline, time.ticks_ms()) > 0:
        if uart.any():
            # 1. Look for the header byte
            header = uart.read(1)
            if header == b"\xff":

                # 2. Read the next 3 bytes (High data, Low data, Checksum)
                data = uart.read(3)

                if data and len(data) == 3:
                    h_data, l_data, checksum = data[0], data[1], data[2]

                    # 3. Validate the checksum
                    # The checksum is (0xFF + H_DATA + L_DATA) truncated to 8 bits
                    if ((0xFF + h_data + l_data) & 0xFF) == checksum:

                        # 4. Assemble the distance
                        return (h_data << 8) | l_data
                    # Checksum failed: corrupt packet, keep searching
        else:
            # Small pause to avoid hogging the CPU when there's no data
            time.sleep_ms(10)

    return None


def get_distance_mm(samples=SAMPLES, timeout_ms=READ_TIMEOUT_MS):
    """
    Take several reads and return the median in mm to filter out outliers
    (foam, ripples, echoes). Returns None if no valid reading is obtained.
    """
    readings = []
    for _ in range(samples):
        d = read_distance_mm(timeout_ms)
        if d is not None:
            readings.append(d)

    if not readings:
        return None

    return median(readings)


def calculate_percentage(distance_to_water_mm):
    """
    Compute the tank fill percentage from the measured distance, using the
    two-point calibration (FULL/EMPTY).

      100%  when distance == FULL_DISTANCE_MM  (water at the top, air-gap offset)
        0%  when distance == EMPTY_DISTANCE_MM (water at the bottom)
    """
    # Usable measuring range = real height of the water column
    span_mm = EMPTY_DISTANCE_MM - FULL_DISTANCE_MM

    # The closer the water is to the sensor, the fuller the tank
    percentage = (EMPTY_DISTANCE_MM - distance_to_water_mm) / span_mm * 100

    # Clamp between 0 and 100 (guards against readings outside the calibrated range)
    percentage = max(0, min(100, percentage))

    return percentage


print("Starting tank level meter...")

# while True:
#     try:
#         # 1. Get the distance (empty space)
#         distance_to_water_mm = get_distance_mm()
#
#         if distance_to_water_mm is not None:
#             # 2. Compute the percentage (filled space)
#             percent_full = calculate_percentage(distance_to_water_mm)
#
#             print(f"Distance to water: {distance_to_water_mm:.0f} mm")
#             print(f"Tank level: {percent_full:.1f} %")
#             print("-----------------------------")
#
#         else:
#             print("Could not read the sensor (checksum failed or no data).")
#
#     except KeyboardInterrupt:
#         print("Stopped.")
#         break
#     except Exception as e:
#         print(f"Error: {e}")
#
#     # Wait 5 seconds before the next measurement
#     time.sleep(5)


try:
    distance_to_water_mm = get_distance_mm()

    if distance_to_water_mm is not None:

        percentage = calculate_percentage(distance_to_water_mm)

        print(f"Distance to water: {distance_to_water_mm:.0f} mm")
        print(f"Tank level: {percentage:.1f} %")

        # 'f' means we pack the number as a "float" (4 bytes)
        data_packet = struct.pack("f", percentage)

        e.send(peer, data_packet)
        print("Data sent over ESP-NOW.")

    else:
        print("Could not read the sensor (checksum failed or no data).")

except Exception as e:
    print(f"Error: {e}")

print("Sleeping for 15 minutes...")
# machine.deepsleep uses milliseconds and works on ESP8266 and ESP32
machine.deepsleep(900000)  # 900,000 ms = 15 min
