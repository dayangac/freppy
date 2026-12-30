#include <Arduino.h>
#include "Motor.h"
void Motor::begin() { pinMode(_a, OUTPUT); pinMode(_b, OUTPUT); pinMode(_pwm, OUTPUT); }
void Motor::run(int s) { digitalWrite(_a, s>0); digitalWrite(_b, s<0); analogWrite(_pwm, abs(s)); }
