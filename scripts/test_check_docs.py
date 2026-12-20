from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from check_docs import inspect_docs, check_url


class DocumentationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "docs").mkdir()
        (self.root / "README.md").write_text("# Project\n")
        (self.root / "CHANGELOG.md").write_text("## Unreleased\n")
        self.guide = self.root / "docs/guide.md"

    def test_headings_badges_and_inline_code(self):
        self.guide.write_text(
            "# A `code` example!\n# Раздел\n## Раздел\n[one](#a-code-example) [two](#раздел-1)\n"
            "[home](../README.md#project) [news](../CHANGELOG.md#unreleased)\n"
            "[![badge](https://img.example/b.svg)](https://server.example/release)\n"
            "`[ignored](missing)`\n~~~sh\n[ignored](missing)\n~~~\n", encoding="utf-8")
        errors, urls = inspect_docs(self.root)
        self.assertEqual(errors, [])
        self.assertEqual(urls, {"https://img.example/b.svg", "https://server.example/release"})

    def test_missing_target_and_wrong_anchor(self):
        self.guide.write_text("# Guide\n```\n## False heading\n```\n"
                              "[x](absent.md) [y](../README.md#wrong) [z](#false-heading)\n"
                              "[escape](../../) [bad](https:///missing-host)\n")
        errors, _ = inspect_docs(self.root)
        self.assertEqual(len(errors), 5, errors)
        self.assertTrue(all("docs/guide.md" in error for error in errors))

    def test_repository_has_no_broken_local_links(self):
        errors, _ = inspect_docs(Path(__file__).resolve().parents[1])
        self.assertEqual(errors, [])

    def test_network_ambiguity_is_separate_from_broken_links(self):
        for exc, verdict in ((TimeoutError(), "TIMEOUT"), (URLError(TimeoutError()), "TIMEOUT"),
                             (URLError("unavailable"), "UNVERIFIED"),
                             (HTTPError("url", 429, "", {}, None), "UNVERIFIED"),
                             (HTTPError("url", 404, "", {}, None), "BROKEN"),
                             (HTTPError("url", 410, "", {}, None), "BROKEN")):
            with self.subTest(exc=exc), patch("check_docs.urlopen", side_effect=exc):
                self.assertEqual(check_url("https://example.org")[0], verdict)
