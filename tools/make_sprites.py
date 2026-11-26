"""
Builds the cat sprites in martin/assets/cat/ from photos of the cat.

This is a one-off tool for whoever wants to swap in another cat - the app
itself only needs the finished PNGs. Steps:

  1. cut the cat out of each photo with an ISNet background-removal model
     (ONNX, 1024x1024 input - e.g. the "medium" model that ships inside the
     npm package @imgly/background-removal-node),
  2. clean up props the model kept (a teddy bear, a carrier bag) with GrabCut,
     using hand-marked "definitely not cat" boxes,
  3. remove background colour from the soft fur edges, even out the colour of
     the different photos, crop, scale and record where the paws touch the
     ground.

Usage:
    pip install onnxruntime numpy pillow opencv-python-headless
    python tools/make_sprites.py --model medium.onnx --photos <folder> --out martin/assets/cat

The photo file names and the per-pose settings are in POSES below.
"""

import argparse
import json
import os

import numpy as np
from PIL import Image, ImageOps

try:
    import cv2
except ImportError:  # pragma: no cover - only needed when re-making the sprites
    cv2 = None

# name -> settings. "height" is the sprite height in pixels at 100% (the app
# scales it down for the size picked in Settings); they are chosen so the head
# is the same size in every pose. "bg_boxes" are (x0, y0, x1, y1) boxes in the
# original photo that contain no cat. "faces" is where the cat looks/walks.
POSES = {
    "sit": {"photo": "sit", "height": 380, "faces": "front", "thin_lines": True},
    "doze": {"photo": "doze", "height": 380, "faces": "front", "thin_lines": True, "align_to": "sit"},
    "lie": {"photo": "lie", "height": 290, "faces": "right"},
    "walk": {"photo": "walk", "height": 330, "faces": "front"},
    "stand": {"photo": "stand", "height": 640, "faces": "front"},
}
AVATAR = {"photo": "sit", "box": (590, 460, 1200, 1070)}   # square around the face

# Poses whose head turns towards the mouse pointer. In sprite pixels: `outline` goes
# around the head and ears (generous outside the cat - that part is see-through anyway),
# `neck_y` is where fur stays behind the head when it moves, `pivot` is the neck joint.
HEADS = {
    "sit": {"outline": [(95, 0), (333, 0), (333, 60), (296, 95), (291, 135), (263, 162), (220, 171),
                        (180, 163), (160, 140), (155, 100), (142, 80), (95, 45)],
            "neck_y": 105, "pivot": (220, 178)},
    "lie": {"outline": [(585, 0), (790, 0), (790, 60), (760, 105), (745, 135), (705, 160), (660, 169),
                        (630, 151), (617, 115), (612, 95), (590, 40)],
            "neck_y": 112, "pivot": (680, 186)},
}
REFERENCE = "sit"   # best-lit photo: the others are colour-matched to it


def load_photo(folder, stem):
    for name in os.listdir(folder):
        if name.startswith(stem) and name.lower().endswith((".jpg", ".jpeg", ".png")):
            return ImageOps.exif_transpose(Image.open(os.path.join(folder, name))).convert("RGB")
    raise SystemExit("photo %s not found in %s" % (stem, folder))


def cut_out(session, rgb):
    """Alpha matte (float 0..1, same size as the photo) from the ISNet model."""
    x = np.asarray(rgb.resize((1024, 1024), Image.BILINEAR), dtype=np.float32)
    x = ((x - 128.0) / 256.0).transpose(2, 0, 1)[None]
    out = session.run(["output"], {"input": x})[0][0, 0]
    a = Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8)).resize(rgb.size, Image.BILINEAR)
    return np.asarray(a, dtype=np.float32) / 255.0


def remove_props(rgb, alpha, boxes, polys=()):
    """GrabCut between the cat and props in the hand-marked boxes/polygons."""
    img = np.asarray(rgb)[:, :, ::-1].copy()
    mask = np.full(alpha.shape, cv2.GC_PR_BGD, np.uint8)
    mask[alpha > 0.5] = cv2.GC_PR_FGD
    core = cv2.erode((alpha > 0.97).astype(np.uint8), np.ones((25, 25), np.uint8))
    mask[core > 0] = cv2.GC_FGD
    mask[alpha < 0.02] = cv2.GC_BGD
    for x0, y0, x1, y1 in boxes:
        mask[y0:y1, x0:x1] = cv2.GC_BGD
    for poly in polys:
        cv2.fillPoly(mask, [np.int32(poly)], int(cv2.GC_BGD))
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    cv2.grabCut(img, mask, None, bgd, fgd, 6, cv2.GC_INIT_WITH_MASK)
    keep = np.isin(mask, (cv2.GC_FGD, cv2.GC_PR_FGD)).astype(np.uint8)
    keep = largest_component(keep)
    keep = cv2.GaussianBlur(keep.astype(np.float32), (0, 0), 2.5)
    return alpha * np.clip(keep * 1.6, 0, 1)


