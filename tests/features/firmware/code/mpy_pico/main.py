from machine import Pin, I2C, PWM, ADC
import time, config
from config import *
i2c = I2C(0, scl=Pin(config.SCL_PIN), sda=Pin(SDA_PIN), freq=400_000)
btns = [Pin(p, Pin.IN, Pin.PULL_UP) for p in BUTTONS]
relay = Pin(RELAY, Pin.OUT, value=0)
servo = PWM(Pin(15)); servo.freq(50)
pot = ADC(26)
"""
old = Pin(7, Pin.OUT)
"""
def beep(n, ms=50):
    b = Pin(n, Pin.OUT)
    b.on(); time.sleep_ms(ms); b.off()
beep(14)
while True:
    relay.value(not btns[0].value())
    time.sleep_ms(config.DEBOUNCE_MS)
    break
