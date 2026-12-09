"""Drawing: the engine wrapper, the progress bar's maths and the settings SD-Turbo needs."""
import os
import threading
import types

import pytest

from fake_sd import FAILED, NORMAL, FakeSD, png_bytes, stage
from martin.ai import download, imagegen, models, setup, tools


@pytest.fixture(autouse=True)
def fast(monkeypatch, tmp_path):
    monkeypatch.setattr(imagegen, "POLL", 0.005)
    monkeypatch.setenv("MARTIN_AI_DIR", str(tmp_path / "ai"))


def make_server(fake, backend="gpu", device="GeForce RTX 3060"):
    s = imagegen.ImageServer("sd-turbo", None, True)
    s.port, s.backend, s.device = fake.port, backend, device
    s.proc = types.SimpleNamespace(poll=lambda: None)
    s.started = []

    def ensure_started(status=None, force_cpu=False):
        s.started.append(force_cpu)
        if force_cpu:
            s.backend, s.device = "cpu", ""
    s.ensure_started = ensure_started
    return s


# ---- the progress bar -------------------------------------------------------------------------------
def run_bar(script, expected=10.0, dt=0.3):
    bar, t, seen = imagegen.Progress(expected), 0.0, []
    for p in script:
        seen.append(bar.update(p, t))
        t += dt
    return seen


def test_progress_follows_the_stages_and_only_moves_forward():
    script = ([{"stage": "queued"}] * 2 + [{"stage": "preparing"}] * 10 +
              [{"stage": "loading", "completed": i, "total": 20} for i in range(0, 21, 2)] +
              [{"stage": "conditioning"}] * 4 +
              [{"stage": "sampling", "completed": 0, "total": 2, "pass": 1}] * 4 +
              [{"stage": "sampling", "completed": 1, "total": 2, "pass": 1}] * 4 +
              [{"stage": "vae_decode"}] * 4 + [{"stage": "conditioning"}] +        # a stage that repeats
              [{"stage": "encoding", "completed": 0, "total": 1}] * 3)
    seen = run_bar(script)
    values = [v for v, _ in seen]
    assert values == sorted(values) and 0 <= values[0] and values[-1] < 1.0
    labels = [l for _, l in seen]
    assert "Waiting for my turn…" in labels and "Waking up the painter… 50%" in labels
    assert "Reading your description…" in labels and "Painting… step 1 of 2" in labels
    assert "Painting… step 2 of 2" in labels and "Adding the colours…" in labels
    assert labels[-1] == "Finishing the picture…"


def test_progress_runs_on_time_when_the_server_reports_little():
    """Only 'preparing' is ever reported (no counts): the bar keeps running on time, it doesn't wait for more."""
    seen = run_bar([{"stage": "preparing"}] * 80, expected=10.0)
    values = [v for v, _ in seen]
    assert values == sorted(values) and values[10] > values[2] and values[-1] > 0.9
    assert seen[0][1] == "Waking up the painter…" and seen[-1][1] == "Painting…"   # (quiet for a while)


