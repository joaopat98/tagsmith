"""Select an idempotent, patch-incrementing release version from Git tags."""
import os
import re
import subprocess
from pathlib import Path


def versions(tags):
    return [tuple(map(int, tag[1:].split('.'))) for tag in tags if re.fullmatch(r'v\d+\.\d+\.\d+', tag)]


def next_version(tags, head_tags):
    existing = versions(head_tags)
    if existing:
        result = max(existing)
    elif versions(tags):
        major, minor, patch = max(versions(tags))
        result = (major, minor, patch + 1)
    else:
        result = (0, 1, 0)
    return '.'.join(map(str, result))


def main():
    # Fetch after acquiring the release concurrency slot, not before waiting for it.
    subprocess.run(['git', 'fetch', '--tags', 'origin'], check=True)
    tags = subprocess.check_output(['git', 'tag', '--merged', 'HEAD'], text=True).splitlines()
    head_tags = subprocess.check_output(['git', 'tag', '--points-at', 'HEAD'], text=True).splitlines()
    version = next_version(tags, head_tags)
    output = f'version={version}\ntag=v{version}\n'
    if os.environ.get('GITHUB_OUTPUT'):
        with Path(os.environ['GITHUB_OUTPUT']).open('a', encoding='utf-8') as file:
            file.write(output)
    print(output, end='')


if __name__ == '__main__':
    main()
