"""Tests for the build requirements in pyproject.toml"""

import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


def load_pyproject():
    with PYPROJECT.open("rb") as f:
        return tomllib.load(f)


class TestBuildRequires:
    def test_setuptools_floor_covers_the_license_metadata(self):
        from packaging.requirements import Requirement
        from packaging.version import Version

        pyproject = load_pyproject()
        project = pyproject["project"]
        build_requires = pyproject["build-system"]["requires"]

        # `license = "MIT"` and `license-files` are PEP 639 metadata, which
        # setuptools only reads from 77.0.0, so the build requirement must
        # not let an older setuptools through.
        assert isinstance(project["license"], str)
        assert project["license-files"]
        requirements = [Requirement(r) for r in build_requires]
        (setuptools,) = [r for r in requirements if r.name == "setuptools"]
        lower_bounds = [
            Version(specifier.version)
            for specifier in setuptools.specifier
            if specifier.operator in (">=", ">", "==", "~=")
        ]
        assert lower_bounds
        assert min(lower_bounds) >= Version("77")
