"""MkDocs build hooks for offline file:// search support."""

from pathlib import Path

from mkdocs.plugins import event_priority
@event_priority(-100)
def on_post_build(config):
    """Material requests a classic script instead of JSON under file://."""
    index = Path(config.site_dir) / "search" / "search_index.json"
    if index.exists():
        index.with_suffix(".js").write_bytes(b"var __index = " + index.read_bytes() + b";\n")
