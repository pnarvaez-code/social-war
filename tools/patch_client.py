"""
Builds the game client used by the page (assets_hd/flash/) from the original one, which is not modified.

 - Smooth edges. The original sets stage.quality to "medium" when it starts, and again at every click:
     Base.init:      stage.quality = "medium"   ->  "high"
     Base.mouseUsed: if (quality != "MEDIUM")   ->  if (quality == "MEDIUM")

 - Zoom towards the mouse. The original zooms in big steps and always towards the center of the screen.
     Base.zoomMap is written again (see ZOOM_MAP). client/play.js calls it, little by little.

 - Ask before an attack. The original lets a battle start that the server will not accept.
     Assault.assaultEnemy asks the page first, and shows its answer (see ASK_BEFORE_ATTACK).

 - Dialogs of the missions, which could not be read (see WRITE_LETTERS).

 - The store has all the characters, with all that they cost, and the last purchase (see patch_store and SHOW_PURCHASE).

 - More attacks for some cash, when there are none left (see OFFER_ATTACKS).

 - A button to move the buildings (see MOVE_BUTTON).

 - The bulldozer also works in the land that is not bought yet (see patch_placing).

 - It does not build where the outline is red (see ONLY_ON_LAND), nor stop saving (see patch_saving), nor leave a dialog that can not
   be closed (see ALREADY_SHOWN).

 - It says that there are no auctions nor alliances, instead of an error (see NOT_HERE).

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
             "number": 0x75, "integer": 0x73, "multiply": 0xa2, "divide": 0xa3, "subtract": 0xa1, "add": 0xa0, "modulo": 0xa4, "negate": 0x90, "decrement": 0x93,
             "true": 0x26, "false": 0x27, "null": 0x20}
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
        elif op == "short":
            code += b"\x25" + u30(int(args[0]))
        elif op == "color": # Made with small numbers, because the big ones have to be in the tables of the file
            red, green, blue = bytes.fromhex(args[0])
            code += b"".join((b"\x25", u30(red), b"\x25", u30(256), b"\xa2\x25", u30(green), b"\xa0\x25", u30(256), b"\xa2\x25", u30(blue), b"\xa0"))
        elif op in ("find", "class", "get", "set"): # "class" goes before the arguments of "new"
            code += bytes([{"find": 0x60, "class": 0x5d, "get": 0x66, "set": 0x61}[op]]) + u30(names[args[0]])
        elif op in ("array", "object"): # with so many values, or texts and values
            code += bytes([0x56 if op == "array" else 0x55, int(args[0])])
        elif op in ("call", "callvalue", "new"): # without and with a result
            code += {"call": b"\x4f", "callvalue": b"\x46", "new": b"\x4a"}[op] + u30(names[args[0]]) + u30(int(args[1]))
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
    """[position, of its offset, origin of the offset, destination], the first three from the start of the
    instruction. The code has to be walked, because the game has junk between its instructions"""
    jumps, seen, pending = [], set(), list(entries)
    while pending:
        at = pending.pop()
        while at not in seen:
            seen.add(at)
            op, start = code[at], at
            at += 1
            offsets = []
            if op in JUMPS:
                offsets = [at]
                at += 3
            elif op == SWITCH: # default, how many cases less one, and cases
                count, cases = read_u30(code, at + 3)
                at, offsets = cases + 3 * (count + 1), [at, *range(cases, cases + 3 * (count + 1), 3)]
            elif op in (0x24, 0x65): # one byte
                at += 1
            else:
                for _ in range(1 if op in ONE else 2 if op in TWO else 0):
                    at = read_u30(code, at)[1]
            for offset in offsets:
                origin = 0 if op == SWITCH else 4
                to = start + origin + int.from_bytes(code[offset:offset + 3], "little", signed=True)
                jumps.append((start, offset - start, origin, to))
                pending.append(to)
            if op in (JUMP, SWITCH, THROW, RETURN, RETURN_VALUE):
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
        for start, offset, origin, to in find_jumps(self.code, [0] + [e[2] for e in self.exceptions]):
            start, to = moved(start), to if to == at else moved(to)
            code[start + offset:start + offset + 3] = (to - start - origin).to_bytes(3, "little", signed=True)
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
    "instance": 373, "gameMode": 232, "GAME_MODE_NORMAL": 390,
    "getMaxTile": 19603, "ghostBuilding": 142, "bmd": 69, "BuildOutline.ghostBuilding": 349, "self": 95, "mc": 123, "BitmapClip.mc": 5172, "totalFrames": 888, "mcFire": 1226,
    "flamesState": 3043, "Constants": 4, "FLAME_NONE": 4457, "mcBubbleSpeech": 1186, "say": 820, "visible": 32, "'": 1,
    "TextFieldUtil": 36, "setHTML": 38, "Talk.field": 2343, "text": 261, "currentLetter": 5404, "substr": 881,
    "mState": 337, "STATE_CONSTRUCT": 2217, "inConstruction": 679, "stepConstruct": 12552, "Items": 66, "globals": 169,
    "CONSTRUCTING_TIME": 17542, "'Constructing": 14244, "STATE_INQUIRE": 747, "selectedBuilding": 314, "subcat_functional": 304,
    "SUBCATFUNC_BUILDING_TOWER": 3073, "scaleX": 166, "scaleY": 212, "smoothing": 763, "height": 119, "draw": 674, "Matrix": 1114,
    "Math": 26, "ceil": 397, "Language": 7, "getLiteral": 8, "Config": 37, "QUESTS_PERIOD_HOURS": 4804, "PopupConfirm": 565,
    "openPopupMission": 12668, "_selectedQuest": 4029, "_questsInfo": 2751, "clip.id": 1845, "quest.id": 93,
    "_timeForNextQuestPlay": 6371, "Player": 56, "canAfford": 605, "COST_CASH": 298, "moneyConfirm": 1258, "Commands": 86,
    "queueCommand": 168, "CmdSetQuestVar": 3688, "questTimes": 4818, "setResource": 200, "'c": 994, "arItemList": 539, "concat": 606, "'u": 2396,
    "ButtonSmallWithIconResourcesMC": 2123, "cashButton": 2440, "lblBuyFor": 5316, "x": 24, "y": 25, "addChild": 61,
    "mouseEnabled": 186, "mouseChildren": 281, "InfoButtonUnit": 5222, "menu": 1285, "type": 248, "id": 93,
    "item": 819, "bufHolder": 6833, "getChildByName": 288, "removeChild": 114, "parent": 141, "name": 207,
    "args": 205, "push": 31, "privateState": 416, "buildingReference": 16, "building": 47, "cost_unit_cash": 3426, "costs": 462,
    "storeWindow": 445, "SubCategory": 2461, "setText": 71, "items": 137, "getItem": 165, "width": 97,
    "'id": 63, "'costs": 647, "'g": 373, "'w": 758, "'o": 799, "'s": 650, "'gold": 1537, "'wood": 2388, "'oil": 2815, "'steel": 2900,
    "'cash": 754,
    "extendedPortrait": 111, "btPutInStorage": 2339, "eElement": 214, "IsoBuilding": 52, "MouseEvent": 23,
    "graphics": 376, "clear": 2364, "beginFill": 1525, "endFill": 1812, "limitedOfferPill": 4108, "lblLimitedOffer": 21115,
    "'LimitedOffer": 16379, "seleccionar": 21172, "transform": 1019, "colorTransform": 1134, "ColorTransform": 233,
    "secondsToNextAttack": 3584, "numAttacks": 754, "ATTACKS_MAX": 4301, "iAttacksRealitzats": 11127, "Iso": 41, "bAllowAdminPanel": 1395,
    "canPerformAction": 12367, "launchAttack": 15922, "refreshNumAttacks": 10000, "current_player": 1023, "user_id": 1608,
    "friend": 2582, "attackFriend": 15115, "onGeneralMapLoaded": 15092, "'fbid": 2035, "'attacks": 6345, "max": 282,
    "CLICK": 82, "moveItem": 4303, "addEventListener": 30, "ButtonSmallOnlyText": 2379, "lbl": 375, "buttonMode": 217, "GameStatic": 42,
    "PopupSelectRobot": 3875, "PopupManager": 268, "PRIORITY_HIGH": 374,
    "bgBar": 117, "iconMenuAssaults": 571,
    "visibilidadCambiada": 4851,
    "objAstar": 378, "isWalkable": 904, "EI_MAP_WIDTH": 74, "managerParticles": 327, "getStage": 81, "addText": 1098,
}

# Texts that the original does not have. They go after its own, whose positions do not change
NEW_TEXTS = {
    "'second_price": "second_price",
    "'last_purchase": "last_purchase",
    "'last_purchase_text": "Last purchase: #0# for #1#",
    "'last_purchase_tag": "Last purchase",
    "'plus": " + ",
    "'space": " ",
    "'MOVE": "MOVE",
    "'hd": "hd/",
    "'skip_wait": "skip_wait",
    "'cant_build": "Can't build here",
    "'pay_or_wait": "You can play this mission once per #0# hours.<br/>Please wait #1#:#2#:#3#.<br/>Play it now for #4# cash?",
    "'attacks_or_wait": "You have no more attacks left.<br/>Please wait #0#:#1#:#2#.<br/>Get #3# more attacks now for #4# cash?",
    "'more_attacks": "You have no more attacks left.<br/>Get #0# more attacks now for #1# cash?",
    "'QUEST_SPEEDUP_PRICING": "QUEST_SPEEDUP_PRICING",
    "'drawRoundRect": "drawRoundRect",
    "'not_here": "This is not available on this server.",
}
# The same with the names of properties, that are like another one
NEW_NAMES = {"QUEST_SPEEDUP_PRICING": 14074, "drawRoundRect": 1314} # BUILD_SPEEDUP_PRICING and drawRect

def add_constants(abc):
    "Returns the code with the new texts and names, and the positions of all"
    names = dict(NAMES)
    def skip(at, sizes): # Goes over a table, and returns how many it has and where they begin and end
        count, begin = read_u30(abc, at)
        at, entries = begin, []
        for _ in range(count - 1):
            entries.append(at)
            at = sizes(at)
        return max(count, 1), begin, entries, at
    number = lambda at: read_u30(abc, at)[1]
    def numbers(at):
        count, at = read_u30(abc, at)
        for _ in range(count):
            at = number(at)
        return at
    def text(at):
        size, at = read_u30(abc, at)
        return at + size
    def name(at):
        kind, at = abc[at], at + 1
        if kind == 0x1d: # with types
            return numbers(number(at))
        return at if kind in (0x11, 0x12) else number(at) if kind in (0x0f, 0x10, 0x1b, 0x1c) else number(number(at))

    at = abc.index(0, 4) + 5 # flags, name of the code and version
    for sizes in (number, number, lambda at: at + 8):
        at = skip(at, sizes)[-1]
    out, done = [], 0
    def extend(at, sizes, new):
        "Adds to the table that begins there. Returns where it ends"
        nonlocal done
        count, begin, _, end = skip(at, sizes)
        out.extend((abc[done:at], u30(count + len(new)), abc[begin:end], *new))
        done = end
        return count, end
    texts = [u30(len(t.encode())) + t.encode() for t in NEW_TEXTS.values()]
    count, at = extend(at, text, texts)
    names.update(zip(NEW_TEXTS, range(count, count + len(texts))))
    at = skip(at, lambda at: number(at + 1))[-1] # namespaces
    at = skip(at, numbers)[-1] # and their sets
    entries = skip(at, name)[2]
    new = []
    for key, like in NEW_NAMES.items():
        entry = entries[like - 1]
        text_of = u30(names["'" + key])
        if abc[entry] == 7: # kind, namespace and text
            new.append(abc[entry:number(entry + 1)] + text_of)
        else: # kind, text and set of namespaces
            assert abc[entry] == 9
            new.append(b"\x09" + text_of + abc[number(entry + 1):name(entry)])
    count, at = extend(at, name, new)
    names.update(zip(NEW_NAMES, range(count, count + len(new))))
    return b"".join(out) + abc[done:], names

ZOOM_MAP_METHOD, ZOOM_MAP_LENGTH = 164, 362

# zoomMap([times, x, y]): multiplies the zoom, keeping under the mouse the point x, y of the map. Without
# them, the point that is there now. Returns [zoom, x, y], to go on with the same point in the next call:
# moveMap only moves whole pixels, and otherwise the errors would add up.
# Returns -1 during the tutorial (which needs the map still) and nothing if the map is locked.
# The mouse wheel also calls it, with an event, and is ignored.
# zoomMap([0]) lets the player choose the robot that is a present at the end of the tutorial, for who skipped it, and returns [].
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

  free:
    arg
    byte 0
    get [index]
    byte 0
    equals
    iffalse zoom
    find Base
    get PopUp
    find PopupSelectRobot
    callvalue getParams 0
    find PopupManager
    get PRIORITY_HIGH
    call openPopup 2
    array 0
    returnvalue

  zoom:                     // zoom = currentZoom * times, between MIN_ZOOM and MAX_ZOOM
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

# Each step of each character sorted all that there is in the map, to know if it has to be drawn in another order. When an
# army marched in a mission everything stopped for half a second, once and again. The game sorts it anyway when it
# draws in the new order, every ten frames (Base.cambiarVisibilidad): so it is enough to say that someone has moved.
SOMEONE_MOVED = """
    find Base
    get Main
    true
    set visibilidadCambiada
    return
