# Kokoro Journey 发布打包脚本
# Nuitka standalone 双 exe（主程序无控制台 + 日志控制台）+ Inno Setup 安装包
#
# 用法:
#   powershell -ExecutionPolicy Bypass -File build_release.ps1
#   powershell -ExecutionPolicy Bypass -File build_release.ps1 -SkipBuild
#   powershell -ExecutionPolicy Bypass -File build_release.ps1 -SkipInstaller
#   powershell -ExecutionPolicy Bypass -File build_release.ps1 -KeepStage
#
# 可选环境变量:
#   KOKORO_PYTHON       基础 Python 解释器（默认自动探测）
#   KOKORO_BUILD_ROOT   构建缓存/临时目录（默认 <repo>\.build）
#   KOKORO_ISCC         Inno Setup 的 ISCC.exe（默认自动探测）
param(
    [string]$Python = $env:KOKORO_PYTHON,
    [string]$BuildRoot = $env:KOKORO_BUILD_ROOT,
    [string]$Iscc = $env:KOKORO_ISCC,
    [bool]$UseVenv = $true,
    [switch]$SkipBuild,
    [switch]$SkipInstaller,
    [switch]$KeepStage,
    [int]$KeepInstallers = 5
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$ClientDir = $PSScriptRoot
$ProjectRoot = Split-Path $ClientDir -Parent
$VersionFile = Join-Path $ClientDir "version.py"
$ClientDist = Join-Path $ClientDir "dist"
$BuildInfo = Join-Path $ClientDir "_build_info.py"
$InstallerOut = Join-Path $ProjectRoot "installer_output"
$IssPath = Join-Path $ProjectRoot "installer\KokoroJourney.iss"

if (-not $BuildRoot) {
    $BuildRoot = Join-Path $ProjectRoot ".build"
}
if (-not [System.IO.Path]::IsPathRooted($BuildRoot)) {
    $BuildRoot = Join-Path $ProjectRoot $BuildRoot
}
$BuildRoot = [System.IO.Path]::GetFullPath($BuildRoot)
$Stage = Join-Path $BuildRoot "stage"
$VenvRoot = Join-Path $BuildRoot "venv"
$VenvPython = Join-Path $VenvRoot "Scripts\python.exe"
$NuitkaCache = Join-Path $BuildRoot "nuitka-cache"
$StagingDist = Join-Path $ClientDir ".dist-staging"
$OldDist = Join-Path $ClientDir ".dist-old"

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$ArgumentList,
        [Parameter(Mandatory = $true)][string]$ErrorMessage
    )

    & $FilePath @ArgumentList
    if ($LASTEXITCODE -ne 0) {
        throw "$ErrorMessage (exit code: $LASTEXITCODE)"
    }
}

function Resolve-Python {
    param([string]$Requested)

    if ($Requested) {
        if (Test-Path -LiteralPath $Requested) {
            return (Resolve-Path -LiteralPath $Requested).Path
        }
        $requestedCommand = Get-Command $Requested -ErrorAction SilentlyContinue
        if ($requestedCommand -and $requestedCommand.Source) {
            return $requestedCommand.Source
        }
        throw "Python 不存在: $Requested"
    }

    # 优先 PATH/venv，其次探测本机已有的 Python 3.11。
    $candidates = @()
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pythonCommand -and $pythonCommand.Source -notmatch '\\WindowsApps\\') {
        $candidates += $pythonCommand.Source
    }
    $candidates += @(
        (Join-Path $ProjectRoot ".venv\Scripts\python.exe"),
        "E:\program\ANACONDA\envs\bishe\python.exe",
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe")
    )

    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }

    throw "未找到 Python 3.11。请用 -Python 指定，或设置 KOKORO_PYTHON。"
}

