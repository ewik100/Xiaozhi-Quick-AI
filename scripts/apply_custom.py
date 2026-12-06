#!/usr/bin/env python3
"""Apply StickS3 prototype features to a clean 78/xiaozhi-esp32 checkout."""
from pathlib import Path
import re
import sys

root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path.cwd()

def read(path):
    p = root / path
    if not p.exists():
        raise SystemExit(f"Required upstream file missing: {path}")
    return p, p.read_text(encoding="utf-8")

def replace_once(text, old, new, label):
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"{label}: expected exactly one match, got {count}; refusing partial patch")
    return text.replace(old, new, 1)

def replace_first(text, old, new, label):
    if old not in text:
        raise SystemExit(f"{label}: expected a match, got 0; refusing partial patch")
    return text.replace(old, new, 1)

# --- Persistent speaker mute; input/microphone path is never disabled. ---
p, src = read("main/audio/audio_codec.cc")
old = '''    if (output_volume_ <= 0) {
        ESP_LOGW(TAG, "Output volume value (%d) is too small, setting to default (10)", output_volume_);
        output_volume_ = 10;
    }

'''
new = '''    if (output_volume_ <= 0 && !settings.GetBool("speaker_muted", false)) {
        ESP_LOGW(TAG, "Output volume value (%d) is too small, setting to default (10)", output_volume_);
        output_volume_ = 10;
    }

'''
src = replace_once(src, old, new, "zero-volume startup guard")
p.write_text(src, encoding="utf-8")

p, src = read("main/boards/m5stack/stick-s3/m5stack_stick_s3.cc")
if "#include <algorithm>" not in src:
    src = src.replace(
        "#include <driver/i2c_master.h>",
        "#include <driver/i2c_master.h>\n#include <algorithm>\n#include <mutex>\n#include <esp_timer.h>",
        1,
    )
if "#include <mutex>" not in src:
    src = src.replace("#include <algorithm>", "#include <algorithm>\n#include <mutex>", 1)
if "#include <esp_timer.h>" not in src:
    src = src.replace("#include <algorithm>", "#include <algorithm>\n#include <esp_timer.h>", 1)
if "#include <atomic>" not in src:
    src = src.replace("#include <algorithm>", "#include <algorithm>\n#include <atomic>", 1)
start = src.find("class Sticks3AudioCodec : public Es8311AudioCodec {")
end = src.find("\n};", start)
if start < 0 or end < 0:
    raise SystemExit("StickS3 audio codec class not found")
