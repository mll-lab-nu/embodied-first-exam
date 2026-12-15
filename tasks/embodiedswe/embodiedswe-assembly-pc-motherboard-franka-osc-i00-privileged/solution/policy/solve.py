import numpy as np
import torch
from scipy.spatial.transform import Rotation as R

Z = np.array([0., 0., 1.])
DOWN = R.from_rotvec([np.pi, 0., 0.])


def array(t):
    return t.detach().cpu().numpy().copy()


def rotation(q):
    return R.from_quat(np.roll(q, -1))


def limited(v, maximum):
    return v * min(1., maximum / max(1e-10, np.linalg.norm(v)))


class Driver:
    def __init__(self, env):
        self.env = env
        self.scene = env.scene
        self.art = env.robot.articulation
        self.hand = self.art.body_names.index('panda_hand')
        self.data = self.art.data
        self.keydata = self.scene.key.data
        self.prev = np.zeros(6)
        self.finger = .04
        self.steps = 0
        self.bias = np.zeros(3)
        self.rot_bias = np.zeros(3)

    def handpose(self):
        state = array(self.data.body_state_w[0, self.hand, :7])
        return state[:3], rotation(state[3:])

    def keypose(self):
        state = array(self.keydata.root_state_w[0, :7])
        return state[:3], rotation(state[3:])

    def action(self, dp, dr):
        delta = np.r_[limited(dp, .14)/.02, limited(dr, 1.4)/.097]
        command = (delta - .8*self.prev)/.2
        self.prev = delta
        a = np.r_[command, self.finger, self.finger]
        self.env.step(torch.tensor(a, dtype=torch.float32).reshape(1,8))
        self.steps += 1

    def pickup(self):
        for attempt in range(4):
            self.finger = .04
            for h, count in [(0.07,28), (0.,22), (0.,20)]:
                if count == 20:
                    self.finger = 0.
                for _ in range(count):
                    p,r = self.handpose()
                    k,s = self.keypose()
                    goal = k+s.apply([.017,0,.210])+Z*h
                    orient = s*DOWN
                    target = goal-orient.apply(Z*.1034)
                    self.action(2.6*(target-p), 3*(orient*r.inv()).as_rotvec())
                    if self.finger == 0 and self.scene.grasp_held.item():
                        return
        raise RuntimeError("Unable to grasp key")

    def move_key(self, pos, yaw, omega=0., alpha=0.):
        p, _ = self.handpose()
        k,s = self.keypose()
        desired = R.from_rotvec(Z*yaw)
        err = (desired*s.inv()).as_rotvec()
        # Desired wrist trajectory around the axis of the key.
        arm = (desired*s.inv()).apply(p-k)
        wrist_error = pos + arm - p
        error = pos-k
        if abs(omega)<.2 and np.linalg.norm(error)<.012:
            self.bias = np.clip(self.bias + .25*error, -.012, .012)
            self.rot_bias[:2] = np.clip(self.rot_bias[:2]+.4*err[:2],-.12,.12)
        if np.linalg.norm(error)>.035:
            self.bias *= .7
        tang = np.cross(Z,arm)
        acc = alpha*tang + omega**2*np.cross(Z,tang)
        dr = 3.*err + self.rot_bias + Z*(.365*omega + .033*alpha)
        dp = 1.6*wrist_error + .5*error + self.bias + .20*omega*tang + .01*acc
        self.action(dp, dr)
        return k, np.arctan2(s.as_matrix()[1,0],s.as_matrix()[0,0])

    def swing(self, pos, begin, end):
        # Smoothly accelerate the wrist up to its speed limit, then brake
        # into the next hex orientation.
        ramp = 3
        n = max(1, int(np.ceil(abs(end-begin)/.172)))+ramp
        last = 0.
        theta = begin
        for j in range(n):
            inc = (end-begin)/(n-ramp)*min(1.,(j+.5)/ramp,(n-j-.5)/ramp)
            speed = inc*15
            self.move_key(pos,theta+.5*inc,speed,(speed-last)*15)
            theta += inc
            last = speed

    def drive(self,i):
        bolt = self.scene.bolts[i].data
        base = array(bolt.root_pos_w[0])
        axis = np.arctan2(base[1],base[0]-.07)
        turn = self.scene.screw_turn[0,i].item()
        k,s = self.keypose()
        y = np.arctan2(s.as_matrix()[1,0],s.as_matrix()[0,0])
        # Clear the case wall on the way in from the stand.
        height = .275 if k[1] < -.19 else max(.085, k[2])
        for _ in range(20):
            kp,_ = self.move_key(np.r_[k[:2],height], y)
            if abs(kp[2]-height)<.003:
                break
        for cycle in range(32):
            base = array(bolt.root_pos_w[0])
            pitch = np.pi/3
            yaw0 = round((axis+2.25+turn)/pitch)*pitch-turn
            safe = base+Z*.0255
            if cycle==0:
                safe[2]=height
            k,s = self.keypose()
            y = np.arctan2(s.as_matrix()[1,0],s.as_matrix()[0,0])
            y = axis+(y-axis+np.pi)%(2*np.pi)-np.pi
            stroke = 4.19
            if cycle:
                # Measure available wrist travel at this hole and choose a
                # matching hex orientation near the start of its range.
                j7 = self.data.joint_pos[0,6].item()
                upper = y+j7+2.72
                lower = y+j7-2.71
                yaw0 = np.floor((upper+turn)/pitch)*pitch-turn
                stroke = min(yaw0-lower,5.1)
                for _ in range(6):
                    kp,_ = self.move_key(safe,y)
                    if kp[2] > base[2]+.023:
                        break
            self.swing(safe,y,yaw0)
            target = base+Z*.0245
            if cycle==0:
                for _ in range(35):
                    kp,actual = self.move_key(target,yaw0)
                    if np.linalg.norm(kp-target)<.0007:
                        break
            # Only lower when centered. If the tip rests on the head rim,
            # unload it so that the lateral servo can finish aligning.
            inserted = False
            for retry in range(3):
                for _ in range(26):
                    kp,actual = self.move_key(target,yaw0)
                    if np.linalg.norm(kp[:2]-base[:2])<.00045 and abs(kp[2]-target[2])<.0012 and abs(np.sin(actual-yaw0))<.025:
                        break
                for _ in range(6):
                    kp,actual = self.move_key(base+Z*.0188,yaw0)
                    if kp[2]<base[2]+.02015 and np.linalg.norm(kp[:2]-base[:2])<.001:
                        inserted=True
                        break
                if inserted:
                    break
            target = base+Z*.0176
            yaw=yaw0-min(stroke, max(.5, 31.42-turn+.21))
            self.swing(target,yaw0,yaw)
            for _ in range(3):
                kp,actual=self.move_key(target,yaw)
            turn=self.scene.screw_turn[0,i].item()
            print("bolt",i,"cycle",cycle,"rad",round(turn,2),"tip",np.round(kp-base,4),"yaw",round(actual,2),"goal",round(yaw,2),"steps",self.steps,flush=True)
            if self.scene.seated()[0,i].item():
                return


def solve(env):
    driver = Driver(env)
    driver.pickup()
    for i in [1,0,3,4,5,6,2]:
        driver.drive(i)
    print("Success", env.scene.success().item(),flush=True)
