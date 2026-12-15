import json
import os
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

import server
import settings

ROW = {"date": "12/16 수", "keyword": "캠핑 준비물", "note": "", "folder": "1216_x", "ready": False, "post_id": None}


class Account(unittest.TestCase):
    def make(self, root, name, oauth, age):
        d = Path(root) / name
        d.mkdir()
        cred = d / ".credentials.json"
        cred.write_text(json.dumps({"claudeAiOauth": oauth}), encoding="utf-8")
        os.utime(cred, (time.time() - age, time.time() - age))
        return d

    def test_picks_newest_logged_in(self):
        with tempfile.TemporaryDirectory() as root:
            old = self.make(root, "old", {"accessToken": "a", "refreshToken": "r"}, 3600)
            new = self.make(root, "new", {"accessToken": "a", "refreshToken": "r"}, 10)
            out = self.make(root, "out", {"accessToken": "", "expiresAt": 0}, 0)
            missing = Path(root) / "missing"
            self.assertEqual(server.active_claude_dir([old, new, out, missing]), new)

    def test_none_when_all_logged_out(self):
        with tempfile.TemporaryDirectory() as root:
            out = self.make(root, "out", {"accessToken": "a", "expiresAt": 0}, 0)
            self.assertIsNone(server.active_claude_dir([out]))


