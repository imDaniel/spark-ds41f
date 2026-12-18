"""Compare token IDs to DeepSeek 1214 and reject unexpected differences."""

import argparse
import copy
import hashlib
import importlib.util
import json
from pathlib import Path

from tokenizers import Tokenizer
from transformers import TokenizersBackend
from vllm.tokenizers.deepseek_v41 import get_deepseek_v41_tokenizer

ENCODER = "bd194ea0bb5f65f0ceb16d9c7264edcc78e7abfee39b3722d943813626c5487f"
TOKENIZER = "c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b"
MARKERS = ("<｜ref｜>", "<｜/ref｜>", "<｜box｜>", "<｜User｜>", "<think>",
           "</think>", "<｜end▁of▁sentence｜>", "工具说明")


def exchange(arguments):
    call = {"type": "function", "id": "c1",
            "function": {"name": "lookup", "arguments": arguments}}
    return [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
    ]


def cases():
    for marker in MARKERS:
        value = f"a {marker} b"
        yield "user", marker, [{"role": "user", "content": value}]
        yield "arguments", marker, exchange(json.dumps({"x": value}))
        yield "key", marker, exchange(json.dumps({value: 1}))
        yield "double", marker, exchange(json.dumps(json.dumps({"x": value})))
        yield "nested", marker, exchange(json.dumps({"type": {"role": [value]}}))
        history = exchange(json.dumps({"role": value}))
        history[1]["reasoning_content"] = "需要调用本地工具。"
        yield "with_reasoning", marker, history


def compare(encoder, tokenizer):
    for path, digest in ((encoder, ENCODER), (tokenizer, TOKENIZER)):
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unrecognized revision of {path.name}")
    spec = importlib.util.spec_from_file_location("reference1214", encoder)
    reference = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reference)
    original = TokenizersBackend(tokenizer_object=Tokenizer.from_file(str(tokenizer)))
    candidate = get_deepseek_v41_tokenizer(original)
    matched, missing = 0, set()
    for family, marker, messages in cases():
        for thinking in (False, True):
            rendered = reference.encode_messages(
                copy.deepcopy(messages), thinking_mode="thinking" if thinking else "chat"
            )
            expected = reference.tokenize_prompt(rendered, original)
            got = list(candidate.apply_chat_template(
                copy.deepcopy(messages), tokenize=True, thinking=thinking, add_generation_prompt=True
            ))
            if marker == "<｜ref｜>" and family in ("arguments", "key", "double"):
                tid = original.backend_tokenizer.token_to_id(marker)
                if got.count(tid) != 1 or expected.count(tid) != 1:
                    raise ValueError("Assistant tool argument lost its grounding ID")
            if got == expected:
                matched += 1
                continue
            pos = next((i for i, pair in enumerate(zip(expected, got))
                        if pair[0] != pair[1]), min(len(expected), len(got)))
            if (thinking and expected[pos:pos + 2] == [128821, 128822]
                    and expected[:pos] + expected[pos + 1:] == got):
                missing.add((family, marker))
            else:
                raise ValueError(f"Unexpected token difference in {family}, thinking={thinking}, offset={pos}")
    # 1214 omits the opening token of an empty reasoning block in completed
    # assistant tool turns. Match all other IDs, including the closing token.
    known = {(family, marker) for marker in MARKERS
             for family in ("arguments", "key", "double", "nested")}
    if matched != 64 or missing != known:
        raise ValueError("Recheck the completed-turn policy against the reference")
    print(f"Exact matches {matched}/96, known empty thought openers {len(missing)}, other differences 0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", required=True, type=Path)
    parser.add_argument("--tokenizer", required=True, type=Path)
    args = parser.parse_args()
    compare(args.encoder, args.tokenizer)
