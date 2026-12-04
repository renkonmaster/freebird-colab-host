"""End-to-end recovery test over the public Relay. Run inside freebird-collab/ after setup.py:

    python3 tests/test_recovery.py

Starts supervisor.py (fresh state in tests/_state) and a long-lived guest, then:
  1. guest joins, edits Cube.x = 5
  2. relay socket of the host is cut           -> host reconnects with the same code, guest gets the scene again (x = 5)
  3. guest edits x = 7, Blender host is kill -9'd -> supervisor restarts it from the autosave, same code, x = 7
  4. Blender host is frozen (SIGSTOP)           -> supervisor detects the stale heartbeat, restarts it, same code
  5. guest edits x = 11, socket cut again       -> edits still flow after all of the above (x = 11)
Only the default scene goes through the relay. Prints PASS/FAIL per step; exit code 1 on any failure.
"""
import glob, json, os, shutil, signal, subprocess, sys, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(HERE, "tests", "_state")
GDIR = os.path.join(HERE, "tests", "_guest")
BLENDER = glob.glob(os.path.join(HERE, "blender-*-linux-x64", "blender"))[0]
SAVE_EVERY = 3
for d in (STATE, GDIR):
    shutil.rmtree(d, ignore_errors=True)
os.makedirs(GDIR)

failures = []


def say(*a):
    print(time.strftime("%H:%M:%S"), "[test]", *a, flush=True)


def read(path):
    try:
        return json.load(open(path))
    except Exception:
        return {}


def wait(what, cond, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = cond()
        if v:
            return v
        time.sleep(0.5)
    return None


def check(name, ok):
    say(("PASS " if ok else "FAIL ") + name)
    if not ok:
        failures.append(name)


hb = lambda: read(os.path.join(STATE, "heartbeat.json"))
gs = lambda: read(os.path.join(GDIR, "status.json"))


def guest_set(x):
    json.dump({"cube_x": x}, open(os.path.join(GDIR, "cmd.json"), "w"))
    wait("cmd taken", lambda: not os.path.exists(os.path.join(GDIR, "cmd.json")), 10)
    time.sleep(SAVE_EVERY + 3)  # edit reaches the host and gets autosaved


def host_back(prev_pid, loads_before, timeout):
    up = wait("host up", lambda: (h := hb()).get("up") and h.get("pid") != prev_pid and h, timeout) if prev_pid else \
        wait("host up", lambda: (h := hb()).get("up") and h, timeout)
    g = wait("guest reload", lambda: (x := gs()).get("loads", 0) > loads_before and x, 60)
    return up, g


sup = subprocess.Popen([sys.executable, os.path.join(HERE, "supervisor.py"), "--state", STATE, "--hang-after", "20",
                        "--", "--save-every", str(SAVE_EVERY)], cwd=HERE)
guest = None
try:
    h = wait("room", lambda: (x := hb()).get("up") and x, 90)
    check("host created a room", bool(h))
    code = h["room"] if h else ""
    say("room code", code)
    env = dict(os.environ, BLENDER_USER_SCRIPTS=os.path.join(HERE, "scripts"))
    guest = subprocess.Popen([BLENDER, "-b", "--factory-startup", "--python", os.path.join(HERE, "tests", "guest.py"),
                              "--", "--state", STATE, "--dir", GDIR],
                             env=env, stdout=open(os.path.join(HERE, "tests", "_guest.log"), "w"), stderr=subprocess.STDOUT)
    g = wait("guest", lambda: (x := gs()).get("loads") == 1 and x, 60)
    check("guest joined and got the scene", bool(g))
    guest_set(5)

    say("--- step 2: cut the host's relay socket")
    pid = hb().get("pid")
    open(os.path.join(STATE, "inject_drop"), "w").close()
    wait("host down", lambda: not hb().get("up"), 15)
    up, g = host_back(None, 1, 90)
    check("room back after socket cut, same code", bool(up) and up["room"] == code and up["pid"] == pid)
    check("guest re-synced, Cube.x == 5", bool(g) and g["cube_x"] == 5)

    say("--- step 3: kill -9 Blender")
    guest_set(7)
    os.kill(hb()["pid"], signal.SIGKILL)
    up, g = host_back(pid, 2, 180)
    check("Blender restarted, same code", bool(up) and up["room"] == code)
    check("scene survived the crash, Cube.x == 7", bool(g) and g["cube_x"] == 7)

    say("--- step 4: freeze Blender (SIGSTOP)")
    pid = hb()["pid"]
    os.kill(pid, signal.SIGSTOP)
    up, g = host_back(pid, 3, 180)
    check("hung Blender replaced, same code", bool(up) and up["room"] == code)
    check("guest re-synced after hang", bool(g))

    say("--- step 5: edits still flow")
    guest_set(11)
    open(os.path.join(STATE, "inject_drop"), "w").close()
    wait("host down", lambda: not hb().get("up"), 15)
    up, g = host_back(None, 4, 90)
    check("guest edit after recovery reached the host, Cube.x == 11", bool(g) and g["cube_x"] == 11)
finally:
    open(os.path.join(STATE, "stop"), "w").close()
    open(os.path.join(GDIR, "quit"), "w").close()
    for proc in (sup, guest):
        if proc:
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                proc.kill()

say("RESULT:", "FAIL " + ", ".join(failures) if failures else "ALL PASS")
sys.exit(1 if failures else 0)
