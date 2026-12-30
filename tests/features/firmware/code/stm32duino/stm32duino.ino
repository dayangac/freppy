#include <Wire.h>
#include <SPI.h>
#define LED_PIN PC13
#define  FLASH_CS PA4
HardwareSerial Serial3(PB11, PB10);
uint32_t encA = PB4, encB = PB5;
const uint32_t adcPins[3] = {PA0,PA1, PA2};
void setup() {
  Wire.setSDA(PB7); Wire.setSCL(PB6); Wire.begin();
  SPI.setMISO(PA6); SPI.setMOSI(PA7); SPI.setSCLK(PA5);
  SPI.begin();
  pinMode(LED_PIN, OUTPUT); pinMode(FLASH_CS, OUTPUT); digitalWrite(FLASH_CS, HIGH);
  pinMode(encA, INPUT_PULLUP); pinMode(encB, INPUT_PULLUP);
  Serial3.begin(9600);
}
void loop() {
  int sum=0; for (uint8_t i=0;i<3;i++) sum+=analogRead(adcPins[i]);
  digitalWrite(LED_PIN, digitalRead(encA) ^ digitalRead(encB));
}
