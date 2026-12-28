#pragma once

#include <Arduino.h>
#include <WiFi.h>
#include <SPI.h>
#include <SD.h>
#include <vector>
#include <functional>
#include "board_pins.h"

struct SdFileItem {
  String name;
  String path;
  uint32_t size;
  bool isDir;
};

struct GcodeBounds {
  bool valid = false;
  float minX = 0, maxX = 0, minY = 0, maxY = 0;
  float width()  const { return valid ? max(0.0f, maxX - minX) : 0.0f; }
  float height() const { return valid ? max(0.0f, maxY - minY) : 0.0f; }
};

struct ConsoleEntry {
  String text;
  bool isTx;
  bool isErr;
};

class GrblBridge {
public:
  // Live machine telemetry (Offline until a REAL GRBL laser responds!)
  String state = "Offline";
  float wx = 0.0f, wy = 0.0f, wz = 0.0f;
  float mx = 0.0f, my = 0.0f;
  float wcoX = 0.0f, wcoY = 0.0f, wcoZ = 0.0f;
  int   curF = 0, curS = 0;
  int   ovFeed = 100, ovPower = 100;
  bool  laserConnected = false;
  bool  laserFocusOn   = false;
  bool  airAssistOn    = false;
  bool  hardLimitsOn   = true;
  bool  pcConnected    = false;
  String pcClientIp    = "";
  uint16_t pcClientPort = 0;
  uint32_t lastPcTxMs  = 0;     // Last non-'?' command byte from PC TCP client
  uint32_t lastPcAnyMs = 0;     // Last byte (including '?') from PC TCP client
  bool isPcBusy() const { return pcConnected && lastPcTxMs > 0 && (millis() - lastPcTxMs < 3500); }
  String lastRxLine    = "";
  String lastStatusLine = "<Idle|WPos:0.000,0.000,0.000|FS:0,0>";
  String lastRawHex    = "";
  uint32_t rxBytesTotal = 0;
  uint32_t lastRxMs    = 0;
  bool   usbConnecting = false;

  // Framing state (non-blocking bounds + 1-line-per-ok queue -> ZERO freeze, ZERO GRBL overflow!)
  bool framingActive      = false;
  bool framingContinuous  = false;
  bool frameLapInFlight   = false;
  bool boundsScanning     = false;
  uint32_t frameLapSentMs = 0;
  String frameFileName    = "";
  GcodeBounds frameBounds;

  // MicroSD card listing
  bool sdReady = false;
  std::vector<SdFileItem> sdFiles;

  // SD job streamer state
  bool sdJobActive    = false;
  bool sdJobPaused    = false;
  String sdJobPath    = "";
  String sdJobName    = "";
  uint32_t sdJobSize  = 0;
  uint32_t sdJobPos   = 0;
  uint32_t sdJobSentLines = 0;
  uint32_t sdJobStartMs   = 0;

  // Live TS1 Touchscreen Console ring buffer (last 36 lines)
  static constexpr size_t MAX_CON_LINES = 36;
  std::vector<ConsoleEntry> consoleLines;
  uint32_t consoleSeq = 0;

  // Callback when a complete line arrives from GRBL (used by WebSocket :81)
  std::function<void(const String&)> onRxLine;

  // Callback for local TS1 commands arriving over TCP :8080 / :23 ($I, [ESP...], $SD/...)
  std::function<String(const String&, uint16_t)> onTcpLocalCmd;
  std::function<void(const String&, uint16_t)>   onTcpEvent;

  void begin(TS1Config* config) {
    cfg_ = config;

    // Verified from stock TS1 0x400e90b8 & 0x400eafaa:
    // GPIO 21 = STM32 BOOT0 (inverted: MUST stay OUTPUT_OPEN_DRAIN HIGH for normal run!)
    // GPIO 26 = STM32 NRST  (active-LOW open-drain: pulsed LOW 100ms -> HIGH to reset & re-enumerate USB-A!)
    pinMode(PIN_ESP_BTN, INPUT_PULLUP);
    pinMode(PIN_STM_BOOT0, OUTPUT_OPEN_DRAIN);
    digitalWrite(PIN_STM_BOOT0, HIGH);
    pinMode(PIN_STM_NRST, OUTPUT_OPEN_DRAIN);
    digitalWrite(PIN_STM_NRST, HIGH);

    Serial2.setRxBufferSize(2048);
    Serial2.begin(LASER_BAUD, SERIAL_8N1, PIN_LASER_RX, PIN_LASER_TX);

    // Clean boot-time STM32 reset so an already-plugged USB laser enumerates cleanly every boot
    digitalWrite(PIN_STM_NRST, LOW);
    delay(100);
    digitalWrite(PIN_STM_NRST, HIGH);
    for (int lim = 512; lim > 0 && Serial2.available(); --lim) Serial2.read();
    Serial2.print("\r\n");
    usbConnecting     = true;
    usbConnectStartMs_ = millis();
    usbLastProbeMs_   = 0;
    usbSentWake_      = false;
    usbSentInfo_      = false;

    sdSpi_.begin(PIN_SD_SCLK, PIN_SD_MISO, PIN_SD_MOSI, PIN_SD_CS);
    sdReady = SD.begin(PIN_SD_CS, sdSpi_, 16000000);
    if (!sdReady) {
      sdReady = SD.begin(PIN_SD_CS, sdSpi_, 4000000);
    }
    if (sdReady) refreshSdFiles("/");

    // Start BOTH TCP servers: Port 23 (Native GRBL Ethernet/TCP) + Port 8080 (LightBridge)
    tcpDirectServer_.begin();
    tcpDirectServer_.setNoDelay(true);
    tcpBridgeServer_.begin();
    tcpBridgeServer_.setNoDelay(true);
  }

