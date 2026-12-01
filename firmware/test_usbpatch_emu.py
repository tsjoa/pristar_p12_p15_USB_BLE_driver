#!/usr/bin/env python3
"""Run the real firmware's print pipeline in a CPU emulator and check that
USB job streams come out of the print queue byte-for-byte.

    pip install unicorn
    python3 test_usbpatch_emu.py [image.bin]      (default: the v4 image)

What is emulated: the firmware's own print state machine (file offset 0x2B54)
and USB poll (0x7AB4, including the patch), called in a loop like the main
loop does. What is modelled, not emulated: the USB interrupt (packets go into
the ring buffer only while it has room, as the stock interrupt code does), the
print engine (records the rows it is handed, optionally stays busy for a
while) and Bluetooth notifications (ignored). So this checks the queue logic,
not the hardware.
"""
import os, sys, struct, random
img = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "P15_APP_V1.0.23_usbpatch_v4.bin")
from unicorn import *
from unicorn.arm_const import *
BASE=0x1020000
def run(image, stream, max_iter=200000, pkt=64, engine_delay=0):
    fw=open(image,'rb').read()
    mu=Uc(UC_ARCH_ARM,UC_MODE_THUMB)
    mu.mem_map(BASE,0x10000); mu.mem_write(BASE,fw)
    mu.mem_map(0x20000,0x10000)           # RAM
    mu.mem_map(0xf0000,0x10000)           # peripherals
    mu.mem_map(0x80000,0x10000)           # stack
    RET=0x8f000; mu.mem_write(RET,b'\xfe\xe7')
    stubs={0x2ce:'printf',0x5c58:'notify',0x978:'eng_start',0x9d0:'eng_print',0x71e:'f71e'}
    printed=bytearray(); log=[]; busy=[0]; rng=random.Random(7)
    def hook(mu,addr,size,ud):
        off=addr-BASE
        if off in stubs:
            if off==0x9d0:
                buf=mu.reg_read(UC_ARM_REG_R0); rows=mu.reg_read(UC_ARM_REG_R1)
                w=struct.unpack('<H',mu.mem_read(0x25cb2+0xc,2))[0]
                printed.extend(mu.mem_read(buf,rows*w)); log.append(rows); busy[0]=engine_delay*rows//100
            mu.reg_write(UC_ARM_REG_R0,0)
            mu.reg_write(UC_ARM_REG_PC,mu.reg_read(UC_ARM_REG_LR)|1)
    for off in stubs: mu.hook_add(UC_HOOK_CODE,hook,begin=BASE+off,end=BASE+off+1)
    mu.mem_write(0x20025,b'\x01')
    def call(off):
        mu.reg_write(UC_ARM_REG_SP,0x8e000); mu.reg_write(UC_ARM_REG_LR,RET|1)
        mu.emu_start((BASE+off)|1,RET,count=3000000)
        assert mu.reg_read(UC_ARM_REG_PC)==RET, 'did not return from %x pc=%x'%(off,mu.reg_read(UC_ARM_REG_PC))
    V=0x2014c
    rd=lambda a,f: struct.unpack(f,mu.mem_read(a,struct.calcsize(f)))[0]
    pos=0; stalled=0; idle=0; maxq=0; last=None
    for it in range(max_iter):
        # host/ISR model: deliver one packet if the ring has room
        if pos<len(stream):
            w=rd(V+0x10,'<I'); r=rd(V+0x14,'<I'); avail=(w-r)%300
            p=stream[pos:pos+(pkt if pkt else rng.randint(1,64))]
            if avail+len(p)<300:
                for b in p:
                    mu.mem_write(0x273b0+w,bytes([b])); w=(w+1)%300
                mu.mem_write(V+0x10,struct.pack('<I',w)); pos+=len(p)
            else: stalled+=1
        mu.mem_write(0x22f34+0xc,struct.pack('<HH',1 if busy[0]>0 else 0,0)); mu.mem_write(0x22f34,bytes([2 if busy[0]>0 else 0])); busy[0]=max(0,busy[0]-1)
        # tick
        mu.mem_write(V+1,bytes([min(255,rd(V+1,'<B')+1)]))
        call(0x2b54)      # print state machine
        call(0x7ab4)      # USB poll
        cnt=rd(0x25cb2+8,'<H'); st=rd(0x25cb2+4,'<B'); maxq=max(maxq,cnt)
        assert cnt<=0x2c88, 'queue overflow %d'%cnt
        if pos>=len(stream) and busy[0]==0 and (st,cnt)==last: idle+=1
        else: idle=0
        last=(st,cnt)
        if idle>400: break
    w=rd(V+0x10,'<I'); r=rd(V+0x14,'<I')
    return dict(printed=bytes(printed),chunks=log,state=st,count=cnt,sent=pos,stalled=stalled,maxq=maxq,ring=(w-r)%300,iters=it)
