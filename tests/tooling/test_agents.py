import os
import re
import tempfile
import unittest

from tools import agents_install

AGENTS = agents_install.SOURCE
ROLES = ("di-server", "di-client", "di-site", "di-coach", "di-reviewer")
FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def front(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    match = FRONT.match(text)
    assert match, path
    return dict(line.split(": ", 1) for line in match.group(1).splitlines()), text


class AgentsTest(unittest.TestCase):
    def test_every_role_has_valid_frontmatter_and_knowledge_file(self):
        for role in ROLES:
            meta, text = front(os.path.join(AGENTS, role + ".md"))
            self.assertEqual(meta["name"], role)
            self.assertIn(meta["model"], ("opus", "sonnet", "haiku", "fable"))
            self.assertIn(meta["effort"], ("low", "medium", "high", "xhigh", "max"))
            self.assertGreater(len(meta["description"]), 60)
            for ref in re.findall(r"knowledge/([a-z]+\.md)", text):
                self.assertTrue(os.path.exists(os.path.join(AGENTS, "knowledge", ref)), ref)

    def test_knowledge_files_stay_short_and_have_no_secrets(self):
        folder = os.path.join(AGENTS, "knowledge")
        for name in os.listdir(folder):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                text = f.read()
            self.assertLessEqual(len(text.splitlines()), 200, name)
            self.assertNotRegex(text, r"(?i)(password|пароль)\s*[:=]\s*\S", name)
            self.assertNotRegex(text, r"(?i)BEGIN (?:\w+ )?PRIVATE KEY", name)

    def test_install_copies_roles_and_reports_state(self):
        with tempfile.TemporaryDirectory() as target:
            self.assertTrue(all(s == "new" for _, s in agents_install.plan(target=target)))
            done = agents_install.install(target=target)
            self.assertEqual(sorted(n for n, _ in done), sorted(r + ".md" for r in ROLES))
            self.assertTrue(all(s == "same" for _, s in agents_install.plan(target=target)))
            with open(os.path.join(target, "di-site.md"), "w", encoding="utf-8") as f:
                f.write("old")
            with open(os.path.join(target, "mine.md"), "w", encoding="utf-8") as f:
                f.write("чужой")
            self.assertEqual(agents_install.install(target=target), [("di-site.md", "changed")])
            with open(os.path.join(target, "mine.md"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "чужой")


if __name__ == "__main__":
    unittest.main()
