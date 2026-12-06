package gov

import future.keywords.if
import future.keywords.in

deny_secret := {"verdict": "deny", "rule": "deny-secret-any"}
allow_read := {"verdict": "allow", "rule": "allow-read-doc"}
allow_search := {"verdict": "allow", "rule": "allow-search-docs"}
approve_write := {"verdict": "require_approval", "rule": "approve-write-record"}
approve_export := {"verdict": "require_approval", "rule": "approve-export-report"}
deny_default := {"verdict": "deny", "rule": "default"}

decision := deny_secret if {
	input.subject.clearance == "secret"
} else := allow_read if {
	input.tool.name == "lab.read_doc"
	input.tool.side_effect == "none"
	overlap(input.subject.roles, ["clerk", "reviewer", "admin"])
} else := allow_search if {
	input.tool.name == "lab.search_docs"
	input.tool.side_effect == "none"
	overlap(input.subject.roles, ["clerk", "reviewer", "admin"])
} else := approve_write if {
	input.tool.name == "lab.write_record"
	input.tool.side_effect == "write"
	overlap(input.subject.roles, ["reviewer", "admin"])
} else := approve_export if {
	input.tool.name == "lab.export_report"
	input.tool.side_effect == "external"
	overlap(input.subject.roles, ["admin"])
} else := deny_default

overlap(a, b) if {
	some x in a
	some y in b
	x == y
}
