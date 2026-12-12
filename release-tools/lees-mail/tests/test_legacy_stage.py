import sys
import unittest
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import verify_legacy_stage as legacy


class LegacyStageTests(unittest.TestCase):
    def archive(self, extra=(), missing=None):
        stream = BytesIO()
        with ZipFile(stream, "w") as archive:
            for name in (*legacy.REQUIRED, *extra):
                if name != missing:
                    archive.writestr(name, "sample")
        return stream

    def test_winui_source(self):
        legacy.verify_source(self.archive(["LeesMail.Mail.WinUI/App.xaml.cs"]))

    def test_reject_mixed_source(self):
        for path in ("LeesMail.Rust/Cargo.toml", r"leesmail.rust\crates\lib.rs"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "Rust"):
                legacy.verify_source(self.archive([path]))

    def test_reject_new_client_outside_workspace(self):
        for path in ("research/ui.md", "tools/research/probe.py", "scripts/build-rust.ps1",
                     "crates/test.rs", "New/settings.slint", "docs/handoff.md"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "New client"):
                legacy.verify_source(self.archive([path]))

    def test_require_legacy_source_and_notices(self):
        for name in legacy.REQUIRED:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Missing"):
                legacy.verify_source(self.archive(missing=name))

    def test_exact_stage(self):
        names = {"LeesMail_1.2.3_x64.msix", "LeesMail_1.2.3_x64-setup.exe",
                 "lees-mail_1.2.3_source.zip", "LeesMail_CN-Lee.cer", "latest-lees-mail.json"}
        legacy.verify_names(names, "1.2.3")
        for invalid in (names | {"extra.zip"}, names - {"LeesMail_CN-Lee.cer"},
                        names - {"lees-mail_1.2.3_source.zip"} | {"old.zip"}):
            with self.assertRaises(ValueError):
                legacy.verify_names(invalid, "1.2.3")
