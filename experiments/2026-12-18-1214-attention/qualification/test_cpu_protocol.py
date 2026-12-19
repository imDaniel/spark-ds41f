"""Small 1214 engine contracts that need no tokenizer download or serving extras."""
import json
import os
from pathlib import Path
import runpy

import pytest


@pytest.fixture(scope="module")
def encoder():
    # Load the pure renderer without importing the Transformers registry.
    root = Path(os.environ["STEERING_VLLM_SOURCE"])
    return runpy.run_path(str(root / "vllm/tokenizers/deepseek_v41_encoding.py"))


@pytest.mark.parametrize("depth", [0, 1, 2])
def test_dsml_preserves_argument_types(encoder, depth):
    args = {"code": "001", "qty": 1, "flag": True, "json": '{"v":false}', "none": None}
    for _ in range(depth):
        args = json.dumps(args)
    text = encoder["encode_arguments_to_dsml"]({"arguments": args})
    assert 'name="code" string="true">001</' in text
    assert 'name="qty" string="false">1</' in text
    assert 'name="flag" string="false">true</' in text
    assert 'name="json" string="true">{"v":false}</' in text
    assert 'name="none" string="false">null</' in text


def test_image_spelling_in_distinct_keys_keeps_both_values(encoder):
    marker, literal = encoder["IMAGE_PLACEHOLDER"], encoder["IMAGE_PLACEHOLDER_TEXT"]
    obj = {marker: "first", literal: "second", "nested": {marker: 7, literal: 11}}
    text = encoder["encode_arguments_to_dsml"]({"arguments": obj})
    assert marker not in text
    assert text.count(f'name="{literal}"') == 2
    assert ">first</" in text and ">second</" in text
    assert text.count(literal) == 4 and "7" in text and "11" in text


def test_shuffled_tools_keep_request_identity(encoder):
    calls = {"role": "assistant", "tool_calls": [{"id": "a"}, {"id": "b"}]}
    a, b = ({"role": "tool", "tool_call_id": tag, "content": tag} for tag in "ab")
    user = {"role": "user", "content": "next"}
    messages = [calls, b, user, a]
    assert encoder["order_tool_results"](messages) == [calls, a, user, b]
    assert messages == [calls, b, user, a]


@pytest.mark.parametrize("salt", [None, "A", "z" * 128], ids=["absent", "short", "limit"])
def test_valid_caller_salt(salt):
    from vllm.utils.cache_salt import validate_cache_salt

    validate_cache_salt(salt)


@pytest.mark.parametrize("salt", ["", False, 1, "z" * 129, "a/b", "a@b", "a\\b", "a\x00b"],
                         ids=["empty", "bool", "int", "long", "slash", "at", "backslash", "nul"])
def test_invalid_caller_salt(salt):
    from vllm.exceptions import VLLMValidationError
    from vllm.utils.cache_salt import validate_cache_salt

    with pytest.raises(VLLMValidationError, match="cache_salt"):
        validate_cache_salt(salt)