codec = '''class Sticks3AudioCodec : public Es8311AudioCodec {
private:
    // Serializes mute transitions against AudioService::EnableOutput(true).
    // The microphone path is deliberately not touched by this state.
    std::mutex speaker_state_mutex_;
    bool speaker_muted_ = false;

public:
    Sticks3AudioCodec(void* i2c_master_handle, i2c_port_t i2c_port, int input_sample_rate, int output_sample_rate,
        gpio_num_t mclk, gpio_num_t bclk, gpio_num_t ws, gpio_num_t dout, gpio_num_t din,
        gpio_num_t pa_pin, uint8_t es8311_addr, bool use_mclk = true, bool pa_inverted = false)
        : Es8311AudioCodec(i2c_master_handle, i2c_port, input_sample_rate, output_sample_rate,
                          mclk, bclk, ws, dout, din, pa_pin, es8311_addr, use_mclk, pa_inverted) {}

    void SetOutputVolume(int volume) override {
        std::lock_guard<std::mutex> lock(speaker_state_mutex_);
        volume = std::max(0, std::min(100, volume));
        Settings settings("audio", true);
        if (speaker_muted_) {
            if (volume > 0) settings.SetInt("speaker_last_volume", volume);
            output_volume_ = 0;
            Es8311AudioCodec::SetOutputVolume(0);
            settings.SetInt("output_volume", 0);
            return;
        }

        const int hardware_volume = static_cast<int>(volume * 0.6f + 0.5f);
        Es8311AudioCodec::SetOutputVolume(hardware_volume);
        output_volume_ = volume;
        settings.SetInt("output_volume", volume);
        if (volume > 0) settings.SetInt("speaker_last_volume", volume);
    }

    // AudioService may request output enable before every playback. The mutex
    // makes a concurrent mute authoritative; input/microphone remains untouched.
    void EnableOutput(bool enable) override {
        std::lock_guard<std::mutex> lock(speaker_state_mutex_);
        if (speaker_muted_) enable = false;
        Es8311AudioCodec::EnableOutput(enable);
    }

    bool ToggleSpeakerMute() {
        std::lock_guard<std::mutex> lock(speaker_state_mutex_);
        Settings settings("audio", true);

        if (!speaker_muted_) {
            const int restore = output_volume_ > 0
                ? output_volume_
                : settings.GetInt("speaker_last_volume", 60);
            settings.SetInt("speaker_last_volume", std::max(1, std::min(100, restore)));
            settings.SetBool("speaker_muted", true);
            speaker_muted_ = true;
            output_volume_ = 0;
            Es8311AudioCodec::SetOutputVolume(0);
            Es8311AudioCodec::EnableOutput(false);
            ESP_LOGI(TAG, "Speaker muted; microphone input remains enabled");
            return true;
        }

        const int restore = std::max(
            1, std::min(100, static_cast<int>(settings.GetInt("speaker_last_volume", 60))));
        speaker_muted_ = false;
        Es8311AudioCodec::SetOutputVolume(static_cast<int>(restore * 0.6f + 0.5f));
        output_volume_ = restore;
        settings.SetBool("speaker_muted", false);
        settings.SetInt("output_volume", restore);
        settings.SetInt("speaker_last_volume", restore);
        Es8311AudioCodec::EnableOutput(true);
        ESP_LOGI(TAG, "Speaker unmuted");
        return false;
    }

    void Start() override {
        Es8311AudioCodec::Start();
        Settings settings("audio", false);
        std::lock_guard<std::mutex> lock(speaker_state_mutex_);
        speaker_muted_ = settings.GetBool("speaker_muted", false);

        if (speaker_muted_) {
            output_volume_ = 0;
            Es8311AudioCodec::SetOutputVolume(0);
            Es8311AudioCodec::EnableOutput(false);
        } else {
            const int volume = std::max(1, std::min(100, static_cast<int>(output_volume_)));
            Es8311AudioCodec::SetOutputVolume(static_cast<int>(volume * 0.6f + 0.5f));
            output_volume_ = volume;
            Settings write_settings("audio", true);
            write_settings.SetInt("output_volume", volume);
            write_settings.SetInt("speaker_last_volume", volume);
        }
    }
};'''
src = src[:start] + codec + src[end+3:]
old_cb = '''        boot_button_.OnClick([this]() {
            auto& app = Application::GetInstance();
            if (app.GetDeviceState() == kDeviceStateStarting && !WifiManager::GetInstance().IsConnected()) {
                EnterWifiConfigMode();
            }
            app.ToggleChatState();
        });

        // User button on GPIO12: single click sets stored volume to 70%
        user_button_.OnClick([this]() {
            AudioCodec* codec = GetAudioCodec();
            if (codec) {
                // Use base AudioCodec::SetOutputVolume to update stored value
                // without touching hardware that may not be initialized yet.
                codec->SetOutputVolume(60);
                codec->AudioCodec::SetOutputVolume(60);
                ESP_LOGI(TAG, "User button pressed: stored volume set to 80%%");
            } else {
                ESP_LOGW(TAG, "User button pressed but codec is not available yet");
            }
        });'''
