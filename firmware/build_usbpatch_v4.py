#!/usr/bin/env python3
"""Build P15_APP_V1.0.23_usbpatch_v4.bin from the stock P15 firmware.

Needs: pip install keystone-engine capstone

The image is linked at 0x01020000 (the reset code jumps to the absolute
address 0x0102031D and the interrupt table holds 0x0102xxxx pointers).
Everything this patch adds is position-independent: relative branches plus
RAM addresses, no absolute code addresses.

What the patch does
-------------------
Stock firmware polls the USB bulk-OUT ring buffer from its main loop
(function at file offset 0x7AB4) and hands the bytes only to a small framed
configuration protocol. Print data never reaches the print queue.

1. 0x0396: the main loop skips the print state machine and the USB poll
   unless a flag at 0x20036 is set. Change the branch so both always run.
2. 0x7AE8: the poll's call "read ring buffer into a stack buffer" is
   redirected to the routine below, placed in 176 unused zero bytes at
   0x0150.
3. The routine decides where USB bytes go:
   - A framed config packet (first byte 0x03 while the printer is idle and
     the queue is empty, or a frame already in progress) takes the stock
     path unchanged.
   - Everything else is appended to the print queue, the same queue
     Bluetooth feeds. If the queue has no room, the bytes are left in the
     USB ring buffer. The stock USB interrupt code then stops accepting
     packets, so the host's write simply blocks until the printer catches
     up. No data is dropped and there is no length limit from buffering.
   - If a job arrives without the "10 FF F1 45" end marker, stock firmware
     waits for it forever. The routine notices (more than 20 bytes queued
     behind a finished raster and still no marker) and lets the parser
     move on to the next job.
   - If the queue fills with bytes that contain no job at all, they are
     discarded, so the host can never block forever.
"""
import hashlib
import os
import struct
import sys

from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
from keystone import KS_ARCH_ARM, KS_MODE_THUMB, Ks

HERE = os.path.dirname(os.path.abspath(__file__))
STOCK = os.path.join(HERE, "P15_APP_V1.0.23_stock.bin")
OUT = os.path.join(HERE, "P15_APP_V1.0.23_usbpatch_v4.bin")
STOCK_SHA256 = "c709b86c9af8d77ec49a529f01c5297023a2dddb1614e546eeed447f0982f695"

BASE = 0x01020000
PATCH_OFF = 0x150          # start of 176 unused zero bytes after the interrupt table
PATCH_MAX = 0x200 - 0x150
HOOK_OFF = 0x7AE8          # "bl ring_read" inside the USB poll function
RING_READ = BASE + 0x77A4  # stock: copy all ring bytes to r0, return count (max 299)
LOOP_BRANCH_OFF = 0x396    # main loop "beq" that skips print task + USB poll

QUEUE = 0x22F6C            # print command queue (capacity 0x2C88)
QSTATE = 0x25CB2           # +4 state byte, +8 queue byte count (u16)
QEND_PTR = 0x20020         # pointer to the end of queued data
USBVARS = 0x2014C          # +6 frame bytes buffered (u16), +0xA unused padding byte, +0x14 ring read index
RING = 0x273B0             # USB receive ring buffer (300 bytes)
ENGINE = 0x22F34           # first byte 0 = print engine idle
LIMIT = 0x2B00             # accept USB data while count < LIMIT (0x2B00 + 299 < 0x2C88)

