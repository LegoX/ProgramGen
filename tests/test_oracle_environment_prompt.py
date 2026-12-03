"""Generation guidance describes the original, unchanged oracle environment."""
import ast
from pathlib import Path
import pytest

from programgen.artifacts.reference_oracle import programgen_reference_client, programgen_reference_oracle
from programgen.agent.client import generate_tests_prompt
from programgen.config import load_create_config
from programgen.models import RepoRef


def test_prompt_matches_both_original_protocol_allowlists():
    for source in (programgen_reference_client(), programgen_reference_oracle()):
        tree = ast.parse(source)
        node = next(node for node in tree.body if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == '_ENV_ALLOWLIST'
                            for target in node.targets))
        assert ast.literal_eval(node.value) == {'LANG', 'LC_ALL'}


@pytest.mark.parametrize('template_kind', ['default', 'resource', 'compact-retry'])
def test_default_prompt_uses_original_active_test_contract(template_kind):
    root = Path(__file__).parents[1]
    config = load_create_config(repo='owner/repo', config_path=root/'configs/reverse.toml')
    assert config.tests.prompt_template is None
    assert config.tests.semantic_review is False
    template = ((root/'src/resources/prompts/programbench-agent-first-v1.txt').read_text()
                if template_kind == 'resource' else config.tests.prompt_template)
    prompt = generate_tests_prompt(RepoRef('owner', 'repo', 'url', 'main', 'a'*40),
        Path('/repo'), Path('/state/manifest.json'), min_tests=config.tests.min_agent_tests,
        prompt_template=template,
        previous_attempt_feedback='prompt is too long' if template_kind == 'compact-retry' else None)
    assert '200' in prompt
    assert 'semantically distinct effective tests' not in prompt
    assert '{min_tests}' not in prompt
    assert '{min_coverage_categories}' not in prompt
