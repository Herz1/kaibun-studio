"""Build the original demo with rules and silent fake TTS."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from kbs.cli import main

if __name__ == '__main__':
    identity = 'demo-fake'
    script = Path(__file__).with_name('demo.kbs.txt')
    result = main(['import', identity, '--markup', str(script)])
    if result == 0:
        result = main(['run', identity, '--engine', 'fake', '--stages', 'script',
                       'direct', 'voice', 'align', 'preview', 'mix'])
    raise SystemExit(result)
