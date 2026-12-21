<#
=====================================================================
 SAP B1 discovery for the Production Web App  (READ-ONLY)
 Database : BSC_FINAL_2707  (SQL Server)

 What it does
   Runs 20 SELECT-only queries against the SAP database and saves each
   result as a CSV, plus a run log, then zips the folder. Nothing in
   SAP is inserted, updated or deleted. The connection is opened with
   ApplicationIntent=ReadOnly and READ UNCOMMITTED so it never blocks
   SAP users.

 How to run (on a PC that can reach the SAP SQL Server)
   1. Right-click this file > "Run with PowerShell"
      or in PowerShell:
        powershell -ExecutionPolicy Bypass -File .\SAP_Production_Discovery_BSC.ps1
   2. Server, database and login are read from C:\scripts\config.ini
      (falls back to config.ini next to this script, or pass -ConfigPath).
      If the password is blank in config.ini you are asked for it.
   3. When it finishes, send back the ZIP it creates on your Desktop.
      The log never contains the password.

 Needs: Windows PowerShell 5.1 or later. No extra modules.
=====================================================================
#>

param(
    [string]$ConfigPath = "",
    [string]$OutRoot    = [Environment]::GetFolderPath("Desktop")
)

$ErrorActionPreference = "Stop"

# ---------- Read config.ini ----------
# Reads C:\scripts\config.ini by default (then the script folder) unless -ConfigPath is given.
# Accepts common key names in any section, e.g.
#   [Database]
#   Server   = SAPSERVER\SQL2019
#   Database = BSC_FINAL_2707
#   AuthType = SQL            (SQL or Windows)
#   User     = sap_readonly
#   Password = ********       (leave blank to be asked at run time)
function Read-IniFile([string]$path) {
    $ini = @{}
    foreach ($raw in Get-Content -Path $path -Encoding UTF8) {
        $line = $raw.Trim()
        if ($line -eq "" -or $line.StartsWith(";") -or $line.StartsWith("#")) { continue }
        if ($line -match '^\[.*\]$') { continue }
        $eq = $line.IndexOf("=")
        if ($eq -lt 1) { continue }
        $k = $line.Substring(0, $eq).Trim().ToLower()
        $v = $line.Substring($eq + 1).Trim().Trim('"').Trim("'")
        if (-not $ini.ContainsKey($k)) { $ini[$k] = $v }   # first occurrence wins
    }
    return $ini
}
function Get-IniValue($ini, [string[]]$keys) {
    foreach ($k in $keys) {
        if ($ini.ContainsKey($k.ToLower()) -and -not [string]::IsNullOrWhiteSpace($ini[$k.ToLower()])) {
            return $ini[$k.ToLower()]
        }
    }
    return ""
}

if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    # Default: C:\scripts\config.ini, then config.ini next to this script
    $ConfigPath = "C:\scripts\config.ini"
    if (-not (Test-Path $ConfigPath)) { $ConfigPath = Join-Path $PSScriptRoot "config.ini" }
}
if (-not (Test-Path $ConfigPath)) {
    Write-Host "config.ini not found at: $ConfigPath" -ForegroundColor Red
    Write-Host "Place config.ini next to this script, or run with -ConfigPath <path>."
    Read-Host "Press Enter to close"
    exit 1
}
$ini = Read-IniFile $ConfigPath

$Server   = Get-IniValue $ini @("Server","DBServer","SQLServer","DataSource","Data Source","Host","ServerName")
$Database = Get-IniValue $ini @("Database","DBName","CompanyDB","Company","Initial Catalog","Catalog")
$AuthType = Get-IniValue $ini @("AuthType","Authentication","LoginType","DbServerType_Auth")
$DbUser   = Get-IniValue $ini @("User","UserName","DBUser","DbUserName","SQLUser","UID","User ID")
$DbPass   = Get-IniValue $ini @("Password","Pwd","DBPassword","DbPassword","SQLPassword")

if ([string]::IsNullOrWhiteSpace($Server)) {
    Write-Host "No server name found in config.ini (expected a key like Server=...)." -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}
