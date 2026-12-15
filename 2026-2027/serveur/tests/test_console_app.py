from pathlib import Path

from starlette.testclient import TestClient

from hydro_serveur.config import charger_console
from hydro_serveur.console.app import creer_app

EXEMPLE = Path(__file__).parent.parent / "serveur.conf.exemple"


def _app(tmp_path):
    texte = EXEMPLE.read_text(encoding="utf-8").split("\n[console]")[0].replace(
        "/var/lib/hydro-serveur", tmp_path.as_posix())
    p = tmp_path / "s.conf"
    p.write_text(texte + "\n[console]\norigine = http://localhost:8081\n", encoding="utf-8")
    cfg, cfgc = charger_console(p)
    return creer_app(cfg, cfgc, demarrer_direct=False)


def test_ping_et_hote(tmp_path):
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        r = c.get("/api/ping")
        assert r.status_code == 200 and r.json() == {"ok": True}
        assert c.get("/api/ping", headers={"Host": "evil.example"}).status_code == 400


def test_page_servie(tmp_path):
    with TestClient(_app(tmp_path), base_url="http://localhost") as c:
        r = c.get("/")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/html")
