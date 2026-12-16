import re
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from starlette.routing import Route
from starlette.testclient import TestClient

from hydro_serveur.collecteur import maintenant_ms
from hydro_serveur.config import charger_console
from hydro_serveur.console import acces, base_console, invitation
from hydro_serveur.console.acces import (
    DUREE_DEFI_MS, DUREE_INVITATION_MS, DUREE_SESSION_MS, INACTIVITE_MS, creer_invitation)
from hydro_serveur.console.app import creer_app

from outils_webauthn import Authentificateur, b64url

EXEMPLE = Path(__file__).parent.parent / "serveur.conf.exemple"
ORIGINE = "http://localhost:8081"
TAILSCALE = {"Tailscale-User-Login": "a@exemple.org"}
EXEMPTES = {"/api/ping", "/api/acces/inscription/debut", "/api/acces/inscription/fin",
            "/api/acces/connexion/debut", "/api/acces/connexion/fin"}


class Horloge:
    def __init__(self):
        self.t = maintenant_ms()

    def __call__(self) -> int:
        return self.t


def _conf(tmp_path) -> Path:
    texte = EXEMPLE.read_text(encoding="utf-8").split("\n[console]")[0].replace(
        "/var/lib/hydro-serveur", tmp_path.as_posix())
    p = tmp_path / "s.conf"
    p.write_text(texte + f"\n[console]\norigine = {ORIGINE}\n", encoding="utf-8")
    return p


def _console(tmp_path):
    horloge = Horloge()
    cfg, cfgc = charger_console(_conf(tmp_path))
    app = creer_app(cfg, cfgc, maintenant=horloge, demarrer_direct=False)
    client = TestClient(app, base_url="http://localhost", headers={"Origin": ORIGINE})
    return app, client, horloge, cfgc.dossier_console / "console.db"


def _base(chemin):
    """Connexion a part (le client de test sert l'application dans un autre fil)."""
    return base_console.ouvrir(chemin)


def _inviter(chemin, nom, quand) -> str:
    conn = _base(chemin)
    try:
        return creer_invitation(conn, nom, quand)
    finally:
        conn.close()


def _auth(jeton) -> dict:
    return {"Authorization": f"Bearer {jeton}"}


def _inscrire(c, code, cle, nom=None, entetes=None):
    corps = {"code": code} if nom is None else {"code": code, "nom": nom}
    r = c.post("/api/acces/inscription/debut", json=corps, headers=entetes)
    if r.status_code != 200:
        return r
    d = r.json()
    return c.post("/api/acces/inscription/fin", headers=entetes, json={
        "defi_id": d["defi_id"], "reponse": cle.inscrire(d["options"], ORIGINE)})


def _connecter(c, cle, compteur=None, entetes=None):
    r = c.post("/api/acces/connexion/debut", headers=entetes)
    assert r.status_code == 200
    d = r.json()
    return c.post("/api/acces/connexion/fin", headers=entetes, json={
        "defi_id": d["defi_id"], "reponse": cle.connecter(d["options"], ORIGINE, compteur)})


def _membres(c, jeton):
    r = c.get("/api/membres", headers=_auth(jeton))
    assert r.status_code == 200
    return {m["nom"]: m for m in r.json()["membres"]}


