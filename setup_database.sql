/* BSC Production app - one-time SQL Server setup for TESTING on TestBSC_211226.
   Run in SSMS as sa (or a sysadmin login), once.
   1. Creates the app's own database BSC_PRODUCTION and its owner login (prodapp_owner).
   2. Creates a READ-ONLY login (prodapp_reader) on the SAP test company TestBSC_211226 only.
   The live company BSC_FINAL is NOT touched. Nothing inside TestBSC_211226 is changed either:
   the app posts to SAP only through the Service Layer.
   Replace both passwords below before running. */

USE master;
IF DB_ID('BSC_PRODUCTION') IS NULL CREATE DATABASE BSC_PRODUCTION;
GO
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'prodapp_owner')
    CREATE LOGIN prodapp_owner WITH PASSWORD = 'Change-Me-Owner-1!', CHECK_POLICY = ON;
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'prodapp_reader')
    CREATE LOGIN prodapp_reader WITH PASSWORD = 'Change-Me-Reader-1!', CHECK_POLICY = ON;
GO

USE BSC_PRODUCTION;
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'prodapp_owner')
    CREATE USER prodapp_owner FOR LOGIN prodapp_owner;
ALTER ROLE db_owner ADD MEMBER prodapp_owner;
GO

USE TestBSC_211226;
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'prodapp_reader')
    CREATE USER prodapp_reader FOR LOGIN prodapp_reader;
ALTER ROLE db_datareader ADD MEMBER prodapp_reader;
DENY INSERT, UPDATE, DELETE, ALTER, EXECUTE TO prodapp_reader;
GO

SELECT 'Done: BSC_PRODUCTION ready, prodapp_reader can read TestBSC_211226 only' AS result;
