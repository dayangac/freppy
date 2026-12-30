"""Writes tables.json from the board packages that the Arduino IDE installed on this computer."""

import json
import re
from pathlib import Path

HOME = Path.home() / "Library/Arduino15/packages"
AVR = HOME / "arduino/hardware/avr"
ESP = HOME / "esp32/hardware/esp32"
LIBS = HOME / "esp32/tools"
PICO = HOME / "rp2040/hardware/rp2040"
OUT = Path(__file__).parents[3] / "src/freppy/features/firmware/tables.json"
KEEP = re.compile(r"(?:A|D)\d+|(?:SDA|SCL|MOSI|MISO|SCK|SS|TX|RX)\d?|LED_BUILTIN|DAC\d")
# Table, chip, names of the board for PlatformIO and for the Arduino IDE.
ESP_BOARDS = {
    "esp32": ("ESP32", ["esp32dev", "esp32", "esp32doit-devkit-v1", "node32s", "nodemcu-32s"]),
    "esp32s2": ("ESP32-S2", ["esp32-s2-saola-1", "esp32s2", "esp32-s2-devkitm-1"]),
    "esp32s3": ("ESP32-S3", ["esp32-s3-devkitc-1", "esp32s3", "esp32-s3-devkitm-1"]),
    "esp32c3": ("ESP32-C3", ["esp32-c3-devkitm-1", "esp32-c3-devkitc-02", "esp32c3"]),
    "esp32c6": ("ESP32-C6", ["esp32-c6-devkitc-1", "esp32c6", "esp32-c6-devkitm-1"]),
    "XIAO_ESP32C3": ("ESP32-C3", ["seeed_xiao_esp32c3", "xiao_esp32c3"]),
    "XIAO_ESP32S3": ("ESP32-S3", ["seeed_xiao_esp32s3", "xiao_esp32s3"]),
    "XIAO_ESP32C6": ("ESP32-C6", ["seeed_xiao_esp32c6", "xiao_esp32c6"]),
    "arduino_nano_nora": ("ESP32-S3", ["arduino_nano_esp32", "nano_nora"]),
    "feather_esp32": ("ESP32", ["featheresp32"]),
}
AVR_BOARDS = {
    "standard": ("ATMEGA328", ["uno", "nanoatmega328", "nanoatmega328new", "nano", "pro16mhzatmega328", "pro8mhzatmega328", "miniatmega328", "pro"]),
    "mega": ("ATMEGA2560", ["megaatmega2560", "mega"]),
    "leonardo": ("ATMEGA32U4", ["leonardo", "micro"]),
}


def newest(folder: Path) -> Path:
    return max(p for p in folder.iterdir() if p.is_dir())


def names(text: str) -> dict[str, int]:
    """Plain numbers and names of other entries, as the header states them."""
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.DOTALL)
    raw = dict(re.findall(r"(?:const|constexpr)\s+uint8_t\s+(\w+)\s*=\s*\(?(\w+)\)?\s*;", text))
    raw |= {k: v for k, v in re.findall(r"#define\s+(\w+)\s+\(?(\w+)\)?[ \t]*(?:\n|$)", text) if k not in raw}
    out = {}
    for key in raw:
        value, seen = raw[key], 0
        while value in raw and seen < 9:
            value, seen = raw[value], seen + 1
        if m := re.fullmatch(r"(\d+)u?", value):
            out[key] = int(m[1])
    return out


def avr(variant: str) -> tuple[dict, str]:
    top = newest(AVR)
    text = (top / "variants" / variant / "pins_arduino.h").read_text()
    ports = re.findall(r"P([A-L])\b", re.sub(r"//[^\n]*", "", re.search(r"digital_pin_to_port_PGM\[\] = \{(.*?)\};", text, re.DOTALL)[1]))
    bits = re.findall(r"_BV\(\s*(\d)\s*\)", re.sub(r"//[^\n]*", "", re.search(r"digital_pin_to_bit_mask_PGM\[\] = \{(.*?)\};", text, re.DOTALL)[1]))
    assert len(ports) == len(bits), (variant, len(ports), len(bits))
    codes = [f"P{p}{b}" for p, b in zip(ports, bits, strict=True)]
    found = {str(n): c for n, c in enumerate(codes)}
    if variant == "standard":
        found |= {"20": "ADC6", "21": "ADC7"}
    for name, n in names(text).items():
        name = name.removeprefix("PIN_")
        if KEEP.fullmatch(name) and str(n) in found:
            found[name] = found[str(n)]
    # Serial is on these two pins in every core of the family.
    if variant != "leonardo":
        found |= {"RX": found["0"], "TX": found["1"]}
    return found, f"variants/{variant}/pins_arduino.h of the Arduino AVR core {top.name}"


