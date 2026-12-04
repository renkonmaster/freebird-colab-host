"""Install Blender and the latest FreebirdCollabo add-on into this directory (no root, no user config touched).

usage: python3 setup.py   (run inside this directory; works the same on a Colab VM)
Creates ./blender-5.3.0-linux-x64/ and ./scripts/addons/freebird_collab/ (both git-ignored).
The add-on is always re-downloaded from the upstream main branch, so every run picks up the newest release zip.
"""
import os, re, subprocess, tarfile, urllib.request, zipfile

VER = "5.3.0"
SERIES = ".".join(VER.split(".")[:2])
BLENDER_DIR = f"blender-{VER}-linux-x64"
BLENDER_URL = f"https://download.blender.org/release/Blender{SERIES}/{BLENDER_DIR}.tar.xz"
ADDON_URL = "https://github.com/niwanotorico/FreebirdCollabo/raw/main/freebird_collab_addon.zip"

if not os.path.isdir(BLENDER_DIR):
    print("downloading", BLENDER_URL, flush=True)
    urllib.request.urlretrieve(BLENDER_URL, "blender.tar.xz")
    with tarfile.open("blender.tar.xz") as t:
        t.extractall()
    os.remove("blender.tar.xz")

os.makedirs("scripts/addons", exist_ok=True)
print("downloading", ADDON_URL, flush=True)
urllib.request.urlretrieve(ADDON_URL, "addon.zip")
# Extract with zipfile: the upstream zip has no unix permissions, so `unzip` yields d--------- directories.
with zipfile.ZipFile("addon.zip") as z:
    z.extractall("scripts/addons")
os.remove("addon.zip")

src = open("scripts/addons/freebird_collab/__init__.py", encoding="utf-8").read()
m = re.search(r'"version":\s*\(([^)]*)\)', src)
print("add-on version:", m.group(1).replace(" ", "").replace(",", ".") if m else "?", flush=True)
subprocess.run([f"./{BLENDER_DIR}/blender", "-b", "--factory-startup", "--version"], check=True)