def test_the_real_servers_silence_does_not_stall_the_bar():
    """What a Windows build machine's engine really reported for one picture on the processor: model parts
    loading (counted in tensors), 'preparing', then nothing for 40 seconds until the picture was done."""
    reports = [(0.0, {"stage": "waiting"}), (0.1, {"stage": "loading"}),
               (0.3, {"stage": "loading", "completed": 0, "total": 372}),
               (0.5, {"stage": "loading", "completed": 372, "total": 372}),
               (1.0, {"stage": "loading", "completed": 0, "total": 686}),
               (1.5, {"stage": "loading", "completed": 462, "total": 686}),
               (1.7, {"stage": "loading", "completed": 686, "total": 686}),
               (2.0, {"stage": "preparing"}),
               (13.5, {"stage": "loading", "completed": 0, "total": 140}),
               (13.8, {"stage": "loading", "completed": 140, "total": 140})]
    bar, seen, last = imagegen.Progress(55.0), [], {}
    t = 0.0
    while t < 55.0:
        for at, rep in reports:
            if at <= t:
                last = rep
        seen.append((t, ) + bar.update(last, t))
        t += 0.15
    values = [v for _, v, _ in seen]
    assert values == sorted(values) and values[-1] < 0.995
    at = lambda sec: next(v for t_, v, _ in seen if t_ >= sec)                      # noqa: E731
    assert at(3.0) < at(15.0) < at(30.0) < at(45.0) < at(54.0)                       # moves all the way through
    assert at(30.0) - at(15.0) > 0.1 and at(45.0) - at(30.0) > 0.1                   # not a crawl or a stall
    label_at = lambda sec: next(l for t_, _, l in seen if t_ >= sec)                # noqa: E731
    assert label_at(1.6).startswith("Waking up the painter") and label_at(30.0) == "Painting…"


def test_progress_never_stalls_after_the_expected_time():
    """A picture takes longer than planned: the bar slows down but keeps moving, and never reaches 100%."""
    bar = imagegen.Progress(5.0)
    p = {"stage": "executing"}
    a, b, c = (bar.update(p, t)[0] for t in (4.0, 12.0, 40.0))
    assert a < b < c < 0.995
    assert bar.update({"stage": "preparing"}, 41.0)[0] >= c         # an earlier stage can't pull it back


def test_the_server_can_pull_the_bar_forward():
    bar = imagegen.Progress(100.0)                                   # plans for a long time...
    assert bar.update({"stage": "preparing"}, 0.0)[0] < 0.1
    v, label = bar.update({"stage": "vae_decode"}, 1.0)              # ...but the server is nearly done
    assert v >= 0.85 and label == "Adding the colours…"


def test_unknown_stages_are_shown_by_name_and_do_not_limit_the_bar():
    bar = imagegen.Progress(10.0)
    bar.update({"stage": "queued"}, 0.0)
    v, label = bar.update({"stage": "adetailer_magic"}, 8.0)
    assert label == "Adetailer magic…" and v > 0.5
    assert imagegen.Progress().update({}, 0.0)[1] == "Waiting for my turn…"


def test_the_bar_learns_how_long_pictures_take(monkeypatch):
    fake = FakeSD([NORMAL, NORMAL, NORMAL])
    try:
        s = make_server(fake, backend="cpu", device="")
        assert s.expected_seconds(512, 512, 1) == 40.0                # a guess: processor, model not loaded yet
        assert s.expected_seconds(768, 512, 1) == 60.0
        s.generate("a", 512, 512)
        assert s.pictures == 1 and not s.history                      # the first one loaded the model: not typical
        assert s.expected_seconds(512, 512, 1) == 25.0                # warm guess
        s.generate("b", 512, 512)
        learned = s.history[(512, 512, 1, "cpu")]
        assert 0 < learned < 5 and s.expected_seconds(512, 512, 1) == learned
        assert s.expected_seconds(512, 512, 2) != learned             # another step count: a guess again
        assert [t[1] for t in s.trace][:3] == ["queued", "preparing", "conditioning"]
        gpu = make_server(fake, backend="gpu")
        assert gpu.expected_seconds(512, 512, 1) == 7.0
    finally:
        fake.close()


# ---- talking to the engine --------------------------------------------------------------------------------
def test_a_picture_is_painted_with_sd_turbos_own_settings():
    fake = FakeSD()
    try:
        marks = []
        pic = make_server(fake).generate("a red apple", 512, 512, seed=7, progress=lambda f, l: marks.append((f, l)))
        assert pic.png == png_bytes() and pic.seed == 7 and pic.backend == "gpu"
        (body,) = fake.submitted()
        assert body["prompt"] == "a red apple" and (body["width"], body["height"]) == (512, 512)
        sp = body["sample_params"]
        assert (sp["sample_steps"], sp["sample_method"], sp["scheduler"]) == (1, "euler", "discrete")
        assert sp["guidance"]["txt_cfg"] == 1.0 and body["output_format"] == "png" and body["seed"] == 7
        fractions = [f for f, _ in marks]
        assert fractions == sorted(fractions) and fractions[-1] == 1.0 and marks[-1][1] == "Done!"
        assert any(l.endswith(" · GeForce RTX 3060") and l.startswith("Painting") for _, l in marks)
    finally:
        fake.close()