"""

def patch_speed(abc):
    method = Method(abc, 1724, 124) # IsoUnit.checkVisibilityChange
    method.insert(2, assemble(SOMEONE_MOVED, NAMES))
    abc = method.save()

    method = Method(abc, 97, 224) # Base.getMaxTile
    method.code, method.exceptions = assemble(CONSTRUCT_CHILDREN, NAMES), []
    abc = method.save(2)

    # Each building and unit had cacheAsBitmap. Ruffle then draws it apart, and all of them were drawn again in every
    # frame, because they move: dozens of new surfaces per frame, and hundreds of MB in the graphics card
    method = Method(abc, 1089, 549) # IsoElement.setGraphic
    assert method.code[538:540] == b"\xd0\x26" # this; true  ->  this; false
    method.code = method.code[:539] + b"\x27" + method.code[540:]
    abc = method.save()
    # Each frame of the shots was compared with the others, to keep only one of those that are equal. To compare them
    # they have to come back from the graphics card, which stops everything meanwhile
    method = Method(abc, 6334, 151) # BitmapClip.getUnique
    method.skip(18, 149)
    abc = method.save()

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

# After placing a wall the game keeps it in the mouse, to place another one. With this, also the turrets and
# the bunkers. Each one is paid and has the same checks. Those of the storage are placed one by one.
# It goes over the call to setMouseToInquire, which leaves the mouse free
KEEP_PLACING = """
    this
    get mState
    find Constants
    get STATE_INQUIRE
    equals
    iftrue leave
    this
    get selectedBuilding
    get subcat_functional
    find Constants
    get SUBCATFUNC_BUILDING_TOWER
    equals
    iftrue over
  leave:
