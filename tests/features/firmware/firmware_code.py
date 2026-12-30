"""Programs for the tests, from a map of signal to what the program writes."""


def arduino(p, **more):
    return {"app/app.ino": f"""
#include <Wire.h>
#include <SoftwareSerial.h>
#define LED_PIN {p['LED']}
const int btnPin = {p['BTN']};
static const uint8_t BUZZER = {p['BUZZER']};
SoftwareSerial gps({p['RX']}, {p['TX']});
void setup() {{
  pinMode(LED_PIN, OUTPUT); pinMode(btnPin, INPUT_PULLUP); pinMode(BUZZER, OUTPUT);
  Wire.begin(); gps.begin(9600);
}}
void loop() {{ int potVal = analogRead({p['POT']}); /* pot */ if (!digitalRead(btnPin)) digitalWrite(LED_PIN, potVal > 5); tone(BUZZER, 440); }}
"""}  # fmt: skip


def esp_arduino(p, **more):
    return {"app/platformio.ini": f"[env:x]\nplatform = espressif32\nboard = {more.get('board', 'esp32dev')}\nframework = arduino\n",
            "app/src/main.cpp": f"""
#include <Arduino.h>
#include <Wire.h>
constexpr uint8_t kLedPin = {p['LED']};
enum Pins {{ PIN_BTN = {p['BTN']}, PIN_BUZZER = {p['BUZZER']} }};
#define POT_ADC {p['POT']}
void setup() {{
  Wire.begin({p['SDA']}, {p['SCL']});
  Serial1.begin(9600, SERIAL_8N1, {p['RX']}, {p['TX']});
  for (auto pin : {{ (int)kLedPin, (int)PIN_BUZZER }}) pinMode(pin, OUTPUT);
  pinMode(PIN_BTN, INPUT_PULLUP);
}}
void loop() {{ digitalWrite(kLedPin, digitalRead(PIN_BTN)); analogRead(POT_ADC); }}
"""}  # fmt: skip


def idf(p, **more):
    return {"app/main/main.c": f"""
#include "driver/gpio.h"
#include "driver/i2c.h"
#include "driver/uart.h"
#define LED_GPIO GPIO_NUM_{p['LED']}
#define BUZZER_GPIO ((gpio_num_t){p['BUZZER']})
#define BUTTON {p['BTN']}
#define GPS_TX {p['TX']}
#define GPS_RX {p['RX']}
static const int pot_pin = {p['POT']};
void app_main(void) {{
  gpio_config_t io = {{ .pin_bit_mask = (1ULL << LED_GPIO) | (1ULL << BUZZER_GPIO), .mode = GPIO_MODE_OUTPUT }};
  gpio_config(&io);
  gpio_set_direction(BUTTON, GPIO_MODE_INPUT);
  gpio_set_direction(pot_pin, GPIO_MODE_INPUT);
  i2c_config_t c = {{ .mode = I2C_MODE_MASTER, .sda_io_num = {p['SDA']}, .scl_io_num = {p['SCL']} }};
  i2c_param_config(I2C_NUM_0, &c);
  uart_set_pin(UART_NUM_1, GPS_TX, GPS_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
}}
"""}  # fmt: skip


def pico(p, **more):
    return {"app/main.c": f"""
#include "pico/stdlib.h"
#include "hardware/i2c.h"
#include "hardware/adc.h"
#define LED_PIN {p['LED']}
#define BTN_PIN {p['BTN']}
const uint BUZZER_PIN = {p['BUZZER']};
#define POT {p['POT']}
int main() {{
  gpio_init(LED_PIN); gpio_set_dir(LED_PIN, GPIO_OUT); gpio_init(BUZZER_PIN); gpio_set_dir(BUZZER_PIN, true);
  gpio_init(BTN_PIN); gpio_set_dir(BTN_PIN, GPIO_IN); gpio_pull_up(BTN_PIN);
  gpio_set_function({p['SDA']}, GPIO_FUNC_I2C); gpio_set_function({p['SCL']}, GPIO_FUNC_I2C);
  gpio_set_function({p['TX']}, GPIO_FUNC_UART); gpio_set_function({p['RX']}, GPIO_FUNC_UART);
  adc_gpio_init(POT);
  while (1) gpio_put(LED_PIN, gpio_get(BTN_PIN));
}}
"""}  # fmt: skip


