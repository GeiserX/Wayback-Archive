"""Records today's behaviour, known gaps included. The fix for a gap changes its test."""

import inspect

import wayback_archive


def test_download_default_folder():
    assert inspect.signature(wayback_archive.download).parameters["output_dir"].default == "./output"
