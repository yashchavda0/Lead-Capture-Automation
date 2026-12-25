# Exit code 1 if a bot for this IndiaMART account already runs, else 0.
# A bot started without --account is the "main" account.
param([string]$Account = "main")
$procs = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" |
    Where-Object { $_.CommandLine -match 'main\.py' }
foreach ($p in $procs) {
    $acct = "main"
    if ($p.CommandLine -match '--account[\s=]+"?([A-Za-z0-9_-]+)') { $acct = $Matches[1] }
    if ($acct -ieq $Account) { exit 1 }
}
exit 0
