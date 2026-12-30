#pragma once
#if defined(BOARD_V1)
  #define LED_DATA 48
  #define BTN_A 0
  #define BTN_B 14
#elif defined(BOARD_V2)
  #define LED_DATA 38
  #define BTN_A 1
  #define BTN_B 2
#else
  #error no board
#endif
#define BUTTONS_ACTIVE_LOW 1
#ifndef IR_TX
#define IR_TX 7
#endif
#define I2C_FREQ 100000
#define MAX_PINS 48
