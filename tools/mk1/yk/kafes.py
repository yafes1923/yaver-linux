"""Motor sürecinin kafesi. Kurulduktan sonra süreç yalnız elindeki açık hatlardan okuyup yazabilir: program başlatamaz, iş parçacığı açamaz, yeni bağlantı (D-Bus, Wayland, ağ) kuramaz, dosya açamaz, dosya tanıtıcısı yollayamaz, başka sürece dokunamaz, çalıştırılabilir bellek ayıramaz.
İzin listesi: listede olmayan her çağrı EPERM alır. Kurulamazsa hata verir ve motor başlamaz."""
from __future__ import annotations

import ctypes
import platform
import struct

IZIN = (0, 1, 3, 5, 7, 8, 11, 12, 13, 14, 15, 19, 20, 23, 24, 25, 28, 35, 39, 44, 45, 48, 60, 96, 102, 104, 107, 108, 131, 186, 202, 204, 219, 228, 229, 230, 231, 270, 271, 273, 318, 334)
# read write close fstat poll lseek munmap brk sigaction sigprocmask sigreturn readv writev select sched_yield mremap madvise nanosleep getpid sendto recvfrom shutdown exit
# gettimeofday get*id sigaltstack gettid futex sched_getaffinity restart_syscall clock_* exit_group pselect6 ppoll set_robust_list getrandom rseq
BELLEK = (9, 10)  # mmap, mprotect: yalnız çalıştırılamayan bellek
AUDIT_ARCH_X86_64, EPERM = 0xC000003E, 1
OLDUR, GEC, HAYIR = 0x80000000, 0x7FFF0000, 0x00050000 | EPERM


class _Prog(ctypes.Structure):
    _fields_ = [("n", ctypes.c_ushort), ("p", ctypes.c_void_p)]


def kilitle() -> None:
    if platform.machine() != "x86_64":
        raise RuntimeError("kafes yalnız x86_64 için hazır")
    i = lambda k, jt, jf, v: struct.pack("HBBI", k, jt, jf, v)
    b = [i(0x20, 0, 0, 4), i(0x15, 1, 0, AUDIT_ARCH_X86_64), i(0x06, 0, 0, OLDUR), i(0x20, 0, 0, 0)]  # mimari, sonra çağrı no (x32 numaraları listede yok)
    for n in IZIN:
        b += [i(0x15, 0, 1, n), i(0x06, 0, 0, GEC)]
    for n in BELLEK:  # üçüncü değer (prot) içinde PROT_EXEC varsa hayır
        b += [i(0x15, 0, 4, n), i(0x20, 0, 0, 32), i(0x45, 0, 1, 4), i(0x06, 0, 0, HAYIR), i(0x06, 0, 0, GEC)]
    b.append(i(0x06, 0, 0, HAYIR))
    ham = b"".join(b)
    tampon = ctypes.create_string_buffer(ham, len(ham))
    c = ctypes.CDLL(None, use_errno=True)
    if c.prctl(38, 1, 0, 0, 0):  # yeni yetki kazanılamaz
        raise OSError(ctypes.get_errno(), "no_new_privs kurulamadı")
    if r := c.syscall(ctypes.c_long(317), ctypes.c_uint(1), ctypes.c_uint(1), ctypes.byref(_Prog(len(b), ctypes.cast(tampon, ctypes.c_void_p)))):  # bütün iş parçacıklarına
        raise OSError(ctypes.get_errno(), f"kafes kurulamadı ({r})")
