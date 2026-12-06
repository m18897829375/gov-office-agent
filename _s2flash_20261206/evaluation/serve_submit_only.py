"""Serve the captured workbench on loopback solely for submit testing, with inference unavailable."""
import importlib.util
from pathlib import Path
import sys

repo=Path(sys.argv[1]);port=int(sys.argv[2])
def guard(event,args):
    if event=="socket.connect":
        address=args[1]
        if sys._getframe(1).f_code.co_name=="socketpair" and isinstance(address,tuple) and address[0] in ("127.0.0.1","::1"): return
        if not isinstance(address,tuple) or address[:2] not in (("127.0.0.1",port),("::1",port)):
            raise RuntimeError("Submit-copy server has no upstream access")
sys.addaudithook(guard)
spec=importlib.util.spec_from_file_location("captured_server",repo/"scripts/web_server.py")
server=importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
import uvicorn
app,_,_=server.build_app(port=port,engine_kind="dsh",dsh_holder={})
uvicorn.run(app,host="127.0.0.1",port=port,log_level="info")

