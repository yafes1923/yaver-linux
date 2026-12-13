"""Explicit system installation of the reviewed helper; never called by Yaver."""
import argparse
import os
from pathlib import Path
import stat
import hashlib
import io
import re
import tempfile
from zipfile import BadZipFile, ZipFile

HELPER=Path('/usr/lib/yaver-linux/management-helper')
POLICY=Path('/usr/share/polkit-1/actions/org.yaverlinux.paketler.policy')
LOCK=Path('/var/lib/pacman/db.lck')


def checked_file(path, expected, *, mode=None, limit=1_000_000):
    if not re.fullmatch(r'[0-9a-f]{64}',expected):
        raise ValueError('Geçersiz SHA-256 değeri.')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as source:
        info=os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>limit:
            raise ValueError('Kurulum kaynağı güvenli bir normal dosya değil.')
        if mode is not None and (info.st_uid!=0 or info.st_gid!=0 or
                                 stat.S_IMODE(info.st_mode)!=mode or info.st_nlink!=1):
            raise ValueError('Kurulu dosyanın sahipliği, izinleri veya bağlantısı doğrulanamadı.')
        data=source.read(limit+1)
    if len(data)>limit or hashlib.sha256(data).hexdigest()!=expected:
        raise ValueError('İncelenen kurulum dosyası değişti.')
    return data


def trusted_parents(path):
    for parent in path.parents:
        info=parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
            raise ValueError('Güvenilmeyen kurulum konumu.')


def write_payload(fd,data,mode):
    with os.fdopen(fd,'wb') as output:
        output.write(data)
        output.flush()
        os.fchown(output.fileno(),0,0)
        os.fchmod(output.fileno(),mode)
        os.fsync(output.fileno())


def upgrade_helper(artifact, candidate_digest, installed_digest, policy_digest):
    """Only replace an explicitly pinned, already installed helper."""
    trusted_parents(HELPER)
    trusted_parents(POLICY)
    candidate=checked_file(artifact,candidate_digest)
    try:
        with ZipFile(io.BytesIO(candidate)) as archive:
            if (not candidate.startswith(b'#!/usr/bin/python -I\n')
                    or archive.getinfo('protocol-version').file_size!=1
                    or archive.read('protocol-version')!=b'2'
                    or archive.getinfo('exit-status').file_size!=1
                    or archive.read('exit-status')!=b'1'):
                raise ValueError('Protokol 2 yardımcı arşivi doğrulanamadı.')
    except (BadZipFile,KeyError) as exc:
        raise ValueError('Protokol 2 yardımcı arşivi doğrulanamadı.') from exc
    original=checked_file(HELPER,installed_digest,mode=0o755)
    checked_file(POLICY,policy_digest,mode=0o644)
    if candidate_digest==installed_digest:
        raise ValueError('Yeni ve kurulu yardımcı aynı.')
    if os.path.lexists(LOCK):
        raise ValueError('Paket kilidi mevcut. Yardımcı yükseltilmedi.')
    directory=os.open(HELPER.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    stage=None
    try:
        backup=HELPER.with_name(f'{HELPER.name}.previous-{installed_digest[:16]}')
        try:
            fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        except FileExistsError:
            checked_file(backup,installed_digest,mode=0o600)
        else:
            write_payload(fd,original,0o600)
        os.fsync(directory)
        fd,name=tempfile.mkstemp(prefix='.management-helper-',dir=HELPER.parent)
        stage=Path(name)
        write_payload(fd,candidate,0o755)
        checked_file(stage,candidate_digest,mode=0o755)
        checked_file(HELPER,installed_digest,mode=0o755)
        checked_file(POLICY,policy_digest,mode=0o644)
        if os.path.lexists(LOCK):
            raise ValueError('Paket kilidi oluştu. Kurulu yardımcı korundu.')
        stage.replace(HELPER)
        os.fsync(directory)
        print(f'Kurulan yardımcı: {HELPER}\nÖnceki yardımcı: {backup}')
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)
        os.close(directory)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--artifact',type=Path,required=True)
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--policy-sha256',required=True)
    parser.add_argument('--upgrade-helper-from',metavar='SHA256')
    args=parser.parse_args()
    if os.geteuid()!=0:raise SystemExit('Kurulum sistem yöneticisi yetkisi gerektirir.')
    if args.upgrade_helper_from:
        try:
            upgrade_helper(args.artifact,args.sha256,args.upgrade_helper_from,args.policy_sha256)
        except (ValueError,OSError) as exc:
            raise SystemExit(str(exc)) from None
        return
    root=Path(__file__).resolve().parents[1]
    directory=Path('/usr/lib/yaver-linux')
    payloads=[]
    for source,target,mode,expected in (
        (args.artifact,directory/'management-helper',0o755,args.sha256),
        (root/'packaging/org.yaverlinux.paketler.policy',Path('/usr/share/polkit-1/actions/org.yaverlinux.paketler.policy'),0o644,args.policy_sha256)):
        data=source.read_bytes()
        if hashlib.sha256(data).hexdigest()!=expected:raise SystemExit('İncelenen kurulum dosyası değişti; kurulum durduruldu.')
        payloads.append((data,target,mode))
    directory.mkdir(mode=0o755,exist_ok=True)
    for path in (directory,*directory.parents):
        info=path.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:raise SystemExit('Güvenilmeyen kurulum konumu.')
    for data,target,mode in payloads:
        for parent in (target.parent,*target.parent.parents):
            info=parent.lstat()
            if stat.S_ISLNK(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:raise SystemExit('Güvenilmeyen kurulum konumu.')
        # Stage and replace atomically. An existing symlink is not followed.
        temporary=target.with_suffix(target.suffix+'.new')
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
        with os.fdopen(fd,'wb') as output:output.write(data);output.flush();os.fsync(output.fileno())
        os.chown(temporary,0,0);os.chmod(temporary,mode);temporary.replace(target)
        print(target)


if __name__=='__main__':main()
