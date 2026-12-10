<#
Ariadne 引导式安装 / Guided installer / ガイド付きインストーラー

用法：
  .\install.ps1                     交互式
  .\install.ps1 -Lang en            语言：zh / ja / en
  .\install.ps1 -DryRun             只打印计划
  .\install.ps1 -Yes                全默认（语言 zh、安装 CLI、不接 MCP、不装自启）
  .\install.ps1 -Mcp claude -Keeper yes
#>
[CmdletBinding()]
param(
    [ValidateSet('ask', 'zh', 'ja', 'en')][string]$Lang = 'ask',
    [switch]$Yes,
    [switch]$DryRun,
    [ValidateSet('ask', 'claude', 'cursor', 'launcher', 'none')][string]$Mcp = 'ask',
    [ValidateSet('ask', 'yes', 'no')][string]$Keeper = 'ask',
    [string]$Workspace = ''
)

$ErrorActionPreference = 'Stop'
$script:Root = if ($Workspace -ne '') { (Resolve-Path $Workspace).Path } else { Split-Path -Parent $MyInvocation.MyCommand.Path }

# ---------- 文案 ----------
$T = @{
    zh = @{
        title        = 'Ariadne 引导式安装'
        chooseLang   = '选择语言（1 中文 / 2 日本語 / 3 English）'
        langChosen   = '语言：中文'
        step         = '步骤'
        plan         = '计划：'
        envTitle     = '① 检查环境'
        envOk        = '已找到'
        envMissing   = '缺少（可选步骤会跳过）'
        pipTitle     = '② 安装 ari 命令'
        pipRun       = '执行：python -m pip install -e . --no-build-isolation'
        pipSkip      = 'ari 已安装，跳过'
        ledgerTitle  = '③ 初始化账本'
        ledgerInit   = '执行：ari init'
        ledgerExists = '已有账本'
        mcpTitle     = '④ MCP 接入（给其他 agent）'
        mcpAsk       = '要给哪个客户端接 MCP？（1 Claude Desktop / 2 Cursor / 3 只生成启动器 / 4 跳过）'
        mcpLauncher  = '生成启动器'
        mcpWrite     = '写入配置'
        mcpSkip      = '跳过 MCP 接入'
        keeperTitle  = '⑤ 租约守护（可选）'
        keeperAsk    = '要把租约守护登记为登录自启吗？（y/N）'
        keeperYes    = '已登记计划任务 YushangLeaseKeeper'
        keeperNo     = '不登记自启'
        keeperBuild  = '先构建守护进程'
        doneTitle    = '完成'
        next         = '接下来可以试：'
        dryRun       = '（DryRun：以上命令都不会真的执行）'
        yes          = 'y'
        no           = 'n'
        failed       = '失败'
    }
    ja = @{
        title        = 'Ariadne ガイド付きインストーラー'
        chooseLang   = '言語を選択（1 中文 / 2 日本語 / 3 English）'
        langChosen   = '言語：日本語'
        step         = 'ステップ'
        plan         = '予定：'
        envTitle     = '① 環境確認'
        envOk        = '見つかりました'
        envMissing   = '未検出（任意の手順はスキップ）'
        pipTitle     = '② ari コマンドの導入'
        pipRun       = '実行：python -m pip install -e . --no-build-isolation'
        pipSkip      = 'ari は導入済みのためスキップ'
        ledgerTitle  = '③ 台帳の初期化'
        ledgerInit   = '実行：ari init'
        ledgerExists = '既存の台帳'
        mcpTitle     = '④ MCP 接続（他エージェント用）'
        mcpAsk       = 'どのクライアントに MCP を設定しますか？（1 Claude Desktop / 2 Cursor / 3 ランチャーのみ / 4 スキップ）'
        mcpLauncher  = 'ランチャー生成'
        mcpWrite     = '設定を書き込み'
        mcpSkip      = 'MCP 接続をスキップ'
        keeperTitle  = '⑤ リース常駐（任意）'
        keeperAsk    = 'リース常駐をログオン時に自動起動しますか？（y/N）'
        keeperYes    = 'タスク YushangLeaseKeeper を登録しました'
        keeperNo     = '自動起動は登録しません'
        keeperBuild  = '常駐プロセスをビルド'
        doneTitle    = '完了'
        next         = '次に試すこと：'
        dryRun       = '（DryRun：コマンドは実行されません）'
        yes          = 'y'
        no           = 'n'
        failed       = '失敗'
    }
    en = @{
        title        = 'Ariadne guided installer'
        chooseLang   = 'Choose a language (1 中文 / 2 日本語 / 3 English)'
        langChosen   = 'Language: English'
        step         = 'step'
        plan         = 'Plan:'
        envTitle     = '1) Environment'
        envOk        = 'found'
        envMissing   = 'missing (optional steps skipped)'
        pipTitle     = '2) Install the ari command'
        pipRun       = 'run: python -m pip install -e . --no-build-isolation'
        pipSkip      = 'ari already installed, skip'
        ledgerTitle  = '3) Initialize the ledger'
        ledgerInit   = 'run: ari init'
        ledgerExists = 'ledger already present'
        mcpTitle     = '4) MCP wiring (for other agents)'
        mcpAsk       = 'Which client should get MCP? (1 Claude Desktop / 2 Cursor / 3 launcher only / 4 skip)'
        mcpLauncher  = 'launcher'
        mcpWrite     = 'write config'
        mcpSkip      = 'skip MCP wiring'
        keeperTitle  = '5) Lease keeper (optional)'
        keeperAsk    = 'Register the lease keeper to start at logon? (y/N)'
        keeperYes    = 'scheduled task YushangLeaseKeeper registered'
        keeperNo     = 'no autostart'
        keeperBuild  = 'build the keeper'
        doneTitle    = 'Done'
        next         = 'Try next:'
        dryRun       = '(DryRun: nothing is executed)'
        yes          = 'y'
        no           = 'n'
        failed       = 'failed'
    }
}

