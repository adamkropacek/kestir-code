"""One turn on the paired Windows PC. No daemon, file sync or local fallback."""

import base64
import gzip
import json
import ntpath
from pathlib import Path
import re
import subprocess
import threading
import uuid
from types import SimpleNamespace

import providers
import server_host


class PCError(RuntimeError):
    """Only predefined messages from here may reach the chat."""


_OFFLINE = "Can't reach the PC. Check that it is awake and reachable over SSH, then try again."
_FOLDER = "Choose an existing local folder on the PC. Network drives and links are not supported."
_CLI = "The PC run failed without a final reply. Check for file changes before retrying."
CLAUDE_SIGN_IN = "Claude Code is signed out on the PC. Sign in on Windows, then check the PC connection again."
_HEARTBEAT = 60
_LINK_TIMEOUT = 3 * _HEARTBEAT
_MARKERS = {
    b"KESTIR_INVALID_HISTORY": server_host.HISTORY_ERROR,
    b"KESTIR_INVALID_FOLDER": _FOLDER,
    b"KESTIR_MISSING_CLI": "Install the selected CLI on the PC or choose another provider.",
    b"KESTIR_LAUNCH_FAILED": "Windows could not start the selected CLI. Check its installation and permissions.",
    b"KESTIR_LINK_LOST": _OFFLINE,
}
_ENV = {"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"}


def valid_path(value):
    """A drive path, never a UNC/device path, drive root or alternate data stream."""
    if not isinstance(value, str) or len(value) > 1024 or not re.fullmatch(r'[A-Za-z]:[\\/][^<>:"|?*\x00-\x1f]+', value):
        return False
    for part in re.split(r"[\\/]", value[3:].rstrip("/\\")):
        if not part or part.endswith((" ", ".")) or re.fullmatch(
                r"(?i)(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]) *(?:\..*)?", part):
            return False
    return True


# The scripts run without a profile. Resolve installed executables by absolute
# path, outside the selected project, and never invoke npm's .cmd via cmd.exe.
_COMMON = r"""
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
function Tool($name) {
    $exe="$env:USERPROFILE\.local\bin\$name.exe"
    if ([IO.File]::Exists($exe)) {return @{exe=$exe; prefix=''}}
    $node="$env:LOCALAPPDATA\Programs\node\node.exe"
    $js="$env:APPDATA\npm\node_modules\@openai\codex\bin\codex.js"
    if ($name -eq 'codex' -and [IO.File]::Exists($node) -and [IO.File]::Exists($js)) {
        return @{exe=$node; prefix=('"'+$js+'" ')}
    }
}
function Folder($path,$create=$false) {
    if ($path -notmatch '^[A-Za-z]:\\.' -or [IO.Path]::GetFullPath($path) -ne $path) {throw 'path'}
    $dir=$path.Substring(0,3)
    if ([IO.DriveInfo]::new($dir).DriveType -notin 'Fixed','Removable') {throw 'drive'}
    foreach ($part in $path.Substring(3).Split('\')) {
        $dir=[IO.Path]::Combine($dir,$part)
        if ($create -and ![IO.Directory]::Exists($dir)) { [void][IO.Directory]::CreateDirectory($dir) }
        $attr=[IO.File]::GetAttributes($dir)
        if (!($attr -band 16) -or ($attr -band 1024)) {throw 'folder'}
    }
    return $dir
}
"""

# Run the health check and the turn with the same restricted Windows environment.
# Values stay on the PC. In particular, do not inherit API billing keys or pass
# Claude credentials to Codex, the Mac, the status response or the command line.
_PROCESS_ENV = r"""
function Set-ToolEnvironment($si,$name) {
    $keep='USERPROFILE APPDATA LOCALAPPDATA USERNAME HOMEDRIVE HOMEPATH TEMP TMP PATH COMSPEC SYSTEMROOT SYSTEMDRIVE WINDIR PATHEXT PROGRAMFILES PROGRAMFILES(X86) PROGRAMDATA PROGRAMW6432 PROCESSOR_ARCHITECTURE NUMBER_OF_PROCESSORS' -split ' '
    if ($name -eq 'claude') {
        $keep+='CLAUDE_CODE_OAUTH_TOKEN'
        $bash=$env:CLAUDE_CODE_GIT_BASH_PATH
        if ($bash -match '^[A-Za-z]:\\.+\\bash\.exe$' -and [IO.File]::Exists($bash)) {
            $keep+='CLAUDE_CODE_GIT_BASH_PATH'
        }
    }
    foreach ($k in @($si.EnvironmentVariables.Keys)) {
        if ($k -notin $keep) {$si.EnvironmentVariables.Remove($k)}
    }
    $si.EnvironmentVariables['DO_NOT_TRACK']='1'
    $si.EnvironmentVariables['NoDefaultCurrentDirectoryInExePath']='1'
}
"""