new_cb = '''        // Button A short click keeps the original Xiaozhi voice-mode toggle.
        // Holding A starts manual-stop listening; releasing A stops the recording.
        esp_timer_create_args_t chord_timer_args = {
            .callback = [](void* arg) {
                auto* board = static_cast<M5StackStickS3Board*>(arg);
                if (!board->button_a_down_.load(std::memory_order_acquire) ||
                    !board->button_b_down_.load(std::memory_order_acquire) ||
                    board->restart_requested_.exchange(true, std::memory_order_acq_rel)) {
                    return;
                }
                ESP_LOGW(TAG, "A+B held for 3 seconds: restarting application");
                Application::GetInstance().Schedule([]() {
                    Application::GetInstance().Reboot();
                });
            },
            .arg = this,
            .dispatch_method = ESP_TIMER_TASK,
            .name = "ab_restart_chord",
            .skip_unhandled_events = true,
        };
        const esp_err_t timer_result = esp_timer_create(&chord_timer_args, &combined_button_timer_);
        if (timer_result != ESP_OK) {
            combined_button_timer_ = nullptr;
            ESP_LOGE(TAG, "Could not create A+B restart timer: %s", esp_err_to_name(timer_result));
        }

        boot_button_.OnPressDown([this]() {
            button_a_down_.store(true, std::memory_order_release);
            ArmCombinedButtonRestart();
        });
        boot_button_.OnLongPress([this]() {
            // A+B is reserved exclusively for the intentional restart chord.
            if (button_b_down_.load(std::memory_order_acquire)) return;
            a_long_press_active_.store(true, std::memory_order_release);
            ESP_LOGI(TAG, "Button A held: push-to-talk started");
            Application::GetInstance().StartListening();
        });
        boot_button_.OnPressUp([this]() {
            button_a_down_.store(false, std::memory_order_release);
            CancelCombinedButtonRestart();
            if (a_long_press_active_.exchange(false, std::memory_order_acq_rel)) {
                ESP_LOGI(TAG, "Button A released: push-to-talk stopped");
                Application::GetInstance().StopListening();
            }
        });
        boot_button_.OnClick([this]() {
            Application::GetInstance().Schedule([this]() {
                auto& app = Application::GetInstance();
                if (app.GetDeviceState() == kDeviceStateStarting &&
                    !WifiManager::GetInstance().IsConnected()) {
                    EnterWifiConfigMode();
                }
                app.ToggleChatState();
            });
        });

        // Button B click toggles only the speaker. Holding B alone does nothing.
        user_button_.OnPressDown([this]() {
            button_b_down_.store(true, std::memory_order_release);
            ArmCombinedButtonRestart();
        });
        user_button_.OnPressUp([this]() {
            button_b_down_.store(false, std::memory_order_release);
            CancelCombinedButtonRestart();
        });
        user_button_.OnClick([this]() {
            Application::GetInstance().Schedule([this]() {
                if (restart_requested_.load(std::memory_order_acquire)) return;
                auto* codec = static_cast<Sticks3AudioCodec*>(GetAudioCodec());
                if (codec == nullptr) {
                    ESP_LOGE(TAG, "Cannot toggle speaker: audio codec is unavailable");
                    if (GetDisplay() != nullptr) {
                        GetDisplay()->ShowNotification("Аудиокодек недоступен", 1800);
                    }
                    return;
                }

                const bool muted = codec->ToggleSpeakerMute();
                const bool amplifier_ok = SetSpeakerAmplifier(!muted);

                if (!muted && !amplifier_ok) {
                    codec->ToggleSpeakerMute();
                    SetSpeakerAmplifier(false);
                    if (GetDisplay() != nullptr) {
                        GetDisplay()->ShowNotification(
                            "Усилитель недоступен: звук оставлен выкл.", 2200);
                    }
                    ESP_LOGE(TAG, "Speaker unmute failed; rolled back to muted state");
                    return;
                }

                if (GetDisplay() != nullptr) {
                    const char* message = muted
                        ? (amplifier_ok ? "Динамик: выкл." : "Динамик: выкл. (резерв)")
                        : "Динамик: вкл.";
                    GetDisplay()->ShowNotification(message, 1600);
                }
                ESP_LOGI(TAG, "Button B: speaker %s; PM1 amplifier %s",
                         muted ? "muted" : "unmuted", amplifier_ok ? "OK" : "FAILED");
            });
        });'''
src = replace_once(src, old_cb, new_cb, "A/B button handlers")

# Button A's 1.5-second threshold separates a short chat toggle from push-to-talk.
# Button B has no long-press action; only a simultaneous A+B hold requests restart.
src = replace_once(src, '''        boot_button_(BOOT_BUTTON_GPIO),
        user_button_(USER_BUTTON_GPIO),''', '''        boot_button_(BOOT_BUTTON_GPIO, false, 1500, 100),
        user_button_(USER_BUTTON_GPIO, false, 1500, 100),''', "StickS3 button timing")

src = replace_once(src, '''    M5PM1* pmic_;''', '''    M5PM1* pmic_;
    std::atomic<bool> button_a_down_{false};
    std::atomic<bool> button_b_down_{false};
    std::atomic<bool> a_long_press_active_{false};
    std::atomic<bool> restart_requested_{false};
    esp_timer_handle_t combined_button_timer_ = nullptr;

    // StickS3 speaker control: PM1 PYG3 gates the AW8737 power amplifier.
    // Configure the PM1 pin mux, output mode and drive explicitly. PM1 retains
    // register state across ESP32 resets, so a plain digitalWrite is insufficient.
    bool SetSpeakerAmplifier(bool enabled) {
        if (pmic_ == nullptr) {
            ESP_LOGE(TAG, "PM1 unavailable; cannot control speaker amplifier");
            return false;
        }

        auto result = pmic_->gpioSetFunc(M5PM1_GPIO_NUM_3, M5PM1_GPIO_FUNC_GPIO);
        if (result != M5PM1_OK) {
            ESP_LOGE(TAG, "PM1 G3 gpioSetFunc failed: %d", static_cast<int>(result));
            return false;
        }

        result = pmic_->gpioSetMode(M5PM1_GPIO_NUM_3, M5PM1_GPIO_MODE_OUTPUT);
        if (result != M5PM1_OK) {
            ESP_LOGE(TAG, "PM1 G3 gpioSetMode failed: %d", static_cast<int>(result));
            return false;
        }

        result = pmic_->gpioSetDrive(M5PM1_GPIO_NUM_3, M5PM1_GPIO_DRIVE_PUSHPULL);
        if (result != M5PM1_OK) {
            ESP_LOGE(TAG, "PM1 G3 gpioSetDrive failed: %d", static_cast<int>(result));
            return false;
        }

        result = pmic_->gpioSetOutput(M5PM1_GPIO_NUM_3, enabled);
        if (result != M5PM1_OK) {
            ESP_LOGE(TAG, "PM1 G3 gpioSetOutput failed: %d", static_cast<int>(result));
            return false;
        }

        ESP_LOGI(TAG, "Speaker amplifier %s via PM1 PYG3",
                 enabled ? "ENABLED" : "DISABLED");
        return true;
    }

    void ArmCombinedButtonRestart() {
        if (!button_a_down_.load(std::memory_order_acquire) ||
            !button_b_down_.load(std::memory_order_acquire) ||
            combined_button_timer_ == nullptr ||
            restart_requested_.load(std::memory_order_acquire)) {
            return;
        }

        const esp_err_t stop_result = esp_timer_stop(combined_button_timer_);
        if (stop_result != ESP_OK && stop_result != ESP_ERR_INVALID_STATE) {
            ESP_LOGW(TAG, "Could not reset A+B timer: %s", esp_err_to_name(stop_result));
        }
        const esp_err_t start_result = esp_timer_start_once(combined_button_timer_, 3000000);
        if (start_result != ESP_OK) {
            ESP_LOGE(TAG, "Could not arm A+B restart timer: %s", esp_err_to_name(start_result));
        }
    }

    void CancelCombinedButtonRestart() {
        if (combined_button_timer_ == nullptr) return;
        const esp_err_t result = esp_timer_stop(combined_button_timer_);
        if (result != ESP_OK && result != ESP_ERR_INVALID_STATE) {
            ESP_LOGW(TAG, "Could not cancel A+B timer: %s", esp_err_to_name(result));
        }
    }''', "StickS3 PM1 speaker amplifier helper")
