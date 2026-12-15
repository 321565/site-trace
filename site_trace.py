"""Check a built static website without making a network request. Python 3.10+."""
from __future__ import annotations

import argparse
from collections import defaultdict
import difflib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urljoin, urlsplit


# The origin is a placeholder for resolving URLs, never a network destination.
ORIGIN = "https://local.invalid"
HTML = {".htm", ".html"}
MAX_DOCUMENT = 8 * 1024 * 1024
MAX_TOTAL = 96 * 1024 * 1024
MAX_ENTRIES = 100_000
MAX_LINKS = 150_000
MAX_DEPTH = 64
SOURCES = {"img", "script", "video", "audio", "track", "input", "iframe",
           "source", "embed"}
ASCII_SPACE = " \t\r\n\f"


def sources(value):
    """Read URL tokens in a srcset, retaining commas inside a data URL."""
    i = 0
    while i < len(value):
        while i < len(value) and value[i] in ASCII_SPACE + ",":
            i += 1
        start = i
        while i < len(value) and value[i] not in ASCII_SPACE:
            i += 1
        raw = value[start:i]
        url = raw.rstrip(",")
        if url:
            yield url
        if raw.endswith(","):
            continue
        while i < len(value) and value[i] != ",":
            i += 1
        i += 1


class Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.base = None
        self.targets = set()
        self.links = []
        self.in_template = 0

    def handle_endtag(self, tag):
        if tag == "template":
            self.in_template = max(0, self.in_template - 1)

    def handle_starttag(self, tag, attrs):
        if tag == "template":
            self.in_template += 1
        if self.in_template:
            return
        attrs = {k: v or "" for k, v in reversed(attrs)}
        if attrs.get("id"):
            self.targets.add(attrs["id"])
        if tag == "a" and attrs.get("name"):
            self.targets.add(attrs["name"])
        if tag == "base" and "href" in attrs and self.base is None:
            self.base = attrs["href"]
        line = self.getpos()[0]
        for attr, val in attrs.items():
            if attr == "srcset" and tag in {"img", "source"}:
                self.links.extend((line, tag, attr, ref) for ref in sources(val))
            elif ((attr == "href" and tag in {"a", "area", "link"})
                  or (attr == "src" and tag in SOURCES)
                  or (attr == "poster" and tag == "video")
                  or (attr == "data" and tag == "object")):
                self.links.append((line, tag, attr, val.strip(ASCII_SPACE)))


def unsafe(info):
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0) &
                    getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
            or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1))


def same_file(a, b):
    return (not unsafe(b) and stat.S_ISREG(b.st_mode)
            and (a.st_dev, a.st_ino, a.st_size, a.st_mtime_ns) ==
                (b.st_dev, b.st_ino, b.st_size, b.st_mtime_ns))


def inventory(root):
    """Index actual spellings instead of asking the OS whether a URL exists."""
    docs, gaps, files = {}, {}, set()
    entered = used = refs = 0

    def walk(folder, depth):
        nonlocal entered, used, refs
        relative = folder.relative_to(root).as_posix()
        if depth > MAX_DEPTH:
            gaps[relative] = "limit"
            return
        try:
            info = folder.lstat()
            if unsafe(info) or not stat.S_ISDIR(info.st_mode):
                gaps[relative] = "unsafe"
                return
            for path in folder.iterdir():
                entered += 1
                if entered > MAX_ENTRIES:
                    raise OverflowError
                name = path.relative_to(root).as_posix()
                try:
                    before = path.lstat()
                    if unsafe(before):
                        gaps[name] = "unsafe"
                    elif stat.S_ISDIR(before.st_mode):
                        walk(path, depth + 1)
                    elif not stat.S_ISREG(before.st_mode):
                        gaps[name] = "unsafe"
                    else:
                        files.add(name)
                        if path.suffix.lower() not in HTML:
                            continue
                        if before.st_size > MAX_DOCUMENT or used + before.st_size > MAX_TOTAL:
                            gaps[name] = "limit"
                            continue
                        with path.open("rb") as f:
                            if not same_file(before, os.fstat(f.fileno())):
                                gaps[name] = "changed"
                                continue
                            raw = f.read(before.st_size + 1)
                        used += len(raw)
                        if len(raw) != before.st_size or not same_file(before, path.lstat()):
                            gaps[name] = "changed"
                            continue
                        doc = Document()
                        doc.feed(raw.decode("utf-8-sig"))
                        doc.close()
                        if refs + len(doc.links) > MAX_LINKS:
                            gaps[name] = "limit"
                            continue
                        refs += len(doc.links)
                        docs[name] = doc
                except UnicodeError:
                    gaps[name] = "encoding"
                except (ValueError, AssertionError):
                    gaps[name] = "parse"
                except OSError:
                    gaps[name] = "read"
        except OSError:
            gaps[relative] = "read"

    try:
        walk(root, 0)
    except OverflowError:
        gaps["."] = "limit"
    if not docs and not gaps:
        gaps["."] = "empty"
    return files, docs, gaps


