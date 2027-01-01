"""
Builds the game client used by the page (assets_hd/flash/) from the original one, which is not modified.

 - Best quality. The original sets stage.quality to "medium" when it starts, and again at every click:
     Base.init:      stage.quality = "medium"   ->  "best"
     Base.mouseUsed: if (quality != "MEDIUM")   ->  if (quality == "MEDIUM")

 - Zoom towards the mouse. The original zooms in big steps and always towards the center of the screen.
     Base.zoomMap is written again (see ZOOM_MAP). client/play.js calls it, little by little.

    python tools/patch_client.py
"""
import hashlib
import os
import struct
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = os.path.join("flash", "Basesec_1.5.4.swf")
DO_ABC = 82

def replace_once(data, old, new):
    assert data.count(old) == 1, f"expected once, found {data.count(old)} times: {old}"
    return data.replace(old, new)

def u30(value):
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    return bytes(out) + bytes([value])

def assemble(lines, names):
    "A tiny ActionScript assembler. Jumps are only forwards, to a label"
    plain = {"this": 0xd0, "arg": 0xd1, "pushscope": 0x30, "return": 0x47, "returnvalue": 0x48, "istype": 0xb3, "equals": 0xab,
             "number": 0x75, "multiply": 0xa2, "subtract": 0xa1, "true": 0x26, "false": 0x27}
    jumps = {"iftrue": 0x11, "iffalse": 0x12, "if_not_greater": 0x0e, "if_not_less": 0x0c}
    code, pending = bytearray(), {}
    for line in lines.split("\n"):
        op, *args = line.split("//")[0].split() or [None]
        if op is None:
            continue
        if op.endswith(":"):
            for at in pending.pop(op[:-1]):
                code[at:at + 3] = (len(code) - at - 3).to_bytes(3, "little")
        elif op in plain:
            code.append(plain[op])
        elif op in jumps:
            code.append(jumps[op])
            pending.setdefault(args[0], []).append(len(code))
            code += b"\0\0\0"
        elif op in ("load", "store"):
            code += bytes([0x62 if op == "load" else 0x63, int(args[0])])
        elif op == "byte":
            code += bytes([0x24, int(args[0]) & 255])
        elif op in ("find", "get"):
            code += bytes([0x60 if op == "find" else 0x66]) + u30(names[args[0]])
        elif op == "array":
            code += bytes([0x56, int(args[0])])
        elif op == "call":
            code += b"\x4f" + u30(names[args[0]]) + u30(int(args[1]))
        else:
            raise ValueError(line)
    assert not pending
    return bytes(code)

# Positions in the tables of the original file
NAMES = {
    "Base": 2, "Main": 14, "Gui": 84, "Quest": 124, "tutorialMode": 269, "bModeSpy": 504, "bModeQuest": 593, "dragEnabled": 1768,
    "mapLocked": 926, "currentZoom": 170, "MAX_ZOOM": 2176, "MIN_ZOOM": 2904, "buildingLayer": 218, "mouseX": 437, "mouseY": 452,
    "setZoom": 821, "moveMap": 2150, "topX": 602, "topY": 594, "[index]": 65, "Array": 12,
}
ZOOM_MAP_METHOD, ZOOM_MAP_LENGTH = 164, 362

# zoomMap([times, x, y]): multiplies the zoom, keeping under the mouse the point x, y of the map. Without
# them, the point that is there now. Returns [zoom, x, y], to go on with the same point in the next call:
# moveMap only moves whole pixels, and otherwise the errors would add up.
# Returns -1 during the tutorial (which needs the map still) and nothing if the map is locked.
# The mouse wheel also calls it, with an event, and is ignored.
ZOOM_MAP = """
    this
    pushscope
    find Base
    get Main
    get tutorialMode
    iffalse playing
    byte -1
    returnvalue
  playing:
    this
    get bModeSpy
    iftrue locked
    this
    get mapLocked
    iftrue locked
    arg
    find Array
    istype
    iffalse locked
    this
    get bModeQuest
    iffalse free
    find Quest
    get dragEnabled
    iffalse locked

  free:                     // zoom = currentZoom * times, between MIN_ZOOM and MAX_ZOOM
    this
    get currentZoom
    arg
    byte 0
    get [index]
    number
    multiply
    store 2
    load 2
    this
    get MAX_ZOOM
    if_not_greater not_max
    this
    get MAX_ZOOM
    number
    store 2
  not_max:
    load 2
    this
    get MIN_ZOOM
    if_not_less not_min
    this
    get MIN_ZOOM
    number
    store 2

  not_min:
    arg
    byte 1
    get [index]
    number
    store 3
    arg
    byte 2
    get [index]
    number
    store 4
    load 3
    load 3
    equals                  // false if it is NaN
    iftrue known
    this
    get buildingLayer
    get mouseX
    this
    get topX
    subtract
    number
    store 3
    this
    get buildingLayer
    get mouseY
    this
    get topY
    subtract
    number
    store 4

  known:
    find Base
    get Gui
    load 2
    call setZoom 1
    this
    load 2
    false
    true
    call setZoom 3
    this                    // moveMap((layer.mouseX - topX - x) * zoom, the same with y)
    this
    get buildingLayer
    get mouseX
    this
    get topX
    subtract
    load 3
    subtract
    load 2
    multiply
    this
    get buildingLayer
    get mouseY
    this
    get topY
    subtract
    load 4
    subtract
    load 2
    multiply
    call moveMap 2
    load 2
    load 3
    load 4
    array 3
    returnvalue
  locked:
    return
"""

def patch_zoom(abc):
    # Body: method, stack, locals, scopes (2), length and code
    begin = b"\xd0\x30\x21\x10\x0a\x00\x00\xd2\x93"
    head = u30(ZOOM_MAP_LENGTH) + begin
    assert abc.count(head) == 1
    length_at = abc.index(head)
    code_at = length_at + len(u30(ZOOM_MAP_LENGTH))
    info = abc[length_at - 4:length_at]
    assert abc[:length_at - 4].endswith(u30(ZOOM_MAP_METHOD)) and abc[code_at + ZOOM_MAP_LENGTH - 1] == 0x47
    code = assemble(ZOOM_MAP, NAMES)
    return abc[:length_at - 4] + bytes([max(info[0], 5), 6]) + info[2:] + u30(len(code)) + code + abc[code_at + ZOOM_MAP_LENGTH:]

def patch_abc(abc):
    abc = patch_zoom(abc)
    # String constant: length + text
    abc = replace_once(abc, b"\x06medium", b"\x04best")
    # pushstring "MEDIUM" (constant 10384); equals; not; iffalse +18  ->  iftrue +18
    return replace_once(abc, b"\x2c\x90\x51\xab\x96\x12\x12\x00\x00", b"\x2c\x90\x51\xab\x96\x11\x12\x00\x00")

ORIGINAL = "e4ce0218920a30fceee85ba750df3eedffa3f90e977bd117655704e297e0dc77"

def patch(swf):
    assert hashlib.sha256(swf).hexdigest() == ORIGINAL, "not the client this was made for"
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
