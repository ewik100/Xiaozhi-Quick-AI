#!/usr/bin/env python3
"""Apply a small, reviewable StickS3 prototype patch to a clean upstream checkout."""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path.cwd()
audio = root / "main/audio/audio_codec.cc"
board = root / "main/boards/m5stack/stick-s3/m5stack_stick_s3.cc"

src = audio.read_text(encoding="utf-8")
old = '''    if (output_volume_ <= 0) {
        ESP_LOGW(TAG, "Output volume value (%d) is too small, setting to default (10)", output_volume_);
        output_volume_ = 10;
    }

'''
if old not in src:
    raise SystemExit("AudioCodec::Start guard not found; upstream changed, refusing unsafe patch")
audio.write_text(src.replace(old, "", 1), encoding="utf-8")

src = board.read_text(encoding="utf-8")
start = src.find("    virtual void SetOutputVolume(int volume) override {")
end = src.find("\n    }\n};", start)
if start < 0 or end < 0:
    raise SystemExit("StickS3 audio override not found; refusing unsafe patch")
replacement = '''    virtual void SetOutputVolume(int volume) override {
        volume = std::max(0, std::min(100, volume));
        Settings settings("audio", true);
        const bool muted = settings.GetBool("speaker_muted", false);
        if (volume > 0) {
            settings.SetInt("speaker_last_volume", volume);
        }
        if (muted) {
            Es8311AudioCodec::SetOutputVolume(0);
            output_volume_ = 0;
            settings.SetInt("output_volume", 0);
            return;
        }
        const int scaled_volume = static_cast<int>(volume * 0.6f + 0.5f);
        Es8311AudioCodec::SetOutputVolume(scaled_volume);
        output_volume_ = volume;
        settings.SetInt("output_volume", volume);
    }

    void ToggleSpeakerMute() {
        Settings settings("audio", true);
        const bool muted = settings.GetBool("speaker_muted", false);
        if (!muted) {
            const int current = output_volume_ > 0 ? output_volume_
                                                   : settings.GetInt("speaker_last_volume", 60);
            settings.SetInt("speaker_last_volume", std::max(1, current));
            settings.SetBool("speaker_muted", true);
            Es8311AudioCodec::SetOutputVolume(0);
            output_volume_ = 0;
            settings.SetInt("output_volume", 0);
            ESP_LOGI(TAG, "Speaker muted; microphone remains enabled");
        } else {
            const int restore = std::max(1, std::min(100, settings.GetInt("speaker_last_volume", 60)));
            settings.SetBool("speaker_muted", false);
            SetOutputVolume(restore);
            ESP_LOGI(TAG, "Speaker unmuted; restored volume %d%%", restore);
        }
    }

    virtual void Start() override {
        Es8311AudioCodec::Start();
        Settings settings("audio", false);
        if (settings.GetBool("speaker_muted", false)) {
            Es8311AudioCodec::SetOutputVolume(0);
            output_volume_ = 0;
            ESP_LOGI(TAG, "Persistent speaker mute restored");
        }
    }'''
src = src[:start] + replacement + src[end + len("\n    }"):]
old_cb = '''        // User button on GPIO12: single click sets stored volume to 70%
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
new_cb = '''        // GPIO12 / USER: toggle persistent speaker mute. The microphone path is untouched.
        user_button_.OnClick([this]() {
            auto* codec = static_cast<Sticks3AudioCodec*>(GetAudioCodec());
            codec->ToggleSpeakerMute();
            GetDisplay()->ShowNotification(
                codec->output_volume() == 0 ? "Динамик: выкл." : "Динамик: вкл.", 1200);
        });'''
if old_cb not in src:
    raise SystemExit("Original USER button callback not found; refusing unsafe patch")
src = src.replace(old_cb, new_cb, 1)
if "#include <algorithm>" not in src:
    src = src.replace("#include <driver/i2c_master.h>", "#include <driver/i2c_master.h>\n#include <algorithm>", 1)
board.write_text(src, encoding="utf-8")
print("Applied StickS3 persistent speaker mute patch.")
