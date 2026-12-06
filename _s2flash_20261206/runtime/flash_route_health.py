"""Apply only to an isolated Flash workbench. Ordinary frozen entrypoints are untouched."""
from pathlib import Path

def patch(repo):
    path=repo/"scripts/web_server.py"
    raw=path.read_text("utf8")
    anchor='def auth_mode() -> str:'
    block='''def flash_relay_health() -> bool:
    """Check the configured, loopback-only Flash relay without a model request."""
    port = int(os.environ["FLASH_RELAY_PORT"])
    url = f"http://127.0.0.1:{port}/route-check"
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["FLASH_RELAY_TOKEN"]})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=2) as response:
            route = json.load(response)
        return route == {"model": "deepseek-flash", "upstream": "https://api.deepseek.com/v1/chat/completions",
                         "probe": "local-relay"}
    except (OSError, ValueError):
        return False


'''
    assert raw.count(anchor)==1
    raw=raw.replace(anchor,block+anchor)
    anchor = "    app = create_app(\n        rt,\n        api_keys=load_keys(),"
    assert raw.count(anchor)==1
    raw=raw.replace(anchor,"""    router = None
    if engine_kind == "dsh":
        from api.routing import FailoverRouter, ModelEntry
        router = FailoverRouter([ModelEntry(
            id="deepseek-flash", provider="openai-completions", clearance_max="public",
            context_window=65536, max_tokens=8192, timeout_ms=180000, health="unknown",
        )])
    app = create_app(
        rt,
        router=router,
        api_keys=load_keys(),""")
    replacements={
        '    health = engine_health()':'    health = flash_relay_health() if args.engine == "dsh" else engine_health()',
        '    if args.engine in ("real", "dsh") and not health:':'''    if args.engine == "dsh" and not health:
        print("[web] Flash loopback relay route is unavailable; refusing to start DSH.", file=sys.stderr)
        return 2
    if args.engine == "real" and not health:''',
        '    print(f"[web] engine 6017:':'''    if args.engine == "dsh":
        print("[web] DeepSeek Flash relay: local route ready; upstream inference verified per response.")
        return
    print(f"[web] engine 6017:''',
        'dsh=真实 DSH headless 会话（默认/产品路径，需 6017 /health 200）':'dsh=真实 DSH headless 会话（本 Flash 实验需本机转发路由就绪）',
        '                "model": "dsh/deepseek-flash",':'                "model": "dsh/deepseek-flash",\n                "backend": "DeepSeek API",\n                "startup_probe": "local relay route only",',
    }
    for old,new in replacements.items():
        assert raw.count(old)==1,old
        raw=raw.replace(old,new)
    path.write_text(raw,"utf8")
    path=repo/"scenarios/dsh_generator.py"
    raw=path.read_text("utf8")
    k='            "model": "dsh/deepseek-flash",'
    assert raw.count(k)==1
    path.write_text(raw.replace(k,k+'\n            "backend": "DeepSeek API",\n            "startup_probe": "local relay route only",'),"utf8")