function Resolve-Iscc {
    param([string]$Requested)

    $candidates = @()
    if ($Requested) {
        if (Test-Path -LiteralPath $Requested) {
            return (Resolve-Path -LiteralPath $Requested).Path
        }
        $requestedCommand = Get-Command $Requested -ErrorAction SilentlyContinue
        if ($requestedCommand -and $requestedCommand.Source) {
            return $requestedCommand.Source
        }
        $candidates += $Requested
    } else {
        if ($env:KOKORO_ISCC) {
            $candidates += $env:KOKORO_ISCC
        }
        $isccCommand = Get-Command iscc.exe -ErrorAction SilentlyContinue
        if ($isccCommand) {
            $candidates += $isccCommand.Source
        }
        $candidates += @(
            "D:\Program Files\Inno Setup 7\ISCC.exe",
            "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
            "C:\Program Files\Inno Setup 6\ISCC.exe"
        )
    }

    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }

    throw "未找到 Inno Setup 的 ISCC.exe。请用 -Iscc 指定，或设置 KOKORO_ISCC。"
}

function Ensure-BuildVenv {
    param(
        [Parameter(Mandatory = $true)][string]$BasePython
    )

    if (-not (Test-Path -LiteralPath $VenvPython)) {
        if (Test-Path -LiteralPath $VenvRoot) {
            Remove-Item -LiteralPath $VenvRoot -Recurse -Force
        }
        Write-Host "== 创建隔离构建环境: $VenvRoot ==" -ForegroundColor Cyan
        Invoke-Native -FilePath $BasePython -ArgumentList @("-m", "venv", $VenvRoot) -ErrorMessage "创建构建 venv 失败"
    }

    $requirements = @(
        (Join-Path $ClientDir "requirements.txt"),
        (Join-Path $ClientDir "requirements-build.txt")
    )
    foreach ($requirement in $requirements) {
        if (-not (Test-Path -LiteralPath $requirement)) {
            throw "缺少构建依赖文件: $requirement"
        }
    }

    $requirementHash = (($requirements | ForEach-Object {
        (Get-FileHash -LiteralPath $_ -Algorithm SHA256).Hash
    }) -join "")
    $marker = Join-Path $VenvRoot ".requirements.sha256"
    $installedHash = $null
    if (Test-Path -LiteralPath $marker) {
        $installedHash = (Get-Content -LiteralPath $marker -Raw).Trim()
    }

    if ($installedHash -ne $requirementHash) {
        Write-Host "== 安装/更新构建依赖 ==" -ForegroundColor Cyan
        $pipArgs = @("-m", "pip", "install", "--disable-pip-version-check", "--no-input")
        foreach ($requirement in $requirements) {
            $pipArgs += @("-r", $requirement)
        }
        Invoke-Native -FilePath $VenvPython -ArgumentList $pipArgs -ErrorMessage "安装构建依赖失败"
        Set-Content -LiteralPath $marker -Value $requirementHash -Encoding ASCII
    }
}

