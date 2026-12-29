/*
 * LightBridge TS1 v2.1 — Enhanced LVGL Firmware for Sculpfun TS1 (Screen V1.1)
 *
 * - Zero boot screen noise + exact factory 480x320 SCULPFUN startup logo
 * - Clean Stock-Inspired Light UI + Slate-Grey Dark UI live toggle (4x hi-res icons)
 * - Working "Go To X, Y" (empty inputs + unclipped 0-9 keypad) & live TS1 Console
 * - Adjustable Focus & Framing Laser Power (0.0% - 5.0%, default 0.5%)
 * - Fast 6-file grid + vertical arrows-only nav bar + stock translucent File popup
 * - Continuous Frame checkbox under Frame + instant stop (zero extra buffered laps)
 * - Persistent NVS Wi-Fi (never forgets password!) + Two-Tab STA/AP with editable AP Name
 * - Native Direct Wi-Fi GRBL TCP Port 23 (zero Virtual COM Port!) + Bridge Port 8080
 * - Modern Self-Contained WebUI (Light/Dark, Inline Console, SD Upload, $$ Settings)
 */

#include <Arduino.h>
#include <TFT_eSPI.h>
#include <lvgl.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include <esp_system.h>
#include <esp_task_wdt.h>

RTC_NOINIT_ATTR static uint32_t g_rtcMagic;
RTC_NOINIT_ATTR static uint8_t  g_rtcStage;
static uint8_t g_prevStage = 0;

#include "board_pins.h"
#include "ft6336_touch.h"
#include "ts1_icons.h"
#include "grbl_bridge.h"
#include "web_portal.h"
#include "ui_screens.h"

static TFT_eSPI     tft;
static TS1Config    cfg;
static FT6336Touch  touch;
static GrblBridge   bridge;
static TS1WebPortal webPortal;
static TS1Ui        ui;

static uint32_t lastWifiRetryMs = 0;
static bool     mdnsStarted     = false;

static void applyWifiConfig() {
  WiFi.persistent(false); // Credentials managed strictly in NVS ("lbts1") — never wiped!
  WiFi.setAutoReconnect(true);
  WiFi.setSleep(false);   // Keep Wi-Fi radio awake for instant HTTP, WebSocket & TCP :23/:8080!

  bool hasSta = cfg.wifi_ssid.length() > 0;
  bool wantAp = cfg.ap_enabled || !hasSta;

  if (hasSta && wantAp)      WiFi.mode(WIFI_AP_STA);
  else if (hasSta)           WiFi.mode(WIFI_STA);
  else                       WiFi.mode(WIFI_AP);

  if (wantAp) {
    IPAddress apIp(192, 168, 4, 1);
    IPAddress apMask(255, 255, 255, 0);
    WiFi.softAPConfig(apIp, apIp, apMask);
    String apName = cfg.ap_name.length() ? cfg.ap_name : String(DEFAULT_AP);
    WiFi.softAP(apName.c_str(), cfg.ap_pass.c_str());
    Serial.printf("[WiFi] AP active: '%s' (%s)\n", apName.c_str(), WiFi.softAPIP().toString().c_str());
  } else {
    WiFi.softAPdisconnect(true);
  }

  if (hasSta) {
    WiFi.disconnect(false, false);
    delay(40);
    WiFi.begin(cfg.wifi_ssid.c_str(), cfg.wifi_pass.c_str());
    Serial.printf("[WiFi] Connecting to saved SSID '%s'...\n", cfg.wifi_ssid.c_str());
    lastWifiRetryMs = millis();
  }
}

