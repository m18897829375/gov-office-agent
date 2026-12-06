"""Resume complete blocks in the frozen sequence using workbench bindings from the operator."""
import argparse
import asyncio
from pathlib import Path
from types import SimpleNamespace
from runner import execute, frozen, groups, read

async def run(mapping,browser):
    blocks,_=frozen()
    routes=read(mapping)
    for key,waves in groups(blocks).items():
        wave=waves[0]
        cell=f"{wave['group']}-{wave['version']}-{wave['load']}"
        await execute(SimpleNamespace(block=key,prepared=Path(routes[cell]),browser=browser))

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('bindings',type=Path)
    ap.add_argument('--browser',default='msedge')
    opt=ap.parse_args()
    asyncio.run(run(opt.bindings,opt.browser))
