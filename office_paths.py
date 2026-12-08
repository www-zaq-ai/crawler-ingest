"""Office artifact validation, independent of conversion and vision providers."""
from pathlib import Path


def same_path(left, right):
    """Compare resolved names and, for existing files, hard-link identity.

    This is a preflight check, not protection against concurrent path mutation.
    """
    left, right = Path(left), Path(right)
    if left.resolve() == right.resolve():
        return True
    return left.exists() and right.exists() and left.samefile(right)


def validate_artifact_paths(sources, artifacts, *, images_dir=None):
    """Reject aliases before writes, including unsafe failure-report paths."""
    sources, artifacts = list(map(Path, sources)), list(map(Path, artifacts))
    for index, artifact in enumerate(artifacts):
        if any(same_path(artifact, other) for other in sources + artifacts[:index]):
            raise ValueError(f'Office artifact paths must differ from inputs and each other: {artifact}')
    if images_dir is not None:
        if any(same_path(images_dir, path) for path in sources + artifacts):
            raise ValueError('Office images directory must differ from input and artifact paths')
