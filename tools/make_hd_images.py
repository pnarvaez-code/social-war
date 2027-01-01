"""
Builds the HD picture set used by the game (assets_hd/) out of assets/images.

The game lays many pictures out at their native size, so a bigger JPG/PNG would
break the interface. Each picture is upscaled 2x and then wrapped in a tiny SWF
which reports the ORIGINAL size but carries four times the pixels. Flash's Loader
looks at the content and not at the extension, so the URL can stay the same.

assets/thumbs is left out on purpose: the game copies thumbnails into a fixed
90x90 bitmap, so bigger ones would be cropped.

    pip install pillow numpy ncnn
    python tools/make_hd_images.py <models dir> [--jobs 4]

<models dir> is the "models" folder of the Real-ESRGAN ncnn release:
https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0
"""
import argparse
import glob
import io
import os
import struct
import zlib
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image, ImageChops, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "assets", "images")
DST = os.path.join(ROOT, "assets_hd", "images")
MODEL = "realesr-animevideov3-x2"
SCALE = 2
LEFT_OUT = {"collectibles3.png"}  # the game cuts it in pieces, so it has to be a picture and not a SWF
MIN_PSNR = 24  # a result that does not look like its original is discarded

#######
# SWF #
#######

class Bits:
    def __init__(self):
        self.b = ""

    def u(self, value, n):
        self.b += format(value, f"0{n}b") if n else ""
        return self

    def s(self, value, n):
        return self.u(value & ((1 << n) - 1), n)

    def out(self):
        b = self.b + "0" * (-len(self.b) % 8)
        return bytes(int(b[i:i + 8], 2) for i in range(0, len(b), 8))

def swf_rect(w, h):
    n = max(w, h).bit_length() + 1
    return Bits().u(n, 5).s(0, n).s(w, n).s(0, n).s(h, n).out()

def swf_tag(code, data):
    return struct.pack("<HI", (code << 6) | 63, len(data)) + data

def wrap_in_swf(img, w, h, quality=88):
    "Returns a SWF that looks like a w x h picture but contains the whole img"
    buf = io.BytesIO()
    if img.mode == "RGBA":
        a = img.getchannel("A")
        # DefineBitsJPEG3, colours are premultiplied
        rgb = ImageChops.multiply(img.convert("RGB"), Image.merge("RGB", (a, a, a)))
        rgb.save(buf, "JPEG", quality=92, subsampling=0)
        jpg = buf.getvalue()
        bitmap = swf_tag(35, struct.pack("<HI", 1, len(jpg)) + jpg + zlib.compress(a.tobytes(), 9))
    else:
        img.save(buf, "JPEG", quality=quality, optimize=True)
        bitmap = swf_tag(21, struct.pack("<H", 1) + buf.getvalue())

    W, H = w * 20, h * 20  # twips
    # bitmap fill matrix
    sx, sy = round(W / img.width * 65536), round(H / img.height * 65536)
    n = max(sx, sy).bit_length() + 1
    matrix = Bits().u(1, 1).u(n, 5).s(sx, n).s(sy, n).u(0, 1).u(0, 5).out()
    # a rectangle
    edges = Bits().u(1, 4).u(0, 4)
    edges.u(0, 1).u(0b00101, 5).u(0, 5).u(1, 1)  # move to (0, 0), use fill 1
    for dx, dy in ((W, 0), (0, H), (-W, 0), (0, -H)):
        d = dx or dy
        k = max(2, abs(d).bit_length() + 1)
        edges.u(0b11, 2).u(k - 2, 4).u(0, 1).u(1 if dy else 0, 1).s(d, k)
    edges.u(0, 6)
    shape = swf_tag(32, struct.pack("<H", 2) + swf_rect(W, H) + b"\x01\x41" + struct.pack("<H", 1) + matrix + b"\x00" + edges.out())
    place = swf_tag(26, b"\x06" + struct.pack("<HH", 1, 2) + b"\x00")
    body = swf_rect(W, H) + struct.pack("<BBH", 0, 30, 1) + swf_tag(69, struct.pack("<I", 8)) + bitmap + shape + place + swf_tag(1, b"") + swf_tag(0, b"")
    return b"FWS\x0a" + struct.pack("<I", len(body) + 8) + body

