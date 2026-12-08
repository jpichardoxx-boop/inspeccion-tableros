/*
 * Firmware de sensores del ESP32 para el robot de inspección de tableros.
 *
 * Lee un DHT11 (temperatura y humedad) y un MQ-7 (monóxido de carbono) y
 * envía una línea de texto a la Raspberry Pi cada 2 s por UART (115200 baud):
 *
 *   T=25.3;H=60.0;CO=1234\n    lectura normal
 *   ERR_DHT;CO=1234\n          el DHT11 falló (no se envían T ni H)
 *
 * CO es la lectura cruda del ADC de 12 bits (0-4095), NO son ppm. La
 * Raspberry la convierte a voltaje y calcula ppm con la curva del MQ-7 de
 * config.yaml (después de calibrar en aire limpio desde la interfaz).
 *
 * Conexiones:
 *   ESP32 GPIO17 (TX2) -> Raspberry pin 10 (GPIO15, RX)
 *   ESP32 GPIO16 (RX2) <- Raspberry pin 8  (GPIO14, TX)
 *   ESP32 GND          -- Raspberry pin 6  (GND)       ¡obligatorio!
 *   DHT11 datos        -> ESP32 GPIO2 (pull-up 10 kΩ a 3.3 V si el módulo no lo trae)
 *   MQ-7 AO            -> ESP32 GPIO32 (ADC1)
 *
 * IMPORTANTE:
 *   - El ADC del ESP32 admite como máximo ~3.3 V. Si el módulo MQ-7 se
 *     alimenta a 5 V, su salida AO puede llegar a 5 V: poner un divisor
 *     10 kΩ (serie) / 20 kΩ (a GND) y fijar esp32.sensores.mq7_divisor: 1.5
 *     en config.yaml.
 *   - GPIO32 es entrada analógica en el ESP32 clásico (DevKit / WROOM).
 *     En un ESP32-S3 el GPIO32 NO tiene ADC: usar un pin ADC1 como GPIO4
 *     y cambiar MQ7_PIN.
 *
 * Librería: "DHT sensor library" de Adafruit (y "Adafruit Unified Sensor").
 * El monitor serie del IDE (USB, 115200) muestra las mismas líneas.
 */

#include <DHT.h>

#define DHT_PIN 2
#define DHT_TYPE DHT11
#define MQ7_PIN 32
#define RPI_RX 16
#define RPI_TX 17

DHT dht(DHT_PIN, DHT_TYPE);

void setup() {
  Serial.begin(115200);                                  // USB, para depurar
  Serial2.begin(115200, SERIAL_8N1, RPI_RX, RPI_TX);     // hacia la Raspberry
  dht.begin();
  analogReadResolution(12);
  delay(2000);                                           // el DHT11 necesita tiempo al arrancar
}

void loop() {
  float h = dht.readHumidity();
  float t = dht.readTemperature();
  int co = analogRead(MQ7_PIN);

  char buf[64];
  if (isnan(h) || isnan(t)) snprintf(buf, sizeof(buf), "ERR_DHT;CO=%d\n", co);
  else snprintf(buf, sizeof(buf), "T=%.1f;H=%.1f;CO=%d\n", t, h, co);

  Serial2.print(buf);
  Serial.print(buf);
  delay(2000);                                           // el DHT11 admite 1 lectura por segundo como máximo
}
