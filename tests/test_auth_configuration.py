"""Both transports apply the configured scheme to every credential source."""
import os
import pytest
from programgen.agent.client import _sdk_agent_env
from programgen.agent.direct import _headers
from programgen.models import AgentConfig


@pytest.mark.parametrize('scheme', ['x-api-key', 'bearer', 'none'])
@pytest.mark.parametrize('source', ['standard-key', 'standard-token', 'custom', 'literal'])
def test_sdk_and_messages_apply_same_scheme_to_selected_credential(tmp_path, monkeypatch, scheme, source):
    for name in ['ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CUSTOM_AGENT_KEY']:
        monkeypatch.delenv(name, raising=False)
    arguments = dict(auth_scheme=scheme, api_base_url='https://gateway.example/v1')
    if source == 'literal':
        arguments['api_key'] = 'literal-key'
        expected = 'literal-key'
    else:
        variable = {'standard-key': 'ANTHROPIC_API_KEY', 'standard-token': 'ANTHROPIC_AUTH_TOKEN',
                    'custom': 'CUSTOM_AGENT_KEY'}[source]
        expected = source + '-key'
        monkeypatch.setenv(variable, expected)
        if source == 'custom':
            arguments['auth_token_env'] = variable
    config = AgentConfig(**arguments)
    sdk = _sdk_agent_env(tmp_path, config)
    headers = _headers(config, dict(os.environ))
    if scheme == 'bearer':
        assert sdk['ANTHROPIC_AUTH_TOKEN'] == expected
        assert 'ANTHROPIC_API_KEY' not in sdk
        assert headers['Authorization'] == 'Bearer ' + expected
    elif scheme == 'x-api-key':
        assert sdk['ANTHROPIC_API_KEY'] == expected
        assert 'ANTHROPIC_AUTH_TOKEN' not in sdk
        assert headers['x-api-key'] == expected
    else:
        assert 'ANTHROPIC_API_KEY' not in sdk and 'ANTHROPIC_AUTH_TOKEN' not in sdk
        assert 'Authorization' not in headers and 'x-api-key' not in headers


@pytest.mark.parametrize("base", [
    "http://remote.example.invalid", "https://operator@remote.example.invalid",
    "https://remote.example.invalid/v1?private=value", "file:///tmp/service",
    "http://localhost.example.invalid", "https://remote.example.invalid:bad",
])
def test_both_transports_reject_private_or_insecure_urls(tmp_path, monkeypatch, base):
    from programgen.agent.direct import endpoint_url

    monkeypatch.setenv("ANTHROPIC_BASE_URL", base)
    with pytest.raises(ValueError, match="HTTPS") as failure:
        _sdk_agent_env(tmp_path, AgentConfig())
    assert base not in str(failure.value)
    with pytest.raises(ValueError, match="HTTPS"):
        endpoint_url(base)


@pytest.mark.parametrize("base", ["https://gateway.example.invalid", "http://localhost:8080",
                                  "http://127.0.0.1:8080", "http://[::1]:8080"])
def test_service_urls_retain_v1_routing(base):
    from programgen.agent.direct import endpoint_url
    assert endpoint_url(base + "/v1") == base + "/v1/messages"


def test_credentials_are_scoped_to_the_original_request(monkeypatch, tmp_path):
    import urllib.request
    from programgen.agent.direct import _request_messages_once
    from programgen.inventory.github import search_github
    from programgen.models import SearchConfig

    captured = []
    def capture(request, timeout):
        captured.append(request)
        raise RuntimeError("captured locally")

    monkeypatch.setattr(urllib.request, "urlopen", capture)
    monkeypatch.setenv("GITHUB_TOKEN", "test-only")
    config = SearchConfig(query="example", output=tmp_path / "results")
    with pytest.raises(RuntimeError, match="captured locally"):
        search_github(config)
    with pytest.raises(RuntimeError, match="captured locally"):
        _request_messages_once("https://gateway.invalid/v1/messages", {"X-Test-Key": "test-only"}, {}, 1)
    for request, header in zip(captured, ("Authorization", "X-test-key"), strict=True):
        assert request.get_header(header)
        assert header not in request.headers
