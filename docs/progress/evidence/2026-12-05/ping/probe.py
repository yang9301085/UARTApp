
import ctypes,errno,glob,hashlib,json,math,os,pathlib,select,signal,sys,time
work=pathlib.Path(__file__).parent
root=pathlib.Path('/root/UARTApp')

def frame(ident):
    body=bytes([ident,2,1])
    return b'\xff\xff'+body+bytes([(~sum(body))&255])

def parse(buf,ident,tx):
    events=[]
    while len(buf)>=2:
        pos=buf.find(b'\xff\xff')
        if pos<0:
            if buf[-1]==255: del buf[:-1]
            else: buf.clear()
            break
        if pos: del buf[:pos]
        if len(buf)<4: break
        if buf[3]!=2:
            del buf[0]
            continue
        if len(buf)<6: break
        packet=bytes(buf[:6])
        if sum(packet[2:])&255 !=255:
            del buf[0]
            continue
        del buf[:6]
        if packet==tx: events.append(('possible_echo',packet))
        elif packet[2]!=ident: events.append(('other_id',packet))
        else: events.append(('status',packet))
    return events

# Offline checks before any device access.
tx=frame(1)
assert tx==bytes.fromhex('FF FF 01 02 01 FB')
good=bytes.fromhex('FF FF 01 02 00 FC')
buf=bytearray(b'noise\xff')
assert parse(buf,1,tx)==[]
buf.extend(good[:3]); assert parse(buf,1,tx)==[]
buf.extend(good[3:]); assert parse(buf,1,tx)==[('status',good)]
bad=good[:-1]+b'\x00'
assert parse(bytearray(bad+tx+good+good),1,tx)==[('possible_echo',tx),('status',good),('status',good)]
wrong=bytes.fromhex('FF FF 02 02 00 FB')
assert parse(bytearray(wrong),1,tx)==[('other_id',wrong)]
assert parse(bytearray(b'\xff\xff\x01\xff'+good),1,tx)==[('status',good)]
print('OFFLINE parser checks PASS',flush=True)

for path in glob.glob('/proc/[0-9]*/fd/*'):
    try: target=os.readlink(path)
    except OSError: continue
    if target=='/dev/ttyS9': raise RuntimeError('device busy: '+path)

paths=[root/n for n in ('AGENTS.md','main.c','uart.c','uart.h')]
before={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
(work/'source-hashes.json').write_text(json.dumps(before,indent=2))
lib=ctypes.CDLL(str(work/'probe.so'),use_errno=True)
lib.probe_open.restype=ctypes.c_int
lib.probe_close.argtypes=[ctypes.c_int]
lib.probe_close.restype=ctypes.c_int
lib.uart_send.argtypes=[ctypes.c_int,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int]
lib.uart_send.restype=ctypes.c_ssize_t

def timeout_handler(signum,stack): raise TimeoutError('overall probe limit reached')
def interrupt_handler(signum,stack): raise KeyboardInterrupt()
signal.signal(signal.SIGALRM,timeout_handler)
signal.signal(signal.SIGTERM,interrupt_handler)
signal.alarm(35)
fd=-1
success=False
print('PLATFORM',os.uname(),flush=True)
print('DEVICE /dev/ttyS9 BAUD 1000000 FORMAT 8N1; send_timeout_ms=100 receive_timeout_ms=80',flush=True)
try:
    fd=lib.probe_open()
    if fd<0:
        e=ctypes.get_errno(); raise OSError(e,os.strerror(e))
    # Log pre-existing input; abort if it never becomes quiet.
    initial=bytearray()
    limit=time.monotonic()+0.2
    while True:
        readable,_,_=select.select([fd],[],[],0.02)
        if not readable: break
        data=os.read(fd,512)
        if not data: break
        initial.extend(data)
        if len(initial)>4096 or time.monotonic()>limit:
            raise RuntimeError('continuous pre-existing RX; aborting before TX')
    if initial: print('PREEXISTING_RX',initial.hex(' ').upper(),flush=True)
    poller=select.poll()
    poller.register(fd,select.POLLIN|select.POLLERR|select.POLLHUP)
    for ident in range(254):
        tx=frame(ident)
        cbuf=ctypes.create_string_buffer(tx)
        start=time.monotonic()
        ctypes.set_errno(0)
        n=lib.uart_send(fd,cbuf,len(tx),100)
        send_errno=ctypes.get_errno()
        print('TX id=%d bytes=%s uart_send=%d elapsed_ms=%.3f%s' %
              (ident,tx.hex(' ').upper(),n,(time.monotonic()-start)*1000,
               (' errno='+str(send_errno)) if n<0 else ''),flush=True)
        if n!=len(tx): raise RuntimeError('send did not complete; stop scan')
        deadline=time.monotonic()+0.080
        buf=bytearray()
        got=None
        total_rx=0
        while time.monotonic()<deadline and got is None:
            remaining=deadline-time.monotonic()
            if remaining<=0: break
            events=poller.poll(math.ceil(remaining*1000))
            for _,mask in events:
                if mask&(select.POLLERR|select.POLLHUP|select.POLLNVAL):
                    raise RuntimeError('receive poll error '+str(mask))
                if not mask&select.POLLIN: continue
                try: data=os.read(fd,512)
                except BlockingIOError: continue
                except InterruptedError: continue
                if not data: continue
                print('RX id=%d elapsed_ms=%.3f bytes=%s' %
                      (ident,(time.monotonic()-start)*1000,data.hex(' ').upper()),flush=True)
                total_rx+=len(data)
                if total_rx>4096: raise RuntimeError('RX bound exceeded')
                buf.extend(data)
                for kind,packet in parse(buf,ident,tx):
                    print('FRAME',kind,packet.hex(' ').upper(),flush=True)
                    if kind=='status':
                        got=packet
                        break
        if got is not None:
            status=got[4]
            print('MATCHED id=%d length=2 checksum=PASS ERROR=0x%02X response_ms=%.3f' %
                  (ident,status,(time.monotonic()-start)*1000),flush=True)
            success=status==0
            if status: print('NONZERO_STATUS: stop; no further requests',flush=True)
            break
        print('NO_UNAMBIGUOUS_STATUS id=%d'%ident,flush=True)
    else: print('NO_MATCH after IDs 0..253',flush=True)
finally:
    signal.alarm(0)
    if fd>=0:
        rc=lib.probe_close(fd)
        print('RESTORE_READBACK_CLOSE',rc,'errno',ctypes.get_errno(),flush=True)
        if rc!=0: success=False
    after={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    print('PROJECT_FILES_UNCHANGED',before==after,flush=True)
sys.exit(0 if success else 1)
