"""预览或同步镁学助手的通用企微菜单。"""

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.adapters import wecom
from app.adapters.base import DeliveryFailure
from app.services import wecom_portal as portal


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="仅打印菜单，不调用企微")
    args = parser.parse_args(argv)
    menu = portal.get_menu()
    if args.dry_run:
        print(json.dumps(menu, ensure_ascii=False, indent=2))
        return
    try:
        wecom.sync_menu(menu)
    except DeliveryFailure as exc:
        raise SystemExit(str(exc)) from None
    print("企微菜单已同步")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
