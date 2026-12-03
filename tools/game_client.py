"""Read the installed Android game client version from a configured test device."""

import argparse
import asyncio
import json
import re
import subprocess
import tomllib
from pathlib import Path

from maatactics.backends.maacore.startup import CLIENT_PACKAGES


def parse_package_dump(output: str, package: str) -> dict:
    version_name = re.search(r"^[ \t]*versionName=(\S[^\r\n]*)", output, re.MULTILINE)
    version_code = re.search(r"^[ \t]*versionCode=(\d+)(?=\s|$)", output, re.MULTILINE)
    installed = re.search(r"^[ \t]*lastUpdateTime=([^\r\n]+)", output, re.MULTILINE)
    if not version_name or not version_code or version_name[1].strip() == "null":
        raise RuntimeError(f"Could not read the installed version of {package}")
    return {
        "package": package,
        "version_name": version_name[1].strip(),
        "version_code": int(version_code[1]),
        "last_update_time_device": installed[1].strip() if installed else None,
    }


async def read_game_client(config: Path, profile: str, client_type: str) -> dict:
    package = CLIENT_PACKAGES[client_type]
    try:
        device = tomllib.loads(config.read_text(encoding="utf-8"))["devices"][profile]
        result = await asyncio.to_thread(
            subprocess.run,
            [device["adb_path"], "-s", device["address"], "shell", "dumpsys", "package", package],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
    except (OSError, KeyError, ValueError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(
            f"Could not query {package} for device profile {profile}: {error}"
        ) from error
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"ADB could not read package {package}: {detail}")
    return {"client_type": client_type, **parse_package_dump(result.stdout, package)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--client-type", choices=CLIENT_PACKAGES, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = asyncio.run(read_game_client(args.config, args.profile, args.client_type))
    except RuntimeError as error:
        parser.exit(1, f"{error}\n")
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    print(payload, end="")


if __name__ == "__main__":
    main()
