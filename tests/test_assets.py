import json
import os
import struct

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "martin", "assets", "cat")


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", head[16:24])


def test_sprites_match_metadata():
    meta = json.load(open(os.path.join(ASSETS, "cat.json")))
    for pose in ("sit", "doze", "lie", "walk", "stand"):
        m = meta[pose]
        assert png_size(os.path.join(ASSETS, m["file"])) == (m["w"], m["h"])
        assert 0 < m["ground_x"] < m["w"] and m["h"] * 0.8 < m["ground_y"] <= m["h"]
        assert m["faces"] in ("left", "right", "front")
    assert (meta["sit"]["w"], meta["sit"]["h"]) == (meta["doze"]["w"], meta["doze"]["h"])   # swapped in place
    assert png_size(os.path.join(ASSETS, "avatar.png")) == (256, 256)


def test_head_turn_frames_fit_the_photo():
    pytest = __import__("pytest")
    pytest.importorskip("PySide6.QtGui")
    from PySide6.QtGui import QImage, QPainter
    meta = json.load(open(os.path.join(ASSETS, "cat.json")))
    for pose in ("sit", "lie"):
        t = meta[pose]["turn"]
        assert len(t["frames"]) == len(t["yaws"]) == len(t["eye_centers"]) and 0.0 in t["yaws"]
        x, y, w, h = t["rect"]
        orig = QImage(os.path.join(ASSETS, meta[pose]["file"])).convertToFormat(QImage.Format_ARGB32)
        assert x >= 0 and y >= 0 and x + w <= orig.width() and y + h <= orig.height()
        for e in t["eyes"]:
            for kind in ("pupil",):
                assert os.path.exists(os.path.join(ASSETS, e[kind]["file"]))
        frame = QImage(os.path.join(ASSETS, t["frames"][t["yaws"].index(0.0)]))
        assert (frame.width(), frame.height()) == (w, h)
        out = orig.copy()
        p = QPainter(out)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.drawImage(x, y, frame)
        p.end()
        diff, n = 0, 0
        for yy in range(0, orig.height(), 3):
            for xx in range(0, orig.width(), 3):
                if any(((xx - e["c"][0]) / e["r"][0]) ** 2 + ((yy - e["c"][1]) / e["r"][1]) ** 2 <= 1.6
                       for e in t["eyes"]):
                    continue           # the pupils are drawn separately
                a, b = orig.pixelColor(xx, yy), out.pixelColor(xx, yy)
                if a.alpha() > 200:
                    diff += abs(a.red() - b.red()) + abs(a.alpha() - b.alpha())
                    n += 1
        assert diff / n < 3, (pose, diff / n)   # looking straight ahead = the photo
