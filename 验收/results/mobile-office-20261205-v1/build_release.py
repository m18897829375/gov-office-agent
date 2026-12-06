from pathlib import Path
import os, shutil, importlib.util, sys
here=Path(__file__).resolve().parent
root=here.parents[2]/"harness-v1"
source=root/"deploy"/"bundle"
spec=importlib.util.spec_from_file_location("office_bundle",source/"build_bundle.py")
build=importlib.util.module_from_spec(spec);spec.loader.exec_module(build)
destination=here/sys.argv[1]
destination.mkdir(exist_ok=False)
for folder in source.glob("wheels*"):
    if not folder.is_dir():continue
    output=destination/folder.name
    output.mkdir()
    for wheel in folder.glob("*.whl"):
        try:os.link(wheel,output/wheel.name)
        except OSError:shutil.copy2(wheel,output/wheel.name)
build.BUNDLE=destination
raise SystemExit(build.main(["--reuse-wheels"]))
