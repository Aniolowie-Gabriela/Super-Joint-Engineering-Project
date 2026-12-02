@echo off
setlocal
set "ATLAS_EU4_PYTHON=%LOCALAPPDATA%\AtlasEU4\tongs-mcp\Scripts\python.exe"
for %%P in ("%~dp0..") do set "LUNA_PROJECT=%%~fP"
set "ATLAS_EU4_ADVISOR_SERVER=%LUNA_PROJECT%\sources\eu4\advisor\server.py"
set "LUNA_PACKAGE=%LUNA_PROJECT%\..\outputs\luna\2.0.0-preview.6"

if not exist "%ATLAS_EU4_PYTHON%" (
    echo Brakuje Pythona z Tongs MCP: "%ATLAS_EU4_PYTHON%"
    exit /b 1
)
if not exist "%ATLAS_EU4_ADVISOR_SERVER%" (
    echo Brakuje serwera MCP w projekcie: "%ATLAS_EU4_ADVISOR_SERVER%"
    exit /b 1
)
if not exist "%LUNA_PACKAGE%\Atlas-Polska.exe" (
    echo Brakuje rozpakowanej Luny: "%LUNA_PACKAGE%"
    exit /b 1
)
start "" /D "%LUNA_PACKAGE%" "%LUNA_PACKAGE%\Atlas-Polska.exe"
