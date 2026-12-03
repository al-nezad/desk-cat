"""Run the whole Desk Cat test suite headless (CI and local).

Usage (from anywhere):  python tests/run_all.py [-q] [-k PATTERN] [test-file-glob]
    -q          one line per test instead of verbose output
    -k PATTERN  only tests whose id contains PATTERN (unittest -k semantics)
    glob        test file pattern, default "test*.py"
Exit code 0 only if every test passed (unexpected successes of @expectedFailure tests fail the run).
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import tests.helpers as helpers  # noqa: E402  (isolation before any deskcat import)
import PIL  # noqa: E402


def main(argv):
    verbosity, patterns, glob = 2, [], "test*.py"
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "-q":
            verbosity = 1
        elif a == "-k" and args:
            patterns.append(args.pop(0))
        elif a in ("-h", "--help"):
            print(__doc__)
            return 2
        else:
            glob = a
    print(f"Desk Cat tests: Python {sys.version.split()[0]}, Pillow {PIL.__version__}, CI={os.environ.get('CI', '')!r}, "
          f"isolated APPDATA under {helpers.TEMP_ROOT}", flush=True)
    loader = unittest.TestLoader()
    if patterns:
        loader.testNamePatterns = [p if "*" in p else f"*{p}*" for p in patterns]
    suite = loader.discover(os.path.join(ROOT, "tests"), pattern=glob, top_level_dir=ROOT)
    result = unittest.TextTestRunner(verbosity=verbosity, stream=sys.stdout).run(suite)
    print(f"summary: run {result.testsRun}, failures {len(result.failures)}, errors {len(result.errors)}, "
          f"skipped {len(result.skipped)}, expected failures {len(result.expectedFailures)}, "
          f"unexpected successes {len(result.unexpectedSuccesses)}")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
