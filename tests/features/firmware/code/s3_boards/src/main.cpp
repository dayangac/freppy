#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_NeoPixel.h>
#include "board.h"
Adafruit_NeoPixel strip(LED_COUNT, LED_DATA, NEO_GRB + NEO_KHZ800);
const struct { uint8_t pin; const char *name; } buttons[] = { { BTN_A, "A" }, { BTN_B, "B" } };
enum { SDA_PIN = 8, SCL_PIN };
void setup() {
#if BUTTONS_ACTIVE_LOW
  for (auto &b : buttons) pinMode(b.pin, INPUT_PULLUP);
#else
  for (auto &b : buttons) pinMode(b.pin, INPUT);
#endif
  pinMode(IR_TX, OUTPUT);
  Wire.begin(SDA_PIN, SCL_PIN); Wire.setClock(I2C_FREQ);
  strip.begin();
}
void loop() {
  for (int i = 0; i < 2; ++i) if (!digitalRead(buttons[i].pin)) digitalWrite(IR_TX, !digitalRead(IR_TX));
}
