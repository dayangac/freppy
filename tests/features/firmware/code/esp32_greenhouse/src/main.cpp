#include <Arduino.h>
#include <Wire.h>
#include "pins.h"
volatile int pulses;
void IRAM_ATTR onFlow() { pulses++; }
static void sendFrame(const uint8_t *b, size_t n)
{
    digitalWrite(DE_RE, HIGH);
    Serial2.write(b, n);
    digitalWrite(DE_RE, LOW);
}
void setup()
{
    Serial.begin(115200);
    Wire.begin(PIN_SDA, PIN_SCL, 400000);
    Serial2.begin(9600, SERIAL_8N1, RXD2, TXD2);
    pinMode(DE_RE, OUTPUT);
    for (int i = 0; i < NUM_RELAYS; i++) {
        pinMode(RELAYS[i], OUTPUT);
        digitalWrite(RELAYS[i], LOW);
    }
    ledcAttach(FAN_PWM, 25000, 8);
    pinMode(FLOW_PIN, INPUT);
    attachInterrupt(digitalPinToInterrupt(FLOW_PIN), onFlow, RISING);
}
void loop() { uint8_t x[2] = {1, 2}; sendFrame(x, 2); ledcWrite(FAN_PWM, 128); delay(1000); }