_STATUS = _COMMON + _PROCESS_ENV + r"""
$names=@('codex','claude' | Where-Object { Tool $_ })
$signedIn=$null
if ($names -contains 'claude') {
    $p=[Diagnostics.Process]::new()
    try {
        $si=$p.StartInfo
        $si.FileName=(Tool 'claude').exe
        $si.Arguments='auth status --json'
        $si.WorkingDirectory=$env:USERPROFILE
        $si.UseShellExecute=$false
        $si.RedirectStandardInput=$si.RedirectStandardOutput=$si.RedirectStandardError=$true
        Set-ToolEnvironment $si 'claude'
        $null=$p.Start()
        $p.StandardInput.Close()
        $out=$p.StandardOutput.ReadToEndAsync()
        $err=$p.StandardError.ReadToEndAsync()
        if (!$p.WaitForExit(3000)) {$p.Kill()}
        elseif ($out.Wait(200)) {
            $auth=($out.Result | ConvertFrom-Json).loggedIn
            if ($auth -is [bool]) {$signedIn=$auth}
        }
    } catch {} finally {$p.Dispose()}
}
$dirs=@(foreach ($part in 'Documents','Desktop','Projects','source\repos') {
    try {Folder "$env:USERPROFILE\$part"} catch {}
})
$models=@()
if ($names -contains 'codex') {
    try {
        $cache=[IO.FileInfo]::new("$env:USERPROFILE\.codex\models_cache.json")
        if ($cache.Exists -and $cache.Length -le 8000000 -and !($cache.Attributes -band 1024)) {
            $rows=([IO.File]::ReadAllText($cache.FullName) | ConvertFrom-Json).models
            $models=@(foreach ($m in $rows) {
                if ($m.visibility -eq 'list') {
                    $tiers=if ($m.service_tiers) {$m.service_tiers.id} else {$m.additional_speed_tiers}
                    @{id=$m.slug; name=$m.display_name; max_context_window=$m.max_context_window; context_window=$m.context_window; efforts=@($m.supported_reasoning_levels.effort); additional_speed_tiers=@($tiers)}
                }
            })
        }
    } catch {}
}
[Console]::WriteLine((@{providers=$names; folders=$dirs; models=$models; claude_signed_in=$signedIn; machine_label=$env:COMPUTERNAME;
    default_folder="$env:LOCALAPPDATA\KESTIR Core\Workspace"} | ConvertTo-Json -Compress -Depth 5))
"""

