"""SDK scopes and iterator cleanup remain on the owning asyncio task."""
import asyncio
import sys
from types import SimpleNamespace

import pytest

from programgen.agent.client import _next_agent_message, _run_claude_code_session
from programgen.models import AgentConfig


def test_next_message_and_close_use_the_same_task():
    async def scenario():
        owner = asyncio.current_task()
        seen = []
        async def messages():
            try:
                seen.append(asyncio.current_task())
                yield 'one'
                seen.append(asyncio.current_task())
                yield 'two'
            finally:
                seen.append(asyncio.current_task())
        iterator = messages()
        assert await _next_agent_message(iterator, 1) == 'one'
        assert await _next_agent_message(iterator, 1) == 'two'
        await iterator.aclose()
        assert seen == [owner, owner, owner]
    asyncio.run(scenario())


def test_private_controller_state_is_outside_tool_mounts_and_removed(tmp_path):
    from pathlib import Path
    from programgen.agent.client import _private_sdk_env
    with _private_sdk_env(tmp_path, AgentConfig(), (tmp_path,)) as env:
        home = Path(env['HOME'])
        assert home.is_dir() and not home.is_relative_to(tmp_path)
    assert not home.exists()


def test_health_check_has_no_tools_and_never_uses_candidate_cwd(monkeypatch, tmp_path):
    from pathlib import Path
    from programgen.agent.client import _check_claude_sdk_health
    seen = {}
    class Text:
        text = 'programgen-sdk-ok'
    class Client:
        def __init__(self, options):
            seen.update(options)
        async def __aenter__(self):
            return self
        async def __aexit__(self, *exc):
            pass
        async def query(self, prompt):
            pass
        async def receive_response(self):
            yield SimpleNamespace(content=[Text()])
    monkeypatch.setitem(sys.modules, 'claude_agent_sdk', SimpleNamespace(
        ClaudeAgentOptions=lambda **kwargs: kwargs, ClaudeSDKClient=Client, TextBlock=Text))
    report = asyncio.run(_check_claude_sdk_health(cwd=tmp_path,
        log_path=tmp_path / 'health.jsonl', config=AgentConfig()))
    assert report['passed']
    assert seen['tools'] == seen['allowed_tools'] == []
    assert not Path(seen['cwd']).is_relative_to(tmp_path)
    assert not Path(seen['cwd']).exists()


@pytest.mark.parametrize('fail', [False, True])
def test_client_closes_after_terminal_result_or_stream_failure(monkeypatch, tmp_path, fail):
    monkeypatch.setattr('programgen.agent.client._isolated_sdk_tools', lambda *args: ({}, []))
    events = []
    class ResultMessage:
        content = []
        result = 'done'
        is_error = False
        subtype = 'success'
    class Client:
        def __init__(self, **kwargs):
            pass
        async def __aenter__(self):
            self.owner = asyncio.current_task()
            events.append('enter')
            return self
        async def query(self, prompt):
            assert asyncio.current_task() is self.owner
            events.append('query')
        async def receive_response(self):
            assert asyncio.current_task() is self.owner
            if fail:
                raise RuntimeError('stream failed')
            yield ResultMessage()
            raise AssertionError('do not consume messages beyond the terminal result')
        async def __aexit__(self, *exc):
            assert asyncio.current_task() is self.owner
            events.append('close')
    monkeypatch.setitem(sys.modules, 'claude_agent_sdk', SimpleNamespace(
        ClaudeAgentOptions=lambda **kwargs: kwargs, ClaudeSDKClient=Client, TextBlock=type('TextBlock', (), {})))
    coroutine = _run_claude_code_session(prompt='probe', cwd=tmp_path, log_path=tmp_path/'agent.jsonl',
        config=AgentConfig(model='claude-sonnet-4-6'), manifest_path=None, initial_mtime=None, min_tests=None)
    if fail:
        with pytest.raises(RuntimeError, match='stream failed'):
            asyncio.run(coroutine)
    else:
        assert asyncio.run(coroutine).success
    assert events == ['enter', 'query', 'close']


def test_idle_timeout_closes_the_iterator_on_its_owner():
    async def scenario():
        owner = asyncio.current_task()
        closed = []
        async def messages():
            try:
                await asyncio.sleep(60)
                yield 'unreachable'
            finally:
                closed.append(asyncio.current_task())
        iterator = messages()
        with pytest.raises(TimeoutError, match='produced no message'):
            await _next_agent_message(iterator, .01)
        await iterator.aclose()
        assert closed == [owner]
    asyncio.run(scenario())
