/* Boite noire : voir boite_noire.h */
#define _GNU_SOURCE
#include "boite_noire.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/timex.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define PREFIXE "boite_"
#define MAX_FICHIERS 2048

static void noter(boite_noire_t *bn, const char *format, ...) __attribute__((format(printf, 2, 3)));
static void noter(boite_noire_t *bn, const char *format, ...)
{
    if (!bn->journal) return;
    char texte[400];
    va_list a;
    va_start(a, format);
    vsnprintf(texte, sizeof texte, format, a);
    va_end(a);
    bn->dans_journal = 1;  /* le journal du tableau de bord rappelle bn_ecrire_texte */
    bn->journal(bn->ctx, texte);
    bn->dans_journal = 0;
}

static int64_t heure_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

/* Horloge synchronisee (NTP) ? Sans horloge sauvegardee, la Pi demarre a
 * une heure fausse jusqu'a ce qu'elle trouve Internet. */
static int horloge_synchro(void)
{
    struct timex tx;
    memset(&tx, 0, sizeof tx);
    const int r = adjtimex(&tx);
    return r >= 0 && r != TIME_ERROR && !(tx.status & STA_UNSYNC);
}

/* "boite_000042_..." -> 42 ; 0 si le nom n'est pas un fichier de la boite noire */
static uint32_t numero_fichier(const char *nom)
{
    if (strncmp(nom, PREFIXE, sizeof PREFIXE - 1) != 0) return 0;
    const char *p = nom + sizeof PREFIXE - 1;
    uint32_t n = 0;
    int chiffres = 0;
    while (*p >= '0' && *p <= '9' && chiffres < 9) {
        n = n * 10u + (uint32_t)(*p++ - '0');
        ++chiffres;
    }
    if (chiffres != 6 || *p != '_') return 0;
    if (!strstr(p, ".jsonl")) return 0;
    return n;
}

static int finit_par(const char *s, const char *fin)
{
    const size_t a = strlen(s), b = strlen(fin);
    return a >= b && strcmp(s + a - b, fin) == 0;
}

/* ------------------------------------------------------------------ */
/* Fichier en cours                                                    */
/* ------------------------------------------------------------------ */

/* Ecrit le tampon dans le fichier. En cas d'echec : pause, nouvel essai
 * plus tard (le tampon est perdu, la boucle du tableau de bord jamais
 * bloquee). */
static void vider(boite_noire_t *bn, uint64_t t_ms)
{
    if (bn->n == 0) return;
    if (bn->fd < 0) {
        bn->n = 0;
        return;
    }
    size_t fait = 0;
    while (fait < bn->n) {
        const ssize_t w = write(bn->fd, bn->tampon + fait, bn->n - fait);
        if (w < 0 && errno == EINTR) continue;
        if (w <= 0) {
            noter(bn, "boite noire : ecriture impossible (%s), pause de %u s", strerror(errno),
                  BN_DELAI_REESSAI_MS / 1000u);
            close(bn->fd);
            bn->fd = -1;
            bn->fichier[0] = '\0';
            bn->prochain_essai_ms = t_ms + BN_DELAI_REESSAI_MS;
            bn->n = 0;
            return;
        }
        fait += (size_t)w;
    }
    bn->octets_fichier += bn->n;
    bn->n = 0;
}

static void fermer_fichier(boite_noire_t *bn, uint64_t t_ms)
{
    vider(bn, t_ms);
    if (bn->fd >= 0) {
        fdatasync(bn->fd);
        close(bn->fd);
        bn->fd = -1;
    }
    bn->fichier[0] = '\0';
}

/* Plus grand numero deja present dans le dossier */
static uint32_t dernier_numero(const char *dossier)
{
    uint32_t max = 0;
    DIR *d = opendir(dossier);
    if (!d) return 0;
    const struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        const uint32_t n = numero_fichier(e->d_name);
        if (n > max) max = n;
    }
    closedir(d);
    return max;
}

static void ajouter_ligne(boite_noire_t *bn, const char *ligne, size_t l, uint64_t t_ms);

