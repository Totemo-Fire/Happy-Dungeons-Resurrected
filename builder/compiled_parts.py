"""The C parts of the patch as machine code for the PS4. They lie ready-made in compiled.json, so nothing but Python is needed.
After a change in parts/ they have to be compiled anew: build_patches.py ... --compile=<bin folder of LLVM> (clang, ld.lld, llvm-objcopy, llvm-objdump).
part(name[, ending]): the path of a part;  files(name[, tag]): what build_c wants;  build_c(...): (machine code, {function: address})"""
import hashlib
import json
import os
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PARTS = os.path.join(HERE, "parts")
READY = os.path.join(HERE, "compiled.json")
LLVM = ""               # set by --compile
DEFINES = ()            # for every part
_ready = {}


def part(name, end=""):
    return os.path.join(PARTS, name + end)


def files(name, tag=""):
    return part(name, ".c"), part(name, tag + ".bin"), part(name, tag + ".json")


def ready():
    if not _ready and os.path.exists(READY):
        with open(READY, encoding="utf-8") as f:
            _ready.update(json.load(f))
    return _ready


def keep(key, value):
    ready()[key] = value
    with open(READY, "w", encoding="utf-8", newline="\n") as f:
        json.dump(dict(sorted(_ready.items())), f, indent=0)
        f.write("\n")


def build_c(src, name, _table, base, prefix, links, defines=()):
    """src: the .c file; name: tells the editions of a part apart; base: the address it runs at; prefix: of its functions; links: addresses in the game, as linker script lines"""
    defines = [*DEFINES, *defines]
    texts = []
    for f in [src, *sorted(part(n) for n in os.listdir(PARTS) if n.endswith(".h"))]:
        with open(f, encoding="utf-8") as x:
            texts.append(x.read())
    made_of = hashlib.sha256(repr((texts, base, prefix, links, defines)).encode()).hexdigest()
    key = "%s at %#x" % (os.path.basename(name)[:-4], base)
    if not LLVM:
        have = ready().get(key)
        if not have or have["made_of"] != made_of:
            raise SystemExit("%s has changed since it was compiled: run this again with --compile=<bin folder of LLVM>" % os.path.basename(src))
        return bytes.fromhex(have["code"]), dict(have["functions"])
    tool = lambda n, *a: subprocess.run([os.path.join(LLVM, n), *a], check=True, stdout=subprocess.PIPE).stdout.decode("latin-1")  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        obj, elf, ld, out = (os.path.join(tmp, n) for n in ("c.o", "c.elf", "c.ld", "c.bin"))
        with open(ld, "w") as f:
            f.write(links + "\nSECTIONS { . = %#x; .text : { *(.text*) *(.rodata*) } /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) *(.llvm_addrsig) } }\n" % base)
        tool("clang", "--target=x86_64-unknown-linux-gnu", "-march=btver2", "-Os", "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-fpie", "-fvisibility=hidden",
             "-fno-asynchronous-unwind-tables", "-fno-unwind-tables", "-fno-jump-tables", "-ffunction-sections", "-Wall", "-Wextra", "-Werror", "-I" + PARTS, *defines, "-c", src, "-o", obj)
        bad = [r for r in tool("llvm-objdump", "-r", obj).splitlines() if "R_X86_64_" in r and "PC32" not in r and "PLT32" not in r]
        assert not bad, "%s needs absolute addresses: %s" % (src, bad)
        sections = tool("llvm-objdump", "-h", obj)
        assert ".data" not in sections and ".bss" not in sections, "%s must not have writable globals" % src
        tool("ld.lld", "-T", ld, "--no-pie", "-e", "0", "-o", elf, obj)
        at = [int(r.split()[3], 16) for r in tool("llvm-objdump", "-h", elf).splitlines() if r.split()[1:2] == [".text"]]
        assert at == [base], "%s: the linker moved the code: begin at a multiple of its alignment" % src
        tool("llvm-objcopy", "-O", "binary", "-j", ".text", elf, out)
        with open(out, "rb") as f:
            code = f.read()
        rows = [r.split() for r in tool("llvm-objdump", "-t", elf).splitlines() if " F " in r]
    functions = {r[-1]: int(r[0], 16) for r in rows if r[-1].startswith(prefix)}
    keep(key, {"made_of": made_of, "code": code.hex(), "functions": functions})
    return code, functions
