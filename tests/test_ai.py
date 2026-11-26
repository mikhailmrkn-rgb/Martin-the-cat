import json
import os
import threading
import time
import zipfile

import pytest

from fake_llama import FakeLlama, text, tool_call
from martin.ai import agent, download, models, server, tools


@pytest.fixture
def aidir(tmp_path, monkeypatch):
    monkeypatch.setenv("MARTIN_AI_DIR", str(tmp_path / "ai"))
    return tmp_path


# ---- tools ---------------------------------------------------------------------------
def test_tool_schemas_are_valid():
    schemas = tools.openai_schemas()
    assert len(schemas) == len(tools.TOOLS) >= 18
    for s in schemas:
        f = s["function"]
        assert f["name"] and f["description"]
        assert set(f["parameters"]["required"]) <= set(f["parameters"]["properties"])
    assert all(t["input_schema"]["type"] == "object" for t in tools.anthropic_schemas())
    assert len(json.dumps(schemas)) < 9000     # keep the prompt small for a 4B model


@pytest.mark.parametrize("expr,want", [("23*47", "1081"), ("(5+3)**2", "64"), ("2^10", "1024"), ("2,5*4", "10"),
                                       ("15% of 80", "12"), ("sqrt(16)", "4"), ("max(3, 7)", "7")])
def test_calculate(expr, want):
    assert tools.execute("calculate", {"expression": expr}, tools.ToolContext()).endswith("= " + want)


def test_calculate_refuses_code():
    for bad in ("__import__('os')", "open('x')", "9**99999", "factorial(10**6)"):
        assert tools.execute("calculate", {"expression": bad}, tools.ToolContext()).startswith("error")


def test_execute_checks_arguments_and_dry_run():
    ctx = tools.ToolContext()
    assert tools.execute("nope", {}, ctx).startswith("error")
    assert tools.execute("open_app", {}, ctx) == "error: missing name"
    assert tools.execute("open_app", "notepad", ctx).startswith("error")
    ctx.dry_run = True
    assert tools.execute("open_app", {"name": "notepad"}, ctx).startswith("(dry run)")
    assert "= 4" in tools.execute("calculate", {"expression": "2+2"}, ctx)   # read-only: still runs


def test_files_notes_and_risky_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(tools.winapi, "known_folder", lambda name: str(tmp_path / name.capitalize()))
    (tmp_path / "Documents").mkdir()
    (tmp_path / "Downloads").mkdir()
    (tmp_path / "Downloads" / "Tax return 2026.pdf").write_bytes(b"%PDF")
    (tmp_path / "Downloads" / "setup.exe").write_bytes(b"MZ")
    ctx = tools.ToolContext()
    out = tools.execute("write_note", {"title": "Shopping: list?", "text": "milk\nкефир"}, ctx)
    path = out.split("to ", 1)[1].rstrip(".")
    assert os.path.basename(path) == "Shopping list.txt"
    assert tools.execute("read_file", {"path": path}, ctx) == "milk\nкефир"
    found = tools.execute("find_files", {"name": "tax"}, ctx)
    assert "Tax return 2026.pdf" in found
    assert "Shopping list.txt" in tools.execute("find_files", {"name": "*.txt"}, ctx)
    asked = []
    ctx.confirm = lambda q: asked.append(q) or False
    out = tools.execute("open_path", {"path": str(tmp_path / "Downloads" / "setup.exe")}, ctx)
    assert asked and "said no" in out
    assert tools.execute("open_website", {"url": "file:///C:/x"}, ctx).startswith("error")


def test_powershell_needs_permission_and_a_yes(monkeypatch):
    ctx = tools.ToolContext()
    ctx.allow_commands = False
    assert "turned off" in tools.execute("run_powershell", {"command": "dir"}, ctx)
    ctx.allow_commands = True
    monkeypatch.setattr(tools.winapi, "IS_WINDOWS", True)
    assert "said no" in tools.execute("run_powershell", {"command": "Remove-Item x"}, ctx)


