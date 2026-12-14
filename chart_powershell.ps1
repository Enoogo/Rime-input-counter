# chart_powershell.ps1 - Fallback chart generator (same output as plot_input_count.py)
# Used automatically when Python 3 is not available. Reads input_count.txt (daily summary,
# authoritative) + input_count_raw.txt (minute raw) and writes an HTML chart with
# day/by-day/by-minute scale tabs and a hover tooltip.
param(
  [string]$SummaryPath = (Join-Path $PSScriptRoot 'input_count.txt'),
  [string]$RawPath = (Join-Path $PSScriptRoot 'input_count_raw.txt'),
  [string]$OutputPath = (Join-Path $PSScriptRoot 'input_count_chart.html')
)

$ErrorActionPreference = 'Stop'
$COLOR_WORDS = '#2563eb'
$COLOR_KEYS = '#f59e0b'
$WEEKDAY_COLORS = @(
  'rgba(255,215,0,0.10)',
  'rgba(192,192,192,0.10)',
  'rgba(188,39,49,0.10)',
  'rgba(128,0,128,0.10)',
  'rgba(65,105,225,0.10)',
  'rgba(46,204,113,0.10)',
  'rgba(0,0,0,0.10)'
)
$MAX_DAY = 365
# Static no-JS fallback SVG length cap; the live chart is drawn by JS with ALL points.
$MAX_MIN = 300

function Fmt($n) {
  try { return ('{0:N0}' -f [math]::Floor([double]$n)) } catch { return [string]$n }
}

function NiceMax($value) {
  $v = 0.0
  try { $v = [double]$value } catch { return 10 }
  if ($v -le 0) { return 10 }
  $exp = [math]::Floor([math]::Log10($v))
  $base = [math]::Pow(10, $exp)
  foreach ($mult in @(1, 2, 5, 10)) {
    if ($v -le ($mult * $base)) { return [int]($mult * $base) }
  }
  return [int](10 * $base)
}

function Read-Summary([string]$path) {
  $r = @{ start = ''; tw = 0; tk = 0; days = @{} }
  if (-not (Test-Path -LiteralPath $path)) { return $r }
  $dayRe = [regex]'^\s*day=(\d{8})\s+day_words=(-?\d+)\s+day_keys=(-?\d+)\s*$'
  $totalRe = [regex]'^\s*total_words=(-?\d+)\s+total_keys=(-?\d+)\s*$'
  $startRe = [regex]'^\s*start_iso=(\S.*)$'
  foreach ($raw in [System.IO.File]::ReadAllLines($path)) {
    $line = $raw.Trim()
    $m = $dayRe.Match($line)
    if ($m.Success) { $r.days[$m.Groups[1].Value] = @([int]$m.Groups[2].Value, [int]$m.Groups[3].Value); continue }
    $m = $totalRe.Match($line)
    if ($m.Success) { $r.tw = [int]$m.Groups[1].Value; $r.tk = [int]$m.Groups[2].Value; continue }
    $m = $startRe.Match($line)
    if ($m.Success -and $r.start -eq '') { $r.start = $m.Groups[1].Value.Trim() }
  }
  return $r
}

