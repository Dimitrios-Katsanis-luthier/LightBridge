#pragma once

#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <WebSocketsServer.h>
#include <SD.h>
#include <esp_heap_caps.h>
#include "board_pins.h"
#include "ft6336_touch.h"
#include "grbl_bridge.h"
#include "webui_gz.h"

class TS1WebPortal {
public:
  bool wifiDirty  = false;
  bool uiDirty    = false;
  bool themeDirty = false;
  bool langDirty  = false;

  void begin(TS1Config* config, GrblBridge* bridge, FT6336Touch* touch = nullptr, int resetReason = 0, uint8_t prevStage = 0) {
    cfg_ = config;
    bridge_ = bridge;
    touch_ = touch;
    resetReason_ = resetReason;
    prevStage_ = prevStage;

    // Queue non-status GRBL RX lines instead of calling blocking ws_.broadcastTXT() synchronously!
    // Periodic '<...>' status is already delivered via the 1Hz {"_st":...} push.
    bridge_->onRxLine = [this](const String& line) {
      if (ws_.connectedClients() == 0) return;
      if (line.startsWith("<") && line.endsWith(">")) return;
      if (wsTxQueue_.size() >= 24) wsTxQueue_.erase(wsTxQueue_.begin());
      wsTxQueue_.push_back(line);
    };

    ws_.begin();
    ws_.enableHeartbeat(15000, 3000, 2); // Auto-drop dead/sleeping browser tabs before write() stalls!
    ws_.onEvent([this](uint8_t num, WStype_t type, uint8_t* payload, size_t len) {
      if (type == WStype_CONNECTED) {
        wsClientCount_++;
        String stMsg = "{\"_st\":" + buildStatusJson() + "}";
        ws_.sendTXT(num, stMsg);
      } else if (type == WStype_DISCONNECTED) {
        if (wsClientCount_ > 0) wsClientCount_--;
      } else if (type == WStype_TEXT && len > 0) {
        String cmd((const char*)payload, len);
        cmd.trim();
        if (cmd.length() > 0) handleGrblOrEspCmd(cmd, false);
      }
    });

    // ---- Modern Self-Contained TS1 WebUI (Light & Slate-Grey Dark) ----
    server_.on("/", HTTP_GET, [this]() { serveModernWebUi(); });
    server_.on("/index.html", HTTP_GET, [this]() { serveModernWebUi(); });
    server_.on("/login", HTTP_GET, [this]() {
      server_.send(200, "application/json", "{\"status\":\"Ok\",\"authentication_lvl\":\"admin\"}");
    });

    // ---- Compatibility ESP3D / Upload Endpoints ----
    server_.on("/command", HTTP_GET, [this]() { handleEspCommand(false); });
    server_.on("/command_silent", HTTP_GET, [this]() { handleEspCommand(true); });
    server_.on("/upload", HTTP_GET, [this]() { handleSdUploadGet(); });
    server_.on("/upload", HTTP_POST,
      [this]() { handleSdUploadGet(); },
      [this]() { handleSdUploadData(); }
    );

    // ---- Modern WebUI REST API Endpoints ----
    server_.on("/api/status", HTTP_GET, [this]() { handleApiStatus(); });
    server_.on("/api/config", HTTP_POST, [this]() { handleApiConfig(); });
    server_.on("/api/cmd", HTTP_POST, [this]() {
      if (server_.hasArg("cmd")) {
        handleGrblOrEspCmd(server_.arg("cmd"), false);
      }
      server_.send(200, "application/json", "{\"ok\":true}");
    });
    server_.on("/api/goto", HTTP_POST, [this]() {
      float x = server_.hasArg("x") ? server_.arg("x").toFloat() : bridge_->wx;
      float y = server_.hasArg("y") ? server_.arg("y").toFloat() : bridge_->wy;
      bridge_->sendGoTo(x, y);
      server_.send(200, "application/json", "{\"ok\":true}");
    });
    server_.on("/api/focus", HTTP_POST, [this]() {
      bool on = server_.hasArg("on") && server_.arg("on") == "1";
      bridge_->setFocusLaser(on, true);
      uiDirty = true;
      server_.send(200, "application/json", "{\"ok\":true}");
    });
    server_.on("/api/stop", HTTP_POST, [this]() {
      bridge_->emergencyStop();
      uiDirty = true;
      server_.send(200, "application/json", "{\"ok\":true}");
    });
    server_.on("/api/usb/reconnect", HTTP_POST, [this]() {
      bridge_->reconnectUsbLaser();
      uiDirty = true;
      server_.send(200, "application/json", "{\"ok\":true}");
    });
    server_.on("/api/frame", HTTP_POST, [this]() {
      String act = server_.arg("action");
      bool ok = true;
      if (act == "stop") {
        bridge_->stopFrame(true);
      } else {
        bool cont = server_.hasArg("cont") ? (server_.arg("cont") == "1") : cfg_->continuous_frame;
        String path = server_.arg("path");
        if (path.length() > 0) {
          ok = bridge_->startFrameFile(path, cont);
        } else if (bridge_->frameBounds.valid) {
          bridge_->startFrame(bridge_->frameBounds, cont);
        } else {
          ok = false;
        }
      }
      uiDirty = true;
      server_.send(200, "application/json", ok ? "{\"ok\":true}" : "{\"ok\":false}");
    });
    server_.on("/api/override", HTTP_POST, [this]() {
      if (server_.hasArg("pwr")) bridge_->setPowerOverride(server_.arg("pwr").toInt());
      if (server_.hasArg("spd")) bridge_->setFeedOverride(server_.arg("spd").toInt());
      uiDirty = true;
      server_.send(200, "application/json", "{\"ok\":true}");
    });
    server_.on("/api/sd/list", HTTP_GET, [this]() { handleApiSdList(); });
    server_.on("/api/sd/run", HTTP_POST, [this]() {
      bool ok = false;
      if (server_.hasArg("path")) ok = bridge_->startSdJob(server_.arg("path"));
      uiDirty = true;
      server_.send(200, "application/json", ok ? "{\"ok\":true}" : "{\"ok\":false}");
    });
    server_.on("/api/sd/pause", HTTP_POST, [this]() {
      bool pause = !server_.hasArg("paused") || (server_.arg("paused") == "1");
      if (pause) bridge_->pauseSdJob();
      else       bridge_->resumeSdJob();
      uiDirty = true;
      server_.send(200, "application/json", "{\"ok\":true}");
    });
    server_.on("/api/sd/delete", HTTP_POST, [this]() {
      bool ok = false;
      if (server_.hasArg("path")) ok = bridge_->deleteSdFile(server_.arg("path"));
      uiDirty = true;
      server_.send(200, "application/json", ok ? "{\"ok\":true}" : "{\"ok\":false}");
    });
    server_.on("/api/wifi/scan", HTTP_GET, [this]() { handleApiWifiScan(); });
    server_.on("/api/wifi/save", HTTP_POST, [this]() {
      if (server_.hasArg("ssid")) {
        cfg_->wifi_ssid = server_.arg("ssid");
        cfg_->wifi_ssid.trim();
      }
      if (server_.hasArg("pass")) {
        String p = server_.arg("pass");
        if (p.length() > 0) cfg_->wifi_pass = p; // Empty keeps existing saved password
      }
      if (server_.hasArg("ap")) {
        cfg_->ap_enabled = (server_.arg("ap") == "1");
      }
      if (server_.hasArg("ap_name")) {
        String n = server_.arg("ap_name");
        n.trim();
        if (n.length() > 0) {
          if (n.length() > 31) n = n.substring(0, 31);
          cfg_->ap_name = n;
        }
      }
      cfg_->save();
      wifiDirty = true;
      uiDirty = true;
      server_.send(200, "application/json", "{\"ok\":true}");
    });

    server_.onNotFound([this]() {
      if (server_.uri().startsWith("/api/")) {
        server_.send(404, "application/json", "{\"error\":\"not found\"}");
      } else {
        serveModernWebUi();
      }
    });

    server_.enableDelay(false); // Disable Nagle delay on HTTP responses for instant API latency
    server_.begin();
  }