def test_best_app_matching():
    apps = [("Spotify", "Spotify.exe"), ("Microsoft Word", "word"), ("Google Chrome", "chrome"),
            ("Steam", "steam"), ("Microsoft Edge", "edge")]
    assert tools.best_app("spotify", apps)[0] == "Spotify"
    assert tools.best_app("word", apps)[0] == "Microsoft Word"
    assert tools.best_app("chrome", apps)[0] == "Google Chrome"
    assert tools.best_app("spotfy", apps)[0] == "Spotify"
    assert tools.best_app("photoshop", apps) is None


# ---- the server connection and the agent loop -------------------------------------------
def make_server(fake):
    s = server.LocalServer("qwen3.5-4b", use_gpu=False)
    s.port = fake.port
    s.running = lambda: True
    s.ensure_started = lambda status=None: None
    return s


def test_streamed_tool_calls_are_put_together():
    fake = FakeLlama([text("Opening ") + tool_call("open_app", {"name": "Spotify"}) +
                      tool_call("set_reminder", {"minutes": 5, "message": "tea"}, idx=1, call_id="c2")])
    try:
        seen = []
        out, calls = make_server(fake).chat([{"role": "user", "content": "hi"}], tools.openai_schemas(),
                                            on_text=seen.append)
        assert out == "Opening " and seen[-1] == "Opening "
        assert [c["name"] for c in calls] == ["open_app", "set_reminder"]
        assert json.loads(calls[0]["arguments"]) == {"name": "Spotify"} and calls[1]["id"] == "c2"
        body = fake.requests[0]
        assert body["stream"] and body["tool_choice"] == "auto"
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
    finally:
        fake.close()


def run_assistant(fake, prompt, ctx=None, settings=None):
    ctx = ctx or tools.ToolContext()
    events, done = [], threading.Event()

    def emit(kind, data):
        events.append((kind, data))
        if kind in ("done", "error"):
            done.set()
    a = agent.Assistant(lambda n, args: tools.execute(n, args, ctx), emit)
    a.server = make_server(fake)
    a._local_server = lambda s: a.server
    assert a.ask(prompt, dict({"brain": "local", "model": "qwen3.5-4b", "status": "idle"}, **(settings or {})))
    assert done.wait(10)
    return a, events


def test_agent_runs_tools_then_answers():
    fake = FakeLlama([tool_call("calculate", {"expression": "23*47"}),
                      text("<think>hmm</think>It's 1081, mrrp!")])
    try:
        a, events = run_assistant(fake, "what's 23 times 47?")
        assert events[-1] == ("done", "It's 1081, mrrp!")
        assert ("tool", ("calculate", {"expression": "23*47"})) in events
        assert all("<think>" not in d for k, d in events if k == "delta")
        second = fake.requests[1]["messages"]
        assert second[0]["role"] == "system" and "Martin" in second[0]["content"]
        assert second[-2]["tool_calls"][0]["function"]["name"] == "calculate"
        assert second[-1] == {"role": "tool", "tool_call_id": "call_1", "content": "23*47 = 1081"}
        assert [m["role"] for m in a._history] == ["user", "assistant", "tool", "assistant"]
    finally:
        fake.close()


def test_agent_gives_up_after_too_many_steps():
    fake = FakeLlama([tool_call("system_info", {})] * agent.MAX_STEPS)
    try:
        _, events = run_assistant(fake, "loop forever")
        assert events[-1][0] == "done" and "tangled" in events[-1][1]
    finally:
        fake.close()


def test_bad_tool_arguments_go_back_to_the_model():
    fake = FakeLlama([[{"tool_calls": [{"index": 0, "id": "x", "function": {"name": "open_app",
                                                                               "arguments": "{oops"}}]}],
                      text("Sorry!")])
    try:
        _, events = run_assistant(fake, "open it")
        assert fake.requests[1]["messages"][-1]["content"].startswith("error")
        assert events[-1] == ("done", "Sorry!")
    finally:
        fake.close()