###########
# UPSCALE #
###########

_net = None

def init_worker(models_dir):
    global _net
    import ncnn
    _net = ncnn.Net()
    _net.opt.use_vulkan_compute = False
    _net.opt.num_threads = 1
    _net.load_param(os.path.join(models_dir, MODEL + ".param"))
    _net.load_model(os.path.join(models_dir, MODEL + ".bin"))

def upscale(rgb, pad=8):
    import ncnn
    a = np.pad(np.asarray(rgb), ((pad, pad), (pad, pad), (0, 0)), "edge").astype(np.float32) / 255
    chw = np.ascontiguousarray(a.transpose(2, 0, 1))
    mat = ncnn.Mat(chw).clone()  # ncnn.Mat() does not own the numpy buffer
    ex = _net.create_extractor()
    ex.input("data", mat)
    _, out = ex.extract("output")
    out = np.array(out).transpose(1, 2, 0)
    p = pad * SCALE
    return Image.fromarray((out[p:-p, p:-p].clip(0, 1) * 255 + .5).astype(np.uint8))

def bleed(rgba):
    "Extends the colours under the transparent pixels, to avoid dark fringes"
    a = rgba.getchannel("A")
    solid = Image.composite(rgba.convert("RGB"), Image.new("RGB", rgba.size), a)
    result = np.asarray(rgba.convert("RGB")).astype(np.float32)
    todo = np.asarray(a) < 255
    for r in (16, 6, 2):
        c = np.asarray(solid.filter(ImageFilter.GaussianBlur(r))).astype(np.float32)
        w = np.asarray(a.filter(ImageFilter.GaussianBlur(r))).astype(np.float32)[..., None] / 255
        ok = todo & (w[..., 0] > .05)
        result[ok] = (c / np.maximum(w, .05))[ok]
    return Image.fromarray(result.clip(0, 255).astype(np.uint8))

def psnr(a, b):
    mse = np.mean((np.asarray(a, np.float32) - np.asarray(b, np.float32)) ** 2)
    return 99 if mse == 0 else 10 * np.log10(255 ** 2 / mse)

def process(path):
    name = os.path.relpath(path, SRC)
    dst = os.path.join(DST, name)
    if os.path.exists(dst):
        return None
    try:
        src = Image.open(path)
        src.load()
    except Exception as e:
        return f"SKIP {name}: {e}"
    alpha = None
    if src.mode in ("RGBA", "LA", "P"):
        src = src.convert("RGBA")
        if src.getchannel("A").getextrema()[0] < 255:
            alpha = src.getchannel("A")
    rgb = bleed(src) if alpha else src.convert("RGB")
    hd = upscale(rgb)
    score = psnr(hd.resize(rgb.size, Image.BOX), rgb)
    if score < MIN_PSNR:
        return f"SKIP {name}: PSNR {score:.1f}"
    if alpha:
        hd.putalpha(alpha.resize(hd.size, Image.LANCZOS))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst + ".tmp", "wb") as f:
        f.write(wrap_in_swf(hd, *src.size))
    os.replace(dst + ".tmp", dst)
    return None

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models_dir")
    parser.add_argument("--jobs", type=int, default=os.cpu_count())
    args = parser.parse_args()
    files = sorted(f for f in glob.glob(os.path.join(SRC, "**", "*"), recursive=True) if f.endswith((".jpg", ".png")) and os.path.basename(f) not in LEFT_OUT)
    with ProcessPoolExecutor(args.jobs, initializer=init_worker, initargs=(args.models_dir,)) as pool:
        for i, message in enumerate(pool.map(process, files), 1):
            if message:
                print(message, flush=True)
            if i % 50 == 0:
                print(f"{i}/{len(files)}", flush=True)
