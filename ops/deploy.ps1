# Sends the current code to the VPS and restarts Yahoo. Keys and memory on the server are kept.
# Usage: ops\deploy.ps1 root@your-server   (remembered in ops\server.txt for next time)
param([string]$Server)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
$saved = "ops\server.txt"
if ($Server) { Set-Content $saved $Server -Encoding ascii }
elseif (Test-Path $saved) { $Server = (Get-Content $saved -TotalCount 1).Trim() }
else { throw "Which server? Example: ops\deploy.ps1 root@your-server" }
$archive = Join-Path $env:TEMP "yahoo-upload.tgz"
& "$env:SystemRoot\System32\tar.exe" --exclude __pycache__ --exclude server.txt -czf $archive main.py requirements.txt yahoo ops
if ($LASTEXITCODE) { throw "couldn't pack the files" }
scp -q -o BatchMode=yes $archive "${Server}:/root/yahoo-upload.tgz"
if ($LASTEXITCODE) { throw "upload failed" }
Remove-Item $archive
ssh -o BatchMode=yes $Server "tar -xzOf /root/yahoo-upload.tgz ops/install.sh | bash -s -- /root/yahoo-upload.tgz"
if ($LASTEXITCODE) { throw "install failed" }
