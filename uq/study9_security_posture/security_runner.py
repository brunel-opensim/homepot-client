"""EasyVVUQ runner for Study 9 (security posture sensitivity).

EasyVVUQ runs this script once per sample, in a working directory that holds
``input.json`` (written from ``security_runner.template``). The script runs the
sampled settings over the scenario's fixed fleet with the real detector and
level rules (see ``security_model.py``) and writes every QoI to
``output.json``.
"""

import json
import os
import sys

_HOMEPOT_PATH = os.environ.get(
    "HOMEPOT_PATH", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
)
if _HOMEPOT_PATH not in sys.path:
    sys.path.insert(0, _HOMEPOT_PATH)

from uq.study9_security_posture.security_model import (  # noqa: E402
    PARAM_ORDER,
    evaluate,
)

with open("input.json") as fh:
    params = json.load(fh)

params.pop("outfile", None)
scenario = str(params.pop("scenario"))
missing = [p for p in PARAM_ORDER if p not in params]
if missing:
    raise SystemExit(f"input.json is missing parameters: {missing}")

qois = evaluate(scenario, params)

with open("output.json", "w") as fh:
    json.dump(qois, fh)

print(
    f"{scenario}: missed_live={qois['missed_rate_live']:.3f} "
    f"alarm_ok_live={qois['alarm_rate_controls_ok_live']:.3f} "
    f"minutes_live={qois['mean_minutes_to_alarm_live']:.1f}"
)
