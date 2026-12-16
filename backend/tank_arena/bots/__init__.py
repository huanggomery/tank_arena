from .baseline_master import MasterBot
from .baseline_novice import NoviceBot
from .ffa import NovaBot, ZenithBot

BUILTIN_BOTS = {
    "baseline_novice": NoviceBot,
    "baseline_master": MasterBot,
    "baseline_nova": NovaBot,
    "baseline_zenith": ZenithBot,
}

__all__ = [
    "BUILTIN_BOTS",
    "MasterBot",
    "NoviceBot",
    "NovaBot",
    "ZenithBot",
]
