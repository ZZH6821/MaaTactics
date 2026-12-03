"""Prepare a pinned device-test profile after probing a local full MaaCore installation."""

import argparse
import hashlib
import json
import subprocess
import sys
import tomllib
from datetime import date, datetime, time, timezone
from pathlib import Path

from maatactics.backends.maacore.abi import library_name
from maatactics.backends.maacore.copilot_validation import check_runtime
from maatactics.backends.maacore.resources import verify_battle_resources
from maatactics.backends.maacore.startup import startup_settings
from maatactics.domain import TacticsError


def files_sha256(root: Path, files) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in files if p.is_file()):
        name = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def library_sha256(runtime: Path) -> str:
    with (runtime / library_name()).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def runtime_files_sha256(runtime: Path) -> str:
    libraries = (
        path
        for path in runtime.iterdir()
        if {".dll", ".so", ".dylib"}.intersection(suffix.lower() for suffix in path.suffixes)
    )
    return files_sha256(runtime, libraries)


def probe_full(
    profile: dict, output: Path, *, client_type: str | None = None, guard_roster: bool = False
) -> dict:
    runtime = Path(profile["runtime_root"]).resolve(strict=True)
    resources = Path(profile.get("resource_root") or runtime).resolve(strict=True)
    resource_dir = resources / "resource"
    if not resource_dir.is_dir():
        raise ValueError(f"Full MaaCore resources are missing: {resource_dir}")

    def fingerprint():
        return {
            "library_sha256": library_sha256(runtime),
            "runtime_files_sha256": runtime_files_sha256(runtime),
            "resource_tree_sha256": files_sha256(resource_dir, resource_dir.rglob("*")),
        }

    before = fingerprint()
    command = [
        sys.executable,
        "-m",
        "maatactics.backends.maacore.probe",
        "--runtime-root",
        str(runtime),
        "--resource-root",
        str(resources),
        "--output-dir",
        str(output),
    ]
    if client_type:
        command.extend(["--client-type", client_type])
    if guard_roster:
        command.append("--guard-roster")
    result = subprocess.run(command, capture_output=True, timeout=70)
    report_path = output / "report.json"
    if result.returncode != 0 or not report_path.is_file():
        detail = "" if report_path.is_file() else result.stderr.decode(errors="replace").strip()
        raise ValueError(f"Full MaaCore probe failed. See {report_path}. {detail}".rstrip())
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not (
        report["passed"]
        and report["resource_profile"] == "full"
        and report["device_connected"] is False
        and report["tasks_started"] is False
        and report["library_sha256"] == before["library_sha256"]
    ):
        raise ValueError(f"The probe did not confirm a full MaaCore runtime: {report_path}")
    if before != fingerprint():
        raise ValueError(f"MaaCore files changed during the probe: {runtime}")
    return {
        **before,
        "resource_profile": "full",
        "runtime_version": report["runtime_version"],
        "runtime_root": str(runtime),
        "resource_root": str(resources),
        "client_type": client_type,
        "roster_guard_checked": guard_roster,
        "probe_report": report_path.relative_to(output.parent).as_posix(),
    }


def toml_value(value) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (date, time, datetime)):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        fields = (f"{toml_value(key)} = {toml_value(item)}" for key, item in value.items())
        return "{ " + ", ".join(fields) + " }"
    raise TypeError(f"Unsupported TOML value: {type(value).__name__}")


def prepare(
    config: Path, profile_name: str, output: Path, previous_report: Path | None = None
) -> dict:
    source = tomllib.loads(config.read_text(encoding="utf-8"))
    profile = source["devices"][profile_name]
    startup = profile.get("startup", {})
    if "startup" in profile:
        startup_profile = profile
        if isinstance(startup, dict) and "runtime_root" in startup:
            # An initial configuration may omit the pin that this tool supplies.
            startup_profile = {"startup": {"expected_sha256": "pending probe", **startup}}
        startup_settings(startup_profile)
    previous = {}
    if previous_report:
        baseline = json.loads(previous_report.read_text(encoding="utf-8"))
        if baseline["profile"] != profile_name:
            raise ValueError("The previous report must describe the same device profile")
        previous = baseline["runtimes"]
    output.mkdir(parents=True, exist_ok=False)
    runtimes = {}
    if "expected_resource_sha256" in profile:
        runtime = check_runtime(profile)
        resources = Path(profile.get("resource_root") or runtime).resolve(strict=True)
        runtimes["device"] = {
            "resource_profile": "battle-v1",
            "library_sha256": profile["expected_sha256"],
            "runtime_files_sha256": runtime_files_sha256(runtime),
            "resource_manifest_sha256": verify_battle_resources(
                resources, profile["expected_resource_sha256"]
            ),
        }
    else:
        runtimes["device"] = probe_full(
            profile,
            output / "device-probe",
            client_type=startup.get("client_type") if "runtime_root" not in startup else None,
            guard_roster=bool(profile.get("roster_account")),
        )
        profile["expected_sha256"] = runtimes["device"]["library_sha256"]
    if "runtime_root" in startup:
        runtimes["startup"] = probe_full(
            {"runtime_root": startup["runtime_root"]},
            output / "startup-probe",
            client_type=startup["client_type"],
        )
        startup["expected_sha256"] = runtimes["startup"]["library_sha256"]

    comparison = {}
    for role in sorted(runtimes.keys() | previous.keys()):
        if previous_report is None:
            comparison[role] = "uncompared"
        elif role not in runtimes:
            comparison[role] = "removed"
        elif role not in previous:
            comparison[role] = "added"
        else:
            comparison[role] = "same" if runtimes[role] == previous[role] else "changed"

    output_config = output / "device.local.toml"
    lines = []
    if "data_root" in source:
        lines.append(f"data_root = {toml_value(source['data_root'])}")
    lines.extend(("", f"[devices.{toml_value(profile_name)}]"))
    lines.extend(f"{toml_value(key)} = {toml_value(value)}" for key, value in profile.items())
    output_config.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = {
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        "profile": profile_name,
        "config": output_config.name,
        "device_connected": False,
        "runtimes": runtimes,
        "runtime_comparison": comparison,
    }
    (output / "preflight.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--previous-report", type=Path)
    args = parser.parse_args()
    try:
        report = prepare(args.config, args.profile, args.output_dir.resolve(), args.previous_report)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        TacticsError,
        subprocess.TimeoutExpired,
    ) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
