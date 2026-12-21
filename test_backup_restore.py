"""Actual encrypted SQLite/media recovery, plus unsafe/changed input rejection."""
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from cryptography.fernet import Fernet
import backup_restore as b


class BackupRestoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        self.folder=Path(self.temporary.name)
        self.state=self.folder/'state';self.state.mkdir(mode=0o700)
        self.archive=self.folder/'snapshot.rsbackup'
        self.key=Fernet.generate_key()
        self.key_file=self.folder/'backup.key';self.key_file.write_bytes(self.key);self.key_file.chmod(0o600)
        self.environment=patch.dict(os.environ,{'DATABASE_URL':'','BACKUP_KEY':''})
        self.environment.start()
        connection=sqlite3.connect(self.state/'accounts.sqlite')
        connection.executescript('''CREATE TABLE users(id TEXT PRIMARY KEY,email TEXT,salt TEXT,password TEXT);
        CREATE TABLE sessions(token TEXT PRIMARY KEY,uid TEXT REFERENCES users(id),expires INTEGER);
        CREATE TABLE billing_accounts(uid TEXT PRIMARY KEY,balance INTEGER,held INTEGER);
        INSERT INTO users VALUES('owner','private@example.test','private-salt','private-password-hash');
        INSERT INTO sessions VALUES('private-session-hash','owner',2000000000);
        INSERT INTO billing_accounts VALUES('owner',30,1);''')
        connection.commit();connection.close()
        (self.state/'owner/projects/project').mkdir(parents=True)
        (self.state/'owner/projects/project/video.mp4').write_bytes(b'private-video-frame-data\x00\xff'*5000)
        (self.state/'owner/projects/project/captions.srt').write_text('1\n00:00:00,000 --> 00:00:01,000\nPrivate caption.\n')
        (self.state/'owner/projects/project/project.json').write_text('{"status":"ready","title":"Private project"}')
        (self.state/'empty').mkdir()
        (self.state/'mail-secret.key').write_bytes(Fernet.generate_key())
        (self.state/'mail-secret.key').chmod(0o600)

    def tearDown(self):
        self.environment.stop();self.temporary.cleanup()

    def snapshots(self,root):
        return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}

    def create(self,**kw):
        return b.backup(self.state,self.archive,key=self.key,confirm_stopped=True,**kw)

    def rewrite(self,alter,name='modified.rsbackup'):
        plain=Fernet(self.key).decrypt(self.archive.read_bytes()[len(b.MAGIC):])
        with zipfile.ZipFile(io.BytesIO(plain)) as z:
            records=[(item,z.read(item)) for item in z.infolist()]
        records=alter(records)
        buffer=io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore',UserWarning)
            with zipfile.ZipFile(buffer,'w') as z:
                for info,data in records:z.writestr(info,data)
        result=self.folder/name
        result.write_bytes(b.MAGIC+Fernet(self.key).encrypt(buffer.getvalue()))
        return result

    def test_encrypted_roundtrip_preserves_database_media_keys_and_secrets(self):
        before=self.snapshots(self.state)
        secret_file=self.folder/'deployment-secrets.json'
        secrets={'STUDIO_SECRET_KEY':Fernet.generate_key().decode(),'SMTP_PASSWORD':'not-for-logs','PUBLIC_ORIGIN':'https://studio.example.test'}
        secret_file.write_text(json.dumps(secrets));secret_file.chmod(0o600)
        report=self.create(secrets_file=secret_file)
        self.assertTrue(report['source_files_unchanged'])
        self.assertEqual(self.snapshots(self.state),before)
        self.assertEqual(stat.S_IMODE(self.archive.stat().st_mode),0o600)
        for value in (b'private@example.test',b'private-session-hash',b'not-for-logs',b'private-video-frame-data'):
            self.assertNotIn(value,self.archive.read_bytes())
        verified=b.verify_backup(self.archive,key=self.key)
        self.assertTrue(verified['manifest_verified'])
        self.assertEqual(verified['sqlite']['integrity'],'ok')
        target=self.folder/'recovered'
        restored=b.restore(self.archive,target,key=self.key,confirm_stopped=True)
        self.assertTrue(restored['manifest_verified']);self.assertFalse(restored['services_started']);self.assertFalse(restored['external_calls'])
        actual=self.snapshots(target)
        self.assertEqual({k:actual[k] for k in before},before)
        self.assertEqual(json.loads((target/b.RESTORED_SECRETS).read_text()),secrets)
        self.assertTrue((target/'empty').is_dir())
        self.assertEqual(stat.S_IMODE(target.stat().st_mode),0o700)
        self.assertTrue(all(stat.S_IMODE(p.stat().st_mode)==0o600 for p in target.rglob('*') if p.is_file()))
        conn=sqlite3.connect(target/'accounts.sqlite')
        try:
            self.assertEqual(conn.execute('SELECT email FROM users').fetchone(),('private@example.test',))
            self.assertEqual(conn.execute('SELECT balance,held FROM billing_accounts').fetchone(),(30,1))
        finally:conn.close()
        self.assertNotIn('not-for-logs',json.dumps(report)+json.dumps(restored))

    def test_wrong_key_tampered_archive_and_missing_key_do_not_restore(self):
        self.create();target=self.folder/'recovered'
        for key in (Fernet.generate_key(),b'bad'):
            with self.subTest(key_valid=len(key)==44),self.assertRaises(b.BackupError):
                b.restore(self.archive,target,key=key,confirm_stopped=True)
            self.assertFalse(target.exists())
        damaged=self.folder/'damaged.rsbackup';data=bytearray(self.archive.read_bytes());data[-12]^=1;damaged.write_bytes(data)
        with self.assertRaises(b.BackupError):b.restore(damaged,target,key=self.key,confirm_stopped=True)
        self.assertFalse(target.exists())
        with self.assertRaises(b.BackupError):b.verify_backup(self.archive)
        self.assertFalse(target.exists())

    def test_acknowledgment_output_and_key_permissions_are_required(self):
        with self.assertRaises(b.BackupError):b.backup(self.state,self.archive,key=self.key)
        self.assertFalse(self.archive.exists())
        with self.assertRaises(b.BackupError):b.backup(self.state,self.state/'self.rsbackup',key=self.key,confirm_stopped=True)
        self.key_file.chmod(0o644)
        with self.assertRaises(b.BackupError):b.backup(self.state,self.archive,key_file=self.key_file,confirm_stopped=True)
        self.key_file.chmod(0o600)
        with patch.dict(os.environ,{'BACKUP_KEY':self.key.decode()}),self.assertRaises(b.BackupError):
            b.backup(self.state,self.archive,key_file=self.key_file,confirm_stopped=True)
        self.archive.write_bytes(b'keep-existing')
        with self.assertRaises(b.BackupError):self.create()
        self.assertEqual(self.archive.read_bytes(),b'keep-existing')

    def test_source_symlinks_hardlinks_and_special_files_are_rejected(self):
        outside=self.folder/'outside';outside.write_bytes(b'outside-private-data')
        link=self.state/'link';link.symlink_to(outside)
        with self.assertRaises(b.BackupError):self.create()
        link.unlink();os.link(outside,link)
        with self.assertRaises(b.BackupError):self.create()
        link.unlink();os.mkfifo(link)
        with self.assertRaises(b.BackupError):self.create()
        link.unlink()
        directory=self.state/'linked-directory';directory.symlink_to(self.folder,target_is_directory=True)
        with self.assertRaises(b.BackupError):self.create()
        self.assertFalse(self.archive.exists());self.assertEqual(outside.read_bytes(),b'outside-private-data')

    def test_source_mutation_during_capture_is_detected(self):
        original=b._copy_source
        changed=False
        def copy(*args,**kwargs):
            nonlocal changed
            result=original(*args,**kwargs)
            if args[1].endswith('video.mp4') and args[3:] and not changed:
                changed=True;(self.state/args[1]).write_bytes(b'changed-by-another-process')
            return result
        with patch.object(b,'_copy_source',copy),self.assertRaises(b.BackupError):self.create()
        self.assertTrue(changed);self.assertFalse(self.archive.exists())

    def test_nonempty_destination_and_symlink_are_never_overwritten(self):
        self.create();target=self.folder/'recovered';target.mkdir();(target/'keep').write_bytes(b'preserve')
        with self.assertRaises(b.BackupError):b.restore(self.archive,target,key=self.key,confirm_stopped=True)
        self.assertEqual((target/'keep').read_bytes(),b'preserve')
        link=self.folder/'target-link';link.symlink_to(target,target_is_directory=True)
        with self.assertRaises(b.BackupError):b.restore(self.archive,link,key=self.key,confirm_stopped=True)
        empty=self.folder/'empty-target';empty.mkdir(mode=0o755)
        b.restore(self.archive,empty,key=self.key,confirm_stopped=True)
        self.assertEqual(stat.S_IMODE(empty.stat().st_mode),0o700)

    def test_destination_changed_during_validation_is_not_merged(self):
        self.create();target=self.folder/'recovered';original=b._manifest
        def checked(*args,**kwargs):
            result=original(*args,**kwargs);target.mkdir();(target/'keep').write_text('new data');return result
        with patch.object(b,'_manifest',checked),self.assertRaises(b.BackupError):
            b.restore(self.archive,target,key=self.key,confirm_stopped=True)
        self.assertEqual((target/'keep').read_text(),'new data')
        self.assertEqual(list(target.iterdir()),[target/'keep'])
        self.assertFalse(list(self.folder.glob('.studio-restore-*')))

    def test_manifest_checksum_traversal_and_unexpected_entries_are_rejected(self):
        self.create()
        def manifest_change(records,change):
            result=[]
            for info,data in records:
                if info.filename=='MANIFEST.json':
                    value=json.loads(data);change(value);data=json.dumps(value).encode()
                result.append((info,data))
            return result
        variants=[
            lambda records:manifest_change(records,lambda v:v['files'][0].update(sha256='0'*64)),
            lambda records:manifest_change(records,lambda v:v['files'][0].update(path='../outside')),
            lambda records:manifest_change(records,lambda v:v['files'][0].update(path='/absolute')),
            lambda records:manifest_change(records,lambda v:v['directories'].append('bad\\escape')),
            lambda records:records+[(b._zip_info('state/extra'),b'unlisted')],
            lambda records:records+[records[0]],
        ]
        for index,alter in enumerate(variants):
            with self.subTest(case=index):
                invalid=self.rewrite(alter,f'unsafe-{index}.rsbackup');target=self.folder/f'target-{index}'
                with self.assertRaises(b.BackupError):b.restore(invalid,target,key=self.key,confirm_stopped=True)
                self.assertFalse(target.exists())
        self.assertFalse((self.folder/'outside').exists())

    def test_symlink_archive_entry_and_compressed_bomb_are_rejected(self):
        self.create()
        for index,kind in enumerate(('link','compressed')):
            def alter(records):
                info,data=records[0]
                changed=zipfile.ZipInfo(info.filename)
                changed.create_system=3
                changed.external_attr=((stat.S_IFLNK|0o777) if kind=='link' else (stat.S_IFREG|0o600))<<16
                changed.compress_type=zipfile.ZIP_STORED if kind=='link' else zipfile.ZIP_DEFLATED
                return [(changed,data)]+records[1:]
            path=self.rewrite(alter,f'entry-{index}.rsbackup')
            with self.assertRaises(b.BackupError):b.verify_backup(path,key=self.key)

    def test_size_and_count_limits_and_postgres_guard(self):
        with self.assertRaises(b.BackupError):self.create(max_bytes=1024)
        with self.assertRaises(b.BackupError):self.create(max_files=2)
        with self.assertRaises(b.BackupError):self.create(max_bytes=b.HARD_MAX_BYTES+1)
        with patch.dict(os.environ,{'DATABASE_URL':'postgresql://operator:do-not-print@db.example/reels'}):
            with self.assertRaises(b.BackupError) as raised:self.create()
            self.assertNotIn('do-not-print',str(raised.exception))
        self.create()
        with self.assertRaises(b.BackupError):b.verify_backup(self.archive,key=self.key,max_bytes=1024)

    def test_sqlite_wal_committed_rows_and_source_sidecars_are_preserved(self):
        connection=sqlite3.connect(self.state/'accounts.sqlite')
        try:
            connection.execute('PRAGMA journal_mode=WAL');connection.execute('PRAGMA wal_autocheckpoint=0')
            connection.execute("INSERT INTO users VALUES('wal-user','wal@example.test','salt','hash')");connection.commit()
            self.assertTrue((self.state/'accounts.sqlite-wal').stat().st_size>0)
            before=self.snapshots(self.state);self.create();self.assertEqual(self.snapshots(self.state),before)
            target=self.folder/'recovered';b.restore(self.archive,target,key=self.key,confirm_stopped=True)
            self.assertEqual(self.snapshots(target),before)
            recovered=sqlite3.connect(target/'accounts.sqlite')
            try:self.assertEqual(recovered.execute("SELECT email FROM users WHERE id='wal-user'").fetchone(),('wal@example.test',))
            finally:recovered.close()
            self.assertEqual(self.snapshots(self.state),before)
        finally:connection.close()

    def test_invalid_sqlite_is_not_archived(self):
        (self.state/'accounts.sqlite').write_bytes(b'not a database')
        with self.assertRaises(b.BackupError):self.create()
        self.assertFalse(self.archive.exists())

    def test_cli_rehearsal_outputs_no_secret_values(self):
        command=[sys.executable,'scripts/backup_studio.py','--state',str(self.state),'--output',str(self.archive),'--key-file',str(self.key_file),'--confirm-stopped']
        first=subprocess.run(command,cwd=Path(__file__).parent,capture_output=True,text=True,timeout=20)
        self.assertEqual(first.returncode,0,first.stderr);self.assertTrue(json.loads(first.stdout)['encrypted'])
        verify=subprocess.run([sys.executable,'scripts/restore_studio.py','--archive',str(self.archive),'--key-file',str(self.key_file),'--verify-only'],cwd=Path(__file__).parent,capture_output=True,text=True,timeout=20)
        self.assertEqual(verify.returncode,0,verify.stderr);self.assertTrue(json.loads(verify.stdout)['manifest_verified'])
        target=self.folder/'cli-recovered'
        restore=subprocess.run([sys.executable,'scripts/restore_studio.py','--archive',str(self.archive),'--destination',str(target),'--key-file',str(self.key_file),'--confirm-stopped'],cwd=Path(__file__).parent,capture_output=True,text=True,timeout=20)
        self.assertEqual(restore.returncode,0,restore.stderr);self.assertEqual(self.snapshots(target),self.snapshots(self.state))
        combined=first.stdout+first.stderr+verify.stdout+verify.stderr+restore.stdout+restore.stderr
        self.assertNotIn(self.key.decode(),combined);self.assertNotIn('private@example.test',combined)

if __name__=='__main__':unittest.main()
