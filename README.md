# 🐾 Martin the Cat

Martin is a little Burmese kitten who lives on your Windows desktop and helps you focus. Martin walks along the taskbar and climbs onto your windows. Click Martin and type in the **Ask anything…** box. Ask for help focusing and Martin starts a focus timer, then curls up next to it. If you open YouTube or Instagram during a focus session, Martin jumps onto that window and swats it away.

<p align="center">
  <img src="docs/preview.png" width="760" alt="Left: Martin sitting on a dark 'Ask anything' chat box. Right: Martin curled up next to a cream alarm clock showing 25:00 on the taskbar">
  <br><sub>Made from a simulated desktop (not a real screenshot)</sub>
</p>

Martin is a real cat, cut out of photos of my own kitten (see [`tools/make_sprites.py`](tools/make_sprites.py)).

## Download

Get **`Martin the Cat.exe`** from the [**Releases**](../../releases/latest) page and double-click it. You don't need to install anything.

- GitHub builds the .exe from the code in this repository and self-tests it on Windows before publishing it (see [the workflow](.github/workflows/build.yml)).
- The .exe isn't code-signed, so Windows may show *"Windows protected your PC"*. Click **More info → Run anyway**.

## What Martin does

| | |
| --- | --- |
| **Click Martin** | Opens the *Ask anything…* box, and Martin hops on top of it. Press **Esc** or **Exit** to close it. |
| **Drag** | Pick Martin up and drop anywhere. Martin lands on the taskbar or on the top edge of a window. |
| **Double-click** | Pet Martin ♥ |
| **Right-click** (or the tray icon) | Focus / break / stop, *Call Martin here*, *Nap time*, *Hide*, today's stats, Settings |
| **Focus session** | A small clock counts down on the taskbar while Martin naps beside it. Click the clock to pause it. When it ends there's a chime and a 5-minute break starts. |
| **Distractions** | During focus, if the window in front is YouTube, Instagram, TikTok, Reddit, X, Facebook, Netflix, Twitch… Martin runs over and minimizes it. You can change the list, or have Martin *just tell you off* instead. |
| **Free time** | Martin sits, wanders, explores your windows, peeks over the taskbar edge and dozes off. If you're away for 4 minutes Martin naps. Martin hides while a full-screen game or video is playing. |

Things you can type: `help me focus`, `focus 50`, `study for an hour`, `break`, `pause`, `resume`, `stop`, `how long left`, `stats`, `block reddit`, `unblock youtube`, `block discord.exe`, `what's blocked`, `nap`, `wake up`, `come here`, `your name is Mochi`. Some Russian phrases work too (`помоги сосредоточиться 40 минут`, `перерыв`, `стоп`).

### Ask Martin anything (optional)

Add a **Claude API key** in Settings (get one at [console.anthropic.com](https://console.anthropic.com/)). Martin then answers anything you type, in a cat's voice. Martin can also start and stop timers and edit the block list, e.g. *"I have an exam tomorrow, keep me off Reddit"*. This uses Claude Opus 5.5 with low effort to keep replies quick. Requests go out with Anthropic's server-side refusal fallback turned on (`fallbacks: "default"`).

The key is stored encrypted for your Windows account with DPAPI. The usage is billed to your Anthropic account. Without a key, all the commands above still work.

## Settings and files

Name, size, focus and break length, the distraction list and what Martin does about it, the chime, start with Windows, and the API key. Everything lives in `%APPDATA%\Martin the Cat` (*Open app folder* in the menu).

**Use a different cat:** run `tools/make_sprites.py` on your own photos. Then put the resulting `cat.json` + PNGs in `%APPDATA%\Martin the Cat\cat\`.

## Run from source / build the .exe yourself

You need Windows 10 or 11 and Python 3.10+.

| File | What it does |
| --- | --- |
| `Start Martin.bat` | Installs `PySide6` + `anthropic` the first time, then runs `martin_the_cat.py` |
| `Build EXE.bat` | Builds `Martin the Cat.exe` with PyInstaller in a private `build\` environment (2–4 min) |

## How it works

- **Windows:** frameless, see-through, always-on-top Qt windows. Windows only sends clicks to Martin's visible pixels, so the empty space around Martin never gets in the way.
- **Platforms:** a few times a second it lists the visible windows (`EnumWindows`, DWM frame bounds, cloaked and tool windows skipped). Each window's top edge is something to stand on wherever no window in front covers it. When you move a window Martin rides along. When you close it Martin falls.
- **Behaviour:** a small state machine in [`martin/sim.py`](martin/sim.py) (walk, jump arcs, gravity, squash and stretch, peek, sleep, swat). It's plain Python, so it's tested without a screen.
- **Distractions:** during focus it checks the foreground window's title and program name once a second.

## Making a release

Change `__version__` in [`martin/__init__.py`](martin/__init__.py) (e.g. to `"1.1.0"`) and push to `main`. GitHub runs the tests, builds the .exe and self-tests it. If the version has no release yet, it then publishes release `v1.1.0` with the .exe attached. Pushing a `v*` tag yourself works too. The text at the top of the release comes from [`docs/release-notes.md`](docs/release-notes.md).

## Tests

```bash
pip install PySide6-Essentials pytest
pytest tests          # on Linux: QT_QPA_PLATFORM=offscreen pytest tests
```

On every push GitHub runs the tests, builds the .exe on Windows and runs `Martin the Cat.exe --selftest` on a real Windows desktop. The self-test starts the app, checks the see-through click-through window and types *"help me focus for 30 minutes"*. It then opens a fake *Instagram* window in another process and checks that Martin minimizes it. Its report and screenshots are kept as the **Martin-selftest** artifact.

## License

The code is under the [MIT License](LICENSE).
