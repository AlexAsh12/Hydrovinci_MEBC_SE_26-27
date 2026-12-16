/* Donnees passees par la 4G. Voir compteur_4g.h. */
#include "compteur_4g.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "fichier.h"

static int lire_nombre(const char *dossier, const char *nom, uint64_t *v)
{
    char chemin[256], texte[32];
    fi_chemin(chemin, sizeof chemin, dossier, nom);
    return fi_lire(chemin, texte, sizeof texte) && sscanf(texte, "%" SCNu64, v) == 1;
}

/* Ajoute ce qui est passe depuis la derniere lecture */
static void lire(compteur_4g_t *c)
{
    uint64_t rx, tx;
    if (!lire_nombre(c->dossier_stats, "rx_bytes", &rx) || !lire_nombre(c->dossier_stats, "tx_bytes", &tx)) {
        return;  /* module absent */
    }
    const uint64_t brut = rx + tx;
    c->total += brut >= c->brut ? brut - c->brut : brut;  /* plus petit : reparti de zero */
    c->brut = brut;
}

static void garder(compteur_4g_t *c)
{
    char texte[120];
    if (c->total == c->garde) return;
    snprintf(texte, sizeof texte, "%" PRIu64 " %" PRIu64 " %s\n", c->total, c->brut, c->demarrage);
    if (fi_ecrire(c->fichier, texte) == 0) c->garde = c->total;
}

void c4_init(compteur_4g_t *c, const char *dossier, const char *dossier_stats, const char *fichier_demarrage)
{
    memset(c, 0, sizeof *c);
    c->dossier_stats = dossier_stats;
    fi_chemin(c->fichier, sizeof c->fichier, dossier, "octets_4g");
    char texte[120], demarrage[40] = "";
    if (fi_lire(fichier_demarrage, texte, sizeof texte)) sscanf(texte, "%39s", c->demarrage);
    uint64_t total, brut;
    if (fi_lire(c->fichier, texte, sizeof texte) &&
        sscanf(texte, "%" SCNu64 " %" SCNu64 " %39s", &total, &brut, demarrage) >= 2) {
        c->total = c->garde = total;
        /* Service relance sans redemarrage de la Pi : le noyau continue son
         * compte, on reprend ou on en etait */
        if (c->demarrage[0] && strcmp(demarrage, c->demarrage) == 0) c->brut = brut;
    }
    lire(c);
}

void c4_tick(compteur_4g_t *c, uint64_t t)
{
    if (c->derniere_lecture && t - c->derniere_lecture < C4_PERIODE_MS) return;
    c->derniere_lecture = t ? t : 1;
    lire(c);
    if (t - c->derniere_ecriture >= C4_PERIODE_DISQUE_MS) {
        c->derniere_ecriture = t;
        garder(c);
    }
}

void c4_fermer(compteur_4g_t *c)
{
    lire(c);
    garder(c);
}