# Independent of CLI discovery, sign-in state and workspace selection.
_METRICS = r"""
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$WarningPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$m=@{}
try {
    $name=[Environment]::MachineName.Split('.')[0]
    if ($name -cmatch '\A[A-Za-z0-9_-]{1,63}\z') {$m.name=$name}
} catch {}
try { $m.cores=[Environment]::ProcessorCount } catch {}
try {
    $c=Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'" -Property PercentProcessorTime
    $v=$c.PercentProcessorTime
    if ($null -ne $v -and $v -ge 0 -and $v -le 100) {$m.cpu=[double]$v}
} catch {}
try {
    $os=Get-CimInstance Win32_OperatingSystem -Property TotalVisibleMemorySize,FreePhysicalMemory,LastBootUpTime
    if ($os.TotalVisibleMemorySize -gt 0) {
        $m.memory_total=[long]$os.TotalVisibleMemorySize * 1024
        if ($null -ne $os.FreePhysicalMemory -and $os.FreePhysicalMemory -le $os.TotalVisibleMemorySize) {
            $m.memory_used=$m.memory_total - [long]$os.FreePhysicalMemory * 1024
        }
    }
    if ($os.LastBootUpTime) {
        $s=([DateTime]::UtcNow - $os.LastBootUpTime.ToUniversalTime()).TotalSeconds
        if ($s -ge 0) {$m.uptime=[long][math]::Floor($s)}
    }
} catch {}
try {
    $d=[IO.DriveInfo]::new($env:SystemDrive)
    $m.disk_total=$d.TotalSize
    $m.disk_used=$d.TotalSize - $d.TotalFreeSpace
} catch {}
try {
    $stats=Get-NetAdapter -Physical | Get-NetAdapterStatistics
    $rx=$tx=0L
    $found=$false
    foreach ($a in $stats) {
        if ($null -ne $a.ReceivedBytes -and $null -ne $a.SentBytes) {
            $rx+=[long]$a.ReceivedBytes
            $tx+=[long]$a.SentBytes
            $found=$true
        }
    }
    if ($found) {$m.rx_bytes=$rx; $m.tx_bytes=$tx}
} catch {}
[Console]::WriteLine(($m | ConvertTo-Json -Compress))
"""

_CHECK = _COMMON + r"""
$path=[Console]::ReadLine() | ConvertFrom-Json
try { $null=Folder $path.directory; [Console]::WriteLine('true') }
catch { [Console]::WriteLine('false') }
"""