static void maintainWifi() {
  if (ui.wifiReconnectRequested || webPortal.wifiDirty) {
    ui.wifiReconnectRequested = false;
    webPortal.wifiDirty = false;
    mdnsStarted = false;
    applyWifiConfig();
    ui.markDirty();
    return;
  }

  if (WiFi.status() == WL_CONNECTED) {
    if (!mdnsStarted) {
      MDNS.end();
      mdnsStarted = MDNS.begin("SCULPFUN_TS1");
      if (mdnsStarted) {
        MDNS.addService("http", "tcp", 80);
      }
      Serial.printf("[WiFi] Connected! IP=%s RSSI=%d dBm (mDNS: SCULPFUN_TS1.local, TCP :%u / :%u)\n",
                    WiFi.localIP().toString().c_str(), WiFi.RSSI(),
                    DIRECT_TCP_PORT, BRIDGE_PORT);
      ui.markDirty();
    }
    return;
  }

  mdnsStarted = false;
  if (cfg.wifi_ssid.length() > 0 && (millis() - lastWifiRetryMs) >= 10000) {
    lastWifiRetryMs = millis();
    Serial.printf("[WiFi] Reconnecting to '%s' (credentials preserved)...\n", cfg.wifi_ssid.c_str());
    WiFi.reconnect();
  }
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(20);
  delay(60);
  int rstReason = (int)esp_reset_reason();
  g_prevStage = (g_rtcMagic == 0x54533132UL) ? g_rtcStage : 0;
  g_rtcMagic  = 0x54533132UL;
  g_rtcStage  = 0;
  Serial.printf("\n=== LightBridge TS1 Firmware v%s (LVGL Hi-Res, rst=%d, prevStage=%u) ===\n",
                FW_VERSION, rstReason, (unsigned)g_prevStage);

  pinMode(PIN_BUZZER, OUTPUT);
  digitalWrite(PIN_BUZZER, LOW);

  // Keep backlight strictly OFF (GPIO 5 = HIGH via C04F inverter) during LCD init -> ZERO boot noise!
  pinMode(PIN_TFT_BL, OUTPUT);
  digitalWrite(PIN_TFT_BL, HIGH);
  pinMode(PIN_STATUS_LED, OUTPUT);
  digitalWrite(PIN_STATUS_LED, LOW);

  cfg.load();

  // Initialize ST7796 3.5" 320x480 SPI TFT in landscape rotation 3 while backlight is dark
  tft.init();
  tft.invertDisplay(true);
  tft.setRotation(3);
  tft.setSwapBytes(true);

  // Paint exact factory 480x320 SCULPFUN startup logo into GRAM before turning backlight ON!
  tft.pushImage(0, 0, SCR_W, SCR_H, STARTUP_LOGO_RGB565);

  // Switch to zero-copy big-endian DMA mode for snappy LVGL rendering
  tft.setSwapBytes(false);
  tft.initDMA();

  // Now attach active-LOW PWM on GPIO 5 and ramp backlight smoothly ON
  ledcSetup(0, 1000, 10);
  ledcAttachPin(PIN_TFT_BL, 0);
  uint32_t bootShowStart = millis();
  for (int p = 0; p <= (int)cfg.brightness_pct; p += 5) {
    ts1SetBrightness((uint8_t)p);
    delay(8);
  }
  ts1SetBrightness(cfg.brightness_pct);

  // Initialize hardware while exact factory startup logo is displayed cleanly
  bool touchOk = touch.begin();
  Serial.printf("[Touch] FT6336 @ 0x38: %s\n", touchOk ? "OK" : "NOT FOUND");

  applyWifiConfig();

  bridge.begin(&cfg);
  Serial.printf("[SD] Card mount: %s (%d files)\n", bridge.sdReady ? "OK" : "None", (int)bridge.sdFiles.size());
  Serial.printf("[TCP] Native Direct GRBL :%u + Bridge :%u ready\n", DIRECT_TCP_PORT, BRIDGE_PORT);

  webPortal.begin(&cfg, &bridge, &touch, rstReason, g_prevStage);
  Serial.printf("[HTTP] Modern WebUI :80 + WebSocket :%u ready (Free heap: %u KB)\n",
                WS_PORT, (unsigned)(ESP.getFreeHeap() / 1024));

  // Ensure startup logo is visible for at least 1.1s for crisp boot feel
  while (millis() - bootShowStart < 1100) delay(10);

  // Initialize flicker-free LVGL v8 UI
  ui.begin(&tft, &touch, &cfg, &bridge);
  ts1Beep(cfg, 24);

  // Enable 15-second hardware Task Watchdog on loopTask -> NEVER permanently hangs, and never trips during Wi-Fi scan!
  esp_task_wdt_init(15, true);
  esp_task_wdt_add(NULL);
}

