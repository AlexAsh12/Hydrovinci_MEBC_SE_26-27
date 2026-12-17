"""Verification du domaine avant le tunnel, sur un faux DNS."""
import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "verifier_domaine", Path(__file__).parent.parent / "verifier_domaine.py")
domaine = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(domaine)

CF = ["amy.ns.cloudflare.com", "bob.ns.cloudflare.com"]
OVH = ["dns10.ovh.net", "ns10.ovh.net"]


def _dns(ns, autres=()):
    table = {("exemple.fr", "SOA"): ["x"], ("exemple.fr", "NS"): ns, **dict(autres)}
    return lambda nom, genre: table.get((nom, genre), [])


@pytest.mark.parametrize("hote, ns, pret, texte", [
    ("direct.exemple.fr", CF, True, "direct.exemple.fr est libre"),
    ("a.direct.exemple.fr", CF, True, "est libre"),
    ("exemple.fr", CF, False, "direct.exemple.fr"),
    ("direct.exemple.fr", OVH, False, "n'est pas encore gere"),
    ("direct.exemple.fr", [*CF, "dns10.ovh.net"], False, "n'est pas encore gere"),
    ("direct.exemple.fr", [], False, "aucun serveur"),
    ("direct.pas-de-chance.fr", CF, False, "Aucun domaine connu"),
])
def test_verifier(hote, ns, pret, texte):
    resultat, phrases = domaine.verifier(hote, _dns(ns))
    assert resultat is pret
    assert texte in "\n".join(phrases)


def test_adresse_deja_prise_et_dnssec():
    prise = _dns(CF, {("direct.exemple.fr", "A"): ["192.0.2.1"]})
    pret, phrases = domaine.verifier("direct.exemple.fr", prise)
    assert pret and "existe deja" in phrases[-1]
    signee = _dns(OVH, {("exemple.fr", "DS"): ["1 2 3"]})
    pret, phrases = domaine.verifier("direct.exemple.fr", signee)
    assert not pret and "DNSSEC" in phrases[1]