  void tick() {
    acceptTcpClients();

    // 1. Forward active TCP client (:23 or :8080) -> UART2 (STM32/Laser)
    if (tcpClient_ && tcpClient_.connected()) {
      pcConnected = true;
      int avail = tcpClient_.available();
      if (avail > 0) {
        uint8_t buf[256];
        int n = tcpClient_.read(buf, min(avail, (int)sizeof(buf)));
        if (n > 0) {
          uint32_t nowMs = millis();
          lastPcAnyMs = nowMs;
          bool hasRealCmd = false;
          for (int i = 0; i < n; ++i) {
            uint8_t c = buf[i];
            if (c != '?' && c != '\r' && c != '\n' && c != 0xFF) { hasRealCmd = true; break; }
          }
          if (hasRealCmd) {
            lastPcTxMs = nowMs;
            if (laserFocusOn) setFocusLaser(false, false);
            if (framingActive) stopFrame(false);
          }
          processTcpRxBytes(buf, n);
        }
      }
    } else if (pcConnected) {
      pcConnected = false;
      pcClientIp = "";
      pcClientPort = 0;
      lastPcTxMs = 0;
      lastPcAnyMs = 0;
      telnetSkip_ = 0;
      tcpAtLineStart_ = true;
      tcpCaptureLine_ = false;
      tcpLineBuf_ = "";
      tcpClient_.stop();
    }

    // 2. Read UART2 (STM32/Laser) -> forward to PC, WebSocket, Console, and parse status
    int rxAvail = Serial2.available();
    if (rxAvail > 0) {
      uint8_t buf[256];
      int n = Serial2.readBytes(buf, min(rxAvail, (int)sizeof(buf)));
      if (n > 0) {
        rxBytesTotal += (uint32_t)n;
        if (!laserConnected) {
          char hx[52];
          int hp = 0;
          int show = min(n, 16);
          for (int i = 0; i < show && hp < 48; ++i) {
            hp += snprintf(hx + hp, sizeof(hx) - hp, "%02X ", buf[i]);
          }
          lastRawHex = String(hx);
          lastRawHex.trim();
        }
        if (pcConnected && tcpClient_.connected()) {
          tcpClient_.write(buf, n);
        }
        parseGrblBytes(buf, n);
      }
    }

    // 2b. Non-blocking USB-A STM32 post-reset enumeration probe
    tickUsbConnect();

    // 2c. Non-blocking post-stop GRBL recovery (Feed Hold -> Ctrl-X -> $X unlock -> M5, ZERO error:9!)
    tickStopRecover();

    // 3. Continuous framing state machine (1 lap at a time -> stops cleanly with zero extra laps!)
    tickFraming();

    // 4. SD G-code job streamer
    tickSdJob();

    // 5. Periodic '?' status poll when PC isn't actively polling/driving the bus
    uint32_t now = millis();
    bool pcPolling = pcConnected && lastPcAnyMs > 0 && (now - lastPcAnyMs < 2000);
    uint32_t pollPeriod = (sdJobActive || framingActive) ? 350 : 900;
    if (!pcPolling && !usbConnecting && (now - lastPollMs_ >= pollPeriod)) {
      lastPollMs_ = now;
      Serial2.write('?');
    }
    if (laserConnected && (now - lastRxMs > 5000)) {
      laserConnected = false;
      state = "Offline";
    }
  }

  void pushConsole(const String& line, bool isTx, bool isErr = false) {
    if (consoleLines.size() >= MAX_CON_LINES) {
      consoleLines.erase(consoleLines.begin());
    }
    consoleLines.push_back({line, isTx, isErr});
    consoleSeq++;
  }

  void clearConsole() {
    consoleLines.clear();
    consoleSeq++;
  }

  void simulateGrblLine(const String& line) {
    handleGrblLine(line);
  }

  // ---- Immediate GRBL commands ----
  void sendRawByte(uint8_t b) { Serial2.write(b); }

  void sendLine(const String& line, bool logToConsole = true) {
    if (isPcBusy()) {
      pushConsole("[Busy] PC actively streaming", false, true);
      return;
    }
    Serial2.print(line);
    if (!line.endsWith("\n")) Serial2.print('\n');
    if (logToConsole) {
      String clean = line;
      clean.trim();
      if (clean.length() > 0) pushConsole(">> " + clean, true, false);
    }
  }

  void sendConsoleCmd(const String& raw) {
    String cmd = raw;
    cmd.trim();
    if (cmd.length() == 0) return;
    if (cmd == "?") {
      pushConsole(">> ?", true, false);
      Serial2.write('?');
    } else if (cmd == "!") {
      pushConsole(">> ! (Feed Hold)", true, false);
      if (sdJobActive) pauseSdJob();
      else Serial2.write('!');
    } else if (cmd == "~") {
      pushConsole(">> ~ (Resume)", true, false);
      if (sdJobActive) resumeSdJob();
      else Serial2.write('~');
    } else {
      sendLine(cmd, true);
    }
  }

  // USB-A Host reconnect (Home Connect button — exact stock 0x400eafaa GPIO 26 NRST pulse!)
  void reconnectUsbLaser() {
    if (isPcBusy() || sdJobActive) return;
    laserConnected = false;
    state = "Offline";

    // Keep GPIO 21 (STM32 BOOT0) HIGH open-drain; pulse GPIO 26 (STM32 NRST) LOW 100ms -> HIGH!
    pinMode(PIN_STM_BOOT0, OUTPUT_OPEN_DRAIN);
    digitalWrite(PIN_STM_BOOT0, HIGH);
    pinMode(PIN_STM_NRST, OUTPUT_OPEN_DRAIN);
    digitalWrite(PIN_STM_NRST, LOW);
    delay(100);
    digitalWrite(PIN_STM_NRST, HIGH);

    // Clear stale UART2 RX noise from reset edge and start non-blocking 5s enumeration probe
    for (int lim = 512; lim > 0 && Serial2.available(); --lim) Serial2.read();
    rxAccum_ = "";
    usbConnecting      = true;
    usbConnectStartMs_ = millis();
    usbLastProbeMs_    = 0;
    usbSentWake_       = false;
    usbSentInfo_       = false;
    pushConsole(">> [USB Reset STM32 -> Connecting...]", true, false);
  }

