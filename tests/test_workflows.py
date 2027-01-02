"""GitHub Actions の、同じ確認をくり返さないための仕組み（.github/scripts）のテスト。"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(sys.platform == "win32", "GitHub Actions の Linux で動かすスクリプト（bash）")
class ModelsKeyTest(unittest.TestCase):
    """通し実行の結果にかかわるものが変わったときだけ、中身を表す文字列が変わるか。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        for name in (".github/scripts/models_key.sh", ".github/workflows/models.yml", "pyproject.toml", "uv.lock", "separator.py",
                     "packaging/build_app.sh", "tests/smoke_models.py", "tests/test_model_download.py", "tests/test_ui.py"):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, self.repo / name)
        for name in ("models/model.onnx", "web/app.js", "wiki/Home.md"):
            (self.repo / name).parent.mkdir()
            (self.repo / name).write_text("x", encoding="utf-8")
        self.git("init", "-q")
        self.before = self.key()

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True)

    def key(self):
        self.git("add", "-A")
        result = subprocess.run(["bash", ".github/scripts/models_key.sh"], cwd=self.repo, check=True, stdout=subprocess.PIPE, text=True)
        self.assertRegex(result.stdout, r"^[0-9a-f]{40}\n$")
        return result.stdout

    def replace(self, name, old, new):
        text = (self.repo / name).read_text(encoding="utf-8")
        self.assertIn(old, text)
        (self.repo / name).write_text(text.replace(old, new, 1), encoding="utf-8")

    def test_version_only(self):
        version = re.search(r'^version = ".*"$', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(0)
        self.replace("pyproject.toml", version, 'version = "99.0.0"')
        self.replace("uv.lock", f'name = "stem-player"\n{version}', 'name = "stem-player"\nversion = "99.0.0"')
        self.assertEqual(self.key(), self.before)

    def test_not_related(self):
        for name in ("web/app.js", "wiki/Home.md", "tests/test_ui.py"):
            (self.repo / name).write_text("y", encoding="utf-8")
        self.assertEqual(self.key(), self.before)

    def test_related(self):
        for name in ("separator.py", "models/model.onnx", "packaging/build_app.sh", "tests/smoke_models.py", "new.py"):
            with self.subTest(name):
                before = self.key()
                with open(self.repo / name, "a", encoding="utf-8") as file:
                    file.write("# y\n")
                self.assertNotEqual(self.key(), before)

    def test_dependencies(self):
        self.replace("uv.lock", 'name = "torch"\nversion = "', 'name = "torch"\nversion = "9')
        changed = self.key()
        self.assertNotEqual(changed, self.before)
        self.replace("pyproject.toml", '"torch==', '"torch==9')
        self.assertNotEqual(self.key(), changed)


@unittest.skipIf(sys.platform == "win32", "GitHub Actions の Linux で動かすスクリプト（bash）")
class ModelsPassedTest(unittest.TestCase):
    """「リリース」が、合格の記録があるときだけ先へ進むか。gh と sleep は偽物に置き換える。"""

    def check(self, artifacts, runs="echo 0", **extra):
        with tempfile.TemporaryDirectory() as tmp:
            gh = f"""#!/bin/sh
case "$2" in
  */actions/artifacts*) {artifacts} ;;
  */models.yml/runs*) {runs} ;;
esac
"""
            for name, code in (("gh", gh), ("sleep", "#!/bin/sh\n")):
                (Path(tmp) / name).write_text(code, encoding="utf-8")
                (Path(tmp) / name).chmod(0o755)
            env = {**os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}", "GITHUB_REPOSITORY": "a/b", "TMP_DIR": tmp, **extra}
            env.pop("GITHUB_STEP_SUMMARY", None)
            return subprocess.run(["bash", str(ROOT / ".github/scripts/models_passed.sh")], env=env, timeout=60,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode

    def test_passed(self):
        self.assertEqual(self.check("echo https://example.com/zip"), 0)

    def test_not_passed(self):
        self.assertNotEqual(self.check("true"), 0)

    def test_error_is_not_a_pass(self):
        """gh は失敗したときも、エラーの中身を標準出力に書く。"""
        self.assertNotEqual(self.check("""echo '{"message":"Server Error"}'; exit 1"""), 0)

    def test_waits_while_running(self):
        # 1回目は動いている途中で記録がなく、2回目で記録ができている
        again = '[ -e "$TMP_DIR/again" ] && echo https://example.com/zip; touch "$TMP_DIR/again"'
        self.assertEqual(self.check(again, "echo 1"), 0)

    @unittest.skipUnless(shutil.which("jq"), "jq がないため")
    def test_waits_only_for_earlier_runs(self):
        """PR（BEFORE=0）では、ほかの実行を待たない。main では、自分より前に始まったものだけを待つ。"""
        runs = """echo '{"workflow_runs":[{"status":"in_progress","run_number":8},{"status":"in_progress","run_number":7}]}' | jq "$4" """
        # 待っていれば、2回目で記録が見つかって合格になる
        again = '[ -e "$TMP_DIR/again" ] && echo https://example.com/zip; touch "$TMP_DIR/again"'
        for before, passed in (("0", False), ("7", False), ("8", True), ("", True)):
            with self.subTest(before=before):
                self.assertEqual(self.check(again, runs, BEFORE=before) == 0, passed)

    @unittest.skipUnless(shutil.which("jq"), "jq がないため")
    def test_waits_only_for_the_merged_pull_request(self):
        """関係のない PR の実行が長引いても、main と「リリース」が待たされない。"""
        commit = subprocess.run(["git", "cat-file", "-p", "HEAD"], cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True).stdout
        merged = re.search(r"^parent (\w+)$", commit, re.M).group(1)
        again = '[ -e "$TMP_DIR/again" ] && echo https://example.com/zip; touch "$TMP_DIR/again"'
        for event, sha, passed in (("pull_request", merged, True), ("pull_request", "0" * 40, False), ("push", "0" * 40, True)):
            with self.subTest(event=event, sha=sha):
                run = f'{{"status":"queued","run_number":1,"event":"{event}","head_sha":"{sha}"}}'
                self.assertEqual(self.check(again, f"""echo '{{"workflow_runs":[{run}]}}' | jq "$4" """) == 0, passed)


class WorkflowsTest(unittest.TestCase):
    def test_models_before_merge(self):
        """モデルの通し実行を、マージの前（PR）と main で動かし、ほかではくり返さない。「リリース」は、その合格を公開の条件にする。"""
        for file in (ROOT / ".github" / "workflows").glob("*.yml"):
            runs = re.search(r"smoke_models|check_models|check_mac_app\.sh .* models", file.read_text(encoding="utf-8"))
            self.assertEqual(bool(runs), file.name == "models.yml", file.name)
        text = (ROOT / ".github/workflows/models.yml").read_text(encoding="utf-8")
        triggers = text.split("\non:\n")[1].split("\npermissions:")[0]
        self.assertIn("branches: [main]", triggers)
        self.assertIn("pull_request:\n", triggers)
        publish = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8").split("\n  publish:\n")[1]
        self.assertRegex(publish, r"needs: \[.*\bmodels\b.*\]")


if __name__ == "__main__":
    unittest.main()
