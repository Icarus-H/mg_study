"""M1-01/M1-02 测试：多格式输入解析、模板、语音、导入与规则+LLM 双通道合并抽取。"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.db import Database
from backend.zenan_service.main import create_app
from backend.zenan_service.services.asr_client import AsrResult
from backend.zenan_service.services.dify_extract_client import LlmExtractResult
from backend.zenan_service.services.extraction_service import ExtractionService
from backend.zenan_service.services.profile_fields import normalize_field
from backend.zenan_service.services.source_service import SourceService


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=True,
        database_url="",
        db_fallback_to_sqlite=True,
        data_dir=tmp_path,
    )
    # 旧用例在隔离 SQLite 中验证业务规则；鉴权开关由 test_auth.py 单独覆盖。
    base.setdefault("auth_required", False)
    base.update(overrides)
    return Settings(**base)


def make_docx(paragraphs: list[str]) -> bytes:
    body = "".join(
        f"<w:p><w:r><w:t>{p.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')}</w:t></w:r></w:p>"
        for p in paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        zf.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
        zf.writestr("word/document.xml", document)
    return buf.getvalue()


def make_xlsx(rows: list[list[str]]) -> bytes:
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    row_xml = []
    for r_idx, row in enumerate(rows, start=1):
        cells = []
        for c_idx, val in enumerate(row):
            col = chr(ord("A") + c_idx)
            text = str(val).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            cells.append(f'<c r="{col}{r_idx}" t="inlineStr"><is><t>{text}</t></is></c>')
        row_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<worksheet xmlns="{ns}"><sheetData>{"".join(row_xml)}</sheetData></worksheet>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="客户信息" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)
    return buf.getvalue()


class FakeLlm:
    def __init__(self, result: LlmExtractResult):
        self.result = result
        self.calls = 0
        self.last_text = ""

    def extract(self, text: str, *, operator_id: str | None = None) -> LlmExtractResult:
        self.calls += 1
        self.last_text = text
        return self.result


class FakeAsr:
    def __init__(self, result: AsrResult):
        self.result = result
        self.calls = 0

    def transcribe(self, content: bytes, filename: str, *, operator_id: str | None = None) -> AsrResult:
        self.calls += 1
        return self.result


def test_text_source_and_extract_flow(tmp_path: Path):
    settings = make_settings(tmp_path)
    app = create_app(settings=settings)
    client = TestClient(app)
    text = "姓名：李雷\n手机号：13800138000\n学历：本科在读\n意向国家：德国\n预算：10-15万/年\n雅思：6.5"
    resp = client.post("/api/zenan/sources/text", json={"content": text, "operator_id": "7"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0
    src = body["data"]
    assert src["source_type"] == "text"
    assert src["parse_status"] == "success"
    result = src["parse_result"]
    assert result["fields_rule"]["phone"]["value"] == "138****8000"
    assert result["fields_rule"]["name"]["value"] == "李雷"
    assert result["fields_rule"]["education"]["value"] == "bachelor_student"
    assert result["fields_rule"]["intended_country"]["value"] == "德国"
    assert result["fields_rule"]["budget"]["value"]["min_rmb"] == 100000
    assert result["fields_rule"]["budget"]["value"]["max_rmb"] == 150000
    assert result["fields_rule"]["budget"]["value"]["period"] == "year"
    assert result["fields_rule"]["ielts"]["value"] == 6.5

    # source_id 抽取（MOCK 模式下 LLM 通道不调用）
    resp = client.post("/api/zenan/extraction/extract", json={"source_id": src["id"]})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["meta"]["llm_status"] == "mock"
    assert data["fields"]["phone"]["value"] == "138****8000"
    assert data["fields"]["phone"]["sources"] == ["rule"]
    assert data["fields"]["name"]["status"] == "extracted"
    assert data["fields"]["email"]["status"] == "missing"
    assert "email" in data["missing_fields"]
    assert data["needs_review"] is False
    assert data["fields"]["phone"]["evidence"][0]["segment_index"] == 1

    # 列表与详情
    resp = client.get("/api/zenan/sources", params={"operator_id": "7"})
    assert resp.status_code == 200
    assert resp.json()["data"]["total"] == 1
    resp = client.get(f"/api/zenan/sources/{src['id']}")
    assert resp.status_code == 200
    assert resp.json()["data"]["id"] == src["id"]


def test_text_extract_validation(tmp_path: Path):
    client = TestClient(create_app(settings=make_settings(tmp_path)))
    resp = client.post("/api/zenan/extraction/extract", json={})
    assert resp.status_code == 400
    assert resp.json()["code"] == 4001
    resp = client.post("/api/zenan/sources/text", json={"content": "   "})
    assert resp.status_code == 400
    resp = client.get("/api/zenan/sources/999")
    assert resp.status_code == 404
    assert resp.json()["code"] == 4040


def make_resume_docx() -> bytes:
    return make_docx(["姓名：王芳", "院校：浙江大学", "专业：计算机", "GPA：3.6/4.0"])


def test_document_docx_upload(tmp_path: Path):
    client = TestClient(create_app(settings=make_settings(tmp_path)))
    resp = client.post(
        "/api/zenan/sources/file",
        files={"file": ("resume.docx", make_resume_docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        data={"operator_id": "8"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["source_type"] == "manual"
    assert data["file_name"] == "resume.docx"
    fields = data["parse_result"]["fields_rule"]
    assert fields["name"]["value"] == "王芳"
    assert fields["school"]["value"] == "浙江大学"
    assert fields["major"]["value"] == "计算机"
    assert fields["gpa"]["value"] == 3.6
    assert fields["gpa_scale"]["value"] == 4.0
    assert data["parse_result"]["meta"]["file_format"] == "docx"


def test_document_pdf_error_persisted(tmp_path: Path):
    client = TestClient(create_app(settings=make_settings(tmp_path)))
    resp = client.post(
        "/api/zenan/sources/file",
        files={"file": ("bad.pdf", b"not a pdf", "application/pdf")},
    )
    assert resp.status_code == 400
    body = resp.json()
    assert body["code"] == 4001
    sid = body["data"]["source_id"]
    assert sid
    resp = client.get(f"/api/zenan/sources/{sid}")
    assert resp.status_code == 200
    assert resp.json()["data"]["parse_status"] == "failed"
    assert resp.json()["data"]["parse_error"]


def test_excel_and_csv_upload_and_parse(tmp_path: Path):
    settings = make_settings(tmp_path)
    client = TestClient(create_app(settings=settings))
    xlsx = make_xlsx(
        [
            ["姓名", "手机号", "学历", "意向国家", "备注"],
            ["张三", "13800138000", "本科在读", "德国", "想申请硕士"],
            ["李四", "13900139000", "大专毕业", "新加坡", ""],
        ]
    )
    resp = client.post(
        "/api/zenan/sources/file",
        files={"file": ("leads.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"operator_id": "9"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["source_type"] == "excel"
    assert data["total"] == 2
    first = data["items"][0]
    assert first["row_number"] == 2
    assert first["fields"]["name"]["value"] == "张三"
    assert first["fields"]["phone"]["value"] == "138****8000"
    assert first["fields"]["education"]["value"] == "bachelor_student"
    assert first["fields"]["intended_country"]["value"] == "德国"

    # 单行 source 详情
    resp = client.get(f"/api/zenan/sources/{first['source_id']}")
    assert resp.status_code == 200
    detail = resp.json()["data"]
    assert detail["source_type"] == "excel"
    assert detail["parse_result"]["record"]["姓名"] == "张三"
    assert detail["parse_result"]["meta"]["row_number"] == 2

    # 批量规则抽取
    ids = [item["source_id"] for item in data["items"]]
    resp = client.post("/api/zenan/extraction/parse-excel", json={"source_ids": ids})
    assert resp.status_code == 200, resp.text
    results = resp.json()["data"]["results"]
    assert results[0]["row_number"] == 2
    assert results[0]["fields"]["phone"]["value"] == "138****8000"
    assert results[1]["fields"]["name"]["value"] == "李四"
    assert results[1]["fields"]["education"]["value"] == "college_graduated"

    # CSV 上传
    csv_content = "姓名,手机号,意向国家\n王五,13700137000,新加坡\n".encode("utf-8-sig")
    resp = client.post(
        "/api/zenan/sources/file",
        files={"file": ("leads.csv", csv_content, "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    csv_data = resp.json()["data"]
    assert csv_data["total"] == 1
    assert csv_data["items"][0]["fields"]["name"]["value"] == "王五"
    assert csv_data["items"][0]["fields"]["intended_country"]["value"] == "新加坡"

    # 批量文本规则抽取不调 LLM
    resp = client.post("/api/zenan/extraction/batch", json={"texts": ["姓名：赵六 手机号：13600136000", "姓名：钱七\n预算：5-8万/年"]})
    assert resp.status_code == 200, resp.text
    batch = resp.json()["data"]
    assert batch["total"] == 2
    assert batch["results"][0]["meta"]["mode"] == "rule_only"
    assert batch["results"][0]["fields"]["phone"]["value"] == "136****6000"
    assert batch["results"][1]["fields"]["budget"]["value"]["min_rmb"] == 50000


def test_template_download(tmp_path: Path):
    client = TestClient(create_app(settings=make_settings(tmp_path)))
    resp = client.get("/api/zenan/sources/templates/profile.csv")
    assert resp.status_code == 200
    assert "profile_import_template.csv" in resp.headers.get("content-disposition", "")
    text = resp.content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("姓名,")
    resp = client.get("/api/zenan/sources/templates/profile.xlsx")
    assert resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        assert "xl/worksheets/sheet1.xml" in zf.namelist()
        sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    assert "姓名" in sheet


def test_import_record(tmp_path: Path):
    client = TestClient(create_app(settings=make_settings(tmp_path)))
    resp = client.post(
        "/api/zenan/sources/import",
        json={
            "record": {"姓名": "吴九", "手机号": "13500135000", "学历": "职高毕业", "意向国家": "印度"},
            "operator_id": "11",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["source_type"] == "import"
    rule = data["parse_result"]["fields_rule"]
    assert rule["name"]["value"] == "吴九"
    assert rule["education"]["value"] == "vocational_graduated"
    assert rule["intended_country"]["value"] == "其他"
    assert data["parse_result"]["record"]["姓名"] == "吴九"


def test_voice_with_fake_asr_and_errors(tmp_path: Path):
    settings = make_settings(tmp_path)
    db = Database(settings)
    fake_asr = FakeAsr(AsrResult(transcript="姓名：孙十\n手机号：13400134000", model="whisper-x", language="zh", latency_ms=12))
    source_service = SourceService(settings, db, asr_client=fake_asr)
    app = create_app(settings=settings, source_service=source_service)
    client = TestClient(app)
    resp = client.post(
        "/api/zenan/sources/voice",
        files={"file": ("note.wav", b"RIFFfake", "audio/wav")},
        data={"operator_id": "12"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert fake_asr.calls == 1
    assert data["source_type"] == "text"
    assert data["transcript"] == "姓名：孙十\n手机号：134****4000"
    assert data["asr_model"] == "whisper-x"
    assert data["parse_result"]["fields_rule"]["phone"]["value"] == "134****4000"
    assert data["parse_result"]["meta"]["input_mode"] == "voice"

    # 默认 MOCK 模式下语音未配置 → 503
    client2 = TestClient(create_app(settings=make_settings(tmp_path / "second")))
    resp = client2.post(
        "/api/zenan/sources/voice",
        files={"file": ("note.wav", b"RIFFfake", "audio/wav")},
    )
    assert resp.status_code == 503
    assert resp.json()["code"] == 5000
    assert resp.json()["data"]["source_id"]

    # 不支持的音频格式 → 4001
    resp = client2.post(
        "/api/zenan/sources/voice",
        files={"file": ("note.txt", b"hello", "text/plain")},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 4001


def test_extract_llm_same_value_and_conflict(tmp_path: Path):
    settings = make_settings(tmp_path, mock_base_services=False)
    fake_llm = FakeLlm(
        LlmExtractResult(
            fields={
                "phone": {"value": "13800138000", "confidence": 0.95, "evidence": ["手机号：13800138000"]},
                "name": {"value": "韩梅梅", "confidence": 0.9, "evidence": ["姓名：李雷"]},
                "ielts": {"value": "7.0", "confidence": 0.9, "evidence": ["雅思 7.0"]},
                "gpa": {"value": "88/100", "confidence": 0.85, "evidence": []},
                "unknown_field": {"value": "x", "confidence": 0.9},
            },
            model="deepseek-v4-flash",
        )
    )
    extraction_service = ExtractionService(settings, llm_client=fake_llm)
    app = create_app(settings=settings, extraction_service=extraction_service)
    client = TestClient(app)
    text = "姓名：李雷\n手机号：13800138000\nGPA：85/100"
    resp = client.post("/api/zenan/extraction/extract", json={"text": text})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert fake_llm.calls == 1
    assert data["meta"]["llm_status"] == "succeeded"
    assert data["meta"]["llm_model"] == "deepseek-v4-flash"
    assert any("unknown_field" in w for w in data["warnings"])
    # 一致字段：rule + llm
    phone = data["fields"]["phone"]
    assert phone["sources"] == ["rule", "llm"]
    assert phone["evidence"][0]["source"] == "rule"
    assert phone["evidence"][-1]["source"] == "llm"
    assert phone["evidence"][-1]["verified"] is True
    assert phone["confidence"] > 0.9
    # 冲突字段：semantic + llm 高置信且 evidence 命中 → 首选 llm，同时保留双方候选
    name = data["fields"]["name"]
    assert name["status"] == "ambiguous"
    assert name["value"] == "韩梅梅"
    assert name["preferred_source"] == "llm"
    assert len(name["candidates"]) == 2
    assert "name" in data["ambiguous_fields"]
    assert data["needs_review"] is True
    # 仅 LLM 且 evidence 未命中 → 降权
    ielts = data["fields"]["ielts"]
    assert ielts["sources"] == ["llm"]
    assert ielts["evidence"][0]["verified"] is False
    assert ielts["confidence"] == pytest.approx(0.72)
    assert any("ielts" in w for w in data["warnings"])
    # gpa 冲突：FORMAT 字段规则首选，且 LLM 的 gpa_scale 派生
    gpa = data["fields"]["gpa"]
    assert gpa["status"] == "ambiguous"
    assert gpa["preferred_source"] == "rule"
    assert gpa["value"] == pytest.approx(85.0)
    assert gpa["candidates"] == [
        {"value": 85.0, "raw_value": "85/100", "source": "rule", "confidence": 0.9},
        {"value": 88.0, "raw_value": "88/100", "source": "llm", "confidence": 0.68},
    ]
    assert data["fields"]["gpa_scale"]["value"] == 100


def test_extract_rule_ambiguous_multiple_phones(tmp_path: Path):
    settings = make_settings(tmp_path)
    extraction_service = ExtractionService(settings, llm_client=None)
    app = create_app(settings=settings, extraction_service=extraction_service)
    client = TestClient(app)
    text = "手机号：13800138000\n备用手机：13900139000"
    resp = client.post("/api/zenan/extraction/extract", json={"text": text})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    phone = data["fields"]["phone"]
    assert phone["status"] == "ambiguous"
    assert len(phone["candidates"]) == 2
    assert "phone" in data["ambiguous_fields"]
    assert data["needs_review"] is True


def test_auto_extract_writeback_and_compat_aliases(tmp_path: Path):
    client = TestClient(create_app(settings=make_settings(tmp_path)))
    resp = client.post("/api/zenan/sources/text", json={"content": "姓名：周八\n手机号：13300133000", "operator_id": "3"})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    ext = data["parse_result"]["extraction"]
    assert ext["fields"]["name"]["value"] == "周八"
    assert ext["meta"]["llm_status"] == "mock"
    # 详情里也能看到写回的抽取结果
    resp = client.get(f"/api/zenan/sources/{data['id']}")
    assert resp.status_code == 200
    assert resp.json()["data"]["parse_result"]["extraction"]["fields"]["phone"]["value"] == "133****3000"
    # 方案 v2 约定的兼容别名
    resp = client.post("/api/zenan/profile/extract", json={"text": "姓名：郑九\n手机号：13200132000"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["fields"]["name"]["value"] == "郑九"
    resp = client.post(f"/api/zenan/sources/{data['id']}/extract")
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["source_id"] == data["id"]


def test_dify_asr_client_calls_audio_to_text(tmp_path: Path):
    import httpx

    from backend.zenan_service.services.asr_client import DifyAsrClient

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        seen["content_type"] = request.headers.get("content-type", "")
        seen["body"] = request.content
        return httpx.Response(200, json={"text": "姓名：陈十"})

    settings = make_settings(
        tmp_path,
        mock_base_services=False,
        dify_base_url="http://dify.test",
        asr_api_key="app-test-key",
    )
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = DifyAsrClient(settings, http_client=http_client)
    result = client.transcribe(b"RIFFfake", "note.wav", operator_id="7")
    assert result.transcript == "姓名：陈十"
    assert seen["path"] == "/v1/audio-to-text"
    assert seen["auth"] == "Bearer app-test-key"
    assert "multipart/form-data" in seen["content_type"]
    assert b"zenan-voice-7" in seen["body"]
    assert b"RIFFfake" in seen["body"]


def test_ex02_dsl_matches_backend_contract():
    import json

    import yaml

    root = Path(__file__).resolve().parents[3]
    dsl = yaml.safe_load((root / "dify" / "zenan" / "EX-02_profile_extract.yml").read_text(encoding="utf-8"))
    nodes = {n["id"]: n["data"] for n in dsl["workflow"]["graph"]["nodes"]}
    types = sorted(n["type"] for n in nodes.values())
    assert types == ["code", "code", "end", "llm", "start"]
    start = nodes["1734500101001"]
    assert [v["variable"] for v in start["variables"]] == ["text", "fields_hint"]
    end = nodes["1734500105001"]
    assert [o["variable"] for o in end["outputs"]] == ["extraction_result", "extraction_model"]
    # 结果规范化 Code 节点可直接执行，并过滤未知字段
    scope: dict = {}
    exec(nodes["1734500104001"]["code"], scope)  # noqa: S102
    result = scope["main"](
        '```json\n{"fields":{"name":{"value":"李雷","raw_value":"李雷","confidence":0.9,'
        '"evidence":[{"quote":"姓名：李雷"}]},"unknown":{"value":"x"}}}\n```'
    )
    parsed = json.loads(result["extraction_result"])
    assert parsed["fields"]["name"]["value"] == "李雷"
    assert "unknown" not in parsed["fields"]
    assert result["extraction_model"] == "deepseek-v4-flash"
    # 后端约定的输入键与 prompt 里的证据/不编造要求都在 DSL 中
    assert "extraction_result" in str(nodes["1734500104001"]["outputs"])
    assert "evidence" in str(nodes["1734500103001"]["prompt_template"])