function T2($key) { return $T[$script:Lang][$key] }

function Say([string]$text, [string]$color = 'Gray') { Write-Host $text -ForegroundColor $color }
function Head([string]$text) { Write-Host ''; Write-Host "— $text" -ForegroundColor Cyan }

function Ask([string]$prompt, [string]$default) {
    if ($script:Auto) { return $default }
    $answer = Read-Host $prompt
    if ([string]::IsNullOrWhiteSpace($answer)) { return $default }
    return $answer.Trim()
}

function Run([string]$exe, [string[]]$arguments, [string]$note) {
    $line = "$exe " + ($arguments -join ' ')
    if ($DryRun) { Say ("   [dry] " + $line) 'DarkYellow'; return 0 }
    $process = Start-Process -FilePath $exe -ArgumentList $arguments -NoNewWindow -Wait -PassThru
    return $process.ExitCode
}

function Write-JsonConfig([string]$path, [string]$serverName, [string]$command) {
    $directory = Split-Path -Parent $path
    if (-not (Test-Path $directory)) { New-Item -ItemType Directory -Path $directory -Force | Out-Null }
    $data = $null
    if (Test-Path $path) {
        try { $data = Get-Content $path -Raw -Encoding utf8 | ConvertFrom-Json } catch { $data = $null }
    }
    if ($null -eq $data) { $data = [pscustomobject]@{} }
    if (-not ($data.PSObject.Properties.Name -contains 'mcpServers')) {
        $data | Add-Member -MemberType NoteProperty -Name mcpServers -Value ([pscustomobject]@{}) -Force
    }
    $entry = [pscustomobject]@{ command = $command; args = @() }
    $data.mcpServers | Add-Member -MemberType NoteProperty -Name $serverName -Value $entry -Force
    if ($DryRun) { Say ("   [dry] write " + $path) 'DarkYellow'; return }
    $data | ConvertTo-Json -Depth 12 | Set-Content -Path $path -Encoding utf8
}

