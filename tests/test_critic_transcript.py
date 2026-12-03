"""A real Go critic failure: incidental braces poisoned later valid replies."""
import json

from programgen.modes.forward.document_review import _extract_critic_json


def test_source_braces_do_not_invalidate_critic_issues():
    issue = {"id": "metadata", "message": "Clarify the MetaData return contract",
             "required_change": "Describe successful and failed decoding"}
    transcript = ('DecodeFile returns MetaData{}; an example is {"key": "value"}.\n'
                  + json.dumps({"issues": [issue], "sufficient": False}))
    result = _extract_critic_json(transcript)
    assert result is not None and result["sufficient"] is False
    assert result["issues"][0]["message"] == issue["message"]


def test_later_approval_cannot_erase_an_earlier_negative_review():
    result = _extract_critic_json('MetaData{}\n{"issues":["Missing semantics"],"sufficient":false}\n'
                                 '{"issues":[],"sufficient":true}')
    assert result["sufficient"] is False
    assert result["issues"][0]["message"] == "Missing semantics"


def test_malformed_critic_object_is_not_skipped_as_commentary():
    assert _extract_critic_json('{"issues":"invalid","sufficient":false}\n'
                                '{"issues":[],"sufficient":true}') is None
    assert _extract_critic_json('MetaData{} and {"example":1}') is None


def test_nonpython_profile_preserves_bounded_production_source_paths():
    from programgen.modes.forward.profiles import _components_from_agent
    from programgen.modes.forward.document_review import _capability_source_paths

    components = _components_from_agent([
        {"import_path": "toml.Decode", "name": "Decode", "source_file": path}
        for path in ["decode.go", "decode_test.go", "../secret.go", "/host/private.go", "tests/fixture.go"]
    ])
    assert _capability_source_paths(components) == ("decode.go",)
