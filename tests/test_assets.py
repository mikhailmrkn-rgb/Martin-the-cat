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
