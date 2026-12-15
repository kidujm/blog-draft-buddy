import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from settings import S

APP = Path(__file__).resolve().parent
ICON = APP / "icon.ico"
LINK = Path(S["shortcut_dir"]).expanduser() / "블로그 초안 버디.lnk"
SIZES = (16, 24, 32, 48, 64, 128, 256)
ORANGE, INK, CREAM = "#D97757", "#1F1E1D", "#F5F0E8"
PIXELS = [
    (3, 1, 10, 7, ORANGE), (2, 4, 1, 2, ORANGE), (13, 4, 1, 2, ORANGE),
    (4, 8, 1, 2, ORANGE), (6, 8, 1, 2, ORANGE), (9, 8, 1, 2, ORANGE), (11, 8, 1, 2, ORANGE),
    (5, 3, 1, 2, INK), (10, 3, 1, 2, INK),
]


def frame(size):
    cell = size / 16
    im = Image.new("RGBA", (size, size), CREAM)
    d = ImageDraw.Draw(im)
    for x, y, w, h, color in PIXELS:
        x0, y0 = round(x * cell), round((y + 3) * cell)
        d.rectangle((x0, y0, round((x + w) * cell) - 1, round((y + 3 + h) * cell) - 1), fill=color)
    return im


frames = [frame(s) for s in SIZES]
frames[-1].save(ICON, format="ICO", sizes=[(s, s) for s in SIZES], append_images=frames[:-1])

pythonw = Path(sys.executable).with_name("pythonw.exe")
ps = f"""
$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{LINK}')
$s.TargetPath = '{pythonw}'
$s.Arguments = '"{APP / "launch.pyw"}"'
$s.WorkingDirectory = '{APP}'
$s.IconLocation = '{ICON},0'
$s.Save()
"""
subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
