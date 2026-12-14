param(
    [int]$Port = 8000,
    [string]$Url = "http://localhost:8000",
    [int]$TimeoutSeconds = 600
)

# Wait until the backend port accepts connections, then open the browser once.
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)

while ((Get-Date) -lt $deadline) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $client.Connect("127.0.0.1", $Port)
        $client.Close()
        if ($Url) { Start-Process $Url | Out-Null }
        exit 0
    }
    catch {
        if ($client) { $client.Close() }
        Start-Sleep -Milliseconds 800
    }
}

exit 1