  void tickHttp() {
    server_.handleClient();
  }

  void tickWs() {
    ws_.loop();
    uint32_t now = millis();
    if (ws_.connectedClients() == 0) {
      wsTxQueue_.clear();
      return;
    }
    // Coalesce queued GRBL lines into 1 frame every >=120ms (never flood lwIP on $$ bursts!)
    if (!wsTxQueue_.empty() && (now - lastWsLineMs_ >= 120)) {
      lastWsLineMs_ = now;
      String batch;
      batch.reserve(320);
      int count = 0;
      while (!wsTxQueue_.empty() && count < 8 && batch.length() < 280) {
        if (count > 0) batch += '\n';
        batch += wsTxQueue_.front();
        wsTxQueue_.erase(wsTxQueue_.begin());
        count++;
      }
      batch += '\n';
      ws_.broadcastTXT(batch);
    }
    // Push live status JSON over the existing WebSocket :81 every 1s -> ZERO HTTP socket churn!
    if (now - lastWsPushMs_ >= 1000) {
      lastWsPushMs_ = now;
      String msg = "{\"_st\":" + buildStatusJson() + "}";
      ws_.broadcastTXT(msg);
    }
  }

  void tick() {
    tickHttp();
    tickWs();
  }

private:
  WebServer server_{80};
  WebSocketsServer ws_{WS_PORT};
  TS1Config* cfg_ = nullptr;
  GrblBridge* bridge_ = nullptr;
  FT6336Touch* touch_ = nullptr;
  int resetReason_ = 0;
  uint8_t prevStage_ = 0;
  uint8_t wsClientCount_ = 0;
  uint32_t lastWsPushMs_ = 0;
  uint32_t lastWsLineMs_ = 0;
  std::vector<String> wsTxQueue_;
  File uploadFile_;

