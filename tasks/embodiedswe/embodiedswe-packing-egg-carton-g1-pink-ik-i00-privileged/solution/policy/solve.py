import numpy as np
import torch
from scipy.spatial.transform import Rotation as R

def arr(t):
    return t.detach().cpu().numpy().copy()

def rot(q):
    return R.from_quat(np.roll(q,-1))

def quat(r):
    return np.roll(r.as_quat(),1)

def pose(p,r):
    return np.r_[p,quat(r)]

class Manipulator:
    def __init__(self,env):
        self.env=env
        self.robot=env.robot.articulation
        self.ids=[self.robot.body_names.index(s+'_wrist_yaw_link') for s in ('left','right')]
        self.data=self.robot.data
        self.handnames=[s for s in self.robot.joint_names if '_hand_' in s]
        self.wr=self.wrists()
        self.hp=np.zeros(14)
        self.device=self.data.root_pos_w.device
        self.s=0
        self.eggs=env.scene.eggs
    def wrists(self):
        return arr(self.data.body_link_state_w)[0,self.ids,:7]
    def egg(self,i):
        return arr(self.eggs['egg_'+str(i)].data.root_state_w)[0]
    def hand(self,k=(0,0,0,0,0)):
        side=['left','right'][self.s]
        m=[-1,1][self.s]
        vals=dict(index_0=m*k[0],middle_0=m*k[0],index_1=m*k[1],middle_1=m*k[1],thumb_0=k[2],thumb_1=-m*k[3],thumb_2=-m*k[4])
        for j,n in enumerate(self.handnames):
            if n.startswith(side):
                self.hp[j]=vals[n.split('_hand_')[1][:-6]]
    def step(self,n):
        a=torch.as_tensor(np.r_[self.wr.ravel(),self.hp],device=self.device,dtype=torch.float32).reshape(1,28)
        for j in range(n): self.env.step(a)
    def move(self,p,r,n=35,wait=8):
        start=self.wr[self.s].copy()
        r0=rot(start[3:])
        v=(r*r0.inv()).as_rotvec()
        for j in range(n):
            t=(j+1)/n
            self.wr[self.s]=pose((1-t)*start[:3]+t*p,R.from_rotvec(t*v)*r0)
            self.step(1)
        self.step(wait)
    def aim(self,p,r,offset,n=35):
        self.move(p-r.apply(offset),r,n)
    def pick(self,i):
        e=self.egg(i)
        a=rot(e[3:7]).apply([0,0,1])
        a=a*np.sign(a[0])
        yaw=np.arctan2(a[1],a[0])
        self.r=R.from_euler('z',yaw)*R.from_matrix([[0,0,1],[1,0,0],[0,1,0]])*R.from_euler("z",.22)
        self.o=np.array([.120,-.069,0])
        self.hand((.65,.75,0,-.35,1.55))
        self.aim(e[:3]+[0,0,.105],self.r,self.o,45)
        self.aim(self.egg(i)[:3]+[0,0,-.001],self.r,self.o,45)
        self.hand((1.4,.5,0,.46,.86))
        self.step(25)
        self.aim(e[:3]+[0,0,.125],self.r,self.o,40)
        print('lift',i,self.egg(i)[:7],self.wrists()[self.s],flush=True)
    def place(self,i,k):
        c=self.env.scene.carton.data
        base=arr(c.body_pos_w)[0,0]
        br=rot(arr(c.body_quat_w)[0,0])
        target=base+br.apply([(-.03,.03)[k//2],(-.03,.03)[k%2],.034])
        w=self.wrists()[self.s]
        wr=rot(w[3:])
        e=self.egg(i)
        offset=wr.inv().apply(e[:3]-w[:3])
        longaxis=wr.inv().apply(rot(e[3:7]).apply([0,0,1]))
        if longaxis[2]<0:longaxis=-longaxis
        forward=np.array([1.,0,0])-longaxis*longaxis[0]
        forward/=np.linalg.norm(forward)
        dest=R.from_euler('z',.65)*R.from_matrix(np.stack([forward,np.cross(longaxis,forward),longaxis]))
        self.aim(np.array([-.04,-.49,.90]),dest,offset,70)
        self.aim(target+[0,0,.145],dest,offset,65)
        for height in [.10,.063,.045]:
            w=self.wrists()[self.s]
            e=self.egg(i)
            print('placing',i,height,e[:3],w[:3]-self.wr[self.s,:3],flush=True)
            correction=e[:3]-self.wr[self.s,:3]
            self.move(target+[0,0,height]-correction,dest,30,15)
        print("pre-release",self.egg(i)[:7], "lid",self.env.scene.lid_pos(),flush=True)
        near=self.hp.copy()
        far=near.copy()
        far[self.handnames.index('left_hand_middle_0_joint')]=-.45
        far[self.handnames.index('left_hand_middle_1_joint')]=-.35
        for f in np.linspace(0,1,40):
            self.hp=(1-f)*near+f*far
            self.step(1)
        self.step(22)
        self.move(self.wr[self.s,:3]+[0,0,.12],dest,32,40)
        print('released',self.egg(i)[:7],self.env.scene.occupied(),flush=True)
    def close_lid(self):
        self.s=0
        self.move(np.array([-.19,-.58,.91]),R.from_euler('z',np.pi/2),65)
        self.s=1
        c=self.env.scene.carton.data
        br=rot(arr(c.body_quat_w)[0,0])
        hinge=arr(c.body_pos_w)[0,1]
        orientation=br*R.from_matrix([[0,0,-1],[1,0,0],[0,-1,0]])*R.from_euler('z',1.05)
        tip=np.array([.203,-.001,0])
        self.hand((0,0,0,.6,1.5))
        def point(angle):
            return hinge+(br*R.from_euler('x',angle)).apply([0,-.105,.020])
        start=float(self.env.scene.lid_pos()[0])
        self.aim(point(start)+br.apply([0,.04,.10]),orientation,tip,65)
        self.aim(point(start)+br.apply([0,.04,.006]),orientation,tip,35)
        for a in np.linspace(start,.10,110):
            self.wr[self.s]=pose(point(a)-orientation.apply(tip),orientation)
            self.step(2)
        self.step(30)
        print('lid pressed',self.env.scene.lid_pos(),flush=True)
        self.move(self.wr[self.s,:3]+[0,0,.11],orientation,40,55)
        if not bool(self.env.scene.lid_closed()[0]):
            contact=hinge+br.apply([0,-.083,.032])
            self.aim(contact+[0,0,.12],orientation,tip,45)
            self.aim(contact+[0,0,-.01],orientation,tip,65)
            self.step(45)
            pressed=self.wr[self.s,:3].copy()
            for height in [.002,.005,.010,.015,.025,.035,.05,.075,.12]:
                self.move(pressed+[0,0,height],orientation,12,15)
        print('lid rest',self.env.scene.lid_pos(),self.env.scene.success(),flush=True)

def solve(env):
    m=Manipulator(env)
    m.s=1
    m.move(np.array([.24,-.64,.94]),R.from_euler("z",1.1),45,15)
    m.s=0
    for i,k in [(0,3),(1,2),(3,0),(2,1)]:
        m.pick(i)
        if m.egg(i)[2]>.79:
            m.place(i,k)
        if int(env.scene.occupied().sum())>=3:
            break
    if int(env.scene.occupied().sum())>=3:
        m.close_lid()
