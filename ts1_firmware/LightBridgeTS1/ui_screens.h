#pragma once

#include <Arduino.h>
#include <TFT_eSPI.h>
#include <lvgl.h>
#include <WiFi.h>
#include <esp_heap_caps.h>
#include <esp_task_wdt.h>
#include <vector>
#include <math.h>
#include "board_pins.h"
#include "ft6336_touch.h"
#include "ts1_icons.h"
#include "ts1_font_zh.h"
#include "grbl_bridge.h"

class TS1Ui {
public:
  bool wifiReconnectRequested = false;

  void begin(TFT_eSPI* tft, FT6336Touch* touch, TS1Config* cfg, GrblBridge* bridge) {
    tft_    = tft;
    touch_  = touch;
    cfg_    = cfg;
    bridge_ = bridge;
    instance_ = this;

    lv_init();

    // Keep VSPI locked exclusively for TFT (MicroSD uses HSPI) -> zero mutex/CS stall per strip!
    tft_->startWrite();

    // Double-buffered DMA-capable RAM (480 x 12 x 2 = 23.0 KB) @ 80 MHz SPI -> instant ~30ms frame!
    size_t bufBytes = sizeof(lv_color_t) * SCR_W * BUF_LINES;
    buf1_ = (lv_color_t*)heap_caps_malloc(bufBytes, MALLOC_CAP_DMA);
    buf2_ = (lv_color_t*)heap_caps_malloc(bufBytes, MALLOC_CAP_DMA);
    if (!buf1_) buf1_ = (lv_color_t*)malloc(bufBytes);
    lv_disp_draw_buf_init(&drawBuf_, buf1_, buf2_, SCR_W * BUF_LINES);

    lv_disp_drv_init(&dispDrv_);
    dispDrv_.hor_res  = SCR_W;
    dispDrv_.ver_res  = SCR_H;
    dispDrv_.flush_cb = flushCb;
    dispDrv_.draw_buf = &drawBuf_;
    lv_disp_drv_register(&dispDrv_);

    lv_indev_drv_init(&indevDrv_);
    indevDrv_.type    = LV_INDEV_TYPE_POINTER;
    indevDrv_.read_cb = touchReadCb;
    lv_indev_drv_register(&indevDrv_);

    initStyles();
    buildRoot();
    buildHomePage();
    buildControlPage();
    buildConsolePage();
    buildFilesPage();
    buildEngravingPage();
    buildTunePage();
    buildSetupPage();
    buildWifiPage();
    buildLangPage();
    buildAboutPage();

    buildGoToModal();
    buildFileHintModal();
    buildFramingModal();
    buildWifiPassModal();
    buildKeyboardModal();

    applyTheme(true);
    applyLanguage();
    showPage(PAGE_HOME);
    refreshDynamicLabels();
  }

  void markDirty() { dirty_ = true; }

  void runBench() {
    uint32_t t0 = millis();
    for (int y = 0; y < SCR_H; y += BUF_LINES) {
      int h = min(BUF_LINES, SCR_H - y);
      tft_->pushImageDMA(0, y, SCR_W, h, (uint16_t const*)buf1_);
    }
    tft_->dmaWait();
    Serial.printf("[BENCH] Pure SPI DMA 480x320: %lu ms\n", (unsigned long)(millis() - t0));

    auto benchPage = [&](PageId p, const char* name) {
      showPage(p);
      uint32_t ts = millis();
      lv_refr_now(nullptr);
      tft_->dmaWait();
      Serial.printf("[BENCH] %s: %lu ms\n", name, (unsigned long)(millis() - ts));
    };
    benchPage(PAGE_CONTROL, "Control");
    benchPage(PAGE_FILES,   "Files");

    // Measure File Popup open & close!
    selFileName_ = "test_file.gc";
    openFileHintModal();
    uint32_t tp = millis();
    lv_refr_now(nullptr);
    tft_->dmaWait();
    Serial.printf("[BENCH] FilePopup OPEN: %lu ms\n", (unsigned long)(millis() - tp));
    lv_obj_add_flag(ovFileHint_, LV_OBJ_FLAG_HIDDEN);
    tp = millis();
    lv_refr_now(nullptr);
    tft_->dmaWait();
    Serial.printf("[BENCH] FilePopup CLOSE: %lu ms\n", (unsigned long)(millis() - tp));

    benchPage(PAGE_SETUP, "SetUp");
    benchPage(PAGE_HOME,  "Home");
  }

  void applyTheme(bool initialBoot = false) {
    bool dk = cfg_->dark_mode;

    // Crisp elevation contrast without heavy rounded border-mask double-passes!
    lv_color_t cBg     = col(dk ? 0x20242C : 0xE8EEF6);
    lv_color_t cCard   = col(dk ? 0x303642 : 0xFFFFFF);
    lv_color_t cSoft   = col(dk ? 0x3C4452 : 0xDCE4F0);
    lv_color_t cBorder = col(dk ? 0x4C566A : 0xCBD5E4);
    lv_color_t cInk    = col(dk ? 0xECEFF4 : 0x222834);
    lv_color_t cDim    = col(dk ? 0x9EA8B8 : 0x647084);
    lv_color_t cBlue   = col(dk ? 0x4882EE : 0x2C60E0);
    lv_color_t cBlueLt = col(dk ? 0x36445E : 0xDCE7FE);
    lv_color_t cGreen  = col(dk ? 0x3ABC76 : 0x34B26C);
    lv_color_t cOrange = col(dk ? 0xEE8A34 : 0xE87222);
    lv_color_t cRed    = col(dk ? 0xDC4444 : 0xDA3C3C);
    lv_color_t cKbBg   = col(dk ? 0x20242C : 0xE8EEF6);
    lv_color_t cKbKey  = col(dk ? 0x404A5C : 0x2C60E0);
    lv_color_t cKbMod  = col(dk ? 0x343C4A : 0x224EC0);

    lv_style_set_bg_color(&stBg_, cBg);

    lv_style_set_bg_color(&stCard_, cCard);
    lv_style_set_border_color(&stCard_, cBorder);

    lv_style_set_bg_color(&stSoft_, cSoft);
    lv_style_set_border_color(&stSoft_, cBorder);

    lv_style_set_bg_color(&stBtnPri_, cBlue);
    lv_style_set_border_color(&stBtnPri_, cBlue);

    lv_style_set_bg_color(&stBtnSoft_, cBlueLt);
    lv_style_set_border_color(&stBtnSoft_, cBlue);
    lv_style_set_text_color(&stBtnSoft_, cInk);

    lv_style_set_bg_color(&stBtnGreen_, cGreen);
    lv_style_set_bg_color(&stBtnOrange_, cOrange);
    lv_style_set_bg_color(&stBtnRed_, cRed);

    lv_style_set_text_color(&stInk_, cInk);
    lv_style_set_text_color(&stDim_, cDim);
    lv_style_set_text_color(&stBlueTxt_, cBlue);
    lv_style_set_text_color(&stOrangeTxt_, cOrange);
    lv_style_set_text_color(&stGreenTxt_, cGreen);

    lv_style_set_img_recolor(&stIconInk_, cInk);
    lv_style_set_img_recolor(&stIconBlue_, cBlue);

    lv_style_set_bg_color(&stKbBg_, cKbBg);
    lv_style_set_bg_color(&stKbKey_, cKbKey);
    lv_style_set_bg_color(&stKbMod_, cKbMod);
    lv_style_set_bg_color(&stKbInp_, cCard);
    lv_style_set_border_color(&stKbInp_, cBorder);
    lv_style_set_text_color(&stKbInp_, cInk);

    lv_img_set_src(imgHomeWave_,   dk ? &img_home_wave_dk    : &img_home_wave_lt);
    lv_img_set_src(imgHomeConn_,   dk ? &img_ic_connect_dk   : &img_ic_connect_lt);
    lv_img_set_src(imgHomeCtrl_,   dk ? &img_ic_control_dk   : &img_ic_control_lt);
    lv_img_set_src(imgHomeEngr_,   dk ? &img_ic_engraving_dk : &img_ic_engraving_lt);
    lv_img_set_src(imgJogWheel_,   dk ? &img_jog_dk          : &img_jog_lt);
    lv_img_set_src(imgBtnReset_,   dk ? &img_ic_reset_dk     : &img_ic_reset_lt);

    lv_obj_set_style_bg_color(fileNavBar_, dk ? cCard : cBlue, 0);
    lv_obj_set_style_border_color(fileNavBar_, dk ? cBorder : cBlue, 0);

    updateControlActionIcons();
    updateWifiTabVisuals();
    updateLangButtonsVisuals();
    lastConnMode_ = -1;
    lastStateStr_ = "";
    lv_obj_report_style_change(nullptr);
    dirty_ = true;
    (void)initialBoot;
  }

  void applyLanguage() {
    bool isZh = (cfg_->lang == "zh");
    const lv_font_t* f14 = isZh ? &ts1_font_zh_16 : &lv_font_montserrat_14;
    const lv_font_t* f16 = isZh ? &ts1_font_zh_16 : &lv_font_montserrat_16;
    const lv_font_t* f18 = isZh ? &ts1_font_zh_16 : &lv_font_montserrat_18;

    auto setTr = [](lv_obj_t* l, const char* txt, const lv_font_t* f) {
      lv_obj_set_style_text_font(l, f, 0);
      lv_label_set_text(l, txt);
    };

    lv_obj_set_style_text_font(lblHdrTitle_, f18, 0);
    lv_obj_set_style_text_font(lblHomeConn_, f16, 0);
    lv_obj_set_style_text_font(lblJogSpd_,   f14, 0);
    lv_obj_set_style_text_font(lblEngPause_, f14, 0);

    setTr(lblHomeCtrl_,  tr(TR_CONTROL),    f14);
    setTr(lblHomeEngr_,  tr(TR_ENGRAVING),  f14);
    setTr(lblHomeSetup_, tr(TR_SETUP),      f14);
    setTr(lblBtnGoTo_,   tr(TR_GOTO),       f14);
    setTr(lblBtnCon_,    tr(TR_CONSOLE),    f14);
    setTr(lblActLimit_,  tr(TR_LIMIT),      f14);
    setTr(lblActReset_,  tr(TR_RESET),      f14);
    setTr(lblActAir_,    tr(TR_AIR),        f14);
    setTr(lblActLaser_,  tr(TR_LASER),      f14);
    setTr(lblConType_,   tr(TR_TYPE_CMD),   f16);
    setTr(lblHintDel_,   tr(TR_DELETE),     f16);
    setTr(lblHintStart_, tr(TR_START),      f16);
    setTr(lblHintCan_,   tr(TR_CANCEL),     f16);
    setTr(lblHintFrm_,   tr(TR_FRAME),      f16);
    lv_obj_set_style_text_font(chkContFrame_, f16, 0);
    lv_checkbox_set_text(chkContFrame_, tr(TR_CONTINUOUS));
    setTr(lblEngStop_,   tr(TR_STOP),       f14);
    setTr(lblEngTune_,   tr(TR_TUNE),       f14);
    setTr(lblTunePwrH_,  tr(TR_PWR_OV),     f16);
    setTr(lblTuneSpdH_,  tr(TR_SPD_OV),     f16);
    setTr(lblSetLang_,   tr(TR_LANGUAGE),   f14);
    setTr(lblSetWifi_,   tr(TR_WIFI),       f14);
    setTr(lblSetAbout_,  tr(TR_ABOUT),      f14);
    setTr(lblSetBeep_,   tr(TR_BUZZER),     f16);
    setTr(lblSetDark_,   tr(TR_DARK_UI),    f16);
    setTr(lblSetBright_, tr(TR_BRIGHTNESS), f16);
    setTr(lblScanBtn_,   tr(TR_SCAN_WIFI),  f14);
    setTr(lblApToggle_,  tr(TR_ENABLE_AP),  f16);

    updateHeaderTitle();
    updateLangButtonsVisuals();
    lastConnMode_ = -1;
    dirty_ = true;
  }

  void tick() {
    lv_timer_handler();

    uint32_t now = millis();
    // Show "Is framing!" Stop popup ONLY when Continuous framing is enabled!
    bool wantFrameModal = bridge_->framingActive && bridge_->framingContinuous;
    if (wantFrameModal && !framingModalVisible_) {
      showFramingModal(true);
    } else if (!wantFrameModal && framingModalVisible_) {
      showFramingModal(false);
    }

    if (dirty_ || (now - lastUiSyncMs_ >= 240)) {
      dirty_ = false;
      lastUiSyncMs_ = now;
      refreshDynamicLabels();
    }
  }

private:
  enum PageId {
    PAGE_HOME = 0,
    PAGE_CONTROL,
    PAGE_CONSOLE,
    PAGE_FILES,
    PAGE_ENGRAVING,
    PAGE_TUNE,
    PAGE_SETUP,
    PAGE_WIFI,
    PAGE_LANG,
    PAGE_ABOUT,
    PAGE_COUNT
  };

  enum KbTarget {
    KB_NONE = 0,
    KB_WIFI_PASS,
    KB_AP_NAME,
    KB_CONSOLE_CMD
  };

  enum TrKey {
    TR_CONNECT = 0, TR_CONNECTED, TR_CONTROL, TR_ENGRAVING, TR_SETUP,
    TR_GOTO, TR_CONSOLE, TR_LIMIT, TR_RESET, TR_AIR, TR_LASER,
    TR_SLOW, TR_MEDIUM, TR_FAST, TR_TYPE_CMD, TR_FILES, TR_DELETE, TR_START,
    TR_CANCEL, TR_FRAME, TR_CONTINUOUS, TR_PAUSE, TR_RESUME, TR_STOP,
    TR_TUNE, TR_PWR_OV, TR_SPD_OV, TR_LANGUAGE, TR_WIFI, TR_ABOUT,
    TR_BUZZER, TR_DARK_UI, TR_BRIGHTNESS, TR_SCAN_WIFI, TR_ENABLE_AP,
    TR_COUNT
  };

  int langIndex() const {
    if (cfg_->lang == "fr") return 1;
    if (cfg_->lang == "de") return 2;
    if (cfg_->lang == "es") return 3;
    if (cfg_->lang == "it") return 4;
    if (cfg_->lang == "pl") return 5;
    if (cfg_->lang == "zh") return 6;
    return 0;
  }

