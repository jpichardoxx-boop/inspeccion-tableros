"""Pruebas sin hardware de la lectura de sensores del ESP32 (DHT11 + MQ-7 por UART)."""

import time

import pytest

from robot.drivers.esp32_uart import (Esp32Uart, adc_a_voltaje, decodificar_linea,
                                      lectura_sensores, parsear)


# ----------------------------------------------------------------------------
#  Parseo de líneas
# ----------------------------------------------------------------------------
def test_parsear_lectura_normal():
    assert parsear("T=25.3;H=60.0;CO=1234") == {"T": 25.3, "H": 60.0, "CO": 1234.0}
    assert parsear(b"T=25.3;H=60.0;CO=1234\r\n") == {"T": 25.3, "H": 60.0, "CO": 1234.0}


def test_parsear_error_dht():
    assert parsear("ERR_DHT;CO=1234") == {"ERR_DHT": True, "CO": 1234.0}


@pytest.mark.parametrize("linea", [
    "", "   ", b"\n", b"\r\n",               # vacías
    "T=abc;H=60;CO=1",                       # número inválido
    "T=25.3;H=6\x00garbage",                 # basura
    b"T=2\xff\xfe;H=6",                      # bytes no UTF-8
    "hola mundo",                            # texto sin formato
    "T=25.3;H=160.0;CO=1234",                # humedad imposible
    "T=25.3;H=60.0;CO=9999",                 # fuera del ADC de 12 bits
    "T=nan;H=60;CO=1",                       # NaN
    "T=inf;H=60;CO=1",
    "=5;CO=1",                               # clave vacía
])
def test_parsear_descarta_lineas_corruptas(linea):
    assert parsear(linea) is None
    assert decodificar_linea(linea) is None


def test_parsear_tolera_punto_y_coma_final_y_espacios():
    assert parsear(" T = 20.0 ; H=40 ; CO=10 ;") == {"T": 20.0, "H": 40.0, "CO": 10.0}


# ----------------------------------------------------------------------------
#  Mensaje interno
# ----------------------------------------------------------------------------
def test_decodificar_linea_sensores():
    assert decodificar_linea(b"T=25.3;H=60.0;CO=1234\n") == {
        "t": "sensores", "temperatura": 25.3, "humedad": 60.0, "co_adc": 1234, "error_dht": False}


def test_decodificar_linea_err_dht_sin_t_ni_h():
    msg = decodificar_linea(b"ERR_DHT;CO=1234\n")
    assert msg == {"t": "sensores", "temperatura": None, "humedad": None, "co_adc": 1234, "error_dht": True}


def test_linea_incompleta_se_trata_como_error_dht():
    # Si se pierde H en la transmisión no se usa una T suelta
    msg = decodificar_linea("T=25.3;CO=1200")
    assert msg["error_dht"] is True and msg["temperatura"] is None and msg["co_adc"] == 1200


def test_linea_sin_datos_reconocibles():
    assert lectura_sensores(parsear("FOO=1")) is None
    assert decodificar_linea("XYZ") is None


def test_linea_truncada_sin_co_se_descarta():
    # "T=25.3;H=60.0;CO=1234" con bytes perdidos
    assert decodificar_linea("T=25.3;H=60.0") is None
    assert decodificar_linea(b"T=2\xff;H=6\n") is None
    assert decodificar_linea("ERR_DHT") is None


def test_json_sigue_funcionando():
    assert decodificar_linea(b'{"t":"bateria","v":7.6}\n') == {"t": "bateria", "v": 7.6}
    assert decodificar_linea(b'{"t":"bateria"') is None


def test_adc_a_voltaje():
    assert adc_a_voltaje(None) is None
    assert adc_a_voltaje(0) == 0.0
    assert adc_a_voltaje(4095) == pytest.approx(3.3)
    assert adc_a_voltaje(4095, 3.3, 1.5) == pytest.approx(4.95)
    assert adc_a_voltaje(99999) == pytest.approx(3.3)     # se limita al rango


# ----------------------------------------------------------------------------
#  Hilo lector con un puerto serie falso
# ----------------------------------------------------------------------------
class SerialFalso:
    def __init__(self, lineas):
        self.lineas = list(lineas)

    def readline(self):
        if self.lineas:
            return self.lineas.pop(0)
        time.sleep(0.02)
        return b""               # tiempo de espera sin datos

    def write(self, _datos):
        return len(_datos)

    def close(self):
        pass


