"""A stand-in for sd-server: the same job API (submit, poll, cancel), with scripted progress."""
import base64
import http.server
import json
import threading



def make_png(w=64, h=64, color=(200, 60, 50)):
    """A valid solid-colour PNG (with a gradient so it isn't perfectly flat)."""
    import struct
    import zlib
    raw = b"".join(b"\x00" + b"".join(bytes((min(255, color[0] + x), color[1], min(255, color[2] + y)))
                                      for x in range(w)) for y in range(h))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


PNG_B64 = base64.b64encode(make_png()).decode()


def stage(name, completed=None, total=None, detail="", pass_=0):
    return {"status": "generating", "progress": {"stage": name, "detail": detail, "pass": pass_,
                                                   "completed": completed, "total": total}}


COMPLETED = {"status": "completed", "result": {"output_format": "png",
                                               "images": [{"index": 0, "b64_json": PNG_B64}]}}
FAILED = {"status": "failed", "result": None, "error": {"code": "generation_failed", "message": "out of memory"}}
NORMAL = [{"status": "queued", "progress": {"stage": "queued"}}, stage("preparing"), stage("preparing"),
          stage("conditioning", detail="positive_prompt"), stage("sampling", 0, 1, pass_=1),
          stage("sampling", 0, 1, pass_=1), stage("vae_decode"), stage("encoding", 0, 1, detail="image"), COMPLETED]


class FakeSD:
    def __init__(self, jobs=None):
        self.jobs = [list(j) for j in (jobs or [NORMAL])]     # one script per submitted job
        self.requests = []
        self.polls = {}
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                outer.requests.append(("GET", self.path, None))
                if self.path == "/sdcpp/v1/capabilities":
                    return self._send(200, {"model": "fake"})
                jid = self.path.rsplit("/", 1)[-1]
                n = int(jid.split("_")[1]) - 1
                script = outer.jobs[min(n, len(outer.jobs) - 1)]
                i = outer.polls.get(jid, 0)
                outer.polls[jid] = i + 1
                self._send(200, dict(script[min(i, len(script) - 1)], id=jid, kind="img_gen"))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                outer.requests.append(("POST", self.path, body))
                if self.path == "/sdcpp/v1/img_gen":
                    n = sum(1 for m, p, _ in outer.requests if m == "POST" and p == "/sdcpp/v1/img_gen")
                    return self._send(202, {"id": "job_%d" % n, "kind": "img_gen", "status": "queued",
                                            "poll_url": "/sdcpp/v1/jobs/job_%d" % n})
                self._send(200, {"cancel_requested": True})

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def submitted(self):
        return [b for m, p, b in self.requests if m == "POST" and p == "/sdcpp/v1/img_gen"]

    def close(self):
        self.httpd.shutdown()


def png_bytes():
    return base64.b64decode(PNG_B64)
