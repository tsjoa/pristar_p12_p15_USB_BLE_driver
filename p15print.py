#!/usr/bin/env python3
# /// script
# dependencies = ["qrcode", "bleak"]   # only used by --qr / Bluetooth
# ///
"""Print text or an image on a Pristar / Marklife P15 or P12 label printer.

Prints over USB when a printer is plugged in, otherwise over Bluetooth LE.
Over USB the P15 needs the USB-patched firmware (firmware/P15_APP_V1.0.23_usbpatch_v4.bin,
see FLASHING.md); the P12 prints over USB with its factory firmware. USB works on Linux
(usblp, /dev/usb/lp*) and Windows (the built-in usbprint driver, no Zadig/libusb).
Needs ImageMagick ("magick", or "convert" on Linux) on this computer, plus the
Python packages "qrcode" for --qr and "bleak" for Bluetooth.

  ./p15print.py --text "Hello"
  ./p15print.py --text "Hello" --length 40           # fit onto one 12x40 mm label
  ./p15print.py --text "Box 12" --qr                 # text followed by a QR code of it
  ./p15print.py --image logo.png --copies 2
  ./p15print.py --text "Hello" --preview out.png     # render only, no printing
"""
import argparse
import asyncio
import glob
import os
import shutil
import subprocess
import sys
import uuid

