"""
Builds the HD buildings, characters and thumbnails (assets_hd/sprites and assets_hd/thumbs/hd).

A sprite is a SWF with the pictures of its animation, each one drawn by a shape. Here the pictures get twice the size,
and the shapes draw them at half the scale: for the game nothing changes, but when it zooms, or in the screen of a
phone, there are four times the pixels.

The biggest characters are left out. Each of their pictures is already big, and with four times the pixels one of them
alone would take hundreds of MB of the graphics card.

The thumbnails are plain pictures of 180x180. The client of tools/patch_client.py knows what to do with them.

    pip install pillow numpy ncnn
    python tools/make_hd_sprites.py <models dir> [--jobs 4]

<models dir> is the same one of make_hd_images.py. What is already made is not repeated.
"""
import argparse
import glob
import io
import os
import struct
import zlib
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image, ImageChops

from make_hd_images import MIN_PSNR, ROOT, bleed, init_worker, psnr, swf_tag, upscale

ASSETS, ASSETS_HD = os.path.join(ROOT, "assets"), os.path.join(ROOT, "assets_hd")
MAX_PIXELS = 1_600_000 # Of all the pictures of a sprite together
JPEG_QUALITY = 78
ALPHA_STEP = 16 # Fewer levels in the transparency of the borders, which nobody notices, take half the space
SHAPES = {2: 1, 22: 2, 32: 3, 83: 4} # DefineShape and its versions
MORPH_SHAPES = (46, 84)
BITMAPS = (20, 21, 35, 36)

class NotSupported(Exception):
    pass

def read_tags(body):
    o = ((body[0] >> 3) * 4 + 5 + 7) // 8 + 4
    tags = []
    header = body[:o]
    while o < len(body):
        code, size = struct.unpack_from("<H", body, o)[0] >> 6, struct.unpack_from("<H", body, o)[0] & 63
        o += 2
        if size == 63:
            size = struct.unpack_from("<I", body, o)[0]
            o += 4
        tags.append((code, body[o:o + size]))
        o += size
    return header, tags

class BitReader:
    def __init__(self, data, at):
        self.data, self.bit = data, at * 8

    def u(self, n):
        value = 0
        for _ in range(n):
            value = value << 1 | self.data[self.bit >> 3] >> (7 - (self.bit & 7)) & 1
            self.bit += 1
        return value

    def byte(self):
        "Where the next whole byte is"
        self.bit = (self.bit + 7) // 8 * 8
        return self.bit // 8

def write_bits(data, bit, n, value):
    for i in range(n):
        mask = 128 >> (bit + i & 7)
        if value >> (n - 1 - i) & 1:
            data[bit + i >> 3] |= mask
        else:
            data[bit + i >> 3] &= ~mask

def read_matrix(data, at):
    "Returns where its scales are, as (bit, size), and where it ends"
    bits, scales = BitReader(data, at), []
    for _ in range(2): # Scale and rotation
        if bits.u(1):
            n = bits.u(5)
            for _ in range(2):
                scales.append((bits.bit, n))
                bits.u(n)
    n = bits.u(5)
    bits.u(2 * n)
    return scales, bits.byte()

def read_styles(tag, at, version):
    "Returns [(bitmap id, scales of its matrix)] of the fills, and where the fills and the lines end"
    def count():
        return (tag[at], at + 1) if tag[at] < 255 else (struct.unpack_from("<H", tag, at + 1)[0], at + 3)
    color = 4 if version >= 3 else 3
    fills = []
    total, at = count()
    for _ in range(total):
        kind = tag[at]
        at += 1
        if kind == 0:
            at += color
        elif kind in (0x10, 0x12, 0x13):
            _, at = read_matrix(tag, at)
            at += 1 + (tag[at] & 15) * (1 + color) + (2 if kind == 0x13 else 0)
        elif 0x40 <= kind <= 0x43:
            bitmap = struct.unpack_from("<H", tag, at)[0]
            scales, at = read_matrix(tag, at + 2)
            fills.append((bitmap, scales))
        else:
            raise NotSupported(f"fill {kind}")
    total, at = count()
    for _ in range(total):
        at += 2
        if version == 4:
            flags = tag[at]
            at += 2 + (2 if flags >> 4 & 3 == 2 else 0)
            if flags & 8:
                raise NotSupported("lines with a fill")
        at += color
    return fills, at

