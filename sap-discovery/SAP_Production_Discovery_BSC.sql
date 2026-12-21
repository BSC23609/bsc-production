/* =====================================================================
   SAP B1 discovery script for the Production Web App
   Database : BSC_FINAL_2707   (SQL Server)
   Purpose  : READ-ONLY snapshot of how BSC's SAP is set up today, so
              the production web app can be designed against the real
              structure (batches, UDFs, warehouses, bins, the existing
              production add-on tables, posting volumes).
   Safety   : SELECT statements only. Nothing is inserted, updated or
              deleted. READ UNCOMMITTED so it never blocks SAP users.
   How to run: SSMS -> connect -> New Query on BSC_FINAL_2707 -> F5.
              Then right-click each result grid -> "Save Results As"
              (CSV), or run with "Results to File". Send the outputs back.
   ===================================================================== */
USE [BSC_FINAL_2707];
SET NOCOUNT ON;
SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED;

/* 01. Version and decimal settings (BRD asks for 3-decimal quantity) */
SELECT '01_Version' AS Section, @@VERSION AS SqlVersion,
       (SELECT TOP 1 Version FROM CINF) AS SapVersion;
SELECT '01_Decimals' AS Section, QtyDec, PriceDec, SumDec, RateDec, MeasureDec
FROM OADM;

/* 02. Warehouses and bin activation */
SELECT '02_Warehouses' AS Section, W.WhsCode, W.WhsName, W.BinActivat,
       W.Inactive, W.Locked,
       (SELECT COUNT(*) FROM OBIN B WHERE B.WhsCode = W.WhsCode) AS BinCount
FROM OWHS W
ORDER BY W.WhsCode;

/* 03. Item groups with item counts and batch-managed counts */
SELECT '03_ItemGroups' AS Section, G.ItmsGrpCod, G.ItmsGrpNam,
       COUNT(I.ItemCode) AS Items,
       SUM(CASE WHEN I.ManBtchNum = 'Y' THEN 1 ELSE 0 END) AS BatchManaged,
       SUM(CASE WHEN I.ManSerNum  = 'Y' THEN 1 ELSE 0 END) AS SerialManaged,
       SUM(CASE WHEN I.InvntItem  = 'Y' THEN 1 ELSE 0 END) AS InventoryItems
FROM OITB G
LEFT JOIN OITM I ON I.ItmsGrpCod = G.ItmsGrpCod
GROUP BY G.ItmsGrpCod, G.ItmsGrpNam
ORDER BY Items DESC;

/* 04. Valuation method and UoM usage (GI/GR costing depends on this) */
SELECT '04_Valuation' AS Section, I.EvalSystem, I.InvntryUom, I.UgpEntry,
       COUNT(*) AS Items
FROM OITM I
WHERE I.InvntItem = 'Y'
GROUP BY I.EvalSystem, I.InvntryUom, I.UgpEntry
ORDER BY Items DESC;

SELECT '04_UoMGroups' AS Section, UgpEntry, UgpCode, UgpName FROM OUGP;

/* 05. User-defined fields on the tables the app will touch */
SELECT '05_UDFs' AS Section, F.TableID, F.AliasID, F.Descr, F.TypeID,
       F.EditType, F.EditSize, F.RTable AS LinkedTable
FROM CUFD F
WHERE F.TableID IN ('OITM','OBTN','OSRN','OITB','OWHS',
                    'OPDN','PDN1','ORDR','RDR1','ODLN','DLN1','OINV','INV1',
                    'OIGE','IGE1','OIGN','IGN1','OWTQ','WTQ1','OWTR','WTR1',
                    'OWOR','WOR1','OITT','ITT1','ORSC')
ORDER BY F.TableID, F.FieldID;

/* 06. User-defined tables and their row counts
       (this is where the existing production add-on data will be) */
SELECT '06_UDTs' AS Section, U.TableName, U.Descr, U.ObjectType,
       ISNULL(RC.RowCnt, 0) AS RowCnt
FROM OUTB U
LEFT JOIN (
    SELECT T.name AS TblName, SUM(P.row_count) AS RowCnt
    FROM sys.dm_db_partition_stats P
    JOIN sys.tables T ON T.object_id = P.object_id
    WHERE P.index_id IN (0,1)
    GROUP BY T.name
) RC ON RC.TblName = '@' + U.TableName
ORDER BY U.TableName;

/* 07. Registered UDOs (existing production add-on objects) */
SELECT '07_UDOs' AS Section, O.Code, O.Name, O.TableName, O.TYPE,
       O.CanCancel, O.CanClose, O.CanLog
