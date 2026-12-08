#!/usr/bin/env python3
"""Prueba de los sensores del ESP32 (DHT11 + MQ-7) por UART, sin la interfaz.

Lee /dev/serial0 a 115200 baud e imprime cada lectura, por ejemplo:

    Temp: 25.3 °C  Hum: 60.0 %  CO (ADC): 1234  (≈ 0.99 V)
    Error en DHT11, CO = 1234

Las líneas vacías, corruptas o con valores imposibles se descartan y se
cuentan; si no llega nada en 5 s avisa y sigue esperando (no se cae).

Antes de usarlo en la Pi:
    1) sudo raspi-config -> Interface Options -> Serial Port:
       login shell = No, hardware = Sí. Reiniciar.
    2) Si no llegan datos: agregar  dtoverlay=disable-bt  en
       /boot/firmware/config.txt y reiniciar.
    3) Prueba rápida sin Python:  cat /dev/serial0
    4) Detén el servicio del robot si está corriendo (usa el mismo puerto):
       sudo systemctl stop robot-inspeccion

Uso:
    python scripts/pruebas/probar_esp32.py
    python scripts/pruebas/probar_esp32.py --puerto /dev/ttyUSB0
    python scripts/pruebas/probar_esp32.py --sim      # sin hardware (líneas de ejemplo)
"""

import argparse
import itertools
import sys
import time

from _comun import cargar_config, titulo

from robot.drivers.esp32_uart import adc_a_voltaje, lectura_sensores, parsear

LINEAS_SIMULADAS = [
    b"T=25.3;H=60.0;CO=1234\n",
    b"T=25.4;H=59.8;CO=1240\n",
    b"ERR_DHT;CO=1251\n",
    b"\n",                        # línea vacía
    b"T=2\xff\xfe;H=6\n",         # bytes corruptos
    b"T=25.5;H=59.5;CO=1236\n",
]


class PuertoSimulado:
    """Imita serial.Serial.readline() con líneas de ejemplo cada 2 s."""

    def __init__(self):
        self._lineas = itertools.cycle(LINEAS_SIMULADAS)

    def readline(self) -> bytes:
        time.sleep(0.5)
        return next(self._lineas)

    def close(self) -> None:
        pass


def abrir_puerto(puerto: str, baudios: int):
    try:
        import serial
    except ImportError:
        sys.exit("ERROR: falta pyserial. Ejecuta:  pip install pyserial")
    try:
        return serial.Serial(puerto, baudios, timeout=5, rtscts=False, xonxoff=False, dsrdtr=False)
    except Exception as e:  # serial.SerialException, PermissionError...
        sys.exit(f"ERROR: no se pudo abrir {puerto}: {e}\n"
                 "  - ¿Activaste el UART en raspi-config (login shell No, hardware Sí)?\n"
                 "  - ¿Tu usuario está en el grupo dialout?  sudo usermod -aG dialout $USER\n"
                 "  - ¿El servicio del robot está usando el puerto?  sudo systemctl stop robot-inspeccion")


def formatear(d: dict, vref: float, divisor: float) -> str:
    """Texto de una lectura ya parseada (mismo formato que el script original)."""
    co = d["CO"]                     # lectura_sensores() ya exigió que exista
    if "ERR_DHT" in d or "T" not in d or "H" not in d:
        return f"Error en DHT11, CO = {co:.0f}"
    return (f"Temp: {d['T']} °C  Hum: {d['H']} %  CO (ADC): {co:.0f}"
            f"  (≈ {adc_a_voltaje(co, vref, divisor):.2f} V)")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--puerto", help="Puerto serie (por defecto el de config.yaml, /dev/serial0)")
    parser.add_argument("--baudios", type=int, help="Velocidad (por defecto 115200)")
    parser.add_argument("--sim", action="store_true", help="Usar líneas de ejemplo en lugar del puerto real")
    args = parser.parse_args()

    e = cargar_config().seccion("esp32")
    s = e.get("sensores", {}) or {}
    vref, divisor = float(s.get("mq7_vref", 3.3)), float(s.get("mq7_divisor", 1.0))
    puerto = args.puerto or e.get("puerto", "/dev/serial0")
    baudios = args.baudios or int(e.get("baudios", 115200))

    titulo("PRUEBA DE SENSORES DEL ESP32 (DHT11 + MQ-7 por UART)")
    ser = PuertoSimulado() if args.sim else abrir_puerto(puerto, baudios)
    print(f"Leyendo {'(simulado)' if args.sim else puerto} a {baudios} baud. Ctrl+C para salir.\n")

    validas = descartadas = 0
    try:
        while True:
            try:
                crudo = ser.readline()
            except Exception as ex:  # cable suelto, puerto cerrado...
                print(f"[!] Error leyendo el puerto: {ex}. Reintentando en 1 s…")
                time.sleep(1.0)
                continue
            if not crudo:
                print("[…] Sin datos en 5 s: revisa TX/RX cruzados, GND común y que el ESP32 esté encendido.")
                continue
            # errors="replace" (no "ignore"): un byte dañado invalida la línea
            # en lugar de desaparecer y dejar algo que parece válido
            linea = crudo.decode("utf-8", errors="replace").strip()
            if not linea:
                continue
            d = parsear(linea)
            if d is None or lectura_sensores(d) is None:
                descartadas += 1
                print(f"[x] Línea descartada ({descartadas}): {linea!r}")
                continue
            validas += 1
            print(formatear(d, vref, divisor))
    except KeyboardInterrupt:
        print(f"\nLíneas válidas: {validas}  descartadas: {descartadas}")
    finally:
        ser.close()


if __name__ == "__main__":
    main()
