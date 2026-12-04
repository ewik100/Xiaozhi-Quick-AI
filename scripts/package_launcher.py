#!/usr/bin/env python3
"""Build a minimal M5 Launcher WebUI package from a merged ESP-IDF image."""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys
from pathlib import Path

PT_OFFSET = 0x8000
PT_SIZE = 0x1000
ENTRY_SIZE = 32
APP_TYPES = {0x00, 0x10, 0x20}
DATA_TYPES = {0x81, 0x82, 0x83}


def align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) & ~(alignment - 1)


def measure_esp_image(data: bytes, offset: int) -> int:
    if offset + 24 > len(data) or data[offset] != 0xE9:
        raise ValueError(f"ESP app image magic missing at 0x{offset:X}")
    segments = data[offset + 1]
    if not 1 <= segments <= 16:
        raise ValueError(f"Invalid ESP image segment count: {segments}")
    cursor = offset + 24
    for _ in range(segments):
        if cursor + 8 > len(data):
            raise ValueError("Truncated ESP image segment header")
        size = struct.unpack_from("<I", data, cursor + 4)[0]
        cursor += 8
        if size > len(data) - cursor:
            raise ValueError("Truncated ESP image segment")
        cursor += size
    end = align_up(cursor, 16) + 1
    if data[offset + 23]:
        end += 32
    end = align_up(end, 16)
    if end > len(data) or end <= offset:
        raise ValueError("ESP image length is invalid or truncated")
    return end - offset


def parse_table(data: bytes) -> list[dict[str, int | str]]:
    if len(data) < PT_OFFSET + PT_SIZE or data[PT_OFFSET:PT_OFFSET + 3] != b"\xAA\x50\x01":
        raise ValueError("M5 Launcher partition-table signature not found at 0x8000")
    result = []
    for pos in range(PT_OFFSET, PT_OFFSET + PT_SIZE, ENTRY_SIZE):
        row = data[pos:pos + ENTRY_SIZE]
        if row[:2] in (b"\xFF\xFF", b"\xEB\xEB"):
            break
        if row[:2] != b"\xAA\x50":
            raise ValueError(f"Invalid partition-table row at 0x{pos:X}")
        part_type, subtype = row[2], row[3]
        offset, size = struct.unpack_from("<II", row, 4)
        label = row[12:28].split(b"\0", 1)[0].decode("ascii", "replace")
        result.append({"type": part_type, "subtype": subtype, "offset": offset,
                       "size": size, "label": label})
    return result


def make_package(source: bytes) -> tuple[bytes, dict[str, int | str]]:
    source_parts = parse_table(source)
    apps = [p for p in source_parts if p["type"] == 0 and p["subtype"] in APP_TYPES]
    if not apps:
        raise ValueError("No installable application partition in source image")
    app = next((p for p in apps if p["subtype"] == 0x10), apps[0])
    app_offset = int(app["offset"])
    app_length = measure_esp_image(source, app_offset)
    app_capacity = int(app["size"])
    if app_length > app_capacity:
        raise ValueError("Application does not fit its source partition")

    data_parts = [p for p in source_parts
                  if p["type"] == 1 and p["subtype"] in DATA_TYPES and int(p["offset"]) < len(source)]
    if not data_parts:
        raise ValueError("No supported data partition payload found")

    copies: list[tuple[int, bytes]] = [
        (app_offset, source[app_offset:app_offset + app_length])
    ]
    image_end = app_offset + app_length
    for part in data_parts:
        offset = int(part["offset"])
        copy_size = min(int(part["size"]), len(source) - offset)
        if copy_size <= 0:
            continue
        copies.append((offset, source[offset:offset + copy_size]))
        image_end = max(image_end, offset + copy_size)
    if len(copies) != len(data_parts) + 1:
        raise ValueError("One or more selected data partition payloads are empty")

    # The WebUI parser checks AA 50 01 at 0x8000, then remembers the last app
    # row. Put a data row first, followed by exactly one app row, so it cannot
    # accidentally select the unused ota_1 partition from the factory image.
    table = bytearray(b"\xFF" * PT_SIZE)

    def write_entry(index: int, part_type: int, subtype: int,
                    offset: int, size: int, label: str) -> None:
        label_bytes = label.encode("ascii")
        if len(label_bytes) > 15:
            raise ValueError(f"Partition label too long: {label}")
        row = bytearray(ENTRY_SIZE)
        struct.pack_into("<HBBII", row, 0, 0x50AA, part_type, subtype, offset, size)
        row[12:28] = label_bytes + b"\0" * (16 - len(label_bytes))
        struct.pack_into("<I", row, 28, 0)
        start = index * ENTRY_SIZE
        table[start:start + ENTRY_SIZE] = row

    for index, part in enumerate(data_parts):
        write_entry(index, 1, int(part["subtype"]), int(part["offset"]),
                    int(part["size"]), str(part["label"]))
    write_entry(len(data_parts), 0, 0, app_offset, app_capacity, "app")

    output = bytearray(b"\xFF" * image_end)
    output[PT_OFFSET:PT_OFFSET + PT_SIZE] = table
    for offset, payload in copies:
        output[offset:offset + len(payload)] = payload

    verified = parse_table(bytes(output))
    verified_apps = [p for p in verified if p["type"] == 0 and p["subtype"] in APP_TYPES]
    verified_data = [p for p in verified if p["type"] == 1 and p["subtype"] in DATA_TYPES]
    if len(verified_apps) != 1 or len(verified_data) != len(data_parts):
        raise ValueError("Generated Launcher partition table failed self-check")
    if int(verified_apps[0]["offset"]) != app_offset:
        raise ValueError("Generated Launcher app offset mismatch")
    if measure_esp_image(bytes(output), app_offset) != app_length:
        raise ValueError("Generated Launcher ESP image self-check failed")
    for part in verified_data:
        if int(part["offset"]) >= len(output):
            raise ValueError(f"Missing data payload for {part['label']}")

    info = {
        "app_offset": app_offset,
        "app_size": app_length,
        "app_capacity": app_capacity,
        "data_partitions": len(data_parts),
        "package_size": len(output),
        "sha256": hashlib.sha256(output).hexdigest(),
    }
    return bytes(output), info


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        image, info = make_package(args.input.read_bytes())
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(image)
        print("M5 Launcher package verified:")
        for key, value in info.items():
            print(f"  {key}: {value}")
        return 0
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
