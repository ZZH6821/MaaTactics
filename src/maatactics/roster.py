"""Local account roster imports and snapshots."""

import json
import os
import re
import tempfile
from contextlib import suppress
from pathlib import Path

from maatactics.domain import TacticsError, utc_now

ACCOUNT_KEY_PATTERN = r"[a-z0-9][a-z0-9_-]{0,63}"
MAX_SNAPSHOT_BYTES = 1024 * 1024
MAX_OPERATORS = 4096
IMPORT_SOURCE = "maa_oper_box_import"


def valid_account_key(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(ACCOUNT_KEY_PATTERN, value) is not None


def normalize_operators(rows: object) -> list[dict]:
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_OPERATORS:
        raise TacticsError("ROSTER_DATA_INVALID", "Expected a nonempty list of owned operators")
    operators: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise TacticsError("ROSTER_DATA_INVALID", "Invalid operator record")
        operator = {field: row.get(field) for field in ("id", "name")}
        if any(
            not isinstance(value, str) or not value.strip() or len(value) > 256
            for value in operator.values()
        ):
            raise TacticsError("ROSTER_DATA_INVALID", "Operator ID and name are required")
        for field, minimum, maximum in (
            ("rarity", 1, 6),
            ("elite", 0, 2),
            ("level", 1, 90),
            ("potential", 1, 6),
        ):
            value = row.get(field)
            if type(value) is not int or not minimum <= value <= maximum:
                raise TacticsError("ROSTER_DATA_INVALID", f"Invalid operator {field}")
            operator[field] = value
        previous = operators.setdefault(operator["id"], operator)
        if previous != operator:
            raise TacticsError("ROSTER_DATA_INVALID", "Conflicting records for an operator ID")
    return [operators[key] for key in sorted(operators)]


class RosterStore:
    def __init__(self, data_root: Path):
        self.directory = data_root / "rosters"

    def _path(self, account_key: str) -> Path:
        if not valid_account_key(account_key):
            raise TacticsError("INVALID_ARGUMENT", "Invalid roster account key")
        return self.directory / f"account-{account_key}.json"

    def import_file(self, account_key: str, source: Path, *, replace: bool = False) -> dict:
        path = self._path(account_key)
        try:
            with source.open("rb") as stream:
                encoded = stream.read(MAX_SNAPSHOT_BYTES + 1)
            if len(encoded) > MAX_SNAPSHOT_BYTES:
                raise ValueError("Roster export exceeds 1 MiB")
            rows = json.loads(encoded.decode("utf-8-sig"))
        except OSError as error:
            raise TacticsError(
                "ROSTER_STORAGE_ERROR", "Could not read the roster export"
            ) from error
        except (ValueError, RecursionError) as error:
            raise TacticsError("ROSTER_DATA_INVALID", "Invalid MAA roster export JSON") from error
        if (
            not isinstance(rows, list)
            or len(rows) > MAX_OPERATORS
            or any(not isinstance(row, dict) or type(row.get("own")) is not bool for row in rows)
        ):
            raise TacticsError("ROSTER_DATA_INVALID", "Expected a MAA toolbox roster export")

        snapshot = {
            "schema_version": "1.0",
            "account_key": account_key,
            "imported_at": utc_now(),
            "source": IMPORT_SOURCE,
            "operators": normalize_operators([row for row in rows if row["own"]]),
        }
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            # Keep the lock file in place so concurrent imports always lock the same file.
            with path.with_suffix(".lock").open("a+b") as lock:
                lock.seek(0)
                try:
                    if os.name == "nt":
                        import msvcrt

                        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as error:
                    raise TacticsError(
                        "ROSTER_BUSY", "Could not lock this account roster"
                    ) from error
                if not replace:
                    self._check_replacement(account_key, snapshot["operators"])
                self._write(path, snapshot)
        except OSError as error:
            raise TacticsError(
                "ROSTER_STORAGE_ERROR", "Could not save the roster snapshot"
            ) from error
        return snapshot

    def _check_replacement(self, account_key: str, operators: list[dict]) -> None:
        try:
            previous = self.load(account_key)
        except TacticsError as error:
            if error.code != "ROSTER_NOT_FOUND":
                raise
            return
        imported_ids = {operator["id"] for operator in operators}
        missing = sum(operator["id"] not in imported_ids for operator in previous["operators"])
        if missing:
            raise TacticsError(
                "ROSTER_INCOMPLETE",
                f"Import omits {missing} saved operator(s). Use --replace to overwrite the roster",
                details={"missing_operator_count": missing},
            )

    def _write(self, path: Path, snapshot: dict) -> None:
        temporary = None
        try:
            encoded = (json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            if len(encoded) > MAX_SNAPSHOT_BYTES:
                raise TacticsError("ROSTER_DATA_INVALID", "Roster snapshot exceeds 1 MiB")
            with tempfile.NamedTemporaryFile(
                dir=self.directory, suffix=".tmp", delete=False
            ) as out:
                temporary = Path(out.name)
                out.write(encoded)
            os.replace(temporary, path)
        except (OSError, UnicodeError) as error:
            raise TacticsError(
                "ROSTER_STORAGE_ERROR",
                "Could not save the roster snapshot",
            ) from error
        finally:
            if temporary is not None:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)

    def load(self, account_key: str) -> dict:
        path = self._path(account_key)
        try:
            with path.open("rb") as stream:
                encoded = stream.read(MAX_SNAPSHOT_BYTES + 1)
            if len(encoded) > MAX_SNAPSHOT_BYTES:
                raise ValueError("Roster snapshot exceeds 1 MiB")
            snapshot = json.loads(encoded.decode("utf-8"))
        except FileNotFoundError as error:
            raise TacticsError("ROSTER_NOT_FOUND", "No roster saved for this account") from error
        except OSError as error:
            raise TacticsError(
                "ROSTER_STORAGE_ERROR", "Could not read the roster snapshot"
            ) from error
        except (ValueError, RecursionError) as error:
            raise TacticsError("ROSTER_DATA_INVALID", "Invalid saved roster snapshot") from error
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("schema_version") != "1.0"
            or snapshot.get("account_key") != account_key
        ):
            raise TacticsError("ROSTER_DATA_INVALID", "Invalid saved roster metadata")
        source = snapshot.get("source")
        if source == IMPORT_SOURCE:
            metadata = ("imported_at",)
        elif source == "maacore_oper_box":
            metadata = ("scanned_at", "runtime_version")
        else:
            raise TacticsError("ROSTER_DATA_INVALID", "Invalid saved roster source")
        if any(
            not isinstance(snapshot.get(field), str) or not snapshot[field] for field in metadata
        ):
            raise TacticsError("ROSTER_DATA_INVALID", "Invalid saved roster metadata")
        snapshot["operators"] = normalize_operators(snapshot.get("operators"))
        return snapshot