function Read-Raw([string]$path) {
  $minutes = @{}
  $re = [regex]'^\s*e=(\d{12})\s+w=(-?\d+)\s+k=(-?\d+)\s*$'
  $tmpPath = [System.IO.Path]::ChangeExtension($path, '.tmp')
  # 分钟级数据：新版每月一个文件 input_count_raw\YYYYMM.txt；旧版单文件 input_count_raw.txt；
  # 另外还有当前分钟的流水 .tmp。三者都读，谁在就读谁（先换 lua / 先迁移都不会丢数据）。
  $folder = [System.IO.Path]::ChangeExtension($path, [NullString]::Value)
  $monthFiles = @()
  if (Test-Path -LiteralPath $folder -PathType Container) {
    $monthFiles = @(Get-ChildItem -LiteralPath $folder -Filter '*.txt' | Sort-Object Name | ForEach-Object { $_.FullName })
  }
  foreach ($src in (@($monthFiles) + @($path, $tmpPath))) {
    if (-not (Test-Path -LiteralPath $src)) { continue }
    foreach ($raw in [System.IO.File]::ReadAllLines($src)) {
      $m = $re.Match($raw.Trim())
      if (-not $m.Success) { continue }
      $key = $m.Groups[1].Value
      $w = [int]$m.Groups[2].Value
      $k = [int]$m.Groups[3].Value
      if ($minutes.ContainsKey($key)) {
        $minutes[$key] = @(($minutes[$key][0] + $w), ($minutes[$key][1] + $k))
      } else {
        $minutes[$key] = @($w, $k)
      }
    }
  }
  return $minutes
}

function Aggregate($minutes, [int]$width) {
  $acc = @{}
  foreach ($key in $minutes.Keys) {
    $b = $key.Substring(0, $width)
    $v = $minutes[$key]
    if ($acc.ContainsKey($b)) { $acc[$b] = @(($acc[$b][0] + $v[0]), ($acc[$b][1] + $v[1])) }
    else { $acc[$b] = @($v[0], $v[1]) }
  }
  return $acc
}

function Key-ToDate([string]$key, [string]$kind) {
  if ($kind -eq 'day') { return [datetime]::ParseExact($key, 'yyyyMMdd', $null) }
  else { return [datetime]::ParseExact($key, 'yyyyMMddHHmm', $null) }
}

function Date-ToKey([datetime]$d, [string]$kind) {
  if ($kind -eq 'day') { return $d.ToString('yyyyMMdd') }
  else { return $d.ToString('yyyyMMddHHmm') }
}

function Make-Items($map, [int]$maxn, [string]$kind) {
  $items = New-Object System.Collections.Generic.List[object]
  $keys = @($map.Keys | Sort-Object)
  if ($keys.Count -eq 0) { return $items }
  if ($kind -eq 'day') { $step = [timespan]::FromDays(1) }
  else { $step = [timespan]::FromMinutes(1) }
  $lastD = Key-ToDate $keys[-1] $kind
  $firstD = Key-ToDate $keys[0] $kind
  $earliest = $lastD.AddTicks(-($step.Ticks * ($maxn - 1)))
  $startD = $firstD
  if ($firstD -lt $earliest) { $startD = $earliest }
  $cur = $startD
  while ($cur -le $lastD) {
    $key = Date-ToKey $cur $kind
    $w = 0; $kk = 0
    if ($map.ContainsKey($key)) { $w = $map[$key][0]; $kk = $map[$key][1] }
    $lab = ''; $tlabel = ''; $dlab = ''
    if ($kind -eq 'day') {
      $lab = '{0}-{1}' -f $key.Substring(4,2), $key.Substring(6,2)
      $tlabel = '{0}-{1}-{2}' -f $key.Substring(0,4), $key.Substring(4,2), $key.Substring(6,2)
    } else {
      $lab = '{0}:{1}' -f $key.Substring(8,2), $key.Substring(10,2)
      $tlabel = '{0}-{1}-{2} {3}:{4}' -f $key.Substring(0,4), $key.Substring(4,2), $key.Substring(6,2), $key.Substring(8,2), $key.Substring(10,2)
      # 日期只标在每天 0:00 的数据点正下方（= 此点以右当天数据的日期）
      if ($key.Substring(8,4) -eq '0000') {
        $dlab = '{0}-{1}-{2}' -f $key.Substring(0,4), $key.Substring(4,2), $key.Substring(6,2)
      }
    }
    $items.Add([pscustomobject]@{ Key = $key; W = $w; K = $kk; Lab = $lab; TLabel = $tlabel; DateLab = $dlab })
    $cur = $cur.Add($step)
  }
  return $items
}

