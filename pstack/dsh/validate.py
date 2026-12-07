#!/usr/bin/env python3
"""Validate generated bundles with the same YAML data model DSH consumes."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent


def validate():
    source = ROOT.parent / 'skills'
    target = ROOT / 'skills'
    expected = {p.parent.name for p in source.glob('*/SKILL.md')}
    actual = {p.parent.name for p in target.glob('*/SKILL.md')}
    assert len(expected) == 34 and actual == expected, (expected - actual, actual - expected)
    explicit = 0
    links = 0
    for name in sorted(actual):
        bundle = target / name
        text = (bundle / 'SKILL.md').read_text()
        metadata = yaml.safe_load(text.split('---', 2)[1])
        assert metadata['name'] == name
        assert re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name)
        assert isinstance(metadata['description'], str) and metadata['description'].strip()
        policy = source / name / 'agents/openai.yaml'
        disabled = policy.exists() and yaml.safe_load(policy.read_text())['policy']['allow_implicit_invocation'] is False
        assert metadata.get('disable-model-invocation', False) == disabled, name
        explicit += disabled
        assert (bundle / 'LICENSE').read_bytes() == (source / name / 'LICENSE').read_bytes()
        assert not (bundle / 'agents/openai.yaml').exists()
        for path in bundle.rglob('*.md'):
            body = path.read_text()
            assert not re.search(r'orca-runtime\.md|`orca (?:agent|bot)|~/\.config/orca', body, re.I), path
            for link in re.findall(r'\[[^\]]*\]\(([^)]+)\)', body):
                if '://' in link or link.startswith('#') or '<' in link:
                    continue
                destination = path.parent / link.split('#', 1)[0]
                assert destination.exists(), (path, link)
                links += 1
    print(f'Validated {len(actual)} bundles, {explicit} explicit-only policies, {links} local links; licenses intact.')


if __name__ == '__main__':
    validate()
