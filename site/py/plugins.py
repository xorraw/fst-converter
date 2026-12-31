"""สร้างโดย sync_engine.py จากโปรแกรม Windows ห้ามแก้ไฟล์นี้ตรงๆ"""
import re
import struct
import fstcore as fc

class Plugin(tuple):pass

def plug(internal,data,native=False):
 v='Unknown';name=internal;path='';stock=False;wave=''
 if internal.casefold()=='fruity wrapper':
  fields={};pos=4
  while pos+12<=len(data):
   code,n=struct.unpack_from('<IQ',data,pos);pos+=12
   if n>len(data)-pos:break
   if code in (54,55,56) and n<=4096:
    s=data[pos:pos+n].rstrip(b'\0').decode('utf8','replace').strip()
    if s and s.isprintable():fields[code]=s
   pos+=n
  name=fields.get(54,internal);v=fields.get(56,v);path=fields.get(55,'').replace('\\','/').split('/')[-1].lower()
  if name.lower().startswith('waveshell') or v.lower()=='waves':
   v='Waves'
   def tag(k):
    a=data.partition(b'<'+k+b'>')[2];s,sep,_=a.partition(b'</'+k+b'>')
    if sep and len(s)<160:
     t=s.decode('utf8','replace').strip()
     if t.isprintable():return t
    return ''
   name=tag(b'PluginName') or name;wave=tag(b'PluginSubComp')
   if (name,tag(b'PluginSubComp')) in [('SSLGChannel','SCGS'),('CLA Vocals','CVOS')]:name+=' Stereo'
  if v.startswith('Universal Audio') or name.startswith('uaudio_'):
   v='Universal Audio'
   name={'uaudio_ua_1176':'UADx 1176 FET Compressor','uaudio_teletronix_la-2a_tc':'UADx LA-2A Tube Compressor'}.get(name,name)
  if name.startswith('FabFilter '):v='FabFilter'
 elif native or internal.lower().startswith('fruity ') or internal.lower() in ('patcher','soundgoodizer','maximus','gross beat','sytrus','flex','3x osc','harmor','harmless','edison','newtone','pitcher','effector','vocodex','wave candy','convolver','frequency splitter','multiband delay','transient processor','luxeverb','delay bank','slicex','drumaxx','fpc','bassdrum','zgameeditor visualizer','distructor','vintage chorus'):
  v='Image-Line';stock=True
 p=Plugin((v,name,path,stock));p.wave=wave
 raw,sep,_=data.partition(b'<PluginVersion>')[2].partition(b'</PluginVersion>')
 p.version=raw.decode('ascii') if sep and 0<len(raw)<48 and all(t.isdigit() for t in raw.split(b'.')) else ''
 return p

def project_plugins(f,info):
 # .flp: ทุกปลั๊กอินเรียงตามที่พบ (channel ก่อน แล้วตามด้วย mixer)
 # ชื่อภายในที่ไม่ใช่ Fruity Wrapper คือปลั๊กอินในตัวของ FL
 found=[];internal=''
 for e in f.events:
  if e.id==201:
   if internal:found.append(plug(internal,b'',True))
   internal=fc.decode_text(e.data).strip()
  elif e.id==213 and internal:
   found.append(plug(internal,e.data,True));internal=''
 if internal:found.append(plug(internal,b'',True))
 info.plugin_names=tuple(p[1] for p in found);info.plugin=', '.join(info.plugin_names)
 return dict(enumerate(found))

def inspect_file(path,info):
 f=fc.FLFile.load(path)
 if f.fmt==fc.FMT_PROJECT:return project_plugins(f,info)
 slots={};pending=[];internal='';mixer=False;label='';hint=None
 def flush(idx=None):
  nonlocal internal,hint
  if internal:pending.append(plug(internal,b'',True))
  for p in pending:
   j=idx if idx is not None else hint
   if j is None or j in slots:j=max(slots,default=-1)+1
   slots[j]=p
  pending.clear();internal='';hint=None
 for e in f.events:
  if e.id==204 and not label:label=fc.decode_text(e.data).strip()
  if e.id==201:
   flush();internal=fc.decode_text(e.data).strip()
  elif e.id==212 and len(e.data)>=8 and internal:
   j=int.from_bytes(e.data[4:8],'little')
   if j<10 and f.fmt in (51,64):hint=j
  elif e.id==213 and internal:
   pending.append(plug(internal,e.data,True));internal=''
  elif e.id==98 and len(e.data)==2:
   j=int.from_bytes(e.data,'little')
   if j<10:mixer=True;flush(j)
 flush()
 if not slots:slots={k:plug(s,b'') for k,s in enumerate(getattr(info,'plugin_names',()))}
 if mixer:
  info.format_name='Mixer Insert Preset'
  if label:info.preset=label
 info.plugin_names=tuple(slots[j][1] for j in sorted(slots));info.plugin=', '.join(info.plugin_names)
 return slots

