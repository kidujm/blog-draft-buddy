"""원고 폴더 하나를 블로그 관리자 화면(settings.json의 cms_url)에 비공개 글로 올린다.

사용법: python upload_post.py <원고 폴더> [--edit 글번호]
- 폴더 안: 원고 md(settings.json의 draft_prefix), images/*.png
- Aside 브라우저에 관리자 로그인이 되어 있어야 한다.
- 관리자 주소·API·버튼 이름은 settings.json의 cms에서 읽는다. 화면 흐름은 Tiptap 에디터 기준이라 구조가 다른 CMS면 JS 부분을 고친다.
- 성공하면 마지막 줄에 RESULT {"ok": true, "id": ..., "slug": ...} 를 찍는다.
"""
import base64
import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from settings import CMS, CMS_URL, S, draft_glob

CATEGORIES = CMS["categories"]


def parse(md_path: Path):
    src = md_path.read_text(encoding="utf-8")
    head, summary_block, body = src.split("\n---\n", 2)
    title = re.search(r"^# (.+)$", head, re.M).group(1).strip()
    meta = dict(re.findall(r"^- ([^:]+): (.+)$", head, re.M))
    slug = meta.get("슬러그(안)", meta.get("슬러그", "")).strip("` ")
    summary = re.sub(r"^\*\*요약\(목록 노출용\)\*\*:\s*", "", summary_block.strip())
    return {
        "title": title,
        "slug": slug,
        "category": CATEGORIES.get(meta.get("카테고리", "").strip(), next(iter(CATEGORIES.values()))),
        "tags": meta.get("태그", "").strip(),
        "summary": summary.strip(),
        "body": body.strip(),
    }


def inline(s):
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    link = r'<a target="_blank" rel="noopener noreferrer nofollow" href="\2">'
    s = re.sub(r"\*\*\[([^\]]+)\]\(([^)]+)\)\*\*", link + r"<strong>\1</strong></a>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link + r"\1</a>", s)
    return s


def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def to_html(body):
    """원고 본문 → 에디터(Tiptap) HTML. 이미지는 [[IMG:파일명|alt]] 자리표시로 남긴다."""
    lines = body.split("\n")
    out, images, i = [], [], 0
    while i < len(lines):
        ln = lines[i]
        m = re.match(r"^`\[([^\]]+\.(?:png|jpe?g|gif|webp))\]`$", ln.strip())
        if m:
            fname, caption, alt = m.group(1), None, ""
            j = i + 1
            while j < len(lines) and (lines[j].startswith("▲") or lines[j].startswith("<!-- alt:")):
                if lines[j].startswith("▲"):
                    caption = lines[j]
                else:
                    alt = re.sub(r"^<!-- alt:\s*|\s*-->$", "", lines[j])
                j += 1
            images.append(fname)
            out.append(f'<img src="[[IMG:{fname}]]" alt="{html.escape(alt)}">')
            if caption:
                out.append(f"<p><em>{inline(caption)}</em></p>")
            i = j
            continue
        if ln.startswith("<!--"):
            pass
        elif ln.startswith("```"):
            buf = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                buf.append(lines[i])
                i += 1
            out.append("<pre><code>" + html.escape("\n".join(buf), quote=False) + "</code></pre>")
        elif ln.startswith("### "):
            out.append(f"<h3>{inline(ln[4:])}</h3>")
        elif ln.startswith("## "):
            out.append(f"<h2>{inline(ln[3:])}</h2>")
        elif ln.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip()):
            rows = ["<tr>" + "".join(f"<th><p>{inline(c)}</p></th>" for c in cells(ln)) + "</tr>"]
            i += 2
            while i < len(lines) and lines[i].startswith("|"):
                rows.append("<tr>" + "".join(f"<td><p>{inline(c)}</p></td>" for c in cells(lines[i])) + "</tr>")
                i += 1
            i -= 1
            out.append("<table><tbody>" + "".join(rows) + "</tbody></table>")
        elif re.match(r"^[-*] ", ln):
            buf = []
            while i < len(lines) and re.match(r"^[-*] ", lines[i]):
                buf.append(f"<li><p>{inline(lines[i][2:])}</p></li>")
                i += 1
            i -= 1
            out.append("<ul>" + "".join(buf) + "</ul>")
        elif re.match(r"^\d+\. ", ln):
            buf = []
            while i < len(lines) and re.match(r"^\d+\. ", lines[i]):
                buf.append(f"<li><p>{inline(re.sub(r'^\d+\. ', '', lines[i]))}</p></li>")
                i += 1
            i -= 1
            out.append("<ol>" + "".join(buf) + "</ol>")
        elif re.match(r"^\*\*Q\d+\..*\*\*$", ln.strip()):
            out.append(f"<h3>{inline(ln.strip().strip('*'))}</h3>")
        elif ln.strip():
            out.append(f"<p>{inline(ln)}</p>")
        i += 1
    return "".join(out), images