  const char* tr(TrKey k) const {
    static const char* T[7][TR_COUNT] = {
      // 0: English
      {"Connect","Connected","Control","Engraving","Set Up","Go To","Console","Limit","Reset","Air Assist","Laser",
       "Slow","Medium","Fast","Tap to Type G-code Command","File","Delete","Start","Cancel","Frame","Continuous",
       "Pause","Resume","Stop","Tune","Laser Power Override","Feed Speed Override","Language","Wi-Fi","About",
       "Buzzer","Dark UI","Brightness","Scan Wi-Fi","Enable Direct AP Hotspot"},
      // 1: Francais
      {"Connecter","Connecte","Controle","Gravure","Reglages","Aller a","Console","Limites","Debloq.","Air","Laser",
       "Lent","Moyen","Rapide","Taper commande G-code","Fichiers","Suppr.","Demarrer","Annuler","Cadre","Continu",
       "Pause","Repr.","Arret","Regler","Puissance Laser","Vitesse Avance","Langue","Wi-Fi","A propos",
       "Buzzer","Sombre","Luminos.","Scanner","Activer Hotspot AP"},
      // 2: Deutsch
      {"Verbinden","Verbunden","Steuerung","Gravur","Einstell.","Gehe zu","Konsole","Limit","Reset","Luft","Laser",
       "Langs.","Mittel","Schnell","G-Code Befehl tippen","Dateien","Loeschen","Start","Abbruch","Rahmen","Dauerhaft",
       "Pause","Weiter","Stopp","Anpassen","Laser-Leistung","Vorschub-Tempo","Sprache","WLAN","Ueber",
       "Ton","Dunkel","Helligk.","Scannen","AP Hotspot aktivieren"},
      // 3: Espanol
      {"Conectar","Conectado","Control","Grabado","Ajustes","Ir a","Consola","Limites","Reset","Aire","Laser",
       "Lento","Medio","Rapido","Escribir comando G-code","Archivos","Borrar","Iniciar","Cancelar","Marco","Continuo",
       "Pausa","Seguir","Parar","Ajustar","Potencia Laser","Velocidad Avance","Idioma","Wi-Fi","Acerca",
       "Sonido","Oscuro","Brillo","Buscar","Activar Hotspot AP"},
      // 4: Italiano
      {"Connetti","Connesso","Controllo","Incisione","Imposta","Vai a","Console","Limiti","Reset","Aria","Laser",
       "Lento","Medio","Veloce","Scrivi comando G-code","File","Elimina","Avvia","Annulla","Cornice","Continuo",
       "Pausa","Riprendi","Stop","Regola","Potenza Laser","Velocita Avanz.","Lingua","Wi-Fi","Info",
       "Suono","Scuro","Luminos.","Cerca","Attiva Hotspot AP"},
      // 5: Polski
      {"Polacz","Polaczono","Sterow.","Grawer.","Ustaw.","Idz do","Konsola","Limit","Reset","Nadmuch","Laser",
       "Wolno","Sredni","Szybko","Wpisz komende G-code","Pliki","Usun","Start","Anuluj","Ramka","Ciagla",
       "Pauza","Wznow","Stop","Korekta","Moc Lasera","Predkosc Ruchu","Jezyk","Wi-Fi","Info",
       "Dzwiek","Ciemny","Jasnosc","Skanuj","Wlacz Hotspot AP"},
      // 6: Simplified Chinese (rendered natively via ts1_font_zh_16!)
      {"\xE8\xBF\x9E\xE6\x8E\xA5","\xE5\xB7\xB2\xE8\xBF\x9E\xE6\x8E\xA5","\xE6\x8E\xA7\xE5\x88\xB6","\xE9\x9B\x95\xE5\x88\xBB","\xE8\xAE\xBE\xE7\xBD\xAE",
       "\xE7\xA7\xBB\xE5\x8A\xA8\xE5\x88\xB0","\xE6\x8E\xA7\xE5\x88\xB6\xE5\x8F\xB0","\xE9\x99\x90\xE4\xBD\x8D","\xE8\xA7\xA3\xE9\x94\x81","\xE6\xB0\x94\xE6\xB3\xB5","\xE6\xBF\x80\xE5\x85\x89",
       "\xE6\x85\xA2\xE9\x80\x9F","Medium","\xE5\xBF\xAB\xE9\x80\x9F","\xE7\x82\xB9\xE5\x87\xBB\xE8\xBE\x93\xE5\x85\xA5 G-code \xE5\x91\xBD\xE4\xBB\xA4","\xE6\x96\x87\xE4\xBB\xB6",
       "\xE5\x88\xA0\xE9\x99\xA4","\xE5\xBC\x80\xE5\xA7\x8B","\xE5\x8F\x96\xE6\xB6\x88","\xE5\xB7\xA1\xE8\xBE\xB9","\xE8\xBF\x9E\xE7\xBB\xAD",
       "\xE6\x9A\x82\xE5\x81\x9C","\xE7\xBB\xA7\xE7\xBB\xAD","\xE5\x81\x9C\xE6\xAD\xA2","\xE8\xB0\x83\xE8\x8A\x82","\xE5\x8A\x9F\xE7\x8E\x87\xE5\x80\x8D\xE7\x8E\x87","\xE9\x80\x9F\xE5\xBA\xA6\xE5\x80\x8D\xE7\x8E\x87",
       "\xE8\xAF\xAD\xE8\xA8\x80","Wi-Fi","\xE5\x85\xB3\xE4\xBA\x8E","\xE8\x9C\x82\xE9\xB8\xA3\xE5\x99\xA8","\xE6\xB7\xB1\xE8\x89\xB2\xE6\xA8\xA1\xE5\xBC\x8F","\xE4\xBA\xAE\xE5\xBA\xA6",
       "\xE6\x89\xAB\xE6\x8F\x8F","\xE5\x90\xAF\xE7\x94\xA8 AP \xE7\x83\xAD\xE7\x82\xB9"}
    };
    return T[langIndex()][k];
  }

  static constexpr int BUF_LINES = 10;
  static inline TS1Ui* instance_ = nullptr;

  TFT_eSPI*    tft_    = nullptr;
  FT6336Touch* touch_  = nullptr;
  TS1Config*   cfg_    = nullptr;
  GrblBridge*  bridge_ = nullptr;

  lv_disp_draw_buf_t drawBuf_;
  lv_color_t*        buf1_ = nullptr;
  lv_color_t*        buf2_ = nullptr;
  lv_disp_drv_t      dispDrv_;
  lv_indev_drv_t     indevDrv_;
  bool               dmaStarted_ = false;

  // Theme-driven LVGL styles
  lv_style_t stBg_, stCard_, stSoft_;
  lv_style_t stBtnPri_, stBtnSoft_, stBtnGreen_, stBtnOrange_, stBtnRed_;
  lv_style_t stInk_, stDim_, stBlueTxt_, stOrangeTxt_, stGreenTxt_;
  lv_style_t stIconInk_, stIconBlue_, stIconWhite_;
  lv_style_t stKbBg_, stKbKey_, stKbMod_, stKbInp_;

  // Root + Pages
  lv_obj_t* root_ = nullptr;
  lv_obj_t* pages_[PAGE_COUNT] = {};
  PageId page_ = PAGE_HOME;
  PageId prevPage_ = PAGE_HOME;
  bool dirty_ = true;
  bool filesLoadedOnce_ = false;
  uint32_t lastUiSyncMs_ = 0;

  // Cached Home/header state so refreshDynamicLabels() only redraws on real changes
  String   lastStateStr_ = "";
  int      lastSdOpa_    = -1;
  int      lastWifiOpa_  = -1;
  int      lastConnMode_ = -1;

  // Shared Subpage Header
  lv_obj_t* subHeader_  = nullptr;
  lv_obj_t* lblHdrTitle_= nullptr;
  lv_obj_t* lblHdrState_= nullptr;
  lv_obj_t* imgHdrSd_   = nullptr;
  lv_obj_t* imgHdrWifi_ = nullptr;

  // Home Widgets
  lv_obj_t* imgHomeWave_  = nullptr;
  lv_obj_t* lblHomeState_ = nullptr;
  lv_obj_t* imgHomeSd_    = nullptr;
  lv_obj_t* imgHomeWifi_  = nullptr;
  lv_obj_t* imgHomeConn_  = nullptr;
  lv_obj_t* btnHomeConn_  = nullptr;
  lv_obj_t* lblHomeConn_  = nullptr;
  lv_obj_t* imgHomeCtrl_  = nullptr;
  lv_obj_t* imgHomeEngr_  = nullptr;
  lv_obj_t* lblHomeCtrl_  = nullptr;
  lv_obj_t* lblHomeEngr_  = nullptr;
  lv_obj_t* lblHomeSetup_ = nullptr;

  // Control Widgets
  lv_obj_t* lblCtrlX_     = nullptr;
  lv_obj_t* lblCtrlY_     = nullptr;
  lv_obj_t* lblCtrlS_     = nullptr;
  lv_obj_t* lblBtnGoTo_   = nullptr;
  lv_obj_t* lblBtnCon_    = nullptr;
  lv_obj_t* imgBtnLimit_  = nullptr;
  lv_obj_t* imgBtnReset_  = nullptr;
  lv_obj_t* imgBtnAir_    = nullptr;
  lv_obj_t* imgBtnLaser_  = nullptr;
  lv_obj_t* lblActLimit_  = nullptr;
  lv_obj_t* lblActReset_  = nullptr;
  lv_obj_t* lblActAir_    = nullptr;
  lv_obj_t* lblActLaser_  = nullptr;
  lv_obj_t* boxLaserPwr_  = nullptr;
  lv_obj_t* lblLaserPwr_  = nullptr;
  lv_obj_t* lblJogSpd_    = nullptr;
  lv_obj_t* lblJogStep_   = nullptr;
  lv_obj_t* imgJogWheel_  = nullptr;
  int       jogStepIdx_   = 1;
  int       jogSpdIdx_    = 0; // 0=Slow(2000), 1=Medium(6000), 2=Fast(11000)

  // Console Widgets
  lv_obj_t* conScroll_    = nullptr;
  lv_obj_t* lblConLog_    = nullptr;
  lv_obj_t* lblConType_   = nullptr;
  uint32_t  lastConSeq_   = 0xFFFFFFFF;

  // Files Widgets
  lv_obj_t* fileCards_[6]    = {};
  lv_obj_t* lblFileNames_[6] = {};
  lv_obj_t* lblFileSizes_[6] = {};
  lv_obj_t* fileNavBar_      = nullptr;
  lv_obj_t* lblFilePage_     = nullptr;
  lv_obj_t* lblNoFiles_      = nullptr;
  int       filePage_        = 0;
  String    selFilePath_     = "";
  String    selFileName_     = "";

  // Engraving & Tune Widgets
  lv_obj_t* lblEngFile_   = nullptr;
  lv_obj_t* lblEngPct_    = nullptr;
  lv_obj_t* lblEngTime_   = nullptr;
  lv_obj_t* barEngProg_   = nullptr;
  lv_obj_t* lblEngF_      = nullptr;
  lv_obj_t* lblEngS_      = nullptr;
  lv_obj_t* lblEngPause_  = nullptr;
  lv_obj_t* lblEngStop_   = nullptr;
  lv_obj_t* lblEngTune_   = nullptr;

  lv_obj_t* lblTunePwrH_  = nullptr;
  lv_obj_t* lblTuneSpdH_  = nullptr;
  lv_obj_t* lblTunePwr_   = nullptr;
  lv_obj_t* sldTunePwr_   = nullptr;
  lv_obj_t* lblTuneSpd_   = nullptr;
  lv_obj_t* sldTuneSpd_   = nullptr;

  // Set Up Widgets
  lv_obj_t* lblSetLang_   = nullptr;
  lv_obj_t* lblSetWifi_   = nullptr;
  lv_obj_t* lblSetAbout_  = nullptr;
  lv_obj_t* lblSetBeep_   = nullptr;
  lv_obj_t* lblSetDark_   = nullptr;
  lv_obj_t* lblSetBright_ = nullptr;
  lv_obj_t* swBeep_       = nullptr;
  lv_obj_t* swDark_       = nullptr;
  lv_obj_t* sldBright_    = nullptr;
  lv_obj_t* lblBrightPct_ = nullptr;

  // Wi-Fi Two-Tab Widgets
  bool      wifiTabAp_    = false;
  lv_obj_t* btnWifiSta_   = nullptr;
  lv_obj_t* lblWifiSta_   = nullptr;
  lv_obj_t* btnWifiAp_    = nullptr;
  lv_obj_t* lblWifiAp_    = nullptr;
  lv_obj_t* paneWifiSta_  = nullptr;
  lv_obj_t* paneWifiAp_   = nullptr;
  lv_obj_t* lblStaSsid_   = nullptr;
  lv_obj_t* lblStaIp_     = nullptr;
  lv_obj_t* lblScanBtn_   = nullptr;
  lv_obj_t* listWifiNets_ = nullptr;
  lv_obj_t* lblApToggle_  = nullptr;
  lv_obj_t* swApEnable_   = nullptr;
  lv_obj_t* lblApNameVal_ = nullptr;
  std::vector<String> scannedSsids_;

  // Language Widgets
  lv_obj_t* btnLangs_[7]  = {};
  lv_obj_t* lblLangs_[7]  = {};

  // Modals
  lv_obj_t* ovGoTo_       = nullptr;
  lv_obj_t* boxGoX_       = nullptr;
  lv_obj_t* boxGoY_       = nullptr;
  lv_obj_t* lblGoX_       = nullptr;
  lv_obj_t* lblGoY_       = nullptr;
  String    goStrX_       = "";
  String    goStrY_       = "";
  bool      goActiveY_    = false;

  lv_obj_t* ovFileHint_   = nullptr;
  lv_obj_t* lblHintTitle_ = nullptr;
  lv_obj_t* lblHintDel_   = nullptr;
  lv_obj_t* lblHintStart_ = nullptr;
  lv_obj_t* lblHintCan_   = nullptr;
  lv_obj_t* lblHintFrm_   = nullptr;
  lv_obj_t* chkContFrame_ = nullptr;

  lv_obj_t* ovFraming_      = nullptr;
  lv_obj_t* lblFramingFile_ = nullptr;
  lv_obj_t* lblFramingSub_  = nullptr;
  bool      framingModalVisible_ = false;

  lv_obj_t* ovWifiPass_   = nullptr;
  lv_obj_t* lblPassSsid_  = nullptr;
  lv_obj_t* lblPassVal_   = nullptr;
  lv_obj_t* lblPassEye_   = nullptr;
  String    pendingSsid_  = "";
  String    pendingPass_  = "";
  bool      passVisible_  = false;

  // Full-Screen Big-Font Blue Keyboard Modal
  lv_obj_t* ovKb_         = nullptr;
  lv_obj_t* lblKbInp_     = nullptr;
  lv_obj_t* lblKbTopBtn_  = nullptr;
  lv_obj_t* kbKeyLbls_[26]= {};
  KbTarget  kbTarget_     = KB_NONE;
  String    kbText_       = "";
  bool      kbMask_       = false;
  bool      kbShowPass_   = false;
  int       kbLayer_      = 0;

  static inline lv_color_t col(uint32_t hex) { return lv_color_hex(hex); }

  // Zero-copy 40 MHz SPI DMA flush with explicit dmaWait() -> zero DMA/WiFi/SPI race or deadlock!
  static void flushCb(lv_disp_drv_t* drv, const lv_area_t* area, lv_color_t* color_p) {
    TS1Ui* self = instance_;
    uint32_t w = (uint32_t)(area->x2 - area->x1 + 1);
    uint32_t h = (uint32_t)(area->y2 - area->y1 + 1);
    self->tft_->pushImageDMA(area->x1, area->y1, w, h, (uint16_t const*)&color_p->full);
    self->tft_->dmaWait();
    lv_disp_flush_ready(drv);
  }

  static void touchReadCb(lv_indev_drv_t* drv, lv_indev_data_t* data) {
    (void)drv;
    TS1Ui* self = instance_;
    int x = 0, y = 0;
    if (self->touch_->readPoint(x, y)) {
      data->state   = LV_INDEV_STATE_PR;
      data->point.x = x;
      data->point.y = y;
    } else {
      data->state = LV_INDEV_STATE_REL;
    }
  }

