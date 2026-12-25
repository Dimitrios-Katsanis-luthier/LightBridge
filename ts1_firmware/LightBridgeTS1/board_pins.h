#pragma once

#include <Arduino.h>
#include <Preferences.h>

// ============================================================================
// Sculpfun TS1 ("Sculpfun Screen V1.1") Verified Hardware Pinout
// ============================================================================

// Display: ST7796 3.5" 320x480 SPI TFT (Landscape rotation 3 = 480x320)
//   TFT_SCLK = 18, TFT_MISO = 19, TFT_MOSI = 23 (VSPI @ 40 MHz)
//   TFT_CS   = 25, TFT_DC   = 33, TFT_RST  = 27
static constexpr int PIN_TFT_BL     = 5;   // Backlight via C04F (SN74LVC1G04 inverter) + EH NPN -> LOW = ON!
static constexpr int PIN_STATUS_LED = 2;   // On-board ESP Status LED (active-LOW)
static constexpr int PIN_BUZZER     = 22;  // Active HIGH buzzer

// Capacitive Touch: FT6336U / FT6236 over I2C (address 0x38)
static constexpr int PIN_TOUCH_SDA  = 0;
static constexpr int PIN_TOUCH_SCL  = 4;
static constexpr uint8_t FT6336_ADDR = 0x38;

// MicroSD Card (HSPI @ 16 MHz / 4 MHz fallback)
static constexpr int PIN_SD_SCLK    = 14;
static constexpr int PIN_SD_MISO    = 12;
static constexpr int PIN_SD_MOSI    = 13;
static constexpr int PIN_SD_CS      = 15;

// STM32F402RCT6 USB-A Host Laser Bridge (verified from stock app0.bin @ 0x400e90b8 / 0x400e927a / 0x400eafaa!)
// BOTH GPIO 21 and GPIO 26 MUST be OUTPUT_OPEN_DRAIN = HIGH (Hi-Z) for normal STM32 run mode!
// Stock Connect button pulses GPIO 26 (NRST) LOW 100ms -> HIGH to reset STM32 & re-enumerate USB-A device.
static constexpr int PIN_LASER_RX   = 16;  // ESP32 UART2 RX <- STM32 TX
static constexpr int PIN_LASER_TX   = 17;  // ESP32 UART2 TX -> STM32 RX
static constexpr int PIN_STM_BOOT0  = 21;  // Open-drain HIGH = normal run (LOW = STM32 ROM bootloader!)
static constexpr int PIN_STM_NRST   = 26;  // Open-drain HIGH = run, LOW 100ms -> HIGH = STM32 USB-Host reset!
static constexpr int PIN_ESP_BTN    = 35;  // On-board input / button (INPUT_PULLUP)

static constexpr uint32_t LASER_BAUD      = 115200;
static constexpr uint16_t DIRECT_TCP_PORT = 23;    // Native GRBL Ethernet/TCP direct streaming (zero VCP!)
static constexpr uint16_t BRIDGE_PORT     = 8080;  // Standard TCP GRBL port for LightBridge
static constexpr uint16_t WS_PORT         = 81;    // WebSocket live GRBL console port
static constexpr const char* FW_VERSION        = "2.5.2";
static constexpr const char* STOCK_REF_VERSION = "1.1.32";
static constexpr const char* DEFAULT_AP   = "Sculpfun-TS1";
static constexpr const char* DEFAULT_PASS = "12345678";

static constexpr int SCR_W = 480;
static constexpr int SCR_H = 320;

struct TS1Config {
  String  wifi_ssid        = "";
  String  wifi_pass        = "";
  bool    ap_enabled       = false;
  String  ap_name          = DEFAULT_AP;
  String  ap_pass          = DEFAULT_PASS;
  float   frame_power_pct  = 0.5f;   // Safe adjustable default: 0.5% (range 0.0%..5.0%)
  int     s_max            = 1000;   // GRBL $30 S-Value Max (1000 or 255)
  int     frame_speed      = 3000;   // mm/min
  int     jog_speed        = 3000;   // mm/min
  bool    continuous_frame = false;  // Checkbox option under Frame
  bool    frame_laser_on   = false;  // Controlled by Control -> Laser button (default OFF for safety!)
  bool    beep_enabled     = true;
  bool    dark_mode        = true;   // Slate-Grey Dark UI (toggleable live in Set Up)
  uint8_t brightness_pct   = 100;    // 15..100%
  String  lang             = "en";   // en, zh, fr, de, es, it, pl

  void load() {
    Preferences prefs;
    if (!prefs.begin("lbts1", true)) return;
    wifi_ssid        = prefs.getString("ssid", "");
    wifi_pass        = prefs.getString("pass", "");
    ap_enabled       = prefs.getBool("ap", false);
    ap_name          = prefs.getString("apname", DEFAULT_AP);
    ap_pass          = prefs.getString("appass", DEFAULT_PASS);
    frame_power_pct  = prefs.getFloat("fpwr", 0.5f);
    s_max            = prefs.getInt("smax", 1000);
    frame_speed      = prefs.getInt("fspd", 3000);
    jog_speed        = prefs.getInt("jspd", 3000);
    continuous_frame = prefs.getBool("cframe", false);
    frame_laser_on   = prefs.getBool("flaser", false);
    beep_enabled     = prefs.getBool("beep", true);
    dark_mode        = prefs.getBool("dark", true);
    brightness_pct   = prefs.getUChar("bl", 100);
    lang             = prefs.getString("lang", "en");
    prefs.end();

    ap_name.trim();
    if (ap_name.length() == 0) ap_name = DEFAULT_AP;
    if (ap_name.length() > 31) ap_name = ap_name.substring(0, 31);
    frame_power_pct = constrain(frame_power_pct, 0.0f, 5.0f);
    if (s_max != 255 && s_max != 1000) s_max = 1000;
    frame_speed     = constrain(frame_speed, 300, 10000);
    jog_speed       = constrain(jog_speed, 300, 10000);
    brightness_pct  = constrain(brightness_pct, (uint8_t)15, (uint8_t)100);
  }

  void save() const {
    Preferences prefs;
    if (!prefs.begin("lbts1", false)) return;
    prefs.putString("ssid", wifi_ssid);
    prefs.putString("pass", wifi_pass);
    prefs.putBool("ap", ap_enabled);
    prefs.putString("apname", ap_name);
    prefs.putString("appass", ap_pass);
    prefs.putFloat("fpwr", frame_power_pct);
    prefs.putInt("smax", s_max);
    prefs.putInt("fspd", frame_speed);
    prefs.putInt("jspd", jog_speed);
    prefs.putBool("cframe", continuous_frame);
    prefs.putBool("flaser", frame_laser_on);
    prefs.putBool("beep", beep_enabled);
    prefs.putBool("dark", dark_mode);
    prefs.putUChar("bl", brightness_pct);
    prefs.putString("lang", lang);
    prefs.end();
  }

  int frameSValue() const {
    if (frame_power_pct <= 0.01f) return 0;
    int s = (int)lroundf((frame_power_pct / 100.0f) * (float)s_max);
    return max(1, min(s, s_max));
  }
};

// Active-LOW backlight helper (GPIO 5 -> C04F inverter -> EH NPN)
inline void ts1SetBrightness(uint8_t pct) {
  pct = constrain(pct, (uint8_t)0, (uint8_t)100);
  uint32_t duty = (uint32_t)lroundf((100.0f - (float)pct) * 10.23f);
  ledcWrite(0, constrain(duty, (uint32_t)0, (uint32_t)1023));
}
