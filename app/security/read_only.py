"""Commands that only read, which the command review lets run unreviewed.

With Auto mode on and "Review risky commands" on, every command the agent
runs goes to the command reviewer except a read-only one (Claude Code's
auto mode does the same: read-only actions skip its classifier). So a
command the agent could use to change CraftBot's own security, such as
rewriting security.json or calling the interface with the session token,
is always reviewed.

A command counts as read-only only when every part of it is:

- each program is one that cannot write files or start other programs
  (``ls``, ``cat``, ``grep``, ``find`` without ``-exec`` or ``-delete``,
  ...), or a shell builtin of that kind (``echo``, ``pwd``, ``cd``);
- a program outside the shell comes from a folder only the administrator
  can change, so a same-named script the agent wrote cannot stand in for
  it;
- no output is redirected into a file (only into the null device);
- nothing in it makes the shell run another command (``$(...)``,
  backticks, ``<(...)``, ``${...}``, variable assignments), and no
  environment variables are set for it.

PowerShell scripts are always reviewed: a module in the user's folder can
stand in for a built-in cmdlet. On Windows only cmd.exe's own builtins
count, since cmd.exe looks for other programs in the current folder first.
"""

from __future__ import annotations

import os
import shutil
from typing import Dict, Iterable, List, Optional, Sequence

from app.security.commands import _HEREDOC, _SEPARATORS, _Unparseable, _tokens

# Shell builtins that only read or print (sh, bash and zsh all have them).
_POSIX_BUILTINS = frozenset({"echo", "printf", "pwd", "cd", "true", "false", "test", "["})

