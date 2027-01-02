"""
Makes the animations of units, buildings and effects faster to draw, without changing the files.

The robots and the dragons have hundreds of glows and blurs. Each one is drawn apart, several times, in
every frame: a battle with forty of them stopped the graphics of most computers.

Some also have parts that mix with what is behind in a special way (overlay, multiply...). For each of those Ruffle
draws the whole screen again. Mixed in the normal way they look almost the same.
"""
import functools
import struct
import zlib

DEFINE_SPRITE, PLACE_OBJECT_3 = 39, 70
SIZES = {0: 23, 1: 9, 2: 15, 3: 27, 6: 80} # Drop shadow, blur, glow, bevel and color matrix
GRADIENTS, CONVOLUTION = (4, 7), 5
GLOW, GLOW_FLAGS = 2, 14
NORMAL = 1

def _bits(data, at, end):
    end = min(end, len(data))
    return int.from_bytes(data[at:end], "big"), (end - at) * 8

def _skip_matrix(data, at):
    value, left = _bits(data, at, at + 32)
    size = left
    for pair in range(3): # Scale, rotation and translation, which is always there
        if pair < 2:
            left -= 1
            if not value >> left & 1:
                continue
        left -= 5
        left -= 2 * (value >> left & 31)
    return at + (size - left + 7) // 8

def _skip_colors(data, at):
    value, size = _bits(data, at, at + 4)
    terms = (value >> size - 1 & 1) + (value >> size - 2 & 1)
    return at + (6 + 4 * terms * (value >> size - 6 & 15) + 7) // 8

def _needed(kind, filter_):
    "Those that change the colors, or that only leave the glow and not what glows"
    return kind not in (0, 1, GLOW) or kind == GLOW and filter_[GLOW_FLAGS] & 0x60 != 0x20

def _place(data, glows):
    "PlaceObject3 without special ways to mix and, unless the glows are wanted, without the filters that are not needed"
    flags, more = data[0], data[1]
    if not more & 3:
        return data
    at = 4
    if more & 8:
        at = data.index(b"\0", at) + 1
    if flags & 2:
        at += 2
    if flags & 4:
        at = _skip_matrix(data, at)
    if flags & 8:
        at = _skip_colors(data, at)
    if flags & 16:
        at += 2
    if flags & 32:
        at = data.index(b"\0", at) + 1
    if flags & 64:
        at += 2
    begin, kept = at, []
    if more & 1:
        at += 1
    for _ in range(data[begin] if more & 1 else 0):
        kind, start = data[at], at + 1
        if kind in GRADIENTS:
            size = 1 + 5 * data[start] + 19
        elif kind == CONVOLUTION:
            size = 2 + 8 + 4 * data[start] * data[start + 1] + 5
        else:
            size = SIZES[kind]
        at = start + size
        if glows or _needed(kind, data[start:at]):
            kept.append(data[start - 1:at])
    filters = bytes([len(kept)]) + b"".join(kept) if kept else b""
    rest = data[at:]
    if more & 2:
        rest = bytes([NORMAL]) + rest[1:]
    return bytes([flags, more if kept else more & ~1]) + data[2:begin] + filters + rest

def _tags(data, at, glows):
    out = [data[:at]]
    while at < len(data):
        start, head = at, struct.unpack_from("<H", data, at)[0]
        code, size = head >> 6, head & 63
        at += 2
        if size == 63:
            size = struct.unpack_from("<I", data, at)[0]
            at += 4
        body, at = data[at:at + size], at + size
        new = _tags(body, 4, glows) if code == DEFINE_SPRITE else _place(body, glows) if code == PLACE_OBJECT_3 else body
        if new == body:
            out.append(data[start:at])
        else:
            out.append(struct.pack("<HI", code << 6 | 63, len(new)) + new)
        if code == 0:
            break
    return b"".join(out)

def simplify(swf: bytes, glows: bool = False) -> bytes:
    body = zlib.decompress(swf[8:]) if swf[:1] == b"C" else swf[8:]
    header = ((body[0] >> 3) * 4 + 5 + 7) // 8 + 4 # The size of the picture, the speed and how many frames
    new = _tags(body, header, glows)
    if new == body:
        return swf
    return b"CWS" + swf[3:4] + struct.pack("<I", len(new) + 8) + zlib.compress(new, 1)

@functools.lru_cache(maxsize=64)
def simplified_file(path: str, modified: float, glows: bool = False) -> bytes:
    with open(path, "rb") as f:
        return simplify(f.read(), glows)
