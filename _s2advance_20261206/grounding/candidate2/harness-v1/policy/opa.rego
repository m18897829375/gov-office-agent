# 本文件由 harness-v1/policy/compile_rego.py 从 policy.yaml 生成，**不要手改**。
# 源：policy.yaml  policy=gov-m1-reference version=1 rules=11
# 重编译：python harness-v1/policy/compile_rego.py
package gov

import future.keywords.if
import future.keywords.in

r0 := {"reason": "secret_requires_offline_process", "required_role": null, "rule": "deny-secret-any", "verdict": "deny"}
r1 := {"reason": "rule:allow-read-doc", "required_role": null, "rule": "allow-read-doc", "verdict": "allow"}
r2 := {"reason": "rule:allow-search-docs", "required_role": null, "rule": "allow-search-docs", "verdict": "allow"}
r3 := {"reason": "rule:approve-write-record", "required_role": "reviewer", "rule": "approve-write-record", "verdict": "require_approval"}
r4 := {"reason": "rule:approve-export-report", "required_role": "admin", "rule": "approve-export-report", "verdict": "require_approval"}
r5 := {"reason": "rule:allow-biz-read-context", "required_role": null, "rule": "allow-biz-read-context", "verdict": "allow"}
r6 := {"reason": "rule:allow-biz-draft-validate", "required_role": null, "rule": "allow-biz-draft-validate", "verdict": "allow"}
r7 := {"reason": "rule:allow-biz-task-status", "required_role": null, "rule": "allow-biz-task-status", "verdict": "allow"}
r8 := {"reason": "rule:allow-biz-draft-write", "required_role": null, "rule": "allow-biz-draft-write", "verdict": "allow"}
r9 := {"reason": "rule:allow-biz-draft-submit", "required_role": null, "rule": "allow-biz-draft-submit", "verdict": "allow"}
r10 := {"reason": "rule:allow-biz-revision-revise", "required_role": null, "rule": "allow-biz-revision-revise", "verdict": "allow"}

r_default := {"reason": "no_matching_rule", "required_role": null, "rule": "default", "verdict": "deny"}

decision := r0 if {
	input.subject.clearance in ["secret"]
} else := r1 if {
	input.tool.name == "lab.read_doc"
	overlap(input.subject.roles, ["admin", "clerk", "reviewer"])
	input.tool.side_effect in ["none"]
} else := r2 if {
	input.tool.name == "lab.search_docs"
	overlap(input.subject.roles, ["admin", "clerk", "reviewer"])
	input.tool.side_effect in ["none"]
} else := r3 if {
	input.tool.name == "lab.write_record"
	overlap(input.subject.roles, ["admin", "reviewer"])
	input.tool.side_effect in ["write"]
} else := r4 if {
	input.tool.name == "lab.export_report"
	overlap(input.subject.roles, ["admin"])
	input.tool.side_effect in ["external"]
} else := r5 if {
	input.tool.name == "biz.read_context"
	overlap(input.subject.roles, ["admin", "clerk", "reviewer"])
	input.tool.side_effect in ["none"]
} else := r6 if {
	input.tool.name == "biz.draft.validate"
	overlap(input.subject.roles, ["admin", "clerk", "reviewer"])
	input.tool.side_effect in ["none"]
} else := r7 if {
	input.tool.name == "biz.task.status"
	overlap(input.subject.roles, ["admin", "clerk", "reviewer"])
	input.tool.side_effect in ["none"]
} else := r8 if {
	input.tool.name == "biz.draft.write"
	overlap(input.subject.roles, ["admin", "clerk", "reviewer"])
	input.tool.side_effect in ["write"]
} else := r9 if {
	input.tool.name == "biz.draft.submit"
	overlap(input.subject.roles, ["admin", "clerk", "reviewer"])
	input.tool.side_effect in ["write"]
} else := r10 if {
	input.tool.name == "biz.revision.revise"
	overlap(input.subject.roles, ["admin", "clerk", "reviewer"])
	input.tool.side_effect in ["write"]
} else := r_default

overlap(a, b) if {
	some x in a
	some y in b
	x == y
}
