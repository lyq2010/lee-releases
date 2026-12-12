"""Validate the WinUI release set before touching the public release."""
import sys
from pathlib import Path, PurePosixPath
from zipfile import ZipFile


REQUIRED = {
    "LeesMail.slnx",
    "LeesMail.Mail.WinUI/LeesMail.Mail.WinUI.csproj",
    "LICENSE.md",
    "UPSTREAM.md",
    "THIRD-PARTY-NOTICES.md",
}


def verify_source(source):
    with ZipFile(source) as archive:
        files = set()
        for entry in archive.infolist():
            path = PurePosixPath(entry.filename.replace("\\", "/"))
            if any(part.casefold() == "leesmail.rust" for part in path.parts):
                raise ValueError("Rust workspace found in legacy source archive")
            name = path.as_posix().casefold()
            if (name.startswith(("research/", "tools/research/", "scripts/prepare-rust-"))
                    or name.endswith((".rs", ".slint", "cargo.toml", "cargo.lock"))
                    or name in {"scripts/build-rust.ps1", "tools/prepare_rust_patched_sources.py",
                                "docs/rust-distribution.md", "docs/handoff.md", "docs/migration-matrix.md"}):
                raise ValueError("New client source or research found in legacy source archive")
            if entry.file_size:
                files.add(path.as_posix())
        missing = REQUIRED - files
        if missing:
            raise ValueError(f"Missing legacy files: {sorted(missing)}")


def verify_names(names, version):
    expected = {
        f"LeesMail_{version}_x64.msix",
        f"LeesMail_{version}_x64-setup.exe",
        f"lees-mail_{version}_source.zip",
        "LeesMail_CN-Lee.cer",
        "latest-lees-mail.json",
    }
    if names != expected:
        raise ValueError(f"Unexpected legacy stage contents: {sorted(names ^ expected)}")


if __name__ == "__main__":
    stage = Path(sys.argv[1])
    version = sys.argv[2]
    verify_names({item.name for item in stage.iterdir() if item.is_file()}, version)
    verify_source(stage / f"lees-mail_{version}_source.zip")
