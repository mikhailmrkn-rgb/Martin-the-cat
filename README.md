# 🐾 Martin the Cat

Martin is a little Burmese kitten who lives on your Windows desktop. Martin is also a real AI assistant. Click Martin and type in the **Ask anything…** box: questions get answers, and requests get done on your PC. *"open Spotify and play something"*, *"find my tax PDF from last year"*, *"what's the weather in Moscow tomorrow?"* and *"remind me to stretch in 30 minutes"* all work. Martin also **paints pictures** on your graphics card (*"draw a ginger cat in a top hat"*), makes Word documents, Excel spreadsheets, PowerPoint presentations and PDFs, changes files you give him, and reads pictures: send a photo of your maths homework and Martin answers the questions. The AI runs on your own computer: private, free, and it works offline.

Ask for help focusing and Martin starts a focus timer, then lies down next to it. If you open YouTube or Instagram during the session, Martin jumps onto that window and swats it away.

<p align="center">
  <img src="docs/preview.png" width="760" alt="Left: Martin sitting on the dark chat box, which shows 'opening Spotify…', 'checking the weather…' and Martin's answers. Right: Martin lying next to a cream alarm clock showing 25:00 on the taskbar">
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
| **Click Martin** | Opens the chat, and Martin hops on top of it. Your messages are on the right, Martin's on the left with his face; pictures and files he makes are cards you can click. A new chat shows a few things to try. **↺** starts a new conversation, **✕** or **Esc** closes the chat. |
| **Draw pictures** | Ask *"draw a castle in the clouds"* in any language, or type `/draw a castle in the clouds`. Martin paints it on your **graphics card** and shows it in the chat with a **progress bar**. There are two painters: the quick **SD-Turbo** (a second or two a picture; a processor alone takes about a minute) and the much stronger **Z-Image Turbo**, which keeps to counts, colours, places and the words on a sign ("exactly three red apples, a blue cup, a chalkboard that says FRESH"). Choose in Settings → Drawing → *Set up…*. Pictures are saved in `Pictures\Martin Pictures`. The first time, Martin offers a one-time download of the painting set (about 2 GB for SD-Turbo, 6.7 GB for Z-Image Turbo). |
| **Watch Martin work** | Ask Martin to open an app, a website or a search, and he does it the way you would. He runs to the **Start button**, pounces on it and types the app's name into Start search. For websites and searches he jumps up to your browser's **address bar** and types there. While he types, a little keyboard pops up and a paw comes up from the bottom of the screen to press the keys, leaving pawprints. If you click somewhere else while he types, he stops at once and opens it the quick way. Settings can turn this off. |
| **Files and pictures** | Click **📎**, drop files on the chat box, or paste with **Ctrl+V** (a copied picture, a screenshot or files copied in Explorer). Then ask: *"answer the questions in this picture"*, *"fix the typos in this document"*, *"add a total row to this spreadsheet"*. |
| **Drag** | Pick Martin up and drop anywhere. Martin lands on the taskbar or on the top edge of a window. |
| **Double-click** | Pet Martin ♥ |
| **Right-click** (or the tray icon) | Focus / break / stop, *Call Martin here*, *Nap time*, *Hide*, today's stats, Settings |
| **Focus session** | A small clock counts down on the taskbar while Martin naps beside it. Click the clock to pause it. When it ends there's a chime and a 5-minute break starts. |
| **Distractions** | During focus, if the window in front is YouTube, Instagram, TikTok, Reddit, X, Facebook, Netflix, Twitch… Martin runs over and minimizes it. You can change the list, or have Martin *just tell you off* instead. |
| **Watching you** | While sitting or lying, Martin's head turns towards your mouse pointer and the eyes follow it. The body stays still. |
| **The toy** | A ball of yarn lies in the corner of the screen. Pick it up and Martin jumps for it. Throw it and it bounces off the screen edges and the taskbar. Martin chases it, picks it up and brings it back to your pointer. The tray menu can put it back or hide it. |
| **Free time** | Martin sits, wanders, explores your windows, peeks over the taskbar edge and dozes off. If you're away for 4 minutes Martin naps. Martin hides while a full-screen game or video is playing. |

Things you can type: `help me focus`, `focus 50`, `study for an hour`, `break`, `pause`, `resume`, `stop`, `how long left`, `stats`, `block reddit`, `unblock youtube`, `block discord.exe`, `what's blocked`, `nap`, `wake up`, `come here`, `your name is Mochi`. Some Russian phrases work too (`помоги сосредоточиться 40 минут`, `перерыв`, `стоп`).

