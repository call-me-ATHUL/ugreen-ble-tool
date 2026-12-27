# ugreen-ble-tool

BlueZ D-Bus CLI for the UGREEN BLE Mouse (OnMicro OM6621, VID 0x32C2/PID 0x6621).

Built from live REA of `C0:53:9F:86:9C:7A` ("UGREEN BLE Mouse", paired over BLE).

## What the mouse exposes

- HID `0x1812`: Report ID 1 (mouse: 8 buttons, X/Y 12-bit, wheel, AC pan),
  Report ID 3 (consumer). Input only — **no Output/Feature report**, so no
  HID-level host→mouse channel. Control Point (0x2a4c) and Protocol Mode
  (0x2a4e) are write-without-response (no ATT ACK).
- Vendor `0xfe59` service:
  - `00000003-0000-1000-8000-00805f9b34fb` ("RFCOMM"): read + write + notify,
    value `Version1.0`. **Safe host↔mouse candidate**: Write Request gets
    ATT Write Response (ACK); Read Request returns device value.
  - `8ec90001-…` write+notify, `8ec90002-…` write-without-response: Nordic
    Secure DFU UUID shapes. Tool only listens (`monitor --dfu`) by default;
    writes are double-gated.
- Device Info: Manufacturer `Beijing OnMicro Electronics Co., Ltd.`,
  HW `PAW320DB-TJhS`, SW `WU004S_V100_J0B`, PnP `02c2 3233 6601 00`.
- Battery `0x180f`: 100%, power state `03`.

## Usage

Needs `python3-dbus`, `python3-gi`, BlueZ, mouse connected.

```sh
./ugreen_ble.py list
./ugreen_ble.py read vendor-info
./ugreen_ble.py write vendor-info "hex:56 65 72 73 69 6f 6e 31 2e 30" --verify
./ugreen_ble.py ack                # two-way test: write ACK + read-back
./ugreen_ble.py monitor vendor-info --seconds 5
./ugreen_ble.py monitor --dfu --seconds 5   # passive listen on 8ec90001 only
```

`--device AA:BB:...` or `UGREEN_MOUSE_ADDR` selects another mouse.
`write <char> ... --allow-dfu-write` plus `UGREEN_ALLOW_DFU_WRITE=1` is
required to touch 8ec90001/8ec90002; don't without a DFU recovery plan.

## Verified live

- `list`, `read vendor-info` → `Version1.0`.
- `ack` → ATT Write Response received + unchanged read-back → 2-way OK.
- `monitor --dfu` / `monitor vendor-info` → subscription succeeds; no
  spontaneous notifications observed in 2s idle.
- Write-with-response to `vendor-info` succeeds and reads back.

## Limits

- ATT ACK ≠ application ACK: the vendor char accepted our payload and
  returned it on read; whether firmware acts on arbitrary payloads is
  unknown. Notifications may only fire on state changes (e.g. battery).
- Address rotates (`…:79` → `…:7A` observed); auto-detect matches name/path.
- Mouse sleeps and auto-disconnects; keep it awake before running.
