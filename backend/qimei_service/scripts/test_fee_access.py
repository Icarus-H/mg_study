"""费用数据隔离回归。只使用内存 SQLite，不启动服务或访问业务数据。"""
import sys
import unittest
from pathlib import Path

from sqlalchemy import Integer, MetaData, create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import Base
from deps import AuthUser
from exceptions import ApiError
from models import StudentChargeItem, StudentInfo, StudentSatisfaction, StudentServiceContract
from routers import fees


class FeeAccessTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        # SQLite 的自增主键必须为 INTEGER，仅调整测试表副本。
        schema = MetaData()
        for table in Base.metadata.sorted_tables:
            copy = table.to_metadata(schema)
            if "id" in copy.c and copy.c.id.primary_key:
                copy.c.id.type = Integer()
        schema.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.student = AuthUser(11, "one", "One", "student", "student", "student")
        self.staff = AuthUser(20, "staff", "Staff", "employee", "sales", "sales")
        self.db.add_all([
            StudentInfo(id=1, user_id=11, student_no="A", class_teacher_id=20),
            StudentInfo(id=2, user_id=12, student_no="B"),
            StudentInfo(id=3, user_id=13, student_no="C"),
            StudentServiceContract(id=1, student_id=1, service_name="A", final_amount=1200),
            StudentServiceContract(id=2, student_id=2, service_name="B", final_amount=500),
            StudentChargeItem(id=1, student_id=1, item_name="A", amount=125),
            StudentChargeItem(id=2, student_id=2, item_name="B", amount=800),
            StudentSatisfaction(id=1, student_id=1, score=5),
            StudentSatisfaction(id=2, student_id=2, score=1),
        ])
        self.db.commit()

    def test_self_without_id_matches_explicit_self(self):
        data = fees.fees_overview(user=self.student, db=self.db)["data"]
        self.assertEqual(data, fees.fees_overview(1, self.student, self.db)["data"])
        self.assertEqual([c["student_id"] for c in data["contracts"]], [1])
        self.assertEqual([c["student_id"] for c in data["charges"]], [1])
        self.assertEqual(data["summary"]["contract_final_total"], 1200)
        self.assertEqual(data["summary"]["charge_total"], 125)
        self.assertEqual(data["summary"]["avg_satisfaction"], 5)

    def test_no_records(self):
        user = AuthUser(13, "three", "Three", "student", "student", "student")
        data = fees.fees_overview(user=user, db=self.db)["data"]
        self.assertEqual(data["contracts"], [])
        self.assertEqual(data["charges"], [])
        self.assertEqual(data["summary"]["charge_total"], 0)

    def test_other_student_denied_before_querying_bill(self):
        for endpoint in (fees.fees_overview, fees.list_contracts, fees.list_charges, fees.list_satisfaction):
            for user in (self.student, self.staff):
                with self.subTest(endpoint=endpoint.__name__, user=user.id):
                    with self.assertRaises(ApiError) as error:
                        endpoint(2, user, self.db)
                    self.assertEqual(error.exception.http_status, 403)

    def test_metrics_only_include_accessible_students(self):
        for sid in (None, 1):
            data = fees.quality_metrics(sid, self.staff, self.db)["data"]
            self.assertEqual(data["kpis"]["avg_satisfaction"], 5)
        with self.assertRaises(ApiError) as error:
            fees.quality_metrics(2, self.staff, self.db)
        self.assertEqual(error.exception.http_status, 403)

    def test_unassigned_staff_has_no_metrics(self):
        user = AuthUser(21, "other", "Other", "employee", "sales", "sales")
        data = fees.quality_metrics(None, user, self.db)["data"]
        self.assertIsNone(data["kpis"]["avg_satisfaction"])
        self.assertFalse(any(data["counts"].values()))


if __name__ == "__main__":
    unittest.main()
