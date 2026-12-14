"""Rebuild the reduced bill fonts in app/billing/fonts from the DejaVu 2.37 release (#719).

Run via `make bill-fonts`. Without fontTools importable, the script installs fontTools
4.69.1 into a throwaway venv and runs itself there. It downloads the release tarball (or reads
`--tarball PATH`), checks its SHA-256, and writes DejaVuSans.ttf, DejaVuSans-Bold.ttf and
LICENSE. The same inputs give the same bytes. Why each option: docs/decisions/bills.md,
"Smaller bill PDFs".
"""

import argparse
import hashlib
import importlib.util
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

URL = (
    "https://github.com/dejavu-fonts/dejavu-fonts/releases/download/"
    "version_2_37/dejavu-fonts-ttf-2.37.tar.bz2"
)
SHA256 = "fa9ca4d13871dd122f61258a80d01751d603b4d3ee14095d65453b4e846e17d7"
ROOT = "dejavu-fonts-ttf-2.37"
FONTS = ("DejaVuSans", "DejaVuSans-Bold")
OUT = Path(__file__).resolve().parent.parent / "app" / "billing" / "fonts"

# What a bill can print: Basic Latin, Latin-1, Latin Extended-A and B (Turkish, Romanian),
# combining diacritics (decomposed names), Greek, Cyrillic and its supplement, general
# punctuation, currency symbols, numero and trade mark signs.
UNICODES = (
    "U+0020-007E,U+00A0-00FF,U+0100-017F,U+0180-024F,U+0300-036F,"
    "U+0370-03FF,U+0400-052F,U+2000-206F,U+20A0-20CF,U+2116,U+2122"
)
# Name records kept: copyright (0), the family and version names (1-6) and the licence URL
# (14). The full licence text (13, about 10 KB in every embedded subset) stays in LICENSE.
NAME_IDS = [0, 1, 2, 3, 4, 5, 6, 14]
UNITS_PER_EM = 1000  # the PDF glyph space: smaller coordinates encode in fewer bytes
FONTTOOLS = "fonttools==4.69.1"


def bootstrap() -> None:
    """Re-run this script in a throwaway venv with the pinned fontTools, when it is missing."""
    if importlib.util.find_spec("fontTools") is not None:
        return
    # Fixed programs and argv, no shell: this interpreter, the venv's, and this script.
    with tempfile.TemporaryDirectory() as venv:
        subprocess.run([sys.executable, "-m", "venv", venv], check=True)  # noqa: S603
        python = os.path.join(venv, "bin", "python")
        pip = [python, "-m", "pip", "install", "-q", "--no-deps", "--only-binary=:all:"]
        subprocess.run([*pip, FONTTOOLS], check=True)  # noqa: S603
        rerun = [python, __file__, *sys.argv[1:]]
        status = subprocess.run(rerun, check=False).returncode  # noqa: S603
    sys.exit(status)


def options():  # -> fontTools.subset.Options
    from fontTools import subset

    opts = subset.Options()
    opts.hinting = False
    opts.desubroutinize = True
    opts.layout_features = []  # ReportLab does no shaping: GSUB/GPOS are never read
    opts.name_IDs = NAME_IDS
    opts.name_languages = [0x0409]  # Windows English
    opts.name_legacy = False  # no Mac platform duplicates
    opts.drop_tables += ["FFTM"]  # FontForge's timestamps
    opts.notdef_outline = True
    return opts


def reduce(source: bytes) -> bytes:
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.scaleUpem import scale_upem

    font = TTFont(io.BytesIO(source), recalcTimestamp=False)
    subsetter = subset.Subsetter(options())
    subsetter.populate(unicodes=subset.parse_unicodes(UNICODES))
    subsetter.subset(font)
    scale_upem(font, UNITS_PER_EM)
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def tarball(path: str | None) -> bytes:
    if path:
        data = Path(path).read_bytes()
    else:
        with urllib.request.urlopen(URL, timeout=60) as response:  # noqa: S310 - fixed https URL
            data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        sys.exit(f"bill-fonts: tarball SHA-256 {digest}, expected {SHA256}")
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tarball", help="a downloaded dejavu-fonts-ttf-2.37.tar.bz2")
    parser.add_argument("--out", default=str(OUT), help="output directory")
    args = parser.parse_args()
    bootstrap()
    out = Path(args.out)
    with tarfile.open(fileobj=io.BytesIO(tarball(args.tarball)), mode="r:bz2") as archive:

        def member(name: str) -> bytes:
            extracted = archive.extractfile(f"{ROOT}/{name}")
            if extracted is None:
                sys.exit(f"bill-fonts: {name} missing from the tarball")
            return extracted.read()

        files = {f"{name}.ttf": reduce(member(f"ttf/{name}.ttf")) for name in FONTS}
        files["LICENSE"] = member("LICENSE")
    out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (out / name).write_bytes(data)
        print(f"{out / name}: {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main()
