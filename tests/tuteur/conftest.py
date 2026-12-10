"""Configure the tuteur library path for tests in this directory."""
import os
import sys
from pathlib import Path

# Ensure src/tuteur is importable
_root = Path(__file__).resolve().parent.parent.parent
_src = _root / "src"
if str(_src) not in sys.path:
    sys.path.insert(0, str(_src))

# Ensure the agentic layer is importable (for test_video_script.py)
_agentic_src = _root / "backend" / "agentic" / "src"
if str(_agentic_src) not in sys.path:
    sys.path.insert(0, str(_agentic_src))

# Les tests n'appellent jamais de vrai LLM ni ne téléchargent le reranker (~470 Mo), quel que soit
# le .env : les tests qui en ont besoin passent un faux modèle explicitement.
os.environ.setdefault("QUERY_REWRITE", "false")
os.environ.setdefault("RERANK_MODEL", "")