  void initStyles() {
    auto initBase = [](lv_style_t* st) { lv_style_init(st); };
    initBase(&stBg_);       lv_style_set_bg_opa(&stBg_, LV_OPA_COVER); lv_style_set_border_width(&stBg_, 0); lv_style_set_pad_all(&stBg_, 0);
    // border_width=0 on cards/soft containers cuts LVGL rounded-border mask CPU in half!
    initBase(&stCard_);     lv_style_set_bg_opa(&stCard_, LV_OPA_COVER); lv_style_set_border_width(&stCard_, 0); lv_style_set_radius(&stCard_, 8); lv_style_set_pad_all(&stCard_, 0);
    initBase(&stSoft_);     lv_style_set_bg_opa(&stSoft_, LV_OPA_COVER); lv_style_set_border_width(&stSoft_, 0); lv_style_set_radius(&stSoft_, 7); lv_style_set_pad_all(&stSoft_, 0);
    initBase(&stBtnPri_);   lv_style_set_bg_opa(&stBtnPri_, LV_OPA_COVER); lv_style_set_border_width(&stBtnPri_, 0); lv_style_set_radius(&stBtnPri_, 7); lv_style_set_text_color(&stBtnPri_, lv_color_white());
    initBase(&stBtnSoft_);  lv_style_set_bg_opa(&stBtnSoft_, LV_OPA_COVER); lv_style_set_border_width(&stBtnSoft_, 0); lv_style_set_radius(&stBtnSoft_, 7);
    initBase(&stBtnGreen_); lv_style_set_bg_opa(&stBtnGreen_, LV_OPA_COVER); lv_style_set_border_width(&stBtnGreen_, 0); lv_style_set_radius(&stBtnGreen_, 7); lv_style_set_text_color(&stBtnGreen_, lv_color_white());
    initBase(&stBtnOrange_);lv_style_set_bg_opa(&stBtnOrange_, LV_OPA_COVER); lv_style_set_border_width(&stBtnOrange_, 0); lv_style_set_radius(&stBtnOrange_, 7); lv_style_set_text_color(&stBtnOrange_, lv_color_white());
    initBase(&stBtnRed_);   lv_style_set_bg_opa(&stBtnRed_, LV_OPA_COVER); lv_style_set_border_width(&stBtnRed_, 0); lv_style_set_radius(&stBtnRed_, 7); lv_style_set_text_color(&stBtnRed_, lv_color_white());

    initBase(&stInk_);       initBase(&stDim_); initBase(&stBlueTxt_); initBase(&stOrangeTxt_); initBase(&stGreenTxt_);
    initBase(&stIconInk_);   lv_style_set_img_recolor_opa(&stIconInk_, LV_OPA_COVER);
    initBase(&stIconBlue_);  lv_style_set_img_recolor_opa(&stIconBlue_, LV_OPA_COVER);
    initBase(&stIconWhite_); lv_style_set_img_recolor_opa(&stIconWhite_, LV_OPA_COVER); lv_style_set_img_recolor(&stIconWhite_, lv_color_white());

    initBase(&stKbBg_);  lv_style_set_bg_opa(&stKbBg_, LV_OPA_COVER); lv_style_set_border_width(&stKbBg_, 0); lv_style_set_pad_all(&stKbBg_, 0);
    initBase(&stKbKey_); lv_style_set_bg_opa(&stKbKey_, LV_OPA_COVER); lv_style_set_border_width(&stKbKey_, 0); lv_style_set_radius(&stKbKey_, 5); lv_style_set_text_color(&stKbKey_, lv_color_white());
    initBase(&stKbMod_); lv_style_set_bg_opa(&stKbMod_, LV_OPA_COVER); lv_style_set_border_width(&stKbMod_, 0); lv_style_set_radius(&stKbMod_, 5); lv_style_set_text_color(&stKbMod_, lv_color_white());
    initBase(&stKbInp_); lv_style_set_bg_opa(&stKbInp_, LV_OPA_COVER); lv_style_set_border_width(&stKbInp_, 1); lv_style_set_radius(&stKbInp_, 5);
  }

  lv_obj_t* makeBtn(lv_obj_t* parent, int x, int y, int w, int h, const char* txt,
                    lv_style_t* st, const lv_font_t* font = &lv_font_montserrat_14,
                    lv_obj_t** outLbl = nullptr) {
    lv_obj_t* b = lv_btn_create(parent);
    lv_obj_remove_style_all(b);
    lv_obj_add_style(b, st, 0);
    lv_obj_set_style_opa(b, LV_OPA_80, LV_STATE_PRESSED);
    lv_obj_set_pos(b, x, y);
    lv_obj_set_size(b, w, h);
    if (txt && txt[0]) {
      lv_obj_t* l = lv_label_create(b);
      lv_label_set_text(l, txt);
      lv_obj_set_style_text_font(l, font, 0);
      lv_obj_center(l);
      if (outLbl) *outLbl = l;
    }
    return b;
  }

  lv_obj_t* makeCard(lv_obj_t* parent, int x, int y, int w, int h, int radius = 10) {
    lv_obj_t* c = lv_obj_create(parent);
    lv_obj_remove_style_all(c);
    lv_obj_add_style(c, &stCard_, 0);
    lv_obj_set_style_radius(c, radius, 0);
    lv_obj_set_pos(c, x, y);
    lv_obj_set_size(c, w, h);
    lv_obj_clear_flag(c, LV_OBJ_FLAG_SCROLLABLE);
    return c;
  }

  lv_obj_t* makeLabel(lv_obj_t* parent, int x, int y, const char* txt,
                      lv_style_t* st, const lv_font_t* font = &lv_font_montserrat_14) {
    lv_obj_t* l = lv_label_create(parent);
    lv_obj_add_style(l, st, 0);
    lv_obj_set_style_text_font(l, font, 0);
    lv_label_set_text(l, txt);
    lv_obj_set_pos(l, x, y);
    return l;
  }

  lv_obj_t* makeAlphaIcon(lv_obj_t* parent, const lv_img_dsc_t* src, int x, int y, lv_style_t* st) {
    lv_obj_t* im = lv_img_create(parent);
    lv_img_set_src(im, src);
    lv_obj_add_style(im, st, 0);
    lv_obj_set_pos(im, x, y);
    return im;
  }

  // ---- Root & Shared Subpage Header ----
  void buildRoot() {
    root_ = lv_scr_act();
    lv_obj_remove_style_all(root_);
    // Transparent root -> eliminates 480x320 double-background overdraw on every page switch!
    lv_obj_set_style_bg_opa(root_, LV_OPA_TRANSP, 0);
    lv_obj_set_size(root_, SCR_W, SCR_H);
    lv_obj_clear_flag(root_, LV_OBJ_FLAG_SCROLLABLE);

    for (int i = 0; i < PAGE_COUNT; i++) {
      pages_[i] = lv_obj_create(root_);
      lv_obj_remove_style_all(pages_[i]);
      lv_obj_add_style(pages_[i], &stBg_, 0);
      lv_obj_set_size(pages_[i], SCR_W, SCR_H);
      lv_obj_clear_flag(pages_[i], LV_OBJ_FLAG_SCROLLABLE);
      lv_obj_add_flag(pages_[i], LV_OBJ_FLAG_HIDDEN);
    }

    subHeader_ = lv_obj_create(root_);
    lv_obj_remove_style_all(subHeader_);
    lv_obj_set_pos(subHeader_, 0, 0);
    lv_obj_set_size(subHeader_, SCR_W, 48);
    lv_obj_clear_flag(subHeader_, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t* btnBack = lv_btn_create(subHeader_);
    lv_obj_remove_style_all(btnBack);
    lv_obj_set_pos(btnBack, 6, 4);
    lv_obj_set_size(btnBack, 52, 40);
    lv_obj_set_style_opa(btnBack, LV_OPA_60, LV_STATE_PRESSED);
    makeAlphaIcon(btnBack, &img_ic_back, 8, 4, &stIconInk_);
    lv_obj_add_event_cb(btnBack, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      if (s->page_ == PAGE_CONSOLE)       s->showPage(PAGE_CONTROL);
      else if (s->page_ == PAGE_TUNE)     s->showPage(PAGE_ENGRAVING);
      else if (s->page_ == PAGE_WIFI || s->page_ == PAGE_LANG || s->page_ == PAGE_ABOUT) s->showPage(PAGE_SETUP);
      else                                s->showPage(PAGE_HOME);
    }, LV_EVENT_CLICKED, nullptr);

    lblHdrTitle_ = lv_label_create(subHeader_);
    lv_obj_add_style(lblHdrTitle_, &stInk_, 0);
    lv_obj_set_style_text_font(lblHdrTitle_, &lv_font_montserrat_18, 0);
    lv_obj_align(lblHdrTitle_, LV_ALIGN_TOP_MID, -8, 13);

    lblHdrState_ = lv_label_create(subHeader_);
    lv_obj_add_style(lblHdrState_, &stDim_, 0);
    lv_obj_set_style_text_font(lblHdrState_, &lv_font_montserrat_18, 0);
    lv_obj_set_pos(lblHdrState_, 324, 13);
    lv_obj_set_width(lblHdrState_, 76);
    lv_obj_set_style_text_align(lblHdrState_, LV_TEXT_ALIGN_RIGHT, 0);

    imgHdrSd_   = makeAlphaIcon(subHeader_, &img_ic_sd_sm,   406, 12, &stIconInk_);
    imgHdrWifi_ = makeAlphaIcon(subHeader_, &img_ic_wifi_sm, 436, 14, &stIconInk_);
  }

  // ---- Screen 0: HOME (USB-Only Connect Button — NO Popup!) ----
  void buildHomePage() {
    lv_obj_t* p = pages_[PAGE_HOME];

    imgHomeWave_ = lv_img_create(p);
    lv_obj_set_pos(imgHomeWave_, 0, 0);

    makeAlphaIcon(p, &img_sculpfun_wordmark, 20, 14, &stIconWhite_);

    lblHomeState_ = lv_label_create(p);
    lv_obj_set_style_text_color(lblHomeState_, lv_color_white(), 0);
    lv_obj_set_style_text_font(lblHomeState_, &lv_font_montserrat_20, 0);
    lv_obj_set_pos(lblHomeState_, 310, 13);
    lv_obj_set_width(lblHomeState_, 88);
    lv_obj_set_style_text_align(lblHomeState_, LV_TEXT_ALIGN_RIGHT, 0);

    imgHomeSd_   = makeAlphaIcon(p, &img_ic_sd_sm,   406, 13, &stIconWhite_);
    imgHomeWifi_ = makeAlphaIcon(p, &img_ic_wifi_sm, 436, 15, &stIconWhite_);

    // Floating Connect Card — USB connection ONLY, zero popup!
    lv_obj_t* connCard = makeCard(p, 24, 62, 432, 108, 10);
    imgHomeConn_ = lv_img_create(connCard);
    lv_obj_set_pos(imgHomeConn_, 64, 22);

    btnHomeConn_ = makeBtn(connCard, 174, 32, 200, 44, "Connect", &stBtnPri_, &lv_font_montserrat_16, &lblHomeConn_);
    lv_obj_add_event_cb(btnHomeConn_, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      s->bridge_->reconnectUsbLaser();
      s->markDirty();
    }, LV_EVENT_CLICKED, nullptr);

    auto makeHomeTile = [&](int x, const char* lbl, lv_obj_t** imgOut, lv_obj_t** lblOut, bool isAlphaSetup, PageId target) {
      lv_obj_t* card = makeCard(p, x, 186, 134, 116, 10);
      lv_obj_add_flag(card, LV_OBJ_FLAG_CLICKABLE);
      lv_obj_set_style_opa(card, LV_OPA_80, LV_STATE_PRESSED);
      if (isAlphaSetup) {
        makeAlphaIcon(card, &img_ic_setup, (134 - 56) / 2, 14, &stIconBlue_);
      } else {
        *imgOut = lv_img_create(card);
        lv_obj_set_pos(*imgOut, (134 - 56) / 2, 14);
      }
      lv_obj_t* l = lv_label_create(card);
      lv_obj_add_style(l, &stInk_, 0);
      lv_obj_set_style_text_font(l, &lv_font_montserrat_14, 0);
      lv_label_set_text(l, lbl);
      lv_obj_align(l, LV_ALIGN_BOTTOM_MID, 0, -14);
      *lblOut = l;
      lv_obj_add_event_cb(card, [](lv_event_t* e) {
        TS1Ui* s = instance_;
        ts1Beep(*s->cfg_);
        PageId tp = (PageId)(intptr_t)lv_event_get_user_data(e);
        if (tp == PAGE_FILES && s->bridge_->sdJobActive) s->showPage(PAGE_ENGRAVING);
        else s->showPage(tp);
      }, LV_EVENT_CLICKED, (void*)(intptr_t)target);
    };

