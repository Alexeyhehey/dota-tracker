import os
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tracker import publish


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

            with publish.update_lock(root):
                publish.publish(root, ["data.json"], "publish", generate)
            self.assertEqual(seen, ["initial", "upstream"])
            self.assertEqual(git(root, "diff", "--cached", "--name-only"), "local.txt")
            self.assertEqual((root / "data.json").read_text(encoding="utf-8"), "initial")
            git(peer, "pull", "--ff-only")
            self.assertEqual((peer / "data.json").read_text(encoding="utf-8"), "upstream plus local generator")
            self.assertEqual(git(root, "worktree", "list", "--porcelain").count("worktree "), 1)
