from pathlib import Path
p=Path(__file__).resolve().parent
def get(name):return (p/name).read_text(encoding="utf-8-sig").strip()
base=get("log-template.txt").replace("20路的性能候选为固定上限14、间隔100ms。","20路的原57格选型封存为固定14/100ms；追加同源三轮与新题AB/BA核查后，固定12/100ms可优先复测。最终新题两档前台均34/40、全请求P95未达；固定12和14均在实际并发试验发生过审计失配，尚无满足业务契约的峰值生产最优配置。").replace("此处“份”指","下表主比较不并入任何追加数据。此处“份”指")
base=base.replace("在初始","在初始")
notes=[get("log-public.txt"),get("log-confirmation.txt"),get("log-ab.txt"),"固定12/100另作相同连续负载确认，其后台25/25、前台24/25，初始20份正常可见19/20、P95 112.41秒，恢复5份5/5、P95 45.15秒。但整库审计不一致。该次及所有其他确认实验均保留原始记录。",get("log-faults.txt"),"总清单覆盖184个有真实到达的分组，2263次工作台提交，2255个终末记录，8个终末结果未知。事故原始组及随后重测组分别计数。资源监控见 infra/preflight.txt、infra/samples.jsonl。旧参数、新题确认、缓存和连续负载均未修改产品代码。"]
body=base.replace("{{TABLE}}",get("holdout-table.md")).replace("{{SUPPLEMENT}}","\n\n".join(notes))
(p/"log-draft.md").write_text(body+"\n",encoding="utf8")