def _esperar(cond, t=2.0):
    fin = time.monotonic() + t
    while time.monotonic() < fin:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_hilo_lector_no_se_cae_con_basura():
    recibidos = []
    esp = Esp32Uart(al_recibir=recibidos.append)
    esp._serial = SerialFalso([b"\xff\xfe\n", b"T=25.3;H=60.0;CO=1234\n", b"", b"basura\n",
                               b"ERR_DHT;CO=1300\n", b"T=x;H=1\n", b"T=26.0;H=55.0;CO=1250\n"])
    esp._activo.set()
    import threading
    esp._hilo = threading.Thread(target=esp._leer, daemon=True)
    esp._hilo.start()
    try:
        assert _esperar(lambda: len(recibidos) == 3)
        assert [m["error_dht"] for m in recibidos] == [False, True, False]
        assert esp.lineas_validas == 3 and esp.lineas_descartadas == 3
        assert esp.conectado
        assert esp.estado()["lineas_descartadas"] == 3
    finally:
        esp.detener()


def test_callback_con_error_no_detiene_el_hilo():
    recibidos = []

    def al_recibir(msg):
        recibidos.append(msg)
        raise RuntimeError("falla del consumidor")

    esp = Esp32Uart(al_recibir=al_recibir)
    esp._serial = SerialFalso([b"T=20;H=50;CO=1\n", b"T=21;H=50;CO=2\n"])
    esp._activo.set()
    import threading
    esp._hilo = threading.Thread(target=esp._leer, daemon=True)
    esp._hilo.start()
    try:
        assert _esperar(lambda: len(recibidos) == 2)
    finally:
        esp.detener()


# ----------------------------------------------------------------------------
#  Integración con el robot (simulación)
# ----------------------------------------------------------------------------
class Esp32Falso:
    conectado = True
    error = ""

    def estado(self):
        return {"puerto": "falso", "conectado": True, "error": ""}

    def enviar(self, _msg):
        return True

    def detener(self):
        pass


def test_robot_usa_lecturas_del_esp32(robot_sim):
    robot_sim.esp32 = Esp32Falso()
    robot_sim._mensaje_esp32(decodificar_linea("T=31.5;H=42.0;CO=2048"))
    crudo = robot_sim._crudo_esp32()
    assert crudo["temperatura"] == 31.5 and crudo["humedad"] == 42.0
    assert crudo["v_mq7"] == pytest.approx(2048 / 4095 * 3.3)

    def ambiente_actualizado():
        a = robot_sim.ambiente
        return a.get("temperatura") == 31.5 and a.get("esp32", {}) and a["esp32"]["co_adc"] == 2048
    assert _esperar(ambiente_actualizado)


def test_robot_err_dht_conserva_ultima_th_y_luego_la_descarta(robot_sim):
    robot_sim.esp32 = Esp32Falso()
    robot_sim._mensaje_esp32(decodificar_linea("T=30.0;H=50.0;CO=1000"))
    robot_sim._mensaje_esp32(decodificar_linea("ERR_DHT;CO=1100"))
    crudo = robot_sim._crudo_esp32()
    assert crudo["temperatura"] == 30.0 and robot_sim.errores_dht_esp32 == 1
    assert crudo["v_mq7"] == pytest.approx(1100 / 4095 * 3.3)
    # La T/H válida caduca; el CO sigue vigente
    robot_sim._t_esp32_th -= 60
    crudo = robot_sim._crudo_esp32()
    assert "temperatura" not in crudo and crudo["v_mq7"] is not None


def test_robot_ignora_lecturas_viejas(robot_sim):
    robot_sim.esp32 = Esp32Falso()
    robot_sim._mensaje_esp32(decodificar_linea("T=30.0;H=50.0;CO=1000"))
    robot_sim._t_esp32_sensores -= 60
    assert robot_sim._crudo_esp32() is None


def test_robot_sin_esp32_no_cambia_nada(robot_sim):
    assert robot_sim.esp32 is None
    assert robot_sim._crudo_esp32() is None


# ----------------------------------------------------------------------------
#  Sensores activos: la interfaz oculta los que no están instalados
# ----------------------------------------------------------------------------
def test_sensores_activos_configuracion_del_robot(robot_sim):
    robot_sim.aplicar_configuracion({"esp32.habilitado": True})
    act = robot_sim.sensores_activos()
    # Config. actual: DHT11 y MQ-7 en el ESP32; MQ-2, LDR, PIR y piezo apagados
    assert act["temperatura"] and act["mq7"]
    assert not (act["mq2"] or act["luz"] or act["pir"] or act["vibracion"])


def test_pagina_ambiente_oculta_sensores_desactivados(robot_sim):
    from robot.web.app import crear_app

    app, _ = crear_app(robot_sim)
    html = app.test_client().get("/ambiente").get_data(as_text=True)
    assert "Monóxido de carbono MQ-7" in html
    assert "Presencia (PIR)" not in html and "Poca luz (LDR)" not in html
    assert '"mq2": false' in html
    cfg = app.test_client().get("/configuracion").get_data(as_text=True)
    assert "sensores.mq2.alarma_ppm" not in cfg and "sensores.mq7.alarma_ppm" in cfg
