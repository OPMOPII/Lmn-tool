# Lmn Tool

**Lmn Tool Smart Developer Environment Manager** — a modular, extensible command-line developer environment manager & toolbox for **Termux** and **Linux**, built with Python's standard library (zero external runtime dependencies).

## Quick Install (Termux & Linux)

```bash
pkg install python git   # On Termux (or apt install python3 git on Debian/Ubuntu)
curl -fsSL https://raw.githubusercontent.com/OPMOPII/Lmn-tool/main/install.sh | bash
```

Manual install:

```bash
git clone https://github.com/OPMOPII/Lmn-tool.git ~/.local/share/lmn-tool
mkdir -p ~/bin
ln -sf ~/.local/share/lmn-tool/lmn ~/bin/lmn
chmod +x ~/.local/share/lmn-tool/lmn
```

## Lmn Install Manager

Manage languages, SDKs, and developer tools cleanly from `packages/*.json` definitions:

- `lmn install --help` — Browse all categorized packages (`Languages`, `Mobile Development`, `Web Development`, `Tools`, `System`)
- `lmn install info <package>` — Show description, approximate disk size (`size_hint`), requirements, installed version, and latest upstream version
- `lmn install <package>` — Check if installed, compare remote updates, or show `"Required for"` + `[y] Yes / [n] No / [i] Information` before installing
- `lmn installed` — View installed vs. missing tools and detected versions
- `lmn remove <package>` — Uninstall safely after explicit `[y/n]` confirmation

Supported `packages/*.json` definitions include:
- **Languages**: `python`, `node`, `java`, `kotlin`, `go`, `rust`
- **Mobile Development**: `flutter`, `android-tools`, `gradle`
- **Web Development**: `npm`, `yarn`, `vite`
- **Tools**: `git`, `github-cli`, `cmake`, `make`
- **System**: `curl`, `wget`, `unzip`

## Command Groups & Smart Environment Features (v2.2.0)

Run `lmn help` for all groups, or `lmn help <section>`:

- **Core (`core`)**: `help [section]`, `version`, `status [--check]`, `update [--check]`, `all update [-y]`, `doctor`, `config [show|get|set|reset]`, `history [undo]`, `self-test`
- **Project (`project`)**: `new [name] [--template T]`, `template list`, `project doctor [target]`, `open <name>`, `list [path]` (`projects`), `rename <old> <new>`, `delete <name>`, `search <query>`
- **Workspace (`workspace`)**: `workspace list`, `workspace create <name>`, `workspace check [name]` (`mobile-dev`, `web-dev`, `python-dev`, `systems-dev`)
- **Install Manager (`install`)**: `install <package>`, `install info <package>`, `install --help`, `installed`, `remove <package>`
- **Development (`development`)**:
  - **Android (`android`)**: `build [task]`, `apk [path]`, `sign <apk>`, `gradle [args...]`, `adb [args...]`
  - **Flutter (`flutter`)**: `flutter doctor`, `flutter devices`, `flutter build`, `flutter run`, `flutter clean`
  - **Web (`web`)**: `web serve [dir] [-p port]`, `web dev`, `web build`
  - **AI (`ai`)**: `ask <prompt>`, `explain <file|text>`, `review <file>`, `fix <file|error>`, `commit [--apply]` *(requires `GEMINI_API_KEY`)*
- **Plugins & Security**: `plugin list|install|run|remove`, `security scan [path]`
- **GitHub (`github`)**: `clone <repo>`, `github status`, `pull`, `push`, `sync`, `release <tag>`
- **System (`system`)**: `info`, `cpu`, `ram` (`memory`), `storage [path]`, `battery`, `network`
- **Maintenance & Utilities (`utils`)**: `find <name>`, `backup <path>`, `backup auto`, `backup restore [zip]`, `clean [-y]`, `clean smart [-y]`, `create`, `git`, `notes`, `timer`, `random`, `size`, `tree`, `hash`, `date`

## Templates & Workspaces

Create projects quickly from built-in `templates/*.json`:

```bash
lmn template list
lmn new MyApp --template android-compose
lmn new MyCli --template python-cli
lmn project doctor MyCli
```

Prepare complete stacks with workspaces:

```bash
lmn workspace list
lmn workspace create mobile-dev
lmn workspace check mobile-dev
```

## Self-Updating & Maintenance

- `lmn update`: Reads `version.json` from `OPMOPII/Lmn-tool` (`main`), verifies SHA-256 hashes, Python syntax, and JSON files, creates a ZIP backup in `~/LmnBackups/`, and atomically updates `lmn`, `lmn_tool/`, `packages/`, `templates/`, and `plugins/`.
- `lmn all update`: Checks both Lmn Tool and installed tools in `packages/*.json`, summarizes pending updates, and prompts `Continue? [y/n]` before applying.
- `lmn history` / `lmn history undo`: Tracks actions and safely reverses reversible changes after confirmation.
- `lmn security scan [path]`: Detects exposed API keys/secrets (masked), unignored `.env`/keystore/PEM files, and world-writable files.

## Project Structure

```text
lmn                     # Executable CLI entrypoint + v1.x/v2.x bootstrapper
lmn_tool/
  __init__.py           # Version & repository constants
  cli.py                # Grouped & backwards-compatible command router
  core.py               # help, version, update, all update, doctor, config, self-test
  installer.py          # JSON-driven Lmn Install Manager + info command
  dev.py                # Flutter & Web workflow commands
  project.py            # Interactive `new` wizard, templates, & project doctor
  workspace.py          # Developer workspace presets & readiness checks
  ops.py                # status, find, backup auto/restore, clean smart
  history.py            # Action history log & safe undo
  plugins.py            # Plugin discovery, install, run, remove
  security.py           # Local secret & permission security scanner
  github.py             # Git & GitHub workflow commands
  android.py            # Gradle, APK, signing, and ADB helpers
  ai.py                 # Gemini-powered terminal assistant commands
  package.py            # Termux pkg / apt / pip / npm wrapper
  system.py             # CPU, RAM, storage, battery, network diagnostics
  legacy.py             # Preserved v1.x utilities (notes, backup, tree, hash, ...)
  utils.py              # Shared paths, colors, config, and prompt helpers
packages/               # Extensible per-tool JSON definitions (*.json)
templates/              # Reusable project templates (*.json)
plugins/                # Built-in Lmn plugins (*.py)
tests/test_lmn.py       # Unit test suite
install.sh              # One-line Termux/Linux installer
version.json            # Multi-file SHA-256 update manifest
```

## Web Terminal Workbench (AI Studio Preview)

This repository also includes an interactive Node.js + React web terminal (`server.ts`, `src/`) mirroring the CLI commands, Lmn Install Manager, interactive `lmn new` wizard, and server-side Gemini AI integration (`npm run dev` on port `3000`).

