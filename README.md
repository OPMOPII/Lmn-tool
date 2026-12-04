# Lmn Tool

A single-file command-line toolbox for Termux and Linux, written in Python using only the standard library.

## Install on Termux

```bash
pkg install python git
mkdir -p ~/bin
# Place the downloaded `lmn` file in ~/bin/lmn
chmod +x ~/bin/lmn
```

Make sure `~/bin` is in your `PATH` (for Bash, add `export PATH="$HOME/bin:$PATH"` to `~/.bashrc`).

## Commands

```bash
lmn help
lmn info
lmn doctor
lmn storage
lmn memory
lmn cpu
lmn projects
lmn create MyApp python
lmn create MySite web
lmn clean
lmn git status
lmn backup ~/Projects/MyApp
lmn notes add "Remember this idea"
lmn notes list
lmn timer 30
lmn random 1 100
lmn size ~/Projects
lmn tree ~/Projects
lmn hash ~/file.zip
lmn date
lmn version
lmn update --check
lmn update
```

`lmn clean` only removes Lmn Tool's own cache. It does not clear Android or Termux caches. Backups are written to `~/LmnBackups/` and notes are stored in `~/.local/share/lmn-tool/`.

## Self-updates

The updater reads `version.json` and `lmn` from this public repository's `main` branch. It validates the SHA-256 hash, Python syntax, and embedded version before installing. It first makes a timestamped backup in `~/LmnBackups/` and then replaces the command atomically.

To publish an update:

1. Edit `VERSION` near the top of `lmn` (for example, `1.1.0` to `1.2.0`).
2. Commit and push the changed `lmn` file to `main`.
3. The GitHub Actions workflow automatically regenerates `version.json` with the new version and SHA-256 hash.
4. After the workflow finishes, users can run `lmn update`.

The repository must remain **public** so Termux installations can download updates without storing a GitHub access token on the phone.
