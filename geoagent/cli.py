"""GeoAgent command-line entry point.

Usage:
    geoagent init          Configure API keys, models and ports
    geoagent config show   Show the saved configuration (keys masked)
    geoagent doctor        Report configuration health
    geoagent api           Start the FastAPI backend
    geoagent ui            Start the Streamlit app
    geoagent run           Start both
"""

from __future__ import annotations

import argparse
import getpass
import importlib.metadata
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from geoagent import config_store
from geoagent.core.paths import config_path, home_dir

GROQ_MODELS = [
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "mixtral-8x7b-32768",
]
GEMINI_MODELS = ["gemini-2.5-flash", "gemini-2.5-pro"]


def _load() -> Dict[str, Any]:
    return config_store.load()


def _prepare() -> Dict[str, Any]:
    cfg = _load()
    config_store.apply_to_env(cfg)
    return cfg


def _prompt(label: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    return input(f"{label}{suffix}: ").strip() or default


def _choose_model(label: str, options: List[str], default: str) -> str:
    print(f"  Available {label} models:")
    for index, model in enumerate(options, start=1):
        print(f"    {index}. {model}")
    choice = _prompt(f"  {label} model (number or custom name)", default)
    if choice.isdigit() and 1 <= int(choice) <= len(options):
        return options[int(choice) - 1]
    return choice


def cmd_init(_args: argparse.Namespace) -> int:
    path = config_path()
    cfg = _load()
    print("GeoAgent setup")
    print("--------------")
    print(f"Config will be saved to {path}")
    print("Enter up to 4 Groq keys for automatic rotation (blank to skip).\n")

    keys: List[str] = []
    for index in range(1, 5):
        existing = cfg["groq_keys"][index - 1] if len(cfg["groq_keys"]) >= index else ""
        prompt = f"Groq API key #{index}" + (" (already set, Enter to keep)" if existing else "")
        value = getpass.getpass(prompt + ": ").strip()
        if value:
            keys.append(value)
        elif existing:
            keys.append(existing)

    gemini = getpass.getpass(
        "Gemini API key" + (" (already set, Enter to keep)" if cfg["gemini_key"] else "") + ": "
    ).strip() or str(cfg["gemini_key"])

    if not keys and not gemini:
        print("\nNo key provided. You can add one later with `geoagent config set`.")

    cfg["groq_keys"] = keys
    cfg["gemini_key"] = gemini
    cfg["primary_model"] = _choose_model("Groq", GROQ_MODELS, str(cfg["primary_model"]))
    cfg["fallback_model"] = _choose_model("Groq fallback", GROQ_MODELS, str(cfg["fallback_model"]))
    cfg["gemini_model"] = _choose_model("Gemini", GEMINI_MODELS, str(cfg["gemini_model"]))
    cfg["api_port"] = int(_prompt("API port", str(cfg["api_port"])))
    cfg["ui_port"] = int(_prompt("Streamlit port", str(cfg["ui_port"])))
    cfg["allowed_origins"] = _prompt("Allowed CORS origins", str(cfg["allowed_origins"]))
    cfg["highlight_color"] = _prompt("Map highlight color (hex)", str(cfg["highlight_color"]))

    config_store.save(cfg, path)
    print(f"\nSaved {path}")
    print("Next: geoagent doctor  (then geoagent run)")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    cfg = _load()
    action = args.config_action or "show"
    if action == "path":
        print(config_path())
        return 0
    if action == "set":
        key = args.key
        if key not in config_store.DEFAULTS:
            print(f"Unknown key: {key}")
            return 2
        value: Any = args.value
        if key == "groq_keys":
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                value = [value]
        elif key in ("api_port", "ui_port"):
            value = int(value)
        cfg[key] = value
        config_store.save(cfg)
        print(f"Set {key}")
        return 0
    print(f"Config: {config_path()}")
    print(f"  Groq keys     : {', '.join(config_store.mask(k) for k in cfg['groq_keys']) or '(not set)'}")
    print(f"  Gemini key    : {config_store.mask(cfg['gemini_key'])}")
    print(f"  Primary model : {cfg['primary_model']}")
    print(f"  Fallback model: {cfg['fallback_model']}")
    print(f"  Gemini model  : {cfg['gemini_model']}")
    print(f"  API port      : {cfg['api_port']}")
    print(f"  UI port       : {cfg['ui_port']}")
    print(f"  CORS origins  : {cfg['allowed_origins']}")
    print(f"  Highlight     : {cfg['highlight_color']}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg = _prepare()
    ok = bool(cfg["groq_keys"] or cfg["gemini_key"])
    print(f"Config file : {config_path()}")
    print(f"Data home   : {home_dir()}")
    print(f"Keys        : {len(cfg['groq_keys'])} Groq, {'Gemini' if cfg['gemini_key'] else 'no Gemini'}")
    print(f"Models      : {cfg['primary_model']} (fallback {cfg['fallback_model']})")
    print(f"Ports       : API {cfg['api_port']}, UI {cfg['ui_port']}")
    if not ok:
        print("STATUS: NOT READY — run `geoagent init` to add a key.")
        return 1
    if args.check:
        from geoagent.core.llm_chain import complete

        try:
            result = complete([{"role": "user", "content": "Reply with OK."}], max_tokens=8)
            print(f"STATUS: OK — provider {result.provider} replied.")
            return 0
        except Exception as exc:
            print(f"STATUS: provider check failed: {exc}")
            return 1
    print("STATUS: READY — run `geoagent run`.")
    return 0


def cmd_api(args: argparse.Namespace) -> int:
    cfg = _prepare()
    port = args.port or int(cfg["api_port"])
    import uvicorn

    uvicorn.run("geoagent.main:app", host=args.host, port=port, reload=args.reload)
    return 0


def _ui_app_path() -> Path:
    return Path(__file__).resolve().parent / "ui" / "app.py"


def cmd_ui(args: argparse.Namespace) -> int:
    cfg = _prepare()
    port = args.port or int(cfg["ui_port"])
    app = _ui_app_path()
    if not app.is_file():
        print(f"Streamlit app not found: {app}")
        return 1
    command = [
        sys.executable, "-m", "streamlit", "run", str(app),
        "--server.port", str(port),
        "--server.address", args.address,
        "--browser.gatherUsageStats", "false",
    ]
    return subprocess.call(command, env=os.environ.copy())


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _prepare()
    api_port = args.api_port or int(cfg["api_port"])
    ui_port = args.ui_port or int(cfg["ui_port"])
    ui_app = _ui_app_path()
    commands = [
        [sys.executable, "-m", "uvicorn", "geoagent.main:app",
         "--host", "0.0.0.0", "--port", str(api_port)],
        [sys.executable, "-m", "streamlit", "run", str(ui_app),
         "--server.port", str(ui_port), "--server.address", "0.0.0.0",
         "--browser.gatherUsageStats", "false"],
    ]
    processes = [subprocess.Popen(command, env=os.environ.copy()) for command in commands]
    try:
        for process in processes:
            process.wait()
    except KeyboardInterrupt:
        for process in processes:
            process.terminate()
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    """Start the React development server from the source checkout."""
    frontend = Path(__file__).resolve().parents[1] / "frontend"
    if not (frontend / "package.json").is_file():
        print("React frontend not found.")
        return 1
    npm = "npm.cmd" if os.name == "nt" else "npm"
    command = [npm, "run", "dev", "--", "--host", args.host, "--port", str(args.port)]
    return subprocess.call(command, cwd=frontend, env=os.environ.copy())


def cmd_backup(args: argparse.Namespace) -> int:
    from scripts import backup

    if args.backup_action == "now":
        print(backup.create_backup())
    elif args.backup_action == "status":
        print(json.dumps(backup.status(), indent=2))
    elif args.backup_action == "restore":
        destination = Path(args.destination) if args.destination else None
        print(backup.restore_backup(Path(args.archive), destination))
    return 0


def cmd_version(_args: argparse.Namespace) -> int:
    try:
        version = importlib.metadata.version("geoagent")
    except importlib.metadata.PackageNotFoundError:
        version = "0.1.0 (source checkout)"
    print(version)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="geoagent", description="GeoAgent — geospatial AI assistant")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("init", help="Configure keys, models and ports").set_defaults(func=cmd_init)

    config_parser = sub.add_parser("config", help="Manage configuration")
    config_sub = config_parser.add_subparsers(dest="config_action")
    config_sub.add_parser("show", help="Show config (keys masked)").set_defaults(func=cmd_config)
    config_sub.add_parser("path", help="Print config file path").set_defaults(func=cmd_config)
    set_parser = config_sub.add_parser("set", help="Set one config value")
    set_parser.add_argument("key", choices=list(config_store.DEFAULTS))
    set_parser.add_argument("value")
    set_parser.set_defaults(func=cmd_config)

    doctor = sub.add_parser("doctor", help="Check configuration")
    doctor.add_argument("--check", action="store_true", help="Make a live provider call")
    doctor.set_defaults(func=cmd_doctor)

    api = sub.add_parser("api", help="Start the FastAPI backend")
    api.add_argument("--host", default="0.0.0.0")
    api.add_argument("--port", type=int)
    api.add_argument("--reload", action="store_true")
    api.set_defaults(func=cmd_api)

    ui = sub.add_parser("ui", help="Start the Streamlit app")
    ui.add_argument("--port", type=int)
    ui.add_argument("--address", default="0.0.0.0")
    ui.set_defaults(func=cmd_ui)

    run = sub.add_parser("run", help="Start API and UI together")
    run.add_argument("--api-port", type=int)
    run.add_argument("--ui-port", type=int)
    run.set_defaults(func=cmd_run)

    web = sub.add_parser("web", help="Start the React UI")
    web.add_argument("--host", default="0.0.0.0")
    web.add_argument("--port", type=int, default=5173)
    web.set_defaults(func=cmd_web)

    backup_parser = sub.add_parser("backup", help="Create or restore data snapshots")
    backup_sub = backup_parser.add_subparsers(dest="backup_action", required=True)
    backup_sub.add_parser("now", help="Create a snapshot").set_defaults(func=cmd_backup)
    backup_sub.add_parser("status", help="Show snapshot status").set_defaults(func=cmd_backup)
    restore = backup_sub.add_parser("restore", help="Restore a snapshot")
    restore.add_argument("archive")
    restore.add_argument("--destination")
    restore.set_defaults(func=cmd_backup)

    sub.add_parser("version", help="Print version").set_defaults(func=cmd_version)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
