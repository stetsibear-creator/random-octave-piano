"""How loud each recorded note sounds on a small phone speaker (A-weighted plus an assumed speaker roll-off).
  level.py          report
  level.py write T  put into sounds.js: a volume multiplier per note aiming at T dB, and for swelling
                    notes a later starting point plus a short push so quick taps are heard too"""
import sys,os,json,base64,subprocess,numpy as np
from concurrent.futures import ThreadPoolExecutor
here=os.path.dirname(os.path.abspath(__file__)); app=here+'/../app/src/main/assets/www/'; SR=48000
CAP=1.4        # a note's sharpest peak may reach this; the app rounds off anything above 0.9
EXTRA=6.0      # most a deep note is raised (dB) to make up for the small speaker
def A(f):
    f2=np.maximum(f,1e-3)**2
    r=12194**2*f2**2/((f2+20.6**2)*np.sqrt((f2+107.7**2)*(f2+737.9**2))*(f2+12194**2))
    return r*10**(2.0/20)
def speaker(f): r=(np.maximum(f,1e-3)/400)**2; return r/np.sqrt(1+r*r)
def db(x): return 10*np.log10(x+1e-20)
def measure(job):
    b64,row=job
    raw=subprocess.run(['ffmpeg','-v','quiet','-i','pipe:0','-f','f32le','-ac','1','-ar',str(SR),'pipe:1'],input=base64.b64decode(b64),capture_output=True,check=True).stdout
    x=np.frombuffer(raw,np.float32).astype(float)
    y=x[:int(SR*2.2)]; n=len(y)+SR//2; f=np.fft.rfftfreq(n,1/SR); Y=np.fft.rfft(y,n)
    out={'peak':float(np.abs(x).max())}
    for name,W in (('ear',A(f)),('phone',A(f)*speaker(f))):
        w=np.fft.irfft(Y*W,n)[:len(y)]; c=np.concatenate([[0],np.cumsum(w*w)]); win=min(int(SR*0.4),len(w))
        out[name]=db(((c[win:]-c[:-win])/win).max())
    tap=lambda s: db((c[min(len(y),s+SR//4)]-c[s])/(SR//4))     # c is now the phone-speaker one
    skip,push=0.0,1.0
    if len(row)>2:                      # notes that loop (bowed, blown, sung) can start a bit later
        last=max(0,int(min(row[2]-0.05,0.6)*SR)); step=SR//50; want=out['phone']-3
        tries=list(range(0,last+1,step))
        s=next((s for s in tries if tap(s)>=want),max(tries,key=tap))
        skip=s/SR
        push=float(min(2.0,max(1.0,10**((want+1-tap(s))/20))))
        out['front']=float(np.abs(x[s:s+int(SR*0.55)]).max())
    out.update(skip=round(skip,3),push=round(push,2),tap0=tap(0),tap=tap(int(skip*SR)))
    return out
def all_notes():
    s=open(app+'sounds.js').read()
    rows=json.loads(s.split('window.SOUNDS=')[1].split(';\n')[0])
    out={}
    with ThreadPoolExecutor(2) as ex:
        for f in sorted(os.listdir(app+'s')):
            i=f[:-5]; d=json.load(open(app+'s/'+f)); R={str(r[0]):r for r in rows[i]}
            out[i]=dict(zip(d,ex.map(measure,[(d[k],R[k]) for k in d])))
    return out
M=all_notes(); T=float(sys.argv[2]) if len(sys.argv)>2 else -19.0
trim={}; start={}; rep={}
for i,d in M.items():
    trim[i]={}
    for k,m in d.items():
        L=max(m['phone'],m['ear']-EXTRA)
        g=min(10**((T-L)/20), CAP/m['peak'])
        push=m['push']
        if 'front' in m: push=max(1.0,min(push,CAP/(m['front']*g)))
        trim[i][k]=round(float(g),3)
        if m['skip']>0 or push>1.01: start.setdefault(i,{})[k]=[m['skip'],round(float(push),2)]
        G=20*np.log10(g)
        rep.setdefault(i,[]).append((m['phone']+G, m['tap0']+G, m['tap']+G+20*np.log10(push), m['ear']+G))
allr=[]
for i,v in rep.items():
    a=np.array(v); allr+=v
    print(f'{i:10s} phone speaker held: middle {np.median(a[:,0]):6.1f} quietest {a[:,0].min():6.1f} | quick tap before-skip {np.median(a[:,1]):6.1f} after {np.median(a[:,2]):6.1f} quietest {a[:,2].min():6.1f} | headphones loudest {a[:,3].max():6.1f}')
if len(sys.argv)>2:
    s=open(app+'sounds.js').read().split('\nwindow.TRIM=')[0].rstrip('\n')
    J=lambda o: json.dumps(o,separators=(',',':'))
    open(app+'sounds.js','w').write(s+'\nwindow.TRIM='+J(trim)+';\nwindow.LOUD='+str(T)+';\nwindow.START='+J(start)+';\n')
    print('gain range',min(min(v.values()) for v in trim.values()),max(max(v.values()) for v in trim.values()),'| notes with a later start/push',sum(len(v) for v in start.values()))