_SIGNAL = r"""
$id=[Console]::ReadLine()
if ($id -notmatch '^[a-f0-9]{32}$') {exit 40}
$key='Global\KESTIR.Core.'+$id
"""
_STOP = _SIGNAL + r"""
# A quick Stop can reach Windows before the original SSH command starts.
$found=$false
for ($i=0; $i -lt 15; $i++) {
    try {
        $event=[Threading.EventWaitHandle]::OpenExisting($key)
        $found=$event.Set()
        $event.Dispose()
        break
    } catch {Start-Sleep -Milliseconds 100}
}
[Console]::WriteLine($found.ToString().ToLowerInvariant())
"""
_PULSE = _SIGNAL + r"""
try {
    $event=[Threading.EventWaitHandle]::OpenExisting($key+'.alive')
    $found=$event.Set()
    $event.Dispose()
} catch {$found=$false}
[Console]::WriteLine($found.ToString().ToLowerInvariant())
"""
_SESSION = r"""
function SessionDigest($provider,$sid,$cwd) {
    if ($sid -cnotmatch '\A[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\z') {return}
    if ($provider -ceq 'codex' -and $sid[14] -eq '7') {
        $ms=[Convert]::ToInt64($sid.Replace('-','').Substring(0,12),16)
        $date=[DateTimeOffset]::FromUnixTimeMilliseconds($ms).LocalDateTime.ToString('yyyy\\MM\\dd')
        $dir=Folder "$env:USERPROFILE\.codex\sessions\$date"
        $files=[IO.Directory]::GetFiles($dir,"rollout-*-$sid.jsonl")
        if ($files.Count -ne 1) {return}
        $path=$files[0]
    } elseif ($provider -ceq 'claude' -and $sid[14] -eq '4') {
        $project=$cwd -creplace '[^a-zA-Z0-9]','-'
        $dir=Folder "$env:USERPROFILE\.claude\projects\$project"
        $path=[IO.Path]::Combine($dir,"$sid.jsonl")
    } else {return}
    if ([IO.File]::GetAttributes($path) -band 1024) {return}
    $stream=[IO.File]::OpenRead($path)
    try {
        if (!$stream.Length -or $stream.Length -gt 134217728) {return}
        $null=$stream.Seek(-1,[IO.SeekOrigin]::End)
        if ($stream.ReadByte() -ne 10) {return}
        $stream.Position=0
        $reader=[IO.StreamReader]::new($stream,[Text.Encoding]::UTF8)
        $valid=$false
        while ($null -ne ($line=$reader.ReadLine())) {
            $row=$line | ConvertFrom-Json
            if ($provider -ceq 'codex') {
                $valid=($row.type -ceq 'session_meta' -and $row.payload.id -ceq $sid -and $row.payload.cwd -eq $cwd)
                break
            }
            if ($row.type -cin 'user','assistant' -and !$row.isSidechain) {
                $valid=($row.type -ceq 'assistant' -and $row.sessionId -ceq $sid -and $row.cwd -eq $cwd)
            }
        }
        if (!$valid) {return}
        $stream.Position=0
        $sha=[Security.Cryptography.SHA256]::Create()
        try {return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-','').ToLowerInvariant()}
        finally {$sha.Dispose()}
    } finally {$stream.Dispose()}
}
"""
_DIGEST = _COMMON + _SESSION + r"""
$request=[Console]::ReadLine() | ConvertFrom-Json
$cwd=$request.workspace
if ($cwd -eq 'default') {$cwd="$env:LOCALAPPDATA\KESTIR Core\Workspace"}
$digest=SessionDigest $request.provider $request.sid (Folder $cwd)
if ($digest) {[Console]::WriteLine(($digest | ConvertTo-Json -Compress))}
else {[Console]::WriteLine('null')}
"""
_RUN = _COMMON + _PROCESS_ENV + _SESSION + _SIGNAL + r"""
$event=[Threading.EventWaitHandle]::new($false,[Threading.EventResetMode]::ManualReset,$key)
$pulse=[Threading.EventWaitHandle]::new($false,[Threading.EventResetMode]::AutoReset,$key+'.alive')
$header=[Console]::ReadLine() | ConvertFrom-Json
$body=[Convert]::FromBase64String([Console]::ReadLine())
$png=[Console]::ReadLine()
if ([Console]::ReadLine() -ne 'END' -or $event.WaitOne(0)) {exit 40}
$tool=Tool $header.provider
if (!$tool) {[Console]::WriteLine('KESTIR_MISSING_CLI'); exit 1}
try {
    if ($header.workspace -eq 'default') {$cwd=Folder "$env:LOCALAPPDATA\KESTIR Core\Workspace" $true}
    else {$cwd=Folder $header.workspace}
} catch {[Console]::WriteLine('KESTIR_INVALID_FOLDER'); exit 1}
if ($header.resume) {
    try {
        $digest=SessionDigest $header.provider $header.resume $cwd
        if (!$digest -or $digest -cne $header.expected) {throw 'session'}
    } catch {[Console]::WriteLine('KESTIR_INVALID_HISTORY'); exit 1}
}
$p=[Diagnostics.Process]::new()
$si=$p.StartInfo
$si.FileName=$tool.exe
$si.Arguments=$tool.prefix+$header.args
$si.WorkingDirectory=$cwd
$si.UseShellExecute=$false
$si.RedirectStandardInput=$true
$si.RedirectStandardOutput=$true
Set-ToolEnvironment $si $header.provider
$started=$false
$images=@()
try {
    if ($png) {
        foreach ($part in $png.Split(',')) {
            $img=[IO.Path]::Combine([IO.Path]::GetTempPath(),([Guid]::NewGuid().ToString('N')+'.png'))
            $images+=$img
            [IO.File]::WriteAllBytes($img,[Convert]::FromBase64String($part))
            $si.Arguments+=' --image "'+$img+'"'
        }
        $si.Arguments+=' --'
    }
    if ($header.provider -eq 'codex') {$si.Arguments+=' -'}
    if ($event.WaitOne(0)) {throw 'stopped'}
    try {$started=$p.Start()} catch {[Console]::WriteLine('KESTIR_LAUNCH_FAILED'); exit 1}
    [Console]::WriteLine('KESTIR_STARTED')
    $copy=$p.StandardOutput.BaseStream.CopyToAsync([Console]::OpenStandardOutput())
    $send=$p.StandardInput.BaseStream.WriteAsync($body,0,$body.Length)
    $clock=[Diagnostics.Stopwatch]::StartNew()
    $last=0
    while (!$p.WaitForExit(100)) {
        if ($event.WaitOne(0) -or $copy.IsFaulted) {throw 'stopped'}
        $now=$clock.Elapsed.TotalSeconds
        if ($pulse.WaitOne(0)) {$last=$now}
        if ($now - $last -ge __LINK_SECONDS__) {[Console]::WriteLine("`nKESTIR_LINK_LOST"); exit 44}
        if ($send -and $send.IsCompleted) {
            $send.GetAwaiter().GetResult() | Out-Null
            $p.StandardInput.Close()
            $send=$null
        }
    }
    if (!$copy.Wait(5000) -or $p.ExitCode -ne 0) {exit 44}
} finally {
    if ($started -and !$p.HasExited) {
        & "$env:SystemRoot\System32\taskkill.exe" /PID $p.Id /T /F | Out-Null
        if (!$p.WaitForExit(750)) { $p.Kill(); $null=$p.WaitForExit(750) }
    }
    $p.Dispose()
    $event.Dispose()
    $pulse.Dispose()
    foreach ($img in $images) {[IO.File]::Delete($img)}
}
""".replace("__LINK_SECONDS__", str(_LINK_TIMEOUT))


