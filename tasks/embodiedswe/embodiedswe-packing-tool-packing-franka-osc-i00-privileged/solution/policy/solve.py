from pathlib import Path
import numpy as np
import torch
from scipy.spatial.transform import Rotation as R

def arr(t):
    return t.detach().cpu().numpy().copy()

def limited(v, maximum):
    return v * min(1., maximum/max(1e-10,np.linalg.norm(v)))

DOWN=R.from_euler('x',180,degrees=True)
SIDE=R.from_euler('z',-55,degrees=True)*R.from_euler('y',6,degrees=True)*R.from_matrix([[0,0,1],[1,0,0],[0,1,0]])
CROSS=R.from_euler('z',-90,degrees=True)*DOWN

class Packer:
    def __init__(self,env):
        self.env=env
        self.robot=env.robot.articulation
        self.hand=self.robot.body_names.index('panda_hand')
        self.prev=np.zeros(6)
        self.i=np.zeros(6)
        self.scene=env.scene
        self.names=['stapler','scissors','knife']
    def pose(self):
        s=arr(self.robot.data.body_state_w)[0,self.hand]
        return s[:3],R.from_quat(s[[4,5,6,3]])
    def tip(self):
        p,r=self.pose()
        return p+r.apply([0,0,.104])
    def move(self,tip,rot,f=.04,n=60,tol=.002,hold=4):
        target=np.array(tip)-rot.apply([0,0,.104])
        self.i*=.25
        stable=0
        for step in range(n):
            p,r=self.pose()
            dp=target-p
            dr=(rot*r.inv()).as_rotvec()
            e=np.r_[dp,dr]
            self.i+=np.r_[limited(dp,.012)*.1,limited(dr,.10)*.13]
            self.i=np.clip(self.i,[-.07]*3+[-.8]*3,[.07]*3+[.8]*3)
            desired=np.r_[limited(3.6*dp+self.i[:3],.16)/.02,limited(3.4*dr+self.i[3:],1.4)/.097]
            cmd=(desired-.8*self.prev)/.2
            self.prev=desired
            self.env.step(torch.tensor([np.r_[cmd,f,f].tolist()],dtype=torch.float32))
            stable=stable+1 if np.linalg.norm(dp)<tol and np.linalg.norm(dr)<.045 else 0
            if stable>=hold: break
        print('move',np.round(tip,3),np.round(self.tip(),3),step,'ori',np.round(dr,2),'f',arr(self.robot.data.joint_pos)[0,-2:].round(3),flush=True)
        return self.tip()
    def drawer(self,k):
        return arr(self.scene.box.data.body_pos_w)[0,k+1]
    def tool(self,k):
        return arr(self.scene.items[self.names[k]].data.root_state_w)[0]
    def open(self,k):
        d=self.drawer(k)
        h=d+[-.085,.0,.039]
        self.move(h+[-.08,0,.06],SIDE)
        self.move(h+[-.04,0,0],SIDE,.024)
        self.move(h,SIDE,.024)
        self.move(h,SIDE,0,n=20,hold=15)
        end=h.copy()
        end[0]=-.104
        for point in np.linspace(h,end,16)[1:]:
            self.move(point,SIDE,0,n=7,tol=.002,hold=1)
        self.move(end,SIDE,0,n=18,hold=15)
        print('opened',k,self.drawer(k),self.tip(),flush=True)
        self.move(end,SIDE,.021,hold=12)
        self.move(end+[-.055,0,.03],SIDE)
        if k:
            self.move([-.17,.15,.94],SIDE)
            self.move([-.13,.10,.97],DOWN)
    def pack(self,k,attempt=0):
        if k==0:
            # The stapler's crown is tall enough to pinch from above.
            s=self.tool(k)
            yaw=R.from_quat(s[[4,5,6,3]]).as_euler('zyx')[0]
            rot=R.from_rotvec([0,0,yaw])*DOWN
            p=s[:3]+[0,0,.018]
            self.move(p+[0,0,.15],rot)
            self.move(p,rot)
        else:
            self.move([-.10,-.07,.84],DOWN)
            def grasp_pose():
                s=self.tool(k)
                body=R.from_quat(s[[4,5,6,3]])
                long_axis=body.apply([0,1,0])
                yaw=np.arctan2(long_axis[1],long_axis[0])
                yaw=(yaw+np.deg2rad(120)) % np.pi-np.deg2rad(120)
                point=s[:3]+body.apply([-.004,[-.030,-.018,-.039][attempt%3],.005] if k==1 else [.001,-.025,.010])
                if k==1: point[2]=max(point[2]+.002,.561)
                return point,R.from_rotvec([0,0,yaw])*DOWN
            for height in ([.10,.030,0.] if k==1 else [.13,.055,.022,0.,0.]):
                p,rot=grasp_pose()
                self.move(p+[0,0,height],rot,.04 if k==1 else .036,n=22 if k==1 and height<=.030 else 60)
            print('grasp target and tip',p,self.tip(),self.tool(k),flush=True)
        grip=[0,.010,.012][k]
        if k:
            self.move(p,rot,.015 if k==1 else .022,n=6,hold=5)
        self.move(p,rot,grip,hold=7 if k==1 else 12,n=7 if k==1 else 22)
        if k:
            self.move(p+[0,0,.016],rot,grip)
        self.move(p+[0,0,.16],rot,grip)
        print('picked',k,self.tool(k)[:3],self.tip(),flush=True)
        if self.tool(k)[2]<p[2]+.07: return False
        return self.place(k,grip)
    def place(self,k,grip):
        if k: return self.lower_tool(k,grip)
        d=self.drawer(k)
        drop=d+[-.012,-.012,.045]
        self.move([-.18,-.04,drop[2]+.12],CROSS,grip)
        s=self.tool(k)
        axis=R.from_quat(s[[4,5,6,3]]).apply([1,0,0])
        correction=(np.arctan2(axis[0],axis[1])+np.pi/2)%np.pi-np.pi/2
        place=R.from_rotvec([0,0,correction])*CROSS
        self.move(drop+[0,0,.09],place,grip)
        offset=self.tip()-self.tool(k)[:3]
        if np.linalg.norm(offset)>.11:
            return False
        point=drop+offset
        self.move(point,place,grip)
        if np.linalg.norm(self.tool(k)[:3]-drop)>.030:
            print("placement tracking",self.tool(k)[:3],drop,flush=True)
        self.move(point,place,.029 if k else .04,hold=12)
        print('drop',self.tool(k)[:3],self.drawer(k),flush=True)
        self.move(point+[0,0,.12],place)
        return True
    def lower_tool(self,k,g):
        # Align the long edge while the tool is above the cabinet.
        theta=np.arctan2(*self.pose()[1].as_matrix()[:2,0][::-1])
        transport=R.from_euler('z',90 if theta>0 else -90,degrees=True)*DOWN
        self.move([-.09,-.18,.89],transport,g)
        self.move([-.070,-.035,.97],transport,g)
        s=self.tool(k)
        obj=R.from_quat(s[[4,5,6,3]])
        # Choose an alignment that preserves which side of the tool is uppermost.
        m=obj.as_matrix()
        sz=np.sign(m[2,2]) or 1
        sy=np.sign(m[1,1]) or 1
        desired=R.from_matrix(np.diag([sy*sz,sy,sz]))
        rel=obj.inv()*self.pose()[1]
        # A small roll keeps the handle rings inside the exposed width.
        lean=25 if k==1 else 12
        options=[R.from_euler('y',t,degrees=True)*desired*rel for t in [lean,-lean]]
        rot=max(options,key=lambda r:r.as_matrix()[0,2])
        self.move([-.042,.155,.970],rot,g)
        # Use feedback on the tool center and footprint at the release height.
        cloud=np.load(Path(__file__).with_name(self.names[k]+'.npy'))
        for _ in range(3):
            s=self.tool(k)
            disp=R.from_quat(s[[4,5,6,3]]).apply(cloud)
            lo,hi=disp.min(axis=0),disp.max(axis=0)
            d=self.drawer(k)
            xmin=d[0]-.060
            xmax=.020
            target=np.array([(xmin+xmax-lo[0]-hi[0])/2,.16-(lo[1]+hi[1])/2,
                             max(.918,d[2]+.09)-lo[2]])
            point=self.tip()+target-s[:3]
            print('ALIGN',k,lo.round(3),hi.round(3),s[:3].round(3),target,flush=True)
            self.move(point,rot,g,n=22)
        s=self.tool(k)
        point=self.tip()
        print('RELEASING',s[:7],point,rot.as_euler('xyz',degrees=True),flush=True)
        self.move(point,rot,min(.04,g+.013),n=9,hold=9)
        self.move(point,rot,.04,n=13,hold=13)
        self.move(point+[-.052,0,.05],rot,.04,n=24)
        print('DROP CHECK',self.scene.stowed(),self.drawer(k),self.tool(k),flush=True)
        return True
    def close(self,k):
        d=self.drawer(k)
        p=d+[-.086,0,.04]
        self.move(p+[-.13,0,.05],SIDE,0)
        self.move(p+[-.04,0,0],SIDE,0)
        end=p.copy()
        end[0]=.013
        for point in np.linspace(p,end,14):
            self.move(point,SIDE,0,n=7,tol=.002,hold=1)
        self.move(end,SIDE,0,n=16,hold=12)
        self.move([-.16,p[1],p[2]],SIDE,0)

def solve(env):
    a=Packer(env)
    for k in (1,2,0):
        for attempt in range(3):
            a.open(k)
            if a.drawer(k)[0]<.005:
                break
        if a.drawer(k)[0]>.025:
            continue
        for attempt in range(4):
            if a.pack(k,attempt): break
        for attempt in range(3):
            a.close(k)
            if bool(env.scene.success()[0]): return
            if a.drawer(k)[0]>.085: break
        print(k,a.scene.stowed(),a.scene.drawer_pos(),flush=True)
