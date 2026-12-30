#include "secrets_and_pins.h"
#define BASE 4
int led = 12;
void setup(){ pinMode(RELAY_PIN, OUTPUT); for(int i=0;i<4;i++) pinMode(BASE+i, OUTPUT); led = readConfig(); pinMode(led, OUTPUT); pinMode(LED_BUILTIN, OUTPUT); pinMode(3, INPUT); }
void loop(){ digitalRead(3); digitalWrite(led, HIGH); }
