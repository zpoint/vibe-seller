"""Which ``browser-use`` command lines a generated wrapper accepts.

The per-store and the store-less wrapper both paste
:func:`accepted_args_block` after their own flags (``--session``,
``--worker``) are consumed. It is an allowlist: agents run Python on
stdin, plus a few diagnostics. Everything else the real CLI has now or
gains later (signing in, updating, recording, another endpoint or
profile) is the install's business, not the agent's, and is refused with
the form to use instead.
"""

import textwrap

#: Complete command lines passed on to the real CLI, besides code on stdin.
DIAGNOSTIC_ARGS = ('--doctor', 'doctor', '--reload', '--version')


def accepted_args_block() -> str:
    """Bash that exits 1 unless ``PASSTHROUGH`` is an accepted form."""
    accepted = '|'.join(DIAGNOSTIC_ARGS)
    return textwrap.dedent(f"""\
        case "${{PASSTHROUGH[*]:-}}" in
          ''|{accepted}) ;;
          *)
            echo "ERROR: ${{PASSTHROUGH[0]}} is not allowed: the browser, its endpoint and the install are managed by the wrapper." >&2
            echo "browser-use runs Python that you pipe in on stdin:" >&2
            echo "  browser-use <<'PY'" >&2
            echo "  new_tab(\\"https://example.com\\")" >&2
            echo "  print(page_info())" >&2
            echo "  PY" >&2
            echo "Coming from an older command? The browser-harness skill lists each replacement under \\"Forms from older versions\\"." >&2
            exit 1
            ;;
        esac
    """)