  void sendHome() {
    stopFrame(false);
    setFocusLaser(false, false);
    sendLine("$H");
  }

  void sendUnlock() { sendLine("$X"); }
  void sendSetOrigin() { sendLine("G92 X0 Y0"); }

  void toggleHardLimits() {
    hardLimitsOn = !hardLimitsOn;
    sendLine(hardLimitsOn ? "$21=1" : "$21=0");
  }

  void sendJog(float dx, float dy, int speedMmMin = -1) {
    if (isPcBusy() || sdJobActive) return;
    if (framingActive) stopFrame(false);
    int spd = (speedMmMin > 0) ? speedMmMin : cfg_->jog_speed;
    char cmd[64];
    snprintf(cmd, sizeof(cmd), "$J=G21G91X%.2fY%.2fF%d", dx, dy, spd);
    sendLine(cmd);
  }

  // Working "Go To X, Y" for Sculpfun S9 (Work Coordinates WPos)
  void sendGoTo(float x, float y) {
    if (isPcBusy() || sdJobActive) return;
    if (framingActive) stopFrame(false);
    char cmd[64];
    snprintf(cmd, sizeof(cmd), "G21 G90 G0 X%.2f Y%.2f", x, y);
    sendLine(cmd);
  }

  void setFocusLaser(bool on, bool persistSetting = true) {
    if (persistSetting && cfg_) {
      cfg_->frame_laser_on = on;
      cfg_->save();
    }
    if (isPcBusy() || sdJobActive) { laserFocusOn = false; return; }
    laserFocusOn = on;
    if (on) {
      int s = cfg_->frameSValue();
      if (s <= 0) {
        // Keep laserFocusOn=true so the Laser button turns green & power bar appears!
        sendLine("M5", false);
        return;
      }
      char cmd[48];
      snprintf(cmd, sizeof(cmd), "M3 S%d", s);
      sendLine("G91", false);
      sendLine(cmd, true);
      sendLine("G1 F1000", false);
      sendLine("G90", false);
    } else {
      sendLine("M5", false);
    }
  }

  void updateFocusLaserPower() {
    if ((laserFocusOn || (cfg_ && cfg_->frame_laser_on)) && !isPcBusy() && !sdJobActive && !framingActive) {
      laserFocusOn = true;
      int s = cfg_->frameSValue();
      if (s <= 0) {
        sendLine("M5", false);
      } else {
        char cmd[32];
        snprintf(cmd, sizeof(cmd), "M3 S%d", s);
        sendLine("G91", false);
        sendLine(cmd, true);
        sendLine("G1 F1000", false);
        sendLine("G90", false);
      }
    }
  }

  void toggleAirAssist() {
    airAssistOn = !airAssistOn;
    sendLine(airAssistOn ? "M8" : "M9");
  }

  // Real-time GRBL Feed & Spindle/Laser Power Overrides (10%..200%, step 10%)
  void setFeedOverride(int targetPct) {
    targetPct = constrain((targetPct / 10) * 10, 10, 200);
    if (targetPct == 100) {
      Serial2.write(0x90);
      ovFeed = 100;
      return;
    }
    int diff = targetPct - ovFeed;
    while (diff >= 10)  { Serial2.write(0x91); ovFeed += 10; diff -= 10; }
    while (diff <= -10) { Serial2.write(0x92); ovFeed -= 10; diff += 10; }
  }

  void setPowerOverride(int targetPct) {
    targetPct = constrain((targetPct / 10) * 10, 10, 200);
    if (targetPct == 100) {
      Serial2.write(0x99);
      ovPower = 100;
      return;
    }
    int diff = targetPct - ovPower;
    while (diff >= 10)  { Serial2.write(0x9A); ovPower += 10; diff -= 10; }
    while (diff <= -10) { Serial2.write(0x9B); ovPower -= 10; diff += 10; }
  }

  void emergencyStop() {
    cancelBoundsScan();
    framingActive = false;
    framingContinuous = false;
    frameLapInFlight = false;
    frameQueue_.clear();
    frameWaitingOk_ = false;
    if (sdJobActive) stopSdJob(false);
    laserFocusOn = false;
    airAssistOn = false;
    Serial2.write(0x18); // GRBL Ctrl-X immediate soft reset
    delay(20);
    Serial2.print("M5\n");
    pushConsole(">> [STOP / Ctrl-X]", true, true);
  }

  // ---- Instant Header Bounds Check (<3ms) + Non-Blocking Chunked Fallback (ZERO UI Freeze!) ----
  bool tryReadHeaderBounds(const String& path, GcodeBounds& out) {
    out = GcodeBounds();
    if (!sdReady) return false;
    File f = SD.open(path, FILE_READ);
    if (!f) return false;

    char* ioBuf = (char*)malloc(1024);
    if (!ioBuf) { f.close(); return false; }

    char line[160];
    int llen = 0;
    uint32_t hdrRead = 0;
    while (f.available() && hdrRead < 8192) {
      int n = f.read((uint8_t*)ioBuf, 1024);
      if (n <= 0) break;
      hdrRead += n;
      for (int i = 0; i < n; i++) {
        char c = ioBuf[i];
        if (c == '\r') continue;
        if (c == '\n') {
          line[llen] = '\0';
          const char* p = strstr(line, "Bounds:");
          if (!p) p = strstr(line, "bounds:");
          if (p) {
            const char* xp1 = strchr(p, 'X');
            const char* yp1 = xp1 ? strchr(xp1 + 1, 'Y') : nullptr;
            const char* toP = yp1 ? strstr(yp1 + 1, "to") : nullptr;
            const char* xp2 = toP ? strchr(toP + 2, 'X') : nullptr;
            const char* yp2 = xp2 ? strchr(xp2 + 1, 'Y') : nullptr;
            if (xp1 && yp1 && xp2 && yp2) {
              float x0 = strtof(xp1 + 1, nullptr);
              float y0 = strtof(yp1 + 1, nullptr);
              float x1 = strtof(xp2 + 1, nullptr);
              float y1 = strtof(yp2 + 1, nullptr);
              out.minX = min(x0, x1); out.maxX = max(x0, x1);
              out.minY = min(y0, y1); out.maxY = max(y0, y1);
              out.valid = true;
              free(ioBuf);
              f.close();
              return true;
            }
          }
          llen = 0;
        } else if (llen < (int)sizeof(line) - 1) {
          line[llen++] = c;
        }
      }
    }
    free(ioBuf);
    f.close();
    return false;
  }

