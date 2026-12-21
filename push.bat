@echo off
REM BSC Production - push this folder to GitHub (BSC23609/bsc-production). Vercel deploys it automatically.
cd /d "%~dp0"
git config --global --add safe.directory "*"
if not exist .git (
  git init -b main
  git remote add origin https://github.com/BSC23609/bsc-production.git
)
git add -A
git commit -m "BSC Production update %date% %time%"
git push -u origin main
echo.
echo Done. Vercel builds the new version in about a minute.
pause
