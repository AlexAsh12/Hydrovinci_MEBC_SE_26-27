/* Reseau de la Pi : lien actif, test d'Internet par lien, priorite Wi-Fi /
 * 4G avec relais automatique. Voir reseau.h. */
#define _GNU_SOURCE  /* closefrom */
#include "reseau.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#define DELAI_NMCLI_MS 15000u

static const char *const cibles[] = {"1.1.1.1", "9.9.9.9", "8.8.8.8"};
static const char *const noms_liens[RS_NB] = {"Wi-Fi", "4G"};

/* ------------------------------------------------------------------ */
/* Fonctions pures                                                     */
/* ------------------------------------------------------------------ */

void rs_lire_routes(const char *texte, const char *const ifaces[RS_NB], char *actif, size_t taille,
                    long metriques[RS_NB])
{
    long meilleure = -1;
    if (taille) actif[0] = '\0';
    for (int i = 0; i < RS_NB; ++i) metriques[i] = -1;
    const char *ligne = texte ? strchr(texte, '\n') : NULL;  /* saute l'en-tete */
    while (ligne) {
        ++ligne;
        char iface[16];
        unsigned long dest, passerelle, masque;
        unsigned drapeaux;
        long metrique;
        if (sscanf(ligne, "%15s %lx %lx %x %*d %*d %ld %lx", iface, &dest, &passerelle, &drapeaux, &metrique,
                   &masque) == 6 &&
            dest == 0 && masque == 0 && (drapeaux & 1u) && metrique >= 0) {
            if (meilleure < 0 || metrique < meilleure) {
                meilleure = metrique;
                if (taille) snprintf(actif, taille, "%s", iface);
            }
            for (int i = 0; i < RS_NB; ++i) {
                if (ifaces[i] && strcmp(iface, ifaces[i]) == 0 && (metriques[i] < 0 || metrique < metriques[i])) {
                    metriques[i] = metrique;
                }
            }
        }
        ligne = strchr(ligne, '\n');
    }
}

const char *rs_sorte(const char *iface)
{
    if (!iface || !iface[0]) return "aucun";
    if (strncmp(iface, "wl", 2) == 0) return "wifi";
    if (strncmp(iface, "usb", 3) == 0 || strncmp(iface, "wwan", 4) == 0 || strncmp(iface, "ppp", 3) == 0) {
        return "4g";
    }
    if (strncmp(iface, "eth", 3) == 0 || strncmp(iface, "en", 2) == 0) return "filaire";
    return "autre";
}

static int utilisable(int etat)
{
    return etat == RS_OK || etat == RS_INCONNU;
}

int rs_4g_devant(int priorite, int etat_wifi, int etat_4g)
{
    if (priorite == RS_4G) {
        return utilisable(etat_4g) || !utilisable(etat_wifi);
    }
    return !utilisable(etat_wifi) && utilisable(etat_4g);
}

int rs_lire_priorite(const char *texte)
{
    if (!texte) return -1;
    while (*texte == ' ' || *texte == '\t' || *texte == '\r' || *texte == '\n') ++texte;
    size_t n = strlen(texte);
    while (n && (texte[n - 1] == ' ' || texte[n - 1] == '\t' || texte[n - 1] == '\r' || texte[n - 1] == '\n')) {
        --n;
    }
    if (n == 2 && strncasecmp(texte, "4g", 2) == 0) return RS_4G;
    if ((n == 4 && strncasecmp(texte, "wifi", 4) == 0) || (n == 5 && strncasecmp(texte, "wi-fi", 5) == 0)) {
        return RS_WIFI;
    }
    return -1;
}

int rs_nouvel_etat(int etat, int *compteur, int resultat)
{
    if (resultat == etat) {
        *compteur = 0;
        return etat;
    }
    if (etat == RS_INCONNU || etat == RS_ABSENT || resultat == RS_ABSENT) {
        *compteur = 0;
        return resultat;
    }
    if (++*compteur >= RS_ECHECS_POUR_CHANGER) {
        *compteur = 0;
        return resultat;
    }
    return etat;
}

/* ------------------------------------------------------------------ */
/* Etat, journal, priorite gardee                                      */
/* ------------------------------------------------------------------ */

