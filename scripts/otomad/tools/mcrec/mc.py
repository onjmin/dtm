"""McRec へ命令を送る。python mc.py 命令 [命令 ...]"""
import socket, sys
class MC:
    def __init__(s): s.k = socket.create_connection(("127.0.0.1", 25599), 5); s.k.settimeout(100); s.f = s.k.makefile("rw", encoding="utf-8", newline="\n")
    def __call__(s, *cmds):
        r = []
        for c in cmds: s.f.write(c + "\n"); s.f.flush(); r.append(s.f.readline().rstrip("\n"))
        return r[0] if len(r) == 1 else r
if __name__ == "__main__":
    m = MC()
    for c in sys.argv[1:]: print(m(c))
