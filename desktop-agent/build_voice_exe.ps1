#requires -Version 5.1
# Compatibility wrapper: the voice assistant is now packaged with PyInstaller
# (onedir, bytecode).  The slow Nuitka voice build was retired; see
# build_voice_exe.py for details and arguments.
$ErrorActionPreference = 'Stop'
$py = Join-Path $PSScriptRoot '..\src-python\.venv\Scripts\python.exe'
& $py (Join-Path $PSScriptRoot 'build_voice_exe.py') @args
exit $LASTEXITCODE