# ---------- 语言 ----------
if ($Lang -eq 'ask') {
    Say $T.zh.title 'Cyan'
    Say $T.zh.chooseLang
    $pick = Ask '> ' '1'
    switch ($pick) { '2' { $script:Lang = 'ja' } '3' { $script:Lang = 'en' } default { $script:Lang = 'zh' } }
} else { $script:Lang = $Lang }
$script:Auto = [bool]$Yes

Say ''
Say "== $(T2 'title') ==" 'Cyan'
Say (T2 'langChosen') 'Green'
if ($DryRun) { Say (T2 'dryRun') 'DarkYellow' }
Say ("workspace = " + $script:Root) 'DarkGray'

# ---------- ① 环境 ----------
Head (T2 'envTitle')
$tools = [ordered]@{ python = (Get-Command python -ErrorAction SilentlyContinue); node = (Get-Command node -ErrorAction SilentlyContinue); dotnet = (Get-Command dotnet -ErrorAction SilentlyContinue); git = (Get-Command git -ErrorAction SilentlyContinue) }
foreach ($name in $tools.Keys) {
    if ($tools[$name]) { Say ("   {0,-7} {1}  {2}" -f $name, (T2 'envOk'), $tools[$name].Source) 'Green' }
    else { Say ("   {0,-7} {1}" -f $name, (T2 'envMissing')) 'DarkYellow' }
}
if (-not $tools.python) { throw "python not found — install Python 3.9+ first" }

# ---------- ② ari ----------
Head (T2 'pipTitle')
$ariCmd = Get-Command ari -ErrorAction SilentlyContinue
if ($ariCmd) { Say ('   ' + (T2 'pipSkip') + ' → ' + $ariCmd.Source) 'Green' }
else {
    Say ('   ' + (T2 'pipRun')) 'Gray'
    $code = Run 'python' @('-m', 'pip', 'install', '-e', '.', '--no-build-isolation') (T2 'pipTitle')
    if ($code -ne 0) { Say ('   ' + (T2 'failed') + ' exit=' + $code) 'Red' }
}

# ---------- ③ 账本 ----------
Head (T2 'ledgerTitle')
$ledger = Join-Path $script:Root '.ariadne\ledger.db'
if (Test-Path $ledger) { Say ('   ' + (T2 'ledgerExists') + ': ' + $ledger) 'Green' }
else {
    Say ('   ' + (T2 'ledgerInit')) 'Gray'
    Run 'python' @('-m', 'ari.cli', 'init') (T2 'ledgerTitle') | Out-Null
    if (Test-Path $ledger) { Say ('   created ' + $ledger) 'Green' } else { Say ('   ' + (T2 'failed')) 'Red' }
}

# ---------- ④ MCP ----------
Head (T2 'mcpTitle')
$choice = $Mcp
if ($choice -eq 'ask') {
    if ($script:Auto) { $choice = 'launcher' }
    else {
        Say ('   ' + (T2 'mcpAsk'))
        $pick = Ask '> ' '3'
        switch ($pick) { '1' { $choice = 'claude' } '2' { $choice = 'cursor' } '3' { $choice = 'launcher' } default { $choice = 'none' } }
    }
}

$ascii = ($script:Root -replace '[^A-Za-z0-9]+', '-').Trim('-').ToLower()
if ([string]::IsNullOrWhiteSpace($ascii)) { $ascii = 'workspace' }
$hash = [BitConverter]::ToString([System.Security.Cryptography.SHA1]::Create().ComputeHash(
    [System.Text.Encoding]::UTF8.GetBytes($script:Root.ToLower()))).Replace('-', '').Substring(0, 8).ToLower()
