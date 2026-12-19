"""官网客服前端（frontend/lvqing_web）同源托管测试。"""


def test_web_frontend_is_served(client):
    r = client.get("/web/")
    assert r.status_code == 200
    assert "AI 留学顾问" in r.text

    r = client.get("/web/app.js")
    assert r.status_code == 200
    assert "/chat/message" in r.text

    r = client.get("/web/styles.css")
    assert r.status_code == 200


def test_root_redirects_to_web_and_api_404_stays_json(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/web/"

    # 挂载前端后，未知 API 仍返回统一 JSON 结构
    r = client.get("/api/lvqing/not-exist")
    assert r.status_code == 404
    assert r.json()["code"] == 4040
