import cv2, numpy as np, json, uuid
from pathlib import Path

def analyze(path, name):
    cap=cv2.VideoCapture(str(path)); fps=cap.get(cv2.CAP_PROP_FPS); count=cap.get(cv2.CAP_PROP_FRAME_COUNT)
    if not cap.isOpened() or fps<=0 or count<=0: cap.release(); raise ValueError('Unreadable video')
    duration=count/fps; step=max(.5,duration/120); hist=[]; cuts=[]; motion=[]; pixels=[]; prev=None; last=None
    try:
        for t in np.arange(0,duration,step):
            cap.set(cv2.CAP_PROP_POS_MSEC,float(t)*1000); ok,frame=cap.read()
            if not ok: continue
            frame=cv2.resize(frame,(160,90)); gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
            h=cv2.calcHist([frame],[0,1,2],None,[8,8,8],[0,256]*3); cv2.normalize(h,h,alpha=1,norm_type=cv2.NORM_L1)
            if last is not None:
                delta=cv2.compareHist(last,h,cv2.HISTCMP_BHATTACHARYYA)
                if delta>.55: cuts.append(round(float(t),2))
                else: motion.append(float(np.mean(cv2.absdiff(prev,gray)))/255)
            last=h; prev=gray; pixels.append(frame[::4,::4,::-1].reshape(-1,3))
    finally: cap.release()
    if not pixels: raise ValueError('No decodable frames')
    data=np.concatenate(pixels); bins=(data//32)*32+16; colors,counts=np.unique(bins,axis=0,return_counts=True); palette=colors[np.argsort(counts)[::-1][:6]]; bg=palette[0]; fg=max(palette,key=lambda c:abs(float(np.dot(c-bg.astype(float),[.299,.587,.114]))));
    if abs(float(np.dot(fg.astype(float)-bg,[.299,.587,.114])))<100: fg=np.array([255,255,255] if np.dot(bg,[.299,.587,.114])<128 else [0,0,0])
    hx=lambda c: ''.join(f'{int(v):02X}' for v in c)
    m=float(np.mean(motion)) if motion else 0.; rhythm=duration/(len(cuts)+1)
    return dict(id=uuid.uuid4().hex,name=name[:100],background=hx(bg),foreground=hx(fg),palette=[hx(c) for c in palette],duration=round(duration,2),sample_interval=round(step,2),sample_count=len(pixels),cut_candidates=cuts,mean_scene_seconds=round(rhythm,2),motion_score=round(m,4),visual='pulse' if m>.09 else 'grid' if m>.035 else 'orbit',transition='slide' if rhythm<4 else 'fade',motion_rate=round(min(4,max(.7,m*25)),2),limitations='Sampled color and frame-difference heuristics; not typography, optical flow or transition classification.')
