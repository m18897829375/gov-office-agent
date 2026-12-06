"""Generate the main holdout table from independent event joins; append only after lead review."""
import json
from pathlib import Path
p=Path(__file__).resolve().parent
def fmt(x):return "未达" if x is None else f"{x:.2f}"
def pair(r,prefix,scope):
    return "/".join(fmt(r[f"{prefix}_{scope}_p{q}_s"]) for q in (50,95))
def write():
    rows=json.loads((p/"holdout-comparison.json").read_text(encoding="utf8"))
    cols=["并发","策略／上限／间隔 ms","服务端就绪／请求","服务端全量 P50/P95 秒","服务端仅成功 P50/P95 秒","前台可见／请求","前台全量 P50/P95 秒","前台仅成功 P50/P95 秒","服务端／前台 ≤180秒","服务端／前台份每小时","完整性通过轮数"]
    table=["| "+" | ".join(cols)+" |","|"+"|".join("---" for _ in cols)+"|"]
    for r in rows:
        if r["arrival_shape"]!="three_round_mix":continue
        n=r["total_n"]; v=[r["n"],"/".join(map(str,r["config"])),f'{r["server_qualified"]}/{n}',pair(r,"server","all_arrivals"),pair(r,"server","successful_only"),f'{r["client_qualified"]}/{n}',pair(r,"client","all_arrivals"),pair(r,"client","successful_only"),f'{r["server_within_180s"]}/{r["client_within_180s"]}',f'{r["server_per_hour"]:.1f}/{r["client_per_hour"]:.1f}',f'{r["audit_ok_cells"]}/{r["cell_count"]}']
        table.append("| "+" | ".join(map(str,v))+" |")
    (p/"holdout-table.md").write_text("\n".join(table)+"\n",encoding="utf8")
if __name__=="__main__":write()
