import os
import shutil
import subprocess
from textwrap import dedent
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tracker import local_ai, publish

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/update.yml"
GIT = shutil.which("git")
BASH = Path(GIT).resolve().parents[1] / "bin/bash.exe" if os.name == "nt" and GIT else shutil.which("bash")


class PublishTest(TestCase):
    def test_update_lock_serializes_writers_and_recovers_after_release(self):
        with TemporaryDirectory() as tmp:
            with publish.update_lock(tmp):
                with self.assertRaises(publish.Busy):
                    with publish.update_lock(tmp):
                        self.fail("получили уже удерживаемую блокировку")
            with publish.update_lock(tmp):
                self.assertTrue((Path(tmp) / ".cache" / "update.lock").exists())

    @patch.dict(os.environ, {"GIT_CONFIG_COUNT": "0"})
    def test_publish_rebuilds_after_remote_change_and_preserves_local_index(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            remote, root, peer = (base / name for name in ("remote.git", "root", "peer"))

            def git(cwd, *args):
                return publish.checked(publish.git(cwd, *args), args[0])

            git(base, "init", "--bare", "--initial-branch=main", str(remote))
            git(base, "clone", str(remote), str(root))
            git(root, "config", "user.name", "tests")
            git(root, "config", "user.email", "tests@example.invalid")
            (root / "data.json").write_text("initial", encoding="utf-8")
            git(root, "add", "data.json")
            git(root, "commit", "-m", "initial")
            git(root, "push", "--set-upstream", "origin", "main")
            git(base, "clone", str(remote), str(peer))
            git(peer, "config", "user.name", "tests")
            git(peer, "config", "user.email", "tests@example.invalid")
            (root / "local.txt").write_text("local", encoding="utf-8")
            git(root, "add", "local.txt")
            seen = []

            def generate(checkout):
                data = checkout / "data.json"
                current = data.read_text(encoding="utf-8")
                seen.append(current)
                if len(seen) == 1:
                    (peer / "data.json").write_text("upstream", encoding="utf-8")
                    git(peer, "commit", "-am", "concurrent update")
                    git(peer, "push")
                data.write_text(current + " plus local generator", encoding="utf-8")

            _, notices = publish.publish(root, ["data.json"], "publish", generate)
            self.assertIn("локальная копия не обновлена (есть рабочие изменения)", notices)
            self.assertEqual(seen, ["initial", "upstream"])
            self.assertEqual(git(root, "diff", "--cached", "--name-only"), "local.txt")
            self.assertEqual((root / "data.json").read_text(encoding="utf-8"), "initial")
            git(peer, "pull", "--ff-only")
            self.assertEqual((peer / "data.json").read_text(encoding="utf-8"), "upstream plus local generator")
            self.assertEqual(git(root, "worktree", "list", "--porcelain").count("worktree "), 1)


    def test_merge_failure_is_reported_after_successful_push(self):
        outputs = {"symbolic-ref": "main", "config": ["origin", "refs/heads/main"], "rev-parse": ["base", "new"]}
        calls = []

        def git(cwd, cmd, *args):
            calls.append(cmd)
            if cmd == "merge":
                return subprocess.CompletedProcess(args, 1, "", "ветки разошлись")
            output = outputs.get(cmd, "")
            return subprocess.CompletedProcess(args, int(cmd == "diff"), output.pop(0) if isinstance(output, list)
                                               else output, "")

        with TemporaryDirectory() as tmp, patch.object(publish, "git", side_effect=git):
            result, notices = publish.publish(tmp, ["data.json"], "publish", lambda _: 42)
        self.assertEqual(result, 42)
        self.assertLess(calls.index("push"), calls.index("merge"))
        self.assertEqual(notices, ["данные опубликованы",
                                   "локальная копия не обновлена (git merge --ff-only: ветки разошлись)"])

    @patch.dict(os.environ, {"GROQ_API_KEY": "groq-test", "GEMINI_API_KEY": "gemini-test"})
    def test_git_child_has_no_model_keys(self):
        with patch.object(publish.subprocess, "run") as spawn:
            publish.git(".", "status")
        env = spawn.call_args.kwargs["env"]
        self.assertNotIn("GROQ_API_KEY", env)
        self.assertNotIn("GEMINI_API_KEY", env)

    def test_local_ai_publishes_results_and_inputs_together(self):
        revisions = []

        def run(cwd, args, timeout, **kwargs):
            for path in ("docs/data/ai.json", "docs/data/ai_inputs.json"):
                (cwd / path).write_text("новые данные", encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, "ok", "")

        def git(cwd, cmd, *args):
            if cmd == "worktree" and args[0] == "add":
                (Path(args[2]) / "docs/data").mkdir(parents=True)
            if cmd == "commit":
                paths = args[args.index("--") + 1:]
                revisions.append({path: (Path(cwd) / path).read_text(encoding="utf-8") for path in paths})
            output = {"symbolic-ref": "main", "rev-parse": "head"}.get(cmd, "")
            if cmd == "config":
                output = "origin" if args[-1].endswith(".remote") else "refs/heads/main"
            return subprocess.CompletedProcess(args, int(cmd == "diff"), output, "")

        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"GROQ_API_KEY": "test"}), \
                patch.object(local_ai, "ROOT", tmp), patch.object(local_ai, "LOG", Path(tmp) / "ai.log"), \
                patch.object(local_ai.publish, "run", side_effect=run), \
                patch.object(local_ai.publish, "git", side_effect=git):
            local_ai.main()
        self.assertEqual(revisions, [{"docs/data/ai.json": "новые данные", "docs/data/ai_inputs.json": "новые данные"}])


class WorkflowTest(TestCase):
    def test_workflow_pins_actions_and_withholds_model_keys_for_issues(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4", workflow)
        self.assertIn("actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065 # v5", workflow)
        for key in ("GROQ_API_KEY", "GEMINI_API_KEY"):
            self.assertIn(f"{key}: ${{{{ github.event_name != 'issues' && secrets.{key} || '' }}}}", workflow)

    @skipUnless(BASH and Path(BASH).is_file(), "нужен Bash")
    def test_workflow_retries_fetch_and_generator_failures(self):
        body = WORKFLOW.read_text(encoding="utf-8").split("        run: |\n", 1)[1].split("      - name:", 1)[0]
        stub = dedent("""\
            GITHUB_REF=refs/heads/main
            GITHUB_EVENT_NAME=schedule
            fetches=0
            collections=0
            git() {
              case "$1" in
                fetch) fetches=$((fetches + 1)); (( fetches > 1 ));;
                rev-parse) echo base;;
                diff) return 1;;
                push) echo "push $fetches/$collections";;
              esac
            }
            python() {
              if [[ "$1" == tracker/collect.py ]]; then
                collections=$((collections + 1))
                (( collections > 1 ))
              fi
            }
            sleep() { :; }
            date() { echo now; }
            """)
        result = subprocess.run([str(BASH), "--noprofile", "--norc", "-eo", "pipefail"], capture_output=True,
                                input=stub + dedent(body), encoding="utf-8", timeout=20)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "push 3/2"), result.stderr)
