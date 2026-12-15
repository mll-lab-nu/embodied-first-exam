import numpy as np
import torch
from scipy.spatial.transform import Rotation


def array(tensor):
    return tensor.detach().cpu().numpy().copy()


def pose(state):
    return state[:3], Rotation.from_quat(state[[4, 5, 6, 3]])


def limited(vector, limit):
    return vector * min(1., limit / max(np.linalg.norm(vector), 1e-12))


def solve(env):
    art = env.robot.articulation
    hand = art.body_names.index("panda_hand")
    card = env.scene.card
    slot, slot_r = pose(array(env.scene.case.data.root_state_w[0]))
    slot += slot_r.apply([-.01595, .0293, .0035])
    down = Rotation.from_euler('y', np.pi)
    pinch = np.array([0, 0, .1034])
    band = np.array([0, .0154, .1005])
    previous = np.zeros(6)
    bias = np.zeros(6)

    def move(name, target, finger, steps, tol, attached=False):
        nonlocal previous, bias
        settled = 0
        for k in range(steps):
            if env.scene.success().item():
                return True
            hp, hr = pose(array(art.data.body_state_w[0, hand]))
            cp, cr = pose(array(card.data.root_state_w[0]))
            if attached:
                gp, gr = target
                rotate = gr * cr.inv()
                ep = gp + rotate.apply(hp - cp) - hp
                er = rotate.as_rotvec()
            else:
                height = target
                gr = cr * down
                gp = cp + cr.apply(band) + [0, 0, height] - gr.apply(pinch)
                ep = gp - hp
                er = (gr * hr.inv()).as_rotvec()
            err = np.r_[ep, er]
            if k % 80 == 0:
                print(name, k, 'card', cp.round(5), 'err', err.round(4), 'bias', bias.round(4), flush=True)
            bias += np.r_[limited(ep, .015) * .10, limited(er, .09) * .14]
            bias = np.clip(bias, [-.14]*3+[-1.8]*3, [.14]*3+[1.8]*3)
            cmd = bias + np.r_[limited(ep*1.4, .050), limited(er*1.8, .40)]
            # Invert the controller's action filter for predictable pose feedback.
            action = (cmd - .8 * previous) / .2
            previous = cmd
            env.step(torch.tensor([np.r_[action[:3]/.02, action[3:]/.097, finger, finger].tolist()], dtype=torch.float32))
            if name == 'close' and env.scene.grasp_held.any().item():
                return True
            if np.linalg.norm(ep) < tol and np.linalg.norm(er) < (.009 if attached else .026):
                settled += 1
                if settled >= 7 and name != 'close':
                    return True
            else:
                settled = 0
        return False

    move('approach', .065, .04, 180, .004)
    move('pick', 0, .04, 150, .0015)
    move('close', 0, .008, 150, .0015)
    cp, _ = pose(array(card.data.root_state_w[0]))
    for name, goal, tol in [
        ('lift', [*cp[:2], .278], .004),
        ('cross', slot + [-.025, 0, .245], .004),
        ('lower', slot + [-.025, 0, .018], .002),
        ('slide', slot + [0, 0, .018], .0006),
        ('press', slot + [0, 0, -.001], .0003),
    ]:
        move(name, (np.asarray(goal), slot_r), .008, 260, tol, True)
        if env.scene.success().item():
            return
