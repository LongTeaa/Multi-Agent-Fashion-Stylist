# Backup and restore rehearsal, 2026-11-30

**Result: passed.** A backup made by `deploy/backup.sh` was restored by `deploy/restore.sh` into an environment whose volumes had all been deleted, and the restored service returned the same accounts, wardrobe and image bytes. This satisfies the Phase 2 requirement to restore into a clean environment once; it is to be repeated on the VPS after the first deployment.

## Setup

- `compose.prod.yaml` on the development machine (Windows 11, Docker Desktop, Git Bash) with `SITE_DOMAIN=localhost`, `APP_ENV=production`, `AUTH_MODE=session` and fake vision and detector providers.
- Images built from `main` with the backup scripts; PostgreSQL 16.15, MinIO `RELEASE.2025-09-07T16-13-09Z`.

## Steps and observations

| Step | Observation |
| :--- | :--- |
| Create data | Invite code from `create_invite_code.py`; account `lan@example.com` registered over HTTPS; one photo uploaded, reviewed and confirmed into 2 wardrobe items; crop image fetched (811 bytes) and its SHA-256 recorded. |
| Back up (`deploy/backup.sh`) | 13 s, including a brief stop of `api`. Archive of 92,160 bytes with `manifest.txt`, `SHA256SUMS`, `database.dump`, `media.tar`. Manifest: revision `0016`, 1 user, 2 wardrobe items, 5 live media assets. `api` healthy again afterwards. |
| Change after the backup | A second account registered, to confirm that a restore returns to the backup's moment. |
| Destroy | `docker compose ... down -v`: all 5 volumes removed (database, object storage, detector model, certificates). |
| Fresh environment | `up -d`: empty database migrated to `0016`, empty buckets. |
| Restore (`deploy/restore.sh`) | 31 s. Checksums verified, 5 objects imported, row counts equal to the manifest. |
| Verify | Sign-in with the original password: 200. Wardrobe total: 2. Crop image: 200, byte-identical to the copy taken before the backup. The account created after the backup: sign-in 401. |
| Guards | A second restore without `--force` was refused with "The database already has 1 users", and `api` kept running (the first version of the script stopped `api` before this check; fixed and rechecked). A copy of the archive with one byte appended to `database.dump` was rejected by the checksum step before any change. |
| Other modes | `deploy/backup.sh --online` kept `api` running; a `--force` restore of that archive over existing data matched its manifest. |

## Automated coverage

`backend/tests/integration/test_media_backup.py` covers the media archive: a round trip into empty storage restores every live object with matching SHA-256, soft-deleted assets are skipped, a missing referenced object fails the export unless `--allow-missing`, and a tampered or unsupported archive is rejected before any write.

## Notes for the VPS

- Run the scripts from the repository root on the Linux host. Git Bash's `tar` treats an absolute `C:/...` path as a remote host, so the rehearsal used the default relative `backups/` directory; Linux is not affected.
- `chmod 600` on the archive has no effect on NTFS; on the VPS the archive is readable only by its owner.
- Off-server copies are not automated by the scripts. `deploy/README.md` gives a cron line with `rclone`.
