#!/usr/bin/env python3
"""
flash_p15.py - Bluetooth-LE firmware flasher for the YICHIP YC3121-based
Pristar/Marklife P15 label printer (model string "P15", boot "B1.x").

PROTOCOL (reverse-engineered from the Marklife Android app, com.yxqapp.sdk):
    DeviceManager.P50SFirmwareUpdate(image) streams, to GATT characteristic
    0000ff02 (the normal print/write channel), the single payload:

        1F 75 <len:4 big-endian> <entire raw firmware image bytes>

    written in small chunks (the app uses ~87-byte chunks). The resident
    bootloader receives it, writes the APP flash region, verifies and reboots.
    The firmware image is sent RAW (no wrapping, no signature).

USE THIS TOOL FOR TWO THINGS:
  * Recovery / restore stock:   --image <stock P15_APP_V1.0.23 image>
                                (not included in this repository; use your own copy)
  * Flashing a patched image:   --image firmware/P15_APP_V1.0.23_usbpatch_v4.bin

!!! RISK: flashing modifies the printer's firmware. A bad image is intended to
    be recoverable by re-flashing (the bootloader is separate/resident), but
    this is NOT guaranteed. Keep a stock image handy to restore. Do not
    interrupt a flash. See README.md.

Requires: pip install bleak
"""
import argparse, asyncio, sys, time

SERVICE_UUID = "0000ff00-0000-1000-8000-00805f9b34fb"
TX_CHAR      = "0000ff02-0000-1000-8000-00805f9b34fb"   # write to printer
RX_CHAR      = "0000ff01-0000-1000-8000-00805f9b34fb"   # notify from printer
CX_CHAR      = "0000ff03-0000-1000-8000-00805f9b34fb"   # flow-control / credits

async def prefer_le_bearer(address: str) -> bool:
    """Linux/BlueZ only: ask BlueZ to use Bluetooth LE, not Classic, for this device.

    The P15 is dual-mode. BlueZ's Device1.Connect() picks one bearer and, with the default
    "last-seen" policy, often picks Classic, which fails with
    `br-connection-profile-unavailable`. Setting the (experimental) Device1.PreferredBearer
    property to "le" fixes that per device, without root and without touching other devices.
    It needs BlueZ 5.78+ with `Experimental = true` in /etc/bluetooth/main.conf; where the
    property is missing this does nothing and returns False (the old workaround then applies:
    `sudo btmgmt power off && sudo btmgmt bredr off && sudo btmgmt power on`).
    """
    import sys
    if not sys.platform.startswith("linux"):
        return False
    try:
        from dbus_fast import BusType, Message, MessageType, Variant
        from dbus_fast.aio import MessageBus
    except ImportError:
        return False

    async def set_on_known_devices() -> bool:
        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        try:
            reply = await bus.call(Message(
                destination="org.bluez", path="/",
                interface="org.freedesktop.DBus.ObjectManager", member="GetManagedObjects"))
            if reply.message_type == MessageType.ERROR:
                return False
            done = False
            for path, interfaces in reply.body[0].items():
                dev = interfaces.get("org.bluez.Device1")
                if not dev or "PreferredBearer" not in dev:
                    continue
                if str(dev["Address"].value).upper() != address.upper():
                    continue
                if dev["PreferredBearer"].value == "le":
                    done = True
                    continue
                result = await bus.call(Message(
                    destination="org.bluez", path=path,
                    interface="org.freedesktop.DBus.Properties", member="Set",
                    signature="ssv", body=["org.bluez.Device1", "PreferredBearer", Variant("s", "le")]))
                done = done or result.message_type != MessageType.ERROR
            return done
        finally:
            bus.disconnect()

    try:
        if await set_on_known_devices():
            return True
        # BlueZ has no entry for the device yet: let it be discovered once, then retry.
        from bleak import BleakScanner
        await BleakScanner.find_device_by_address(address, timeout=8.0)
        return await set_on_known_devices()
    except Exception:
        return False

def build_payload(image: bytes) -> bytes:
    n = len(image)
    header = bytes([0x1F, 0x75, (n >> 24) & 0xFF, (n >> 16) & 0xFF, (n >> 8) & 0xFF, n & 0xFF])
    return header + image

