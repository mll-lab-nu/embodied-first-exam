import numpy as np
import torch
from scipy.spatial.transform import Rotation as R

def rot(q):
    return R.from_quat(q[[1,2,3,0]])

def quat(r):
    return r.as_quat()[[3,0,1,2]]

class Stacker:
    def __init__(self,env):
        self.env=env
        self.art=env.robot.articulation
        self.blocks=[env.scene.blocks['block_'+str(i)] for i in range(4)]
        self.device=self.art.data.joint_pos.device
        self.action=np.zeros(28)
        self.action[:14]=self.art.data.body_link_state_w[0,28:30,:7].cpu().numpy().flatten()
        self.action[:3]=[-.235,-.55,.98]
        self.open=np.array([1.0,.25,-.52,.10,.1,.20,-.20])
        self.closed=np.array([1.53,.25,-.52,.12,.1,-.17,-.23])

    def pose(self,i):
        return self.blocks[i].data.root_state_w[0,:7].cpu().numpy().copy()

    def move(self,pos,r,hand,n,hold=8):
        a=self.action.copy()
        start=rot(a[10:14])
        dr=(start.inv()*r).as_rotvec()
        ids=[17,18,19,23,24,25,27]
        for t in range(1,n+hold+1):
            s=min(1,t/n)
            s=s*s*(3-2*s)
            self.action[7:10]=a[7:10]+s*(pos-a[7:10])
            self.action[10:14]=quat(start*R.from_rotvec(s*dr))
            self.action[ids]=a[ids]+s*(hand-a[ids])
            self.env.step(torch.tensor(self.action,device=self.device,dtype=torch.float32)[None,:])

    def pick(self,i,level):
        b=self.pose(i)
        m=rot(b[3:]).as_matrix()
        k=np.argmin(abs(m[2]))
        yaw=np.arctan2(m[1,k],m[0,k])
        yaw+=round((np.pi/2-yaw)/(np.pi/2))*np.pi/2
        r=R.from_euler('z',yaw)*R.from_euler('x',-90,degrees=True)
        off=r.apply([.102,.093,.018])
        p=b[:3]-off
        p[2]=.7225-off[2]
        self.move(p+[0,0,.105],r,self.open,90,20)
        self.move(p,r,self.open,65,15)
        print('pre',i,self.pose(i)[:3],self.art.data.body_link_state_w[0,29,:3].cpu().numpy()-p,flush=True)
        self.move(p,r,self.closed,48,20)
        print('gripped',self.pose(i),flush=True)
        self.move(p+[0,0,.14],r,self.closed,75,15)
        b=self.pose(i)
        print('lift',i,b,flush=True)
        if b[2]<.79:
            self.move(p+[0,0,.14],r,self.open,25)
            return False
        target=np.array([.08,-.33,.7225+.045*level])
        rotations=R.create_group('O')
        c=rot(b[3:])
        flat=rotations[(rotations*c.inv()).magnitude().argmin()]
        for dz in [.09,.045,.02,.005,.0007]:
            b=self.pose(i)
            delta=flat*rot(b[3:]).inv()
            dest=target+[0,0,dz]+delta.apply(self.action[7:10]-b[:3])
            r=delta*r
            self.move(dest,r,self.closed,55,15)
        print('prerelease',self.pose(i),flush=True)
        p=self.action[7:10].copy()
        relaxed=self.closed.copy()
        relaxed[[0,5,6]]=[1.38,.12,-.14]
        self.move(p,r,relaxed,30,12)
        spread=self.open
        self.move(p,r,spread,55,20)
        print('opened',self.pose(i),flush=True)
        self.move(p+[0,0,.12],r,spread,60,25)
        print('placed',i,self.pose(i),flush=True)
        return True

def solve(env):
    s=Stacker(env)
    for level,i in enumerate([3,2,1,0]):
        for attempt in range(3):
            if s.pick(i,level): break
        else: return
