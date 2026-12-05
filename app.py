#!/usr/bin/env python3
"""Start the local dashboard.

    python app.py                 # opens http://127.0.0.1:5310 in your browser
    python app.py --port 9000
    python app.py --no-browser

Keep this window open: the profile refresh schedule only runs while it is.
"""

from __future__ import annotations

import argparse
import logging
import sys
import threading
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from webapp.server import serve  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Job Apply dashboard")
    parser.add_argument("--port", type=int, default=5310)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    httpd = serve(args.port)
    url = f"http://127.0.0.1:{httpd.server_port}"
    print(f"\n  Job Apply dashboard running at {url}")
    print("  Keep this window open. Press Ctrl+C to stop.\n")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  Stopped.")


if __name__ == "__main__":
    main()
