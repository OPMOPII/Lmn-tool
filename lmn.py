#!/usr/bin/env python3

import sys
import platform
import shutil

def info():
    print("🔥 Lmn Tool v0.1")
    print("----------------")
    print("System:", platform.system())
    print("Python:", platform.python_version())

def doctor():
    tools = ["git", "python", "node", "java"]
    
    print("🩺 Checking tools...")
    
    for tool in tools:
        if shutil.which(tool):
            print("✅", tool)
        else:
            print("❌", tool)

def help():
    print("""
Lmn Tool commands:

lmn info
lmn doctor
""")

if len(sys.argv) < 2:
    help()
else:
    cmd = sys.argv[1]

    if cmd == "info":
        info()
    elif cmd == "doctor":
        doctor()
    else:
        help()
