from __future__ import annotations

import re
from dataclasses import dataclass

OUT, IN, BOTH, ANY = "output", "input", "both", "unknown"


@dataclass(frozen=True)
class Spec:
    """What a call does with one of its arguments. `sure`: it sets the direction."""

    way: str = ANY
    role: str = ""
    about: str = ""
    sure: bool = False
    gpio: bool = False


o, i, b = Spec(OUT), Spec(IN), Spec(BOTH)


def _bus(*roles: str, gpio: bool = False) -> dict[int, Spec]:
    way = {"SDA": BOTH, "SCL": BOTH, "RX": IN, "MISO": IN, "CTS": IN}
    return {n: Spec(way.get(r, OUT), r, sure=True, gpio=gpio) for n, r in enumerate(roles) if r}


def _g(way: str, sure: bool = False) -> dict[int, Spec]:
    return {0: Spec(way, sure=sure, gpio=True)}


# Functions by name, and what each argument is. pinMode and its like are read by hand.
CALLS: dict[str, dict[int, Spec]] = {
    "digitalWrite": {0: o}, "analogWrite": {0: o}, "digitalToggle": {0: o}, "dacWrite": {0: o},
    "tone": {0: Spec(OUT, about="BUZZER")}, "noTone": {0: Spec(OUT, about="BUZZER")},
    "digitalRead": {0: i}, "analogRead": {0: i}, "analogReadMilliVolts": {0: i}, "touchRead": {0: i},
    "pulseIn": {0: i}, "pulseInLong": {0: i}, "digitalPinToInterrupt": {0: i}, "detachInterrupt": {},
    "digitalWriteFast": {0: o}, "digitalReadFast": {0: i}, "digitalToggleFast": {0: o},
    "ledcAttachPin": {0: o}, "ledcAttach": {0: o}, "ledcAttachChannel": {0: o}, "ledcDetachPin": {0: o},
    "shiftOut": {0: Spec(OUT, about="DATA"), 1: Spec(OUT, about="CLOCK")},
    "shiftIn": {0: Spec(IN, about="DATA"), 1: Spec(OUT, about="CLOCK")},
    "neopixelWrite": {0: Spec(OUT, about="LED")}, "rgbLedWrite": {0: Spec(OUT, about="LED")},
    # ESP-IDF
    "gpio_set_level": _g(OUT), "gpio_get_level": _g(IN), "gpio_reset_pin": _g(ANY),
    "gpio_pad_select_gpio": _g(ANY), "esp_rom_gpio_pad_select_gpio": _g(ANY), "gpio_set_pull_mode": _g(ANY),
    "gpio_pullup_en": _g(ANY), "gpio_pullup_dis": _g(ANY), "gpio_pulldown_en": _g(ANY),
    "gpio_pulldown_dis": _g(ANY), "gpio_isr_handler_add": _g(IN), "gpio_set_intr_type": _g(IN),
    "gpio_intr_enable": _g(IN), "gpio_wakeup_enable": _g(IN), "rtc_gpio_init": _g(ANY),
    "uart_set_pin": {k + 1: v for k, v in _bus("TX", "RX", "RTS", "CTS", gpio=True).items()},
    # Pico SDK
    "gpio_init": _g(ANY), "gpio_put": _g(OUT), "gpio_get": _g(IN), "gpio_pull_up": _g(ANY),
    "gpio_pull_down": _g(ANY), "gpio_disable_pulls": _g(ANY), "gpio_set_irq_enabled": _g(IN),
    "gpio_set_irq_enabled_with_callback": _g(IN), "adc_gpio_init": _g(IN, True), "gpio_xor": _g(OUT),
    "pwm_set_gpio_level": _g(OUT),
}  # fmt: skip

