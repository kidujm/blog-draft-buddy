import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import preview_html
from settings import APP, BLOG, CMS, CMS_URL, S, blog_file, claude_dirs, claude_path, draft_glob

SCHEDULE = blog_file("schedule_file")
PLAN_DOC = blog_file("plan_file")
PLAN_COLS = S["columns"]["plan"]
NO_PLAN = "기획안 일정 표에 이 날짜 줄이 없다. 원고를 쓰지 말고 그 사실만 보고한다."
SERP = blog_file("serp_file")
OPEN_ITEMS = blog_file("keyword_file")
SERP_COLS = S["columns"]["serp"]
ITEM_COLS = S["columns"]["keyword"]
IMAGE_LINE = r"^`\[([^\]]+\.(?:png|jpe?g|gif|webp))\]`$"
LINE_KINDS = (("h2", r"## (.+)"), ("h3", r"### (.+)"), ("cap", r"▲\s*(.+)"), ("ul", r"[-*] (.+)"), ("ol", r"\d+\. (.+)"), ("table", r"(\|.+\|)"))
CLAUDE = claude_path()
HOME = Path.home()
LOGIN_URL = CMS_URL + CMS["login_path"]
AUTH_HELP = "Claude 로그인이 풀렸어요. 터미널에서 claude를 실행해 /login으로 로그인한 뒤 다시 눌러 주세요."
DRY = "--dry" in sys.argv
IDLE_LIMIT = S["idle_minutes"] * 60
NO_WINDOW = subprocess.CREATE_NO_WINDOW
OTHER_AI = re.compile(r"(?:^|[\s\"'/\\&|;(])(?:claude|agy|codex|gemini)(?:\.exe)?\s", re.I)
BLOCKED = re.compile(r"\blog.?in\b|\bsign.?in\b|로그인|expired|만료|authenticat|unauthori|\b40[13]\b|timed? ?out|시간 초과|막혔|막혀|못 만|refused|rate.?limit", re.I)
NEED_LOGIN = re.compile(r"sign in again|re-?authenticat|run /mcp|session expired|needs? (?:re-?)?auth|unauthorized|재로그인|다시 로그인", re.I)
REWRITE = "이미 있는 원고 폴더를 고쳐 쓴다. 직전 글과 구성·이미지가 겹치지 않게 새로 짜고, 기존 사실·출처는 유지한다. 폴더는 그대로 쓰고 옛 이미지는 새 이미지가 생기면 지운다."

lock = threading.Lock()
job = None
last_seen = time.time()


def parse_schedule(path):
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        c = [x.strip() for x in line.strip()[1:-1].split("|")]
        if len(c) < 6 or c[0] == "날짜" or not c[0].strip("-: "):
            continue
        folder = c[4].strip("` ")
        ready = bool(folder) and any((BLOG / folder).glob(draft_glob()))
        rows.append({"date": c[0], "axis": c[1], "keyword": c[2], "status": c[3],
                     "folder": folder, "note": c[5], "ready": ready, "post_id": post_id(c[3])})
    return rows


def post_id(status):
    m = re.search(r"#(\d+)", status)
    return m.group(1) if m else None


def upload_cmd(row):
    cmd = [sys.executable, str(APP / "upload_post.py"), str(BLOG / row["folder"])]
    return cmd + ["--edit", row["post_id"]] if row["post_id"] else cmd


def build_prompt(row):
    target = f"{row['date']} · {row['keyword']}" + (f" (비고: {row['note']})" if row["note"] else "")
    plan = plan_intent(row)["plan"]
    target += "\n기획안: " + " · ".join(f"{k} {v}" for k, v in plan) if plan else "\n" + NO_PLAN
    src = APP / "draft_prompt.md"
    if not src.exists():
        src = APP / "draft_prompt.example.md"
    prompt = src.read_text(encoding="utf-8").replace("{{TARGET}}", target).replace("{{BLOG_DIR}}", str(BLOG))
    return f"{prompt.rstrip()}\n\n{REWRITE}" if row["ready"] else prompt


def draft_file(folder):
    return next((BLOG / folder).glob(draft_glob()), None) if folder else None