def bitmap_fills(tag, version):
    "Returns [(bitmap id, scales of its matrix)] of a shape"
    at = 2
    for _ in range(2 if version == 4 else 1):
        bits = BitReader(tag, at)
        bits.u(4 * bits.u(5))
        at = bits.byte()
    fills, at = read_styles(tag, at + (version == 4), version)
    bits = BitReader(tag, at)
    fill_bits, line_bits = bits.u(4), bits.u(4)
    while True:
        if bits.u(1):
            straight, n = bits.u(1), bits.u(4) + 2
            if not straight:
                bits.u(4 * n)
            elif bits.u(1):
                bits.u(2 * n)
            else:
                bits.u(1 + n)
            continue
        flags = bits.u(5)
        if not flags:
            return fills
        if flags & 1:
            bits.u(2 * bits.u(5))
        bits.u(fill_bits * ((flags >> 1 & 1) + (flags >> 2 & 1)) + line_bits * (flags >> 3 & 1))
        if flags & 16: # There are more in the middle
            more, at = read_styles(tag, bits.byte(), version)
            fills += more
            bits = BitReader(tag, at)
            fill_bits, line_bits = bits.u(4), bits.u(4)

def jpeg(data):
    # Old tools wrote an end and a beginning before the real ones
    return Image.open(io.BytesIO(data[4:] if data[:4] == b"\xff\xd9\xff\xd8" else data)).convert("RGB")

def read_bitmap(code, tag):
    "Returns the colors, as in the file (premultiplied), and the transparency"
    if code == 21:
        return jpeg(tag[2:]), None
    if code == 35:
        size = struct.unpack_from("<I", tag, 2)[0]
        rgb = jpeg(tag[6:6 + size])
        return rgb, Image.frombytes("L", rgb.size, zlib.decompress(tag[6 + size:]))
    if tag[2] != 5:
        raise NotSupported("bitmap with a palette")
    size = struct.unpack_from("<HH", tag, 3)
    argb = np.frombuffer(zlib.decompress(tag[7:]), np.uint8).reshape(size[1], size[0], 4)
    return Image.fromarray(argb[..., 1:].copy()), Image.fromarray(argb[..., 0].copy()) if code == 36 else None

def hd_bitmap(code, tag):
    "Returns the tag with four times the pixels, or None if the result does not look like the original"
    rgb, alpha = read_bitmap(code, tag)
    solid = rgb
    if alpha:
        a = np.asarray(alpha).astype(np.float32)[..., None]
        straight = (np.asarray(rgb).astype(np.float32) * 255 / np.maximum(a, 1)).clip(0, 255).astype(np.uint8)
        solid = Image.fromarray(straight)
        solid.putalpha(alpha)
        solid = bleed(solid)
    hd = upscale(solid)
    if psnr(hd.resize(solid.size, Image.BOX), solid) < MIN_PSNR:
        return None
    buf = io.BytesIO()
    if not alpha:
        hd.save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True)
        return 21, tag[:2] + buf.getvalue()
    alpha = alpha.resize(hd.size, Image.LANCZOS).point(
        lambda a: 0 if a < ALPHA_STEP // 2 else 255 if a > 255 - ALPHA_STEP else round(a / ALPHA_STEP) * ALPHA_STEP)
    ImageChops.multiply(hd, Image.merge("RGB", (alpha,) * 3)).save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True)
    picture = buf.getvalue()
    return 35, tag[:2] + struct.pack("<I", len(picture)) + picture + zlib.compress(alpha.tobytes(), 9)

