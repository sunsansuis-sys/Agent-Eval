"""Use the guard even for legacy evidence with an older engine snapshot."""
from importlib.util import module_from_spec, spec_from_file_location
from .db import ROOT

spec = spec_from_file_location("_checked_judge", ROOT/"agent_eval/src/agent_eval/graders/checked.py")
module = module_from_spec(spec)
spec.loader.exec_module(module)
CheckedJudge = module.CheckedJudge

