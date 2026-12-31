"""Print the sign-in header of one custom MCP server (``headersHelper``).

Claude Code runs this command when a task connects to a server that
needs a browser sign-in, and again when that server answers ``401`` in
the middle of a run. It asks the local Vibe Seller for the CURRENT
access token, so a task never holds one that cannot be replaced, and
never sees the refresh token.

Run by path under ``python -I`` (stdlib only): the app package is not
importable there, and must not be — ``app/platform.py`` beside this
file would shadow the stdlib's.
"""

import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    request = urllib.request.Request(
        f'{os.environ["VIBE_MCP_SIGNIN_URL"]}/{sys.argv[1]}/headers'
        f'?task={sys.argv[2]}',
        headers={
            'Authorization': f'Bearer {os.environ["VIBE_MCP_SIGNIN_TOKEN"]}'
        },
    )
    # The local server: never through the user's proxy.
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with direct.open(request, timeout=40) as resp:
            sys.stdout.write(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        sys.stderr.write(e.read().decode('utf-8', 'replace'))
        return 1
    except OSError as e:
        sys.stderr.write(f'Vibe Seller did not answer: {e}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
