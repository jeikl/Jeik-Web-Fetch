# Jeik Windows 官方纯二进制一键安装与常驻服务配置脚本 (PowerShell)
# 支持语言选项: 默认中文 (-Language zh)，可选英文 (-Language en)
param(
    [string]$Language = "en",
    [string]$Repo = "jeikl/Jeik-Web-Fetch"
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ServicePort = 8863

if ($env:JEIK_LANG) {
    $Language = $env:JEIK_LANG
}

$IsEn = ($Language -eq "en")

if ($IsEn) {
    Write-Host "==========================================================" -ForegroundColor Cyan
    Write-Host "    🚀 Jeik (Jeik-Web-Fetch) Windows Universal Installer" -ForegroundColor Cyan
    Write-Host "    (Zero dependencies, Standalone Binary & Auto Service)" -ForegroundColor Cyan
    Write-Host "==========================================================" -ForegroundColor Cyan
    $MsgDownload = "[*] Downloading standalone binary from GitHub Releases..."
    $MsgPath = "[+] Added {0} to User PATH."
    $MsgSkill = "[+] Automatically deployed skill to universal directory: {0}"
    $MsgDaemonClean = "[+] Removed the legacy logon daemon: jeik now spawns a windowless helper only when needed."
    $MsgComplete = "`n==========================================================`n    🎉 Installation Complete! Status Summary:`n    • CLI command: jeik fetch <URL>`n    • Browser daemon: spawned on demand, windowless, exits when idle`n    • Optional HTTP API: jeik serve --port {0}`n    • Universal Agent Skill: ~/.agents/skills/jeik-web-fetch`n=========================================================="
} else {
    Write-Host "==========================================================" -ForegroundColor Cyan
    Write-Host "    🚀 Jeik (Jeik-Web-Fetch) Windows 官方纯二进制在线安装器" -ForegroundColor Cyan
    Write-Host "    (无需安装 Python，单文件独立运行 + 自动配置系统常驻服务)" -ForegroundColor Cyan
    Write-Host "==========================================================" -ForegroundColor Cyan
    $MsgDownload = "[*] 正在从 GitHub 官方发布下载独立二进制..."
    $MsgPath = "[+] 成功将 {0} 添加到系统用户 PATH。"
    $MsgSkill = "[+] 已自动将技能安装到所有智能体通用目录: {0}"
    $MsgDaemonClean = "[+] 已移除旧版开机常驻服务：抓取时会按需拉起无窗口守护进程。"
    $MsgComplete = "`n==========================================================`n    🎉 安装大功告成！状态汇总:`n    • 终端 CLI 命令: jeik fetch <目标网页URL>`n    • 浏览器守护: 按需自动拉起（无窗口，空闲自动退出）`n    • 可选 HTTP API: jeik serve --port {0}`n    • 智能体通用技能: ~/.agents/skills/jeik-web-fetch (所有 Agent 均可直接调用)`n=========================================================="
}

$DownloadUrl = "https://github.com/$Repo/releases/latest/download/jeik-web-fetch-windows-x64.exe"

# 1. 目标目录 (.jeik\bin)
$TargetDir = Join-Path $env:USERPROFILE ".jeik\bin"
if (-not (Test-Path $TargetDir)) {
    New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null
}
$TargetExe = Join-Path $TargetDir "jeik.exe"

Write-Host $MsgDownload -ForegroundColor Yellow
Write-Host "    URL: $DownloadUrl"

# 关键：Windows 会锁住正在运行的 exe，直接 OutFile 到 $TargetExe 必然报
# "The process cannot access the file ... because it is being used by another process"。
# 另外 Windows PowerShell 5.1 的 `Move-Item -Force` **不能覆盖已存在的文件**，
# 所以必须先把旧文件改名腾位，且备份名要唯一（否则残留的 jeik.exe.old 会让
# 改名也失败）。
$StagedExe = "$TargetExe.new"
$BackupExe = "$TargetExe.old-" + (Get-Date -Format 'yyyyMMddHHmmss')
$TargetDirPath = Split-Path $TargetExe -Parent

# 清理上次残留（尽力而为：被占用的文件删不掉就跳过，不阻断安装）
Get-ChildItem $TargetDirPath -Filter 'jeik.exe.new*' -ErrorAction SilentlyContinue |
    Remove-Item -Force -ErrorAction SilentlyContinue
Get-ChildItem $TargetDirPath -Filter 'jeik.exe.old-*' -ErrorAction SilentlyContinue |
    Remove-Item -Force -ErrorAction SilentlyContinue

Invoke-WebRequest -Uri $DownloadUrl -OutFile $StagedExe -UseBasicParsing

# 只停后台常驻服务，绝不能误杀正在执行本次升级的 CLI 进程
Get-CimInstance Win32_Process -Filter "Name='jeik.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'serve' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 500

$swapped = $false

# 1) 目标不存在：直接放入
if (-not (Test-Path $TargetExe)) {
    Move-Item -Path $StagedExe -Destination $TargetExe -Force -ErrorAction SilentlyContinue
    $swapped = Test-Path $TargetExe
}

# 2) 目标存在：重命名腾位，再把新文件放进去（每步显式校验）
if (-not $swapped -and (Test-Path $TargetExe)) {
    try {
        Rename-Item -Path $TargetExe -NewName (Split-Path $BackupExe -Leaf) -Force -ErrorAction Stop
        Move-Item -Path $StagedExe -Destination $TargetExe -Force -ErrorAction Stop
        $swapped = Test-Path $TargetExe
    } catch {
        $swapped = $false
    }
}

# 3) 仍被占用（杀毒/EDR 等）：安排在当前进程退出后由独立 cmd 完成替换
#    注意：这里**不再**用 `start` 拉起 serve —— `start` 会给控制台程序新建一个可见窗口，
#    用户升级完就会看到一个挂在前台的黑框。守护进程改由 `jeik fetch` 按需无声拉起。
if (-not $swapped) {
    $bat = Join-Path $env:TEMP 'jeik-selfupdate.cmd'
    @"
@echo off
ping -n 4 127.0.0.1 >nul
move /Y "$StagedExe" "$TargetExe"
"@ | Set-Content -Path $bat -Encoding ASCII
    Start-Process -FilePath "cmd.exe" -ArgumentList "/c `"$bat`"" -WindowStyle Hidden
    Write-Host "[*] jeik.exe 当前被占用，已安排在命令退出后自动完成替换。" -ForegroundColor Yellow
}

# 2. 将 .jeik\bin 添加到用户环境变量 PATH (如果尚未添加)
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($UserPath -notlike "*$TargetDir*") {
    $NewUserPath = if ([string]::IsNullOrWhiteSpace($UserPath)) { $TargetDir } else { "$TargetDir;$UserPath" }
    [Environment]::SetEnvironmentVariable("Path", $NewUserPath, "User")
    $env:Path = "$TargetDir;$env:Path"
    Write-Host ($MsgPath -f $TargetDir) -ForegroundColor Green
}

# 3. 自动安装技能到全局通用 ~/.agents/skills 目录
$UniversalSkillDir = Join-Path $env:USERPROFILE ".agents\skills\jeik-web-fetch"
if (-not (Test-Path $UniversalSkillDir)) {
    New-Item -ItemType Directory -Path $UniversalSkillDir -Force | Out-Null
}
$SkillContent = @'
---
name: jeik-web-fetch
description: "High-performance web extraction tool. Scrapes any URL (SPA, dynamic JS, anti-bot, intranet, or internet) and outputs clean structured Markdown."
---

# Jeik Web Fetch

Run the `jeik fetch` command directly in terminal or bash:

```bash
jeik fetch "<URL>"
```

### Options (Threads & Custom DNS)

```bash
# Custom numeric DNS or encrypted DNS (DoH), and multi-worker concurrency
jeik fetch "<URL>" --dns "https://1.1.1.1/dns-query" -j 4
```

> Output begins with an absolute path anchor header where the full Markdown has been persisted safely to `.jeik/fetches/`.
'@
$SkillPath = Join-Path $UniversalSkillDir "SKILL.md"
$Utf8NoBom = [System.Text.UTF8Encoding]::new($false)
[System.IO.File]::WriteAllText($SkillPath, $SkillContent.TrimStart("`r", "`n"), $Utf8NoBom)
Write-Host ($MsgSkill -f $UniversalSkillDir) -ForegroundColor Green

# 4. 清理旧版注册的开机自启项（不再注册）
# 旧安装器把 `jeik.exe serve` 写进 HKCU Run 键。控制台程序被资源管理器拉起时会得到
# 一个**可见**的控制台窗口（Run 键无法指定 SW_HIDE），于是每次登录都挂着一个黑框，
# 并常驻一个约 400MB 的 Chromium。1.2.2 起 CLI 已能按需拉起无窗口守护进程
# （DETACHED_PROCESS + 空闲自动退出），因此这里只负责把历史遗留项删干净。
$RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
if (Get-ItemProperty -Path $RunKey -Name 'JeikWebFetchDaemon' -ErrorAction SilentlyContinue) {
    Remove-ItemProperty -Path $RunKey -Name 'JeikWebFetchDaemon' -ErrorAction SilentlyContinue
    Write-Host $MsgDaemonClean -ForegroundColor Green
}

# 5. 不在安装结束时拉起常驻服务：
# - `jeik fetch` 首次需要浏览器时会自己拉起无窗口守护进程；
# - 需要 HTTP API 时手动执行 `jeik serve --port $ServicePort`。

Write-Host ($MsgComplete -f $ServicePort) -ForegroundColor Green
