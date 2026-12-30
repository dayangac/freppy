#ifndef PINS_H
#define PINS_H
// ---- I2C ----
#define PIN_SDA 21
#define PIN_SCL	22
/* rs485 */
#define RXD2 16
#define TXD2 17
#define DE_RE   (4)
static const uint8_t RELAYS[] = { 25, 26,
   27,   // pump
   14 };
#define NUM_RELAYS (sizeof(RELAYS)/sizeof(RELAYS[0]))
constexpr gpio_num_t FAN_PWM = GPIO_NUM_32;
#define FLOW_PIN 34 /* input only */
#endif
