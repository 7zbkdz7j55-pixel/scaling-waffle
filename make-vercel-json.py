#!/usr/bin/env python3
"""Derive vercel.json from _headers and _redirects.

Vercel reads none of _headers, _redirects or netlify.toml, so without this the
site deploys there with no CSP, no HSTS and no frame protection. Generating
vercel.json, instead of maintaining it by hand, keeps its pinned CSP hashes in
step with _headers after every edit to index.html or 404.html.

Vercel's documentation does not say which rule wins when two matching header
rules set the same header, so the output never relies on it: the site-wide
rule leaves out the file types that set their own value, and any other overlap
that would need an ordering rule stops the script.

    ./make-vercel-json.py            print
    ./make-vercel-json.py --write    rewrite vercel.json
"""
import io
import json
import os
import re
import sys


def parse_headers(path="_headers"):
    """[(path_glob, {header: value}), ...] in file order."""
    blocks = []
    for raw in io.open(path, encoding="utf-8").read().splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if not raw.startswith((" ", "\t")):
            blocks.append((raw.strip(), {}))
        elif blocks and ":" in raw:
            key, value = raw.strip().split(":", 1)
            blocks[-1][1][key.strip()] = value.strip()
    return blocks


def parse_redirects(path="_redirects"):
    out = []
    if not os.path.exists(path):
        return out
    for raw in io.open(path, encoding="utf-8").read().splitlines():
        parts = raw.split("#", 1)[0].split()
        if len(parts) < 3:
            continue
        source, destination, status = parts[0], parts[1], int(parts[2].rstrip("!"))
        # Vercel serves a root 404.html for unmatched paths by itself; the
        # Netlify catch-all would swallow every real file as a redirect.
        if status == 404:
            continue
        out.append({"source": source, "destination": destination, "statusCode": status})
    return out


EXT_GLOB = re.compile(r"/\*\.([A-Za-z0-9]+)")


def build():
    blocks = parse_headers()
    site = dict(next((h for g, h in blocks if g == "/*"), {}))
    ext_rules = {m.group(1): h for g, h in blocks if (m := EXT_GLOB.fullmatch(g))}
    literal_rules = [(g, h) for g, h in blocks if g != "/*" and not EXT_GLOB.fullmatch(g)]
    unknown = [g for g, _ in literal_rules if "*" in g]
    if unknown:
        sys.exit(f"unsupported _headers path pattern(s): {unknown}")

    # Site-wide values that some file types replace: serve them everywhere but
    # those types, so no path ever receives two values for one header.
    split_keys = {}
    for key, value in site.items():
        exts = sorted(e for e, h in ext_rules.items() if key in h and h[key] != value)
        if exts:
            split_keys[key] = exts

    def effective(path, key):
        for ext, h in ext_rules.items():
            if path.endswith("." + ext) and key in h:
                return h[key]
        return site.get(key)

    for path, h in literal_rules:
        for key, value in h.items():
            have = effective(path, key)
            if have is not None and have != value:
                sys.exit(f"{path} sets {key} to {value!r} but a wider rule gives {have!r}; "
                         "vercel.json cannot express that without relying on rule order")

    headers = []
    common = {k: v for k, v in site.items() if k not in split_keys}
    if common:
        headers.append({"source": "/(.*)", "headers": [{"key": k, "value": v} for k, v in common.items()]})
    by_exts = {}
    for key, exts in split_keys.items():
        by_exts.setdefault(tuple(exts), []).append(key)
    for exts, keys in by_exts.items():
        alternation = "|".join(exts)
        headers.append({
            "source": f"/((?!.*\\.(?:{alternation})$).*)",
            "headers": [{"key": k, "value": site[k]} for k in keys],
        })
    for ext, h in ext_rules.items():
        headers.append({"source": f"/(.*).{ext}", "headers": [{"key": k, "value": v} for k, v in h.items()]})
    # Literal paths whose values all agree with the wider rules add nothing.
    for path, h in literal_rules:
        extra = {k: v for k, v in h.items() if effective(path, k) is None}
        if extra:
            headers.append({"source": path, "headers": [{"key": k, "value": v} for k, v in extra.items()]})

    return {
        "$schema": "https://openapi.vercel.sh/vercel.json",
        "framework": None,
        "redirects": parse_redirects(),
        "headers": headers,
    }


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    text = json.dumps(build(), indent=2) + "\n"
    if "--write" in sys.argv:
        old = io.open("vercel.json", encoding="utf-8").read() if os.path.exists("vercel.json") else None
        io.open("vercel.json", "w", encoding="utf-8").write(text)
        print("vercel.json already current" if old == text else "vercel.json updated")
    else:
        sys.stdout.write(text)