ASM = f"""
patch:
    push  {{r4, r5, r6, lr}}
    mov   r6, r0              @ r6 = caller's 512-byte buffer
    ldr   r4, lit_qstate
    ldr   r5, lit_usbvars
    ldrh  r1, [r5, #6]
    cmp   r1, #0
    bne   frame               @ a config frame is already being collected
    ldrb  r3, [r4, #4]        @ r3 = print state
    ldrh  r1, [r4, #8]        @ r1 = queue count
    mov   r2, r3
    orrs  r2, r1
    bne   print               @ busy or data queued: this is print data
    ldr   r2, [r5, #0x14]
    ldr   r0, lit_ring
    ldrb  r2, [r0, r2]        @ peek first unread byte
    cmp   r2, #3
    bne   print
frame:
    mov   r0, r6
    bl    {RING_READ:#x}
    pop   {{r4, r5, r6, pc}}    @ stock path: caller buffers the frame
print:
    @ Two ways the stock state machine can wait forever. Each must be seen on
    @ two polls in a row, so the state machine has had a full pass in between.
    ldrb  r2, [r5, #0xa]      @ spare byte: consecutive "stuck" sightings
    cmp   r3, #3
    bne   not_waiting
    cmp   r1, #24             @ state 3: end marker must be in the first 20 bytes
    blo   clear
    b     stuck
not_waiting:
    cmp   r3, #0
    bne   clear
    ldr   r0, lit_limit       @ state 0: queue full yet the parser found no job
    cmp   r1, r0
    blo   clear
    ldr   r0, lit_engine
    ldrb  r0, [r0]
    cmp   r0, #0              @ (parser only runs while the engine is idle)
    bne   clear
stuck:
    adds  r2, #1
    cmp   r2, #2
    blo   store
    cmp   r3, #0
    bne   unwait
    strh  r3, [r4, #8]        @ state 0: discard the unparseable bytes
    movs  r1, #0
unwait:
    movs  r3, #0
    strb  r3, [r4, #4]        @ state 3: stop waiting, parser finds the next job
clear:
    movs  r2, #0
store:
    strb  r2, [r5, #0xa]
    ldr   r2, lit_limit
    cmp   r1, r2
    bhs   ret0                @ no room: leave bytes in the ring (backpressure)
room:
    mov   r0, r6
    bl    {RING_READ:#x}      @ r0 = n bytes now in the buffer
    ldrh  r1, [r4, #8]
    ldr   r2, lit_queue
    adds  r2, r2, r1          @ r2 = append position
    adds  r1, r1, r0
    strh  r1, [r4, #8]
    ldr   r3, lit_qend
    adds  r1, r2, r0
    str   r1, [r3]
    b     check
copy:
    subs  r0, #1
    ldrb  r3, [r6, r0]
    strb  r3, [r2, r0]
check:
    cmp   r0, #0
    bne   copy
ret0:
    movs  r0, #0              @ tell the caller there are no frame bytes
    pop   {{r4, r5, r6, pc}}
    .align 2
lit_qstate:  .word {QSTATE:#x}
lit_usbvars: .word {USBVARS:#x}
lit_ring:    .word {RING:#x}
lit_limit:   .word {LIMIT:#x}
lit_engine:  .word {ENGINE:#x}
lit_queue:   .word {QUEUE:#x}
lit_qend:    .word {QEND_PTR:#x}
"""


def thumb_bl(src, dst):
    off = dst - (src + 4)
    hi = 0xF000 | ((off >> 12) & 0x7FF)
    lo = 0xF800 | ((off >> 1) & 0x7FF)
    return struct.pack("<HH", hi, lo)


def main():
    if not os.path.exists(STOCK):
        sys.exit("needs the vendor's stock V1.0.23 image at %s (not included in this "
                 "repository; sha256 %s)" % (STOCK, STOCK_SHA256))
    fw = bytearray(open(STOCK, "rb").read())
    if hashlib.sha256(fw).hexdigest() != STOCK_SHA256:
        sys.exit("stock image hash mismatch; refusing to patch an unknown image")

    code, _ = Ks(KS_ARCH_ARM, KS_MODE_THUMB).asm(ASM, BASE + PATCH_OFF)
    code = bytes(code)
    if len(code) > PATCH_MAX:
        sys.exit("patch is %d bytes, only %d available" % (len(code), PATCH_MAX))

    # The core is Thumb-1 only: every instruction must be 16-bit except BL.
    lit_start = len(code) - 7 * 4
    for ins in Cs(CS_ARCH_ARM, CS_MODE_THUMB).disasm(code[:lit_start], BASE + PATCH_OFF):
        if ins.size != 2 and ins.mnemonic != "bl":
            sys.exit("non Thumb-1 instruction: %s %s" % (ins.mnemonic, ins.op_str))

    # Check that the bytes being replaced are what we expect.
    assert not any(fw[PATCH_OFF:PATCH_OFF + PATCH_MAX]), "patch area is not empty"
    assert fw[HOOK_OFF:HOOK_OFF + 4] == thumb_bl(BASE + HOOK_OFF, RING_READ), "hook site differs"
    assert fw[LOOP_BRANCH_OFF:LOOP_BRANCH_OFF + 2] == bytes([0x05, 0xD0]), "main loop branch differs"

    fw[PATCH_OFF:PATCH_OFF + len(code)] = code
    fw[HOOK_OFF:HOOK_OFF + 4] = thumb_bl(BASE + HOOK_OFF, BASE + PATCH_OFF)
    fw[LOOP_BRANCH_OFF] = 0x01
    open(OUT, "wb").write(fw)
    print("wrote %s (%d bytes, patch %d bytes)" % (OUT, len(fw), len(code)))
    print("sha256", hashlib.sha256(fw).hexdigest())


if __name__ == "__main__":
    main()