if ([string]::IsNullOrWhiteSpace($Database)) { $Database = "BSC_FINAL_2707" }

# SQL login if AuthType says so, or if a user name is present and AuthType is blank
$useSqlLogin = ($AuthType -match '(?i)^sql') -or
               ([string]::IsNullOrWhiteSpace($AuthType) -and -not [string]::IsNullOrWhiteSpace($DbUser))

$builder = New-Object System.Data.SqlClient.SqlConnectionStringBuilder
$builder["Data Source"]            = $Server
$builder["Initial Catalog"]        = $Database
$builder["ApplicationIntent"]      = "ReadOnly"
$builder["Application Name"]       = "BSC Production App Discovery (read-only)"
$builder["Connect Timeout"]        = 30
$builder["TrustServerCertificate"] = $true
if (-not $useSqlLogin) { $builder["Integrated Security"] = $true }

$conn = New-Object System.Data.SqlClient.SqlConnection($builder.ConnectionString)
if ($useSqlLogin) {
    if ([string]::IsNullOrWhiteSpace($DbUser)) {
        $DbUser = Read-Host "SQL user name (not found in config.ini)"
    }
    if ([string]::IsNullOrWhiteSpace($DbPass)) {
        $pwd = Read-Host "Password for $DbUser" -AsSecureString
    } else {
        $pwd = ConvertTo-SecureString $DbPass -AsPlainText -Force
        $DbPass = $null
    }
    $pwd.MakeReadOnly()
    $conn.Credential = New-Object System.Data.SqlClient.SqlCredential($DbUser, $pwd)
}

# ---------- Output folder ----------
$stamp  = Get-Date -Format "yyyyMMdd_HHmm"
$outDir = Join-Path $OutRoot "SAP_Discovery_$stamp"
New-Item -ItemType Directory -Path $outDir -Force | Out-Null
$logFile = Join-Path $outDir "00_RunLog.txt"

function Write-Log([string]$msg) {
    $line = "{0}  {1}" -f (Get-Date -Format "HH:mm:ss"), $msg
    Write-Host $line
    Add-Content -Path $logFile -Value $line -Encoding UTF8
}

# ---------- Queries (SELECT only) ----------
$queries = [ordered]@{}

$queries["01a_Version"] = @'
SELECT @@VERSION AS SqlVersion, (SELECT TOP 1 Version FROM CINF) AS SapVersion;
'@

$queries["01b_Decimals"] = @'
SELECT QtyDec, PriceDec, SumDec, RateDec, MeasureDec FROM OADM;
'@

$queries["02_Warehouses"] = @'
SELECT W.WhsCode, W.WhsName, W.BinActivat, W.Inactive, W.Locked,
       (SELECT COUNT(*) FROM OBIN B WHERE B.WhsCode = W.WhsCode) AS BinCount
FROM OWHS W
ORDER BY W.WhsCode;
'@

$queries["03_ItemGroups"] = @'
SELECT G.ItmsGrpCod, G.ItmsGrpNam,
       COUNT(I.ItemCode) AS Items,
       SUM(CASE WHEN I.ManBtchNum = 'Y' THEN 1 ELSE 0 END) AS BatchManaged,
       SUM(CASE WHEN I.ManSerNum  = 'Y' THEN 1 ELSE 0 END) AS SerialManaged,
       SUM(CASE WHEN I.InvntItem  = 'Y' THEN 1 ELSE 0 END) AS InventoryItems
FROM OITB G
LEFT JOIN OITM I ON I.ItmsGrpCod = G.ItmsGrpCod
GROUP BY G.ItmsGrpCod, G.ItmsGrpNam
ORDER BY Items DESC;
'@

$queries["04a_Valuation"] = @'
SELECT I.EvalSystem, I.InvntryUom, I.UgpEntry, COUNT(*) AS Items
FROM OITM I
WHERE I.InvntItem = 'Y'
GROUP BY I.EvalSystem, I.InvntryUom, I.UgpEntry
ORDER BY Items DESC;
'@

