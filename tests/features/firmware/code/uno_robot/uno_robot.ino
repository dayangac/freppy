#include "Motor.h"
#include <Servo.h>
#include <SoftwareSerial.h>
#define ENA 5
#define TRIG 7
#define ECHO 8
Motor left(2, 4, ENA);
Motor right = Motor(12, 13, 6);
Servo head;
SoftwareSerial bt(10, 11); // RX, TX
class Blinker { int pin; public: Blinker(int p){ pin = p; pinMode(pin, OUTPUT);} void on(){digitalWrite(pin,1);} };
long ping(){ digitalWrite(TRIG,LOW); delayMicroseconds(2); digitalWrite(TRIG,HIGH); return pulseIn(ECHO, HIGH); }
void setup(){ left.begin(); right.begin(); head.attach(9); bt.begin(9600);
 pinMode(TRIG,OUTPUT); pinMode(ECHO,INPUT); static Blinker b(A3); b.on(); }
void loop(){ if (ping()<500) left.run(-100); else left.run(200); }
