# Discover current Windows Weixin installations, including custom install directories.
$paths = @(
    Get-Process -Name Weixin -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }
    foreach ($key in @('HKCU:\Software\Tencent\Weixin', 'HKLM:\Software\Tencent\Weixin',
                        'HKLM:\Software\WOW6432Node\Tencent\Weixin')) {
        $dir = Get-ItemPropertyValue -LiteralPath $key -Name InstallPath -ErrorAction SilentlyContinue
        if ($dir) { Join-Path $dir 'Weixin.exe' }
    }
    foreach ($dir in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA)) {
        if ($dir) { Join-Path $dir 'Tencent\Weixin\Weixin.exe' }
    }
)
$candidates = foreach ($path in ($paths | Where-Object { $_ } | Select-Object -Unique)) {
    $file = Get-Item -LiteralPath $path -ErrorAction SilentlyContinue
    if ($file -and $file.Name -ieq 'Weixin.exe') {
        $v = $file.VersionInfo
        if ($v.FileMajorPart -ge 4) {
            [pscustomobject]@{
                Path = $file.FullName
                Version = [version]::new($v.FileMajorPart,$v.FileMinorPart,$v.FileBuildPart,$v.FilePrivatePart)
            }
        }
    }
}
$best = $candidates | Sort-Object Version -Descending | Select-Object -First 1
if ($best) {
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    [Console]::WriteLine($best.Path)
}