  void cancelBoundsScan() {
    if (boundsFile_) boundsFile_.close();
    boundsScanning = false;
  }

  // ---- Framing (Instant when header exists, non-blocking async scan otherwise -> NEVER freezes!) ----
  bool startFrameFile(const String& path, bool continuous) {
    if (isPcBusy()) {
      pushConsole("[Busy] PC is actively streaming", false, true);
      return false;
    }
    if (sdJobActive || path.length() == 0 || !sdReady) return false;
    cancelBoundsScan();
    stopRecoverPhase_ = 0;
    int slash = path.lastIndexOf('/');
    frameFileName = (slash >= 0) ? path.substring(slash + 1) : path;

    GcodeBounds b;
    if (tryReadHeaderBounds(path, b)) {
      startFrame(b, continuous);
      return true;
    }

    // No "; Bounds:" comment in first 8 KB -> start fast non-blocking chunked scan!
    boundsFile_ = SD.open(path, FILE_READ);
    if (!boundsFile_) return false;
    boundsScanning     = true;
    boundsPendingCont_ = continuous;
    boundsBytesRead_   = 0;
    boundsLineLen_     = 0;
    bAbs_ = true; bLaser_ = false; bHasBurn_ = false; bHasAny_ = false;
    bCurX_ = bCurY_ = bCurS_ = 0.0f;
    bMinX_ = bMinY_ = aMinX_ = aMinY_ =  1e9f;
    bMaxX_ = bMaxY_ = aMaxX_ = aMaxY_ = -1e9f;
    pushConsole(">> [Scanning bounds...]", true, false);
    return true;
  }

  void startFrame(const GcodeBounds& b, bool continuous) {
    if (isPcBusy() || sdJobActive || !b.valid) return;
    // Turn off stationary focus beam before moving, while preserving cfg_->frame_laser_on!
    setFocusLaser(false, false);
    stopRecoverPhase_ = 0;
    frameBounds = b;
    framingActive = true;
    framingContinuous = continuous;
    frameLapInFlight = false;
    frameQueue_.clear();
    frameWaitingOk_ = false;

    bool useLaser = cfg_ && cfg_->frame_laser_on && (cfg_->frameSValue() > 0);
    char info[96];
    snprintf(info, sizeof(info), ">> [Frame] X%.0f..%.0f Y%.0f..%.0f (Laser %s)",
             b.minX, b.maxX, b.minY, b.maxY, useLaser ? "ON" : "OFF");
    pushConsole(info, true, false);

    // Auto-unlock first if controller is in Alarm so framing doesn't hit error:9
    if (state == "Alarm") {
      frameQueue_.push_back("$X");
    }
    queueOneFrameLap(true);
  }

  void stopFrame(bool hardCancel = true) {
    cancelBoundsScan();
    if (!framingActive) return;
    framingActive = false;
    framingContinuous = false;
    frameLapInFlight = false;
    frameQueue_.clear();
    frameWaitingOk_ = false;
    if (hardCancel && !isPcBusy()) {
      // Non-blocking GRBL clean stop:
      // 1) '!' Feed Hold -> immediately turns laser OFF ($32=1) & decelerates smoothly (no ALARM:3!)
      // 2) +180ms: 0x18 flushes queued moves cleanly
      // 3) +320ms: $X + M5 + '?' auto-unlocks back to Idle (ZERO error:9 / error:8!)
      Serial2.write('!');
      stopRecoverPhase_ = 1;
      stopRecoverMs_ = millis();
      pushConsole(">> [Frame Stop]", true, false);
    } else if (!isPcBusy()) {
      sendLine("M5", false);
    }
  }

  // ---- MicroSD File Listing & Delete ----
  bool refreshSdFiles(const String& dirPath = "/") {
    sdFiles.clear();
    if (!sdReady) {
      sdReady = SD.begin(PIN_SD_CS, sdSpi_, 4000000);
      if (!sdReady) return false;
    }
    File dir = SD.open(dirPath);
    if (!dir || !dir.isDirectory()) return false;
    File entry = dir.openNextFile();
    while (entry && sdFiles.size() < 96) {
      String name = String(entry.name());
      int slash = name.lastIndexOf('/');
      String shortName = (slash >= 0) ? name.substring(slash + 1) : name;
      String lower = shortName;
      lower.toLowerCase();
      bool isDir = entry.isDirectory();
      if (!shortName.startsWith(".") &&
          !isDir &&
          (lower.endsWith(".gcode") || lower.endsWith(".gc") ||
           lower.endsWith(".nc") || lower.endsWith(".gco") || lower.endsWith(".txt"))) {
        SdFileItem item;
        item.name = shortName;
        item.path = name.startsWith("/") ? name : ("/" + shortName);
        item.size = (uint32_t)entry.size();
        item.isDir = false;
        sdFiles.push_back(item);
      }
      entry.close();
      entry = dir.openNextFile();
    }
    dir.close();
    return true;
  }

  bool deleteSdFile(const String& path) {
    if (!sdReady || path.length() == 0) return false;
    bool ok = SD.remove(path);
    refreshSdFiles("/");
    return ok;
  }