"""
# With the mouse free, the game clicks on what was just placed, and this starts its construction. Now it has
# to be started without the click, also for the walls, that needed one click each
START_BUILDING = """
    this
    get mState
    find Constants
    get STATE_CONSTRUCT
    equals
    iffalse other
    block placed
    get inConstruction
    iffalse other
    block placed
    string Constructing
    find Base
    get Items
    get globals
    get CONSTRUCTING_TIME
    call stepConstruct 2
  other:
"""

# The outline is red on the water, the shore and what is occupied. But the click did not look at the kind of land, so
# it could build where the outline was red. Now it says so, and what was being placed or moved stays in the mouse
ONLY_ON_LAND = """
    this
    get objAstar
    block tile
    find Config
    get EI_MAP_WIDTH
    modulo
    block tile
    find Config
    get EI_MAP_WIDTH
    divide
    integer
    callvalue isWalkable 2
    iftrue land
    this
    get managerParticles
    this
    callvalue getStage 0
    get mouseX
    this
    callvalue getStage 0
    get mouseY
    find Language
    string cant_build
    callvalue getLiteral 1
    color ff0000
    call addText 4
    return
  land:
"""

def patch_placing(abc, names):
    method = Method(abc, 79, 4973) # Base.mouseUsed
    tile, placed = b"\x65\x01\x6c\x01", b"\x65\x01\x6c\x10" # variables 1 and 16 of the function
    only_on_land = assemble(ONLY_ON_LAND, names, blocks={"tile": tile})
    # The trees (see remove_trees in get_game_config.py) are mostly in the land that is not bought yet, and there the
    # bulldozer did not want to work
    method.skip(3376, 3547)
    method.insert(2806, only_on_land) # moving
    method.insert(2755, assemble(START_BUILDING, NAMES, blocks={"placed": placed}))
    method.insert(2750, assemble(KEEP_PLACING, NAMES, 2755 - 2750))
    method.insert(1101, only_on_land) # building
    return method.save(9)

# The game sends each group of changes up to three times. If they fail it stops, and if the page was hidden before
# it does not even tell: the player goes on, and nothing else is saved. Now it insists until it can. The server does
# not repeat what it already did (see is_repeated in command.py)
def patch_saving(abc):
    method = Method(abc, 1196, 102) # CommandManager.processCommandsTimeout
    method.skip(67, 92)
    return method.save()

# In the battles the game keeps the dialogs that are not important for later. If two came at once, as when the player
# reaches a level, after closing one it also kept the other, which was already in the screen: it stayed there, over
# everything, and its button did nothing. The ones that are in the screen have "instance"
ALREADY_SHOWN = """
    load 2
    get instance
    iftrue over
