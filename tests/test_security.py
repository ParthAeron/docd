"""Adversarial security tests covering injection, traversal, symlink escapes, size caps, and URL validation."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from docd.ab_eval import ABTask, run_ab_suite
from docd.ast_graph import load_or_extract_tags
from docd.git_ops import commit_exists, diff_for_paths
from docd.index import query_context
from docd.llm_runner import resolve_llm_config
from docd.store import init_store, load_all_cards, validate_markdown_links


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


class SecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        _git(self.repo, "init")
        _git(self.repo, "config", "user.email", "sec@example.com")
        _git(self.repo, "config", "user.name", "Sec")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "app.py").write_text("def run(): return 1\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "init")
        init_store(self.repo)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_rejects_git_flag_injection_in_verified_commit(self) -> None:
        self.assertFalse(commit_exists(self.repo, "--output=/tmp/pwned"))
        with self.assertRaises(ValueError):
            diff_for_paths(self.repo, "--output=/tmp/pwned", ["src/app.py"])

        card = self.repo / ".docd" / "cards" / "evil.md"
        card.write_text(
            "---\nid: evil\ntitle: Evil\nkind: flow\nwatch:\n  - src/app.py\nverified_commit: --help\n---\n\nBody.\n",
            encoding="utf-8",
        )
        _, errs = load_all_cards(self.repo)
        self.assertEqual(len(errs), 1)
        self.assertIn("verified_commit", errs[0])

    def test_rejects_watch_traversal_and_git_magic(self) -> None:
        for bad_watch in ["../etc/passwd", "/etc/passwd", ":(attr:foo)src", "-rf"]:
            card = self.repo / ".docd" / "cards" / "bad-watch.md"
            card.write_text(
                f"---\nid: bad-watch\ntitle: Bad\nkind: flow\nwatch:\n  - '{bad_watch}'\nverified_commit: null\n---\n\nBody.\n",
                encoding="utf-8",
            )
            _, errs = load_all_cards(self.repo)
            self.assertTrue(errs, f"Expected error for watch={bad_watch}")

    def test_rejects_markdown_link_escape_outside_repo(self) -> None:
        card = self.repo / ".docd" / "cards" / "escape.md"
        card.write_text(
            "---\nid: escape\ntitle: Escape\nkind: flow\nwatch:\n  - src/app.py\nverified_commit: null\n---\n\n"
            "Read [passwd](../../../../../../../../etc/passwd).\n",
            encoding="utf-8",
        )
        errs = validate_markdown_links(self.repo, card)
        self.assertEqual(len(errs), 1)
        self.assertIn("escapes repository root", errs[0])

    def test_rejects_oversized_card_and_frontmatter(self) -> None:
        card = self.repo / ".docd" / "cards" / "huge.md"
        card.write_text("---\nid: huge\n---\n\n" + ("x" * (130 * 1024)), encoding="utf-8")
        _, errs = load_all_cards(self.repo)
        self.assertEqual(len(errs), 1)
        self.assertIn("max card size", errs[0])

    def test_rg_fallback_blocks_flag_injection(self) -> None:
        # `--pre=id` would execute `id` in ripgrep if not guarded by `--fixed-strings --`
        res = query_context(self.repo, "--pre=id")
        self.assertEqual(res["cards"], [])
        self.assertEqual(res["rg_fallback"], [])

    def test_rejects_symlink_escape_in_ast_tags(self) -> None:
        outside = self.repo.parent / f"{self.repo.name}_secret.py"
        outside.write_text("SECRET_TOKEN = 'leak'\n", encoding="utf-8")
        link = self.repo / "src" / "leak.py"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("Symlinks not permitted in this environment")
        tags = load_or_extract_tags(self.repo, ["src/app.py", "src/leak.py"])
        self.assertIn("src/app.py", tags)
        self.assertNotIn("src/leak.py", tags)

    def test_rejects_unsafe_llm_urls(self) -> None:
        for bad_url in ["file:///etc/passwd", "ftp://evil.invalid/v1", "not-a-url"]:
            with self.assertRaises(ValueError):
                resolve_llm_config(api_base=bad_url, api_key="k", model="m")
            task = ABTask(
                id="t1",
                repo_path=str(self.repo),
                language="python",
                base_commit="HEAD",
                target_commit="HEAD",
                prompt="p",
                keywords=["run"],
                expected_files=["src/app.py"],
                expected_rules=[],
            )
            with self.assertRaises(ValueError):
                run_ab_suite([task], mode="live-llm", api_base=bad_url, api_key="k", model="m")


if __name__ == "__main__":
    unittest.main()
