@echo off
cd /d "%~dp0"
set /p T=Enter reminder time in 24-hour format (example 21:00): 
schtasks /create /tn "SpendSmartReminder" /tr "python \"%~dp0reminder.py\"" /sc daily /st %T% /f
echo.
echo Done. A daily reminder is set for %T%.
pause
