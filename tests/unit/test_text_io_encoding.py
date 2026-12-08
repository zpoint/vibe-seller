"""Text-mode file I/O always names its encoding.

On a Chinese-locale Windows the platform default encoding is GBK:
``read_text()`` on a UTF-8 file dies with UnicodeDecodeError at
COLLECTION time (two unit modules failed to even collect there), and
``write_text()`` silently writes GBK that a UTF-8 reader sees as
mojibake. The product and its tests are UTF-8; this guard scans
``app/`` and ``tests/`` via AST for every text-mode read/write that
trusts the platform default and fails naming every site, so the
class cannot come back one untested file at a time. Three families:

* ``read_text`` / ``write_text`` (pathlib — always text);
* ``open`` in text mode without ``encoding=`` — including the
  zero-argument attribute form ``p.open()``, whose pathlib default
  is text with the platform encoding;
* ``subprocess.run/Popen/check_output/check_call`` with
  ``text=True`` / ``universal_newlines=True`` and no ``encoding=``
  — child output decoded with the platform default is the same GBK
  class (scoped to ``subprocess.*`` receivers).
"""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
SCANNED = (
    *sorted((REPO_ROOT / 'app').rglob('*.py')),
    *sorted((REPO_ROOT / 'tests').rglob('*.py')),
)

#: Call sites that legitimately keep the platform default, with the
#: reason each one does. Keep this SHORT: an entry is a reviewed
#: decision, not a way past the guard.
ALLOWLIST: dict[str, str] = {
    # The mode is a variable that is only ever 'ab' or 'wb' (binary
    # resume handling); an encoding kwarg on a binary open is a
    # ValueError, and the guard cannot see through the variable.
    'app/windows_update.py:470': 'binary modes via variable (ab/wb)',
}

_TEXT_MODE_FLAGS = set('rwaxt+')


def _is_text_open(call: ast.Call) -> bool | None:
    """Whether an ``open()``-shaped call opens TEXT without an encoding.

    True only where the guard can SEE it: a literal mode without
    ``b``, or the builtin ``open`` with no mode argument (its default
    is text). ``None`` = indeterminate (a variable mode, or an
    attribute ``.open`` the guard cannot type — urllib openers,
    browser sessions, ``Image.open``); those pass, keeping the guard
    free of false positives. Binary modes are False.
    """
    mode = None
    mode_given = False
    if len(call.args) >= 2:
        literal = call.args[1]
        if isinstance(literal, ast.Constant) and isinstance(literal.value, str):
            mode = literal.value
    for keyword in call.keywords:
        if keyword.arg == 'mode':
            mode_given = True
            literal = keyword.value
            if isinstance(literal, ast.Constant) and isinstance(
                literal.value, str
            ):
                mode = literal.value
    if mode is None:
        if isinstance(call.func, ast.Name) and call.func.id == 'open':
            return True  # the builtin's own default is text
        if (
            isinstance(call.func, ast.Attribute)
            and not call.args
            and not mode_given
        ):
            # ``p.open()`` — pathlib's zero-argument form, whose
            # default is text with the platform encoding: the exact
            # class this guard exists for. A mode keyword given as a
            # VARIABLE is still a mode the caller chose (tarfile's
            # dialects arrive that way); only its absence counts.
            return True
        return None
    if 'b' in mode:
        return False
    if isinstance(call.func, ast.Attribute):
        # An attribute .open with a literal mode is only OURS when
        # the mode is a pure text mode — tarfile/zipfile/gzip use
        # mode dialects ('r:*', 'r:gz') that are not text opens.
        if not set(mode) <= _TEXT_MODE_FLAGS:
            return None
    return True


def _receiver_is_os_module(call: ast.Call) -> bool:
    """``os.open`` — fd-level, no encoding parameter, never text."""
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == 'open'
        and isinstance(func.value, ast.Name)
        and func.value.id == 'os'
    )


def _has_encoding_kwarg(call: ast.Call) -> bool:
    return any(keyword.arg == 'encoding' for keyword in call.keywords)


def _positional_encoding(call: ast.Call, max_index: int) -> bool:
    """Whether a positional argument IS the encoding parameter.

    ``read_text(encoding)`` / ``write_text(data, encoding)`` /
    ``open(file, mode, buffering, encoding, ...)`` — the parameter
    sits at a fixed index in each signature.
    """
    return len(call.args) > max_index


#: ``subprocess`` entry points whose text mode decodes child output.
_SUBPROCESS_RUNNERS = frozenset({'run', 'Popen', 'check_output', 'check_call'})


def _receiver_is(name: str, call: ast.Call) -> bool:
    """Whether the call's receiver is the plain name *name*."""
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == name
    )


def _subprocess_text_without_encoding(call: ast.Call) -> bool:
    """A ``subprocess.*`` call decoding child output with the platform
    default (``text=True`` / ``universal_newlines=True``, no
    ``encoding=``) — the same GBK class on a Chinese-locale Windows."""
    text_mode = False
    for keyword in call.keywords:
        if keyword.arg in ('text', 'universal_newlines'):
            literal = keyword.value
            if isinstance(literal, ast.Constant) and literal.value:
                text_mode = True
        if keyword.arg == 'encoding':
            return False
    return text_mode


def _violations() -> list[str]:
    out = []
    for path in SCANNED:
        if '__pycache__' in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else getattr(func, 'id', '')
            )
            if name in _SUBPROCESS_RUNNERS:
                if _receiver_is('subprocess', node) and (
                    _subprocess_text_without_encoding(node)
                ):
                    site = f'{path.relative_to(REPO_ROOT).as_posix()}:{node.lineno}'
                    if site not in ALLOWLIST:
                        out.append(
                            f'{site}  (subprocess {name} text mode '
                            'without encoding=)'
                        )
                continue
            if name not in ('read_text', 'write_text', 'open'):
                continue
            if name == 'open':
                if _receiver_is_os_module(node):
                    continue
                if _is_text_open(node) is not True:
                    continue
                if _positional_encoding(node, 3):
                    continue  # open(file, mode, buffering, encoding)
            else:
                # read_text/write_text are pathlib in this repo —
                # always text.
                if _positional_encoding(node, 0 if name == 'read_text' else 1):
                    continue  # the encoding is right there, positionally
            if _has_encoding_kwarg(node):
                continue
            site = f'{path.relative_to(REPO_ROOT).as_posix()}:{node.lineno}'
            if site in ALLOWLIST:
                continue
            out.append(f'{site}  ({name} without encoding=)')
    return out


def test_every_text_io_names_its_encoding():
    violations = _violations()
    assert not violations, (
        'Text-mode file I/O without an explicit encoding — on a '
        'GBK-locale Windows these fail at collection time or write '
        'mojibake. Add encoding="utf-8" (or extend the allowlist '
        'with a reviewed reason):\n  ' + '\n  '.join(violations)
    )
