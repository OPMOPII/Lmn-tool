"""Smart project analyzer, auto-detector, safe auto-fixer, and deploy helper."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Optional

from lmn_tool import VERSION
from lmn_tool.history import record_event
from lmn_tool.installer import ensure_tool_installed, inspect_package_status, load_packages, resolve_package
from lmn_tool.utils import (
    error,
    human_bytes,
    info_line,
    ok,
    paint,
    prompt_yes_no,
    run_command,
    title,
    warn,
)

COMMON_CONFIG_FILES = (
    "pubspec.yaml",
    "settings.gradle.kts",
    "settings.gradle",
    "build.gradle.kts",
    "build.gradle",
    "AndroidManifest.xml",
    "package.json",
    "tsconfig.json",
    "vite.config.ts",
    "vite.config.js",
    "next.config.mjs",
    "next.config.ts",
    "next.config.js",
    "requirements.txt",
    "pyproject.toml",
    "setup.py",
    "go.mod",
    "Cargo.toml",
    ".gitignore",
    "README.md",
)


def _resolve_target_dir(raw: Optional[str]) -> Optional[Path]:
    candidate = Path(raw or ".").expanduser()
    if not candidate.exists():
        from lmn_tool.utils import get_projects_root

        in_projects = get_projects_root() / (raw or "")
        if raw and in_projects.exists():
            candidate = in_projects
    resolved = candidate.resolve()
    return resolved if resolved.is_dir() else None


def analyze_project(target: Path) -> dict[str, Any]:
    """Inspect a directory and detect project type, language, engine, tools, and issues."""
    configs: list[str] = []
    for fname in COMMON_CONFIG_FILES:
        if (target / fname).is_file():
            configs.append(fname)
    if (target / "app" / "build.gradle.kts").is_file() or (target / "app" / "build.gradle").is_file():
        configs.append("app/build.gradle*")
    if (target / "app" / "src" / "main" / "AndroidManifest.xml").is_file():
        configs.append("AndroidManifest.xml")

    proj_type = "Generic Directory"
    languages: list[str] = []
    engine = "None"
    required_tools: list[str] = []
    web_scripts: dict[str, str] = {}

    if (target / "pubspec.yaml").is_file():
        proj_type = "Flutter Application"
        languages = ["Dart"]
        engine = "Flutter SDK"
        required_tools = ["flutter", "android-tools"]
    elif any((target / f).is_file() for f in ("build.gradle.kts", "build.gradle", "settings.gradle.kts", "settings.gradle")) or (
        target / "app" / "build.gradle.kts"
    ).is_file():
        proj_type = "Android Application"
        has_kt = any(target.rglob("*.kt")) if not (target / ".git").is_dir() else bool(list(target.glob("app/src/**/*.kt")))
        languages = ["Kotlin", "Java"] if has_kt else ["Java"]
        engine = "Gradle / Android SDK"
        required_tools = ["java", "gradle", "android-tools"]
        if has_kt:
            required_tools.append("kotlin")
    elif (target / "package.json").is_file():
        engine = "npm / Node.js"
        required_tools = ["node", "npm"]
        try:
            pkg_data = json.loads((target / "package.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pkg_data = {}
        if not isinstance(pkg_data, dict):
            pkg_data = {}
        dependencies = pkg_data.get("dependencies")
        dev_dependencies = pkg_data.get("devDependencies")
        deps = {
            **(dependencies if isinstance(dependencies, dict) else {}),
            **(dev_dependencies if isinstance(dev_dependencies, dict) else {}),
        }
        scripts = pkg_data.get("scripts")
        web_scripts = scripts if isinstance(scripts, dict) else {}
        if "next" in deps:
            proj_type = "Next.js Web Application"
            engine = "Next.js"
        elif "vite" in deps:
            proj_type = "React / Vite Web Application" if "react" in deps else "Vite Web Application"
            engine = "Vite"
            required_tools.append("vite")
        elif "react" in deps:
            proj_type = "React Web Application"
            engine = "npm / Node.js"
        else:
            proj_type = "Node.js / Web Application"
        languages = ["TypeScript", "JavaScript"] if (target / "tsconfig.json").is_file() or "typescript" in deps else ["JavaScript"]
    elif (target / "requirements.txt").is_file() or (target / "pyproject.toml").is_file() or (target / "setup.py").is_file() or any(
        target.glob("*.py")
    ) or any(target.glob("src/*.py")):
        proj_type = "Python Application"
        languages = ["Python"]
        engine = "pip / Python 3"
        required_tools = ["python"]
    elif (target / "go.mod").is_file():
        proj_type = "Go Application"
        languages = ["Go"]
        engine = "Go Toolchain"
        required_tools = ["go"]
    elif (target / "Cargo.toml").is_file():
        proj_type = "Rust Application"
        languages = ["Rust"]
        engine = "Cargo"
        required_tools = ["rust"]
    elif (target / "index.html").is_file():
        proj_type = "Static Website"
        languages = ["HTML", "CSS", "JavaScript"]
        engine = "Static HTTP"

    registry = load_packages()
    detected_tools: list[tuple[str, str, str]] = []
    missing_tools: list[tuple[str, str]] = []
    for pkg_key in dict.fromkeys(required_tools):
        spec = resolve_package(pkg_key, registry)
        if not spec:
            continue
        installed, ver, _ = inspect_package_status(spec)
        if installed:
            detected_tools.append((spec["name"], spec["display_name"], ver or "Installed"))
        else:
            missing_tools.append((spec["name"], spec["display_name"]))

    issues: list[dict[str, str]] = []
    for pkg_name, disp in missing_tools:
        issues.append(
            {
                "kind": "missing_tool",
                "target": pkg_name,
                "label": f"Missing {disp}",
                "fix": f"lmn install {pkg_name}",
            }
        )
    if (target / "package.json").is_file() and not (target / "node_modules").is_dir():
        issues.append(
            {
                "kind": "missing_node_modules",
                "target": str(target),
                "label": "Missing node_modules dependencies",
                "fix": "npm install",
            }
        )
    if (target / "lmn").is_file() and not os.access(target / "lmn", os.X_OK):
        issues.append(
            {
                "kind": "chmod_lmn",
                "target": str(target / "lmn"),
                "label": "./lmn script is not executable",
                "fix": f"chmod +x {target / 'lmn'}",
            }
        )
    if not (target / ".gitignore").is_file():
        issues.append(
            {
                "kind": "missing_gitignore",
                "target": str(target / ".gitignore"),
                "label": "Missing .gitignore file",
                "fix": "Create tailored .gitignore",
            }
        )
    if not (target / "README.md").is_file():
        issues.append(
            {
                "kind": "missing_readme",
                "target": str(target / "README.md"),
                "label": "Missing README.md file",
                "fix": "Create starter README.md",
            }
        )
    if not (target / ".git").exists():
        issues.append(
            {
                "kind": "missing_git",
                "target": str(target),
                "label": "Git repository not initialized",
                "fix": "git init",
            }
        )

    return {
        # MCP responses must be JSON serializable; Path objects fail when the
        # tool result is encoded by the server/connector.
        "path": str(target),
        "type": proj_type,
        "languages": languages,
        "engine": engine,
        "configs": configs,
        "required_tools": required_tools,
        "detected_tools": detected_tools,
        "missing_tools": missing_tools,
        "web_scripts": web_scripts,
        "issues": issues,
    }


def cmd_analyze(args: argparse.Namespace) -> int:
    raw = getattr(args, "path", None) or "."
    target = _resolve_target_dir(raw)
    if not target:
        error(f"Project directory not found: {raw}")
        return 2

    info = analyze_project(target)
    title("Project Analysis")
    print(f"Path     : {target}")
    print(f"Type     : {info['type']}")
    print(f"Language : {', '.join(info['languages']) if info['languages'] else 'Unknown'}")
    print(f"Engine   : {info['engine']}")
    print(f"Config   : {', '.join(info['configs']) if info['configs'] else 'None detected'}")

    if info["detected_tools"]:
        print(f"\n{paint('Detected:', '32;1')}")
        for _name, disp, ver in info["detected_tools"]:
            print(f"  {paint('✓', '32;1')} {disp:<16} {ver}")

    if info["missing_tools"]:
        print(f"\n{paint('Missing:', '31;1')}")
        for _name, disp in info["missing_tools"]:
            print(f"  {paint('✗', '31')} {disp}")
        first_missing = info["missing_tools"][0][0]
        print(f"\nSuggestion: Run: lmn install {first_missing}")
    elif not info["detected_tools"]:
        print("\nSuggestion: Run 'lmn new <name> --template <name>' to scaffold a typed project.")
    else:
        print()
        ok("All core project tools are available.")
    return 0


def cmd_detect(args: argparse.Namespace) -> int:
    raw = getattr(args, "path", None) or "."
    target = _resolve_target_dir(raw)
    if not target:
        error(f"Directory not found: {raw}")
        return 2

    info = analyze_project(target)
    title("Environment Detection")
    print(f"Detected : {info['type']} ({target.name})")
    if info["languages"]:
        print(f"Stack    : {', '.join(info['languages'])}")

    if info["detected_tools"]:
        print("Ready    : " + ", ".join(f"{disp} {ver}" for _, disp, ver in info["detected_tools"]))

    if info["missing_tools"]:
        print(f"Missing  : {', '.join(disp for _, disp in info['missing_tools'])}")
        for pkg_name, _disp in info["missing_tools"]:
            print(f"Recommendation: lmn install {pkg_name}")
    else:
        non_tool_issues = [iss for iss in info["issues"] if iss["kind"] != "missing_tool"]
        if non_tool_issues:
            print("Gaps     : " + ", ".join(iss["label"] for iss in non_tool_issues[:3]))
            print("Recommendation: lmn fix")
        else:
            ok("Environment matches detected project cleanly.")
    return 0


def _gitignore_for_stack(proj_type: str) -> str:
    base = "__pycache__/\n*.py[cod]\n.env\n.env.*\n.venv/\nnode_modules/\ndist/\nbuild/\n.gradle/\n*.apk\n.dart_tool/\n"
    if "Flutter" in proj_type:
        base += ".flutter-plugins\n.packages\n"
    return base


def cmd_fix_smart(args: argparse.Namespace) -> int:
    """Smart environment/project auto-fixer with explicit user approval; falls back to AI fix for file/error args."""
    raw_targets = list(getattr(args, "target", None) or [])
    auto_yes = bool(getattr(args, "yes", False))
    auto_flag = bool(getattr(args, "auto", False))

    # Preserve `lmn fix <file|error>` AI compatibility when given a file or error text
    target_path = Path(".").resolve()
    if raw_targets and not auto_flag:
        candidate = " ".join(raw_targets).strip()
        resolved = _resolve_target_dir(candidate)
        if resolved is None:
            from lmn_tool.ai import cmd_fix as ai_cmd_fix

            return ai_cmd_fix(args)
        target_path = resolved
    elif raw_targets:
        resolved = _resolve_target_dir(raw_targets[0])
        if resolved is not None:
            target_path = resolved

    info = analyze_project(target_path)
    issues = info["issues"]

    title(f"Lmn Auto-Fix: {target_path.name}")
    if not issues:
        ok("No repairable problems detected.")
        return 0

    print("Detected problems & proposed fixes:")
    for idx, iss in enumerate(issues, 1):
        print(f"  {idx}. {paint(iss['label'], '33;1')} -> {iss['fix']}")

    if not auto_yes and not prompt_yes_no("\nApply these fixes?", default=False):
        print("Auto-fix cancelled; nothing was changed.")
        return 0

    fixed_count = 0
    for iss in issues:
        kind = iss["kind"]
        if kind == "chmod_lmn":
            p = Path(iss["target"])
            p.chmod(p.stat().st_mode | 0o111)
            ok(f"Made executable: {p.name}")
            fixed_count += 1
        elif kind == "missing_gitignore":
            Path(iss["target"]).write_text(_gitignore_for_stack(info["type"]), encoding="utf-8")
            ok("Created .gitignore")
            fixed_count += 1
        elif kind == "missing_readme":
            Path(iss["target"]).write_text(
                f"# {target_path.name}\n\n- Type: {info['type']}\n- Language: {', '.join(info['languages']) or 'General'}\n",
                encoding="utf-8",
            )
            ok("Created README.md")
            fixed_count += 1
        elif kind == "missing_git":
            if shutil.which("git"):
                rc = subprocess.run(["git", "init", "-q"], cwd=str(target_path), check=False).returncode
                if rc == 0:
                    ok("Initialized Git repository")
                    fixed_count += 1
            else:
                warn("Git is not installed; run 'lmn install git' first.")
        elif kind == "missing_node_modules":
            if shutil.which("npm"):
                info_line("Installing npm dependencies...")
                rc = subprocess.run(["npm", "install"], cwd=str(target_path), check=False).returncode
                if rc == 0:
                    ok("Installed npm dependencies")
                    fixed_count += 1
            else:
                warn("npm is not installed; run 'lmn install npm' first.")
        elif kind == "missing_tool":
            if ensure_tool_installed(iss["target"], auto_yes=True):
                fixed_count += 1

    if fixed_count > 0:
        record_event("auto_fix", f"{target_path.name}: applied {fixed_count} fix(es)")
    print(f"\nAuto-fix complete: {fixed_count}/{len(issues)} fix(es) applied.")
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    """Detect project type and build/package release artifacts safely after confirmation."""
    raw = getattr(args, "path", None) or "."
    target = _resolve_target_dir(raw)
    if not target:
        error(f"Project directory not found: {raw}")
        return 2

    auto_yes = bool(getattr(args, "yes", False))
    deploy_target = (getattr(args, "target_kind", None) or "").strip().lower()
    info = analyze_project(target)
    ptype = info["type"]

    title(f"Lmn Deploy: {target.name}")
    print(f"Detected type : {ptype}")
    print(f"Project path  : {target}")

    plan_desc = ""
    cmd: list[str] = []
    mode = "command"

    if "Flutter" in ptype:
        sub = deploy_target or "apk"
        plan_desc = f"Build Flutter release artifact ({sub})"
        cmd = ["flutter", "build", sub]
    elif "Android" in ptype:
        gradlew = target / "gradlew"
        task = "assembleRelease" if deploy_target == "release" else "assembleDebug"
        runner = str(gradlew) if gradlew.is_file() else "gradle"
        plan_desc = f"Build Android APK via {Path(runner).name} {task}"
        cmd = [runner, task]
    elif (target / "package.json").is_file():
        scripts = info["web_scripts"]
        if "build" in scripts:
            plan_desc = "Build Web production bundle (npm run build)"
            cmd = ["npm", "run", "build"]
        else:
            mode = "python_or_zip"
            plan_desc = "Package Node.js project archive into dist/"
    elif "Python" in ptype:
        mode = "python_pack"
        plan_desc = "Compile-check Python files & package distributable archive in dist/"
    elif "Go" in ptype:
        plan_desc = f"Build Go binary -> dist/{target.name}"
        cmd = ["go", "build", "-o", str(target / "dist" / target.name), "./..."]
    elif "Rust" in ptype:
        plan_desc = "Build Rust release binary (cargo build --release)"
        cmd = ["cargo", "build", "--release"]
    else:
        mode = "python_or_zip"
        plan_desc = "Create clean deployment archive in dist/"

    print(f"Action        : {plan_desc}")
    if not auto_yes and not prompt_yes_no("\nProceed with build/deploy?", default=True):
        print("Deploy cancelled.")
        return 0

    if mode == "command":
        if not shutil.which(cmd[0]) and not Path(cmd[0]).is_file():
            error(f"Required build tool '{cmd[0]}' is not installed. Run 'lmn analyze' to see missing tools.")
            return 1
        if (target / "package.json").is_file() and not (target / "node_modules").is_dir() and shutil.which("npm"):
            info_line("Installing missing npm dependencies first...")
            subprocess.run(["npm", "install"], cwd=str(target), check=False)
        (target / "dist").mkdir(exist_ok=True) if cmd[0] == "go" else None
        proc = subprocess.run(cmd, cwd=str(target), check=False)
        if proc.returncode != 0:
            error(f"Build failed with exit code {proc.returncode}.")
            return proc.returncode

        artifact_note = "Build completed."
        if "Android" in ptype or "Flutter" in ptype:
            apks = sorted(target.rglob("*.apk"), key=lambda p: p.stat().st_mtime, reverse=True)
            if apks:
                artifact_note = f"APK ready: {apks[0]} ({human_bytes(apks[0].stat().st_size)})"
        elif (target / "dist").is_dir():
            files = [f for f in (target / "dist").rglob("*") if f.is_file()]
            total = sum(f.stat().st_size for f in files)
            artifact_note = f"dist/ ready: {len(files)} file(s), {human_bytes(total)}"
        record_event("project_deploy", f"{target.name} ({ptype})")
        ok(artifact_note)
        return 0

    # Python compile & package or generic ZIP bundle in dist/
    if mode == "python_pack":
        comp = run_command(["python3", "-m", "compileall", "-q", "."], cwd=target, timeout=20)
        if comp.returncode != 0:
            error(comp.stdout or "Python syntax check failed.")
            return 1
        ok("Python bytecode compile check passed.")

    dist_dir = target / "dist"
    dist_dir.mkdir(exist_ok=True)
    archive_path = dist_dir / f"{target.name}-release.zip"
    file_count = 0
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in target.rglob("*"):
            if item.is_symlink() or not item.is_file():
                continue
            rel = item.relative_to(target)
            if any(part in {".git", "__pycache__", ".venv", "venv", "node_modules", "dist"} for part in rel.parts):
                continue
            zf.write(item, arcname=str(Path(target.name) / rel))
            file_count += 1
    record_event("project_deploy", f"{target.name} -> {archive_path.name}")
    ok(f"Release package ready: {archive_path} ({file_count} files, {human_bytes(archive_path.stat().st_size)})")
    return 0
