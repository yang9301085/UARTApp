
import ctypes,glob,hashlib,json,math,os,pathlib,select,signal,sys,time,traceback
w=pathlib.Path(__file__).parent
log=(w/'motion.log').open('w',buffering=1)
start=time.monotonic()
def record(kind,**fields):
    row={'t':round(time.monotonic()-start,6),'kind':kind,**fields}
    log.write(json.dumps(row)+'\n')
    if kind not in ('TX','RX','SAMPLE','WRITE_ACK'):
        print(json.dumps(row),flush=True)

def packet(inst,params):
    body=bytes([1,len(params)+2,inst])+bytes(params)
    return b'\xff\xff'+body+bytes([(~sum(body))&255])

def extract(buf,tx,expected):
    while len(buf)>=2:
        pos=buf.find(b'\xff\xff')
        if pos<0:
            if buf[-1]==255: del buf[:-1]
            else: buf.clear()
            break
        if pos: del buf[:pos]
        if len(buf)<4: break
        length=buf[3]
        if not 2<=length<=80:
            del buf[0];continue
        if len(buf)<length+4: break
        p=bytes(buf[:length+4]); del buf[:length+4]
        if (sum(p[2:])&255)!=255: raise RuntimeError('checksum failure')
        if p==tx:
            record('POSSIBLE_ECHO',frame=p.hex(' '));continue
        if p[2]!=1: raise RuntimeError('unexpected servo ID')
        if p[4]!=0: raise RuntimeError('servo ERROR=0x%02X'%p[4])
        if length!=expected+2: raise RuntimeError('response length mismatch')
        if buf: raise RuntimeError('unexpected trailing response bytes')
        return p[5:-1]
    return None

# Offline checks run before opening the device.
assert packet(2,[0x38,2])==bytes.fromhex('FF FF 01 04 02 38 02 BE')
assert packet(3,[0x2a,0,8,0,0,0xe8,3])==bytes.fromhex('FF FF 01 09 03 2A 00 08 00 00 E8 03 D5')
tx=packet(2,[0x38,2]);rx=bytes.fromhex('FF FF 01 04 00 FF 0B F0')
buf=bytearray(b'noise'+rx[:3]);assert extract(buf,tx,2) is None
buf.extend(rx[3:]);assert extract(buf,tx,2)==bytes.fromhex('FF 0B')
assert extract(bytearray(tx+rx),tx,2)==bytes.fromhex('FF 0B')
for invalid in (rx[:-1]+b'\x00', bytes.fromhex('FF FF 01 02 01 FB')):
    try: extract(bytearray(invalid),tx,2)
    except RuntimeError: pass
    else: raise AssertionError('invalid reply accepted')
record('OFFLINE_CHECKS_PASS')
if '--check-only' in sys.argv: sys.exit(0)

for f in glob.glob('/proc/[0-9]*/fd/*'):
    try: target=os.readlink(f)
    except OSError: continue
    if target=='/dev/ttyS9': raise RuntimeError('device already in use: '+f)
root=pathlib.Path('/root/UARTApp')
paths=[root/n for n in ('AGENTS.md','uart.c','uart.h','main.c')]
hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
lib=ctypes.CDLL(str(w/'probe.so'),use_errno=True)
lib.probe_open.restype=ctypes.c_int
lib.probe_close.argtypes=[ctypes.c_int];lib.probe_close.restype=ctypes.c_int
lib.uart_send.argtypes=[ctypes.c_int,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int]
lib.uart_send.restype=ctypes.c_ssize_t
fd=-1;armed=False;completed=False;restore_ok=False;origin=None
samples=[];milestones=[];torque_initial=None

def transact(inst,params,expected):
    tx=packet(inst,params)
    if inst not in (2,3): raise RuntimeError('instruction outside test scope')
    if inst==3 and not ((params[0]==40 and len(params)==2 and params[1] in (0,1)) or
                        (params[0]==42 and len(params)==7)):
        raise RuntimeError('write outside allowed volatile registers')
    cbuf=ctypes.create_string_buffer(tx)
    n=lib.uart_send(fd,cbuf,len(tx),100)
    e=ctypes.get_errno()
    record('TX',frame=tx.hex(' '),sent=n,errno=e if n<0 else None)
    if n!=len(tx): raise RuntimeError('send failed; no write retry')
    deadline=time.monotonic()+0.15
    buf=bytearray();received=0
    while time.monotonic()<deadline:
        ready=select.select([fd],[],[],max(0,deadline-time.monotonic()))[0]
        if not ready: break
        try: data=os.read(fd,256)
        except (BlockingIOError,InterruptedError): continue
        if not data: continue
        received+=len(data)
        if received>1024: raise RuntimeError('RX overflow')
        record('RX',frame=data.hex(' '))
        buf.extend(data)
        result=extract(buf,tx,expected)
        if result is not None: return result
    raise RuntimeError('response timeout; no automatic write retry')

def read(addr,count): return transact(2,[addr,count],count)
def write(addr,data):
    transact(3,[addr]+list(data),0)
    record('WRITE_ACK',address=addr,data=bytes(data).hex(' '))
def word(b): return int.from_bytes(b,'little')
def signed(raw,bit=15):
    v=raw&((1<<bit)-1)
    return -v if raw&(1<<bit) else v

