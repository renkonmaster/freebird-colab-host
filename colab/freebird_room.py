#!/usr/bin/env python3
"""Open / watch / close a FreebirdCollabo room hosted on a Google Colab VM, from your terminal.

Needs only the official Colab CLI on this machine (`colab`, package google-colab-cli, logged in) and Python 3.
Nothing else is installed locally; Blender runs on the Colab VM.

    python3 colab/freebird_room.py up [--room CODE] [--drive] [--session freebird]
    python3 colab/freebird_room.py status      # room code, host up/down, peers
    python3 colab/freebird_room.py logs        # tail of supervisor.log and the current Blender log
    python3 colab/freebird_room.py save [OUT]  # download master.blend (default ./master.blend)
    python3 colab/freebird_room.py down        # stop the host, download master.blend, `colab stop`

up: `colab new` (CPU VM) -> upload freebird-collab/{setup,host,supervisor}.py -> apt + setup.py on the VM
    -> start supervisor.py in the background -> wait for the room and print its code.
--idle-stop MIN (default 60): when no guest has been in the room for MIN minutes, the VM releases itself
    (supervisor exits 10 -> POST to Colab's runtime service, same as google.colab.runtime.unassign()).
    Without --drive the scene on the VM is lost with it. 0 = never.
--drive keeps state (room code + master.blend) in Google Drive (MyDrive/freebird-state), so a new VM resumes
    the same room and scene. Without it the state lives on the VM disk and is gone with the VM.
Compute units are used while the session exists; always finish with `down` (or `colab stop`).
"""
import argparse, json, os, re, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REMOTE = "/content/freebird-collab"
FILES = ["setup.py", "host.py", "supervisor.py"]
APT = "libxi6 libxrender1 libxkbcommon0 libsm6 libgl1 libxfixes3 libxxf86vm1 libegl1 xz-utils"

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("cmd", choices=["up", "status", "logs", "save", "down"])
ap.add_argument("out", nargs="?", default="master.blend", help="save: local path for master.blend")
ap.add_argument("-s", "--session", default="freebird")
ap.add_argument("--room", default="", help="up: fixed room code (pick one that is hard to guess)")
ap.add_argument("--drive", action="store_true", help="up: keep state in Google Drive")
ap.add_argument("--idle-stop", type=float, default=60, help="up: release the VM after this many minutes without guests (0 = never)")
args = ap.parse_args()
S = ["-s", args.session]


def colab(*a, input=None, check=True):
    r = subprocess.run(["colab", *a], input=input, text=True, capture_output=True)
    if check and r.returncode != 0:
        sys.exit(f"colab {' '.join(a)} failed:\n{r.stdout}{r.stderr}")
    return r.stdout


def remote(code):
    """Run Python on the VM kernel and return its printed output."""
    return colab("exec", *S, "--timeout", "0", input=code)  # setup.py prints nothing for minutes


def state_dir():
    out = remote(f"import os; print('@@STATE@@' + (open('{REMOTE}/state_path').read().strip() if os.path.exists('{REMOTE}/state_path') else ''))")
    m = re.search(r"@@STATE@@(\S*)", out)
    if not m or not m.group(1):
        sys.exit(f"no host set up in session {args.session} (run `up` first)")
    return m.group(1)


def heartbeat(state):
    out = remote(f"import os\np='{state}/heartbeat.json'\nprint('@@HB@@' + (open(p).read() if os.path.exists(p) else '{{}}'))")
    m = re.search(r"@@HB@@(\{.*\})", out)
    return json.loads(m.group(1)) if m else {}


