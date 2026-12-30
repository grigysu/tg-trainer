# Starts the small model that finds notes by meaning. Stop it with Ctrl+C.
#   .\scripts\start_embeddings.ps1
param(
    [string]$Model = "models\snowflake-arctic-embed-l-v2.0-f16.gguf",
    [string]$Pooling = "cls",  # how the model was trained; the Armenian model from Metric-AI needs "mean"
    [int]$Context = 8192,
    [int]$Port = 8081
)
Set-Location (Split-Path $PSScriptRoot -Parent)
& .\llama.cpp\llama-server.exe --model $Model --embedding --pooling $Pooling --ctx-size $Context --batch-size $Context --ubatch-size $Context --parallel 4 --n-gpu-layers 99 --host 127.0.0.1 --port $Port
