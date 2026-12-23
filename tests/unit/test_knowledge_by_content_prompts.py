"""Where a passage sits is a convention: every prompt judges it by content.

Older versions and tasks wrote facts, run logs and results into
``notes.md`` beside the user's rules. A tidy that took the file at its
word kept a platform fact two stores shared as "a rule the user set"
(v0.4.3 release gate); a store run that never looked at ``knowledge/``
moved a promoted fact into its own topic file instead of removing it
(local GLM run). And two prompts kept sending facts into ``notes.md``.
Whether a model gets it right without these statements is its own
judgment call, so the statements themselves are pinned here.
"""

import pytest

from app.mcp_workspace_tool_schemas import WORKSPACE_EDIT_TOOLS
from app.prompts import (
    CATALOG_TIDY_PROMPT_L2,
    CATALOG_TIDY_PROMPT_L3,
    DESIGN_SYSTEM_PROMPT,
    WORKSPACE_ASSISTANT_PROMPT,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    'prompt', [CATALOG_TIDY_PROMPT_L2, CATALOG_TIDY_PROMPT_L3]
)
def test_every_tidy_judges_a_passage_by_what_it_says(prompt):
    assert 'says nothing about what it is' in prompt
    assert 'Judge every passage by what it says' in prompt
    # How to tell a rule the user set from a fact.
    assert 'instruction, limit, standard or preference' in prompt
    assert 'is a fact, wherever it is written' in prompt


def test_the_global_run_compares_every_store_file_notes_included():
    assert '`notes.md` included' in CATALOG_TIDY_PROMPT_L2
    assert 'in whatever words and whatever file' in CATALOG_TIDY_PROMPT_L2
    # The old method found only passages naming a platform term.
    assert 'platform terms' not in CATALOG_TIDY_PROMPT_L2


def test_a_store_run_looks_at_knowledge_before_it_moves_a_passage():
    assert 'before you move anything, list its own' in CATALOG_TIDY_PROMPT_L3
    assert 'is removed here, not moved' in CATALOG_TIDY_PROMPT_L3
    assert '`notes.md` keeps only the rules the user set' in (
        CATALOG_TIDY_PROMPT_L3
    )


def test_the_base_prompt_says_files_written_earlier_may_mix_anything():
    assert 'what a passage says decides where it' in DESIGN_SYSTEM_PROMPT


def test_no_prompt_sends_a_fact_into_notes_md():
    assert 'Store-specific facts → `stores/{slug}/notes.md`' not in (
        WORKSPACE_ASSISTANT_PROMPT
    )
    assert 'credentials, login info' not in WORKSPACE_ASSISTANT_PROMPT
    append = next(
        t
        for t in WORKSPACE_EDIT_TOOLS
        if t['name'] == 'vibe_seller_append_workspace_file'
    )
    assert 'notes.md' not in append['description']


@pytest.mark.parametrize(
    'prompt', [CATALOG_TIDY_PROMPT_L2, CATALOG_TIDY_PROMPT_L3]
)
def test_a_merged_duplicate_keeps_its_words(prompt):
    """A merge removes copies; it never rewords the fact. A flash tidy
    run paraphrased a sentence while merging six duplicate notes
    ("receives" -> "are received", k-cases e2e) — the fact survived,
    but a merge that rewords is neither asked for nor checked by
    anything except the copies already agreeing."""
    assert 'A merged duplicate keeps its words' in prompt
    assert 'one survives unchanged' in prompt
    assert 'rewording is for shortening a long passage' in prompt


@pytest.mark.parametrize(
    'prompt', [CATALOG_TIDY_PROMPT_L2, CATALOG_TIDY_PROMPT_L3]
)
def test_a_user_rule_keeps_the_form_the_user_gave_it(prompt):
    """A flash tidy run judged the user's lesson a rule (right) and
    then recast the prose into `daily_ad_cap: 45` — the substance
    survived, the user's own words did not. "Word for word" covers
    the words; the FORM needs saying too: the prompt describes rules
    as "often a `key: value` line", which invites the recast."""
    assert 'in the form the user gave it' in prompt
    assert 'prose stays prose' in prompt
    assert 'never recast a rule into the other form' in prompt


def test_the_base_prompt_forbids_recasting_a_rule():
    assert 'recast into another form' in DESIGN_SYSTEM_PROMPT
    assert 'prose stays prose' in DESIGN_SYSTEM_PROMPT


def test_a_promoted_fact_never_lands_in_knowledge_notes_md():
    """The global run promoted an every-store fact into
    `knowledge/notes.md` — the user's rules for every store — and the
    store run then took both files at their word: its own copy was "a
    rule the user set", so it stayed, and the promotion never
    completed (test_knowledge_promotion_e2e, PR #474 CI). Where a
    promoted fact goes needs saying: "the file for its topic" did not
    name the one file whose contract contradicts it."""
    assert 'never `knowledge/notes.md`' in CATALOG_TIDY_PROMPT_L2
    assert 'reads as a rule to every later run' in CATALOG_TIDY_PROMPT_L2
    assert 'the promotion never completes' in CATALOG_TIDY_PROMPT_L2


def test_the_knowledge_file_stating_a_passage_does_not_make_it_a_rule():
    """The store run kept its copy of a fact `knowledge/` already
    stated because the stating file was `knowledge/notes.md`: a file
    named for rules turned the passage into one. Judging by content
    holds on the knowledge side too — the file a passage sits in says
    nothing about what it is, there as anywhere."""
    assert "does not make this store's copy a rule" in (CATALOG_TIDY_PROMPT_L3)
    assert 'a platform fact misfiled into it is still a fact' in (
        CATALOG_TIDY_PROMPT_L3
    )


@pytest.mark.parametrize(
    'prompt', [CATALOG_TIDY_PROMPT_L2, CATALOG_TIDY_PROMPT_L3]
)
def test_an_old_value_leaves_every_file_a_correction_included(prompt):
    """A global tidy promoted a store's payout path into a correction
    file and kept "the old <path> page no longer exists", reading the
    correction format ("what the shipped file says and what you saw
    instead") as license for history the shipped file never stated."""
    assert 'from every file you write, a correction file included' in prompt


def test_a_correction_quotes_only_the_shipped_wording():
    assert 'never an old value from a note' in DESIGN_SYSTEM_PROMPT
    assert 'the correction states only the current fact' in (
        DESIGN_SYSTEM_PROMPT
    )