# Objects of the usual libraries: arguments of the constructor, or of one of their methods.
OBJECTS: dict[str, dict[int, Spec]] = {
    "DHT": {0: Spec(BOTH, about="DHT", sure=True)}, "OneWire": {0: Spec(BOTH, about="ONEWIRE", sure=True)},
    "Adafruit_NeoPixel": {1: Spec(OUT, about="NEOPIXEL", sure=True)},
    "SoftwareSerial": _bus("RX", "TX"), "RF24": {0: Spec(OUT, about="CE", sure=True), 1: Spec(OUT, "CS", sure=True)},
    "MFRC522": {0: Spec(OUT, "CS", sure=True), 1: Spec(OUT, "RESET", sure=True)}, "MCP_CAN": {0: Spec(OUT, "CS", sure=True)},
    "IRrecv": {0: Spec(IN, about="IR", sure=True)}, "IRsend": {0: Spec(OUT, about="IR", sure=True)},
    "Encoder": {0: i, 1: i}, "NewPing": {0: Spec(OUT, "TRIG", sure=True), 1: Spec(IN, "ECHO", sure=True)},
    "TM1637Display": {0: Spec(OUT, about="CLOCK", sure=True), 1: Spec(BOTH, about="DIO", sure=True)},
    "Stepper": {n: Spec(OUT, about="STEPPER", sure=True) for n in range(1, 6)},
    "Servo.attach": {0: Spec(OUT, about="SERVO", sure=True)}, "HX711.begin": {0: Spec(IN, about="DATA", sure=True), 1: Spec(OUT, about="CLOCK", sure=True)},
    "Bounce.attach": {0: i}, "Bounce2.attach": {0: i}, "OneButton": {0: i}, "SD.begin": {0: Spec(OUT, "CS", sure=True)},
    "SDClass.begin": {0: Spec(OUT, "CS", sure=True)},
}  # fmt: skip
OBJECTS["ESP32Servo.attach"] = OBJECTS["Servo.attach"]

_LCD = {
    6: ["RS", "E", "D4", "D5", "D6", "D7"], 7: ["RS", "RW", "E", "D4", "D5", "D6", "D7"],
    10: ["RS", "E", *(f"D{n}" for n in range(8))], 11: ["RS", "RW", "E", *(f"D{n}" for n in range(8))],
}  # fmt: skip

# Pin fields of the configuration structures.
FIELDS: dict[str, Spec] = {
    "sda_io_num": Spec(BOTH, "SDA", sure=True, gpio=True), "scl_io_num": Spec(BOTH, "SCL", sure=True, gpio=True),
    "mosi_io_num": Spec(OUT, "MOSI", sure=True, gpio=True), "miso_io_num": Spec(IN, "MISO", sure=True, gpio=True),
    "sclk_io_num": Spec(OUT, "SCK", sure=True, gpio=True), "spics_io_num": Spec(OUT, "CS", sure=True, gpio=True),
    "quadwp_io_num": Spec(BOTH, gpio=True), "quadhd_io_num": Spec(BOTH, gpio=True),
    "bck_io_num": Spec(OUT, about="BCK BCLK", gpio=True), "ws_io_num": Spec(OUT, about="WS LRCK", gpio=True),
    "data_out_num": Spec(OUT, about="DOUT", gpio=True), "data_in_num": Spec(IN, about="DIN", gpio=True),
    "gpio_num": Spec(gpio=True), "dc_gpio_num": Spec(OUT, about="DC", gpio=True), "cs_gpio_num": Spec(OUT, "CS", gpio=True),
    "reset_gpio_num": Spec(OUT, "RESET", gpio=True), "strip_gpio_num": Spec(OUT, about="LED", gpio=True),
    "tx_gpio_num": Spec(OUT, "TX", gpio=True), "rx_gpio_num": Spec(IN, "RX", gpio=True),
}  # fmt: skip

