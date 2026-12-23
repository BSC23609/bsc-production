/* BSC Production app - one-time SQL Server setup. Run in SSMS as sa (once).
   1. Creates the app's own database BSC_PRODUCTION and its owner login.
   2. Creates a READ-ONLY login on the SAP company databases BSC_FINAL and TestBSC_211226 (if it exists).
   Replace both passwords before running. Nothing in BSC_FINAL is changed. */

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

USE BSC_FINAL;
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'prodapp_reader')
    CREATE USER prodapp_reader FOR LOGIN prodapp_reader;
ALTER ROLE db_datareader ADD MEMBER prodapp_reader;
DENY INSERT, UPDATE, DELETE, ALTER, EXECUTE TO prodapp_reader;
GO

/* Test company (restore of BSC_FINAL). Skipped if TestBSC_211226 does not exist yet. */
IF DB_ID('TestBSC_211226') IS NOT NULL
    EXEC('USE TestBSC_211226;
          IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = ''prodapp_reader'')
              CREATE USER prodapp_reader FOR LOGIN prodapp_reader;
          ALTER ROLE db_datareader ADD MEMBER prodapp_reader;
          DENY INSERT, UPDATE, DELETE, ALTER, EXECUTE TO prodapp_reader;');
GO