def ollama_command():
    args = server_host.ssh_command("pc", PCError)
    return [*args[:-1], "-W", "127.0.0.1:11434", args[-1]]


def _command(script):
    # Only the constant program goes on the command line. The Windows SSH
    # default shell limits commands to 8191 characters, even with no TTY.
    if len(script.encode()) > 5700:
        # Keep the fixed verification script below the Windows shell limit.
        packed = base64.b64encode(gzip.compress(script.encode(), mtime=0)).decode("ascii")
        script = ("$z=[IO.MemoryStream]::new([Convert]::FromBase64String('" + packed + "'));"
                  "$g=[IO.Compression.GZipStream]::new($z,[IO.Compression.CompressionMode]::Decompress);"
                  "& ([scriptblock]::Create([IO.StreamReader]::new($g).ReadToEnd()))")
    code = base64.b64encode(script.encode()).decode("ascii")
    cmd = (r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile -NonInteractive '
           r'-OutputFormat Text -Command "& ([scriptblock]::Create([Text.Encoding]::UTF8.GetString('
           f"[Convert]::FromBase64String('{code}'))))\"")
    return [*server_host.ssh_command("pc", PCError), cmd]


def _query(script, payload=b"", timeout=8):
    try:
        out = subprocess.run(_command(script), input=payload, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=timeout, env=_ENV, cwd="/", check=True)
        return json.loads(out.stdout)
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        raise PCError(_OFFLINE) from None


def check_folder(path):
    if not valid_path(path):
        return False
    payload = json.dumps(dict(directory=ntpath.normpath(path))).encode("ascii") + b"\n"
    return _query(_CHECK, payload) is True


def metrics():
    # Loading the Windows performance counters can take longer on a cold PC.
    data = _query(_METRICS, timeout=12)
    if not isinstance(data, dict):
        raise PCError(_OFFLINE)
    return data


def status():
    result = dict(online=False, providers=[], models=[], folders=[])
    try:
        try:
            data = _query(_STATUS)
        except PCError:
            # One transient SSH failure should not disable the editor. Only
            # repeat the read-only probe, within the desktop's 15 s deadline.
            data = _query(_STATUS, timeout=5)
        if not isinstance(data, dict) or not isinstance(data.get("providers"), list):
            return result
        result.update(online=True, providers=[n for n in ("codex", "claude") if n in data["providers"]])
        label = data.get("machine_label")
        if isinstance(label, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,63}", label):
            result["machine_label"] = label
        if "claude" in result["providers"] and isinstance(data.get("claude_signed_in"), bool):
            result["claude_signed_in"] = data["claude_signed_in"]
        if valid_path(data.get("default_folder")):
            result["default_folder"] = data["default_folder"]
        if isinstance(data.get("folders"), list):
            result["folders"] = [s for s in data["folders"][:20] if valid_path(s)]
        if "codex" in result["providers"] and isinstance(data.get("models"), list):
            for row in data["models"][:100]:
                if not isinstance(row, dict) or not providers.valid_model_id(row.get("id")):
                    continue
                levels = row.get("efforts")
                efforts = [s for s in providers.CODEX_EFFORTS if isinstance(levels, list) and s in levels]
                if efforts:
                    name = row.get("name")
                    label = name[:80] if isinstance(name, str) and name else row["id"]
                    result["models"].append(dict(id=row["id"], name=label, efforts=efforts, **providers.speed_options(row), **providers.model_details(row)))
    except PCError:
        if "pc" not in server_host.REMOTES:
            result["configured"] = False
    return result