def preview(folder):
    md = draft_file(folder)
    if not md:
        return None
    src = md.read_text(encoding="utf-8")
    parts = src.split("\n---\n", 2)
    body = re.sub(r"<!--.*?-->", "", parts[2] if len(parts) == 3 else src, flags=re.S)
    title = re.search(r"^# (.+)$", src, re.M)
    heads, images, chars, fence = [], [], 0, False
    for ln in body.split("\n"):
        if ln.startswith("```"):
            fence = not fence
        img = re.match(IMAGE_LINE, ln.strip())
        if img and not fence:
            images.append(img.group(1))
            continue
        if ln.startswith("## ") and not fence:
            heads.append(ln[3:].strip())
        chars += len(re.sub(r"\s", "", ln))
    return {"title": title.group(1).strip() if title else md.stem, "headings": heads, "images": images, "chars": chars}


def table_row(text, key):
    head = prev = None
    for line in text.splitlines():
        if not line.startswith("|"):
            head = prev = None
            continue
        c = [x.strip() for x in line.strip()[1:-1].split("|")]
        if all(re.fullmatch(r":?-{3,}:?", x) for x in c):
            head = prev
        elif head and c[0] == key:
            return dict(zip(head, c))
        prev = c
    return None


def plan_intent(row):
    def pick(path, key, cols):
        try:
            found = table_row(path.read_text(encoding="utf-8"), key) or {}
        except OSError:
            found = {}
        return [[label, found[col]] for col, label in cols.items() if found.get(col, "-") not in ("", "-")]
    return {"plan": pick(PLAN_DOC, row["date"], PLAN_COLS), "note": row["note"],
            "serp": pick(SERP, row["date"], SERP_COLS),
            "items": pick(OPEN_ITEMS, row["date"].split()[0], ITEM_COLS)}


def line_kind(s):
    img = re.match(IMAGE_LINE, s)
    if img:
        return "img", img.group(1)
    for kind, pat in LINE_KINDS:
        m = re.match(pat, s)
        if m:
            return kind, m.group(1)
    return "p", s


def draft_blocks(src):
    body = re.sub(r"<!--.*?-->", "", src, flags=re.S).split("\n---\n", 1)[-1]
    blocks, code, gap = [], None, True
    for ln in body.split("\n"):
        s = ln.strip()
        if code is not None:
            if s.startswith("```"):
                blocks.append({"t": "code", "x": ["\n".join(code)]})
                code = None
            else:
                code.append(ln)
            continue
        if not s or s == "---" or s.startswith("# "):
            gap = True
            continue
        if s.startswith("```"):
            code, gap = [], True
            continue
        kind, x = line_kind(s)
        if kind == "table":
            x = [c.strip() for c in x[1:-1].split("|")]
            if all(re.fullmatch(r":?-{3,}:?", c) for c in x):
                continue
        if blocks and not gap and blocks[-1]["t"] == kind and kind in ("p", "ul", "ol", "table"):
            blocks[-1]["x"].append(x)
        else:
            blocks.append({"t": kind, "x": [x]})
        gap = False
    return blocks


def draft(folder):
    md = draft_file(folder)
    if not md:
        return None
    src = md.read_text(encoding="utf-8")
    title = re.search(r"^# (.+)$", src, re.M)
    return {"title": title.group(1).strip() if title else md.stem, "blocks": draft_blocks(src)}


def update_status(path, row_date, value):
    out = []
    for line in path.read_bytes().decode("utf-8").splitlines(keepends=True):
        parts = line.split("|")
        if line.startswith("|") and len(parts) > 7 and parts[1].strip() == row_date:
            parts[4] = f" {value} "
            line = "|".join(parts)
        out.append(line)
    path.write_bytes("".join(out).encode("utf-8"))


def short(s, n=90):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[:n] + "…"


def tool_hint(inp, keys=("file_path", "path", "url", "command", "pattern", "skill", "description", "query")):
    key = next((k for k in keys if inp.get(k)), None)
    hint = "" if key is None else Path(inp[key]).name if key in ("file_path", "path") else inp[key]
    return short(hint, 70)


def span(sec):
    m, s = divmod(int(sec), 60)
    return f"{m}분 {s}초" if m else f"{s}초"


def covered(spans):
    total, end = 0, None
    for a, b in sorted(spans):
        if end is None or a > end:
            total, end = total + b - a, b
        elif b > end:
            total, end = total + b - end, b
    return total