static int ouvrir_fichier(boite_noire_t *bn, uint64_t t_ms)
{
    if (mkdir(bn->dossier, 0750) != 0 && errno != EEXIST) {
        noter(bn, "boite noire : dossier %s impossible a creer (%s)", bn->dossier, strerror(errno));
        bn->prochain_essai_ms = t_ms + BN_DELAI_REESSAI_MS;
        return -1;
    }
    const uint32_t numero = dernier_numero(bn->dossier) + 1u;
    if (numero > 999999u) {
        noter(bn, "boite noire : numerotation pleine dans %s", bn->dossier);
        bn->prochain_essai_ms = t_ms + BN_DELAI_REESSAI_MS;
        return -1;
    }
    char date[32];
    const time_t maintenant = time(NULL);
    strftime(date, sizeof date, "%Y%m%d-%H%M%S", localtime(&maintenant));
    char chemin[BN_TAILLE_CHEMIN];
    const int k = snprintf(chemin, sizeof chemin, "%s/" PREFIXE "%06u_%s.jsonl", bn->dossier, (unsigned)numero, date);
    if (k < 0 || (size_t)k >= sizeof chemin) {
        noter(bn, "boite noire : chemin trop long");
        bn->actif = 0;
        return -1;
    }
    const int fd = open(chemin, O_WRONLY | O_CREAT | O_EXCL | O_APPEND | O_CLOEXEC, 0640);
    if (fd < 0) {
        noter(bn, "boite noire : %s impossible a ouvrir (%s), nouvel essai dans %u s", chemin, strerror(errno),
              BN_DELAI_REESSAI_MS / 1000u);
        bn->prochain_essai_ms = t_ms + BN_DELAI_REESSAI_MS;
        return -1;
    }
    bn->fd = fd;
    bn->numero = numero;
    memcpy(bn->fichier, chemin, (size_t)k + 1);
    bn->octets_fichier = 0;
    bn->debut_fichier_ms = t_ms;
    bn->derniere_synchro_ms = t_ms;
    bn->dernier_vidage_ms = t_ms;
    bn->horloge_synchro = horloge_synchro();

    /* Premiere ligne : de quoi relire le fichier sans rien savoir d'autre */
    char entete[BN_TAILLE_CHEMIN + 160];
    const int l = snprintf(entete, sizeof entete,
                           "{\"ts\":%lld,\"up\":%llu,\"t\":\"session\",\"version\":1,\"numero\":%u,"
                           "\"horloge_synchro\":%d}\n",
                           (long long)heure_ms(), (unsigned long long)t_ms, (unsigned)numero, bn->horloge_synchro);
    if (l > 0 && (size_t)l < sizeof entete) ajouter_ligne(bn, entete, (size_t)l, t_ms);
    noter(bn, "boite noire : %s", chemin);
    return 0;
}

/* ------------------------------------------------------------------ */
/* Compression et menage                                               */
/* ------------------------------------------------------------------ */

typedef struct {
    uint32_t numero;
    uint64_t taille;
    int compresse;
    char nom[96];
} entree_t;

static int comparer_entrees(const void *a, const void *b)
{
    const uint32_t x = ((const entree_t *)a)->numero, y = ((const entree_t *)b)->numero;
    return x < y ? -1 : x > y;
}

/* Fichiers de la boite noire, du plus vieux au plus recent. Retourne leur nombre. */
static int lister(const boite_noire_t *bn, entree_t *liste, int max)
{
    DIR *d = opendir(bn->dossier);
    if (!d) return 0;
    int n = 0;
    const struct dirent *e;
    while ((e = readdir(d)) != NULL && n < max) {
        const uint32_t numero = numero_fichier(e->d_name);
        if (!numero || strlen(e->d_name) >= sizeof liste[n].nom) continue;
        char chemin[BN_TAILLE_CHEMIN + 96];
        const int k = snprintf(chemin, sizeof chemin, "%s/%s", bn->dossier, e->d_name);
        if (k < 0 || (size_t)k >= sizeof chemin) continue;
        struct stat st;
        if (stat(chemin, &st) != 0 || !S_ISREG(st.st_mode)) continue;
        liste[n].numero = numero;
        liste[n].taille = (uint64_t)st.st_size;
        liste[n].compresse = finit_par(e->d_name, ".jsonl.gz");
        memcpy(liste[n].nom, e->d_name, strlen(e->d_name) + 1);
        ++n;
    }
    closedir(d);
    qsort(liste, (size_t)n, sizeof *liste, comparer_entrees);
    return n;
}