function Text-W([string]$s) {
  # rough 11px text width: ASCII ~0.62em, CJK ~1em (x-axis anti-overlap sizing)
  $w = 0.0
  foreach ($ch in $s.ToCharArray()) {
    if ([int]$ch -gt 0x2E80) { $w += 11.0 } else { $w += 6.82 }
  }
  return $w
}

function Build-Svg($items, [switch]$withDates) {
  $n = $items.Count
  $width = 1000; $height = 430
  $ml = 78; $mr = 78; $mt = 58; $mb = 64
  $pw = $width - $ml - $mr
  $ph = $height - $mt - $mb
  $wmax = NiceMax (($items | Measure-Object -Property W -Maximum).Maximum)
  $kmax = NiceMax (($items | Measure-Object -Property K -Maximum).Maximum)

  $out = New-Object System.Collections.Generic.List[string]
  $out.Add(('<svg class="chart" viewBox="0 0 {0} {1}" xmlns="http://www.w3.org/2000/svg" preserveAspectRatio="xMidYMid meet">' -f $width, $height))

  $steps = 5
  for ($s = 0; $s -le $steps; $s++) {
    $frac = $s / [double]$steps
    $y = $mt + $ph * (1.0 - $frac)
    $out.Add(('<line x1="{0}" y1="{1:F1}" x2="{2}" y2="{3:F1}" stroke="#e5e7eb" stroke-width="1"/>' -f $ml, $y, ($ml + $pw), $y))
    $out.Add(('<text x="{0}" y="{1:F1}" class="yl yl-left" text-anchor="end">{2}</text>' -f ($ml - 10), ($y + 4), (Fmt ($wmax * $frac))))
    $out.Add(('<text x="{0}" y="{1:F1}" class="yl yl-right" text-anchor="start">{2}</text>' -f ($ml + $pw + 10), ($y + 4), (Fmt ($kmax * $frac))))
  }
  $out.Add(('<line x1="{0}" y1="{1}" x2="{2}" y2="{3}" stroke="#9ca3af" stroke-width="1.2"/>' -f $ml, ($mt + $ph), ($ml + $pw), ($mt + $ph)))

  $yTime = $mt + $ph + 22
  $yDate = $mt + $ph + 42

  # day separators + date labels (under each day's 0:00 point = date of data to its right)
  # day separators + date labels; labels are only emitted when the previous one is far enough
  # away, so they never overlap even when the bucket is a whole day (every point is 0:00)
  if ($withDates) {
    $lastRight = $null
    for ($i = 0; $i -lt $n; $i++) {
      $dlab = [string]$items[$i].DateLab
      if (-not $dlab) { continue }
      if ($n -le 1) { $x = $ml + $pw * 0.5 } else { $x = $ml + $pw * [double]$i / [double]($n - 1) }
      $out.Add(('<line x1="{0:F1}" y1="{1}" x2="{0:F1}" y2="{2}" stroke="#d1d5db" stroke-width="1" stroke-dasharray="3 4"/>' -f $x, $mt, ($mt + $ph)))
      $half = (Text-W $dlab) / 2.0
      if (($null -eq $lastRight) -or (($x - $half) -ge ($lastRight + 8))) {
        $out.Add(('<text x="{0:F1}" y="{1}" class="xl xd" text-anchor="middle">{2}</text>' -f $x, $yDate, [System.Net.WebUtility]::HtmlEncode($dlab)))
        $lastRight = $x + $half
      }
    }
  }

  # time ticks: stride from real text width vs point spacing -> never overlaps at any class width
  $dx = if ($n -gt 1) { [double]$pw / [double]($n - 1) } else { [double]$pw }
  $maxW = 0.0
  foreach ($it in $items) { $tw = Text-W ([string]$it.Lab); if ($tw -gt $maxW) { $maxW = $tw } }
  if ($dx -le 0) { $stride = [math]::Max(1, $n) } else { $stride = [math]::Max(1, [int][math]::Ceiling(($maxW + 12) / $dx)) }
  if ($stride -gt $n) { $stride = [math]::Max(1, $n) }
  for ($i = 0; $i -lt $n; $i += $stride) {
    if ($n -le 1) { $x = $ml + $pw * 0.5 } else { $x = $ml + $pw * [double]$i / [double]($n - 1) }
    $out.Add(('<text x="{0:F1}" y="{1}" class="xl" text-anchor="middle">{2}</text>' -f $x, $yTime, $items[$i].Lab))
  }

  $kpts = New-Object System.Collections.Generic.List[string]
  $wpts = New-Object System.Collections.Generic.List[string]
  for ($i = 0; $i -lt $n; $i++) {
    if ($n -le 1) { $x = $ml + $pw * 0.5 } else { $x = $ml + $pw * [double]$i / [double]($n - 1) }
    $yk = $mt + $ph * (1.0 - [double]$items[$i].K / [double]$kmax)
    $yw = $mt + $ph * (1.0 - [double]$items[$i].W / [double]$wmax)
    $kpts.Add(('{0:F1},{1:F1}' -f $x, $yk))
    $wpts.Add(('{0:F1},{1:F1}' -f $x, $yw))
  }
  $out.Add(('<polyline points="{0}" fill="none" stroke="{1}" stroke-width="2" stroke-linejoin="round"/>' -f ($kpts -join ' '), $COLOR_KEYS))
  $out.Add(('<polyline points="{0}" fill="none" stroke="{1}" stroke-width="2.5" stroke-linejoin="round"/>' -f ($wpts -join ' '), $COLOR_WORDS))

  # visible dots
  for ($i = 0; $i -lt $n; $i++) {
    if ($n -le 1) { $x = $ml + $pw * 0.5 } else { $x = $ml + $pw * [double]$i / [double]($n - 1) }
    $yk = $mt + $ph * (1.0 - [double]$items[$i].K / [double]$kmax)
    $yw = $mt + $ph * (1.0 - [double]$items[$i].W / [double]$wmax)
    $out.Add(('<circle cx="{0:F1}" cy="{1:F1}" r="3.2" fill="{2}"/>' -f $x, $yk, $COLOR_KEYS))
    $out.Add(('<circle cx="{0:F1}" cy="{1:F1}" r="3.2" fill="{2}"/>' -f $x, $yw, $COLOR_WORDS))
  }

  # hover hit areas (transparent, carry data for the JS tooltip)
  for ($i = 0; $i -lt $n; $i++) {
    if ($n -le 1) { $x = $ml + $pw * 0.5 } else { $x = $ml + $pw * [double]$i / [double]($n - 1) }
    $yk = $mt + $ph * (1.0 - [double]$items[$i].K / [double]$kmax)
    $yw = $mt + $ph * (1.0 - [double]$items[$i].W / [double]$wmax)
    $tl = [System.Net.WebUtility]::HtmlEncode($items[$i].TLabel)
    $attrs = 'data-label="{0}" data-w="{1}" data-k="{2}"' -f $tl, (Fmt $items[$i].W), (Fmt $items[$i].K)
    $out.Add(('<circle class="hit" cx="{0:F1}" cy="{1:F1}" r="14" {2}/>' -f $x, $yw, $attrs))
    $out.Add(('<circle class="hit" cx="{0:F1}" cy="{1:F1}" r="14" {2}/>' -f $x, $yk, $attrs))
  }

  $out.Add(('<line x1="{0}" y1="24" x2="{1}" y2="24" stroke="{2}" stroke-width="3"/>' -f $ml, ($ml + 28), $COLOR_WORDS))
  $out.Add(('<text x="{0}" y="29" class="legend">上屏字数（左轴）</text>' -f ($ml + 36)))
  $out.Add(('<line x1="{0}" y1="24" x2="{1}" y2="24" stroke="{2}" stroke-width="3"/>' -f ($ml + 190), ($ml + 218), $COLOR_KEYS))
  $out.Add(('<text x="{0}" y="29" class="legend">按键数（右轴）</text>' -f ($ml + 226)))
  $out.Add(('<text x="{0}" y="{1}" class="axis-title" text-anchor="middle">字</text>' -f ($ml - 44), ($mt - 12)))
  $out.Add(('<text x="{0}" y="{1}" class="axis-title" text-anchor="middle">键</text>' -f ($ml + $pw + 46), ($mt - 12)))
  $out.Add('</svg>')
  return ($out -join "`n")
}

