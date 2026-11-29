import os
import sys
import tempfile
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))

_tmpdir = tempfile.mkdtemp(prefix='yingyang-tests-')
os.environ['DATABASE_URL'] = f"sqlite:///{_tmpdir}/test.db"
os.environ['REDIS_URL'] = 'redis://127.0.0.1:6399/0'
os.environ['SEED_DEMO'] = 'false'
os.environ['ARTIFACT_DIR'] = f"{_tmpdir}/artifacts"
