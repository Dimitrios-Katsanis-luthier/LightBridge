#pragma once

#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include <WebSocketsServer.h>
#include <SD.h>
#include <esp_heap_caps.h>
#include <esp_task_wdt.h>
#include <vector>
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

    // Queue GRBL RX lines instead of calling blocking ws_.broadcastTXT() synchronously!
    // Modern WebUI clients receive 1Hz {"_st":...}; non-WebUI clients (e.g. Sculpfun Android app)
    // receive native GRBL <Idle|WPos:...|FS:f,s> status lines cleanly!
    bridge_->onRxLine = [this](const String& line) {
      if (wsActiveMask_ == 0) return;
      if (line.startsWith("<") && line.endsWith(">")) {
        if (hasLegacyWsClients()) {
          wsPendingStatus_ = line;
        }
        return;
      }
      if (wsTxQueue_.size() >= 24) wsTxQueue_.erase(wsTxQueue_.begin());
      wsTxQueue_.push_back(line);
    };

    // Intercept local TS1 commands arriving over TCP :8080 / :23 (Sculpfun Android app & stock protocol!)
    bridge_->onTcpEvent = [this](const String& ev, uint16_t port) {
      recordDebug(port == DIRECT_TCP_PORT ? "TCP23" : "TCP8080", ev);
    };
    bridge_->onTcpLocalCmd = [this](const String& cmd, uint16_t port) -> String {
      (void)port;
      if (cmd == "$I") return buildTs1InfoResponse();
      if (cmd.startsWith("[ESP") || cmd.startsWith("$SD/")) {
        return handleGrblOrEspCmd(cmd, false, true);
      }
      return ""; // Normal GRBL $ commands ($$, $H, $X, $J=..., $21=...) pass straight to laser!
    };

    ws_.begin();
    ws_.enableHeartbeat(15000, 3000, 2); // Auto-drop dead/sleeping tabs before write() stalls!
    ws_.onEvent([this](uint8_t num, WStype_t type, uint8_t* payload, size_t len) {
      if (type == WStype_CONNECTED) {
        if (num < 16) {
          wsActiveMask_ |= (uint16_t)(1U << num);
          wsWebUiMask_  &= (uint16_t)~(1U << num);
        }
        // Stock Grbl_ESP32 / ESP3D WebSocket handshake (expected by Sculpfun Android app!)
        String curMsg = "CURRENT_ID:" + String(num) + "\n";
        String actMsg = "ACTIVE_ID:"  + String(num) + "\n";
        ws_.sendTXT(num, curMsg);
        ws_.sendTXT(num, actMsg);
      } else if (type == WStype_DISCONNECTED) {
        if (num < 16) {
          wsActiveMask_ &= (uint16_t)~(1U << num);
          wsWebUiMask_  &= (uint16_t)~(1U << num);
        }
      } else if (type == WStype_TEXT && len > 0) {
        String cmd((const char*)payload, len);
        cmd.trim();
        if (cmd.length() == 0) return;
        if (cmd == "LB_WEBUI") {
          if (num < 16) wsWebUiMask_ |= (uint16_t)(1U << num);
          String stMsg = "{\"_st\":" + buildStatusJson() + "}";
          ws_.sendTXT(num, stMsg);
          return;
        }
        if (cmd.startsWith("PING:")) {
          ws_.sendTXT(num, cmd);
          return;
        }
        recordDebug("WS", cmd);
        bool isWebUi = (num < 16) && ((wsWebUiMask_ & (1U << num)) != 0);
        String res = handleGrblOrEspCmd(cmd, false, !isWebUi);
        if (res.length() > 0 && !isWebUi) {
          ws_.sendTXT(num, res);
        }
      }
    });

    // ---- Modern Self-Contained TS1 WebUI (Light & Slate-Grey Dark) ----
    server_.on("/", HTTP_GET, [this]() { serveModernWebUi(); });
    server_.on("/index.html", HTTP_GET, [this]() { serveModernWebUi(); });
    server_.on("/login", HTTP_GET, [this]() {
      recordDebug("GET", "/login");
      server_.send(200, "application/json", "{\"status\":\"Ok\",\"authentication_lvl\":\"admin\"}");
    });

    // ---- Stock Grbl_ESP32 / Sculpfun TS1 App Compatibility Endpoints ----
    server_.on("/command", HTTP_GET, [this]() { handleEspCommand(false); });
    server_.on("/command", HTTP_POST, [this]() { handleEspCommand(false); });
    server_.on("/command_silent", HTTP_GET, [this]() { handleEspCommand(true); });
    server_.on("/command_silent", HTTP_POST, [this]() { handleEspCommand(true); });
    server_.on("/upload", HTTP_GET, [this]() { handleSdUploadGet("/upload"); });
    server_.on("/upload", HTTP_POST,
      [this]() { handleSdUploadGet("/upload"); },
      [this]() { handleSdUploadData(); }
    );
    server_.on("/files", HTTP_GET, [this]() { handleSdUploadGet("/files"); });
    server_.on("/files", HTTP_POST,
      [this]() { handleSdUploadGet("/files"); },
      [this]() { handleSdUploadData(); }
    );

    // ---- Modern WebUI REST API Endpoints ----
    server_.on("/api/status", HTTP_GET, [this]() { handleApiStatus(); });
    server_.on("/api/debug/http", HTTP_GET, [this]() { handleApiDebugHttp(); });
    server_.on("/api/config", HTTP_POST, [this]() { handleApiConfig(); });
    server_.on("/api/cmd", HTTP_POST, [this]() {
      if (server_.hasArg("cmd")) {
        handleGrblOrEspCmd(server_.arg("cmd"), false, false);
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
    server_.on("/api/sd/chunk", HTTP_GET, [this]() { handleApiSdChunk(); });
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
      String uri = server_.uri();
      recordDebug("404", uri);
      // WDT-safe streaming of real SD files for stock /SD/<filename> or /sd/<filename> requests!
      if (bridge_->sdReady && (uri.startsWith("/SD/") || uri.startsWith("/sd/"))) {
        String sdPath = urlDecode(uri.substring(3));
        if (!sdPath.startsWith("/")) sdPath = "/" + sdPath;
        if (SD.exists(sdPath)) {
          File f = SD.open(sdPath, FILE_READ);
          if (f && !f.isDirectory()) {
            size_t totalLen = f.size();
            server_.setContentLength(totalLen);
            server_.send(200, "application/octet-stream", "");
            WiFiClient client = server_.client();
            uint8_t buf[1024];
            uint32_t lastWriteMs = millis();
            while (f.available() && client.connected()) {
              esp_task_wdt_reset();
              size_t r = f.read(buf, sizeof(buf));
              if (r == 0) break;
              size_t w = client.write(buf, r);
              if (w == 0) {
                if (millis() - lastWriteMs > 3000) break; // Abort cleanly if client stalls!
                delay(5);
              } else {
                lastWriteMs = millis();
              }
            }
            f.close();
            return;
          }
          if (f) f.close();
        }
        server_.send(404, "text/plain", "cannot find " + sdPath);
        return;
      }
      if (uri.startsWith("/api/")) {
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
    if (wsActiveMask_ == 0) {
      wsTxQueue_.clear();
      wsPendingStatus_ = "";
      return;
    }
    // 1. Coalesce queued non-status GRBL lines into 1 frame every >=120ms (never flood lwIP!)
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
    // 2. Deliver live <Idle|WPos:...|FS:f,s> status ONLY to legacy/app WS clients (max 3 Hz)
    if (wsPendingStatus_.length() > 0 && hasLegacyWsClients() && (now - lastWsLegacyStatMs_ >= 350)) {
      lastWsLegacyStatMs_ = now;
      String stLine = wsPendingStatus_ + "\n";
      wsPendingStatus_ = "";
      for (uint8_t i = 0; i < 16; ++i) {
        if ((wsActiveMask_ & (1U << i)) && !(wsWebUiMask_ & (1U << i))) {
          ws_.sendTXT(i, stLine);
        }
      }
    }
    // 3. Push 1 Hz {"_st":...} JSON ONLY to Modern WebUI clients (zero noise to Sculpfun Android app!)
    if (wsWebUiMask_ != 0 && (now - lastWsPushMs_ >= 1000)) {
      lastWsPushMs_ = now;
      String msg = "{\"_st\":" + buildStatusJson() + "}";
      for (uint8_t i = 0; i < 16; ++i) {
        if ((wsActiveMask_ & (1U << i)) && (wsWebUiMask_ & (1U << i))) {
          ws_.sendTXT(i, msg);
        }
      }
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
  uint16_t wsActiveMask_ = 0;
  uint16_t wsWebUiMask_  = 0;
  uint32_t lastWsPushMs_ = 0;
  uint32_t lastWsLineMs_ = 0;
  uint32_t lastWsLegacyStatMs_ = 0;
  String wsPendingStatus_;
  std::vector<String> wsTxQueue_;
  std::vector<String> debugHttp_;
  File uploadFile_;

  bool hasLegacyWsClients() const {
    return (wsActiveMask_ & (uint16_t)~wsWebUiMask_) != 0;
  }

  void recordDebug(const char* kind, const String& detail) {
    if (debugHttp_.size() >= 18) debugHttp_.erase(debugHttp_.begin());
    debugHttp_.push_back(String(millis() / 1000UL) + "s " + String(kind) + " " + detail);
  }

  static String urlDecode(const String& s) {
    String out;
    out.reserve(s.length());
    for (size_t i = 0; i < s.length(); ++i) {
      char c = s[i];
      if (c == '%' && i + 2 < s.length()) {
        auto hex = [](char h) -> int {
          if (h >= '0' && h <= '9') return h - '0';
          if (h >= 'a' && h <= 'f') return 10 + (h - 'a');
          if (h >= 'A' && h <= 'F') return 10 + (h - 'A');
          return -1;
        };
        int hi = hex(s[i + 1]), lo = hex(s[i + 2]);
        if (hi >= 0 && lo >= 0) {
          out += (char)((hi << 4) | lo);
          i += 2;
          continue;
        }
      } else if (c == '+') {
        out += ' ';
        continue;
      }
      out += c;
    }
    return out;
  }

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

  static String fmtBytes(uint64_t b) {
    char buf[32];
    if (b >= 1073741824ULL) snprintf(buf, sizeof(buf), "%.2f GB", (double)b / 1073741824.0);
    else if (b >= 1048576ULL) snprintf(buf, sizeof(buf), "%.2f MB", (double)b / 1048576.0);
    else if (b >= 1024ULL) snprintf(buf, sizeof(buf), "%.2f KB", (double)b / 1024.0);
    else snprintf(buf, sizeof(buf), "%lu B", (unsigned long)b);
    return String(buf);
  }

  String currentIpStr() const {
    if (WiFi.status() == WL_CONNECTED) return WiFi.localIP().toString();
    return WiFi.softAPIP().toString();
  }

  String dashMacStr() const {
    String mac = WiFi.macAddress();
    mac.replace(':', '-');
    return mac;
  }

  // Exact stock TS1 $I response so the Sculpfun Android app identifies this device as "Sculpfun TS1" (shows main_laser_pic_ts1!)
  String buildTs1InfoResponse() const {
    String out;
    out.reserve(280);
    out += "[VER:" + String(STOCK_REF_VERSION) + "]\r\n";
    out += "[VER:1.1h.2024100701:]\r\n";
    out += "[OPT:VPH,63,512]\r\n";
    out += "[MSG:Using machine:Sculpfun TS1]\r\n";
    if (WiFi.status() == WL_CONNECTED) {
      out += "[MSG:Mode=STA:SSID=" + cfg_->wifi_ssid + ":Status=Connected:IP=" + WiFi.localIP().toString() + ":MAC=" + dashMacStr() + "]\r\n";
    } else {
      out += "[MSG:Mode=AP:SSDI=" + cfg_->ap_name + ":IP=" + WiFi.softAPIP().toString() + ":MAC=" + dashMacStr() + "]\r\n";
    }
    out += "ok\r\n";
    return out;
  }

  void serveModernWebUi() {
    server_.sendHeader("Content-Encoding", "gzip");
    server_.sendHeader("Cache-Control", "no-cache");
    server_.send_P(200, "text/html", (const char*)MODERN_WEBUI_GZ, MODERN_WEBUI_GZ_LEN);
  }

  String handleGrblOrEspCmd(const String& rawCmd, bool silent, bool isLegacyClient = true) {
    String cmd = rawCmd;
    cmd.trim();
    if (cmd.length() == 0) return "";

    if (cmd.startsWith("[ESP800]")) {
      String ip = currentIpStr();
      return "FW version:" + String(STOCK_REF_VERSION) + " (2024100701) # FW target:grbl-embedded  # FW HW:Direct SD  # primary sd:/sd # secondary sd:none # authentication:no # webcommunication: Sync: 81:" + ip + " # hostname:SCULPFUN_TS1 # axis:2\n";
    }
    if (cmd.startsWith("[ESP420]")) {
      String out;
      out.reserve(320);
      out += "CPU Frequency: 240Mhz\n";
      out += "Free memory: " + String(ESP.getFreeHeap() / 1024) + " KB\n";
      out += "Board Version: Sculpfun TS1 V1.1\n";
      out += "Firmware: LightBridge TS1 v" + String(FW_VERSION) + "\n";
      out += "Web port: 80\n";
      out += "Data port: " + String(BRIDGE_PORT) + "\n";
      out += "Hostname: SCULPFUN_TS1\n";
      out += "Current WiFi Mode: " + String(WiFi.status() == WL_CONNECTED ? "STA" : "AP") + "\n";
      out += "IP: " + currentIpStr() + "\n";
      out += "FW version: " + String(STOCK_REF_VERSION) + " (ESP32)\n";
      return out;
    }
    if (cmd.startsWith("[ESP111]")) {
      return currentIpStr() + "\n";
    }
    if (cmd.startsWith("[ESP200]") || cmd.equalsIgnoreCase("$SD/Status")) {
      return bridge_->sdReady ? "SD card detected\nok\n" : "No SD card\nok\n";
    }
    if (cmd.startsWith("[ESP210]") || cmd.equalsIgnoreCase("$SD/List")) {
      if (!bridge_->sdReady) return "No SD Card\r\n";
      bridge_->refreshSdFiles("/");
      uint64_t usedBytes = 0;
      String out;
      out.reserve(512);
      for (const auto& f : bridge_->sdFiles) {
        usedBytes += f.size;
        out += "[FILE:" + f.path + "|SIZE:" + String(f.size) + "]\r\n";
      }
      uint64_t totalBytes = SD.cardSize();
      uint64_t freeBytes  = (totalBytes > usedBytes) ? (totalBytes - usedBytes) : 0;
      out += "[SD Free:" + fmtBytes(freeBytes) + " Used:" + fmtBytes(usedBytes) + " Total:" + fmtBytes(totalBytes) + "]\r\n";
      out += "ok\r\n";
      return out;
    }
    if (cmd.startsWith("[ESP215]") || cmd.startsWith("$SD/Delete=")) {
      String path = cmd.startsWith("[ESP215]") ? cmd.substring(8) : cmd.substring(11);
      path.trim();
      if (!path.startsWith("/")) path = "/" + path;
      bool ok = bridge_->deleteSdFile(path);
      uiDirty = true;
      return ok ? "ok\n" : ("Error deleting: " + path + "\n");
    }
    if (cmd.startsWith("[ESP220]") || cmd.startsWith("$SD/Run=")) {
      String path = cmd.startsWith("[ESP220]") ? cmd.substring(8) : cmd.substring(8);
      path.trim();
      if (!path.startsWith("/")) path = "/" + path;
      bool ok = bridge_->startSdJob(path);
      uiDirty = true;
      return ok ? "ok\n" : "Failed to open file for reading\n";
    }
    if (cmd.startsWith("[ESP801]") || cmd.startsWith("$SD/Frame=")) {
      String path = cmd.startsWith("[ESP801]") ? cmd.substring(8) : cmd.substring(10);
      path.trim();
      if (!path.startsWith("/")) path = "/" + path;
      bool ok = bridge_->startFrameFile(path, false);
      uiDirty = true;
      return ok ? "ok\n" : "Failed to open file for reading\n";
    }
    if (cmd.startsWith("[ESP400]")) {
      return "{\"EEPROM\":[]}\n";
    }
    if (cmd.startsWith("[ESP410]")) {
      int n = WiFi.scanNetworks();
      String j = "{\"AP_LIST\":[";
      for (int i = 0; i < n && i < 16; ++i) {
        if (i > 0) j += ",";
        int pct = constrain(2 * (WiFi.RSSI(i) + 100), 0, 100);
        j += "{\"SSID\":\"" + jsonEsc(WiFi.SSID(i)) + "\",\"SIGNAL\":\"" + String(pct) + "\",\"IS_PROTECTED\":\"" + String(WiFi.encryptionType(i) == WIFI_AUTH_OPEN ? "0" : "1") + "\"}";
      }
      j += "]}\n";
      WiFi.scanDelete();
      return j;
    }
    if (cmd.startsWith("[ESP444]RESTART")) {
      server_.send(200, "text/plain", "ok");
      delay(120);
      ESP.restart();
      return "ok";
    }
    if (cmd == "$I") {
      if (!isLegacyClient) {
        bridge_->sendConsoleCmd("$I");
      }
      return buildTs1InfoResponse();
    }
    if (cmd == "?") {
      bridge_->sendConsoleCmd("?");
      return silent ? "" : (bridge_->lastStatusLine + "\n");
    }
    if (cmd.length() == 1 && (uint8_t)cmd[0] == 0x18) {
      bridge_->emergencyStop();
    } else {
      bridge_->sendConsoleCmd(cmd);
    }
    return silent ? "" : "ok\n";
  }

  void handleEspCommand(bool silent) {
    String cmd = "";
    if (server_.hasArg("commandText")) cmd = server_.arg("commandText");
    else if (server_.hasArg("plain")) cmd = server_.arg("plain");
    recordDebug(silent ? "CMDS" : "CMD", cmd);
    String res = handleGrblOrEspCmd(cmd, silent, true);
    server_.send(200, "text/plain", res);
  }

  void handleSdUploadGet(const char* ep) {
    String path = server_.hasArg("path") ? server_.arg("path") : "/";
    if (!path.startsWith("/")) path = "/" + path;
    String action = server_.arg("action");
    String fname  = server_.arg("filename");
    recordDebug(ep, "path=" + path + (action.length() ? (" act=" + action + " fn=" + fname) : ""));

    String statusMsg = bridge_->sdReady ? "Ok" : "No SD Card";
    if (bridge_->sdReady) {
      if (action == "delete" && fname.length() > 0) {
        String full = (path.endsWith("/") ? path : path + "/") + fname;
        if (!SD.remove(full)) statusMsg = "Error deleting: " + fname;
        uiDirty = true;
      } else if (action == "deletedir" && fname.length() > 0) {
        String full = (path.endsWith("/") ? path : path + "/") + fname;
        if (!SD.rmdir(full)) statusMsg = "Cannot deleted " + fname;
        uiDirty = true;
      } else if (action == "createdir" && fname.length() > 0) {
        String full = (path.endsWith("/") ? path : path + "/") + fname;
        if (!SD.mkdir(full)) statusMsg = "Cannot create " + fname;
        uiDirty = true;
      }
    }

    if (server_.hasArg("dontlist") && server_.arg("dontlist") == "yes") {
      server_.send(200, "application/json", "{\"status\":\"" + jsonEsc(statusMsg) + "\"}");
      return;
    }

    if (bridge_->sdReady) bridge_->refreshSdFiles(path);

    // Exact stock Grbl_ESP32 / Sculpfun TS1 JSON schema (verified from app0.bin @ 0x002353!)
    uint64_t filesBytes = 0;
    String j;
    j.reserve(768);
    j += "{\"files\":[";
    if (bridge_->sdReady) {
      for (size_t i = 0; i < bridge_->sdFiles.size(); i++) {
        if (i > 0) j += ",";
        const auto& f = bridge_->sdFiles[i];
        filesBytes += f.size;
        String sz = f.isDir ? "-1" : fmtBytes(f.size);
        j += "{\"name\":\"" + jsonEsc(f.name) + "\",\"shortname\":\"" + jsonEsc(f.name) + "\",\"size\":\"" + sz + "\",\"datetime\":\"\"}";
      }
    }
    // Never call SD.usedBytes() — walking a 32GB FAT32 table over SPI blocks for 25+ seconds!
    uint64_t totalBytes = bridge_->sdReady ? SD.cardSize() : 0;
    uint32_t occ = (totalBytes > 0) ? (uint32_t)min(100ULL, max(filesBytes > 0 ? 1ULL : 0ULL, (filesBytes * 100ULL) / totalBytes)) : 0;
    j += "],\"path\":\"" + jsonEsc(path) + "\",";
    j += "\"total\":\"" + fmtBytes(totalBytes) + "\",";
    j += "\"used\":\"" + fmtBytes(filesBytes) + "\",";
    j += "\"occupation\":\"" + String(occ) + "\",";
    j += "\"mode\":\"direct\",";
    j += "\"status\":\"" + jsonEsc(statusMsg) + "\"}";
    server_.send(200, "application/json", j);
  }

  void handleSdUploadData() {
    HTTPUpload& up = server_.upload();
    if (!bridge_->sdReady) return;
    if (up.status == UPLOAD_FILE_START) {
      String dir = server_.hasArg("path") ? server_.arg("path") : "/";
      if (!dir.startsWith("/")) dir = "/" + dir;
      if (!dir.endsWith("/")) dir += "/";
      String name = up.filename;
      if (name.startsWith("/")) name = name.substring(1);
      String full = dir + name;
      recordDebug("UP", full);
      uploadFile_ = SD.open(full, FILE_WRITE);
    } else if (up.status == UPLOAD_FILE_WRITE) {
      if (uploadFile_) uploadFile_.write(up.buf, up.currentSize);
    } else if (up.status == UPLOAD_FILE_END) {
      if (uploadFile_) uploadFile_.close();
      bridge_->refreshSdFiles("/");
      uiDirty = true;
    }
  }

  void handleApiDebugHttp() {
    String j = "{\"ws_active_mask\":" + String(wsActiveMask_) + ",\"ws_webui_mask\":" + String(wsWebUiMask_) + ",\"events\":[";
    for (size_t i = 0; i < debugHttp_.size(); ++i) {
      if (i > 0) j += ",";
      j += "\"" + jsonEsc(debugHttp_[i]) + "\"";
    }
    j += "]}";
    server_.send(200, "application/json", j);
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

  void handleApiSdChunk() {
    if (!bridge_->sdReady) {
      server_.send(404, "text/plain", "No SD");
      return;
    }
    if (bridge_->sdJobActive || bridge_->framingActive || bridge_->boundsScanning) {
      server_.send(409, "text/plain", "Busy");
      return;
    }
    String path = server_.arg("path");
    if (!path.startsWith("/")) path = "/" + path;
    if (!SD.exists(path)) {
      server_.send(404, "text/plain", "Not found");
      return;
    }
    uint32_t off = (uint32_t)max(0L, server_.arg("off").toInt());
    uint32_t reqLen = server_.hasArg("len") ? (uint32_t)server_.arg("len").toInt() : 32768UL;
    reqLen = (uint32_t)constrain((long)reqLen, 1024L, 32768L);

    File f = SD.open(path, FILE_READ);
    if (!f || f.isDirectory()) {
      if (f) f.close();
      server_.send(404, "text/plain", "Open failed");
      return;
    }
    uint32_t total = (uint32_t)f.size();
    if (off >= total) {
      f.close();
      server_.sendHeader("X-File-Size", String(total));
      server_.send(200, "application/octet-stream", "");
      return;
    }
    uint32_t toSend = min(reqLen, total - off);
    f.seek(off);
    server_.sendHeader("X-File-Size", String(total));
    server_.sendHeader("Cache-Control", "no-store");
    server_.setContentLength(toSend);
    server_.send(200, "application/octet-stream", "");
    WiFiClient client = server_.client();
    uint8_t buf[1024];
    uint32_t rem = toSend;
    while (rem > 0 && client.connected()) {
      esp_task_wdt_reset();
      size_t n = f.read(buf, min((uint32_t)sizeof(buf), rem));
      if (n == 0) break;
      client.write(buf, n);
      rem -= (uint32_t)n;
    }
    f.close();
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