static void noter(reseau_t *r, const char *format, ...) __attribute__((format(printf, 2, 3)));
static void noter(reseau_t *r, const char *format, ...)
{
    if (!r->journal) return;
    char texte[200];
    va_list a;
    va_start(a, format);
    vsnprintf(texte, sizeof texte, format, a);
    va_end(a);
    r->journal(r->ctx, texte);
}

static void charger_priorite(reseau_t *r)
{
    if (!r->fichier_priorite[0]) return;
    const int fd = open(r->fichier_priorite, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return;  /* jamais choisi : Wi-Fi */
    char texte[32];
    const ssize_t n = read(fd, texte, sizeof texte - 1);
    close(fd);
    if (n <= 0) return;
    texte[n] = '\0';
    const int p = rs_lire_priorite(texte);
    if (p >= 0) r->priorite = p;
}

static int garder_priorite(reseau_t *r)
{
    if (!r->fichier_priorite[0]) return 0;
    char provisoire[sizeof r->fichier_priorite + 8];
    const int k = snprintf(provisoire, sizeof provisoire, "%s.tmp", r->fichier_priorite);
    if (k < 0 || (size_t)k >= sizeof provisoire) return -1;
    const int fd = open(provisoire, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0640);
    if (fd < 0) return -1;
    const char *texte = r->priorite == RS_4G ? "4g\n" : "wifi\n";
    const size_t n = strlen(texte);
    const int ok = write(fd, texte, n) == (ssize_t)n && fsync(fd) == 0;
    close(fd);
    if (!ok || rename(provisoire, r->fichier_priorite) != 0) {
        unlink(provisoire);
        return -1;
    }
    return 0;
}

void rs_init(reseau_t *r, const char *dossier, rs_journal_t journal, void *ctx)
{
    memset(r, 0, sizeof *r);
    r->iface[RS_WIFI] = "wlan0";
    r->iface[RS_4G] = "usb0";
    r->priorite = RS_WIFI;
    for (int i = 0; i < RS_NB; ++i) {
        r->etat[i] = RS_INCONNU;
        r->fd_test[i] = -1;
    }
    r->metrique_4g = -1;
    r->journal = journal;
    r->ctx = ctx;
    r->fichier_routes = "/proc/net/route";
    r->bascule_active = 1;
    if (dossier && dossier[0]) {
        const int k = snprintf(r->fichier_priorite, sizeof r->fichier_priorite, "%s/priorite_reseau", dossier);
        if (k < 0 || (size_t)k >= sizeof r->fichier_priorite) r->fichier_priorite[0] = '\0';
    }
    charger_priorite(r);
    r->devant_4g = rs_4g_devant(r->priorite, r->etat[RS_WIFI], r->etat[RS_4G]);
}

int rs_definir_priorite(reseau_t *r, int priorite, uint64_t t)
{
    if (priorite != RS_WIFI && priorite != RS_4G) return -1;
    if (priorite != r->priorite) {
        r->priorite = priorite;
        noter(r, "reseau : priorite %s", noms_liens[priorite]);
    }
    if (garder_priorite(r) != 0) {
        noter(r, "reseau : priorite non enregistree (%s)", r->fichier_priorite);
    }
    r->derniere_bascule = 0;  /* applique tout de suite */
    r->prochain_test = t;     /* et reteste les deux liens */
    return 0;
}

/* ------------------------------------------------------------------ */
/* Routes et tests d'Internet                                          */
/* ------------------------------------------------------------------ */

static void lire_routes(reseau_t *r)
{
    char texte[4096];
    texte[0] = '\0';
    const int fd = open(r->fichier_routes, O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
        size_t n = 0;
        ssize_t k;
        while (n < sizeof texte - 1 && (k = read(fd, texte + n, sizeof texte - 1 - n)) > 0) n += (size_t)k;
        texte[n] = '\0';
        close(fd);
    }
    long metriques[RS_NB];
    rs_lire_routes(texte, r->iface, r->actif, sizeof r->actif, metriques);
    r->metrique_4g = metriques[RS_4G];
    for (int i = 0; i < RS_NB; ++i) {
        if (metriques[i] < 0) {
            if (r->fd_test[i] >= 0) {
                close(r->fd_test[i]);
                r->fd_test[i] = -1;
            }
            r->etat[i] = rs_nouvel_etat(r->etat[i], &r->compteur[i], RS_ABSENT);
        } else if (r->etat[i] == RS_ABSENT) {
            r->etat[i] = RS_INCONNU;  /* lien revenu : a tester */
            r->compteur[i] = 0;
            r->prochain_test = 0;
        }
    }
}

static void resultat(reseau_t *r, int i, int res)
{
    r->etat[i] = rs_nouvel_etat(r->etat[i], &r->compteur[i], res);
}

static void lancer_test(reseau_t *r, int i, uint64_t t)
{
    const int fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0) return;
    /* Sans privilege depuis Linux 5.7 : la connexion sort par ce lien, quelle
     * que soit la table de routage */
    if (setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, r->iface[i], (socklen_t)strlen(r->iface[i])) != 0) {
        const int e = errno;
        close(fd);
        resultat(r, i, e == ENODEV ? RS_ABSENT : RS_COUPE);
        return;
    }
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons(443);
    inet_pton(AF_INET, cibles[r->cible % (sizeof cibles / sizeof cibles[0])], &a.sin_addr);
    if (connect(fd, (struct sockaddr *)&a, sizeof a) == 0) {
        close(fd);
        resultat(r, i, RS_OK);
    } else if (errno == EINPROGRESS) {
        r->fd_test[i] = fd;
        r->debut_test[i] = t;
    } else {
        close(fd);
        resultat(r, i, RS_COUPE);
    }
}

