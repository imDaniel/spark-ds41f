"""The 87 PR 60 encoder cases against installed 1214 imports and its real tokenizer."""

import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy

import pytest
from transformers import TokenizersBackend
from tests.tokenizers_ import test_1214_tool_roundtrip as roundtrip
from tests.tokenizers_ import test_deepseek_v41 as upstream
from vllm.tokenizers.deepseek_v41 import get_deepseek_v41_tokenizer

PKG = Path("/opt/spark-ds41f/candidate/spark_ds41")
SPEC = importlib.util.spec_from_file_location(
    "extensions", PKG / "tests/tokenizers_/test_deepseek_v41_extensions.py")
ext = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ext)
OLD = runpy.run_path("/repo/experiments/2026-11-28-1126-attention-fixes-rc2/tools/test_encoder_offline.py")
ORIGINAL = ext._request


def request_fixture(location, text):
    """Keep the seven additional nested-key locations from the 1126 repair."""
    user = {"role": "user", "content": "question"}
    if location in ("argument_key", "argument_nested_key", "argument_protocol_values",
                    "arguments_escaped_key", "arguments_double_escaped_key"):
        value = {text: "value"}
        if location == "argument_nested_key":
            value = {"q": {text: "value"}}
        elif location == "argument_protocol_values":
            value = {"type": text, "role": text}
        elif location == "arguments_escaped_key":
            value = json.dumps(value, ensure_ascii=True)
        elif location == "arguments_double_escaped_key":
            value = json.dumps(json.dumps(value, ensure_ascii=True))
        return [user, ext._lookup_call(value)], [ext.LOOKUP]
    if location in ("tool_schema_key", "tool_schema_protocol_values"):
        tool = copy.deepcopy(ext.LOOKUP)
        fields = ({text: {"type": "string"}} if location == "tool_schema_key" else
                  {key: {"type": "string", "description": text} for key in ("type", "role")})
        tool["function"]["parameters"]["properties"] = fields
        return [user], [tool]
    return ORIGINAL(location, text)


@pytest.fixture
def encoder(monkeypatch):
    # Use the actual modules. The old AST loader expects a removed tool_names.py.
    monkeypatch.setattr(ext, "_request", request_fixture)
    return vars(roundtrip), vars(ext)


@pytest.fixture(params=["byte_fixture", "checkpoint_tokenizer"])
def argument_tests(monkeypatch, request):
    if request.param == "checkpoint_tokenizer":
        source = Path(os.environ["STEERING_MODEL_IDENTITY"]) / "tokenizer.json"
        tok = get_deepseek_v41_tokenizer(TokenizersBackend(tokenizer_file=str(source)))
        monkeypatch.setattr(roundtrip, "byte_level_tokenizer", lambda: tok)
    return vars(roundtrip)


test_control_spellings = OLD["test_control_spellings"]
test_image_parts_and_literal_placeholder = OLD["test_image_parts_and_literal_placeholder"]
test_tool_argument_types = OLD["test_tool_argument_types"]
test_literal_image_preserves_json_argument_strings = OLD["test_literal_image_preserves_json_argument_strings"]
test_deep_tool_argument_json_keeps_renderer_depth = OLD["test_deep_tool_argument_json_keeps_renderer_depth"]
test_repeated_control_spellings_preserve_tool_call_identity = OLD["test_repeated_control_spellings_preserve_tool_call_identity"]


@pytest.mark.parametrize("name", [
    "test_requests_without_control_spellings_encode_the_prompt_unchanged",
    "test_control_spellings_truncate_like_encode",
    "test_text_form_keeps_control_spellings_verbatim",
    "test_sentinels_avoid_private_use_characters_in_the_request",
    "test_sentinels_avoid_private_use_characters_in_mapping_keys",
    "test_protocol_identifiers_remain_validated_when_controls_are_present",
])
def test_upstream_encoder_regressions(name):
    (vars(ext).get(name) or vars(roundtrip)[name])()


@pytest.mark.parametrize("case", [1, 2])
def test_reference_prompts(case):
    # The vLLM fixture with this function name now tests a different API default.
    # Pin the original PR 60 inputs and expected output bytes independently.
    expected = {
        1: ("73c6047f8abf112bd092ee30adf91295a93b132b2a09a9923de7becd60a1271d",
            "46524580a2cc04a3905d3cfb300db5429f7ff9695f440222835b72bc976a2bef"),
        2: ("fbe92d5d1494466727a9a7913c32dccdffc825202da8da0146995f86cf846ae0",
            "8b11991762ad86237b47cd8c323185b211cb342b5154c65f10e88e37f8f123d3"),
    }
    data = (upstream.FIXTURES / "deepseek_v4" / f"test_input_{case}.json").read_bytes()
    assert hashlib.sha256(data).hexdigest() == expected[case][0]
    payload = json.loads(data)
    messages = payload["messages"] if isinstance(payload, dict) else payload
    tools = payload.get("tools") if isinstance(payload, dict) else None
    closed = ext.render(messages, tools=tools, reasoning_effort=50)
    assert hashlib.sha256(closed.encode()).hexdigest() == expected[case][1]
    opened = ext.render(messages, tools=tools, reasoning_effort=50, add_generation_prompt=True)
    assert opened == closed + "<｜Assistant｜><think>"


def test_renderer_tokenization_entry():
    ext.test_renderer_tokenizes_so_control_spellings_stay_text()


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", '"plain"'])
def test_non_object_tool_arguments_keep_raw_string(raw):
    roundtrip.test_non_object_tool_arguments_keep_raw_string(raw)
