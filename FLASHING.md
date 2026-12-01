# Flashing the USB-printing firmware onto a P15-type printer

This puts `firmware/P15_APP_V1.0.23_usbpatch_v4.bin` on a Pristar / Marklife P15-type label
printer so that it prints over its USB cable. The flash itself goes over Bluetooth LE, because
that is the printer's only firmware-update path. It takes about 30 seconds. After that the
printer never needs Bluetooth again. Bluetooth keeps working alongside USB (checked with
thermoprint over Bluetooth; the phone app itself was not tried).

**This overwrites the printer's firmware. It worked on the one printer it was developed on. It
may not work on yours, and a failed flash can leave a printer unusable. You do this at your own
risk.** The stock firmware is not included here, so without your own copy of it you cannot go
back to the factory firmware afterwards.

## 1. Is your printer the right one?

The image is only for printers built on the YICHIP YC3121 chip that report model `P15` with a
`B1.x` bootloader. Some are sold under other names (the development unit was sold as a
"Pristar P12").

Check both of these before flashing:

1. **USB identity.** Plug the printer in, turn it on, and run `lsusb`. You must see

   ```
   ID 09c7:00d1 YICHIP YC3121 Printer demo
   ```

   If you see `09c7:0011` instead, you have a different printer (Bluetrum chip) that already
   prints over USB. **Do not flash it.**

2. **Model and bootloader**, read over Bluetooth (read-only, changes nothing):

   ```bash
   python3 flash_p15.py --check
   ```

   It must report model `P15` and boot `B1.x` (the development unit said `B1.1` on firmware
   1.0.18 and `B1.2` on 1.0.23), and finish with
   "This is a P15 with a B1.x bootloader". If it says anything else, **stop**. Other variants
   (for example `P15R`, or bootloaders that are not `B1`) use different firmware.

## 2. What you need

- A computer with Bluetooth LE. Developed and tested on Linux; the flasher uses the
  cross-platform `bleak` library, so macOS and Windows should work but are untested.
- Python 3.9 or newer and `bleak`:

  ```bash
  python3 -m venv venv
  ./venv/bin/pip install bleak
  ```

  (Use `./venv/bin/python` in place of `python3` in the commands below.)
- A clone of this repository (`pristar_p12_p15_USB_BLE_driver`), which has `flash_p15.py` and the
  `firmware/` folder. Run the commands below from its top-level directory.
- The printer charged, **switched on**, and within a metre or two. A printer that is switched
  off but plugged into USB still shows a green LED and still appears in `lsusb`, so check it is
  really on. When a Bluetooth connection is established the LED turns blue; if it stays green
  during `--check` or a flash, the computer is not actually talking to it. Close the phone app, or turn the
  phone's Bluetooth off, so the phone is not connected to the printer.

Check the image you are about to flash:

```bash
sha256sum firmware/P15_APP_V1.0.23_usbpatch_v4.bin
# d4ae0b321dd34f9d3d740124544b7c64d5ac75f9d61dd52e659f4fe3212a0943
```

## 3. Flash

```bash
python3 flash_p15.py --image firmware/P15_APP_V1.0.23_usbpatch_v4.bin
```

- It scans for a Bluetooth device whose name starts with `P15` (for example `P15_5EB1_BLE`). If
  it finds none, pass the address yourself: `--address 03:0D:7A:D6:5E:B1` (on macOS the address
  is a UUID; `--check` prints what it found).
- It asks you to type `FLASH` to confirm.
- It then streams the image, showing progress up to 100 %. **Do not interrupt it, switch the
  printer off, or send it any print job while this runs.**
- At the end the printer answers `OK` (shown as `4f 4b b'OK'`).

## 4. Power-cycle the printer (required)

After the flash the printer drops off USB and does not run the new firmware properly until it
has been fully switched off and on again.

**Hold the power button until the printer turns off, then turn it back on.**

## 5. Test over USB

Plug in the USB cable. `lsusb` should show `09c7:00d1` again, and on Linux `/dev/usb/lp0` or
`lp1` appears. Then:

```bash
./p15print.py --text "USB works" --length 40      # 40 = your label length in mm
```

(`p15print.py` needs ImageMagick. On Linux you may need to be in the `lp` group, or use `sudo`,
to write to `/dev/usb/lp*`.)

A label should print and feed to the tear-off position. If the command reports success and
nothing prints, check that the printer is switched on: when it is off but plugged in, it still
accepts USB data and silently discards it.

## 6. If something goes wrong

- **The flasher stops partway, or the printer acts strangely afterwards.** Power-cycle the
  printer, then flash again. To go back to the manufacturer's firmware you need a copy of the
  stock V1.0.23 image, which is **not included in this repository** (its sha256 is
  `c709b86c9af8d77ec49a529f01c5297023a2dddb1614e546eeed447f0982f695`). With one:

  ```bash
  python3 flash_p15.py --image path/to/P15_APP_V1.0.23_stock.bin
  ```

  Then power-cycle again.
- **A bad firmware makes the printer reset whenever USB data arrives, and it stops showing up
  on Bluetooth.** Unplug USB (or at least send nothing over it), run the printer on battery,
  power-cycle it, and it will advertise on Bluetooth again so you can reflash. This is how the
  development unit was recovered from an earlier broken build.
- **Linux refuses to connect with `br-connection-profile-unavailable`.** The printer is
  dual-mode Bluetooth and BlueZ sometimes tries Classic first. The flasher now tells BlueZ to
  prefer LE for the printer by itself, which needs BlueZ 5.78 or newer with
  `Experimental = true` under `[General]` in `/etc/bluetooth/main.conf`. On older setups, force
  the adapter LE-only, flash, then restore:

  ```bash
  sudo btmgmt power off && sudo btmgmt bredr off && sudo btmgmt power on
  # ... flash ...
  sudo btmgmt power off && sudo btmgmt bredr on && sudo btmgmt power on
  ```

## What gets flashed, exactly

The flasher writes `1F 75 <length, 4 bytes big-endian> <raw image>` to GATT characteristic
`0000ff02` (service `0000ff00`), in 87-byte chunks, obeying the printer's credit-based flow
control on `0000ff03`. That is the same update procedure the Marklife phone app uses. The image
is the vendor's V1.0.23 application firmware with three small changes, built reproducibly by
`firmware/build_usbpatch_v4.py` (which also explains the patch). The bootloader is not touched.
