import pathlib
import tempfile
import unittest

from headless_graphics import (
    PACKAGES,
    package_cache_key,
    parse_apt_download_plan,
    parse_deb822_fields,
    select_ubuntu_update_sources,
)


class RequiredGraphicsRuntimeTests(unittest.TestCase):
    def test_keeps_egl_loader_mesa_implementation_and_lavapipe_driver(self):
        self.assertIn("libegl1", PACKAGES)
        self.assertIn("libegl-mesa0", PACKAGES)
        self.assertIn("mesa-vulkan-drivers", PACKAGES)


class UbuntuSourceSelectionTests(unittest.TestCase):
    def test_selects_only_updates_and_security_pockets(self):
        source = """Types: deb
URIs: mirror+file:/etc/apt/apt-mirrors.txt
Suites: resolute resolute-updates resolute-backports
Components: main universe restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
Architectures: amd64 i386

Types: deb
URIs: mirror+file:/etc/apt/apt-mirrors.txt
Suites: resolute-security
Components: main universe restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
"""
        selected, suites = select_ubuntu_update_sources(source, "resolute", "amd64")

        self.assertEqual(suites, ["resolute-updates", "resolute-security"])
        self.assertIn("Suites: resolute-updates", selected)
        self.assertIn("Suites: resolute-security", selected)
        self.assertNotIn("Suites: resolute ", selected)
        self.assertNotIn("resolute-backports", selected)
        self.assertEqual(selected.count("mirror+file:/etc/apt/apt-mirrors.txt"), 2)
        self.assertEqual(selected.count("Signed-By:"), 2)
        self.assertEqual(selected.count("Architectures: amd64"), 2)
        self.assertNotIn("i386", selected)

    def test_removes_types_continuation_with_or_without_existing_architectures(self):
        source = """Types: deb
# Keep the source comment.
 deb-src
URIs: https://archive.ubuntu.com/ubuntu
Suites: resolute
 resolute-updates
Components: main
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
"""
        for architectures in ("", "Architectures: amd64\n i386\n"):
            with self.subTest(architectures=architectures):
                selected, suites = select_ubuntu_update_sources(source + architectures, "resolute", "amd64")
                fields = parse_deb822_fields(selected.splitlines())
                self.assertEqual(fields, {
                    "types": "deb",
                    "architectures": "amd64",
                    "uris": "https://archive.ubuntu.com/ubuntu",
                    "suites": "resolute-updates",
                    "components": "main",
                    "signed-by": "/usr/share/keyrings/ubuntu-archive-keyring.gpg",
                })
                self.assertEqual(suites, ["resolute-updates"])
                self.assertIn("# Keep the source comment.", selected)

    def test_ignores_disabled_update_sources(self):
        source = """Types: deb
URIs: mirror+file:/etc/apt/apt-mirrors.txt
Suites: resolute-updates
Components: main
Enabled: no
"""
        with self.assertRaisesRegex(ValueError, "no enabled Ubuntu update/security pockets"):
            select_ubuntu_update_sources(source, "resolute", "amd64")

    def test_fails_when_no_relevant_pocket_exists(self):
        source = """Types: deb
URIs: mirror+file:/etc/apt/apt-mirrors.txt
Suites: resolute resolute-backports
Components: main
"""
        with self.assertRaisesRegex(ValueError, "no enabled Ubuntu update/security pockets"):
            select_ubuntu_update_sources(source, "resolute", "amd64")


class AptRefreshFallbackTests(unittest.TestCase):
    def test_normal_source_discovery_when_selective_file_is_unusable(self):
        from headless_graphics import apt_update_command

        for source_text in (None, "", "Types: deb\nURIs: https://example.org/repo\nSuites: resolute-updates\n",
                            "Types: deb\nURIs: https://archive.ubuntu.com/ubuntu\nSuites: resolute\n"):
            with self.subTest(source_text=source_text), tempfile.TemporaryDirectory() as directory:
                source = pathlib.Path(directory) / "ubuntu.sources"
                target = pathlib.Path(directory) / "selected.sources"
                if source_text is not None:
                    source.write_text(source_text)
                command = apt_update_command(source, target, "resolute", "amd64")
                self.assertEqual(command[:3], ["sudo", "apt-get", "update"])
                self.assertFalse(any("Dir::Etc::" in argument for argument in command))
                self.assertNotIn("APT::Get::List-Cleanup=0", command)
                self.assertIn("APT::Update::Error-Mode=any", command)
                self.assertFalse(target.exists())

    def test_selective_refresh_preserves_signed_sources(self):
        from headless_graphics import apt_update_command

        with tempfile.TemporaryDirectory() as directory:
            source = pathlib.Path(directory) / "ubuntu.sources"
            target = pathlib.Path(directory) / "selected.sources"
            source.write_text("Types: deb\nURIs: https://archive.ubuntu.com/ubuntu\n"
                              "Suites: resolute resolute-updates resolute-security\nComponents: main\n"
                              "Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n")
            command = apt_update_command(source, target, "resolute", "amd64")
            self.assertIn(f"Dir::Etc::sourcelist={target}", command)
            self.assertIn("Dir::Etc::sourceparts=-", command)
            self.assertIn("APT::Get::List-Cleanup=0", command)
            self.assertIn("Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg", target.read_text())
            self.assertIn("Suites: resolute-updates resolute-security", target.read_text())


class AptArchiveCacheTests(unittest.TestCase):
    def test_extracts_package_archive_identity_without_mirror_uri(self):
        output = """'file:/etc/apt/apt-mirrors.txt' apt-mirrors.txt 144
'http://mirror/pool/libegl-mesa0_1_amd64.deb' libegl-mesa0_1_amd64.deb 135000 MD5Sum:abc
'http://mirror/pool/mesa-vulkan-drivers_1_amd64.deb' mesa-vulkan-drivers_1_amd64.deb 23100000 MD5Sum:def
"""
        self.assertEqual(
            parse_apt_download_plan(output),
            [
                "libegl-mesa0_1_amd64.deb 135000 MD5Sum:abc",
                "mesa-vulkan-drivers_1_amd64.deb 23100000 MD5Sum:def",
            ],
        )


    def test_cache_plan_does_not_depend_on_selected_mirror(self):
        mirror_a = """'http://azure.archive.ubuntu.com/pool/mesa/libegl-mesa0_1_amd64.deb' libegl-mesa0_1_amd64.deb 135000 MD5Sum:abc
"""
        mirror_b = """'https://archive.ubuntu.com/pool/mesa/libegl-mesa0_1_amd64.deb' libegl-mesa0_1_amd64.deb 135000 MD5Sum:abc
"""
        self.assertEqual(parse_apt_download_plan(mirror_a), parse_apt_download_plan(mirror_b))

    def test_cache_key_is_order_independent_and_version_sensitive(self):
        first = [
            "a_1_amd64.deb 100 MD5Sum:aaa",
            "b_1_amd64.deb 200 MD5Sum:bbb",
        ]
        self.assertEqual(
            package_cache_key(first, "resolute", "amd64"),
            package_cache_key(list(reversed(first)), "resolute", "amd64"),
        )
        updated = [first[0], first[1].replace("b_1_", "b_2_").replace("bbb", "ccc")]
        self.assertNotEqual(
            package_cache_key(first, "resolute", "amd64"),
            package_cache_key(updated, "resolute", "amd64"),
        )
        self.assertNotEqual(
            package_cache_key(first, "resolute", "amd64"),
            package_cache_key(first, "noble", "amd64"),
        )


if __name__ == "__main__":
    unittest.main()