class PostId(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(server.post_id("비공개 업로드됨(#28, 12/11)"), "28")
        self.assertEqual(server.post_id("비공개 업로드됨(#27), 이미지 alt 8개 반영(12/11)"), "27")
        self.assertEqual(server.post_id("초안 완료, 올린 글 #105"), "105")
        self.assertIsNone(server.post_id("초안 완료(12/11)"))
        self.assertIsNone(server.post_id("대기"))
        self.assertIsNone(server.post_id("#글 메모"))

    def test_edit_status(self):
        self.assertEqual(server.edited_status("28", date(2026, 12, 11)), "비공개 업로드됨(#28, 12/11 수정)")
        self.assertEqual(server.edited_status("7", date(2027, 1, 4)), "비공개 업로드됨(#7, 1/4 수정)")


class UploadCmd(unittest.TestCase):
    def test_new(self):
        cmd = server.upload_cmd(ROW)
        self.assertEqual(cmd[0], sys.executable)
        self.assertTrue(cmd[1].endswith("upload_post.py"))
        self.assertTrue(cmd[2].endswith("1216_x"))
        self.assertNotIn("--edit", cmd)

    def test_edit(self):
        cmd = server.upload_cmd({**ROW, "post_id": "28"})
        self.assertEqual(cmd[-2:], ["--edit", "28"])
        self.assertEqual(len(cmd), 5)


class Prompt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = server.APP, server.PLAN_DOC
        server.APP = Path(self.tmp.name)
        server.PLAN_DOC = Path(self.tmp.name) / "plan.md"

    def tearDown(self):
        server.APP, server.PLAN_DOC = self.old
        self.tmp.cleanup()

    def test_fresh_read_each_call(self):
        f = Path(self.tmp.name) / "draft_prompt.md"
        f.write_text("A {{TARGET}}", encoding="utf-8")
        self.assertEqual(server.build_prompt(ROW), "A 12/16 수 · 캠핑 준비물\n" + server.NO_PLAN)
        f.write_text("B {{TARGET}}", encoding="utf-8")
        self.assertEqual(server.build_prompt(ROW), "B 12/16 수 · 캠핑 준비물\n" + server.NO_PLAN)

    def test_plan_row_in_prompt(self):
        (Path(self.tmp.name) / "draft_prompt.md").write_text("{{TARGET}}", encoding="utf-8")
        server.PLAN_DOC.write_text(PLAN_MD, encoding="utf-8")
        self.assertEqual(server.build_prompt(ROW).splitlines()[1],
                         "기획안: 축 B · 제목(안) 캠핑 준비물, 처음 가는 사람이 빠뜨리는 것 · 기획안 비고 검색량 확인")
        self.assertIn(server.NO_PLAN, server.build_prompt({**ROW, "date": "12/17 목"}))

    def test_rewrite_suffix_only_with_draft(self):
        (Path(self.tmp.name) / "draft_prompt.md").write_text("A {{TARGET}}\n", encoding="utf-8")
        self.assertNotIn(server.REWRITE, server.build_prompt(ROW))
        self.assertTrue(server.build_prompt({**ROW, "ready": True}).endswith("\n\n" + server.REWRITE))


class Preview(unittest.TestCase):
    def test_parse(self):
        with tempfile.TemporaryDirectory() as d:
            old = server.BLOG
            server.BLOG = Path(d)
            try:
                (Path(d) / "f").mkdir()
                (Path(d) / "f" / "원고_x.md").write_text(
                    "# 제목입니다\n\n- 이미지: `images` 폴더 1장\n\n---\n\n**요약**: 가\n\n---\n\n"
                    "## 첫 소제목\n본문 글\n`[a-01.png]`\n▲ 캡션\n<!-- alt: 설명 -->\n"
                    "```\n## 코드 안 제목\n`[b.png]`\n```\n## 둘째\n", encoding="utf-8")
                p = server.preview("f")
                self.assertEqual(p["title"], "제목입니다")
                self.assertEqual(p["headings"], ["첫 소제목", "둘째"])
                self.assertEqual(p["images"], ["a-01.png"])
                self.assertGreater(p["chars"], 10)
                self.assertIsNone(server.preview(""))
                self.assertIsNone(server.preview("nope"))
            finally:
                server.BLOG = old


SERP_MD = (
    "# 조사\n\n| 발행일 | 축 | 원안 키워드 | 현재 1페이지 상위 주체 | 경쟁도 | 상위 글의 빈틈 | 권장 방향 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
    "| 12/15 화 | A | 원두 고르기 | 개인 블로그 | 중간 | 사진 없음 | 그대로 진행 |\n| 12/16 수 | B | 캠핑 준비물 | 쇼핑몰 | 매우 높음 | 사례 적음 | 롱테일 |\n\n"
    "## 2\n\n| 항목 | 내용 |\n| --- | --- |\n| 12/15 화 | 다른 표 |\n")
ITEMS_MD = (
    "| 번호 | 항목 |\n| --- | --- |\n| 1 | x |\n\n"
    "| 날짜 | 축 | 기획안 키워드 | 구글 자동완성 | 파생 자동완성 키워드 | 비고 |\n| --- | --- | --- | --- | --- | --- |\n"
    "| 12/15 | A | 원두 고르기 | 일치 | - | 시범 |\n| 12/17 | A | 화분 물주기 | **미노출** | 대체어 | |\n")


PLAN_MD = (
    "| 날짜 | 축 | 제목 (안) | 비고 |\n| --- | --- | --- | --- |\n"
    "| 12/15 화 | A | 원두 고르기, 산미 표기 읽는 법 |  |\n"
    "| 12/16 수 | B | 캠핑 준비물, 처음 가는 사람이 빠뜨리는 것 | 검색량 확인 |\n"
)


class Plan(unittest.TestCase):
    def test_table_row(self):
        r = server.table_row(SERP_MD, "12/15 화")
        self.assertEqual((r["경쟁도"], r["권장 방향"]), ("중간", "그대로 진행"))
        self.assertIsNone(server.table_row(SERP_MD, "12/17 목"))
        self.assertIsNone(server.table_row("| 12/15 화 | a |\n", "12/15 화"))
        self.assertEqual(server.table_row(ITEMS_MD, "12/17")["구글 자동완성"], "**미노출**")

    def test_plan_intent(self):
        with tempfile.TemporaryDirectory() as d:
            old = server.SERP, server.OPEN_ITEMS, server.PLAN_DOC
            server.SERP, server.OPEN_ITEMS, server.PLAN_DOC = Path(d) / "s.md", Path(d) / "o.md", Path(d) / "p.md"
            try:
                row = {**ROW, "date": "12/15 화", "note": "구성 새로 씀"}
                self.assertEqual(server.plan_intent(row), {"plan": [], "note": "구성 새로 씀", "serp": [], "items": []})
                server.PLAN_DOC.write_text(PLAN_MD, encoding="utf-8")
                self.assertEqual(server.plan_intent(row)["plan"], [["축", "A"], ["제목(안)", "원두 고르기, 산미 표기 읽는 법"]])
                server.SERP.write_text(SERP_MD, encoding="utf-8")
                p = server.plan_intent(row)
                self.assertEqual(p["serp"][0], ["상위 결과 패턴", "개인 블로그"])
                self.assertEqual([x[0] for x in p["serp"]], ["상위 결과 패턴", "경쟁", "빈틈/차별점", "판단"])
                self.assertEqual(p["items"], [])
                server.OPEN_ITEMS.write_text(ITEMS_MD, encoding="utf-8")
                self.assertEqual([x[0] for x in server.plan_intent(row)["items"]], ["축", "기획안 키워드", "구글 자동완성", "비고"])
                p = server.plan_intent({**row, "date": "12/17 목"})
                self.assertEqual(p["serp"], [])
                self.assertEqual(p["items"][-1], ["파생 키워드", "대체어"])
            finally:
                server.SERP, server.OPEN_ITEMS, server.PLAN_DOC = old


class Draft(unittest.TestCase):
    SRC = ("# 제목\n\n- 슬러그: `x`\n\n---\n\n**요약**: 가나다\n\n---\n\n첫 문단\n둘째 줄\n\n"
           "`[a-01.png]`\n▲ 캡션\n<!-- alt: 숨김\n여러 줄 -->\n\n## 소제목\n- **항목** 하나\n- 항목 둘\n\n"
           "| 회차 | 결과 |\n| --- | --- |\n| 1 | 성공 |\n\n1. 순서\n\n```text\n## 코드 안\n```\n### 작은 제목\n")

    def test_blocks(self):
        b = server.draft_blocks(self.SRC)
        self.assertEqual([x["t"] for x in b], ["p", "p", "img", "cap", "h2", "ul", "table", "ol", "code", "h3"])
        self.assertEqual(b[1]["x"], ["첫 문단", "둘째 줄"])
        self.assertEqual((b[2]["x"], b[3]["x"]), (["a-01.png"], ["캡션"]))
        self.assertEqual(b[5]["x"], ["**항목** 하나", "항목 둘"])
        self.assertEqual(b[6]["x"], [["회차", "결과"], ["1", "성공"]])
        self.assertEqual(b[8]["x"], ["## 코드 안"])
        self.assertNotIn("숨김", str(b))

    def test_draft(self):
        with tempfile.TemporaryDirectory() as d:
            old = server.BLOG
            server.BLOG = Path(d)
            try:
                (Path(d) / "f").mkdir()
                self.assertIsNone(server.draft("f"))
                self.assertIsNone(server.draft(""))
                (Path(d) / "f" / "원고_x.md").write_text(self.SRC, encoding="utf-8")
                self.assertEqual(server.draft("f")["title"], "제목")
                self.assertEqual(server.draft("f")["blocks"][0]["t"], "p")
            finally:
                server.BLOG = old


class Finish(unittest.TestCase):
    def run_finish(self, kind, pid, status, **attrs):
        with tempfile.TemporaryDirectory() as d:
            old = server.SCHEDULE
            server.SCHEDULE = Path(d) / "발행일정.md"
            server.SCHEDULE.write_bytes((
                "| 날짜 | 축 | 키워드(제목 기준) | 상태 | 폴더 | 비고 |\n| --- | --- | --- | --- | --- | --- |\n"
                f"| 12/15 화 | A | 키워드 | {status} | `1215_x` | |\n").encode("utf-8"))
            try:
                j = server.Job.__new__(server.Job)
                j.kind, j.row, j.pid, j.stopped, j.lines, j.result, j.is_error, j.blocked = kind, "12/15 화", pid, False, [], "", False, None
                j.upload = attrs.get("upload")
                j.result, j.is_error = attrs.get("result", ""), attrs.get("is_error", False)
                j.finish(0)
                return j, server.parse_schedule(server.SCHEDULE)[0]["status"]
            finally:
                server.SCHEDULE = old

    def test_edit_upload_sets_status(self):
        j, status = self.run_finish("upload", "28", "비공개 업로드됨(#28, 12/11)", upload={"ok": True, "slug": "s"})
        self.assertEqual(j.state, "done")
        self.assertRegex(status, r"^비공개 업로드됨\(#28, \d+/\d+ 수정\)$")

    def test_new_upload_status_unchanged_format(self):
        j, status = self.run_finish("upload", None, "초안 완료(12/11)", upload={"ok": True, "slug": "s"})
        self.assertRegex(status, r"^비공개 업로드됨\(\d+/\d+\)$")

    def test_login_state_keeps_status(self):
        j, status = self.run_finish("upload", "28", "비공개 업로드됨(#28, 12/11)", upload={"ok": False, "error": "login"})
        self.assertEqual((j.state, status), ("login", "비공개 업로드됨(#28, 12/11)"))

    def test_auth_failure_explained(self):
        j, _ = self.run_finish("draft", None, "대기", result="Failed to authenticate: OAuth session expired", is_error=True)
        self.assertEqual((j.state, j.result), ("error", server.AUTH_HELP))

    def test_rewrite_keeps_post_id(self):
        _, status = self.run_finish("draft", "28", "초안 완료(12/11)")
        self.assertEqual(server.post_id(status), "28")
        _, status = self.run_finish("draft", "28", "비공개 업로드됨(#28, 12/11)")
        self.assertEqual(status, "비공개 업로드됨(#28, 12/11)")


class PreviewHtml(unittest.TestCase):
    def test_build_embeds_image_caption_alt(self):
        import preview_html
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "images").mkdir()
            (root / "images" / "a.png").write_bytes(b"\x89PNG")
            (root / "원고_slug.md").write_text(
                "# 제목\n\n- 슬러그(안): `slug`\n\n---\n\n**요약**: 요약문\n\n---\n\n"
                "## 소제목\n\n`[a.png]`\n▲ 캡션입니다.\n<!-- alt: 설명입니다. -->\n\n"
                "```text\n`[a.png]`\n```\n\n**Q1. 질문?**\nA. 답.\n", encoding="utf-8")
            page = preview_html.build(root).read_text(encoding="utf-8")
        self.assertEqual(page.count("data:image/png;base64,"), 1)
        self.assertIn("<figcaption>▲ 캡션입니다.</figcaption>", page)
        self.assertIn('alt="설명입니다."', page)
        self.assertIn("<br />\nA. 답.", page)