$slug = ($ascii.Substring(0, [Math]::Min(28, $ascii.Length)).Trim('-') + '-' + $hash).Trim('-')
$launcherDir = Join-Path $env:USERPROFILE '.ariadne'
$launcher = Join-Path $launcherDir ("ari-mcp-$slug.cmd")
if ($choice -ne 'none') {
    if (-not (Test-Path $launcherDir)) { if (-not $DryRun) { New-Item -ItemType Directory -Path $launcherDir -Force | Out-Null } }
    # 路径含非 ASCII 时，cmd 批处理按 OEM 代码页解析，纯 ASCII 写会变成 ????。
    # 优先用 8.3 短路径（纯 ASCII），拿不到就按 OEM 代码页写。
    $target = $script:Root
    try {
        $fso = New-Object -ComObject Scripting.FileSystemObject
        $short = $fso.GetFolder($script:Root).ShortPath
        if ($short -match '^[\x20-\x7E]+$') { $target = $short }
    } catch { }
    $bat = "@echo off`r`ncd /d `"$target`"`r`npython -m ari.mcp_server`r`n"
    if ($DryRun) { Say ("   [dry] write " + $launcher) 'DarkYellow' }
    else {
        $oem = [System.Text.Encoding]::GetEncoding([System.Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage)
        [System.IO.File]::WriteAllText($launcher, $bat, $oem)
        Say ('   ' + (T2 'mcpLauncher') + ': ' + $launcher) 'Green'
        Say ('        cd ' + $target) 'DarkGray'
    }
}

switch ($choice) {
    'claude' {
        $cfg = Join-Path $env:APPDATA 'Claude\claude_desktop_config.json'
        Write-JsonConfig $cfg 'ariadne' $launcher
        Say ('   ' + (T2 'mcpWrite') + ': ' + $cfg) 'Green'
    }
    'cursor' {
        $cfg = Join-Path $env:USERPROFILE '.cursor\mcp.json'
        Write-JsonConfig $cfg 'ariadne' $launcher
        Say ('   ' + (T2 'mcpWrite') + ': ' + $cfg) 'Green'
    }
    'launcher' { Say ('   ' + (T2 'mcpLauncher') + ' — ' + 'paste into your client as mcpServers.ariadne.command') 'Gray' }
    default { Say ('   ' + (T2 'mcpSkip')) 'DarkGray' }
}

# ---------- ⑤ keeper ----------
Head (T2 'keeperTitle')
$keeperAnswer = $Keeper
if ($keeperAnswer -eq 'ask') {
    if ($script:Auto) { $keeperAnswer = 'no' }
    else { $keeperAnswer = (Ask ('   ' + (T2 'keeperAsk')) 'n').ToLower() }
}
$keeperProj = Join-Path $script:Root 'tools\LeaseKeeper'
$keeperExe = Join-Path $keeperProj 'bin\Release\net9.0\LeaseKeeper.exe'
if ($keeperAnswer -in @('yes', 'y')) {
    if (-not (Test-Path $keeperExe)) {
        if ($tools.dotnet) {
            Say ('   ' + (T2 'keeperBuild')) 'Gray'
            Run 'dotnet' @('build', '-c', 'Release', '-v', 'q') (T2 'keeperTitle')
        } else { Say '   dotnet missing — keeper skipped' 'DarkYellow' }
    }
    if (Test-Path $keeperExe) {
        if ($DryRun) { Say '   [dry] schtasks /Create /TN YushangLeaseKeeper ...' 'DarkYellow' }
        else {
            & schtasks /Create /TN 'YushangLeaseKeeper' /TR "`"$keeperExe`"" /SC ONLOGON /RL LIMITED /F | Out-Null
            Say ('   ' + (T2 'keeperYes')) 'Green'
        }
    }
} else { Say ('   ' + (T2 'keeperNo')) 'DarkGray' }

# ---------- 完成 ----------
Head (T2 'doneTitle')
Say ('   ' + (T2 'next')) 'Cyan'
Say '     ari                    # TUI：选工作区进面板'
Say '     ari app                # 网页面板'
Say '     ari where              # 确认账本位置'
if ($choice -ne 'none') { Say ('     MCP launcher: ' + $launcher) }
Say '     ari mcp-http           # 多客户端 HTTP MCP（启动行打印真实端口）' 'DarkGray'
Say ''
Say 'README: usage / MCP wiring / lease enforcement — 中文 · 日本語 · English' 'DarkGray'
