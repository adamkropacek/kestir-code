[CmdletBinding()]
param([string]$Cache, [string]$Output, [switch]$Verify)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
if (-not $Cache) { $Cache = Join-Path $root '.build\windows-cache' }
if (-not $Output) { $Output = Join-Path $root '.build\release' }
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = 'SilentlyContinue'
function Get-Dependency($name, $url, $hash) {
    $file = Join-Path $Cache $name
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $file
    }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $hash) {
        throw "Unexpected SHA256 for $name"
    }
    return $file
}
function Expand-Dependency($archive, $destination) {
    [void][IO.Directory]::CreateDirectory($destination)
    & "$env:SystemRoot\System32\tar.exe" -xf $archive -C $destination
    if ($LASTEXITCODE) { throw 'Could not extract dependency' }
}
if (-not [Environment]::Is64BitOperatingSystem) { throw 'Windows x64 is required' }
$compiler = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
[void][IO.Directory]::CreateDirectory($Cache)
[void][IO.Directory]::CreateDirectory($Output)
$base = Join-Path $root ('.build\win-' + [Guid]::NewGuid().ToString('N').Substring(0,8))
$bundle = Join-Path $base 'KESTIR CODE'
$code = Join-Path $bundle 'app'
$sdk = Join-Path $base 'sdk'
[void][IO.Directory]::CreateDirectory("$code\windows")
[void][IO.Directory]::CreateDirectory("$code\macos")
$python = Get-Dependency 'python.zip' 'https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip' '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'
$webview = Get-Dependency 'webview.zip' 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4402.50/microsoft.web.webview2.1.0.4402.50.nupkg' 'ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b'
Expand-Dependency $python "$bundle\python"
Expand-Dependency $webview $sdk
Copy-Item -LiteralPath "$sdk\runtimes\win-x64\native\WebView2Loader.dll" -Destination $bundle
Copy-Item -LiteralPath "$sdk\LICENSE.txt" -Destination "$bundle\WebView2-LICENSE.txt"
Copy-Item -LiteralPath "$sdk\NOTICE.txt" -Destination "$bundle\WebView2-NOTICE.txt"
foreach ($id in 'Core','WinForms') {
    Copy-Item -LiteralPath "$sdk\lib\net462\Microsoft.Web.WebView2.$id.dll" -Destination $bundle
}
$files = @('brand.png','brand@2x.png','favicon.ico','THIRD_PARTY_NOTICES.txt','index.html',
           'controls.js','extras.js','starter.js','accounts.js','accounts.py','account_keys.py','model_api.py','ollama_local.py','insights.js','overview.js','markdown.js','viewer.js','permission.js','queue.js','schedules.js',
           'outputs.py','output_formats.py','output_preview.py',
           'core.py','completion.py','result_checks.py','run_history.py','run_record.py','ecosystem.py','providers.py','provider_setup.py','live_run.py','win_provider.py','pc.py','server_host.py','server_worker.py','machines.py','machine_local.py','machines.js',
           'extensions.py','events.py','import_history.py','loops.py','schedules.py','sources.py','workspace.py')
foreach ($name in $files) { Copy-Item -LiteralPath "$root\$name" -Destination $code }
foreach ($name in '__init__.py','desktop.py','documents.py','files.py','storage.py','update.py','usage.py') {
    Copy-Item -LiteralPath "$PSScriptRoot\$name" -Destination "$code\windows"
}
# Shared GitSource, loaded by windows\update.py from this exact file.
Copy-Item -LiteralPath "$root\macos\update.py" -Destination "$code\macos"
# Only a hash of the sources goes into the archive. A checkout is linked locally by install.ps1 -Source.
$sourceHash = & "$bundle\python\python.exe" -I -B -X utf8 "$code\windows\update.py" --fingerprint $root
if ($LASTEXITCODE -or "$sourceHash" -notmatch '^[0-9a-f]{64}$') { throw 'Could not fingerprint sources' }
[IO.File]::WriteAllText("$code\windows\source.hash", "$sourceHash")
$info = Get-Content -LiteralPath "$root\macos\Info.plist" -Raw
$version = [regex]::Match($info, '<key>CFBundleShortVersionString</key>\s*<string>([0-9.]+)</string>').Groups[1].Value
if (-not $version) { throw 'Missing version' }
$versionText = '[assembly: System.Reflection.AssemblyVersion("' + $version + '.0")][assembly: System.Reflection.AssemblyProduct("KESTIR CODE")][assembly: System.Reflection.AssemblyTitle("KESTIR CODE")]'
[IO.File]::WriteAllText("$base\Version.cs", $versionText)
$exe = Join-Path $bundle 'KESTIR CODE.exe'
& $compiler /nologo /target:winexe /platform:x64 /optimize+ /utf8output /codepage:65001 "/out:$exe" "/win32icon:$root\favicon.ico" "/win32manifest:$PSScriptRoot\app.manifest" /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll "/r:$bundle\Microsoft.Web.WebView2.Core.dll" "/r:$bundle\Microsoft.Web.WebView2.WinForms.dll" "$PSScriptRoot\KestirLocal.cs" "$base\Version.cs"
if ($LASTEXITCODE) { throw 'Desktop compilation failed' }
if ($Verify) {
    $process = Start-Process -FilePath $exe -ArgumentList '--self-test' -WorkingDirectory $base -PassThru -Wait
    $log = Get-Content -LiteralPath "$base\desktop-smoke.log"
    $log
    if ($process.ExitCode -ne 0 -or $log -notcontains "title KESTIR CODE $version" -or $log -notcontains 'ui-message-ok' -or $log -notcontains 'clean-exit') {
        throw "Desktop verification failed with exit code $($process.ExitCode)"
    }
}
$zip = Join-Path $Output "KESTIR-CODE-windows-x64-$version.zip"
& "$env:SystemRoot\System32\tar.exe" -a -cf $zip -C $base 'KESTIR CODE'
if ($LASTEXITCODE) { throw 'Packaging failed' }
Get-FileHash -LiteralPath $zip -Algorithm SHA256 | Format-List
