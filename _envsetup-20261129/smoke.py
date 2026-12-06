import json, urllib.request, time

BASE = "http://127.0.0.1:6017/v1/chat/completions"

def post(payload, timeout=180):
    req = urllib.request.Request(BASE, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = json.loads(r.read().decode())
    return body, time.time() - t0

# 1) plain chat
body, dt = post({"model": "moe-a3b", "messages": [{"role": "user", "content": "用一句话解释形式发票"}], "max_tokens": 64, "temperature": 0})
print("[chat] %.2fs" % dt, body["choices"][0]["message"]["content"][:80].replace("\n", " "))
print("[chat] usage", body["usage"])

# 2) tool call
tools = [{"type": "function", "function": {"name": "get_weather", "description": "Get weather for a city",
          "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]
body, dt = post({"model": "moe-a3b", "messages": [{"role": "user", "content": "北京天气怎么样？请调用工具查询。"}],
                 "tools": tools, "tool_choice": "auto", "max_tokens": 256, "temperature": 0})
ch = body["choices"][0]
print("[tool] %.2fs finish_reason=%s" % (dt, ch.get("finish_reason")))
print("[tool] tool_calls=%s" % json.dumps(ch["message"].get("tool_calls"), ensure_ascii=False))