def test_inscription_puis_connexion(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        code = _inviter(chemin, "Alice", horloge())
        cle = Authentificateur()
        r = c.post("/api/acces/inscription/debut", json={"code": code, "nom": "Autre"})
        assert r.status_code == 200
        options = r.json()["options"]
        assert options["rp"]["id"] == "localhost"
        assert options["authenticatorSelection"]["residentKey"] == "required"
        assert options["authenticatorSelection"]["userVerification"] == "required"
        assert [p["alg"] for p in options["pubKeyCredParams"]] == [-7, -257]
        r = c.post("/api/acces/inscription/fin", headers=TAILSCALE, json={
            "defi_id": r.json()["defi_id"], "reponse": cle.inscrire(options, ORIGINE)})
        assert r.status_code == 200
        jeton = r.json()["jeton"]
        membres = _membres(c, jeton)
        assert list(membres) == ["Alice"]          # le nom vient de l'invitation
        assert membres["Alice"]["actif"] and membres["Alice"]["passkeys"] == 1

        r = c.post("/api/acces/connexion/debut")
        options = r.json()["options"]
        assert "allowCredentials" not in options or options["allowCredentials"] == []
        assert options["userVerification"] == "required"
        r = _connecter(c, cle, entetes=TAILSCALE)
        assert r.status_code == 200
        jeton2 = r.json()["jeton"]
        assert jeton2 != jeton
        assert c.get("/api/membres", headers=_auth(jeton2)).status_code == 200

        r = c.post("/api/acces/deconnexion", headers=_auth(jeton2) | TAILSCALE)
        assert r.status_code == 200
        assert c.get("/api/membres", headers=_auth(jeton2)).status_code == 401
        assert c.get("/api/membres", headers=_auth(jeton)).status_code == 200

    conn = _base(chemin)
    try:
        haches = [l[0] for l in conn.execute("SELECT jeton_hache FROM sessions")]
        assert jeton not in haches and len(haches) == 1
        actions = {(l["action"], l["membre"], l["tailscale"]) for l in base_console.journal(conn)}
    finally:
        conn.close()
    assert {("inscription", "Alice", "a@exemple.org"), ("connexion", "Alice", "a@exemple.org"),
            ("deconnexion", "Alice", "a@exemple.org")} <= actions


def test_sans_session_rien(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        verifiees = 0
        for route in app.routes:
            if not isinstance(route, Route) or not route.path.startswith("/api/"):
                continue
            if route.path in EXEMPTES:
                continue
            for methode in route.methods - {"HEAD"}:
                for entetes in ({}, _auth("faux"), {"Authorization": "faux"}):
                    r = c.request(methode, route.path, headers=entetes, json={})
                    assert r.status_code == 401, (methode, route.path)
                    assert r.json() == {"erreur": "session"}
                    verifiees += 1
        assert verifiees >= 4 * 3
        # meme une route qui n'existe pas encore est gardee
        assert c.get("/api/nimporte").status_code == 401
        assert c.get("/api/ping").status_code == 200


def test_invitation_usage_unique_et_perimee(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        code = _inviter(chemin, "Alice", horloge())
        assert _inscrire(c, code, Authentificateur()).status_code == 200
        r = _inscrire(c, code, Authentificateur())
        assert r.status_code == 403 and r.json() == {"erreur": "invitation"}

        # deux debuts avec le meme code : seule la premiere fin passe
        code = _inviter(chemin, "Bob", horloge())
        d1 = c.post("/api/acces/inscription/debut", json={"code": code}).json()
        d2 = c.post("/api/acces/inscription/debut", json={"code": code}).json()
        r1 = c.post("/api/acces/inscription/fin", json={
            "defi_id": d1["defi_id"], "reponse": Authentificateur().inscrire(d1["options"], ORIGINE)})
        r2 = c.post("/api/acces/inscription/fin", json={
            "defi_id": d2["defi_id"], "reponse": Authentificateur().inscrire(d2["options"], ORIGINE)})
        assert r1.status_code == 200 and r2.status_code == 403

        # le code se tape sans tirets ni majuscules
        code = _inviter(chemin, "Carla", horloge())
        assert _inscrire(c, code.replace("-", "").lower(), Authentificateur()).status_code == 200

        code = _inviter(chemin, "Dan", horloge())
        horloge.t += DUREE_INVITATION_MS
        assert _inscrire(c, code, Authentificateur()).status_code == 403
        assert _inscrire(c, "AAAAA-BBBBB-CCCCC", Authentificateur()).status_code == 403


def test_origine_etrangere(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        jeton = _inscrire(c, _inviter(chemin, "Alice", horloge()), Authentificateur()).json()["jeton"]
        for etrangere in ({"Origin": "https://evil.example"}, {}):
            if not etrangere:
                del c.headers["Origin"]                # plus d'en-tete Origin du tout
            entetes = _auth(jeton) | etrangere
            r = c.post("/api/acces/deconnexion", headers=entetes)
            assert r.status_code == 403
            r = c.post("/api/membres/invitation", headers=entetes, json={"nom": "Eve"})
            assert r.status_code == 403
            r = c.post("/api/acces/connexion/debut", headers=entetes)
            assert r.status_code == 403
        # un GET n'est pas concerne, et la session n'a pas ete fermee
        r = c.get("/api/membres", headers=_auth(jeton) | {"Origin": "https://evil.example"})
        assert r.status_code == 200 and list(r.json()["membres"]) != []


def test_session_expire(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        cle = Authentificateur()
        jeton = _inscrire(c, _inviter(chemin, "Alice", horloge()), cle).json()["jeton"]
        horloge.t += INACTIVITE_MS - 1
        assert c.get("/api/membres", headers=_auth(jeton)).status_code == 200
        horloge.t += INACTIVITE_MS
        r = c.get("/api/membres", headers=_auth(jeton))
        assert r.status_code == 401 and r.json() == {"erreur": "session"}

        jeton = _connecter(c, cle).json()["jeton"]
        pas = 30 * 60_000
        for _ in range(DUREE_SESSION_MS // pas - 1):
            horloge.t += pas
            assert c.get("/api/membres", headers=_auth(jeton)).status_code == 200
        horloge.t += pas
        assert c.get("/api/membres", headers=_auth(jeton)).status_code == 401


def test_compteur_qui_recule(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        cle = Authentificateur(compteur=1)
        assert _inscrire(c, _inviter(chemin, "Alice", horloge()), cle).status_code == 200
        assert _connecter(c, cle, compteur=5).status_code == 200
        assert _connecter(c, cle, compteur=3).status_code == 403
        assert _connecter(c, cle, compteur=5).status_code == 403
        assert _connecter(c, cle, compteur=6).status_code == 200

        # un authentificateur sans compteur envoie toujours 0 : accepte
        sans = Authentificateur(compteur=0)
        assert _inscrire(c, _inviter(chemin, "Bob", horloge()), sans).status_code == 200
        assert _connecter(c, sans, compteur=0).status_code == 200
        assert _connecter(c, sans, compteur=0).status_code == 200


def test_membre_retire(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        a = Authentificateur()
        jeton_a = _inscrire(c, _inviter(chemin, "Alice", horloge()), a).json()["jeton"]
        r = c.post("/api/membres/invitation", headers=_auth(jeton_a) | TAILSCALE,
                   json={"nom": "Bob"})
        assert r.status_code == 200
        b = Authentificateur()
        jeton_b = _inscrire(c, r.json()["code"], b).json()["jeton"]
        jeton_b2 = _connecter(c, b).json()["jeton"]
        membres = _membres(c, jeton_a)
        assert set(membres) == {"Alice", "Bob"}

        r = c.post("/api/membres/retirer", headers=_auth(jeton_a),
                   json={"id": membres["Alice"]["id"]})
        assert r.status_code == 400                      # pas soi-meme
        r = c.post("/api/membres/retirer", headers=_auth(jeton_a) | TAILSCALE,
                   json={"id": membres["Bob"]["id"]})
        assert r.status_code == 200
        for j in (jeton_b, jeton_b2):
            assert c.get("/api/membres", headers=_auth(j)).status_code == 401
        assert _connecter(c, b).status_code == 403
        assert _membres(c, jeton_a)["Bob"]["actif"] is False
        assert c.post("/api/membres/retirer", headers=_auth(jeton_a),
                      json={"id": 9999}).status_code == 404

    conn = _base(chemin)
    try:
        actions = {(l["action"], l["membre"], l["tailscale"]) for l in base_console.journal(conn)}
    finally:
        conn.close()
    assert {("invitation", "Alice", "a@exemple.org"), ("retrait", "Alice", "a@exemple.org")} <= actions


def test_reinvitation_ajoute_une_passkey(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        a1, b = Authentificateur(), Authentificateur()
        assert _inscrire(c, _inviter(chemin, "Alice", horloge()), a1).status_code == 200
        jeton_b = _inscrire(c, _inviter(chemin, "Bob", horloge()), b).json()["jeton"]
        id_alice = _membres(c, jeton_b)["Alice"]["id"]
        assert c.post("/api/membres/retirer", headers=_auth(jeton_b),
                      json={"id": id_alice}).status_code == 200

        # telephone perdu : nouvelle invitation par la commande SSH, meme nom
        a2 = Authentificateur()
        assert _inscrire(c, _inviter(chemin, "Alice", horloge()), a2).status_code == 200
        membres = _membres(c, jeton_b)
        assert set(membres) == {"Alice", "Bob"}
        assert membres["Alice"]["id"] == id_alice
        assert membres["Alice"]["actif"] is True and membres["Alice"]["passkeys"] == 2
        assert _connecter(c, a1).status_code == 200
        assert _connecter(c, a2).status_code == 200


def test_invitation_console_refuse_un_nom_existant(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        jeton_a = _inscrire(c, _inviter(chemin, "Alice", horloge()), Authentificateur()).json()["jeton"]
        jeton_b = _inscrire(c, _inviter(chemin, "Bob", horloge()), Authentificateur()).json()["jeton"]
        id_bob = _membres(c, jeton_a)["Bob"]["id"]
        conn = _base(chemin)
        try:
            avant = conn.execute("SELECT COUNT(*) FROM invitations").fetchone()[0]
        finally:
            conn.close()
        for nom in ("Alice", "Bob", " Bob "):            # soi, un autre actif
            r = c.post("/api/membres/invitation", headers=_auth(jeton_a), json={"nom": nom})
            assert r.status_code == 409 and r.json() == {"erreur": "nom deja pris"}
        assert c.post("/api/membres/retirer", headers=_auth(jeton_a),
                      json={"id": id_bob}).status_code == 200
        r = c.post("/api/membres/invitation", headers=_auth(jeton_a), json={"nom": "Bob"})
        assert r.status_code == 409                       # retire : pas non plus
        assert c.get("/api/membres", headers=_auth(jeton_b)).status_code == 401
        assert _membres(c, jeton_a)["Bob"]["actif"] is False
    conn = _base(chemin)
    try:
        assert conn.execute("SELECT COUNT(*) FROM invitations").fetchone()[0] == avant
    finally:
        conn.close()


def test_signature_verifiee(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        # compteur 0 et 0 : seul le controle de signature peut refuser
        cle = Authentificateur(compteur=0)
        assert _inscrire(c, _inviter(chemin, "Alice", horloge()), cle).status_code == 200

        # une autre cle qui reprend l'identifiant de la passkey enregistree
        imposteur = Authentificateur(compteur=0)
        imposteur.id = cle.id
        r = _connecter(c, imposteur)
        assert r.status_code == 403 and r.json() == {"erreur": "passkey"}

        # bonne cle, signature bien formee mais sur d'autres donnees
        d = c.post("/api/acces/connexion/debut").json()
        reponse = cle.connecter(d["options"], ORIGINE)
        reponse["response"]["signature"] = b64url(
            cle.cle.sign(b"autre chose", ec.ECDSA(hashes.SHA256())))
        r = c.post("/api/acces/connexion/fin", json={"defi_id": d["defi_id"], "reponse": reponse})
        assert r.status_code == 403

        assert _connecter(c, cle).status_code == 200


def _ids(c, jeton):
    return {nom: m["id"] for nom, m in _membres(c, jeton).items()}


def test_invitation_console_pour_un_nom_pris_entre_temps(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        jeton_a = _inscrire(c, _inviter(chemin, "Alice", horloge()), Authentificateur()).json()["jeton"]
        jeton_b = _inscrire(c, _inviter(chemin, "Bob", horloge()), Authentificateur()).json()["jeton"]
        r = c.post("/api/membres/invitation", headers=_auth(jeton_a), json={"nom": "Zoe"})
        assert r.status_code == 200 and r.json()["remplace"] is False
        perdus = [r.json()["code"]]
        # code perdu : une nouvelle invitation pour Zoe remplace celle en attente
        r = c.post("/api/membres/invitation", headers=_auth(jeton_a), json={"nom": "Zoe"})
        assert r.status_code == 200 and r.json()["remplace"] is True
        perdus.append(r.json()["code"])
        r = c.post("/api/membres/invitation", headers=_auth(jeton_b), json={"nom": "Zoe"})
        assert r.status_code == 200 and r.json()["remplace"] is True
        code1 = r.json()["code"]
        assert code1 not in perdus
        for perdu in perdus:                               # les anciens codes ne valent plus rien
            assert _inscrire(c, perdu, Authentificateur()).status_code == 403
        conn = _base(chemin)
        try:
            assert conn.execute("SELECT COUNT(*) FROM invitations WHERE nom = 'Zoe'"
                                " AND utilise_ms IS NULL").fetchone()[0] == 1
            details = [l["detail"] for l in base_console.journal(conn) if l["action"] == "invitation"]
            assert details[:3] == [{"nom": "Zoe", "remplace": True}, {"nom": "Zoe", "remplace": True},
                                   {"nom": "Zoe", "remplace": False}]
        finally:
            conn.close()

        # scenario de la revue : deux codes de la console pour Zoe (avant le remplacement)
        conn = _base(chemin)
        try:
            code2 = creer_invitation(conn, "Zoe", horloge(), par_membre_id=_ids(c, jeton_a)["Alice"])
        finally:
            conn.close()
        zoe, alice_bis = Authentificateur(), Authentificateur()
        assert _inscrire(c, code1, zoe).status_code == 200
        r = _inscrire(c, code2, alice_bis)                 # Alice tente de devenir Zoe
        assert r.status_code == 403 and r.json() == {"erreur": "invitation"}
        assert _membres(c, jeton_a)["Zoe"]["passkeys"] == 1
        assert c.post("/api/membres/retirer", headers=_auth(jeton_b),
                      json={"id": _ids(c, jeton_b)["Alice"]}).status_code == 200
        assert _connecter(c, alice_bis).status_code == 403
        assert _connecter(c, zoe).status_code == 200


def test_invitation_console_en_attente_et_secours_ssh(tmp_path, capsys):
    conf = _conf(tmp_path)

    def inviter_ssh(nom):
        assert invitation.main(["--config", str(conf), "--nom", nom]) == 0
        return re.search(r"\b[0-9A-Z]{5}-[0-9A-Z]{5}-[0-9A-Z]{5}\b",
                         capsys.readouterr().out).group(0)

    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        jeton_a = _inscrire(c, inviter_ssh("Alice"), Authentificateur()).json()["jeton"]
        r = c.post("/api/membres/invitation", headers=_auth(jeton_a), json={"nom": "Zoe"})
        code_console = r.json()["code"]
        zoe = Authentificateur()
        assert _inscrire(c, inviter_ssh("Zoe"), zoe).status_code == 200
        # le code de la console, encore en attente, ne donne pas de passkey sur Zoe
        assert _inscrire(c, code_console, Authentificateur()).status_code == 403
        # le secours par SSH, lui, ajoute bien une passkey a Zoe
        zoe2 = Authentificateur()
        assert _inscrire(c, inviter_ssh("Zoe"), zoe2).status_code == 200
        assert _membres(c, jeton_a)["Zoe"]["passkeys"] == 2
        assert _connecter(c, zoe2).status_code == 200


def test_retrait_annule_les_invitations_du_membre(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        jeton_a = _inscrire(c, _inviter(chemin, "Alice", horloge()), Authentificateur()).json()["jeton"]
        jeton_b = _inscrire(c, _inviter(chemin, "Bob", horloge()), Authentificateur()).json()["jeton"]
        code_a = c.post("/api/membres/invitation", headers=_auth(jeton_a),
                        json={"nom": "Zoe"}).json()["code"]
        code_b = c.post("/api/membres/invitation", headers=_auth(jeton_b),
                        json={"nom": "Yves"}).json()["code"]
        assert c.post("/api/membres/retirer", headers=_auth(jeton_b),
                      json={"id": _ids(c, jeton_b)["Alice"]}).status_code == 200
        assert _inscrire(c, code_a, Authentificateur()).status_code == 403
        assert _inscrire(c, code_b, Authentificateur()).status_code == 200
        # le nom de Zoe est de nouveau libre pour une invitation de la console
        r = c.post("/api/membres/invitation", headers=_auth(jeton_b), json={"nom": "Zoe"})
        assert r.status_code == 200


def test_commande_reinvite_un_nom_existant(tmp_path, capsys):
    conf = _conf(tmp_path)

    def inviter_ssh(nom):
        assert invitation.main(["--config", str(conf), "--nom", nom]) == 0
        return re.search(r"\b[0-9A-Z]{5}-[0-9A-Z]{5}-[0-9A-Z]{5}\b",
                         capsys.readouterr().out).group(0)

    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        a1, a2 = Authentificateur(), Authentificateur()
        jeton = _inscrire(c, inviter_ssh("Alice"), a1).json()["jeton"]
        assert _inscrire(c, inviter_ssh("Alice"), a2).status_code == 200
        membres = _membres(c, jeton)
        assert list(membres) == ["Alice"] and membres["Alice"]["passkeys"] == 2
        assert _connecter(c, a1).status_code == 200
        assert _connecter(c, a2).status_code == 200


def test_defi_unique(tmp_path):
    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        cle = Authentificateur()
        assert _inscrire(c, _inviter(chemin, "Alice", horloge()), cle).status_code == 200
        d = c.post("/api/acces/connexion/debut").json()
        corps = {"defi_id": d["defi_id"], "reponse": cle.connecter(d["options"], ORIGINE)}
        assert c.post("/api/acces/connexion/fin", json=corps).status_code == 200
        r = c.post("/api/acces/connexion/fin", json=corps)
        assert r.status_code == 403 and r.json() == {"erreur": "defi"}

        # un echec consomme aussi le defi
        d = c.post("/api/acces/connexion/debut").json()
        mauvais = {"defi_id": d["defi_id"],
                   "reponse": cle.connecter(d["options"], "https://evil.example")}
        assert c.post("/api/acces/connexion/fin", json=mauvais).status_code == 403
        bon = {"defi_id": d["defi_id"], "reponse": cle.connecter(d["options"], ORIGINE)}
        assert c.post("/api/acces/connexion/fin", json=bon).status_code == 403

        # un defi perime est refuse
        d = c.post("/api/acces/connexion/debut").json()
        horloge.t += DUREE_DEFI_MS
        corps = {"defi_id": d["defi_id"], "reponse": cle.connecter(d["options"], ORIGINE)}
        assert c.post("/api/acces/connexion/fin", json=corps).status_code == 403

        # une reponse illisible ne fait pas d'erreur 500
        d = c.post("/api/acces/connexion/debut").json()
        r = c.post("/api/acces/connexion/fin", json={"defi_id": d["defi_id"], "reponse": {}})
        assert r.status_code == 403


def test_commande_invitation(tmp_path, capsys):
    conf = _conf(tmp_path)
    assert invitation.main(["--config", str(conf), "--nom", "Alice"]) == 0
    sortie = capsys.readouterr().out
    assert ORIGINE in sortie
    code = re.search(r"\b[0-9A-Z]{5}-[0-9A-Z]{5}-[0-9A-Z]{5}\b", sortie).group(0)
    assert invitation.main(["--config", str(conf), "--nom", " "]) == 2

    app, client, horloge, chemin = _console(tmp_path)
    with client as c:
        assert _inscrire(c, code, Authentificateur()).status_code == 200
    conn = _base(chemin)
    try:
        assert code not in [l[0] for l in conn.execute("SELECT code_hache FROM invitations")]
        assert "invitation" in {l["action"] for l in base_console.journal(conn)}
    finally:
        conn.close()


def test_commande_invitation_refuse_root(tmp_path, capsys, monkeypatch):
    """Lancee en root, la commande laisserait console.db-wal/-shm a root : la console ne
    pourrait plus ecrire. Elle refuse et donne la bonne forme."""
    conf = _conf(tmp_path)
    monkeypatch.setattr(invitation.os, "geteuid", lambda: 0, raising=False)
    assert invitation.main(["--config", str(conf), "--nom", "Alice"]) == 2
    erreur = capsys.readouterr().err
    assert "root" in erreur and "sudo -u hydro-console" in erreur
    assert not list(tmp_path.rglob("console.db*"))
    monkeypatch.setattr(invitation.os, "geteuid", lambda: 1000, raising=False)
    assert invitation.main(["--config", str(conf), "--nom", "Alice"]) == 0


def test_session_vu_ecrit_au_plus_une_fois_par_minute(tmp_path):
    """Pas une ecriture de console.db par requete : vu_ms n'est remis a jour que s'il a
    plus de 60 s ; la regle d'inactivite reste juste a 60 s pres."""
    conn = base_console.ouvrir(tmp_path / "console.db")
    try:
        t = 1_800_000_000_000
        jeton = acces.ouvrir_session(conn, acces.creer_membre(conn, "Alice", t), t)

        def vu():
            return conn.execute("SELECT vu_ms FROM sessions").fetchone()[0]
        ecritures = conn.total_changes
        for k in range(1, 61):                         # une requete par seconde, 60 s
            assert acces.session(conn, jeton, t + k * 1000) is not None
        assert conn.total_changes == ecritures and vu() == t
        assert acces.session(conn, jeton, t + 61_000) is not None
        assert vu() == t + 61_000
        # derniere requete a t + 120 s, non ecrite : la session vit encore 1 h - 60 s apres
        assert acces.session(conn, jeton, t + 120_000) is not None and vu() == t + 61_000
        assert acces.session(conn, jeton, t + 61_000 + INACTIVITE_MS) is None
    finally:
        conn.close()


def test_session_relue_sans_prolonger(tmp_path):
    """prolonger=False (flux du direct) : rien n'est ecrit, ni vu_ms, ni la suppression
    d'une session perimee."""
    conn = base_console.ouvrir(tmp_path / "console.db")
    try:
        t = 1_800_000_000_000
        jeton = acces.ouvrir_session(conn, acces.creer_membre(conn, "Alice", t), t)
        h = acces._hacher(jeton)
        ecritures = conn.total_changes
        assert acces.session_hachee(conn, h, t + 30 * 60_000, prolonger=False) == {
            "membre_id": 1, "nom": "Alice"}
        assert acces.session_hachee(conn, h, t + INACTIVITE_MS, prolonger=False) is None
        assert conn.total_changes == ecritures
        assert acces.session(conn, jeton, t + 30 * 60_000) is not None     # prolonge
        assert conn.total_changes == ecritures + 1
    finally:
        conn.close()
