#include <stdio.h>
#include "pico/stdlib.h"
#include "hardware/i2c.h"
#include "hardware/spi.h"
#include "hardware/pwm.h"
#include "hardware/adc.h"
#define I2C_PORT i2c0
#define I2C_SDA 8
#define I2C_SCL 9
#define PIN_MISO 16
#define PIN_CS   17
#define PIN_SCK  18
#define PIN_MOSI 19
#define UART_TX_PIN 4
#define UART_RX_PIN 5
const uint LED_PIN = 25;
#define BTN 15u
static inline void cs_select() { asm volatile("nop"); gpio_put(PIN_CS, 0); }
static void led_init(uint pin) { gpio_init(pin); gpio_set_dir(pin, GPIO_OUT); }
int main() {
    stdio_init_all();
    led_init(LED_PIN);
    gpio_init(BTN); gpio_set_dir(BTN, GPIO_IN); gpio_pull_up(BTN);
    i2c_init(I2C_PORT, 400*1000);
    gpio_set_function(I2C_SDA, GPIO_FUNC_I2C); gpio_set_function(I2C_SCL, GPIO_FUNC_I2C);
    gpio_pull_up(I2C_SDA); gpio_pull_up(I2C_SCL);
    spi_init(spi0, 1000*1000);
    gpio_set_function(PIN_MISO, GPIO_FUNC_SPI);
    gpio_set_function(PIN_CS,   GPIO_FUNC_SIO);
    gpio_set_function(PIN_SCK,  GPIO_FUNC_SPI);
    gpio_set_function(PIN_MOSI, GPIO_FUNC_SPI);
    gpio_set_dir(PIN_CS, GPIO_OUT); gpio_put(PIN_CS, 1);
    uart_init(uart1, 115200);
    gpio_set_function(UART_TX_PIN, GPIO_FUNC_UART);
    gpio_set_function(UART_RX_PIN, GPIO_FUNC_UART);
    adc_init(); adc_gpio_init(26); adc_select_input(0);
    while (true) { gpio_put(LED_PIN, !gpio_get(BTN)); cs_select(); sleep_ms(10); }
}