async def find_printer(adapter=None, name_prefix="P15", address=None):
    from bleak import BleakScanner
    if address:
        return address
    print(f"[*] Scanning for a BLE device whose name starts with {name_prefix!r} ...")
    devs = await BleakScanner.discover(timeout=8.0, adapter=adapter)
    for d in devs:
        if d.name and d.name.startswith(name_prefix):
            print(f"[*] Found {d.name}  {d.address}")
            return d.address
    print("[!] No matching device found. Pass --address <MAC> explicitly.")
    print("    Seen:", ", ".join(f"{d.name}({d.address})" for d in devs if d.name))
    return None

async def flash(address, image_path, chunk=20, delay=0.02, adapter=None, dry_run=False):
    image = open(image_path, "rb").read()
    payload = build_payload(image)
    print(f"[*] Image {image_path}: {len(image)} bytes; payload with 1F 75 header: {len(payload)} bytes")
    print(f"[*] Header: {payload[:6].hex(' ')}")
    if dry_run:
        print("[*] --dry-run: not connecting or writing. Payload prepared OK.")
        return True

    from bleak import BleakClient

    # Credit-based flow control, matching com.yxqapp.sdk.BluetoothPort:
    #   ff03 notify: [01,04]=init credit to 4; [01,XX]=add XX credits; [02,lo,hi]=MTU.
    #   send one <=`chunk`-byte write to ff02 per credit, ~30ms pacing, wait when credit==0.
    state = {"credit": 0, "mtu": None, "got_init": False, "errors": []}
    rx_log = []

    def on_cx(_h, data):
        v = bytes(data)
        if len(v) == 2 and v[0] == 1:
            if v[1] == 4 and not state["got_init"]:
                state["credit"] = 4; state["got_init"] = True
            else:
                state["credit"] += v[1]
        elif len(v) == 3 and v[0] == 2:
            state["mtu"] = (v[2] << 8) | v[1]
    def on_rx(_h, data):
        rx_log.append(bytes(data))

    await prefer_le_bearer(address)
    async with BleakClient(address, adapter=adapter, timeout=20) as c:
        print(f"[*] Connected to {address}")
        svcs = c.services
        if not svcs.get_characteristic(TX_CHAR):
            print(f"[!] Characteristic {TX_CHAR} not found; aborting. Services present:")
            for s in svcs:
                print("   ", s.uuid)
            return False
        try:
            await c.start_notify(CX_CHAR, on_cx)
        except Exception as e:
            print(f"[~] Could not subscribe credit char {CX_CHAR}: {e}")
        try:
            await c.start_notify(RX_CHAR, on_rx)
        except Exception as e:
            print(f"[~] Could not subscribe RX char: {e}")

        # wait for the device's initial credit grant (01 04)
        print("[*] Waiting for initial flow-control credit from device ...")
        for _ in range(60):
            if state["got_init"]:
                break
            await asyncio.sleep(0.05)
        if not state["got_init"]:
            print("[~] No initial credit seen; starting with credit=4 as the app fallback.")
            state["credit"] = 4
        if state["mtu"]:
            print(f"[*] Negotiated MTU ~{state['mtu']} (chunk stays {chunk}).")

        total = len(payload)
        sent = 0
        t0 = time.time()
        stall = 0.0
        print(f"[*] Streaming {total} bytes to {TX_CHAR} honoring credits ...")
        while sent < total:
            if state["credit"] <= 0:
                await asyncio.sleep(delay); stall += delay
                if stall > 15.0:
                    print(f"\n[!] No credits for 15s at {sent}/{total}. Device stalled; aborting.")
                    print("    The firmware may be partially written. Power-cycle the printer and")
                    print("    re-run with the STOCK image to recover.")
                    return False
                continue
            stall = 0.0
            part = payload[sent:sent + chunk]
            await c.write_gatt_char(TX_CHAR, part, response=False)
            state["credit"] -= 1
            sent += len(part)
            if sent % (chunk * 25) < chunk or sent == total:
                pct = sent * 100 // total
                rate = sent / max(1e-3, (time.time() - t0))
                print(f"\r[*] Sent {sent}/{total} ({pct}%)  {rate/1024:.1f} KiB/s  credit={state['credit']}   ",
                      end="", flush=True)
            await asyncio.sleep(delay)
        print("\n[*] All bytes written. Waiting for device to verify/reboot ...")
        await asyncio.sleep(6.0)
        if rx_log:
            print("[*] Device RX notifications during flash:")
            for n in rx_log[-12:]:
                print("     ", n.hex(' '), n)
        print("[*] Done streaming. The printer answers 'OK' (4f 4b) when it accepted the image.")
        print("    NOW POWER-CYCLE THE PRINTER: hold the power button until it turns off, then")
        print("    turn it on again. It does not start the new firmware properly until you do.")
        print("    If it misbehaves afterwards, re-run with the STOCK image to recover.")
    return True