$queries["04b_UoMGroups"] = @'
SELECT UgpEntry, UgpCode, UgpName FROM OUGP;
'@

$queries["05_UDFs"] = @'
SELECT F.TableID, F.AliasID, F.Descr, F.TypeID, F.EditType, F.EditSize,
       F.RTable AS LinkedTable
FROM CUFD F
WHERE F.TableID IN ('OITM','OBTN','OSRN','OITB','OWHS',
                    'OPDN','PDN1','ORDR','RDR1','ODLN','DLN1','OINV','INV1',
                    'OIGE','IGE1','OIGN','IGN1','OWTQ','WTQ1','OWTR','WTR1',
                    'OWOR','WOR1','OITT','ITT1','ORSC')
ORDER BY F.TableID, F.FieldID;
'@

$queries["06_UDTs"] = @'
SELECT U.TableName, U.Descr, U.ObjectType, ISNULL(RC.RowCnt, 0) AS RowCnt
FROM OUTB U
LEFT JOIN (
    SELECT T.name AS TblName, SUM(P.row_count) AS RowCnt
    FROM sys.dm_db_partition_stats P
    JOIN sys.tables T ON T.object_id = P.object_id
    WHERE P.index_id IN (0,1)
    GROUP BY T.name
) RC ON RC.TblName = '@' + U.TableName
ORDER BY U.TableName;
'@

$queries["07_UDOs"] = @'
SELECT O.Code, O.Name, O.TableName, O.TYPE, O.CanCancel, O.CanClose, O.CanLog
FROM OUDO O
ORDER BY O.Code;
'@

$queries["08_UDTColumns"] = @'
SELECT F.TableID, F.AliasID, F.Descr, F.TypeID, F.EditSize
FROM CUFD F
WHERE F.TableID LIKE '@%'
ORDER BY F.TableID, F.FieldID;
'@

$queries["09_BatchSample"] = @'
SELECT TOP 25 B.* FROM OBTN B ORDER BY B.AbsEntry DESC;
'@

$queries["10_BatchStock"] = @'
SELECT Q.WhsCode, COUNT(*) AS BatchesWithStock,
       CAST(SUM(Q.Quantity) AS DECIMAL(19,3)) AS TotalQty
FROM OBTQ Q
WHERE Q.Quantity > 0
GROUP BY Q.WhsCode
ORDER BY Q.WhsCode;
'@

$queries["11a_ProdOrders"] = @'
SELECT W.Status, W.Type, COUNT(*) AS Orders,
       MIN(W.PostDate) AS FirstDate, MAX(W.PostDate) AS LastDate
FROM OWOR W
GROUP BY W.Status, W.Type;
'@

$queries["11b_BOMs"] = @'
SELECT T.TreeType, COUNT(*) AS BOMs FROM OITT T GROUP BY T.TreeType;
'@

$queries["12_Volumes"] = @'
SELECT X.DocType, CONVERT(CHAR(7), X.DocDate, 120) AS YearMonth, COUNT(*) AS Docs
FROM (
    SELECT 'GoodsIssue' AS DocType, DocDate FROM OIGE
    UNION ALL SELECT 'GoodsReceipt',      DocDate FROM OIGN
    UNION ALL SELECT 'TransferRequest',   DocDate FROM OWTQ
    UNION ALL SELECT 'InventoryTransfer', DocDate FROM OWTR
    UNION ALL SELECT 'GRPO',              DocDate FROM OPDN
) X
WHERE X.DocDate >= DATEADD(MONTH, -12, GETDATE())
GROUP BY X.DocType, CONVERT(CHAR(7), X.DocDate, 120)
ORDER BY X.DocType, YearMonth;
'@

$queries["13a_RecentGI"] = @'
SELECT TOP 20 H.DocEntry, H.DocNum, H.DocDate, H.Ref2, H.Comments,
       L.ItemCode, L.Quantity, L.WhsCode, L.BaseType, L.BaseEntry, L.AcctCode
FROM OIGE H JOIN IGE1 L ON L.DocEntry = H.DocEntry
ORDER BY H.DocEntry DESC;
'@

