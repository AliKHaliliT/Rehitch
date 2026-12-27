# Install the standalone rehitch program for this user on Windows, or bring it up to date.
#
#   irm https://github.com/AliKHaliliT/Rehitch/releases/latest/download/install.ps1 | iex
#
# REHITCH_INSTALL_DIR     folder the program goes into         (default: %LOCALAPPDATA%\Programs\rehitch)
# REHITCH_DOWNLOAD_URL    address of the release files         (default: the latest release)
# REHITCH_NO_MODIFY_PATH  set to 1 to leave your PATH as it is

function Install-Rehitch {
    $ErrorActionPreference = 'Stop'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $source = if ($env:REHITCH_DOWNLOAD_URL) { $env:REHITCH_DOWNLOAD_URL } else { 'https://github.com/AliKHaliliT/Rehitch/releases/latest/download' }
    $target = if ($env:REHITCH_INSTALL_DIR) { $env:REHITCH_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\rehitch' }
    # Windows on ARM runs the x64 program.
    if (-not [Environment]::Is64BitOperatingSystem) { throw 'rehitch was not installed: it needs a 64-bit Windows.' }
    $archive = 'rehitch-windows-x64.zip'
    if ((Test-Path -LiteralPath $target) -and -not (Test-Path -LiteralPath (Join-Path $target 'rehitch.exe'))) {
        throw "rehitch was not installed: $target exists and holds something else."
    }

    $parent = Split-Path -Parent $target
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    # On the same disk as the target, so that the last step is a rename.
    $work = Join-Path $parent ('.rehitch-install-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $work | Out-Null
    try {
        Write-Host "Downloading $archive"
        $client = New-Object Net.WebClient
        foreach ($name in $archive, 'SHA256SUMS.txt') { $client.DownloadFile("$source/$name", (Join-Path $work $name)) }
        $line = Get-Content -LiteralPath (Join-Path $work 'SHA256SUMS.txt') | Where-Object { $_ -match "^([0-9a-f]{64}) [ *]$([regex]::Escape($archive))$" }
        if (-not $line) { throw "rehitch was not installed: the release names no checksum for $archive." }
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $work $archive)).Hash
        if ($actual -ne ([string]$line).Substring(0, 64)) { throw "rehitch was not installed: $archive is damaged. Its checksum does not match." }

        Expand-Archive -LiteralPath (Join-Path $work $archive) -DestinationPath $work
        $version = & (Join-Path $work 'rehitch\rehitch.exe') --version
        if ($LASTEXITCODE -ne 0) { throw 'rehitch was not installed: the program does not start on this system.' }
        $previous = Join-Path $work 'previous'
        if (Test-Path -LiteralPath $target) {
            try { Move-Item -LiteralPath $target -Destination $previous }
            catch { throw 'rehitch was not updated: it is running. Close it and try again.' }
        }
        try { Move-Item -LiteralPath (Join-Path $work 'rehitch') -Destination $target }
        catch {
            if (Test-Path -LiteralPath $previous) { Move-Item -LiteralPath $previous -Destination $target }
            throw
        }
        Write-Host "Installed $version in $target"
    }
    finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }

    if ($env:REHITCH_NO_MODIFY_PATH -eq '1') { return }
    # Read without expanding, because other entries can hold variables that have to stay variables.
    $settings = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
    try {
        $path = [string]$settings.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        if (($path -split ';') -notcontains $target) {
            $settings.SetValue('Path', (@($path.TrimEnd(';'), $target) | Where-Object { $_ }) -join ';', [Microsoft.Win32.RegistryValueKind]::ExpandString)
            # Setting any variable tells the other programs to read the new PATH.
            [Environment]::SetEnvironmentVariable('REHITCH_PATH_ADDED', $null, 'User')
            Write-Host 'Added it to your PATH. Programs that are already open see it after a restart.'
        }
    }
    finally { $settings.Dispose() }
    if (($env:Path -split ';') -notcontains $target) { $env:Path = "$env:Path;$target" }
    Write-Host 'Run: rehitch providers'
}

Install-Rehitch