/* gzip d'un fichier termine, en tache de fond et en basse priorite.
 * gzip n'efface l'original qu'une fois la copie compressee complete. */
static void compresser(boite_noire_t *bn, const char *nom)
{
    char chemin[BN_TAILLE_CHEMIN + 96];
    const int k = snprintf(chemin, sizeof chemin, "%s/%s", bn->dossier, nom);
    if (k < 0 || (size_t)k >= sizeof chemin) return;
    const pid_t pid = fork();
    if (pid == 0) {
        setpriority(PRIO_PROCESS, 0, 15);
        execlp("gzip", "gzip", "-q", "-f", chemin, (char *)NULL);
        _exit(127);
    }
    if (pid > 0) bn->compression = pid;
}

static void attendre_compression(boite_noire_t *bn)
{
    if (bn->compression <= 0) return;
    int statut;
    const pid_t r = waitpid(bn->compression, &statut, WNOHANG);
    if (r == bn->compression || (r < 0 && errno == ECHILD)) {
        if (r == bn->compression && !(WIFEXITED(statut) && WEXITSTATUS(statut) == 0)) {
            noter(bn, "boite noire : compression ratee (le fichier reste non compresse)");
        }
        bn->compression = 0;
    }
}

static void menage(boite_noire_t *bn)
{
    static entree_t liste[MAX_FICHIERS];
    const int n = lister(bn, liste, MAX_FICHIERS);

    /* Place : effacer les plus vieux, jamais le fichier en cours */
    uint64_t total = 0;
    for (int i = 0; i < n; ++i) total += liste[i].taille;
    struct statvfs v;
    uint64_t libre = statvfs(bn->dossier, &v) == 0 ? (uint64_t)v.f_bavail * v.f_frsize : UINT64_MAX;
    for (int i = 0; i < n && (total > bn->max_total || libre < bn->min_libre); ++i) {
        if (liste[i].numero == bn->numero && bn->fd >= 0) continue;
        if (bn->compression > 0 && !liste[i].compresse) continue;  /* peut-etre en cours de gzip */
        char chemin[BN_TAILLE_CHEMIN + 96];
        const int k = snprintf(chemin, sizeof chemin, "%s/%s", bn->dossier, liste[i].nom);
        if (k < 0 || (size_t)k >= sizeof chemin) continue;
        if (unlink(chemin) == 0) {
            noter(bn, "boite noire : place manquante, %s efface", liste[i].nom);
            total -= liste[i].taille;
            libre += liste[i].taille;
            liste[i].numero = 0;
        }
    }

    /* Compresser le plus vieux fichier termine pas encore compresse */
    if (!bn->compresser || bn->compression > 0) return;
    for (int i = 0; i < n; ++i) {
        if (!liste[i].numero || liste[i].compresse) continue;
        if (liste[i].numero == bn->numero && bn->fd >= 0) continue;
        if (!finit_par(liste[i].nom, ".jsonl")) continue;
        compresser(bn, liste[i].nom);
        return;
    }
}

/* ------------------------------------------------------------------ */
/* Interface                                                           */
/* ------------------------------------------------------------------ */

int bn_ouvrir(boite_noire_t *bn, const char *dossier, uint64_t t_ms, bn_journal_t journal, void *ctx)
{
    memset(bn, 0, sizeof *bn);
    bn->fd = -1;
    bn->horloge_synchro = -1;
    bn->journal = journal;
    bn->ctx = ctx;
    bn->compresser = 1;
    bn->max_total = 1024ull * 1024u * 1024u;  /* 1 Go : des centaines d'heures compressees */
    bn->min_libre = 500ull * 1024u * 1024u;
    if (!dossier || !dossier[0]) {
        noter(bn, "boite noire desactivee");
        return 0;
    }
    if (strlen(dossier) >= sizeof bn->dossier - 32) {
        noter(bn, "boite noire : chemin du dossier trop long, desactivee");
        return -1;
    }
    memcpy(bn->dossier, dossier, strlen(dossier) + 1);
    bn->actif = 1;
    bn->dernier_menage_ms = t_ms;
    return ouvrir_fichier(bn, t_ms);
}

