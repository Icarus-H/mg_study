"""合成数据验证学生决定与跨版本隔离。"""
import unittest
import test_notification_delivery as fixture
from datetime import timedelta
from sqlalchemy import select
import models as m
from services import fee_service as fee, lifecycle_service as life, workspace_service as ws
from services import document_ai_service as docs
from exceptions import ApiError


class Decisions(unittest.TestCase):
    session = fixture.DeliveryTest.session
    transport = fixture.DeliveryTest.transport
    charge = fixture.DeliveryTest.charge

    def setUp(self):
        fixture.DeliveryTest.setUp(self)
        self.responses = [fixture.reply("sent", log_id=key) for key in range(501,531)]

    def test_offer_repeat_reverse_and_school(self):
        offer = life.create_offer(self.db, self.manager, dict(student_id=1, school="A"))["offer"]
        act = lambda a: life.decide_offer(self.db, self.student, offer["id"], dict(decision=a, revision=1))
        self.assertEqual(act("accept")["offer"]["status"], "accepted")
        count = len(self.sent)
        act("accepted")
        self.assertEqual(count, len(self.sent))
        self.assertEqual(len(self.db.scalars(select(m.StudentPreDepartureItem)).all()), 3)
        with self.assertRaises(ApiError):
            act("decline")

    def test_forbidden_offer_decisions(self):
        for data in [dict(result_type="interview"), dict(acceptance_deadline=str(self.t.date()-timedelta(days=1))), {}]:
            item = life.create_offer(self.db, self.manager, dict(student_id=1, school="B", **data))["offer"]
            with self.assertRaises(ApiError):
                life.decide_offer(self.db, self.student, item["id"], dict(decision="decline", revision=2 if not data else 1))

    def test_ack_is_not_agreement(self):
        item = self.charge()
        k = item["id"]
        seen = fee.ack_charge(self.db, self.student, k)["charge"]
        with self.assertRaises(ApiError):
            fee.update_charge(self.db, self.manager, k, {"status":"paid", "revision":seen["revision"]})
        agreed = fee.ack_charge(self.db, self.student, k, dict(action="agree", revision=seen["revision"]))["charge"]
        new = fee.update_charge(self.db, self.manager, k, dict(amount="46.50", revision=agreed["revision"]))["charge"]
        self.assertFalse(new["student_ack"])
        self.assertEqual(new["status"], "notified")
        self.assertEqual(len(self.sent), 2)
        with self.assertRaises(ApiError):
            fee.ack_charge(self.db, self.student, k, dict(action="agree", revision=seen["revision"]))
        self.assertEqual(len(self.db.scalars(select(m.StudentDecision)).all()), 2)

    def test_two_loaded_versions_compete(self):
        item = life.create_offer(self.db, self.manager, dict(student_id=1, school="A"))["offer"]
        with self.session() as other:
            stale = other.get(m.StudentOffer, item["id"])
            life.decide_offer(self.db, self.student, item["id"], dict(decision="decline", revision=1))
            with self.assertRaises(ApiError):
                life.decide_offer(other, self.student, stale.id, dict(decision="accept", revision=1))
            other.rollback()
            self.assertEqual(other.get(m.StudentOffer, item["id"]).status, "declined")
        self.assertFalse(self.db.scalar(select(m.StudentPreDepartureItem.id)))

    def test_contract_racing_confirmation_and_price_change(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        c = fee.create_contract(self.db, self.manager, dict(student_id=1, service_name="申请",
                                total_amount="99.95", status="pending_student", currency="EUR"))["contract"]
        gate = Barrier(2)
        def write(action):
            with self.session() as db:
                old = db.get(m.StudentServiceContract, c["id"])
                gate.wait(timeout=10)
                try:
                    if action == "agree":
                        fee.confirm_contract(db,self.student,old.id,dict(action=action,revision=1))
                    else:
                        fee.update_contract(db,self.manager,old.id,dict(total_amount=120,revision=1))
                    return action
                except ApiError as exc:
                    db.rollback()
                    return exc.http_status
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(write, ["agree","price"]))
        self.assertEqual(results.count(409),1)
        # MySQL 可重复读下，清空 ORM 缓存不会结束创建合同后的旧快照。
        with self.session() as reader:
            row = reader.get(m.StudentServiceContract, c["id"])
            self.assertEqual(row.revision, 2)
            self.assertEqual(bool(row.student_confirmed), "agree" in results)
            self.assertEqual(float(row.final_amount), 99.95 if "agree" in results else 120)

    def test_contract_version_reset(self):
        c = fee.create_contract(self.db, self.manager, dict(student_id=1, service_name="申请", total_amount="99.95",
                                status="pending_student", currency="EUR"))["contract"]
        k = c["id"]
        a = fee.confirm_contract(self.db, self.student, k, dict(action="agree", revision=1))["contract"]
        with self.assertRaises(ApiError):
            fee.update_contract(self.db, self.manager, k, dict(revision=1, final_amount=200))
        b = fee.update_contract(self.db, self.manager, k, dict(revision=a["revision"], contains=["新服务"]))["contract"]
        self.assertFalse(b["student_confirmed"])
        self.assertEqual(b["status"], "pending_student")
        self.assertEqual(fee.fees_overview(self.db,1)["summary"]["by_currency"]["EUR"]["contract"], "99.95")

    def test_catalog_and_due(self):
        for value in (["文书"], "文书"):
            item = fee.create_service(self.db, self.manager, dict(name="套餐",service_code=str(value),deliverables=value))
            self.assertEqual(item["service"]["deliverables"], ["文书"])
        with self.assertRaises(ApiError):
            fee.create_service(self.db, self.manager, dict(name="套餐",service_code="bad",deliverables=[{}]))
        self.task.status = "done"
        self.task.completed_at = self.task.due_at = self.t - timedelta(days=1)
        self.db.add_all([m.StudentApplicationTask(student_id=1,title="任务",owner_id=1,due_at=self.task.due_at) for _ in range(9)])
        self.db.commit()
        self.assertEqual(fee.quality_metrics(self.db,self.manager)["kpis"]["task_on_time_rate"], .1)

    def test_consent_required(self):
        draft = dict(student_id=1,email_address="a@example.org")
        with self.assertRaises(ApiError):
            ws.create_email_auth(self.db,self.manager,dict(**draft,authorization_status="authorized"))
        k = ws.create_email_auth(self.db,self.manager,draft)["email_auth"]["id"]
        with self.assertRaises(ApiError):
            ws.update_email_auth(self.db,self.manager,k,dict(authorization_status="authorized"))
        ws.update_email_auth(self.db,self.student,k,dict(authorization_status="authorized",revision=1))
        data = dict(student_id=1,related_email_id=k,subject="录取")
        ws.create_email_digest(self.db,self.manager,data)
        ws.update_email_auth(self.db,self.manager,k,dict(authorization_scope="扩大"))
        with self.assertRaises(ApiError):
            ws.create_email_digest(self.db,self.manager,data)
        ws.update_email_auth(self.db,self.student,k,dict(authorization_status="revoked"))
        with self.assertRaises(ApiError):
            ws.create_email_digest(self.db,self.manager,data)

    def test_accept_delivered_once(self):
        k = life.create_deliverable(self.db,self.manager,dict(student_id=1,stage="planning",title="方案"))["deliverable"]["id"]
        with self.assertRaises(ApiError):
            life.accept_deliverable(self.db,self.student,k)
        life.deliver(self.db,self.manager,k)
        life.accept_deliverable(self.db,self.student,k)
        count = len(self.sent)
        life.accept_deliverable(self.db,self.student,k)
        self.assertEqual(count,len(self.sent))

    def test_no_draft_or_stale_declaration(self):
        for k,status,current in [(1,"ai_draft",0),(2,"pending_student",0),(3,"rejected",1),(4,"pending_student",1)]:
            self.db.add(m.StudentDocument(id=k,student_id=1,title=str(k),doc_type="ps",content="test",uploaded_by=2,
                                           ai_generated=1,status=status,is_current=current))
        self.db.commit()
        items = docs.list_ai_documents(self.db,self.student,include_drafts=True)["items"]
        self.assertNotIn(1, [i["id"] for i in items])
        for k in (1,2,3):
            with self.assertRaises(ApiError):
                docs.submit_authenticity_declaration(self.db,self.student,dict(target_type="document",target_id=k))
