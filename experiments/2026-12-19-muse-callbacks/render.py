"""Produce one checked Muse module without changing a qualified source tree."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
MODULE = Path("vllm/parser/muse.py")
ENGINE = Path("vllm/parser/engine/streaming_parser_engine.py")
ORIGINAL = "d93fdbc80e97cfae8cb10b55fe0ece2093452dbb14c904503254af1c19b9a40a"
CALLER = "8ff5dd126f045dc813f5ddf9b0a931f3ef7a94e93800d398bf8d042d29691d3a"
RESULT = "3222c268dfce589360db73154c7ce04d0e01f5f1a2f10d54cad8361fe07f665d"


def checked(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Unexpected {path.name}. Review the parser interface before reuse.")
    return data


def render(source):
    checked(source / ENGINE, CALLER)
    original = checked(source / MODULE, ORIGINAL)
    series = HERE / "vllm/series"
    if series.read_text().splitlines() != ["0500-muse-token-spans.patch"]:
        raise ValueError("Unexpected Muse patch series")
    change = series.parent / series.read_text().strip()
    with tempfile.TemporaryDirectory(prefix="muse-spans-") as work:
        target = Path(work) / MODULE
        target.parent.mkdir(parents=True)
        target.write_bytes(original)
        subprocess.run(
            ["git", "apply", "--no-index", "--whitespace=error", str(change)],
            cwd=work, check=True,
        )
        output = checked(target, RESULT)
    compile(output, str(MODULE), "exec")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Verified vLLM source directory")
    parser.add_argument("--output", type=Path, help="Write a new file for a read-only mount")
    args = parser.parse_args()
    result = render(args.source)
    if args.output:
        with args.output.open("xb") as stream:
            stream.write(result)
    print(f"Muse callback overlay verified {RESULT}")


if __name__ == "__main__":
    main()
