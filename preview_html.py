"""원고 폴더 → 이미지까지 넣은 미리보기 HTML 한 장.

python preview_html.py <원고 폴더> [--open]
"""
import base64
import html
import os
import re
import sys
from pathlib import Path

import markdown

from settings import S, draft_glob

IMAGE = re.compile(r"^`\[([^\]]+\.(?:png|jpe?g|gif|webp))\]`$")
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
FONT = "https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/woff2/PretendardVariable.woff2"

CSS = """
@font-face { font-family: "Pretendard"; src: url("%s") format("woff2-variations"); font-weight: 45 920; font-display: swap; }
body { margin: 0; background: #fff; color: #1f1f1f; font-family: "Pretendard", sans-serif; line-height: 1.75; word-break: keep-all; }
main { max-width: 760px; margin: 0 auto; padding: 48px 24px 120px; }
h1 { font-size: 30px; line-height: 1.35; margin: 0 0 20px; }
h2 { font-size: 22px; margin: 56px 0 12px; }
.meta { color: #666; font-size: 14px; border-bottom: 1px solid #e5e5e5; padding-bottom: 16px; }
.meta ul { margin: 0; padding-left: 18px; }
.summary { margin: 20px 0 32px; padding-left: 14px; border-left: 3px solid #1f1f1f; }
figure { margin: 28px 0; }
figure img { width: 100%%; height: auto; border: 1px solid #e5e5e5; display: block; }
figcaption { font-size: 14px; color: #444; margin-top: 8px; }
.alt { font-size: 13px; color: #888; margin-top: 4px; }
.missing { padding: 24px; border: 1px dashed #c00; color: #c00; }
table { border-collapse: collapse; width: 100%%; font-size: 14px; margin: 16px 0; }
th, td { border: 1px solid #ddd; padding: 8px 10px; text-align: left; vertical-align: top; }
th { background: #f6f6f6; }
pre { background: #f6f6f6; padding: 14px 16px; overflow-x: auto; font-size: 14px; white-space: pre-wrap; }
code { font-family: Consolas, monospace; }
a { color: #1f5fbf; }
""" % FONT


def figure(folder, name, caption, alt):
    f = folder / "images" / name
    if f.is_file():
        data = base64.b64encode(f.read_bytes()).decode()
        img = f'<img src="data:{MIME[f.suffix.lower()]};base64,{data}" alt="{html.escape(alt)}">'
    else:
        img = f'<div class="missing">이미지 없음: images/{html.escape(name)}</div>'
    cap = f"<figcaption>{html.escape(caption)}</figcaption>" if caption else ""
    alt_line = f'<div class="alt">alt: {html.escape(alt)}</div>' if alt else ""
    return f"\n<figure>{img}{cap}{alt_line}</figure>\n"


def body_html(folder, text):
    lines, out, i, fence = text.split("\n"), [], 0, False
    while i < len(lines):
        s = lines[i].strip()
        if s.startswith("```"):
            fence = not fence
        m = None if fence else IMAGE.match(s)
        if not m:
            out.append(lines[i])
            i += 1
            continue
        caption = alt = ""
        if i + 1 < len(lines) and lines[i + 1].strip().startswith("▲"):
            i += 1
            caption = lines[i].strip()
        if i + 1 < len(lines) and lines[i + 1].strip().startswith("<!-- alt:"):
            i += 1
            alt = re.sub(r"^<!--\s*alt:\s*|\s*-->$", "", lines[i].strip())
        out.append(figure(folder, m.group(1), caption, alt))
        i += 1
    src = re.sub(r"^(\*\*Q\d+\..+\*\*)\n(A\. )", r"\1  \n\2", "\n".join(out), flags=re.M)
    return markdown.markdown(src, extensions=["tables", "fenced_code"])


def build(folder):
    folder = Path(folder)
    md = next(folder.glob(draft_glob()))
    src = md.read_text(encoding="utf-8")
    parts = src.split("\n---\n", 2)
    head, summary, body = parts if len(parts) == 3 else (src, "", "")
    title = re.search(r"^# (.+)$", head, re.M)
    title = title.group(1).strip() if title else md.stem
    meta = markdown.markdown(re.sub(r"^# .+$", "", head, flags=re.M).strip())
    page = (f'<!DOCTYPE html>\n<html lang="ko"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body><main>"
            f"<h1>{html.escape(title)}</h1><div class=\"meta\">{meta}</div>"
            f"<div class=\"summary\">{markdown.markdown(summary.strip())}</div>"
            f"{body_html(folder, body)}</main></body></html>\n")
    out = folder / f"미리보기_{md.stem.removeprefix(S['draft_prefix'])}.html"
    out.write_text(page, encoding="utf-8")
    return out


if __name__ == "__main__":
    path = build(sys.argv[1])
    print(path)
    if "--open" in sys.argv:
        os.startfile(path)
