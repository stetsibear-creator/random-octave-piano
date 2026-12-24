"""How loud each recorded note sounds to an ear (A-weighted, loudest 0.4 s of the first 2 s).
  level.py          report
  level.py write T  put a volume multiplier per note into sounds.js, aiming every note at T dB"""
import sys,os,json,base64,subprocess,numpy as np
from concurrent.futures import ThreadPoolExecutor
here=os.path.dirname(os.path.abspath(__file__)); app=here+'/../app/src/main/assets/www/'; SR=48000
def A(f):
    f2=np.maximum(f,1e-3)**2
    r=12194**2*f2**2/((f2+20.6**2)*np.sqrt((f2+107.7**2)*(f2+737.9**2))*(f2+12194**2))
    return r*10**(2.0/20)
def measure(b64):
    raw=subprocess.run(['ffmpeg','-v','quiet','-i','pipe:0','-f','f32le','-ac','1','-ar',str(SR),'pipe:1'],input=base64.b64decode(b64),capture_output=True,check=True).stdout
    x=np.frombuffer(raw,np.float32).astype(float)
    peak=np.abs(x).max()
    y=x[:int(SR*2.2)]
    n=len(y)+SR//2
    w=np.fft.irfft(np.fft.rfft(y,n)*A(np.fft.rfftfreq(n,1/SR)),n)[:len(y)]
    win=min(int(SR*0.4),len(w))
    c=np.concatenate([[0],np.cumsum(w*w)])
    m=((c[win:]-c[:-win])/win).max()
    return 10*np.log10(m+1e-20),float(peak)
def all_notes():
    out={}
    with ThreadPoolExecutor(2) as ex:
        for f in sorted(os.listdir(app+'s')):
            d=json.load(open(app+'s/'+f)); ks=list(d)
            out[f[:-5]]=dict(zip(ks,ex.map(measure,[d[k] for k in ks])))
    return out
M=all_notes()
allL=np.array([v[0] for d in M.values() for v in d.values()]); allP=np.array([v[1] for d in M.values() for v in d.values()])
if len(sys.argv)<2:
    for i,d in M.items():
        L=[v[0] for v in d.values()]
        print(f'{i:10s} notes {len(L):2d}  quietest {min(L):6.1f}  middle {np.median(L):6.1f}  loudest {max(L):6.1f}')
    room=allL+20*np.log10(0.95/allP)   # loudest each note can be made without clipping
    print('all: spread',round(float(allL.max()-allL.min()),1),'dB  middle',round(float(np.median(allL)),1),' reachable by 100%/97%/90% of notes:',[round(float(np.percentile(room,q)),1) for q in (0,3,10)])
else:
    T=float(sys.argv[2]); trim={}; short=[]
    for i,d in M.items():
        trim[i]={}
        for k,(L,pk) in d.items():
            want=10**((T-L)/20); g=min(want,0.95/pk)
            if g<want*0.89: short.append((i,int(k),round(float(20*np.log10(want/g)),1)))
            trim[i][k]=round(float(g),3)
    s=open(app+'sounds.js').read().split('\nwindow.TRIM=')[0].rstrip('\n')
    open(app+'sounds.js','w').write(s+'\nwindow.TRIM='+json.dumps(trim,separators=(',',':'))+';\nwindow.LOUD='+str(T)+';\n')
    print('gain range',min(min(v.values()) for v in trim.values()),max(max(v.values()) for v in trim.values()))
    print('held back by the clipping limit:',len(short),'of',len(allL),sorted(short,key=lambda x:-x[2])[:12])
