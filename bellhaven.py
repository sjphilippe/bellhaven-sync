#!/usr/bin/env python3
"""Bellhaven website -> CRM sync.

  python bellhaven.py run      scrape + match + refresh the review queue (never writes to the CRM)
  python bellhaven.py serve    open the review app at http://127.0.0.1:8000
  python bellhaven.py status   print the queue counts
"""
import collections
import sys


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "help"
    if cmd == "run":
        from bhsync import pipeline
        pipeline.run()
    elif cmd == "serve":
        from bhsync import review_app
        review_app.serve()
    elif cmd == "status":
        from bhsync import store
        props = store.load()["proposals"].values()
        c = collections.Counter((p["status"], p["kind"]) for p in props)
        for (status, kind), n in sorted(c.items()):
            print(f"{status:<11} {kind:<15} {n}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