def feedback(target=None):
    raw=read(56,15)
    row={'position':signed(word(raw[:2])),'speed_raw':signed(word(raw[2:4])),
         'volts':raw[6]/10,'temperature':raw[7],'status':raw[9],
         'moving':raw[10],'current_raw':signed(word(raw[13:15])),'target':target}
    record('SAMPLE',**row);samples.append(row)
    if row['status']: raise RuntimeError('status register nonzero: '+str(row['status']))
    if not 4.0<=row['volts']<=8.4: raise RuntimeError('voltage outside model range')
    if row['temperature']>=55: raise RuntimeError('temperature exceeds test limit 55 C')
    if origin is not None and abs(row['position']-origin)>800:
        raise RuntimeError('position outside test envelope')
    if target is not None and abs(row['position']-target)>24:
        raise RuntimeError('following error exceeds 24 counts')
    return row

def goal(pos):
    if origin is None or not origin-768<=pos<=origin+768 or not 0<=pos<=4095:
        raise RuntimeError('goal outside bounded path')
    # HD1910 mode-4 payload: position LE, current=0, speed=0.
    write(42,pos.to_bytes(2,'little')+bytes(4))

def interrupt(signum,stack): raise RuntimeError('interrupted; stop future targets')
signal.signal(signal.SIGINT,interrupt);signal.signal(signal.SIGTERM,interrupt)
signal.signal(signal.SIGALRM,interrupt);signal.alarm(60)
try:
    record('SETUP',device='/dev/ttyS9',baud=1000000,format='8N1',id=1,
           source_hashes=hashes,unloaded_confirmed=True,obstacles_absent_confirmed=True)
    fd=lib.probe_open()
    if fd<0: raise OSError(ctypes.get_errno(),'open')
    if select.select([fd],[],[],0.02)[0]:
        existing=os.read(fd,1024)
        if existing: raise RuntimeError('pre-existing RX; stop before commands')
    version=read(0,5); mode=read(33,1)[0]; resolution=read(30,1)[0]
    torque_initial=read(40,1)[0];response_level=read(8,1)[0]
    limits=read(9,4);low=word(limits[:2]);high=word(limits[2:])
    settings=read(41,12)
    record('PRECHECK',version=list(version),mode=mode,resolution=resolution,
           torque_initial=torque_initial,response_level=response_level,limits=[low,high],
           volatile_settings_41_52=list(settings))
    if mode!=4 or resolution!=1 or torque_initial not in (0,1) or response_level!=1:
        raise RuntimeError('precheck does not match bounded mode-4 test')
    initial=feedback();origin=initial['position']
    if not 800<=origin<=3295: raise RuntimeError('origin near single-turn boundary')
    if high>low and not (low<=origin-768 and origin+768<=high):
        raise RuntimeError('path exceeds configured limits')
    time.sleep(0.1)
    if abs(feedback()['position']-origin)>4: raise RuntimeError('initial position is moving')
    record('PLAN',origin=origin,targets=[origin+768,origin-768,origin],
           step_counts=16,step_period_ms=20,endpoint_tolerance_counts=8,cycles=3)
    record('START_IN_3_SECONDS')
    time.sleep(3)
    if abs(feedback()['position']-origin)>4: raise RuntimeError('origin changed during countdown')
    goal(origin)
    if read(42,6)!=origin.to_bytes(2,'little')+bytes(4):
        raise RuntimeError('preload readback mismatch')
    if torque_initial==0:
        write(40,[1]);armed=True
        if read(40,1)!=b'\x01': raise RuntimeError('torque enable not confirmed')
    else: armed=True
    time.sleep(0.15)
    feedback(origin)
    target_now=origin
    motion_start=time.monotonic()
    for segment_index,endpoint in enumerate((origin+768,origin-768,origin)*3):
        segment_start=time.monotonic()
        while target_now!=endpoint:
            next_target=target_now+(16 if endpoint>target_now else -16)
            goal(next_target)
            target_now=next_target
            time.sleep(0.02)
            feedback(target_now)
            if time.monotonic()-segment_start>20: raise RuntimeError('segment timeout')
        deadline=time.monotonic()+1.0
        stable=0
        while time.monotonic()<deadline:
            row=feedback(endpoint)
            stable=stable+1 if abs(row['position']-endpoint)<=8 else 0
            if stable>=3: break
            time.sleep(0.05)
        if stable<3: raise RuntimeError('endpoint not reached')
        item={'cycle':segment_index//3+1,'target':endpoint,'actual':row['position'],
              'seconds':round(time.monotonic()-segment_start,3),'ERROR':0}
        milestones.append(item);record('ENDPOINT',**item)
        time.sleep(1.0)
    final=feedback(origin)
    if abs(final['position']-origin)>8: raise RuntimeError('return to origin not confirmed')
    if torque_initial==0:
        write(40,[0]);armed=False
        if read(40,1)!=b'\x00': raise RuntimeError('torque restore not confirmed')
        record('TORQUE_RESTORED',value=0)
    completed=True
    record('MOTION_COMPLETE',seconds=round(time.monotonic()-motion_start,3),
           final_position=final['position'],min_voltage=min(x['volts'] for x in samples),
           max_temperature=max(x['temperature'] for x in samples))
except BaseException as e:
    record('STOPPED',reason=str(e),motion_complete=False,torque_may_be_on=armed,
           action='no further motion targets; no automatic repeat or return')
finally:
    signal.alarm(0)
    if fd>=0:
        rc=lib.probe_close(fd);restore_ok=rc==0
        record('UART_RESTORE_CLOSE',return_code=rc,errno=ctypes.get_errno())
    unchanged=hashes=={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    summary={'completed':completed,'origin':origin,'milestones':milestones,
             'torque_initial':torque_initial,'torque_may_be_on':armed,
             'uart_restored':restore_ok,'project_unchanged':unchanged,
             'sample_count':len(samples)}
    (w/'summary.json').write_text(json.dumps(summary,indent=2))
    record('SUMMARY',**summary)
sys.exit(0 if completed and restore_ok else 1)
