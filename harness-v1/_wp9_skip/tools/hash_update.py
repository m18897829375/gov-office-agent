import hashlib, pathlib
files = ["eval/gate.py", "tests/test_gate.py", "tests/test_slo.py"]
def h(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest().upper()
lines = [
 "# 文件 SHA256（改动前 = _wp9_skip/backup/ 原件；改动后 = 当前工作树）",
]
before = {
 "eval/gate.py": "E558DC19859414DE92C7CC4B68690C4311DC3ED42138F75FC547935F875B3502",
 "tests/test_gate.py": "BCEE236EA080CFA43F87ED44BDCFCAC7925303901DF8EB013F60303C613778C6",
 "tests/test_slo.py": "31D30AD2FBAD2289B56CD1B4B67B483C5D036A7D8311A35E308937CACE097984",
}
for f in files:
    assert h(f"_wp9_skip/backup/{f}") == before[f], f"backup hash mismatch {f}"
    lines.append(f"{f}\n  before {before[f]}\n  after  {h(f)}")
pathlib.Path("_wp9_skip/logs/env-and-hashes.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\n".join(lines))
