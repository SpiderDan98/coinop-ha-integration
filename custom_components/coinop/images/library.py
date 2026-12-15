"""Run images on disk and on their Run, kept in step.

Files live in `<files_path>/images/<run id>/<image id>.webp` (and `.tile.webp`).
A Run's file folder goes when the Run is deleted; files no Run refers
to are removed at startup.
"""

from collections.abc import Collection, Iterable
from pathlib import Path
import shutil

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.util import dt as dt_util
from homeassistant.util.ulid import ulid_now

from custom_components.coinop.models import ImageKind, Run, RunImage
from custom_components.coinop.run_book import RunBook, RunChange
from custom_components.coinop.store import files_path

from .encode import encode

VARIANTS = {"full": ".webp", "tile": ".tile.webp"}
# A Run has at most one of these; a new one replaces it.
SINGLE_KINDS = frozenset({ImageKind.THUMBNAIL, ImageKind.SNAPSHOT})
UPLOAD_LIMIT = 10
# Pillow's format name -> the media type the panel's file picker accepts.
UPLOAD_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
UPLOAD_FORMATS = frozenset(UPLOAD_TYPES)
MAX_FILE_BYTES = 20 * 1024 * 1024


def upload_rules() -> dict[str, object]:
    """What the panel tells the user and its file picker accepts."""
    return {
        "limit": UPLOAD_LIMIT,
        "types": list(UPLOAD_TYPES.values()),
        "max_bytes": MAX_FILE_BYTES,
    }


class UploadLimit(Exception):
    """The upload would take the Run past `UPLOAD_LIMIT` uploads."""


class ImageLibrary:
    def __init__(self, hass: HomeAssistant, book: RunBook) -> None:
        self._hass = hass
        self._book = book
        self._root = files_path(hass) / "images"
        self._closed = False

    def path(self, run: Run, image: RunImage, variant: str) -> Path:
        return self._root / run.id / f"{image.id}{VARIANTS[variant]}"

    async def async_add(
        self, run: Run, kind: ImageKind, data: bytes
    ) -> RunImage | None:
        """Store `data` as a new image of the Run; raises `InvalidImage`.

        None if the Run is gone or Coin-op unloaded while the image was stored.
        """
        image = RunImage(ulid_now(), kind, dt_util.utcnow())
        if not await self._async_write(run, [(image, data)]):
            return None
        replaced = [i for i in run.images if kind in SINGLE_KINDS and i.kind is kind]
        run.images = [i for i in run.images if i not in replaced] + [image]
        await self._book.async_correct(run)
        await self._hass.async_add_executor_job(self._delete, run, replaced)
        return image

    def upload_room(self, run: Run) -> int:
        """How many more photos the Run takes."""
        return UPLOAD_LIMIT - sum(i.kind is ImageKind.UPLOAD for i in run.images)

    async def async_upload(self, run: Run, files: list[bytes]) -> list[RunImage] | None:
        """Store uploaded photos, all or none; raises `InvalidImage` or `UploadLimit`.

        None if the Run is gone or Coin-op unloaded while they were stored.
        """
        if len(files) > self.upload_room(run):
            raise UploadLimit
        images = [
            RunImage(ulid_now(), ImageKind.UPLOAD, dt_util.utcnow()) for _ in files
        ]
        if not await self._async_write(
            run, list(zip(images, files, strict=True)), UPLOAD_FORMATS
        ):
            return None
        # Another upload may have finished while these were encoded.
        if len(images) > self.upload_room(run):
            await self._hass.async_add_executor_job(self._delete, run, images)
            raise UploadLimit
        run.images = [*run.images, *images]
        await self._book.async_correct(run)
        return images

    async def async_delete(self, run: Run, image: RunImage) -> None:
        """Delete one image; a picked Cover Image falls back to the rule."""
        run.images = [i for i in run.images if i.id != image.id]
        if run.cover_id == image.id:
            run.cover_id = None
        await self._book.async_correct(run)
        await self._hass.async_add_executor_job(self._delete, run, [image])

    async def _async_write(
        self,
        run: Run,
        images: list[tuple[RunImage, bytes]],
        formats: Collection[str] | None = None,
    ) -> bool:
        """Write the images' files; False (and nothing kept) if the Run is gone."""
        await self._hass.async_add_executor_job(self._write, run, images, formats)
        if self._closed or self._book.run(run.id) is not run:
            await self._hass.async_add_executor_job(
                self._delete, run, [image for image, _ in images]
            )
            return False
        return True

    @callback
    def async_close(self) -> None:
        """Stop changing Runs: the hub entry unloads and its RunBook with it."""
        self._closed = True

    @callback
    def async_follow_deletions(self) -> CALLBACK_TYPE:
        """Delete a Run's files once it leaves the RunBook."""

        @callback
        def on_change(change: RunChange, run: Run) -> None:
            if change is RunChange.DELETED:
                self._hass.async_add_executor_job(
                    shutil.rmtree, self._root / run.id, True
                )

        return self._book.async_listen(on_change)

    async def async_adopt(self, run: Run, others: list[Run]) -> None:
        """Copy the files of the `others`' images to the Run, which takes them over."""
        await self._hass.async_add_executor_job(
            self._copy, [self._root / other.id for other in others], self._root / run.id
        )

    async def async_remove_orphans(self) -> None:
        referenced = {
            run.id: {image.id for image in run.images} for run in self._book.runs()
        }
        await self._hass.async_add_executor_job(self._remove_orphans, referenced)

    def _write(
        self,
        run: Run,
        images: list[tuple[RunImage, bytes]],
        formats: Collection[str] | None,
    ) -> None:
        # All are encoded first, so one bad image leaves no files behind.
        encoded = [(image, encode(data, formats)) for image, data in images]
        folder = self._root / run.id
        folder.mkdir(parents=True, exist_ok=True)
        for image, (full, tile) in encoded:
            for variant, content in (("full", full), ("tile", tile)):
                self.path(run, image, variant).write_bytes(content)

    def _delete(self, run: Run, images: Iterable[RunImage]) -> None:
        for image in images:
            for variant in VARIANTS:
                self.path(run, image, variant).unlink(missing_ok=True)

    def _copy(self, folders: list[Path], target: Path) -> None:
        for folder in folders:
            if folder.is_dir():
                shutil.copytree(folder, target, dirs_exist_ok=True)

    def _remove_orphans(self, referenced: dict[str, set[str]]) -> None:
        if not self._root.is_dir():
            return
        for folder in self._root.iterdir():
            if not folder.is_dir() or folder.name not in referenced:
                _remove(folder)
                continue
            for file in folder.iterdir():
                if file.name.split(".", 1)[0] not in referenced[folder.name]:
                    _remove(file)


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)
