$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$target = Join-Path $root '.env'
if (Test-Path -LiteralPath $target) { throw '.env already exists' }
function New-Secret([int]$Length, [switch]$Padding) {
    $bytes = New-Object byte[] $Length
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $random.GetBytes($bytes) } finally { $random.Dispose() }
    $secret = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_')
    if ($Padding) { return $secret }
    return $secret.TrimEnd('=')
}
$values = @{
    POSTGRES_PASSWORD = New-Secret 24
    RABBITMQ_PASSWORD = New-Secret 24
    FLOWFORGE_KEY = New-Secret 32 -Padding
    DEMO_PASSWORD = New-Secret 24
    DEMO_WEBHOOK_TOKEN = New-Secret 32
}
$lines = Get-Content -LiteralPath (Join-Path $root '.env.example') | ForEach-Object {
    $key = ($_ -split '=', 2)[0]
    if ($values.ContainsKey($key)) { "$key=$($values[$key])" } else { $_ }
}
$stream = [IO.File]::Open($target, [IO.FileMode]::CreateNew)
try {
    $writer = [IO.StreamWriter]::new($stream)
    try { $writer.WriteLine(($lines -join "`n")) } finally { $writer.Dispose() }
} finally { $stream.Dispose() }
Write-Output 'Created .env. The local login and webhook credentials are stored there.'

