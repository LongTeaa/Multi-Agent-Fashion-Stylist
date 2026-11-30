"""Export or import the private media that the database references.

The archive is driven by the database, not by listing buckets: it holds every
object referenced by a live ``media_assets`` row (originals, crops, thumbnails,
avatars, try-on renders, moodboards), each read and written through the
application's ObjectStorage adapter. Soft-deleted assets are skipped, as their
objects are already queued for deletion.

Archive layout (an uncompressed tar, streamed):
  index.json            one entry per object: bucket, object_key, user_id,
                        content_type, size_bytes, sha256, member
  objects/<n>           the object bytes

Export fails when a referenced object is missing, unless --allow-missing; the
missing objects are listed. Import verifies every SHA-256 before writing.

    python scripts/media_backup.py export > media.tar
    python scripts/media_backup.py import < media.tar
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import tarfile
from dataclasses import asdict, dataclass
from typing import BinaryIO

from sqlalchemy import Engine
from sqlmodel import Session, select

from app.core.database import get_engine
from app.core.dependencies import get_object_storage
from app.models.entities import MediaAsset
from app.repositories.object_storage import ObjectNotFoundError, ObjectStorage

INDEX_MEMBER = "index.json"
FORMAT_VERSION = 1


@dataclass(frozen=True)
class MediaEntry:
    bucket: str
    object_key: str
    user_id: str
    content_type: str
    size_bytes: int
    sha256: str
    member: str


@dataclass(frozen=True)
class ExportResult:
    exported: int
    missing: list[str]
    total_bytes: int


class BackupIntegrityError(RuntimeError):
    """The archive is incomplete or does not match its index."""


def _add_member(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = 0o600
    archive.addfile(info, io.BytesIO(data))


def export_media(
    engine: Engine, storage: ObjectStorage, output: BinaryIO, *, allow_missing: bool = False
) -> ExportResult:
    """Write an archive of all referenced media to ``output``."""
    with Session(engine) as session:
        assets = session.exec(
            select(MediaAsset)
            .where(MediaAsset.deleted_at.is_(None))
            .order_by(MediaAsset.bucket, MediaAsset.object_key)
        ).all()
        references = [(a.bucket, a.object_key, a.user_id, a.mime_type) for a in assets]

    entries: list[MediaEntry] = []
    missing: list[str] = []
    total = 0
    with tarfile.open(fileobj=output, mode="w|") as archive:
        for index, (bucket, key, user_id, content_type) in enumerate(references):
            try:
                data = storage.get_object(user_id=user_id, bucket=bucket, object_key=key)
            except ObjectNotFoundError:
                missing.append(f"{bucket}/{key}")
                continue
            member = f"objects/{index:06d}"
            _add_member(archive, member, data)
            entries.append(
                MediaEntry(
                    bucket=bucket,
                    object_key=key,
                    user_id=user_id,
                    content_type=content_type,
                    size_bytes=len(data),
                    sha256=hashlib.sha256(data).hexdigest(),
                    member=member,
                )
            )
            total += len(data)
        if missing and not allow_missing:
            raise BackupIntegrityError(
                f"{len(missing)} referenced object(s) are missing: " + ", ".join(missing[:10])
            )
        index_payload = {"format": FORMAT_VERSION, "objects": [asdict(entry) for entry in entries]}
        _add_member(archive, INDEX_MEMBER, json.dumps(index_payload, ensure_ascii=False, indent=1).encode())
    return ExportResult(exported=len(entries), missing=missing, total_bytes=total)


def import_media(storage: ObjectStorage, source: BinaryIO) -> int:
    """Write every object of an archive back through ``storage``; return the count.

    The whole archive is read and verified before the first write, so a corrupt
    archive changes nothing.
    """
    members: dict[str, bytes] = {}
    with tarfile.open(fileobj=source, mode="r|") as archive:
        for info in archive:
            if not info.isfile():
                continue
            extracted = archive.extractfile(info)
            if extracted is None:
                continue
            members[info.name] = extracted.read()

    if INDEX_MEMBER not in members:
        raise BackupIntegrityError("The archive has no index.json")
    index = json.loads(members[INDEX_MEMBER])
    if index.get("format") != FORMAT_VERSION:
        raise BackupIntegrityError(f"Unsupported archive format {index.get('format')!r}")
    entries = [MediaEntry(**raw) for raw in index["objects"]]
    for entry in entries:
        data = members.get(entry.member)
        if data is None or hashlib.sha256(data).hexdigest() != entry.sha256:
            raise BackupIntegrityError(f"Checksum mismatch for {entry.bucket}/{entry.object_key}")

    for entry in entries:
        storage.put_object(
            user_id=entry.user_id,
            bucket=entry.bucket,
            object_key=entry.object_key,
            data=members[entry.member],
            content_type=entry.content_type,
        )
    return len(entries)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    export_parser = sub.add_parser("export", help="Write the archive to stdout")
    export_parser.add_argument("--allow-missing", action="store_true", help="Skip missing objects instead of failing")
    sub.add_parser("import", help="Read the archive from stdin")
    args = parser.parse_args(argv)

    storage = get_object_storage()
    if args.command == "export":
        result = export_media(get_engine(), storage, sys.stdout.buffer, allow_missing=args.allow_missing)
        sys.stdout.buffer.flush()
        print(
            f"exported {result.exported} objects, {result.total_bytes} bytes, {len(result.missing)} missing",
            file=sys.stderr,
        )
        for name in result.missing:
            print(f"missing: {name}", file=sys.stderr)
        return 0
    count = import_media(storage, sys.stdin.buffer)
    print(f"imported {count} objects", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
