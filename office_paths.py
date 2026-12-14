"""Office artifact validation, independent of conversion and vision providers."""
from pathlib import Path
import unicodedata


def manifest_path(output_path):
    return Path(str(output_path) + '.images.json')


def portable_path_key(path):
    """Portable name identity; preserve original spelling in emitted paths."""
    return unicodedata.normalize('NFC', unicodedata.normalize('NFC', str(path)).casefold())


def _path_keys(path):
    """Resolved name and existing inode identity, collected once per path.

    This is a preflight check, not protection against concurrent path mutation.
    """
    path = Path(path)
    keys = {('path', portable_path_key(path.resolve()))}
    try:
        identity = path.stat()
    except FileNotFoundError:
        pass
    else:
        keys.add(('inode', identity.st_dev, identity.st_ino))
    return keys


def validate_artifact_paths(sources, artifacts, *, images_dir=None, system_prompt_file=None):
    """Reject aliases before writes, including unsafe failure-report paths."""
    protected = set()
    for source in sources:
        protected.update(_path_keys(source))
    if system_prompt_file is not None and str(system_prompt_file) != '-':
        protected.update(_path_keys(system_prompt_file))
    for artifact in artifacts:
        keys = _path_keys(artifact)
        if keys & protected:
            raise ValueError(f'Office artifact paths must differ from inputs and each other: {artifact}')
        protected.update(keys)
    if images_dir is not None and _path_keys(images_dir) & protected:
        raise ValueError('Office images directory must differ from input and artifact paths')