src = replace_once(src, '''        pmic_->begin(i2c_bus_, M5PM1_DEFAULT_ADDR);
        pmic_->setChargeEnable(true);''', '''        const m5pm1_err_t pm1_begin_result = pmic_->begin(i2c_bus_, M5PM1_DEFAULT_ADDR);
        if (pm1_begin_result != M5PM1_OK) {
            ESP_LOGE(TAG, "PM1 initialization failed: %d", static_cast<int>(pm1_begin_result));
            delete pmic_;
            pmic_ = nullptr;
            return;
        }

        // Disable PM1's own reset gesture. It bypasses ESP32 button callbacks.
        const m5pm1_err_t single_reset_result = pmic_->setSingleResetDisable(true);
        if (single_reset_result != M5PM1_OK) {
            ESP_LOGE(TAG, "Could not disable PM1 single-click reset: %d",
                     static_cast<int>(single_reset_result));
        }

        pmic_->setChargeEnable(true);''', "safe PM1 initialization and single reset disable")

src = replace_once(src, '''        // Enable double click to shutdown
        pmic_->setDoubleOffDisable(false);''', '''        // Keep PM1 double-click power-off disabled; only A+B requests restart.
        const m5pm1_err_t double_off_result = pmic_->setDoubleOffDisable(true);
        if (double_off_result != M5PM1_OK) {
            ESP_LOGE(TAG, "Could not disable PM1 double-click power-off: %d",
                     static_cast<int>(double_off_result));
        }''', "disable PM1 double click power off")

src = replace_once(src, '''        pmic_->digitalWrite(3, HIGH);''', '''        Settings audio_settings("audio", false);
        const bool speaker_muted = audio_settings.GetBool("speaker_muted", false);
        if (!SetSpeakerAmplifier(!speaker_muted)) {
            ESP_LOGE(TAG, "Could not restore speaker amplifier state from settings");
        }
''', "PMIC amplifier startup state")

# Persist dark theme as the initial StickS3 theme, but retain an existing user choice.
src = replace_once(src, '''        InitializeSpi();
        InitializeLcdDisplay();''', '''        InitializeSpi();
        Settings display_settings("display", false);
        if (display_settings.GetString("theme", "").empty()) {
            Settings write_theme("display", true);
            write_theme.SetString("theme", "dark");
        }
        InitializeLcdDisplay();''', "StickS3 display initialization")
p.write_text(src, encoding="utf-8")

# --- More resilient Wi-Fi startup/recovery for StickS3. ---
p, src = read("main/boards/common/wifi_board.cc")
src = replace_once(src, "static constexpr int CONNECT_TIMEOUT_SEC = 60;",
                   "static constexpr int CONNECT_TIMEOUT_SEC = 120;",
                   "Wi-Fi initial connection timeout")

src = replace_once(src, '''    esp_timer_create(&timer_args, &connect_timer_);''', '''    const esp_err_t timer_result = esp_timer_create(&timer_args, &connect_timer_);
    if (timer_result != ESP_OK) {
        connect_timer_ = nullptr;
        ESP_LOGE(TAG, "Could not create Wi-Fi connection timer: %s",
                 esp_err_to_name(timer_result));
    }''', "Wi-Fi timer creation")

