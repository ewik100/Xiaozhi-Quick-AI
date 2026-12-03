# Xiaozhi Quick AI — M5Stack StickS3 (prototype)

Experimental firmware customization based on the upstream [78/xiaozhi-esp32](https://github.com/78/xiaozhi-esp32).

## Hardware
- M5Stack StickS3 (ESP32-S3, 8 MB flash, 8 MB PSRAM, 135×240 LCD)
- Upstream board definition: `m5stack-stick-s3`

## Prototype scope
- Preserves the upstream voice pipeline and official XiaoZhi service connection.
- Adds a persistent speaker mute toggle to the StickS3 user button (GPIO12).
- Speaker mute is independent of microphone capture: it changes output volume only.
- Mute state and last selected output volume are stored in NVS.
- Uses the upstream LCD chat UI. This first prototype does **not** yet implement persistent conversation history or a redesigned full-screen chat layout.

## Controls
- BOOT: upstream chat / wake interaction.
- USER (GPIO12): toggle speaker mute. The mute setting survives reboot.

## Build
GitHub Actions builds the upstream firmware with the local StickS3 patch. Open **Actions → Build StickS3 prototype** and download the `sticks3-prototype-bin` artifact. It contains a merged flash image named `Xiaozhi-Quick-AI-StickS3.bin`.

The build is experimental. A successful CI build verifies compilation and packaging, not physical operation on every device. Test only after confirming the exact board revision and keep a known-good official firmware available for recovery.

## Upstream and licensing
The firmware is derived from [78/xiaozhi-esp32](https://github.com/78/xiaozhi-esp32). Its license and copyright notices remain applicable. This repository's patch scripts and workflow are provided as a prototype; see upstream for the complete source and license.


## Build status
The first CI build is queued by a follow-up repository update. Until a successful Actions run is visible, no flashable BIN is published.
