"""Read the Pacman log delta under the held transaction lock."""
import os
import re
from pathlib import Path

from .native_alpm import trusted_system_path


LOG_PATH=Path('/var/log/pacman.log')


def checkpoint(path=LOG_PATH):
    trusted_system_path(str(path))
    stat=path.stat()
    return [stat.st_dev,stat.st_ino,stat.st_size]


def native_snapshot_id(start,path=LOG_PATH,*,configuration='root'):
    if checkpoint(path)[:2]!=start[:2]:
        return 0
    with path.open('rb') as stream:
        stream.seek(start[2])
        tail=stream.read(1_000_001)
    if len(tail)>1_000_000:
        return 0
    pattern=rb'(?m)\[ALPM-SCRIPTLET\] ==> '+re.escape(configuration.encode('ascii'))+rb': ([0-9]+)\s*$'
    matches=re.findall(pattern,tail)
    return int(matches[0]) if len(matches)==1 else 0


class TransactionLog:
    def __init__(self,path=LOG_PATH):
        self.path=path
        self.stream=None

    def __enter__(self):
        try:
            trusted_system_path(str(self.path))
            self.stream=self.path.open('rb')
            self.stream.seek(0,os.SEEK_END)
        except (OSError,ValueError):
            self.stream=None
        return self

    def __exit__(self,*_):
        if self.stream:
            self.stream.close()

    def read(self):
        result={'completed':False,'hook_failed':False,'reboot':False,'warnings':[]}
        if not self.stream:
            return result
        try:
            data=self.stream.read(4_000_001)
            if (len(data)>4_000_000
                    or os.stat(self.path).st_ino!=os.fstat(self.stream.fileno()).st_ino):
                return result
        except OSError:
            return result
        from .. import _native
        if _native.is_available():
            native_res=_native.parse_alpm_log(data)
            if native_res is not None:
                return native_res
        for row in data.decode(errors='replace').splitlines():
            _,_,line=row.partition('] ')
            if line=='[ALPM] transaction completed':
                result['completed']=True
            if line.startswith('[ALPM-SCRIPTLET] '):
                note=line.removeprefix('[ALPM-SCRIPTLET] ').strip()
                if re.search(r'\breboot (?:is )?(?:recommended|required)\b',note,re.I):
                    result['reboot']=True
                if re.search(r'^\s*(?:==>\s*)?(?:warning|uyarı):',note,re.I) and len(result['warnings'])<12:
                    result['warnings'].append(note[:400])
                if re.search(r'^\s*(?:==>\s*)?(?:error|hata):',note,re.I):
                    result['hook_failed']=True
                    if len(result['warnings'])<12:
                        result['warnings'].append(note[:400])
            elif re.search(r'\[ALPM\].* (?:failed|returned non-zero)\b',line,re.I):
                result['hook_failed']=True
                if len(result['warnings'])<12:
                    result['warnings'].append(line[:400])
        return result