static void ajouter_ligne(boite_noire_t *bn, const char *ligne, size_t l, uint64_t t_ms)
{
    if (bn->fd < 0) {
        bn->lignes_perdues++;
        return;
    }
    if (bn->n + l > sizeof bn->tampon) vider(bn, t_ms);
    if (bn->fd < 0 || l > sizeof bn->tampon) {
        bn->lignes_perdues++;
        return;
    }
    memcpy(bn->tampon + bn->n, ligne, l);
    bn->n += l;
    bn->lignes++;
}

void bn_ecrire(boite_noire_t *bn, const char *json, uint64_t t_ms)
{
    if (!bn->actif || !json || json[0] != '{') return;
    /* {"ts":...,"up":..., puis le reste de l'evenement */
    char ligne[2048];
    const char *reste = json + 1;
    while (*reste == ' ') ++reste;
    const int vide = *reste == '}';
    const int k = snprintf(ligne, sizeof ligne, "{\"ts\":%lld,\"up\":%llu%s%s\n", (long long)heure_ms(),
                           (unsigned long long)t_ms, vide ? "" : ",", reste);
    if (k <= 0 || (size_t)k >= sizeof ligne) {
        bn->lignes_perdues++;
        return;
    }
    /* Un evenement tient sur une ligne */
    for (int i = 0; i < k - 1; ++i) {
        if (ligne[i] == '\n' || ligne[i] == '\r') ligne[i] = ' ';
    }
    ajouter_ligne(bn, ligne, (size_t)k, t_ms);
}

void bn_ecrire_texte(boite_noire_t *bn, const char *sorte, const char *texte, uint64_t t_ms)
{
    if (!bn->actif || bn->dans_journal) return;
    char json[1200];
    size_t p = 0;
    const int k = snprintf(json, sizeof json, "{\"t\":\"%s\",\"texte\":\"", sorte);
    if (k <= 0 || (size_t)k >= sizeof json) return;
    p = (size_t)k;
    for (const unsigned char *c = (const unsigned char *)texte; *c && p + 8 < sizeof json; ++c) {
        if (*c == '"' || *c == '\\') {
            json[p++] = '\\';
            json[p++] = (char)*c;
        } else if (*c >= 0x20) {
            json[p++] = (char)*c;
        } else {
            json[p++] = ' ';
        }
    }
    json[p++] = '"';
    json[p++] = '}';
    json[p] = '\0';
    bn_ecrire(bn, json, t_ms);
}

void bn_tick(boite_noire_t *bn, uint64_t t_ms)
{
    if (!bn->actif) return;
    attendre_compression(bn);

    if (bn->fd < 0) {
        if (t_ms >= bn->prochain_essai_ms) {
            menage(bn);  /* peut-etre la place qui manquait */
            ouvrir_fichier(bn, t_ms);
        }
        return;
    }
    if (t_ms - bn->dernier_vidage_ms >= BN_PERIODE_ECRITURE_MS) {
        bn->dernier_vidage_ms = t_ms;
        vider(bn, t_ms);
    }
    if (bn->fd >= 0 && t_ms - bn->derniere_synchro_ms >= BN_PERIODE_SYNCHRO_MS) {
        bn->derniere_synchro_ms = t_ms;
        vider(bn, t_ms);
        if (bn->fd >= 0) fdatasync(bn->fd);
        const int h = horloge_synchro();
        if (h != bn->horloge_synchro) {
            bn->horloge_synchro = h;
            char json[64];
            snprintf(json, sizeof json, "{\"t\":\"horloge\",\"synchro\":%d}", h);
            bn_ecrire(bn, json, t_ms);
        }
    }
    if (bn->fd >= 0 &&
        (t_ms - bn->debut_fichier_ms >= BN_DUREE_FICHIER_MS || bn->octets_fichier >= BN_TAILLE_MAX_FICHIER)) {
        fermer_fichier(bn, t_ms);
        ouvrir_fichier(bn, t_ms);
        bn->dernier_menage_ms = t_ms - BN_PERIODE_MENAGE_MS;  /* compresser l'ancien tout de suite */
    }
    if (t_ms - bn->dernier_menage_ms >= BN_PERIODE_MENAGE_MS) {
        bn->dernier_menage_ms = t_ms;
        menage(bn);
    }
}

void bn_fermer(boite_noire_t *bn)
{
    if (!bn->actif) return;
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    fermer_fichier(bn, (uint64_t)t.tv_sec * 1000u + (uint64_t)t.tv_nsec / 1000000u);
    bn->actif = 0;
}
