import unittest
import test_notification_delivery as fixture
import models as m
from sqlalchemy import select
from services import workspace_service as ws, lifecycle_service as life, document_ai_service as docs
from services import student_events as events
from exceptions import ApiError


class Continuity(unittest.TestCase):
    session = fixture.DeliveryTest.session
    transport = fixture.DeliveryTest.transport

    def setUp(self):
        fixture.DeliveryTest.setUp(self)
        self.responses = [fixture.reply("sent",log_id=i) for i in range(200,230)]
        self.db.add_all([m.ApplicationProgress(id=i,student_id=1,target_school=str(i),stage="document_prep")
                         for i in (1,2)])
        self.db.commit()

    def test_two_schools(self):
        def create(school, prev=None):
            return ws.create_material(self.db,self.student,dict(application_id=school,title="成绩单",
                  material_type="transcript",content="说明",previous_id=prev))["material"]
        first, other = create(1),create(2)
        with self.assertRaises(ApiError):
            create(2,first["id"])
        current = create(1,first["id"])
        self.assertEqual(current["previous_id"],first["id"])
        self.assertTrue(self.db.get(m.StudentMaterial,other["id"]).is_current)
        with self.assertRaises(ApiError):
            create(1,first["id"])

    def make_request(self):
        draft = ws.create_email_auth(self.db, self.manager, dict(
            student_id=1, application_id=1, email_address="test@example.org"))["email_auth"]
        ws.update_email_auth(self.db, self.student, draft["id"], dict(
            revision=1, authorization_status="authorized"))
        return ws.create_email_digest(self.db, self.manager, dict(
            student_id=1, application_id=1, related_email_id=draft["id"], category="material",
            subject="补交成绩单", action_required=True, due_at="2030-07-08 12:00:00"))["digest"]

    def test_read_receipt_belongs_to_student(self):
        digest = self.make_request()
        with self.assertRaises(ApiError):
            ws.ack_email_digest(self.db, self.manager, digest["id"])
        ws.ack_email_digest(self.db, self.student, digest["id"])
        ws.ack_email_digest(self.db, self.student, digest["id"])
        receipts = self.db.scalars(select(m.StudentOperationLog).filter_by(
            target_table="student_email_digest", action="ack", target_id=digest["id"])).all()
        self.assertEqual(len(receipts), 1)
        self.assertEqual(self.db.get(m.StudentApplicationTask, digest["task_id"]).status, "todo")

    def test_material_return_reopens_own_task(self):
        key = self.make_request()["task_id"]
        doc = ws.create_material(self.db, self.student, dict(task_id=key, title="成绩单", content="说明"))["material"]
        self.assertEqual(ws.complete_own(self.db, self.student, key, {})["status"], "done")
        ws.verify_material(self.db, self.manager, doc["id"], dict(verify_status="issue", verify_note="补末页"))
        task = self.db.get(m.StudentApplicationTask, key)
        self.assertEqual(task.status, "todo")
        self.assertIsNone(task.completed_at)
        with self.assertRaises(ApiError):
            ws.complete_own(self.db, self.student, key, {})
        nxt = ws.create_material(self.db, self.student, dict(previous_id=doc["id"], title="成绩单", content="含末页"))["material"]
        self.assertEqual(nxt["task_id"], key)
        self.assertEqual(ws.complete_own(self.db, self.student, key, {})["status"], "done")
        self.assertEqual(self.db.get(m.StudentMaterial, doc["id"]).verify_note, "补末页")

    def test_handover_changes_only_outgoing_assignments_and_recall(self):
        from services import progress_service, recall_service
        self.db.add(m.SysRole(id=9, role_code="sales", role_name="顾问"))
        for key in (11, 12, 13):
            self.db.add(m.SysUser(id=key, role_id=9, username=f"s{key}", real_name="顾问",
                                  user_type="employee", status="normal"))
        self.db.get(m.ApplicationProgress, 1).handler_id = 11
        self.db.get(m.ApplicationProgress, 2).handler_id = 13
        self.db.add(m.StudentTeamMember(student_id=1, user_id=11, team_role="main_consultant", is_primary=1))
        self.db.add(m.StudentConsultantHandover(id=42, student_id=1, from_user_id=11, to_user_id=12))
        self.task.owner_id = 11
        self.db.commit()
        student = self.db.get(m.StudentInfo, 1)
        self.assertEqual(recall_service._owner(self.db, student, "consultant"), 11)
        self.approved = False
        with self.assertRaises(fixture.clients.AuditError):
            progress_service.accept_consultant_handover(self.db, self.manager, 42)
        self.db.rollback()
        self.assertEqual(recall_service._owner(self.db, student, "consultant"), 11)
        self.assertEqual(self.db.get(m.StudentConsultantHandover, 42).status, "pending")
        self.approved = True
        progress_service.accept_consultant_handover(self.db, self.manager, 42)
        self.assertEqual(self.db.get(m.ApplicationProgress, 1).handler_id, 12)
        self.assertEqual(self.db.get(m.ApplicationProgress, 2).handler_id, 13)
        self.assertEqual(self.task.owner_id, 12)
        self.assertEqual(recall_service._owner(self.db, student, "consultant"), 12)

    def test_minutes(self):
        self.db.add(m.StudentCommunicationRecord(id=1,title="纪要",student_id=1,ai_summary_confirmed=1,
                                                  todos=["交材料","交材料","回电"]))
        self.db.commit()
        self.assertEqual(len(ws.extract_todos_to_tasks(self.db,self.manager,1)["created"]),2)
        self.assertEqual(ws.extract_todos_to_tasks(self.db,self.manager,1)["created"],[])
        self.assertEqual([r["title"] for r in events.history(self.db,self.student)["items"] if r["target"]=="task"],
                         [self.task.title])

    def test_links(self):
        for row,kind in [(self.task,"task"),(self.deadline,"academic_deadline"),
                          (m.StudentOffer(student_id=1,school="校"),"offer"),
                          (m.StudentChargeItem(student_id=1,item_name="费"),"student_charge_item"),
                          (m.StudentGuardianAuthorization(student_id=1,guardian_user_id=21),"student_guardian_authorization"),
                          (m.StudentDocument(student_id=1,title="文书",doc_type="ps",status="pending_student"),"student_document"),
                          (m.StudentMaterial(student_id=1,title="材料"),"material")]:
            self.db.add(row)
            self.db.flush()
            link=events.link(self.db,None,kind,"",row.id)
            self.assertIn("version=",link)
            self.assertFalse(events.resolve(self.db,self.student,kind,row.id,events.version(kind,row))["changed"])
            self.assertTrue(events.resolve(self.db,self.student,kind,row.id,"old")["changed"])
        self.task.student_visible=0
        self.db.commit()
        self.db.add(m.StudentInfo(id=2,user_id=10,student_no="S2"))
        self.db.commit()
        other=fixture.AuthUser(10,"student2","T","student","student","student")
        with self.assertRaises(ApiError):
            events.resolve(self.db,other,"offer",1,"old")
        with self.assertRaises(ApiError):
            events.resolve(self.db,self.student,"task",self.task.id,"old")
        with self.assertRaises(ApiError):
            ws.complete_own(self.db,self.student,self.task.id,{})

    def test_archive_and_stage(self):
        self.db.get(m.ApplicationProgress,1).stage="enrolled"
        self.db.add(m.StudentOffer(student_id=1,school="B",result_type="reject"))
        self.db.commit()
        stage=life.get_lifecycle(self.db,self.student)["lifecycle"]
        self.assertEqual((stage["stage_count"],stage["suggested_stage"]),(6,"overseas_growth"))
        self.assertTrue(ws.get_archive(self.db,self.student)["generated_at"])

    def test_evidence_changes(self):
        key=docs._evidence(self.db,1)
        self.db.add(m.StudentCompetitivenessAnalysis(student_id=1,result={"basis_version":key}))
        self.db.commit()
        self.db.add(m.StudentScore(student_id=1,course_name="课程",score=0))
        self.db.commit()
        self.assertTrue(docs.list_analyses(self.db,self.student)["items"][0]["needs_review"])
        with self.assertRaises(ApiError):
            docs.confirm_analysis(self.db,self.manager,1)