async def check(address, adapter=None):
    """Read-only: ask the printer for its model, firmware and bootloader version."""
    from bleak import BleakClient
    got = bytearray()
    answers = {}
    await prefer_le_bearer(address)
    async with BleakClient(address, adapter=adapter, timeout=20) as c:
        await c.start_notify(RX_CHAR, lambda _h, d: got.extend(bytes(d)))
        for name, cmd in (("model", "10ff20f0"), ("firmware", "10ff20f1"), ("boot", "10ff20ef")):
            got.clear()
            await c.write_gatt_char(TX_CHAR, bytes.fromhex(cmd), response=False)
            await asyncio.sleep(2.0)
            answers[name] = bytes(got)
            text = "".join(chr(b) for b in got if 32 <= b < 127)
            print(f"    {name:9s}: {text!r}   (raw {bytes(got).hex(' ')})")
    ok = b"P15" in answers["model"] and b"B1" in answers["boot"]
    if ok:
        print("[*] This is a P15 with a B1.x bootloader: the images in firmware/ are for this printer.")
    else:
        print("[!] NOT a P15 with a B1.x bootloader. Do NOT flash the images in firmware/ to it.")
    return ok

def main():
    ap = argparse.ArgumentParser(description="Flash firmware to the P15 label printer over BLE.")
    ap.add_argument("--image", help="firmware .bin to flash (stock image = recovery)")
    ap.add_argument("--check", action="store_true",
                    help="only read model/firmware/bootloader version and say whether this printer is compatible")
    ap.add_argument("--address", help="printer BLE MAC (skip scan)")
    ap.add_argument("--name-prefix", default="P15", help="BLE name prefix to scan for (default P15)")
    ap.add_argument("--adapter", default=None, help="HCI adapter, e.g. hci0")
    ap.add_argument("--chunk", type=int, default=87, help="BLE write chunk size (default 87, matching the app)")
    ap.add_argument("--delay", type=float, default=0.03, help="seconds per flow-control tick (default 0.03 = app's 30ms)")
    ap.add_argument("--dry-run", action="store_true", help="prepare payload only; do not connect/write")
    ap.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    a = ap.parse_args()
    if a.check:
        async def run_check():
            addr = a.address or await find_printer(a.adapter, a.name_prefix)
            if not addr:
                sys.exit(2)
            sys.exit(0 if await check(addr, a.adapter) else 4)
        asyncio.run(run_check())
        return
    if not a.image:
        ap.error("--image is required unless --check is given")

    if not a.dry_run and not a.yes:
        print("!!! This will OVERWRITE the printer's firmware over Bluetooth.")
        print(f"    Image: {a.image}")
        print("    Keep the stock image handy to recover. Do not interrupt.")
        if input("    Type 'FLASH' to proceed: ").strip() != "FLASH":
            print("Aborted."); sys.exit(1)

    async def run():
        if a.dry_run:
            ok = await flash(a.address or "DRYRUN", a.image, a.chunk, a.delay, a.adapter, True)
            sys.exit(0 if ok else 3)
        addr = a.address or await find_printer(a.adapter, a.name_prefix)
        if not addr:
            sys.exit(2)
        ok = await flash(addr, a.image, a.chunk, a.delay, a.adapter, False)
        sys.exit(0 if ok else 3)
    asyncio.run(run())

if __name__ == "__main__":
    main()