"""
# The building that is a present from level 5 on was looked for in the map of the battle, where it never is, and so it
# was given again. Now it waits to be at home
ONLY_AT_HOME = """
    find Base
    get Main
    get gameMode
    find Constants
    get GAME_MODE_NORMAL
    if_equal home
    return
  home:
"""

# The auctions and the alliances were in the servers of the original game. This one does not have them, and an error was shown,
# or windows where nothing could be done
NOT_HERE = """
    find Base
    get PopUp
    find PopupAlert
    find Language
    string not_here
    callvalue getLiteral 1
    callvalue getParams 1
    call openPopup 1
    return
"""
CLOSE_MENU = """
    this
    get bgBar
    get iconMenuAssaults
    false
    set visible
"""

def patch_missing(abc, names):
    method = Method(abc, 604, 109) # GuiManager.iconMenuAuctions
    method.insert(2, assemble(CLOSE_MENU + NOT_HERE, names))
    method = Method(method.save(6), 605, 189) # GuiManager.alliancesAlert, which has already closed the menu there
    method.insert(42, assemble(NOT_HERE, names))
    return method.save(6)

def patch_popups(abc):
    method = Method(abc, 1238, 568) # PopupManager.doOpenPopup
    method.insert(101, assemble(ALREADY_SHOWN, NAMES, 131 - 101))
    abc = method.save()
    method = Method(abc, 2361, 339) # IsoEngine.checkSpawnSoulMixer
    method.insert(2, assemble(ONLY_AT_HOME, NAMES))
    return method.save()

# Each mission can be played every four hours. The game only told how long to wait. Now it also offers to
# play at once for some cash, according to what is left: QUEST_SPEEDUP_PRICING, in the configuration of the
# game, is [minutes, cash for them]. "Yes" goes to openPopupMission, which opens the mission, and charges it
# if it is still waiting.
PRICE = """
    find Math
    load TIME
    byte 60
    divide
    find Base
    get Items
    get globals
    get QUEST_SPEEDUP_PRICING
    byte 0
    get [index]
    divide
    callvalue ceil 1
    find Base
    get Items
    get globals
    get QUEST_SPEEDUP_PRICING
    byte 1
    get [index]
    multiply
    integer