src = replace_once(src, '''    config.advanced_groups = MakeXiaozhiPortalSettings();''', '''    config.advanced_groups = MakeXiaozhiPortalSettings();

    // Faster recovery after a weak-signal drop, with bounded scan duty cycle.
    // The Wi-Fi component applies exponential backoff between 5 and 120 seconds.
    config.station_scan_min_interval_seconds = 5;
    config.station_scan_max_interval_seconds = 120;
    config.station_failure_retry_cnt = 5;''', "Wi-Fi recovery tuning")

src = replace_once(src, '''    wifi_manager.Initialize(config);''', '''    if (!wifi_manager.Initialize(config)) {
        ESP_LOGE(TAG, "Wi-Fi manager initialization failed");
        OnNetworkEvent(NetworkEvent::Disconnected);
        return;
    }''', "Wi-Fi manager initialization check")

src = replace_once(src, '''        // Start connection attempt with timeout
        ESP_LOGI(TAG, "Starting WiFi connection attempt");
        esp_timer_start_once(connect_timer_, CONNECT_TIMEOUT_SEC * 1000000ULL);
        WifiManager::GetInstance().StartStation();''', '''        // Start/restart the timeout safely. A timer failure must not stop the
        // station driver; the manager still performs background scan/retry.
        ESP_LOGI(TAG, "Starting WiFi connection attempt");
        if (connect_timer_ != nullptr) {
            const esp_err_t stop_result = esp_timer_stop(connect_timer_);
            if (stop_result != ESP_OK && stop_result != ESP_ERR_INVALID_STATE) {
                ESP_LOGW(TAG, "Could not reset Wi-Fi timer: %s",
                         esp_err_to_name(stop_result));
            }
            const esp_err_t start_result =
                esp_timer_start_once(connect_timer_, CONNECT_TIMEOUT_SEC * 1000000ULL);
            if (start_result != ESP_OK) {
                ESP_LOGE(TAG, "Could not start Wi-Fi timeout: %s",
                         esp_err_to_name(start_result));
            }
        } else {
            ESP_LOGW(TAG, "Wi-Fi timeout timer unavailable; station retries remain active");
        }
        WifiManager::GetInstance().StartStation();''', "safe Wi-Fi timeout scheduling")

src = replace_once(src, '''            // Stop timeout timer
            esp_timer_stop(connect_timer_);''', '''            // Stop timeout timer; an inactive timer is an expected state.
            if (connect_timer_ != nullptr) {
                const esp_err_t stop_result = esp_timer_stop(connect_timer_);
                if (stop_result != ESP_OK && stop_result != ESP_ERR_INVALID_STATE) {
                    ESP_LOGW(TAG, "Could not stop Wi-Fi timeout: %s",
                             esp_err_to_name(stop_result));
                }
            }''', "safe Wi-Fi timer stop")

src = replace_once(src, '''void WifiBoard::OnWifiConnectTimeout(void* arg) {
    auto* board = static_cast<WifiBoard*>(arg);
    ESP_LOGW(TAG, "WiFi connection timeout, entering config mode");

    WifiManager::GetInstance().StopStation();
    board->StartWifiConfigMode();
}''', '''void WifiBoard::OnWifiConnectTimeout(void* arg) {
    auto* board = static_cast<WifiBoard*>(arg);
    ESP_LOGW(TAG, "Wi-Fi connection timeout; scheduling configuration mode");

    // Do not stop/start the Wi-Fi driver from the esp_timer service task.
    // Defer this state transition to the normal application task.
    Application::GetInstance().Schedule([board]() {
        auto& wifi_manager = WifiManager::GetInstance();
        if (wifi_manager.IsConnected() || wifi_manager.IsConfigMode()) {
            return;
        }
        wifi_manager.StopStation();
        board->StartWifiConfigMode();
    });
}''', "deferred Wi-Fi timeout handling")

p.write_text(src, encoding="utf-8")

# --- Guard the protocol pointer during asynchronous Wi-Fi loss. ---
p, src = read("main/application.cc")
src = replace_once(
    src,
    '''    if (state == kDeviceStateConnecting || state == kDeviceStateListening ||
        state == kDeviceStateSpeaking) {''',
    '''    if (protocol_ && (state == kDeviceStateConnecting || state == kDeviceStateListening ||
        state == kDeviceStateSpeaking)) {''',
    "guard protocol during network loss",
)
p.write_text(src, encoding="utf-8")

