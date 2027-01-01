"""Are the server's ports open? Run it on another computer than the server's, best at home, not on the server itself:
  python check_ports.py <the server's address> [port, if it is not 31500]
It needs no login and changes nothing. About fifteen seconds. Needs Python 3.9 or newer, nothing else."""
import ipaddress
import json
import select
import socket
import sys
import time

TRIES, EVERY = 8, 0.5                             # single UDP packets get lost on good lines too


def ask(ip, port, path):
    """a page of the server's own port"""
    with socket.create_connection((ip, port), 6) as s:
        s.settimeout(15)
        s.sendall(("GET %s HTTP/1.1\r\nHost: x\r\n\r\n" % path).encode())
        got = b""
        while part := s.recv(4096):
            got += part
            if len(got) > 1 << 16:
                break
    return got.partition(b"\r\n\r\n")[2].decode("utf-8", "replace").strip() if got.startswith(b"HTTP/1.1 200") else ""


def udp(ip, ports, word):
    """{port: packets that came back}, of TRIES"""
    back, packet = dict.fromkeys(ports, 0), b"HDOU\x04" + word
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setblocking(False)
        for _ in range(TRIES):
            for p in ports:
                try:
                    s.sendto(packet, (ip, p))
                except OSError:
                    pass
                time.sleep(0.002)
            end = time.monotonic() + EVERY
            while (left := end - time.monotonic()) > 0:
                if select.select([s], [], [], left)[0]:
                    try:
                        data, addr = s.recvfrom(2048)
                    except OSError:               # Windows says so when a port refuses
                        continue
                    if data == packet and addr[0] == ip and addr[1] in back:
                        back[addr[1]] += 1
    return back


def shad(ip, port, first):
    """does shadPS4's part answer there?"""
    try:
        with socket.create_connection((ip, port), 6) as s:
            s.settimeout(6)
            if not first:
                s.sendall(b"GET /v1/ HTTP/1.1\r\nHost: x\r\n\r\n")
            got = s.recv(64)
            return got[:1] == b"\x03" if first else got.startswith(b"HTTP/1.")
    except OSError:
        return False


def spans(ports):
    """31510 to 31573, 31580"""
    out = []
    for p in sorted(ports):
        if out and out[-1][1] == p - 1:
            out[-1][1] = p
        else:
            out.append([p, p])
    return ", ".join(str(a) if a == b else "%d to %d" % (a, b) for a, b in out)


def check(host, port=31500, say=print):
    """0 = all is well, 1 = something is closed, 2 = it could not be found out"""
    try:
        ip = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    except OSError:
        say("The name %s has no IPv4 address. Is it typed right?" % host)
        return 2
    try:
        place = ask(ip, port, "/hd/find").split(" ")
    except OSError:
        place = []
    if len(place) != 3 or place[0] != "HD1":
        say("CLOSED  TCP %d: the server does not answer. Is it running, does \"listen\" in its config.json say 0.0.0.0, and is the port open?" % port)
        return 1
    say("open    TCP %d: the game signs in" % port)
    bad = []
    if place[1] != ip:
        say("CHECK   The server sends games to %s, but you reached it at %s. If the first is not its address on the internet, put the right one into \"publicAddress\"." % (place[1], ip))
        if ipaddress.ip_address(place[1]).is_private and not ipaddress.ip_address(ip).is_private:
            bad.append("publicAddress")
    try:
        t = json.loads(ask(ip, port, "/hd/ports") or "{}")
    except (OSError, ValueError):
        t = {}
    if "wait" in t:
        say("The server was asked too often. Try again in a minute.")
        return 2
    if "word" not in t:
        say("This server is too old for the UDP check. Update it first.")
        return 2
    for p, what in zip(t["shadPS4"], ("shadPS4 signs in", "shadPS4's way into the game")):
        ok = shad(ip, p, p == t["shadPS4"][0])
        say("%s  TCP %d: %s" % ("open  " if ok else "CLOSED", p, what))
        if not ok:
            bad.append("%d/tcp" % p)
    back = udp(ip, [port] + t["relay"], bytes.fromhex(t["word"]))
    shut = [p for p in t["relay"] if not back[p]]
    say("%s  UDP %d: players who cannot reach each other directly%s" % (("open  ", port, "") if back[port] else ("CLOSED", port, ". Without it they get a network error")))
    if t["relay"]:
        say("%s  UDP %s: lobbies of three or four" % ("open  " if not shut else "CLOSED", spans(shut or t["relay"])))
    if t["taken"]:
        say("CHECK   UDP %s: another program on the server uses them" % spans(t["taken"]))
    if t["inUse"]:
        say("        UDP %s: in use by a lobby now, not checked" % spans(t["inUse"]))
    open_ = [p for p in back if back[p]]
    if open_:
        lost = 1 - sum(back[p] for p in open_) / TRIES / len(open_)
        if lost > 0.05:
            say("CHECK   %d of 100 packets were lost on the way. More than 5 make games stutter or break off." % round(lost * 100))
    if not open_:
        say("\nNo UDP came back at all. Try it once over another network, for example a phone's: your own may block UDP. If it is the same there, it is the server.")
    if not back[port]:
        bad.append("%d/udp" % port)
    if shut:
        bad.append("%d:%d/udp" % (min(t["relay"]), max(t["relay"])))
    if not bad:
        say("\nAll the ports are open.")
        return 0
    rules = [x for x in bad if "/" in x]
    if rules:
        say("\nOpen them in the firewall of the server AND in the one of its provider (its web page: firewall, security group or security list)."
            "\nOn a server with ufw, whoever runs it types:\n" + "\n".join("  sudo ufw allow " + x for x in rules) + "\nThen run this check again.")
    return 1


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or len(sys.argv) == 3 and not sys.argv[2].isdigit():
        sys.exit(__doc__)
    sys.exit(check(sys.argv[1], int(sys.argv[2]) if len(sys.argv) == 3 else 31500))
