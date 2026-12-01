"""
orchestrator_scrap.py - runs all scrapers in parallel.

Everything each scraper prints (stdout AND stderr, including tracebacks and
progress bars) is written straight to its own log file while it runs, so you
can follow a scraper with `tail -f logs/LOG-scrap-itau.log` and nothing is
kept in memory. The console only shows short status lines.

Usage:
    python orchestrator_scrap.py                  # runs every script in SCRIPTS
    python orchestrator_scrap.py scrap-itau.py    # runs only the ones you name
"""
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "logs")

# List of your scraper files
SCRIPTS = [
    "scrap-basa.py",
    "scrap-continental.py",
    "scrap-cooperativa_universitaria.py",
    "scrap-paraguayo_japonesa.py",
    "scrap-itau.py",
]

# Run the parser/dashboard generator once the scrapers finish
RUN_PARSER_AFTER = False
PARSER_SCRIPT = "parser_dashboard.py"

# Seconds between "still running" status lines on the console (0 = disabled)
STATUS_INTERVAL = 60
# Lines of the log shown on the console when a script fails
FAILURE_TAIL_LINES = 15


def log_path_for(script_name):
    return os.path.join(LOG_DIR, f"LOG-{os.path.splitext(script_name)[0]}.log")


def last_log_line(path, max_chars=110):
    """Last non-empty line of a log (handles \\r progress bars) without reading the whole file."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 4096))
            chunk = f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = [ln.strip() for ln in re.split(r"[\r\n]+", chunk) if ln.strip()]
    return lines[-1][:max_chars] if lines else ""


def tail_lines(path, count):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return [ln.rstrip() for ln in f.read().splitlines() if ln.strip()][-count:]
    except OSError:
        return []


def run_script(script_name):
    """
    Runs one script as a subprocess whose stdout+stderr go directly to its log
    file. Returns a result dict.
    """
    script_path = os.path.join(BASE_DIR, script_name)
    log_path = log_path_for(script_name)
    started = time.time()
    print(f"[*] Launched: {script_name}  ->  {os.path.relpath(log_path, BASE_DIR)}")

    open(log_path, "wb").close()  # start each run with an empty log
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"      # lines reach the file immediately
    env["PYTHONIOENCODING"] = "utf-8"

    returncode = None
    try:
        # Append mode: our header/footer and the child's output never overwrite each other
        with open(log_path, "ab") as log:
            log.write(f"=== {script_name} started {datetime.now():%Y-%m-%d %H:%M:%S} ===\n".encode("utf-8"))
            log.flush()
            process = subprocess.Popen(
                [sys.executable, "-u", "-X", "utf8", script_path],
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=BASE_DIR,
                env=env,
            )
            returncode = process.wait()
            elapsed = time.time() - started
            footer = f"\n=== {script_name} finished with exit code {returncode} in {elapsed:.1f}s ===\n"
            log.write(footer.encode("utf-8"))
    except Exception as e:
        returncode = -1
        with open(log_path, "ab") as log:
            log.write(f"\n=== could not run {script_name}: {e} ===\n".encode("utf-8"))

    elapsed = time.time() - started
    status = "SUCCESS" if returncode == 0 else f"ERROR (exit code {returncode})"
    print(f"[{'✓' if returncode == 0 else '-'}] {status}: {script_name} in {elapsed:.0f}s")
    if returncode != 0:
        print(f"    Last lines of {os.path.relpath(log_path, BASE_DIR)}:")
        for line in tail_lines(log_path, FAILURE_TAIL_LINES):
            print(f"    | {line}")
    return {"script": script_name, "returncode": returncode, "seconds": elapsed, "log": log_path}


def main():
    scripts = sys.argv[1:] or SCRIPTS
    os.makedirs(LOG_DIR, exist_ok=True)

    print("==================================================")
    print("[*] Launching Master Parallel Scraping Pipeline...")
    print("==================================================\n")
    start_time = time.time()

    results = []
    with ThreadPoolExecutor(max_workers=len(scripts)) as executor:
        futures = {executor.submit(run_script, name): name for name in scripts}
        pending = dict(futures)
        next_status = start_time + STATUS_INTERVAL
        # Periodic heartbeat showing the last line each running scraper printed
        while pending:
            done_now = [f for f in pending if f.done()]
            for f in done_now:
                results.append(f.result())
                del pending[f]
            if not pending:
                break
            time.sleep(1)
            if STATUS_INTERVAL and time.time() >= next_status:
                next_status += STATUS_INTERVAL
                minutes = (time.time() - start_time) / 60
                print(f"\n[..] Still running after {minutes:.1f} min:")
                for name in pending.values():
                    print(f"     {name}: {last_log_line(log_path_for(name))}")

    failures = [r for r in results if r["returncode"] != 0]

    if RUN_PARSER_AFTER and len(failures) < len(results):
        print(f"\n[*] Running {PARSER_SCRIPT}...")
        parser_result = run_script(PARSER_SCRIPT)
        results.append(parser_result)
        failures += [parser_result] if parser_result["returncode"] != 0 else []

    elapsed_time = time.time() - start_time
    print("\n--------------------------------------------------")
    for r in sorted(results, key=lambda x: x["script"]):
        mark = "OK " if r["returncode"] == 0 else "ERR"
        print(f" [{mark}] {r['script']:<40} {r['seconds']:>7.0f}s   {os.path.relpath(r['log'], BASE_DIR)}")
    print("--------------------------------------------------")
    print(f"[✓] All tasks completed in {elapsed_time:.2f} seconds. {len(failures)} failed.")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()