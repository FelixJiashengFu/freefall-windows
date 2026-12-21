# Security

Freefall can see your screen and, in `--live` mode, control your mouse and keyboard. Treat it like any tool with those powers.

## Reporting a vulnerability

Please report privately to the maintainers (open a private security advisory on the repository once it is public). Do not open a public issue for vulnerabilities. We aim to reply within 7 days.

## What the project guarantees

- **Disclosure first.** The app streams the whole screen to the model you pick by default and says so on one screen, accepted once, before any frame is sent; the menu bar shows what is sent and to whom while it runs. Private mode sends one app only. The command line injects nothing unless you pass `--live` and confirm at the prompt.
- **Kill switch.** Esc twice within 1 s stops the run and releases held keys. Real mouse or keyboard input pauses the agent. `--live` refuses to start if the listen-only input tap cannot be installed.
- **Confirmation for irreversible actions.** Sending a message or email, deleting, purchases and payments, and entering credentials ask first (the user can turn confirmations off). See the Safety section of the README.
- **Passwords stay out.** Password and secure text field values are never read or sent.
- **No remote telemetry.** Timing logs are local JSONL files under `runs/`. Nothing is sent anywhere except the model and decision providers you configure.
- **No keys on disk.** Keys are read from environment variables at call time. Config files only name the variable. Logs record variable names, never values. Provider error messages are reduced to the error text.
- **Pinned dependencies.** Exact versions in `pyproject.toml`.

## Windows-specific guarantees

- **Per-user DPAPI key storage.** The Windows desktop companion encrypts saved API keys with Windows DPAPI (`CryptProtectData`, `CRYPTPROTECT_UI_FORBIDDEN`) in `%LOCALAPPDATA%\Freefall\keys.dpapi` and preserves unreadable files as `.corrupt` rather than silently overwriting them. Plaintext keys are injected only into the local loopback `freefall serve` child process environment.
- **Explicit Drive consent & UIPI disclosure.** Drive mode (`SendInput`) requires explicit consent before real mouse/keyboard injection. Before the first frame, the native client discloses the sharing scope (Full Screen or Private target app) and notes that elevated (Administrator) windows block low-level `Esc×2` hooks due to Windows UIPI.
- **Safe app launcher & shell obfuscation checks.** `open "Name"` refuses URL schemes, UNC paths, drive-relative paths, parent traversal, trailing dots/spaces, shell metacharacters, and arbitrary script/control-panel extensions. The Windows deny gate normalizes `%COMSPEC%`, `$env:ComSpec`, caret/backtick escapes, inline quotes, cmd split variables, PowerShell string concatenation, and `-EncodedCommand` prefixes/aliases.
- **Bounded bridge & log hygiene.** The `--stdio` bridge caps base64 audio payloads at 32 MiB, and the desktop brain supervisor redacts secrets and rotates `brain.log` at 5 MiB.

## What you should know

- Screenshots of your screen are sent to the model provider you choose, and to the decision provider for risk and verification checks. Use a local server (`ollama:`, `lmstudio:`) if that is not acceptable.
- `runs/*.jsonl` contains the prompts, typed text and model output. Keep it private.
- Exclude apps from capture with `--exclude-app <bundle id>` (for example a password manager).
- Grant Screen Recording, Accessibility and Input Monitoring only to the terminal you run it from.
