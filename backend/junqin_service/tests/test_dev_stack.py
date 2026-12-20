from argparse import Namespace

from scripts import dev_stack


def _runtime(env_file=None):
    return {
        "env_file": env_file or {"MYSQL_DATABASE": "education_service"},
        "secrets": {},
        "ports": dict(dev_stack.DEFAULT_PORTS),
        "db_name": "education_service",
        "junqin_py": "python",
        "int_py": "python",
        "dify_root": "",
        "dify_v1": "",
        "overrides_path": None,
        "gateway_host": "0.0.0.0",
        "mock": True,
        "quick_login": True,
        "schedulers": False,
        "cvm_target": "",
        "cvm_public_url": "",
        "cvm_host": "",
        "cvm_dify_port": 8080,
        "tunnel_port": 18000,
        "dify_tunnel_port": 18080,
    }


def test_mock_defaults_to_env_without_local_config(monkeypatch):
    monkeypatch.delenv("MOCK_BASE_SERVICES", raising=False)
    assert dev_stack._resolve_mock_mode(Namespace(mock=None), {}, False)
    assert not dev_stack._resolve_mock_mode(
        Namespace(mock=None), {"MOCK_BASE_SERVICES": "false"}, False
    )
    assert not dev_stack._resolve_mock_mode(Namespace(mock=None), {}, True)
    assert dev_stack._resolve_mock_mode(Namespace(mock=True), {}, True)
    assert not dev_stack._resolve_mock_mode(Namespace(mock=False), {}, False)


def test_root_env_keys_fill_service_specs_without_runtime_secrets():
    env = {
        "WECOM_FLOW_KEYS": '{"m2_customer_service":"flow"}',
        "WENHAO_SERVICE_KEY": "notify",
        "AUDIT_SERVICE_TOKEN": "audit",
        "DIFY_API_KEY_JUNQIN": "router",
        "DIFY_API_KEY_ZENAN_EXTRACT": "extract",
        "DIFY_M2_CHATFLOW_API_KEY": "chatflow",
    }
    specs = dev_stack._build_specs(_runtime(env))
    assert specs["junqin"].env["DIFY_API_KEY_JUNQIN"] == "router"
    assert specs["junqin"].env["WECOM_FLOW_KEYS"] == env["WECOM_FLOW_KEYS"]
    assert specs["zenan"].env["DIFY_API_KEY_ZENAN_EXTRACT"] == "extract"
    assert specs["lvqing"].env["DIFY_M2_CHATFLOW_API_KEY"] == "chatflow"
    assert specs["wenhao"].env["WENHAO_SERVICE_KEY"] == "notify"
    assert specs["junjie"].env["AUDIT_SERVICE_TOKEN"] == "audit"


def test_parser_accepts_exclusive_mock_switches():
    parser = dev_stack.build_parser()
    assert parser.parse_args(["start", "--mock"]).mock is True
    assert parser.parse_args(["start", "--no-mock"]).mock is False


def test_missing_cvm_target_stays_local(monkeypatch):
    monkeypatch.delenv("CVM_SSH_TARGET", raising=False)
    assert dev_stack._start_tunnel(_runtime(), False, {"processes": {}}) == (
        False,
        False,
    )
