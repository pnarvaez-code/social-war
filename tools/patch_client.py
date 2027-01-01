"""
Builds the game client used by the page (assets_hd/flash/) from the original one, which is not modified.

 - Best quality. The original sets stage.quality to "medium" when it starts, and again at every click:
     Base.init:      stage.quality = "medium"   ->  "best"
     Base.mouseUsed: if (quality != "MEDIUM")   ->  if (quality == "MEDIUM")

 - Zoom towards the mouse. The original zooms in big steps and always towards the center of the screen.
     Base.zoomMap is written again (see ZOOM_MAP). client/play.js calls it, little by little.

 - Ask before an attack. The original lets a battle start that the server will not accept.
     Assault.assaultEnemy asks the page first, and shows its answer (see ASK_BEFORE_ATTACK).

 - Dialogs of the missions, which could not be read (see WRITE_LETTERS).

 - Speed. Much less work per frame, above all in the battles (see CONSTRUCT_CHILDREN and what follows).

    python tools/patch_client.py
"""
import hashlib
import os
import re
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

def assemble(lines, names, code_after=0, blocks={}):
    """A tiny ActionScript assembler. Jumps are only forwards, to a label, or to "over": that many bytes
    (code_after) after the end. A "block" is code that is already assembled."""
    plain = {"this": 0xd0, "arg": 0xd1, "pushscope": 0x30, "return": 0x47, "returnvalue": 0x48, "istype": 0xb3, "equals": 0xab,
             "number": 0x75, "multiply": 0xa2, "subtract": 0xa1, "add": 0xa0, "true": 0x26, "false": 0x27}
    jumps = {"iftrue": 0x11, "iffalse": 0x12, "if_not_greater": 0x0e, "if_not_less": 0x0c, "if_equal": 0x13}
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
        elif op == "block":
            code += blocks[args[0]]
        elif op == "superconstructor":
            code += b"\x49\0"
        elif op == "byte":
            code += bytes([0x24, int(args[0]) & 255])
        elif op in ("find", "get", "set"):
            code += bytes([{"find": 0x60, "get": 0x66, "set": 0x61}[op]]) + u30(names[args[0]])
        elif op == "array":
            code += bytes([0x56, int(args[0])])
        elif op in ("call", "callvalue"): # without and with a result
            code += (b"\x4f" if op == "call" else b"\x46") + u30(names[args[0]]) + u30(int(args[1]))
        elif op == "string":
            code += b"\x2c" + u30(names["'" + "".join(args)])
        else:
            raise ValueError(line)
    for at in pending.pop("over", []):
        code[at:at + 3] = (len(code) + code_after - at - 3).to_bytes(3, "little")
    assert not pending
    return bytes(code)

# Operands of the instructions: how many numbers of variable size. The others have none, save those below
ONE = {0x04, 0x05, 0x06, 0x08, 0x25, 0x2c, 0x2d, 0x2e, 0x2f, 0x31, 0x40, 0x41, 0x42, 0x49, 0x53, 0x55, 0x56, 0x58, 0x59, 0x5a, 0x5d,
       0x5e, 0x5f, 0x60, 0x61, 0x62, 0x63, 0x66, 0x68, 0x6a, 0x6c, 0x6d, 0x6e, 0x6f, 0x80, 0x86, 0x92, 0x94, 0xb2, 0xc2, 0xc3, 0xf0,
       0xf1, 0xf2}
TWO = {0x32, 0x43, 0x44, 0x45, 0x46, 0x4a, 0x4c, 0x4e, 0x4f}
JUMPS = range(0x0c, 0x1b)
JUMP, SWITCH, THROW, RETURN, RETURN_VALUE = 0x10, 0x1b, 0x03, 0x47, 0x48

