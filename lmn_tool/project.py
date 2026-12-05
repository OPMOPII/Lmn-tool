"""Project management & interactive `lmn new` wizard."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from lmn_tool import VERSION
from lmn_tool.installer import ensure_tool_installed, inspect_package_status, resolve_package
from lmn_tool.utils import (
    error,
    get_projects_root,
    load_config,
    ok,
    paint,
    prompt_choice,
    prompt_text,
    prompt_yes_no,
    safe_project_name,
    title,
    warn,
)

PROJECT_TYPES = ["Android", "Website", "Script", "Library", "CLI Tool"]

LANGUAGES_BY_TYPE: dict[str, list[str]] = {
    "Android": ["Kotlin", "Java", "Flutter"],
    "Website": ["HTML/CSS/JS", "React", "Next.js", "Vite"],
    "Script": ["Python", "Bash", "Node.js", "Go"],
    "Library": ["Python", "Node.js", "Kotlin"],
    "CLI Tool": ["Python", "Node.js", "Bash", "Go"],
}

RECOMMENDED_TOOLS_BY_LANG: dict[str, str] = {
    "Flutter": "flutter",
    "Node.js": "node",
    "React": "node",
    "Next.js": "node",
    "Vite": "node",
    "Go": "go",
}


def _slugify(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", name.strip()).strip("-").lower()
    return cleaned or "my-app"


def _default_package(name: str, project_type: str, language: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip()).strip("_").lower() or "myapp"
    prefix = str(load_config().get("package_prefix") or "com.lmn")
    if language == "Flutter":
        return slug
    if project_type == "Android" or language == "Kotlin":
        compact = slug.replace("_", "")
        return f"{prefix}.{compact}"
    if project_type == "Website" or language in {"Node.js", "React", "Next.js", "Vite"}:
        return _slugify(name)
    return slug


def scaffold_project(
    *,
    name: str,
    root: Path,
    project_type: str,
    language: str,
    package_name: str,
    with_readme: bool,
    with_git: bool,
    with_src: bool,
    runnable: bool,
) -> Path:
    target = root / name
    target.mkdir(parents=True, exist_ok=False)

    if with_readme:
        (target / "README.md").write_text(
            f"# {name}\n\n"
            f"- Type: {project_type}\n"
            f"- Stack: {language}\n"
            f"- Package: `{package_name}`\n\n"
            f"Scaffolded with Lmn Tool v{VERSION}.\n",
            encoding="utf-8",
        )

    (target / ".gitignore").write_text(
        "__pycache__/\n*.py[cod]\n.env\n.venv/\nnode_modules/\ndist/\nbuild/\n.gradle/\n*.apk\n.dart_tool/\n.flutter-plugins\n",
        encoding="utf-8",
    )

    src_dir = target / "src"
    if with_src and language != "Flutter":
        src_dir.mkdir(exist_ok=True)

    if project_type == "Android" and language == "Flutter":
        dart_pkg = re.sub(r"[^a-z0-9_]", "_", package_name.lower()).strip("_") or "my_flutter_app"
        if dart_pkg[0].isdigit():
            dart_pkg = f"app_{dart_pkg}"
        (target / "pubspec.yaml").write_text(
            f"name: {dart_pkg}\n"
            f"description: {name} Flutter application.\n"
            "publish_to: 'none'\n"
            "version: 1.0.0+1\n\n"
            "environment:\n"
            "  sdk: '>=3.3.0 <4.0.0'\n\n"
            "dependencies:\n"
            "  flutter:\n"
            "    sdk: flutter\n\n"
            "dev_dependencies:\n"
            "  flutter_test:\n"
            "    sdk: flutter\n\n"
            "flutter:\n"
            "  uses-material-design: true\n",
            encoding="utf-8",
        )
        lib_dir = target / "lib"
        test_dir = target / "test"
        lib_dir.mkdir(exist_ok=True)
        test_dir.mkdir(exist_ok=True)
        if runnable:
            (lib_dir / "main.dart").write_text(
                "import 'package:flutter/material.dart';\n\n"
                "void main() => runApp(const LmnFlutterApp());\n\n"
                "class LmnFlutterApp extends StatelessWidget {\n"
                "  const LmnFlutterApp({super.key});\n\n"
                "  @override\n"
                "  Widget build(BuildContext context) {\n"
                "    return MaterialApp(\n"
                f"      title: '{name}',\n"
                "      home: Scaffold(\n"
                f"        appBar: AppBar(title: const Text('{name}')),\n"
                f"        body: const Center(child: Text('Hello from {name}!')),\n"
                "      ),\n"
                "    );\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            (test_dir / "widget_test.dart").write_text(
                "import 'package:flutter_test/flutter_test.dart';\n"
                f"import 'package:{dart_pkg}/main.dart';\n\n"
                "void main() {\n"
                "  testWidgets('App renders title', (WidgetTester tester) async {\n"
                "    await tester.pumpWidget(const LmnFlutterApp());\n"
                f"    expect(find.text('{name}'), findsOneWidget);\n"
                "  });\n"
                "}\n",
                encoding="utf-8",
            )

    elif project_type == "Android":
        pkg_path = Path(*package_name.split("."))
        java_root = target / "app" / "src" / "main" / "java" / pkg_path
        res_layout = target / "app" / "src" / "main" / "res" / "layout"
        java_root.mkdir(parents=True, exist_ok=True)
        res_layout.mkdir(parents=True, exist_ok=True)
        (target / "settings.gradle.kts").write_text(
            f'rootProject.name = "{name}"\ninclude(":app")\n',
            encoding="utf-8",
        )
        (target / "build.gradle.kts").write_text(
            "// Top-level build file\n",
            encoding="utf-8",
        )
        (target / "app" / "build.gradle.kts").write_text(
            f'plugins {{\n    id("com.android.application")\n}}\n\n'
            f'android {{\n    namespace = "{package_name}"\n    compileSdk = 35\n\n'
            f'    defaultConfig {{\n        applicationId = "{package_name}"\n'
            f'        minSdk = 24\n        targetSdk = 35\n        versionCode = 1\n        versionName = "1.0"\n    }}\n}}\n',
            encoding="utf-8",
        )
        (target / "app" / "src" / "main" / "AndroidManifest.xml").write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
            f'    <application android:label="{html.escape(name)}">\n'
            '        <activity android:name=".MainActivity" android:exported="true">\n'
            '            <intent-filter>\n'
            '                <action android:name="android.intent.action.MAIN" />\n'
            '                <category android:name="android.intent.category.LAUNCHER" />\n'
            '            </intent-filter>\n'
            '        </activity>\n'
            '    </application>\n'
            '</manifest>\n',
            encoding="utf-8",
        )
        if runnable:
            if language == "Java":
                (java_root / "MainActivity.java").write_text(
                    f"package {package_name};\n\n"
                    "import android.app.Activity;\nimport android.os.Bundle;\nimport android.widget.TextView;\n\n"
                    "public class MainActivity extends Activity {\n"
                    "    @Override\n    protected void onCreate(Bundle savedInstanceState) {\n"
                    "        super.onCreate(savedInstanceState);\n"
                    "        TextView tv = new TextView(this);\n"
                    f'        tv.setText("Hello from {name}!");\n'
                    "        setContentView(tv);\n"
                    "    }\n}\n",
                    encoding="utf-8",
                )
            elif language == "Compose":
                (java_root / "MainActivity.kt").write_text(
                    f"package {package_name}\n\n"
                    "import android.os.Bundle\nimport androidx.activity.ComponentActivity\n"
                    "import androidx.activity.compose.setContent\nimport androidx.compose.material3.Text\n\n"
                    "class MainActivity : ComponentActivity() {\n"
                    "    override fun onCreate(savedInstanceState: Bundle?) {\n"
                    "        super.onCreate(savedInstanceState)\n"
                    f'        setContent {{ Text("Hello from {name} (Compose)!") }}\n'
                    "    }\n}\n",
                    encoding="utf-8",
                )
            else:
                (java_root / "MainActivity.kt").write_text(
                    f"package {package_name}\n\n"
                    "import android.app.Activity\nimport android.os.Bundle\n\n"
                    "class MainActivity : Activity() {\n"
                    "    override fun onCreate(savedInstanceState: Bundle?) {\n"
                    "        super.onCreate(savedInstanceState)\n"
                    "    }\n}\n",
                    encoding="utf-8",
                )
                (res_layout / "activity_main.xml").write_text(
                    '<?xml version="1.0" encoding="utf-8"?>\n'
                    '<LinearLayout xmlns:android="http://schemas.android.com/apk/res/android"\n'
                    '    android:layout_width="match_parent"\n    android:layout_height="match_parent"\n'
                    '    android:gravity="center" android:orientation="vertical">\n'
                    f'    <TextView android:layout_width="wrap_content" android:layout_height="wrap_content" android:text="Hello from {html.escape(name)}" />\n'
                    "</LinearLayout>\n",
                    encoding="utf-8",
                )

    elif project_type == "Website":
        safe_title = html.escape(name)
        if language == "HTML/CSS/JS":
            (target / "index.html").write_text(
                f'<!doctype html>\n<html lang="en">\n<head>\n  <meta charset="utf-8">\n'
                f'  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
                f'  <title>{safe_title}</title>\n  <link rel="stylesheet" href="style.css">\n'
                f'</head>\n<body>\n  <main><h1>{safe_title}</h1><p>Ready to build.</p></main>\n'
                f'  <script src="app.js"></script>\n</body>\n</html>\n',
                encoding="utf-8",
            )
            (target / "style.css").write_text(
                "body { font-family: system-ui, sans-serif; margin: 3rem; line-height: 1.6; }\n",
                encoding="utf-8",
            )
            (target / "app.js").write_text(
                '"use strict";\nconsole.log("Ready:", document.title);\n',
                encoding="utf-8",
            )
        else:
            deps = {"react": "^19.0.0", "react-dom": "^19.0.0"} if language in {"React", "Vite", "Next.js"} else {}
            if language == "Next.js":
                deps["next"] = "^15.0.0"
                scripts = {"dev": "next dev", "build": "next build", "start": "next start"}
            else:
                scripts = {"dev": "vite", "build": "vite build", "preview": "vite preview"}
            (target / "package.json").write_text(
                json.dumps(
                    {
                        "name": _slugify(package_name),
                        "version": "0.1.0",
                        "private": True,
                        "type": "module",
                        "scripts": scripts,
                        "dependencies": deps,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            entry_dir = src_dir if with_src else target
            entry_dir.mkdir(exist_ok=True)
            if runnable:
                if language == "Next.js":
                    app_dir = target / "app"
                    app_dir.mkdir(exist_ok=True)
                    (app_dir / "page.tsx").write_text(
                        f'export default function Page() {{\n  return <main><h1>{safe_title}</h1></main>;\n}}\n',
                        encoding="utf-8",
                    )
                else:
                    (target / "index.html").write_text(
                        f'<!doctype html><html><head><title>{safe_title}</title></head><body><div id="root"></div><script type="module" src="/{"src/" if with_src else ""}main.jsx"></script></body></html>\n',
                        encoding="utf-8",
                    )
                    (entry_dir / "main.jsx").write_text(
                        'import React from "react";\nimport { createRoot } from "react-dom/client";\n\n'
                        f'createRoot(document.getElementById("root")).render(<h1>Hello from {safe_title}!</h1>);\n',
                        encoding="utf-8",
                    )

    else:
        # Script, Library, CLI Tool
        code_dir = src_dir if with_src else target
        code_dir.mkdir(exist_ok=True)
        if language == "Python":
            (target / "requirements.txt").write_text("", encoding="utf-8")
            if runnable:
                (code_dir / "main.py").write_text(
                    '#!/usr/bin/env python3\n\n'
                    f'def main() -> None:\n    print("Hello from {name}!")\n\n\n'
                    'if __name__ == "__main__":\n    main()\n',
                    encoding="utf-8",
                )
        elif language == "Bash":
            if runnable:
                script_file = code_dir / "run.sh"
                script_file.write_text(
                    f'#!/usr/bin/env bash\nset -euo pipefail\necho "Hello from {name}!"\n',
                    encoding="utf-8",
                )
                script_file.chmod(0o755)
        elif language == "Node.js":
            (target / "package.json").write_text(
                json.dumps(
                    {
                        "name": _slugify(package_name),
                        "version": "0.1.0",
                        "type": "module",
                        "scripts": {"start": f'node {"src/" if with_src else ""}index.js'},
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            if runnable:
                (code_dir / "index.js").write_text(
                    f'console.log("Hello from {name}!");\n',
                    encoding="utf-8",
                )
        elif language == "Go":
            (target / "go.mod").write_text(f"module {_slugify(package_name)}\n\ngo 1.22\n", encoding="utf-8")
            if runnable:
                (code_dir / "main.go").write_text(
                    'package main\n\nimport "fmt"\n\nfunc main() {\n'
                    f'    fmt.Println("Hello from {name}!")\n}}\n',
                    encoding="utf-8",
                )
        elif language == "Kotlin":
            if runnable:
                (code_dir / "Main.kt").write_text(
                    f'fun main() {{\n    println("Hello from {name}!")\n}}\n',
                    encoding="utf-8",
                )

    if with_git and shutil.which("git"):
        subprocess.run(["git", "init", "-q"], cwd=str(target), check=False)

    return target


def cmd_new(args: argparse.Namespace) -> int:
    raw_parts = getattr(args, "name", None) or []
    raw_name = " ".join(raw_parts).strip() if isinstance(raw_parts, list) else str(raw_parts or "").strip()

    try:
        if not raw_name:
            raw_name = prompt_text("Project name")
        folder_name = raw_name.replace(" ", "-")
        if not safe_project_name(folder_name):
            error("Use a simple project name (no slashes or special path components).")
            return 2

        root = Path(args.path).expanduser().resolve() if getattr(args, "path", None) else get_projects_root()
        if (root / folder_name).exists():
            error(f"Project already exists: {root / folder_name}")
            return 2

        project_type = getattr(args, "type", None) or prompt_choice("1) What type of project?", PROJECT_TYPES, 0)
        langs = LANGUAGES_BY_TYPE.get(project_type, ["Python"])
        language = getattr(args, "lang", None) or prompt_choice(f"2) Choose language / stack for {project_type}:", langs, 0)

        req_pkg = RECOMMENDED_TOOLS_BY_LANG.get(language)
        if req_pkg:
            if language == "Flutter" and getattr(args, "lang", None) is None:
                if not ensure_tool_installed(req_pkg):
                    warn("Skipped installing Flutter. Run 'lmn install flutter' anytime.")
            else:
                spec = resolve_package(req_pkg)
                if spec:
                    installed, _, _ = inspect_package_status(spec)
                    if not installed:
                        warn(f"{spec['display_name']} is not installed yet. Install anytime with: lmn install {spec['name']}")

        default_pkg = _default_package(folder_name, project_type, language)
        package_name = getattr(args, "pkg", None) or prompt_text("3) Package / module name", default_pkg)

        with_readme = (
            args.readme
            if getattr(args, "readme", None) is not None
            else prompt_yes_no("4) Include README.md?", True)
        )
        with_git = (
            args.git
            if getattr(args, "git", None) is not None
            else prompt_yes_no("5) Initialize Git repository (git init)?", True)
        )
        with_src = (
            args.src
            if getattr(args, "src", None) is not None
            else prompt_yes_no("6) Create src/ folder?", True)
        )
        runnable = (
            args.runnable
            if getattr(args, "runnable", None) is not None
            else prompt_yes_no("7) Generate runnable starter files?", True)
        )

        target = scaffold_project(
            name=folder_name,
            root=root,
            project_type=project_type,
            language=language,
            package_name=package_name,
            with_readme=with_readme,
            with_git=with_git,
            with_src=with_src,
            runnable=runnable,
        )
        print()
        ok(f"Created {project_type} ({language}) project: {target}")
        print(f"Next: cd {target}")
        return 0
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130
    except OSError as exc:
        error(f"Could not create project: {exc}")
        return 1


def cmd_create_legacy(args: argparse.Namespace) -> int:
    """Backwards-compatible v1.x `lmn create <name> <basic|python|web>`."""
    name = getattr(args, "name", None)
    if not name:
        try:
            name = input("Project name: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled.")
            return 130
    if not safe_project_name(name):
        error("Use a simple folder name (no slashes or special path components).")
        return 2
    kind = getattr(args, "kind", "basic")
    root = Path(args.path).expanduser().resolve() if getattr(args, "path", None) else get_projects_root()
    if (root / name).exists():
        error(f"Project already exists: {root / name}")
        return 2
    mapping = {
        "python": ("Script", "Python"),
        "web": ("Website", "HTML/CSS/JS"),
        "basic": ("Script", "Python"),
    }
    ptype, lang = mapping.get(kind, ("Script", "Python"))
    target = scaffold_project(
        name=name,
        root=root,
        project_type=ptype,
        language=lang,
        package_name=_default_package(name, ptype, lang),
        with_readme=True,
        with_git=False,
        with_src=True,
        runnable=(kind != "basic"),
    )
    ok(f"Created {kind} project: {target}")
    return 0


def cmd_project_list(args: argparse.Namespace) -> int:
    directory = Path(args.path).expanduser().resolve() if getattr(args, "path", None) else get_projects_root()
    title(f"Projects: {directory}")
    if not directory.exists():
        print("No projects folder yet. Create one with: lmn new MyApp")
        return 0
    if not directory.is_dir():
        error(f"Not a directory: {directory}")
        return 2
    entries = sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    if not entries:
        print("The folder is empty.")
        return 0
    for entry in entries:
        marker = "[DIR] " if entry.is_dir() else "[FILE]"
        print(f"{marker:<7} {entry.name}")
    return 0


def cmd_project_open(args: argparse.Namespace) -> int:
    root = get_projects_root()
    target = (root / args.name).resolve()
    if not target.exists():
        error(f"Project not found: {target}")
        return 2
    print(f"Project path: {target}")
    editor = os.environ.get("EDITOR")
    if editor and shutil.which(editor):
        return subprocess.run([editor, str(target)], check=False).returncode
    warn("Set $EDITOR (e.g. export EDITOR=nano) to open projects automatically.")
    return 0


def cmd_project_rename(args: argparse.Namespace) -> int:
    if not safe_project_name(args.old_name) or not safe_project_name(args.new_name):
        error("Use simple folder names without slashes.")
        return 2
    root = get_projects_root()
    src = root / args.old_name
    dst = root / args.new_name
    if not src.exists():
        error(f"Project does not exist: {src}")
        return 2
    if dst.exists():
        error(f"Target already exists: {dst}")
        return 2
    src.rename(dst)
    ok(f"Renamed project: {args.old_name} -> {args.new_name}")
    return 0


def cmd_project_delete(args: argparse.Namespace) -> int:
    if not safe_project_name(args.name):
        error("Invalid project name.")
        return 2
    root = get_projects_root()
    target = root / args.name
    if not target.exists():
        error(f"Project not found: {target}")
        return 2
    if not getattr(args, "yes", False):
        if not prompt_yes_no(f"Delete project '{target}' permanently?", default=False):
            print("Cancelled.")
            return 0
    shutil.rmtree(target)
    ok(f"Deleted project: {args.name}")
    return 0


def cmd_project_search(args: argparse.Namespace) -> int:
    root = get_projects_root()
    query = args.query.casefold()
    title(f"Searching projects for '{args.query}'")
    if not root.is_dir():
        print("No projects folder yet.")
        return 0
    matches = sorted(
        (p for p in root.iterdir() if query in p.name.casefold()),
        key=lambda p: p.name.lower(),
    )
    if not matches:
        print("No matching projects found.")
        return 0
    for item in matches:
        tag = paint("[DIR]", "36;1") if item.is_dir() else "[FILE]"
        print(f"  {tag} {item.name}  ({item})")
    return 0
