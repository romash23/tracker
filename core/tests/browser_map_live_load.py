"""Compatibility entry for current map-load browser acceptance.

The former autosave scenarios are superseded by explicit draft / atomic batch save.
Runs real Flask APIs and a disposable copy of the source database; no mocks.
"""
from pathlib import Path
import runpy
if __name__ == '__main__':
    runpy.run_path(str(Path(__file__).with_name('browser_map_batch.py')), run_name='__main__')
