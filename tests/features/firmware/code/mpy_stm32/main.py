import pyb
from machine import Pin, I2C, UART
led = Pin('PA5', Pin.OUT_PP) if 0 else Pin('PA5', Pin.OUT)
btn = Pin("C13", Pin.IN)
i2c = I2C(sda=Pin('PB9'), scl=Pin('PB8'))
drdy = Pin('PA10', Pin.IN, Pin.PULL_UP)
led.on()
