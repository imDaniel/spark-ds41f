"""Run in the 1214 image with the corrected Muse module mounted read-only."""

import hashlib
from pathlib import Path
from unittest.mock import patch

from vllm.parser import muse
from vllm.parser.engine.events import EventType
from vllm.parser.engine.parser_engine_config import ParserState
from vllm.parser.engine.streaming_parser_engine import StreamingParserEngine


def test_loaded_muse_module():
    assert hashlib.sha256(Path(muse.__file__).read_bytes()).hexdigest() == (
        "3222c268dfce589360db73154c7ce04d0e01f5f1a2f10d54cad8361fe07f665d"
    )


def test_original_and_extended_callbacks():
    engine = muse.MuseStreamingParserEngine(muse.muse_config(), None)
    assert engine._emit_for_state("to=user", 1) == []
    engine._on_terminal("MSG", muse.MESSAGE, 1, ((0, len(muse.MESSAGE)),))
    events = engine._emit_for_state("answer", 2, token_id_spans=((0, 3),))
    assert [(e.type, e.value, e.token_count) for e in events] == [
        (EventType.TEXT_CHUNK, "answer", 2)
    ]
    engine._on_terminal("EOT", muse.EOT)


def test_delegate_keeps_token_origin_spans():
    engine = muse.MuseStreamingParserEngine(muse.muse_config(), None)
    spans = ((1, 3),)
    with patch.object(StreamingParserEngine, "_on_terminal", autospec=True, return_value=[]) as parent:
        engine._on_terminal("START", muse.START, 2, token_id_spans=spans)
        parent.assert_called_once_with(engine, "START", muse.START, 2, spans)
    engine.state = ParserState.TOOL_ARGS
    event, = engine._emit_for_state("abcd", 2, spans)
    assert event.type == EventType.ARG_VALUE_CHUNK
    assert event.value == "abcd" and event.token_id_spans == spans
