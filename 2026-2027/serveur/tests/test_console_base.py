from pathlib import Path

import pytest

from hydro_serveur.config import ErreurConfig, charger_console
from hydro_serveur.console import base_console

EXEMPLE = Path(__file__).parent.parent / "serveur.conf.exemple"


def _conf(tmp_path, console: str) -> Path:
    """Exemple sans sa section [console] (commentee), suivi de `console`."""
    base = EXEMPLE.read_text(encoding="utf-8").split("\n[console]")[0]
    p = tmp_path / "s.conf"
    p.write_text(base + "\n" + console, encoding="utf-8")
    return p


def test_charger_console(tmp_path):
    p = _conf(tmp_path, "[console]\norigine = https://rpi.exemple.ts.net\n"
                        "messages_prets = Rentre | Ralentis ||  Stop \n")
    cfg, cfgc = charger_console(p)
    assert cfg.url_flux == "http://100.117.22.0/flux"
    assert cfgc.adresse == "127.0.0.1"
    assert cfgc.port == 8081
    assert cfgc.origine == "https://rpi.exemple.ts.net"
    assert cfgc.rp_id == "rpi.exemple.ts.net"
    assert cfgc.hotes == {"rpi.exemple.ts.net", "localhost", "127.0.0.1"}
    assert cfgc.url_bateau == "http://100.117.22.0"
    assert cfgc.messages_prets == ("Rentre", "Ralentis", "Stop")
    assert cfgc.seuil_place_mo == 2000
    assert cfgc.dossier_console == Path("/var/lib/hydro-serveur/console")


def test_console_sans_section(tmp_path):
    with pytest.raises(ErreurConfig, match="origine"):
        charger_console(_conf(tmp_path, ""))         # section absente
    with pytest.raises(ErreurConfig, match="origine"):
        charger_console(EXEMPLE)                      # section presente, origine commentee
    p = _conf(tmp_path, "[console]\norigine = http://localhost:8081\n")
    _, cfgc = charger_console(p)
    assert (cfgc.adresse, cfgc.port, cfgc.seuil_place_mo) == ("127.0.0.1", 8081, 2000)
    assert cfgc.messages_prets == ()
    assert cfgc.rp_id == "localhost"


def test_console_cles_invalides(tmp_path):
    with pytest.raises(ErreurConfig, match="origine"):
        charger_console(_conf(tmp_path, "[console]\norigine =\n"))
    with pytest.raises(ErreurConfig, match="port"):
        charger_console(_conf(tmp_path, "[console]\norigine = http://localhost\nport = abc\n"))
    with pytest.raises(ErreurConfig, match="seuil_place_mo"):
        charger_console(_conf(tmp_path, "[console]\norigine = http://localhost\nseuil_place_mo = x\n"))


def test_journal(tmp_path):
    conn = base_console.ouvrir(tmp_path / "sous" / "console.db")
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        for i in range(3):
            base_console.journaliser(conn, "alex", "alex@ts", f"act{i}", {"i": i})
        base_console.journaliser(conn, None, None, "systeme", {})
        lignes = base_console.journal(conn)
        assert [l["action"] for l in lignes] == ["systeme", "act2", "act1", "act0"]
        assert lignes[1]["detail"] == {"i": 2}
        assert set(lignes[1]) == {"id", "ts", "membre", "tailscale", "action", "detail"}
        assert lignes[0]["membre"] is None
        page = base_console.journal(conn, avant_id=lignes[1]["id"], n=1)
        assert [l["action"] for l in page] == ["act1"]
    finally:
        conn.close()
