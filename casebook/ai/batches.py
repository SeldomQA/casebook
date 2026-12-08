"""Persist and execute a selected group of cases with one project execution lease."""

import hashlib
import json
import os
import re
import tempfile
from threading import RLock, Thread
import time

from .config import fcntl
from .contracts import AIError, mapping
from .case_execution import digest
from .batch_agent import AgentBatch


class CaseBatches:
    """Persist batch state and coordinate one project-wide execution lease."""

    def __init__(self, execution):
        self.execution = execution
        self.settings = execution.settings
        self.guard = RLock()

    def path(self, batch_id):
        """Map a validated batch ID to a nonsymlinked batch record."""
        if not isinstance(batch_id, str) or not re.fullmatch(r"[a-f0-9]{32}", batch_id):
            raise AIError("batch_missing", "Batch not found.", 404)
        directory = self.settings.path("case-batches")
        path = directory / (batch_id + ".json")
        if path.is_symlink():
            raise AIError(
                "unsafe_path", "Batch records cannot use symbolic links.")
        return path

    def save(self, batch):
        """Atomically replace batch metadata so polling never sees a partial JSON write."""
        path = self.path(batch["id"])
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".batch-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(batch, file, ensure_ascii=False)
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def read(self, batch_id):
        """Load persisted batch metadata and merge any cross-process stop request."""
        try:
            path = self.path(batch_id)
            batch = json.loads(path.read_text(encoding="utf-8"))
            batch["stop_requested"] = batch["stop_requested"] or path.with_suffix(
                ".stop").exists()
            return batch
        except FileNotFoundError:
            raise AIError("batch_missing", "Batch not found.", 404) from None

    def preview(self, payload):
        """Validate the selected plan and cases, then fingerprint their execution previews."""
        mapping(payload, "Batch selection", ("run_id", "cases"))
        run_id, cases = payload.get("run_id"), payload.get("cases")
        if not isinstance(run_id, str) or not isinstance(cases, list) or not 1 <= len(cases) <= 100:
            raise AIError("invalid_request",
                          "Select between 1 and 100 cases in one plan.")
        items, seen = [], set()
        for case in cases:
            mapping(case, "Case selection", ("file_path", "case_id"))
            if any(not isinstance(case.get(key), str) or not case[key] for key in ("file_path", "case_id")):
                raise AIError("invalid_request",
                              "Each selection needs a file and case ID.")
            key = (case["file_path"], case["case_id"])
            if key in seen:
                raise AIError("invalid_request",
                              "A batch cannot contain duplicate cases.")
            seen.add(key)
            selection = {"run_id": run_id, **case}
            preview = self.execution.preview(selection)
            if not preview["in_progress"]:
                raise AIError("case_changed",
                              "Choose an in-progress plan.", 409)
            items.append({"selection": selection, "preview": preview})
        # Include records and input digests so a pending review or changed context invalidates the preview.
        return {"run_id": run_id, "items": items, "inputs": digest(items)}

    def start(self, payload, inputs, request_key, replace_pending=False):
        """Deduplicate requests and acquire the project lease before launching a batch worker."""
        if not isinstance(replace_pending, bool):
            raise AIError("invalid_request",
                          "replace_pending must be a boolean.")
        if fcntl is None:
            raise AIError("unsupported_platform",
                          "Batch execution requires a POSIX host.", 501)
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
            raise AIError("invalid_request", "An idempotency key is required.")
        batch_id = hashlib.sha256(request_key.encode()).hexdigest()[:32]
        signature = digest(
            {"selection": payload, "inputs": inputs, "replace_pending": replace_pending})
        with self.guard:
            if self.path(batch_id).exists():
                previous = self.read(batch_id)
                if previous["signature"] != signature:
                    raise AIError(
                        "request_conflict", "This request key belongs to another batch.", 409)
                return self.get(batch_id)
            lock = self.settings.path("ai-diagnostics.lock")
            lock.parent.mkdir(exist_ok=True)
            lease = lock.open("a")
            try:
                try:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise AIError(
                        "case_busy", "Another AI execution is running.", 409) from None
                preview = self.preview(payload)
                if inputs != preview["inputs"]:
                    raise AIError(
                        "case_changed", "The selection or context changed. Preview the batch again.", 409)
                batch = {"id": batch_id, "signature": signature, "run_id": preview["run_id"],
                         "state": "running", "mode": "agent_session", "created": time.time(), "stop_requested": False,
                         "items": [{**item, "state": "queued"} for item in preview["items"]]}
                self.save(batch)
                Thread(target=self.work, args=(
                    batch_id, lease), daemon=True).start()
            except BaseException:
                lease.close()
                raise
        return self.get(batch_id)

    def work(self, batch_id, lease):
        """Run the Agent session and finalize unfinished cases while always releasing the lease."""
        failure = None
        try:
            directory = self.path(batch_id).with_suffix("")
            if directory.is_symlink():
                raise AIError(
                    "unsafe_path", "Batch artifacts cannot use symbolic links.")
            directory.mkdir(mode=0o700)
            AgentBatch(self, batch_id, directory).run(lease)
        except AIError as exc:
            failure = {"code": exc.code, "error": str(exc)}
        except Exception:
            failure = {"code": "execution_failed",
                       "error": "The Agent batch did not finish."}
        finally:
            try:
                with self.guard:
                    batch = self.read(batch_id)
                    for item in batch["items"]:
                        if item.get("record"):
                            continue
                        if item["state"] in ("queued", "running"):
                            item.update(state="cancelled" if batch["stop_requested"] else "error",
                                        **(failure or {"code": "missing_candidate", "error": "The Agent did not submit this case."}))
                    batch.update(state="stopped" if batch["stop_requested"] else "interrupted" if failure else "completed",
                                 finished=time.time())
                    if failure:
                        batch.update(failure)
                    usage = self.path(batch_id).with_suffix("") / "usage.json"
                    if usage.is_file() and not usage.is_symlink() and usage.stat().st_size <= 1024:
                        batch["token_usage"] = json.loads(
                            usage.read_text(encoding="utf-8"))
                    self.save(batch)
            finally:
                lease.close()

    def get(self, batch_id):
        """Reconcile persisted candidates and detect an execution whose process lease was lost."""
        with self.guard:
            batch = self.read(batch_id)
            if batch["state"] == "running":
                with self.settings.path("ai-diagnostics.lock").open("a") as lease:
                    try:
                        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        batch["state"] = "interrupted"
                        for item in batch["items"]:
                            if item["state"] in ("queued", "running"):
                                item["state"] = "interrupted"
                        self.save(batch)
            for item in batch["items"]:
                snapshot = item.get("record")
                # Recover batches produced by the old pending-candidate error path.
                if not snapshot and item.get("code") == "candidate_pending":
                    snapshot = item["preview"].get("record")
                    if snapshot:
                        item.update(
                            record=snapshot, state=snapshot["state"], existing_candidate=True)
                        item.pop("error", None)
                candidate_id = snapshot["id"] if snapshot else item.get(
                    "candidate_id")
                if candidate_id:
                    current = self.execution.read(
                        item["selection"], candidate_id)
                    if current and current["id"] == candidate_id:
                        item.update(record=current, state=current["state"])
            return batch

    def stop(self, batch_id):
        """Persist a cooperative stop request without discarding completed case checkpoints."""
        with self.guard:
            batch = self.read(batch_id)
            if batch["state"] == "running":
                path = self.path(batch_id).with_suffix(".stop")
                if path.is_symlink():
                    raise AIError(
                        "unsafe_path", "Batch stop markers cannot use symbolic links.")
                path.touch(exist_ok=True)
                batch["stop_requested"] = True
                self.save(batch)
            return self.get(batch_id)