  static String jsonEsc(const String& s) {
    String out;
    out.reserve(s.length() + 8);
    for (size_t i = 0; i < s.length(); ++i) {
      char c = s[i];
      if (c == '"' || c == '\\') { out += '\\'; out += c; }
      else if (c >= 32) out += c;
    }
    return out;
  }

  String currentIpStr() const {
    if (WiFi.status() == WL_CONNECTED) return WiFi.localIP().toString();
    return WiFi.softAPIP().toString();
  }

  void serveModernWebUi() {
    server_.sendHeader("Content-Encoding", "gzip");
    server_.sendHeader("Cache-Control", "no-cache");
    server_.send_P(200, "text/html", (const char*)MODERN_WEBUI_GZ, MODERN_WEBUI_GZ_LEN);
  }

  String handleGrblOrEspCmd(const String& rawCmd, bool silent) {
    String cmd = rawCmd;
    cmd.trim();
    if (cmd.startsWith("[ESP800]")) {
      String ip = currentIpStr();
      return "FW version:" + String(FW_VERSION) + " # FW target:grbl-embedded # FW HW:Direct SD # primary sd:/sd # secondary sd:none # authentication:no # webcommunication: Sync: 81:" + ip + " # hostname:sculpfun-ts1 # axis:2";
    }
    if (cmd.startsWith("[ESP420]")) {
      String out;
      out += "Board Version: Sculpfun TS1 V1.1\n";
      out += "Firmware: LightBridge TS1 v" + String(FW_VERSION) + "\n";
      out += "Free memory: " + String(ESP.getFreeHeap() / 1024) + " KB\n";
      out += "IP: " + currentIpStr() + "\n";
      out += "Native TCP: 23 / Bridge: 8080\n";
      return out;
    }
    if (cmd.startsWith("[ESP444]RESTART")) {
      server_.send(200, "text/plain", "ok");
      delay(120);
      ESP.restart();
      return "ok";
    }
    if (cmd.startsWith("[ESP220]")) {
      String path = cmd.substring(8);
      path.trim();
      if (!path.startsWith("/")) path = "/" + path;
      bridge_->startSdJob(path);
      uiDirty = true;
      return "ok";
    }
    if (cmd.length() == 1 && (uint8_t)cmd[0] == 0x18) {
      bridge_->emergencyStop();
    } else if (cmd.length() > 0) {
      bridge_->sendConsoleCmd(cmd);
    }
    return silent ? "" : "ok\n";
  }

  void handleEspCommand(bool silent) {
    String cmd = "";
    if (server_.hasArg("plain")) cmd = server_.arg("plain");
    else if (server_.hasArg("commandText")) cmd = server_.arg("commandText");
    String res = handleGrblOrEspCmd(cmd, silent);
    server_.send(200, "text/plain", res);
  }

