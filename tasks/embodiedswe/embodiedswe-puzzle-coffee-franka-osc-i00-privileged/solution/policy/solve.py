import numpy as np
import torch
from scipy.spatial.transform import Rotation as R


def vec(t):
    return t.detach().cpu().numpy().copy()


def limit(v, maximum):
    return v * min(1., maximum / max(1e-9, np.linalg.norm(v)))


class Service:
    def __init__(self, env):
        self.env = env
        self.scene = env.scene
        self.arm = env.robot.articulation
        self.hand = list(self.arm.body_names).index("panda_hand")
        self.down = R.from_euler('x', 180, degrees=True)
        self.orientation = self.down
        self.prev = np.zeros(6)
        self.gap = .04

    def obj(self, name):
        return vec(getattr(self.scene, name).data.root_pos_w[0])

    def pose(self):
        h = self.hand
        pos = vec(self.arm.data.body_pos_w[0, h])
        q = vec(self.arm.data.body_quat_w[0, h])
        rot = R.from_quat(q[[1, 2, 3, 0]])
        return pos + rot.apply([0, 0, .1034]), rot

    def move(self, target, n=72, tol=.003, until=None, track=None):
        target = np.array(target)
        for i in range(n):
            pinch, rot = self.pose()
            err = target - (pinch if track is None else self.obj(track))
            angle = (self.orientation * rot.inv()).as_rotvec()
            if until is not None and until():
                break
            if until is None and i > 3 and np.linalg.norm(err) < tol and np.linalg.norm(angle) < .065:
                break
            shift = rot.apply([0, 0, .1034]) - self.orientation.apply([0, 0, .1034])
            delta = np.r_[limit(1.65 * err + (.5*shift if track is None else 0), .095)/.02, limit(2.5*angle, .48)/.097]
            action = np.r_[(delta - .8*self.prev)/.2, self.gap, self.gap]
            self.prev = delta
            self.env.step(torch.tensor(action, dtype=torch.float32).reshape(1, 8))
        print('move', target.round(3), 'result', (self.pose()[0] if track is None else self.obj(track)).round(3), 'steps',i, flush=True)

    def held(self, idx):
        return bool(self.scene.grasp_held[0,idx])

    def grip(self, name, offset, idx, gap):
        self.gap = .04
        loc = self.obj(name) + offset
        self.move(loc + [0,0,.08])
        self.move(loc)
        self.gap = gap
        self.move(loc, 35, until=lambda:self.held(idx))
        if not self.held(idx):
            raise RuntimeError('grasp failed ' + name)

    def release(self, name, idx):
        loc = self.pose()[0]
        self.gap = .04
        self.move(loc, 16, until=lambda:not self.held(idx))
        self.move(loc, 5, tol=0)

    def slide(self, opening):
        offset = np.array([-.006,-.222,.408])
        self.grip('cover',offset,0,.0055)
        pos = self.pose()[0]
        pos[1] = -.222 if opening else -.103
        self.move(pos, n=75)
        self.release('cover',0)
        self.move(self.pose()[0]+[0,0,.09])

    def run(self):
        self.slide(True)
        self.orientation=R.from_euler('z',90,degrees=True)*self.down
        self.move([.27,-.25,1.02])
        print('open',self.obj('cover'),flush=True)
        self.grip('pod',[.007,0,.003],1,.009)
        self.move([.32,-.17,1.04],track='pod')
        self.move([-.007,.025,1.026],track='pod')
        self.move([-.007,.025,.974],track='pod')
        self.release('pod',1)
        self.move([-.007,.025,1.035])
        print('pocket',self.obj('pod'),self.obj('cover'),flush=True)
        self.orientation=self.down
        if not bool(self.scene.pod_seated()):
            self.slide(True)
            if not bool(self.scene.pod_seated()):
                self.grip('pod',[.006,0,.004],1,.009)
                self.move([-.007,.022,1.00],track='pod')
                self.move([-.007,.022,.96],track='pod')
                self.release('pod',1)
                self.move([-.007,.022,1.03])
        self.finish_service()

    def finish_service(self):
        self.slide(False)
        self.orientation=R.from_euler('x',42,degrees=True)*self.down
        self.move([.23,-.18,1.01])
        self.grip('cup',[0,-.042,.027],2,.005)
        self.move([.24,-.20,.71],track='cup',n=30)
        self.move([-.006,-.205,.70],track='cup',n=35)
        self.move([-.006,-.102,.671],track='cup')
        self.release('cup',2)
        self.move(self.pose()[0]+[0,-.085,.05])
        self.move([.27,-.18,.77])
        self.orientation=self.down
        self.move([.26,-.16,1.035])
        self.move([0,-.045,1.036])
        self.gap=.0025
        self.orientation=R.from_euler('x',28,degrees=True)*self.down
        for _ in range(3):
            self.move([-.0304,.1744,.995])
            self.move([-.0304,.1744,.942],n=30,until=lambda:bool(self.scene.running()))
            self.move([-.0304,.172,.982],n=15)
            self.move([0,.09,1.03],n=85,until=lambda:bool(self.scene.filled()))
            if bool(self.scene.filled()):
                break
        if not bool(self.scene.filled()):
            raise RuntimeError('brew failed')
        self.orientation=self.down
        self.move([.25,-.16,1.035])
        self.orientation=R.from_euler('x',42,degrees=True)*self.down
        self.gap=.04
        self.move([.27,-.18,.77])
        self.move([-.004,-.232,.736])
        self.grip('cup',[0,-.052,.039],2,.006)
        self.move([-.006,-.205,.695],track='cup',n=35)
        self.move([.24,-.20,.71],track='cup',n=30)
        self.move([.33,-.13,.613],track='cup')
        self.release('cup',2)
        self.move(self.pose()[0]+[0,0,.10])
        self.move(self.pose()[0],24,until=lambda:bool(self.scene.success()))


def solve(env):
    Service(env).run()