def largest_component(binary):
    n, labels, stats, _ = cv2.connectedComponentsWithStats(binary, 8)
    if n <= 1:
        return binary
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return (labels == biggest).astype(np.uint8)


def drop_thin_lines(alpha, width=13):
    """Removes thin stripes (tile grout, cables) touching the cat; fur edges stay soft."""
    solid = (alpha > 0.5).astype(np.uint8)
    opened = cv2.morphologyEx(solid, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (width, width)))
    near = cv2.dilate(largest_component(opened), np.ones((9, 9), np.uint8)).astype(np.float32)
    return alpha * cv2.GaussianBlur(near, (0, 0), 3)


def keep_main_blob(alpha):
    """Drops specks the model left away from the cat (soft edges are kept)."""
    blob = largest_component((alpha > 0.4).astype(np.uint8))
    near = cv2.dilate(blob, np.ones((41, 41), np.uint8)).astype(np.float32)
    return alpha * cv2.GaussianBlur(near, (0, 0), 6)


def defringe(rgb, alpha):
    """Replaces the colour of see-through edge pixels with the colour of nearby
    solid fur, so no carpet/blanket colour shows around the cat."""
    c = np.asarray(rgb, dtype=np.float32)
    solid = (alpha > 0.92).astype(np.float32)
    acc, wsum = np.zeros_like(c), np.zeros_like(solid)
    for sigma in (2, 6, 18, 50):
        w = cv2.GaussianBlur(solid, (0, 0), sigma)
        acc += cv2.GaussianBlur(c * solid[..., None], (0, 0), sigma) / sigma
        wsum += w / sigma
    fg = acc / np.maximum(wsum, 1e-6)[..., None]
    t = np.clip((alpha - 0.55) / 0.4, 0, 1)[..., None]   # solid fur keeps its own colour
    return c * t + fg * (1 - t)


