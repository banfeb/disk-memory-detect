"""Same commands as the installed dmd entry point. No implicit system drive scan."""
from dmd.cli.main import main

if __name__ == "__main__":
    raise SystemExit(main())
