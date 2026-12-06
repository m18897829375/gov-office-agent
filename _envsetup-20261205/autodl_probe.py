"""autodl_probe.py - prove we can reuse the user's Edge login in a Playwright session.

Copies just the small login-bearing files from the Edge profile into a scratch
profile, launches Edge (headless) on the copy, opens the AutoDL console page and
reads localStorage.token + the instance list from the page context (same-origin,
cookies attached). Read-only: no order is created.
"""
import json
import os
import pathlib
import shutil
import sys

from playwright.sync_api import sync_playwright

EDGE_PROFILE = pathlib.Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "Edge" / "User Data"
SCRATCH = pathlib.Path(os.environ["TEMP"]) / "autodl-grab-profile"
ITEMS = [
    "Local State",
    "Default/Preferences",
    "Default/Local Storage",
    "Default/Session Storage",
    "Default/Cookies",
    "Default/Network",
]


def _copy_tree(src: pathlib.Path, dst: pathlib.Path):
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.name in ("LOCK", "LOG.old"):
            continue
        target = dst / item.name
        try:
            if item.is_dir():
                _copy_tree(item, target)
            else:
                shutil.copy2(item, target)
        except (PermissionError, OSError) as exc:
            print("skip %s (%s)" % (item.name, exc.__class__.__name__))


def refresh_scratch():
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH, ignore_errors=True)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    for rel in ITEMS:
        src = EDGE_PROFILE / rel
        dst = SCRATCH / rel
        if not src.exists():
            continue
        try:
            if src.is_dir():
                _copy_tree(src, dst)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        except (PermissionError, OSError) as exc:
            print("skip %s (%s)" % (rel, exc.__class__.__name__))
    print("scratch_profile=" + str(SCRATCH))


def main():
    refresh_scratch()
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(SCRATCH),
            channel="msedge",
            headless=True,
            args=["--no-first-run", "--no-default-browser-check"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.autodl.com/console/instance/list", wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3000)
        token = page.evaluate("localStorage.getItem('token')")
        user = page.evaluate("localStorage.getItem('user')")
        print("token_present=%s token_head=%s" % (bool(token), (token or "")[:18]))
        print("user=%s" % (str(user)[:80]))
        if token:
            res = page.evaluate(
                """async (token) => {
                    const r = await fetch('/api/v1/instance?page_index=1&page_size=50', {
                        headers: { 'Authorization': token }
                    });
                    const j = await r.json();
                    return { status: r.status, code: j.code, msg: j.msg,
                             n: (j.data && j.data.list ? j.data.list.length : null) };
                }""",
                token,
            )
            print("instance_api=" + json.dumps(res, ensure_ascii=False))
        ctx.close()


if __name__ == "__main__":
    main()
