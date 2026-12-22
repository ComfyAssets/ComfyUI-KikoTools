"""The SHA-256 of a model file: from its sidecar, or computed in the background."""

import hashlib
import logging
import os
import queue
import threading
from typing import Callable, Dict, NamedTuple, Optional, Tuple, Union

from ..model_settings.logic import Sidecar, number_in
from ..model_settings.model_hashes import is_sha256, record_hash

logger = logging.getLogger(__name__)

CHUNK_BYTES = 8 * 1024 * 1024
# A request waits this long for the hash, so that a small file needs only one.
SHORT_WAIT = 0.3
# Civitai gives sizes in KB, and LoRA Manager stores them times 1024.
SIZE_TOLERANCE = 1024
EMPTY_FILE = hashlib.sha256(b"").hexdigest()

FileKey = Tuple[str, int, int]


class HashFailedError(Exception):
    """A file could not be hashed; the message is for the user."""


class Progress(NamedTuple):
    done: int
    total: int


def sidecar_hash(sidecar: Optional[Sidecar], path: str) -> Optional[str]:
    """The hash in a sidecar, when the sidecar still describes this file.

    A replaced model keeps the old sidecar. So the size has to match and the
    model may not be newer than the sidecar.
    """
    if sidecar is None or sidecar.model != path:
        return None
    sha256 = str(sidecar.data.get("sha256")).lower()
    size = number_in(sidecar.data.get("size"), 0, float("inf"))
    if not is_sha256(sha256) or sha256 == EMPTY_FILE or size is None:
        return None
    try:
        model, written = os.stat(path), os.stat(sidecar.path)
    except OSError:
        return None
    if abs(model.st_size - size) > SIZE_TOLERANCE:
        return None
    return sha256 if model.st_mtime_ns <= written.st_mtime_ns else None


def hash_file(path: str, on_progress: Callable[[int], None]) -> str:
    """Hash a file in chunks, and say after each how many bytes are done."""
    digest, done = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK_BYTES):
            digest.update(chunk)
            done += len(chunk)
            on_progress(done)
    return digest.hexdigest()


def _key(path: str, stat: os.stat_result) -> FileKey:
    return (path, stat.st_size, stat.st_mtime_ns)


class _Job:
    """One file that waits for its hash, is being read, or is finished."""

    def __init__(self, path: str, stat: os.stat_result) -> None:
        self.path = path
        self.stat = stat
        self.done = 0
        self.sha256 = ""
        self.error = ""
        self.finished = threading.Event()

    def _advance(self, done: int) -> None:
        self.done = done

    def run(self) -> None:
        try:
            sha256 = hash_file(self.path, self._advance)
            if _key(self.path, os.stat(self.path)) != _key(self.path, self.stat):
                self.error = "The model file changed while it was read. Try again."
            else:
                record_hash(self.path, self.stat, sha256, computed=True)
                self.sha256 = sha256
        except Exception:  # noqa: BLE001 - the one thread has to survive
            logger.exception("[KikoTools] Could not hash %s", self.path)
            self.error = "The model file could not be read."
        finally:
            self.finished.set()


class ModelHasher:
    """Hashes files one at a time, on a thread that starts with the first one."""

    def __init__(self) -> None:
        self._jobs: Dict[FileKey, _Job] = {}
        self._waiting: "queue.Queue[_Job]" = queue.Queue()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    def _work(self) -> None:
        while True:
            self._waiting.get().run()

    def _job(self, key: FileKey, stat: os.stat_result) -> _Job:
        with self._lock:
            job = self._jobs.get(key)
            if job is None:
                job = self._jobs[key] = _Job(key[0], stat)
                self._waiting.put(job)
            if self._thread is None:
                # A daemon, so that ComfyUI can stop while a large file is read.
                self._thread = threading.Thread(
                    target=self._work, name="kiko-model-hash", daemon=True
                )
                self._thread.start()
        return job

    def request(self, path: str) -> Union[str, Progress]:
        """The hash when it is ready, else how far it is. Starts it when needed.

        Raises:
            HashFailedError: If it failed. The next request starts it again.
        """
        real = os.path.realpath(path)
        try:
            stat = os.stat(real)
        except OSError:
            raise HashFailedError("The model file could not be read.") from None
        key = _key(real, stat)
        job = self._job(key, stat)
        if not job.finished.wait(SHORT_WAIT):
            return Progress(job.done, stat.st_size)
        with self._lock:
            self._jobs.pop(key, None)
        if job.error:
            raise HashFailedError(job.error)
        return job.sha256
