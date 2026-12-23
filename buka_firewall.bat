@echo off
title Buka Firewall Smart Chili

rem Minta izin administrator bila belum punya
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

cd /d "%~dp0"
set "HASIL=%~dp0hasil_cek.txt"

echo [1/3] Menghapus aturan yang memblokir Python...
powershell -NoProfile -Command "Get-NetFirewallRule -DisplayName 'python*' -ErrorAction SilentlyContinue | Where-Object { $_.Action -eq 'Block' -and $_.Direction -eq 'Inbound' } | Remove-NetFirewallRule"

echo [2/3] Membuka port 8000 untuk alat di Wi-Fi yang sama...
netsh advfirewall firewall delete rule name="Smart Chili TCP" >nul 2>&1
netsh advfirewall firewall delete rule name="Smart Chili UDP" >nul 2>&1
netsh advfirewall firewall add rule name="Smart Chili TCP" dir=in action=allow protocol=TCP localport=8000 remoteip=localsubnet profile=any
netsh advfirewall firewall add rule name="Smart Chili UDP" dir=in action=allow protocol=UDP localport=8000 remoteip=localsubnet profile=any

echo [3/3] Mengecek jaringan...
> "%HASIL%" (
  echo Waktu: %date% %time%
  echo.
  echo === Jaringan yang tersambung ===
  powershell -NoProfile -Command "Get-NetConnectionProfile | Format-List Name,InterfaceAlias,NetworkCategory"
  echo === IP laptop ===
  ipconfig | findstr /i "adapter IPv4 Gateway"
  echo.
  echo === Server di port 8000 ===
  netstat -ano | findstr ":8000"
  echo.
  echo === Aturan firewall ===
  netsh advfirewall firewall show rule name="Smart Chili TCP"
  netsh advfirewall firewall show rule name="Smart Chili UDP"
  powershell -NoProfile -Command "Get-NetFirewallRule -DisplayName 'python*' -ErrorAction SilentlyContinue | Format-Table DisplayName,Direction,Action,Profile,Enabled -AutoSize"
)
type "%HASIL%"
echo.
echo SELESAI. Hasil pengecekan disimpan di hasil_cek.txt
pause