"""
PAY_OR_WAIT = """
    find Base
    get PopUp
    find PopupConfirm
    find Language
    string pay_or_wait
    find Config
    get QUESTS_PERIOD_HOURS
    load 4                  // hours, minutes and seconds
    load 5
    load 6
""" + PRICE.replace("TIME", "3") + """
    array 5
    callvalue getLiteral 2
    this
    get openPopupMission
    null
    callvalue getParams 3
    call openPopup 1
    false
    returnvalue
"""
PAY_THE_WAIT = """
    this
    get _questsInfo
    this
    get _selectedQuest
    decrement
    get [index]
    get quest.id
    store QUEST
    find Quest
    load QUEST
    callvalue _timeForNextQuestPlay 1
    integer
    store TIME
    load TIME
    byte 0
    if_not_greater ready
""" + PRICE + """
    store PRICE
    find Base
    get Player
    load PRICE
    find Constants
    get COST_CASH
    callvalue canAfford 2
    iftrue rich
    find Base
    get PopUp
    load PRICE
    find Constants
    get COST_CASH
    call moneyConfirm 2
    return
  rich:
    find Base
    get Commands
    class CmdSetQuestVar
    string skip_wait
    load QUEST
    load PRICE
    array 2
    new CmdSetQuestVar 2
    call queueCommand 1
    find Base
    get Main
    get questTimes
    load QUEST
    byte 0
    set [index]
  ready:
"""
# The command that is used has no price of its own
CHARGE = """
    arg
    string skip_wait
    equals
    iffalse other
    this
    load 2
    byte 1
    get [index]
    integer
    negate
    string c
    call setResource 2
  other:
"""
CHOOSE_MISSION = """
    this
    load 2
    get clip.id
    set _selectedQuest
"""

# Each time that something is built, moved or destroyed the game paints the areas of the map that are
# connected, to know where the units can go. To find the next area it searched again from the first cell,
# which with many closed areas took a while. Now it goes on from the last one
def patch_areas(abc):
    method = Method(abc, 559, 999) # AStar.pintarMapa
    #      pushbyte -1; setlocal 3; pushbyte 0; setlocal 11  ->  getlocal 3; setlocal 11; pushbyte -1; setlocal 3
    old, new = b"\x24\xff\xd7\x24\0\x63\x0b", b"\xd3\x63\x0b\x24\xff\xd7\x02"
    assert method.code[294:301] == old
    method.code = method.code[:294] + new + method.code[301:]
    return method.save()

def patch_missions(abc, names):
    for number in (4016, 4021): # PopupQuestsMap.fichaClick and cuartelClick: the picture and the base
        method = Method(abc, number, 86)
        method.insert(64, assemble(CHOOSE_MISSION, names))
        abc = method.save()
    method = Method(abc, 4022, 347) # PopupQuestsMap.canPlayQuest
    method.insert(293, assemble(PAY_OR_WAIT, names))
    abc = method.save(14)
    method = Method(abc, 4005, 305) # PopupQuestsMap.openPopupMission
    code = PAY_THE_WAIT
    for i, name in enumerate(("QUEST", "TIME", "PRICE")):
        code = re.sub(rf"\b(load|store) {name}\b", rf"\1 {method.locals + i}", code)
    method.insert(2, assemble(code, names))
    method.locals += 3
    abc = method.save(8)
    method = Method(abc, 10557, 38) # CmdSetQuestVar
    method.insert(37, assemble(CHARGE, names))
    return method.save(4)

# When there are no attacks left the game only told how long to wait. Now it also offers all of them again for some
# cash, with the same prices as the missions. The page is asked before, so that nobody pays for an attack that is not
# possible. In the island of the world "yes" goes to launchAttack, which never gets there without attacks otherwise,
# and in the bar of friends to onGeneralMapLoaded, that only the tutorial used
ATTACKS_PRICE = PRICE.replace("    load TIME\n", """
    find Math
    byte 1
    find Base
    get Main
    get secondsToNextAttack
    callvalue max 2
""")
OFFER_ATTACKS = """
    find ExternalInterface
    string attackFriend
    VICTIM
    callvalue callFunction 2
    store REASON
    load REASON
    iffalse possible
    find Base
    get PopUp
    find PopupAlert
    load REASON
    callvalue getParams 1
    call openPopup 1
    STOP
  possible:
    find Base
    get PopUp
    find PopupConfirm
    find Language
    TEXT
    callvalue getLiteral 2
    this
    get YES
    null
    callvalue getParams 3
    call openPopup 1
    STOP
