"""CRC-16 variants (bitwise implementation, table cached per algorithm)."""

# name: (poly, init, reflect_in, reflect_out, xor_out)
ALGORITHMS = {
    "ccitt-false": (0x1021, 0xFFFF, False, False, 0x0000),
    "xmodem": (0x1021, 0x0000, False, False, 0x0000),
    "arc": (0x8005, 0x0000, True, True, 0x0000),
    "modbus": (0x8005, 0xFFFF, True, True, 0x0000),
}
DEFAULT_ALGORITHM = "ccitt-false"

_tables = {}


def _reflect(value, width):
    out = 0
    for _ in range(width):
        out = (out << 1) | (value & 1)
        value >>= 1
    return out


def _table(name):
    if name not in _tables:
        poly, _init, refin, _refout, _xor = ALGORITHMS[name]
        table = []
        for byte in range(256):
            if refin:
                crc = byte
                rpoly = _reflect(poly, 16)
                for _ in range(8):
                    crc = (crc >> 1) ^ rpoly if crc & 1 else crc >> 1
            else:
                crc = byte << 8
                for _ in range(8):
                    crc = ((crc << 1) ^ poly) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
            table.append(crc)
        _tables[name] = table
    return _tables[name]


def crc16(data, algorithm=DEFAULT_ALGORITHM):
    """Return the CRC-16 of ``data`` (bytes) for the named algorithm."""
    if algorithm not in ALGORITHMS:
        raise ValueError("unknown CRC algorithm %r (known: %s)" % (algorithm, ", ".join(sorted(ALGORITHMS))))
    _poly, init, refin, refout, xor = ALGORITHMS[algorithm]
    table = _table(algorithm)
    crc = init
    if refin:
        for b in data:
            crc = (crc >> 8) ^ table[(crc ^ b) & 0xFF]
    else:
        for b in data:
            crc = ((crc << 8) & 0xFFFF) ^ table[((crc >> 8) ^ b) & 0xFF]
    if refin != refout:
        crc = _reflect(crc, 16)
    return crc ^ xor
