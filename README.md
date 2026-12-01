# pristar_p12_p15_USB_BLE_driver

Print labels on Pristar / Marklife **P15** and **P12** label printers from Linux or Windows,
over **USB or Bluetooth**, with one script: `p15print.py`. The repository also holds a patched
P15 firmware that makes the P15 print over USB (its factory firmware cannot), the tool to flash
it, and the reverse-engineering notes behind it.

```bash
git clone https://github.com/tsjoa/pristar_p12_p15_USB_BLE_driver.git
cd pristar_p12_p15_USB_BLE_driver
```

## 1. Which printer do you have?

Both models look alike and are sold under several names (the P15 this repository was developed
on was sold as a "Pristar P12"). Go by what the printer reports, not by the box:

| | P15 | P12 |
|---|---|---|
| Chip | YICHIP YC3121 | Bluetrum |
| USB id (`lsusb` on Linux, Device Manager on Windows) | `09c7:00d1` "YC3121 Printer demo" | `09c7:0011` "YXWL P12" |
| Bluetooth name | `P15_xxxx_BLE` | `P12_xxxx_BLE` |
| Prints over Bluetooth | yes, factory firmware | yes, factory firmware |
| Prints over USB | **only after flashing the patched firmware** (section 3) | yes, factory firmware |

Both print on 12 mm tape (continuous or die-cut labels) at 8 dots/mm.

## 2. What works, and what was tested

`p15print.py` picks the connection by itself: **USB if a P12/P15 is plugged in, otherwise
Bluetooth**. It reads the model from the USB id or the Bluetooth name and sends that model's
job format.

| | Linux | Windows |
|---|---|---|
| **P15 over USB** (patched firmware) | tested | should work (same `usbprint` path as the P12), not tested |
| **P15 over Bluetooth** | should work, not tested with `p15print.py` (thermoprint prints this way) | should work, not tested |
| **P12 over USB** | should work (`usblp`, as thermoprint uses), not tested with `p15print.py` | tested |
| **P12 over Bluetooth** | should work, not tested | tested |

## 3. Flashing the P15 for USB printing (P15 only)

Skip this for a P12, and skip it for a P15 you only want to use over Bluetooth.

The P15's factory firmware enumerates on USB and accepts print data, then throws it away. The
patched image `firmware/P15_APP_V1.0.23_usbpatch_v4.bin` (vendor firmware V1.0.23 plus a small
USB patch) routes USB data into the print queue. It is flashed over Bluetooth, the same way the
Marklife phone app updates firmware, and takes about 30 seconds. Bluetooth printing keeps
working afterwards.

**[FLASHING.md](FLASHING.md) is the full guide; read it before flashing.** This overwrites the
printer's firmware, at your own risk. In short:

1. **Check it is the right printer.** USB id `09c7:00d1`, and
   `uv run --with bleak python flash_p15.py --check` must report model `P15` with a `B1.x`
   bootloader. **Never flash a `09c7:0011` P12**, or a P15 that reports anything else.
