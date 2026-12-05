# Lmn Tool

A modular, extensible command-line developer environment manager & toolbox for **Termux** and **Linux**, built with Python's standard library (zero external dependencies).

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

Make sure `~/bin` is in your `PATH`:

```bash
export PATH="$HOME/bin:$PATH"
```

## Lmn Install Manager

Manage languages, SDKs, and developer tools cleanly from `packages/*.json` definitions without editing core code:

- `lmn install --help` — Browse all categorized packages (`Languages`, `Mobile Development`, `Web Development`, `Tools`, `System`)
- `lmn install <package>` — Check if installed, compare remote updates, or show `"Required for"` + `[y] Yes / [n] No / [i] Information` before installing
- `lmn installed` — View installed vs. missing tools and detected versions
- `lmn remove <package>` — Uninstall safely after explicit `[y/n]` confirmation

Supported `packages/*.json` definitions include:
- **Languages**: `python`, `node`, `java`, `kotlin`, `go`, `rust`
- **Mobile Development**: `flutter`, `android-tools`, `gradle`
- **Web Development**: `npm`, `yarn`, `vite`
- **Tools**: `git`, `github-cli`, `cmake`, `make`
- **System**: `curl`, `wget`, `unzip`

## Command Groups

Run `lmn help` for all groups, or `lmn help <section>` (for example `lmn help install`, `lmn help development`, `lmn help android`, `lmn help flutter`):

- **Core (`core`)**: `help [section]`, `version`, `update [--check]`, `doctor`, `config [show|get|set|reset]`, `self-test`
- **Project (`project`)**: `new [name...]`, `open <name>`, `list [path]` (`projects`), `rename <old> <new>`, `delete <name>`, `search <query>`
- **Install Manager (`install`)**: `install <package>`, `install --help`, `installed`, `remove <package>`
- **Development (`development`)**:
  - **Android (`android`)**: `build [task]`, `apk [path]`, `sign <apk>`, `gradle [args...]`, `adb [args...]`
  - **Flutter (`flutter`)**: `flutter doctor`, `flutter devices`, `flutter build`, `flutter run`, `flutter clean`
  - **Web (`web`)**: `web serve [dir] [-p port]`, `web dev`, `web build`
  - **AI (`ai`)**: `ask <prompt>`, `explain <file|text>`, `review <file>`, `fix <file|error>`, `commit [--apply]` *(requires `GEMINI_API_KEY`)*
- **GitHub (`github`)**: `clone <repo>`, `status`, `pull`, `push`, `sync`, `release <tag>`
- **System (`system`)**: `info`, `cpu`, `ram` (`memory`), `storage [path]`, `battery`, `network`
- **Utilities (`utils` — v1.x compatible)**: `create`, `clean`, `git`, `backup`, `notes`, `timer`, `random`, `size`, `tree`, `hash`, `date`

## Interactive Project Wizard (`lmn new`)

```bash
lmn new my app
```

The wizard guides you step-by-step through:
1. **Project Type**: `Android`, `Website`, `Script`, `Library`, or `CLI Tool`
2. **Language / Stack**: Tailored to the chosen type (e.g., `Kotlin` / `Java` / `Flutter` for Android; `HTML/CSS/JS` / `React` / `Next.js` / `Vite` for Website; `Python` / `Bash` / `Node.js` / `Go` for Script)
3. **Automatic Tool Check**: When choosing `Flutter`, checks via the Install Manager and offers `Install now? [y/n]` if missing before scaffolding `pubspec.yaml` and `lib/main.dart`
4. **Package / Module Name**, **README**, **Git init**, **`src/` directory**, and **Runnable starter files**

## Real Self-Updating (`lmn update`)

- Reads `version.json` from `OPMOPII/Lmn-tool` (`main` branch).
- Compares local vs. remote semantic version.
- Downloads `lmn`, every module in `lmn_tool/`, and all package definitions in `packages/`, validating SHA-256 hashes, Python syntax, JSON structure, and embedded `VERSION`.
- Creates a timestamped ZIP backup in `~/LmnBackups/` before atomically replacing installed files.

## Project Structure

```text
lmn                     # Executable CLI entrypoint + v1.x/v2.x bootstrapper
lmn_tool/
  __init__.py           # Version & repository constants
  cli.py                # Grouped & backwards-compatible command router
  core.py               # help, version, update, doctor, config, self-test
  installer.py          # JSON-driven Lmn Install Manager
  dev.py                # Flutter & Web workflow commands
  project.py            # Interactive `new` wizard & project management
  github.py             # Git & GitHub workflow commands
  android.py            # Gradle, APK, signing, and ADB helpers
  ai.py                 # Gemini-powered terminal assistant commands
  package.py            # Termux pkg / apt / pip / npm wrapper
  system.py             # CPU, RAM, storage, battery, network diagnostics
  legacy.py             # Preserved v1.x utilities (notes, backup, tree, hash, ...)
  utils.py              # Shared paths, colors, config, and prompt helpers
packages/               # Extensible per-tool JSON definitions (*.json)
tests/test_lmn.py       # Unit test suite
install.sh              # One-line Termux/Linux installer
version.json            # Multi-file SHA-256 update manifest
```

## Web Terminal Workbench (AI Studio Preview)

This repository also includes an interactive Node.js + React web terminal (`server.ts`, `src/`) mirroring the CLI commands, Lmn Install Manager, interactive `lmn new` wizard, and server-side Gemini AI integration (`npm run dev` on port `3000`).
