#!/usr/bin/env python3
"""Generate 256x256 store icon and 90x90 APPLaunch desktop icon (no text)."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bamboo.logo import make_app_icon  # shared with the home card


def main() -> None:
    assets = ROOT / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    make_app_icon(256).save(assets / "store_icon_256.png")
    make_app_icon(90).save(assets / "bamboo.png")
    print("Generated assets/store_icon_256.png and assets/bamboo.png")


if __name__ == "__main__":
    main()