# --- Chat history storage and browsing in the existing LVGL chat area. ---
p, src = read("main/display/lcd_display.h")
src = replace_once(src, '''    esp_timer_handle_t preview_timer_ = nullptr;
    std::unique_ptr<LvglImage> preview_image_cached_ = nullptr;''', '''    esp_timer_handle_t preview_timer_ = nullptr;
    esp_timer_handle_t history_timer_ = nullptr;
    std::atomic<bool> restoring_history_{false};
    std::unique_ptr<LvglImage> preview_image_cached_ = nullptr;

    void RestoreChatHistory();
    void SaveChatMessage(const char* role, const char* content);
    void ScheduleChatHistoryRestore();''', "LCD history members")
src = replace_once(src, '''    virtual void SetHideSubtitle(bool hide) override;
};''', '''    virtual void SetHideSubtitle(bool hide) override;
    void ScrollChatHistory(int direction);
};''', "LCD history navigation API")
p.write_text(src, encoding="utf-8")

p, src = read("main/display/lcd_display.cc")

# Save chat text outside the LVGL critical section so flash writes do not freeze rendering.
src = replace_first(src, '''void LcdDisplay::SetChatMessage(const char* role, const char* content) {
    if (!setup_ui_called_) {''', '''void LcdDisplay::SetChatMessage(const char* role, const char* content) {
    if (!restoring_history_.load()) {
        SaveChatMessage(role, content);
    }
    if (!setup_ui_called_) {''', "pre-lock message persistence")

# Show a narrow scrollbar only when the conversation exceeds the viewport.
src = replace_first(src, '''    // Enable scrolling for chat content
    lv_obj_set_scrollbar_mode(content_, LV_SCROLLBAR_MODE_OFF);''', '''    // Keep chat history discoverable without a permanently visible scrollbar.
    lv_obj_set_scrollbar_mode(content_, LV_SCROLLBAR_MODE_AUTO);''', "chat scrollbar")

# Fit both right-aligned user bubbles and centered system messages inside chat padding.
for _ in range(2):
    src = replace_first(src, 'lv_obj_set_width(container, LV_HOR_RES);',
                        'lv_obj_set_width(container, LV_HOR_RES - 8);',
                        "message container width")
src = replace_first(src, '''        lv_obj_align(msg_bubble, LV_ALIGN_RIGHT_MID, -25, 0);''',
                  '''        lv_obj_align(msg_bubble, LV_ALIGN_RIGHT_MID, 0, 0);''',
                  "user bubble alignment")

dark_palette = [
    ('dark_theme->set_background_color(lv_color_hex(0x000000));',
     'dark_theme->set_background_color(lv_color_hex(0x0B1118));'),
    ('dark_theme->set_text_color(lv_color_hex(0xFFFFFF));',
     'dark_theme->set_text_color(lv_color_hex(0xEEF3F8));'),
    ('dark_theme->set_chat_background_color(lv_color_hex(0x1F1F1F));',
     'dark_theme->set_chat_background_color(lv_color_hex(0x111922));'),
    ('dark_theme->set_user_bubble_color(lv_color_hex(0x00FF00));',
     'dark_theme->set_user_bubble_color(lv_color_hex(0x245342));'),
    ('dark_theme->set_assistant_bubble_color(lv_color_hex(0x222222));',
     'dark_theme->set_assistant_bubble_color(lv_color_hex(0x1B2733));'),
    ('dark_theme->set_system_bubble_color(lv_color_hex(0x000000));',
     'dark_theme->set_system_bubble_color(lv_color_hex(0x17212B));'),
    ('dark_theme->set_system_text_color(lv_color_hex(0xFFFFFF));',
     'dark_theme->set_system_text_color(lv_color_hex(0xDCE6EF));'),
    ('dark_theme->set_border_color(lv_color_hex(0xFFFFFF));',
     'dark_theme->set_border_color(lv_color_hex(0x344454));'),
    ('dark_theme->set_low_battery_color(lv_color_hex(0xFF0000));',
     'dark_theme->set_low_battery_color(lv_color_hex(0xB94A48));'),
]
for old, new in dark_palette:
    src = replace_once(src, old, new, "dark UI palette")

for header in ["<algorithm>", "<cstdlib>", "<string>", "<utility>", "<vector>"]:
    if f"#include {header}" not in src:
        src = src.replace('#include <cstring>', f'#include <cstring>\n#include {header}', 1)
# Timer creation follows the existing preview timer.
old_ctor = '''    esp_timer_create(&preview_timer_args, &preview_timer_);
}'''
new_ctor = '''    esp_timer_create(&preview_timer_args, &preview_timer_);

    esp_timer_create_args_t history_timer_args = {
        .callback = [](void* arg) {
            static_cast<LcdDisplay*>(arg)->RestoreChatHistory();
        },
        .arg = this,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "chat_history_restore",
        .skip_unhandled_events = true,
    };
    const esp_err_t history_timer_result = esp_timer_create(&history_timer_args, &history_timer_);
    if (history_timer_result != ESP_OK) {
        history_timer_ = nullptr;
        ESP_LOGE(TAG, "Could not create chat history timer: %s",
                 esp_err_to_name(history_timer_result));
    }
}'''
src = replace_once(src, old_ctor, new_ctor, "history timer creation")
src = replace_once(src, '''    if (preview_timer_ != nullptr) {
        esp_timer_stop(preview_timer_);
        esp_timer_delete(preview_timer_);
    }''', '''    if (preview_timer_ != nullptr) {
        esp_timer_stop(preview_timer_);
        esp_timer_delete(preview_timer_);
    }
    if (history_timer_ != nullptr) {
        esp_timer_stop(history_timer_);
        esp_timer_delete(history_timer_);
    }''', "history timer cleanup")

