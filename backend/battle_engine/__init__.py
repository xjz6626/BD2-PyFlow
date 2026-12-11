"""Deterministic battle calculations ported from the installed client.

PvpBattle executes the supported ordinary PvP subset and fails explicitly on
unported mechanisms. One full current match has been calculated and settled;
this is not a claim of exhaustive support for every possible PvP skill.
"""
from .random import BattleRandom

__all__ = ['BattleRandom']