static void suivre_tests(reseau_t *r, uint64_t t)
{
    struct pollfd pf[RS_NB];
    int idx[RS_NB];
    nfds_t n = 0;
    for (int i = 0; i < RS_NB; ++i) {
        idx[i] = -1;
        if (r->fd_test[i] < 0) continue;
        idx[i] = (int)n;
        pf[n].fd = r->fd_test[i];
        pf[n].events = POLLOUT;
        pf[n].revents = 0;
        ++n;
    }
    if (n == 0) return;
    if (poll(pf, n, 0) < 0) return;
    for (int i = 0; i < RS_NB; ++i) {
        if (idx[i] < 0) continue;
        int fini = 0, res = RS_COUPE;
        if (pf[idx[i]].revents) {
            int e = 0;
            socklen_t l = sizeof e;
            getsockopt(r->fd_test[i], SOL_SOCKET, SO_ERROR, &e, &l);
            fini = 1;
            res = e == 0 ? RS_OK : RS_COUPE;
        } else if (t - r->debut_test[i] >= RS_DELAI_TEST_MS) {
            fini = 1;  /* pas de reponse : lien sans Internet */
        }
        if (fini) {
            close(r->fd_test[i]);
            r->fd_test[i] = -1;
            resultat(r, i, res);
        }
    }
}

/* ------------------------------------------------------------------ */
/* Bascule (nmcli)                                                     */
/* ------------------------------------------------------------------ */

static void lancer_bascule(reseau_t *r, int devant, uint64_t t)
{
    char m4[16], m6[16];
    snprintf(m4, sizeof m4, "%d", devant ? RS_METRIQUE_4G_DEVANT : RS_METRIQUE_4G_DERRIERE);
    snprintf(m6, sizeof m6, "%d", devant ? RS_METRIQUE6_4G_DEVANT : RS_METRIQUE6_4G_DERRIERE);
    r->derniere_bascule = t ? t : 1;
    const pid_t pid = fork();
    if (pid == 0) {
        const int nul = open("/dev/null", O_RDWR);
        if (nul >= 0) {
            dup2(nul, 0);
            dup2(nul, 1);
            dup2(nul, 2);
        }
        closefrom(3);  /* ni les clients web ni les ports serie */
        execlp("nmcli", "nmcli", "device", "modify", r->iface[RS_4G], "ipv4.route-metric", m4, "ipv6.route-metric",
               m6, (char *)NULL);
        _exit(127);
    }
    if (pid > 0) r->bascule = pid;
}

