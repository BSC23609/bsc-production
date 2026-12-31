from fastapi.testclient import TestClient
from app.main import app


def test_pwa_files():
    with TestClient(app) as c:
        m = c.get("/manifest.webmanifest")
        assert m.status_code == 200 and m.json()["display"] == "standalone"
        assert {i["sizes"] for i in m.json()["icons"]} == {"192x192", "512x512"}
        for i in m.json()["icons"]:
            assert c.get(i["src"]).status_code == 200
        sw = c.get("/sw.js")
        assert sw.status_code == 200 and "javascript" in sw.headers["content-type"]
        assert sw.headers.get("service-worker-allowed") == "/"
        assert c.get("/offline").status_code == 200
        c.post("/login", data={"username": "admin", "password": "admin123"})
        page = c.get("/").text
        assert 'rel="manifest"' in page and "Install app" in page
