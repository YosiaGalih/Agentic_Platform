"""Compares a restored copy of the object storage with the live one (backup-storage.sh, server-backup.sh).

Every restored object must carry its ETag. While the live copy still has the same ETag, its bytes, attributes,
owner and mode must be identical; objects stored or deleted since the backup are only counted.
"""

import hashlib
import os
import sys

restored_root, live_root = sys.argv[1], sys.argv[2]
TRANSIENT = {'.vgwlocks', '.sgwtmp'}


def attributes(path):
    return {name: os.getxattr(path, name, follow_symlinks=False) for name in os.listxattr(path, follow_symlinks=False)}


def digest(path):
    sha = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            sha.update(block)
    return sha.digest()


def owner_and_mode(path):
    info = os.stat(path, follow_symlinks=False)
    return info.st_uid, info.st_gid, info.st_mode


def objects(root):
    found = set()
    for directory, subdirectories, files in os.walk(root):
        subdirectories[:] = [name for name in subdirectories if name not in TRANSIENT]
        found.update(os.path.relpath(os.path.join(directory, name), root) for name in files)
    return found


problems = []
restored, live = objects(restored_root), objects(live_root)
identical = changed = 0
for relative in sorted(restored):
    kept_path, live_path = os.path.join(restored_root, relative), os.path.join(live_root, relative)
    kept = attributes(kept_path)
    if not kept.get('user.etag'):
        problems.append(f'{relative}: restored without its ETag attribute')
    elif relative not in live or attributes(live_path).get('user.etag') != kept['user.etag']:
        changed += 1
    elif (attributes(live_path), digest(live_path), owner_and_mode(live_path)) != (kept, digest(kept_path), owner_and_mode(kept_path)):
        problems.append(f'{relative}: differs from the live object with the same ETag')
    else:
        identical += 1

buckets = sorted(name for name in os.listdir(restored_root) if name not in TRANSIENT)
for bucket in buckets:
    kept_path, live_path = os.path.join(restored_root, bucket), os.path.join(live_root, bucket)
    if not attributes(kept_path).get('user.policy'):
        problems.append(f'bucket {bucket}: restored without its policy attribute')
    elif os.path.isdir(live_path) and owner_and_mode(live_path) != owner_and_mode(kept_path):
        problems.append(f'bucket {bucket}: owner or mode differs from the live bucket')

print(f'buckets: {len(buckets)}; restored objects: {len(restored)}; identical to the live object: {identical}; '
      f'changed or deleted since the backup: {changed}; stored since the backup: {len(live - restored)}')
if problems:
    print(f'problems: {len(problems)} (at most 20 shown)')
for problem in problems[:20]:
    print(f'PROBLEM {problem}')
if not restored:
    print('no object was stored yet' if not live else
          'PROBLEM the archive is from before the first upload, so nothing was verified: make a new one (cadangkan)')
sys.exit(1 if problems or (live and not restored) else 0)
