# Pasos para aplicar los cambios en la Raspberry Pi

Configuración del robot con **motores + encoders, puente H L298N, MQ-7 (salida digital) y DHT11**.
Los demás sensores (MQ-2, LDR, PIR, piezoeléctrico, ADS1115) están desactivados en `config.yaml`.
El control se maneja por **Bluetooth** con un control Xbox o con un **celular Android** que emula un gamepad.

> Las cámaras (MLX90640 y webcam) siguen activas porque son la función de inspección del robot.
> Si no están conectadas el robot arranca igual y lo indica en *Configuración → Diagnóstico*.
> Para apagarlas: `camara_termica.habilitada: false` en `config.yaml`.

---

## 1. Revisar las conexiones (numeración BCM)

| Componente | Señal | GPIO (BCM) | Pin físico |
|---|---|---|---|
| L298N motor izquierdo | ENA (PWM) / IN1 / IN2 | 18 / 23 / 24 | 12 / 16 / 18 |
| L298N motor derecho | ENB (PWM) / IN3 / IN4 | 13 / 27 / 22 | 33 / 13 / 15 |
| Encoder izquierdo | A / B | 17 / 16 | 11 / 36 |
| Encoder derecho | A / B | 5 / 6 | 29 / 31 |
| DHT11 | DATA | 4 | 7 |
| MQ-7 | DO | 8 | 24 |
| Alarma (opcional) | Zumbador / LED rojo | 21 / 19 | 40 / 35 |

- **Encoders y DHT11 a 3.3 V** (pin 1 o 17). Los GPIO de la Pi no toleran 5 V.
- **MQ-7 a 5 V** (pin 2 o 4) por el calefactor. Su salida **DO** debe pasar por un divisor
  (por ejemplo 10 kΩ en serie y 20 kΩ a GND) antes de GPIO8.
- **Tierra común** entre batería, L298N y Raspberry Pi. Quitar los jumpers ENA/ENB del L298N.
- No alimentar la Pi desde el regulador de 5 V del L298N.

## 2. Bajar el código nuevo

En la Pi (por SSH o terminal):

```bash
cd ~
# Respaldar la carpeta anterior (conserva el historial de inspecciones en data/)
[ -d inspeccion-tableros ] && mv inspeccion-tableros inspeccion-tableros-respaldo

git clone -b claude/project-thread-3hehjn https://github.com/jpichardoxx-boop/inspeccion-tableros.git
cd inspeccion-tableros

# Recuperar capturas, base de datos y ajustes guardados desde la interfaz
[ -d ../inspeccion-tableros-respaldo/data ] && cp -r ../inspeccion-tableros-respaldo/data .
```

> Cuando el pull request se integre a `main`, usar `git clone https://github.com/jpichardoxx-boop/inspeccion-tableros.git`
> (sin `-b ...`). Para actualizar después basta con `git pull` dentro de la carpeta.
> Si GitHub pide usuario y contraseña, el repositorio es privado: usar un token personal
> como contraseña o pedir acceso al dueño del repositorio.

## 3. Instalar (una vez, o si la carpeta cambió de lugar)

```bash
sudo bash scripts/instalar_pi.sh
sudo reboot
```

El instalador habilita pigpiod, I2C, UART, Bluetooth, desactiva SPI (GPIO8 se usa para el MQ-7),
crea el entorno `.venv` y el servicio `robot-inspeccion`. También cambia el nombre de la Pi a `robot`
(la interfaz queda en `http://robot.local:5000`).

## 4. Probar cada parte (con el servicio detenido)

```bash
cd ~/inspeccion-tableros
sudo systemctl stop robot-inspeccion
.venv/bin/python scripts/pruebas/probar_motores.py        # robot levantado, orugas sin tocar el piso
.venv/bin/python scripts/pruebas/probar_encoders.py
.venv/bin/python scripts/pruebas/probar_sensores.py --sin-salidas
```

En `probar_sensores.py` deben aparecer la **temperatura y humedad** del DHT11 y el estado del MQ-7
(`DO MQ-7=ok` o `ALARMA`). Si T y HR salen `—`, revisar el cable de datos en GPIO4.
Ajustar el potenciómetro del módulo MQ-7 para que su LED DO esté apagado en aire limpio.

## 5. Conectar el control por Bluetooth

### Opción A: celular Android como control Xbox

1. Instalar en el celular **Gyro Gamepad: Android TV & PC** (Play Store, gratis con anuncios).
   Hace que el celular se presente por Bluetooth como un gamepad estándar (HID), sin instalar nada en la Pi.
2. En la Pi, dejarla visible y emparejar:
   ```bash
   bluetoothctl
     power on
     agent on
     default-agent
     discoverable on
     pairable on
     scan on
   ```
3. En la app, elegir conectar a un dispositivo y seleccionar la Pi (`robot`). Aceptar el código
   en ambos lados (en `bluetoothctl` escribir `yes`).
4. Cuando aparezca la dirección del celular (`XX:XX:XX:XX:XX:XX`), en `bluetoothctl`:
   ```
   trust XX:XX:XX:XX:XX:XX
   scan off
   quit
   ```
5. Verificar: `.venv/bin/python scripts/pruebas/probar_control_xbox.py`.
   Debe listar el celular como `<-- control` y mostrar los valores al mover los sticks.
   Si un botón sale cambiado, reasignarlo en la app (tiene remapeo de botones).

> En iPhone las apps no pueden hacerse pasar por un control Bluetooth. En ese caso
> usar la interfaz web en el navegador del celular (`http://robot.local:5000`, página *En vivo*),
> que trae un joystick táctil.

### Opción B: control Xbox real

Igual que arriba pero sin la app: poner el control en modo emparejamiento (botón de emparejar
hasta que el logo parpadee rápido), y en `bluetoothctl` usar `scan on`, `pair`, `trust` y `connect`
con su dirección.

### Botones

| Botón | Acción |
|---|---|
| Stick izquierdo | Avanzar / retroceder / girar (modo arcade) |
| Ambos sticks | Modo tanque: cada stick mueve una oruga |
| **B** | **Paro de emergencia** |
| Start / Menú (mantener 1.5 s) | Rearmar después de un paro |
| Select / Vista | Cambiar modo arcade ↔ tanque |
| LB / RB | Limitador de velocidad −25 % / +25 % |
| A | Captura rápida |

Si el celular se desconecta o se apaga la pantalla, el robot se detiene de inmediato.

## 6. Arrancar el robot

```bash
sudo systemctl start robot-inspeccion
journalctl -u robot-inspeccion -f          # ver mensajes (Ctrl+C para salir)
```

Abrir `http://robot.local:5000` (o `http://<IP-de-la-Pi>:5000`). En **Configuración → Diagnóstico**
debe verse: `DHT11 GPIO4`, `Sin ADS1115 (deshabilitado); MQ por salida digital`, `Gases (sí/no): MQ7 GPIO8`
y el control conectado. Después de 3 minutos de calentamiento, el MQ-7 ya puede disparar la alarma.

## Activar otro sensor más adelante

En `config.yaml`, sección `sensores`: cambiar `habilitado: false` a `true` en `pir`, `vibracion`,
`mq2` o `ldr` (y `ads1115` si se agrega el convertidor). Luego `sudo systemctl restart robot-inspeccion`.
