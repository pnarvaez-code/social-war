"""
Builds the game client that renders with the best quality (assets_hd/flash/).

The original client sets stage.quality to "medium" when it starts, and again at
every click. This changes just that, the original file is not modified:

 - Base.init:      stage.quality = "medium"   ->  "best"
 - Base.mouseUsed: if (quality != "MEDIUM")   ->  if (quality == "MEDIUM")

    python tools/patch_quality.py
"""
import os
import struct
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = os.path.join("flash", "Basesec_1.5.4.swf")
DO_ABC = 82

def replace_once(data, old, new):
    assert data.count(old) == 1, f"expected once, found {data.count(old)} times: {old}"
    return data.replace(old, new)

def patch_abc(abc):
    # String constant: length + text
    abc = replace_once(abc, b"\x06medium", b"\x04best")
    # pushstring "MEDIUM" (constant 10384); equals; not; iffalse +18  ->  iftrue +18
    return replace_once(abc, b"\x2c\x90\x51\xab\x96\x12\x12\x00\x00", b"\x2c\x90\x51\xab\x96\x11\x12\x00\x00")

def patch(swf):
    assert swf[:3] == b"CWS"
    body = zlib.decompress(swf[8:])
    o = (5 + (body[0] >> 3) * 4 + 7) // 8 + 4
    out = [body[:o]]
    patched = 0
    while o < len(body):
        header = struct.unpack_from("<H", body, o)[0]
        start, code, size = o + 2, header >> 6, header & 63
        if size == 63:
            size = struct.unpack_from("<I", body, start)[0]
            start += 4
        if code == DO_ABC:
            abc = patch_abc(body[start:start + size])
            out.append(struct.pack("<HI", (code << 6) | 63, len(abc)) + abc)
            patched += 1
        else:
            out.append(body[o:start + size])
        o = start + size
    assert patched == 1
    body = b"".join(out)
    return b"CWS" + swf[3:4] + struct.pack("<I", len(body) + 8) + zlib.compress(body, 9)

if __name__ == "__main__":
    with open(os.path.join(ROOT, "assets", NAME), "rb") as f:
        result = patch(f.read())
    dst = os.path.join(ROOT, "assets_hd", NAME)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        f.write(result)
    print("Written", dst, len(result))
