#!/usr/bin/env python3
"""Create an encrypted SQLite state backup after every application process stops."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backup_restore


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--confirm-stopped',action='store_true',help='Acknowledge all gateways/render/publish/mail processes are stopped')
    parser.add_argument('--key-file',type=Path,help='Private 0600 Fernet key file, instead of BACKUP_KEY')
    parser.add_argument('--secrets',type=Path,help='Optional private JSON environment/secret map; never execute or auto-export')
    parser.add_argument('--max-bytes',type=int,default=backup_restore.DEFAULT_MAX_BYTES)
    parser.add_argument('--max-files',type=int,default=backup_restore.DEFAULT_MAX_FILES)
    args=parser.parse_args(argv)
    try:
        result=backup_restore.backup(args.state,args.output,confirm_stopped=args.confirm_stopped,
            key_file=args.key_file,secrets_file=args.secrets,max_bytes=args.max_bytes,max_files=args.max_files)
    except (backup_restore.BackupError,OSError):
        error=sys.exc_info()[1]
        print(json.dumps({'ok':False,'error':str(error) if isinstance(error,backup_restore.BackupError) else 'Filesystem operation failed.'}),file=sys.stderr)
        return 1
    print(json.dumps(result,indent=2));return 0

if __name__=='__main__':sys.exit(main())
