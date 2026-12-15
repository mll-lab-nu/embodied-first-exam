import numpy as np
from scipy.spatial.transform import Rotation as R
import torch

def pose(row):
    v=row.detach().cpu().numpy()
    return v[:3].copy(), R.from_quat(v[[4,5,6,3]])

def limit(v, cap):
    return v * min(1,cap/max(np.linalg.norm(v),1e-10))

class Cook:
    def __init__(self,env):
        self.env=env
        self.art=env.robot.articulation
        self.idx=self.art.body_names.index('panda_hand')
        self.spat=env.scene.spatula
        self.bread=env.scene.breads['bread_m']
        self.prev=np.zeros(6)
        self.bias=np.zeros(6)
        self.grip=.04
        self.n=0
        self.dev=self.art.data.joint_pos.device

    def hand(self): return pose(self.art.data.body_state_w[0,self.idx])
    def blade(self): return pose(self.spat.data.root_state_w[0])
    def slice(self): return pose(self.bread.data.root_state_w[0])
    def report(self,label):
        p,r=self.blade()
        b,br=self.slice()
        print(self.n,label,'blade',p.round(3),r.as_euler('xyz',degrees=True).round(1),'bread',b.round(3),'local',r.inv().apply(b-p).round(3),'up',round(br.as_matrix()[2,2],2),flush=True)

    def step(self,p,r,vcap=.055,rcap=.45):
        h,q=self.hand()
        ep=p-h
        er=(r*q.inv()).as_rotvec()
        err=np.r_[ep,er]
        self.bias=np.clip(self.bias + .065*np.clip(err,-.1,.1),[-.055]*3+[-.35]*3,[.055]*3+[.35]*3)
        desired=np.r_[limit(ep*1.6,vcap),limit(er*2,rcap)]+self.bias
        cmd=(desired-.8*self.prev)/.2
        self.prev=desired
        a=np.r_[cmd[:3]/.02,cmd[3:]/.097,self.grip,self.grip]
        self.env.step(torch.tensor(a,dtype=torch.float32,device=self.dev).reshape(1,8))
        self.n+=1
    def pick(self):
        for st in range(3):
            for i in range([65,65,36][st]):
                b,q=self.blade()
                yaw=q.as_euler('zyx')[0]
                r=R.from_euler('z',yaw)*R.from_euler('x',180,degrees=True)
                target=b+q.apply([-.216,0,.076])-r.apply([0,0,.1034])
                if st==0: target[2]+=.09
                self.grip=.008 if st==2 else .04
                self.step(target,r)
            h,rh=self.hand(); b,rb=self.blade(); print("pinch",rb.inv().apply(h+rh.apply([0,0,.1034])-b),self.art.data.joint_pos[0,-2:].tolist(),self.bias,flush=True)
            self.report('pick'+str(st))
        h,r=self.hand()
        b,q=self.blade()
        self.hoff=q.inv().apply(h-b)
        self.hrot=q.inv()*r
    def move(self,p,q,steps=30,glide=0):
        b,r=self.blade()
        p=np.array(p)
        for i in range(steps):
            t=min(1,(i+1)/max(1,glide))
            g=b+(p-b)*t
            o=R.from_rotvec((q*r.inv()).as_rotvec()*t)*r
            self.step(g+o.apply(self.hoff),o*self.hrot)
        self.report('move')
    def scoop(self,yaw):
        b,_=self.slice()
        az=R.from_euler('z',yaw,degrees=True)
        d=az.apply([1,0,0])
        def target(dist,angle,z,n,k):
            r=az*R.from_euler('y',angle,degrees=True)
            tip=b+d*dist
            tip[2]=z
            self.move(tip-r.apply([.0584,0,0]),r,n,k)
        target(-.045,45,.09,65,45)
        target(-.045,45,.002,55,30)
        target(-.005,33,.001,40,27)
        target(.035,17,.001,40,27)
        for angle in [7,3]:
            b,_=self.slice()
            target(.058,angle,.002,42,28)
        pos,_=self.blade()
        self.move([*pos[:2],.14],az,55,38)

    def flip(self):
        b,_=self.slice()
        p,r=self.blade()
        loc=r.inv().apply(b-p)
        goal=np.array([-.14-.066-loc[0],.08-loc[1],.24])
        self.move(goal,R.identity(),80,66)
        for angle in [15,30,45]:
            self.move(goal,R.from_euler('y',angle,degrees=True),17,17)
        self.move(goal,R.from_euler('y',45,degrees=True),15)

    def serve(self):
        plate,_=pose(self.env.scene.plate.data.root_state_w[0])
        b,_=self.slice()
        p,r=self.blade()
        loc=r.inv().apply(b-p)
        goal=plate+[-.025-loc[0],-loc[1],.12]
        self.move(goal,R.identity(),90,75)
        goal[2]=.069
        self.move(goal,R.identity(),40,30)
        for pitch in (15,30):
            q=R.from_euler('y',pitch,degrees=True)
            goal[2]=.057
            self.move(goal,q,17,13)
        self.move(goal+[-.12,0,.045],q,30,22)

def solve(env):
    c=Cook(env)
    c.pick()
    b,q=c.blade()
    c.move(b+[0,0,.15],q,50,30)
    for attempt in range(12):
        if env.scene.success().item():
            return
        flipped=env.scene.stage_flags()[0,2].item()
        b,_=c.slice()
        if flipped and b[0]>.045:
            break
        if env.scene.loaded_now().item():
            if flipped:
                c.serve()
            else:
                c.flip()
        else:
            if attempt==0:
                yaw=65
            elif b[1]>.12:
                yaw=15
            elif b[0]>-.115:
                yaw=60 if attempt%2 else -40
            else:
                yaw=[30,65,-15][attempt%3]
            c.scoop(yaw)