# Objects whose numbers are never pins.
HARMLESS = re.compile(
    r"^(?:String|IPAddress|LiquidCrystal_I2C|WiFi\w*|Ethernet\w*|Async\w*|DNSServer|NTPClient|HTTP\w*|Ticker|Preferences|PubSubClient|"
    r"DallasTemperature|Adafruit_BM[EP]\w*|Adafruit_MPU\w*|MPU\w*|RTC_\w+|BH1750|Kalman|PID|SimpleTimer|TaskHandle_t|std|vector|map|"
    r"Filter|Average|CircularBuffer|JsonDocument|\w*JsonDocument|Print|Stream|File|Task|Mutex|Semaphore|Queue|TwoWire|SPISettings|"
    r"SPIClass|HardwareSerial|Color|CRGB|CHSV|uint\w*|int\w*|float|double|bool|byte|char|long|short|size_t|unsigned|signed|auto|word)$"
)
# Calls that only show or store what they get.
TALK = re.compile(
    r"^(?:print\w*|[sf]n?printf|snprintf|write|log\w*|ESP_LOG\w+|LOG\w*|TRACE\w*|DEBUG\w*|delay\w*|vTaskDelay|assert|configASSERT|"
    r"sizeof|min|max|constrain|map|abs|String|F|memset|memcpy|random|bitRead|bitWrite|EEPROM\w*|setTimeout|millis|micros|"
    r"digitalPinTo\w+|analogPinTo\w+|pwm_gpio_to_\w+|gpio_num_t|HAL_\w+|_BV|BIT|BIT64|bit|bi_\w+|detachInterrupt|ledcWrite|ledcSetup|gpio_config|static_assert|"
    r"pinMode|attachInterrupt|gpio_set_\w+|if|while|for|switch|return)$"
)


def objects(kind: str, count: int) -> dict[int, Spec] | None:
    """What the constructor of a library object does with its arguments, or None if not known."""
    if kind == "LiquidCrystal":
        names = _LCD.get(count)
        return names and {n: Spec(OUT, about=f"LCD {x}", sure=True) for n, x in enumerate(names)}
    if kind == "AccelStepper" and count >= 3:
        words = ["STEP", "DIR"] if count == 3 else ["STEPPER"] * 4
        return {n + 1: Spec(OUT, about=w, sure=True) for n, w in enumerate(words)}
    if kind == "Adafruit_SSD1306" and count in {3, 4, 5}:
        return {3: Spec(OUT, "RESET", sure=True)}
    if kind in {"HardwareSerial", "TwoWire"}:
        return _bus(*(("RX", "TX") if kind == "HardwareSerial" else ("SDA", "SCL"))) if count == 2 else {}
    return OBJECTS.get(kind)


_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_NOT_PIN = {
    "COUNT", "NUM", "NUMBER", "MAX", "MIN", "DELAY", "MS", "US", "TIME", "TIMEOUT", "FREQ", "FREQUENCY", "HZ", "BAUD",
    "BAUDRATE", "SPEED", "RATE", "SIZE", "LEN", "LENGTH", "WIDTH", "HEIGHT", "CHANNEL", "CH", "ADDR", "ADDRESS", "TYPE",
    "ON", "OFF", "STATE", "LEVEL", "HOST", "BITS", "RES", "RESOLUTION", "DEBOUNCE", "INTERVAL", "THRESHOLD", "VERSION",
    "ACTIVE", "PINS", "LEDS", "COLOR", "BRIGHTNESS", "PERIOD", "DUTY", "STEPS", "PORT", "TIMER", "MODE", "INDEX", "ID", "CLKDIV", "INIT", "STRUCT", "CONF", "CONFIG",
}  # fmt: skip
_PIN = {"PIN", "GPIO", "IO"}
_SIGNAL = {
    "SDA", "SCL", "MOSI", "MISO", "SCK", "SCLK", "CS", "SS", "CSN", "CE", "DC", "RST", "TXD", "RXD", "TX", "RX", "IRQ", "DIO",
    "LED", "RELAY", "BUTTON", "BTN", "BUZZER", "SERVO", "TRIG", "ECHO", "BUSY", "DIN", "DOUT",
}  # fmt: skip


def words(name: str) -> list[str]:
    return [w.upper() for w in _WORD.findall(name)]


def pin_like(name: str) -> str:
    """"pin" if the name says that it is one, "signal" if it only sounds like one."""
    found = set(words(name))
    if found & _NOT_PIN:
        return ""
    # DHTPIN and BUTTONPIN are one word in capitals.
    if found & _PIN or any(w.endswith("PIN") and len(w) > 3 for w in found):
        return "pin"
    return "signal" if found & _SIGNAL else ""
