#include <avr/io.h>
#define LED PB5
#define KEY PD2
void setup() {
  DDRB |= (1 << LED);
  DDRB |= _BV(PB0) | _BV(1);
  DDRD &= ~(1 << KEY);
  PORTD |= (1 << KEY);
}
void loop() { if (!(PIND & (1 << KEY))) PORTB ^= (1 << LED); }
