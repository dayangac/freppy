import asyncio
import json

import httpx
import pytest
from typer.testing import CliRunner

from freppy.author.symbols import symbol_dirs
from freppy.chat.actions import ActionError
from freppy.cli import app
from freppy.engine import Engine
from freppy.export import write_kicad_pcb
from freppy.features.firmware.actions import CheckFirmware, actions, check_firmware
from freppy.features.firmware.read import read
from freppy.features.firmware.service import find
from freppy.features.firmware.text import MOST_TEXT, requirement
from freppy.server.app import create_app
from tests.features.firmware.firmware_board import symbol
from tests.features.firmware.firmware_code import write
from tests.features.swap.boards import design, part

pytestmark = pytest.mark.skipif(not symbol_dirs(), reason="KiCad libraries are not installed")

WROOM = "RF_Module:ESP32-WROOM-32E"
GOOD = {
    "fw/platformio.ini": "[env:a]\nplatform = espressif32\nboard = esp32dev\nframework = arduino\n",
    "fw/src/main.cpp": "#include <Arduino.h>\n#define LED_PIN 4\nconst int button = 18;\nvoid setup() { pinMode(LED_PIN, OUTPUT); pinMode(button, INPUT_PULLUP); }\n"
    "void loop() { digitalWrite(LED_PIN, digitalRead(button)); }\n",
}


def demo():
    wired = {"26": "LED", "30": "BTN", "2": "+3V3", "1": "GND", "15": "GND", "38": "GND", "39": "GND", "37": "SPARE"}
    numbers = sorted((n for n, _, _ in symbol(WROOM)), key=lambda n: (len(n), n))
    return design(
        part("U1", "ESP32-WROOM-32E", WROOM, "RF_Module:ESP32-WROOM-32E", [wired.get(n) for n in numbers], (25, 22)),
        part("R1", "1k", "Device:R", "Resistor_SMD:R_0805_2012Metric", ["LED", "LAMP"], (52, 10)),
        part("D1", "Red", "Device:LED", "LED_SMD:LED_0805_2012Metric", ["GND", "LAMP"], (52, 16)),
        part("J1", "Button", "Connector_Generic:Conn_01x02", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", ["BTN", "GND"], (52, 24)),
        part("J2", "Spare", "Connector_Generic:Conn_01x02", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", ["SPARE", "GND"], (52, 34)),
        size=(60, 50),
    )  # fmt: skip


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv("FREPPY_CACHE", str(tmp_path / "shared"))
    root = tmp_path / "work"
    root.mkdir()
    write_kicad_pcb(demo(), root / "demo.kicad_pcb")
    write(root, GOOD)
    write(root, {k.replace("fw", "bad", 1): v.replace("LED_PIN 4", "LED_PIN 26") for k, v in GOOD.items()})
    return Engine(root)


def ask(engine, *calls):
    async def go():
        transport = httpx.ASGITransport(app=create_app(engine))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return [await client.request(m, f"/api/x/firmware{u}", json=b) if b else await client.request(m, f"/api/x/firmware{u}") for m, u, b in calls]

    return asyncio.run(go())


def body(path, **more):
    return {"source": {"design_path": "demo.kicad_pcb"}, "ask": {"path": path, **more}}


def test_api(engine):
    found, seen, good, wrong, out, odd = ask(
        engine, ("GET", "/found", None), ("GET", "/read?path=fw", None), ("POST", "/compare", body("fw")), ("POST", "/compare", body("bad")),
        ("POST", "/compare", body("../../etc")), ("POST", "/compare", body("fw", board="nobody")),
    )  # fmt: skip
    assert found.json()["found"] == [{"path": "bad", "kind": "PlatformIO"}, {"path": "fw", "kind": "PlatformIO"}]
    assert "esp32dev" in found.json()["boards"]
    assert "GPIO4: LED_PIN" in seen.json()["text"]
    assert good.json()["state"] == "yes", good.text
    assert any("SPARE" in x for x in good.json()["unused"])
    assert wrong.json()["state"] == "no"
    assert "pin 11 of U1 is not connected" in wrong.json()["headline"]
    assert (out.status_code, odd.status_code) == (400, 400)


def test_command(engine, monkeypatch):
    monkeypatch.setattr("freppy.cli.make_engine", lambda *a, **k: engine)

    def run(*a):
        return CliRunner().invoke(app, ["firmware", *a])

    assert "fw  PlatformIO" in run().output
    assert "LED_PIN" in run("fw").output
    good = run("fw", "demo.kicad_pcb")
    assert good.exit_code == 0
    assert "No fault found" in good.output and "Not compared" in good.output
    assert run("bad", "demo.kicad_pcb").exit_code == 1
    assert run("none", "demo.kicad_pcb").exit_code == 2
    assert json.loads(run("fw", "demo.kicad_pcb", "--json").output)["state"] == "yes"
    assert "GPIO4: LED_PIN, output" in run("fw", "--text").output


class Agent:
    def __init__(self, engine):
        self.engine = engine

    def focus(self):
        return "check"

    def active_design(self):
        return "demo.kicad_pcb"


async def test_chat(engine):
    agent = Agent(engine)
    assert len((await check_firmware(agent, CheckFirmware())).data) == 2
    good = await check_firmware(agent, CheckFirmware(path="fw"))
    assert good.summary.startswith("No fault found") and "Not compared" in good.summary
    assert good.targets[0].tab == "x-firmware"
    wrong = await check_firmware(agent, CheckFirmware(path="bad"))
    assert wrong.data["answer"] == "Does not match"
    assert wrong.data["reasons"][0]["at"] == "src/main.cpp:2"
    only = await check_firmware(agent, CheckFirmware(path="fw", source="none"))
    assert "Keep them as they are" in only.data["description"]
    with pytest.raises(ActionError, match="not found"):
        await check_firmware(agent, CheckFirmware(path="nothing"))
    assert all(a.free for a in actions().values())


def test_text_for_a_build(tmp_path):
    write(tmp_path, GOOD)
    text = requirement(read(tmp_path, "fw"))
    assert "esp32dev" in text
    assert "- GPIO18: button, input" in text
    assert "Controller: ESP32." in text
    write(tmp_path, {"uno/a.ino": "#define LED 13\nvoid setup() { pinMode(LED, OUTPUT); }\nvoid loop() {}\n"})
    # Without a board a bare number has no meaning of its own.
    assert "- Arduino pin 13: LED" in requirement(read(tmp_path, "uno"))
    many = "".join(f"#define THING_NUMBER_{i} {i}\n" for i in range(60)) + "void setup() {" + "".join(f"pinMode(THING_NUMBER_{i}, OUTPUT);" for i in range(60)) + "}\nvoid loop() {}\n"
    write(tmp_path, {"many/a.ino": many})
    assert len(requirement(read(tmp_path, "many"))) <= MOST_TEXT


def test_finds_projects_without_following_links(tmp_path):
    write(tmp_path, {"a/a.ino": "", "b/main.py": "from machine import Pin\n", "c/main.py": "print(1)\n", "d/e/x.ioc": "", ".freppy/f/f.ino": ""})
    (tmp_path / "link").symlink_to(tmp_path / "a")
    assert [(x.path, x.kind) for x in find(tmp_path)] == [("a", "Arduino"), ("b", "MicroPython"), ("d/e", "STM32CubeMX")]
