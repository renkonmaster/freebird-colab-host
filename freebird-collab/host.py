"""Headless FreebirdCollabo host that keeps its Relay room alive. Runs inside `blender -b`.

Started by supervisor.py, which restarts Blender when it dies or hangs:
    blender -b [STATE/master.blend] --python host.py -- --state STATE [--name N] [--save-every S] ...

What it does
- Always connects through the Relay (the add-on's default public relay unless --relay-url is given).
- Keeps one room code for the whole life of the state dir (STATE/room.txt). After any failure
  (relay error, socket closed, no traffic for --dead-after seconds, no welcome) it reconnects as host
  with the same code, with exponential backoff. The relay lets a host claim any code that has no host,
  and guests that stayed in the room keep their seat.
- After every (re)connect it pushes the master scene to the guests already in the room, so everyone
  converges on the host's copy (edits a guest made while the host was away are overwritten).
- Saves the master scene to STATE/master.blend every --save-every seconds, so a restarted Blender
  resumes from it.
- Writes STATE/heartbeat.json every 2 s; the supervisor kills Blender when it goes stale (hang).

Test hooks (used by tests/test_recovery.py): creating STATE/inject_drop cuts the relay socket.
"""
import argparse, json, os, sys, time, traceback

import addon_utils
import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ap = argparse.ArgumentParser(prog="host.py")
ap.add_argument("--state", required=True)
ap.add_argument("--name", default="HeadlessHost")
ap.add_argument("--relay-url", default="", help="empty = add-on default public relay")
ap.add_argument("--save-every", type=float, default=30.0)
ap.add_argument("--dead-after", type=float, default=75.0, help="no message from the relay for this long = dead link")
ap.add_argument("--welcome-timeout", type=float, default=20.0)
ap.add_argument("--max-backoff", type=float, default=60.0)
ap.add_argument("--new-code-after", type=float, default=600.0,
                help="give up the old code after this many seconds of 'already has a host' errors (0 = never)")
args = ap.parse_args(argv)

STATE = os.path.abspath(args.state)
os.makedirs(STATE, exist_ok=True)
MASTER = os.path.join(STATE, "master.blend")
ROOM_FILE = os.path.join(STATE, "room.txt")
HEARTBEAT = os.path.join(STATE, "heartbeat.json")
DROP_HOOK = os.path.join(STATE, "inject_drop")


def log(*a):
    print(time.strftime("%H:%M:%S"), "[host]", *a, flush=True)


def write_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


addon_utils.enable("freebird_collab", default_set=True, persistent=False)
import freebird_collab as fc  # noqa: E402

s = fc._session
p = fc._prefs()
p.mode = "RELAY"  # Relay only, never Direct
p.display_name = args.name
if args.relay_url:
    p.relay_url = args.relay_url
URL = fc._relay_url(p)
log(f"add-on v{'.'.join(map(str, fc.bl_info['version']))}, Blender {bpy.app.version_string}, relay {URL}")

if os.path.abspath(bpy.data.filepath or "") != MASTER:
    if bpy.data.filepath:
        log("opened", bpy.data.filepath, "-> saving as master")
    bpy.ops.wm.save_as_mainfile(filepath=MASTER)  # the add-on's Save Master Scene also needs a filepath
log("master scene:", bpy.data.filepath, "objects:", len(bpy.data.objects))

code = open(ROOM_FILE).read().strip().upper() if os.path.exists(ROOM_FILE) else ""


def connect():
    """create_room() with a fixed code: same steps as CollabSession.create_room, but hello carries our code."""
    s.leave()
    s.role = "host"
    s.name, s.color = p.display_name, tuple(p.color)
    s.error = ""
    try:
        s._connect(URL, room=code)
    except Exception as e:  # DNS, TLS, handshake... all mean 'try again later'
        s._fail(f"create failed: {e}")
        return False
    s.status = "creating room..."
    return True


def healthy():
    return s.link is not None and s.link.connected and s.uid is not None


backoff = 2.0
next_try = 0.0
attempt_t = None  # when the current connection attempt started (None = in a room or idle)
host_taken_since = None
last_rx_n, last_rx_t = -1, time.time()
last_save = time.time()
last_beat = 0.0
was_up = False

while True:
    now = time.time()
    try:
        s.tick()
    except Exception:
        log("tick error:\n" + traceback.format_exc())
        s._fail("tick error")

    if os.path.exists(DROP_HOOK):
        os.remove(DROP_HOOK)
        log("TEST: cutting the relay socket")
        try:
            s.link._sock.shutdown(2)
        except Exception as e:
            log("drop hook:", e)

    if s.stats["rx"] != last_rx_n:
        last_rx_n, last_rx_t = s.stats["rx"], now

    if healthy():
        if not was_up:  # just got a welcome
            was_up, attempt_t, backoff, host_taken_since = True, None, 2.0, None
            if s.room != code:
                code = s.room
                write_atomic(ROOM_FILE, code + "\n")
            guests = [(uid, x.name) for uid, x in s.peers.items() if x.role != "host"]
            log(f"ROOM {code} up; guests already here: {[n for _, n in guests]}")
            for uid, _ in guests:  # converge everyone on the master scene
                s._send_scene(uid)
        elif now - last_rx_t > args.dead_after:
            log(f"no traffic from the relay for {now - last_rx_t:.0f}s; reconnecting")
            s._fail("dead link")
    else:
        if was_up:
            was_up = False
            log(f"room lost ({s.error or s.status}); will reconnect with code {code or '(new)'}")
            next_try = now + 1.0
        if attempt_t is not None and s.link is not None and now - attempt_t > args.welcome_timeout:
            log("no welcome from the relay; retrying")
            s._fail("welcome timeout")
        if s.link is None and now >= next_try:
            err = s.error or ""
            if "already has a host" in err:
                host_taken_since = host_taken_since or now
                if args.new_code_after and now - host_taken_since > args.new_code_after:
                    log(f"code {code} still has another host after {args.new_code_after:.0f}s; taking a new code")
                    code, host_taken_since = "", None
            if attempt_t is not None:  # previous attempt failed
                log(f"connect failed ({err}); next try in {backoff:.0f}s")
                next_try = now + backoff
                backoff = min(backoff * 2, args.max_backoff)
                attempt_t = None
            else:
                log(f"connecting to relay as host of {code or '(new room)'}")
                connect()
                attempt_t, last_rx_t = now, now

    if now - last_save >= args.save_every:
        last_save = now
        try:
            bpy.ops.wm.save_mainfile()
        except Exception as e:
            log("save failed:", e)

    if now - last_beat >= 2.0:
        last_beat = now
        write_atomic(HEARTBEAT, json.dumps({
            "t": now, "pid": os.getpid(), "room": code, "up": healthy(), "status": s.status,
            "peers": [x.name for x in s.peers.values()],
        }))
    time.sleep(0.02)
