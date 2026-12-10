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
    assert len(json.dumps(schemas)) < 13000    # keep the prompt small for a 4B model (~3.5k of 16k tokens)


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


def test_agent_asks_for_a_final_answer_after_too_many_steps():
    fake = FakeLlama([tool_call("system_info", {})] * agent.LOCAL_STEPS + [text("Here is what I found.")])
    try:
        _, events = run_assistant(fake, "loop forever")
        assert events[-1] == ("done", "Here is what I found.")
        assert "tools" not in fake.requests[-1]                 # the last call has no tools to call
        assert "final answer" in fake.requests[-1]["messages"][-1]["content"]
        assert fake.requests[-1]["messages"][-2]["role"] == "tool"       # ... and it sees the last tool result
    finally:
        fake.close()


def test_agent_says_so_when_even_the_last_word_fails():
    fake = FakeLlama([tool_call("system_info", {})] * agent.LOCAL_STEPS)    # (the extra call finds nothing scripted)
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


# ---- attachments and pictures ------------------------------------------------------------------
def _png(path, size=(40, 30)):
    from PIL import Image
    Image.new("RGB", size, "white").save(path)
    return str(path)


def test_attached_documents_and_pictures_go_into_the_message(tmp_path):
    pytest.importorskip("PIL")
    pytest.importorskip("docx")
    from martin.ai import office
    doc = str(tmp_path / "essay.docx")
    office.create(doc, "docx", "# My essay\nCats are great.")
    pic = _png(tmp_path / "maths.png", (3000, 1000))
    fake = FakeLlama([text("1) 42 2) 72")])
    try:
        a = agent.Assistant(lambda n, args: tools.execute(n, args, tools.ToolContext()), lambda *e: None)
        a.server = make_server(fake)
        a.server.vision = True
        content = a._user_content("solve these", [doc, pic], True, agent._openai_pictures)
        assert content[0]["type"] == "image_url" and content[0]["image_url"]["url"].startswith("data:image/jpeg;")
        words = content[-1]["text"]
        assert "[Attached Word document: %s]" % doc in words and "Cats are great." in words
        assert "[Attached picture: %s]" % pic in words and words.endswith("solve these")
        from PIL import Image
        import base64
        import io
        data = base64.b64decode(content[0]["image_url"]["url"].split(",", 1)[1])
        assert max(Image.open(io.BytesIO(data)).size) == agent.IMAGE_SIDE     # big pictures are shrunk
        blind = a._user_content("", [pic], False, agent._openai_pictures)
        assert isinstance(blind, str) and "can't see pictures" in blind and "sent only this" in blind
    finally:
        fake.close()


def test_a_tool_can_show_the_model_a_picture(tmp_path):
    pytest.importorskip("PIL")
    pic = _png(tmp_path / "cat.png")
    fake = FakeLlama([tool_call("view_image", {"path": pic}), text("A white square.")])
    try:
        events, done = [], threading.Event()

        def emit(kind, data):
            events.append((kind, data))
            if kind in ("done", "error"):
                done.set()
        a = agent.Assistant(lambda n, args: tools.execute(n, args, tools.ToolContext()), emit)
        a.server = make_server(fake)
        a.server.vision = True
        a._local_server = lambda s: a.server
        a.ask("what's in cat.png?", {"brain": "local", "model": "qwen3.5-4b", "status": "idle"})
        assert done.wait(10) and events[-1] == ("done", "A white square.")
        msgs = fake.requests[1]["messages"]
        assert msgs[-2]["role"] == "tool" and "Here is the picture" in msgs[-2]["content"]
        assert msgs[-1]["role"] == "user" and msgs[-1]["content"][0]["type"] == "image_url"
    finally:
        fake.close()
    fake = FakeLlama([tool_call("view_image", {"path": pic}), text("I can't see it.")])
    try:
        a, events = run_assistant(fake, "what's in it?")          # no picture reader: the model is told
        assert fake.requests[1]["messages"][-1]["content"] == agent.NO_EYES
    finally:
        fake.close()