class Settings(unittest.TestCase):
    def test_merge_keeps_nested_defaults(self):
        out = settings.merge(settings.DEFAULTS, {"cms": {"url": "https://a.test", "labels": {"title": "제목"}}, "idle_minutes": 5})
        self.assertEqual(out["cms"]["url"], "https://a.test")
        self.assertEqual(out["cms"]["labels"]["title"], "제목")
        self.assertEqual(out["cms"]["labels"]["tags"], settings.DEFAULTS["cms"]["labels"]["tags"])
        self.assertEqual(out["cms"]["new_path"], settings.DEFAULTS["cms"]["new_path"])
        self.assertEqual(out["idle_minutes"], 5)
        self.assertEqual(settings.DEFAULTS["cms"]["url"], "https://cms.example.com")

    def test_claude_dirs_expand_glob_and_env(self):
        with tempfile.TemporaryDirectory() as root:
            for name in ("a", "b"):
                (Path(root) / "profiles" / name / "home").mkdir(parents=True)
            old, oldenv = settings.S["claude_config_dirs"], os.environ.get("BB_TEST_ROOT")
            os.environ["BB_TEST_ROOT"] = root
            settings.S["claude_config_dirs"] = ["$BB_TEST_ROOT/profiles/*/home", str(Path(root) / "missing")]
            try:
                self.assertEqual(settings.claude_dirs(), [Path(root) / "profiles" / n / "home" for n in ("a", "b")])
            finally:
                settings.S["claude_config_dirs"] = old
                if oldenv is None:
                    os.environ.pop("BB_TEST_ROOT")

    def test_public_path(self):
        self.assertEqual(server.public_path({"slug": "abc", "id": "7"}), settings.CMS["public_path"].format(slug="abc", id="7"))


