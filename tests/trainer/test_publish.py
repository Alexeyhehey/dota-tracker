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

    def test_publish_refuses_private_player_data(self):
        for paths in (["docs/data"], ["docs/data/"], ["docs"], ["."], ["docs/data/p149662075.json"],
                      ["docs/data/bench.json", "docs/data/index.json"], ["docs/data/ai.json"],
                      ["docs/data/ai_inputs.json"], ["docs/data/votes.json"]):
            with self.subTest(paths=paths), patch.object(publish, "git") as git, self.assertRaises(RuntimeError):
                publish.publish(".", paths, "publish", lambda _: None)
            git.assert_not_called()
        publish.check_public(["docs/data/bench.json", "docs/data/const.json", "docs/data/draft.json",
                              "docs/data/winprob.json", "data.json"])

    def test_update_private_returns_only_personal_files_to_the_working_copy(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "docs/data"
            data.mkdir(parents=True)
            (data / "bench.json").write_text("общий", encoding="utf-8")
            (data / "p7.json").write_text("старый", encoding="utf-8")
            (data / "ai.json").write_text("тот же", encoding="utf-8")

            def generate(work):
                self.assertNotEqual(work, data)
                self.assertEqual((work / "p7.json").read_text(encoding="utf-8"), "старый")
                for name, text in (("bench.json", "новый общий"), ("p7.json", "новый"), ("index.json", "индекс"),
                                   ("ai.json", "тот же"), ("draft.json", "драфт")):
                    (work / name).write_text(text, encoding="utf-8")
                return "итог"

            result, changed = publish.update_private(tmp, generate)
            self.assertEqual((result, changed), ("итог", ["index.json", "p7.json"]))
            self.assertEqual((data / "bench.json").read_text(encoding="utf-8"), "общий")
            self.assertEqual((data / "p7.json").read_text(encoding="utf-8"), "новый")
            self.assertFalse((data / "draft.json").exists())
            def only_ai(work):
                (work / "p7.json").write_text("ещё", encoding="utf-8")
                (work / "ai.json").write_text("разбор", encoding="utf-8")

            _, changed = publish.update_private(tmp, only_ai, ("ai.json",))
            self.assertEqual(changed, ["ai.json"])
            self.assertEqual((data / "p7.json").read_text(encoding="utf-8"), "новый")
            self.assertEqual(sorted(p.name for p in data.iterdir()), ["ai.json", "bench.json", "index.json", "p7.json"])

    def test_update_private_keeps_a_parallel_write(self):
        """watch собирает матчи, а local_ai тем временем пишет ai.json: старая копия ai.json не должна его затереть."""
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "docs/data"
            data.mkdir(parents=True)
            (data / "ai.json").write_text("старый", encoding="utf-8")
            (data / "p7.json").write_text("старый", encoding="utf-8")

            def collect(work):
                (data / "ai.json").write_text("свежий", encoding="utf-8")  # параллельный писатель
                (work / "p7.json").write_text("новый", encoding="utf-8")

            _, changed = publish.update_private(tmp, collect)
            self.assertEqual(changed, ["p7.json"])
            self.assertEqual((data / "ai.json").read_text(encoding="utf-8"), "свежий")

    def test_local_ai_writes_results_locally_and_never_touches_git(self):
        seen = []

        def run(cwd, args, timeout, **kwargs):
            work = Path(kwargs["env"]["DOTA_DATA"])
            seen.append((cwd, args[1]))
            for name in ("ai.json", "ai_inputs.json", "p1.json"):
                (work / name).write_text("новые данные", encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, "ok", "")

        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"GROQ_API_KEY": "test"}), \
                patch.object(local_ai, "ROOT", tmp), patch.object(local_ai, "LOG", Path(tmp) / "ai.log"), \
                patch.object(local_ai.publish, "run", side_effect=run), \
                patch.object(local_ai.publish, "git") as git:
            local_ai.main()
            data = Path(tmp) / "docs/data"
            self.assertEqual(sorted(p.name for p in data.iterdir()), ["ai.json", "ai_inputs.json"])
            self.assertIn("локально обновлены: ai.json, ai_inputs.json", (Path(tmp) / "ai.log").read_text("utf-8"))
        git.assert_not_called()
        self.assertEqual(seen, [(tmp, "tracker/ai.py")])


class WorkflowTest(TestCase):
    def test_workflow_pins_actions_and_publishes_only_shared_data(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4", workflow)
        self.assertIn("actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065 # v5", workflow)
        # Разборы и голоса — личные данные: workflow их не строит, ключей моделей не получает, issues не слушает.
        for absent in ("GROQ_API_KEY", "GEMINI_API_KEY", "tracker/ai.py", "tracker/votes.py", "issues",
                       "git add -- docs/data ", "git add -- docs/data\n", "p149662075"):
            self.assertNotIn(absent, workflow)
        self.assertIn("shared=(docs/data/bench.json docs/data/const.json docs/data/draft.json)", workflow)
        self.assertIn('git add -- "${shared[@]}"', workflow)
        self.assertIn('DOTA_DATA="$work/collect" python tracker/collect.py', workflow)
        self.assertIn('DOTA_DATA="$work/draft" python tracker/draft.py build', workflow)

    def test_gitignore_keeps_private_player_data_out(self):
        names = ["docs/data/p149662075.json", "docs/data/index.json", "docs/data/ai.json",
                 "docs/data/ai_inputs.json", "docs/data/votes.json", "docs/data/bench.json", "docs/data/draft.json"]
        result = subprocess.run([GIT, "check-ignore", "--no-index", *names], cwd=WORKFLOW.parents[2],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.stdout.split(), names[:5])
        tracked = subprocess.run([GIT, "ls-files", "docs/data"], cwd=WORKFLOW.parents[2], capture_output=True,
                                 text=True, encoding="utf-8").stdout.split()
        self.assertFalse([name for name in tracked if publish.is_private(name.rsplit("/", 1)[-1])], tracked)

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
            mktemp() { echo work; }
            mkdir() { :; }
            cp() { :; }
            sleep() { :; }
            date() { echo now; }
            """)
        result = subprocess.run([str(BASH), "--noprofile", "--norc", "-eo", "pipefail"], capture_output=True,
                                input=stub + dedent(body), encoding="utf-8", timeout=20)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "push 3/2"), result.stderr)
