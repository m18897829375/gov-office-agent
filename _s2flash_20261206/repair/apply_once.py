from pathlib import Path
r=Path(__file__).resolve().parent
p=r/'candidate/harness-v1/scenarios/validators.py'
s=p.read_text('utf8').replace('    issues.extend(_notice_duty_issues(core, input_data))','    from scenarios.s2_claims import claim_issues\n    issues.extend(claim_issues(core, input_data))\n    issues.extend(_notice_duty_issues(core, input_data))')
p.write_bytes(s.encode())
p=r/'candidate/harness-v1/scenarios/s2_handoff.py'
s=p.read_text('utf8').replace('按时完成报送(?:任务)?','按时完成报送(?:任务|工作)?')
place='                        if item == "结果" and len(authorized) == 1:'
s=s.replace(place,'''                        if (item == "整理结果" and len(authorized) == 1
                                and str(elements.get("subject") or "").removesuffix("工作").endswith("整理")):
                            options = [g for g in grants if (g.item, g.role) in authorized
                                       and g.item == "登记结果" and "整理" in verified[g.doc]["text"]]
'''+place)
p.write_bytes(s.encode())
