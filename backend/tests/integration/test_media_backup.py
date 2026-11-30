from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.models.entities import MediaAsset, MediaKind, User, utc_now
from app.repositories.object_storage import LocalObjectStorage, ObjectNotFoundError, StorageBuckets
from scripts.media_backup import BackupIntegrityError, export_media, import_media

BUCKETS = StorageBuckets(wardrobe="wardrobe-private", thumbnails="wardrobe-thumbnails", tryon="tryon-private")


def _storage(root: Path) -> LocalObjectStorage:
    return LocalObjectStorage(root=root, buckets=BUCKETS)


def _asset(engine: Engine, storage: LocalObjectStorage, *, user_id: str, kind: MediaKind, key: str,
           bucket: str, data: bytes, deleted: bool = False, store: bool = True) -> MediaAsset:
    if store:
        storage.put_object(user_id=user_id, bucket=bucket, object_key=key, data=data, content_type="image/png")
    asset = MediaAsset(
        id=str(uuid4()), user_id=user_id, kind=kind, bucket=bucket, object_key=key, mime_type="image/png",
        size_bytes=len(data), width=1, height=1, sha256=hashlib.sha256(data).hexdigest(),
        deleted_at=utc_now() if deleted else None,
    )
    with Session(engine) as session:
        if session.get(User, user_id) is None:
            session.add(User(id=user_id))
            session.flush()
        session.add(asset)
        session.commit()
    return asset


def _seed(engine: Engine, storage: LocalObjectStorage) -> tuple[str, str]:
    owner, other = str(uuid4()), str(uuid4())
    item = str(uuid4())
    _asset(engine, storage, user_id=owner, kind=MediaKind.CROP, bucket="wardrobe-private",
           key=f"users/{owner}/items/{item}/crop/v1.png", data=b"crop-bytes")
    _asset(engine, storage, user_id=owner, kind=MediaKind.THUMBNAIL, bucket="wardrobe-thumbnails",
           key=f"users/{owner}/items/{item}/thumbnail/v1.png", data=b"thumb-bytes")
    _asset(engine, storage, user_id=other, kind=MediaKind.TRYON, bucket="tryon-private",
           key=f"users/{other}/avatars/{uuid4()}/source.webp", data=b"avatar-bytes")
    _asset(engine, storage, user_id=other, kind=MediaKind.CROP, bucket="wardrobe-private",
           key=f"users/{other}/items/{uuid4()}/crop/v1.png", data=b"deleted-bytes", deleted=True)
    return owner, other


def test_export_then_import_restores_every_live_object_into_empty_storage(
    migrated_database: tuple[object, Engine], tmp_path: Path
) -> None:
    _, engine = migrated_database
    source = _storage(tmp_path / "source")
    owner, other = _seed(engine, source)

    archive = io.BytesIO()
    result = export_media(engine, source, archive)
    assert (result.exported, result.missing, result.total_bytes) == (3, [], len(b"crop-bytesthumb-bytesavatar-bytes"))

    target = _storage(tmp_path / "restored")
    archive.seek(0)
    assert import_media(target, archive) == 3

    with Session(engine) as session:
        for asset in session.exec(select(MediaAsset).where(MediaAsset.deleted_at.is_(None))):
            restored = target.get_object(user_id=asset.user_id, bucket=asset.bucket, object_key=asset.object_key)
            assert hashlib.sha256(restored).hexdigest() == asset.sha256
        deleted = session.exec(select(MediaAsset).where(MediaAsset.deleted_at.is_not(None))).one()
    with pytest.raises(ObjectNotFoundError):
        target.get_object(user_id=deleted.user_id, bucket=deleted.bucket, object_key=deleted.object_key)


def test_export_fails_on_a_missing_object_unless_allowed(
    migrated_database: tuple[object, Engine], tmp_path: Path
) -> None:
    _, engine = migrated_database
    storage = _storage(tmp_path / "source")
    owner, _ = _seed(engine, storage)
    _asset(engine, storage, user_id=owner, kind=MediaKind.CROP, bucket="wardrobe-private",
           key=f"users/{owner}/items/{uuid4()}/crop/v1.png", data=b"never-stored", store=False)

    with pytest.raises(BackupIntegrityError, match="1 referenced object"):
        export_media(engine, storage, io.BytesIO())

    result = export_media(engine, storage, io.BytesIO(), allow_missing=True)
    assert result.exported == 3
    assert len(result.missing) == 1


def test_import_rejects_a_tampered_archive_before_writing_anything(
    migrated_database: tuple[object, Engine], tmp_path: Path
) -> None:
    _, engine = migrated_database
    source = _storage(tmp_path / "source")
    _seed(engine, source)
    archive = io.BytesIO()
    export_media(engine, source, archive)

    archive.seek(0)
    members: list[tuple[tarfile.TarInfo, bytes]] = []
    with tarfile.open(fileobj=archive, mode="r") as original:
        for info in original.getmembers():
            payload = original.extractfile(info).read()  # type: ignore[union-attr]
            if info.name == "objects/000000":
                payload = b"tampered"
                info.size = len(payload)
            members.append((info, payload))
    tampered = io.BytesIO()
    with tarfile.open(fileobj=tampered, mode="w") as rewritten:
        for info, payload in members:
            rewritten.addfile(info, io.BytesIO(payload))

    target = _storage(tmp_path / "restored")
    tampered.seek(0)
    with pytest.raises(BackupIntegrityError, match="Checksum mismatch"):
        import_media(target, tampered)
    assert not (tmp_path / "restored").exists() or not any((tmp_path / "restored").rglob("*.png"))

    index_only = io.BytesIO()
    with tarfile.open(fileobj=index_only, mode="w") as broken:
        payload = json.dumps({"format": 99, "objects": []}).encode()
        info = tarfile.TarInfo("index.json")
        info.size = len(payload)
        broken.addfile(info, io.BytesIO(payload))
    index_only.seek(0)
    with pytest.raises(BackupIntegrityError, match="Unsupported archive format"):
        import_media(target, index_only)