# Programs that only read, with the options that would make them write a
# file or run something: whole words, long options (also as "--opt=...")
# and short option letters (also inside clusters such as "-ro").
_POSIX_PROGRAMS: Dict[str, Dict[str, frozenset]] = {
    "ls": {},
    "cat": {},
    "head": {},
    "tail": {},
    "wc": {},
    "grep": {},
    "egrep": {},
    "fgrep": {},
    "stat": {},
    "du": {},
    "df": {},
    "which": {},
    "basename": {},
    "dirname": {},
    "realpath": {},
    "readlink": {},
    "diff": {},
    "cut": {},
    "tr": {},
    "nl": {},
    "whoami": {},
    "id": {},
    "uname": {},
    "md5sum": {},
    "sha1sum": {},
    "sha256sum": {},
    "sha512sum": {},
    "shasum": {},
    "cksum": {},
    "find": {
        "words": frozenset(
            {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls"}
        ),
    },
    "sort": {"long": frozenset({"--output", "--compress-program"}), "short": frozenset("o")},
    "date": {"long": frozenset({"--set"}), "short": frozenset("s")},
    "tree": {"long": frozenset({"--output"}), "short": frozenset("o")},
    "file": {"long": frozenset({"--compile"}), "short": frozenset("C")},
}

# Redirections that write, and the one target they may write to.
_WRITE_REDIRECTS = frozenset({">", ">>", ">|", "&>", "<>"})
_DUP_REDIRECTS = frozenset({">&", "<&"})
_READ_REDIRECTS = frozenset({"<", "<<<"})
_NULL_DEVICE = "/dev/null"

# What makes a POSIX shell run another command or assign while expanding.
_POSIX_EXPANSIONS = ("`", "$(", "<(", ">(", "${")

# cmd.exe builtins that only read or print. Builtins run before any program
# of the same name, wherever it is.
_CMD_BUILTINS = frozenset({"dir", "type", "echo", "cd", "chdir", "ver", "vol"})
# What cmd.exe expands or groups before running (variables, escapes,
# blocks), so the words cannot be judged as written.
_CMD_EXPANSIONS = frozenset("%!^()`\n\r")


def is_read_only(command: str, *, shell: str, env: Optional[dict] = None) -> bool:
    """Whether ``command`` only reads. ``shell``: "posix", "cmd" or
    "powershell"; ``env``: variables the action sets for it."""
    if env or not command.strip():
        return False
    if shell == "posix":
        return _posix_read_only(command)
    if shell == "cmd":
        return _cmd_read_only(command)
    return False


# ── POSIX shells ──


def _posix_read_only(command: str) -> bool:
    if any(marker in command for marker in _POSIX_EXPANSIONS):
        return False
    try:
        tokens = _tokens(command)
    except _Unparseable:
        return False
    segments: List[List[str]] = [[]]
    for token in tokens:
        if token in _SEPARATORS:
            if token in ("(", ")"):
                return False  # a subshell or function body
            segments.append([])
        else:
            segments[-1].append(token)
    return all(_posix_segment_read_only(argv) for argv in segments if argv)


def _posix_segment_read_only(argv: Sequence[str]) -> bool:
    words: List[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        target = argv[i + 1] if i + 1 < len(argv) else ""
        if token in _WRITE_REDIRECTS:
            if target != _NULL_DEVICE:
                return False
        elif token in _DUP_REDIRECTS:
            if not (target.isdigit() or target == "-" or target == _NULL_DEVICE):
                return False
        elif token in _READ_REDIRECTS or token in _HEREDOC:
            pass
        else:
            words.append(token)
            i += 1
            continue
        if words and words[-1].isdigit():
            words.pop()  # the file descriptor of "2>"
        i += 2
    if not words:
        return False
    program, args = words[0], words[1:]
    if program in _POSIX_BUILTINS:
        return True
    rules = _POSIX_PROGRAMS.get(program)
    if rules is None or not _system_program(program):
        return False
    return not _uses_option(args, rules)


def _uses_option(args: Iterable[str], rules: Dict[str, frozenset]) -> bool:
    words = rules.get("words", frozenset())
    longs = rules.get("long", frozenset())
    shorts = rules.get("short", frozenset())
    for arg in args:
        if arg == "--":
            return False
        if arg in words:
            return True
        if arg.startswith("--"):
            name = arg.split("=", 1)[0]
            if name in longs:
                return True
        elif arg.startswith("-") and len(arg) > 1 and shorts & set(arg[1:]):
            return True
    return False


def _system_program(name: str) -> bool:
    """Whether the shell would run ``name`` from a file and folder that only
    the administrator can change."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return False  # as root, every file is the administrator's
    found = shutil.which(name, path=os.environ.get("PATH"))
    if not found:
        return False
    real = os.path.realpath(found)
    for path in (os.path.dirname(os.path.abspath(found)), real, os.path.dirname(real)):
        try:
            info = os.stat(path)
        except OSError:
            return False
        if info.st_uid != 0 or info.st_mode & 0o022:
            return False
    return True


# ── cmd.exe ──


def _cmd_read_only(command: str) -> bool:
    if any(ch in _CMD_EXPANSIONS for ch in command):
        return False
    segments = _cmd_segments(command)
    if segments is None:
        return False
    return all(_cmd_segment_read_only(words) for words in segments)


def _cmd_segments(command: str) -> Optional[List[List[str]]]:
    """Words of each command in a cmd.exe line, with redirections kept as
    their own words; None when the quotes do not balance."""
    segments: List[List[str]] = [[]]
    word: Optional[str] = None
    i, n = 0, len(command)

    def end_word() -> None:
        nonlocal word
        if word is not None:
            segments[-1].append(word)
            word = None

    while i < n:
        ch = command[i]
        if ch == '"':
            end = command.find('"', i + 1)
            if end < 0:
                return None
            word = (word or "") + command[i + 1 : end]
            i = end + 1
            continue
        if ch in " \t":
            end_word()
            i += 1
            continue
        if ch in "&|":
            end_word()
            i += 2 if command.startswith(ch * 2, i) else 1
            segments.append([])
            continue
        if ch in "<>":
            # An fd number written right before it ("2>") belongs to it.
            fd = ""
            if word is not None and word.isdigit():
                fd, word = word, None
            end_word()
            op = ">>" if command.startswith(">>", i) else ch
            i += len(op)
            if command.startswith("&", i):
                op += "&"
                i += 1
            segments[-1].append(fd + op)
            continue
        word = (word or "") + ch
        i += 1
    end_word()
    return [words for words in segments if words] or None


def _cmd_segment_read_only(words: Sequence[str]) -> bool:
    plain: List[str] = []
    i = 0
    while i < len(words):
        word = words[i]
        op = word.lstrip("0123456789")
        if op in (">", ">>", "<", ">&", "<&"):
            target = words[i + 1] if i + 1 < len(words) else ""
            if op in (">", ">>") and target.lower() != "nul":
                return False
            if op in (">&", "<&") and not target.isdigit():
                return False
            i += 2
            continue
        plain.append(word)
        i += 1
    return bool(plain) and plain[0].lower() in _CMD_BUILTINS
