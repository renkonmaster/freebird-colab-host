# freebird-colab-host

Experiments with running Blender headless: on Google Colab (GPU render) and as a host for the
[FreebirdCollabo](https://github.com/niwanotorico/FreebirdCollabo) add-on.
Blender 5.3.0, add-on v0.13.0 (latest on upstream main as of 2026-12-04).

## Layout

- `colab/smoke_render.py` — run on Colab (`colab run --gpu T4 colab/smoke_render.py`): installs Blender, renders the default scene with Cycles (OptiX/CUDA) and prints the devices used. `colab/out.png` is the result of the earlier 4.4.3 run (640x360, 32 samples); the 5.3.0 version of the script has not been run on Colab yet.
- `freebird-collab/` — self-healing headless host for FreebirdCollabo. **Relay only** (the add-on's default public relay `wss://freebird-relay.chickenos.workers.dev`, or `--relay-url`).
  - `setup.py` downloads Blender 5.3.0 and the newest add-on zip from upstream main.
  - `host.py` runs inside `blender -b`: creates the room, keeps the room code in `state/room.txt` and reconnects with the same code whenever the room is lost. Autosaves the master scene to `state/master.blend`.
  - `supervisor.py` starts Blender with `host.py` and restarts it when it crashes, exits or hangs (stale heartbeat).
  - `tests/test_recovery.py` end-to-end test over the public relay (socket cut, `kill -9`, `SIGSTOP`).
- `docs/findings.md` — results, limits and costs.

## Run the host on Colab (Colab CLI)

Not yet run end to end on Colab.

### One-time setup (on your machine)

```sh
uv tool install google-colab-cli
colab sessions          # first run opens a browser for Google sign-in
```

- Sign-in is a Google account login (OAuth), not an API key.
- Check: a second `colab sessions` prints `No active sessions found on server.` without opening a browser.

### Start

```sh
python3 colab/freebird_room.py up [--room CODE] [--drive] [--idle-stop 60]
```

Creates a CPU VM (session `freebird`), installs Blender 5.3.0 and the add-on there, starts the self-healing host and prints the room code.
Guests: Blender > COLLAB panel > Relay > enter the code > Join.

- `--room CODE` fixed room code; pick one that is hard to guess, since the code is the only access control.
- `--drive` keeps the room code and `master.blend` in Google Drive (`MyDrive/freebird-state`) so a new VM resumes them. Asks for Drive access in the terminal.

### While it runs

```sh
python3 colab/freebird_room.py status   # room code, host UP/DOWN, guests
python3 colab/freebird_room.py logs     # tail of supervisor.log and the current Blender log
python3 colab/freebird_room.py save     # download master.blend to ./master.blend
```

### Stop

Compute units are used for as long as the VM exists.

1. Normal: `python3 colab/freebird_room.py down`. Stops the host, downloads `master.blend` to the current directory, then `colab stop`.
2. Automatic: with no guest in the room for `--idle-stop` minutes (default 60, also counted while the host is down, `0` = never), the supervisor exits with code 10 and the VM releases itself through Colab's runtime service (what `google.colab.runtime.unassign()` does). The scene is not downloaded; without `--drive` it is lost.
3. Force: `colab stop -s freebird`. Releases the VM at once, no save. Use it when `down` fails.

Check that nothing is left: `colab sessions` should print `No active sessions found on server.`

## Run the host on any Linux machine

```sh
cd freebird-collab
python3 setup.py
python3 supervisor.py                 # Ctrl+C or `touch state/stop` to end
cat state/room.txt                    # share this code; guests Join with it
```

Options: `--scene start.blend` (initial scene for the first start), `--name`, `--hang-after 60`,
and host options after `--`: `--save-every 30`, `--dead-after 75`, `--relay-url wss://...`, `--new-code-after 600`.
Logs: `state/supervisor.log`, `state/logs/blender-<n>.log`. Delete `state/` to start over with a new room code.

## How recovery works

| Failure | Detected by | Action |
| --- | --- | --- |
| Relay socket closed, relay error, network drop | `host.py`: link closed, or no message from the relay for 75 s (the add-on pings every 20 s), or no `welcome` within 20 s | Reconnect as host **with the same room code**, backoff 2 s → 60 s |
| Blender crash / exit / OOM kill | `supervisor.py`: process exited | Restart Blender from `state/master.blend`, same code |
| Blender hang | `supervisor.py`: `state/heartbeat.json` older than 60 s | SIGTERM, then SIGKILL, then restart |
| Blender dies right after start 3 times | `supervisor.py` | Start from `state/master.blend1` (previous save) |
| Code still held by a ghost host | relay answers `already has a host` | Keep retrying; after 600 s take a new code and write it to `state/room.txt` |

The relay lets a host claim any code that has no host, and guests that stayed in the room keep their seat
while the host is away. After each reconnect the host sends its master scene to every guest in the room, so all
converge on the host's copy. Trade-offs: edits made while the host was away are overwritten, and after a
Blender restart up to `--save-every` seconds of edits are lost.
Guests (normal Blender with the UI) are not auto-recovered: if their own connection drops, they press Join again with the same code.

## Gotchas

- `bpy.app.timers` do not fire with `blender -b`. The scripts loop on `freebird_collab._session.tick()` themselves.
- `host.py` reuses private add-on API (`_session._connect`, `_send_scene`, `_fail`) to reconnect with a fixed code; re-check after add-on updates.
- Enable the add-on with `addon_utils.enable(..., default_set=True)`; otherwise the add-on's preferences lookup raises `KeyError`.
- The upstream add-on zip carries no unix permissions. Extract with Python `zipfile` (or `chmod -R u+rwX`) instead of `unzip`.
