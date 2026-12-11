"""The client's numeric rules; integer damage uses truncation, not round().

0x06019C31 scales a System.Decimal converted from double, truncates it, then
rescales. 0x0600108E separately uses Math.Round(..., 4), ties-to-even.
"""
import math
import struct

def decimal_from_double(value):
    """Return the 96-bit coefficient/scale of System.Decimal(double).

    Scale selection uses the binary exponent and the runtime's 15-digit
    conversion, rather than formatting as decimal text.
    """
    exponent = ((struct.unpack('<Q', struct.pack('<d', value))[0] >> 52) & 0x7ff) - 1022
    if exponent < -94:
        return 0, 0
    if exponent > 96:
        raise OverflowError('Client decimal conversion overflow')
    power = 14 - ((exponent * 19728) >> 16)
    number = abs(value)
    if power >= 0:
        power = min(power, 28)
        number *= 10.0 ** power
    elif power != -1 or number >= 1e15:
        number /= 10.0 ** (-power)
    else:
        power = 0
    if number < 1e14 and power < 28:
        number *= 10.0
        power += 1
    coefficient = round(number)
    if power < 0:
        coefficient *= 10 ** (-power)
        power = 0
    if coefficient >= 1 << 96:
        raise OverflowError('Client decimal conversion overflow')
    return (-coefficient if value < 0 else coefficient), power

def decimal_to_double(coefficient, scale):
    absolute = abs(coefficient)
    number = float(absolute & ((1 << 64) - 1)) + float(absolute >> 64) * 18446744073709551616.0
    number /= 10.0 ** scale
    return -number if coefficient < 0 else number

def client_truncate(value, digits=2):
    value = float(value)
    if type(digits) is not int or not 0 <= digits <= 6:
        raise ValueError('The current client has exactly seven decimal scaling entries')
    if value == 0 or math.isnan(value):
        return 0.0
    if not math.isfinite(value) or abs(value) > 79228162514264337593543950335:
        raise OverflowError('Client decimal conversion overflow')
    coefficient, scale = decimal_from_double(value)
    if digits >= scale:
        integer = coefficient * 10 ** (digits - scale)
    else:
        integer = abs(coefficient) // 10 ** (scale - digits)
        if coefficient < 0:
            integer = -integer
    return decimal_to_double(integer, digits)

def client_round(value, digits=4):
    if type(digits) is not int or not 0 <= digits <= 15:
        raise ValueError('Math.Round accepts 0..15 digits')
    if not math.isfinite(value) or abs(value) >= 1e16:
        return value
    scale = 10.0 ** digits
    return float(round(value * scale)) / scale
