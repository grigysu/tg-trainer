# Starts the local model with llama.cpp. Stop it with Ctrl+C.
#   .\scripts\start_llm.ps1
#   .\scripts\start_llm.ps1 -Model models\other.gguf
param(
    [string]$Model = "models\gemma-4-12b-it-qat-q4_0.gguf",
    [string]$Vision = "models\mmproj-gemma-4-12b-it-qat-q4_0.gguf",  # reads pictures, optional
    [int]$ImageTokens = 1120, # detail per picture
    [int]$Context = 16384,   # tokens for one request
    [int]$Parallel = 2,      # requests at the same time
    [int]$CacheMB = 1024,    # normal memory for recent prompts; the default of llama.cpp is 8192
    [int]$Port = 8080
)
Set-Location (Split-Path $PSScriptRoot -Parent)
$See = if (Test-Path $Vision) { @("--mmproj", $Vision, "--image-min-tokens", $ImageTokens, "--image-max-tokens", $ImageTokens) } else { @() }
& .\llama.cpp\llama-server.exe --model $Model --ctx-size ($Context * $Parallel) --n-gpu-layers 99 --parallel $Parallel --host 127.0.0.1 --port $Port --cache-ram $CacheMB @See
