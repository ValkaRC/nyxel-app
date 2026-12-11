# aphone probe: checks the Windows surface we cannot test elsewhere.
# No model, no Python, no install. Writes one zip to the Desktop.
$ErrorActionPreference = "Continue"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$desktop = [Environment]::GetFolderPath("Desktop")
if (-not $desktop) { $desktop = "$env:USERPROFILE\Desktop" }
$out = Join-Path $desktop "aphone-probe-$stamp"
New-Item -ItemType Directory -Force -Path $out | Out-Null
$results = [ordered]@{}
function Note($k, $ok, $detail) { $script:results[$k] = @{ ok = $ok; detail = $detail } }
function SaveJson($obj, $name) { $obj | ConvertTo-Json -Depth 8 | Out-File -FilePath (Join-Path $out $name) -Encoding utf8 }

Write-Host ""
Write-Host "aphone probe" -ForegroundColor Cyan
Write-Host "--------------"

# ---------------------------------------------------------------- environment
try {
  $os = Get-CimInstance Win32_OperatingSystem
  $cs = Get-CimInstance Win32_ComputerSystem
  $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
  $env_info = [ordered]@{
    os = $os.Caption
    version = $os.Version
    build = $os.BuildNumber
    arch = $env:PROCESSOR_ARCHITECTURE
    cpu = $cpu.Name
    cores = $cpu.NumberOfCores
    logical = $cpu.NumberOfLogicalProcessors
    ram_gb = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1)
    powershell = $PSVersionTable.PSVersion.ToString()
    dotnet = [Environment]::Version.ToString()
    dpi_scale = $null
    screens = $null
  }
  Add-Type -AssemblyName System.Windows.Forms
  $screens = @()
  foreach ($s in [System.Windows.Forms.Screen]::AllScreens) {
    $screens += @{ device = $s.DeviceName; primary = $s.Primary; bounds = "$($s.Bounds.Width)x$($s.Bounds.Height)" }
  }
  $env_info.screens = $screens
  Note "environment" $true $env_info
  Write-Host "  [1/5] environment" -ForegroundColor Green
} catch {
  Note "environment" $false $_.Exception.Message
  Write-Host "  [1/5] environment FAILED: $($_.Exception.Message)" -ForegroundColor Red
}

# ---------------------------------------------------------------------- voices
try {
  Add-Type -AssemblyName System.Speech
  $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $voices = @()
  foreach ($v in $synth.GetInstalledVoices()) {
    $info = $v.VoiceInfo
    $voices += @{ name = $info.Name; culture = $info.Culture.Name; enabled = $v.Enabled }
  }
  $arabic = $voices | Where-Object { $_.culture -like "ar*" -or $_.name -like "*Arabic*" -or $_.name -like "*العربية*" }
  $wav = Join-Path $out "arabic-voice.wav"
  $spoken = $false
  if ($arabic) {
    try {
      $synth.SelectVoice(@($arabic)[0].name)
      $synth.SetOutputToWaveFile($wav)
      $synth.Speak("اختبار الصوت العربي، عقد اجتماع الخميس الساعة عشرة صباحا")
      $synth.SetOutputToNull()
      $spoken = (Test-Path $wav)
    } catch { $spoken = $false }
  }
  $synth.Dispose()
  Note "voices" $true @{ count = $voices.Count; voices = $voices; arabic = $arabic; arabic_wav_written = $spoken }
  Write-Host "  [2/5] voices: $($voices.Count) installed, $(@($arabic).Count) Arabic" -ForegroundColor Green
} catch {
  Note "voices" $false $_.Exception.Message
  Write-Host "  [2/5] voices FAILED: $($_.Exception.Message)" -ForegroundColor Red
}

