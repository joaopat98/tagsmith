import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('release_version', Path(__file__).parents[1] / 'scripts' / 'release_version.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


@pytest.mark.parametrize(('tags', 'head_tags', 'expected'), [
    ([], [], '0.1.0'),
    (['v0.1.0'], [], '0.1.1'),
    (['v0.1.9', 'v0.1.10'], [], '0.1.11'),
    (['v0.1.0', 'v1.0.0', 'v0.5.0'], [], '1.0.1'),
    (['v0.1.0', 'v0.1.1'], ['v0.1.0'], '0.1.0'),
    (['unrelated', 'v9.0.0-rc.1'], [], '0.1.0'),
])
def test_release_versions(tags, head_tags, expected):
    assert release.next_version(tags, head_tags) == expected
