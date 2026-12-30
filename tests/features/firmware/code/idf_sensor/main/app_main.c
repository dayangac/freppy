#include <stdio.h>
#include "driver/gpio.h"
#include "driver/i2c.h"
#include "driver/uart.h"
#include "driver/spi_master.h"
#include "sdkconfig.h"
#define BLINK_GPIO      CONFIG_BLINK_GPIO
#define I2C_MASTER_SCL_IO           GPIO_NUM_22
#define I2C_MASTER_SDA_IO           GPIO_NUM_21
#define GPIO_OUTPUT_IO_0    18
#define GPIO_OUTPUT_IO_1    19
#define GPIO_OUTPUT_PIN_SEL  ((1ULL<<GPIO_OUTPUT_IO_0) | (1ULL<<GPIO_OUTPUT_IO_1))
#define GPIO_INPUT_IO_0     4
#define ECHO_TEST_TXD (GPIO_NUM_17)
#define ECHO_TEST_RXD (GPIO_NUM_16)
enum { PIN_MISO = 12, PIN_MOSI, PIN_CLK, PIN_CS };
static const char *TAG = "x";
static void IRAM_ATTR isr(void *a) { }
static esp_err_t i2c_up(void)
{
    i2c_config_t conf = {
        .mode = I2C_MODE_MASTER,
        .sda_io_num = I2C_MASTER_SDA_IO, .scl_io_num = I2C_MASTER_SCL_IO,
        .sda_pullup_en = GPIO_PULLUP_ENABLE,
        .master.clk_speed = 100000,
    };
    i2c_param_config(0, &conf);
    return i2c_driver_install(0, conf.mode, 0, 0, 0);
}
void app_main(void)
{
    gpio_reset_pin(BLINK_GPIO);
    gpio_set_direction(BLINK_GPIO, GPIO_MODE_OUTPUT);
    gpio_config_t io_conf = {};
    io_conf.intr_type = GPIO_INTR_DISABLE;
    io_conf.mode = GPIO_MODE_OUTPUT;
    io_conf.pin_bit_mask = GPIO_OUTPUT_PIN_SEL;
    gpio_config(&io_conf);
    io_conf.intr_type = GPIO_INTR_POSEDGE;
    io_conf.pin_bit_mask = 1ULL << GPIO_INPUT_IO_0;
    io_conf.mode = GPIO_MODE_INPUT;
    gpio_config(&io_conf);
    gpio_isr_handler_add(GPIO_INPUT_IO_0, isr, (void*) GPIO_INPUT_IO_0);
    ESP_ERROR_CHECK(uart_set_pin(UART_NUM_2, ECHO_TEST_TXD, ECHO_TEST_RXD, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    spi_bus_config_t buscfg = { .miso_io_num = PIN_MISO, .mosi_io_num = PIN_MOSI, .sclk_io_num = PIN_CLK, .quadwp_io_num = -1, .quadhd_io_num = -1 };
    spi_device_interface_config_t dev = { .clock_speed_hz = 1000000, .spics_io_num = PIN_CS, .queue_size = 7 };
    spi_bus_initialize(SPI2_HOST, &buscfg, SPI_DMA_CH_AUTO);
    spi_bus_add_device(SPI2_HOST, &dev, 0);
    i2c_up();
    int level = 0;
    while (1) { gpio_set_level(BLINK_GPIO, level); level = !level; vTaskDelay(100); }
}