if args.cmd == "up":
    if f"[{args.session}]" in colab("sessions", check=False):
        print(f"[1/5] reusing the running session {args.session}")
    else:
        print(f"[1/5] colab new -s {args.session} (CPU)")
        colab("new", *S)
    state = "/content/drive/MyDrive/freebird-state" if args.drive else f"{REMOTE}/state"
    if args.drive:
        print("      mounting Google Drive: follow the prompt below")
        if subprocess.run(["colab", "drivemount", *S]).returncode != 0:  # interactive: needs this terminal
            sys.exit(f"drivemount failed; the session is still running: `colab stop -s {args.session}`")
    remote(f"import os; os.makedirs('{REMOTE}', exist_ok=True); os.makedirs('{state}', exist_ok=True)")
    print("[2/5] uploading", ", ".join(FILES))
    for f in FILES:
        colab("upload", *S, os.path.join(ROOT, "freebird-collab", f), f"{REMOTE}/{f}")
    print("[3/5] installing Blender + add-on on the VM (a few minutes)")
    out = remote(f"""
import subprocess, os
os.chdir('{REMOTE}')
subprocess.run('apt-get install -y -qq {APT} > /dev/null 2>&1', shell=True)
r = subprocess.run(['python3', 'setup.py'], capture_output=True, text=True)
print(r.stdout[-1500:], r.stderr[-1500:])
print('@@RC@@', r.returncode)
""")
    print("      " + "\n      ".join(l for l in out.splitlines() if re.search(r"Blender \d|add-on version|Error|error", l)))
    if "@@RC@@ 0" not in out:
        sys.exit("setup.py failed on the VM:\n" + out + f"\nThe session is still running: `colab stop -s {args.session}`")
    print("[4/5] starting supervisor.py in the background")
    room_line = f"open('{state}/room.txt', 'w').write('{args.room.strip().upper()}\\n')" if args.room else "pass"
    remote(f"""
import subprocess, os
os.chdir('{REMOTE}')
open('state_path', 'w').write('{state}')
{room_line}
for p in ('stop', 'heartbeat.json'):
    try: os.remove(os.path.join('{state}', p))
    except FileNotFoundError: pass
open('run_host.py', 'w').write('''
import os, subprocess, sys, time, urllib.request
rc = subprocess.call([sys.executable, "supervisor.py", "--state", "{state}", "--idle-exit", "{args.idle_stop * 60:.0f}"])
print(time.strftime("%H:%M:%S"), "supervisor exited", rc, flush=True)
if rc == 10:  # idle: release this VM, as google.colab.runtime.unassign() does
    addr = os.environ.get("TBE_RUNTIME_ADDR")
    print("idle: unassigning the VM via", addr, flush=True)
    urllib.request.urlopen(urllib.request.Request(f"http://{{addr}}/unassign", method="POST"), timeout=30)
''')
subprocess.Popen(['python3', 'run_host.py'], stdout=open('supervisor.out', 'w'),
                 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
""")
    print("[5/5] waiting for the room")
    for _ in range(40):
        hb = heartbeat(state)
        if hb.get("up"):
            print(f"\n  ROOM CODE: {hb['room']}\n")
            print("  Guests: Blender > COLLAB panel > Relay > enter the code > Join.")
            print(f"  Check:   python3 colab/freebird_room.py status -s {args.session}")
            print(f"  Finish:  python3 colab/freebird_room.py down -s {args.session}")
            if args.idle_stop:
                print(f"  Auto:    the VM releases itself after {args.idle_stop:.0f} min without guests")
            break
        time.sleep(5)
    else:
        sys.exit("the room did not come up in time; see `logs`")

elif args.cmd == "status":
    hb = heartbeat(state_dir())
    if not hb:
        print("no heartbeat yet")
    else:
        age = time.time() - hb.get("t", 0)
        print(f"room {hb.get('room')}  host {'UP' if hb.get('up') else 'DOWN'}  status: {hb.get('status')}  "
              f"peers: {', '.join(hb.get('peers') or []) or '-'}  (heartbeat {age:.0f}s ago)")

elif args.cmd == "logs":
    st = state_dir()
    print(remote(f"""
import glob, os, subprocess
print(subprocess.run(['tail', '-n', '15', '{st}/supervisor.log'], capture_output=True, text=True).stdout)
logs = sorted(glob.glob('{st}/logs/blender-*.log'), key=os.path.getmtime)
if logs:
    print('==', logs[-1])
    print(subprocess.run(['tail', '-n', '25', logs[-1]], capture_output=True, text=True).stdout)
"""))

elif args.cmd == "save":
    colab("download", *S, f"{state_dir()}/master.blend", args.out)
    print("saved", args.out)

elif args.cmd == "down":
    st = state_dir()
    remote(f"open('{st}/stop', 'w').close()")
    print("stopping the host...")
    time.sleep(8)
    colab("download", *S, f"{st}/master.blend", args.out, check=False)
    if os.path.exists(args.out):
        print("saved", args.out)
    colab("stop", *S)
    print(f"session {args.session} stopped")
