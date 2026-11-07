"""Scan public release text, including decompressed build assets."""
import gzip
import ipaddress
import re
import struct
import zlib
from release_files import ROOT, public_files
IP = re.compile(r"(?<![\w.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![\w.])")
DOCS = [ipaddress.ip_network(value) for value in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
PATTERNS = [r"[A-Za-z]:[\\/](?:Users|AI)[\\/]", r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
            r"gh[pousr]_[A-Za-z0-9]{30,}", r"github_pat_[A-Za-z0-9_]{30,}", r"sk-(?:proj-)?[A-Za-z0-9_-]{32,}",
            r"(?:vmess|vless|trojan|ss|ssr)://[^\s\"\']+",
            r"/(?:home|Users)/[A-Za-z0-9_.-]+/",
            r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"]
def check():
    problems = []
    files = public_files()
    for path in files:
        data = path.read_bytes()
        if path.suffix == ".gz": data = gzip.decompress(data)
        if path.suffix == ".png":
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                problems.append(str(path.relative_to(ROOT)) + ": invalid PNG")
                continue
            offset = 8
            while offset < len(data):
                size = struct.unpack(">I", data[offset:offset + 4])[0]
                chunk = data[offset + 4:offset + 8]
                payload = data[offset + 8:offset + 8 + size]
                if chunk not in {b"IHDR", b"IDAT", b"IEND", b"sRGB", b"pHYs"}:
                    problems.append(str(path.relative_to(ROOT)) + ": unexpected PNG metadata")
                if offset + 12 + size > len(data) or zlib.crc32(chunk + payload) != struct.unpack(">I", data[offset + 8 + size:offset + 12 + size])[0]:
                    problems.append(str(path.relative_to(ROOT)) + ": invalid PNG chunk")
                    break
                offset += size + 12
            continue
        content = data.decode("utf-8")
        for match in IP.finditer(content):
            try: address = ipaddress.ip_address(match.group())
            except ValueError: continue
            if not (address.is_loopback or address.is_unspecified or any(address in net for net in DOCS)):
                problems.append(str(path.relative_to(ROOT)) + ": non-example IP")
        for pattern in PATTERNS:
            if re.search(pattern, content):
                problems.append(str(path.relative_to(ROOT)) + ": sensitive pattern")
    if problems: raise SystemExit("\n".join(problems))
    print("Privacy checks passed: " + str(len(files)) + " public files")
    return files
def check_git_inventory():
    """Check staged/tracked names as well as the archive list before publishing."""
    if not (ROOT / ".git").exists():
        return
    import subprocess
    result = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)
    tracked = set(result.stdout.decode("utf-8").split("\0")) - {""}
    allowed = {path.relative_to(ROOT).as_posix() for path in public_files()}
    extra = tracked - allowed
    if extra:
        raise SystemExit("Unreviewed tracked files: " + ", ".join(sorted(extra)))

if __name__ == "__main__":
    check()
    check_git_inventory()