JS = r"""
const P = __PAYLOAD__;
const L = P.labels;
const pg = await openTab(P.cms + (P.editId ? P.editPath.replace('{id}', P.editId) : P.newPath));
await sleep(1500);
if (pg.url().includes(P.loginPath)) { console.log('RESULT ' + JSON.stringify({ok:false, error:'login'})); }
else {
  // 브라우저 임시보관본이 남아 있으면 불러오면서 본문·제목을 덮어쓴다. 지우고 다시 연다.
  await pg.evaluate((k) => localStorage.removeItem(k), P.draftKey + (P.editId || 'new'));
  await pg.reload();
  await pg.waitForSelector('.tiptap', {timeout: 30000});
  const srcs = {};
  const uploaded = [];
  pg.on('response', async r => {
    if (r.url().includes(P.uploadApi) && r.request().method() === 'POST') {
      try { uploaded.push(await r.json()); } catch (e) { uploaded.push({result: false}); }
    }
  });
  for (const im of P.images) {
    const before = uploaded.length;
    await pg.locator('.rich-editor-toolbar input[type=file]').setInputFiles([{name: im.name, mimeType: 'image/png', buffer: Buffer.from(im.b64, 'base64')}]);
    for (let w = 0; w < 60 && uploaded.length === before; w++) await sleep(500);
    const j = uploaded[before];
    if (!j || !j.result) throw new Error('image upload failed: ' + im.name);
    srcs[im.name] = j.data.file.src;
  }
  let body = P.html;
  for (const [k, v] of Object.entries(srcs)) body = body.split('[[IMG:' + k + ']]').join(v);
  await pg.evaluate((h) => { document.querySelector('.tiptap').editor.commands.setContent(h, true); }, body);
  await pg.getByRole('textbox', {name: L.title}).fill(P.title);
  await pg.getByRole('tab', {name: L.publish_tab}).click();
  const panel = pg.locator(`[aria-label="${L.panel}"]`);
  await panel.locator('select').first().selectOption(P.category);
  await panel.getByPlaceholder(P.slugPlaceholder).fill(P.slug);
  await panel.locator('textarea').first().fill(P.summary);
  await panel.getByRole('textbox', {name: L.tags}).fill(P.tags);
  const authorSet = await pg.evaluate(([author, panelLabel]) => {
    const p = document.querySelector(`[aria-label="${panelLabel}"]`);
    const labs = [...p.querySelectorAll('label')];
    const lab = labs.find(l => l.innerText.trim() === author);
    if (!lab) return false;
    const cb = lab.querySelector('input[type=checkbox]') || lab.nextElementSibling || (lab.htmlFor && document.getElementById(lab.htmlFor));
    if (cb && cb.type === 'checkbox' && !cb.checked) cb.click();
    return !!cb;
  }, [P.author, L.panel]);
  if (P.thumb) {
    const fileInputs = panel.locator('input[type=file]');
    await fileInputs.first().setInputFiles([{name: P.thumb.name, mimeType: 'image/png', buffer: Buffer.from(P.thumb.b64, 'base64')}]);
    await sleep(1500);
  }
  const pub = await pg.evaluate(([panelLabel, toggle]) => {
    const p = document.querySelector(`[aria-label="${panelLabel}"]`);
    const lab = [...p.querySelectorAll('label')].find(l => l.innerText.trim() === toggle);
    const cb = lab && (lab.querySelector('input') || lab.nextElementSibling);
    return cb ? cb.checked : null;
  }, [L.panel, L.public_toggle]);
  if (pub) throw new Error(L.public_toggle + '이 켜져 있어 중단');
  const shown = await pg.getByRole('textbox', {name: L.title}).inputValue();
  const slugNow = await panel.getByPlaceholder(P.slugPlaceholder).inputValue();
  if (shown !== P.title || slugNow !== P.slug) throw new Error('편집기 내용이 원고와 다름: ' + shown + ' / ' + slugNow);
  let st = null;
  pg.on('response', async r => { if (r.url().includes(P.saveApi)) { try { st = await r.text(); } catch (e) { st = ''; } } });
  await pg.getByRole('button', {name: L.save_button}).first().click();
  for (let w = 0; w < 60 && st === null; w++) await sleep(500);
  if (st === null) throw new Error('저장 응답 없음');
  if (st.trim().startsWith('<')) throw new Error('저장 실패(서버 오류 페이지)');
  await sleep(2500);
  await pg.goto(P.cms + P.listPath);
  await sleep(1500);
  const row = await pg.evaluate((slug) => [...document.querySelectorAll('*')].map(e => e.innerText || '').find(t => /^\d+\t/.test(t) && t.includes(slug + '\t') && t.length < 300), P.publicUrl);
  let id = P.editId || null;
  if (row && !id) {
    // 목록 첫 칸은 순번이라 글번호가 아니다. 줄을 눌러 열리는 글 주소(edit_path)에서 읽는다.
    await pg.locator('tr', {hasText: P.publicUrl}).first().locator('td').nth(2).click();
    await sleep(2000);
    const m = pg.url().match(new RegExp(P.editPattern));
    id = m ? m[1] : null;
  }
  console.log('RESULT ' + JSON.stringify({ok: !!row, id, slug: P.slug, url: pg.url(), row: row || null, author: authorSet, images: Object.keys(srcs).length}));
}
"""


