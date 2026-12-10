**Download `Martin the Cat.exe` below and double-click it.** Nothing to install.

Windows may say *"Windows protected your PC"* because the .exe isn't code-signed. Click **More info → Run anyway**.

### What's new in 3.4.0
- **Martin now thinks before he answers a hard question.** A test of the big Qwen4 35B-A3B brain (12 questions, 16/20) showed what a brain that answers in one go gets wrong: it miscounts letters, loses track of turns and orderings, contradicts its own working, and says "10/10" about answers that are wrong. What I found was in how Martin ran it: thinking was switched off for every model (Qwen4's own template turns it on), with the settings meant for answering without thinking, a small limit on how long a reply could be, a 16k memory, and a prompt that said "keep answers short". Now Martin decides per question how hard to think: **chat, doing things on your PC, facts and drawings stay quick; counting, ordering, directions and turns, sums, logic puzzles, exact rules for a text (how many words, which first letters, banned words), code, and messages with several numbered tasks get full thinking**. Hard answers have room to finish thinking (up to 16,384 tokens; Qwen4 now gets a 32k memory) and Qwen4 uses the settings from its own configuration file. If thinking ever runs out of room, Martin asks again without it, so you always get an answer.
- **Two new tools that count exactly:** `count_chars` (how many times a letter appears, with the count per word and the positions) and `count_words` (words and sentences, with the words in each). Martin is told to use them instead of counting in his head, and to work step by step, check his final answer against his working, and for a text with rules to write a draft, check it, and rewrite it until the rules hold.
- **Honest about how sure he is.** When you ask how confident he is, Martin is told to give 9 or 10 only for answers a tool or a second check confirmed, at most 8 for answers he only reasoned out, at most 6 for facts he can't check, and to say plainly when he doesn't recognise a book, person or event instead of inventing one.
- **Fixed: Martin threw away parts of his own answers.** (1) When he answered some of your questions, then looked something up, the first part vanished and you only saw the rest. (2) A message with many tasks could use up his 8 tool rounds and end with "I got a bit tangled up": he now has 16, and if they still run out (or he goes quiet after a tool) he is asked once more, without tools, for the answer. (3) Qwen models sometimes write a tool call out as text that nothing runs; Martin now runs it and never shows it.
- **A setting for slow PCs.** Thinking makes hard questions slower. Add `"thinking": "off"` (or `"low"`) to `config.json` in the app folder to turn it off; `"auto"` is the default and `"high"` makes every question a hard one.
- **A test for the brain.** `python -m evals.run_eval` (from the source folder) asks Martin's real assistant a 12-task test as one message, then four look-alike questions with different words and answers one by one, checks that chat stays quick, grades it all out of 20, and flags wrong answers rated 9 or 10 out of 10. `--runs 3` repeats it. On GitHub, *Actions → Eval* runs it for any commits on a stand-in model, and *Probe model* prints a model's chat template and defaults.
- **What I tested, and what I couldn't.** **I could not run Qwen4 35B-A3B itself**: it needs about 40 GB of memory, and my build machine has 16 GB and no graphics card. So nothing below is a Qwen4 result, and I can't tell you whether it now scores 20/20. I measured the same changes on the small **Qwen3.5 4B** on a processor, with the same grading, 8 runs each:

  | Qwen3.5 4B | before | after |
  | --- | --- | --- |
  | Main test, average of 8 runs (best and worst) | 12.4 of 20 (2 to 18) | 16.1 of 20 (14 to 19) |
  | Look-alike questions passed, average | 1.5 of 4 | 3.1 of 4 |
  | "How many s in *mississippi assessments*" | 12% of runs | 100% |
  | Letters in *strawberry raspberry* | 12% | 100% |
  | "One sentence with exactly 9 words" | 0% | 88% |
  | Average time per question | 52 s | 194 s |

  **What did not get better, or got worse:** the turns-and-directions look-alike question (50% before, 25% after), the "3 sentences, each starting with S, no *water*, second one exactly 7 words" task (62% of its points before, 44% after: with thinking on, the model often writes its drafts and checks into the answer, so there are more than 3 sentences), and the overconfidence: a wrong answer was still rated 9 or 10 out of 10 about 1.6 times per run (1.9 before). **None of the 8 runs after the changes scored 20/20, so the bar of 20/20 three times in a row is not met, even on the small model.** The small model's results vary a lot from run to run (the 12.4 before includes two runs where Martin lost answers to the bug above). I also tried a second thinking pass that makes the model double-check its own answer, and took it out again: it made answers about ten times slower (roughly 1,000 to 1,350 seconds per question on the small model), the directions and nine-word questions still failed, and with only two runs I couldn't tell whether the main score changed, so it wasn't worth the wait. One more thing to know: the 3-bit Qwen4 file (29 GB) gives up some accuracy to be smaller, and counting and step-by-step tracking suffer first, so if careful answers matter more than the download size, take the 4-bit one. I couldn't measure that difference. To see how Qwen4 does on *your* PC: `python -m evals.run_eval --model qwen4-35b-a3b --runs 3`.

### What's new in 3.3.0
- **Much stronger pictures: a second painter, Z-Image Turbo.** SD-Turbo is quick but small, and it gets counts, places and writing wrong: ask it for *"exactly three red apples and one blue cup, a chalkboard sign that says FRESH, a gray cat on the left"* and you get nonsense. Z-Image Turbo reads your description with a real language model, so it can keep to what you asked for. In my test of exactly that request it painted three red apples, one blue cup, a chalkboard that really says FRESH, and a gray cat on the left of the table. Its pictures are 1024 px by default.
- **How to get it.** Open Settings → Drawing → *Set up…*, choose **Z-Image Turbo** and press *Download and start* (6.7 GB, in three files). SD-Turbo stays as the quick painter, and you can switch back any time in the same place. Z-Image Turbo needs a **graphics card**; on a PC without one it is far too slow, so Martin says so before downloading anything and uses SD-Turbo instead.
- **Martin is now asked to describe the picture properly.** When you ask for a picture, he is told to write the whole description for the painter and to pass on every detail you gave: how many of each thing, colours, where things are, and any words to show. A small brain can still leave details out, so I can't promise it. (Descriptions can now be much longer, up to 1500 characters, for Z-Image Turbo.)
- **What I tested, and what I couldn't.** I tested it on a Windows test PC with no graphics card: it downloaded all three files, the engine loaded them and painted exactly that picture at 512 px (not at its usual 1024 px), which took about 8 minutes on that processor. I could not test it on a graphics card, so I can't tell you how quick it is on yours (a card is many times faster, and the progress bar learns how long your pictures take), or how it behaves on a card with little video memory: the painter's weights are kept in RAM and moved over as needed to help with that. If a picture fails on your card, Martin paints it with SD-Turbo instead (when you still have it downloaded).

### What's new in 3.2.0
- **A much bigger brain: Qwen4 35B-A3B.** Open Settings → AI → *Set up…* and pick it. It is far smarter than the small models, and still quick for its size (only about 3 billion of its parameters work on each word). Two sizes: **4-bit, 35 GB** (about 40 GB of memory) and **squeezed to 3 bits, 29 GB** (about 32 GB of memory). The setup window warns in red when your PC has less memory than a model needs. It's an enormous download: it comes in two files, one after the other, and carries on where it stopped if the connection drops. Thinking is switched off, as for the other models, so answers aren't slowed by it.
- **What I tested, and what I couldn't.** On a Windows test PC with 16 GB of memory and no graphics card I loaded the 3-bit model and asked it to open Notepad: it chose the right tool. (The test only checks the choice, nothing really opens.) It took several minutes there, because a 29 GB model doesn't fit in 16 GB. On a PC with enough memory it should be much quicker, but I have no such PC and can't tell you how quick. I couldn't run the 4-bit file (it is too big for the test PC's disk); it is the same model with the same loader. Both files are checked against their repository: they exist, they are the architecture llama.cpp expects, and the sizes in the setup window are right. I didn't measure whether the model's "thinking" really stays off; it is turned off in its settings, as for the other models.
- **A newer engine.** Qwen4 needs a newer llama.cpp (b13111), so Martin's engine is updated for everyone. You don't have to do anything: the first time Martin wakes up after the update he fetches the new engine (about 40 MB) and deletes the old one. I tested the 4B model again on it, with the pictures, the tools and the drawing, and it works as before. The 2B and 9B models share the same loader but I only checked that their downloads are still there.

### What's new in 3.1.0
- **Fixed: clicking a picture in the chat showed a wall of garbled text.** Chat links to your own files are now opened by Windows instead of inside the chat. Pictures and documents open in their usual program, *Show in folder* selects the file in Explorer, and file names with spaces, `%` or `#` work too. Program files (`.exe`, `.bat` …) are never opened from the chat.
- **A new look.**
  - The chat is made of proper **message bubbles**: yours on the right, Martin's on the left with his face. Painted pictures and the files Martin makes are cards you can click.
  - A new chat says hello and offers a few things to try. Martin shows **typing dots** while he thinks. The input is a pill with a round send button, and **↺** starts a new conversation.
  - **Settings** is tidier, in three tabs (General, Focus, AI). The setup window, the right-click menu, tooltips and the speech bubble share the same warm, dark look.
  - Long web addresses are shortened in a message, but still open the whole page.

### What's new in 3.0.0
- **Martin paints pictures.** Ask *"draw a castle in the clouds"* (in any language) or type `/draw a castle in the clouds`, and Martin paints it right on your PC. Nothing is sent anywhere.
- **It runs on your graphics card.** The drawing engine uses Vulkan, so it works on NVIDIA, AMD and Intel cards. The label under the picture says which card did the work. If the card can't do it, Martin tries the processor.
- **It's quick.** One step, 512 px, and the painter stays loaded between pictures, so the next ones come fast. It unloads after 5 quiet minutes to give your graphics memory back. (On a processor alone, a picture takes about a minute; I tested the painting on a PC without a graphics card, so I can't tell you the exact speed on yours.)
- **A progress bar** shows what Martin is doing: waking up the painter, reading your description, painting, adding the colours, saving.
- Pictures show in the chat (click to open) and are saved in `Pictures\Martin Pictures`.
- **One-time download of about 2 GB** (the setup window offers it, with its own progress bar). People who use Claude as the brain can install just the painting set: Settings → Drawing → Set up drawing.

### What's new in 2.2.0
- **Watch Martin work.** When you ask Martin to open an app, he runs to the Start button, pounces on it and types the app's name into Start search. When you ask for a website or a search, he jumps up to your browser's address bar and types it in a new tab. While he types, a little keyboard pops up and a paw comes up from the bottom of the screen to press the keys, leaving pawprints. The keyboard switches to Russian letters when Martin types in Russian.
- **New: "search for …" opens the search in your browser**, so you see the results. Martin still looks things up quietly when he needs facts to answer you.
- It's safe: Martin only types while the Start menu or the browser has the focus. If you click somewhere else, he stops at once and opens it the quick way. Settings can turn the show off.
- **Martin walks faster** (about 60% quicker) and runs faster when he chases the toy.

### What's new in 2.1.0
- **Martin makes documents.** Ask for a Word document, an Excel spreadsheet, a PowerPoint presentation, a PDF, or a text, CSV, HTML or JSON file. Martin writes it, saves it in `Documents\Martin Files` and opens it. Spreadsheets get real formulas, and presentations get speaker notes.
- **Give Martin files.** Click **📎**, drop files on the chat box, or paste them with **Ctrl+V**. Martin reads Word, Excel, PowerPoint, PDF and text files and can change them: replace text, add paragraphs, rows or slides, delete things, or set spreadsheet cells. The original stays as it was; the result is saved next to it as *"name (edited)"*.
- **Martin can see pictures.** Paste a screenshot or attach a photo of your maths homework and Martin reads the questions and answers them. Martin can also look at your screen when you ask. On the built-in AI this needs a one-time extra download of about 0.7 GB (the setup asks); with the Claude brain it just works.
- Files Martin makes or changes show up in the chat as links, with *show in folder*.

### What's new in 2.0.2
- **A toy!** A ball of yarn lies in the corner of the screen.
  - Pick it up and Martin runs underneath it, stands up and jumps to bat at it.
  - Throw it and it flies across the desktop, bouncing off the screen edges and the taskbar. Martin chases it, picks it up and carries it back to your mouse pointer.
  - The tray menu can put the toy back in the corner or hide it.
- **Smoother head turns.** Martin's head now bends at the neck instead of being cut out, so there's no visible edge. The face turns a little and the eyes follow the pointer too.

### What's new in 2.0.1
- **Martin's answers no longer show up twice** in the chat.
- **Martin's head follows your mouse pointer.** While sitting or lying, the head turns and tilts towards the pointer and the body stays still. If the pointer doesn't move for 15 seconds, Martin looks ahead again.

### What's new in 2.0
- **Martin is a real AI assistant now.** Ask anything, or ask Martin to do things on your PC: open apps and websites, search the web, check the weather, find and read files, write notes, set reminders, control music and volume, manage windows, take screenshots, lock the PC. Anything else can be done with a PowerShell command, but only after you approve it.
- **The AI runs on your own PC.** It's [Qwen3.5 4B](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF) via [llama.cpp](https://github.com/ggml-org/llama.cpp): private, free, and it works offline. The first time you chat, Martin offers a one-time download (about 2.7 GB). A lighter 2B and a smarter 9B model are available too. You can also switch Martin's brain to Claude with your own API key.
- **New poses from new photos:** sitting, dozing, lying by the focus clock, stalking across the taskbar, and standing up to swat distractions.

Shutting down, restarting, sleep, opening program files and PowerShell commands always ask you first.

Every release is built by GitHub from the code in this repository. Before it's published, it's self-tested on Windows, including a test of the real AI model.