static void suivre_bascule(reseau_t *r, uint64_t t)
{
    if (r->bascule <= 0) return;
    int statut;
    const pid_t k = waitpid(r->bascule, &statut, WNOHANG);
    if (k == 0) {
        if (t - r->derniere_bascule > DELAI_NMCLI_MS) kill(r->bascule, SIGKILL);  /* NetworkManager fige */
        return;
    }
    const int ok = k == r->bascule && WIFEXITED(statut) && WEXITSTATUS(statut) == 0;
    r->bascule = 0;
    if (!ok && !r->bascule_ratee) {
        noter(r, "reseau : bascule impossible (nmcli refuse : relancer sudo ./kiosque/installer.sh)");
    } else if (ok && r->bascule_ratee) {
        noter(r, "reseau : bascule de nouveau possible");
    }
    r->bascule_ratee = !ok;
}

/* ------------------------------------------------------------------ */

int rs_tick(reseau_t *r, uint64_t t)
{
    const int avant_etat[RS_NB] = {r->etat[RS_WIFI], r->etat[RS_4G]};
    char avant_actif[sizeof r->actif];
    memcpy(avant_actif, r->actif, sizeof avant_actif);
    const int avant_devant = r->devant_4g, avant_ratee = r->bascule_ratee;

    suivre_bascule(r, t);
    if (r->derniere_lecture == 0 || t - r->derniere_lecture >= RS_PERIODE_ROUTES_MS) {
        r->derniere_lecture = t ? t : 1;
        lire_routes(r);
    }
    suivre_tests(r, t);
    if (t >= r->prochain_test) {
        r->prochain_test = t + RS_PERIODE_TEST_MS;
        ++r->cible;
        for (int i = 0; i < RS_NB; ++i) {
            if (r->etat[i] != RS_ABSENT && r->fd_test[i] < 0) lancer_test(r, i, t);
        }
    }

    r->devant_4g = rs_4g_devant(r->priorite, r->etat[RS_WIFI], r->etat[RS_4G]);
    if (r->devant_4g != avant_devant) {
        const int prefere = r->priorite == RS_4G;
        noter(r, "reseau : %s devant%s", r->devant_4g ? "4G" : "Wi-Fi",
              r->devant_4g == prefere ? "" : r->devant_4g ? " (Wi-Fi sans Internet)" : " (4G sans Internet)");
    }
    /* La metrique lue est celle d'IPv4 ; IPv6 est changee en meme temps */
    const long voulue = r->devant_4g ? RS_METRIQUE_4G_DEVANT : RS_METRIQUE_4G_DERRIERE;
    /* Pas de bascule tant qu'un lien present n'a pas encore ete teste */
    const int en_attente = r->etat[RS_WIFI] == RS_INCONNU || r->etat[RS_4G] == RS_INCONNU;
    if (r->bascule_active && r->bascule == 0 && !en_attente && r->metrique_4g >= 0 && r->metrique_4g != voulue &&
        (r->derniere_bascule == 0 || t - r->derniere_bascule >= RS_DELAI_BASCULE_MS)) {
        lancer_bascule(r, r->devant_4g, t);
    }

    return r->etat[RS_WIFI] != avant_etat[RS_WIFI] || r->etat[RS_4G] != avant_etat[RS_4G] ||
           strcmp(r->actif, avant_actif) != 0 || r->devant_4g != avant_devant || r->bascule_ratee != avant_ratee;
}

size_t rs_json(const reseau_t *r, char *tampon, size_t taille)
{
    const int k = snprintf(tampon, taille,
                           "{\"t\":\"reseau\",\"actif\":\"%s\",\"iface\":\"%s\",\"priorite\":\"%s\",\"wifi\":%d,"
                           "\"4g\":%d,\"bascule\":%d}",
                           rs_sorte(r->actif), r->actif, r->priorite == RS_4G ? "4g" : "wifi", r->etat[RS_WIFI],
                           r->etat[RS_4G], !r->bascule_ratee);
    return (k < 0 || (size_t)k >= taille) ? 0 : (size_t)k;
}

void rs_fermer(reseau_t *r)
{
    for (int i = 0; i < RS_NB; ++i) {
        if (r->fd_test[i] >= 0) close(r->fd_test[i]);
        r->fd_test[i] = -1;
    }
}