class Why(unittest.TestCase):
    def job(self):
        j = server.Job.__new__(server.Job)
        j.state, j.started, j.ended, j.tools, j.signals, j.last_event = "running", 0, None, {}, [], 0
        j.blocked, j.lines, j.alerts = None, [], []
        j.stop = lambda: setattr(j, "stopped", True)
        old, server.alert = server.alert, j.alerts.append
        self.addCleanup(setattr, server, "alert", old)
        saved = {k: server.S[k] for k in ("watch_tool_prefix", "watch_keyword", "block_help")}
        server.S.update(watch_tool_prefix="mcp__mysite", watch_keyword="mysite", block_help="할 일: /mcp로 mysite를 다시 로그인")
        self.addCleanup(server.S.update, saved)
        return j

    def use(self, tid, name, inp, sub=False):
        return {"type": "assistant", "parent_tool_use_id": "p" if sub else None,
                "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}

    def res(self, tid, text="ok", err=False):
        return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": err}]}}

    def test_covered_merges_overlap(self):
        self.assertEqual(server.covered([(0, 10), (5, 15), (20, 25)]), 20)

    def test_report(self):
        j = self.job()
        j.track(self.use("a", "Bash", {"command": "agy -p 'make site'", "description": "Build site"}), 10)
        j.track(self.use("b", "Read", {"file_path": r"D:\x\plan.md"}), 10)
        j.track(self.res("b"), 12)
        j.track(self.res("a", 'MCP server "mysite" needs you to sign in again', err=True), 100)
        j.track(self.use("c", "WebFetch", {"url": "https://e.com"}), 110)
        lines = j.why(now=150)
        text = "\n".join(s for _, s in lines)
        self.assertIn("기다린 시간 2분 10초", text)
        self.assertIn("지금 40초째 기다리는 중 · WebFetch https://e.com", text)
        self.assertIn("다른 AI(claude·agy·codex)를 1번 불러서 1분 30초", text)
        self.assertIn(("slow", "1분 30초 · Bash Build site"), lines)
        self.assertIn('막힘 신호 · MCP server "mysite" needs you to sign in again', text)
        self.assertTrue(j.stopped)
        self.assertIn("/mcp로 mysite를 다시 로그인", j.alerts[0])

    def test_reading_old_notes_does_not_block(self):
        j = self.job()
        j.track(self.use("a", "Bash", {"command": "cat 진행상태.md"}), 0)
        j.track(self.res("a", "지난번 OAuth session expired로 실패"), 1)
        j.track(self.use("m", "Bash", {"command": "claude mcp list"}), 1)
        j.track(self.res("m", "apify: https://mcp.apify.com (HTTP) - ! Needs authentication\nmysite: connected"), 1)
        j.track(self.use("b", "mcp__mysite-x__tool_categories", {}), 2)
        j.track(self.res("b", "categories: site"), 3)
        self.assertIsNone(j.blocked)
        self.assertEqual(j.alerts, [])

    def test_quiet_and_background(self):
        j = self.job()
        j.track(self.use("a", "Bash", {"command": "python long.py", "run_in_background": True}), 0)
        j.track(self.res("a"), 1)
        j.track({"type": "system", "subtype": "task_notification", "tool_use_id": "a"}, 50)
        self.assertIn(("slow", "50초 · Bash python long.py"), j.why(now=200))
        self.assertTrue(any("새 출력이 없어요" in s for _, s in j.why(now=200)))

    def test_watch_off_by_default(self):
        j = self.job()
        server.S.update(watch_tool_prefix="", watch_keyword="")
        j.track(self.use("a", "Bash", {"command": "agy -p 'x'"}), 0)
        j.track(self.res("a", "needs you to sign in again"), 1)
        self.assertIsNone(j.blocked)


if __name__ == "__main__":
    unittest.main()