def read_u30(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return value, at

def find_jumps(code, entries):
    "{position: destination}. The code has to be walked, because the game has junk between its instructions"
    jumps, seen, pending = {}, set(), list(entries)
    while pending:
        at = pending.pop()
        while at not in seen:
            seen.add(at)
            op, start = code[at], at
            at += 1
            assert op != SWITCH
            if op in JUMPS:
                at += 3
                jumps[start] = at + int.from_bytes(code[at - 3:at], "little", signed=True)
                pending.append(jumps[start])
            elif op in (0x24, 0x65): # one byte
                at += 1
            else:
                for _ in range(1 if op in ONE else 2 if op in TWO else 0):
                    at = read_u30(code, at)[1]
            if op in (JUMP, THROW, RETURN, RETURN_VALUE):
                break
    return jumps

class Method:
    "The body of a method, to change its code. The positions are always those of the original code"
    def __init__(self, abc, number, length):
        # Body: method, stack, locals, scopes (2), length, code and exceptions
        found = list(re.finditer(re.escape(u30(number)) + b"([^\x80-\xff]{4})" + re.escape(u30(length)) + b"(?=\xd0\x30)", abc, re.DOTALL))
        assert len(found) == 1, number
        self.abc, self.begin = abc, found[0].start(1)
        self.stack, self.locals, *self.scopes = found[0][1]
        at = found[0].end()
        self.original = self.code = abc[at:at + length]
        count, at = read_u30(abc, at + length)
        self.exceptions = [] # from, to, target, type and name
        for _ in range(count):
            values = []
            for _ in range(5):
                value, at = read_u30(abc, at)
                values.append(value)
            self.exceptions.append(values)
        self.end = at
        self.last = length

    def insert(self, at, new):
        "Has to be called from the last position to the first. What jumped to that position goes to the new code"
        assert at < self.last
        self.last = at
        moved = lambda position: position + len(new) if position >= at else position
        code = bytearray(self.code[:at] + new + self.code[at:])
        for start, to in find_jumps(self.code, [0] + [e[2] for e in self.exceptions]).items():
            start, to = moved(start), to if to == at else moved(to)
            code[start + 1:start + 4] = (to - start - 4).to_bytes(3, "little", signed=True)
        self.code = bytes(code)
        self.exceptions = [[*map(moved, e[:3]), *e[3:]] for e in self.exceptions]

    def skip(self, at, to):
        "Writes a jump over some code"
        assert to - at >= 4
        self.code = self.code[:at] + bytes([JUMP]) + (to - at - 4).to_bytes(3, "little") + self.code[at + 4:]

    def save(self, stack=0):
        exceptions = b"".join(u30(value) for e in self.exceptions for value in e)
        return (self.abc[:self.begin] + bytes([max(stack, self.stack), self.locals, *self.scopes]) + u30(len(self.code)) + self.code
                + u30(len(self.exceptions)) + exceptions + self.abc[self.end:])

# Positions in the tables of the original file
NAMES = {
    "Base": 2, "Main": 14, "Gui": 84, "Quest": 124, "tutorialMode": 269, "bModeSpy": 504, "bModeQuest": 593, "dragEnabled": 1768,
    "mapLocked": 926, "currentZoom": 170, "MAX_ZOOM": 2176, "MIN_ZOOM": 2904, "buildingLayer": 218, "mouseX": 437, "mouseY": 452,
    "setZoom": 821, "moveMap": 2150, "topX": 602, "topY": 594, "[index]": 65, "Array": 12,
    "ExternalInterface": 244, "PopUp": 85, "PopupAlert": 308, "callFunction": 478, "getParams": 104, "openPopup": 125,
    "'attackFriend": 13997, # a text
    "getMaxTile": 19603, "ghostBuilding": 142, "bmd": 69, "BuildOutline.ghostBuilding": 349, "self": 95, "mc": 123, "BitmapClip.mc": 5172, "totalFrames": 888, "mcFire": 1226,
    "flamesState": 3043, "Constants": 4, "FLAME_NONE": 4457, "mcBubbleSpeech": 1186, "say": 820, "visible": 32, "'": 1,
    "TextFieldUtil": 36, "setHTML": 38, "Talk.field": 2343, "text": 261, "currentLetter": 5404, "substr": 881,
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

ASSAULT_METHOD, ASSAULT_LENGTH = 917, 350

# The page answers with the reason why that player can not be attacked, or nothing.
# The name of the function had to be one of the texts that the game already has.
ASK_BEFORE_ATTACK = """
    find ExternalInterface
    string attackFriend
    arg
    callvalue callFunction 2
    store LOCAL
    load LOCAL
    iffalse allowed
    find Base
    get PopUp
    find PopupAlert
    load LOCAL
    callvalue getParams 1
    call openPopup 1
    return
  allowed:
"""

def patch_attack(abc):
    begin = b'\xd00`\x96\x01\x10\r\x00\x00\x92\x02\xd2\xc2\x02' # the first two are this, pushscope
    head = u30(ASSAULT_LENGTH) + begin
    assert abc.count(head) == 1
    length_at = abc.index(head)
    code_at = length_at + len(u30(ASSAULT_LENGTH))
    stack, locals_ = abc[length_at - 4], abc[length_at - 3]
    assert abc[:length_at - 4].endswith(u30(ASSAULT_METHOD)) and abc[code_at + ASSAULT_LENGTH - 1] == 0x47
    code = assemble(ASK_BEFORE_ATTACK.replace("LOCAL", str(locals_)), NAMES)
    code = abc[code_at:code_at + 2] + code + abc[code_at + 2:code_at + ASSAULT_LENGTH]
    return abc[:length_at - 4] + bytes([max(stack, 3), locals_ + 1]) + abc[length_at - 2:length_at] + u30(len(code)) + code + abc[code_at + ASSAULT_LENGTH:]

# Ruffle, like Flash, walks all the objects of the scene, thousands, each time that a clip goes to another
# frame. It does not for the clips of files that say to be for Flash 9: so the server says it of the units,
# buildings and effects (see static_assets_loader). In those, the objects of the new frame are not ready until
# the end of the frame, but the game looks for them at once. This method, which the game never used, gets a clip
# and prepares them: the constructor of Sprite, superclass of this class, does just that.
CONSTRUCT_CHILDREN = """
    this
    pushscope
    arg
    superconstructor
    arg
    returnvalue
"""
PREPARE = """
    find Base
    get Main
    %s
    call getMaxTile 1
"""
GOES_TO_FRAME = [ # method, length, position after the change of frame, and clip
    (1089, 549, 172, "this\nget bmd"),           # IsoElement.setGraphic
    (1107, 254, 190, "this\nget ghostBuilding"), # IsoElement.changeDirection
    (1729, 326, 189, "this\nget ghostBuilding"), # IsoUnit.updateAnimation
    (1850, 719, 360, "this\nget BuildOutline.ghostBuilding"), # BuildOutline.highlightBuilding
    (1852, 896, 532, "this\nget BuildOutline.ghostBuilding"), # BuildOutline.setBuilding
    (2951, 216, 77, "arg"),                      # ItemButtonLarge.cycleAnimation. "arg" is here the first variable
    (4094, 212, 73, "arg"),                      # AnimatedUnit.cycleAnimation
    (7309, 212, 73, "arg"),                      # AnimatedUnitCentered.cycleAnimation
    (10726, 216, 77, "arg"),                     # UnitTooltip.cycleAnimation
    (8704, 350, 294, "find self\nget bmd"),      # SpecialBunkerDelegate.onControlAnimation
    (6333, 59, 26, "this\nget BitmapClip.mc"),   # BitmapClip.bakeFrame
]

# The explosions that have only one frame also went to it, dozens of times per frame
ONLY_WITH_FRAMES = """
    find mc
    get totalFrames
    byte 1
    if_not_greater over
"""
BLASTS = [(2888, 83, 51, 59), (2889, 60, 42, 52)] # Blast.init and tick: position of the change of frame, and after it
# LoadingMC, NewGoalMC, GoalProgressMC and IconTutorialMC: their last frame goes to the first, which they would do anyway
LAST_FRAMES = [6725, 6420, 6456, 4482]

# Each building had a fire, and each unit a speech bubble, hidden. Now they are made when they are needed
FIRE = (1588, 511, 143, 287) # IsoBuilding.setGraphic: position where it is made, and after hiding it
LIGHT_FIRE = """
    this
    get mcFire
    iftrue made
    this
    get flamesState
    find Constants
    get FLAME_NONE
    if_equal made
    block fire
  made:
"""
BUBBLE = (1703, 863, 346, 424) # constructor of IsoUnit
MAKE_BUBBLE = """
    this
    get mcBubbleSpeech
    iftrue made
    block bubble
  made:
"""
SAY_NOTHING = """
    arg
    get mcBubbleSpeech
    iftrue made
    arg
    string
    true
    call say 2
    arg
    get mcBubbleSpeech
    false
    set visible
  made:
"""

def patch_speed(abc):
    method = Method(abc, 97, 224) # Base.getMaxTile
    method.code, method.exceptions = assemble(CONSTRUCT_CHILDREN, NAMES), []
    abc = method.save(2)

    for number, length, at, clip in GOES_TO_FRAME:
        method = Method(abc, number, length)
        method.insert(at, assemble(PREPARE % clip, NAMES))
        abc = method.save(method.stack + 2)
    for number, length, at, after in BLASTS:
        method = Method(abc, number, length)
        method.insert(at, assemble(ONLY_WITH_FRAMES, NAMES, after - at))
        abc = method.save(3)
    for number in LAST_FRAMES:
        method = Method(abc, number, 25)
        method.code = method.code[:2] + bytes([RETURN])
        abc = method.save()

    *number, begin, end = FIRE
    method = Method(abc, *number)
    make_fire = method.original[begin:271] # until it goes to its first frame
    method.skip(begin, end)
    stack = method.stack
    abc = method.save()
    method = Method(abc, 1560, 214) # IsoBuilding.updateFlamesGraphics
    method.insert(162, assemble(LIGHT_FIRE, NAMES, blocks={"fire": make_fire}))
    abc = method.save(stack)

    *number, begin, end = BUBBLE
    method = Method(abc, *number)
    make_bubble = method.original[begin:end]
    method.skip(begin, end)
    stack = method.stack
    abc = method.save()
    method = Method(abc, 1736, 225) # IsoUnit.say
    method.insert(49, assemble(MAKE_BUBBLE, NAMES, blocks={"bubble": make_bubble}))
    abc = method.save(stack)
    method = Method(abc, 5171, 195) # Speech.talkSentence, which places the bubble before saying
    method.insert(150, assemble(SAY_NOTHING, NAMES))
    return method.save()

# The characters of the missions write their dialogs letter by letter: the game adds one to what the field
# has, as a paragraph. Ruffle counts the end of the paragraph as part of the text, so each letter got its own line
WRITE_LETTERS = """
    find TextFieldUtil
    this
    get Talk.field
    this
    get text
    byte 0
    this
    get currentLetter
    byte 1
    add
    callvalue substr 2
    call setHTML 2
"""

def patch_dialogs(abc):
    method = Method(abc, 2503, 113) # Talk.doTalk
    method.skip(31, 86)
    method.insert(86, assemble(WRITE_LETTERS, NAMES))
    return method.save(6)

def patch_abc(abc):
    abc = patch_dialogs(patch_speed(patch_attack(patch_zoom(abc))))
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
