from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent / "src"))

from rtx_power_tray.main import main

raise SystemExit(main())
