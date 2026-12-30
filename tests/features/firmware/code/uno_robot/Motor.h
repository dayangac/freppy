#pragma once
class Motor {
  uint8_t _a, _b; int _pwm;
public:
  Motor(uint8_t a, uint8_t b, int pwm) : _a(a), _b(b), _pwm(pwm) {}
  void begin();
  void run(int s);
};
