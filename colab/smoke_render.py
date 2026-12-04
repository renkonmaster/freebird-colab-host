import subprocess, os, textwrap

def sh(cmd):
    print("$", cmd, flush=True)
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    print(r.stdout[-3000:], r.stderr[-1500:], flush=True)
    return r.returncode

sh("nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv")
sh("apt-get install -y -qq libxi6 libxrender1 libxkbcommon0 libsm6 libgl1 libxfixes3 libxxf86vm1 libegl1 xz-utils >/dev/null 2>&1; echo apt done")
V = "5.3.0"
sh(f"cd /content && wget -q https://download.blender.org/release/Blender{V.rsplit('.', 1)[0]}/blender-{V}-linux-x64.tar.xz && tar xf blender-{V}-linux-x64.tar.xz && echo extracted")
B = f"/content/blender-{V}-linux-x64/blender"
sh(f"{B} --version")
open("/content/r.py", "w").write(textwrap.dedent("""
    import bpy
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.samples = 32
    sc.render.resolution_x = 640; sc.render.resolution_y = 360
    prefs = bpy.context.preferences.addons['cycles'].preferences
    for t in ('OPTIX', 'CUDA'):
        try:
            prefs.compute_device_type = t
            prefs.get_devices()
            devs = [d for d in prefs.devices if d.type == t]
            if devs: break
        except Exception as e:
            print('ERR', t, e)
    for d in prefs.devices:
        d.use = d.type != 'CPU'
        print('DEVICE', d.name, d.type, d.use)
    sc.cycles.device = 'GPU'
    sc.render.filepath = '/content/out.png'
    bpy.ops.render.render(write_still=True)
    print('RENDERED', bpy.app.version_string)
"""))
sh(f"cd /content && {B} -b --factory-startup --python /content/r.py 2>&1 | grep -E 'DEVICE|ERR|RENDERED|Time|Blender [0-9]' ")
sh("ls -la /content/out.png")
