@echo off
rem Chay tu kiem tra va hien ket qua (bao cao ghi o logs\selftest_report.txt)
setlocal
cd /d "%~dp0"
start /wait "" "FCO_AutoEnhance.exe" --selftest
echo Ma thoat: %ERRORLEVEL%  (0 = dat)
if exist "logs\selftest_report.txt" type "logs\selftest_report.txt"
pause
endlocal
