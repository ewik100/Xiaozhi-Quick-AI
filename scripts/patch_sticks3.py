#!/usr/bin/env python3
"""Apply the small, reviewable StickS3 speaker-mute prototype patch."""
from pathlib import Path
import re
import sys

source = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("main/boards/m5stack/stick-s3/m5stack_stick_s3.cc")
text = source.read_text(encoding="utf-8")

old_class_start = "// reduce the output volume to 60%"
start = text.find(old_class_start)
if start < 0:
    raise SystemExit("Expected StickS3 audio codec class marker was not found; refusing to patch.")

class_match = re.search(
    r"// reduce the output volume to 60%\s*class Sticks3AudioCodec : public Es8311AudioCodec \{.*?\n\};",
    text[start:],
    flags=re.S,
)
if not class_match:
    raise SystemExit("Could not locate the complete Sticks3AudioCodec class; refusing to patch.")

new_class = r'''// StickS3 speaker mute is stored separately from microphone state.
class Sticks3AudioCodec : public Es8311AudioCodec {
public:
    Sticks3AudioCodec(void* i2c_master_handle, i2c_port_t i2c_port, int input_sample_rate, int output_sample_rate,
        gpio_num_t mclk, gpio_num_t bclk, gpio_num_t ws, gpio_num_t dout, gpio_num_t din,
        gpio_num_t pa_pin, uint8_t es8311_addr, bool use_mclk = true, bool pa_inverted = false)
        : Es8311AudioCodec(i2c_master_handle, i2c_port, input_sample_rate, output_sample_rate,
                          mclk, bclk, ws, dout, din, pa_pin, es8311_addr, use_mclk, pa_inverted) {}

    void SetOutputVolume(int volume) override {
        volume = std::clamp(volume, 0, 100);
        Settings settings("audio", true);
        settings.SetInt("output_volume", volume);
        ApplyHardwareVolume(volume, settings.GetBool("speaker_muted", false));
    }

    void ToggleSpeakerMute() {
        Settings settings("audio", true);
        const bool muted = !settings.GetBool("speaker_muted", false);
        settings.SetBool("speaker_muted", muted);
        const int volume = settings.GetInt("output_volume", 60);
        ApplyHardwareVolume(volume, muted);
        ESP_LOGI(TAG, "Speaker %s (microphone remains enabled)", muted ? "muted" : "unmuted");
    }

    void ApplySavedMuteState() {
        Settings settings("audio", false);
        ApplyHardwareVolume(settings.GetInt("output_volume", 60),
                            settings.GetBool("speaker_muted", false));
    }

private:
    void ApplyHardwareVolume(int volume, bool muted) {
        volume = std::clamp(volume, 0, 100);
        const int scaled_volume = muted ? 0 : static_cast<int>(volume * 0.6f + 0.5f);
        Es8311AudioCodec::SetOutputVolume(scaled_volume);
        // The base codec persists its hardware value; restore the user's logical value.
        output_volume_ = volume;
        Settings settings("audio", true);
        settings.SetInt("output_volume", volume);
    }
};'''
absolute_start = start
absolute_end = start + class_match.end()
text = text[:absolute_start] + new_class + text[absolute_end:]

old_button = r'''        // User button on GPIO12: single click sets stored volume to 70%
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
new_button = r'''        // USER button toggles speaker mute only; microphone capture is untouched.
        user_button_.OnClick([this]() {
            auto* codec = static_cast<Sticks3AudioCodec*>(GetAudioCodec());
            if (codec != nullptr) {
                codec->ToggleSpeakerMute();
            }
        });'''
if old_button not in text:
    raise SystemExit("Expected USER button handler was not found; refusing to patch.")
text = text.replace(old_button, new_button, 1)

old_return = r'''        return &audio_codec;
    }

    virtual Display* GetDisplay() override {'''
new_return = r'''        static bool saved_state_applied = false;
        if (!saved_state_applied) {
            audio_codec.ApplySavedMuteState();
            saved_state_applied = true;
        }
        return &audio_codec;
    }

    virtual Display* GetDisplay() override {'''
if old_return not in text:
    raise SystemExit("Expected GetAudioCodec return point was not found; refusing to patch.")
text = text.replace(old_return, new_return, 1)

source.write_text(text, encoding="utf-8")
print(f"Patched {source}: persistent speaker mute on USER button; microphone path unchanged.")
