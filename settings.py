import glob
import json
import os
import shutil
from pathlib import Path

APP = Path(__file__).resolve().parent
FILE = APP / "settings.json"
DEFAULTS = {
    "blog_dir": str(APP / "sample"),
    "schedule_file": "발행일정.md",
    "plan_file": "기획안.md",
    "serp_file": "",
    "keyword_file": "",
    "draft_prefix": "원고_",
    "columns": {
        "plan": {"축": "축", "제목 (안)": "제목(안)", "비고": "기획안 비고"},
        "serp": {"현재 1페이지 상위 주체": "상위 결과 패턴", "경쟁도": "경쟁", "상위 글의 빈틈": "빈틈/차별점", "권장 방향": "판단"},
        "keyword": {"축": "축", "기획안 키워드": "기획안 키워드", "구글 자동완성": "구글 자동완성", "파생 자동완성 키워드": "파생 키워드", "비고": "비고"},
    },
    "claude_cmd": "claude",
    "claude_config_dirs": ["~/.claude", "~/.claude-profiles/*"],
    "watch_tool_prefix": "",
    "watch_keyword": "",
    "block_help": "할 일: 홈 폴더에서 claude를 열고 /mcp로 연결을 다시 로그인한 뒤, 초안 버튼을 다시 눌러 주세요.",
    "aside_cmd": "aside",
    "aside_agent": "claude-code",
    "browser": "",
    "window_size": [980, 840],
    "idle_minutes": 2,
    "shortcut_dir": "~/Desktop",
    "cms": {
        "url": "https://cms.example.com",
        "login_path": "/login",
        "list_path": "/blog",
        "new_path": "/blog/new",
        "edit_path": "/blog/{id}",
        "public_path": "/blog/{slug}",
        "upload_image_api": "/api/blog/uploadImage",
        "save_api": "/api/blog/mergeData",
        "draft_storage_key": "blogDraft:",
        "author_label": "마케팅팀",
        "slug_placeholder": "post-slug",
        "categories": {"활용 가이드": "guide", "소식": "news", "사례": "case", "인사이트": "insight"},
        "labels": {
            "title": "글 제목",
            "tags": "태그",
            "publish_tab": "발행 설정",
            "panel": "작성 도우미 패널",
            "public_toggle": "공개 노출",
            "save_button": "저장(공개 안 함)",
        },
    },
}
EDGE_PATHS = [
    Path(os.environ.get(v, "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
]


def merge(base, extra):
    out = dict(base)
    for k, v in extra.items():
        out[k] = merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


S = merge(DEFAULTS, json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {})
BLOG = Path(S["blog_dir"]).expanduser()
CMS = S["cms"]
CMS_URL = CMS["url"].rstrip("/")


def blog_file(key):
    return BLOG / S[key] if S[key] else BLOG / "_없음.md"


def draft_glob():
    return S["draft_prefix"] + "*.md"


def claude_dirs():
    found = []
    for pattern in S["claude_config_dirs"]:
        found += sorted(glob.glob(os.path.expandvars(os.path.expanduser(pattern))))
    return [Path(d) for d in found]


def claude_path():
    found = shutil.which(S["claude_cmd"])
    if found and Path(found).suffix.lower() in (".cmd", ".bat", ".ps1"):
        exe = Path(found).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        return str(exe) if exe.is_file() else found
    return found or S["claude_cmd"]


def browser():
    if S["browser"]:
        return S["browser"]
    found = shutil.which("msedge") or next((str(p) for p in EDGE_PATHS if p.is_file()), None)
    if not found:
        raise SystemExit("Edge를 찾지 못했습니다. settings.json의 browser에 브라우저 실행 파일 경로를 적어 주세요.")
    return found