def main():
    folder = Path(sys.argv[1])
    edit_id = sys.argv[sys.argv.index("--edit") + 1] if "--edit" in sys.argv else None
    md = next(folder.glob(draft_glob()))
    post = parse(md)
    body_html, names = to_html(post["body"])
    imgdir = folder / "images"
    images = [{"name": n, "b64": base64.b64encode((imgdir / n).read_bytes()).decode()} for n in names]
    payload = {**{k: post[k] for k in ("title", "slug", "category", "tags", "summary")},
               "html": body_html, "images": images, "editId": edit_id, "thumb": images[0] if images else None,
               "cms": CMS_URL, "author": CMS["author_label"], "draftKey": CMS["draft_storage_key"],
               "slugPlaceholder": CMS["slug_placeholder"], "labels": CMS["labels"], "newPath": CMS["new_path"],
               "editPath": CMS["edit_path"], "listPath": CMS["list_path"], "uploadApi": CMS["upload_image_api"],
               "saveApi": CMS["save_api"], "loginPath": CMS["login_path"], "publicUrl": CMS["public_path"].format(slug=post["slug"], id=""),
               "editPattern": re.escape(CMS["edit_path"]).replace(re.escape("{id}"), r"(\d+)")}
    js = JS.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(js)
        js_path = f.name
    r = subprocess.run([S["aside_cmd"], "repl", "--agent", S["aside_agent"], "--title", "블로그 비공개 업로드", "--file", js_path],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", shell=sys.platform == "win32")
    Path(js_path).unlink(missing_ok=True)
    out = (r.stdout or "") + (r.stderr or "")
    line = next((l for l in out.splitlines() if l.startswith("RESULT ")), None)
    print(out[-1500:] if not line else line)
    sys.exit(0 if line and json.loads(line[7:]).get("ok") else 1)


if __name__ == "__main__":
    main()