function Publish-ClientDist {
    param(
        [Parameter(Mandatory = $true)][string]$MainDist,
        [Parameter(Mandatory = $true)][string]$LogDist
    )

    if (-not (Test-Path -LiteralPath $MainDist)) {
        throw "主程序构建产物不存在: $MainDist"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $LogDist "log-console.exe"))) {
        throw "日志控制台构建产物不存在: $LogDist\log-console.exe"
    }

    Remove-Item -LiteralPath $StagingDist -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $StagingDist | Out-Null
    Copy-Item -Path (Join-Path $MainDist "*") -Destination $StagingDist -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $LogDist "log-console.exe") -Destination $StagingDist -Force

    # 只把根 .env 的 BASE_URL 写入客户端，避免把服务端密钥打进安装包。
    $RootEnv = Join-Path $ProjectRoot ".env"
    $BaseUrl = $null
    if (Test-Path -LiteralPath $RootEnv) {
        $line = Get-Content -LiteralPath $RootEnv -Encoding UTF8 |
                Where-Object { $_ -match '^\s*BASE_URL\s*=' } |
                Select-Object -First 1
        if ($line) {
            $BaseUrl = $line.Substring($line.IndexOf('=') + 1).Trim().Trim('"')
        }
    }
    if ($BaseUrl) {
        Set-Content -LiteralPath (Join-Path $StagingDist ".env") -Value "BASE_URL = $BaseUrl" -Encoding ASCII
        Write-Host "已写入客户端 .env: BASE_URL = $BaseUrl" -ForegroundColor Green
    } else {
        Write-Warning "未从根 .env 解析到 BASE_URL；客户端将回落到默认 http://127.0.0.1（分发不可用）"
    }

    # 先完整组装，再替换 dist；构建失败时保留上一次可用的 dist。
    # 上一次异常退出可能留下 .dist-old，此时先恢复它。
    if (-not (Test-Path -LiteralPath $ClientDist) -and (Test-Path -LiteralPath $OldDist)) {
        Move-Item -LiteralPath $OldDist -Destination $ClientDist
    }
    if (Test-Path -LiteralPath $OldDist) {
        Remove-Item -LiteralPath $OldDist -Recurse -Force
    }
    if (Test-Path -LiteralPath $ClientDist) {
        Move-Item -LiteralPath $ClientDist -Destination $OldDist
    }

    try {
        Move-Item -LiteralPath $StagingDist -Destination $ClientDist
        Remove-Item -LiteralPath $OldDist -Recurse -Force -ErrorAction SilentlyContinue
    } catch {
        if (-not (Test-Path -LiteralPath $ClientDist) -and (Test-Path -LiteralPath $OldDist)) {
            Move-Item -LiteralPath $OldDist -Destination $ClientDist
        }
        throw
    }
}

function Remove-OldInstallers {
    param(
        [Parameter(Mandatory = $true)][string]$Directory,
        [Parameter(Mandatory = $true)][int]$Keep
    )

    if ($Keep -le 0 -or -not (Test-Path -LiteralPath $Directory)) {
        return
    }

    $oldInstallers = @(
        Get-ChildItem -LiteralPath $Directory -File |
            Where-Object { $_.Name -match '^KokoroJourneySetup-.*\.exe(\.old\d+)?$' } |
            Sort-Object LastWriteTime -Descending |
            Select-Object -Skip $Keep
    )
    foreach ($oldInstaller in $oldInstallers) {
        Remove-Item -LiteralPath $oldInstaller.FullName -Force
        Remove-Item -LiteralPath "$($oldInstaller.FullName).sha256" -Force -ErrorAction SilentlyContinue
    }
}

# ---- 版本：v{构建日期}-{version.py 的 X.Y.Z} ----
$VersionText = Get-Content -LiteralPath $VersionFile -Raw -Encoding UTF8
$Semver = $null
if ($VersionText -match '-(\d+\.\d+\.\d+)"') {
    $Semver = $Matches[1]
}
if (-not $Semver) {
    throw "无法从 version.py 解析语义版本 (X.Y.Z)"
}
$BuildDate = (Get-Date).ToString("yyyy.M.d")
$BuildVersion = "v$BuildDate-$Semver"
$FileVersion = "$Semver.0"
Write-Host "构建版本: $BuildVersion  (FileVersion=$FileVersion)" -ForegroundColor Green
Write-Host "构建目录: $BuildRoot" -ForegroundColor DarkGray

$oldNoUserSite = $env:PYTHONNOUSERSITE
$oldNuitkaCache = $env:NUITKA_CACHE_DIR
$buildSucceeded = $false
$installerBuilt = $false

# 先检查 Inno Setup，避免 Nuitka 编译完成后才发现安装器不可用。
$IsccPath = $null
if (-not $SkipInstaller) {
    if (-not (Test-Path -LiteralPath $IssPath)) {
        throw "安装脚本不存在: $IssPath"
    }
    $IsccPath = Resolve-Iscc -Requested $Iscc
}