FROM OUDO O
ORDER BY O.Code;

/* 08. Columns of every UDT (structure of the current production module) */
SELECT '08_UDTColumns' AS Section, F.TableID, F.AliasID, F.Descr, F.TypeID,
       F.EditSize
FROM CUFD F
WHERE F.TableID LIKE '@%'
ORDER BY F.TableID, F.FieldID;

/* 09. Batch master sample: how coil number / L / W / T / TC are held today */
SELECT TOP 25 '09_BatchSample' AS Section, B.*
FROM OBTN B
ORDER BY B.AbsEntry DESC;

/* 10. Batch stock by warehouse for batch items (scale of batch picking) */
SELECT '10_BatchStock' AS Section, Q.WhsCode,
       COUNT(*) AS BatchesWithStock,
       CAST(SUM(Q.Quantity) AS DECIMAL(19,3)) AS TotalQty
FROM OBTQ Q
WHERE Q.Quantity > 0
GROUP BY Q.WhsCode
ORDER BY Q.WhsCode;

/* 11. Standard SAP production orders and BOMs in use */
SELECT '11_ProdOrders' AS Section, W.Status, W.Type,
       COUNT(*) AS Orders, MIN(W.PostDate) AS FirstDate, MAX(W.PostDate) AS LastDate
FROM OWOR W
GROUP BY W.Status, W.Type;

SELECT '11_BOMs' AS Section, T.TreeType, COUNT(*) AS BOMs FROM OITT T GROUP BY T.TreeType;

/* 12. Inventory posting volumes, last 12 months
       (GI / GR / transfer requests / transfers the app would create) */
SELECT '12_Volumes' AS Section, X.DocType,
       CONVERT(CHAR(7), X.DocDate, 120) AS YearMonth, COUNT(*) AS Docs
FROM (
    SELECT 'GoodsIssue'      AS DocType, DocDate FROM OIGE
    UNION ALL SELECT 'GoodsReceipt',      DocDate FROM OIGN
    UNION ALL SELECT 'TransferRequest',   DocDate FROM OWTQ
    UNION ALL SELECT 'InventoryTransfer', DocDate FROM OWTR
    UNION ALL SELECT 'GRPO',              DocDate FROM OPDN
) X
WHERE X.DocDate >= DATEADD(MONTH, -12, GETDATE())
GROUP BY X.DocType, CONVERT(CHAR(7), X.DocDate, 120)
ORDER BY X.DocType, YearMonth;

/* 13. How recent GI / GR are linked today (base docs, references, comments) */
SELECT TOP 20 '13_RecentGI' AS Section, H.DocEntry, H.DocNum, H.DocDate,
       H.Ref2, H.Comments, L.ItemCode, L.Quantity, L.WhsCode,
       L.BaseType, L.BaseEntry, L.AcctCode
FROM OIGE H JOIN IGE1 L ON L.DocEntry = H.DocEntry
ORDER BY H.DocEntry DESC;

SELECT TOP 20 '13_RecentGR' AS Section, H.DocEntry, H.DocNum, H.DocDate,
       H.Ref2, H.Comments, L.ItemCode, L.Quantity, L.Price, L.WhsCode,
       L.BaseType, L.BaseEntry, L.AcctCode
FROM OIGN H JOIN IGN1 L ON L.DocEntry = H.DocEntry
ORDER BY H.DocEntry DESC;

/* 14. Sales order lines sample: how pieces / tons / length are captured */
SELECT TOP 20 '14_SOLines' AS Section, L.*
FROM RDR1 L
ORDER BY L.DocEntry DESC, L.LineNum;

/* 15. Resources (BRD Resource Master) and employees (Prepared By) */
SELECT '15_Resources' AS Section, COUNT(*) AS Resources FROM ORSC;
SELECT '15_Employees' AS Section, COUNT(*) AS Employees FROM OHEM;

/* 16. Sample item names per group (item code / naming pattern for L x W x T) */
SELECT '16_ItemSample' AS Section, X.ItmsGrpNam, X.ItemCode, X.ItemName,
       X.InvntryUom, X.ManBtchNum
FROM (
    SELECT G.ItmsGrpNam, I.ItemCode, I.ItemName, I.InvntryUom, I.ManBtchNum,
           ROW_NUMBER() OVER (PARTITION BY I.ItmsGrpCod ORDER BY I.ItemCode) AS rn
    FROM OITM I JOIN OITB G ON G.ItmsGrpCod = I.ItmsGrpCod
    WHERE I.InvntItem = 'Y'
) X
WHERE X.rn <= 5
ORDER BY X.ItmsGrpNam, X.ItemCode;
