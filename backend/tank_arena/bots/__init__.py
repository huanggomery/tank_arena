from .baseline_bounce import BounceBot
from .baseline_greedy import GreedyBot
from .baseline_random import RandomBot

BUILTIN_BOTS = {
    "baseline_random": RandomBot,
    "baseline_greedy": GreedyBot,
    "baseline_bounce": BounceBot,
}

__all__ = [
    "BUILTIN_BOTS",
    "BounceBot",
    "GreedyBot",
    "RandomBot",
]
