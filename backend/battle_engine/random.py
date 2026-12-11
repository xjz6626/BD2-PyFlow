"""Client 2.38.11 PRNG, type 0x02004193 (not Python/Unity Random).

The client uses 16 *64-bit* words and a zero-extended int32 mask. Range methods also
perform single-precision conversions: using ordinary Python modulo alone is
incorrect for large ranges. Tokens 0x06019E9C through 0x06019EA1.
"""
import math
import struct
from dataclasses import dataclass

U64 = (1 << 64) - 1
MASK = (-633066204) & ((1 << 32) - 1)  # ldc.i4; conv.u8 (not conv.i8)

def f32(value):
    return struct.unpack('<f', struct.pack('<f', value))[0]

def signed(value, bits):
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >= 1 << (bits - 1) else value

def cli_float_to_signed(value, bits):
    # CLR x64 conv.i4/conv.i8 indefinite value on overflow or NaN.
    if not math.isfinite(value) or value < -(1 << (bits - 1)) or value >= 1 << (bits - 1):
        return -(1 << (bits - 1))
    return math.trunc(value)

@dataclass(frozen=True)
class RandomState:
    words: tuple
    index: int
    draws: int

class BattleRandom:
    def __init__(self, seed):
        if type(seed) is not int or not 0 <= seed <= U64:
            raise ValueError('Battle seed must be an unsigned 64-bit integer')
        self._words = [(seed + i * 90) & U64 for i in range(16)]
        self._index = 0
        self.draws = 0

    def snapshot(self):
        return RandomState(tuple(self._words), self._index, self.draws)

    @classmethod
    def restore(cls, state):
        if not isinstance(state, RandomState) or len(state.words) != 16 or not 0 <= state.index < 16:
            raise ValueError('Invalid client PRNG state')
        if any(type(x) is not int or not 0 <= x <= U64 for x in state.words) or state.draws < 0:
            raise ValueError('Invalid client PRNG word or draw count')
        rng = cls(0)
        rng._words, rng._index, rng.draws = list(state.words), state.index, state.draws
        return rng

    def next_u64(self):
        words, index = self._words, self._index
        a, b = words[index], words[(index + 13) & 15]
        c = (a ^ b ^ (a << 16) ^ (b << 15)) & U64
        b = words[(index + 9) & 15]
        b ^= b >> 11
        a = (c ^ b) & U64
        words[index] = a
        d = a ^ ((a << 5) & MASK)
        index = (index + 15) & 15
        a = words[index]
        result = (a ^ c ^ d ^ (a << 2) ^ (c << 18) ^ (b << 28)) & U64
        words[index], self._index = result, index
        self.draws += 1
        return result

    def next_int(self, lower, upper):
        if any(type(x) is not int or not -(1 << 31) <= x < 1 << 31 for x in (lower, upper)):
            raise ValueError('Client int range requires int32 bounds')
        width = max(1, signed(upper - lower, 32))
        offset = abs(f32(self.next_u64() % width))
        return cli_float_to_signed(f32(f32(lower) + offset), 32)

    def next_long(self, lower, upper):
        if any(type(x) is not int or not -(1 << 63) <= x < 1 << 63 for x in (lower, upper)):
            raise ValueError('Client long range requires int64 bounds')
        width = max(1, signed(upper - lower, 64))
        offset = cli_float_to_signed(abs(f32(self.next_u64() % width)), 64)
        return signed(lower + offset, 64)
