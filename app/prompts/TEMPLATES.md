# Prompt Template Placeholders

Prompt templates in `app/prompts/*.md` may contain placeholder markers
replaced at runtime: task prompts by `_build_system_extra()` in
`app/task_runner.py`, the chat prompt by `system_prompt()` in
`app/chat_channels/agent.py`.

## Current placeholders

| Placeholder | Replaced with | Used in | When |
|---|---|---|---|
| `<slug>` | Store directory slug (e.g. `acme-test`) | `design_system.md` | Every store-scoped task |
| `{workspace_guidance}` | `CATALOG_TIDY_PROMPT_L2/L3` (+ `CATALOG_REORG_PROMPT` once after an upgrade) for catalog sync, empty for regular tasks | `design_system.md` | Catalog sync tasks only |
| `{first_every}`, `{later_every}`, `{early_updates}` | Live progress cadence in words, from `app/chat_channels/progress.py::prompt_facts` | `chat_channel.md` | Every chat session (`app/chat_channels/agent.py::system_prompt`) |

## Where prompts are assembled

Task prompts: single function `_build_system_extra()` in
`app/task_runner.py`; all task-launching paths call this one function — no
inline prompt assembly. See `TaskHeader` enum for the list of task types.
The chat bot's prompt is assembled by `system_prompt()` in
`app/chat_channels/agent.py`.

## Adding a new placeholder

1. Add the placeholder marker in the relevant `.md` template.
2. Add the replacement logic beside the prompt's assembler
   (`_build_system_extra()` for task prompts, `system_prompt()` for
   `chat_channel.md`).
3. Document it in the table above.
4. Add a test case in `tests/unit/test_prompt_assembly.py` (task prompts) or
   with the chat prompt's tests.
