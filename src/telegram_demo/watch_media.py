"""Private photo downloads with pinned directories and bounded writes."""
import asyncio
import os
from pathlib import Path
import stat

MAX_PHOTO_BYTES = 10 * 1024 * 1024


class PhotoTooLarge(ValueError):
    pass


class _PhotoFile:
    def __init__(self, stream):
        self.stream = stream

    def write(self, data):
        if self.stream.tell() + len(data) > MAX_PHOTO_BYTES:
            raise PhotoTooLarge()
        return self.stream.write(data)

    def __getattr__(self, name):
        return getattr(self.stream, name)


def _directory(path, media_root):
    # Walk even the root's ancestors without following symlinks. All newly
    # created directories are private; don't chmod pre-existing host ancestors.
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    current = Path(path.anchor)
    try:
        for part in path.parts[1:]:
            current /= part
            try:
                os.mkdir(part, mode=0o700, dir_fd=fd)
            except FileExistsError:
                pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            if current.is_relative_to(media_root):
                os.fchmod(fd, 0o700)
        return fd
    except BaseException:
        os.close(fd)
        raise


async def download_photo(client, message, media_root, watch_id):
    photo = message.photo
    sizes = [getattr(size, "size", 0) for size in getattr(photo, "sizes", [])]
    for size in getattr(photo, "sizes", []):
        sizes.extend(getattr(size, "sizes", []))
        sizes.append(len(getattr(size, "bytes", b"")))
    sizes.append(getattr(getattr(message, "file", None), "size", 0))
    if any(isinstance(size, (int, float)) and size > MAX_PHOTO_BYTES for size in sizes):
        raise PhotoTooLarge()
    root = Path(media_root).absolute()
    directory = root / "watch" / watch_id
    filename = f"{int(message.id)}.jpg"  # Telegram photos are JPEG; OCR inspects magic bytes.
    fd = _directory(directory, root)
    partial = filename + ".part"
    try:
        try:
            cached = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            cached = None
        if cached is not None:
            try:
                info = os.fstat(cached)
                if not stat.S_ISREG(info.st_mode):
                    raise OSError("invalid_photo_file")
                if info.st_size > MAX_PHOTO_BYTES:
                    raise PhotoTooLarge()
                if info.st_size:
                    os.fchmod(cached, 0o600)
                    return str(directory / filename)
            finally:
                os.close(cached)
        # The client gets a file handle opened without symlinks, rather than a
        # pathname it could reopen insecurely. A failed/partial download is never
        # reused. A completed photo is renamed atomically and reused on refetch.
        handle = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_NONBLOCK,
                         0o600, dir_fd=fd)
        with os.fdopen(handle, "wb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise OSError("invalid_photo_file")
            os.fchmod(stream.fileno(), 0o600)
            await asyncio.wait_for(client.download_media(message, file=_PhotoFile(stream)), timeout=60)
            stream.flush()
            size = os.fstat(stream.fileno()).st_size
            if size > MAX_PHOTO_BYTES:
                raise PhotoTooLarge()
            if size <= 0:
                raise OSError("empty_photo")
        os.replace(partial, filename, src_dir_fd=fd, dst_dir_fd=fd)
        return str(directory / filename)
    finally:
        try:
            try:
                os.unlink(partial, dir_fd=fd)
            except FileNotFoundError:
                pass
        finally:
            os.close(fd)