    makeHomeTile(24,  "Control",   &imgHomeCtrl_, &lblHomeCtrl_,  false, PAGE_CONTROL);
    makeHomeTile(173, "Engraving", &imgHomeEngr_, &lblHomeEngr_,  false, PAGE_FILES);
    makeHomeTile(322, "Set Up",    nullptr,       &lblHomeSetup_, true,  PAGE_SETUP);
  }

  // ---- Screen 1: CONTROL (with X / Y / S Telemetry + 5 Separate Tactile Jog Buttons!) ----
  void buildControlPage() {
    lv_obj_t* p = pages_[PAGE_CONTROL];

    lv_obj_t* cx = makeCard(p, 14, 52, 96, 36, 7);
    makeLabel(cx, 8,  8, "X", &stBlueTxt_, &lv_font_montserrat_16);
    makeLabel(cx, 22, 8, "|", &stDim_,     &lv_font_montserrat_14);
    lblCtrlX_ = makeLabel(cx, 30, 9, "0.0", &stInk_, &lv_font_montserrat_14);

    lv_obj_t* cy = makeCard(p, 114, 52, 96, 36, 7);
    makeLabel(cy, 8,  8, "Y", &stBlueTxt_, &lv_font_montserrat_16);
    makeLabel(cy, 22, 8, "|", &stDim_,     &lv_font_montserrat_14);
    lblCtrlY_ = makeLabel(cy, 30, 9, "0.0", &stInk_, &lv_font_montserrat_14);

    lv_obj_t* cs = makeCard(p, 214, 52, 84, 36, 7);
    makeLabel(cs, 8,  8, "S", &stOrangeTxt_, &lv_font_montserrat_16);
    makeLabel(cs, 21, 8, "|", &stDim_,       &lv_font_montserrat_14);
    lblCtrlS_ = makeLabel(cs, 29, 9, "0", &stInk_, &lv_font_montserrat_14);

    lv_obj_t* bGo = makeBtn(p, 304, 52, 76, 36, "Go To", &stBtnPri_, &lv_font_montserrat_14, &lblBtnGoTo_);
    lv_obj_add_event_cb(bGo, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->openGoToModal();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bCon = makeBtn(p, 384, 52, 82, 36, "Console", &stBtnSoft_, &lv_font_montserrat_14, &lblBtnCon_);
    lv_obj_add_event_cb(bCon, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->showPage(PAGE_CONSOLE);
    }, LV_EVENT_CLICKED, nullptr);

    // Left Card: Limit, Reset, Air Assist, Laser + Laser-ON Power Adjuster
    lv_obj_t* left = makeCard(p, 16, 96, 226, 214, 10);

    auto makeActBtn = [&](int x, int y, const char* lbl, lv_obj_t** imgOut, lv_obj_t** lblOut, lv_event_cb_t cb) {
      lv_obj_t* wrap = lv_obj_create(left);
      lv_obj_remove_style_all(wrap);
      lv_obj_set_pos(wrap, x, y);
      lv_obj_set_size(wrap, 96, 78);
      lv_obj_add_flag(wrap, LV_OBJ_FLAG_CLICKABLE);
      lv_obj_set_style_opa(wrap, LV_OPA_70, LV_STATE_PRESSED);
      *imgOut = lv_img_create(wrap);
      lv_obj_align(*imgOut, LV_ALIGN_TOP_MID, 0, 2);
      lv_obj_t* l = lv_label_create(wrap);
      lv_obj_add_style(l, &stInk_, 0);
      lv_obj_set_style_text_font(l, &lv_font_montserrat_14, 0);
      lv_label_set_text(l, lbl);
      lv_obj_align(l, LV_ALIGN_BOTTOM_MID, 0, -2);
      *lblOut = l;
      lv_obj_add_event_cb(wrap, cb, LV_EVENT_CLICKED, nullptr);
    };

    makeActBtn(12,  8,  "Limit",      &imgBtnLimit_, &lblActLimit_, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->bridge_->toggleHardLimits();
      instance_->updateControlActionIcons();
    });
    makeActBtn(118, 8,  "Reset",      &imgBtnReset_, &lblActReset_, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->bridge_->sendUnlock();
    });
    makeActBtn(12,  90, "Air Assist", &imgBtnAir_,   &lblActAir_, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->bridge_->toggleAirAssist();
      instance_->updateControlActionIcons();
    });
    makeActBtn(118, 90, "Laser",      &imgBtnLaser_, &lblActLaser_, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      bool nextOn = !(instance_->bridge_->laserFocusOn || instance_->cfg_->frame_laser_on);
      instance_->bridge_->setFocusLaser(nextOn, true);
      instance_->updateControlActionIcons();
      instance_->markDirty();
    });

    // Laser Power Adjust Bar (shown whenever Laser is ON / green!)
    boxLaserPwr_ = lv_obj_create(left);
    lv_obj_remove_style_all(boxLaserPwr_);
    lv_obj_add_style(boxLaserPwr_, &stSoft_, 0);
    lv_obj_set_pos(boxLaserPwr_, 10, 174);
    lv_obj_set_size(boxLaserPwr_, 206, 32);
    lv_obj_clear_flag(boxLaserPwr_, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t* bPwrM = makeBtn(boxLaserPwr_, 4, 3, 34, 26, "-", &stBtnPri_, &lv_font_montserrat_16);
    lv_obj_add_event_cb(bPwrM, [](lv_event_t*) { instance_->stepFramePower(-0.1f); }, LV_EVENT_CLICKED, nullptr);

    lblLaserPwr_ = lv_label_create(boxLaserPwr_);
    lv_obj_add_style(lblLaserPwr_, &stOrangeTxt_, 0);
    lv_obj_set_style_text_font(lblLaserPwr_, &lv_font_montserrat_14, 0);
    lv_obj_center(lblLaserPwr_);

    lv_obj_t* bPwrP = makeBtn(boxLaserPwr_, 168, 3, 34, 26, "+", &stBtnPri_, &lv_font_montserrat_16);
    lv_obj_add_event_cb(bPwrP, [](lv_event_t*) { instance_->stepFramePower(+0.1f); }, LV_EVENT_CLICKED, nullptr);

    // Right side: Slow/Medium/Fast + 1mm/10mm/50mm + 5-Button Tactile Jog Wheel
    lv_obj_t* bSpd = makeBtn(p, 254, 96, 100, 34, "Slow", &stCard_, &lv_font_montserrat_14, &lblJogSpd_);
    lv_obj_add_style(lblJogSpd_, &stInk_, 0);
    lv_obj_add_event_cb(bSpd, [](lv_event_t*) {
      static const int spds[3] = {2000, 6000, 11000};
      ts1Beep(*instance_->cfg_);
      instance_->jogSpdIdx_ = (instance_->jogSpdIdx_ + 1) % 3;
      instance_->cfg_->jog_speed = spds[instance_->jogSpdIdx_];
      instance_->markDirty();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bStep = makeBtn(p, 364, 96, 100, 34, "10mm", &stCard_, &lv_font_montserrat_14, &lblJogStep_);
    lv_obj_add_style(lblJogStep_, &stInk_, 0);
    lv_obj_add_event_cb(bStep, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->jogStepIdx_ = (instance_->jogStepIdx_ + 1) % 3;
      instance_->markDirty();
    }, LV_EVENT_CLICKED, nullptr);

    // Jog Wheel container with 5 INDIVIDUAL tactile buttons (NO whole-circle flash!)
    lv_obj_t* jogWrap = lv_obj_create(p);
    lv_obj_remove_style_all(jogWrap);
    lv_obj_set_pos(jogWrap, 276, 138);
    lv_obj_set_size(jogWrap, 166, 166);
    lv_obj_clear_flag(jogWrap, LV_OBJ_FLAG_SCROLLABLE);

    imgJogWheel_ = lv_img_create(jogWrap);
    lv_obj_set_pos(imgJogWheel_, 0, 0);

    auto makeJogZone = [&](int x, int y, int w, int h, int rad, int dirId) {
      lv_obj_t* jb = lv_btn_create(jogWrap);
      lv_obj_remove_style_all(jb);
      lv_obj_set_pos(jb, x, y);
      lv_obj_set_size(jb, w, h);
      lv_obj_set_style_radius(jb, rad, 0);
      lv_obj_set_style_bg_opa(jb, LV_OPA_TRANSP, 0);
      // Individual crisp pressed highlight ONLY on this pressed sector / center button!
      lv_obj_set_style_bg_color(jb, dirId == 0 ? col(0x4882EE) : lv_color_white(), LV_STATE_PRESSED);
      lv_obj_set_style_bg_opa(jb, LV_OPA_40, LV_STATE_PRESSED);
      lv_obj_add_event_cb(jb, [](lv_event_t* e) {
        TS1Ui* s = instance_;
        ts1Beep(*s->cfg_);
        int id = (int)(intptr_t)lv_event_get_user_data(e);
        if (id == 0) { s->bridge_->sendHome(); return; }
        static const float steps[3] = {1.0f, 10.0f, 50.0f};
        static const int   spds[3]  = {2000, 6000, 11000};
        float d = steps[s->jogStepIdx_];
        int spd = spds[s->jogSpdIdx_];
        if (id == 1)      s->bridge_->sendJog(0,  d, spd); // Up (+Y)
        else if (id == 2) s->bridge_->sendJog(0, -d, spd); // Down (-Y)
        else if (id == 3) s->bridge_->sendJog(-d, 0, spd); // Left (-X)
        else if (id == 4) s->bridge_->sendJog( d, 0, spd); // Right (+X)
      }, LV_EVENT_CLICKED, (void*)(intptr_t)dirId);
    };

    makeJogZone(48,   4, 70, 44, 22, 1); // Up (+Y)
    makeJogZone(48, 118, 70, 44, 22, 2); // Down (-Y)
    makeJogZone( 4,  48, 44, 70, 22, 3); // Left (-X)
    makeJogZone(118, 48, 44, 70, 22, 4); // Right (+X)
    makeJogZone(49,  49, 68, 68, LV_RADIUS_CIRCLE, 0); // Center Home ($H)
  }

  // ---- Screen 2: TS1 CONSOLE (Visible Light UI buttons + Easy-to-Hit Type Button!) ----
  void buildConsolePage() {
    lv_obj_t* p = pages_[PAGE_CONSOLE];

    conScroll_ = lv_obj_create(p);
    lv_obj_remove_style_all(conScroll_);
    lv_obj_set_pos(conScroll_, 16, 50);
    lv_obj_set_size(conScroll_, 448, 148);
    lv_obj_set_style_bg_color(conScroll_, col(0x181C23), 0);
    lv_obj_set_style_bg_opa(conScroll_, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(conScroll_, 1, 0);
    lv_obj_set_style_border_color(conScroll_, col(0x4C566A), 0);
    lv_obj_set_style_radius(conScroll_, 9, 0);
    lv_obj_set_style_pad_all(conScroll_, 8, 0);

    lblConLog_ = lv_label_create(conScroll_);
    lv_obj_set_width(lblConLog_, 428);
    lv_label_set_long_mode(lblConLog_, LV_LABEL_LONG_WRAP);
    lv_obj_set_style_text_font(lblConLog_, &lv_font_montserrat_12, 0);
    lv_obj_set_style_text_color(lblConLog_, col(0xA6E3A1), 0);
    lv_label_set_text(lblConLog_, "Ready. Tap a quick command or type G-code below.");

    // Quick command shortcut buttons — properly themed via stBtnSoft_ (crisp in BOTH Light & Dark UI!)
    static const char* qCmds[6] = {"?", "$I", "$$", "$H", "$X", "Clear"};
    for (int i = 0; i < 6; i++) {
      lv_obj_t* b = makeBtn(p, 16 + i * 76, 206, 68, 36, qCmds[i], &stBtnSoft_, &lv_font_montserrat_14);
      lv_obj_add_event_cb(b, [](lv_event_t* e) {
        TS1Ui* s = instance_;
        ts1Beep(*s->cfg_);
        int idx = (int)(intptr_t)lv_event_get_user_data(e);
        if (idx == 5) {
          s->bridge_->clearConsole();
        } else {
          static const char* cmds[5] = {"?", "$I", "$$", "$H", "$X"};
          s->bridge_->sendConsoleCmd(cmds[idx]);
        }
        s->markDirty();
      }, LV_EVENT_CLICKED, (void*)(intptr_t)i);
    }

    // Taller, well-elevated Type Command button (y=250..298 -> 22px clear of bottom bezel!)
    lv_obj_t* bType = makeBtn(p, 16, 250, 448, 48, "Tap to Type G-code Command", &stBtnPri_, &lv_font_montserrat_16, &lblConType_);
    lv_obj_add_event_cb(bType, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->openKeyboard(KB_CONSOLE_CMD, "", false);
    }, LV_EVENT_CLICKED, nullptr);
  }

  // ---- Screen 3: SD FILES ----
  void buildFilesPage() {
    lv_obj_t* p = pages_[PAGE_FILES];

    for (int i = 0; i < 6; i++) {
      int colIdx = i % 2;
      int rowIdx = i / 2;
      lv_obj_t* c = makeCard(p, 16 + colIdx * 186, 54 + rowIdx * 86, 180, 78, 9);
      lv_obj_add_flag(c, LV_OBJ_FLAG_CLICKABLE);
      lv_obj_set_style_opa(c, LV_OPA_80, LV_STATE_PRESSED);
      makeAlphaIcon(c, &img_ic_file, 8, 20, &stIconBlue_);

      lv_obj_t* ln = lv_label_create(c);
      lv_obj_add_style(ln, &stInk_, 0);
      lv_obj_set_style_text_font(ln, &lv_font_montserrat_14, 0);
      lv_obj_set_pos(ln, 50, 8);
      lv_obj_set_size(ln, 122, 40);
      lv_label_set_long_mode(ln, LV_LABEL_LONG_DOT);
      lblFileNames_[i] = ln;

      lblFileSizes_[i] = makeLabel(c, 50, 54, "", &stDim_, &lv_font_montserrat_12);

      lv_obj_add_event_cb(c, [](lv_event_t* e) {
        TS1Ui* s = instance_;
        int slot = (int)(intptr_t)lv_event_get_user_data(e);
        int idx = s->filePage_ * 6 + slot;
        if (idx >= 0 && idx < (int)s->bridge_->sdFiles.size()) {
          ts1Beep(*s->cfg_);
          s->selFilePath_ = s->bridge_->sdFiles[idx].path;
          s->selFileName_ = s->bridge_->sdFiles[idx].name;
          s->openFileHintModal();
        }
      }, LV_EVENT_CLICKED, (void*)(intptr_t)i);

      fileCards_[i] = c;
    }

    lblNoFiles_ = makeLabel(p, 56, 154, "No .gcode / .gc files on MicroSD", &stDim_, &lv_font_montserrat_16);
    lv_obj_add_flag(lblNoFiles_, LV_OBJ_FLAG_HIDDEN);

    fileNavBar_ = lv_obj_create(p);
    lv_obj_remove_style_all(fileNavBar_);
    lv_obj_set_pos(fileNavBar_, 394, 54);
    lv_obj_set_size(fileNavBar_, 70, 250);
    lv_obj_set_style_bg_opa(fileNavBar_, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(fileNavBar_, 1, 0);
    lv_obj_set_style_radius(fileNavBar_, 10, 0);
    lv_obj_clear_flag(fileNavBar_, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t* bRef = lv_btn_create(fileNavBar_);
    lv_obj_remove_style_all(bRef);
    lv_obj_set_pos(bRef, 4, 8);
    lv_obj_set_size(bRef, 62, 52);
    lv_obj_set_style_opa(bRef, LV_OPA_60, LV_STATE_PRESSED);
    makeAlphaIcon(bRef, &img_ic_refresh, 18, 13, &stIconWhite_);
    lv_obj_add_event_cb(bRef, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->bridge_->refreshSdFiles("/");
      instance_->filePage_ = 0;
      instance_->populateFileGrid();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bUp = lv_btn_create(fileNavBar_);
    lv_obj_remove_style_all(bUp);
    lv_obj_set_pos(bUp, 4, 68);
    lv_obj_set_size(bUp, 62, 54);
    lv_obj_set_style_opa(bUp, LV_OPA_60, LV_STATE_PRESSED);
    makeAlphaIcon(bUp, &img_ic_up, 13, 9, &stIconWhite_);
    lv_obj_add_event_cb(bUp, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      if (s->filePage_ > 0) { s->filePage_--; s->populateFileGrid(); }
    }, LV_EVENT_CLICKED, nullptr);

    lblFilePage_ = lv_label_create(fileNavBar_);
    lv_obj_set_style_text_color(lblFilePage_, lv_color_white(), 0);
    lv_obj_set_style_text_font(lblFilePage_, &lv_font_montserrat_16, 0);
    lv_obj_set_pos(lblFilePage_, 0, 136);
    lv_obj_set_width(lblFilePage_, 70);
    lv_obj_set_style_text_align(lblFilePage_, LV_TEXT_ALIGN_CENTER, 0);
    lv_label_set_text(lblFilePage_, "1 / 1");

    lv_obj_t* bDn = lv_btn_create(fileNavBar_);
    lv_obj_remove_style_all(bDn);
    lv_obj_set_pos(bDn, 4, 174);
    lv_obj_set_size(bDn, 62, 54);
    lv_obj_set_style_opa(bDn, LV_OPA_60, LV_STATE_PRESSED);
    makeAlphaIcon(bDn, &img_ic_down, 13, 9, &stIconWhite_);
    lv_obj_add_event_cb(bDn, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      int totalPages = max(1, ((int)s->bridge_->sdFiles.size() + 5) / 6);
      if (s->filePage_ + 1 < totalPages) { s->filePage_++; s->populateFileGrid(); }
    }, LV_EVENT_CLICKED, nullptr);
  }

  // ---- Screen 4: ENGRAVING PROGRESS (Elapsed + Remaining Time!) ----
  void buildEngravingPage() {
    lv_obj_t* p = pages_[PAGE_ENGRAVING];

    lv_obj_t* topBar = makeCard(p, 16, 54, 448, 56, 10);
    lv_obj_t* bPause = makeBtn(topBar, 12, 9, 134, 38, "Pause", &stBtnPri_, &lv_font_montserrat_14, &lblEngPause_);
    lv_obj_add_event_cb(bPause, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      if (s->bridge_->sdJobPaused) s->bridge_->resumeSdJob();
      else s->bridge_->pauseSdJob();
      s->markDirty();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bStop = makeBtn(topBar, 157, 9, 134, 38, "Stop", &stBtnRed_, &lv_font_montserrat_14, &lblEngStop_);
    lv_obj_add_event_cb(bStop, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_, 26);
      instance_->bridge_->stopSdJob(true);
      instance_->showPage(PAGE_FILES);
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bTune = makeBtn(topBar, 302, 9, 134, 38, "Tune", &stBtnOrange_, &lv_font_montserrat_14, &lblEngTune_);
    lv_obj_add_event_cb(bTune, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->showPage(PAGE_TUNE);
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* progCard = makeCard(p, 16, 120, 448, 108, 10);
    lblEngFile_ = lv_label_create(progCard);
    lv_obj_add_style(lblEngFile_, &stInk_, 0);
    lv_obj_set_style_text_font(lblEngFile_, &lv_font_montserrat_16, 0);
    lv_obj_set_pos(lblEngFile_, 16, 10);
    lv_obj_set_width(lblEngFile_, 416);
    lv_label_set_long_mode(lblEngFile_, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_align(lblEngFile_, LV_TEXT_ALIGN_CENTER, 0);

    lblEngPct_  = makeLabel(progCard, 18, 42, "0%", &stBlueTxt_, &lv_font_montserrat_18);
    lblEngTime_ = lv_label_create(progCard);
    lv_obj_add_style(lblEngTime_, &stDim_, 0);
    lv_obj_set_style_text_font(lblEngTime_, &lv_font_montserrat_14, 0);
    lv_obj_set_pos(lblEngTime_, 110, 44);
    lv_obj_set_width(lblEngTime_, 320);
    lv_obj_set_style_text_align(lblEngTime_, LV_TEXT_ALIGN_RIGHT, 0);
    lv_label_set_text(lblEngTime_, "00:00:00  |  Left: --:--:--");

    barEngProg_ = lv_bar_create(progCard);
    lv_obj_set_pos(barEngProg_, 18, 74);
    lv_obj_set_size(barEngProg_, 412, 18);
    lv_bar_set_range(barEngProg_, 0, 100);
    lv_obj_set_style_radius(barEngProg_, 9, 0);
    lv_obj_set_style_radius(barEngProg_, 9, LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(barEngProg_, col(0x3C4452), 0);
    lv_obj_set_style_bg_color(barEngProg_, col(0x4882EE), LV_PART_INDICATOR);

    lv_obj_t* cF = makeCard(p, 16, 238, 218, 68, 10);
    makeLabel(cF, 16, 10, "Speed (F)", &stDim_, &lv_font_montserrat_12);
    lblEngF_ = makeLabel(cF, 16, 30, "0 mm/min (100%)", &stBlueTxt_, &lv_font_montserrat_16);

    lv_obj_t* cS = makeCard(p, 246, 238, 218, 68, 10);
    makeLabel(cS, 16, 10, "Power (S)", &stDim_, &lv_font_montserrat_12);
    lblEngS_ = makeLabel(cS, 16, 30, "S 0 (100%)", &stOrangeTxt_, &lv_font_montserrat_16);
  }

  // ---- Screen 5: TUNE ----
  void buildTunePage() {
    lv_obj_t* p = pages_[PAGE_TUNE];

    lv_obj_t* cp = makeCard(p, 16, 58, 448, 114, 10);
    lblTunePwrH_ = makeLabel(cp, 16, 14, "Laser Power Override", &stInk_, &lv_font_montserrat_16);
    lblTunePwr_  = makeLabel(cp, 260, 14, "100%", &stOrangeTxt_, &lv_font_montserrat_18);
    lv_obj_t* bRp = makeBtn(cp, 344, 10, 90, 28, "Reset", &stSoft_, &lv_font_montserrat_12);
    lv_obj_add_style(lv_obj_get_child(bRp, 0), &stInk_, 0);
    lv_obj_add_event_cb(bRp, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->bridge_->setPowerOverride(100);
      instance_->markDirty();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bPm = makeBtn(cp, 16, 56, 62, 40, "-10%", &stBtnOrange_, &lv_font_montserrat_14);
    lv_obj_add_event_cb(bPm, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->bridge_->setPowerOverride(instance_->bridge_->ovPower - 10);
      instance_->markDirty();
    }, LV_EVENT_CLICKED, nullptr);

    sldTunePwr_ = lv_slider_create(cp);
    lv_obj_set_pos(sldTunePwr_, 94, 70);
    lv_obj_set_size(sldTunePwr_, 260, 12);
    lv_slider_set_range(sldTunePwr_, 10, 200);
    lv_slider_set_value(sldTunePwr_, 100, LV_ANIM_OFF);
    lv_obj_set_style_bg_color(sldTunePwr_, col(0xEE8A34), LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(sldTunePwr_, col(0xEE8A34), LV_PART_KNOB);
    lv_obj_add_event_cb(sldTunePwr_, [](lv_event_t*) {
      instance_->bridge_->setPowerOverride(lv_slider_get_value(instance_->sldTunePwr_));
      instance_->markDirty();
    }, LV_EVENT_RELEASED, nullptr);

    lv_obj_t* bPp = makeBtn(cp, 370, 56, 62, 40, "+10%", &stBtnOrange_, &lv_font_montserrat_14);
    lv_obj_add_event_cb(bPp, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->bridge_->setPowerOverride(instance_->bridge_->ovPower + 10);
      instance_->markDirty();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* cs = makeCard(p, 16, 184, 448, 114, 10);
    lblTuneSpdH_ = makeLabel(cs, 16, 14, "Feed Speed Override", &stInk_, &lv_font_montserrat_16);
    lblTuneSpd_  = makeLabel(cs, 260, 14, "100%", &stBlueTxt_, &lv_font_montserrat_18);
    lv_obj_t* bRs = makeBtn(cs, 344, 10, 90, 28, "Reset", &stSoft_, &lv_font_montserrat_12);
    lv_obj_add_style(lv_obj_get_child(bRs, 0), &stInk_, 0);
    lv_obj_add_event_cb(bRs, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->bridge_->setFeedOverride(100);
      instance_->markDirty();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bSm = makeBtn(cs, 16, 56, 62, 40, "-10%", &stBtnPri_, &lv_font_montserrat_14);
    lv_obj_add_event_cb(bSm, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->bridge_->setFeedOverride(instance_->bridge_->ovFeed - 10);
      instance_->markDirty();
    }, LV_EVENT_CLICKED, nullptr);

    sldTuneSpd_ = lv_slider_create(cs);
    lv_obj_set_pos(sldTuneSpd_, 94, 70);
    lv_obj_set_size(sldTuneSpd_, 260, 12);
    lv_slider_set_range(sldTuneSpd_, 10, 200);
    lv_slider_set_value(sldTuneSpd_, 100, LV_ANIM_OFF);
    lv_obj_set_style_bg_color(sldTuneSpd_, col(0x4882EE), LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(sldTuneSpd_, col(0x4882EE), LV_PART_KNOB);
    lv_obj_add_event_cb(sldTuneSpd_, [](lv_event_t*) {
      instance_->bridge_->setFeedOverride(lv_slider_get_value(instance_->sldTuneSpd_));
      instance_->markDirty();
    }, LV_EVENT_RELEASED, nullptr);

    lv_obj_t* bSp = makeBtn(cs, 370, 56, 62, 40, "+10%", &stBtnPri_, &lv_font_montserrat_14);
    lv_obj_add_event_cb(bSp, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->bridge_->setFeedOverride(instance_->bridge_->ovFeed + 10);
      instance_->markDirty();
    }, LV_EVENT_CLICKED, nullptr);
  }

  // ---- Screen 6: SET UP ----
  void buildSetupPage() {
    lv_obj_t* p = pages_[PAGE_SETUP];

    auto makeTopTile = [&](int x, const lv_img_dsc_t* ic, const char* lbl, lv_obj_t** lblOut, PageId target) {
      lv_obj_t* c = makeCard(p, x, 56, 144, 100, 10);
      lv_obj_add_flag(c, LV_OBJ_FLAG_CLICKABLE);
      lv_obj_set_style_opa(c, LV_OPA_80, LV_STATE_PRESSED);
      makeAlphaIcon(c, ic, (144 - 44) / 2, 16, &stIconBlue_);
      lv_obj_t* l = lv_label_create(c);
      lv_obj_add_style(l, &stInk_, 0);
      lv_obj_set_style_text_font(l, &lv_font_montserrat_14, 0);
      lv_label_set_text(l, lbl);
      lv_obj_align(l, LV_ALIGN_BOTTOM_MID, 0, -12);
      *lblOut = l;
      lv_obj_add_event_cb(c, [](lv_event_t* e) {
        ts1Beep(*instance_->cfg_);
        instance_->showPage((PageId)(intptr_t)lv_event_get_user_data(e));
      }, LV_EVENT_CLICKED, (void*)(intptr_t)target);
    };

    makeTopTile(16,  &img_ic_lang,       "Language", &lblSetLang_,  PAGE_LANG);
    makeTopTile(168, &img_ic_wifi_tower, "Wi-Fi",    &lblSetWifi_,  PAGE_WIFI);
    makeTopTile(320, &img_ic_about,      "About",    &lblSetAbout_, PAGE_ABOUT);

    lv_obj_t* cBeep = makeCard(p, 16, 166, 220, 74, 10);
    makeAlphaIcon(cBeep, &img_ic_buzzer, 16, 21, &stIconBlue_);
    lblSetBeep_ = makeLabel(cBeep, 58, 27, "Buzzer", &stInk_, &lv_font_montserrat_16);
    swBeep_ = lv_switch_create(cBeep);
    lv_obj_set_pos(swBeep_, 146, 22);
    lv_obj_set_size(swBeep_, 58, 30);
    lv_obj_set_style_anim_time(swBeep_, 0, 0);
    lv_obj_set_style_bg_color(swBeep_, col(0x3ABC76), LV_PART_INDICATOR | LV_STATE_CHECKED);
    lv_obj_add_event_cb(swBeep_, [](lv_event_t*) {
      instance_->cfg_->beep_enabled = lv_obj_has_state(instance_->swBeep_, LV_STATE_CHECKED);
      instance_->cfg_->save();
      ts1Beep(*instance_->cfg_);
    }, LV_EVENT_VALUE_CHANGED, nullptr);

    lv_obj_t* cDark = makeCard(p, 244, 166, 220, 74, 10);
    makeAlphaIcon(cDark, &img_ic_moon, 16, 21, &stIconBlue_);
    lblSetDark_ = makeLabel(cDark, 58, 27, "Dark UI", &stInk_, &lv_font_montserrat_16);
    swDark_ = lv_switch_create(cDark);
    lv_obj_set_pos(swDark_, 146, 22);
    lv_obj_set_size(swDark_, 58, 30);
    lv_obj_set_style_anim_time(swDark_, 0, 0);
    lv_obj_set_style_bg_color(swDark_, col(0x3ABC76), LV_PART_INDICATOR | LV_STATE_CHECKED);
    lv_obj_add_event_cb(swDark_, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->cfg_->dark_mode = lv_obj_has_state(instance_->swDark_, LV_STATE_CHECKED);
      instance_->cfg_->save();
      instance_->applyTheme();
    }, LV_EVENT_VALUE_CHANGED, nullptr);

    lv_obj_t* cBl = makeCard(p, 16, 250, 448, 56, 10);
    makeAlphaIcon(cBl, &img_ic_sun, 16, 15, &stIconBlue_);
    lblSetBright_ = makeLabel(cBl, 52, 18, "Brightness", &stInk_, &lv_font_montserrat_16);

    sldBright_ = lv_slider_create(cBl);
    lv_obj_set_pos(sldBright_, 156, 22);
    lv_obj_set_size(sldBright_, 220, 12);
    lv_slider_set_range(sldBright_, 15, 100);
    lv_obj_set_style_bg_color(sldBright_, col(0x4882EE), LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(sldBright_, col(0x4882EE), LV_PART_KNOB);
    lv_obj_add_event_cb(sldBright_, [](lv_event_t*) {
      uint8_t v = (uint8_t)lv_slider_get_value(instance_->sldBright_);
      instance_->cfg_->brightness_pct = v;
      ts1SetBrightness(v);
      char b[12]; snprintf(b, sizeof(b), "%u%%", v);
      lv_label_set_text(instance_->lblBrightPct_, b);
    }, LV_EVENT_VALUE_CHANGED, nullptr);
    lv_obj_add_event_cb(sldBright_, [](lv_event_t*) {
      instance_->cfg_->save();
    }, LV_EVENT_RELEASED, nullptr);

    lblBrightPct_ = makeLabel(cBl, 392, 18, "100%", &stBlueTxt_, &lv_font_montserrat_16);
  }

  // ---- Screen 7: TWO-TAB WI-FI (STA & AP Buttons Fixed — NEVER Wipe Pos/Size!) ----
  void buildWifiPage() {
    lv_obj_t* p = pages_[PAGE_WIFI];

    lv_obj_t* seg = lv_obj_create(p);
    lv_obj_remove_style_all(seg);
    lv_obj_add_style(seg, &stSoft_, 0);
    lv_obj_set_pos(seg, 16, 50);
    lv_obj_set_size(seg, 448, 38);
    lv_obj_clear_flag(seg, LV_OBJ_FLAG_SCROLLABLE);

    btnWifiSta_ = makeBtn(seg, 4, 4, 218, 30, "STA (Router Wi-Fi)", &stBtnPri_, &lv_font_montserrat_14, &lblWifiSta_);
    lv_obj_add_event_cb(btnWifiSta_, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->wifiTabAp_ = false;
      instance_->updateWifiTabVisuals();
    }, LV_EVENT_CLICKED, nullptr);

    btnWifiAp_ = makeBtn(seg, 226, 4, 218, 30, "AP (Hotspot)", &stBtnPri_, &lv_font_montserrat_14, &lblWifiAp_);
    lv_obj_add_event_cb(btnWifiAp_, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->wifiTabAp_ = true;
      instance_->updateWifiTabVisuals();
    }, LV_EVENT_CLICKED, nullptr);

    // STA Pane
    paneWifiSta_ = lv_obj_create(p);
    lv_obj_remove_style_all(paneWifiSta_);
    lv_obj_set_pos(paneWifiSta_, 16, 94);
    lv_obj_set_size(paneWifiSta_, 448, 216);
    lv_obj_clear_flag(paneWifiSta_, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t* staCard = makeCard(paneWifiSta_, 0, 0, 448, 56, 9);
    lblStaSsid_ = makeLabel(staCard, 12, 8,  "Router: (none)", &stInk_, &lv_font_montserrat_14);
    lblStaIp_   = makeLabel(staCard, 12, 30, "IP: --  |  TCP :23 / :8080", &stGreenTxt_, &lv_font_montserrat_12);

    lv_obj_t* bScan = makeBtn(staCard, 330, 10, 108, 36, "Scan Wi-Fi", &stBtnPri_, &lv_font_montserrat_14, &lblScanBtn_);
    lv_obj_add_event_cb(bScan, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->runWifiScan();
    }, LV_EVENT_CLICKED, nullptr);

    listWifiNets_ = lv_obj_create(paneWifiSta_);
    lv_obj_remove_style_all(listWifiNets_);
    lv_obj_add_style(listWifiNets_, &stCard_, 0);
    lv_obj_set_pos(listWifiNets_, 0, 62);
    lv_obj_set_size(listWifiNets_, 448, 152);
    lv_obj_set_style_pad_all(listWifiNets_, 6, 0);
    lv_obj_set_style_pad_row(listWifiNets_, 5, 0);
    lv_obj_set_flex_flow(listWifiNets_, LV_FLEX_FLOW_COLUMN);
    makeLabel(listWifiNets_, 8, 8, "Tap 'Scan Wi-Fi' to list nearby 2.4 GHz networks.", &stDim_, &lv_font_montserrat_14);

    // AP Pane
    paneWifiAp_ = lv_obj_create(p);
    lv_obj_remove_style_all(paneWifiAp_);
    lv_obj_set_pos(paneWifiAp_, 16, 94);
    lv_obj_set_size(paneWifiAp_, 448, 216);
    lv_obj_clear_flag(paneWifiAp_, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t* apSwCard = makeCard(paneWifiAp_, 0, 0, 448, 54, 9);
    lblApToggle_ = makeLabel(apSwCard, 14, 17, "Enable Direct AP Hotspot", &stInk_, &lv_font_montserrat_16);
    swApEnable_ = lv_switch_create(apSwCard);
    lv_obj_set_pos(swApEnable_, 374, 12);
    lv_obj_set_size(swApEnable_, 58, 30);
    lv_obj_set_style_anim_time(swApEnable_, 0, 0);
    lv_obj_set_style_bg_color(swApEnable_, col(0x3ABC76), LV_PART_INDICATOR | LV_STATE_CHECKED);
    lv_obj_add_event_cb(swApEnable_, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->cfg_->ap_enabled = lv_obj_has_state(instance_->swApEnable_, LV_STATE_CHECKED);
      instance_->cfg_->save();
      instance_->wifiReconnectRequested = true;
    }, LV_EVENT_VALUE_CHANGED, nullptr);

    lv_obj_t* apNameCard = makeCard(paneWifiAp_, 0, 62, 448, 64, 9);
    lv_obj_add_flag(apNameCard, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_style_opa(apNameCard, LV_OPA_80, LV_STATE_PRESSED);
    makeLabel(apNameCard, 14, 10, "AP Name (tap to edit)", &stDim_, &lv_font_montserrat_12);
    lblApNameVal_ = makeLabel(apNameCard, 14, 30, DEFAULT_AP, &stInk_, &lv_font_montserrat_18);
    lv_obj_add_event_cb(apNameCard, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->openKeyboard(KB_AP_NAME, instance_->cfg_->ap_name, false);
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* apIpCard = makeCard(paneWifiAp_, 0, 134, 218, 76, 9);
    makeLabel(apIpCard, 14, 12, "Hotspot IP", &stDim_, &lv_font_montserrat_12);
    makeLabel(apIpCard, 14, 34, "192.168.4.1", &stBlueTxt_, &lv_font_montserrat_18);

    lv_obj_t* apPortCard = makeCard(paneWifiAp_, 230, 134, 218, 76, 9);
    makeLabel(apPortCard, 14, 12, "TCP Ports (Direct / Bridge)", &stDim_, &lv_font_montserrat_12);
    makeLabel(apPortCard, 14, 34, "23  /  8080", &stOrangeTxt_, &lv_font_montserrat_18);
  }

  // ---- Screen 8: LANGUAGE (All 7 Languages Including Native Simplified Chinese!) ----
  void buildLangPage() {
    lv_obj_t* p = pages_[PAGE_LANG];
    static const char* names[7] = {"English", "\xE7\xAE\x80\xE4\xBD\x93\xE4\xB8\xAD\xE6\x96\x87", "Francais", "Deutsch", "Espanol", "Italiano", "Polski"};
    for (int i = 0; i < 7; i++) {
      int colIdx = i % 2;
      int rowIdx = i / 2;
      const lv_font_t* f = (i == 1) ? &ts1_font_zh_16 : &lv_font_montserrat_16;
      lv_obj_t* b = makeBtn(p, 16 + colIdx * 228, 56 + rowIdx * 62, 220, 52, names[i], &stCard_, f, &lblLangs_[i]);
      lv_obj_add_event_cb(b, [](lv_event_t* e) {
        int idx = (int)(intptr_t)lv_event_get_user_data(e);
        static const char* codes[7] = {"en", "zh", "fr", "de", "es", "it", "pl"};
        ts1Beep(*instance_->cfg_);
        instance_->cfg_->lang = codes[idx];
        instance_->cfg_->save();
        instance_->applyLanguage();
      }, LV_EVENT_CLICKED, (void*)(intptr_t)i);
      btnLangs_[i] = b;
    }
  }

  // ---- Screen 9: ABOUT (Mentions Both Custom FW v2.2 & Official Stock Ref 1.1.32!) ----
  void buildAboutPage() {
    lv_obj_t* p = pages_[PAGE_ABOUT];

    lv_obj_t* card = lv_obj_create(p);
    lv_obj_remove_style_all(card);
    lv_obj_set_pos(card, 16, 54);
    lv_obj_set_size(card, 448, 250);
    lv_obj_set_style_bg_color(card, col(0x2C60E0), 0);
    lv_obj_set_style_bg_opa(card, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(card, 12, 0);
    lv_obj_clear_flag(card, LV_OBJ_FLAG_SCROLLABLE);

    auto wLbl = [&](int x, int y, const char* txt, const lv_font_t* f) {
      lv_obj_t* l = lv_label_create(card);
      lv_obj_set_style_text_color(l, lv_color_white(), 0);
      lv_obj_set_style_text_font(l, f, 0);
      lv_label_set_text(l, txt);
      lv_obj_set_pos(l, x, y);
    };
    char fwLine[48], refLine[40], verLine[48];
    snprintf(fwLine,  sizeof(fwLine),  "FW: LightBridge TS1 v%s", FW_VERSION);
    snprintf(refLine, sizeof(refLine), "Stock Ref: VER %s",       STOCK_REF_VERSION);
    snprintf(verLine, sizeof(verLine), "VER:%s (Ref %s)",         FW_VERSION, STOCK_REF_VERSION);
    wLbl(18, 22,  "SCULPFUN TS1",                 &lv_font_montserrat_20);
    wLbl(18, 56,  fwLine,                         &lv_font_montserrat_14);
    wLbl(18, 80,  "Custom Open-Source FW",        &lv_font_montserrat_14);
    wLbl(18, 104, refLine,                        &lv_font_montserrat_14);
    wLbl(18, 134, "Board: Screen V1.1 (STM32)",   &lv_font_montserrat_14);
    wLbl(18, 162, "Direct TCP: :23 | Bridge: :8080",&lv_font_montserrat_14);
    wLbl(18, 188, "WebUI: :80  |  WS: :81",       &lv_font_montserrat_14);
    wLbl(18, 218, verLine,                        &lv_font_montserrat_14);

    lv_obj_t* qrBg = lv_obj_create(card);
    lv_obj_remove_style_all(qrBg);
    lv_obj_set_pos(qrBg, 260, 42);
    lv_obj_set_size(qrBg, 170, 160);
    lv_obj_set_style_bg_color(qrBg, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(qrBg, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(qrBg, 10, 0);
    lv_obj_t* qrImg = lv_img_create(qrBg);
    lv_img_set_src(qrImg, &img_qr_about);
    lv_obj_center(qrImg);
  }

  // =========================================================================
  // MODAL OVERLAYS
  // =========================================================================

  // Tight-bounded popup container (ONLY invalidates the popup rectangle — ZERO 480x320 full-screen curtain!)
  lv_obj_t* makePopupBox(int x, int y, int w, int h, bool translucent) {
    lv_obj_t* box = lv_obj_create(root_);
    lv_obj_remove_style_all(box);
    lv_obj_set_pos(box, x, y);
    lv_obj_set_size(box, w, h);
    if (translucent) {
      lv_obj_set_style_bg_color(box, col(0x222A38), 0);
      lv_obj_set_style_bg_opa(box, LV_OPA_80, 0);
      lv_obj_set_style_radius(box, 10, 0);
    } else {
      lv_obj_add_style(box, &stCard_, 0);
      lv_obj_set_style_radius(box, 12, 0);
      lv_obj_set_style_border_width(box, 2, 0);
      lv_obj_set_style_border_color(box, col(0x4882EE), 0);
    }
    lv_obj_clear_flag(box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(box, LV_OBJ_FLAG_HIDDEN);
    return box;
  }

  void buildGoToModal() {
    ovGoTo_ = makePopupBox(32, 14, 416, 292, false);
    lv_obj_t* card = ovGoTo_;

    boxGoX_ = makeCard(card, 14, 12, 188, 42, 7);
    lv_obj_add_flag(boxGoX_, LV_OBJ_FLAG_CLICKABLE);
    makeLabel(boxGoX_, 10, 10, "X:", &stBlueTxt_, &lv_font_montserrat_16);
    lblGoX_ = makeLabel(boxGoX_, 34, 11, "Enter X", &stDim_, &lv_font_montserrat_16);
    lv_obj_add_event_cb(boxGoX_, [](lv_event_t*) {
      instance_->goActiveY_ = false;
      instance_->refreshGoToFields();
    }, LV_EVENT_CLICKED, nullptr);

    boxGoY_ = makeCard(card, 214, 12, 188, 42, 7);
    lv_obj_add_flag(boxGoY_, LV_OBJ_FLAG_CLICKABLE);
    makeLabel(boxGoY_, 10, 10, "Y:", &stBlueTxt_, &lv_font_montserrat_16);
    lblGoY_ = makeLabel(boxGoY_, 34, 11, "Enter Y", &stDim_, &lv_font_montserrat_16);
    lv_obj_add_event_cb(boxGoY_, [](lv_event_t*) {
      instance_->goActiveY_ = true;
      instance_->refreshGoToFields();
    }, LV_EVENT_CLICKED, nullptr);

    static const char* keys[12] = {"1","2","3","DEL","4","5","6",".","7","8","9","-"};
    for (int i = 0; i < 12; i++) {
      int r = i / 4, c = i % 4;
      lv_style_t* st = (c == 3) ? &stKbMod_ : &stBtnPri_;
      lv_obj_t* b = makeBtn(card, 14 + c * 99, 64 + r * 54, 91, 46, keys[i], st, &lv_font_montserrat_20);
      lv_obj_add_event_cb(b, [](lv_event_t* e) {
        TS1Ui* s = instance_;
        ts1Beep(*s->cfg_);
        const char* k = (const char*)lv_event_get_user_data(e);
        String& dst = s->goActiveY_ ? s->goStrY_ : s->goStrX_;
        if (strcmp(k, "DEL") == 0) {
          if (dst.length() > 0) dst.remove(dst.length() - 1);
        } else if (strcmp(k, ".") == 0) {
          if (dst.indexOf('.') < 0 && dst.length() < 7) dst += (dst.length() == 0 ? "0." : ".");
        } else if (strcmp(k, "-") == 0) {
          if (dst.length() == 0) dst = "-";
        } else {
          if (dst.length() < 7) dst += k;
        }
        s->refreshGoToFields();
      }, LV_EVENT_CLICKED, (void*)keys[i]);
    }

    lv_obj_t* bCan = makeBtn(card, 14, 226, 120, 50, "Cancel", &stKbMod_, &lv_font_montserrat_16);
    lv_obj_add_event_cb(bCan, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      lv_obj_add_flag(instance_->ovGoTo_, LV_OBJ_FLAG_HIDDEN);
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bZero = makeBtn(card, 142, 226, 132, 50, "0", &stBtnPri_, &lv_font_montserrat_20);
    lv_obj_add_event_cb(bZero, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      String& dst = s->goActiveY_ ? s->goStrY_ : s->goStrX_;
      if (dst.length() < 7) dst += "0";
      s->refreshGoToFields();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bOk = makeBtn(card, 282, 226, 120, 50, "Go To", &stBtnGreen_, &lv_font_montserrat_16);
    lv_obj_add_event_cb(bOk, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      if (s->goStrX_.length() > 0 || s->goStrY_.length() > 0) {
        float tx = s->goStrX_.length() ? s->goStrX_.toFloat() : s->bridge_->wx;
        float ty = s->goStrY_.length() ? s->goStrY_.toFloat() : s->bridge_->wy;
        s->bridge_->sendGoTo(tx, ty);
      }
      lv_obj_add_flag(s->ovGoTo_, LV_OBJ_FLAG_HIDDEN);
    }, LV_EVENT_CLICKED, nullptr);
  }

  void openGoToModal() {
    goStrX_ = "";
    goStrY_ = "";
    goActiveY_ = false;
    refreshGoToFields();
    lv_obj_clear_flag(ovGoTo_, LV_OBJ_FLAG_HIDDEN);
  }

  void refreshGoToFields() {
    lv_color_t activeCol = col(cfg_->dark_mode ? 0x4882EE : 0x2C60E0);
    lv_color_t idleCol   = col(cfg_->dark_mode ? 0x4C566A : 0xD6DEEA);
    lv_obj_set_style_border_width(boxGoX_, goActiveY_ ? 1 : 2, 0);
    lv_obj_set_style_border_color(boxGoX_, goActiveY_ ? idleCol : activeCol, 0);
    lv_obj_set_style_border_width(boxGoY_, goActiveY_ ? 2 : 1, 0);
    lv_obj_set_style_border_color(boxGoY_, goActiveY_ ? activeCol : idleCol, 0);

    if (goStrX_.length() > 0) {
      lv_label_set_text(lblGoX_, goStrX_.c_str());
      lv_obj_set_style_text_color(lblGoX_, col(cfg_->dark_mode ? 0xECEFF4 : 0x222834), 0);
    } else {
      lv_label_set_text(lblGoX_, "Enter X");
      lv_obj_set_style_text_color(lblGoX_, col(0x8893A4), 0);
    }
    if (goStrY_.length() > 0) {
      lv_label_set_text(lblGoY_, goStrY_.c_str());
      lv_obj_set_style_text_color(lblGoY_, col(cfg_->dark_mode ? 0xECEFF4 : 0x222834), 0);
    } else {
      lv_label_set_text(lblGoY_, "Enter Y");
      lv_obj_set_style_text_color(lblGoY_, col(0x8893A4), 0);
    }
  }

  void buildFileHintModal() {
    ovFileHint_ = makePopupBox(56, 42, 368, 236, true);
    lv_obj_t* box = ovFileHint_;

    lblHintTitle_ = lv_label_create(box);
    lv_obj_set_style_text_color(lblHintTitle_, lv_color_white(), 0);
    lv_obj_set_style_text_font(lblHintTitle_, &lv_font_montserrat_16, 0);
    lv_obj_set_pos(lblHintTitle_, 16, 14);
    lv_obj_set_width(lblHintTitle_, 336);
    lv_label_set_long_mode(lblHintTitle_, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_align(lblHintTitle_, LV_TEXT_ALIGN_CENTER, 0);

    lv_obj_t* bDel = makeBtn(box, 22, 54, 152, 48, "Delete", &stBtnRed_, &lv_font_montserrat_16, &lblHintDel_);
    lv_obj_add_event_cb(bDel, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      s->bridge_->deleteSdFile(s->selFilePath_);
      lv_obj_add_flag(s->ovFileHint_, LV_OBJ_FLAG_HIDDEN);
      s->populateFileGrid();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bStart = makeBtn(box, 194, 54, 152, 48, "Start", &stBtnGreen_, &lv_font_montserrat_16, &lblHintStart_);
    lv_obj_add_event_cb(bStart, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      lv_obj_add_flag(s->ovFileHint_, LV_OBJ_FLAG_HIDDEN);
      if (s->bridge_->startSdJob(s->selFilePath_)) {
        s->showPage(PAGE_ENGRAVING);
      }
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bCancel = makeBtn(box, 22, 114, 152, 48, "Cancel", &stKbMod_, &lv_font_montserrat_16, &lblHintCan_);
    lv_obj_add_event_cb(bCancel, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      lv_obj_add_flag(instance_->ovFileHint_, LV_OBJ_FLAG_HIDDEN);
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bFrame = makeBtn(box, 194, 114, 152, 48, "Frame", &stBtnPri_, &lv_font_montserrat_16, &lblHintFrm_);
    lv_obj_add_event_cb(bFrame, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      lv_obj_add_flag(s->ovFileHint_, LV_OBJ_FLAG_HIDDEN);
      s->bridge_->startFrameFile(s->selFilePath_, s->cfg_->continuous_frame);
    }, LV_EVENT_CLICKED, nullptr);

    chkContFrame_ = lv_checkbox_create(box);
    lv_checkbox_set_text(chkContFrame_, "Continuous");
    lv_obj_set_pos(chkContFrame_, 196, 178);
    lv_obj_set_style_text_color(chkContFrame_, lv_color_white(), 0);
    lv_obj_set_style_text_font(chkContFrame_, &lv_font_montserrat_16, 0);
    lv_obj_add_event_cb(chkContFrame_, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->cfg_->continuous_frame = lv_obj_has_state(instance_->chkContFrame_, LV_STATE_CHECKED);
      instance_->cfg_->save();
    }, LV_EVENT_VALUE_CHANGED, nullptr);
  }

  void openFileHintModal() {
    lv_label_set_text(lblHintTitle_, selFileName_.c_str());
    if (cfg_->continuous_frame) lv_obj_add_state(chkContFrame_, LV_STATE_CHECKED);
    else                        lv_obj_clear_state(chkContFrame_, LV_STATE_CHECKED);
    lv_obj_clear_flag(ovFileHint_, LV_OBJ_FLAG_HIDDEN);
  }

  void buildFramingModal() {
    ovFraming_ = makePopupBox(70, 68, 340, 184, true);
    lv_obj_t* box = ovFraming_;

    lblFramingFile_ = lv_label_create(box);
    lv_obj_set_style_text_color(lblFramingFile_, lv_color_white(), 0);
    lv_obj_set_style_text_font(lblFramingFile_, &lv_font_montserrat_16, 0);
    lv_obj_set_pos(lblFramingFile_, 16, 18);
    lv_obj_set_width(lblFramingFile_, 308);
    lv_label_set_long_mode(lblFramingFile_, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_align(lblFramingFile_, LV_TEXT_ALIGN_CENTER, 0);

    lblFramingSub_ = lv_label_create(box);
    lv_obj_set_style_text_color(lblFramingSub_, col(0xEE8A34), 0);
    lv_obj_set_style_text_font(lblFramingSub_, &lv_font_montserrat_18, 0);
    lv_obj_set_pos(lblFramingSub_, 16, 56);
    lv_obj_set_width(lblFramingSub_, 308);
    lv_obj_set_style_text_align(lblFramingSub_, LV_TEXT_ALIGN_CENTER, 0);

    lv_obj_t* bStop = makeBtn(box, 90, 110, 160, 48, "Stop", &stBtnRed_, &lv_font_montserrat_18);
    lv_obj_add_event_cb(bStop, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_, 24);
      instance_->bridge_->stopFrame(true);
      instance_->showFramingModal(false);
    }, LV_EVENT_CLICKED, nullptr);
  }

  void showFramingModal(bool show) {
    framingModalVisible_ = show;
    if (show) {
      lv_label_set_text(lblFramingFile_, bridge_->frameFileName.c_str());
      lv_label_set_text(lblFramingSub_, bridge_->framingContinuous ? "Continuous framing..." : "Is framing!");
      lv_obj_clear_flag(ovFraming_, LV_OBJ_FLAG_HIDDEN);
    } else {
      lv_obj_add_flag(ovFraming_, LV_OBJ_FLAG_HIDDEN);
    }
  }

  void buildWifiPassModal() {
    ovWifiPass_ = makePopupBox(44, 54, 392, 212, true);
    lv_obj_t* box = ovWifiPass_;

    lblPassSsid_ = lv_label_create(box);
    lv_obj_set_style_text_color(lblPassSsid_, lv_color_white(), 0);
    lv_obj_set_style_text_font(lblPassSsid_, &lv_font_montserrat_16, 0);
    lv_obj_set_pos(lblPassSsid_, 18, 16);
    lv_obj_set_width(lblPassSsid_, 356);
    lv_label_set_long_mode(lblPassSsid_, LV_LABEL_LONG_DOT);

    lv_obj_t* pBox = makeCard(box, 18, 56, 274, 46, 7);
    lv_obj_add_flag(pBox, LV_OBJ_FLAG_CLICKABLE);
    lblPassVal_ = makeLabel(pBox, 12, 13, "Tap to enter password", &stDim_, &lv_font_montserrat_16);
    lv_obj_add_event_cb(pBox, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->openKeyboard(KB_WIFI_PASS, instance_->pendingPass_, true);
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bEye = makeBtn(box, 300, 56, 74, 46, "Show", &stKbMod_, &lv_font_montserrat_14, &lblPassEye_);
    lv_obj_add_event_cb(bEye, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->passVisible_ = !instance_->passVisible_;
      instance_->refreshPassModalText();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bCan = makeBtn(box, 18, 136, 170, 50, "Cancel", &stKbMod_, &lv_font_montserrat_16);
    lv_obj_add_event_cb(bCan, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      lv_obj_add_flag(instance_->ovWifiPass_, LV_OBJ_FLAG_HIDDEN);
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bJoin = makeBtn(box, 204, 136, 170, 50, "Join", &stBtnGreen_, &lv_font_montserrat_16);
    lv_obj_add_event_cb(bJoin, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      s->cfg_->wifi_ssid = s->pendingSsid_;
      if (s->pendingPass_.length() > 0) s->cfg_->wifi_pass = s->pendingPass_;
      s->cfg_->save();
      s->wifiReconnectRequested = true;
      lv_obj_add_flag(s->ovWifiPass_, LV_OBJ_FLAG_HIDDEN);
      s->markDirty();
    }, LV_EVENT_CLICKED, nullptr);
  }

  void openWifiPassModal(const String& ssid) {
    pendingSsid_ = ssid;
    pendingPass_ = "";
    passVisible_ = false;
    String title = "Join: " + ssid;
    lv_label_set_text(lblPassSsid_, title.c_str());
    refreshPassModalText();
    lv_obj_clear_flag(ovWifiPass_, LV_OBJ_FLAG_HIDDEN);
  }

  void refreshPassModalText() {
    lv_label_set_text(lblPassEye_, passVisible_ ? "Hide" : "Show");
    if (pendingPass_.length() == 0) {
      lv_label_set_text(lblPassVal_, "Tap to enter password");
      lv_obj_set_style_text_color(lblPassVal_, col(0x8893A4), 0);
    } else if (passVisible_) {
      lv_label_set_text(lblPassVal_, pendingPass_.c_str());
      lv_obj_set_style_text_color(lblPassVal_, col(cfg_->dark_mode ? 0xECEFF4 : 0x222834), 0);
    } else {
      String dots;
      for (size_t i = 0; i < pendingPass_.length() && i < 20; i++) dots += "*";
      lv_label_set_text(lblPassVal_, dots.c_str());
      lv_obj_set_style_text_color(lblPassVal_, col(cfg_->dark_mode ? 0xECEFF4 : 0x222834), 0);
    }
  }

  void buildKeyboardModal() {
    ovKb_ = lv_obj_create(root_);
    lv_obj_remove_style_all(ovKb_);
    lv_obj_add_style(ovKb_, &stKbBg_, 0);
    lv_obj_set_pos(ovKb_, 0, 0);
    lv_obj_set_size(ovKb_, SCR_W, SCR_H);
    lv_obj_clear_flag(ovKb_, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(ovKb_, LV_OBJ_FLAG_HIDDEN);

    lv_obj_t* inpBox = lv_obj_create(ovKb_);
    lv_obj_remove_style_all(inpBox);
    lv_obj_add_style(inpBox, &stKbInp_, 0);
    lv_obj_set_pos(inpBox, 6, 10);
    lv_obj_set_size(inpBox, 394, 42);
    lv_obj_clear_flag(inpBox, LV_OBJ_FLAG_SCROLLABLE);

    lblKbInp_ = lv_label_create(inpBox);
    lv_obj_add_style(lblKbInp_, &stInk_, 0);
    lv_obj_set_style_text_font(lblKbInp_, &lv_font_montserrat_20, 0);
    lv_obj_set_pos(lblKbInp_, 10, 9);
    lv_obj_set_width(lblKbInp_, 374);
    lv_label_set_long_mode(lblKbInp_, LV_LABEL_LONG_CLIP);

    lv_obj_t* bTop = makeBtn(ovKb_, 406, 10, 67, 42, "Show", &stKbMod_, &lv_font_montserrat_14, &lblKbTopBtn_);
    lv_obj_add_event_cb(bTop, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      if (s->kbMask_) {
        s->kbShowPass_ = !s->kbShowPass_;
        s->refreshKbInput();
      } else {
        lv_obj_add_flag(s->ovKb_, LV_OBJ_FLAG_HIDDEN);
      }
    }, LV_EVENT_CLICKED, nullptr);

    for (int i = 0; i < 10; i++) {
      lv_obj_t* k = makeBtn(ovKb_, 6 + i * 47, 60, 44, 58, "q", &stKbKey_, &lv_font_montserrat_24, &kbKeyLbls_[i]);
      lv_obj_add_event_cb(k, kbCharCb, LV_EVENT_CLICKED, (void*)(intptr_t)i);
    }

    for (int i = 0; i < 9; i++) {
      lv_obj_t* k = makeBtn(ovKb_, 6 + i * 47, 124, 44, 58, "a", &stKbKey_, &lv_font_montserrat_24, &kbKeyLbls_[10 + i]);
      lv_obj_add_event_cb(k, kbCharCb, LV_EVENT_CLICKED, (void*)(intptr_t)(10 + i));
    }
    lv_obj_t* bBksp = makeBtn(ovKb_, 6 + 9 * 47, 124, 44, 58, "", &stKbMod_);
    makeAlphaIcon(bBksp, &img_ic_bksp, 4, 11, &stIconWhite_);
    lv_obj_add_event_cb(bBksp, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      if (s->kbText_.length() > 0) s->kbText_.remove(s->kbText_.length() - 1);
      s->refreshKbInput();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bShift = makeBtn(ovKb_, 6, 188, 44, 58, "", &stKbMod_);
    makeAlphaIcon(bShift, &img_ic_shift, 4, 11, &stIconWhite_);
    lv_obj_add_event_cb(bShift, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      s->kbLayer_ = (s->kbLayer_ == 1) ? 0 : 1;
      s->refreshKbLayer();
    }, LV_EVENT_CLICKED, nullptr);

    for (int i = 0; i < 7; i++) {
      lv_obj_t* k = makeBtn(ovKb_, 53 + i * 47, 188, 44, 58, "z", &stKbKey_, &lv_font_montserrat_24, &kbKeyLbls_[19 + i]);
      lv_obj_add_event_cb(k, kbCharCb, LV_EVENT_CLICKED, (void*)(intptr_t)(19 + i));
    }

    lv_obj_t* bClr = makeBtn(ovKb_, 382, 188, 91, 58, "CLR", &stKbMod_, &lv_font_montserrat_18);
    lv_obj_add_event_cb(bClr, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->kbText_ = "";
      instance_->refreshKbInput();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* b123 = makeBtn(ovKb_, 6, 252, 91, 60, "123", &stKbMod_, &lv_font_montserrat_20);
    lv_obj_add_event_cb(b123, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->kbLayer_ = (instance_->kbLayer_ == 2) ? 0 : 2;
      instance_->refreshKbLayer();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bSym = makeBtn(ovKb_, 100, 252, 91, 60, "!@#", &stKbMod_, &lv_font_montserrat_20);
    lv_obj_add_event_cb(bSym, [](lv_event_t*) {
      ts1Beep(*instance_->cfg_);
      instance_->kbLayer_ = (instance_->kbLayer_ == 3) ? 0 : 3;
      instance_->refreshKbLayer();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bSp = makeBtn(ovKb_, 194, 252, 185, 60, "Space", &stKbKey_, &lv_font_montserrat_20);
    lv_obj_add_event_cb(bSp, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      if (s->kbText_.length() < 63) s->kbText_ += ' ';
      s->refreshKbInput();
    }, LV_EVENT_CLICKED, nullptr);

    lv_obj_t* bOk = makeBtn(ovKb_, 382, 252, 91, 60, "OK", &stBtnGreen_, &lv_font_montserrat_20);
    lv_obj_add_event_cb(bOk, [](lv_event_t*) {
      TS1Ui* s = instance_;
      ts1Beep(*s->cfg_);
      lv_obj_add_flag(s->ovKb_, LV_OBJ_FLAG_HIDDEN);
      s->commitKeyboard();
    }, LV_EVENT_CLICKED, nullptr);
  }

  static const char* kbLayerChars(int layer) {
    switch (layer) {
      case 1:  return "QWERTYUIOPASDFGHJKLZXCVBNM";
      case 2:  return "1234567890-/:;()$&@.,?!'\"=";
      case 3:  return "[]{}#%^*+=_\\|~<>.,?!'\"$?@/";
      default: return "qwertyuiopasdfghjklzxcvbnm";
    }
  }

  static void kbCharCb(lv_event_t* e) {
    TS1Ui* s = instance_;
    ts1Beep(*s->cfg_);
    int idx = (int)(intptr_t)lv_event_get_user_data(e);
    const char* map = kbLayerChars(s->kbLayer_);
    if (s->kbText_.length() < 63) {
      s->kbText_ += map[idx];
      s->refreshKbInput();
    }
  }

  void openKeyboard(KbTarget target, const String& initial, bool mask) {
    kbTarget_   = target;
    kbText_     = initial;
    kbMask_     = mask;
    kbShowPass_ = false;
    kbLayer_    = (target == KB_CONSOLE_CMD) ? 1 : 0;
    refreshKbLayer();
    refreshKbInput();
    lv_obj_clear_flag(ovKb_, LV_OBJ_FLAG_HIDDEN);
  }

  void refreshKbLayer() {
    const char* map = kbLayerChars(kbLayer_);
    char buf[2] = {0, 0};
    for (int i = 0; i < 26; i++) {
      buf[0] = map[i];
      lv_label_set_text(kbKeyLbls_[i], buf);
    }
  }

  void refreshKbInput() {
    lv_label_set_text(lblKbTopBtn_, kbMask_ ? (kbShowPass_ ? "Hide" : "Show") : "Cancel");
    if (kbMask_ && !kbShowPass_) {
      String dots;
      for (size_t i = 0; i < kbText_.length(); i++) dots += "*";
      lv_label_set_text(lblKbInp_, dots.c_str());
    } else {
      lv_label_set_text(lblKbInp_, kbText_.c_str());
    }
  }

  void commitKeyboard() {
    if (kbTarget_ == KB_WIFI_PASS) {
      pendingPass_ = kbText_;
      passVisible_ = kbShowPass_;
      refreshPassModalText();
    } else if (kbTarget_ == KB_AP_NAME) {
      String n = kbText_;
      n.trim();
      if (n.length() > 0) {
        if (n.length() > 31) n = n.substring(0, 31);
        cfg_->ap_name = n;
        cfg_->save();
        wifiReconnectRequested = true;
        markDirty();
      }
    } else if (kbTarget_ == KB_CONSOLE_CMD) {
      String cmd = kbText_;
      cmd.trim();
      if (cmd.length() > 0) {
        bridge_->sendConsoleCmd(cmd);
        markDirty();
      }
    }
    kbTarget_ = KB_NONE;
  }

  // =========================================================================
  // INSTANT SNAPPY NAVIGATION & STATE SYNC
  // =========================================================================

  void updateHeaderTitle() {
    if (page_ == PAGE_HOME) return;
    const char* title = "";
    switch (page_) {
      case PAGE_CONTROL:   title = tr(TR_CONTROL);   break;
      case PAGE_CONSOLE:   title = tr(TR_CONSOLE);   break;
      case PAGE_FILES:     title = tr(TR_FILES);     break;
      case PAGE_ENGRAVING: title = tr(TR_ENGRAVING); break;
      case PAGE_TUNE:      title = tr(TR_TUNE);      break;
      case PAGE_SETUP:     title = tr(TR_SETUP);     break;
      case PAGE_WIFI:      title = tr(TR_WIFI);      break;
      case PAGE_LANG:      title = tr(TR_LANGUAGE);  break;
      case PAGE_ABOUT:     title = tr(TR_ABOUT);     break;
      default: break;
    }
    lv_label_set_text(lblHdrTitle_, title);
  }

  void showPage(PageId p) {
    if (page_ == PAGE_CONTROL && p != PAGE_CONTROL && p != PAGE_CONSOLE && bridge_->laserFocusOn) {
      // Safely turn off stationary aiming beam while navigating away,
      // but preserve cfg_->frame_laser_on so Framing follows Control -> Laser selection!
      bridge_->setFocusLaser(false, false);
    }
    // Only toggle old & new page (no loop over 10 screens!)
    lv_obj_add_flag(pages_[page_], LV_OBJ_FLAG_HIDDEN);
    prevPage_ = page_;
    page_ = p;
    lv_obj_clear_flag(pages_[page_], LV_OBJ_FLAG_HIDDEN);

    if (p == PAGE_HOME) {
      lv_obj_add_flag(subHeader_, LV_OBJ_FLAG_HIDDEN);
    } else {
      lv_obj_clear_flag(subHeader_, LV_OBJ_FLAG_HIDDEN);
      updateHeaderTitle();
    }

    if (p == PAGE_FILES) {
      // Avoid slow SD re-scan on every tab switch (user has Refresh button!)
      if (!filesLoadedOnce_ || bridge_->sdFiles.empty()) {
        bridge_->refreshSdFiles("/");
        filesLoadedOnce_ = true;
      }
      populateFileGrid();
    } else if (p == PAGE_CONTROL) {
      updateControlActionIcons();
    } else if (p == PAGE_WIFI) {
      updateWifiTabVisuals();
    } else if (p == PAGE_LANG) {
      updateLangButtonsVisuals();
    }
    // Let LVGL's own display refresh run ONCE cleanly after event finishes (zero black flash, zero double-draw glitch!)
    dirty_ = false;
    refreshDynamicLabels();
  }

  void stepFramePower(float delta) {
    ts1Beep(*cfg_);
    cfg_->frame_power_pct = constrain(roundf((cfg_->frame_power_pct + delta) * 10.0f) / 10.0f, 0.0f, 5.0f);
    cfg_->save();
    bridge_->updateFocusLaserPower();
    markDirty();
  }

  void updateControlActionIcons() {
    bool dk = cfg_->dark_mode;
    bool laserSel = bridge_->laserFocusOn || cfg_->frame_laser_on;
    lv_img_set_src(imgBtnLimit_, bridge_->hardLimitsOn ? (dk ? &img_ic_limit_on_dk : &img_ic_limit_on_lt) : (dk ? &img_ic_limit_dk : &img_ic_limit_lt));
    lv_img_set_src(imgBtnAir_,   bridge_->airAssistOn  ? (dk ? &img_ic_air_on_dk   : &img_ic_air_on_lt)   : (dk ? &img_ic_air_dk   : &img_ic_air_lt));
    lv_img_set_src(imgBtnLaser_, laserSel              ? (dk ? &img_ic_laser_on_dk : &img_ic_laser_on_lt) : (dk ? &img_ic_laser_dk : &img_ic_laser_lt));
    if (laserSel) lv_obj_clear_flag(boxLaserPwr_, LV_OBJ_FLAG_HIDDEN);
    else          lv_obj_add_flag(boxLaserPwr_, LV_OBJ_FLAG_HIDDEN);
  }

  // SAFE style updates (NEVER call lv_obj_remove_style_all after set_pos/set_size!)
  void updateWifiTabVisuals() {
    bool dk = cfg_->dark_mode;
    lv_color_t cBlue = col(dk ? 0x4882EE : 0x2C60E0);
    lv_color_t cSoft = col(dk ? 0x3C4452 : 0xEAEFF7);
    lv_color_t cDim  = col(dk ? 0x9EA8B8 : 0x6C7789);

    if (wifiTabAp_) {
      lv_obj_add_flag(paneWifiSta_, LV_OBJ_FLAG_HIDDEN);
      lv_obj_clear_flag(paneWifiAp_, LV_OBJ_FLAG_HIDDEN);
      lv_obj_set_style_bg_color(btnWifiSta_, cSoft, 0);
      lv_obj_set_style_text_color(lblWifiSta_, cDim, 0);
      lv_obj_set_style_bg_color(btnWifiAp_, cBlue, 0);
      lv_obj_set_style_text_color(lblWifiAp_, lv_color_white(), 0);
    } else {
      lv_obj_clear_flag(paneWifiSta_, LV_OBJ_FLAG_HIDDEN);
      lv_obj_add_flag(paneWifiAp_, LV_OBJ_FLAG_HIDDEN);
      lv_obj_set_style_bg_color(btnWifiSta_, cBlue, 0);
      lv_obj_set_style_text_color(lblWifiSta_, lv_color_white(), 0);
      lv_obj_set_style_bg_color(btnWifiAp_, cSoft, 0);
      lv_obj_set_style_text_color(lblWifiAp_, cDim, 0);
    }
  }

  void updateLangButtonsVisuals() {
    static const char* codes[7] = {"en", "zh", "fr", "de", "es", "it", "pl"};
    bool dk = cfg_->dark_mode;
    lv_color_t cBlue = col(dk ? 0x4882EE : 0x2C60E0);
    lv_color_t cCard = col(dk ? 0x303642 : 0xFFFFFF);
    lv_color_t cBd   = col(dk ? 0x4C566A : 0xD6DEEA);
    lv_color_t cInk  = col(dk ? 0xECEFF4 : 0x222834);

    for (int i = 0; i < 7; i++) {
      bool active = (cfg_->lang == codes[i]);
      lv_obj_set_style_bg_color(btnLangs_[i], active ? cBlue : cCard, 0);
      lv_obj_set_style_border_color(btnLangs_[i], active ? cBlue : cBd, 0);
      lv_obj_set_style_text_color(lblLangs_[i], active ? lv_color_white() : cInk, 0);
    }
  }

  void populateFileGrid() {
    int total = (int)bridge_->sdFiles.size();
    int totalPages = max(1, (total + 5) / 6);
    filePage_ = constrain(filePage_, 0, totalPages - 1);

    char pbuf[16];
    snprintf(pbuf, sizeof(pbuf), "%d / %d", filePage_ + 1, totalPages);
    lv_label_set_text(lblFilePage_, pbuf);

    if (total == 0) lv_obj_clear_flag(lblNoFiles_, LV_OBJ_FLAG_HIDDEN);
    else            lv_obj_add_flag(lblNoFiles_, LV_OBJ_FLAG_HIDDEN);

    for (int i = 0; i < 6; i++) {
      int idx = filePage_ * 6 + i;
      if (idx < total) {
        const auto& f = bridge_->sdFiles[idx];
        lv_label_set_text(lblFileNames_[i], f.name.c_str());
        char sbuf[24];
        if (f.size >= 1048576UL) snprintf(sbuf, sizeof(sbuf), "%.1f MB", f.size / 1048576.0f);
        else snprintf(sbuf, sizeof(sbuf), "%lu KB", (unsigned long)max(1UL, (unsigned long)((f.size + 512) / 1024)));
        lv_label_set_text(lblFileSizes_[i], sbuf);
        lv_obj_clear_flag(fileCards_[i], LV_OBJ_FLAG_HIDDEN);
      } else {
        lv_obj_add_flag(fileCards_[i], LV_OBJ_FLAG_HIDDEN);
      }
    }
  }

  void runWifiScan() {
    lv_obj_clean(listWifiNets_);
    makeLabel(listWifiNets_, 8, 8, "Scanning 2.4 GHz networks...", &stDim_, &lv_font_montserrat_14);
    lv_refr_now(nullptr);

    esp_task_wdt_reset();
    if (!cfg_->ap_enabled && WiFi.status() != WL_CONNECTED) {
      WiFi.softAPdisconnect(true);
      WiFi.mode(WIFI_STA);
      delay(120);
    } else if (WiFi.getMode() == WIFI_AP) {
      WiFi.mode(WIFI_AP_STA);
      delay(120);
    }
    int n = WiFi.scanNetworks();
    esp_task_wdt_reset();

    scannedSsids_.clear();
    lv_obj_clean(listWifiNets_);

    if (n <= 0) {
      makeLabel(listWifiNets_, 8, 8, "No networks found. Tap Scan again.", &stDim_, &lv_font_montserrat_14);
    } else {
      for (int i = 0; i < n && i < 14; i++) {
        String ssid = WiFi.SSID(i);
        if (ssid.length() == 0) continue;
        bool dup = false;
        for (const auto& s : scannedSsids_) if (s == ssid) { dup = true; break; }
        if (dup) continue;
        int idx = (int)scannedSsids_.size();
        scannedSsids_.push_back(ssid);

        lv_obj_t* row = lv_btn_create(listWifiNets_);
        lv_obj_remove_style_all(row);
        lv_obj_add_style(row, &stSoft_, 0);
        lv_obj_set_size(row, 426, 36);
        lv_obj_set_style_opa(row, LV_OPA_70, LV_STATE_PRESSED);

        lv_obj_t* ls = makeLabel(row, 12, 9, ssid.c_str(), &stInk_, &lv_font_montserrat_14);
        lv_obj_set_width(ls, 310);
        lv_label_set_long_mode(ls, LV_LABEL_LONG_DOT);

        char rbuf[16];
        snprintf(rbuf, sizeof(rbuf), "%d dBm", WiFi.RSSI(i));
        makeLabel(row, 348, 10, rbuf, &stDim_, &lv_font_montserrat_12);

        lv_obj_add_event_cb(row, [](lv_event_t* e) {
          TS1Ui* s = instance_;
          int k = (int)(intptr_t)lv_event_get_user_data(e);
          if (k >= 0 && k < (int)s->scannedSsids_.size()) {
            ts1Beep(*s->cfg_);
            s->openWifiPassModal(s->scannedSsids_[k]);
          }
        }, LV_EVENT_CLICKED, (void*)(intptr_t)idx);
      }
    }
    WiFi.scanDelete();
  }

  void refreshDynamicLabels() {
    String st = bridge_->isPcBusy() ? "PC" : (bridge_->boundsScanning ? "Scan" : (bridge_->framingActive ? "Frame" : bridge_->state));
    if (st != lastStateStr_) {
      lastStateStr_ = st;
      lv_label_set_text(lblHomeState_, st.c_str());
      lv_label_set_text(lblHdrState_,  st.c_str());
    }

    int sdOpa   = bridge_->sdReady ? LV_OPA_COVER : LV_OPA_30;
    int wifiOpa = (WiFi.status() == WL_CONNECTED || cfg_->ap_enabled) ? LV_OPA_COVER : LV_OPA_30;
    if (sdOpa != lastSdOpa_) {
      lastSdOpa_ = sdOpa;
      lv_obj_set_style_img_opa(imgHomeSd_, (lv_opa_t)sdOpa, 0);
      lv_obj_set_style_img_opa(imgHdrSd_,  (lv_opa_t)sdOpa, 0);
    }
    if (wifiOpa != lastWifiOpa_) {
      lastWifiOpa_ = wifiOpa;
      lv_obj_set_style_img_opa(imgHomeWifi_, (lv_opa_t)wifiOpa, 0);
      lv_obj_set_style_img_opa(imgHdrWifi_,  (lv_opa_t)wifiOpa, 0);
    }

    // Home USB Connect button reflects real USB laser link status (only redraw when state changes!)
    if (page_ == PAGE_HOME) {
      int connMode = bridge_->laserConnected ? 2 : (bridge_->usbConnecting ? 1 : 0);
      if (connMode != lastConnMode_) {
        lastConnMode_ = connMode;
        bool dk = cfg_->dark_mode;
        lv_color_t cBtn = (connMode == 2) ? col(dk ? 0x3ABC76 : 0x34B26C)
                        : ((connMode == 1) ? col(0xD9822B) : col(dk ? 0x4882EE : 0x2C60E0));
        lv_obj_set_style_bg_color(btnHomeConn_, cBtn, 0);
        lv_label_set_text(lblHomeConn_, (connMode == 2) ? tr(TR_CONNECTED)
                                      : ((connMode == 1) ? "..." : tr(TR_CONNECT)));
      }
    }

    if (page_ == PAGE_CONTROL) {
      char xb[16], yb[16], sb[16], pb[28];
      snprintf(xb, sizeof(xb), "%.1f", bridge_->wx);
      snprintf(yb, sizeof(yb), "%.1f", bridge_->wy);
      snprintf(sb, sizeof(sb), "%d", bridge_->curS);
      lv_label_set_text(lblCtrlX_, xb);
      lv_label_set_text(lblCtrlY_, yb);
      lv_label_set_text(lblCtrlS_, sb);

      static const char* stepTxt[3] = {"1mm", "10mm", "50mm"};
      static const TrKey spdKeys[3] = {TR_SLOW, TR_MEDIUM, TR_FAST};
      lv_label_set_text(lblJogStep_, stepTxt[jogStepIdx_]);
      lv_label_set_text(lblJogSpd_,  tr(spdKeys[jogSpdIdx_]));

      snprintf(pb, sizeof(pb), "Power: %.1f%%", cfg_->frame_power_pct);
      lv_label_set_text(lblLaserPwr_, pb);
      updateControlActionIcons();
    }

    if (page_ == PAGE_CONSOLE && bridge_->consoleSeq != lastConSeq_) {
      lastConSeq_ = bridge_->consoleSeq;
      String out;
      out.reserve(1024);
      for (size_t i = 0; i < bridge_->consoleLines.size(); i++) {
        if (i > 0) out += '\n';
        out += bridge_->consoleLines[i].text;
      }
      if (out.length() == 0) out = "(Console cleared)";
      lv_label_set_text(lblConLog_, out.c_str());
      lv_obj_scroll_to_y(conScroll_, LV_COORD_MAX, LV_ANIM_OFF);
    }

    if (page_ == PAGE_ENGRAVING) {
      lv_label_set_text(lblEngFile_, bridge_->sdJobName.length() ? bridge_->sdJobName.c_str() : "Idle");
      int pct = bridge_->sdJobProgressPct();
      char buf[64];
      snprintf(buf, sizeof(buf), "%d%%", pct);
      lv_label_set_text(lblEngPct_, buf);

      String tstr = bridge_->sdJobTimeStr() + "  |  Left: " + bridge_->sdJobRemainingStr();
      lv_label_set_text(lblEngTime_, tstr.c_str());
      lv_bar_set_value(barEngProg_, pct, LV_ANIM_OFF);
      lv_label_set_text(lblEngPause_, bridge_->sdJobPaused ? tr(TR_RESUME) : tr(TR_PAUSE));

      snprintf(buf, sizeof(buf), "%d mm/min (%d%%)", bridge_->curF, bridge_->ovFeed);
      lv_label_set_text(lblEngF_, buf);
      snprintf(buf, sizeof(buf), "S %d (%d%%)", bridge_->curS, bridge_->ovPower);
      lv_label_set_text(lblEngS_, buf);
    }

    if (page_ == PAGE_TUNE) {
      char buf[16];
      snprintf(buf, sizeof(buf), "%d%%", bridge_->ovPower);
      lv_label_set_text(lblTunePwr_, buf);
      lv_slider_set_value(sldTunePwr_, bridge_->ovPower, LV_ANIM_OFF);

      snprintf(buf, sizeof(buf), "%d%%", bridge_->ovFeed);
      lv_label_set_text(lblTuneSpd_, buf);
      lv_slider_set_value(sldTuneSpd_, bridge_->ovFeed, LV_ANIM_OFF);
    }

    if (page_ == PAGE_SETUP) {
      if (cfg_->beep_enabled) lv_obj_add_state(swBeep_, LV_STATE_CHECKED);
      else                    lv_obj_clear_state(swBeep_, LV_STATE_CHECKED);
      if (cfg_->dark_mode)    lv_obj_add_state(swDark_, LV_STATE_CHECKED);
      else                    lv_obj_clear_state(swDark_, LV_STATE_CHECKED);
      lv_slider_set_value(sldBright_, cfg_->brightness_pct, LV_ANIM_OFF);
      char b[12]; snprintf(b, sizeof(b), "%u%%", cfg_->brightness_pct);
      lv_label_set_text(lblBrightPct_, b);
    }

    if (page_ == PAGE_WIFI) {
      String sline = "Router: " + (cfg_->wifi_ssid.length() ? cfg_->wifi_ssid : String("(none)"));
      lv_label_set_text(lblStaSsid_, sline.c_str());
      if (WiFi.status() == WL_CONNECTED) {
        String ipLine = "IP: " + WiFi.localIP().toString() + "  |  TCP :23 / :8080";
        lv_label_set_text(lblStaIp_, ipLine.c_str());
      } else {
        lv_label_set_text(lblStaIp_, cfg_->wifi_ssid.length() ? "Reconnecting in background..." : "Not connected");
      }
      if (cfg_->ap_enabled) lv_obj_add_state(swApEnable_, LV_STATE_CHECKED);
      else                  lv_obj_clear_state(swApEnable_, LV_STATE_CHECKED);
      lv_label_set_text(lblApNameVal_, cfg_->ap_name.c_str());
    }
  }
};
