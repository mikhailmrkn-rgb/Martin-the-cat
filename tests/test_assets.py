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


def test_head_layers_put_back_together_give_the_original():
    pytest = __import__("pytest")
    pytest.importorskip("PySide6.QtGui")
    from PySide6.QtGui import QImage, QPainter
    meta = json.load(open(os.path.join(ASSETS, "cat.json")))
    for pose in ("sit", "lie"):
        info = meta[pose]["head"]
        orig = QImage(os.path.join(ASSETS, meta[pose]["file"])).convertToFormat(QImage.Format_ARGB32)
        body = QImage(os.path.join(ASSETS, info["body"]))
        head = QImage(os.path.join(ASSETS, info["head"]))
        assert (body.width(), body.height()) == (orig.width(), orig.height())
        assert (head.width(), head.height()) == (info["w"], info["h"])
        out = QImage(orig.size(), QImage.Format_ARGB32)
        out.fill(0)
        p = QPainter(out)
        p.drawImage(0, 0, body)
        p.drawImage(info["x"], info["y"], head)
        p.end()
        diff, n = 0, 0
        for y in range(0, orig.height(), 3):
            for x in range(0, orig.width(), 3):
                a, b = orig.pixelColor(x, y), out.pixelColor(x, y)
                if a.alpha() > 200:
                    diff += abs(a.red() - b.red()) + abs(a.alpha() - b.alpha())
                    n += 1
        assert diff / n < 4, (pose, diff / n)     # the same picture, give or take the soft edges
