# Skill Environment Setup

Skills that need Python packages use the **shared workspace venv** — your `PATH` and `VIRTUAL_ENV` already point at it. Dependencies are auto-installed during skill sync — you do NOT need to create per-skill virtual environments.

## How It Works

- Your `PATH` and `VIRTUAL_ENV` already point to the shared venv
- Just run `python script.py` — it resolves to the shared venv's Python
- Skill dependencies (from `requirements.txt`) are installed automatically during skill sync
- A package the venv is missing goes in with `uv pip install <package>` — prefer `uv`
  (many times faster than pip, and the venv is kept ready for it); only fall back
  to `pip install <package>` when `uv` is genuinely unavailable

## Running Skill Scripts

```bash
# Run a skill's Python script — python is on PATH from the shared venv
python .claude/skills/amazon-invoice/generate_invoice.py --output ./output.pdf

# If you need to install a package manually
uv pip install reportlab
```

## Notes

- Do NOT create per-skill `.venv/` directories — they are unnecessary and waste disk
- The shared venv is managed by the workspace (see `$VIRTUAL_ENV`)
- The launch environment already points `uv`/`pip` at the quickest package index —
  a plain install command needs no index flags
