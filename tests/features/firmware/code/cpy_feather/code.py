import time
import board, busio, digitalio
import analogio
import neopixel
from digitalio import DigitalInOut, Direction, Pull
led = digitalio.DigitalInOut(board.D13)
led.direction = digitalio.Direction.OUTPUT
sw = DigitalInOut(board.D5); sw.direction = Direction.INPUT; sw.pull = Pull.UP
cs = DigitalInOut(board.D10); cs.switch_to_output(value=True)
i2c = busio.I2C(board.SCL, board.SDA)
spi = busio.SPI(board.SCK, MOSI=board.MOSI, MISO=board.MISO)
uart = busio.UART(board.TX, board.RX, baudrate=9600)
vbat = analogio.AnalogIn(board.A6)
pixels = neopixel.NeoPixel(board.D6, 10, brightness=0.2)
for _ in range(2):
    led.value = not sw.value