def test_writing_a_file_shows_a_status():
    fake = FakeLlama([tool_call("create_file", {"file_type": "txt", "name": "x", "content": "y"}), text("Done")])
    try:
        ctx = tools.ToolContext()
        ctx.dry_run = True
        _, events = run_assistant(fake, "make a file", ctx=ctx)
        assert ("status", "Writing the file…") in events
        assert fake.requests[0]["max_tokens"] >= 4096           # room to write a whole document
    finally:
        fake.close()


def test_old_pictures_are_forgotten_and_long_chats_fit():
    pic = {"type": "image_url", "image_url": {"url": "data:x"}}
    hist = [{"role": "user", "content": [pic, {"type": "text", "text": "one"}]}, {"role": "assistant", "content": "a"},
            {"role": "user", "content": [{"type": "tool_result", "content": [{"type": "image", "source": {}}]}]},
            {"role": "user", "content": [pic, {"type": "text", "text": "two"}]}]
    out = agent._forget_old_pictures(hist, keep=1)
    assert out[0]["content"][0] == {"type": "text", "text": "[a picture you saw earlier]"}
    assert out[2]["content"][0]["content"][0]["type"] == "text" and out[3]["content"][0] is pic
    assert hist[0]["content"][0] is pic                            # the original list isn't changed
    long = [{"role": "user", "content": "x" * 3000}, {"role": "assistant", "content": "y" * 3000}] * 10
    fitted = agent._fit(long, [{"role": "user", "content": "now"}], 5000)
    assert fitted and fitted[0]["role"] == "user" and agent._tokens(fitted) <= 5000 and len(fitted) < len(long)


def test_picture_reader_is_found_and_falls_back(aidir, monkeypatch):
    assert download.pick_mmproj(["mmproj-F32.gguf", "mmproj-BF16.gguf", "mmproj-F16.gguf", "m-Q4_K_M.gguf"]) == \
        "mmproj-F16.gguf"
    assert download.pick_mmproj(["mmproj-model-bf16.gguf", "x.gguf"]) == "mmproj-model-bf16.gguf"
    assert download.pick_mmproj(["x.gguf"]) is None
    assert download.resolve_mmproj_url("qwen3.5-2b", files=[]).endswith("/Qwen3.5-2B-GGUF/resolve/main/mmproj-F16.gguf")
    # the server starts with the picture reader, and without it if that fails
    monkeypatch.setattr(models, "model_installed", lambda k: True)
    monkeypatch.setattr(models, "vision_installed", lambda k: True)
    monkeypatch.setattr(models, "server_exe", lambda v: "/x/llama-server" if v == "cpu" else None)
    tried = []

    def start(self, variant, gpu, vision=False):
        tried.append((variant, gpu, vision))
        if vision:
            raise server.ServerError("unknown argument --mmproj")
    monkeypatch.setattr(server.LocalServer, "_start", start)
    monkeypatch.setattr(server.LocalServer, "stop", lambda self: None)
    s = server.LocalServer("qwen3.5-4b", use_gpu=False)
    s.ensure_started()
    assert tried == [("cpu", False, True), ("cpu", False, False)] and s.vision is False


# ---- the big model and the engine updating itself -----------------------------------------------
# What the Qwen4 repository really holds (read by the CI): each quality in its own folder, in two parts.
QWEN4_FILES = [
    "BF16/Qwen4-35B-A3B-BF16-00001-of-00003.gguf", "BF16/Qwen4-35B-A3B-BF16-00002-of-00003.gguf",
    "BF16/Qwen4-35B-A3B-BF16-00003-of-00003.gguf", "MTP/mtp-Qwen4-35B-A3B-Q4_K.gguf",
    "UD-IQ3_XXS/Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf",
    "UD-IQ3_XXS/Qwen4-35B-A3B-UD-IQ3_XXS-00002-of-00002.gguf",
    "UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf",
    "UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf",
    "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf",
    "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf",
    "mmproj-BF16.gguf", "mmproj-F16.gguf", "mmproj-F32.gguf"]


