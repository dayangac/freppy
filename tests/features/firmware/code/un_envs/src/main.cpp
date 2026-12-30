#include <Arduino.h>
#if HW == 1
#define LED 2
#else
#define LED 4
#endif
#define FAN 25
void setup(){ pinMode(LED, OUTPUT); pinMode(FAN, OUTPUT); }
void loop(){ digitalWrite(LED, HIGH); digitalWrite(FAN, LOW); }
