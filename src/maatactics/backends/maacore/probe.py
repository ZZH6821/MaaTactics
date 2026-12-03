"""Load and enqueue only. This module never connects a device or starts a task."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from .abi import MaaCoreABI
from .params import action_params, stage_params
from .startup import CLIENT_PACKAGES

PINNED_MAA_SHA = "67478591379d441e25a59156047c3f6163520fb7"


def run_contract(
    api: Any, output_dir: Path, *, client_type: str | None = None, guard_roster: bool = False
) -> dict[str, Any]:
    action = {"type": "Deploy", "name": "芬", "location": [4, 5], "direction": "Left"}
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "pinned_source_sha": PINNED_MAA_SHA,
        "device_connected": False,
        "tasks_started": False,
        "provenance": "unverified_external_runtime",
        "checks": {},
    }
    try:
        options = {}
        if client_type:
            options["startup_client_type"] = client_type
        if guard_roster:
            options["guard_roster"] = True
        api.initialize(output_dir / "user-data", **options)
        report["runtime_version"] = api.version()
        cases = {
            "valid_stage": ("SingleStep", stage_params("1-7"), True),
            "invalid_stage": (
                "SingleStep",
                stage_params("MaaTactics-Definitely-Invalid-Stage"),
                False,
            ),
            "documented_single_action": (
                "SingleStep",
                {"type": "copilot", "subtype": "action", "details": action},
                False,
            ),
            "source_actions_array": ("SingleStep", action_params(action), True),
        }
        if client_type:
            cases["startup"] = (
                "StartUp",
                {"client_type": client_type, "start_game_enabled": False},
                True,
            )
        if guard_roster:
            cases["roster"] = ("OperBox", {}, True)
        for name, (task_type, params, expected) in cases.items():
            task_id = api.append(task_type, params)
            report["checks"][name] = {
                "task_id": task_id,
                "accepted": task_id > 0,
                "expected_accepted": expected,
                "passed": (task_id > 0) == expected,
            }
        report["passed"] = all(c["passed"] for c in report["checks"].values())
    except Exception as error:
        report["passed"] = False
        report["error"] = {"type": type(error).__name__, "message": str(error)}
    finally:
        api.close()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--resource-root", type=Path)
    parser.add_argument("--client-type", choices=CLIENT_PACKAGES)
    parser.add_argument("--guard-roster", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/probe"))
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    result_file = output / "report.json"
    if args.child:
        try:
            api = MaaCoreABI(args.runtime_root, args.resource_root)
            report = run_contract(
                api, output, client_type=args.client_type, guard_roster=args.guard_roster
            )
            report["resource_profile"] = api.resource_profile
            with api.library_path.open("rb") as library:
                report["library_sha256"] = hashlib.file_digest(library, "sha256").hexdigest()
        except Exception as error:
            report = {
                "passed": False,
                "error": {"type": type(error).__name__, "message": str(error)},
            }
        result_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        raise SystemExit(0 if report["passed"] else 1)
    command = [
        sys.executable,
        "-m",
        "maatactics.backends.maacore.probe",
        "--child",
        "--runtime-root",
        str(args.runtime_root.resolve()),
        "--output-dir",
        str(output),
    ]
    if args.resource_root:
        command.extend(["--resource-root", str(args.resource_root.resolve())])
    if args.client_type:
        command.extend(["--client-type", args.client_type])
    if args.guard_roster:
        command.append("--guard-roster")
    result_file.unlink(missing_ok=True)
    try:
        with (output / "worker.log").open("w", encoding="utf-8") as log:
            process = subprocess.run(command, stdout=log, stderr=log, timeout=args.timeout)
        if result_file.exists():
            report = json.loads(result_file.read_text(encoding="utf-8"))
        else:
            report = {
                "passed": False,
                "error": {"type": "WorkerExited", "exit_code": process.returncode},
            }
        if process.returncode != 0 and report.get("passed"):
            report = {
                "passed": False,
                "error": {"type": "WorkerExitMismatch", "exit_code": process.returncode},
            }
    except subprocess.TimeoutExpired:
        report = {"passed": False, "error": {"type": "Timeout", "timeout_seconds": args.timeout}}
    result_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report.get("passed") else 1)


if __name__ == "__main__":
    main()
