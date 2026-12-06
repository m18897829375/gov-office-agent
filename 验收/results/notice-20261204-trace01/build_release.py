"""Build an isolated release using existing offline wheel caches."""
from pathlib import Path
import argparse
import importlib.util
import shutil

parser = argparse.ArgumentParser()
parser.add_argument("destination", type=Path)
args = parser.parse_args()
project = Path(__file__).resolve().parents[3]
source = project / "harness-v1/deploy/bundle"
destination = args.destination.resolve()
destination.mkdir(parents=True, exist_ok=False)
spec = importlib.util.spec_from_file_location("bundle_builder", source / "build_bundle.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
builder.BUNDLE = destination
for name in ("wheels", "wheels-linux-cp311", "wheels-linux-cp312"):
    shutil.copytree(source / name, destination / name)
raise SystemExit(builder.main(["--reuse-wheels"]))