  // ---- SD Job Streamer ----
  bool startSdJob(const String& path) {
    if (isPcBusy() || !sdReady || path.length() == 0) return false;
    stopFrame(false);
    setFocusLaser(false, false);
    sdJobFile_ = SD.open(path, FILE_READ);
    if (!sdJobFile_) return false;
    sdJobPath = path;
    int slash = path.lastIndexOf('/');
    sdJobName = (slash >= 0) ? path.substring(slash + 1) : path;
    sdJobSize = sdJobFile_.size();
    sdJobPos = 0;
    sdJobSentLines = 0;
    sdJobStartMs = millis();
    sdJobPausedAccumMs_ = 0;
    sdJobPauseStartMs_ = 0;
    sdJobActive = true;
    sdJobPaused = false;
    sdWaitingOk_ = false;
    ovFeed = 100;
    ovPower = 100;
    pushConsole(">> [SD Start] " + sdJobName, true, false);
    return true;
  }

  void pauseSdJob() {
    if (!sdJobActive || sdJobPaused) return;
    sdJobPaused = true;
    sdJobPauseStartMs_ = millis();
    Serial2.write('!');
  }

  void resumeSdJob() {
    if (!sdJobActive || !sdJobPaused) return;
    sdJobPaused = false;
    if (sdJobPauseStartMs_ > 0) {
      sdJobPausedAccumMs_ += (millis() - sdJobPauseStartMs_);
      sdJobPauseStartMs_ = 0;
    }
    Serial2.write('~');
  }

  void stopSdJob(bool sendReset = true) {
    if (!sdJobActive) return;
    sdJobActive = false;
    sdJobPaused = false;
    sdWaitingOk_ = false;
    if (sdJobFile_) sdJobFile_.close();
    if (sendReset && !pcConnected) {
      Serial2.write(0x18);
      delay(20);
      Serial2.print("M5\n");
    }
  }

  int sdJobProgressPct() const {
    if (!sdJobActive || sdJobSize == 0) return 0;
    return constrain((int)lroundf(100.0f * (float)sdJobPos / (float)sdJobSize), 0, 100);
  }

  uint32_t sdJobElapsedSec() const {
    if (!sdJobActive) return 0;
    uint32_t now = millis();
    uint32_t pausedNow = sdJobPaused && sdJobPauseStartMs_ ? (now - sdJobPauseStartMs_) : 0;
    uint32_t totalPaused = sdJobPausedAccumMs_ + pausedNow;
    uint32_t raw = now - sdJobStartMs;
    return (raw > totalPaused) ? ((raw - totalPaused) / 1000UL) : 0;
  }

  static String fmtHms(uint32_t sec) {
    char buf[16];
    snprintf(buf, sizeof(buf), "%02lu:%02lu:%02lu",
             (unsigned long)(sec / 3600UL),
             (unsigned long)((sec % 3600UL) / 60UL),
             (unsigned long)(sec % 60UL));
    return String(buf);
  }

  String sdJobTimeStr() const {
    return fmtHms(sdJobElapsedSec());
  }

  String sdJobRemainingStr() const {
    if (!sdJobActive || sdJobSize == 0 || sdJobPos == 0) return "--:--:--";
    uint32_t el = sdJobElapsedSec();
    double frac = (double)sdJobPos / (double)sdJobSize;
    if (el < 5 || frac < 0.01) return "--:--:--";
    if (frac >= 0.999) return "00:00:00";
    uint32_t rem = (uint32_t)llround((double)el * (1.0 - frac) / frac);
    if (rem > 359999UL) rem = 359999UL;
    return fmtHms(rem);
  }

private:
  TS1Config* cfg_ = nullptr;
  SPIClass sdSpi_{HSPI};
  WiFiServer tcpDirectServer_{DIRECT_TCP_PORT};
  WiFiServer tcpBridgeServer_{BRIDGE_PORT};
  WiFiClient tcpClient_;
  uint8_t telnetSkip_ = 0;
  bool    tcpAtLineStart_ = true;
  bool    tcpCaptureLine_ = false;
  String  tcpLineBuf_;

  String rxAccum_;
  uint32_t lastPollMs_ = 0;

  // Non-blocking post-stop GRBL recovery (Feed Hold -> Ctrl-X -> $X unlock -> M5)
  uint8_t  stopRecoverPhase_ = 0;
  uint32_t stopRecoverMs_    = 0;

  void tickStopRecover() {
    if (stopRecoverPhase_ == 0 || isPcBusy()) return;
    uint32_t elapsed = millis() - stopRecoverMs_;
    if (stopRecoverPhase_ == 1 && elapsed >= 180) {
      Serial2.write(0x18); // Motors have decelerated -> flush buffer with zero ALARM:3!
      stopRecoverPhase_ = 2;
      stopRecoverMs_ = millis();
    } else if (stopRecoverPhase_ == 2 && elapsed >= 320) {
      Serial2.print("$X\nM5\n"); // Auto-unlock so user never hits error:9 / error:8!
      Serial2.write('?');
      stopRecoverPhase_ = 0;
    }
  }

  // Non-blocking STM32 post-reset USB-A enumeration probe
  uint32_t usbConnectStartMs_ = 0;
  uint32_t usbLastProbeMs_    = 0;
  bool     usbSentWake_       = false;
  bool     usbSentInfo_       = false;

  void tickUsbConnect() {
    if (!usbConnecting) return;
    if (laserConnected || pcConnected) {
      usbConnecting = false;
      return;
    }
    uint32_t now = millis();
    uint32_t elapsed = now - usbConnectStartMs_;
    if (elapsed >= 5000) {
      usbConnecting = false;
      return;
    }
    if (!usbSentWake_ && elapsed >= 600) {
      usbSentWake_ = true;
      Serial2.print("\r\n");
    }
    if (elapsed >= 500 && (now - usbLastProbeMs_ >= 350)) {
      usbLastProbeMs_ = now;
      Serial2.write('?');
    }
    if (!usbSentInfo_ && elapsed >= 1500) {
      usbSentInfo_ = true;
      Serial2.print("$I\n");
    }
  }

  File sdJobFile_;
  bool sdWaitingOk_ = false;
  uint32_t sdLastSendMs_ = 0;
  uint32_t sdJobPausedAccumMs_ = 0;
  uint32_t sdJobPauseStartMs_ = 0;

  // 1-line-per-ok Frame queue (never overflows GRBL 128-byte RX buffer!)
  std::vector<String> frameQueue_;
  bool frameWaitingOk_ = false;
  uint32_t frameLastSendMs_ = 0;

