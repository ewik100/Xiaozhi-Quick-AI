# Build verification

The GitHub Actions workflow builds the M5Stack StickS3 firmware from a pinned
upstream revision using ESP-IDF v6.1.1.

The artifact includes two different binary formats:

- `Xiaozhi-Quick-AI-StickS3.bin`: merged image for direct flashing.
- `Xiaozhi-Quick-AI-StickS3-M5Launcher.bin`: application/data package for
  the M5 Launcher WebUI/OTA installer. Do not flash this package at address 0.

The Launcher package step verifies the partition-table signature, the single
application entry, supported data-partition entries, ESP image size, and SHA-256.

A successful CI run verifies compilation and package structure only. It does
not replace testing on a physical StickS3.
