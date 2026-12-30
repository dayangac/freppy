/*  Wetterstation v3 - NICHT ANFASSEN!!!
    old pins:  pinMode(5, OUTPUT); #define BUZZER 5
*/
#include <LiquidCrystal.h>
#include "DHT.h"
#define DHTPIN 2     // was 4
#define DHTTYPE DHT22
//#define LED 12
#define   LED	13
#define VERSION 7
const int soilPin = A0;   int  light=A1 ;
const byte BUZZER=9, BTN_MODE = 8; // piezo, taster
int threshold = 400;
DHT dht(DHTPIN, DHTTYPE);
LiquidCrystal lcd(12, 11, 5, 4, 3, 7);
char url[] = "http://foo//bar"; 
unsigned long last=0;
void setup(){
  Serial.begin(9600); Serial.println("pinMode(6, OUTPUT); // no");
  pinMode(LED,OUTPUT); pinMode( BUZZER , OUTPUT );
	pinMode(BTN_MODE, INPUT_PULLUP);
  //pinMode(10, OUTPUT);
  dht.begin();  lcd.begin(16,2);
}
void loop() {
  int v = analogRead(soilPin);
  if (analogRead(light) < threshold) { digitalWrite(LED, HIGH); tone(BUZZER, 440, 100);}
  else digitalWrite(LED,LOW);
  if(!digitalRead(BTN_MODE)) lcd.print(v);
  #if 0
  digitalWrite(6, HIGH);
  #endif
  delay(20);
}