  // Non-blocking chunked bounds scanner
  File boundsFile_;
  bool boundsPendingCont_ = false;
  uint32_t boundsBytesRead_ = 0;
  char boundsLine_[160];
  int boundsLineLen_ = 0;
  bool bAbs_ = true, bLaser_ = false, bHasBurn_ = false, bHasAny_ = false;
  float bCurX_ = 0, bCurY_ = 0, bCurS_ = 0;
  float bMinX_ = 0, bMaxX_ = 0, bMinY_ = 0, bMaxY_ = 0;
  float aMinX_ = 0, aMaxX_ = 0, aMinY_ = 0, aMaxY_ = 0;

  void acceptOne(WiFiServer& srv, uint16_t port) {
    if (!srv.hasClient()) return;
    WiFiClient incoming = srv.available();
    if (tcpClient_ && tcpClient_.connected()) tcpClient_.stop();
    tcpClient_ = incoming;
    tcpClient_.setNoDelay(true);
    pcConnected = true;
    pcClientIp = tcpClient_.remoteIP().toString();
    pcClientPort = port;
    telnetSkip_ = 0;
    tcpAtLineStart_ = true;
    tcpCaptureLine_ = false;
    tcpLineBuf_ = "";
    if (onTcpEvent) onTcpEvent("CONN " + pcClientIp, port);
    if (laserFocusOn) setFocusLaser(false, false);
    if (framingActive) stopFrame(false);
  }

  void acceptTcpClients() {
    acceptOne(tcpDirectServer_, DIRECT_TCP_PORT);
    acceptOne(tcpBridgeServer_, BRIDGE_PORT);
  }

  // Zero-latency TCP -> UART2 forwarder with local TS1 interception for '[' ([ESP...]) & '$' ($I, $SD/...) lines
  void processTcpRxBytes(const uint8_t* buf, int n) {
    for (int i = 0; i < n; ++i) {
      uint8_t b = buf[i];
      if (pcClientPort == DIRECT_TCP_PORT) {
        if (telnetSkip_ > 0) {
          telnetSkip_ = (telnetSkip_ == 2 && b >= 251 && b <= 254) ? 1 : 0;
          continue;
        }
        if (b == 0xFF) { telnetSkip_ = 2; continue; }
      }

      // Immediate GRBL realtime single-byte commands ALWAYS bypass line capture!
      if (b == '?' || b == '!' || b == '~' || b == 0x18 || b == 0x85 || (b >= 0x90 && b <= 0x9F)) {
        if (b == '?' && !laserConnected && tcpClient_ && tcpClient_.connected()) {
          // Reply with cached status when laser is offline so phone/PC apps see TS1 alive!
          String st = lastStatusLine + "\r\n";
          tcpClient_.write((const uint8_t*)st.c_str(), st.length());
        } else {
          Serial2.write(b);
        }
        continue;
      }

      if (tcpCaptureLine_) {
        if (b == '\r' || b == '\n') {
          String cmd = tcpLineBuf_;
          cmd.trim();
          tcpLineBuf_ = "";
          tcpCaptureLine_ = false;
          tcpAtLineStart_ = true;
          if (cmd.length() > 0) {
            if (onTcpEvent) onTcpEvent(cmd, pcClientPort);
            String resp = onTcpLocalCmd ? onTcpLocalCmd(cmd, pcClientPort) : "";
            if (resp.length() > 0) {
              if (tcpClient_ && tcpClient_.connected()) {
                tcpClient_.write((const uint8_t*)resp.c_str(), resp.length());
              }
            } else {
              Serial2.print(cmd);
              Serial2.print('\n');
            }
          }
        } else if (tcpLineBuf_.length() < 128) {
          tcpLineBuf_ += (char)b;
        }
        continue;
      }

      if (tcpAtLineStart_) {
        if (b == '\r' || b == '\n') {
          Serial2.write(b);
          continue;
        }
        if (b == '[' || b == '$') {
          tcpCaptureLine_ = true;
          tcpAtLineStart_ = false;
          tcpLineBuf_ = "";
          tcpLineBuf_ += (char)b;
          continue;
        }
        tcpAtLineStart_ = false;
      } else if (b == '\r' || b == '\n') {
        tcpAtLineStart_ = true;
      }

      Serial2.write(b);
    }
  }

  void queueOneFrameLap(bool keepExisting = false) {
    if (isPcBusy() || sdJobActive || !frameBounds.valid) return;
    // Framing laser ON/OFF strictly follows Control -> Laser selection!
    bool useLaser = cfg_ && cfg_->frame_laser_on && (cfg_->frameSValue() > 0);
    int s = useLaser ? cfg_->frameSValue() : 0;
    int spd = cfg_->frame_speed;
    char cmd[96];

    if (!keepExisting) frameQueue_.clear();
    frameQueue_.push_back("G21 G90");
    // Rapid to start corner with laser strictly OFF
    snprintf(cmd, sizeof(cmd), "G0 X%.2f Y%.2f S0", frameBounds.minX, frameBounds.minY);
    frameQueue_.push_back(cmd);
    if (useLaser) {
      snprintf(cmd, sizeof(cmd), "M3 S%d", s);
      frameQueue_.push_back(cmd);
    } else {
      frameQueue_.push_back("M5");
    }
    snprintf(cmd, sizeof(cmd), "G1 X%.2f Y%.2f F%d S%d", frameBounds.maxX, frameBounds.minY, spd, s);
    frameQueue_.push_back(cmd);
    snprintf(cmd, sizeof(cmd), "G1 X%.2f Y%.2f F%d S%d", frameBounds.maxX, frameBounds.maxY, spd, s);
    frameQueue_.push_back(cmd);
    snprintf(cmd, sizeof(cmd), "G1 X%.2f Y%.2f F%d S%d", frameBounds.minX, frameBounds.maxY, spd, s);
    frameQueue_.push_back(cmd);
    snprintf(cmd, sizeof(cmd), "G1 X%.2f Y%.2f F%d S%d", frameBounds.minX, frameBounds.minY, spd, s);
    frameQueue_.push_back(cmd);
    frameQueue_.push_back("M5 S0");

    frameLapInFlight = true;
    frameWaitingOk_ = false;
    frameLapSentMs = millis();
  }