# Start restoration after SetupUI releases its LVGL lock.
src = replace_once(src, '''    lv_label_set_text(emoji_label_, MATERIAL_SYMBOLS_ROBOT_2);
}''', '''    lv_label_set_text(emoji_label_, MATERIAL_SYMBOLS_ROBOT_2);
    ScheduleChatHistoryRestore();
}''', "WeChat UI history restore")
src = replace_once(src, '''    lv_obj_add_flag(low_battery_popup_, LV_OBJ_FLAG_HIDDEN);
}

void LcdDisplay::SetPreviewImage''', '''    lv_obj_add_flag(low_battery_popup_, LV_OBJ_FLAG_HIDDEN);
    ScheduleChatHistoryRestore();
}

void LcdDisplay::SetPreviewImage''', "default UI history restore")

# Give assistant replies nearly the full chat width for readable long-form output.
assistant_start = src.find('    } else if (strcmp(role, "assistant") == 0) {')
assistant_end = src.find('\n    } else if (strcmp(role, "system") == 0) {', assistant_start)
if assistant_start < 0 or assistant_end < 0 or src.find(
    '    } else if (strcmp(role, "assistant") == 0) {', assistant_start + 1
) >= 0:
    raise SystemExit("Assistant message branch not found uniquely")
assistant_replacement = '''    } else if (strcmp(role, "assistant") == 0) {
        // Nearly full-width AI bubble: maximize readable text on the 135 px display.
        const lv_coord_t bubble_padding = 6;
        const lv_coord_t assistant_width = LV_HOR_RES - 12;
        lv_obj_set_style_bg_color(msg_bubble, lvgl_theme->assistant_bubble_color(), 0);
        lv_obj_set_style_bg_opa(msg_bubble, LV_OPA_COVER, 0);
        lv_obj_set_style_border_width(msg_bubble, 1, 0);
        lv_obj_set_style_border_color(msg_bubble, lvgl_theme->border_color(), 0);
        lv_obj_set_style_pad_all(msg_bubble, bubble_padding, 0);
        lv_obj_set_style_text_color(msg_text, lvgl_theme->text_color(), 0);
        lv_obj_set_user_data(msg_bubble, (void*)"assistant");
        lv_obj_set_width(msg_text, assistant_width - 2 * bubble_padding);
        lv_label_set_long_mode(msg_text, LV_LABEL_LONG_WRAP);
        lv_obj_set_width(msg_bubble, assistant_width);
        lv_obj_set_height(msg_bubble, LV_SIZE_CONTENT);
        lv_obj_set_style_flex_grow(msg_bubble, 0, 0);
'''
src = src[:assistant_start] + assistant_replacement + src[assistant_end:]

# Message persistence is injected before the LVGL lock above; no NVS I/O
# is performed from the message-rendering critical section.

# Keep the persistent transcript visible when upstream clears its temporary chat pane.
src = replace_once(
    src,
    '''    ESP_LOGI(TAG, "Chat messages cleared");
}''',
    '''    ESP_LOGI(TAG, "Chat messages cleared");
    if (history_timer_ != nullptr) {
        const esp_err_t timer_stop_result = esp_timer_stop(history_timer_);
        if (timer_stop_result != ESP_OK && timer_stop_result != ESP_ERR_INVALID_STATE) {
            ESP_LOGW(TAG, "Could not stop chat history timer after clear: %s",
                     esp_err_to_name(timer_stop_result));
        }
    }
    ScheduleChatHistoryRestore();
}''',
    "restore saved history after display clear",
)