$queries["13b_RecentGR"] = @'
SELECT TOP 20 H.DocEntry, H.DocNum, H.DocDate, H.Ref2, H.Comments,
       L.ItemCode, L.Quantity, L.Price, L.WhsCode, L.BaseType, L.BaseEntry, L.AcctCode
FROM OIGN H JOIN IGN1 L ON L.DocEntry = H.DocEntry
ORDER BY H.DocEntry DESC;
'@

$queries["14_SOLines"] = @'
SELECT TOP 20 L.* FROM RDR1 L ORDER BY L.DocEntry DESC, L.LineNum;
'@

$queries["15_Counts"] = @'
SELECT (SELECT COUNT(*) FROM ORSC) AS Resources,
       (SELECT COUNT(*) FROM OHEM) AS Employees;
'@

$queries["16_ItemSample"] = @'
SELECT X.ItmsGrpNam, X.ItemCode, X.ItemName, X.InvntryUom, X.ManBtchNum
FROM (
    SELECT G.ItmsGrpNam, I.ItemCode, I.ItemName, I.InvntryUom, I.ManBtchNum,
           ROW_NUMBER() OVER (PARTITION BY I.ItmsGrpCod ORDER BY I.ItemCode) AS rn
    FROM OITM I JOIN OITB G ON G.ItmsGrpCod = I.ItmsGrpCod
    WHERE I.InvntItem = 'Y'
) X
WHERE X.rn <= 5
ORDER BY X.ItmsGrpNam, X.ItemCode;
'@

# ---------- Safety check: refuse anything that is not a SELECT ----------
$blocked = '(?i)\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|EXEC|EXECUTE|GRANT|REVOKE)\b'
foreach ($k in $queries.Keys) {
    if ($queries[$k] -match $blocked) { throw "Query $k contains a write keyword. Aborting." }
}

# ---------- Run ----------
Write-Log "Config=$ConfigPath"
Write-Log "Server=$Server  Database=$Database  Login=$(if ($useSqlLogin) {'SQL (' + $DbUser + ')'} else {'Windows'})"
try {
    $conn.Open()
    Write-Log "Connected."
} catch {
    Write-Log "CONNECTION FAILED: $($_.Exception.Message)"
    Write-Host "`nCould not connect. Check the server name, login and that this PC can reach SQL Server." -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

# Session-level read-only behaviour
$pre = $conn.CreateCommand()
$pre.CommandText = "SET NOCOUNT ON; SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED;"
[void]$pre.ExecuteNonQuery()

$ok = 0; $failed = 0
foreach ($name in $queries.Keys) {
    $csv = Join-Path $outDir "$name.csv"
    try {
        $cmd = $conn.CreateCommand()
        $cmd.CommandText    = $queries[$name]
        $cmd.CommandTimeout = 300
        $adapter = New-Object System.Data.SqlClient.SqlDataAdapter($cmd)
        $dt = New-Object System.Data.DataTable
        [void]$adapter.Fill($dt)

        if ($dt.Rows.Count -gt 0) {
            $dt | Select-Object * -ExcludeProperty RowError, RowState, Table, ItemArray, HasErrors |
                Export-Csv -Path $csv -NoTypeInformation -Encoding UTF8
        } else {
            # keep the header so an empty result is still visible
            ($dt.Columns | ForEach-Object { '"' + $_.ColumnName + '"' }) -join "," |
                Set-Content -Path $csv -Encoding UTF8
        }
        Write-Log ("OK    {0,-16} rows={1}" -f $name, $dt.Rows.Count)
        $ok++
    } catch {
        Write-Log ("FAIL  {0,-16} {1}" -f $name, $_.Exception.Message)
        $failed++
    }
}
$conn.Close()

# ---------- Zip ----------
$zip = "$outDir.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path (Join-Path $outDir "*") -DestinationPath $zip
Write-Log "Done. $ok succeeded, $failed failed."
Write-Host "`nResults folder : $outDir" -ForegroundColor Green
Write-Host "ZIP to send    : $zip"     -ForegroundColor Green
Read-Host "`nPress Enter to close"
