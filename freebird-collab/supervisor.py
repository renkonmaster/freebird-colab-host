"""Keep the headless FreebirdCollabo host running: restart Blender when it exits, crashes or hangs.

usage (inside this directory, after `python3 setup.py`):
    python3 supervisor.py [--state state] [--scene start.blend] [--name HeadlessHost] [-- extra host.py args]

- Runs `blender -b STATE/master.blend --python host.py -- --state STATE ...` (host.py keeps the Relay room).
- Blender exited for any reason (crash, segfault, OOM kill, script error) -> start it again, resuming from
  STATE/master.blend and the same room code (STATE/room.txt).
- STATE/heartbeat.json not updated for --hang-after seconds -> kill Blender and start it again.
- Restarts back off (2 s doubling to 60 s) when Blender keeps dying within 60 s of starting.
  After 3 quick deaths in a row it starts from STATE/master.blend1 (the previous save) instead,
  in case the latest save is what kills Blender.
- Ctrl+C / SIGTERM, or creating STATE/stop, stops Blender and the supervisor.
- --idle-exit N: no guest in the room for N seconds (counted from start, and also while the host is down)
  -> stop Blender and exit with code 10, so a wrapper can release the machine (see colab/freebird_room.py).
- Logs: STATE/supervisor.log and STATE/logs/blender-<n>.log (one per Blender run).
- --scene: only used on the first start, when STATE/master.blend does not exist yet.
"""
import argparse, glob, json, os, shutil, signal, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
BLENDER = glob.glob(os.path.join(HERE, "blender-*-linux-x64", "blender"))

ap = argparse.ArgumentParser()
ap.add_argument("--state", default=os.path.join(HERE, "state"))
ap.add_argument("--scene", default="", help="initial .blend for the first start")
ap.add_argument("--name", default="HeadlessHost")
ap.add_argument("--blender", default=BLENDER[0] if BLENDER else "")
ap.add_argument("--hang-after", type=float, default=60.0)
ap.add_argument("--max-restarts", type=int, default=0, help="0 = unlimited")
ap.add_argument("--idle-exit", type=float, default=0, help="exit 10 after this many seconds without guests (0 = never)")
args, host_args = ap.parse_known_args()
if host_args and host_args[0] == "--":
    host_args = host_args[1:]
if not args.blender:
    sys.exit("Blender not found; run setup.py first")

STATE = os.path.abspath(args.state)
os.makedirs(os.path.join(STATE, "logs"), exist_ok=True)
MASTER = os.path.join(STATE, "master.blend")
HEARTBEAT = os.path.join(STATE, "heartbeat.json")
STOP = os.path.join(STATE, "stop")
LOG = open(os.path.join(STATE, "supervisor.log"), "a")
if os.path.exists(STOP):
    os.remove(STOP)


def log(*a):
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " [supervisor] " + " ".join(map(str, a))
    print(line, flush=True)
    LOG.write(line + "\n")
    LOG.flush()


stopping = False


def on_signal(signum, _frame):
    global stopping
    stopping = True


signal.signal(signal.SIGINT, on_signal)
signal.signal(signal.SIGTERM, on_signal)

if args.scene and not os.path.exists(MASTER):
    shutil.copyfile(args.scene, MASTER)
    log("initial scene", args.scene, "->", MASTER)

env = dict(os.environ, BLENDER_USER_SCRIPTS=os.path.join(HERE, "scripts"))
run_n, quick_deaths, backoff = 0, 0, 2.0
last_guest = time.time()  # idle timer: reset whenever the heartbeat lists a guest
idle_exit = False
if args.idle_exit:
    log(f"idle exit after {args.idle_exit / 60:.0f} min without guests")

while not stopping:
    run_n += 1
    scene = MASTER if os.path.exists(MASTER) else ""
    if quick_deaths >= 3 and os.path.exists(MASTER + "1"):
        scene = MASTER + "1"
        log("Blender keeps dying right after start; trying the previous save", scene)
    cmd = [args.blender, "-b"] + ([scene] if scene else []) + [
        "--python-exit-code", "3", "--python", os.path.join(HERE, "host.py"),
        "--", "--state", STATE, "--name", args.name] + host_args
    blog = os.path.join(STATE, "logs", f"blender-{run_n}.log")
    started = time.time()
    try:
        os.remove(HEARTBEAT)
    except FileNotFoundError:
        pass
    proc = subprocess.Popen(cmd, env=env, stdout=open(blog, "w"), stderr=subprocess.STDOUT, start_new_session=True)
    log(f"run {run_n}: Blender pid {proc.pid} scene={scene or '(factory)'} log={blog}")

    reason = None
    while reason is None:
        time.sleep(1)
        rc = proc.poll()
        if rc is not None:
            reason = f"exited with code {rc}"
        elif stopping or os.path.exists(STOP):
            stopping = True
            reason = "stop requested"
        else:
            try:
                beat = os.path.getmtime(HEARTBEAT)
            except FileNotFoundError:
                beat = started  # still loading: give it the same grace period from start
            if time.time() - beat > args.hang_after:
                reason = f"no heartbeat for {time.time() - beat:.0f}s (hung)"
            elif args.idle_exit:
                try:
                    if json.load(open(HEARTBEAT)).get("peers"):
                        last_guest = time.time()
                except Exception:
                    pass  # missing / being replaced: keeps counting as idle
                if time.time() - last_guest > args.idle_exit:
                    idle_exit = stopping = True
                    reason = f"no guests for {(time.time() - last_guest) / 60:.0f} min (idle)"

    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    try:
        room = json.load(open(HEARTBEAT)).get("room")
    except Exception:
        room = None
    lived = time.time() - started
    log(f"run {run_n}: Blender {reason} after {lived:.0f}s (room {room})")
    if stopping:
        break
    if args.max_restarts and run_n > args.max_restarts:
        log("max restarts reached; giving up")
        sys.exit(1)
    if lived < 60:
        quick_deaths += 1
        log(f"restarting in {backoff:.0f}s")
        for _ in range(int(backoff)):
            if stopping:
                break
            time.sleep(1)
        backoff = min(backoff * 2, 60.0)
    else:
        quick_deaths, backoff = 0, 2.0
        log("restarting now")

log("stopped" + (" (idle, exit 10)" if idle_exit else ""))
sys.exit(10 if idle_exit else 0)
