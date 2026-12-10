#!/usr/bin/env python3
"""adb helper: ui | tap "<label part>" [n] | shot <name> | type <text> | key <code> | xy x y | swipe up|down"""
import subprocess, sys, re, os, time
A=os.path.expanduser('~/Library/Android/sdk/platform-tools/adb')
D='/Users/keder/Myproject/Reach-TBP/tbshield/qa/e2e-2026-12-10/app-screenshots'
def sh(*a, **k): return subprocess.run([A,*a],capture_output=True,**k).stdout
def nodes():
    sh('shell','uiautomator','dump','/sdcard/u.xml')
    x=sh('shell','cat','/sdcard/u.xml').decode('utf8','replace')
    out=[]
    for m in re.finditer(r'<node[^>]*?text="([^"]*)"[^>]*?class="([^"]*)"[^>]*?content-desc="([^"]*)"[^>]*?bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"',x):
        t,c,d,x1,y1,x2,y2=m.groups(); lab=(t or d).replace('&#10;',' / ')
        if lab or 'EditText' in c or 'Switch' in c: out.append((lab,c.split('.')[-1],(int(x1)+int(x2))//2,(int(y1)+int(y2))//2))
    return out
c=sys.argv[1]
if c=='ui':
    for n in nodes(): print(n[2],n[3],n[1],'|',n[0][:110])
elif c=='tap':
    hits=[n for n in nodes() if sys.argv[2].lower() in n[0].lower()]
    if not hits: print('NOT FOUND',sys.argv[2]); sys.exit(1)
    n=hits[int(sys.argv[3]) if len(sys.argv)>3 else 0]; sh('shell','input','tap',str(n[2]),str(n[3])); print('tapped',n[0][:60])
elif c=='shot':
    time.sleep(1.2); open(f'{D}/{sys.argv[2]}.png','wb').write(sh('exec-out','screencap','-p')); print('saved',sys.argv[2])
elif c=='type': sh('shell','input','text',sys.argv[2].replace(' ','%s'))
elif c=='pw':
    pw=re.search(r'Password for all these users: `([^`]+)`',open('/Users/keder/Myproject/Reach-TBP/tbshield/deploy/local-review-access.local.md').read()).group(1); sh('shell','input','text',pw); print('password typed')
elif c=='key': sh('shell','input','keyevent',sys.argv[2])
elif c=='xy': sh('shell','input','tap',sys.argv[2],sys.argv[3])
elif c=='swipe': sh('shell','input','swipe','540','1700' if sys.argv[2]=='up' else '700','540','700' if sys.argv[2]=='up' else '1700','300')