# ----------------------------------------------------------------- accessibility
$proc = $null
try {
  Add-Type -AssemblyName UIAutomationClient
  Add-Type -AssemblyName UIAutomationTypes
  $proc = Start-Process notepad.exe -PassThru
  $deadline = (Get-Date).AddSeconds(15)
  while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 400
    $proc.Refresh()
    if ($proc.MainWindowHandle -ne 0) { break }
  }
  if ($proc.MainWindowHandle -eq 0) { throw "notepad window did not appear" }
  Start-Sleep -Milliseconds 800

  $root = [System.Windows.Automation.AutomationElement]::FromHandle($proc.MainWindowHandle)
  $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
  $nodes = New-Object System.Collections.ArrayList
  function Walk($el, $depth) {
    if ($null -eq $el -or $depth -gt 5 -or $nodes.Count -ge 300) { return }
    try { $c = $el.Current } catch { return }
    $patterns = @()
    foreach ($p in @([System.Windows.Automation.ValuePattern]::Pattern,
                     [System.Windows.Automation.TextPattern]::Pattern,
                     [System.Windows.Automation.InvokePattern]::Pattern,
                     [System.Windows.Automation.SelectionPattern]::Pattern,
                     [System.Windows.Automation.ScrollPattern]::Pattern)) {
      $obj = $null
      if ($el.TryGetCurrentPattern($p, [ref]$obj)) { $patterns += $p.ProgrammaticName -replace "PatternIdentifiers.Pattern","" }
    }
    $r = $c.BoundingRectangle
    [void]$nodes.Add(@{
      depth = $depth
      type = $c.ControlType.ProgrammaticName -replace "ControlType.",""
      name = $c.Name
      automation_id = $c.AutomationId
      class = $c.ClassName
      enabled = $c.IsEnabled
      focusable = $c.IsKeyboardFocusable
      focused = $c.HasKeyboardFocus
      patterns = $patterns
      bounds = @{ x = [int]$r.X; y = [int]$r.Y; w = [int]$r.Width; h = [int]$r.Height }
    })
    $child = $walker.GetFirstChild($el)
    while ($null -ne $child) {
      Walk $child ($depth + 1)
      $child = $walker.GetNextSibling($child)
    }
  }
  Walk $root 0
  SaveJson $nodes "uia-tree.json"
  $edit = $nodes | Where-Object { $_.type -eq "Edit" -or $_.type -eq "Document" } | Select-Object -First 1
  Note "uia_tree" $true @{ nodes = $nodes.Count; window_title = $root.Current.Name; first_input = $edit }
  Write-Host "  [3/5] accessibility: $($nodes.Count) nodes, first input = $($edit.type) '$($edit.name)'" -ForegroundColor Green
} catch {
  Note "uia_tree" $false $_.Exception.Message
  Write-Host "  [3/5] accessibility FAILED: $($_.Exception.Message)" -ForegroundColor Red
}

# ------------------------------------------------------------------ typing arabic
$arabic_text = "عقد اجتماع الخميس الساعة ١٠ صباحًا"
try {
  if (-not $root) { throw "no window to type into" }
  $el = $null
  foreach ($n in $nodes) {
    if ($n.type -eq "Edit" -or $n.type -eq "Document") { $el = $n; break }
  }
  if (-not $el) { throw "no edit control found" }
  $cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::AutomationIdProperty, $el.automation_id)
  $target = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
  if (-not $target) { throw "could not re-find the edit control" }
  $target.SetFocus()
  Start-Sleep -Milliseconds 500
  $used = ""
  $ok = $false
  $vp = $null
  if ($target.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
    $vp.SetValue($arabic_text)
    $used = "ValuePattern"
    Start-Sleep -Milliseconds 400
    $ok = ($vp.Current.Value -eq $arabic_text)
  }
  if (-not $ok) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.Clipboard]::SetText($arabic_text)
    [System.Windows.Forms.SendKeys]::SendWait("^v")
    Start-Sleep -Milliseconds 800
    $used = "clipboard+ctrl-v"
    $tp = $null
    if ($target.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$tp)) {
      $ok = $tp.DocumentRange.GetText(-1).Contains("عقد اجتماع")
    }
  }
  Add-Type -AssemblyName System.Drawing
  $b = $target.Current.BoundingRectangle
  $bmp = New-Object System.Drawing.Bitmap([int]$b.Width, [int]$b.Height)
  $g = [System.Drawing.Graphics]::FromImage($bmp)
  $g.CopyFromScreen([int]$b.X, [int]$b.Y, 0, 0, $bmp.Size)
  $shot = Join-Path $out "notepad-typed.png"
  $bmp.Save($shot, [System.Drawing.Imaging.ImageFormat]::Png)
  $g.Dispose(); $bmp.Dispose()
  Note "typing" $ok @{ method = $used; text = $arabic_text; read_back_ok = $ok; screenshot = "notepad-typed.png" }
  if ($ok) { Write-Host "  [4/5] typing: OK via $used" -ForegroundColor Green }
  else { Write-Host "  [4/5] typing: text did not read back" -ForegroundColor Yellow }
} catch {
  Note "typing" $false $_.Exception.Message
  Write-Host "  [4/5] typing FAILED: $($_.Exception.Message)" -ForegroundColor Red
}

# ---------------------------------------------------------------------- cleanup
try {
  if ($proc -and -not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
} catch { }

# ------------------------------------------------------------------------- zip
try {
  SaveJson $results "results.json"
  $passed = @($results.Keys | Where-Object { $results[$_].ok -eq $true }).Count
  $failed = @($results.Keys | Where-Object { $results[$_].ok -eq $false }).Count
  $summary = @{ passed = $passed; failed = $failed; failed_checks = @($results.Keys | Where-Object { $results[$_].ok -eq $false }) }
  SaveJson $summary "summary.json"
  $zip = Join-Path $desktop "aphone-probe-$stamp.zip"
  Compress-Archive -Path (Join-Path $out "*") -DestinationPath $zip -Force
  Write-Host "  [5/5] done: $passed passed, $failed failed" -ForegroundColor Green
  Write-Host ""
  Write-Host "ZIP: $zip" -ForegroundColor Cyan
  Write-Host "ابعت الملف ده على واتساب." -ForegroundColor Cyan
} catch {
  Write-Host "zip FAILED: $($_.Exception.Message)" -ForegroundColor Red
}
Write-Host ""
