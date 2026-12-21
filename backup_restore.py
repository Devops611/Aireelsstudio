"""Encrypted, bounded stopped-state backups for SQLite studio deployments.

No application worker, gateway or provider is imported or started. The operator
must stop every process first. We reject changed files, links and special files,
validate a private copy of SQLite, and never write to the source state. Fernet
requires buffering; this pilot format intentionally caps the state size.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import tempfile
import time
from datetime import datetime, timezone
from urllib.parse import quote
import zipfile

from cryptography.fernet import Fernet, InvalidToken

MAGIC = b'AI_REELS_STUDIO_BACKUP_V1\n'
FORMAT = 'ai-reels-studio-encrypted-state'
DEFAULT_MAX_BYTES = 256 * 1024 * 1024
HARD_MAX_BYTES = 512 * 1024 * 1024
DEFAULT_MAX_FILES = 10000
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_SECRETS_BYTES = 1024 * 1024
SECRETS_ENTRY = 'configuration/secrets.json'
RESTORED_SECRETS = '_restored_configuration/secrets.json'
SQLITE_FILES = ('accounts.sqlite', 'accounts.sqlite-wal', 'accounts.sqlite-shm', 'accounts.sqlite-journal')
_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)
_DIRECTORY = getattr(os, 'O_DIRECTORY', 0)


class BackupError(ValueError):
    """Safe operator-facing error without credential values or SQL contents."""


def _limits(max_bytes, max_files):
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1024 <= max_bytes <= HARD_MAX_BYTES:
        raise BackupError('max_bytes must be between 1 KiB and 512 MiB.')
    if isinstance(max_files, bool) or not isinstance(max_files, int) or not 1 <= max_files <= DEFAULT_MAX_FILES:
        raise BackupError('max_files must be between 1 and 10,000.')
    return max_bytes + MAX_MANIFEST_BYTES + max_files * 4096 + 65536


def _stopped(confirm_stopped):
    if confirm_stopped is not True:
        raise BackupError('Stop every gateway, render, publishing and mail worker; pass --confirm-stopped to acknowledge this.')


def _path(value, *, missing=False):
    path = Path(os.path.abspath(os.fspath(value)))
    for component in reversed((path, *path.parents)):
        try:
            info = component.lstat()
        except FileNotFoundError:
            if missing:
                continue
            raise BackupError('A required path does not exist.') from None
        if stat.S_ISLNK(info.st_mode):
            raise BackupError('Symbolic links are not accepted in backup or restore paths.')
    return path


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _safe_relative(value):
    if not isinstance(value, str) or not value or len(value.encode('utf-8', errors='strict')) > 1024:
        raise BackupError('Archive paths must be bounded UTF-8 relative paths.')
    if '\\' in value or ':' in value or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise BackupError('An archive path contains an unsafe character.')
    parts = PurePosixPath(value).parts
    if not parts or value.startswith('/') or any(part in ('', '.', '..') for part in value.split('/')):
        raise BackupError('Archive paths must not be absolute or traverse directories.')
    if '/'.join(parts) != value or len(parts) > 32:
        raise BackupError('Archive paths must be normalized and have bounded depth.')
    return value


def _open_at(root_fd, relative):
    parts = _safe_relative(relative).split('/')
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            new = os.open(part, os.O_RDONLY | _DIRECTORY | _NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = new
        result = os.open(parts[-1], os.O_RDONLY | _NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)
    return result


def _scan(root_fd, max_files):
    entries, folded = {}, set()
    def visit(directory_fd, prefix=''):
        with os.scandir(directory_fd) as directory:
            names = sorted(item.name for item in directory)
        for name in names:
            relative = _safe_relative(prefix + name)
            if relative.casefold() in folded:
                raise BackupError('Case-colliding state paths cannot be backed up portably.')
            folded.add(relative.casefold())
            info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode) or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                raise BackupError('State contains a symbolic link or special file; no archive was created.')
            if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
                raise BackupError('Hard-linked state files are not supported.')
            entries[relative] = ('directory' if stat.S_ISDIR(info.st_mode) else 'file', _identity(info))
            if len(entries) > max_files:
                raise BackupError('State contains more files/directories than the configured limit.')
            if stat.S_ISDIR(info.st_mode):
                child = os.open(name, os.O_RDONLY | _DIRECTORY | _NOFOLLOW, dir_fd=directory_fd)
                try:
                    if _identity(os.fstat(child)) != _identity(info):
                        raise BackupError('State changed while it was being inspected.')
                    visit(child, relative + '/')
                finally:
                    os.close(child)
    visit(root_fd)
    return entries


def _private_read(path, maximum, *, private=False):
    path = _path(path)
    fd = os.open(path, os.O_RDONLY | _NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise BackupError('Expected a regular file without hard links.')
        if private and (before.st_mode & 0o077 or before.st_uid != os.geteuid()):
            raise BackupError('Key and secrets input files must be owned by this user with permissions 0600 or stricter.')
        if before.st_size > maximum:
            raise BackupError('Input file exceeds the supported size limit.')
        chunks, count = [], 0
        while True:
            chunk = os.read(fd, min(1024*1024, maximum + 1 - count))
            if not chunk:
                break
            chunks.append(chunk); count += len(chunk)
            if count > maximum:
                raise BackupError('Input file exceeds the supported size limit.')
        if _identity(os.fstat(fd)) != _identity(before) or count != before.st_size:
            raise BackupError('Input changed while it was being read.')
        return b''.join(chunks)
    finally:
        os.close(fd)


def _cipher(key=None, key_file=None):
    if key is not None and key_file is not None:
        raise BackupError('Provide one backup key source.')
    if key_file is not None:
        if os.getenv('BACKUP_KEY'):
            raise BackupError('Use either BACKUP_KEY or --key-file, not both.')
        raw = _private_read(key_file, 256, private=True).strip()
    elif key is not None:
        raw = key.encode() if isinstance(key, str) else key
    else:
        raw = os.getenv('BACKUP_KEY', '').encode()
    try:
        if not isinstance(raw, bytes) or len(raw.strip()) != 44:
            raise ValueError()
        return Fernet(raw.strip())
    except (ValueError, TypeError):
        raise BackupError('A valid Fernet BACKUP_KEY or private key file is required. The key is never generated implicitly.') from None


def _secrets(path):
    raw = _private_read(path, MAX_SECRETS_BYTES, private=True)
    try:
        value = json.loads(raw)
        if not isinstance(value, dict) or len(value) > 100:
            raise ValueError()
        for key, item in value.items():
            if not isinstance(key, str) or not re.fullmatch(r'[A-Z][A-Z0-9_]{0,63}', key):
                raise ValueError()
            if not isinstance(item, str) or len(item.encode()) > 16384 or '\x00' in item:
                raise ValueError()
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise BackupError('Secrets input must be a bounded JSON object of uppercase environment names and string values.') from None


def _zip_info(name):
    info = zipfile.ZipInfo(name)
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    return info


def _copy_source(root_fd, relative, expected, destination=None):
    fd = _open_at(root_fd, relative)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or _identity(before) != expected:
            raise BackupError('State changed during the backup. Keep every process stopped and retry.')
        total, digest = 0, hashlib.sha256()
        while True:
            chunk = os.read(fd, 1024*1024)
            if not chunk:
                break
            total += len(chunk)
            if total > before.st_size:
                raise BackupError('State changed during the backup. Keep every process stopped and retry.')
            digest.update(chunk)
            if destination is not None:
                destination.write(chunk)
        if total != before.st_size or _identity(os.fstat(fd)) != expected:
            raise BackupError('State changed during the backup. Keep every process stopped and retry.')
        return digest.hexdigest()
    finally:
        os.close(fd)


def _sqlite_check(archive, expected_names):
    """Open only a private clone; WAL recovery cannot alter source/restored bytes."""
    with tempfile.TemporaryDirectory(prefix='studio-backup-db-') as temporary:
        temp = Path(temporary)
        os.chmod(temp, 0o700)
        for name in SQLITE_FILES:
            member = 'state/' + name
            if member in expected_names:
                with archive.open(member) as source:
                    destination = os.open(temp/name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    os.fchmod(destination, 0o600)
                    with os.fdopen(destination, 'wb') as output:
                        shutil.copyfileobj(source, output, length=1024*1024)
        connection = None
        try:
            uri = 'file:' + quote(str(temp/'accounts.sqlite'), safe='/') + '?mode=rw'
            connection = sqlite3.connect(uri, uri=True, timeout=3)
            deadline = time.monotonic() + 30
            connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 20000)
            connection.execute('PRAGMA query_only=ON')
            connection.execute('PRAGMA trusted_schema=OFF')
            result = connection.execute('PRAGMA integrity_check').fetchmany(2)
            if result != [('ok',)] or connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
                raise BackupError('SQLite integrity or foreign-key validation failed.')
            for table, expected in (('users', {'id','email','salt','password'}), ('sessions', {'token','uid','expires'})):
                columns = {row[1] for row in connection.execute('PRAGMA table_info('+table+')')}
                if not expected.issubset(columns):
                    raise BackupError('The state database is not a supported AI Reels Studio account database.')
            count = connection.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone()[0]
            return {'integrity': 'ok', 'application_tables': count}
        except sqlite3.Error:
            raise BackupError('SQLite validation failed; the encrypted state was not restored.') from None
        finally:
            if connection is not None:
                connection.close()


def _manifest(archive, max_bytes, max_files):
    infos = archive.infolist()
    if len(infos) > max_files + 2 or len({item.filename for item in infos}) != len(infos):
        raise BackupError('Archive has too many entries or duplicate names.')
    for info in infos:
        mode = stat.S_IFMT(info.external_attr >> 16)
        if info.compress_type != zipfile.ZIP_STORED or info.flag_bits & 1 or mode not in (0, stat.S_IFREG):
            raise BackupError('Archive must contain only uncompressed regular files.')
        if info.file_size < 0 or info.file_size != info.compress_size:
            raise BackupError('Archive entry size is inconsistent.')
    try:
        metadata = archive.getinfo('MANIFEST.json')
        if metadata.file_size > MAX_MANIFEST_BYTES:
            raise BackupError('Archive manifest is too large.')
        value = json.loads(archive.read(metadata))
    except (KeyError, ValueError, RecursionError, UnicodeError):
        raise BackupError('Archive manifest is invalid.') from None
    if not isinstance(value, dict) or value.get('format') != FORMAT or value.get('version') != 1:
        raise BackupError('Unsupported encrypted backup format.')
    if value.get('database') != {'backend': 'sqlite', 'path': 'accounts.sqlite'}:
        raise BackupError('This restore tool supports SQLite state archives only.')
    if not isinstance(value.get('created_at'), str) or len(value['created_at']) > 40:
        raise BackupError('Archive creation metadata is invalid.')
    files, directories, extra = value.get('files'), value.get('directories'), value.get('secrets')
    if not isinstance(files, list) or not isinstance(directories, list) or len(files)+len(directories) > max_files:
        raise BackupError('Archive file inventory exceeds the supported limit.')
    names, folded, file_names, total = {'MANIFEST.json'}, set(), set(), 0
    directories_set = set()
    for directory in directories:
        name = _safe_relative(directory)
        if name.casefold() in folded:
            raise BackupError('Archive contains duplicate or case-colliding paths.')
        folded.add(name.casefold()); directories_set.add(name)
    for record in files:
        if not isinstance(record, dict):
            raise BackupError('Archive file metadata is invalid.')
        name = _safe_relative(record.get('path'))
        size, digest = record.get('size'), record.get('sha256')
        if isinstance(size, bool) or not isinstance(size, int) or size < 0 or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise BackupError('Archive file size or checksum is invalid.')
        if name.casefold() in folded:
            raise BackupError('Archive contains duplicate or case-colliding paths.')
        folded.add(name.casefold()); file_names.add(name); names.add('state/'+name); total += size
        if total > max_bytes:
            raise BackupError('Archive expanded state exceeds the configured byte limit.')
        try:
            if archive.getinfo('state/'+name).file_size != size:
                raise BackupError('Archive file size differs from its manifest.')
        except KeyError:
            raise BackupError('A manifested state file is missing.') from None
    if 'accounts.sqlite' not in file_names:
        raise BackupError('Archive has no SQLite account database.')
    for name in file_names | directories_set:
        for parent in PurePosixPath(name).parents:
            if str(parent) != '.' and str(parent) not in directories_set:
                raise BackupError('Archive directory inventory is incomplete or conflicts with a file.')
    if extra is not None:
        if not isinstance(extra, dict) or extra.get('path') != SECRETS_ENTRY:
            raise BackupError('Archive secrets metadata is invalid.')
        size, digest = extra.get('size'), extra.get('sha256')
        if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= MAX_SECRETS_BYTES or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise BackupError('Archive secrets size or checksum is invalid.')
        if any(name == '_restored_configuration' or name.startswith('_restored_configuration/') for name in file_names | directories_set):
            raise BackupError('Archive secrets would collide with an existing restored configuration path.')
        names.add(SECRETS_ENTRY); total += size
        if total > max_bytes:
            raise BackupError('Archive expanded state exceeds the configured byte limit.')
        try:
            if archive.getinfo(SECRETS_ENTRY).file_size != size:
                raise BackupError('Archive secrets size differs from its manifest.')
        except KeyError:
            raise BackupError('Manifested configuration secrets are missing.') from None
    if names != {item.filename for item in infos}:
        raise BackupError('Archive contains unexpected, missing or unsafe entries.')
    for record in files + ([extra] if extra is not None else []):
        member = record['path'] if record is extra else 'state/'+record['path']
        digest, length = hashlib.sha256(), 0
        with archive.open(member) as source:
            while True:
                chunk = source.read(1024*1024)
                if not chunk:
                    break
                length += len(chunk)
                if length > record['size']:
                    raise BackupError('Archive entry exceeds its declared size.')
                digest.update(chunk)
        if length != record['size'] or digest.hexdigest() != record['sha256']:
            raise BackupError('Archive file checksum verification failed.')
    # Validate the secrets map as data; it is never sourced or executed.
    if extra is not None:
        try:
            secret_value = json.loads(archive.read(SECRETS_ENTRY))
            if not isinstance(secret_value, dict) or len(secret_value) > 100 or any(
                    not isinstance(k, str) or not re.fullmatch(r'[A-Z][A-Z0-9_]{0,63}', k)
                    or not isinstance(v, str) or len(v.encode()) > 16384 or '\x00' in v
                    for k, v in secret_value.items()):
                raise ValueError()
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise BackupError('Encrypted configuration secrets have an invalid data format.') from None
    return value, names, total


def _load(archive_path, key, key_file, max_bytes, max_files):
    limit = _limits(max_bytes, max_files)
    cipher = _cipher(key, key_file)
    encrypted = _private_read(archive_path, len(MAGIC) + 4*((limit+2)//3) + 256)
    if not encrypted.startswith(MAGIC):
        raise BackupError('Input is not an AI Reels Studio encrypted backup.')
    try:
        plain = cipher.decrypt(encrypted[len(MAGIC):])
    except InvalidToken:
        raise BackupError('Backup authentication failed: the key is wrong or the archive was changed.') from None
    if len(plain) > limit:
        raise BackupError('Decrypted archive exceeds the supported size limit.')
    return plain, hashlib.sha256(encrypted).hexdigest()


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | _DIRECTORY | _NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def backup(state, output, *, confirm_stopped=False, key=None, key_file=None,
           secrets_file=None, max_bytes=DEFAULT_MAX_BYTES, max_files=DEFAULT_MAX_FILES):
    _stopped(confirm_stopped)
    limit = _limits(max_bytes, max_files)
    if os.getenv('DATABASE_URL'):
        raise BackupError('Automatic backup supports SQLite only. Use the documented stopped PostgreSQL dump plus state-volume procedure.')
    state = _path(state)
    if not state.is_dir():
        raise BackupError('State must be a directory.')
    output = _path(output, missing=True)
    if output.is_relative_to(state):
        raise BackupError('Write backup archives outside the source state directory.')
    if output.exists():
        raise BackupError('Backup output already exists; choose a new filename.')
    if key_file is not None and _path(key_file).is_relative_to(state):
        raise BackupError('Keep the backup encryption key outside the state directory being archived.')
    cipher = _cipher(key, key_file)
    secret_blob = _secrets(secrets_file) if secrets_file is not None else None
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _path(output.parent)
    root_fd = os.open(state, os.O_RDONLY | _DIRECTORY | _NOFOLLOW)
    try:
        root_identity = _identity(os.fstat(root_fd))
        entries = _scan(root_fd, max_files)
        if entries.get('accounts.sqlite', (None,))[0] != 'file':
            raise BackupError('State must contain a SQLite accounts.sqlite file.')
        total = sum(info[4] for kind, info in entries.values() if kind == 'file') + len(secret_blob or b'')
        if total > max_bytes:
            raise BackupError('State exceeds the configured byte limit; this buffered pilot tool is for small deployments.')
        if secret_blob is not None and any(name == '_restored_configuration' or name.startswith('_restored_configuration/') for name in entries):
            raise BackupError('Additional secrets would collide with restored configuration already present in the state.')
        metadata = {'format': FORMAT, 'version':1, 'producer':'AI Reels Studio v2.1',
                    'created_at':datetime.now(timezone.utc).isoformat(),
                    'database':{'backend':'sqlite','path':'accounts.sqlite'},
                    'directories':sorted(name for name, (kind, _) in entries.items() if kind == 'directory'),
                    'files':[], 'secrets':None}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_STORED, allowZip64=False) as archive:
            for relative, (kind, info) in sorted(entries.items()):
                if kind != 'file':
                    continue
                with archive.open(_zip_info('state/'+relative), 'w') as destination:
                    digest = _copy_source(root_fd, relative, info, destination)
                metadata['files'].append({'path':relative, 'size':info[4], 'sha256':digest})
            if secret_blob is not None:
                archive.writestr(_zip_info(SECRETS_ENTRY), secret_blob)
                metadata['secrets'] = {'path':SECRETS_ENTRY,'size':len(secret_blob),'sha256':hashlib.sha256(secret_blob).hexdigest()}
            encoded = json.dumps(metadata, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
            if len(encoded) > MAX_MANIFEST_BYTES:
                raise BackupError('The file inventory is too large for this backup format.')
            archive.writestr(_zip_info('MANIFEST.json'), encoded)
        plain = buffer.getvalue()
        if len(plain) > limit:
            raise BackupError('Archive exceeds the supported buffered size limit.')
        with zipfile.ZipFile(io.BytesIO(plain)) as archive:
            _, names, _ = _manifest(archive, max_bytes, max_files)
            database_check = _sqlite_check(archive, names)
        if _identity(os.stat(state, follow_symlinks=False)) != root_identity or _scan(root_fd, max_files) != entries:
            raise BackupError('State changed while it was being backed up. Stop every process and retry.')
        for record in metadata['files']:
            if _copy_source(root_fd, record['path'], entries[record['path']][1]) != record['sha256']:
                raise BackupError('Source bytes changed during backup; no archive was created.')
        encrypted = MAGIC + cipher.encrypt(plain)
        temporary_fd, temporary_name = tempfile.mkstemp(prefix='.studio-backup-', dir=output.parent)
        temporary = Path(temporary_name)
        try:
            os.fchmod(temporary_fd, 0o600)
            with os.fdopen(temporary_fd, 'wb') as destination:
                destination.write(encrypted); destination.flush(); os.fsync(destination.fileno())
            # link() is a no-clobber atomic publication on the same filesystem.
            os.link(temporary, output, follow_symlinks=False)
            _sync_directory(output.parent)
        except FileExistsError:
            raise BackupError('Backup output appeared during creation; it was not overwritten.') from None
        finally:
            temporary.unlink(missing_ok=True)
        return {'ok':True, 'operation':'backup', 'backend':'sqlite', 'encrypted':True,
                'files':len(metadata['files']), 'directories':len(metadata['directories']), 'state_bytes':total,
                'archive_bytes':len(encrypted), 'archive_sha256':hashlib.sha256(encrypted).hexdigest(),
                'created_at':metadata['created_at'], 'secrets_included':secret_blob is not None,
                'source_files_unchanged':True, 'sqlite':database_check,
                'consistency':'operator-confirmed stopped application; before/after file identity and SHA-256 checks'}
    except (OSError, zipfile.BadZipFile, UnicodeError) as error:
        raise BackupError('Backup could not complete safely; check paths, permissions and available disk space.') from None
    finally:
        os.close(root_fd)


def verify_backup(archive_path, *, key=None, key_file=None,
                  max_bytes=DEFAULT_MAX_BYTES, max_files=DEFAULT_MAX_FILES):
    plain, fingerprint = _load(archive_path, key, key_file, max_bytes, max_files)
    try:
        with zipfile.ZipFile(io.BytesIO(plain)) as archive:
            metadata, names, total = _manifest(archive, max_bytes, max_files)
            database_check = _sqlite_check(archive, names)
        return {'ok':True, 'operation':'verify', 'backend':'sqlite', 'encrypted':True,
                'files':len(metadata['files']), 'state_bytes':total, 'manifest_verified':True,
                'archive_sha256':fingerprint, 'created_at':metadata['created_at'],
                'secrets_included':metadata['secrets'] is not None, 'sqlite':database_check,
                'services_started':False, 'external_calls':False}
    except (OSError, zipfile.BadZipFile, UnicodeError) as error:
        raise BackupError('Encrypted backup could not be validated safely.') from None


def restore(archive_path, destination, *, confirm_stopped=False, key=None, key_file=None,
            max_bytes=DEFAULT_MAX_BYTES, max_files=DEFAULT_MAX_FILES):
    _stopped(confirm_stopped)
    destination = _path(destination, missing=True)
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise BackupError('Restore requires a new or empty directory; existing data is never merged or overwritten.')
    initial = _identity(destination.stat()) if destination.exists() else None
    archive_path = _path(archive_path)
    if archive_path.is_relative_to(destination):
        raise BackupError('Keep the encrypted archive outside the restore destination.')
    plain, fingerprint = _load(archive_path, key, key_file, max_bytes, max_files)
    stage = None
    try:
        with zipfile.ZipFile(io.BytesIO(plain)) as archive:
            metadata, names, total = _manifest(archive, max_bytes, max_files)
            database_check = _sqlite_check(archive, names)
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            _path(destination.parent)
            stage = Path(tempfile.mkdtemp(prefix='.studio-restore-', dir=destination.parent))
            os.chmod(stage, 0o700)
            for directory in sorted(metadata['directories'], key=lambda name:(name.count('/'),name)):
                (stage/directory).mkdir(mode=0o700)
                os.chmod(stage/directory, 0o700)
            for record in metadata['files'] + ([metadata['secrets']] if metadata['secrets'] is not None else []):
                is_secret = record is metadata['secrets']
                relative = RESTORED_SECRETS if is_secret else record['path']
                if is_secret:
                    (stage/'_restored_configuration').mkdir(mode=0o700)
                    os.chmod(stage/'_restored_configuration', 0o700)
                fd = os.open(stage/relative, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600)
                os.fchmod(fd, 0o600)
                member = SECRETS_ENTRY if is_secret else 'state/'+relative
                with os.fdopen(fd, 'wb') as target, archive.open(member) as source:
                    shutil.copyfileobj(source, target, length=1024*1024)
                    target.flush(); os.fsync(target.fileno())
            for directory in sorted((p for p in stage.rglob('*') if p.is_dir()), key=lambda p:len(p.parts), reverse=True):
                _sync_directory(directory)
            _sync_directory(stage)
        _path(destination, missing=True)
        if destination.exists():
            if initial is None or _identity(destination.stat()) != initial or any(destination.iterdir()):
                raise BackupError('Restore destination changed during validation; no existing data was replaced.')
        elif initial is not None:
            raise BackupError('Restore destination changed during validation; no existing data was replaced.')
        os.rename(stage, destination)
        stage = None
        _sync_directory(destination.parent)
        return {'ok':True, 'operation':'restore', 'backend':'sqlite',
                'files':len(metadata['files']), 'state_bytes':total, 'manifest_verified':True,
                'archive_sha256':fingerprint, 'created_at':metadata['created_at'],
                'secrets_restored':metadata['secrets'] is not None,
                'sqlite':database_check, 'services_started':False, 'external_calls':False,
                'destination_mode':'0700', 'file_modes':'0600'}
    except (OSError, zipfile.BadZipFile, UnicodeError):
        raise BackupError('Restore could not complete safely; the destination was not merged with existing files.') from None
    finally:
        if stage is not None:
            shutil.rmtree(stage, ignore_errors=True)