def summarize(obj):
    t = obj.get("type")
    if t == "system" and obj.get("subtype") == "init":
        return [("info", "세션 시작 · " + obj.get("model", ""))]
    if t == "assistant":
        out = []
        for c in obj.get("message", {}).get("content", []):
            if c.get("type") == "text" and c.get("text", "").strip():
                out.append(("text", short(c["text"])))
            elif c.get("type") == "tool_use":
                out.append(("tool", f"{c.get('name')}  {tool_hint(c.get('input') or {})}"))
        return out
    if t == "result":
        return [("info", f"작업 끝 · {obj.get('num_turns', 0)}턴")]
    return []


def public_path(upload):
    return CMS["public_path"].format(slug=upload.get("slug"), id=upload.get("id"))


def keep_post_id(row_date, pid):
    row = find_row(row_date)
    if row and not row["post_id"]:
        update_status(SCHEDULE, row_date, f"{row['status']}, 올린 글 #{pid}")


def edited_status(pid, today):
    return f"비공개 업로드됨(#{pid}, {today.month}/{today.day} 수정)"


def logged_in(cred, now_ms):
    try:
        oauth = json.loads(cred.read_text(encoding="utf-8"))["claudeAiOauth"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return bool(oauth.get("accessToken")) and (bool(oauth.get("refreshToken")) or oauth.get("expiresAt", 0) > now_ms)


def active_claude_dir(dirs=None):
    now_ms = time.time() * 1000
    creds = [d / ".credentials.json" for d in (claude_dirs() if dirs is None else dirs)]
    live = [c for c in creds if logged_in(c, now_ms)]
    return max(live, key=lambda c: c.stat().st_mtime).parent if live else None


def claude_env():
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    env.pop("CLAUDECODE", None)
    found = active_claude_dir()
    if found == HOME / ".claude":
        env.pop("CLAUDE_CONFIG_DIR", None)
    elif found:
        env["CLAUDE_CONFIG_DIR"] = str(found)
    return env


def alert(text):
    flags = 0x30 | 0x1000 | 0x10000 | 0x40000  # warning icon, system modal, foreground, topmost
    threading.Thread(target=ctypes.windll.user32.MessageBoxW, args=(None, text, "블로그 초안 버디", flags), daemon=True).start()


def watched(tool_name, line, other_ai):
    prefix, kw = S["watch_tool_prefix"], S["watch_keyword"].lower()
    if prefix and str(tool_name).startswith(prefix):
        return True
    return other_ai and bool(kw) and kw in line.lower()


class Job:
    def __init__(self, kind, row, cmd, cwd, pid=None):
        self.kind, self.row, self.pid = kind, row, pid
        self.lines = []
        self.state = "running"
        self.result = ""
        self.is_error = False
        self.upload = None
        self.stopped = False
        self.started, self.ended = time.time(), None
        self.tools, self.signals, self.last_event, self.blocked = {}, [], self.started, None
        self.log_path = APP / "logs" / f"{kind}_{datetime.now():%Y%m%d_%H%M%S}.log"
        self.log_path.parent.mkdir(exist_ok=True)
        env = claude_env()
        self.proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                     env=env, creationflags=NO_WINDOW)
        threading.Thread(target=self.read, daemon=True).start()

    def add(self, kind, text):
        self.lines.append({"k": kind, "s": text})

    def read(self):
        with open(self.log_path, "w", encoding="utf-8") as log:
            for line in self.proc.stdout:
                log.write(line)
                log.flush()
                self.handle(line.strip())
        code = self.proc.wait()
        self.ended = time.time()
        self.finish(code)

    def handle(self, line):
        if not line:
            return
        if self.kind == "upload":
            if line.startswith("RESULT "):
                self.upload = json.loads(line[7:])
            else:
                self.add("text", short(line, 160))
            return
        try:
            obj = json.loads(line)
        except ValueError:
            self.add("text", short(line))
            return
        for k, s in summarize(obj):
            self.add(k, s)
        self.track(obj, time.time())
        if obj.get("type") == "result":
            self.result = obj.get("result") or ""
            self.is_error = bool(obj.get("is_error"))

    def track(self, obj, now):
        self.last_event = now
        if obj.get("subtype") == "task_notification" and obj.get("tool_use_id") in self.tools:
            t = self.tools[obj["tool_use_id"]]
            t["end"] = max(t["end"] or now, now)
        sub = bool(obj.get("parent_tool_use_id"))
        content = (obj.get("message") or {}).get("content")
        for c in content if isinstance(content, list) else []:
            if c.get("type") == "tool_use":
                inp = c.get("input") or {}
                self.tools[c.get("id")] = {"name": c.get("name"), "sub": sub, "start": now, "end": None,
                                           "hint": tool_hint(inp, ("description", "file_path", "url", "query", "prompt", "command")),
                                           "other_ai": bool(OTHER_AI.search(" " + str(inp.get("command", ""))))}
            elif c.get("type") == "tool_result" and c.get("tool_use_id") in self.tools:
                t = self.tools[c["tool_use_id"]]
                t["end"] = now
                body = c.get("content")
                body = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
                hit = next((l for l in body.splitlines() if NEED_LOGIN.search(l) and watched(t["name"], l, t["other_ai"])), None)
                if hit:
                    self.block(hit)
                if c.get("is_error") and BLOCKED.search(body):
                    self.signals.append((now, body))
            elif c.get("type") == "text" and not sub and BLOCKED.search(c.get("text", "")):
                self.signals.append((now, c["text"]))

    def block(self, line):
        if self.blocked or self.state != "running":
            return
        self.blocked = f"연결이 막혀서 멈췄어요.\n{short(line, 160)}\n{S['block_help']}"
        self.add("warn", "막힘 감지 · 바로 멈춥니다")
        self.stop()
        alert(self.blocked)

    def why(self, now=None):
        running = self.state == "running"
        now = now or (time.time() if running else self.ended or time.time())
        total = now - self.started
        main = [t for t in self.tools.values() if not t["sub"]]
        took = lambda t: (t["end"] or now) - t["start"]
        waited = covered([(t["start"], t["end"] or now) for t in main])
        out = [("info", f"{span(total)} 중 도구 결과를 기다린 시간 {span(waited)}, AI가 읽고 생각하고 쓴 시간 {span(total - waited)}"
                        f" · 도구 {len(main)}번 (하위 에이전트 안 {len(self.tools) - len(main)}번)")]
        pending = sorted((t for t in main if not t["end"]), key=took, reverse=True) if running else []
        for t in pending:
            out.append(("now", f"지금 {span(took(t))}째 기다리는 중 · {t['name']} {t['hint']}"))
        if running and not pending and now - self.last_event > 60:
            out.append(("now", f"{span(now - self.last_event)} 동안 새 출력이 없어요. 긴 글을 쓰거나 생각하는 중일 수 있어요."))
        ai = [t for t in main if t["other_ai"]]
        if ai:
            out.append(("warn", f"다른 AI(claude·agy·codex)를 {len(ai)}번 불러서 {span(sum(map(took, ai)))} 걸렸어요."))
        agents = [t for t in main if t["name"] in ("Agent", "Task")]
        if agents:
            out.append(("info", f"하위 에이전트 {len(agents)}개 · {span(covered([(t['start'], t['end'] or now) for t in agents]))}"))
        slow = [t for t in sorted(main, key=took, reverse=True) if t["end"] and took(t) >= 20][:5]
        out += [("slow", f"{span(took(t))} · {t['name']} {t['hint']}") for t in slow]
        out += [("warn", f"{span(at - self.started)}쯤 막힘 신호 · {short(text, 110)}") for at, text in self.signals[-3:]]
        return out

    def finish(self, code):
        if self.kind == "draft" and self.pid:
            keep_post_id(self.row, self.pid)
        if self.blocked:
            self.state, self.result = "blocked", self.blocked
        elif self.stopped:
            self.state = "stopped"
        elif self.kind == "draft":
            self.state = "done" if code == 0 and not self.is_error else "error"
            folder = (find_row(self.row) or {}).get("folder")
            if self.state == "done" and draft_file(folder):
                preview_html.build(BLOG / folder)
            if not self.result and self.state == "error":
                self.result = "\n".join(l["s"] for l in self.lines[-5:])
            if self.state == "error" and "authenticate" in self.result:
                self.result = AUTH_HELP
        elif self.upload and self.upload.get("ok"):
            today = date.today()
            if self.pid:
                update_status(SCHEDULE, self.row, edited_status(self.pid, today))
                self.result = f"#{self.pid} 글을 고쳐서 비공개로 저장했어요 · {public_path(self.upload)}"
            else:
                new_id = self.upload.get("id")
                tag = f"#{new_id}, " if new_id else ""
                update_status(SCHEDULE, self.row, f"비공개 업로드됨({tag}{today.month}/{today.day})")
                self.result = f"비공개로 저장했어요{' (#' + str(new_id) + ')' if new_id else ''} · {public_path(self.upload)}"
            self.state = "done"
        elif self.upload and self.upload.get("error") == "login":
            self.state = "login"
        else:
            self.state = "error"
            self.result = (self.upload or {}).get("error") or "\n".join(l["s"] for l in self.lines[-5:])

    def stop(self):
        self.stopped = True
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True, creationflags=NO_WINDOW)

    def view(self, since):
        return {"kind": self.kind, "row": self.row, "edit": self.pid if self.kind == "upload" else None,
                "state": self.state, "result": self.result,
                "started": self.started, "ended": self.ended, "total": len(self.lines),
                "lines": self.lines[since:], "log": str(self.log_path)}