function New-Card([string]$k, [string]$v, [string]$note) {
  $nh = ''
  if ($note) { $nh = ' <small>' + [System.Net.WebUtility]::HtmlEncode($note) + '</small>' }
  return '<div class="card"><div class="k">' + [System.Net.WebUtility]::HtmlEncode($k) + '</div><div class="v">' + $v + $nh + '</div></div>'
}

try {
    $summary = Read-Summary $SummaryPath
    $minutes = Read-Raw $RawPath
    $summaryName = $SummaryPath; $rawName = $RawPath
    if ($minutes.Count -eq 0) { Write-Output ('NOTE: raw file not found or empty: ' + $RawPath) }

  $rawDays = Aggregate $minutes 8
  # day map: summary (authoritative) wins over raw
  $dayMap = @{}
  foreach ($k in $rawDays.Keys) { $dayMap[$k] = $rawDays[$k] }
  foreach ($k in $summary.days.Keys) { $dayMap[$k] = $summary.days[$k] }

  $tw = $summary.tw; $tk = $summary.tk
  if ($tw -eq 0 -and $tk -eq 0) {
    $tw = ($dayMap.Values | ForEach-Object { $_[0] } | Measure-Object -Sum).Sum
    $tk = ($dayMap.Values | ForEach-Object { $_[1] } | Measure-Object -Sum).Sum
  }

  $dayaggItems = Make-Items $rawDays $MAX_DAY 'day'
  $minItems = Make-Items $minutes $MAX_MIN 'min'
  # 卡片汇总用「有数据」的观测值，避免被补 0 的空档拉低
  $dayObs = New-Object System.Collections.Generic.List[object]
  foreach ($k in $dayMap.Keys) {
    $dayObs.Add([pscustomobject]@{ W = $dayMap[$k][0]; K = $dayMap[$k][1]; Key = $k })
  }

  $cards = New-Object System.Collections.Generic.List[string]
  $todayKey = (Get-Date).ToString('yyyyMMdd')
  if ($dayMap.ContainsKey($todayKey)) {
    $cards.Add((New-Card '今天' ((Fmt $dayMap[$todayKey][0]) + ' <small>字 / ' + (Fmt $dayMap[$todayKey][1]) + ' 键</small>') ''))
  } else {
    $cards.Add((New-Card '今天' '<small>尚未记录</small>' ''))
  }
  $cards.Add((New-Card '记录天数' (Fmt $dayMap.Count) '天'))
  $cards.Add((New-Card '累计上屏' (Fmt $tw) '字'))
  $cards.Add((New-Card '累计按键' (Fmt $tk) '键'))
  # 2026-10-24：按要求删掉「日均上屏」「日均按键」两张卡片（连同它们的计算代码）
  $cards.Add((New-Card '分钟级记录' (Fmt $minutes.Count) '条'))

  $daggSvg = Build-Svg $dayaggItems
  $daggSvg = $daggSvg.Replace('<svg class="chart"', '<svg id="dagsvg" class="chart"')
  $minRawArr = New-Object System.Collections.Generic.List[string]
  foreach ($mk in ($minutes.Keys | Sort-Object)) {
    $minRawArr.Add(('[{0},{1},{2}]' -f ('"' + $mk + '"'), $minutes[$mk][0], $minutes[$mk][1]))
  }
  $minRawJson = '[' + ($minRawArr -join ',') + ']'
  $fallbackSvg = Build-Svg $minItems -withDates
  $fallbackSvg = $fallbackSvg.Replace('<svg class="chart"', '<svg id="minsvg" class="chart"')
  # 日期 -> 星期（0=周日 … 6=周六，周日为每星期第一天）：.NET DayOfWeek 本身就是 Sunday=0
  $wdParts = New-Object System.Collections.Generic.List[string]
  if ($minutes.Count -gt 0) {
    $mKeys = @($minutes.Keys | Sort-Object)
    $dCur = [datetime]::ParseExact($mKeys[0].Substring(0, 8), 'yyyyMMdd', $null)
    $dEnd = [datetime]::ParseExact($mKeys[-1].Substring(0, 8), 'yyyyMMdd', $null)
    while ($dCur -le $dEnd) {
      $wdParts.Add(('"{0}":{1}' -f $dCur.ToString('yyyyMMdd'), ([int]$dCur.DayOfWeek)))
      $dCur = $dCur.AddDays(1)
    }
  }
  $rows = foreach ($d in ($dayObs | Sort-Object Key -Descending)) {
    $tl = '{0}-{1}-{2}' -f $d.Key.Substring(0,4), $d.Key.Substring(4,2), $d.Key.Substring(6,2)
    '<tr><td>{0}</td><td>{1}</td><td>{2}</td></tr>' -f $tl, (Fmt $d.W), (Fmt $d.K)
  }
  $ui = Join-Path $PSScriptRoot 'chart_ui'
  function Read-Asset($name) { [IO.File]::ReadAllText((Join-Path $ui $name)) }
  $config = Join-Path $PSScriptRoot 'settings.yaml'
  if (!(Test-Path -LiteralPath $config)) { Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'settings.example.yaml') -Destination $config }
  $fields = @{
    CSS = Read-Asset 'style.css'
    FONT = [Convert]::ToBase64String([IO.File]::ReadAllBytes((Join-Path $ui 'symbols.woff2')))
    SCRIPT = (Read-Asset 'chart.js').Replace('// SETTINGS_JS', (Read-Asset 'settings.js'))
    CONFIG = [Convert]::ToBase64String([IO.File]::ReadAllBytes($config))
    TOKEN = ''
    CARDS = $cards -join ''
    ROWS = $rows -join ''
    COUNT = $dayObs.Count
    DAY = $daggSvg
    MINUTE = $fallbackSvg
    GENERATED = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    START = [Net.WebUtility]::HtmlEncode([string]$summary.start)
    SUMMARY = [Net.WebUtility]::HtmlEncode($summaryName)
    RAW = [Net.WebUtility]::HtmlEncode([IO.Path]::ChangeExtension($rawName, [NullString]::Value))
    COLORS = ConvertTo-Json -InputObject $WEEKDAY_COLORS -Compress
    WEEKDAY = '{' + ($wdParts -join ',') + '}'
    MIN_RAW = $minRawJson
  }
  $doc = [regex]::Replace((Read-Asset 'template.html'), '@@([A-Z_]+)@@', {
    param($m)
    [string]$fields[$m.Groups[1].Value]
  }).Replace('__CW__', $COLOR_WORDS).Replace('__CK__', $COLOR_KEYS)
  $outFull = [System.IO.Path]::GetFullPath($OutputPath)
  $outDir = Split-Path -Parent $outFull
  if ($outDir -and -not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
  [System.IO.File]::WriteAllText($outFull, $doc, [System.Text.UTF8Encoding]::new($false))

  $size = (Get-Item -LiteralPath $OutputPath).Length
  Write-Output ('OK: ' + $minutes.Count + ' minute bucket(s) -> ' + $OutputPath)
  Write-Output ('OK: chart written: ' + $OutputPath + ' (' + $size + ' bytes)')
  if ($size -lt 500) { Write-Output 'ERROR: chart file too small'; exit 1 }
  exit 0
} catch {
  Write-Output ('ERROR: ' + $_.Exception.Message)
  exit 1
}
