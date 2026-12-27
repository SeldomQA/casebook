"""Check single-session grouping, real receipt validation and durable per-case checkpoints."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch
import uuid

from casebook.ai.adapters import CodexAdapter
from casebook.ai.batches import CaseBatches
from casebook.ai.batch_agent import AgentBatch
from casebook.ai.case_execution import CaseExecution, digest
from casebook.ai.config import SettingsStore
from casebook.ai.contracts import AIError
from casebook.ai.fileio import wait_for_text
from casebook.app import create_app
from test_core import write_cases


def call_batch(directory, arguments):
    request_id = uuid.uuid4().hex
    temporary = directory / "batch-request.tmp"
    temporary.write_text(json.dumps({"id": request_id, "arguments": arguments}), encoding="utf-8")
    os.replace(temporary, directory / "batch-request.json")
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        reply = directory / "batch-reply.json"
        if reply.exists():
            try:
                response = json.loads(wait_for_text(reply))
            except (FileNotFoundError, PermissionError):
                continue
            if response["id"] == request_id:
                return response
        time.sleep(.01)
    raise AssertionError("The Agent did not receive a tool response.")


def candidate(status="passed"):
    return {"status": status, "actual_result": "Fixture observed", "checks": [{
        "index": 1, "outcome": "matched" if status == "passed" else "unverified",
        "observation": "Recorded fixture response",
    }]}


class BatchTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        write_cases(self.root)
        (self.root / "docs").mkdir()
        (self.root / "docs/guide.md").write_text("SHARED_CONTEXT_ONLY_ONCE", encoding="utf-8")
        store = SettingsStore(self.root)
        store.update(store.public()["revision"], {
            "environments": {"fixture": {"base_url": "http://127.0.0.1:8091"}},
            "tools": {"fixture": {"kind": "http", "environment_ref": "fixture", "health_path": "/health"}},
        })
        # Link all three cases to the same source and executor, so the Agent can reuse its observation.
        with store.path("ai.yaml").open("a") as file:
            file.write("\ncontexts:\n- case_paths: [releases/login.yaml]\n  required: [docs/guide.md]\n"
                       "  case_tools: {TC_LOGIN_001: fixture, TC_LOGIN_004: fixture, TC_LOGIN_002: fixture}\n")
        self.app = create_app(self.root, ["releases"], watch=False)
        self.client = self.app.test_client()
        settings = self.client.get("/api/ai/settings").json
        self.headers = {"Origin": "http://localhost", "X-Casebook-AI-Token": settings["token"]}
        run = self.client.post("/api/test-runs", json={
            "name": "Batch fixture", "mode": "full", "scope": ["releases"],
        }).json
        self.run_id = run["run"]["id"]
        self.selection = {"run_id": self.run_id, "cases": [
            {"file_path": "releases/login.yaml", "case_id": case_id}
            for case_id in ("TC_LOGIN_001", "TC_LOGIN_004", "TC_LOGIN_002")
        ]}

    def post(self, path, body, **headers):
        response = self.client.post("/api/ai/" + path, json=body, headers={**self.headers, **headers})
        self.assertLess(response.status_code, 300, response.json)
        return response.json

    def launch(self, key="batch"):
        preview = self.post("batches/preview", self.selection)
        body = {"selection": self.selection, "inputs": preview["inputs"]}
        return self.post("batches", body, **{"Idempotency-Key": key}), body

    def wait(self, batch_id):
        for _ in range(500):
            batch = self.client.get("/api/ai/batches/" + batch_id).json
            if batch["state"] != "running":
                return batch
            time.sleep(.01)
        self.fail("The batch did not finish.")

    def test_one_session_deduplicates_context_and_shares_evidence_in_any_order(self):
        observed = []
        def operation(_execution, _task, _tool, _shared, _local, _stop):
            def run(_directory):
                observed.append("one real fixture operation")
                return {"observed": True, "json": {"status": "ok"}}
            return run

        def agent(_adapter, _executable, directory, prompt, _schema, _environment, _cancel, _emit, **kwargs):
            self.assertTrue(kwargs["batch"])
            self.assertEqual(prompt.count("SHARED_CONTEXT_ONLY_ONCE"), 1)
            keys = [item["case_key"] for item in json.loads((directory / "manifest.json").read_text())["cases"]]
            evidence = call_batch(directory, {"action": "tool", "case_key": keys[0]})["result"]["evidence_id"]
            # A repeated compatible operation reuses its receipt.
            self.assertEqual(call_batch(directory, {"action": "tool", "case_key": keys[2]})["result"]["evidence_id"], evidence)
            bad = call_batch(directory, {"action": "submit", "case_key": keys[0],
                             "candidate": candidate(), "evidence_ids": ["invented"]})
            self.assertIn("error", bad)
            for key in reversed(keys):
                response = call_batch(directory, {"action": "submit", "case_key": key,
                                      "candidate": candidate(), "evidence_ids": [evidence]})
                self.assertNotIn("error", response)
            return {"submitted": keys}

        with patch("casebook.ai.case_execution.codex_path", return_value="/fake/codex"), \
                patch.object(CaseExecution, "operation", operation), \
                patch.object(CodexAdapter, "execute", autospec=True, side_effect=agent) as execute:
            started, body = self.launch()
            result = self.wait(started["id"])
            repeated = self.post("batches", body, **{"Idempotency-Key": "batch"})
            self.assertEqual(repeated["id"], started["id"])
            self.assertEqual(execute.call_count, 1)
        self.assertEqual(result["state"], "completed", result)
        self.assertEqual(len(observed), 1)
        self.assertEqual(result["context_stats"]["unique_documents"], 1)
        self.assertEqual([item["state"] for item in result["items"]], ["candidate"] * 3)
        self.assertEqual(self.client.get("/api/test-runs/" + self.run_id).json["results"], {})
        # Shared browser evidence must become independent review attachments for each case.
        execution = CaseExecution(SettingsStore(self.root), None, None, None, None)
        screenshot_id = "a" * 32
        folder = self.root / ".casebook/case-evidence"
        folder.mkdir()
        (folder / (screenshot_id + ".png")).write_bytes(b"\x89PNG\r\n\x1a\nfixture")
        for item in result["items"][:2]:
            record = execution.read(item["selection"])
            record["evidence"]["screenshot_id"] = screenshot_id
            execution.save(item["selection"], record)
            self.post("cases/review", {"selection": item["selection"], "id": record["id"], "accept": True})
        self.assertEqual(self.client.get("/api/ai/batches/" + result["id"]).json["items"][0]["state"], "accepted")
        official = self.client.get("/api/test-runs/" + self.run_id).json["results"]
        self.assertEqual(official["releases/login.yaml#TC_LOGIN_001"]["execution_source"], "ai")
        first = result["items"][0]
        self.post("cases/review", {"selection": first["selection"], "id": first["record"]["id"], "accept": True})
        official = self.client.get("/api/test-runs/" + self.run_id).json["results"]
        self.assertTrue(all(len(item["screenshots"]) == 1 for item in official.values()))
        images = [item["screenshots"][0] for item in official.values()]
        self.assertEqual(len({item["id"] for item in images}), 2)
        for image in images:
            self.assertTrue((self.root / image["path"]).is_file())

    def test_qoder_batch_uses_selected_adapter(self):
        from casebook.ai.qoder import QoderAdapter
        store = SettingsStore(self.root)
        store.update(store.public()["revision"], {
            "agents": {"qoder-local": {"adapter": "qoder", "enabled": True}},
            "default_agent": "qoder-local",
        })

        def agent(executable, directory, *_args, **_kwargs):
            self.assertEqual(executable, "/fake/qoder")
            keys = [item["case_key"] for item in json.loads((directory / "manifest.json").read_text())["cases"]]
            for key in keys:
                response = call_batch(directory, {"action": "submit", "case_key": key,
                                      "candidate": candidate("blocked"), "evidence_ids": []})
                self.assertNotIn("error", response)
            return {"submitted": keys}

        with patch("casebook.ai.case_execution.agent_path", return_value="/fake/qoder"), \
                patch.object(QoderAdapter, "execute", side_effect=agent) as qoder, \
                patch.object(CodexAdapter, "execute") as codex:
            started, _ = self.launch("qoder-batch")
            result = self.wait(started["id"])
            self.assertEqual(result["state"], "completed", result)
            qoder.assert_called_once()
            codex.assert_not_called()

    def test_workbuddy_batch_uses_selected_adapter(self):
        from casebook.ai.workbuddy import WorkBuddyAdapter
        store = SettingsStore(self.root)
        store.update(store.public()["revision"], {
            "agents": {"workbuddy-local": {"adapter": "workbuddy", "enabled": True}},
            "default_agent": "workbuddy-local",
        })

        def agent(executable, directory, *_args, **_kwargs):
            self.assertEqual(executable, "/fake/codebuddy")
            keys = [item["case_key"] for item in json.loads((directory / "manifest.json").read_text())["cases"]]
            for key in keys:
                response = call_batch(directory, {"action": "submit", "case_key": key,
                                      "candidate": candidate("blocked"), "evidence_ids": []})
                self.assertNotIn("error", response)
            return {"submitted": keys}

        with patch("casebook.ai.case_execution.agent_path", return_value="/fake/codebuddy"), \
                patch.object(WorkBuddyAdapter, "execute", side_effect=agent) as workbuddy, \
                patch.object(CodexAdapter, "execute") as codex:
            started, _ = self.launch("workbuddy-batch")
            result = self.wait(started["id"])
            self.assertEqual(result["state"], "completed", result)
            workbuddy.assert_called_once()
            codex.assert_not_called()

    def seed_candidates(self, key="seed"):
        def agent(_adapter, _exe, directory, *_args, **_kwargs):
            manifest = json.loads((directory / "manifest.json").read_text())
            for item in manifest["cases"]:
                response = call_batch(directory, {"action": "submit", "case_key": item["case_key"],
                                      "candidate": candidate("blocked"), "evidence_ids": []})
                self.assertNotIn("error", response)
        with patch("casebook.ai.case_execution.codex_path", return_value="/fake/codex"), \
                patch.object(CodexAdapter, "execute", autospec=True, side_effect=agent):
            started, _ = self.launch(key)
            return self.wait(started["id"])

    def test_ai_results_can_be_written_repeatedly_after_manual_changes_or_rejection(self):
        batch = self.seed_candidates()
        item = batch["items"][0]
        selection = item["selection"]
        review = {"selection": selection, "id": item["record"]["id"], "accept": True}
        self.post("cases/review", {**review, "accept": False})
        self.post("cases/review", review)
        response = self.client.patch("/api/test-runs/" + self.run_id + "/results", json={
            "file_path": selection["file_path"], "case_id": selection["case_id"],
            "status": "passed", "actual_result": "Manually rechecked",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["result"]["execution_source"], "manual")
        self.post("cases/review", review)
        self.post("cases/review", review)
        official = self.client.get("/api/test-runs/" + self.run_id).json["results"]
        result = official[selection["file_path"] + "#" + selection["case_id"]]
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["execution_source"], "ai")
        self.assertIn("Fixture observed", result["actual_result"])

    def test_rerun_does_not_require_adopting_or_rejecting_previous_results(self):
        previous = self.seed_candidates()
        result = self.seed_candidates("rerun-unreviewed")
        self.assertEqual(result["context_stats"]["agent_sessions"], 1)
        for old, item in zip(previous["items"], result["items"]):
            self.assertEqual(item["state"], "candidate")
            self.assertNotEqual(item["record"]["id"], old["record"]["id"])
            record = self.post("cases/status", {**item["selection"], "id": old["record"]["id"]})["record"]
            self.assertEqual(record, old["record"])
        self.assertFalse(self.client.get("/api/test-runs/" + self.run_id).json["results"])
        # Older unadopted results can still be adopted after a rerun.
        first = previous["items"][0]
        self.post("cases/review", {"selection": first["selection"], "id": first["record"]["id"], "accept": True})
        official = self.client.get("/api/test-runs/" + self.run_id).json["results"]
        self.assertEqual(len(official), 1)
        self.assertEqual(next(iter(official.values()))["status"], "blocked")
        current = self.post("cases/status", first["selection"])["record"]
        self.assertEqual(current["id"], result["items"][0]["record"]["id"])
        second = result["items"][1]
        self.post("cases/review", {"selection": second["selection"], "id": second["record"]["id"], "accept": False})
        again = self.seed_candidates("rerun-after-decisions")
        self.assertEqual([item["state"] for item in again["items"]], ["candidate"] * 3)
        restored = self.client.get("/api/ai/batches/" + previous["id"]).json
        self.assertEqual(restored["items"][0]["record"]["state"], "accepted")

    def test_single_case_rerun_also_preserves_unadopted_history(self):
        previous = self.seed_candidates()
        selection = previous["items"][0]["selection"]
        def work(execution, task, record, *_args, **_kwargs):
            record.update(state="candidate", candidate=candidate("blocked"), evidence=None,
                          baseline=task["baseline"], case_hash=digest(task["case"]))
            execution.save(task["selection"], record)
            _args[-1].close()
        with patch("casebook.ai.case_execution.codex_path", return_value="/fake/codex"), \
                patch.object(CaseExecution, "work", autospec=True, side_effect=work):
            preview = self.post("cases/preview", selection)
            self.post("cases/start", {"selection": selection, "inputs": preview["inputs"]})
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                fresh = self.post("cases/preview", selection)
                if fresh["record"]["state"] == "candidate":
                    break
                time.sleep(.01)
        self.assertEqual(fresh["record"]["state"], "candidate")
        self.assertNotEqual(fresh["record"]["id"], previous["items"][0]["record"]["id"])
        self.assertEqual(fresh["history"][0]["id"], previous["items"][0]["record"]["id"])
        self.assertFalse(self.client.get("/api/test-runs/" + self.run_id).json["results"])

    def test_default_rerun_archives_results_and_is_idempotent(self):
        previous = self.seed_candidates()
        seen = []
        def agent(_adapter, _exe, directory, *_args, **_kwargs):
            manifest = json.loads((directory / "manifest.json").read_text())
            seen.extend(manifest["cases"])
            for item in manifest["cases"]:
                call_batch(directory, {"action": "submit", "case_key": item["case_key"],
                           "candidate": candidate("blocked"), "evidence_ids": []})
        with patch("casebook.ai.case_execution.codex_path", return_value="/fake/codex"), \
                patch.object(CodexAdapter, "execute", autospec=True, side_effect=agent) as execute:
            preview = self.post("batches/preview", self.selection)
            body = {"selection": self.selection, "inputs": preview["inputs"]}
            started = self.post("batches", body, **{"Idempotency-Key": "rerun"})
            result = self.wait(started["id"])
            repeated = self.post("batches", body, **{"Idempotency-Key": "rerun"})
            self.assertEqual(repeated["id"], result["id"])
            self.assertEqual(execute.call_count, 1)
        self.assertEqual(len(seen), 3)
        for old, item in zip(previous["items"], result["items"]):
            self.assertEqual(item["state"], "candidate")
            self.assertEqual(item["preview"]["record"], old["record"])
            self.assertNotEqual(item["record"]["id"], old["record"]["id"])
        official = self.client.get("/api/test-runs/" + self.run_id).json
        self.assertFalse(official["results"])

    def test_stale_replace_preview_does_not_reject_other_candidates(self):
        previous = self.seed_candidates()
        with patch("casebook.ai.case_execution.codex_path", return_value="/fake/codex"), \
                patch.object(CodexAdapter, "execute") as execute:
            preview = self.post("batches/preview", self.selection)
            first = previous["items"][0]
            self.post("cases/review", {"selection": first["selection"], "id": first["record"]["id"], "accept": False})
            response = self.client.post("/api/ai/batches", json={
                "selection": self.selection, "inputs": preview["inputs"], "replace_pending": True,
            }, headers={**self.headers, "Idempotency-Key": "stale-rerun"})
            self.assertEqual(response.status_code, 409)
            execute.assert_not_called()
            fresh = self.post("batches/preview", self.selection)
        self.assertEqual([item["preview"]["record"]["state"] for item in fresh["items"]],
                         ["rejected", "candidate", "candidate"])

    def test_legacy_pending_errors_recover_saved_candidate_for_review(self):
        previous = self.seed_candidates()
        store = CaseBatches(CaseExecution(SettingsStore(self.root), None, None, None, None))
        for item in previous["items"]:
            item["preview"]["record"] = item.pop("record")
            item.update(state="error", code="candidate_pending", error="Review the existing candidate first.")
            item.pop("candidate_id", None)
        store.save(previous)
        restored = self.client.get("/api/ai/batches/" + previous["id"]).json
        for item in restored["items"]:
            self.assertEqual(item["state"], "candidate")
            self.assertTrue(item["existing_candidate"])
            self.assertNotIn("error", item)

    def test_partial_checkpoints_survive_agent_failure(self):
        def agent(_adapter, _exe, directory, *_args, **_kwargs):
            manifest = json.loads((directory / "manifest.json").read_text())
            key = manifest["cases"][1]["case_key"]
            response = call_batch(directory, {"action": "submit", "case_key": key,
                                  "candidate": candidate("blocked"), "evidence_ids": []})
            self.assertNotIn("error", response)
            raise AIError("agent_exit", "Fixture interrupted the Agent.")
        with patch("casebook.ai.case_execution.codex_path", return_value="/fake/codex"), \
                patch.object(CodexAdapter, "execute", autospec=True, side_effect=agent):
            started, _ = self.launch()
            result = self.wait(started["id"])
        self.assertEqual(result["state"], "interrupted")
        self.assertEqual([item["state"] for item in result["items"]], ["error", "candidate", "error"])
        self.assertEqual(result["items"][1]["record"]["candidate"]["status"], "blocked")

    def test_evidence_from_another_target_cannot_verify_a_case(self):
        batches = CaseBatches(CaseExecution(SettingsStore(self.root), None, None, None, None))
        from casebook.scanner import CasebookStore
        from casebook.runs import TestRunStore
        cases = CasebookStore(self.root, ["releases"])
        cases.refresh()
        batches.execution.cases = cases
        batches.execution.runs = TestRunStore(self.root)
        batch_id = "b" * 32
        with patch("casebook.ai.case_execution.codex_path", return_value="/fake/codex"):
            preview = batches.preview(self.selection)
            batches.save({"id": batch_id, "state": "running", "stop_requested": False,
                          "items": [{**item, "state": "queued"} for item in preview["items"]]})
            directory = batches.path(batch_id).with_suffix("")
            directory.mkdir()
            session = AgentBatch(batches, batch_id, directory)
            session.prepare()
        first, second = list(session.tasks)[:2]
        evidence_id = session.receipt(first, {"observed": True})
        session.tasks[second]["scope"] = ("tool", "different-target")
        with self.assertRaises(AIError):
            session.action({"action": "submit", "case_key": second, "candidate": candidate(),
                            "evidence_ids": [evidence_id]})

    def test_stop_signals_the_single_agent_and_preserves_checkpoints(self):
        entered, finish = Event(), Event()
        def agent(_adapter, _exe, _directory, _prompt, _schema, _env, cancel, _emit, **_kwargs):
            entered.set()
            finish.wait(3)
            self.assertTrue(cancel())
            raise AIError("cancelled", "Fixture stopped.")
        with patch("casebook.ai.case_execution.codex_path", return_value="/fake/codex"), \
                patch.object(CodexAdapter, "execute", autospec=True, side_effect=agent):
            started, _ = self.launch()
            try:
                self.assertTrue(entered.wait(2))
                stopped = self.post("batches/" + started["id"] + "/stop", {})
                self.assertTrue(stopped["stop_requested"])
                self.assertEqual(stopped["state"], "running")
            finally:
                finish.set()
            result = self.wait(started["id"])
        self.assertEqual(result["state"], "stopped")
        self.assertEqual([item["state"] for item in result["items"]], ["cancelled"] * 3)

    def test_changed_preview_and_duplicate_cases_are_rejected(self):
        duplicate = {**self.selection, "cases": self.selection["cases"] * 2}
        response = self.client.post("/api/ai/batches/preview", json=duplicate, headers=self.headers)
        self.assertEqual(response.status_code, 400)
        preview = self.post("batches/preview", self.selection)
        store = SettingsStore(self.root)
        store.update(store.public()["revision"], {"agents": {"codex": {"adapter": "codex"}}})
        response = self.client.post("/api/ai/batches", json={"selection": self.selection, "inputs": preview["inputs"]},
                                    headers={**self.headers, "Idempotency-Key": "changed"})
        self.assertEqual(response.status_code, 409)

    def test_abandoned_batch_is_marked_interrupted_without_replay(self):
        execution = CaseExecution(SettingsStore(self.root), None, None, None, None)
        batches = CaseBatches(execution)
        batch_id = "a" * 32
        batches.save({"id": batch_id, "state": "running", "stop_requested": False,
                      "items": [{"state": "queued"}, {"state": "running"}]})
        result = self.client.get("/api/ai/batches/" + batch_id).json
        self.assertEqual(result["state"], "interrupted")
        self.assertEqual([item["state"] for item in result["items"]], ["interrupted"] * 2)
