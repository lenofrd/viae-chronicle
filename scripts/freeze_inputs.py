"""Freeze only the validated external valley layers and simulation dependencies."""
from hashlib import file_digest
from importlib.metadata import version
import json
from pathlib import Path
import platform
import sys
from zipfile import ZipFile, ZIP_DEFLATED

from vale.world.seed_contract import resolve_cache_root, validate_seed_package
from vale.world.ecology_seed import validate_ecology_seed_package
from scripts.food_experiment import load_config


def freeze(output):
    root = resolve_cache_root()
    world = load_config("brookvale-town-001").world
    seed = world.environment_seed
    report = validate_seed_package(seed, root)
    if not report.ok:
        raise ValueError(report.issues)
    folder = root / seed.location.package_dir
    manifest = folder / seed.manifest_file
    files = [manifest, *(manifest.parent / Path(x.file).name for x in seed.required_assets)]
    ecology = world.ecology_seed
    report = validate_ecology_seed_package(ecology, root)
    if not report.ok:
        raise ValueError(report.issues)
    package = root / ecology.location.package_dir
    files.extend(package / x.file for x in [ecology.manifest, *ecology.files])
    hashes = {}
    with ZipFile(output, "x", compression=ZIP_DEFLATED) as archive:
        for path in files:
            name = path.relative_to(root).as_posix()
            archive.write(path, name)
            with path.open("rb") as stream:
                hashes[name] = file_digest(stream, "sha256").hexdigest()
        deps = ("pydantic", "pydantic-core", "pyyaml", "numpy", "rasterio", "pyogrio")
        archive.writestr("requirements.txt", "".join(f"{key}=={version(key)}\n" for key in deps))
        archive.writestr("runtime.json", json.dumps(dict(python=platform.python_version(),
                         platform=platform.platform(), seed=seed.seed_id,
                         ecology=ecology.seed_id, sha256=hashes), indent=2))
    with ZipFile(output) as archive:
        for key, expected in hashes.items():
            with archive.open(key) as stream:
                if file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError(key)
    return len(hashes)


if __name__ == "__main__":
    print(freeze(Path(sys.argv[1])))
