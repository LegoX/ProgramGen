"""Certificate serialization stub for scheduler tests, never a quality fixture."""
from programgen.execution.state import atomic_write_json, sha256_file
from programgen.verification.artifacts import file_hashes, json_digest


def stub_certification(task, **kwargs):
    evidence = task / '.programgen-verification/certification'
    atomic_write_json(evidence / 'result.json', {'certified': True, 'scope': 'scheduler/serializer-fixture-only'})
    return {'certified': True, 'certificate_sha256': sha256_file(evidence / 'result.json'),
            'evidence_sha256': json_digest(file_hashes(evidence))}