def micropython(p, **more):
    q = (lambda x: f'"{x}"') if not str(p["LED"]).isdigit() else str
    return {"app/main.py": f"""
from machine import Pin, I2C, UART, ADC, PWM
LED = {q(p['LED'])}
led = Pin(LED, Pin.OUT)
button = Pin({q(p['BTN'])}, Pin.IN, Pin.PULL_UP)
buzzer = PWM(Pin({q(p['BUZZER'])}))
i2c = I2C(0, sda=Pin({q(p['SDA'])}), scl=Pin({q(p['SCL'])}))
gps = UART(1, 9600, tx=Pin({q(p['TX'])}), rx=Pin({q(p['RX'])}))
pot = ADC(Pin({q(p['POT'])}))
while True:
    led.value(button.value())
"""}  # fmt: skip


def stm32duino(p, **more):
    return arduino(p) | {"app/app.ino": arduino(p)["app/app.ino"].replace("Wire.begin();", f"Wire.setSDA({p['SDA']}); Wire.setSCL({p['SCL']}); Wire.begin();")}


def cubemx(p, **more):
    signal = {"LED": "GPIO_Output", "BTN": "GPIO_Input", "BUZZER": "GPIO_Output", "SDA": "I2C1_SDA", "SCL": "I2C1_SCL", "TX": "USART2_TX", "RX": "USART2_RX", "POT": "GPIO_Analog"}
    lines = [f"Mcu.UserName={more.get('chip', 'STM32F103C8Tx')}"]
    for name, pin in p.items():
        lines.append(f"{pin}.Signal={signal[name]}")
        if signal[name].startswith("GPIO"):
            lines += [f"{pin}.GPIOParameters=GPIO_Label", f"{pin}.GPIO_Label={name}"]
    return {"app/app.ioc": "\n".join(lines) + "\n"}


def zephyr(p, **more):
    def split(x):
        return int(x[1]), int(x[3:])

    def at(x):
        return "&gpio{} {}".format(*split(x))

    def psel(kind, x):
        return "<NRF_PSEL({}, {}, {})>".format(kind, *split(x))

    return {"app/app.overlay": f"""
/ {{
  leds {{ compatible = "gpio-leds"; led0: led_0 {{ gpios = <{at(p['LED'])} GPIO_ACTIVE_LOW>; }}; buzzer: buzzer_0 {{ gpios = <{at(p['BUZZER'])} 0>; }}; }};
  buttons {{ compatible = "gpio-keys"; button0: button_0 {{ gpios = <{at(p['BTN'])} (GPIO_PULL_UP | GPIO_ACTIVE_LOW)>; }}; }};
}};
&pinctrl {{
  i2c0_default: i2c0_default {{ group1 {{ psels = {psel('TWIM_SDA', p['SDA'])}, {psel('TWIM_SCL', p['SCL'])}; }}; }};
  uart0_default: uart0_default {{ group1 {{ psels = {psel('UART_TX', p['TX'])}, {psel('UART_RX', p['RX'])}; }}; }};
}};
"""}  # fmt: skip


# Chip, way of writing, column of the table, more.
FAMILIES = {
    "avr-arduino": ("avr", arduino, 1, {}), "uno-arduino": ("uno", arduino, 1, {}), "nano-arduino": ("nano", arduino, 1, {}),
    "esp32-arduino": ("esp32", esp_arduino, 1, {"board": "esp32dev"}), "s3-arduino": ("s3", esp_arduino, 1, {"board": "esp32-s3-devkitc-1"}),
    "c3-arduino": ("c3", esp_arduino, 1, {"board": "esp32-c3-devkitm-1"}), "esp32-idf": ("esp32", idf, 1, {}), "s3-idf": ("s3", idf, 1, {}),
    "pico-sdk": ("pico", pico, 1, {}), "rp2040-sdk": ("rp2040", pico, 1, {}), "pico-py": ("pico", micropython, 1, {}), "esp32-py": ("esp32", micropython, 1, {}),
    "rp2040-arduino": ("rp2040", esp_arduino, 1, {"board": "pico"}), "stm32-duino": ("stm32", stm32duino, 2, {}), "stm32-cube": ("stm32", cubemx, 2, {}),
    "stm32-py": ("stm32", micropython, 2, {}), "nrf-zephyr": ("nrf", zephyr, 2, {}),
}  # fmt: skip


def write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return "app"