def lab_stats(rgb, alpha):
    lab = cv2.cvtColor(np.clip(rgb, 0, 255).astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
    px = lab[alpha > 0.8]
    return lab, px.mean(0), px.std(0)


def match_colour(rgb, alpha, ref_mean, ref_std, strength=0.75):
    lab, mean, std = lab_stats(rgb, alpha)
    matched = (lab - mean) / np.maximum(std, 1) * ref_std + ref_mean
    lab = lab + (matched - lab) * strength
    return cv2.cvtColor(np.clip(lab, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB).astype(np.float32)


def fade_edges(alpha, sides, frac=0.18):
    h, w = alpha.shape
    if "left" in sides:
        alpha = alpha * np.clip(np.linspace(0, 1 / frac, w), 0, 1)[None, :]
    if "bottom" in sides:
        alpha = alpha * np.clip(np.linspace(1 / frac, 0, h), 0, 1)[:, None]
    return alpha


def align(src_rgb, dst_rgb):
    """Similarity transform that maps src onto dst (same scene, cat moved a bit)."""
    g1 = cv2.cvtColor(np.asarray(src_rgb), cv2.COLOR_RGB2GRAY)
    g2 = cv2.cvtColor(np.asarray(dst_rgb), cv2.COLOR_RGB2GRAY)
    sift = cv2.SIFT_create(4000)
    k1, d1 = sift.detectAndCompute(g1, None)
    k2, d2 = sift.detectAndCompute(g2, None)
    matches = cv2.BFMatcher().knnMatch(d1, d2, k=2)
    good = [m for m, n in matches if m.distance < 0.75 * n.distance]
    p1 = np.float32([k1[m.queryIdx].pt for m in good])
    p2 = np.float32([k2[m.trainIdx].pt for m in good])
    m, inliers = cv2.estimateAffinePartial2D(p1, p2, method=cv2.RANSAC, ransacReprojThreshold=4)
    print("    aligned with %d/%d matches" % (int(inliers.sum()), len(good)))
    return m


def finish(rgb, alpha, height, pad=6):
    a8 = (np.clip(alpha, 0, 1) * 255).astype(np.uint8)
    a8[a8 < 10] = 0
    img = Image.fromarray(np.dstack([np.clip(rgb, 0, 255).astype(np.uint8), a8]), "RGBA")
    box = Image.fromarray(a8).point(lambda v: 255 if v > 24 else 0).getbbox()
    img = img.crop(box)
    s = (height - 2 * pad) / img.height
    img = img.resize((max(1, round(img.width * s)), height - 2 * pad), Image.LANCZOS)
    out = Image.new("RGBA", (img.width + 2 * pad, height), (0, 0, 0, 0))
    out.paste(img, (pad, pad))
    return out


def ground(img):
    """Where the paws touch the floor: (x, y) in sprite pixels."""
    a = np.asarray(img)[:, :, 3] > 128
    rows = np.where(a.any(1))[0]
    ys, xs = np.nonzero(a)
    return int(xs.mean()), int(rows[-1])


def split_head(out_dir, pose, meta):
    """Cuts a pose into a body layer (head removed, the gap filled with fur) and a head
    layer, so the app can turn the head while the body stays still. Drawn together
    without moving, they give back the original picture."""
    spec = HEADS[pose]
    img = np.asarray(Image.open(os.path.join(out_dir, meta[pose]["file"])).convert("RGBA")).copy()
    h, w = img.shape[:2]
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.int32(spec["outline"])], 255)
    head_a = img[:, :, 3].astype(np.float32) * (mask / 255.0)
    # body: inside the outline, fur is kept below the neck line (same outline as before) and its
    # colour is painted in from the fur around it - never from the see-through background
    alpha = img[:, :, 3]
    unknown = ((mask > 0) | (alpha < 200)).astype(np.uint8) * 255
    rgb = cv2.cvtColor(img[:, :, :3], cv2.COLOR_RGB2BGR)
    filled = cv2.cvtColor(cv2.inpaint(rgb, unknown, 15, cv2.INPAINT_TELEA), cv2.COLOR_BGR2RGB)
    ys = np.arange(h, dtype=np.float32)[:, None]
    keep = np.clip((ys - spec["neck_y"]) / 12.0, 0, 1) * np.ones((1, w), np.float32)
    inside = mask > 0
    body = img.copy()
    body[inside, :3] = filled[inside]
    body_a = alpha.astype(np.float32)
    body_a[inside] = alpha[inside] * keep[inside]
    body[:, :, 3] = np.clip(body_a, 0, 255).astype(np.uint8)
    head = img.copy()
    head[:, :, 3] = np.clip(head_a, 0, 255).astype(np.uint8)
    x0, y0, x1, y1 = Image.fromarray(head[:, :, 3]).getbbox()
    Image.fromarray(body).save(os.path.join(out_dir, pose + "_body.png"), optimize=True)
    Image.fromarray(head[y0:y1, x0:x1]).save(os.path.join(out_dir, pose + "_head.png"), optimize=True)
    meta[pose]["head"] = {"body": pose + "_body.png", "head": pose + "_head.png", "x": int(x0), "y": int(y0),
                          "w": int(x1 - x0), "h": int(y1 - y0), "pivot": list(spec["pivot"])}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", help="ISNet ONNX model (not needed with --heads-only)")
    ap.add_argument("--photos")
    ap.add_argument("--out", required=True)
    ap.add_argument("--heads-only", action="store_true", help="only (re)make the turning-head layers")
    args = ap.parse_args()
    if args.heads_only:
        path = os.path.join(args.out, "cat.json")
        with open(path) as f:
            meta = json.load(f)
        for pose in HEADS:
            split_head(args.out, pose, meta)
        with open(path, "w") as f:
            json.dump(meta, f, indent=1)
        print("head layers ->", args.out)
        return
    import onnxruntime as ort
    session = ort.InferenceSession(args.model)
    os.makedirs(args.out, exist_ok=True)

    ref_rgb = load_photo(args.photos, REFERENCE)
    _, ref_mean, ref_std = lab_stats(np.asarray(ref_rgb, np.float32), cut_out(session, ref_rgb))

    meta, cache = {}, {}
    for name, p in POSES.items():
        print("  " + name)
        rgb = load_photo(args.photos, p["photo"])
        alpha = cut_out(session, rgb)
        if "align_to" in p:   # warp onto the partner photo so the two cross-fade cleanly
            base = cache[p["align_to"]]
            m = align(rgb, base["photo"])
            size = base["photo"].size
            rgb = Image.fromarray(cv2.warpAffine(np.asarray(rgb), m, size, flags=cv2.INTER_CUBIC,
                                                 borderMode=cv2.BORDER_REPLICATE))
            alpha = cv2.warpAffine(alpha, m, size, flags=cv2.INTER_LINEAR)
            alpha = np.maximum(alpha, base["alpha"]) if p.get("union") else alpha
        if p.get("bg_boxes") or p.get("bg_polys"):
            alpha = remove_props(rgb, alpha, p.get("bg_boxes", []), p.get("bg_polys", []))
            for poly in p.get("bg_polys", []):   # and nothing of the prop may survive the matting
                hole = np.ones_like(alpha)
                cv2.fillPoly(hole, [np.int32(poly)], 0.0)
                alpha *= cv2.GaussianBlur(hole, (0, 0), 3)
        for (x0, y0, x1, y1), kind, thr in p.get("reject", []):
            c = np.asarray(rgb, np.float32)[y0:y1, x0:x1]
            warmth = c[..., 0] - c[..., 2]
            bad = warmth < thr if kind == "cool" else warmth > thr
            bad = cv2.dilate(bad.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
            alpha[y0:y1, x0:x1][bad] = 0
        if p.get("thin_lines"):   # floor-tile grout lines the model kept: open them away
            alpha = drop_thin_lines(alpha)
        alpha = keep_main_blob(alpha)
        if p.get("fuzz"):
            alpha = np.where(alpha * 255 < p["fuzz"], 0, alpha)
        colour = defringe(rgb, alpha)
        colour = match_colour(colour, alpha, ref_mean, ref_std)
        if p.get("edge_fade"):
            alpha = fade_edges(alpha, p["edge_fade"])
        cache[name] = {"photo": rgb, "alpha": alpha}
        if "align_to" in p:   # crop both of a pair with the same box so they line up
            box_alpha = np.maximum(alpha, cache[p["align_to"]]["alpha"])
        else:
            box_alpha = alpha
        cache[name]["box_alpha"] = box_alpha
        img = finish_pair(colour, alpha, box_alpha, p["height"])
        img.save(os.path.join(args.out, name + ".png"), optimize=True)
        gx, gy = ground(img)
        meta[name] = {"file": name + ".png", "w": img.width, "h": img.height,
                      "ground_x": gx, "ground_y": gy, "faces": p["faces"]}

    # a pair must share one crop box: redo the first of each pair with the union box
    for name, p in POSES.items():
        if "align_to" in p:
            first = p["align_to"]
            c = cache[first]
            colour = match_colour(defringe(c["photo"], c["alpha"]), c["alpha"], ref_mean, ref_std)
            img = finish_pair(colour, c["alpha"], cache[name]["box_alpha"], POSES[first]["height"])
            img.save(os.path.join(args.out, first + ".png"), optimize=True)
            gx, gy = ground(img)
            meta[first].update(w=img.width, h=img.height, ground_x=gx, ground_y=gy)

    # round face picture for the chat box, tray and the .exe icon
    rgb = load_photo(args.photos, AVATAR["photo"]).crop(AVATAR["box"]).resize((256, 256), Image.LANCZOS)
    mask = Image.new("L", (1024, 1024), 0)
    from PIL import ImageDraw
    ImageDraw.Draw(mask).ellipse((8, 8, 1016, 1016), fill=255)
    rgb.putalpha(mask.resize((256, 256), Image.LANCZOS))
    rgb.save(os.path.join(args.out, "avatar.png"), optimize=True)
    for pose in HEADS:
        split_head(args.out, pose, meta)
    with open(os.path.join(args.out, "cat.json"), "w") as f:
        json.dump(meta, f, indent=1)
    print("done ->", args.out)


def finish_pair(colour, alpha, box_alpha, height, pad=6):
    """Like finish(), but crops with box_alpha (so two sprites can share a box)."""
    a8 = (np.clip(alpha, 0, 1) * 255).astype(np.uint8)
    a8[a8 < 10] = 0
    img = Image.fromarray(np.dstack([np.clip(colour, 0, 255).astype(np.uint8), a8]), "RGBA")
    box = Image.fromarray((box_alpha > 0.1).astype(np.uint8) * 255).getbbox()
    img = img.crop(box)
    s = (height - 2 * pad) / img.height
    img = img.resize((max(1, round(img.width * s)), height - 2 * pad), Image.LANCZOS)
    out = Image.new("RGBA", (img.width + 2 * pad, height), (0, 0, 0, 0))
    out.paste(img, (pad, pad))
    return out


if __name__ == "__main__":
    main()