  void tickBoundsScan() {
    if (!boundsScanning || !boundsFile_) return;
    // Process only 2 KB per loop (~1ms) -> UI & touch stay 100% smooth even on 7 MB files!
    uint8_t buf[512];
    int budget = 2048;
    while (budget > 0 && boundsFile_.available() && boundsBytesRead_ < 1500000UL) {
      int r = boundsFile_.read(buf, min(budget, (int)sizeof(buf)));
      if (r <= 0) break;
      budget -= r;
      boundsBytesRead_ += r;
      for (int i = 0; i < r; i++) {
        char c = (char)buf[i];
        if (c == '\r') continue;
        if (c == '\n') {
          boundsLine_[boundsLineLen_] = '\0';
          if (boundsLineLen_ > 0) {
            parseBoundsLine(boundsLine_, bAbs_, bLaser_, bCurX_, bCurY_, bCurS_,
                            bHasBurn_, bMinX_, bMaxX_, bMinY_, bMaxY_,
                            bHasAny_, aMinX_, aMaxX_, aMinY_, aMaxY_);
          }
          boundsLineLen_ = 0;
        } else if (boundsLineLen_ < (int)sizeof(boundsLine_) - 1) {
          boundsLine_[boundsLineLen_++] = c;
        }
      }
    }

    if (!boundsFile_.available() || boundsBytesRead_ >= 1500000UL) {
      boundsFile_.close();
      boundsScanning = false;
      GcodeBounds out;
      if (bHasBurn_) {
        out.valid = true;
        out.minX = bMinX_; out.maxX = bMaxX_;
        out.minY = bMinY_; out.maxY = bMaxY_;
      } else if (bHasAny_) {
        out.valid = true;
        out.minX = aMinX_; out.maxX = aMaxX_;
        out.minY = aMinY_; out.maxY = aMaxY_;
      }
      if (out.valid) {
        startFrame(out, boundsPendingCont_);
      } else {
        pushConsole("[Frame] No XY bounds found", false, true);
      }
    }
  }

  void tickFraming() {
    tickBoundsScan();
    if (!framingActive) return;
    if (isPcBusy() || sdJobActive) {
      framingActive = false;
      frameLapInFlight = false;
      frameQueue_.clear();
      frameWaitingOk_ = false;
      return;
    }

    // Send 1 queued frame line per GRBL 'ok' -> ZERO 128-byte RX buffer overflow!
    if (!frameQueue_.empty()) {
      if (frameWaitingOk_) {
        if (millis() - frameLastSendMs_ > 6000) frameWaitingOk_ = false;
        return;
      }
      String cmd = frameQueue_.front();
      frameQueue_.erase(frameQueue_.begin());
      Serial2.print(cmd);
      Serial2.print('\n');
      frameWaitingOk_ = true;
      frameLastSendMs_ = millis();
      frameLapSentMs = millis();
      return;
    }

    // Wait for last line 'ok' and machine to finish moving (<Idle>)
    if (frameWaitingOk_) {
      if (millis() - frameLastSendMs_ > 6000) frameWaitingOk_ = false;
      return;
    }

    uint32_t elapsed = millis() - frameLapSentMs;
    if (state == "Alarm" || elapsed > 25000) {
      // Never get stuck forever if controller alarms or disconnects mid-frame!
      framingActive = false;
      framingContinuous = false;
      frameLapInFlight = false;
      frameQueue_.clear();
      frameWaitingOk_ = false;
      return;
    }
    if (frameLapInFlight && elapsed > 900 && state == "Idle") {
      frameLapInFlight = false;
      if (framingContinuous) {
        queueOneFrameLap(false);
      } else {
        framingActive = false;
      }
    }
  }

  void parseGrblBytes(const uint8_t* buf, int n) {
    for (int i = 0; i < n; ++i) {
      char c = (char)buf[i];
      if (c == '\r') continue;
      if (c == '\n') {
        if (rxAccum_.length() > 0) {
          handleGrblLine(rxAccum_);
          rxAccum_ = "";
        }
      } else if (rxAccum_.length() < 220) {
        rxAccum_ += c;
      }
    }
  }