"""
OFFER_IN_THE_WORLD = (OFFER_ATTACKS
    .replace("VICTIM", "this\nget current_player\nget user_id").replace("YES", "launchAttack").replace("STOP", "false\nreturnvalue")
    .replace("TEXT", "string attacks_or_wait\nload 6\nload 7\nload 8\nfind Config\nget ATTACKS_MAX" + ATTACKS_PRICE + "array 5"))
OFFER_TO_A_FRIEND = """
    byte 0
    find Base
    get Main
    get numAttacks
    if_not_less none
    null
    iffalse over
  none:
    find Base
    get Main
    get bAllowAdminPanel
    iftrue over
""" + (OFFER_ATTACKS
    .replace("VICTIM", "this\nget friend\nstring fbid\nget [index]").replace("YES", "onGeneralMapLoaded").replace("STOP", "return")
    .replace("TEXT", "string more_attacks\nfind Config\nget ATTACKS_MAX" + ATTACKS_PRICE + "array 2"))
PAY_THE_ATTACKS = """
    byte 0
    find Base
    get Main
    get numAttacks
    if_not_less none
    null
    iffalse over
  none:
    find Base
    get Main
    get bAllowAdminPanel
    iftrue over
""" + ATTACKS_PRICE + """
    store PRICE
    find Base
    get Player
    load PRICE
    find Constants
    get COST_CASH
    callvalue canAfford 2
    iftrue rich
    find Base
    get PopUp
    load PRICE
    find Constants
    get COST_CASH
    call moneyConfirm 2
    return
  rich:
    find Base
    get Commands
    class CmdSetQuestVar
    string skip_wait
    string attacks
    load PRICE
    array 2
    new CmdSetQuestVar 2
    call queueCommand 1
    find Base
    get Iso
    byte 0
    set iAttacksRealitzats
    find Base
    get Main
    byte 0
    set secondsToNextAttack
    find Base
    get Main
    find Config
    get ATTACKS_MAX
    set numAttacks
"""
# The rest of what the game checks before an attack, which comes after the attacks left
IN_THE_WORLD = """
    this
    call refreshNumAttacks 0
    this
    true
    callvalue canPerformAction 1
    iftrue over
    return
"""
TO_A_FRIEND = """
    this
    null
    call attackFriend 1
    return
"""

def patch_attacks_left(abc, names):
    for number, length, at, code in (
        (3985, 664, 338, OFFER_IN_THE_WORLD),            # ExplorationsManager.canPerformAction
        (3987, 98, 2, PAY_THE_ATTACKS + IN_THE_WORLD),   # ExplorationsManager.launchAttack
        (10987, 170, 107, OFFER_TO_A_FRIEND),            # PopupVisit.attackFriend
        (10989, 38, 2, PAY_THE_ATTACKS + TO_A_FRIEND),   # PopupVisit.onGeneralMapLoaded
    ):
        method = Method(abc, number, length)
        code = re.sub(r"\b(load|store) (REASON|PRICE)\b", rf"\1 {method.locals}", code)
        method.insert(at, assemble(code, names))
        method.locals += 1
        abc = method.save(16)
    return abc

# The characters, which are a category apart, go to the store with the buildings of the army. This is done to
# the list of a category, when the window of the store makes it
ADD_UNITS = """
    arg
    byte 3
    equals
    iffalse over
    find Base
    get Items
    get arItemList
    byte 7
    get [index]
    callvalue concat 1
"""

# The store only had things with one price, and would only show the last one of the characters. Another button goes
# over the one of the first price. "this" is the card of something in the store, used again in every page
SECOND_PRICE = """
    load 12 // which of the prices
    byte 1
    if_not_greater over
    class ButtonSmallWithIconResourcesMC
    new ButtonSmallWithIconResourcesMC 0
    store 3
    load 3
    string second_price
    set name
    load 3
    this
    get cashButton
    get x
    set x
    load 3
    this
    get cashButton
    get y
    byte 27
    subtract
    set y
    load 3
    false
    set mouseEnabled
    load 3
    false
    set mouseChildren
    this
    get lblBuyFor
    this
    get lblBuyFor
    get y
    byte 27
    subtract
    set y
    this
    load 3
    call addChild 1
"""
# With smaller letters, if it does not fit
FIT_PRICE = """
    find GameStatic
    load 3
    get lbl
    load 3
    get lbl
    get text
    call setText 2
"""
REMOVE_SECOND_PRICE = """
    this
    string second_price
    callvalue getChildByName 1
    iffalse over
    this
    this
    string second_price
    callvalue getChildByName 1
    call removeChild 1
    this
    get lblBuyFor
    this
    get lblBuyFor
    get y
    byte 27
    add
    set y
"""
REMOVE_INFO = """
    this
    get menu
    iffalse over
    this
    get menu
    get parent
    iffalse over
    this
    get menu
    get parent
    this
    get menu
    call removeChild 1
