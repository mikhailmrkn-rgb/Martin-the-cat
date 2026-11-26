"""
Builds "Martin the Cat.exe". Run it with "Build EXE.bat" (or: python build_exe.py).

It makes a private Python environment in the "build" folder (so nothing gets
installed into your main Python), installs PyInstaller + PySide6 + anthropic + the
Office file libraries there, and packs everything into one .exe next to this file. Takes 2-4 minutes.
"""

import os
import shutil
import subprocess
import sys
import venv

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, "build")
NAME = "Martin the Cat"
IS_WINDOWS = sys.platform == "win32"
PACKAGES = ["pyinstaller", "PySide6-Essentials", "anthropic", "python-docx", "openpyxl", "python-pptx", "pypdf",
            "pillow"]
# Qt pieces the app doesn't use - leaving them out keeps the .exe small.
EXCLUDE = ["tkinter", "numpy", "matplotlib", "scipy", "pandas", "IPython", "pytest",
           "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf", "PySide6.QtSvg", "PySide6.QtOpenGL",
           "PySide6.QtMultimedia", "PySide6.QtWebEngineCore", "PySide6.QtSql", "PySide6.QtTest",
           "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtXml", "PySide6.QtConcurrent"]


def say(text):
    print(text, flush=True)


def run(cmd):
    say("  > " + " ".join('"%s"' % c if " " in c else c for c in cmd))
    subprocess.check_call(cmd)


def fail(text):
    say("\nERROR: " + text)
    sys.exit(1)


def venv_python(folder):
    return os.path.join(folder, "Scripts", "python.exe") if IS_WINDOWS else os.path.join(folder, "bin", "python")


def get_python():
    folder = os.path.join(BUILD, "venv")
    py = venv_python(folder)
    if not os.path.exists(py):
        say("[1/3] Making a private Python environment for the build…")
        try:
            venv.create(folder, with_pip=True, clear=True)
        except Exception as e:
            say("      (couldn't make one: %s - using your normal Python instead)" % e)
            shutil.rmtree(folder, ignore_errors=True)
            py = sys.executable
    else:
        say("[1/3] Reusing the build environment from last time…")
    say("[2/3] Installing PyInstaller, PySide6, anthropic and the Office file libraries (first time: 1-2 minutes)…")
    extra = ["--user"] if py == sys.executable else []
    run([py, "-m", "pip", "install", "--disable-pip-version-check", "--quiet", "--upgrade"] + extra + PACKAGES)
    return py


def main():
    if not IS_WINDOWS:
        say("Note: this makes a program for the system it runs on. Run it on Windows to get an .exe.")
    if sys.version_info < (3, 10):
        fail("Python 3.10 or newer is needed (you have %d.%d). Get it from https://www.python.org/downloads/"
             % sys.version_info[:2])
    script = os.path.join(HERE, "martin_the_cat.py")
    assets = os.path.join(HERE, "martin", "assets")
    icon = os.path.join(HERE, "icon.ico")
    if not os.path.exists(script) or not os.path.isdir(assets):
        fail("martin_the_cat.py and the martin folder must be next to this file.")

    py = get_python()

    say("[3/3] Packing everything into one .exe…")
    sep = ";" if IS_WINDOWS else ":"
    dist, work = os.path.join(BUILD, "dist"), os.path.join(BUILD, "work")
    cmd = [py, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
           "--name", NAME, "--distpath", dist, "--workpath", work, "--specpath", BUILD,
           "--log-level", "WARN", "--paths", HERE,
           "--add-data", assets + sep + os.path.join("martin", "assets"),
           "--hidden-import", "martin.selftest", "--hidden-import", "martin.settings_dialog",
           "--hidden-import", "martin.setup_dialog", "--hidden-import", "martin.ai.selftest",
           "--collect-submodules", "anthropic.types",
           # Word and PowerPoint files start from the templates inside these packages
           "--collect-data", "docx", "--collect-data", "pptx"]
    if os.path.exists(icon):
        cmd += ["--icon", icon]
    for mod in EXCLUDE:
        cmd += ["--exclude-module", mod]
    run(cmd + [script])

    built = os.path.join(dist, NAME + (".exe" if IS_WINDOWS else ""))
    if not os.path.exists(built):
        fail("PyInstaller finished but no program was made - see the messages above.")
    target = os.path.join(HERE, os.path.basename(built))
    try:
        shutil.copy2(built, target)
    except PermissionError:
        fail('"%s" is open. Quit Martin the Cat (right-click the cat → Quit) and build again.' % os.path.basename(target))
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(dist, ignore_errors=True)
    size = os.path.getsize(target) / 1e6
    say("\nDone! Made %s (%.0f MB)." % (target, size))
    say("You can move it anywhere (e.g. your Desktop). Its settings live in %APPDATA%\\Martin the Cat.")
    say('The "build" folder is only needed to build again - you can delete it.')
    if IS_WINDOWS and not os.environ.get("CI"):
        subprocess.Popen(["explorer", "/select,", target])


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        fail("A build step failed (%s). If it says it can't reach the internet, check your "
             "connection or VPN and run Build EXE.bat again." % e)
