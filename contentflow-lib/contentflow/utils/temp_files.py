"""Temporary files written by retrievers: a writable default location and clean-up after the run."""

import logging
import os
import tempfile
import uuid
from typing import List, Optional

logger = logging.getLogger("contentflow.utils.temp_files")


def default_temp_folder() -> str:
    """``<system temp dir>/contentflow`` (``/tmp/contentflow`` in the containers), writable by non-root users."""
    return os.path.join(tempfile.gettempdir(), "contentflow")


class TempFileTracker:
    """Writes uniquely named temporary files and deletes them on ``cleanup()``."""
    
    def __init__(self, folder: Optional[str] = None, cleanup_enabled: bool = True):
        self.folder = folder or default_temp_folder()
        self.cleanup_enabled = cleanup_enabled
        self._files: List[str] = []
    
    def write(self, name_hint: str, data: bytes) -> str:
        os.makedirs(self.folder, exist_ok=True)
        safe_name = (name_hint or "content").replace("/", "_").replace("\\", "_").lstrip(".") or "content"
        # A unique prefix keeps concurrent runs that process the same blob from overwriting each other
        path = os.path.join(self.folder, f"{uuid.uuid4().hex[:12]}_{safe_name}")
        with open(path, "wb") as handle:
            handle.write(data)
        self._files.append(path)
        return path
    
    def cleanup(self) -> int:
        """Delete the files written so far (when clean-up is enabled). Returns the number deleted."""
        if not self.cleanup_enabled:
            return 0
        deleted = 0
        while self._files:
            path = self._files.pop()
            try:
                os.remove(path)
                deleted += 1
            except FileNotFoundError:
                pass
            except OSError as e:
                logger.warning(f"Could not delete temporary file {path}: {e}")
        return deleted
