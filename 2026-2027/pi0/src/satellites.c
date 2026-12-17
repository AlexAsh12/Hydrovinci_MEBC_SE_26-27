/* Satellites captes, d'apres les phrases NMEA GSV. */
#include "satellites.h"

#include <stdlib.h>
#include <string.h>

void sat_init(satellites_t *s)
{
    memset(s, 0, sizeof *s);
}

static int hexa(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return -1;
}

/* "$...*hh" avec une somme juste : 1, et la ligne est coupee avant '*' */
static int somme_juste(char *l)
{
    char *fin = strchr(l, '*');
    if (l[0] != '$' || !fin || hexa(fin[1]) < 0 || hexa(fin[2]) < 0 || fin[3]) return 0;
    unsigned char somme = 0;
    for (const char *p = l + 1; p < fin; ++p) somme ^= (unsigned char)*p;
    *fin = '\0';
    return somme == hexa(fin[1]) * 16 + hexa(fin[2]);
}

/* Garde les SAT_POUR_POSITION plus grandes forces, en ordre decroissant */
static void classer(unsigned char *forts, int force)
{
    if (force > 99) force = 99;     /* deux chiffres dans la phrase */
    for (int i = 0; i < SAT_POUR_POSITION; ++i) {
        if (force > forts[i]) {
            const int suivante = forts[i];
            forts[i] = (unsigned char)force;
            force = suivante;
        }
    }
}

static void lire_gsv(satellites_t *s, char *l, uint64_t t)
{
    int i = 0;
    while (i < SAT_NB_SYSTEMES && s->sys[i].code[0] && memcmp(s->sys[i].code, l + 1, 2) != 0) i++;
    if (i == SAT_NB_SYSTEMES) return;
    memcpy(s->sys[i].code, l + 1, 2);

    /* champs : 0 "$GPGSV", 1 nombre de phrases, 2 numero, 3 annonces, puis
     * quatre par satellite ; ce qui reste a la fin n'en est pas un */
    char *champs[24];
    int n = 0;
    for (char *p = l; p && n < 24; ++n) {
        champs[n] = p;
        p = strchr(p, ',');
        if (p) *p++ = '\0';
    }
    if (n < 4) return;
    const int total = atoi(champs[1]), numero = atoi(champs[2]);
    if (numero < 1 || numero > 9 || total > 9) return;
    if (numero == 1) {
        s->sys[i].en_cours = 0;
        memset(s->sys[i].forts_en_cours, 0, sizeof s->sys[i].forts_en_cours);
    } else if (numero != s->sys[i].attendue) {
        s->sys[i].attendue = 0;     /* une phrase manque : attendre la serie suivante */
        return;
    }
    for (int k = 4; k + 3 < n; k += 4) {
        const int force = atoi(champs[k + 3]);
        if (!champs[k][0] || force <= 0) continue;
        s->sys[i].en_cours++;
        classer(s->sys[i].forts_en_cours, force);
    }
    s->sys[i].attendue = numero + 1;
    if (numero >= total) {
        s->sys[i].captes = s->sys[i].en_cours;
        memcpy(s->sys[i].forts, s->sys[i].forts_en_cours, sizeof s->sys[i].forts);
        s->sys[i].vu = t;
        s->sys[i].attendue = 0;
    }
}

void sat_recevoir(satellites_t *s, const char *data, size_t n, uint64_t t)
{
    for (size_t i = 0; i < n; ++i) {
        const char c = data[i];
        if (c != '\r' && c != '\n') {
            if (s->n < sizeof s->ligne - 1) s->ligne[s->n++] = c;
            else s->trop_longue = 1;
            continue;
        }
        s->ligne[s->n] = '\0';
        /* strlen : un octet nul dans la ligne la rend illisible */
        if (s->n > 6 && !s->trop_longue && strlen(s->ligne) == s->n && somme_juste(s->ligne)) {
            s->derniere_phrase = t;
            s->entendu = 1;
            if (strlen(s->ligne) > 6 && memcmp(s->ligne + 3, "GSV,", 4) == 0) lire_gsv(s, s->ligne, t);
        }
        s->n = 0;
        s->trop_longue = 0;
    }
}

int sat_captes(const satellites_t *s, uint64_t t)
{
    if (!s->entendu || t - s->derniere_phrase > SAT_PERIME_MS) return -1;
    int total = 0;
    for (int i = 0; i < SAT_NB_SYSTEMES; ++i) {
        if (s->sys[i].captes > 0 && t - s->sys[i].vu <= SAT_PERIME_MS) total += s->sys[i].captes;
    }
    return total;
}

int sat_force(const satellites_t *s, uint64_t t)
{
    unsigned char forts[SAT_POUR_POSITION] = {0};
    for (int i = 0; i < SAT_NB_SYSTEMES; ++i) {
        if (s->sys[i].captes <= 0 || t - s->sys[i].vu > SAT_PERIME_MS) continue;
        for (int k = 0; k < SAT_POUR_POSITION; ++k) classer(forts, s->sys[i].forts[k]);
    }
    int somme = 0, n = 0;
    while (n < SAT_POUR_POSITION && forts[n]) somme += forts[n++];
    return n ? (somme + n / 2) / n : -1;
}
