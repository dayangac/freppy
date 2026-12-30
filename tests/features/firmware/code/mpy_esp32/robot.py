import machine
from machine import Pin, SoftI2C, SPI, UART, PWM
class Motor:
    def __init__(self, in1, in2, en=None):
        self.a = Pin(in1, Pin.OUT); self.b = Pin(in2, Pin.OUT)
        self.en = PWM(Pin(en)) if en is not None else None
    def fwd(self): self.a.on(); self.b.off()
class Sonar(object):
    TRIG = 5
    def __init__(self):
        self.trig = machine.Pin(self.TRIG, machine.Pin.OUT)
        self.echo = machine.Pin(18, mode=machine.Pin.IN)
left = Motor(25, 26, 33)
right = Motor(in1=27, in2=14)
s = Sonar()
gps = UART(2, baudrate=9600, tx=17, rx=16)
bus = SoftI2C(Pin(22), Pin(21))
spi = SPI(1, 10000000, sck=Pin(13), mosi=Pin(12), miso=Pin(19))
cs = Pin(15, Pin.OUT)
left.fwd()