def _invoke(payload, cancel, options):
    if cancel.is_set():
        raise InterruptedError()
    # Windows OpenSSH does not reliably forward stdin EOF to PowerShell.
    # A random turn ID selects a transient kernel event, never a PID.
    signal_id = uuid.uuid4().hex.encode("ascii") + b"\n"

    with subprocess.Popen(_command(_RUN), cwd="/", env=_ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as process:
        # Windows OpenSSH can collapse child exit codes into 1. Only fixed
        # markers can change which message the user sees.
        failure = _CLI
        started = threading.Event()
        done = threading.Event()

        def readline(limit):
            nonlocal failure
            line = process.stdout.readline(limit)
            marker = line.strip()
            if marker == b"KESTIR_STARTED":
                started.set()
            failure = _MARKERS.get(marker, failure)
            return line

        # Windows OpenSSH can stop forwarding stdin after the initial packet.
        # Renew a separate per-turn event without delaying Stop or the output reader.
        def renew():
            started.wait()
            while not done.wait(_HEARTBEAT) and not cancel.is_set():
                try:
                    _query(_PULSE, signal_id, timeout=4)
                except PCError:
                    pass  # The Windows watchdog tolerates a missed renewal.

        stream = SimpleNamespace(stdin=process.stdin, stdout=SimpleNamespace(readline=readline), wait=process.wait)
        heartbeat = threading.Thread(target=renew, daemon=True)
        heartbeat.start()
        try:
            return providers._stream(stream, signal_id + payload, options, cancel,
                                     idle_timeout=providers.LOCAL_IDLE_TIMEOUT)
        except providers.ProviderError as exc:
            if cancel.is_set():
                raise InterruptedError() from None
            if exc.reason == "idle":
                raise PCError(str(exc)) from None
            if process.returncode == 255:
                raise PCError(_OFFLINE) from None
            if failure == _CLI and exc.reason != "failed":
                raise PCError(str(exc)) from None
            raise PCError(failure) from None
        finally:
            done.set()
            started.set()  # Wake renew() if the PC failed before starting the CLI.
            # Only the stop signal is idempotent. A transient failure of the
            # secondary SSH channel must never replay the actual request.
            for _ in range(2):
                if process.poll() is not None:
                    break
                try:
                    if _query(_STOP, signal_id, timeout=4):
                        break
                except PCError:
                    pass
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            heartbeat.join()


def _session_digest(**values):
    return _query(_DIGEST, server_host._packet(**values))


def run(name, text, history, image, cancel, *, options=None):
    opts = dict(options or {})
    path = opts.get("workspace", "default")
    if path != "default":
        if not valid_path(path):
            raise PCError(_FOLDER)
        path = ntpath.normpath(path)
    opts["workspace_id"] = "default" if path == "default" else "pc"
    args, body, opts = server_host.remote_request("pc", name, text, history, image, opts, PCError)
    header = dict(provider=name, workspace=path, args=subprocess.list2cmdline(args), **server_host.resume_check(opts))
    payload = b"\n".join((json.dumps(header).encode("ascii"), base64.b64encode(body),
                          providers.codex_pngs(name, image), b"END\n"))
    try:
        output = _invoke(payload, cancel, opts)
        answer = providers.claude_result(output) if name == "claude" else output
        server_host.finish_remote(opts, path, cancel, _session_digest, PCError)
        return answer
    except (PCError, InterruptedError):
        raise
    except providers.ProviderError as exc:
        raise PCError(_CLI if exc.reason == "failed" else str(exc)) from None
    except OSError:
        raise PCError(_OFFLINE) from None
    except (ValueError, KeyError, RuntimeError):
        raise PCError(_CLI) from None