## The AI

The first time you chat, Martin offers to download the brain: a one-time download of about 2.7 GB, plus about 0.7 GB for the part that sees pictures (you can untick it). It shows a progress bar. After that, everything runs on your PC.

| | |
| --- | --- |
| **Model** | [**Qwen3.5 4B**](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF) (Q4_K_M GGUF, Apache-2.0). It's the strongest small model for tool calling in independent tests ([1](https://www.jdhodges.com/blog/local-llms-on-tool-calling-2026-pt1-local-lm/), [2](https://vdf.ai/blog/best-local-llm-for-agents-tool-calling/)), and it speaks many languages, including Russian. Settings also offer **Qwen3.5 2B** (1.3 GB, for older PCs) and **Qwen3.5 9B** (5.7 GB, needs a strong PC). For very strong PCs there is [**Qwen4 35B-A3B**](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) (Apache-2.0), a mixture-of-experts model that is much smarter than the small ones and still quick for its size, because only about 3 billion of its parameters work on each word. It's enormous: **35 GB at 4 bits** (about 40 GB of memory) or **29 GB squeezed to 3 bits** (about 32 GB of memory), each in two files that download one after the other and carry on where they stopped. llama.cpp fits it to the PC by itself: what doesn't fit in the graphics card's memory stays in RAM. It thinks before it answers hard questions and stays quick for chat (see *How Martin thinks* below). |
| **Drawing** | [**SD-Turbo**](https://huggingface.co/stabilityai/sd-turbo) (a 2 GB GGUF by [Green-Sky](https://huggingface.co/Green-Sky/SD-Turbo-GGUF)) run by [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) (`sd-server`, MIT), the same engine family as llama.cpp, so the same Vulkan support: NVIDIA, AMD and Intel cards. It paints 512 px pictures in one step, kept loaded between pictures so the next ones are quick, and unloaded after 5 quiet minutes to free the graphics memory. Everything stays on your PC. SD-Turbo is Stability AI's model: read the licence on its model page (it limits commercial use). It only understands English, so when you write in another language Martin translates your request first. The stronger painter is [**Z-Image Turbo**](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo) (a 6 billion parameter model, Q4_K GGUF by [leejet](https://huggingface.co/leejet/Z-Image-Turbo-GGUF)): three files that the same engine loads together, the painter itself (3.9 GB), a Qwen3 4B language model that reads your description (2.5 GB, [unsloth's GGUF](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF)) and the colour decoder (0.3 GB), 6.7 GB in all. It paints 1024 px pictures in 9 steps, reads long descriptions, and needs a graphics card (the weights stay in RAM and move over as needed, which is meant to help on a card with little video memory; I could only test it on a processor, not on a real card). On a PC without a card Martin uses SD-Turbo instead. Read its licence on its model page. |
| **Pictures** | The same Qwen3.5 model sees pictures with its vision part (the `mmproj` file from the same repo). Pictures are shrunk to 1600 pixels before Martin looks at them. |
| **Engine** | [llama.cpp](https://github.com/ggml-org/llama.cpp) build b13111 (`llama-server`, MIT), new enough to run Qwen4. The Vulkan build uses any recent NVIDIA, AMD or Intel graphics card and falls back to the processor. The engine's folder is named after its build, so after an update Martin fetches the new one (about 40 MB) the first time his brain wakes up, and deletes the old one. |
| **Memory** | About 4 GB while loaded for the 4B model (the model's own size plus some room; the big Qwen4 needs 32-40 GB). The model loads when you open the chat and unloads after 20 quiet minutes. |
| **Files** | `%LOCALAPPDATA%\Martin the Cat\ai` |
| **Or use Claude** | In Settings, switch the brain to Claude and add your API key ([console.anthropic.com](https://console.anthropic.com/)). It's smarter, uses your Anthropic account, and the key is stored encrypted with DPAPI. Requests use Claude Opus 5.5 at low effort, with Anthropic's server-side refusal fallback turned on (`fallbacks: "default"`). |

### How Martin thinks, and how he checks his answers

Qwen4 is a thinking model: given room to think first, it counts and tracks things far better than when it has to answer at once. Martin chooses how hard it thinks for each question (a small router in [`martin/ai/thinking.py`](martin/ai/thinking.py)):

| Question | Thinking | Why |
| --- | --- | --- |
| Chat, doing things on the PC, facts, drawings, poems | off | quick |
| Long texts and attached documents | low | a careful read |
| Counting letters or words, putting things in order, directions and turns, sums and quantities, logic puzzles, exact rules for a text (number of words, first letters, banned words), code, and any message with three or more numbered tasks | high | these are where a small active brain slips |

For the hard ones Martin also (1) gives the model room: up to 16,384 tokens for the thinking plus the answer (32,768 tokens of memory for Qwen4, whose memory cost per token is small), and if it still runs out of room while thinking he asks again without thinking, so there is always an answer; (2) lets it use its own sampling settings from `generation_config.json` (temperature 1.0, top-p 0.95, top-k 20) instead of the non-thinking ones; (3) gives it the tools `count_chars` and `count_words`, which count exactly and show their working, and the instruction to use them rather than count in its head; (4) tells it in the system prompt to work step by step, to check its final answer against its working, to draft, check and rewrite a text that has to follow rules, to write a count (words, letters, items) in its answer only when a tool gave it that number (and Martin enforces that: a "(46 words)" or "Word count: 46" in the final answer is taken out unless `count_words` or `count_chars` returned exactly that number during the turn), to re-read each sentence before it sends it, and, for "who is the *N*th tallest / shortest / oldest / youngest / fastest / slowest", to write the whole order as a numbered list in the direction the question asks and read the answer off position *N*; (5) asks it to rate its confidence 9 or 10 only for answers that a tool or a re-check confirmed (at most 8 for answers it only reasoned out, at most 6 for facts it can't check) and to say plainly when it doesn't recognise something instead of making it up; (6) **looks again at what it doubts**: when the model rates an answer 4 to 7 out of 10, Martin sends it back once (never twice) to redo exactly those answers step by step, with the tools, before you see the reply ([`martin/ai/confidence.py`](martin/ai/confidence.py) reads the ratings). Ratings of 1 to 3 are left alone on purpose: that is the model saying "I couldn't find it / I don't know", and looking again can't fix that (the model is also told to keep such an answer as it is and not to make up details to feel surer). If the second look finds nothing to change it just says so and the first answer stands untouched; if it comes back much shorter than the first answer, the first one stands too. The first draft and the check are not kept in the conversation. This only happens when thinking is on, so it costs time only on the questions where the model itself says it is unsure; add `"recheck": "off"` to `config.json` to turn it off.

Thinking makes hard answers slower (they can take several times as long). If that is too slow for your PC, add `"thinking": "off"` (or `"low"`) to `config.json` in the app folder: nothing is then thought through. `"thinking": "auto"` is the default; `"high"` makes every question a hard one. The Qwen3.5 models have only an on/off switch for thinking, so they think (without a graded effort) on the hard questions as well. One more thing that may matter: the 3-bit Qwen4 file (29 GB) gives up some accuracy to be smaller, and counting and step-by-step tracking are the kind of work that suffers first. If careful answers matter more to you than the download size, take the 4-bit file. I could not measure the difference.

**What Martin can do on your PC:** open apps (desktop and Store apps) and websites, search the web (for his own answers, or in your browser so you see the results), check the weather, calculate, find, open and read files (Word, Excel, PowerPoint, PDF, txt, csv, code…), look at pictures and at the screen, paint pictures, write notes to `Documents\Martin Notes`, read and write the clipboard, take screenshots, play, pause or skip music, set the volume, list, focus, minimize or close windows, show the desktop, lock the PC, set reminders, run the focus timer and edit the distraction list. For anything else, Martin can run a **PowerShell command**.

**Documents:** Martin makes Word (.docx), Excel (.xlsx), PowerPoint (.pptx), PDF, text, Markdown, CSV, HTML and JSON files in `Documents\Martin Files` (or a folder you name) and opens them. Word files get headings, bullet lists, tables and bold text; spreadsheets get a coloured header row, frozen headers, sized columns and real formulas; presentations are 16:9 with one slide per topic and speaker notes. When Martin changes a file you gave him, the original stays as it was: the result is saved next to it as *"name (edited)"*. If you ask Martin to change the original itself, a backup goes to `%LOCALAPPDATA%\Martin the Cat\backups` first. PDFs can be read but not changed; Martin makes a new one instead.

**Safety:** shutting down, restarting, sleep, opening program files (.exe, .bat…) and every PowerShell command show you exactly what will happen and wait for your **Yes**. PowerShell can be turned off completely in Settings.

Without the AI set up, Martin still understands simple commands: `focus 50`, `break`, `pause`, `stop`, `stats`, `block reddit`, `nap`, `your name is Mochi`.

## Settings and files

Name, size, focus and break length, the distraction list and what Martin does about it, the chime, start with Windows, the AI brain (built-in model, graphics card, PowerShell permission) and the Claude key. Everything lives in `%APPDATA%\Martin the Cat` (*Open app folder* in the menu).

**Use a different cat:** run `tools/make_sprites.py` on your own photos. Then put the resulting `cat.json` + PNGs in `%APPDATA%\Martin the Cat\cat\`.

## Run from source / build the .exe yourself

You need Windows 10 or 11 and Python 3.10+.

| File | What it does |
| --- | --- |
| `Start Martin.bat` | Installs what's in `requirements.txt` (PySide6, anthropic and the Office file libraries) the first time, then runs `martin_the_cat.py` |
| `Build EXE.bat` | Builds `Martin the Cat.exe` with PyInstaller in a private `build\` environment (2–4 min) |

## How it works

- **Windows:** frameless, see-through, always-on-top Qt windows. Windows only sends clicks to Martin's visible pixels, so the empty space around Martin never gets in the way.
- **Platforms:** a few times a second it lists the visible windows (`EnumWindows`, DWM frame bounds, cloaked and tool windows skipped). Each window's top edge is something to stand on wherever no window in front covers it. When you move a window Martin rides along. When you close it Martin falls.
- **Look:** [`martin/theme.py`](martin/theme.py) holds the palette and one style for dialogs, menus and tooltips (it never touches the see-through cat, toy and clock windows). [`martin/chatbox.py`](martin/chatbox.py) builds the chat from one small widget per message, so bubbles can have rounded corners while answers can still be selected and copied. Links in the chat never open inside the chat: [`martin/links.py`](martin/links.py) opens web pages and files with Windows, and never program files. `tools/make_preview.py` redraws the picture above from the real windows.
- **Drawing:** [`martin/ai/imagegen.py`](martin/ai/imagegen.py) starts `sd-server` on 127.0.0.1 (graphics card first, the processor if the card can't do it), sends each painter its own settings (SD-Turbo: 1 step, no guidance; Z-Image Turbo: 9 steps, three model files, a bigger picture, tiled colour decoding) and polls the job. A painter that needs a graphics card hands over to the quick one when there is no card, or the card can't do it. The progress bar runs on time (it learns how long a picture of that size takes on your PC) and the server's stage reports (loading, painting, decoding, saving) act as a floor and a ceiling for it, because with one step the step count alone would leave the bar stuck and then jump.
- **Pressing buttons and typing:** [`martin/show.py`](martin/show.py) is a small script that runs a step every frame: walk to the Start button (found with Windows UI Automation), pounce on it and press the Windows key, then type. The paw types with real keystrokes (`SendInput`, as Unicode, so any language works), and only while the Start menu or the browser still has the focus. [`martin/keyboard.py`](martin/keyboard.py) draws the keyboard, the paw and the pawprints.
- **Behaviour:** a small state machine in [`martin/sim.py`](martin/sim.py) (walk, run, jump arcs, gravity, squash and stretch, peek, sleep, swat). The toy's physics and the game of fetch are in [`martin/toy.py`](martin/toy.py). Both are plain Python, so they're tested without a screen.
- **Head turns:** [`tools/make_sprites.py`](tools/make_sprites.py) pre-renders 9 head-turn pictures per pose with a smooth warp. The head tilts and leans, the face slides a little and the neck fur stretches, so there's no cut. The pupils are separate small pictures that slide inside the eyes.
- **Distractions:** during focus it checks the foreground window's title and program name once a second.
- **AI:** [`martin/ai`](martin/ai). `server.py` starts `llama-server` on 127.0.0.1 and streams OpenAI-style chat completions with tool calls. `tools.py` holds the 28 PC tools. `agent.py` runs the model → tools → model loop, keeps the text the model wrote before a tool call, allows up to 16 tool rounds and adds attached files and pictures to the message. `thinking.py` chooses how hard to think and builds the request settings for each model. `office.py` makes, reads and changes Word, Excel, PowerPoint, PDF and text files with [python-docx](https://github.com/python-openxml/python-docx), [openpyxl](https://openpyxl.readthedocs.io/), [python-pptx](https://github.com/scanny/python-pptx) and [pypdf](https://github.com/py-pdf/pypdf). PDFs are written with Qt.

## Making a release

Change `__version__` in [`martin/__init__.py`](martin/__init__.py) (e.g. to `"1.1.0"`) and push to `main`. GitHub runs the tests, builds the .exe and self-tests it. If the version has no release yet, it then publishes release `v1.1.0` with the .exe attached. Pushing a `v*` tag yourself works too. The text at the top of the release comes from [`docs/release-notes.md`](docs/release-notes.md).

## Tests

```bash
pip install -r requirements.txt pytest
pytest tests          # on Linux: QT_QPA_PLATFORM=offscreen pytest tests
```

On every push GitHub runs three test jobs:

1. **Unit tests on Linux.** These include a fake `llama-server` that checks streamed tool calls and the agent loop, plus tests for resumable downloads.
2. **The real AI on Windows** (`python -m martin.ai.selftest`). It downloads llama.cpp and Qwen3.5 4B with its picture reader, starts them without a graphics card, checks that the download links of every model and painter are alive, reads the start of the Qwen4 files to make sure they are the architecture llama.cpp expects and that their chat template can switch thinking off, and checks that Martin opens Notepad when asked, gets 23 × 47 right, answers the sums in a picture of homework, and makes a Word document with a shopping list. It also downloads the drawing engine and SD-Turbo, paints a real 512×512 picture and checks it isn't blank (on the build machine's processor: there is no graphics card there). Editing a spreadsheet, making a PowerPoint and a few more prompts are only reported. Tools run as a dry run, so nothing on the test PC changes, except the file tools, which work in a scratch folder.
3. **The .exe on a real Windows desktop** (`Martin the Cat.exe --selftest`). It checks the see-through click-through window, the chat, the focus timer, and that Word, Excel, PowerPoint and PDF files can be made, read and changed. Martin then opens Notepad by pressing Start and typing, and opens a web page by typing into the browser's address bar. Screenshots of him typing are kept. It also opens a fake *Instagram* window in another process and checks that Martin minimizes it.

Reports are kept as the **Martin-ai-selftest** and **Martin-selftest** artifacts. The AI one includes the files Martin made.

Five more workflows run only when started by hand (Actions → Run workflow), because they are slow or big: **Try the big model** loads a Qwen4 file for real, **Paint a test picture** paints one picture with a chosen drawing model on the build machine's processor, **List a model repository** prints a Hugging Face repository's files and sizes (which is how the download names are checked), **Probe model** prints a model's header, chat template and sampling defaults and what this llama-server build accepts, and **Eval** runs the brain test below on the build machine's processor for the commits you name (with a small stand-in model, because a 35B model doesn't fit in the free machine's 16 GB).

### The brain test (`evals/`)

A 12-task test of the things a chat AI gets wrong when it answers too fast: letter counting, tracking an ordering and a direction, exact format rules, a book that doesn't exist, a false premise, finding bugs, and rating its own confidence. It is asked as **one message** in a fresh conversation, then seven look-alike questions (four from the original test, plus three "second slowest / third youngest / second tallest" rankings) with different words and answers (so a fix that only memorised the test would fail) are asked one by one in fresh conversations, and a casual question checks that chat stays quick. It drives the same assistant the app uses, with the same prompt, tools and thinking levels.

```bash
pip install -r requirements.txt
python -m evals.run_eval                                      # the model chosen in Martin's settings
python -m evals.run_eval --model qwen4-35b-a3b --runs 3       # a release check: 3 runs in a row
python -m evals.run_eval --only router --thinking off         # only the quick check, or force a level
```

The model has to be installed already (Settings → AI → *Set up…*). It prints the score out of 20, the tasks that failed and why, a warning for every wrong answer the model rated 9 or 10 out of 10, which variants passed, whether casual chat stayed quick, and the average response time. The exit code is 0 only when every run scores 20/20, every variant passes and chat stays quick. Task 7's Python function is run in a separate process with a time limit; tools that would change the PC only say what they would do, and the web search answers "no results" so the test also works offline. The graders are in [`evals/graders.py`](evals/graders.py) and are tested in `tests/test_evals.py`.

## License

The code is under the [MIT License](LICENSE).