def test_steps_are_limited_and_the_seed_is_random_by_default():
    fake = FakeSD([NORMAL, NORMAL])
    try:
        s = make_server(fake)
        a = s.generate("x", 512, 512, steps=99)
        b = s.generate("x", 512, 512, steps=0)
        first, second = fake.submitted()
        assert first["sample_params"]["sample_steps"] == models.IMAGE_MODELS["sd-turbo"]["max_steps"]
        assert second["sample_params"]["sample_steps"] == 1
        assert a.seed != b.seed and 0 <= a.seed < 2 ** 31
    finally:
        fake.close()


def test_a_failed_job_on_the_graphics_card_is_tried_again_on_the_processor():
    fake = FakeSD([[stage("preparing"), FAILED], NORMAL])
    try:
        s = make_server(fake)
        said = []
        pic = s.generate("a cat", 512, 512, status=said.append)
        assert s.started == [False, True] and pic.backend == "cpu" and pic.png == png_bytes()
        assert len(fake.submitted()) == 2 and "trying the processor" in said[-1]
    finally:
        fake.close()


def test_a_failure_on_the_processor_is_reported():
    fake = FakeSD([[FAILED]])
    try:
        with pytest.raises(imagegen.ImageError, match="out of memory"):
            make_server(fake, backend="cpu", device="").generate("a cat", 512, 512)
        assert len(fake.submitted()) == 1
    finally:
        fake.close()


def test_cancelling_stops_the_job():
    fake = FakeSD([[stage("sampling", 0, 4)] * 400])
    try:
        cancel = threading.Event()
        s = make_server(fake)
        threading.Timer(0.15, cancel.set).start()
        with pytest.raises(imagegen.ImageError) as e:
            s.generate("a cat", 512, 512, steps=4, cancel=cancel)
        assert e.value.cancelled
        assert any(p.endswith("/cancel") for m, p, _ in fake.requests if m == "POST")
        assert s.started == [False]                     # a cancel isn't a reason to try the processor
    finally:
        fake.close()


def test_the_start_ladder(monkeypatch):
    """Graphics card first, then the processor; no card means the processor straight away."""
    monkeypatch.setattr(models, "image_model_installed", lambda k: True)
    monkeypatch.setattr(models, "sd_server_exe", lambda v: "/x/sd-server" if v == "vulkan" else None)
    started, devices = [], {}
    monkeypatch.setattr(imagegen.ImageServer, "list_devices", lambda self, v: devices["list"])
    monkeypatch.setattr(imagegen.ImageServer, "stop", lambda self: None)
    fail_gpu = {"on": False}

    def start(self, variant, cpu):
        started.append((variant, cpu))
        if fail_gpu["on"] and not cpu:
            raise imagegen.ImageError("no vulkan")
    monkeypatch.setattr(imagegen.ImageServer, "_start", start)

    devices["list"] = [("Vulkan0", "NVIDIA GeForce RTX 3060 Laptop GPU"), ("CPU", "Intel(R) Core(TM) i7")]
    s = imagegen.ImageServer("sd-turbo", None, True)
    s.ensure_started()
    assert started == [("vulkan", False)] and (s.backend, s.device) == ("gpu", "GeForce RTX 3060 Laptop GPU")

    started.clear()
    fail_gpu["on"] = True
    s = imagegen.ImageServer("sd-turbo", None, True)
    s.ensure_started()
    assert started == [("vulkan", False), ("vulkan", True)] and (s.backend, s.device) == ("cpu", "")

    started.clear()
    devices["list"] = [("CPU", "Intel(R) Core(TM) i7")]                # no graphics card at all
    s = imagegen.ImageServer("sd-turbo", None, True)
    s.ensure_started()
    assert started == [("vulkan", True)] and s.backend == "cpu"

    started.clear()
    devices["list"] = [("Vulkan0", "AMD Radeon RX 6600")]
    s = imagegen.ImageServer("sd-turbo", None, False)                   # the user turned the card off
    s.ensure_started()
    assert started == [("vulkan", True)]


