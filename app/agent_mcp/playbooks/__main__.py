"""``python -m app.agent_mcp.playbooks`` — re-mirror the skill tree."""

import sys

from app.agent_mcp.playbooks import MIRROR_DIR, mirror

files = mirror()
sys.stdout.write(f'mirrored {len(files)} files into {MIRROR_DIR}\n')
