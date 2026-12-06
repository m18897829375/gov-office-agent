$ErrorActionPreference='Stop'
Push-Location (Join-Path $PSScriptRoot 'candidate2/harness-v1')
try {
    $env:PYTHONDONTWRITEBYTECODE='1'
    $env:PYTHONPATH="$pwd;$pwd/src;$pwd/tests"
    [Environment]::SetEnvironmentVariable('HYPOTHESIS_STORAGE_DIRECTORY', (Join-Path $PSScriptRoot 'v2-evidence/hypothesis-cache'))
    python -m pytest -p no:cacheprovider -q ../../test_routes.py tests/test_s2_grounded_revision.py::test_both_routes_block_and_allow_edit tests/test_review_flow.py::test_self_review_is_denied_and_audited tests/test_review_flow.py::test_happy_path_submit_approve_finalize tests/test_review_flow.py::test_audit_chain_detects_tamper tests/test_business_mcp.py::test_idempotent_replay_is_one_write_one_business_one_dedup_trajectory --junitxml=../../v2-evidence/routes.xml
    if($LASTEXITCODE){throw "pytest $LASTEXITCODE"}
} finally { Pop-Location }