def test_the_big_models_are_listed_last_and_look_right():
    keys = list(models.MODELS)
    assert keys[-1] == "qwen4-35b-a3b" and keys[-2] == "qwen4-35b-a3b-3bit" and keys[0] == models.DEFAULT_MODEL
    for key in keys[-2:]:
        big = models.MODELS[key]
        assert big["ram_gb"] >= 32 and big["arch"] == "qwen4exp" and big["ngl"] is None and big["load_timeout"] > 600
        assert big["quant"].lower() in big["file"].lower()
        assert models.sampling_for(key) == models.sampling_for(key, "high") == models.QWEN4_SAMPLING   # the model's own
        assert "--reasoning" not in big["args"] and big["thinking"] == "effort" and models.context_for(key) >= 32768
    assert models.MODELS["qwen4-35b-a3b-3bit"]["size_gb"] < models.MODELS["qwen4-35b-a3b"]["size_gb"]
    assert models.quant_for("qwen3.5-4b") == "Q4_K_M"


def test_part_names_follow_the_first_part():
    assert models.part_names("qwen4-35b-a3b") == ["UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf",
                                                  "UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf"]
    assert models.part_names("qwen3.5-4b") == ["Qwen3.5-4B-Q4_K_M.gguf"]
    assert models.part_names("x-00001-of-00003.gguf") == ["x-00001-of-00003.gguf", "x-00002-of-00003.gguf",
                                                           "x-00003-of-00003.gguf"]


def test_the_big_model_files_are_found_in_the_real_repo_layout():
    key = "qwen4-35b-a3b"
    urls = download.resolve_model_urls(key, QWEN4_FILES)
    base = "https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-"
    assert urls == [base + "00001-of-00002.gguf", base + "00002-of-00002.gguf"]
    assert download.resolve_model_url(key, QWEN4_FILES) == urls[0]
    small = download.resolve_model_urls("qwen4-35b-a3b-3bit", QWEN4_FILES)
    assert len(small) == 2 and all("UD-IQ3_XXS" in u for u in small)
    assert download.resolve_mmproj_url(key, QWEN4_FILES).endswith("/mmproj-F16.gguf")
    # the expected name is gone from the repo: the first part of the same quality is found instead
    renamed = [f.replace("Qwen4-35B-A3B-UD", "Qwen4-35B-A3B-v2-UD") for f in QWEN4_FILES]
    assert download.pick_model_file(renamed, key) == "UD-Q4_K_M/Qwen4-35B-A3B-v2-UD-Q4_K_M-00001-of-00002.gguf"
    # a repo that can't be listed still gives the expected names
    assert [u.rsplit("/", 1)[-1] for u in download.resolve_model_urls(key, [])] == \
        [n.rsplit("/", 1)[-1] for n in models.part_names(key)]
    # a missing part, or a quality that is no longer there, is said plainly
    with pytest.raises(IOError, match="missing"):
        download.resolve_model_urls(key, [f for f in QWEN4_FILES if "UD-Q4_K_M-00002" not in f])
    with pytest.raises(IOError, match="any more"):
        download.resolve_model_urls(key, [f for f in QWEN4_FILES if "UD-Q4_K_M" not in f])
    # small models: whole files only; a repo that only has parts is refused, not half-downloaded
    assert download.resolve_model_url("qwen3.5-4b", ["Qwen3.5-4B-Q4_K_M.gguf"]).endswith("/Qwen3.5-4B-Q4_K_M.gguf")
    with pytest.raises(IOError, match="split"):
        download.resolve_model_urls("qwen3.5-4b", ["Qwen3.5-4B-Q4_K_M-00001-of-00002.gguf",
                                                   "Qwen3.5-4B-Q4_K_M-00002-of-00002.gguf"])


def _fake_fetch(monkeypatch, fetched, fail_on=None):
    def fake(url, dest, progress=None, cancel=None):
        if fail_on and fail_on in url:
            raise OSError("connection lost")
        fetched.append(os.path.basename(dest))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(b"GGUF")
            f.truncate(150_000_000)               # (sparse: no real disk is used)
        if progress:
            progress(100, 200)
            progress(200, 200)
        return dest
    monkeypatch.setattr(download, "fetch", fake)
    monkeypatch.setattr(download, "repo_files", lambda repo: QWEN4_FILES)