"""

# The card of the last thing that was bought has a golden frame, and the ribbon of the limited offers with another
# text. The graphics of the card are under everything else that it has, so only the edge of this can be seen
HIGHLIGHT = """
    this
    get graphics
    call clear 0
    find GameStatic
    this
    get limitedOfferPill
    get lblLimitedOffer
    find Language
    string Limited Offer
    callvalue getLiteral 1
    call setText 2
    find Base
    get Player
    get privateState
    string last_purchase
    get [index]
    iffalse over
    find Base
    get Player
    get privateState
    string last_purchase
    get [index]
    string id
    get [index]
    arg
    get id
    equals
    iffalse over
    this
    get graphics
    color ffc400
    call beginFill 1
    this
    get graphics
    byte -49
    byte 7
    short 221
    short 141
    byte 24
    byte 24
    call drawRoundRect 6
    this
    get graphics
    call endFill 0
    this
    get limitedOfferPill
    true
    set visible
    find GameStatic
    this
    get limitedOfferPill
    get lblLimitedOffer
    find Language
    string last_purchase_tag
    callvalue getLiteral 1
    call setText 2
"""

# What a character can do, as with the buildings that train them. With the mouse over it, and not before, because
# this loads its animation and there are hundreds
UNIT_INFO = """
    this
    get item
    get type
    string u
    equals
    iffalse over
    this
    get menu
    find InfoButtonUnit
    istype
    iftrue over
    this
    get bufHolder
    this
    get menu
    call removeChild 1
    this
    class InfoButtonUnit
    this
    get item
    get id
    string
    new InfoButtonUnit 2
    set menu
    this
    get menu
    false
    set mouseEnabled
    this
    get menu
    false
    set mouseChildren
    this
    get bufHolder
    this
    get menu
    call addChild 1
"""

# The last thing that was bought, for the store and for the server, with what it cost: {id, costs}. "args" are those of
# the command that is going to be sent
def remember_purchase(item, costs):
    return f"""
    find args
    {costs}
    call push 1
    find Base
    get Player
    get privateState
    string last_purchase
    string id
    {item}
    string costs
    {costs}
    object 2
    set [index]
"""
BOUGHT = "arg\nget buildingReference\nget building\n"
WITH_RESOURCES = remember_purchase(BOUGHT + "get id", BOUGHT + "get costs")
WITH_CASH = remember_purchase(BOUGHT + "get id", "string c\n" + BOUGHT + "get cost_unit_cash\nobject 1")
FROM_COLLECTION = remember_purchase("arg", "string c\nload 2\nobject 1")

# Over the window of the store, as one more tab. "this" has the store
SHOW_PURCHASE = """
    this
    get storeWindow
    string last_purchase
    callvalue getChildByName 1
    iffalse new
    this
    get storeWindow
    this
    get storeWindow
    string last_purchase
    callvalue getChildByName 1
    call removeChild 1
new:
    find Base
    get Player
    get privateState
    string last_purchase
    get [index]
    iffalse over
    find Base
    get Player
    get privateState
    string last_purchase
    get [index]
    string costs
    get [index]
    store COSTS
    string
    store TEXT
""" + "".join(f"""
    load COSTS
    string {kind}
    get [index]
    iffalse no_{name}
    load TEXT
    iffalse first_{name}
    load TEXT
    string plus
    add
    store TEXT
first_{name}:
    load TEXT
    load COSTS
    string {kind}
    get [index]
    add
    string space
    add
    find Language
    string {name}
    callvalue getLiteral 1
    add
    store TEXT
no_{name}:
""" for kind, name in (("g", "gold"), ("w", "wood"), ("o", "oil"), ("s", "steel"), ("c", "cash"))) + """
    class SubCategory
    new SubCategory 0
    store TAB
    load TAB
    string last_purchase
    set name
    load TAB
    find Language
    string last_purchase_text
    find Base
    get Items
    get items
    find Base
    get Player
    get privateState
    string last_purchase
    get [index]
    string id
    get [index]
    callvalue getItem 1
    get name
    load TEXT
    array 2
    callvalue getLiteral 2
    call setText 1
    load TAB                // Black on gold
    call seleccionar 0
    load TAB
    get transform
    class ColorTransform
    byte 1
    byte 4
    byte 5
    divide
    byte 1
    byte 5
    divide
    new ColorTransform 3
    set colorTransform
    load TAB
    false
    set mouseEnabled
    load TAB
    false
    set mouseChildren
    load TAB
    byte 20
    set x
    load TAB
    byte -40
    set y
    this
    get storeWindow
    load TAB
    call addChild 1
"""

# A button to move what is selected, where no panel has anything: under the numbers. The original has what it does,
# but not the button. The place is relative to the button that takes it to the storage, at the other side
MOVE_BUTTON = """
    this
    get extendedPortrait
    get btPutInStorage
    iffalse over
    this
    get eElement
    find IsoBuilding
    istype
    iffalse over
    class ButtonSmallOnlyText
    new ButtonSmallOnlyText 0
    store 1
    load 1
    this
    get extendedPortrait
    get btPutInStorage
    get x
    short 358
    subtract
    set x
    load 1
    this
    get extendedPortrait
    get btPutInStorage
    get y
    byte 40
    add
    set y
    find GameStatic
    load 1
    get lbl
    find Language
    string MOVE
    callvalue getLiteral 1
    call setText 2
    load 1
    false
    set mouseChildren
    load 1
    true
    set buttonMode
    load 1
    find MouseEvent
    get CLICK
    this
    get moveItem
    call addEventListener 2
    this
    get extendedPortrait
    load 1
    call addChild 1