def normalize_mount(value):
    if not re.fullmatch(r"/(?:[A-Za-z0-9._~-]+/)*[A-Za-z0-9._~-]*", value):
        raise ValueError("Use a path such as / or /project/ for --mount.")
    if {"..", "."}.intersection(value.split("/")):
        raise ValueError("Use the published prefix without dot segments.")
    return value.rstrip("/") + "/"


def resolve(base, value):
    """Return (decoded path, HTML fragment). None means a skipped URL."""
    value = value.strip(ASCII_SPACE)
    if value.startswith("//") or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", value):
        return None
    if base is None:
        return None
    if len(value) > 8192 or "\\" in value or re.search(r"[\x00-\x1f\x7f]", value):
        raise ValueError
    # urljoin collapses empty path segments. Hosts do not all do this.
    if "//" in urlsplit(value).path:
        raise ValueError
    parts = urlsplit(urljoin(base, value))
    if parts.netloc != "local.invalid" or parts.scheme != "https":
        return None
    if re.search(r"%(?:2f|5c|00)", parts.path, re.I):
        raise ValueError
    path = unquote(parts.path, errors="strict")
    result = []
    for segment in path.split("/"):
        if segment == "..":
            if result:
                result.pop()
        elif segment and segment != ".":
            result.append(segment)
    if path.endswith(("/", "/..", "/.")) and result:
        result.append("")
    frag = unquote(parts.fragment.partition(":~:")[0], errors="strict")
    return "/" + "/".join(result), frag


def redact(value):
    """Keep the path and fragment. Never echo the query string."""
    head, sep, tail = value.partition("#")
    return (head.partition("?")[0] + sep + tail)[:1024]


def check(root, mount):
    mount = normalize_mount(mount)
    files, docs, gaps = inventory(root)
    by_case = defaultdict(list)
    for name in files:
        by_case[name.casefold()].append(name)
    issues = []
    local = skipped = unknown = 0

    def match(name):
        return ([name] if name and not name.endswith("/") else []) + [
            name.rstrip("/") + "/" + i if name else i for i in ("index.html", "index.htm")]

    def inspect(path, fragment):
        if path == mount.rstrip("/"):
            path += "/"
        if not path.startswith(mount):
            # Only suggest a prefix if the resulting file actually exists.
            hint = ""
            if any(x in files for x in match(path[1:])):
                hint = mount + quote(path[1:])
            return "mount", hint
        rel = path[len(mount):]
        choices = match(rel)
        exact = next((i for i in choices if i in files), None)
        if exact is None:
            components = rel.rstrip("/").split("/")
            if "." in gaps or any("/".join(components[:n]) in gaps
                                  for n in range(1, len(components)+1)):
                return "unknown", ""
            for name in choices:
                near = by_case.get(name.casefold(), [])
                if near:
                    return "case", mount + quote(near[0]) if len(near) == 1 else ""
            return "missing", ""
        if exact in gaps:
            return "unknown", ""
        if fragment and exact in docs and fragment.lower() != "top":
            targets = docs[exact].targets
            if fragment not in targets:
                hint = []
                if len(fragment) <= 128 and len(targets) <= 2000:
                    hint = difflib.get_close_matches(fragment, sorted(
                        t for t in targets if len(t) <= 128), n=1, cutoff=0.65)
                return "anchor", "#" + hint[0] if hint else ""
        return "", ""

    for page, doc in sorted(docs.items()):
        base = ORIGIN + mount + quote(page)
        if doc.base is not None:
            try:
                parts = resolve(base, doc.base)
                base = ORIGIN + quote(parts[0]) if parts else None
            except ValueError:
                gaps[page] = "base"
                unknown += len(doc.links)
                continue
        for line, tag, attr, ref in doc.links:
            try:
                link = resolve(base, ref)
                if link is None:
                    skipped += 1
                    continue
                if not ref and attr != "href":
                    raise ValueError
                kind, hint = inspect(*link)
            except ValueError:
                kind, hint = "url", ""
            local += 1
            if kind == "unknown":
                unknown += 1
            elif kind:
                issues.append(dict(source=page, line=line, field=tag + "[" + attr + "]",
                                   ref=redact(ref), kind=kind, hint=hint))
    return dict(mount=mount, demo=False, pages=len(docs), local=local, skipped=skipped, unknown=unknown,
                issues=issues, gaps=[dict(source=k, reason=v) for k, v in sorted(gaps.items())])


