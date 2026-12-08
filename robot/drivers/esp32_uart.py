"""Comunicación con el ESP32 por UART (``/dev/serial0``, 115200 baud).

El robot funciona completo sin el ESP32; este módulo solo agrega funciones
extra. Se activa con ``esp32.habilitado: true`` en ``config.yaml``.

Se aceptan dos formatos, uno por línea terminada en ``\\n``:

1) Sensores ambientales en texto ``clave=valor`` separado por ``;``
   (firmware ``firmware/esp32_sensores``)::

       T=25.3;H=60.0;CO=1234      DHT11 (°C, % HR) + MQ-7 (ADC de 12 bits, 0-4095)
       ERR_DHT;CO=1234            el DHT11 falló: no vienen T ni H

   Se entrega al robot como
   ``{"t": "sensores", "temperatura": 25.3, "humedad": 60.0, "co_adc": 1234, "error_dht": False}``.

2) Mensajes JSON (firmware ``firmware/esp32_ejemplo``):

Raspberry Pi → ESP32
    {"t": "estado", "paro": false, "v_izq": 0.12, "v_der": 0.12}   (2 Hz)
    {"t": "paro"}                                                  (inmediato)

ESP32 → Raspberry Pi
    {"t": "bateria", "v": 7.62}        voltaje del paquete LiPo
    {"t": "paro"}                      botón de paro físico conectado al ESP32
    {"t": "latido"}                    mantiene la conexión viva
    {"t": "log", "msg": "texto"}       mensaje de diagnóstico

Conexión: ESP32 GPIO17 (TX2) → Pi pin 10 (GPIO15, RX); ESP32 GPIO16 (RX2) ← Pi
pin 8 (GPIO14, TX); GND común (Pi pin 6).
Ambos trabajan con lógica de 3.3 V, no se requiere convertidor de nivel.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

# Rangos físicamente posibles: un valor fuera de ellos indica una línea corrupta
RANGOS = {"T": (-40.0, 85.0), "H": (0.0, 100.0), "CO": (0.0, 4095.0)}
_BANDERA = re.compile(r"^[A-Z][A-Z0-9_]*$")    # ERR_DHT y similares
_CLAVE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def parsear(linea: bytes | str) -> dict | None:
    """Parseo base del formato ``clave=valor;...``.

    Devuelve ``{"T": 25.3, "H": 60.0, "CO": 1234.0}`` o, si el DHT11 falla,
    ``{"ERR_DHT": True, "CO": 1234.0}``. Devuelve ``None`` (sin lanzar
    excepciones) si la línea está vacía, corrupta o tiene valores imposibles.
    """
    if isinstance(linea, bytes):
        linea = linea.decode("utf-8", errors="replace")
    linea = linea.strip()
    if not linea:
        return None
    datos: dict = {}
    for campo in linea.split(";"):
        campo = campo.strip()
        if not campo:
            continue                      # ';' sobrante al final
        if "=" in campo:
            clave, valor = (x.strip() for x in campo.split("=", 1))
            if not _CLAVE.match(clave):
                return None
            try:
                numero = float(valor)
            except ValueError:
                return None
            if not math.isfinite(numero):
                return None
            minimo, maximo = RANGOS.get(clave, (-math.inf, math.inf))
            if not minimo <= numero <= maximo:
                return None
            datos[clave] = numero
        elif _BANDERA.match(campo):
            datos[campo] = True           # por ejemplo ERR_DHT
        else:
            return None                   # bytes basura de la UART
    return datos or None


def lectura_sensores(datos: dict | None) -> dict | None:
    """Convierte el resultado de :func:`parsear` al mensaje interno ``t=sensores``.

    El firmware siempre envía ``CO``: una línea sin él se considera truncada
    (por ejemplo, bytes perdidos en la UART) y se descarta. Si falta ``T`` o
    ``H`` se trata como fallo del DHT11.
    """
    if not datos:
        return None
    tiene_th = "T" in datos and "H" in datos
    co = datos.get("CO")
    if co is None:
        return None
    error_dht = bool(datos.get("ERR_DHT")) or not tiene_th
    return {
        "t": "sensores",
        "temperatura": None if error_dht else datos["T"],
        "humedad": None if error_dht else datos["H"],
        "co_adc": int(round(co)),
        "error_dht": error_dht,
    }


def adc_a_voltaje(co_adc: float | None, vref: float = 3.3, divisor: float = 1.0,
                  resolucion: int = 4095) -> float | None:
    """Voltaje en la salida AO del MQ-7 a partir de la lectura del ADC del ESP32.

    ``divisor`` es el factor del divisor resistivo entre el módulo y el ESP32
    (1.0 si no hay divisor; 1.5 con 10 kΩ / 20 kΩ para un módulo a 5 V).
    """
    if co_adc is None:
        return None
    return max(0.0, min(float(co_adc), resolucion)) / resolucion * vref * divisor


def decodificar_linea(linea: bytes | str) -> dict | None:
    """Convierte una línea recibida en un diccionario; None si es inválida.

    Nunca lanza excepciones: las líneas vacías o corruptas se descartan.
    """
    if isinstance(linea, bytes):
        linea = linea.decode("utf-8", errors="replace")
    linea = linea.strip()
    if not linea:
        return None
    if not linea.startswith("{"):
        return lectura_sensores(parsear(linea))
    try:
        msg = json.loads(linea)
    except json.JSONDecodeError:
        return None
    return msg if isinstance(msg, dict) and "t" in msg else None


def codificar_mensaje(msg: dict) -> bytes:
    return (json.dumps(msg, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


class Esp32Uart:
    """Hilo lector/escritor del puerto serie hacia el ESP32."""

    def __init__(self, puerto: str = "/dev/serial0", baudios: int = 115200,
                 al_recibir: Callable[[dict], None] | None = None,
                 tiempo_conexion_s: float = 5.0):
        self.puerto = puerto
        # El firmware de sensores envía una línea cada 2 s: con 5 s se tolera
        # perder una línea sin marcar el módulo como desconectado.
        self.tiempo_conexion_s = tiempo_conexion_s
        self.baudios = baudios
        self.al_recibir = al_recibir
        self._serial = None
        self._hilo: threading.Thread | None = None
        self._activo = threading.Event()
        self._bloqueo_tx = threading.Lock()
        self.ultimo_mensaje = 0.0
        self.error = ""
        self.lineas_validas = 0
        self.lineas_descartadas = 0

    @property
    def conectado(self) -> bool:
        return self._serial is not None and (time.monotonic() - self.ultimo_mensaje) < self.tiempo_conexion_s

    def iniciar(self) -> None:
        import serial  # pyserial, importación diferida

        try:
            # Modo crudo (pyserial ya configura el puerto en raw, como
            # "stty raw -echo") y SIN control de flujo: el ESP32 solo usa TX/RX.
            self._serial = serial.Serial(self.puerto, self.baudios, timeout=0.2,
                                         rtscts=False, xonxoff=False, dsrdtr=False)
            self._serial.reset_input_buffer()     # descarta basura del arranque
        except Exception as e:
            self.error = str(e)
            self._serial = None
            log.warning("No se pudo abrir el puerto del ESP32 %s: %s", self.puerto, e)
            return
        self.error = ""
        self._activo.set()
        self._hilo = threading.Thread(target=self._leer, name="esp32-uart", daemon=True)
        self._hilo.start()
        log.info("Comunicación con ESP32 iniciada en %s", self.puerto)

    def _leer(self) -> None:
        while self._activo.is_set():
            try:
                linea = self._serial.readline()
            except Exception as e:  # pragma: no cover - solo en hardware
                self.error = str(e)
                time.sleep(0.5)
                continue
            if not linea:
                continue                  # tiempo de espera sin datos
            msg = decodificar_linea(linea)
            if msg is None:
                self.lineas_descartadas += 1
                log.debug("Línea del ESP32 descartada: %r", linea)
                continue
            self.lineas_validas += 1
            self.ultimo_mensaje = time.monotonic()
            if self.al_recibir:
                try:
                    self.al_recibir(msg)
                except Exception:
                    log.exception("Error procesando mensaje del ESP32")

    def enviar(self, msg: dict) -> bool:
        if self._serial is None:
            return False
        try:
            with self._bloqueo_tx:
                self._serial.write(codificar_mensaje(msg))
            return True
        except Exception as e:  # pragma: no cover - solo en hardware
            self.error = str(e)
            return False

    def detener(self) -> None:
        self._activo.clear()
        if self._hilo:
            self._hilo.join(timeout=1.0)
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:  # pragma: no cover
                pass
        self._serial = None

    def estado(self) -> dict:
        return {"puerto": self.puerto, "conectado": self.conectado, "error": self.error,
                "lineas_validas": self.lineas_validas, "lineas_descartadas": self.lineas_descartadas}