def test_a_split_model_is_downloaded_part_by_part_and_resumed(aidir, monkeypatch):
    key = "qwen4-35b-a3b"
    fetched, seen = [], []
    _fake_fetch(monkeypatch, fetched, fail_on="00002-of")
    with pytest.raises(OSError):                                # the connection drops during the second part
        download.install_model(key, lambda d, t: seen.append((d, t)))
    assert fetched == ["Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf"] and not models.model_installed(key)
    assert os.path.isfile(models.model_path(key))
    fetched.clear()
    _fake_fetch(monkeypatch, fetched)
    seen.clear()
    assert download.install_model(key, lambda d, t: seen.append((d, t))) == models.model_path(key)
    assert fetched == ["Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf"]       # the finished part isn't fetched again
    assert models.model_installed(key) and models.ready(key)
    assert all(d <= t for d, t in seen) and seen == sorted(seen)            # one steady bar over both parts
    assert os.path.dirname(models.part_paths(key)[0]) == os.path.dirname(models.part_paths(key)[1])
    fetched.clear()
    download.install_model(key)
    assert fetched == []                                                    # nothing left to do


def test_a_split_model_is_not_ready_with_a_part_missing(aidir):
    key = "qwen4-35b-a3b-3bit"
    for path in models.part_paths(key):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"GGUF")
            f.truncate(150_000_000)
    assert models.model_installed(key)
    os.remove(models.part_paths(key)[1])
    assert not models.model_installed(key) and not models.ready(key)
    assert not models.model_installed("qwen4-35b-a3b")                    # the other quality shares nothing


def _launch(monkeypatch, aidir, key, gpu, vision=False):
    """The command line the server would be started with, without starting anything."""
    seen = []

    class Proc:
        def poll(self):
            return None

    class Up:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    os.makedirs(models.ai_dir(), exist_ok=True)
    monkeypatch.setattr(models, "server_exe", lambda v: "/x/llama-server")
    monkeypatch.setattr(server.subprocess, "Popen", lambda cmd, **kw: seen.append(cmd) or Proc())
    monkeypatch.setattr(server.urllib.request, "urlopen", lambda *a, **k: Up())
    s = server.LocalServer(key, use_gpu=gpu)
    s._start("vulkan", gpu, vision)
    return seen[0]


def test_each_model_starts_with_its_own_arguments(aidir, monkeypatch):
    small = _launch(monkeypatch, aidir, "qwen3.5-4b", True)
    assert small[small.index("-ngl") + 1] == "99" and "--reasoning" not in small and "--fit-target" not in small
    big = _launch(monkeypatch, aidir, "qwen4-35b-a3b", True)
    assert big[big.index("-m") + 1].endswith("00001-of-00002.gguf")     # llama.cpp finds the second part itself
    assert "-ngl" not in big                                  # llama.cpp fits it to the memory by itself
    assert "--reasoning" not in big and big[big.index("--fit-target") + 1] == "2048"      # thinking is chosen per request
    assert big[big.index("-c") + 1] == "32768" and small[small.index("-c") + 1] == "16384"
    cpu = _launch(monkeypatch, aidir, "qwen4-35b-a3b", False)
    assert cpu[cpu.index("-ngl") + 1] == "0"
    eyes = _launch(monkeypatch, aidir, "qwen4-35b-a3b", True, vision=True)
    assert eyes[eyes.index("--mmproj") + 1].endswith(os.path.basename(models.mmproj_path("qwen4-35b-a3b")))


def test_an_engine_from_an_older_build_is_replaced_by_itself(aidir, monkeypatch):
    old = os.path.join(models.ai_dir(), "llama-b1234-cpu")
    os.makedirs(old)
    with open(os.path.join(old, "llama-server.exe"), "wb") as f:
        f.write(b"MZ")
    other = os.path.join(models.ai_dir(), "sd-master-cpu")      # the painter's engine is not touched
    os.makedirs(other)
    assert models.old_runtimes() == [old] and models.server_exe("cpu") is None
    monkeypatch.setattr(models, "model_installed", lambda k: True)
    monkeypatch.setattr(models, "vision_installed", lambda k: False)
    fetched, started, said = [], [], []

    def fake_install(variant, progress=None, cancel=None):
        fetched.append(variant)
        d = models.runtime_dir(variant)
        os.makedirs(d)
        with open(os.path.join(d, "llama-server.exe"), "wb") as f:
            f.write(b"MZ")
    monkeypatch.setattr(download, "install_runtime", fake_install)
    monkeypatch.setattr(server.LocalServer, "_start", lambda self, v, g, vision=False: started.append((v, g)))
    server.LocalServer("qwen3.5-4b", use_gpu=False).ensure_started(said.append)
    assert fetched == ["cpu"] and started == [("cpu", False)]       # the kind it had before: no new choice
    assert "Updating my brain's engine…" in said
    assert not os.path.exists(old) and os.path.isdir(other)
    assert models.old_runtimes() == []


