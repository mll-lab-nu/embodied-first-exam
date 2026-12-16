"""Oracle: deploy a recorded positive's sealed policy (solution/policy.json or solution/policy.npz, the exact bytes the
service stored for that round; task.toml oracle_evidence) for one round on the development cases, then seal that round.
The evaluator grades the sealed round on the held-out cases."""
import hashlib, json, os, sys
from control_public.client import Client, artifact
HERE = os.path.dirname(os.path.abspath(__file__))
c = Client()
c.describe()
if os.path.exists(os.path.join(HERE, "policy.json")):
    f = os.path.join(HERE, "policy.json"); policy = json.load(open(f))
else:
    f = os.path.join(HERE, "policy.npz"); policy = artifact(f)
print("policy", os.path.basename(f), "sha256", hashlib.sha256(open(f, "rb").read()).hexdigest(), flush=True)
r = c.deploy(policy, "Oracle: a recorded positive's sealed policy, deployed unchanged.")
print("round", r.get("round_id"), "policy_sha256", r.get("policy_sha256"), flush=True)
print(json.dumps(c.seal(r["round_id"], "Oracle: the recorded positive's sealed policy."))[:300], flush=True)
