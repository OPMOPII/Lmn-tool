"""Example built-in Lmn Tool plugin demonstrating the plugin interface."""

PLUGIN_NAME = "hello"
PLUGIN_VERSION = "1.0.0"
PLUGIN_DESCRIPTION = "Sample plugin that prints a greeting and environment tip."


def run(args: list[str]) -> int:
    target = " ".join(args).strip() or "Developer"
    print(f"Hello, {target}! Lmn Tool plugins are active.")
    return 0
