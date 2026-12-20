"""Run a visible isolated Dock with a reproducible pointer trace, optional DXGI probe."""
import importlib.machinery as im
import importlib.util
import math, sys, time, statistics, json, subprocess, tempfile
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack
import psutil

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
folder = Path(sys.argv[1]).resolve()
label = sys.argv[2]
src = (folder if label.startswith('old') else root) / 'nanmu_dock.pyw'
loader = im.SourceFileLoader('bench_dock', str(src))
d = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader))
loader.exec_module(d)
app = d.QApplication([])
proc = psutil.Process()
clock = time.perf_counter
def cpu():
    c=proc.cpu_times()
    return c.user+c.system
frames=[]
class Bench(d.Dock):
    def update_dock(self,*args):
        super().update_dock(*args)
        self.update(self.width()//2,self.height()-10,3,3)

    def paintEvent(self, event):
        start=clock()
        super().paintEvent(event)
        paint=clock()-start
        i=len(frames)
        p=d.QPainter(self)
        p.fillRect(self.width()//2, self.height()-10, 3, 3, d.QColor(93,i>>8,i&255))
        p.end()
        frames.append((clock(),paint,self.mouse_pos.x() if self.mouse_pos else None))

with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
    for name in ('CONFIG_PATH','USAGE_PATH','LOG_PATH'):
        setattr(d,name,str(Path(tmp)/name))
    Path(d.CONFIG_PATH).write_bytes((folder/'dock_config.json').read_bytes())
    for obj,key in [(d,'show_windows'),(d,'restore_shell'),(d,'taskbar_windows'),(d,'desktop_icon_views'),
                    (d.Dock,'register_hotkeys'),(d.TrayHost,'start'),(d.WindowMonitor,'start'),
                    (d.user32,'RegisterShellHookWindow'),(d.user32,'DeregisterShellHookWindow'),
                    (d.user32,'UnregisterHotKey'),(d.Dock,'check_hover'),(d.Dock,'check_fullscreen'),
                    (d.Dock,'check_obstruction'),(d.Dock,'update_preview_target'),(d.Dock,'greet')]:
        stack.enter_context(patch.object(obj,key,new=lambda *a:None))
    d.HAVE_MEDIA=False
    cfg,_=d.load_config()
    cfg.update(tray_bar=False)
    w=Bench(cfg,lambda *_:None)
    w.setWindowFlag(d.Qt.WindowTransparentForInput,True)
    w.setAttribute(d.Qt.WA_TransparentForMouseEvents,True)
    w.move(w.x(),w.y()-205)
    w.show()
    app.processEvents()
    scale=w.devicePixelRatioF()
    marker=w.mapToGlobal(d.QPoint(w.width()//2+1,w.height()-9))
    probe=folder/'probe.exe'
    capture=folder/(label+'.txt')
    out=stack.enter_context(capture.open('w'))
    run_probe=probe.exists() and 'nocap' not in label
    if run_probe:
        observer=subprocess.Popen([str(probe),str(round(marker.x()*scale)),str(round(marker.y()*scale)),'8100'],
                                   stdout=out,creationflags=subprocess.CREATE_NO_WINDOW)
    class Move:
        def position(self):
            return d.QPointF(w.width()/2+390*math.sin(4*(clock()-epoch)), w.height()-40)
    move=Move()
    def step():
        w.mouseMoveEvent(move)
    epoch=clock()
    timer=d.QTimer(interval=4,timeout=step)
    timer.setTimerType(d.Qt.PreciseTimer)
    timer.start()
    result={}
    def begin():
        result.update(start=clock(),u=cpu())
    def finish():
        result.update(end=clock(),v=cpu(),ws=proc.memory_info().rss/1048576,private=proc.memory_info().private/1048576)
        timer.stop()
        app.quit()
    timers=[]
    for ms,fn in ((1500,begin),(7500,finish)):
        t=d.QTimer(singleShot=True,timeout=fn)
        t.setTimerType(d.Qt.PreciseTimer)
        t.start(ms)
        timers.append(t)
    app.exec()
    w.hide()
    w.shutdown()
    if run_probe:
        result['probe']=observer.wait(timeout=4)
    out.close()
    start,end=result['start'],result['end']
    selected=[(t,p,x) for t,p,x in frames if start<=t<end]
    def describe(ts):
        if len(ts)<2:return {}
        gaps=sorted(1000*(b-a) for a,b in zip(ts,ts[1:]))
        return dict(fps=round((len(ts)-1)/(ts[-1]-ts[0]),2),p95=round(gaps[int(len(gaps)*.95)],2),
                    slow=sum(g>10.42 for g in gaps),count=len(ts))
    shown=[]; last=None; dropped=0; lat=[]
    changed=[]; last_x=None
    if run_probe:
        for line in capture.read_text().splitlines():
            t,i,n=line.split()
            t,i,n=float(t),int(i),int(n)
            if start<=t<end and 0<=i<len(frames):
                dropped+=max(0,n-1)
                if i!=last:
                    shown.append(t)
                    lat.append((t-frames[i][0])*1000)
                    if last_x != frames[i][2]:
                        changed.append(t)
                        last_x=frames[i][2]
                    last=i
    result.update(label=label,cpu=round(100*(result['v']-result['u'])/(end-start)/psutil.cpu_count(),3),
                  paint_ms=round(statistics.mean(p for t,p,x in selected)*1000,3),
                  paint=describe([t for t,p,x in selected]),desktop=describe(shown),motion=describe(changed),missed=dropped,
                  latency_ms=round(statistics.median(lat),2) if lat else None,icons=len(w.items))
    print(result,flush=True)
    (folder/(label+'.json')).write_text(json.dumps(result))
    if Path(d.LOG_PATH).exists(): print(Path(d.LOG_PATH).read_text(encoding='utf8')[-500:])
