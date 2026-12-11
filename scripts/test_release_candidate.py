import unittest
from unittest.mock import patch, Mock

from release_candidate import api, tag_target


class ReleaseIdentityTests(unittest.TestCase):
    def test_existing_lightweight_tag(self):
        with patch("release_candidate.api", return_value={"object": {"type": "commit", "sha": "a"*40}}):
            self.assertEqual(tag_target("owner/repo", "v1"), "a"*40)

    def test_annotated_tag_and_missing_tag(self):
        with patch("release_candidate.api", side_effect=[{"object": {"type": "tag", "sha": "b"*40}},
                                                      {"object": {"type": "commit", "sha": "a"*40}}]):
            self.assertEqual(tag_target("owner/repo", "v1"), "a"*40)
        with patch("release_candidate.api", return_value=None):
            self.assertIsNone(tag_target("owner/repo", "v1"))

    def test_permission_and_transport_errors_are_not_missing_tags(self):
        for error in ("gh: Not Found (HTTP 404)", "gh: Forbidden (HTTP 403)", "connection timed out"):
            with patch("release_candidate.subprocess.run", return_value=Mock(returncode=1, stderr=error)):
                if "404" in error:
                    self.assertIsNone(api("owner/repo", "git/ref/tags/v1"))
                else:
                    with self.assertRaises(RuntimeError):
                        api("owner/repo", "git/ref/tags/v1")


if __name__ == "__main__":
    unittest.main()
