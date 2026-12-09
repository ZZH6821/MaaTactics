"""Import a MAA toolbox JSON export into MaaTactics' local roster store."""

import argparse
import tomllib
from pathlib import Path

from maatactics.domain import TacticsError
from maatactics.roster import RosterStore


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="Local MaaTactics TOML config")
    parser.add_argument("--account-key", required=True, help="Local account alias")
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Allow an import to remove previously saved operators",
    )
    parser.add_argument("export", type=Path, help="MAA toolbox roster JSON export")
    args = parser.parse_args()
    try:
        config = tomllib.loads(args.config.read_text(encoding="utf-8"))
        data_root = Path(config.get("data_root", "runtime")).resolve()
        snapshot = RosterStore(data_root).import_file(
            args.account_key, args.export, replace=args.replace
        )
    except TacticsError as error:
        parser.exit(1, f"{error.code}: {error}\n")
    except (OSError, TypeError, ValueError) as error:
        parser.exit(1, f"Invalid MaaTactics config: {error}\n")
    print(f"Saved {len(snapshot['operators'])} owned operators for {snapshot['account_key']}.")


if __name__ == "__main__":
    main()
