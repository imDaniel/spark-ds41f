"""Supply the two missing trace builders for the optional parser replay sweep.

Use with pytest -p replay_inputs. No adapters, outcomes or parser classes are
replaced. Each builder verifies every trace against its real parser first.
"""
import functools
import json


def pytest_configure():
    from tests.parser.engine import trace_builder as traces
    from vllm.parser.ergo import ErgoParser
    from vllm.parser.qwen4 import Qwen4Parser
    from vllm.tokenizers.ergo import (
        FUNCTION_END, FUNCTION_START, REASONING_END, REASONING_START,
    )

    def build_ergo(scenario, validate=True):
        vocab = {REASONING_START: 50, REASONING_END: 51, FUNCTION_START: 60, FUNCTION_END: 61}
        segments = []
        if scenario.reasoning is not None:
            segments.append((scenario.reasoning, False))
        if scenario.content is not None or scenario.tool_calls is not None:
            segments.append((REASONING_END, True))
        if scenario.content is not None:
            segments.append((scenario.content, False))
        for call in scenario.tool_calls or ():
            payload = json.dumps({"name": call.name, "arguments": call.arguments}, ensure_ascii=False)
            segments.extend([(FUNCTION_START, True), (payload, False), (FUNCTION_END, True)])
        sample = traces._make_sample(
            sample_id=f"ergo-{scenario.id}",
            description=scenario.description,
            vocab=vocab,
            segments=segments,
            expected_reasoning=scenario.reasoning or "",
            expected_content=scenario.content,
            expected_tool_calls=traces._expected_tc(scenario),
            tools=traces._expected_tools(scenario),
        )
        if validate:
            traces._validate_sample(sample, ErgoParser)
        return sample

    traces._BUILDERS.setdefault("ergo", build_ergo)
    traces._BUILDERS.setdefault(
        "qwen4", functools.partial(traces._build_qwen3, name="qwen4", parser_cls=Qwen4Parser)
    )
