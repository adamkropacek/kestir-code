"""Command summaries for chained Codex and Claude shell commands. Synthetic data only."""
import unittest

import events


def fact(command):
    return events._command_fact(command)


class ChainedCommands(unittest.TestCase):
    def test_helpers_rank_below_work(self):
        cases = {
            "/bin/zsh -lc 'pwd; echo foo; cat src/config.py'": {"title": "Read", "target": "config.py"},
            "set -eu; date; git status -sb": {"title": "Git", "target": "status"},
            "echo checkpoint; sed -n 1,80p index.html": {"title": "Read", "target": "index.html"},
            "printf '%s\\n' start; rg -n needle events.py; echo end": {"title": "Search", "target": "events.py"},
            "cd /tmp/proj && ls -la && python3 -m unittest -q test_x": {"title": "Run tests", "target": "unittest"},
            "cd app && npm test 2>&1 | tail -20": {"title": "Run tests", "target": "npm"},
            "if [ -f setup.py ]; then python3 -m pytest; fi": {"title": "Run tests", "target": "pytest"},
            'for f in a.py b.py; do wc -l "$f"; done': {"title": "Read"},
            "command -v rg && rg -n needle lib/": {"title": "Search", "target": "lib"},
            "echo started > run.log; ls": {"title": "Write", "target": "run.log"},
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(fact(command), expected)

    def test_argv_list(self):
        self.assertEqual(fact(["/bin/zsh", "-lc", "echo hi; git diff --stat"]), {"title": "Git", "target": "diff"})

    def test_helpers_alone_have_no_target(self):
        for command in ("echo report.txt", "pwd; echo done.txt", "printf 'notes.md'", "[ -f data.json ]"):
            with self.subTest(command=command):
                self.assertEqual(fact(command), {"title": "Run command"})
        self.assertEqual(fact("date"), {"title": "Run command", "target": "date"})

    def test_heredoc_body_is_ignored(self):
        command = "cat > notes.md <<'EOF'\nrm -rf build.txt\ndon't pytest\nEOF"
        self.assertEqual(fact(command), {"title": "Write", "target": "notes.md"})
        command = "python3 - <<'EOF'\nimport shutil\nshutil.rmtree('out.dir')\nEOF\nrm old.txt"
        self.assertEqual(fact(command), {"title": "Run command", "target": "python"})
        command = "/bin/zsh -lc 'cat > notes.md <<END\npytest test_private.py\nEND'"
        self.assertEqual(fact(command), {"title": "Write", "target": "notes.md"})


class SearchTargets(unittest.TestCase):
    def test_pattern_never_becomes_target(self):
        cases = {
            "rg -n hunter2 src/app.py": "app.py",
            'rg -n "password=hunter2" src': "src",
            "rg -e alpha -e beta lib/x.py": "x.py",
            "grep -rn --include=*.py needle pkg": "pkg",
            "rg --glob '*.md' needle docs": "docs",
            "grep -A3 needle notes.txt": "notes.txt",
        }
        for command, target in cases.items():
            with self.subTest(command=command):
                self.assertEqual(fact(command), {"title": "Search", "target": target})

    def test_doubt_drops_target(self):
        for command in ("grep -e query.py", "rg --regexp query.py", "rg --regexp=query.py",
                        "rg --max-depth 2 query.py", "rg --some-new-option value query.py src",
                        "grep -rn needle .env", "rg -ie query.py", "rg secret.py"):
            with self.subTest(command=command):
                self.assertEqual(fact(command), {"title": "Search"})

    def test_sensitive_query_not_in_fact(self):
        for command in ("rg -n 'api_key=abc123' config/app.yaml", "grep -r 'Bearer xyz.token' ."):
            with self.subTest(command=command):
                text = repr(fact(command))
                for word in ("abc123", "Bearer", "xyz", "api_key"):
                    self.assertNotIn(word, text)


class Programs(unittest.TestCase):
    def test_unknown_program_hides_arguments(self):
        for command in ("mytool plans.txt", "pwd; ./deploy.sh prod.cfg", "frobnicate --out report.pdf",
                        "$PROGRAM do-not-display.txt"):
            with self.subTest(command=command):
                self.assertEqual(fact(command), {"title": "Run command"})

    def test_interpreters_named(self):
        self.assertEqual(fact("node scripts/build-site.js"), {"title": "Run command", "target": "build-site.js"})
        self.assertEqual(fact("node -e 'console.log(1)'"), {"title": "Run command", "target": "node"})
        self.assertEqual(fact("node"), {"title": "Run command", "target": "node"})
        self.assertEqual(fact("ruby -e 'puts 1'"), {"title": "Run command", "target": "ruby"})
        self.assertEqual(fact("php -r 'echo 1;'"), {"title": "Run command", "target": "php"})

    def test_claude_bash(self):
        fact_, pending = events._claude_start("Bash", {"command": "echo step; sed -n 1,20p README.md"})
        self.assertEqual((fact_, pending), ({"title": "Read", "target": "README.md"}, None))


if __name__ == "__main__":
    unittest.main()
