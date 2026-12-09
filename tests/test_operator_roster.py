import json
import subprocess
import sys

import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from maatactics.domain import TacticsError
from maatactics.roster import MAX_SNAPSHOT_BYTES, RosterStore

FANG = {
    "id": "char_123_fang",
    "name": "芬",
    "rarity": 3,
    "elite": 1,
    "level": 55,
    "potential": 6,
}
JESSICA = {
    "id": "char_235_jesica",
    "name": "杰西卡",
    "rarity": 4,
    "elite": 1,
    "level": 45,
    "potential": 5,
}


def write_export(path, *rows):
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8-sig")
    return path


def write_legacy_snapshot(path, account_key):
    path.parent.mkdir(parents=True, exist_ok=True)
    snapshot = {
        "schema_version": "1.0",
        "account_key": account_key,
        "scanned_at": "2026-12-03T08:00:00Z",
        "runtime_version": "v6.23.3",
        "source": "maacore_oper_box",
        "operators": [FANG],
    }
    path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    return snapshot


async def test_cli_import_and_mcp_read_use_the_same_offline_store(tmp_path):
    config = tmp_path / "device.local.toml"
    config.write_text(f"data_root = '{tmp_path}'\n[devices.p6]\n", encoding="utf-8")
    legacy = write_legacy_snapshot(tmp_path / "rosters/account-older.json", "older")
    export = write_export(
        tmp_path / "Arknights_OperBox_Export.json",
        {**JESSICA, "own": True},
        {"id": "char_002_amiya", "name": "阿米娅", "own": False, "level": 0, "potential": 0},
        {**FANG, "own": True},
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "maatactics.adapters.roster_import",
            "--config",
            str(config),
            "--account-key",
            "main",
            str(export),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert "Saved 2 owned operators for main" in result.stdout
    saved = json.loads((tmp_path / "rosters/account-main.json").read_text(encoding="utf-8"))
    assert saved["source"] == "maa_oper_box_import" and saved["imported_at"]
    assert saved["operators"] == [FANG, JESSICA]

    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "maatactics.adapters.mcp.server", "--config", str(config)],
    )
    async with Client(parameters, read_timeout_seconds=15) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert "get_operator_roster" in names and "scan_operator_roster" not in names
        for account_key, expected in (("main", saved), ("older", legacy)):
            response = await client.call_tool("get_operator_roster", {"account_key": account_key})
            assert not response.is_error
            assert response.structured_content == expected
        bad_key = await client.call_tool("get_operator_roster", {"account_key": "../other"})
        assert bad_key.structured_content["error"]["code"] == "INVALID_ARGUMENT"


def test_missing_known_operator_requires_explicit_replacement(tmp_path):
    store = RosterStore(tmp_path)
    path = store.directory / "account-main.json"
    write_legacy_snapshot(path, "main")
    previous = path.read_bytes()
    export = write_export(tmp_path / "export.json", {**JESSICA, "own": True})

    with pytest.raises(TacticsError, match="--replace") as failure:
        store.import_file("main", export)
    assert failure.value.code == "ROSTER_INCOMPLETE"
    assert path.read_bytes() == previous

    saved = store.import_file("main", export, replace=True)
    assert store.load("main") == saved
    assert saved["operators"] == [JESSICA]

    write_export(export, {**JESSICA, "own": True, "level": 50}, {**FANG, "own": True})
    assert store.import_file("main", export)["operators"] == [FANG, {**JESSICA, "level": 50}]


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{**FANG, "own": False}],
        [FANG],
        [{**FANG, "own": 1}],
        [{**FANG, "own": True, "level": True}],
        [{**FANG, "own": True}, {**FANG, "own": True, "level": 30}],
    ],
)
def test_invalid_import_leaves_previous_snapshot_even_with_replace(tmp_path, rows):
    store = RosterStore(tmp_path)
    path = store.directory / "account-main.json"
    write_legacy_snapshot(path, "main")
    previous = path.read_bytes()
    export = write_export(tmp_path / "export.json", *rows)

    with pytest.raises(TacticsError) as failure:
        store.import_file("main", export, replace=True)
    assert failure.value.code == "ROSTER_DATA_INVALID"
    assert path.read_bytes() == previous


@pytest.mark.parametrize("data", [b"{", b" " * (MAX_SNAPSHOT_BYTES + 1)])
def test_invalid_export_is_rejected_before_creating_roster(tmp_path, data):
    store = RosterStore(tmp_path)
    export = tmp_path / "export.json"
    export.write_bytes(data)
    with pytest.raises(TacticsError) as failure:
        store.import_file("main", export)
    assert failure.value.code == "ROSTER_DATA_INVALID"
    assert not store.directory.exists()


def test_storage_replace_error_preserves_previous_file(tmp_path, monkeypatch):
    store = RosterStore(tmp_path)
    path = store.directory / "account-main.json"
    write_legacy_snapshot(path, "main")
    previous = path.read_bytes()
    export = write_export(tmp_path / "export.json", {**FANG, "own": True})

    def fail_replace(*_):
        raise OSError("simulated write error")

    monkeypatch.setattr("maatactics.roster.os.replace", fail_replace)
    with pytest.raises(TacticsError) as failure:
        store.import_file("main", export)
    assert failure.value.code == "ROSTER_STORAGE_ERROR"
    assert path.read_bytes() == previous
    assert not list(store.directory.glob("*.tmp"))


def test_concurrent_import_cannot_replace_roster_between_check_and_write(tmp_path, monkeypatch):
    store = RosterStore(tmp_path)
    concurrent = RosterStore(tmp_path)
    export = write_export(tmp_path / "export.json", {**FANG, "own": True})
    other_export = write_export(tmp_path / "other.json", {**JESSICA, "own": True})
    write = store._write

    def write_with_concurrent_import(path, snapshot):
        with pytest.raises(TacticsError) as failure:
            concurrent.import_file("main", other_export, replace=True)
        assert failure.value.code == "ROSTER_BUSY"
        write(path, snapshot)

    monkeypatch.setattr(store, "_write", write_with_concurrent_import)
    store.import_file("main", export)
    assert concurrent.load("main")["operators"] == [FANG]
    assert concurrent.import_file("main", other_export, replace=True)["operators"] == [JESSICA]
