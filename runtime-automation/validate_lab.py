#!/usr/bin/env python3
"""Red/green validator for the agent-authority showroom lab.

Exit 0 + {"state": "green"} when the lab environment is complete:
gate deployed, policy loaded, a T0 agent refused with its ceiling,
an agent promoted by verified outcomes, and an unverified outcome
revoking instantly. Any failure is state red with a reason.

Run from the terminal tab: python3 runtime-automation/validate_lab.py
"""

import json
import os
import subprocess
import sys
import urllib.request

NAMESPACE = os.environ.get("PROJECT_NAME", "agent-authority")
GATE = f"http://agent-authority.{NAMESPACE}.svc:8080"
AGENT = "validator-agent"


def oc(*args):
    result = subprocess.run(["oc", *args], capture_output=True, text=True)
    return result.returncode == 0, (result.stdout or result.stderr).strip()


def post(path, payload):
    req = urllib.request.Request(
        GATE + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def main():
    checks = []

    def check(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        return ok

    ok, out = oc("-n", NAMESPACE, "rollout", "status", "deploy/agent-authority")
    check("gate-deployed", ok and "successfully" in out, out[:120])

    ok, out = oc("-n", NAMESPACE, "get", "configmap", "agent-authority-config")
    check("policy-configmap", ok, out[:120])

    # healthz: policy loaded, HITL mode named
    try:
        with urllib.request.urlopen(GATE + "/healthz", timeout=5) as resp:
            health = json.loads(resp.read())
        check("healthz", health.get("status") == "ok"
              and "T0" in health.get("tiers", []), json.dumps(health))
    except Exception as exc:  # noqa: BLE001
        check("healthz", False, str(exc))
        return finish(checks)

    # probation: a fresh agent is refused with ceiling 0
    code, body = post("/api/v1/actions",
                      {"agent_id": AGENT, "action_id": "restart-pod", "cost": 5})
    check("t0-refused", code == 403 and body.get("ceiling") == 0
          and body.get("allowed") is False, json.dumps(body))

    # earn: three verified outcomes promote to T1, ceiling unlocks 25
    for i in range(3):
        code, body = post("/api/v1/outcomes",
                          {"agent_id": AGENT, "action_id": f"op-{i}",
                           "verified": True})
    check("earned-t1", code == 200 and body.get("tier") == "T1",
          json.dumps(body))

    code, body = post("/api/v1/actions",
                      {"agent_id": AGENT, "action_id": "restart-pod", "cost": 25})
    check("ceiling-unlocked", code == 200 and body.get("allowed") is True,
          json.dumps(body))

    # revoke: one unverified outcome demotes immediately
    code, body = post("/api/v1/outcomes",
                      {"agent_id": AGENT, "action_id": "op-bad", "verified": False})
    check("revoked-instantly", code == 200 and body.get("demoted") is True
          and body.get("tier") == "T0", json.dumps(body))

    code, body = post("/api/v1/actions",
                      {"agent_id": AGENT, "action_id": "restart-pod", "cost": 25})
    check("ceiling-relocked", code == 403, json.dumps(body))

    return finish(checks)


def finish(checks):
    state = "green" if all(c["ok"] for c in checks) else "red"
    print(json.dumps({"state": state, "checks": checks}, indent=2))
    return 0 if state == "green" else 1


if __name__ == "__main__":
    sys.exit(main())
