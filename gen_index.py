#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import argparse
import datetime
import html
import subprocess
import urllib.parse
from typing import Dict, List

def format_size(size_bytes: int) -> str:
    """Convert bytes to human-readable format."""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size_bytes < 1024.0:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.1f} PB"

def load_git_timestamps(root_dir: str) -> Dict[str, int]:
    """
    Return the last commit timestamp for every file and directory below
    root_dir, keyed by its path relative to root_dir.

    A fresh checkout gives every file the checkout time, so filesystem mtimes
    do not tell when a file was actually changed in the repository. Netlify
    performs a blobless clone that still contains the full commit history, so
    we can recover the real last-modification times from git without fetching
    file contents (no rename detection, which would need blobs).

    The commit timestamp of the most recent commit that touched a path is
    used. Directories get the newest timestamp of any file changed below them.
    Returns an empty mapping if git or the repository metadata is unavailable.
    """
    try:
        top = subprocess.run(
            ['git', '-C', root_dir, 'rev-parse', '--show-toplevel'],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        ).stdout.decode().strip()
    except (OSError, subprocess.CalledProcessError):
        return {}

    if not top:
        return {}

    try:
        proc = subprocess.run(
            [
                'git', '-C', root_dir, 'log',
                # Paths relative to root_dir, and only history below it.
                '--relative',
                # Rename detection would make git fetch missing blobs.
                '--no-renames',
                # Avoid user configuration adding non-path output.
                '--no-ext-diff',
                '--no-notes',
                '--no-show-signature',
                '--name-only',
                '--format=%x1e%ct',
                '-z',
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError:
        return {}

    if proc.returncode != 0:
        print(
            'Warning: git history unavailable, using filesystem mtimes: '
            + proc.stderr.decode(errors='replace').strip(),
            file=sys.stderr,
        )
        return {}

    timestamps: Dict[str, int] = {}
    commit_time = None
    for raw in proc.stdout.split(b'\0'):
        if not raw:
            continue
        if raw.startswith(b'\x1e'):
            try:
                commit_time = int(raw[1:])
            except ValueError:
                commit_time = None
            continue
        if commit_time is None:
            continue
        # git log puts a newline before the first path of each commit.
        if raw.startswith(b'\n'):
            raw = raw[1:]
        if not raw:
            continue

        path = os.fsdecode(raw)
        # git log is newest-first, so the first time a path is seen is its
        # last modification.
        timestamps.setdefault(path, commit_time)
        parent = path.rsplit('/', 1)[0] if '/' in path else ''
        while True:
            timestamps.setdefault(parent, commit_time)
            if not parent:
                break
            parent = parent.rsplit('/', 1)[0] if '/' in parent else ''

    return timestamps

def generate_index(directory: str, root_dir: str, git_timestamps: Dict[str, int]) -> None:
    """
    Generate index.html in the given directory if it does not exist.
    directory: absolute path of the current directory
    root_dir:  absolute path of the user-specified root directory
    """
    index_path = os.path.join(directory, 'index.html')
    if os.path.exists(index_path):
        return

    try:
        entries = os.listdir(directory)
    except PermissionError:
        print(f"Warning: cannot read directory {directory}, skipped")
        return

    def last_modified(path: str) -> str:
        rel = os.path.relpath(path, root_dir)
        rel = '' if rel == '.' else rel.replace(os.sep, '/')
        timestamp = git_timestamps.get(rel)
        if timestamp is None:
            try:
                timestamp = os.path.getmtime(path)
            except OSError:
                return ''
        return datetime.datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d %H:%M')

    dirs: List[str] = []
    files: List[str] = []
    for entry in entries:
        full = os.path.join(directory, entry)
        if os.path.isdir(full):
            # Ignore internal directories at root dir
            if directory == root_dir and entry in ('.git', '.netlify', '.github'):
                continue
            dirs.append(entry)
        else:
            # Root directory index ignores non-directory files
            if directory == root_dir:
                continue
            # Skip any existing index.html (though it shouldn't exist by now)
            if entry.lower() == 'index.html':
                continue
            files.append(entry)

    dirs.sort(key=lambda s: s.lower())
    files.sort(key=lambda s: s.lower())

    # Build HTML content
    html_lines: List[str] = [
        '<!DOCTYPE html>',
        '<html>',
        '<head>',
        '<meta charset="utf-8">',
        f'<title>Index of {html.escape(os.path.basename(directory))}</title>',
        '<style>',
        'body { font-family: sans-serif; margin: 2em; }',
        'table { border-collapse: collapse; width: 100%; }',
        'th, td { text-align: left; padding: 0.5em; border-bottom: 1px solid #ddd; }',
        'th { background-color: #f2f2f2; }',
        'tr:hover { background-color: #f5f5f5; }',
        'a { text-decoration: none; color: #0645ad; }',
        'a:hover { text-decoration: underline; }',
        '</style>',
        '</head>',
        '<body>',
        f'<h1>Index of {html.escape(os.path.basename(directory))}</h1>',
        '<table>',
        '<thead><tr><th>Name</th><th>Last modified</th><th>Size</th></tr></thead>',
        '<tbody>'
    ]

    # Parent directory link (skip for root)
    if directory != root_dir:
        html_lines.append(
            '<tr><td><a href="../">Parent Directory</a></td><td></td><td></td></tr>'
        )

    # Subdirectories
    for d in dirs:
        full = os.path.join(directory, d)
        dt = last_modified(full)
        # Escape name for display, URL-encode for href
        safe_name = html.escape(d)
        quoted_href = urllib.parse.quote(d) + '/'
        html_lines.append(
            f'<tr><td><a href="{quoted_href}">{safe_name}/</a></td><td>{dt}</td><td>-</td></tr>'
        )

    # Files
    for f in files:
        full = os.path.join(directory, f)
        dt = last_modified(full)
        try:
            size_str = format_size(os.path.getsize(full))
        except OSError:
            size_str = ''
        safe_name = html.escape(f)
        quoted_href = urllib.parse.quote(f)
        html_lines.append(
            f'<tr><td><a href="{quoted_href}">{safe_name}</a></td><td>{dt}</td><td>{size_str}</td></tr>'
        )

    html_lines.append('</tbody></table></body></html>')

    try:
        with open(index_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(html_lines))
        print(f"Generated: {index_path}")
    except OSError as e:
        print(f"Error: cannot write to {index_path}: {e}")

def main() -> None:
    parser = argparse.ArgumentParser(description='Generate directory index pages for a Maven repository')
    parser.add_argument('root', nargs='?', default='.', help='Root directory of the repository (default: current directory)')
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        print(f"Error: {root} is not a valid directory")
        sys.exit(1)

    git_timestamps = load_git_timestamps(root)
    for dirpath, dirnames, filenames in os.walk(root):
        generate_index(dirpath, root, git_timestamps)

if __name__ == '__main__':
    main()