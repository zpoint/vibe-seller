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
SCHEDULED_STORE_MAIL_PROMPT: str = _load('scheduled_store_mail.md')
WAITING_INSTRUCTION_PROMPT: str = _load('waiting_instruction.md')
BROWSER_FAILURE_RULES_PROMPT: str = _load('browser_failure_rules.md')
DUAL_BROWSER_PROMPT: str = _load('dual_browser.md')
TICKTICK_TOOLS_PROMPT: str = _load('ticktick_tools.md')
WORKSPACE_ASSISTANT_PROMPT: str = _load('workspace_assistant.md')
CHAT_CHANNEL_PROMPT: str = _load('chat_channel.md')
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
        'once, in the file where it belongs, holding only what a task '
        'needs on its first try. Which file a passage sits in says '
        'nothing about what it is: files written by earlier versions and '
        "tasks mix the user's rules, store facts, platform facts, run logs "
        'and results, `notes.md` most of all. Judge every passage by what '
        'it says. A rule the user set is an instruction, limit, standard '
        'or preference the user gave (often a `key: value` line): it stays '
        'word for word in the store or tier where the user set it, in the '
        'form the user gave it — prose stays prose, a `key: value` line '
        'stays its line; never recast a rule into the other form. A '
        'passage that describes how a store, marketplace, page or tool '
        'behaves is a fact, wherever it is written. Remove what that '
        'section keeps out, and '
        'anything a skill or `knowledge/project/` file already says — '
        'only what you can name as one of those; a passage you are '
        'unsure about stays. Move each passage to the file it belongs '
        'in, merge duplicates, and shorten long passages without losing '
        'a fact. A merged duplicate keeps its words: the copies already '
        'say the same thing, so one survives unchanged — rewording is '
        'for shortening a long passage, not for merging. When passages '
        'disagree, the newer one is the current fact: keep its words '
        'and let the older value go entirely, from every file you '
        'write, a correction file included — a reader skims, and an '
        'old value still named, even as "gone", is easily taken as '
        'current. A browser command or script that uses a form the '
        'browser-harness skill lists under "Forms from older versions" '
        'is rewritten to the current form where it stands, never '
        'dropped. A file left with nothing of its own is deleted with '
        'vibe_seller_delete_workspace_file.\n'
        f'{tier_rule}\n\n'
        'Nobody is watching this run, so a question would go unanswered: '
        'decide, and note what you were unsure of in your result.\n\n'
        'You decide what goes. The workspace is versioned, so a wrong '
        'cut can be undone. List in your result what you moved, merged '
        'and removed. Then build the catalog as the task describes.'
    )


CATALOG_TIDY_PROMPT_L2: str = _tidy_prompt(
    'knowledge/ (knowledge/project/ is shipped and read-only)',
    '- A correction file named under "Corrections to re-check" below: '
    'its skill or project file changed since this tier was last tidied. '
    'Where the shipped file now addresses the same point, it is the '
    'newer word, so delete that correction; keep the rest.\n'
    '- A file under `knowledge/skills/` that names no read-only skill '
    '(built-in, or delivered by a connected service) or '
    '`knowledge/project/` file is an orphan its uninstalled skill left '
    'behind: delete it.\n'
    '- You are the only run that sees every store. Start from '
    "`Bash(\"find -L stores -type f -name '*.md' ! -name CATALOG.md "
    "! -name '.*'\")` (`-L` is required: stores/ is a symlink in the "
    'task workspace) and compare what the stores say, in every file, '
    '`notes.md` included: read a small file whole, and search a large '
    'one (`grep -rn`) instead of reading it whole. A fact that holds '
    'for every store — the same platform fact several stores each '
    'learned, in whatever words and whatever file, or one that every '
    'store on that platform needs — moves to the file for its topic '
    'under `knowledge/`, never `knowledge/notes.md`: that file is the '
    "user's rules for every store, and a fact filed there reads as a "
    'rule to every later run, so each store keeps its copy and the '
    'promotion never completes. A rule the user set never moves: it '
    'stays with its store, even when several stores carry the same '
    "one. You never change a store's files; each store's own run "
    'removes its copy once `knowledge/` states the fact.',
)
CATALOG_TIDY_PROMPT_L3: str = _tidy_prompt(
    'stores/<slug>/',
    '- `knowledge/` is read-only for this run (the global run owns it), '
    'so read "Put each fact where the next task will look for it" below '
    "as being about this store's folder. A platform fact it "
    "already states leaves this store's files — the global run "
    'promoted it there. So before you move anything, list its own '
    "files (`Bash(\"find -L knowledge -name '*.md' ! -path "
    "'knowledge/project/*' ! -name CATALOG.md\")`) and read the ones "
    "on this store's topics: a passage they state, in any words, is "
    'removed here, not moved. The `knowledge/` file that states it '
    "does not make this store's copy a rule — `knowledge/notes.md` "
    "is the user's rules for every store, and a platform fact "
    'misfiled into it is still a fact. A rule the user set never '
    'leaves this store, whatever `knowledge/` or another store '
    'says.\n'
    '- `notes.md` keeps only the rules the user set, word for word. '
    'Any other passage in it — a fact about this store, a run log, a '
    'result — is judged like a passage in any other file: a fact moves '
    'to the topic file where it belongs, the rest goes.',
)

# Added once per scope after an upgrade that changed where knowledge
# goes (KNOWLEDGE_CONTRACT).
CATALOG_REORG_PROMPT: str = (
    '\n\nThis is the first tidy since an upgrade changed where '
    'knowledge goes. Notes used to collect in one `notes.md` per store; '
    'split the ones of your tier into topic files now, and tidy as you '
    'go: a passage that '
    'is a run log or a result, or that a skill already says, does not '
    'move — it goes. A `## Skill follow-ups` entry about a built-in skill '
    "moves to that skill's correction file (append, the one write to "
    "knowledge/ that a store's run makes this once); one about any other "
    'skill is fixed in that skill (vibe_seller_edit_skill); an entry the '
    'skill already covers is dropped.'
)


# The result format both catalog sync prompts point to. One source so
# the L2/L3 prompts and the server-side gate (catalog_validation)
# cannot drift apart: the gate enforces exactly this table.
CATALOG_FORMAT_SPEC: str = (
    'Result format: a markdown table with the header row '
    '`| File | Relevance | Summary |` and exactly 3 cells per '
    'row. Paths are workspace-relative. In the L2 catalog, copied L1 '
    "rows come first, then knowledge/'s own files; an L3 run writes "
    "only its own store's rows — the server puts the L2 rows in "
    'front when it saves.\n'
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
    "store's complete reading list. Write ONLY the rows for this "
    "store's own files — the server copies every L2 row in front of "
    'them when it saves, so any L2 rows you write yourself are '
    'dropped.\n'
    '\n'
    'The store\'s files: `Bash("find -L stores/<slug> -type f '
    "! -name CATALOG.md ! -name '.*'\")` (`-L` is required: stores/ "
    'is a symlink in the task workspace).\n'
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