random.seed(1)
def raster(rows): return bytes(random.getrandbits(8) for _ in range(rows*12))
def job(r): return b'\x1d\x76\x30\x00\x0c\x00'+bytes([ (len(r)//12)&255,(len(r)//12)>>8])+r+b'\x10\xff\xf1\x45'
def tp(r,trail=b'\x1d\x0c'):   # thermoprint usb_print.py P15 stream
    n=len(r)//12
    return b'\x1f\x70\x02\x03'+b'\x10\xff\x40'+b'\x00'*15+b'\x10\xff\xf1\x02'+b'\x1d\x76\x30\x00\x0c\x00'+bytes([n&255,n>>8])+r+trail+b'\x10\xff\xf1\x45'
def check(name,stream,expect,**kw):
    try: r=run(img,stream,**kw)
    except Exception as e: print('%-34s EXCEPTION %s'%(name,e)); return
    ok=r['printed']==expect and r['sent']==len(stream)
    print('%-34s %s printed=%d/%d sent=%d/%d state=%d count=%d ring=%d maxq=%d stalled=%d chunks=%s'%(name,'PASS' if ok else 'FAIL',len(r['printed']),len(expect),r['sent'],len(stream),r['state'],r['count'],r['ring'],r['maxq'],r['stalled'],r['chunks'][:8]))
a,b,c=raster(240),raster(320),raster(100)
check('single 30mm',job(a),a)
check('three back to back',job(a)+job(b)+job(c),a+b+c)
L=raster(2000)
check('long 250mm (24000 B)',job(L),L)
XL=raster(5461)
check('max 682mm (65532 B)',job(XL),XL,max_iter=400000)
check('thermoprint gap',tp(b),b)
check('thermoprint continuous',tp(b,b'\x1b\x4a\x28'),b)
check('thermoprint x3 + info junk',b'\x10\xff\x20\xf0\x10\xff\x20\xf1\x10\xff\x50\xf1\x10\xff\x40'+tp(a)+tp(b)+tp(c),a+b+c)
check('missing end marker then job',job(a)[:-4]+job(b)+job(c),a+b+c)
check('20000 junk then job',bytes([0x55])*20000+job(a),a)
check('old-style fe45 trailer x2',(job(a)[:-4]+b'\x1b\x4a\x40\x10\xff\xfe\x45')*2+job(c),a+a+c)

print('-- slow engine + random packet sizes')
check('slow: three back to back',job(a)+job(b)+job(c),a+b+c,engine_delay=300,pkt=0)
check('slow: long 250mm',job(L),L,engine_delay=300,pkt=0,max_iter=2000000)
check('slow: 2 long + thermoprint',job(L)+tp(b)+job(L),L+b+L,engine_delay=200,pkt=0,max_iter=3000000)
check('slow: missing marker then jobs',job(a)[:-4]+job(L)+tp(c),a+L+c,engine_delay=200,pkt=0,max_iter=3000000)
r=run(img,bytes([3])+bytes(20))
print('%-34s %s'%('config frame bypasses print queue','PASS' if r['count']==0 and not r['printed'] and r['sent']==21 else 'FAIL'))
check('frame-like first byte 03 mid-job',job(bytes([3])*2880)+job(a),bytes([3])*2880+a)
