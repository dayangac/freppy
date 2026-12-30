#include <Wire.h>
#include <OneWire.h>
#define ONE_WIRE_BUS D2
#define PWR_EN  D10
OneWire oneWire(ONE_WIRE_BUS);
void setup() { Wire.begin(); pinMode(PWR_EN, OUTPUT); digitalWrite(PWR_EN,HIGH); analogReadResolution(12); pinMode(D3, INPUT_PULLUP); Serial1.begin(9600, SERIAL_8N1, D7, D6); }
void loop() { analogRead(A0); digitalRead(D3); delay(1000); }
