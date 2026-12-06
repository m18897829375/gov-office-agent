@echo off
rem Launch the 6017 tunnel for the AutoDL 21641 MoE instance.
rem cmd does the IO redirection so the ssh child never holds the caller's pipe
rem (that is what makes an in-agent invocation look like it hangs).
setlocal
set HERE=%~dp0
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%HERE%start_tunnel_6017.ps1" -SshPort 21641 -LocalPort 6017 > "%HERE%launcher.log" 2>&1
type "%HERE%launcher.log"
endlocal