def test_nothing_installed_is_a_clear_message(monkeypatch):
    with pytest.raises(imagegen.ImageError, match="model isn't downloaded"):
        imagegen.ImageServer().ensure_started()


# ---- small helpers -------------------------------------------------------------------------------------------
def test_helpers():
    assert imagegen.parse_devices("ggml_vulkan: found 1\nVulkan0\tNVIDIA GeForce RTX 3060\nCPU\tAMD Ryzen\n") == \
        [("Vulkan0", "NVIDIA GeForce RTX 3060"), ("CPU", "AMD Ryzen")]
    assert imagegen.is_gpu("Vulkan0") and imagegen.is_gpu("CUDA0") and not imagegen.is_gpu("CPU")
    assert imagegen.short_device("NVIDIA GeForce RTX 3060 Laptop GPU") == "GeForce RTX 3060 Laptop GPU"
    assert imagegen.short_device("Intel(R) UHD Graphics 630") == "UHD Graphics 630"
    assert len(imagegen.short_device("x" * 80)) <= 30
    assert imagegen.size_for("square") == (512, 512) and imagegen.size_for("wide") == (768, 512)
    assert imagegen.size_for("portrait") == (512, 768) and imagegen.size_for("1920x1080") == (768, 768)
    assert imagegen.size_for("700x300") == (704, 320) and imagegen.size_for(None) == (512, 512)
    assert imagegen.clean_prompt('  "a   cat\n in  a hat" ') == "a cat in a hat"
    assert len(imagegen.clean_prompt("x" * 900)) == 400
    name = imagegen.picture_name("A red apple, on a wooden table!!")
    assert name.startswith("Martin 20") and name.endswith(" - A red apple on a wooden table.png")
    assert imagegen.picture_name("???").endswith(" - picture.png")


def test_the_model_and_engine_are_found(monkeypatch):
    assert models.sd_url("vulkan") == ("https://github.com/leejet/stable-diffusion.cpp/releases/download/"
                                       "master-1213-4e1f8e1/sd-master-4e1f8e1-bin-win-vulkan-x64.zip")
    spec = models.IMAGE_MODELS["sd-turbo"]
    listing = ["README.md", "old/sd_turbo-q8_0.gguf", "sd_turbo-f16.gguf", "sd_turbo-f16-q8_0.gguf"]
    assert download.pick_image_file(listing, spec) == "sd_turbo-f16-q8_0.gguf"
    assert download.pick_image_file(["a-q8_0.gguf", "old/x.gguf", "a-f16.gguf"], spec) == "a-q8_0.gguf"
    assert download.pick_image_file(["a-f16.gguf"], spec) == "a-f16.gguf"
    assert download.pick_image_file([], spec) == spec["file"]
    assert download.resolve_image_url("sd-turbo", files=listing).endswith(
        "/Green-Sky/SD-Turbo-GGUF/resolve/main/sd_turbo-f16-q8_0.gguf")
    assert not models.image_ready()
    path = models.image_model_path("sd-turbo")
    os.makedirs(os.path.dirname(path))
    with open(path, "wb") as f:
        f.write(b"GGUF" + b"\0" * 100_000_000)
    assert models.image_model_installed("sd-turbo") and not models.image_ready()    # the engine is missing
    exe = os.path.join(models.sd_runtime_dir("vulkan"), "bin", "sd-server.exe")
    os.makedirs(os.path.dirname(exe))
    open(exe, "wb").close()
    assert models.sd_server_exe("vulkan") == exe and models.image_ready() and models.installed_sd_variant() == "vulkan"