  void handleGrblLine(const String& line) {
    lastRxLine = line;
    if (onRxLine) onRxLine(line);

    // Mark USB laser as genuinely connected ONLY on valid GRBL protocol replies!
    if ((line.startsWith("<") && line.endsWith(">")) ||
        line == "ok" || line.startsWith("Grbl") ||
        line.startsWith("[VER:") || line.startsWith("[OPT:") ||
        line.startsWith("[MSG:") || line.startsWith("error:") ||
        line.startsWith("ALARM:")) {
      lastRxMs = millis();
      laserConnected = true;
      usbConnecting = false;
    }

    if (line.startsWith("<") && line.endsWith(">")) {
      lastStatusLine = line;
      int bar1 = line.indexOf('|');
      if (bar1 > 1) {
        String st = line.substring(1, bar1);
        int colon = st.indexOf(':');
        if (colon > 0) st = st.substring(0, colon);
        state = st;
      }
      int wcoIdx = line.indexOf("WCO:");
      if (wcoIdx > 0) parseTriple(line, wcoIdx + 4, wcoX, wcoY, wcoZ);

      int wposIdx = line.indexOf("WPos:");
      if (wposIdx > 0) {
        parseTriple(line, wposIdx + 5, wx, wy, wz);
        mx = wx + wcoX;
        my = wy + wcoY;
      } else {
        int mposIdx = line.indexOf("MPos:");
        if (mposIdx > 0) {
          float mz = 0;
          parseTriple(line, mposIdx + 5, mx, my, mz);
          wx = mx - wcoX;
          wy = my - wcoY;
          wz = mz - wcoZ;
        }
      }
      int fsIdx = line.indexOf("FS:");
      if (fsIdx > 0) {
        int c1 = line.indexOf(',', fsIdx + 3);
        int end = line.indexOf('|', fsIdx + 3);
        if (end < 0) end = line.indexOf('>', fsIdx + 3);
        if (c1 > 0 && end > c1) {
          curF = line.substring(fsIdx + 3, c1).toInt();
          curS = line.substring(c1 + 1, end).toInt();
        }
      }
      int ovIdx = line.indexOf("Ov:");
      if (ovIdx > 0) {
        float of = 100, orp = 100, os = 100;
        parseTriple(line, ovIdx + 3, of, orp, os);
        ovFeed = (int)of;
        ovPower = (int)os;
      }
      return;
    }

    if (line.startsWith("$21=")) {
      hardLimitsOn = (line.substring(4).toInt() != 0);
    }

    if (line.startsWith("ALARM:")) {
      state = "Alarm";
    }

    // Push non-status responses (ok, error, [VER], [MSG], $xx=...) into TS1 Console
    if (!sdJobActive || line.startsWith("error:") || line.startsWith("[") || line.startsWith("ALARM:")) {
      pushConsole(line, false, line.startsWith("error:") || line.startsWith("ALARM:"));
    }

    if (framingActive) {
      if (line == "ok") {
        frameWaitingOk_ = false;
      } else if (line.startsWith("error:") || line.startsWith("ALARM:")) {
        // Abort framing immediately on GRBL error/alarm so UI modal never sticks!
        framingActive = false;
        framingContinuous = false;
        frameLapInFlight = false;
        frameQueue_.clear();
        frameWaitingOk_ = false;
        Serial2.print("M5\n");
      }
    }

    if (sdJobActive && (line == "ok" || line.startsWith("error:"))) {
      sdWaitingOk_ = false;
    }
  }

  static void parseTriple(const String& s, int start, float& a, float& b, float& c) {
    int end = s.indexOf('|', start);
    if (end < 0) end = s.indexOf('>', start);
    if (end < 0) end = s.length();
    String sub = s.substring(start, end);
    int c1 = sub.indexOf(',');
    int c2 = (c1 > 0) ? sub.indexOf(',', c1 + 1) : -1;
    if (c1 > 0 && c2 > c1) {
      a = sub.substring(0, c1).toFloat();
      b = sub.substring(c1 + 1, c2).toFloat();
      c = sub.substring(c2 + 1).toFloat();
    }
  }

  static void parseBoundsLine(const char* s, bool& isAbs, bool& laserOn,
                              float& curX, float& curY, float& curS,
                              bool& hasBurn, float& bMinX, float& bMaxX, float& bMinY, float& bMaxY,
                              bool& hasAny, float& aMinX, float& aMaxX, float& aMinY, float& aMaxY) {
    while (*s == ' ' || *s == '\t') s++;
    if (*s == '\0' || *s == ';' || *s == '(' || *s == '%') return;

    int gCode = -1;
    bool hasX = false, hasY = false, hasS = false;
    float xVal = 0, yVal = 0, sVal = curS;
    const char* p = s;
    while (*p && *p != ';' && *p != '(') {
      char ch = *p;
      if (ch >= 'a' && ch <= 'z') ch -= 32;
      if (ch == 'G' || ch == 'M' || ch == 'X' || ch == 'Y' || ch == 'S') {
        char* endp = nullptr;
        float v = strtof(p + 1, &endp);
        if (endp > p + 1) {
          if (ch == 'G') {
            int gi = (int)v;
            if (gi == 90) isAbs = true;
            else if (gi == 91) isAbs = false;
            else if (gi >= 0 && gi <= 3) gCode = gi;
          } else if (ch == 'M') {
            int mi = (int)v;
            if (mi == 3 || mi == 4) laserOn = true;
            else if (mi == 5 || mi == 2 || mi == 30) laserOn = false;
          } else if (ch == 'X') { xVal = v; hasX = true; }
            else if (ch == 'Y') { yVal = v; hasY = true; }
            else if (ch == 'S') { sVal = v; hasS = true; curS = v; }
          p = endp;
          continue;
        }
      }
      p++;
    }
    if (!hasX && !hasY) return;
    float px = curX, py = curY;
    float nx = hasX ? (isAbs ? xVal : curX + xVal) : curX;
    float ny = hasY ? (isAbs ? yVal : curY + yVal) : curY;
    curX = nx; curY = ny;

    hasAny = true;
    aMinX = min(aMinX, nx); aMaxX = max(aMaxX, nx);
    aMinY = min(aMinY, ny); aMaxY = max(aMaxY, ny);

    bool isBurn = (gCode != 0) && (laserOn || (hasS && sVal > 0.0f) || curS > 0.0f);
    if (isBurn) {
      hasBurn = true;
      bMinX = min(bMinX, min(px, nx)); bMaxX = max(bMaxX, max(px, nx));
      bMinY = min(bMinY, min(py, ny)); bMaxY = max(bMaxY, max(py, ny));
    }
  }

  void tickSdJob() {
    if (!sdJobActive || sdJobPaused || pcConnected) return;
    if (sdWaitingOk_) {
      if (millis() - sdLastSendMs_ > 15000) sdWaitingOk_ = false;
      return;
    }
    while (sdJobFile_.available()) {
      String line = sdJobFile_.readStringUntil('\n');
      sdJobPos = sdJobFile_.position();
      line.trim();
      int semi = line.indexOf(';');
      if (semi >= 0) line = line.substring(0, semi);
      line.trim();
      if (line.length() == 0 || line.startsWith("(") || line.startsWith("%")) continue;
      Serial2.print(line);
      Serial2.print('\n');
      sdJobSentLines++;
      sdWaitingOk_ = true;
      sdLastSendMs_ = millis();
      return;
    }
    sdJobActive = false;
    sdJobFile_.close();
    sendLine("M5", false);
    pushConsole("[SD Job Complete]", false, false);
  }
};
