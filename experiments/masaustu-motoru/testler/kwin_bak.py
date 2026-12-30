import os, subprocess, sys, time
from pathlib import Path
print(subprocess.run("ls /usr/bin/*wayland-info* /usr/lib/x86_64-linux-gnu/libwayland-client*; busctl --user introspect org.kde.KWin /org/kde/KWin/ScreenShot2 | head -20; busctl --user introspect org.kde.KWin /Scripting | grep method; busctl --user tree org.kde.KWin | head -40; busctl --user introspect org.kde.keyboard /Layouts | head", shell=True, capture_output=True, text=True).stdout)
import socket, struct
s=socket.socket(socket.AF_UNIX); s.connect(os.environ["XDG_RUNTIME_DIR"]+"/wayland-olc"); s.sendall(struct.pack("<IHHI",1,1,12,2)+struct.pack("<IHHI",1,0,12,3)); time.sleep(.3); b=s.recv(65536); i=0
while i<len(b):
    o,op,n=struct.unpack_from("<IHH",b,i)
    if o==2 and op==0: k,l=struct.unpack_from("<II",b,i+8); print(k,b[i+16:i+15+l].decode(),struct.unpack_from("<I",b,i+n-4)[0])
    i+=n
