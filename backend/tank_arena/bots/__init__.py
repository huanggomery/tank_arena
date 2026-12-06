from .baseline_expert import ExpertBot
from .baseline_master import MasterBot
from .baseline_novice import NoviceBot

BUILTIN_BOTS = {
    "baseline_novice": NoviceBot,
    "baseline_expert": ExpertBot,
    "baseline_master": MasterBot,
}

__all__ = [
    "BUILTIN_BOTS",
    "ExpertBot",
    "MasterBot",
    "NoviceBot",
]