  void handleSdUploadGet() {
    String path = server_.hasArg("path") ? server_.arg("path") : "/";
    if (!path.startsWith("/")) path = "/" + path;
    String action = server_.arg("action");
    String fname  = server_.arg("filename");
    if (action == "delete" && fname.length() > 0 && bridge_->sdReady) {
      String full = (path.endsWith("/") ? path : path + "/") + fname;
      SD.remove(full);
    }
    bridge_->refreshSdFiles(path);
    uint64_t filesBytes = 0;
    String j = "{\"files\":[";
    for (size_t i = 0; i < bridge_->sdFiles.size(); i++) {
      if (i > 0) j += ",";
      const auto& f = bridge_->sdFiles[i];
      filesBytes += f.size;
      String sz = String(max(1UL, (unsigned long)((f.size + 512) / 1024))) + " KB";
      j += "{\"name\":\"" + jsonEsc(f.name) + "\",\"size\":\"" + sz + "\"}";
    }
    // Never call SD.usedBytes() — walking a 32GB FAT32 table over SPI blocks for 25+ seconds!
    uint64_t totalMb = bridge_->sdReady ? (SD.cardSize() / (1024ULL * 1024ULL)) : 0;
    uint64_t usedMb  = (filesBytes + 1048575ULL) / (1024ULL * 1024ULL);
    j += "],\"total\":\"" + String((unsigned long)totalMb) + " MB\",\"used\":\"" + String((unsigned long)usedMb) + " MB\",\"status\":\"" + (bridge_->sdReady ? "Ok" : "No SD card") + "\"}";
    server_.send(200, "application/json", j);
  }

  void handleSdUploadData() {
    HTTPUpload& up = server_.upload();
    if (!bridge_->sdReady) return;
    if (up.status == UPLOAD_FILE_START) {
      String name = up.filename;
      if (!name.startsWith("/")) name = "/" + name;
      uploadFile_ = SD.open(name, FILE_WRITE);
    } else if (up.status == UPLOAD_FILE_WRITE) {
      if (uploadFile_) uploadFile_.write(up.buf, up.currentSize);
    } else if (up.status == UPLOAD_FILE_END) {
      if (uploadFile_) uploadFile_.close();
      bridge_->refreshSdFiles("/");
      uiDirty = true;
    }
  }

  String buildStatusJson() const {
    String ip   = (WiFi.status() == WL_CONNECTED) ? WiFi.localIP().toString() : "";
    String apIp = WiFi.softAPIP().toString();
    String j;
    j.reserve(640);
    j += "{";
    j += "\"fw\":\"" + String(FW_VERSION) + "\",";
    j += "\"uptime\":" + String(millis() / 1000UL) + ",";
    j += "\"rst_reason\":" + String(resetReason_) + ",";
    j += "\"prev_stage\":" + String((unsigned)prevStage_) + ",";
    j += "\"heap_kb\":" + String((unsigned)(ESP.getFreeHeap() / 1024)) + ",";
    j += "\"dma_kb\":" + String((unsigned)(heap_caps_get_free_size(MALLOC_CAP_DMA) / 1024)) + ",";
    j += "\"rssi\":" + String(WiFi.RSSI()) + ",";
    j += "\"rx_bytes\":" + String((unsigned long)bridge_->rxBytesTotal) + ",";
    j += "\"laser_conn\":" + String(bridge_->laserConnected ? "true" : "false") + ",";
    j += "\"touch_errs\":" + String((unsigned long)(touch_ ? touch_->totalErrors() : 0)) + ",";
    j += "\"state\":\"" + jsonEsc(bridge_->state) + "\",";
    j += "\"wx\":" + String(bridge_->wx, 2) + ",\"wy\":" + String(bridge_->wy, 2) + ",\"wz\":" + String(bridge_->wz, 2) + ",";
    j += "\"mx\":" + String(bridge_->mx, 2) + ",\"my\":" + String(bridge_->my, 2) + ",";
    j += "\"focus\":" + String((bridge_->laserFocusOn || cfg_->frame_laser_on) ? "true" : "false") + ",";
    j += "\"flaser\":" + String(cfg_->frame_laser_on ? "true" : "false") + ",";
    j += "\"pc_connected\":" + String(bridge_->pcConnected ? "true" : "false") + ",";
    j += "\"pc_busy\":" + String(bridge_->isPcBusy() ? "true" : "false") + ",";
    j += "\"air\":" + String(bridge_->airAssistOn ? "true" : "false") + ",";
    j += "\"framing\":" + String((bridge_->framingActive || bridge_->boundsScanning) ? "true" : "false") + ",";
    j += "\"cframe\":" + String(cfg_->continuous_frame ? "true" : "false") + ",";
    j += "\"fpwr\":" + String(cfg_->frame_power_pct, 1) + ",";
    j += "\"s_max\":" + String(cfg_->s_max) + ",";
    j += "\"bl\":" + String(cfg_->brightness_pct) + ",";
    j += "\"dark\":" + String(cfg_->dark_mode ? "true" : "false") + ",";
    j += "\"beep\":" + String(cfg_->beep_enabled ? "true" : "false") + ",";
    j += "\"lang\":\"" + jsonEsc(cfg_->lang) + "\",";
    j += "\"ssid\":\"" + jsonEsc(cfg_->wifi_ssid) + "\",";
    j += "\"ap\":" + String(cfg_->ap_enabled ? "true" : "false") + ",";
    j += "\"ap_name\":\"" + jsonEsc(cfg_->ap_name) + "\",";
    j += "\"ip\":\"" + ip + "\",\"ap_ip\":\"" + apIp + "\",";
    j += "\"job_active\":" + String(bridge_->sdJobActive ? "true" : "false") + ",";
    j += "\"job_paused\":" + String(bridge_->sdJobPaused ? "true" : "false") + ",";
    j += "\"job_name\":\"" + jsonEsc(bridge_->sdJobName) + "\",";
    j += "\"job_pct\":" + String(bridge_->sdJobProgressPct()) + ",";
    j += "\"job_time\":\"" + bridge_->sdJobTimeStr() + "\",";
    j += "\"job_rem\":\"" + bridge_->sdJobRemainingStr() + "\",";
    j += "\"job_f\":" + String(bridge_->curF) + ",";
    j += "\"job_s\":" + String(bridge_->curS) + ",";
    j += "\"ov_pwr\":" + String(bridge_->ovPower) + ",";
    j += "\"ov_spd\":" + String(bridge_->ovFeed);
    j += "}";
    return j;
  }