def example(root):
    """Build an intentionally broken, fictional guide."""
    (root / "assets").mkdir()
    (root / "guide").mkdir()
    (root / "index.html").write_text("""<!doctype html>
<html lang="en">
<title>Harbour Notes</title>
<link rel="stylesheet" href="assets/style.css">
<header><a href="./">Harbour Notes</a></header>
<main>
  <img src="assets/cover.svg" alt="Breakwater">
  <a href="guide/">Read the guide</a>
  <a href="guide/#checkin">Check in</a>
  <a href="/map.html">Open the map</a>
  <a href="ferries.html">Sailing times</a>
  <a href="https://example.org/">More trips</a>
</main>
</html>""", encoding="utf-8")
    (root / "assets/Cover.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="96" height="64">'
        '<path fill="#2550eb" d="M0 48L32 18L70 40L96 20V64H0Z"/></svg>', encoding="utf-8")
    (root / "assets/style.css").write_text("body{font:1em system-ui}", encoding="utf-8")
    (root / "guide/index.html").write_text(
        '<h2 id="check-in">Check in</h2><a href="../map.html#pier">Pier</a>'
        '<a href="../">Back</a>', encoding="utf-8")
    (root / "map.html").write_text(
        '<h1 id="pier">The pier</h1><a href="guide/#check-in">Arrivals</a>', encoding="utf-8")


def sample():
    with TemporaryDirectory() as folder:
        example(Path(folder))
        return dict(check(Path(folder), "/coast/"), demo=True)


def render(report):
    template = Path(__file__).with_name("index.html").read_text(encoding="utf-8")
    marker = '<script type="application/json" id="report">'
    head, found, body = template.partition(marker)
    if not found or "</script>" not in body:
        raise ValueError("Missing report template. Keep the supplied index.html beside this script.")
    payload = json.dumps(report, ensure_ascii=True, separators=(",", ":"))
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return head + marker + payload + body[body.index("</script>"):]


def summary(report):
    def printable(s):
        return "".join(c if c.isprintable() else "?" for c in s)
    for row in report["issues"]:
        hint = "  ->  " + row["hint"] if row["hint"] else ""
        print(printable("{source}:{line}  [{kind}] {field}  {ref}".format(**row) + hint))
    for row in report["gaps"]:
        print(printable("{source}  [incomplete] {reason}".format(**row)))
    print("{pages} pages | {local} local | {skipped} skipped | {unknown} unresolved".format(**report)
          + " | " + str(len(report["issues"])) + " issues")


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", nargs="?", type=Path, help="directory containing the built site")
    cli.add_argument("--demo", action="store_true", help="run a small broken example")
    cli.add_argument("--mount", help="published path, e.g. /project/ (default /)")
    cli.add_argument("--json", action="store_true", help="print machine-readable results")
    cli.add_argument("--html", type=Path, help="write a new, offline report outside the site")
    args = cli.parse_args(argv)
    if args.demo and (args.root or args.mount):
        cli.error("The demo has its own folder and prefix. Omit the directory and --mount.")
    if not args.demo and not args.root:
        cli.error("Choose a site folder or try --demo.")
    try:
        if args.root and (unsafe(args.root.lstat()) or not args.root.is_dir()):
            raise ValueError("Choose a regular directory without a link or reparse point.")
        if args.html and args.root and args.html.resolve().is_relative_to(args.root.resolve()):
            raise ValueError("Save the report outside the directory you publish.")
        result = sample() if args.demo else check(args.root, args.mount or "/")
        if args.html:
            page = render(result)
            with args.html.open("x", encoding="utf-8", newline="\n") as file:
                file.write(page)
        if args.json:
            print(json.dumps(result, ensure_ascii=True))
        else:
            summary(result)
    except (OSError, ValueError, RuntimeError) as exc:
        print("Site Trace:", exc, file=sys.stderr)
        return 2
    if result["gaps"]:
        return 2
    return int(bool(result["issues"]) and not args.demo)


if __name__ == "__main__":
    raise SystemExit(main())
