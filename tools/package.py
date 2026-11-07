"""Build and scan before creating a public source archive."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
from build import build
from release_files import ROOT
from privacy_check import check

def package():
    build(ROOT / "dist")
    files = check()
    output = ROOT / "release" / "homenode-source.zip"
    output.parent.mkdir(exist_ok=True)
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, path.relative_to(ROOT).as_posix())
    print("Created release/homenode-source.zip")

if __name__ == "__main__": package()