  void handleApiStatus() {
    server_.send(200, "application/json", buildStatusJson());
  }

  void handleApiConfig() {
    if (server_.hasArg("fpwr")) {
      cfg_->frame_power_pct = constrain(server_.arg("fpwr").toFloat(), 0.0f, 5.0f);
      bridge_->updateFocusLaserPower();
    }
    if (server_.hasArg("cframe")) {
      cfg_->continuous_frame = (server_.arg("cframe") == "1");
      if (!cfg_->continuous_frame && bridge_->framingActive) {
        bridge_->framingContinuous = false;
      }
    }
    if (server_.hasArg("bl")) {
      cfg_->brightness_pct = (uint8_t)constrain(server_.arg("bl").toInt(), 15, 100);
      ts1SetBrightness(cfg_->brightness_pct);
    }
    if (server_.hasArg("smax")) {
      int sm = server_.arg("smax").toInt();
      if (sm == 255 || sm == 1000) cfg_->s_max = sm;
    }
    if (server_.hasArg("beep")) {
      cfg_->beep_enabled = (server_.arg("beep") == "1");
    }
    if (server_.hasArg("dark")) {
      bool dm = (server_.arg("dark") == "1");
      if (dm != cfg_->dark_mode) {
        cfg_->dark_mode = dm;
        themeDirty = true;
      }
    }
    if (server_.hasArg("lang")) {
      String nl = server_.arg("lang");
      if (nl != cfg_->lang) {
        cfg_->lang = nl;
        langDirty = true;
      }
    }
    cfg_->save();
    uiDirty = true;
    server_.send(200, "application/json", "{\"ok\":true}");
  }

  void handleApiSdList() {
    bridge_->refreshSdFiles("/");
    uint64_t filesBytes = 0;
    for (const auto& f : bridge_->sdFiles) filesBytes += f.size;
    // Instant SD.cardSize() (<1ms) — NEVER call SD.usedBytes() which hangs FAT32!
    uint64_t totalMb = bridge_->sdReady ? (SD.cardSize() / (1024ULL * 1024ULL)) : 0;
    uint64_t usedMb  = (filesBytes + 1048575ULL) / (1024ULL * 1024ULL);
    String j = "{\"total_mb\":" + String((unsigned long)totalMb) + ",\"used_mb\":" + String((unsigned long)usedMb) + ",\"files\":[";
    for (size_t i = 0; i < bridge_->sdFiles.size(); i++) {
      if (i > 0) j += ",";
      const auto& f = bridge_->sdFiles[i];
      j += "{\"name\":\"" + jsonEsc(f.name) + "\",\"path\":\"" + jsonEsc(f.path) + "\",\"size\":" + String(f.size) + ",\"dir\":false}";
    }
    j += "]}";
    server_.send(200, "application/json", j);
  }

  void handleApiWifiScan() {
    int n = WiFi.scanNetworks();
    String j = "{\"nets\":[";
    for (int i = 0; i < n && i < 16; i++) {
      if (i > 0) j += ",";
      j += "{\"ssid\":\"" + jsonEsc(WiFi.SSID(i)) + "\",\"rssi\":" + String(WiFi.RSSI(i)) + "}";
    }
    j += "]}";
    WiFi.scanDelete();
    server_.send(200, "application/json", j);
  }
};
