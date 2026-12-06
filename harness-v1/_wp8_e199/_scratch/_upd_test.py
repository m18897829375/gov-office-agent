from pathlib import Path
p = Path("_wp8_e199/test_output_channel_offline.py")
s = p.read_text(encoding="utf-8")
s = s.replace('''    structured = json.loads(data["mock"]["answer"])
    output = validators.validate_s1(
        dict(data["input"]), structured, model_raw="", request_id="offline-s1"
    )
    content = output["answer_md"]
    assert content.startswith("#"), content[:40]''', '''    structured = json.loads(data["mock"]["answer"])  # 模型真实形态：无 validation
    content = validators.business_markdown("S1", dict(data["input"]), structured)
    assert content.startswith("#"), content[:40]''')
s = s.replace('''        revision=1,
        assemble=True,
        output=output,
        _dsh={"session_id": "off-s1", "call_id": "task:r1"},''', '''        revision=1,
        assemble=True,
        output=structured,
        _dsh={"session_id": "off-s1", "call_id": "task:r1"},''')
s = s.replace('''        new_revision=2,
        assemble=True,
        output=output,
        _dsh={"session_id": "off-s1", "call_id": "task:r2"},''', '''        new_revision=2,
        assemble=True,
        output=structured,
        _dsh={"session_id": "off-s1", "call_id": "task:r2"},''')
p.write_text(s, encoding="utf-8", newline="\n")
print("updated")
