import subprocess
import sys
import textwrap


def run(code):
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], capture_output=True, timeout=60)


def test_hard_exit_leaves_with_the_code_and_flushes_the_log(tmp_path):
    log = tmp_path / "x.log"
    r = run("""
        import logging, sys
        from martin import winapi
        logging.basicConfig(filename=%r, level=logging.INFO)
        logging.info("before leaving")
        winapi.hard_exit(3)
        print("not reached")
    """ % str(log))
    assert r.returncode == 3 and b"not reached" not in r.stdout
    assert "before leaving" in log.read_text()


def test_hard_exit_copes_with_missing_console_streams():
    # the windowed .exe has no stdout/stderr: sys.stdout and sys.stderr are None
    r = run("""
        import sys
        from martin import winapi
        sys.stdout = sys.stderr = None
        winapi.hard_exit(0)
    """)
    assert r.returncode == 0
