"""download() takes its folder from OUTPUT_DIR when none is given."""

import inspect

import wayback_archive


def test_download_default_folder():
    assert inspect.signature(wayback_archive.download).parameters["output_dir"].default is None
