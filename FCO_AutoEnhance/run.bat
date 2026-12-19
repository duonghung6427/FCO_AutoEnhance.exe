@echo off
rem FCO Auto Enhance - launcher. EXE da co manifest "requireAdministrator" nen Windows se hoi UAC.
setlocal
cd /d "%~dp0"
if not exist "FCO_AutoEnhance.exe" (
    echo [FCO Auto Enhance] Khong tim thay FCO_AutoEnhance.exe trong thu muc nay.
    echo Hay giai nen DAY DU file zip truoc khi chay.
    pause
    exit /b 1
)
start "" "FCO_AutoEnhance.exe"
endlocal
