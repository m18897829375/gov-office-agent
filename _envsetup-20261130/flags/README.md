# flags/ - per-run snapshots of workspace/tasks/a4_*.txt

Empty because run_a3.ps1 (which calls prep_lab_flags.ps1 -Mode apply) was not run.
The 9 shared flag files were verified pristine at snapshot time: md5 identical to
_envsetup-20261129/flags/originals for 9/9 files, so nothing was left dirty.
prep_lab_flags.ps1 -Mode apply will create flags/originals (first run) and flags/applied/<tag>/.