try {
    if (-not $SkipBuild) {
        $BasePython = Resolve-Python -Requested $Python
        $pythonVersion = (& $BasePython -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')").Trim()
        if ($LASTEXITCODE -ne 0 -or $pythonVersion -ne "3.11") {
            throw "需要 Python 3.11，当前为 $pythonVersion ($BasePython)"
        }

        $BuildPython = $BasePython
        if ($UseVenv) {
            Ensure-BuildVenv -BasePython $BasePython
            $BuildPython = $VenvPython
            $env:PYTHONNOUSERSITE = "1"
        } else {
            Write-Warning "已禁用构建 venv；构建可复现性由当前环境决定。"
        }

        $env:NUITKA_CACHE_DIR = $NuitkaCache
        New-Item -ItemType Directory -Force -Path $BuildRoot | Out-Null
        New-Item -ItemType Directory -Force -Path $NuitkaCache | Out-Null
        Remove-Item -LiteralPath $Stage -Recurse -Force -ErrorAction SilentlyContinue
        New-Item -ItemType Directory -Force -Path $Stage | Out-Null

        # 生成 _build_info.py（编译后删除，保证源码运行回退 version.py）
        Set-Content -LiteralPath $BuildInfo -Value "BUILD_VERSION = `"$BuildVersion`"" -Encoding ASCII

        $pythonBase = (& $BuildPython -c "import sys; print(sys.base_prefix)").Trim()
        if ($LASTEXITCODE -ne 0) {
            throw "无法读取 Python base prefix"
        }
        $dllRoots = @(
            (Join-Path $pythonBase "Library\bin"),
            (Join-Path $pythonBase "DLLs"),
            $pythonBase
        )
        $dllArgs = @()
        $dllCandidates = [ordered]@{
            "sqlite3.dll"          = @("sqlite3.dll")
            "ffi.dll"              = @("ffi.dll", "libffi-8.dll", "libffi-7.dll")
            "libssl-3-x64.dll"     = @("libssl-3-x64.dll", "libssl-3.dll")
            "libcrypto-3-x64.dll"  = @("libcrypto-3-x64.dll", "libcrypto-3.dll")
        }
        foreach ($dllName in $dllCandidates.Keys) {
            $dllPath = $null
            foreach ($candidateName in $dllCandidates[$dllName]) {
                foreach ($root in $dllRoots) {
                    $candidate = Join-Path $root $candidateName
                    if (Test-Path -LiteralPath $candidate) {
                        $dllPath = (Resolve-Path -LiteralPath $candidate).Path
                        break
                    }
                }
                if ($dllPath) {
                    break
                }
            }
            if ($dllPath) {
                $destinationName = Split-Path -Leaf $dllPath
                $dllArgs += "--include-data-files=$dllPath=$destinationName"
            } else {
                Write-Warning "未找到 $dllName，交由 Nuitka 自行收集依赖。"
            }
        }

        $commonNuitkaArgs = @(
            "-m", "nuitka",
            "--standalone",
            "--assume-yes-for-downloads",
            "--company-name=Kokoro Journey",
            "--product-name=Kokoro Journey",
            "--file-version=$FileVersion",
            "--product-version=$FileVersion",
            "--include-data-dir=$(Join-Path $ClientDir 'icons')=icons"
        ) + $dllArgs

        Write-Host "== [1/3] 编译主程序（无控制台，约 10~20 分钟）==" -ForegroundColor Cyan
        Push-Location $ClientDir
        try {
            $mainArgs = $commonNuitkaArgs + @(
                "--enable-plugin=pyside6",
                "--windows-console-mode=disable",
                "--windows-icon-from-ico=$(Join-Path $ClientDir 'icons\icon.ico')",
                "--output-filename=kokoro-journey.exe",
                "--output-dir=$Stage",
                "main.py"
            )
            Invoke-Native -FilePath $BuildPython -ArgumentList $mainArgs -ErrorMessage "主程序编译失败"
        } finally {
            Pop-Location
        }

        Write-Host "== [2/3] 编译日志控制台（约 2~5 分钟）==" -ForegroundColor Cyan
        Push-Location $ClientDir
        try {
            $logArgs = @(
                "-m", "nuitka",
                "--standalone",
                "--assume-yes-for-downloads",
                "--windows-console-mode=force",
                "--windows-icon-from-ico=$(Join-Path $ClientDir 'icons\icon.ico')",
                "--output-filename=log-console.exe",
                "--output-dir=$Stage",
                "--company-name=Kokoro Journey",
                "--product-name=Kokoro Journey",
                "--file-version=$FileVersion",
                "--product-version=$FileVersion"
            ) + $dllArgs + @("log_console.py")
            Invoke-Native -FilePath $BuildPython -ArgumentList $logArgs -ErrorMessage "日志控制台编译失败"
        } finally {
            Pop-Location
        }

        Write-Host "== [3/3] 组装 client\dist ==" -ForegroundColor Cyan
        Publish-ClientDist -MainDist (Join-Path $Stage "main.dist") -LogDist (Join-Path $Stage "log_console.dist")
        $buildSucceeded = $true

        if (-not $KeepStage) {
            Remove-Item -LiteralPath $Stage -Recurse -Force -ErrorAction SilentlyContinue
        } else {
            Write-Host "已保留构建临时目录: $Stage" -ForegroundColor Yellow
        }
    } else {
        if (-not (Test-Path -LiteralPath (Join-Path $ClientDist "kokoro-journey.exe"))) {
            throw "-SkipBuild 需要 client\dist 中已有 kokoro-journey.exe"
        }
        Write-Host "== 跳过编译，使用现有 client\dist ==" -ForegroundColor Yellow
        $buildSucceeded = $true
    }

    if (-not $SkipInstaller) {
        New-Item -ItemType Directory -Force -Path $InstallerOut | Out-Null
        $InstallerName = "KokoroJourneySetup-$BuildVersion.exe"
        $InstallerPath = Join-Path $InstallerOut $InstallerName

        # 同名包先改名，避免覆盖历史；随后由 KeepInstallers 统一保留最近 N 个。
        if (Test-Path -LiteralPath $InstallerPath) {
            $n = 1
            while (Test-Path -LiteralPath "$InstallerPath.old$n") {
                $n++
            }
            Rename-Item -LiteralPath $InstallerPath -NewName "$InstallerName.old$n"
            Write-Host "旧安装包已改名: $InstallerName.old$n" -ForegroundColor Yellow
        }

        Write-Host "== 编译安装包 ==" -ForegroundColor Cyan
        Invoke-Native -FilePath $IsccPath -ArgumentList @(
            "/DMyAppVersion=$BuildVersion",
            "/DMyFileVersion=$FileVersion",
            $IssPath
        ) -ErrorMessage "Inno Setup 编译失败"

        if (-not (Test-Path -LiteralPath $InstallerPath)) {
            throw "安装包未生成: $InstallerPath"
        }

        $hash = (Get-FileHash -LiteralPath $InstallerPath -Algorithm SHA256).Hash
        Set-Content -LiteralPath "$InstallerPath.sha256" -Value "$hash *$InstallerName`n" -Encoding ASCII
        $installerBuilt = $true
        Write-Host "安装包: $InstallerPath" -ForegroundColor Green
        Write-Host "SHA256: $hash" -ForegroundColor DarkGray

        Remove-OldInstallers -Directory $InstallerOut -Keep $KeepInstallers
    }
} finally {
    Remove-Item -LiteralPath $BuildInfo -Force -ErrorAction SilentlyContinue
    $env:PYTHONNOUSERSITE = $oldNoUserSite
    $env:NUITKA_CACHE_DIR = $oldNuitkaCache
    if ($buildSucceeded -and -not $KeepStage -and -not $SkipBuild) {
        Remove-Item -LiteralPath $Stage -Recurse -Force -ErrorAction SilentlyContinue
    }
}

if ($buildSucceeded) {
    Write-Host "构建完成: $(Join-Path $ClientDist 'kokoro-journey.exe')" -ForegroundColor Green
    Write-Host "  kokoro-journey.exe  主程序（无黑窗，开机自启指向它）"
    Write-Host "  log-console.exe     带日志黑窗启动器（关闭黑窗不影响主程序）"
    if ($installerBuilt) {
        Write-Host "  安装包目录: $InstallerOut"
    }
}