# Append implementations outside the display-style conditional.
history_impl = r'''
namespace {
using ChatHistoryEntry = std::pair<std::string, std::string>;

std::vector<ChatHistoryEntry> DecodeChatHistory(const std::string& raw) {
    std::vector<ChatHistoryEntry> entries;
    size_t pos = 0;
    while (pos < raw.size()) {
        char role = raw[pos++];
        size_t colon = raw.find(':', pos);
        if (colon == std::string::npos) break;
        size_t length = 0;
        bool valid_length = colon > pos;
        for (size_t index = pos; valid_length && index < colon; ++index) {
            const char digit_char = raw[index];
            if (digit_char < '0' || digit_char > '9') {
                valid_length = false;
                break;
            }
            const size_t digit = static_cast<size_t>(digit_char - '0');
            if (length > (static_cast<size_t>(-1) - digit) / 10) {
                valid_length = false;
                break;
            }
            length = length * 10 + digit;
        }
        if (!valid_length) break;
        pos = colon + 1;
        if (length > raw.size() - pos) break;
        std::string text = raw.substr(pos, length);
        pos += length;
        if (role == 'u') entries.emplace_back("user", std::move(text));
        else if (role == 'a') entries.emplace_back("assistant", std::move(text));
    }
    return entries;
}

std::string EncodeChatHistory(const std::vector<ChatHistoryEntry>& entries) {
    std::string raw;
    for (const auto& entry : entries) {
        raw += entry.first == "user" ? 'u' : 'a';
        raw += std::to_string(entry.second.size());
        raw += ':';
        raw += entry.second;
    }
    return raw;
}
}  // namespace

void LcdDisplay::SaveChatMessage(const char* role, const char* content) {
    if (role == nullptr || content == nullptr ||
        (strcmp(role, "user") != 0 && strcmp(role, "assistant") != 0) ||
        content[0] == '\0') return;

    std::string text(content);
    // Keep complete UTF-8 code points and cap each entry at 400 bytes.
    // Eight entries then remain comfortably below the usual NVS string limit.
    constexpr size_t kMaxMessageBytes = 400;
    size_t pos = 0;
    while (pos < text.size()) {
        const unsigned char c = static_cast<unsigned char>(text[pos]);
        const size_t bytes = c < 0x80 ? 1 : (c & 0xE0) == 0xC0 ? 2 :
                             (c & 0xF0) == 0xE0 ? 3 : (c & 0xF8) == 0xF0 ? 4 : 1;
        if (pos + bytes > text.size() || pos + bytes > kMaxMessageBytes) break;
        pos += bytes;
    }
    text.resize(pos);

    Settings read("chatlog", false);
    auto entries = DecodeChatHistory(read.GetString("history", ""));
    const std::string normalized_role(role);
    if (!entries.empty() && entries.back().first == normalized_role &&
        entries.back().second == text) return;
    entries.emplace_back(normalized_role, std::move(text));
    while (entries.size() > 8) entries.erase(entries.begin());

    Settings write("chatlog", true);
    write.SetString("history", EncodeChatHistory(entries));
}

void LcdDisplay::ScheduleChatHistoryRestore() {
    if (history_timer_ == nullptr) {
        ESP_LOGE(TAG, "Cannot schedule chat history restore: timer is null");
        return;
    }
    const esp_err_t stop_result = esp_timer_stop(history_timer_);
    if (stop_result != ESP_OK && stop_result != ESP_ERR_INVALID_STATE) {
        ESP_LOGE(TAG, "Failed to reset chat history timer: %s", esp_err_to_name(stop_result));
        return;
    }
    const esp_err_t start_result = esp_timer_start_once(history_timer_, 250000);
    if (start_result != ESP_OK) {
        ESP_LOGE(TAG, "Failed to schedule chat history restore: %s", esp_err_to_name(start_result));
    }
}

void LcdDisplay::RestoreChatHistory() {
    if (restoring_history_.exchange(true)) return;
    Settings settings("chatlog", false);
    auto entries = DecodeChatHistory(settings.GetString("history", ""));
    for (const auto& entry : entries) {
        SetChatMessage(entry.first.c_str(), entry.second.c_str());
    }
    restoring_history_.store(false);
    ESP_LOGI(TAG, "Restored %u chat history entries", static_cast<unsigned>(entries.size()));
}

void LcdDisplay::ScrollChatHistory(int direction) {
    DisplayLockGuard lock(this);
    if (content_ == nullptr || direction == 0) return;
    lv_obj_scroll_by(content_, 0, direction * (height_ * 2 / 3), LV_ANIM_ON);
}
'''
src += "\n" + history_impl
p.write_text(src, encoding="utf-8")

# Make the StickS3 build use the scrollable chat-bubble layout by default.
p, src = read("main/Kconfig.projbuild")
old = '''choice DISPLAY_STYLE
    prompt "Select display style"
    default USE_DEFAULT_MESSAGE_STYLE'''
new = '''choice DISPLAY_STYLE
    prompt "Select display style"
    default USE_WECHAT_MESSAGE_STYLE'''
src = replace_once(src, old, new, "default chat display style")
p.write_text(src, encoding="utf-8")

print("Applied StickS3 firmware: mutex-protected persistent speaker mute, preserved microphone path, A short-toggle/A hold-to-talk, B speaker toggle, A+B 3-second restart, PM1 reset/power gesture lockout, resilient Wi-Fi, and saved chat history.")
