
import ctypes,os,pathlib,select,time,sys
work=pathlib.Path(__file__).parent
lib=ctypes.CDLL('/tmp/uart-real-ping-utytl96b/probe.so',use_errno=True)
lib.probe_open.restype=ctypes.c_int
lib.probe_close.argtypes=[ctypes.c_int]
lib.probe_close.restype=ctypes.c_int
lib.uart_send.argtypes=[ctypes.c_int,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int]
lib.uart_send.restype=ctypes.c_ssize_t

def request(addr,count):
    body=bytes([1,4,2,addr,count])
    return b'\xff\xff'+body+bytes([(~sum(body))&255])
assert request(0x38,2)==bytes.fromhex('FF FF 01 04 02 38 02 BE')
fd=lib.probe_open()
if fd<0: raise OSError(ctypes.get_errno(),'probe_open')
results=[]
try:
    for addr,count in [(0x38,2),(0x00,5),(0x21,1),(0x28,1)]:
        tx=request(addr,count)
        cbuf=ctypes.create_string_buffer(tx)
        n=lib.uart_send(fd,cbuf,len(tx),100)
        print('TX READ addr=0x%02X count=%d frame=%s sent=%d'%(addr,count,tx.hex(' ').upper(),n),flush=True)
        if n!=len(tx): raise RuntimeError('send failed')
        buf=bytearray();deadline=time.monotonic()+0.2;packet=None
        while time.monotonic()<deadline and packet is None:
            if not select.select([fd],[],[],max(0,deadline-time.monotonic()))[0]: break
            try: data=os.read(fd,256)
            except BlockingIOError: continue
            if not data: continue
            print('RX',data.hex(' ').upper(),flush=True)
            buf.extend(data)
            if len(buf)>1024: raise RuntimeError('RX bound')
            while len(buf)>=4:
                if buf[:2]!=b'\xff\xff': del buf[0];continue
                length=buf[3]
                if not 2<=length<=74: del buf[0];continue
                total=length+4
                if len(buf)<total: break
                candidate=bytes(buf[:total])
                if sum(candidate[2:])&255 !=255: raise RuntimeError('checksum failed')
                del buf[:total]
                if candidate==tx:
                    print('POSSIBLE_ECHO',flush=True);continue
                if candidate[2]!=1: raise RuntimeError('wrong ID')
                if candidate[4]!=0: raise RuntimeError('status error 0x%02X'%candidate[4])
                if length!=count+2: raise RuntimeError('wrong length')
                packet=candidate
                break
        if packet is None: raise RuntimeError('reply timeout')
        payload=packet[5:-1]
        print('VALIDATED addr=0x%02X raw=%s ERROR=0x00'%(addr,payload.hex(' ').upper()),flush=True)
        results.append({'address':addr,'payload':list(payload)})
    import json
    (work/'readback.json').write_text(json.dumps(results,indent=2))
finally:
    rc=lib.probe_close(fd)
    print('RESTORE_READBACK_CLOSE',rc,'errno',ctypes.get_errno(),flush=True)
    if rc: raise RuntimeError('restore failed')
