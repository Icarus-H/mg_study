"""A3 授权、文书查看与会签。仅用内存数据库，替换通知和外部审计。"""
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import Integer, MetaData, create_engine, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import Base
from deps import AuthUser, get_guardian_scopes
from exceptions import ApiError
from models import (
    ApplicationProgress, StudentProgressEvent, StudentDocument, StudentDocumentConfirmation, StudentGuardianAuthorization,
    StudentInfo, SysUser,
)
from routers import ops
from services import ops_service, progress_service as progress, workspace_service as ws
from utils import now


class GuardianAccessTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        schema = MetaData()
        for table in Base.metadata.sorted_tables:
            copy = table.to_metadata(schema)
            if "id" in copy.c and copy.c.id.primary_key:
                copy.c.id.type = Integer()
        schema.create_all(engine)
        self.db = Session(engine, autoflush=False, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.student = AuthUser(11, "one", "One", "student", "student", "student")
        self.parent = AuthUser(22, "parent", "Parent", "parent", "parent", "parent")
        self.auth = StudentGuardianAuthorization(id=1, student_id=1, guardian_user_id=22)
        self.doc = StudentDocument(id=1, student_id=1, title="PS", status="pending_student")
        self.db.add_all([
            StudentInfo(id=1, user_id=11, student_no="S1"),
            StudentInfo(id=2, user_id=12, student_no="S2"),
            SysUser(id=22, username="parent", real_name="Parent", user_type="parent"),
            SysUser(id=23, username="other", real_name="Other", user_type="parent"),
            self.auth, self.doc,
        ])
        self.db.commit()
        for module in (progress, ops_service):
            for name in ("notify_send", "audit_write_or_raise"):
                mocked = patch.object(module, name)
                mocked.start()
                self.addCleanup(mocked.stop)

    def change(self, **fields):
        return ws.update_guardian_scope(self.db, self.student, 1, fields)

    def sign(self, user, action="confirm"):
        return progress.confirm_document(self.db, user, 1, action=action)

    def authorize_signer(self):
        self.change(visible_scopes=["documents"], can_confirm_documents=True)
        self.assertEqual(self.sign(self.student)["status"], "pending_guardian")

    def test_unconfigured_and_cleared_stay_closed(self):
        for state in ("unconfigured", "cleared"):
            if state == "cleared":
                self.change(visible_scopes=[])
            self.assertEqual(get_guardian_scopes(self.db, 22, 1), [])
            self.assertEqual(ws.list_guardian_authorizations(self.db, self.student)["items"][0]["state"], state)
            self.assertEqual(ops.my_children(self.parent, self.db)["data"]["total"], 0)
            with self.assertRaises(ApiError):
                ops.child_overview(1, self.parent, self.db)

    def test_progress_only(self):
        self.change(visible_scopes=["progress"])
        self.assertNotIn("documents", ops.child_overview(1, self.parent, self.db)["data"])
        with self.assertRaises(ApiError):
            progress.list_documents(self.db, self.parent, student_id=1)
        self.assertEqual(progress.list_documents(self.db, self.parent)["total"], 0)
        self.assertEqual(self.sign(self.student)["status"], "confirmed")
        progress.notify_send.assert_not_called()

    def test_document_read_alone(self):
        self.change(visible_scopes=["documents"])
        self.assertEqual(progress.list_documents(self.db, self.parent)["total"], 1)
        with self.assertRaises(ApiError):
            progress.list_progress(self.db, self.parent, student_id=1)
        self.assertEqual(self.sign(self.student)["status"], "confirmed")
        self.assertFalse(self.doc.guardian_confirmed)

    def test_explicit_confirmation_once(self):
        self.authorize_signer()
        self.assertTrue(ops.child_overview(1, self.parent, self.db)["data"]["can_confirm_documents"])
        self.assertEqual(self.sign(self.parent)["status"], "confirmed")
        with self.assertRaises(ApiError):
            self.sign(self.parent)
        self.assertEqual(len(self.db.scalars(select(StudentDocumentConfirmation)).all()), 2)

    def test_only_signer_can_return_a_document(self):
        self.authorize_signer()
        self.db.add(StudentGuardianAuthorization(id=2, student_id=1, guardian_user_id=23,
                                                 visible_scopes=["documents"]))
        self.db.commit()
        reader = AuthUser(23, "other", "Other", "parent", "parent", "parent")
        with self.assertRaises(ApiError):
            self.sign(reader, "reject")
        self.assertEqual(self.doc.status, "pending_guardian")
        self.assertEqual(self.sign(self.parent, "reject")["status"], "rejected")

    def test_clear_recalculates_without_auto_signing(self):
        self.authorize_signer()
        self.change(visible_scopes=[])
        self.assertEqual(self.doc.status, "pending_student")
        self.assertFalse(self.doc.guardian_confirmed)
        self.assertEqual(len(self.db.scalars(select(StudentDocumentConfirmation)).all()), 1)
        self.change(visible_scopes=["documents"])
        self.assertEqual(self.sign(self.student)["status"], "confirmed")

    def test_student_revoke_is_terminal(self):
        self.authorize_signer()
        self.change(status="revoked")
        self.assertEqual(self.doc.status, "pending_student")
        for body in (dict(status="active"), dict(visible_scopes=["documents"])):
            with self.assertRaises(ApiError):
                self.change(**body)

    def test_manager_revocation_recalculates(self):
        self.authorize_signer()
        manager = AuthUser(33, "manager", "Manager", "employee", "manager", "manager")
        ops_service.revoke_guardian(self.db, manager, 1)
        self.assertEqual(self.doc.status, "pending_student")

    def test_expiry_blocks_immediately_and_scan_is_idempotent(self):
        self.authorize_signer()
        self.auth.expires_at = now() - timedelta(minutes=1)
        self.db.commit()
        with self.assertRaises(ApiError):
            self.sign(self.parent)
        with self.assertRaises(ApiError):
            self.change(visible_scopes=["progress"])
        self.assertEqual(progress.scan_guardian_pending(self.db)["reopened"], 1)
        self.assertEqual(progress.scan_guardian_pending(self.db)["reopened"], 0)
        self.assertEqual(self.doc.status, "pending_student")

    def test_another_signer_keeps_pending(self):
        self.authorize_signer()
        self.db.add(StudentGuardianAuthorization(id=2, student_id=1, guardian_user_id=23,
                                                 visible_scopes=["documents"], scope="read_confirm"))
        self.db.commit()
        self.change(can_confirm_documents=False)
        self.assertEqual(self.doc.status, "pending_guardian")
        with self.assertRaises(ApiError):
            self.sign(self.parent)
        other = AuthUser(23, "other", "Other", "parent", "parent", "parent")
        self.assertEqual(self.sign(other)["status"], "confirmed")

    def test_invalid_changes_fail_without_expanding_scope(self):
        self.change(visible_scopes=["progress"])
        for body in ({}, {"visible_scopes": "documents"}, {"visible_scopes": ["unknown"]},
                     {"can_confirm_documents": True}, {"can_confirm_documents": "false"},
                     {"status": "active"}, {"scope": "read_confirm"}):
            with self.subTest(body=body), self.assertRaises(ApiError):
                self.change(**body)
            self.assertEqual(get_guardian_scopes(self.db, 22, 1), ["progress"])
        other = AuthUser(12, "two", "Two", "student", "student", "student")
        with self.assertRaises(ApiError):
            ws.update_guardian_scope(self.db, other, 1, {"visible_scopes": ["documents"]})

    def test_revocation_cannot_reactivate_older_permissions(self):
        self.change(visible_scopes=["documents"], can_confirm_documents=True)
        self.db.add(StudentGuardianAuthorization(
            id=2, student_id=1, guardian_user_id=22, status="revoked",
        ))
        self.db.commit()
        self.assertEqual(get_guardian_scopes(self.db, 22, 1), [])
        self.assertEqual(ops.my_children(self.parent, self.db)["data"]["total"], 0)
        self.assertEqual(progress.list_documents(self.db, self.parent)["total"], 0)
        self.assertEqual(self.sign(self.student)["status"], "confirmed")

    def test_signing_cannot_be_granted_to_a_student_account(self):
        self.db.add(SysUser(id=31, username="bad", real_name="Bad", user_type="student"))
        self.auth.guardian_user_id = 31
        self.db.commit()
        with self.assertRaises(ApiError):
            self.change(visible_scopes=["documents"], can_confirm_documents=True)

    def test_scopes_match_overview_and_list(self):
        self.change(visible_scopes=["progress", "progress"])
        self.assertEqual(ops.my_children(self.parent, self.db)["data"]["total"], 1)
        self.assertEqual(get_guardian_scopes(self.db, 22, 1), ["progress"])
        self.assertNotIn("documents", ops.child_overview(1, self.parent, self.db)["data"])

    def test_inactive_account_cannot_read(self):
        self.change(visible_scopes=["documents"])
        self.db.get(SysUser, 22).status = "disabled"
        self.db.commit()
        self.assertEqual(ops.my_children(self.parent, self.db)["data"]["total"], 0)
        with self.assertRaises(ApiError):
            ops.child_overview(1, self.parent, self.db)
        self.assertEqual(progress.list_documents(self.db, self.parent)["total"], 0)

    def test_old_relation_cannot_be_edited_after_replacement(self):
        self.db.add(StudentGuardianAuthorization(id=2, student_id=1, guardian_user_id=22))
        self.db.commit()
        with self.assertRaises(ApiError):
            self.change(visible_scopes=["progress"])
        items = ws.list_guardian_authorizations(self.db, self.student)["items"]
        self.assertEqual([item["state"] for item in items], ["unconfigured", "superseded"])

    def test_application_counts_follow_separate_scopes(self):
        self.db.add(ApplicationProgress(id=1, student_id=1, target_school="A", stage="submitted",
                                        progress_detail="Progress", next_action="Next"))
        self.db.commit()
        for extra in ([], ["tasks"], ["materials"], ["progress"]):
            self.change(visible_scopes=["applications", *extra])
            app = ops.child_overview(1, self.parent, self.db)["data"]["applications"][0]
            self.assertEqual("task_total" in app, "tasks" in extra)
            self.assertEqual("material_total" in app, "materials" in extra)
            self.assertEqual("progress_detail" in app, "progress" in extra)
            self.assertNotIn("portal_url", app)

    def test_progress_alone_does_not_include_evidence(self):
        self.db.add(ApplicationProgress(id=1, student_id=1, target_school="A", stage="submitted"))
        self.db.add(StudentProgressEvent(id=1, progress_id=1, student_id=1, title="Update",
                                         evidence=["private-file"]))
        self.db.commit()
        self.change(visible_scopes=["progress"])
        overview = ops.child_overview(1, self.parent, self.db)["data"]["progress"]
        direct = progress.list_progress(self.db, self.parent)["items"]
        for result in (overview, direct):
            self.assertEqual(result[0]["events"][0]["title"], "Update")
            self.assertNotIn("private-file", str(result))

    def test_other_versions_untouched(self):
        self.authorize_signer()
        self.doc.is_current = 0
        self.db.commit()
        self.change(status="revoked")
        self.assertEqual(self.doc.status, "pending_guardian")


if __name__ == "__main__":
    unittest.main()
