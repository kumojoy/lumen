# Desktop: let kumo reach Ollama (Windows 11)

Run at the desktop itself, not over SSH (Ollama over SSH can't reach the GPU).

1. Start Ollama from the Start menu, then in PowerShell:
   `curl.exe http://127.0.0.1:11434/api/tags`
   If that fails: `Get-Content $env:LOCALAPPDATA\Ollama\server.log -Tail 50`
2. Listen on the LAN too (localhost keeps working):
   `setx OLLAMA_HOST 0.0.0.0`, then quit Ollama from the tray and start it again.
3. Firewall, in an **Administrator** PowerShell:
   `New-NetFirewallRule -DisplayName "Ollama from kumo" -Direction Inbound -Protocol TCP -LocalPort 11434 -RemoteAddress 192.168.0.21 -Profile Private -Action Allow`
4. Check from kumo: `curl http://192.168.0.24:11434/api/tags`