"""

def patch_panels(abc, names):
    method = Method(abc, 886, 466) # CmdBuy. What is free does not get here
    method.insert(285, assemble(WITH_RESOURCES, names))
    method.insert(248, assemble(WITH_CASH, names))
    abc = method.save(8)
    method = Method(abc, 6571, 44) # CmdBuyStoredItemCash, in the collection of units
    method.insert(29, assemble(FROM_COLLECTION, names))
    abc = method.save(8)
    # GuiManager.setMenu, when a tab of the store is opened, and updateFilterState, when the store is opened (it
    # keeps the tab that it had, so setMenu is not called)
    for number, length, at in ((694, 776, 22), (695, 108, 107)):
        method = Method(abc, number, length)
        code = SHOW_PURCHASE
        for i, name in enumerate(("COSTS", "TEXT", "TAB")):
            code = re.sub(rf"\b(load|store) {name}\b", rf"\1 {method.locals + i}", code)
        method.insert(at, assemble(code, names))
        method.locals += 3
        abc = method.save(8)
    method = Method(abc, 3431, 723) # RecuadroInfo.initBasicButtons
    method.insert(232, assemble(MOVE_BUTTON, names))
    return method.save(4)

# The thumbnails are twice as big as the original ones (see make_hd_sprites.py), shown at half the scale
DOUBLE = "byte 2\nmultiply"
HALF_SCALE = """
    store THUMB
    load THUMB
    byte 1
    byte 2
    divide
    set scaleX
    load THUMB
    byte 1
    byte 2
    divide
    set scaleY
    load THUMB
    true
    set smoothing
    load THUMB
"""
# Whatever the size of the file is, for the thumbnails that have only the original one
DRAW_THUMB = """
    class Matrix
    short 180
    load 4
    get width
    divide
    byte 0
    byte 0
    short 180
    load 4
    get height
    divide
    new Matrix 4
    call draw 2
"""

def patch_thumbs(abc, names):
    method = Method(abc, 2956, 272) # ThumbManager.getThumb
    half = assemble(HALF_SCALE.replace("THUMB", str(method.locals)), names)
    method.locals += 1
    for at, code in ((271, half), (252, half), (232, half), (171, assemble(DOUBLE, names)), (167, assemble(DOUBLE, names)),
                     (135, assemble("string hd\nadd", names))):
        method.insert(at, code)
    abc = method.save(8)
    method = Method(abc, 2958, 146) # ThumbManager.thumbLoaded
    method.skip(126, 130)
    method.insert(126, assemble(DRAW_THUMB, names))
    abc = method.save(9)
    method = Method(abc, 4009, 1346) # PopupQuestsMap.setElements. The only one that gives them a scale, and not a size
    method.insert(203, assemble("byte 2\ndivide", names))
    return method.save()

def patch_store(abc, names):
    method = Method(abc, 2930, 308) # ItemButtonLarge.<init>, which put the text of the ribbon after setItem
    method.skip(214, 251)
    abc = method.save()
    method = Method(abc, 2937, 1304) # ItemButtonLarge.setItem
    method.insert(1303, assemble(HIGHLIGHT, names))
    method.insert(782, assemble(FIT_PRICE, names))
    method.insert(757, assemble(SECOND_PRICE, names))
    method.insert(733, assemble(REMOVE_SECOND_PRICE, names))
    method.insert(527, assemble(REMOVE_INFO, names))
    abc = method.save(8)
    method = Method(abc, 2933, 99) # ItemButtonLarge.mouseOver
    method.insert(2, assemble(UNIT_INFO, names))
    abc = method.save(5)
    method = Method(abc, 3793, 826) # BuildingWindow.<init>
    method.insert(723, assemble(ADD_UNITS, names))
    return method.save()

def patch_abc(abc):
    abc, names = add_constants(abc)
    abc = patch_thumbs(patch_panels(patch_store(abc, names), names), names)
    abc = patch_missions(patch_areas(patch_dialogs(patch_placing(patch_popups(patch_saving(patch_speed(patch_attack(patch_zoom(abc))))), names))), names)
    abc = patch_missing(patch_attacks_left(abc, names), names)
    # The picture with the objects of the inventory was HD for a while, which broke the game (see make_hd_images).
    # With another address, the browsers that keep it do not use it
    abc = replace_once(abc, b"\x11collectibles3.png", b"\x13collectibles3.png?2")
    # String constant: length + text
    abc = replace_once(abc, b"\x06medium", b"\x04high")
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
