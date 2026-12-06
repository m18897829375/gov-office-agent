import json, time, urllib.request

BASE = "http://127.0.0.1:6017"

def get(path):
    with urllib.request.urlopen(BASE + path, timeout=20) as r:
        return r.status, json.loads(r.read().decode())

def post(payload, timeout=180):
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode()), time.time() - t0

st, models = get("/v1/models")
m = models["data"][0]
print("[tunnel] models status=%s id=%s max_model_len=%s" % (st, m["id"], m.get("max_model_len")))

body, dt = post({"model": "moe-a3b", "messages": [{"role": "user", "content": "用一句话说明政务公文中的“请示”适用情形。"}],
                 "max_tokens": 96, "temperature": 0})
print("[tunnel] chat %.2fs tokens=%s" % (dt, body["usage"]["completion_tokens"]))
print("[tunnel] text:", body["choices"][0]["message"]["content"][:100].replace("\n", " "))

tools = [{"type": "function", "function": {"name": "get_weather", "description": "Get weather for a city",
          "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]
body, dt = post({"model": "moe-a3b", "messages": [{"role": "user", "content": "上海天气如何？请调用工具。"}],
                 "tools": tools, "tool_choice": "auto", "max_tokens": 256, "temperature": 0})
ch = body["choices"][0]
print("[tunnel] tool %.2fs finish=%s calls=%s" % (dt, ch.get("finish_reason"),
      json.dumps(ch["message"].get("tool_calls"), ensure_ascii=False)))

# metrics: kv pool + running/waiting
with urllib.request.urlopen(BASE + "/metrics", timeout=20) as r:
    txt = r.read().decode()
for key in ("vllm:num_requests_running", "vllm:num_requests_waiting"):
    for line in txt.splitlines():
        if line.startswith(key + "{"):
            print("[metrics]", line)
            break
print("[metrics] n_preemptions =", [l for l in txt.splitlines() if "num_preemptions_total" in l][:1])
