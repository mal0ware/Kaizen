"""Check the links in the tracked Markdown files. Stdlib only.

Relative links must point at a tracked file or folder. Web links fail on 404, 410
or a host that does not answer. Other error codes (403, 429, 999 from sites that
block scripts, 5xx) are printed as warnings. Code blocks and local addresses are
skipped. Anchors inside a page are not checked.
"""

import concurrent.futures
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import PurePosixPath

PATTERNS = [
    r"\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)",  # [text](target)
    r"^\[[^\]^]+\]:\s*(\S+)",  # [name]: target
    r"(?:href|src|srcset)=\"([^\"\s]+)[^\"]*\"",  # HTML attributes
    r"<(https?://[^>\s]+)>",  # <https://...>
    r"(?<![(<\"=])\b(https?://[^\s<>()\[\]\"'`|]+)",  # bare address
]
LOCAL = re.compile(r"^https?://(localhost|127\.|0\.0\.0\.0|\[::1\])")


def git_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True)
    return [p for p in out.stdout.decode("utf-8").split("\0") if p]


def links(path: str) -> set[str]:
    with open(path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    text = re.sub(r"(?ms)^\s*(```|~~~).*?^\s*\1", "", text)
    text = re.sub(r"`[^`\n]*`", "", text)
    found: set[str] = set()
    for pattern in PATTERNS:
        found.update(re.findall(pattern, text, re.M))
    return {link.rstrip(".,;:") for link in found}


def check_web(url: str) -> tuple[str, str]:
    """Return ("ok" | "warn" | "fail", reason)."""
    reason = ""
    for _ in range(3):
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 link-check"})
        try:
            with urllib.request.urlopen(request, timeout=20):
                return "ok", ""
        except urllib.error.HTTPError as error:
            if error.code in (404, 410):
                return "fail", f"HTTP {error.code}"
            return "warn", f"HTTP {error.code}"
        except (OSError, ValueError) as error:
            reason = str(error)
    return "fail", reason


def main() -> int:
    files = git_files()
    known = set(files)
    for name in files:
        known.update(str(parent) for parent in PurePosixPath(name).parents)
    broken: list[str] = []
    web: dict[str, list[str]] = {}
    for name in (f for f in files if f.lower().endswith(".md")):
        for link in links(name):
            if link.startswith(("http://", "https://")):
                if not LOCAL.match(link):
                    web.setdefault(link, []).append(name)
                continue
            if link.startswith("#") or re.match(r"[a-z][a-z0-9+.-]*:", link, re.I):
                continue
            target = urllib.parse.unquote(link.split("#")[0].split("?")[0])
            if not target:
                continue
            base = [] if target.startswith("/") else list(PurePosixPath(name).parent.parts)
            above_root = False
            for part in PurePosixPath(target.lstrip("/")).parts:
                if part != "..":
                    base.append(part)
                elif base:
                    base.pop()
                else:
                    above_root = True  # ../../actions and friends are GitHub pages
            if not above_root and ("/".join(base) or ".") not in known:
                broken.append(f"{name}: {link} (no such file)")
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for url, (state, reason) in zip(web, pool.map(check_web, web)):
            line = f"{', '.join(web[url])}: {url} ({reason})"
            if state == "fail":
                broken.append(line)
            elif state == "warn":
                print("WARN", line)
    for line in sorted(broken):
        print("BROKEN", line)
    print(f"{len(web)} web links checked, {len(broken)} broken")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
