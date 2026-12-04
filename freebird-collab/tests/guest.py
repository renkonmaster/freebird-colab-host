"""Long-lived headless test guest. Runs inside `blender -b`, driven by tests/test_recovery.py.

    blender -b --factory-startup --python tests/guest.py -- --state STATE --dir GUEST_DIR

Joins the room in STATE/room.txt over the Relay and stays there while the host goes away and comes back.
GUEST_DIR/cmd.json  {"cube_x": 5}  -> set Cube.location.x (then the file is deleted)
GUEST_DIR/status.json  written every 0.5 s: scene loads from the host, Cube.x, peers, status
GUEST_DIR/quit  -> leave and exit
"""
import argparse, json, os, sys, time

import addon_utils
import bpy

argv = sys.argv[sys.argv.index("--") + 1:]
ap = argparse.ArgumentParser()
ap.add_argument("--state", required=True)
ap.add_argument("--dir", required=True)
args = ap.parse_args(argv)
os.makedirs(args.dir, exist_ok=True)

addon_utils.enable("freebird_collab", default_set=True, persistent=False)
import freebird_collab as fc  # noqa: E402

s = fc._session
p = fc._prefs()
p.mode, p.display_name = "RELAY", "TestGuest"
loads = 0
orig_apply = s._apply_scene


def counting_apply(msg):
    global loads
    orig_apply(msg)
    loads += 1
    print(time.strftime("%H:%M:%S"), "[guest] scene from host loaded #", loads, flush=True)


s._apply_scene = counting_apply
code = open(os.path.join(args.state, "room.txt")).read().strip()
print("[guest] join", code, "->", fc.join_room(code), flush=True)

last = 0.0
while not os.path.exists(os.path.join(args.dir, "quit")):
    s.tick()
    cmd = os.path.join(args.dir, "cmd.json")
    if os.path.exists(cmd) and s.active:
        c = json.load(open(cmd))
        os.remove(cmd)
        ob = bpy.data.objects.get("Cube")
        if ob is not None and "cube_x" in c:
            ob.location.x = c["cube_x"]
            print(time.strftime("%H:%M:%S"), "[guest] set Cube.x =", c["cube_x"], flush=True)
    if time.time() - last > 0.5:
        last = time.time()
        ob = bpy.data.objects.get("Cube")
        st = {"loads": loads, "cube_x": round(ob.location.x, 4) if ob else None, "active": s.active,
              "status": s.status, "room": s.room, "peers": [x.name for x in s.peers.values()]}
        tmp = os.path.join(args.dir, "status.json.tmp")
        json.dump(st, open(tmp, "w"))
        os.replace(tmp, os.path.join(args.dir, "status.json"))
    time.sleep(0.02)
fc.leave_room()
