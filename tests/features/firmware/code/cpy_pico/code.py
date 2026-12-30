import board
import digitalio as dio, pwmio
from busio import I2C, UART
PINS = {"red": board.GP13, "green": board.GP14, "blue": board.GP15}
leds = {}
for name, pin in PINS.items():
    leds[name] = pwmio.PWMOut(pin, frequency=1000)
bus = I2C(scl=board.GP5, sda=board.GP4)
u = UART(tx=board.GP0, rx=board.GP1)
key = dio.DigitalInOut(board.GP22)
key.switch_to_input(pull=dio.Pull.UP)