def stem(f):
 f=f.rsplit('.',1)[0] if f.endswith(('.dll','.vst3','.clap')) else f
 for x in ('_x64',' (x64)',' x64'):f=f.removesuffix(x)
 return f

def status(p,files,complete):
 vendor,name,fn,stock=p
 if stock:return 'Stock'
 wave=getattr(p,'wave','')
 if wave:
  # Waves: ต้องมีทั้ง WaveShell (ตัวที่ FL โหลด) และไฟล์ของปลั๊กอินตัวนั้น
  shell=any(f.startswith('waveshell') for f in files)
  if shell and 'waves:'+wave in files:return 'Found'
  return 'Missing' if complete and not (shell and 'waves:?' in files) else 'Unknown'
 if fn.startswith('waveshell') or vendor=='Waves':return 'Unknown'
 if not fn or not fn.endswith(('.dll','.vst3','.clap')):
  # preset ไม่ได้เก็บชื่อไฟล์ไว้ เทียบจากชื่อปลั๊กอินแทน
  return 'Found' if name and stem(name.lower()) in {stem(f) for f in files} else 'Unknown'
 if fn in files:return 'Found'
 # มีปลั๊กอินชื่อเดียวกันแต่คนละแบบ เช่น preset ใช้ VST2 (.dll) แต่ในเครื่องมี VST3
 if stem(fn) in {stem(f) for f in files}:return 'Other'
 return 'Missing' if complete else 'Unknown'

def custom_target(version, build, label=''):
    """เลขเวอร์ชั่นและ build ที่ผู้ใช้พิมพ์เอง -> FLVersion (None = ไม่ใช่เลขเวอร์ชั่น)"""
    # เลขไทยใช้ได้ แต่ต้องเป็นรูปแบบเวอร์ชั่นจริงและเป็นรุ่นที่ FL มี (เผื่อรุ่นใหม่ในอนาคตไว้ 3 รุ่น)
    ver, b = (''.join(str(int(c)) if c.isdecimal() else c for c in str(x).strip()) for x in (version, build))
    known = [v.tuple[0] for v in fc.FL_VERSIONS]
    if (not re.fullmatch(r'\d{1,2}(\.\d{1,5}){1,3}', ver) or not min(known) <= int(ver.split('.')[0]) <= max(known) + 3
            or (b and not re.fullmatch(r'\d{1,6}', b))): return None
    parts = ver.split('.')
    if len(parts) == 4: b = parts.pop()     # วางเลขเต็มมา ตัวที่ 4 คือ build
    # พิมพ์สั้นๆ เช่น 25.1: เติมเลขที่ขาดจากรุ่นที่รู้จัก ไม่งั้น build ของ FL ต้นทางจะค้างอยู่ในไฟล์
    near = next((v for v in fc.FL_VERSIONS if (v.version + '.').startswith('.'.join(parts) + '.')), None)
    if near and not b: return fc.FLVersion(label + ver, near.version, near.build)
    if len(parts) < 3: parts = (near.version.split('.') if near else parts + ['0', '0'])[:3]
    if not b:
        older = [v for v in fc.FL_VERSIONS if v.tuple < fc.parse_version('.'.join(parts)) and v.build]
        if older: b = str(max(older, key=lambda v: v.tuple).build)
    full = '.'.join(parts + ([str(int(b))] if b else []))
    return fc.FLVersion(label + ver, full, int(b) if b and fc.parse_version(full)[:2] >= fc.BUILD_EVENT_SINCE else None)

def explain(exc,translate):
 """เปลี่ยน error ของระบบเป็นคำที่คนใช้ทั่วไปอ่านแล้วรู้ว่าต้องทำอะไร"""
 if isinstance(exc,FileNotFoundError):return translate('หาไฟล์หรือโฟลเดอร์ไม่เจอ (อาจถูกลบ ย้าย หรือถอดไดรฟ์ออก)','File or folder not found (deleted, moved, or drive removed)')
 if isinstance(exc,PermissionError):return translate('บันทึกหรืออ่านไม่ได้ (ไฟล์เปิดอยู่ ตั้งเป็นอ่านอย่างเดียว หรือโฟลเดอร์นี้ไม่อนุญาต)','Access denied (file in use, read-only, or protected folder)')
 if isinstance(exc,OSError):
  if exc.errno==28:return translate('พื้นที่ในไดรฟ์เต็ม','The drive is full')
  return translate('บันทึกหรืออ่านไฟล์นี้ไม่ได้ ลองเลือกโฟลเดอร์อื่น','Cannot read or save this file. Try another folder')
 text=str(exc)
 if 'FLhd' in text:return translate('ไม่ใช่ไฟล์ของ FL Studio','Not an FL Studio file')
 if any(x in text for x in ('ไม่สมบูรณ์','FLdt','เสียหาย')):return translate('ไฟล์ไม่สมบูรณ์ (อาจโหลดหรือก๊อปมาไม่ครบ)','The file is incomplete or damaged')
 return text
