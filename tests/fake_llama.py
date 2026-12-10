"""A stand-in for llama-server: replays scripted streamed answers over HTTP."""
import http.server
import json
import threading


class FakeLlama:
    def __init__(self, script):
        self.script = list(script)     # each item: list of SSE "delta" dicts for one reply
        self.requests = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"status":"ok"}')

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                deltas = outer.script.pop(0)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for d in deltas:
                    if "_finish" in d:      # the last chunk of a reply says why it ended ("stop", "length")
                        chunk = {"choices": [{"index": 0, "delta": {}, "finish_reason": d["_finish"]}]}
                    else:
                        chunk = {"choices": [{"index": 0, "delta": d}]}
                    self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def text(s, pieces=3):
    n = max(1, len(s) // pieces)
    return [{"content": s[i:i + n]} for i in range(0, len(s), n)]


def tool_call(name, args, idx=0, call_id="call_1"):
    raw = json.dumps(args)
    half = len(raw) // 2
    return [{"tool_calls": [{"index": idx, "id": call_id, "type": "function",
                             "function": {"name": name, "arguments": raw[:half]}}]},
            {"tool_calls": [{"index": idx, "function": {"arguments": raw[half:]}}]}]
