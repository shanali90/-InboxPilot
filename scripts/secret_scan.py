"""Fail closed when tracked files contain likely credentials or connection strings."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

PROTECTED = {".env", "credentials.json", "encrypted_token.bin"}
PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\b(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?i)\b(?:api[_-]?key|access[_-]?token|client[_-]?secret)\s*[:=]\s*['\"]?[A-Za-z0-9_\-./+=]{20,}"),
    re.compile(r"(?i)\b(?:postgres|mysql|mongodb(?:\+srv)?|redis)://[^ \t\r\n]+"),
)


def tracked_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z"], check=True, capture_output=True, text=False
    )
    return [
        Path(raw.decode(errors="replace"))
        for raw in result.stdout.split(b"\0")
        if raw and Path(raw.decode(errors="replace")).name not in PROTECTED
    ]


def scan() -> list[str]:
    findings: list[str] = []
    for path in tracked_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if any(pattern.search(line) for pattern in PATTERNS):
                findings.append(f"{path}:{number}")
    return findings


if __name__ == "__main__":
    findings = scan()
    if findings:
        print("FAIL: likely secret patterns found in tracked files")
        for finding in findings:
            print(finding)
        raise SystemExit(1)
    print("PASS: no likely secrets found in tracked files")