HEAD_DOTS = 96            # print head width in dots (12 mm tape at 203 dpi)
ROW_BYTES = HEAD_DOTS // 8
DOTS_PER_MM = 8
VENDOR = 0x09C7
MODELS = {0x00D1: "p15", 0x0011: "p12"}   # USB product id -> model
# The P15 firmware keeps a job's size (rows * 12 bytes) in 16 bits; for the P12
# the limit is the 16-bit row count in the raster header.
MAX_ROWS = {"p15": 65535 // ROW_BYTES, "p12": 65535}
JOB_END = b"\x10\xff\xf1\x45"   # without this the firmware never accepts another job
# P12 only: print darkness (10 FF 10 00 <0..2>), wake-up padding, start printing.
P12_START = b"\x10\xff\x10\x00\x02" + bytes(15) + b"\x10\xff\xf1\x02"
# P12 only: feed 7 mm after the image (ESC J <dots>) so the label reaches the tear bar.
P12_FEED = b"\x1b\x4a" + bytes([7 * DOTS_PER_MM])
QR_GAP = 2 * DOTS_PER_MM        # blank dots between the text and the QR code
# Bluetooth LE: the printers' L11 service ff00, written on ff02, credits on ff03.
BLE_WRITE = "0000ff02-0000-1000-8000-00805f9b34fb"
BLE_CREDIT = "0000ff03-0000-1000-8000-00805f9b34fb"
BLE_CHUNK = {"p15": 95, "p12": 90}   # bytes per write, as the vendor app uses
BLE_SCAN_SECONDS = 10
GUID_DEVINTERFACE_USBPRINT =uuid.UUID("28d78fad-5a12-11d1-ae5b-0000f803a8c2")


def magick():
    exe = shutil.which("magick")
    if not exe and os.name != "nt":   # Windows has an unrelated convert.exe (disk tool)
        exe = shutil.which("convert")
    if not exe:
        sys.exit("ImageMagick not found (need 'magick'%s)."
                 % ("" if os.name == "nt" else " or 'convert'"))
    return exe


def qr_pbm(text, band):
    """Return (PBM bytes, dots per module, size in dots) of a QR code for text.

    The code is at most band dots square.

    Each module is a whole number of dots (at least 2) so the code stays crisp. The
    blank tape edges (--margin) and the gap to the text act as the quiet zone.
    """
    try:
        import qrcode
    except ImportError:
        sys.exit("--qr needs the Python 'qrcode' package: pip install qrcode "
                 "(or run the script with 'uv run p15print.py', which installs it)")
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    dots = band // n
    if dots < 2:
        sys.exit("text too long for a readable QR code on 12 mm tape (%d modules, "
                 "max %d); shorten it or lower --margin" % (n, band // 2))
    rows = "\n".join(" ".join("1" if m else "0" for m in row) for row in matrix)
    pbm = ("P1\n%d %d\n%s\n" % (n, n, rows)).encode()
    return pbm, dots, n * dots


def render(args):
    """Return (rows, raster_bytes): 96-dot-wide 1bpp bitmap, tape length along rows."""
    band = HEAD_DOTS - 2 * args.margin        # usable dots across the tape
    pad = args.pad * DOTS_PER_MM
    qr_input, qr_width = None, 0
    if args.qr:
        qr_input, qr_dots, qr_size = qr_pbm(args.text, band)
        qr_width = qr_size + QR_GAP          # QR plus the blank gap before it
    if args.length:                           # fixed label length: fit the content inside it
        total = round(args.length * DOTS_PER_MM)
        box = "%dx%d" % (max(8, total - 2 * pad - qr_width), band)
        extent = "%dx%d" % (total, HEAD_DOTS)
    else:                                     # as long as the content needs
        box = "x%d" % band
        extent = "%%[fx:w+%d]x%d" % (2 * pad, HEAD_DOTS)
    cmd = [magick(), "-background", "white", "-fill", "black"]
    if args.text is not None:
        if args.font:
            cmd += ["-font", args.font]
        cmd += ["-gravity", "center", "-size", box, "label:" + args.text]
    else:
        cmd += [args.image, "-alpha", "remove", "-resize", box]
    if args.qr:                               # QR after the text, along the tape
        cmd += ["(", "pbm:-", "-scale", "%d00%%" % qr_dots, "-gravity", "east", "-extent", "%dx%d" % (qr_width, qr_size), ")",
                "-gravity", "center", "+append"]
    cmd += ["-gravity", "center", "-extent", extent]
    cmd += ["-rotate", str(args.rotate)]
    cmd += ["-colorspace", "gray"]
    cmd += ["-monochrome"] if args.dither else ["-threshold", "50%"]
    if args.preview:
        subprocess.run(cmd + [args.preview], input=qr_input, check=True)
    pbm = subprocess.run(cmd + ["pbm:-"], input=qr_input, check=True,
                         capture_output=True).stdout
    return parse_pbm(pbm)


def parse_pbm(data):
    """Parse a binary PBM (P4). Its packing (1 = black, MSB first) is the raster format."""
    fields, pos = [], 0
    while len(fields) < 3:
        while data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b"#":
            pos = data.index(b"\n", pos) + 1
            continue
        end = pos
        while not data[end:end + 1].isspace():
            end += 1
        fields.append(data[pos:end])
        pos = end
    if fields[0] != b"P4":
        sys.exit("unexpected image format from ImageMagick")
    width, rows = int(fields[1]), int(fields[2])
    if width != HEAD_DOTS:
        sys.exit("rendered image is %d dots wide, expected %d" % (width, HEAD_DOTS))
    raster = data[pos + 1:pos + 1 + rows * ROW_BYTES]
    if len(raster) != rows * ROW_BYTES:
        sys.exit("short image data from ImageMagick")
    return rows, raster


def build_job(model, rows, raster):
    header = b"\x1d\x76\x30\x00" + bytes([ROW_BYTES, 0, rows & 0xFF, rows >> 8])
    if model == "p12":
        return P12_START + header + raster + P12_FEED + JOB_END
    return header + raster + JOB_END


def find_device():
    """Return (device path, model) of the first P15/P12 on USB, or None."""
    found = find_devices_windows() if os.name == "nt" else find_devices_linux()
    return found[0] if found else None


def find_devices_linux():
    found = []
    for path in sorted(glob.glob("/sys/class/usbmisc/lp*")):
        try:
            usb = os.path.realpath(os.path.join(path, "device", ".."))
            vid = int(open(os.path.join(usb, "idVendor")).read(), 16)
            pid = int(open(os.path.join(usb, "idProduct")).read(), 16)
        except (OSError, ValueError):
            continue
        if vid == VENDOR and pid in MODELS:
            found.append(("/dev/usb/" + os.path.basename(path), MODELS[pid]))
    return found


def find_devices_windows():
    """List usbprint device interfaces (paths like //?/USB#VID_09C7&PID_0011#...)."""
    import ctypes
    cfgmgr = ctypes.WinDLL("cfgmgr32")
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(GUID_DEVINTERFACE_USBPRINT.bytes_le)
    size = ctypes.c_ulong()
    if cfgmgr.CM_Get_Device_Interface_List_SizeW(ctypes.byref(size), guid, None, 0):
        return []
    buf = ctypes.create_unicode_buffer(size.value)
    if cfgmgr.CM_Get_Device_Interface_ListW(guid, None, buf, size, 0):
        return []
    found = []
    for path in filter(None, buf[:size.value].split("\0")):
        for pid, model in MODELS.items():
            if "vid_%04x&pid_%04x" % (VENDOR, pid) in path.lower():
                found.append((path, model))
    return found


def send(dev, job):
    if os.name == "nt":
        return send_windows(dev, job)
    fd = os.open(dev, os.O_WRONLY)
    try:
        for i in range(0, len(job), 64):
            os.write(fd, job[i:i + 64])
    finally:
        os.close(fd)


def send_windows(dev, job):
    # The C runtime's open() refuses usbprint device paths, so use kernel32 directly.
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE]
    k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    GENERIC_WRITE, FILE_SHARE_READ_WRITE, OPEN_EXISTING = 0x40000000, 3, 3
    handle = k32.CreateFileW(dev, GENERIC_WRITE, FILE_SHARE_READ_WRITE, None,
                             OPEN_EXISTING, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        sys.exit("cannot open %s: %s" % (dev, ctypes.FormatError(ctypes.get_last_error())))
    try:
        written = wintypes.DWORD()
        for i in range(0, len(job), 64):
            chunk = job[i:i + 64]
            if not k32.WriteFile(handle, chunk, len(chunk), ctypes.byref(written), None):
                sys.exit("write to printer failed: %s"
                         % ctypes.FormatError(ctypes.get_last_error()))
    finally:
        k32.CloseHandle(handle)


def ble_model(name):
    """Model from a Bluetooth name such as "P12_1A2B" or "P15_xxxx", else None."""
    name = (name or "").upper()
    return next((m for m in ("p12", "p15") if name.startswith(m.upper())), None)


async def ble_print(args, rows, raster, mm):
    """Find the printer over Bluetooth LE and send the job(s) to it."""
    try:
        from bleak import BleakClient, BleakScanner
    except ImportError:
        sys.exit("No printer on USB, and Bluetooth needs the Python 'bleak' package: "
                 "pip install bleak (or run the script with 'uv run p15print.py')")

    def matches(dev, adv):
        if args.address:
            return dev.address.upper() == args.address.upper()
        return ble_model(dev.name or adv.local_name) is not None

    where = args.address or "a P12/P15"
    print("searching Bluetooth for %s ..." % where)
    dev = await BleakScanner.find_device_by_filter(matches, timeout=BLE_SCAN_SECONDS)
    if dev is None:
        sys.exit("Printer not found on USB or Bluetooth. Is it on, and plugged in or nearby?")
    model = args.model or ble_model(dev.name) or "p15"
    if rows > MAX_ROWS[model]:
        sys.exit("label would be %.0f mm long; the limit is %.0f mm per job"
                 % (mm, MAX_ROWS[model] / DOTS_PER_MM))
    job = build_job(model, rows, raster)

    if sys.platform.startswith("linux"):   # the P15 is dual-mode; make BlueZ use LE
        from flash_p15 import prefer_le_bearer
        await prefer_le_bearer(dev.address)

    # Flow control: the printer grants write credits on ff03 ("01 NN" = NN more; the
    # first grant sets the count). One credit per write. Printers that never send
    # credits get plain pacing instead.
    credit = {"n": 0, "seen": False}

    def on_credit(_handle, data):
        data = bytes(data)
        if len(data) == 2 and data[0] == 1:
            credit["n"] = data[1] if not credit["seen"] else credit["n"] + data[1]
            credit["seen"] = True

    async with BleakClient(dev, timeout=20) as client:
        try:
            await client.start_notify(BLE_CREDIT, on_credit)
        except Exception:
            pass
        for _ in range(20):                    # up to 1 s for the first credit grant
            if credit["seen"]:
                break
            await asyncio.sleep(0.05)
        chunk = min(BLE_CHUNK[model], client.mtu_size - 3)
        for n in range(args.copies):
            for i in range(0, len(job), chunk):
                if credit["seen"]:
                    waited = 0.0
                    while credit["n"] <= 0:
                        if waited > 15:
                            sys.exit("printer stopped accepting data over Bluetooth")
                        await asyncio.sleep(0.01)
                        waited += 0.01
                    credit["n"] -= 1
                await client.write_gatt_char(BLE_WRITE, job[i:i + chunk], response=False)
                await asyncio.sleep(0.005 if credit["seen"] else 0.03)
            print("sent label %d/%d (%.0f mm) to %s over Bluetooth (%s %s)"
                  % (n + 1, args.copies, mm, model.upper(), dev.name, dev.address))
        await asyncio.sleep(1.0)               # let the last writes go out before disconnecting


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="text to print along the tape")
    src.add_argument("--image", help="image file to print (scaled to the tape width)")
    ap.add_argument("--font", help="font name or .ttf path for --text")
    ap.add_argument("--qr", action="store_true",
                    help="add a QR code containing the --text after the text")
    ap.add_argument("--copies", type=int, default=1)
    ap.add_argument("--length", type=float, metavar="MM",
                    help="make the label exactly this long and fit the content into it, "
                         "e.g. 40 for 12x40 mm die-cut labels (default: as long as needed)")
    ap.add_argument("--margin", type=int, default=8, help="blank dots at each tape edge (default 8)")
    ap.add_argument("--pad", type=int, default=2, help="blank mm before and after the content (default 2)")
    ap.add_argument("--rotate", type=int, default=90, choices=[90, 270],
                    help="90 or 270: flips which way up the print reads (default 90)")
    ap.add_argument("--dither", action="store_true", help="dither greys instead of thresholding")
    ap.add_argument("--preview", metavar="FILE", help="write the bitmap to FILE and do not print")
    ap.add_argument("--device", help="USB printer device node (default: auto-detect)")
    ap.add_argument("--bluetooth", action="store_true",
                    help="skip USB and print over Bluetooth (default: USB if connected, "
                         "else Bluetooth)")
    ap.add_argument("--address", help="Bluetooth address of the printer (implies --bluetooth; "
                                      "default: the first P12/P15 found)")
    ap.add_argument("--model", choices=["p15", "p12"],
                    help="printer model; only needed with --device (default: auto-detect)")
    args = ap.parse_args()
    if args.qr and args.text is None:
        ap.error("--qr needs --text (the QR code holds the printed text)")

    rows, raster = render(args)
    mm = rows / DOTS_PER_MM
    if args.preview:
        print("preview written to %s (%d rows, %.0f mm)" % (args.preview, rows, mm))
        return
    if args.device:
        usb = args.device, args.model or "p15"
    elif args.bluetooth or args.address:
        usb = None
    else:
        usb = find_device()
    if usb is None:
        asyncio.run(ble_print(args, rows, raster, mm))
        return
    dev, model = usb[0], args.model or usb[1]
    if rows > MAX_ROWS[model]:
        sys.exit("label would be %.0f mm long; the limit is %.0f mm per job"
                 % (mm, MAX_ROWS[model] / DOTS_PER_MM))
    job = build_job(model, rows, raster)
    for n in range(args.copies):
        send(dev, job)    # blocks while the printer's buffer is full
        print("sent label %d/%d (%.0f mm) to %s over USB (%s)"
              % (n + 1, args.copies, mm, model.upper(), dev))


if __name__ == "__main__":
    main()
