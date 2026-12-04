# Findings

## Colab (2026-12-04, Blender 4.4.3)
- `colab` CLI (google-colab-cli) was already logged in. T4 allocation failed once with `Service Unavailable` and succeeded on the retry after 30 s.
- Blender 4.4.3 on the T4 VM: Cycles saw `Tesla T4` as CUDA and OPTIX. Render of 640x360 at 32 samples took 8.8 s in total (BVH build about 3 s).
- T4 usage rate: 1.32 compute units/h. Balance 600.00 -> 599.98, so this work used about 0.02 units. The session was stopped (`Active assignments: 0`).
- No upfront declaration of usage is required. Units are consumed only while a session is allocated.
- The free tier has no fixed quota, GPUs are heavily restricted, and non-notebook-UI remote control may be terminated without notice. Notebooks run for at most 12 hours and idle runtimes are reclaimed. There is no autoscaling or automatic recovery from Colab itself; a lost VM ends the host (see "Recovery" for what is covered).
- Not yet run on Colab with Blender 5.3.0 (`colab/smoke_render.py` was updated but not executed).

## FreebirdCollabo headless host (v0.13.0)
- Blender 4.4.3 (earlier): host `blender -b` creates a room, the guest joins, the host scene (89 KB) is delivered and a guest edit (Cube.x = 9) reaches the host, over Direct and over the default Cloudflare relay.
- Blender 5.3.0 (2026-12-04, local Linux): the add-on loads and syncs over the relay without changes. v0.13.0 is still the newest upstream version (main `078dd48`).
- The add-on has no reconnect of its own: on disconnect or a relay error the session calls `_fail()` and leaves the room.
- The relay (`relay/cloudflare/src/index.js`) creates a room for a host `hello` with any code that has no host, and the room lives as long as any socket is in it. That is what lets the host come back under the same code.

## Recovery (2026-12-04, Blender 5.3.0, public relay)
`freebird-collab/tests/test_recovery.py`, all steps passed:

| Step | Result |
| --- | --- |
| Host relay socket cut | Reconnected with the same code in about 1 s, guest got the scene again, Cube.x = 5 kept |
| `kill -9` Blender | Supervisor restarted it in 2 s, room back with the same code about 3 s later, Cube.x = 7 restored from the 3 s autosave |
| `SIGSTOP` Blender | Stale heartbeat detected after 20 s (test setting), killed and restarted, same code |
| Edit after all of the above | Guest edit Cube.x = 11 reached the host |

- No `already has a host` error occurred after `kill -9`: the relay had dropped the old socket before the new one connected.
- Unreachable relay: retries with 2, 4, 8, 16 ... 60 s backoff.
- Not verified: Colab VM loss (the state dir is on the VM disk and is gone with it), a real network partition (half-open socket; covered only by the 75 s silence timeout), long sessions, 5 participants, guests on Blender 5.3 with the UI.

## Relay load
- The relay analysis in the add-on repo (`docs/relay-load-analysis.md`) measured 2-4 participants only. The Cloudflare free plan allows 100,000 requests/day shared by all rooms on the public relay. Estimated 4 people editing on the optimized version: about 97 requests/min (about 17,000 for 3 hours); on the unoptimized version about 317 requests/min (about 57,000 for 3 hours). Which version the public relay runs is unchecked.
- Each host reconnect costs a few requests plus one scene snapshot per guest, which is small next to the numbers above.

## Decisions
- Connect only through the Relay (no Direct mode).
- When a session is wanted, run `supervisor.py` on Colab (CPU runtime is enough for the host; its rate was not measured), share the code in `state/room.txt`, run `colab stop` afterwards.
- Download `state/master.blend` periodically, since the Colab VM disk is lost on termination.

## Open items
- Run `colab/smoke_render.py` and `supervisor.py` on Colab with Blender 5.3.0 (apt package list may need updating).
- Decide how to keep `colab exec` alive for about 3 hours (foreground exec vs. background process on the VM).
- Copy `state/` off the VM (e.g. Google Drive) so a new VM can resume the same room and scene.
- Measure relay request counts with 4-5 headless clients.
- Optionally run a private relay (`relay/collab_relay.py` in the add-on repo) to avoid the shared Cloudflare quota.