def test_painter_saves_the_picture(tmp_path):
    fake = FakeSD()
    try:
        painter = imagegen.Painter()
        painter.server = make_server(fake)
        settings = {"image_model": "sd-turbo", "use_gpu": True}
        painter.server_for = lambda s: painter.server
        path, pic = painter.draw("  a red apple ", "tall", settings, str(tmp_path / "pics"), seed=3)
        assert os.path.dirname(path) == str(tmp_path / "pics") and open(path, "rb").read() == png_bytes()
        assert (fake.submitted()[0]["width"], fake.submitted()[0]["height"]) == (512, 768)
        with pytest.raises(imagegen.ImageError, match="say what to draw"):
            painter.draw("   ", "square", settings, str(tmp_path))
    finally:
        fake.close()


def test_install_images_falls_back_to_the_processor_build(monkeypatch):
    calls = []
    monkeypatch.setattr(download, "install_sd_runtime", lambda v, p=None, c=None: calls.append(("engine", v)))
    monkeypatch.setattr(download, "install_image_model", lambda k, p=None, c=None: calls.append(("model", k)))
    monkeypatch.setattr(models, "image_model_installed", lambda k: bool(calls and ("model", k) in calls))
    monkeypatch.setattr(models, "sd_server_exe",
                        lambda v: "/x/sd-server" if v in [c[1] for c in calls if c[0] == "engine"] else None)
    monkeypatch.setattr(models, "installed_sd_variant", lambda p=None: next(
        (v for v in ("vulkan", "cpu") if models.sd_server_exe(v)), None))

    class S:
        def __init__(self, key, variant, gpu):
            self.variant, self.backend, self.device = variant, "gpu", "RTX"

        def ensure_started(self, status=None):
            if self.variant == "vulkan":
                raise imagegen.ImageError("no vulkan here")

        def stop(self):
            pass
    monkeypatch.setattr(setup, "ImageServer", S)
    said = []
    out = setup.install_images("sd-turbo", True, step=said.append)
    assert out.variant == "cpu" and calls == [("engine", "vulkan"), ("model", "sd-turbo"), ("engine", "cpu")]
    assert any("processor version" in t for t in said)


def test_the_tool_sends_non_english_prompts_back_to_be_translated():
    class Ctx(tools.ToolContext):
        got = None

        def draw(self, prompt, shape, steps=None, seed=None):
            self.got = prompt
            return "x.png"
    ctx = Ctx()
    out = tools.execute("generate_image", {"prompt": "рыжий кот в шляпе"}, ctx)
    assert out.startswith("error: the painter only understands English") and ctx.got is None
    assert tools.execute("generate_image", {"prompt": "a café au lait in Zürich, photo"}, ctx).startswith("Drew")
    assert ctx.got == "a café au lait in Zürich, photo"
    assert tools.execute("generate_image", {"prompt": "красный 3D cat"}, ctx).startswith("error")


def test_the_tool_asks_the_app_to_draw():
    class Ctx(tools.ToolContext):
        def draw(self, prompt, shape, steps=None, seed=None):
            self.got = (prompt, shape)
            return "C:\\Pictures\\Martin Pictures\\x.png"
    ctx = Ctx()
    out = tools.execute("generate_image", {"prompt": "a ginger cat", "shape": "wide"}, ctx)
    assert ctx.got == ("a ginger cat", "wide") and "x.png" in out and "shown in the chat" in out
    assert tools.execute("generate_image", {"prompt": "x"}, tools.ToolContext()).startswith("error")
    assert tools.execute("generate_image", {}, ctx) == "error: missing prompt"
