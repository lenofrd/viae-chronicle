"""Run with no arguments to verify a closed, unpacked delivery."""
import hashlib
from pathlib import Path
import sqlite3
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "SHA256SUMS"


def check():
    files = sorted(p for p in ROOT.rglob("*") if p.is_file() and
                   p != MANIFEST and "__pycache__" not in p.parts and p.name != ".gitignore")
    lines = []
    for path in files:
        if path.suffix == ".zip":
            with zipfile.ZipFile(path) as z:
                if z.testzip() is not None:
                    raise ValueError(path)
        if path.suffix == ".db":
            con = sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)
            try:
                if con.execute("pragma quick_check").fetchall() != [("ok",)]:
                    raise ValueError(path)
            finally:
                con.close()
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        lines.append(f"{digest}  {path.relative_to(ROOT).as_posix()}\n")
    if sys.argv[1:] == ["--seal"]:
        with MANIFEST.open("x", encoding="utf8", newline="\n") as f:
            f.writelines(lines)
    elif lines != MANIFEST.read_text(encoding="utf8").splitlines(keepends=True):
        raise ValueError("File hashes or inventory changed")
    print(len(files), "files OK")


if __name__ == "__main__":
    check()
