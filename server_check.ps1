# BSC Production - server check (READ-ONLY: changes nothing, shows no passwords)
# Run on the SAP server in PowerShell:  powershell -ExecutionPolicy Bypass -File .\server_check.ps1
# It writes server_check.txt on the Desktop. Send that file back.
$out = Join-Path ([Environment]::GetFolderPath("Desktop")) "server_check.txt"
function W($t) { $t | Out-File -FilePath $out -Append -Encoding utf8 }
"BSC Production server check  $(Get-Date)" | Out-File $out -Encoding utf8

W "`n== Windows =="
W ((Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, CSName | Format-List | Out-String).Trim())
W ((Get-PSDrive -PSProvider FileSystem | Select-Object Name, @{n='FreeGB';e={[math]::Round($_.Free/1GB)}}, @{n='UsedGB';e={[math]::Round($_.Used/1GB)}} | Format-Table | Out-String).Trim())

W "`n== Python =="
foreach ($c in "py -3", "python") { try { W ("$c : " + (& cmd /c "$c --version 2>&1")) } catch { W "$c : not found" } }

W "`n== Folders =="
foreach ($p in "C:\BSC Apps", "C:\BSC Apps\bsc-production", "C:\scripts", "D:\BSC Apps") { W ("$p : " + (Test-Path $p)) }

W "`n== SAP / SQL services =="
W ((Get-Service | Where-Object { $_.DisplayName -match "SQL|SAP|Business One|B1|Service Layer|cloudflare" } |
    Select-Object Status, Name, DisplayName | Format-Table -AutoSize | Out-String -Width 200).Trim())

W "`n== Listening ports (1433 SQL, 30000 License, 40000 SLD, 50000/50001 Service Layer, 8077 app) =="
W ((Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in 1433,30000,30002,40000,40020,50000,50001,8077 } |
    Select-Object LocalAddress, LocalPort, OwningProcess | Sort-Object LocalPort | Format-Table | Out-String).Trim())

W "`n== Service Layer answer =="
foreach ($u in "https://localhost:50000/b1s/v1/", "https://localhost:50000/b1s/v2/", "http://localhost:50001/b1s/v1/") {
  try {
    [System.Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }
    $r = Invoke-WebRequest -Uri $u -UseBasicParsing -TimeoutSec 8
    W "$u -> HTTP $($r.StatusCode)"
  } catch {
    $code = $_.Exception.Response.StatusCode.value__
    if ($code) { W "$u -> HTTP $code (answers: Service Layer is there)" } else { W "$u -> no answer ($($_.Exception.Message))" }
  }
}

W "`n== SQL Server: version and databases (Windows login) =="
$q = @"
SET NOCOUNT ON;
SELECT @@SERVERNAME AS server_name, SERVERPROPERTY('Edition') AS edition, SERVERPROPERTY('ProductVersion') AS version;
SELECT name, state_desc, create_date FROM sys.databases ORDER BY name;
SELECT name, type_desc, is_disabled FROM sys.server_principals WHERE name LIKE 'prodapp%';
"@
try {
  if (Get-Command sqlcmd -ErrorAction SilentlyContinue) { W (sqlcmd -S localhost -E -W -s " | " -Q $q 2>&1 | Out-String) }
  else { W "sqlcmd not found" }
} catch { W "SQL query failed: $($_.Exception.Message)" }

W "`n== SAP company databases (CINF) =="
$q2 = @"
SET NOCOUNT ON;
DECLARE @s nvarchar(max) = N'';
SELECT @s = @s + N'SELECT ''' + name + N''' AS db, CompnyName, Version FROM [' + name + N'].dbo.CINF UNION ALL '
FROM sys.databases WHERE name NOT IN ('master','tempdb','model','msdb') AND OBJECT_ID(QUOTENAME(name) + '.dbo.CINF') IS NOT NULL;
IF LEN(@s) > 0 BEGIN SET @s = LEFT(@s, LEN(@s) - 10); EXEC(@s); END
"@
try { if (Get-Command sqlcmd -ErrorAction SilentlyContinue) { W (sqlcmd -S localhost -E -W -s " | " -Q $q2 2>&1 | Out-String) } } catch { W "CINF query failed" }

W "`n== SAP users like PRODAPP (BSC_FINAL / BSC_TEST) =="
foreach ($db in "BSC_FINAL", "BSC_TEST") {
  try { if (Get-Command sqlcmd -ErrorAction SilentlyContinue) {
    W "$db :"; W (sqlcmd -S localhost -E -W -d $db -Q "SET NOCOUNT ON; SELECT USER_CODE, U_NAME, Locked FROM OUSR WHERE USER_CODE LIKE 'PROD%'" 2>&1 | Out-String) } } catch { W "$db : query failed" }
}
W "`nDone."
Write-Host "Saved: $out" -ForegroundColor Green