def esp(variant: str) -> tuple[dict, str]:
    top = newest(ESP)
    text = (top / "variants" / variant / "pins_arduino.h").read_text()
    if "#else" in text and "PIN_REMAP" in text:
        text = text.split("#else")[1]
    found = {k: f"GPIO{v}" for k, v in names(text).items() if KEEP.fullmatch(k) and v < 64}
    return found, f"variants/{variant}/pins_arduino.h of the ESP32 core {top.name}"


def pico(variant: str) -> tuple[dict, str]:
    top = newest(PICO)
    said = names((top / "variants" / variant / "pins_arduino.h").read_text())
    turn = {"PIN_WIRE0_SDA": "SDA", "PIN_WIRE0_SCL": "SCL", "PIN_WIRE1_SDA": "SDA1", "PIN_WIRE1_SCL": "SCL1", "PIN_SPI0_MISO": "MISO",
            "PIN_SPI0_MOSI": "MOSI", "PIN_SPI0_SCK": "SCK", "PIN_SPI0_SS": "SS", "PIN_LED": "LED_BUILTIN", "PIN_SERIAL1_TX": "TX1",
            "PIN_SERIAL1_RX": "RX1", "PIN_SERIAL2_TX": "TX2", "PIN_SERIAL2_RX": "RX2"}  # fmt: skip
    found = {turn.get(k, k): f"GPIO{v}" for k, v in said.items() if (k in turn or KEEP.fullmatch(k)) and v < 30}
    return found, f"variants/{variant}/pins_arduino.h of the RP2040 core {top.name}"


def alias() -> dict[str, dict[str, int]]:
    """What the pins of an ESP32 are called besides their number, from the headers of ESP-IDF."""
    out = {}
    for chip in ("esp32", "esp32s2", "esp32s3", "esp32c3", "esp32c6"):
        files = sorted((newest(LIBS / f"{chip}-libs")).rglob("io_mux_reg.h"))
        text = files[0].read_text()
        found = {m[2]: int(m[1]) for m in re.finditer(r"#define\s+IO_MUX_GPIO(\d+)_REG\s+PERIPHS_IO_MUX_(\w+?)_U\b", text)}
        uart = next(iter(files[0].parents[3].rglob("uart_pins.h")), None) or next(iter(newest(LIBS / f"{chip}-libs").rglob("uart_pins.h")))
        found |= {m[1]: int(m[2]) for m in re.finditer(r"#define\s+(U0[TR]XD)_GPIO_NUM\s+\(?(\d+)", uart.read_text())}
        out[chip] = {k: v for k, v in sorted(found.items()) if not re.fullmatch(r"GPIO\d+", k)}
    text = "".join(p.read_text() for p in sorted((newest(ESP) / "variants").glob("*/pins_arduino.h")))
    for name in ("VP", "VN"):
        said = set(re.findall(rf"uint8_t {name}\s*=\s*(\d+)", text))
        if len(said) == 1:
            out["esp32"][f"SENSOR_{name}"] = int(said.pop())
    return out


def main() -> dict:
    tables = {}
    for variant, (chip, ids) in AVR_BOARDS.items():
        found, source = avr(variant)
        tables[variant] = {"chip": chip, "boards": ids, "source": source, "names": found}
    for variant, (chip, ids) in ESP_BOARDS.items():
        found, source = esp(variant)
        tables[variant] = {"chip": chip, "boards": ids, "source": source, "names": found}
    for variant, ids in {"rpipico": ["pico", "rpipico"], "rpipicow": ["rpipicow", "pico_w"], "seeed_xiao_rp2040": ["seeed_xiao_rp2040"]}.items():
        found, source = pico(variant)
        tables[variant] = {"chip": "RP2040", "boards": ids, "source": source, "names": found}
    return {"tables": tables, "esp": alias()}


if __name__ == "__main__":
    OUT.write_text(json.dumps(main(), indent=1) + "\n")
