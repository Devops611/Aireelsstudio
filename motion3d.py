"""CPU projected 3D geometry, with perspective and directional shading."""
import math, subprocess
import numpy as np
import cv2

def frames(path, kind, seconds, bg, fg):
    w,h=540,960
    base=tuple(bytes.fromhex(bg)[::-1]); color=np.array(tuple(bytes.fromhex(fg)[::-1]),dtype=float)
    rng=np.random.default_rng(7); stars=rng.uniform(-2,2,(90,3))
    if kind=='cube3d':
        verts=np.array([(x,y,z) for x in (-1,1) for y in (-1,1) for z in (-1,1)],float)*.65
        faces=[[0,1,3,2],[4,6,7,5],[0,4,5,1],[2,3,7,6],[0,2,6,4],[1,5,7,3]]
    else:
        verts=[]; faces=[]; n=32; m=12
        for i in range(n):
            a=2*math.pi*i/n
            for j in range(m):
                b=2*math.pi*j/m; r=.78+.25*math.cos(b)
                verts.append((r*math.cos(a),r*math.sin(a),.25*math.sin(b)))
                faces.append([i*m+j,((i+1)%n)*m+j,((i+1)%n)*m+(j+1)%m,i*m+(j+1)%m])
        verts=np.array(verts)
    cmd=['ffmpeg','-y','-v','error','-f','rawvideo','-pixel_format','bgr24','-video_size',f'{w}x{h}','-framerate','30','-i','-','-an','-c:v','libx264','-threads','2','-preset','ultrafast','-pix_fmt','yuv420p',str(path)]
    p=subprocess.Popen(cmd,stdin=subprocess.PIPE)
    try:
        for k in range(round(seconds*30)):
            t=k/30; a=t*.9; b=.5+t*.4
            R=np.array([[math.cos(a),0,math.sin(a)],[0,1,0],[-math.sin(a),0,math.cos(a)]])@np.array([[1,0,0],[0,math.cos(b),-math.sin(b)],[0,math.sin(b),math.cos(b)]])
            v=verts@R.T; scale=310+25*math.sin(t); center=np.array([270,310]); project=lambda q: (q[:,:2]*scale/(q[:,2:]+4)+center).astype(np.int32)
            im=np.full((h,w,3),base,np.uint8)
            for q in project(stars@R.T): cv2.circle(im,tuple(q),1,tuple(int(x*.5) for x in color),-1)
            xy=project(v)
            for f in sorted(faces,key=lambda f:-v[f,2].mean()):
                q=v[f]; normal=np.cross(q[1]-q[0],q[2]-q[0]); normal/=max(1e-9,np.linalg.norm(normal)); light=.25+.75*abs(normal@np.array([.36,-.48,.8])); cv2.fillConvexPoly(im,xy[f],tuple(int(x*light) for x in color),cv2.LINE_AA); cv2.polylines(im,[xy[f]],True,tuple(int(x*.25) for x in color),1,cv2.LINE_AA)
            p.stdin.write(im.tobytes())
    finally:
        p.stdin.close(); rc=p.wait()
    if rc: raise RuntimeError('3D background encoding failed')