void loop() {
  esp_task_wdt_reset();
  g_rtcStage = 1; ts1BeepTick();
  g_rtcStage = 2; bridge.tick();
  g_rtcStage = 3; webPortal.tickHttp();
  g_rtcStage = 4; webPortal.tickWs();
  if (webPortal.themeDirty) {
    webPortal.themeDirty = false;
    g_rtcStage = 5; ui.applyTheme();
  }
  if (webPortal.langDirty) {
    webPortal.langDirty = false;
    g_rtcStage = 6; ui.applyLanguage();
  }
  if (webPortal.uiDirty) {
    webPortal.uiDirty = false;
    ui.markDirty();
  }
  g_rtcStage = 7; maintainWifi();
  g_rtcStage = 8; ui.tick();
  g_rtcStage = 9;

  // Hardware heartbeat LED (500ms) + USB connection transition log
  static uint32_t lastLedMs = 0;
  static bool ledState = false;
  static bool lastLaserConn = false;
  if (millis() - lastLedMs >= 500) {
    lastLedMs = millis();
    ledState = !ledState;
    digitalWrite(PIN_STATUS_LED, ledState ? LOW : HIGH);
  }
  if (bridge.laserConnected != lastLaserConn) {
    lastLaserConn = bridge.laserConnected;
    Serial.printf("[USB] Laser %s (state=%s rxBytes=%lu)\n",
                  lastLaserConn ? "CONNECTED" : "OFFLINE",
                  bridge.state.c_str(), (unsigned long)bridge.rxBytesTotal);
    ui.markDirty();
  }

  // Live USB-C debug helper
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd.startsWith("bl ")) {
      cfg.brightness_pct = (uint8_t)constrain(cmd.substring(3).toInt(), 15, 100);
      ts1SetBrightness(cfg.brightness_pct);
      Serial.printf("[DBG] Brightness = %d%%\n", cfg.brightness_pct);
    } else if (cmd == "bench") {
      ui.runBench();
    } else if (cmd == "uart") {
      Serial.printf("[UART2] connected=%d connecting=%d state=%s rxBytes=%lu lastRx='%s' lastHex='%s' g21=%d g26=%d\n",
                    (int)bridge.laserConnected, (int)bridge.usbConnecting,
                    bridge.state.c_str(), (unsigned long)bridge.rxBytesTotal,
                    bridge.lastRxLine.c_str(), bridge.lastRawHex.c_str(),
                    digitalRead(PIN_STM_BOOT0), digitalRead(PIN_STM_NRST));
    } else if (cmd == "usb") {
      bridge.reconnectUsbLaser();
      Serial.println("[UART2] Triggered STM32 NRST (GPIO26) reset + 5s probe");
    } else if (cmd == "simgrbl") {
      bridge.simulateGrblLine("[VER:1.1h.2024100701:]");
      bridge.simulateGrblLine("[OPT:VPH,63,512]");
      bridge.simulateGrblLine("ok");
      bridge.simulateGrblLine("<Idle|WPos:12.300,45.600,0.000|FS:0,0>");
      ui.markDirty();
      Serial.println("[DBG] Simulated GRBL connect OK");
    } else if (cmd == "scan") {
      esp_task_wdt_reset();
      if (!cfg.ap_enabled && WiFi.status() != WL_CONNECTED) {
        WiFi.softAPdisconnect(true);
        WiFi.mode(WIFI_STA);
        delay(120);
      }
      int n = WiFi.scanNetworks();
      esp_task_wdt_reset();
      Serial.printf("[DBG] Sync scan found %d networks\n", n);
      for (int i = 0; i < n && i < 10; ++i) {
        Serial.printf("  %d: %s (%d dBm)\n", i + 1, WiFi.SSID(i).c_str(), WiFi.RSSI(i));
      }
      WiFi.scanDelete();
    } else if (cmd == "heap") {
      Serial.printf("[DBG] Free heap=%u KB, DMA=%u KB, WiFi=%d IP=%s RSSI=%d\n",
                    (unsigned)(ESP.getFreeHeap() / 1024),
                    (unsigned)(heap_caps_get_free_size(MALLOC_CAP_DMA) / 1024),
                    (int)WiFi.status(),
                    WiFi.localIP().toString().c_str(),
                    WiFi.RSSI());
    }
  }
}
