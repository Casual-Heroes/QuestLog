from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from .drive import DriveClient
from .state import now


def _md5(path):
    digest = hashlib.md5(usedforsecurity=False)
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Worker:
    CLEANUP_INTERVAL_SECONDS = 3600
    def __init__(self, state, config, questlog):
        self.state = state
        self.config = config
        self.questlog = questlog

    def _drive(self):
        return DriveClient.from_config(self.config)

    def upload_one(self):
        candidate = self.state.one(
            "SELECT c.*,s.title session_title FROM candidates c JOIN sessions s ON s.id=c.session_id "
            "WHERE c.state='approved' ORDER BY c.decided_at,c.id LIMIT 1"
        )
        if not candidate:
            return None
        if not candidate["local_path"] or not Path(candidate["local_path"]).is_file():
            raise RuntimeError("Approved clip file is missing; upload stopped.")
        current = now()
        upload = self.state.one("SELECT * FROM uploads WHERE candidate_id=?", (candidate["id"],))
        if upload and upload["next_attempt_at"] and upload["next_attempt_at"] > current:
            return None
        drive = self._drive()
        root = self.config.drive_root_folder_id or drive.ensure_folder("QuestLog Highlight Hunter")
        creator_folder = drive.ensure_folder(self.config.creator_username, root)
        session_folder = drive.ensure_folder(candidate["session_id"], creator_folder)
        if not upload:
            self.state.execute(
                "INSERT INTO uploads(candidate_id,state,total_bytes,updated_at) VALUES (?,?,?,?)",
                (candidate["id"], "starting", candidate["size_bytes"], current),
            )
            upload = self.state.one("SELECT * FROM uploads WHERE candidate_id=?", (candidate["id"],))
        try:
            self.questlog.transition_clip(candidate["id"], "uploading")
            session_uri = upload["session_uri"]
            if not session_uri:
                session_uri = drive.begin_upload(
                    candidate["local_path"], session_folder, candidate["id"], candidate["session_id"],
                )
                self.state.execute("UPDATE uploads SET state='uploading',session_uri=?,updated_at=? WHERE candidate_id=?",
                                   (session_uri, now(), candidate["id"]))

            def progress(offset, total):
                self.state.execute(
                    "UPDATE uploads SET uploaded_bytes=?,total_bytes=?,updated_at=? WHERE candidate_id=?",
                    (offset, total, now(), candidate["id"]),
                )

            resource = drive.upload(session_uri, candidate["local_path"], int(upload["uploaded_bytes"] or 0),
                                    progress=progress)
            file_id = resource.get("id")
            if not file_id:
                raise RuntimeError("Drive upload completed without a file ID.")
            metadata = drive.metadata(file_id)
            local_md5 = _md5(candidate["local_path"])
            if int(metadata.get("size") or 0) != int(candidate["size_bytes"]):
                raise RuntimeError("Drive file size does not match the approved local clip.")
            if metadata.get("md5Checksum") != local_md5:
                raise RuntimeError("Drive checksum does not match the approved local clip.")
            properties = metadata.get("appProperties") or {}
            if properties.get("questlogClipId") != candidate["id"] or properties.get("questlogSessionId") != candidate["session_id"]:
                raise RuntimeError("Drive provenance metadata does not match the clip and session.")
            drive.make_public(file_id)
            self.questlog.transition_clip(candidate["id"], "processing", {
                "drive_file_id": file_id, "drive_size": int(metadata["size"]),
                "drive_checksum": local_md5,
            })
            self.state.execute(
                "UPDATE uploads SET state='processing',drive_file_id=?,folder_id=?,drive_size=?,drive_checksum=?,"
                "uploaded_bytes=?,last_error=NULL,next_attempt_at=NULL,updated_at=? WHERE candidate_id=?",
                (file_id, session_folder, int(metadata["size"]), local_md5,
                 int(metadata["size"]), now(), candidate["id"]),
            )
            self.state.execute("UPDATE candidates SET state='processing',remote_state='processing',updated_at=? WHERE id=?",
                               (now(), candidate["id"]))
            return candidate["id"]
        except Exception as exc:
            attempts = int(upload["attempts"] or 0) + 1
            delay = min(3600, 2 ** min(attempts, 10))
            self.state.execute(
                "UPDATE uploads SET state='retry',attempts=?,last_error=?,next_attempt_at=?,updated_at=? "
                "WHERE candidate_id=?",
                (attempts, str(exc)[:500], now() + delay, now(), candidate["id"]),
            )
            raise

    def check_readiness(self):
        ready = []
        drive = None
        for upload in self.state.all("SELECT * FROM uploads WHERE state='processing' ORDER BY updated_at"):
            drive = drive or self._drive()
            available, metadata = drive.public_preview_ready(upload["drive_file_id"])
            if not available:
                if now() - int(upload["updated_at"]) >= self.config.processing_timeout_seconds:
                    checked = now()
                    reason = "Google Drive preview did not become anonymously playable before the processing timeout."
                    self.questlog.transition_clip(upload["candidate_id"], "unavailable", {
                        "drive_file_id": upload["drive_file_id"],
                        "drive_size": upload["drive_size"],
                        "drive_checksum": upload["drive_checksum"],
                        "availability_checked_at": checked,
                        "unavailable_reason": reason,
                    })
                    self.state.execute(
                        "UPDATE uploads SET state='unavailable',last_error=?,updated_at=? WHERE candidate_id=?",
                        (reason, checked, upload["candidate_id"]),
                    )
                    self.state.execute(
                        "UPDATE candidates SET state='unavailable',remote_state='unavailable',updated_at=? WHERE id=?",
                        (checked, upload["candidate_id"]),
                    )
                continue
            checked = now()
            self.questlog.transition_clip(upload["candidate_id"], "available", {
                "drive_file_id": upload["drive_file_id"],
                "drive_size": upload["drive_size"],
                "drive_checksum": upload["drive_checksum"],
                "availability_checked_at": checked,
                "playback_confirmed": True,
            })
            self.state.execute("UPDATE uploads SET state='available',updated_at=? WHERE candidate_id=?",
                               (checked, upload["candidate_id"]))
            self.state.execute("UPDATE candidates SET state='available',remote_state='available',updated_at=? WHERE id=?",
                               (checked, upload["candidate_id"]))
            ready.append(upload["candidate_id"])
        return ready

    def deliver_notifications(self):
        payload = self.questlog.deliveries()
        delivered = []
        for item in payload.get("deliveries", []):
            permalink = self.config.questlog_url + "/clips/" + item["public_id"] + "/"
            try:
                if item["channel"] == "spark":
                    self.state.set_setting("latest_public_event", json.dumps({
                        "type": "NEW CLIP AVAILABLE", "title": item["title"],
                        "url": permalink, "idempotency_key": item["idempotency_key"],
                    }))
                elif item["channel"] == "streamerbot":
                    if not self.config.streamerbot_notify_action:
                        raise RuntimeError("Streamer.bot notification action is not configured.")
                    body = json.dumps({
                        "action": {"name": self.config.streamerbot_notify_action},
                        "args": {"message": f"NEW CLIP AVAILABLE: {permalink}",
                                 "questlogClipUrl": permalink},
                    }).encode("utf-8")
                    request = urllib.request.Request(
                        self.config.streamerbot_url + "/DoAction", data=body, method="POST",
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(request, timeout=5) as response:
                        if response.status != 204:
                            raise RuntimeError(f"Streamer.bot returned HTTP {response.status}")
                else:
                    raise RuntimeError("Unknown notification channel.")
                self.questlog.update_delivery(item["id"], True)
                delivered.append(item["id"])
            except Exception as exc:
                self.questlog.update_delivery(item["id"], False, str(exc)[:500])
        return delivered

    def revoke_takedowns(self, remote=None):
        """Revoke anonymous Drive access for clips removed by a moderator."""
        remote = remote if remote is not None else {
            row["service_clip_id"]: row
            for row in self.questlog.state().get("clips", [])
        }
        revoked = []
        drive = None
        rows = self.state.all(
            "SELECT c.id,c.session_id,u.drive_file_id,u.folder_id "
            "FROM candidates c JOIN uploads u ON u.candidate_id=c.id "
            "WHERE u.drive_file_id IS NOT NULL "
            "AND u.state IN ('processing','available','unavailable')"
        )
        for row in rows:
            server = remote.get(row["id"])
            if not server or not server.get("feed_removed_at"):
                continue
            metadata_loaded = False
            try:
                drive = drive or self._drive()
                metadata = drive.metadata(row["drive_file_id"])
                metadata_loaded = True
                properties = metadata.get("appProperties") or {}
                safe = (
                    metadata.get("ownedByMe") is True
                    and row["folder_id"] in (metadata.get("parents") or [])
                    and properties.get("questlogClipId") == row["id"]
                    and properties.get("questlogSessionId") == row["session_id"]
                )
                if not safe:
                    raise RuntimeError("Drive ownership, provenance or folder check failed")
                drive.remove_public_access(row["drive_file_id"])
            except Exception as exc:
                # The Drive client preserves HTTPError as the cause. Never
                # classify failures by matching provider-controlled messages.
                cause = exc if isinstance(exc, urllib.error.HTTPError) else exc.__cause__
                missing = (not metadata_loaded and isinstance(cause, urllib.error.HTTPError)
                           and cause.code == 404)
                self.state.execute(
                    "UPDATE uploads SET last_error=?,updated_at=? WHERE candidate_id=?",
                    ("Drive file unavailable (404)" if missing else type(exc).__name__, now(), row["id"]),
                )
                if not missing:
                    continue
            current = now()
            self.state.execute(
                "UPDATE uploads SET state='access_revoked',updated_at=? WHERE candidate_id=?",
                (current, row["id"]),
            )
            self.state.execute(
                "UPDATE candidates SET remote_state='feed_removed' WHERE id=?",
                (row["id"],),
            )
            revoked.append(row["id"])
        return revoked

    def cleanup(self, execute=False, remote=None):
        remote = remote if remote is not None else {
            row["service_clip_id"]: row for row in self.questlog.state().get("clips", [])
        }
        cutoff = now() - self.config.retention_days * 86400
        results = []
        rows = self.state.all(
            "SELECT c.*,u.drive_file_id,u.folder_id,u.state upload_state,u.trashed_at,u.deleted_at "
            "FROM candidates c JOIN uploads u ON u.candidate_id=c.id "
            "WHERE (c.state='available' OR u.state='access_revoked') "
            "AND u.state NOT IN ('missing','deleted') "
            "AND c.updated_at<? ORDER BY c.updated_at",
            (cutoff,),
        )
        # Isolate provider and audit failures per clip.
        for row in rows:
            try:
                results.extend(self._cleanup_rows([row], remote, execute))
            except Exception as exc:
                self.state.execute(
                    "UPDATE uploads SET last_error=?,updated_at=? WHERE candidate_id=?",
                    (type(exc).__name__, now(), row["id"]),
                )
                results.append({"clip_id": row["id"], "outcome": "failed"})
        return results

    def _cleanup_rows(self, rows, remote, execute):
        results = []
        drive = None
        for row in rows:
            server = remote.get(row["id"])
            evidence = {
                "server_record_found": bool(server), "pinned": bool(server and server["pinned"]),
                "state": server["state"] if server else None,
            }
            allowed = bool(server and not server["pinned"] and (
                server["state"] == "available" or server.get("feed_removed_at")
            ))
            action = "trash" if execute else "dry_run"
            outcome = "allowed" if allowed else "denied"
            reason = "retention elapsed" if allowed else "missing, pinned, or non-available server record"
            if allowed and execute:
                drive = drive or self._drive()
                try:
                    metadata = drive.metadata(row["drive_file_id"])
                except Exception as exc:
                    cause = exc if isinstance(exc, urllib.error.HTTPError) else exc.__cause__
                    if (row["upload_state"] != "access_revoked"
                            or not isinstance(cause, urllib.error.HTTPError) or cause.code != 404):
                        raise
                    audit = {"clip_id": row["id"], "action": "missing", "outcome": "completed",
                             "drive_file_id": row["drive_file_id"],
                             "reason": "Drive metadata returned 404; file no longer accessible",
                             "evidence": {"drive_file_missing": True}, "created_at": now()}
                    # Acknowledge on QuestLog first. If it fails, retry next pass.
                    self.questlog.retention_audit(audit)
                    with self.state.transaction():
                        self.state.execute("UPDATE uploads SET state='missing',last_error=NULL,updated_at=? WHERE candidate_id=?",
                                           (now(), row["id"]))
                        self.state.execute("UPDATE candidates SET state='expired',remote_state='expired',updated_at=? WHERE id=?",
                                           (now(), row["id"]))
                        self.state.execute("INSERT INTO retention_audit(candidate_id,action,outcome,reason,evidence_json,created_at) VALUES (?,?,?,?,?,?)",
                                           (row["id"], "missing", "completed", audit["reason"], json.dumps(audit["evidence"]), now()))
                    results.append(audit)
                    continue
                props = metadata.get("appProperties") or {}
                ownership = metadata.get("ownedByMe") is True
                association = props.get("questlogClipId") == row["id"] and props.get("questlogSessionId") == row["session_id"]
                folder = row["folder_id"] in (metadata.get("parents") or [])
                evidence.update({"ownership_verified": ownership, "association_verified": association,
                                 "folder_verified": folder, "trashed": metadata.get("trashed")})
                already_trashed = metadata.get("trashed") is True and row["upload_state"] in {"trashed", "access_revoked"}
                if not ownership or not association or not folder or (metadata.get("trashed") and not already_trashed):
                    outcome, reason = "denied", "Drive ownership, provenance, folder, or state check failed"
                else:
                    authorization = self.questlog.authorize_cleanup({
                        "clip_id": row["id"], "action": "trash",
                        "ownership_verified": True, "folder_verified": True,
                    })
                    cleanup_token = authorization["result"]["cleanup_token"]
                    metadata = drive.metadata(row["drive_file_id"])
                    if metadata.get("trashed") is not True:
                        drive.trash(row["drive_file_id"])
                    self.state.execute("UPDATE uploads SET state='trashed',trashed_at=?,updated_at=? WHERE candidate_id=?",
                                       (now(), now(), row["id"]))
                    outcome = "completed"
            audit = {"clip_id": row["id"], "action": action, "outcome": outcome,
                     "reason": reason, "ownership_verified": evidence.get("ownership_verified", False),
                     "folder_verified": evidence.get("folder_verified", False), "evidence": evidence,
                     "created_at": now()}
            if allowed and execute and outcome == "completed":
                audit["cleanup_token"] = cleanup_token
            self.questlog.retention_audit(audit)
            if action == "trash" and outcome == "completed":
                self.state.execute(
                    "UPDATE candidates SET state='expired',remote_state='expired',updated_at=? WHERE id=?",
                    (now(), row["id"]),
                )
            self.state.execute(
                "INSERT INTO retention_audit(candidate_id,action,outcome,reason,evidence_json,created_at) "
                "VALUES (?,?,?,?,?,?)",
                (row["id"], action, outcome, reason, json.dumps(evidence, sort_keys=True), now()),
            )
            results.append(audit)
        return results

    def permanent_delete_due(self, remote=None):
        if not self.config.permanent_delete_enabled:
            return []
        cutoff = now() - self.config.trash_grace_days * 86400
        remote = remote if remote is not None else {
            row["service_clip_id"]: row
            for row in self.questlog.state().get("clips", [])
        }
        drive = self._drive()
        deleted = []
        for row in self.state.all(
            "SELECT * FROM uploads WHERE state='trashed' AND trashed_at<? AND deleted_at IS NULL",
            (cutoff,),
        ):
            candidate = self.state.one(
                "SELECT * FROM candidates WHERE id=?", (row["candidate_id"],)
            )
            server = remote.get(row["candidate_id"])
            metadata = drive.metadata(row["drive_file_id"])
            properties = metadata.get("appProperties") or {}
            safe = (
                candidate and server and not server["pinned"]
                and server["state"] == "expired"
                and metadata.get("ownedByMe") is True
                and metadata.get("trashed") is True
                and row["folder_id"] in (metadata.get("parents") or [])
                and properties.get("questlogClipId") == candidate["id"]
                and properties.get("questlogSessionId") == candidate["session_id"]
            )
            if not safe:
                continue
            authorization = self.questlog.authorize_cleanup({
                "clip_id": row["candidate_id"], "action": "permanent_delete",
                "ownership_verified": True, "folder_verified": True,
            })
            cleanup_token = authorization["result"]["cleanup_token"]
            metadata = drive.metadata(row["drive_file_id"])
            if metadata.get("trashed") is not True:
                continue
            drive.delete(row["drive_file_id"])
            self.state.execute("UPDATE uploads SET state='deleted',deleted_at=?,updated_at=? WHERE candidate_id=?",
                               (now(), now(), row["candidate_id"]))
            audit = {"clip_id": row["candidate_id"], "action": "permanent_delete",
                     "outcome": "completed", "reason": "trash grace period elapsed",
                     "ownership_verified": True, "folder_verified": True,
                     "cleanup_token": cleanup_token,
                     "evidence": {"grace_period_days": self.config.trash_grace_days}, "created_at": now()}
            self.questlog.retention_audit(audit)
            deleted.append(row["candidate_id"])
        return deleted

    def run_once(self):
        values = {
            "uploaded": None, "available": [], "delivered": [], "revoked": [],
            "cleanup": [], "deleted": [],
        }
        # Reconciliation requires a verified snapshot. Check it before any
        # Drive operation, and leave the cleanup schedule untouched on outage.
        try:
            remote = {row["service_clip_id"]: row for row in self.questlog.state().get("clips", [])}
        except Exception as exc:
            values["state_error"] = type(exc).__name__
            return values
        try:
            values["uploaded"] = self.upload_one()
        except RuntimeError as exc:
            values["upload_error"] = str(exc)
        try:
            values["revoked"] = self.revoke_takedowns(remote=remote)
        except Exception as exc:
            values["revoke_error"] = str(exc)[:500]
        values["available"] = self.check_readiness()
        values["delivered"] = self.deliver_notifications()
        current = now()
        last_cleanup = int(self.state.setting("last_automatic_cleanup_at", "0") or 0)
        if current - last_cleanup >= self.CLEANUP_INTERVAL_SECONDS:
            # Record the attempt before external calls so a provider outage does
            # not hammer Drive and QuestLog every five seconds.
            self.state.set_setting("last_automatic_cleanup_at", current)
            try:
                values["cleanup"] = self.cleanup(execute=True, remote=remote)
            except Exception as exc:
                values["cleanup_error"] = str(exc)[:500]
        try:
            values["deleted"] = self.permanent_delete_due(remote=remote)
        except Exception as exc:
            values["delete_error"] = type(exc).__name__
            values["deleted"] = []
        return values
