param(
    [string]$Printer,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Files
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

if (-not $Files -or $Files.Count -eq 0) { Write-Output "ERROR: no files"; exit 1 }

$doc = New-Object System.Drawing.Printing.PrintDocument
$doc.PrinterSettings.PrinterName = $Printer
if (-not $doc.PrinterSettings.IsValid) { Write-Output "ERROR: printer invalid: $Printer"; exit 1 }
foreach ($p in $doc.PrinterSettings.PaperSizes) {
    if ($p.PaperName -match 'A4') { $doc.DefaultPageSettings.PaperSize = $p; break }
}
$doc.DefaultPageSettings.Landscape = $false
$doc.DefaultPageSettings.Margins = New-Object System.Drawing.Printing.Margins 0, 0, 0, 0
$doc.OriginAtMargins = $false

$script:imgs = @()
foreach ($f in $Files) {
    $loaded = $false
    for ($try = 0; $try -lt 5 -and -not $loaded; $try++) {
        try {
            if (Test-Path $f) {
                $script:imgs += [System.Drawing.Image]::FromFile((Resolve-Path $f).Path)
                $loaded = $true
            }
        } catch {
            Start-Sleep -Milliseconds 400
        }
    }
    if (-not $loaded) { Start-Sleep -Milliseconds 600; Start-Sleep -Milliseconds 0 }
}
if ($script:imgs.Count -eq 0) { Write-Output "ERROR: no valid images"; exit 1 }

$script:idx = 0
$doc.add_PrintPage({
    param($sender, $e)
    $e.Graphics.CompositingQuality = [System.Drawing.Drawing2D.CompositingQuality]::HighQuality
    $e.Graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $e.Graphics.DrawImage($script:imgs[$script:idx], $e.PageBounds)
    $script:idx++
    $e.HasMorePages = ($script:idx -lt $script:imgs.Count)
})

try {
    $doc.Print()
    Write-Output ("OK " + $script:imgs.Count)
} catch {
    Write-Output ("FAIL " + $_.Exception.Message)
    exit 1
}
foreach ($i in $script:imgs) { $i.Dispose() }
