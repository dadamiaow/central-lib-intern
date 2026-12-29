"""Publish the standalone, offline workbench from its single source."""

from pathlib import Path

from mkdocs.plugins import event_priority
from mkdocs.structure.files import File


def on_files(files, config):
    source = Path(__file__).resolve().parents[1] / "design-demos" / "01-spacex-mission-control.html"
    files.append(File.generated(config, "assets/mission-control.html", abs_src_path=str(source)))


@event_priority(-100)
def on_post_build(config):
    """Material requests a classic script instead of JSON under file://."""
    index = Path(config.site_dir) / "search" / "search_index.json"
    if index.exists():
        index.with_suffix(".js").write_bytes(b"var __index = " + index.read_bytes() + b";\n")