2. **Prepare.** Printer charged and switched on, within a metre or two, phone app closed (or
   the phone's Bluetooth off). Check the image's sha256 against FLASHING.md.
3. **Flash:** `uv run --with bleak python flash_p15.py --image firmware/P15_APP_V1.0.23_usbpatch_v4.bin`,
   type `FLASH` to confirm, and do not interrupt it. The printer answers `OK` at the end.
4. **Power-cycle the printer** (hold the power button until it turns off, then turn it on).
   It does not run the new firmware properly until you do.
5. **Test:** plug in USB and run `uv run p15print.py --text "USB works" --length 40`.

To go back to the factory firmware, flash a stock V1.0.23 image the same way. **The stock image
is not included in this repository**, so without your own copy (sha256 in section 7.3) there is
no way back to factory firmware; consider that before flashing.
The flasher was developed and tested on Linux; it uses `bleak`, so Windows and macOS should
work but are untested.

## 4. Software to install

`p15print.py` needs **ImageMagick** (to render text and images) and **Python 3.9+**. Two Python
packages are loaded only when needed: `qrcode` for `--qr` and `bleak` for Bluetooth. The
easiest way to get them is [uv](https://docs.astral.sh/uv/): `uv run p15print.py ...` reads
the dependency list at the top of the script and installs both into a cached environment by
itself.

### Linux

```bash
sudo apt install imagemagick                  # Fedora: sudo dnf install ImageMagick
curl -LsSf https://astral.sh/uv/install.sh | sh   # or: pip install qrcode bleak
```

- **USB:** the kernel's built-in `usblp` driver creates `/dev/usb/lpN`; nothing else to
  install. To write to it without `sudo`, add yourself to the `lp` group
  (`sudo usermod -aG lp $USER`, then log out and in).
- **Bluetooth:** BlueZ (installed on most desktops). The P15 is dual-mode Bluetooth and BlueZ
  sometimes tries Classic first, which fails with `br-connection-profile-unavailable`.
  `p15print.py` and `flash_p15.py` tell BlueZ to use LE for the printer, which needs BlueZ 5.78+
  with `Experimental = true` under `[General]` in `/etc/bluetooth/main.conf`
  (then `sudo systemctl restart bluetooth`). On older BlueZ, see the `btmgmt` workaround in
  [FLASHING.md](FLASHING.md#6-if-something-goes-wrong). The P12 is LE-only and needs none of this.

### Windows

```powershell
winget install ImageMagick.ImageMagick
winget install astral-sh.uv                   # or install Python and: pip install qrcode bleak
```

Open a new terminal afterwards so both are on the `PATH`.

- **USB:** nothing to install. Windows binds its built-in `usbprint` driver when the printer
  is plugged in, and `p15print.py` writes to it directly. No Zadig/libusb, and no printer needs
  to be added in Settings.
- **Bluetooth:** nothing to install and no pairing needed; turn Bluetooth on. If Windows offers
  to pair the printer, you can dismiss it.

## 5. Printing

```bash
uv run p15print.py --text "Hello" --length 40     # fit onto one 12x40 mm label
uv run p15print.py --text "Hello"                 # label as long as the text needs
uv run p15print.py --text "Box 12" --qr           # text followed by a QR code holding it
uv run p15print.py --image logo.png --copies 3    # image scaled to the tape width
uv run p15print.py --text "Hello" --preview x.png # render only, nothing is printed
uv run p15print.py --text "Hello" --bluetooth     # skip USB, use Bluetooth
```

(Without uv: `python3 p15print.py ...` on Linux, `python p15print.py ...` on Windows. Keep
`p15print.py` next to `flash_p15.py`; on Linux the Bluetooth path borrows its BlueZ helper.)

| Option | What it does |
|---|---|
| `--text TEXT` / `--image FILE` | what to print (one of the two) |
| `--qr` | add a QR code of the `--text` after the text (up to about 60 characters) |
| `--length MM` | make the label exactly this long, e.g. 40 for 12x40 mm labels (default: as long as needed) |
| `--copies N` | print N labels |
| `--font NAME` | font name or `.ttf` path for `--text` |
| `--pad MM` / `--margin DOTS` | blank space before/after the content (default 2 mm) / at each tape edge (default 8 dots) |
| `--rotate 90\|270` | which way up the print reads |
| `--dither` | dither greys in images instead of thresholding |
| `--preview FILE` | write the bitmap to FILE instead of printing |
| `--bluetooth` | skip USB and print over Bluetooth |
| `--address ADDR` | Bluetooth address of the printer to use (implies `--bluetooth`; default: first P12/P15 found) |
| `--device PATH` / `--model p12\|p15` | use this USB device node, and say which model it is |

**Things to know**

- A P15 on factory firmware still shows up on USB and accepts jobs, then prints nothing.
  `p15print.py` prefers USB, so print to such a printer with `--bluetooth` (or flash it).
- A printer that is switched off but plugged in also still shows up on USB and silently
  discards jobs. If a job "succeeds" and nothing prints, check the printer is on.
- Neither printer reports status (paper, battery, job done) to `p15print.py`.

### Shell shortcuts

In `~/.bashrc` (Git Bash on Windows, or Linux), with your own path to the script:

```bash
tp() { uv run /path/to/pristar_p12_p15_USB_BLE_driver/p15print.py --qr --text "$*"; }

tp_fixedlength() {
    if [ $# -lt 2 ]; then echo "usage: tp_fixedlength <length-mm> <text...>" >&2; return 1; fi
    local len="$1"; shift
    uv run /path/to/pristar_p12_p15_USB_BLE_driver/p15print.py --qr --length "$len" --text "$*"
}
```

`tp Box 12 cables` prints that text with a QR code; `tp_fixedlength 40 Box 12` fits it onto a
40 mm label.

## 6. Technical details

### How each model and connection is driven

- **Raster:** both models take `1D 76 30 00 0C 00 <rows, 2 bytes LE>` followed by 12 bytes per
  dot row (96 dots across the tape, 1 = black, MSB first), rows running along the tape, and end
  with `10 FF F1 45`.
- **P12 extras:** before the raster `10 FF 10 00 02` (darkness), 15 zero bytes and
  `10 FF F1 02` (start); after it `1B 4A 38`, a 7 mm feed so the label reaches the tear bar.
- **USB:** Linux writes to `/dev/usb/lpN`; Windows finds the printer through the `usbprint`
  device interface (GUID `28d78fad-5a12-11d1-ae5b-0000f803a8c2`) and writes with
  `CreateFileW`/`WriteFile`. The patched P15 holds off USB writes while its buffer is full.
- **Bluetooth LE:** service `ff00`; job bytes are written to `ff02` in 95-byte (P15) or 90-byte
  (P12) chunks. The printer grants write credits on `ff03` (`01 04` to start, `01 NN` for
  more) and `p15print.py` sends one chunk per credit.

### P15: job format the patched firmware expects over USB

It is the same byte stream the printer accepts over Bluetooth:

```
1D 76 30 00  <bytes per row, 2 bytes LE>  <rows, 2 bytes LE>  <raster, 1 = black, MSB first>
10 FF F1 45
```

- The head is 96 dots wide, so 12 bytes per row. Rows run along the tape.
- Optional commands the parser also understands before the raster: `1F 70 02 <1..5>` (density).
  Between the raster and the end marker: `1B 4A <dots>` (continuous paper, feed) or `1D 0C`
  (feed to the next gap, which is also the default). Unknown bytes before a job are skipped.
- End every job with `10 FF F1 45`. Stock firmware waits for it forever, which is what caused
  the "one label per boot" problem in early tests (those jobs ended with `10 FF FE 45`). v4
  recovers by itself when the next job arrives, but send the marker anyway.
- `rows * 12` is held in 16 bits, so one job is at most 5461 rows (682 mm).

### P15: how the patched firmware behaves over USB

| Situation | What the v4 firmware does |
|---|---|
| Printer buffer full | stops accepting USB packets; the computer's write blocks until there is room |
| Longest job | 682 mm (tested on hardware: 110 mm; in emulation: 682 mm) |
| Several jobs in a row | send them back to back |
| Job without the end marker | next job prints normally |
| Garbage sent to the port | discarded |
| Stock USB config-frame protocol | left alone |

Limits: the printer sends nothing back over USB, so status, battery and "job done"
cannot be read over USB (they can over Bluetooth, which keeps working on v4). A printer that
is switched off but plugged in still enumerates and silently discards USB jobs. A job cut off in the middle of its raster makes the printer wait for
the missing rows; the start of the next job is consumed as those rows.

### Compatibility with thermoprint

thermoprint's USB path (`usb_print.py`, `cli.py label --usb`, `cli.py print --usb`, and
`webserver.py`, which calls the CLI) sends
`1F 70 02 <density>`, `10 FF 40`, 15 zero bytes, `10 FF F1 02`, the raster header and data,
`1D 0C` or `1B 4A <dots>`, then `10 FF F1 45`. v4 prints that stream unmodified; both
`usb_print.py` and `cli.py label --usb` were run against the printer. Two things to know:

- thermoprint still prints a warning that the P15 cannot print over USB. With this firmware
  that warning is out of date and can be ignored.
- Its `--info` query gets no answer (see "Not changed" above). The query bytes are harmless.
### P15 firmware images

| File | Status |
|------|--------|
| `P15_APP_V1.0.23_usbpatch_v4.bin` | **Use this one.** sha256 starts `d4ae0b32`; full hash in FLASHING.md. |
| `build_usbpatch_v4.py` | Builds v4 from the vendor's stock V1.0.23 image, which is **not included** (put your own copy at `firmware/P15_APP_V1.0.23_stock.bin`; the script checks its sha256). The patch is explained in its header. |
| `test_usbpatch_emu.py` | Runs the firmware's print pipeline in a CPU emulator against 17 job streams. |

**Address note:** the image is linked at `0x01020000`. The investigation notes below use
`0x01010000` as the base, so every code address in them is `0x10000` too low. Relative
addresses and RAM addresses are unaffected.

Section 7 holds the original investigation notes. Sections 7.5 and 7.6 predate the working
patch and are kept for the addresses and the flashing-risk discussion.

---

## 7. P15 investigation notes

### 7.1 What the device actually is

- Chip: **YICHIP YC3121** (Bluetooth thermal-printer SoC, ARM Cortex-M / Thumb).
- USB: enumerates as `09c7:00d1` "YICHIP / YC3121 Printer demo", USB **printer class**,
  bulk OUT `0x01` / bulk IN `0x81`. Linux binds `usblp` → `/dev/usb/lp1`.
- Identity (queried over BLE): model **`P15`**, boot **`B1.1`**, firmware **`1.0.18`**.
  (Sold/branded as "Pristar P12"; it is a P15-class unit.)

### 7.2 Why USB printing does not work (the core finding)

Confirmed on the real device **and** by disassembling the genuine firmware:

- Over USB, every byte we send to bulk-OUT is accepted and **silently discarded**; the printer
  never prints, never replies, in any command dialect or power state.
- The USB control surface is inert beyond `GET_DEVICE_ID` (`GET_PORT_STATUS` times out; the one
  class request that "responds" is a no-op default ACK).
- In the firmware, the USB interrupt handler implements **enumeration + control transfers only**.
  There is **no code path that drains the USB bulk-OUT endpoint into the print pipeline**. The
  print engine is fed exclusively from the command parser, which is driven by the **Bluetooth**
  receive path.

No software on the PC can fix this — the receiver simply isn't in the printer. (The exact same
label data *does* print when sent over BLE, which is how the image format was confirmed.)

### 7.3 How firmware update works on this device (reverse-engineered)

From the Marklife Android app (`com.feioou.deliprint.yxq`, SDK `com.yxqapp.sdk`):

- The P15 (boot `B1.x`) updates via `DeviceManager.P50SFirmwareUpdate(image)`, which writes, to
  BLE characteristic **`0000ff02`** (the normal print channel), the single payload:

  ```
  1F 75 <len:4 big-endian> <entire raw firmware image>
  ```

  streamed in small (~87-byte) chunks. The image is sent **raw** — no wrapper, **no cryptographic
  signature** at this layer. A resident bootloader receives it, writes the APP flash region,
  and reboots.
- The genuine firmware is **not** bundled in the app. This work is based on the vendor's
  **V1.0.23** application image for boot-`B1` P15 units (49,704 bytes, plaintext ARM Thumb,
  sha256 `c709b86c9af8d77ec49a529f01c5297023a2dddb1614e546eeed447f0982f695`). That stock image is
  **not included in this repository**.

### 7.4 What's in this toolkit

| File | What it is |
|------|------------|
| `flash_p15.py` | BLE flasher implementing the `1F 75` protocol. Use it to flash a patched image **or to restore stock (recovery)**. Needs `pip install bleak`. |
| `README.md` | This document. |

#### Flashing / recovery usage

```bash
pip install bleak
# Dry run (no device): just verifies payload construction
python3 flash_p15.py --image firmware/P15_APP_V1.0.23_usbpatch_v4.bin --dry-run --yes
# Recovery / restore stock firmware (stock image not included; use your own copy):
python3 flash_p15.py --image path/to/P15_APP_V1.0.23_stock.bin
# Flash a patched image:
python3 flash_p15.py --image my_patched.bin
```

### 7.5 The USB-printing patch — DESIGN (not yet a verified binary)

To make USB print, the firmware needs a few instructions added so that bytes arriving on the
**USB bulk-OUT endpoint** are pushed into the **same command ring buffer** the Bluetooth path
feeds. Key addresses (image load base `0x01010000`):

- **Command parser** (ring-buffer consumer): `0x01012634`, driven from `0x01012b78`.
- **Command ring buffer**: `0x00025cb2` (count field the parser checks lives in the parser's
  state struct at `0x00025c08 + 0xAA`).
- **USB interrupt handler**: `~0x010177a4` (control/enumeration today; the bulk-OUT branch is
  where received print bytes must be read from the FIFO and enqueued).
- **USB registers**: `0xf6000` / `0xf6020`.
- Firmware integrity at the OTA layer is a simple additive/XOR checksum — **no RSA signature to
  forge** — so a rebuilt image passes as long as the per-block checksums are recomputed (the
  flasher sends raw; the bootloader's own check is the concern — see risks).

### 7.6 STATUS & honest risk assessment

- ✅ **Done & verified:** device analysis; proof USB can't print in stock firmware; genuine
  firmware obtained; full flash protocol decoded; **flasher + recovery tool built and
  payload-validated**; stock image saved.
- ⚠️ **Not done:** a *working* USB-printing patched image. Authoring the bulk-OUT→ring-buffer
  hook in hand-written Thumb is straightforward to design but **cannot be verified without a
  flash-test iteration loop** (flash → observe → fix → re-flash). A patch shipped "blind" would
  most likely need several iterations to work.
- ⚠️ **Flash risk:** Updating firmware over BLE is intended to be recoverable (separate resident
  bootloader; `P15_APP` = application region only), so a failed flash should be fixable by
  re-flashing the stock image. This is **expected, not guaranteed** — worst case is a brick
  recoverable only via the chip's UART bootloader (open the case). **Always keep the stock image;
  never interrupt a flash.**
- One residual unknown that only a real flash settles: whether the chip's ROM secure-boot does an
  extra signature check before running a modified image. If it does, the modified image is
  rejected (recover by re-flashing stock); it does **not** affect flashing the unmodified stock
  image.

**Recommended next step when ready:** do the patch in a live session with the printer connected
and the stock image staged for instant recovery, iterating until a label
prints over USB.

---

## License

The code and documentation in this repository (`p15print.py`, `flash_p15.py`,
`firmware/build_usbpatch_v4.py`, `firmware/test_usbpatch_emu.py` and the Markdown files) are
licensed under the GNU General Public License v3.0; see [LICENSE](LICENSE).

`firmware/P15_APP_V1.0.23_usbpatch_v4.bin` is the printer manufacturer's V1.0.23 firmware with a
small patch applied. The manufacturer's code in it is not covered by the GPL and remains the
property of its owner; only the patch is part of this project's work.
