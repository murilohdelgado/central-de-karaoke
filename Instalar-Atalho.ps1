$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path $desktop 'Central de Karaoke.lnk'))
$link.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$link.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $PSScriptRoot 'Iniciar-Karaoke.ps1') + '"'
$link.WorkingDirectory = $PSScriptRoot
$link.Description = 'Abrir Central de Karaoke'
$link.Save()
Write-Host 'Atalho criado na area de trabalho.'
