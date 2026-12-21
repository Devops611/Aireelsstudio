#!/usr/bin/env python3
"""Verify an encrypted backup, or restore it into a new/empty stopped-state directory."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import backup_restore


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive',type=Path,required=True)
    parser.add_argument('--destination',type=Path)
    parser.add_argument('--verify-only',action='store_true',help='Decrypt and verify hashes/SQLite in private scratch; do not restore state')
    parser.add_argument('--confirm-stopped',action='store_true')
    parser.add_argument('--key-file',type=Path)
    parser.add_argument('--max-bytes',type=int,default=backup_restore.DEFAULT_MAX_BYTES)
    parser.add_argument('--max-files',type=int,default=backup_restore.DEFAULT_MAX_FILES)
    args=parser.parse_args(argv)
    if bool(args.destination)==bool(args.verify_only):
        parser.error('Choose exactly one of --destination or --verify-only')
    options=dict(key_file=args.key_file,max_bytes=args.max_bytes,max_files=args.max_files)
    try:
        result=backup_restore.verify_backup(args.archive,**options) if args.verify_only else backup_restore.restore(args.archive,args.destination,confirm_stopped=args.confirm_stopped,**options)
    except (backup_restore.BackupError,OSError):
        error=sys.exc_info()[1]
        print(json.dumps({'ok':False,'error':str(error) if isinstance(error,backup_restore.BackupError) else 'Filesystem operation failed.'}),file=sys.stderr)
        return 1
    print(json.dumps(result,indent=2));return 0

if __name__=='__main__':sys.exit(main())