def test_a_failed_engine_update_says_so(aidir, monkeypatch):
    monkeypatch.setattr(models, "model_installed", lambda k: True)

    def offline(variant, progress=None, cancel=None):
        raise OSError("offline")
    monkeypatch.setattr(download, "install_runtime", offline)
    with pytest.raises(server.ServerError, match="update my brain's engine"):
        server.LocalServer("qwen3.5-4b", use_gpu=False).ensure_started()


def test_the_graphics_card_engine_falls_back_to_the_plain_one_after_an_update(aidir, monkeypatch):
    monkeypatch.setattr(models, "model_installed", lambda k: True)
    monkeypatch.setattr(models, "vision_installed", lambda k: False)
    fetched, started = [], []

    def fake_install(variant, progress=None, cancel=None):
        fetched.append(variant)
        os.makedirs(models.runtime_dir(variant))
        with open(os.path.join(models.runtime_dir(variant), "llama-server.exe"), "wb") as f:
            f.write(b"MZ")

    def start(self, variant, gpu, vision=False):
        started.append(variant)
        if variant == "vulkan":
            raise server.ServerError("no Vulkan here")
    monkeypatch.setattr(download, "install_runtime", fake_install)
    monkeypatch.setattr(server.LocalServer, "_start", start)
    monkeypatch.setattr(server.LocalServer, "stop", lambda self: None)
    s = server.LocalServer("qwen3.5-4b", use_gpu=False)
    s.ensure_started()
    assert fetched == ["vulkan", "cpu"] and started == ["vulkan", "cpu"] and s.variant == "cpu"


def test_thinking_text_is_counted_but_not_shown():
    fake = FakeLlama([[{"reasoning_content": "Hmm, let me "}, {"reasoning_content": "think."},
                       {"content": "Hello!"}]])
    try:
        s = make_server(fake)
        seen = []
        out, calls = s.chat([{"role": "user", "content": "hi"}], tools.openai_schemas(), on_text=seen.append)
        assert out == "Hello!" and seen[-1] == "Hello!" and not calls
        assert s.reasoning_chars == len("Hmm, let me think.")
    finally:
        fake.close()


def test_a_renamed_file_in_the_repository_is_saved_where_martin_looks(aidir, monkeypatch):
    fetched = []
    _fake_fetch(monkeypatch, fetched)
    renamed = [f.replace("Qwen4-35B-A3B-UD", "Qwen4-35B-A3B-v2-UD") for f in QWEN4_FILES]
    monkeypatch.setattr(download, "repo_files", lambda repo: renamed)
    download.install_model("qwen4-35b-a3b")
    assert models.model_installed("qwen4-35b-a3b") and all(os.path.isfile(p) for p in models.part_paths("qwen4-35b-a3b"))
    assert fetched == [os.path.basename(p) for p in models.part_paths("qwen4-35b-a3b")]   # (the saved names, not the repo's)
    # a small model whose file was renamed
    monkeypatch.setattr(download, "repo_files", lambda repo: ["Qwen3.5-4B-q4_k_m.gguf", "mmproj-F16.gguf"])
    download.install_model("qwen3.5-4b")
    assert models.model_installed("qwen3.5-4b") and models.ready("qwen3.5-4b")
    # a repository with another number of parts is refused, not half-saved
    monkeypatch.setattr(download, "repo_files", lambda repo: [f for f in QWEN4_FILES if "00002-of-00002" not in f or "IQ3" in f])
    monkeypatch.setattr(download, "resolve_model_urls", lambda key, files=None: ["http://x/only-one.gguf"])
    with pytest.raises(IOError, match="not the 2"):
        download.install_model("qwen4-35b-a3b-3bit")
