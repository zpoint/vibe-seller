"""Prompt templates loaded from markdown files.

Each prompt is read once at import time. No runtime file I/O.

Prompt templates may contain ``<placeholder>`` markers that are
replaced at runtime via :func:`render_prompt`.  See
``app/prompts/TEMPLATES.md`` for the full list of placeholders
and where they are substituted.
"""

from pathlib import Path
import re

from app.workspace.catalog_validation import STUB_SUMMARY

_DIR = Path(__file__).parent


def _load(name: str) -> str:
    return (_DIR / name).read_text(encoding='utf-8').strip()


def render_prompt(
    template: str,
    *,
    store_slug: str | None = None,
) -> str:
    """Replace template placeholders in a prompt string.

    Supported placeholders:

    ``<slug>``
        Replaced with *store_slug* when provided.  Must be
        called for every store-scoped task so the agent sees
        the real path (e.g. ``stores/acme-test/CATALOG.md``).

    Args:
        template: Prompt text (usually one of the module-level
            ``*_PROMPT`` constants).
        store_slug: Store directory slug (e.g. ``acme-test``).

    Returns:
        The prompt with all known placeholders resolved.
    """
    if store_slug:
        template = template.replace('<slug>', store_slug)
    return template


DESIGN_SYSTEM_PROMPT: str = _load('design_system.md')

# Auto mode: same prompt minus plan-mode-only sections
# (Phase 5 plan output format + ExitPlanMode rules).
DESIGN_SYSTEM_PROMPT_AUTO: str = re.sub(
    r'<!-- PLAN_MODE_ONLY_START -->.*?<!-- PLAN_MODE_ONLY_END -->',
    '',
    DESIGN_SYSTEM_PROMPT,
    flags=re.DOTALL,
).strip()
SCHEDULED_PRETASK_PROMPT: str = _load('scheduled_pretask.md')
WAITING_INSTRUCTION_PROMPT: str = _load('waiting_instruction.md')
BROWSER_FAILURE_RULES_PROMPT: str = _load('browser_failure_rules.md')
DUAL_BROWSER_PROMPT: str = _load('dual_browser.md')
TICKTICK_TOOLS_PROMPT: str = _load('ticktick_tools.md')
WORKSPACE_ASSISTANT_PROMPT: str = _load('workspace_assistant.md')
VISION_SETUP_BREADCRUMB: str = _load('vision_setup_breadcrumb.md')


# The nightly tidy (app/knowledge_contract.py): each catalog run first
# brings its tier in line with "Keeping knowledge correct" — the ONE
# statement of where knowledge goes — then rebuilds the catalog. No
# deletion-only rule and no restore: the agent decides, and the
# workspace history undoes a wrong cut.
def _tidy_prompt(tier: str, tier_rule: str) -> str:
    return (
        "You keep this tier's knowledge useful, then rebuild its "
        f'catalog. This tier: {tier}. Do not launch subagents or create '
        'skills.\n\n'
        'Every later task reads these files before it works, so every '
        'line is paid for by every task. Read each file and bring the '
        'tier in line with "Keeping knowledge correct" below: each fact '
        'stated once, in the file where it belongs, holding only what a '
        'task needs on its first try. That means:\n'
        '- Remove what that section keeps out, and anything a skill or '
        '`knowledge/project/` file already says. Remove only what you can '
        'name as one of those; a passage you are unsure about stays. Dated '
        'per-run entries are run logs wherever they sit, even in a file '
        'whose own heading asks for one per run.\n'
        '- When two passages disagree, the one added later is the current '
        'fact: notes are appended, so further down a file means newer, and '
        'what a store run appended under an existing passage replaces it. '
        'When you cannot tell which came later, keep both and say they '
        'disagree.\n'
        '- Move each passage to the file it belongs in (write it there '
        'first, then remove it here: a run cut short then leaves it twice, '
        'which the next tidy merges, never nowhere), merge '
        'duplicates, and shorten long passages without losing a fact. '
        'A file left with nothing of its own is deleted with '
        'vibe_seller_delete_workspace_file.\n'
        "- In `notes.md`, keep the user's rules and standards word for "
        'word, and move everything else out. A rule the user set for a '
        'store stays with that store, wherever it is written (`notes.md`, a '
        "playbook's rules): it never moves to `knowledge/`, and it is never "
        'removed because another store or `knowledge/` says the same.\n'
        '- A note that says a skill is wrong is a correction: it moves to '
        "the built-in skill's correction file, or is fixed in a skill that "
        'is not built-in (vibe_seller_edit_skill). It goes only when the '
        'skill already says the same.\n'
        f'{tier_rule}\n\n'
        'You decide what goes. The workspace is versioned, so a wrong '
        'cut can be undone. List in your result what you moved, merged '
        'and removed. Then build the catalog as the task describes.'
    )


CATALOG_TIDY_PROMPT_L2: str = _tidy_prompt(
    'knowledge/ (knowledge/project/ is shipped and read-only)',
    '- A correction file named under "Corrections to re-check" below: '
    'its skill or project file changed since this tier was last tidied. '
    'Where the shipped file now addresses the same point, it is the '
    'newer word, so delete that correction; keep the rest.',
)
CATALOG_TIDY_PROMPT_L3: str = _tidy_prompt(
    'stores/<slug>/',
    '- A fact (not a rule the user set) that holds for every store leaves '
    "this store's files: "
    'append it to `knowledge/` with vibe_seller_append_workspace_file '
    'unless `knowledge/` already says it (this run cannot edit or delete '
    'there; the global run tidies what you add). A correction to a '
    'built-in skill goes to its correction file the same way.',
)

