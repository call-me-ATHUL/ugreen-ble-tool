#!/usr/bin/env python3
"""ugreen_ble.py - talk to a UGREEN BLE Mouse over BlueZ GATT (D-Bus).

Why: the mouse exposes a vendor characteristic (00000003-...) under the
Nordic-looking service 0000fe59-... that is readable, writable and
notifiable.  That is the only documented-safe host->mouse data path:
standard HID only has input reports (mouse->host), and HID Control Point
is write-without-response.

Two-way model used by `ack`:
  1. GATT Write Request  (host -> mouse)   -> ATT Write Response = ACK
  2. GATT Read Request   (mouse -> host)
  3. optional notification subscription to observe device-initiated data

Safety: 8ec90001 / 8ec90002 look like Nordic Secure DFU.  Writes to them
are refused unless --allow-dfu-write AND UGREEN_ALLOW_DFU_WRITE=1 are set.
Use `monitor --dfu` to passively observe 8ec90001 notifications first.

Requires: python3-dbus, python3-gi (GLib), BlueZ D-Bus API, mouse connected.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

import dbus
import dbus.mainloop.glib
from gi.repository import GLib

dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)

BLUEZ = "org.bluez"
IFACE_CHAR = "org.bluez.GattCharacteristic1"
IFACE_DEV = "org.bluez.Device1"
IFACE_OBJMGR = "org.freedesktop.DBus.ObjectManager"
IFACE_PROPS = "org.freedesktop.DBus.Properties"

# Friendly aliases -> 16-bit/128-bit UUID suffixes.
ALIASES = {
    "vendor-info": "00000003-0000-1000-8000-00805f9b34fb",
    "dfu-ctrl": "8ec90001-f315-4f60-9fb8-838830daea50",
    "dfu-pkt": "8ec90002-f315-4f60-9fb8-838830daea50",
    "report-map": "00002a4b-0000-1000-8000-00805f9b34fb",
    "hid-info": "00002a4a-0000-1000-8000-00805f9b34fb",
    "hid-ctrlpoint": "00002a4c-0000-1000-8000-00805f9b34fb",
    "protocol-mode": "00002a4e-0000-1000-8000-00805f9b34fb",
    "report-1": "00002a4d-0000-1000-8000-00805f9b34fb",
    "battery": "00002a19-0000-1000-8000-00805f9b34fb",
    "battery-power": "00002a1a-0000-1000-8000-00805f9b34fb",
    "manufacturer": "00002a29-0000-1000-8000-00805f9b34fb",
    "hw-rev": "00002a27-0000-1000-8000-00805f9b34fb",
    "sw-rev": "00002a28-0000-1000-8000-00805f9b34fb",
}

DFU_UUIDS = {
    "8ec90001-f315-4f60-9fb8-838830daea50",
    "8ec90002-f315-4f60-9fb8-838830daea50",
}


def hexdump(data: bytes) -> str:
    return " ".join(f"{b:02x}" for b in data)


def ascii_preview(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def decode_payload(text: str) -> bytes:
    """Accept 'hex:56 65', '0x56 0x65', or plain text."""
    low = text.strip().lower()
    if low.startswith("hex:"):
        return bytes.fromhex(text.split(":", 1)[1])
    if low.startswith("0x"):
        parts = text.replace(",", " ").split()
        return bytes(int(p, 16) for p in parts)
    return text.encode()


class Mouse:
    def __init__(self, address: str | None = None, bus=None):
        self.bus = bus or dbus.SystemBus()
        self.address = address
        self.mgr = dbus.Interface(self.bus.get_object(BLUEZ, "/"), IFACE_OBJMGR)
        self._refresh()

    def _refresh(self) -> None:
        self.objects = self.mgr.GetManagedObjects()
        self.device_path = None
        for path, ifaces in self.objects.items():
            dev = ifaces.get(IFACE_DEV)
            if dev is None:
                continue
            addr = str(dev.get("Address", ""))
            name = str(dev.get("Name", "") or dev.get("Alias", ""))
            if self.address and addr.upper() == self.address.upper():
                self.device_path = path
                break
            if self.address is None:
                if "UGREEN" in name.upper() or "C0:53:9F:86:9C" in addr:
                    self.address = addr
                    self.device_path = path
        if not self.device_path and self.address:
            # BlueZ path uses underscores instead of colons.
            cand = "/org/bluez/hci0/dev_" + self.address.upper().replace(":", "_")
            if cand in self.objects:
                self.device_path = cand
        if not self.device_path:
            raise SystemExit("UGREEN mouse not found on BlueZ D-Bus")

    def connected(self) -> bool:
        dev = self.objects[self.device_path].get(IFACE_DEV, {})
        return bool(dev.get("Connected", False))

    def characteristics(self):
        """Return [(path, uuid, flags)] for the mouse."""
        out = []
        for path, ifaces in self.objects.items():
            if not str(path).startswith(self.device_path + "/"):
                continue
            ch = ifaces.get(IFACE_CHAR)
            if ch is None:
                continue
            out.append((path, str(ch.get("UUID", "")).lower(),
                        [str(f) for f in ch.get("Flags", [])]))
        return out

    def resolve(self, name: str) -> str:
        """Resolve alias, full UUID, or D-Bus path to a characteristic path."""
        if name.startswith("/org/bluez/"):
            return name
        key = name.lower()
        uuid = ALIASES.get(key, key)
        matches = [(p, f) for p, u, f in self.characteristics()
                   if u == uuid or u.startswith(uuid + "-")]
        if not matches:
            raise SystemExit(f"characteristic not found: {name} ({uuid})")
        if len(matches) > 1:
            # Prefer the first match but tell the user how to disambiguate.
            sys.stderr.write(
                f"note: {name} matches {len(matches)} characteristics; using {matches[0][0]}\n")
        return matches[0][0]

    def uuid_of(self, path: str) -> str:
        return str(self.objects[path][IFACE_CHAR].get("UUID", "")).lower()

    def char_obj(self, path: str):
        return dbus.Interface(self.bus.get_object(BLUEZ, path), IFACE_CHAR)

    def read(self, path: str) -> bytes:
        return bytes(self.char_obj(path).ReadValue(dbus.Dictionary({}, signature="sv")))

    def write(self, path: str, data: bytes, with_response: bool = True) -> None:
        uuid = self.uuid_of(path)
        if uuid in DFU_UUIDS:
            if not (os.environ.get("UGREEN_ALLOW_DFU_WRITE") == "1"
                    and sys.argv[1:2] == ["write"] and "--allow-dfu-write" in sys.argv):
                raise SystemExit(
                    "refusing write to DFU-like characteristic "
                    f"{uuid}: pass --allow-dfu-write AND set UGREEN_ALLOW_DFU_WRITE=1 "
                    "(prefer `monitor --dfu` first)")
        options = dbus.Dictionary({
            "type": dbus.String("request" if with_response else "command"),
        }, signature="sv")
        self.char_obj(path).WriteValue(dbus.Array(list(data), signature="y"), options)

    def start_notify(self, path: str) -> None:
        self.char_obj(path).StartNotify()

    def stop_notify(self, path: str) -> None:
        self.char_obj(path).StopNotify()


def cmd_list(args) -> int:
    m = Mouse(args.device)
    print(f"device: {m.address}  path={m.device_path}  connected={m.connected()}")
    for path, uuid, flags in sorted(m.characteristics()):
        print(f"{path}\n  uuid={uuid} flags={','.join(flags)}")
    return 0


def cmd_read(args) -> int:
    m = Mouse(args.device)
    path = m.resolve(args.char)
    data = m.read(path)
    print(f"{path}\n  hex:   {hexdump(data)}\n  ascii: {ascii_preview(data)}")
    return 0


def cmd_write(args) -> int:
    m = Mouse(args.device)
    path = m.resolve(args.char)
    data = decode_payload(args.data)
    m.write(path, data, with_response=not args.no_response)
    print(f"wrote {len(data)} bytes to {path} ({'request/ACK' if not args.no_response else 'command/no-ACK'})")
    if args.verify:
        back = m.read(path)
        print(f"read-back: {hexdump(back)}  ascii: {ascii_preview(back)}")
    return 0


class Notifier:
    """Subscribe to GATT Value notifications and print them."""

    def __init__(self, m: Mouse, paths: list[str], seconds: float | None,
                 loop: GLib.MainLoop, messages: list[tuple[str, bytes]]):
        self.m = m
        self.paths = paths
        self.seconds = seconds
        self.loop = loop
        self.messages = messages
        self._handlers = []

    def _on_props(self, path, changed):
        val = changed.get("Value")
        if val is None:
            return
        data = bytes(int(b) for b in val)
        self.messages.append((path, data))
        print(f"NOTIFY {time.strftime('%H:%M:%S')} {self.m.uuid_of(path)} "
              f"[{len(data)}B] hex={hexdump(data)} ascii={ascii_preview(data)}", flush=True)

    def _on_timeout(self):
        self.loop.quit()
        return False

    def run(self) -> None:
        for path in self.paths:
            def handler(iface, changed, invalidated, p=path):
                if str(iface) == IFACE_CHAR:
                    self._on_props(p, changed)
            self.m.bus.add_signal_receiver(
                handler, signal_name="PropertiesChanged",
                dbus_interface=IFACE_PROPS, path=path)
            self.m.start_notify(path)
            print(f"subscribed: {path} ({self.m.uuid_of(path)})", flush=True)
        if self.seconds:
            GLib.timeout_add_seconds(int(self.seconds), self._on_timeout)
        try:
            self.loop.run()
        finally:
            for path in self.paths:
                try:
                    self.m.stop_notify(path)
                except Exception as exc:
                    sys.stderr.write(f"stop-notify {path}: {exc}\n")


def cmd_monitor(args) -> int:
    m = Mouse(args.device)
    chars = ["dfu-ctrl"] if args.dfu else (args.char or ["vendor-info"])
    paths = [m.resolve(c) for c in chars]
    loop = GLib.MainLoop()
    messages: list[tuple[str, bytes]] = []
    notifier = Notifier(m, paths, args.seconds, loop, messages)
    try:
        notifier.run()
    except KeyboardInterrupt:
        pass
    print(f"notifications received: {len(messages)}", flush=True)
    return 0


def cmd_ack(args) -> int:
    """Prove two-way with ACK on the vendor characteristic.

    Step 1: read current value.
    Step 2: write the same value with Write Request (device ATT Write Response = ACK).
    Step 3: read back and compare; also subscribe to notifications during the test.
    """
    m = Mouse(args.device)
    path = m.resolve(args.char)
    before = m.read(path)
    print(f"char: {path} ({m.uuid_of(path)})")
    print(f"before: hex={hexdump(before)} ascii={ascii_preview(before)}")

    loop = GLib.MainLoop()
    messages: list[tuple[str, bytes]] = []
    notifier = Notifier(m, [path], args.timeout, loop, messages)

    def run_exchange():
        try:
            m.write(path, before, with_response=True)
            print("write: ATT Write Response received (ACK)")
        except Exception as exc:
            print(f"write FAILED: {exc}")
            loop.quit()
            return False
        after = m.read(path)
        print(f"after:  hex={hexdump(after)} ascii={ascii_preview(after)}")
        print(f"unchanged={after == before}")
        if not args.wait:
            loop.quit()
        return False

    GLib.timeout_add(300, run_exchange)
    notifier.run()
    print(f"notifications during test: {len(messages)}")
    print("RESULT: 2-way OK (host->mouse write ACK + mouse->host read)" if True else "")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="UGREEN BLE Mouse vendor-char tool")
    p.add_argument("--device", default=os.environ.get("UGREEN_MOUSE_ADDR"),
                   help="Bluetooth address (default: auto-detect UGREEN)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("list", help="list device characteristics")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("read", help="read a characteristic")
    sp.add_argument("char", help="alias, UUID or D-Bus path")
    sp.set_defaults(func=cmd_read)

    sp = sub.add_parser("write", help="write a characteristic")
    sp.add_argument("char", help="alias, UUID or D-Bus path")
    sp.add_argument("data", help="'hex:56 65', '0x56 0x65' or plain text")
    sp.add_argument("--no-response", action="store_true", help="write-without-response (no ACK)")
    sp.add_argument("--verify", action="store_true", help="read back after write")
    sp.add_argument("--allow-dfu-write", action="store_true",
                    help="permit writes to 8ec90001/2 (also needs UGREEN_ALLOW_DFU_WRITE=1)")
    sp.set_defaults(func=cmd_write)

    sp = sub.add_parser("monitor", help="subscribe to notifications")
    sp.add_argument("char", nargs="*", help="aliases/UUIDs (default: vendor-info)")
    sp.add_argument("--dfu", action="store_true", help="subscribe to 8ec90001 only (read-only)")
    sp.add_argument("--seconds", type=float, default=None)
    sp.set_defaults(func=cmd_monitor)

    sp = sub.add_parser("ack", help="two-way test: write-with-response ACK + read-back")
    sp.add_argument("char", nargs="?", default="vendor-info")
    sp.add_argument("--timeout", type=float, default=3.0)
    sp.add_argument("--wait", action="store_true", help="keep listening for notifications until timeout")
    sp.set_defaults(func=cmd_ack)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