def find_row(row_date):
    return next((r for r in parse_schedule(SCHEDULE) if r["date"] == row_date), None)


def start_job(kind, row_date):
    global job
    with lock:
        if job and job.state == "running":
            return 409, {"error": "busy"}
        row = find_row(row_date)
        if not row:
            return 404, {"error": "row"}
        if kind == "draft":
            if DRY:
                cmd = [CLAUDE, "-p", "say hi", "--output-format", "stream-json", "--verbose"]
            else:
                cmd = [CLAUDE, "-p", build_prompt(row), "--permission-mode", "bypassPermissions",
                       "--output-format", "stream-json", "--verbose"]
            job = Job("draft", row["date"], cmd, BLOG, row["post_id"])
        else:
            if not row["ready"]:
                return 400, {"error": "no_draft"}
            job = Job("upload", row["date"], upload_cmd(row), APP, row["post_id"])
        return 200, {"ok": True}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        global last_seen
        url = urlparse(self.path)
        if url.path == "/":
            self.send(200, (APP / "ui.html").read_bytes(), "text/html; charset=utf-8")
        elif url.path.startswith("/static/"):
            f = APP / "static" / Path(url.path).name
            types = {".otf": "font/otf", ".ttf": "font/ttf"}
            if f.is_file():
                self.send(200, f.read_bytes(), types.get(f.suffix, "application/octet-stream"))
            else:
                self.send(404, {"error": "not found"})
        elif url.path == "/api/ping":
            self.send(200, {"ok": True})
        elif url.path == "/api/state":
            last_seen = time.time()
            since = int(parse_qs(url.query).get("since", ["0"])[0])
            self.send(200, {"now": time.time(), "dry": DRY, "job": job.view(since) if job else None})
        elif url.path == "/api/preview":
            row = find_row(parse_qs(url.query).get("date", [""])[0])
            self.send(200, {"preview": preview(row["folder"]) if row else None})
        elif url.path == "/api/plan":
            row = find_row(parse_qs(url.query).get("date", [""])[0])
            self.send(200, {"plan": plan_intent(row) if row else None, "draft": draft(row["folder"]) if row else None})
        elif url.path == "/api/why":
            self.send(200, {"lines": [{"k": k, "s": s} for k, s in job.why()] if job and job.kind == "draft" else []})
        elif url.path == "/api/schedule":
            rows = parse_schedule(SCHEDULE)
            default = next((r["date"] for r in rows if r["status"] == "대기"), rows[0]["date"] if rows else None)
            self.send(200, {"rows": rows, "default": default})
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        url = urlparse(self.path)
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size) or b"{}")
        if url.path in ("/api/draft", "/api/upload"):
            self.send(*start_job(url.path[5:], body.get("date")))
        elif url.path == "/api/stop":
            if job and job.state == "running":
                job.stop()
            self.send(200, {"ok": True})
        elif url.path == "/api/open":
            row = find_row(body.get("date"))
            ok = bool(row and row["ready"])
            if ok:
                os.startfile(preview_html.build(BLOG / row["folder"]))
            self.send(200 if ok else 404, {"ok": ok})
        elif url.path == "/api/login":
            subprocess.Popen([S["aside_cmd"], "--agent", S["aside_agent"], "--title", "블로그 로그인", LOGIN_URL],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            self.send(200, {"ok": True})
        else:
            self.send(404, {"error": "not found"})


def make_server():
    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def run(httpd):
    def watchdog():
        while True:
            time.sleep(10)
            if time.time() - last_seen > IDLE_LIMIT and not (job and job.state == "running"):
                httpd.shutdown()
                return
    threading.Thread(target=watchdog, daemon=True).start()
    httpd.serve_forever()


if __name__ == "__main__":
    server = make_server()
    print(f"http://127.0.0.1:{server.server_address[1]}/", flush=True)
    run(server)