# Added once per scope after an upgrade that changed where knowledge
# goes (KNOWLEDGE_CONTRACT).
CATALOG_REORG_PROMPT: str = (
    '\n\nThis is the first tidy since an upgrade changed where '
    'knowledge goes. Notes used to collect in one `notes.md` per store; '
    'split them into topic files now, and tidy as you go: a passage that '
    'is a run log or a result, or that a skill already says, does not '
    'move — it goes. A `## Skill follow-ups` entry about a built-in skill '
    "moves to that skill's correction file (append); one about any other "
    'skill is fixed in that skill (vibe_seller_edit_skill); an entry the '
    'skill already covers is dropped.'
)


# The result format both catalog sync prompts point to. One source so
# the L2/L3 prompts and the server-side gate (catalog_validation)
# cannot drift apart: the gate enforces exactly this table.
CATALOG_FORMAT_SPEC: str = (
    'Result format: a markdown table with the header row '
    '`| File | Relevance | Summary |` and exactly 3 cells per '
    'row. Paths are workspace-relative. Convention: copied rows '
    "first (L1/L2), then the tier's own files.\n"
    '- Relevance: comma-separated platform tags (e.g. `amazon`, '
    '`noon`) when the file is clearly about those platforms, '
    'else empty. Task prompts treat every row tagged with their '
    'platform as a mandatory read, so an invented or mistyped '
    'tag changes what later tasks must read.\n'
    "- Summary: one line, <=80 chars, naming the file's topic. "
    'For a file too thin to summarize, write exactly: '
    f'`{STUB_SUMMARY}`.\n'
    'The server validates this table on write (accumulation, '
    'completeness, isolation, format) and rejects it naming the '
    'exact rows to fix — re-read those files and write it again.'
)

# Task descriptions injected by fanout.py for each catalog phase.
CATALOG_DESC_L2: str = (
    'Two steps, in this order. First tidy the shared knowledge under '
    'knowledge/ as the system prompt describes (this is the main work: '
    'every later task reads these files). Then regenerate the L2 global '
    'knowledge catalog (knowledge/CATALOG.md): one row per shared '
    'knowledge file, so tasks can navigate knowledge/ without '
    'searching.\n'
    '\n'
    'Inputs:\n'
    '1. knowledge/project/CATALOG.md (L1, repo-maintained, '
    "read-only). Copy each row's Relevance and Summary verbatim "
    'and prefix its path with `knowledge/project/` — L1 is what '
    'every install ships, so re-deriving it only risks drift.\n'
    "2. The L2 files: `Bash(\"find -L knowledge -name '*.md' "
    "! -path 'knowledge/project/*' ! -name CATALOG.md\")` "
    '(`-L` is required: knowledge/ is a symlink in the task '
    'workspace, and Glob/Grep do not follow symlinks).\n'
    '\n'
    'Read every found file and give each a row, however thin its '
    'content looks — a dropped row hides the file from every '
    'reader. Write the result with vibe_seller_write_workspace_file '
    'to knowledge/CATALOG.md.\n'
    '\n'
    '\n' + CATALOG_FORMAT_SPEC
)

CATALOG_DESC_L3: str = (
    "Two steps, in this order. First tidy this store's knowledge under "
    'stores/<slug>/ as the system prompt describes (this is the main '
    'work: every later task of this store reads these files). Then '
    'regenerate the L3 store catalog (stores/<slug>/CATALOG.md): this '
    "store's complete reading list — every L2 row plus the store's own "
    'files.\n'
    '\n'
    'Inputs:\n'
    '1. knowledge/CATALOG.md (L2, just rebuilt by the global '
    'phase). Copy every row verbatim — path, Relevance, Summary. '
    'Do not re-derive or filter L2 rows, even ones that look '
    'odd: L2 is the shared contract L3 must carry whole.\n'
    '2. The store\'s files: `Bash("find -L stores/<slug> -type f '
    "! -name CATALOG.md ! -name '.*'\")` (same `-L` symlink "
    'rule).\n'
    '\n'
    'Classify found files:\n'
    '- INCLUDE by default: lowercase topic names (notes.md, '
    'browser-tips.md, logistics.md), the canonical STORE.md, nested '
    'platform/country paths (amazon/<country>/...). When a file '
    'matches no rule below, include it — an extra row costs little, '
    'a missing row hides the file.\n'
    '- SKIP machine files the tools write: metadata.json, *.json, '
    '*.lock, *.cache. They are not prose and never get a row.\n'
    '- A file whose NAME looks like run output — '
    'ALL_CAPS_WITH_UNDERSCORE (*_PLAN_*, *_REPORT_*) or a dated '
    'suffix (*_YYYY-MM-DD.md, *-YYYYMMDD.md) — needs no row by '
    'DEFAULT, but the name decides nothing final: OPEN it before '
    'skipping. If it states durable facts or a rule the user set — '
    "the user's own PROMO_RULES.md is exactly that — it is "
    'knowledge: give it a row. A one-run numbers dump is not; leave '
    'it out and say so in your result (its place is store-data/ or '
    'the task dir, and you move nothing yourself).\n'
    "- Declarations survive you: if the store's current CATALOG.md "
    'already carries a row for such a file, someone declared it '
    'knowledge — keep a row for it (re-summarize what it says now); '
    'dropping a declaration is not yours to make silently.\n'
    '\n'
    'Read every included file and give each a row. Never include '
    "another store's files. Write the result with "
    'vibe_seller_write_workspace_file to '
    'stores/<slug>/CATALOG.md.\n'
    '\n'
    '\n' + CATALOG_FORMAT_SPEC
)
