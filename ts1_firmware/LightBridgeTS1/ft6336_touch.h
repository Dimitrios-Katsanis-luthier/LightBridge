#pragma once

#include <Arduino.h>
#include <Wire.h>
#include "board_pins.h"

class FT6336Touch {
public:
  bool begin() {
    Wire.begin(PIN_TOUCH_SDA, PIN_TOUCH_SCL);
    Wire.setClock(100000);   // Match stock TS1 100 kHz I2C -> immune to USB/laser EMI on GPIO 0!
    Wire.setTimeOut(20);     // Never allow I2C transaction to hang UI loop!
    Wire.beginTransmission(FT6336_ADDR);
    present_ = (Wire.endTransmission(true) == 0);
    errStreak_ = 0;
    return present_;
  }

  bool isPresent() const { return present_; }
  uint32_t totalErrors() const { return totalErrors_; }

  void recoverBus() {
    Wire.end();
    // Clock 9 SCL pulses to release any slave holding SDA (GPIO 0) low
    pinMode(PIN_TOUCH_SDA, INPUT_PULLUP);
    pinMode(PIN_TOUCH_SCL, OUTPUT);
    for (int i = 0; i < 9; ++i) {
      digitalWrite(PIN_TOUCH_SCL, LOW);
      delayMicroseconds(10);
      digitalWrite(PIN_TOUCH_SCL, HIGH);
      delayMicroseconds(10);
    }
    Wire.begin(PIN_TOUCH_SDA, PIN_TOUCH_SCL);
    Wire.setClock(100000);
    Wire.setTimeOut(20);
    errStreak_ = 0;
  }

  bool readPoint(int& x, int& y) {
    if (!present_) return false;
    Wire.beginTransmission(FT6336_ADDR);
    Wire.write(0x02);
    // Use standard STOP+START (endTransmission(true)) instead of repeated-start (false)
    // to prevent ESP32 Arduino Wire lockups under USB/stepper EMI!
    if (Wire.endTransmission(true) != 0) {
      totalErrors_++;
      if (++errStreak_ >= 10) recoverBus();
      return false;
    }
    if (Wire.requestFrom((int)FT6336_ADDR, 5) != 5) {
      totalErrors_++;
      if (++errStreak_ >= 10) recoverBus();
      return false;
    }
    errStreak_ = 0;

    uint8_t touches = Wire.read() & 0x0F;
    uint8_t xh = Wire.read();
    uint8_t xl = Wire.read();
    uint8_t yh = Wire.read();
    uint8_t yl = Wire.read();

    if (touches == 0 || touches > 2) return false;

    int rx = ((xh & 0x0F) << 8) | xl; // 0..319 native portrait
    int ry = ((yh & 0x0F) << 8) | yl; // 0..479 native portrait

    // Verified Sculpfun TS1 rotation 3 mapping: x = 479 - ry, y = rx
    x = constrain(479 - ry, 0, SCR_W - 1);
    y = constrain(rx, 0, SCR_H - 1);
    return true;
  }

private:
  bool present_ = false;
  uint8_t errStreak_ = 0;
  uint32_t totalErrors_ = 0;
};

// Non-blocking buzzer -> zero UI tap lag!
static uint32_t g_ts1BeepOffMs = 0;

inline void ts1Beep(const TS1Config& cfg, uint16_t ms = 14) {
  if (!cfg.beep_enabled) return;
  digitalWrite(PIN_BUZZER, HIGH);
  g_ts1BeepOffMs = millis() + ms;
}

inline void ts1BeepTick() {
  if (g_ts1BeepOffMs != 0 && (int32_t)(millis() - g_ts1BeepOffMs) >= 0) {
    digitalWrite(PIN_BUZZER, LOW);
    g_ts1BeepOffMs = 0;
  }
}