def hd_sprite(swf):
    body = zlib.decompress(swf[8:]) if swf[:3] == b"CWS" else swf[8:]
    header, tags = read_tags(body)
    bitmaps = {struct.unpack_from("<H", tag)[0]: i for i, (code, tag) in enumerate(tags) if code in BITMAPS}
    if sum(np.prod(read_bitmap(*tags[i])[0].size) for i in bitmaps.values()) > MAX_PIXELS:
        raise NotSupported("too big")
    shapes = {i: bitmap_fills(tag, SHAPES[code]) for i, (code, tag) in enumerate(tags) if code in SHAPES}
    used = {bitmap for fills in shapes.values() for bitmap, _ in fills}
    if any(code in MORPH_SHAPES for code, _ in tags):
        raise NotSupported("morph shapes")
    for code, tag in tags:
        if code == 76: # SymbolClass: those that the game can ask for by their name stay as they are
            at = 2
            for _ in range(struct.unpack_from("<H", tag)[0]):
                used.discard(struct.unpack_from("<H", tag, at)[0])
                at = tag.index(b"\0", at + 2) + 1
    done = set()
    for bitmap in sorted(used & bitmaps.keys()):
        result = hd_bitmap(*tags[bitmaps[bitmap]])
        if result:
            tags[bitmaps[bitmap]] = result
            done.add(bitmap)
    if not done:
        raise NotSupported("nothing to do")
    for i, fills in shapes.items():
        tag = bytearray(tags[i][1])
        for bitmap, scales in fills:
            if bitmap in done:
                if not scales:
                    raise NotSupported("fill without scale")
                for bit, n in scales: # Half, in the same place
                    value = BitReader(tag, 0)
                    value.bit = bit
                    value = value.u(n)
                    value -= (value >> n - 1) << n
                    write_bits(tag, bit, n, value // 2 & (1 << n) - 1)
        tags[i] = tags[i][0], bytes(tag)
    body = header + b"".join(swf_tag(code, tag) if len(tag) > 62 or code in BITMAPS else struct.pack("<H", code << 6 | len(tag)) + tag for code, tag in tags)
    return b"CWS" + swf[3:4] + struct.pack("<I", len(body) + 8) + zlib.compress(body, 9)

def process(path):
    thumb = path.endswith(".jpg")
    output = os.path.join(ASSETS_HD, "thumbs/hd" if thumb else "sprites", os.path.basename(path))
    if os.path.exists(output):
        return None
    try:
        if thumb:
            buf = io.BytesIO()
            upscale(Image.open(path).convert("RGB")).save(buf, "JPEG", quality=86, optimize=True)
            data = buf.getvalue()
        else:
            with open(path, "rb") as f:
                data = hd_sprite(f.read())
    except Exception as e:
        return f"SKIP {os.path.basename(path)}: {e or repr(e)}"
    with open(output + ".tmp", "wb") as f:
        f.write(data)
    os.replace(output + ".tmp", output)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models_dir")
    parser.add_argument("--jobs", type=int, default=os.cpu_count())
    parser.add_argument("--only", default="", help="only the files that contain this in their name")
    args = parser.parse_args()
    files = glob.glob(os.path.join(ASSETS, "thumbs", "*.jpg")) + glob.glob(os.path.join(ASSETS, "sprites", "*.swf"))
    files = sorted(f for f in files if args.only in os.path.basename(f))
    for folder in ("thumbs/hd", "sprites"):
        os.makedirs(os.path.join(ASSETS_HD, folder), exist_ok=True)
    with ProcessPoolExecutor(args.jobs, initializer=init_worker, initargs=(args.models_dir,)) as pool:
        for i, message in enumerate(pool.map(process, files), 1):
            if message:
                print(message, flush=True)
            if i % 50 == 0:
                print(f"{i}/{len(files)}", flush=True)
