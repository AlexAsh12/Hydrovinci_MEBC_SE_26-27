"""Sante du serveur (place, tailles, temperature, services) et journal des actions."""
import asyncio
import os
import shutil
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..config import Config, ConfigConsole
from . import base_console

SERVICES = ("hydro-collecteur", "hydro-console", "hydro-site")
SERVICE_GRAFANA = "grafana-server"       # facultatif : suivi seulement s'il est installe
CHEMIN_TEMPERATURE = Path("/sys/class/thermal/thermal_zone0/temp")
DELAI_SERVICE_S = 2.0
MO = 1024 * 1024
JOURNAL_DEFAUT = 100
JOURNAL_MAX = 500


def _taille_fichier(chemin: Path) -> int | None:
    """Taille en octets ; 0 si le fichier n'existe pas, None s'il est illisible (droits :
    la console n'est pas du groupe hydro-public, par exemple)."""
    try:
        return os.stat(chemin).st_size
    except FileNotFoundError:
        return 0
    except OSError:
        return None


def _somme(tailles) -> int | None:
    total = 0
    for t in tailles:
        if t is None:
            return None
        total += t
    return total


def _taille_base(chemin: Path) -> int | None:
    """Fichier de base et son -wal."""
    return _somme((_taille_fichier(chemin), _taille_fichier(chemin.with_name(chemin.name + "-wal"))))


def _taille_dossier(dossier: Path) -> int | None:
    illisible = []

    def noter(erreur: OSError) -> None:
        if not isinstance(erreur, FileNotFoundError):
            illisible.append(erreur)
    total = _somme(_taille_fichier(Path(racine) / nom)
                   for racine, _, fichiers in os.walk(dossier, onerror=noter) for nom in fichiers)
    return None if illisible else total


def _mo(octets: int | None) -> float | None:
    return None if octets is None else round(octets / MO, 1)


def _tailles(cfg: Config, cfgc: ConfigConsole) -> dict:
    return {
        "complet": _mo(_taille_base(cfg.base_complete)),
        "public": _mo(_taille_base(cfg.base_publique)),
        "console": _mo(_taille_base(cfgc.dossier_console / "console.db")),
        "boite_noire": _mo(_taille_dossier(cfg.dossier_archive)),
    }


def _temperature() -> float | None:
    try:
        return round(int(CHEMIN_TEMPERATURE.read_text().strip()) / 1000, 1)
    except (OSError, ValueError):
        return None


async def _etat_service(nom: str) -> str | None:
    """Sortie de `systemctl is-active`, ou None si on ne peut pas la lire."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "systemctl", "is-active", nom,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
    except OSError:                      # systemctl absent (PC), ou lancement impossible
        return None
    try:
        sortie, _ = await asyncio.wait_for(proc.communicate(), DELAI_SERVICE_S)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except OSError:
            pass
        await proc.wait()
        return None
    except OSError:
        return None
    return sortie.decode(errors="replace").strip() or None


async def etats_services(noms: tuple[str, ...] = SERVICES) -> dict:
    etats = await asyncio.gather(*(_etat_service(nom) for nom in noms))
    return dict(zip(noms, etats))


async def _proteger(coro):
    """Une mesure qui echoue vaut None, sans jamais lever."""
    try:
        return await coro
    except Exception:
        return None


async def mesurer(cfg: Config, cfgc: ConfigConsole) -> dict:
    noms = (*SERVICES, SERVICE_GRAFANA) if cfgc.grafana else SERVICES
    usage, tailles, temperature, services = await asyncio.gather(
        _proteger(asyncio.to_thread(shutil.disk_usage, cfg.dossier_donnees)),
        _proteger(asyncio.to_thread(_tailles, cfg, cfgc)),
        _proteger(asyncio.to_thread(_temperature)),
        _proteger(etats_services(noms)))
    libre = None if usage is None else usage.free // MO
    return {
        "place_libre_mo": libre,
        "place_totale_mo": None if usage is None else usage.total // MO,
        "alerte_place": libre is not None and usage.free < cfgc.seuil_place_mo * MO,
        "tailles_mo": tailles,
        "temperature_c": temperature,
        "services": services if services is not None else {nom: None for nom in noms},
    }


async def route_sante(request: Request) -> JSONResponse:
    return JSONResponse(await mesurer(request.app.state.cfg, request.app.state.cfgc))


async def route_grafana(request: Request) -> JSONResponse:
    return JSONResponse({"adresse": request.app.state.cfgc.grafana})


def _entier(valeur: str | None) -> int | None:
    return None if valeur is None else int(valeur)


async def route_journal(request: Request) -> JSONResponse:
    try:
        avant = _entier(request.query_params.get("avant"))
        n = _entier(request.query_params.get("n"))
    except ValueError:
        return JSONResponse({"erreur": "parametre invalide"}, status_code=400)
    n = JOURNAL_DEFAUT if n is None else max(1, min(n, JOURNAL_MAX))
    # console.db ne se lit que dans la boucle ; requete indexee, rapide
    return JSONResponse(base_console.journal(request.app.state.console_db, avant, n))


routes = [
    Route("/api/sante", route_sante),
    Route("/api/grafana", route_grafana),
    Route("/api/journal", route_journal),
]