def test_history_is_trimmed_to_whole_turns():
    hist = [{"role": "user"}, {"role": "assistant"}] * 20 + [{"role": "tool"}]
    out = agent._trim(hist)
    assert len(out) <= agent.KEEP_MESSAGES and out[0]["role"] == "user"


# ---- downloads ---------------------------------------------------------------------------
class Files:
    """A tiny HTTP file server that supports Range requests (and can cut a download short)."""

    def __init__(self, files):
        import http.server
        outer = self
        self.files, self.cut_after = files, None

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                data = outer.files.get(self.path)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                start = 0
                rng = self.headers.get("Range")
                if rng:
                    start = int(rng.split("=")[1].split("-")[0])
                    self.send_response(206)
                else:
                    self.send_response(200)
                body = data[start:]
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if outer.cut_after:
                    self.wfile.write(body[:outer.cut_after])
                    outer.cut_after = None
                    return
                self.wfile.write(body)
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]


def test_download_resumes(tmp_path):
    blob = os.urandom(3 * download.CHUNK + 123)
    srv = Files({"/model.gguf": blob})
    srv.cut_after = download.CHUNK + 7
    dest = str(tmp_path / "m" / "model.gguf")
    with pytest.raises(IOError):
        download.fetch(srv.url + "/model.gguf", dest)
    assert os.path.getsize(dest + ".part") == download.CHUNK + 7
    seen = []
    download.fetch(srv.url + "/model.gguf", dest, progress=lambda d, t: seen.append((d, t)))
    assert open(dest, "rb").read() == blob and seen[-1] == (len(blob), len(blob))
    srv.httpd.shutdown()


def test_cancel_stops_a_download(tmp_path):
    srv = Files({"/big": os.urandom(4 * download.CHUNK)})
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(download.Cancelled):
        download.fetch(srv.url + "/big", str(tmp_path / "big"), cancel=cancel)
    srv.httpd.shutdown()


def test_runtime_zip_is_unpacked_safely(aidir, monkeypatch):
    def fake_fetch(url, dest, progress=None, cancel=None):
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("llama-server.exe", b"MZ")
            z.writestr("ggml.dll", b"MZ")
        return dest
    monkeypatch.setattr(download, "fetch", fake_fetch)
    exe = download.install_runtime("cpu")
    assert exe.endswith("llama-server.exe") and models.server_exe("cpu") == exe
    assert models.installed_variant("vulkan") == "cpu"

    def evil_fetch(url, dest, progress=None, cancel=None):
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("../evil.exe", b"MZ")
        return dest
    monkeypatch.setattr(download, "fetch", evil_fetch)
    with pytest.raises(IOError):
        download.install_runtime("vulkan")


def test_model_file_name_is_looked_up(monkeypatch):
    class R:
        def __init__(self, data):
            self.data = data

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return json.dumps(self.data).encode()
    files = {"siblings": [{"rfilename": "Qwen3.5-4B-UD-Q4_K_XL.gguf"}, {"rfilename": "mmproj-F16.gguf"},
                          {"rfilename": "Qwen3.5-4B-q4_k_m.gguf"}]}
    monkeypatch.setattr(download, "_open", lambda url, headers=None, timeout=30: R(files))
    assert download.resolve_model_url("qwen3.5-4b").endswith("/unsloth/Qwen3.5-4B-GGUF/resolve/main/"
                                                             "Qwen3.5-4B-q4_k_m.gguf")

    def offline(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(download, "_open", offline)
    assert download.resolve_model_url("qwen3.5-4b").endswith("/Qwen3.5-4B-Q4_K_M.gguf")


def test_ready_needs_a_real_model_file(aidir):
    assert not models.ready("qwen3.5-4b")
    path = models.model_path("qwen3.5-4b")
    os.makedirs(os.path.dirname(path))
    with open(path, "wb") as f:
        f.write(b"NOPE" + b"\0" * 10)
    assert not models.model_installed("qwen3.5-4b")
