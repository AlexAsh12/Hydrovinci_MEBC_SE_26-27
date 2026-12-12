/* Boite noire : enregistre sur la carte SD tout ce que le tableau de bord
 * diffuse (trames ESP decodees, GPS, vitesse, 4G, SMS, messages du sol)
 * et son journal, pour l'analyse et la station au sol.
 *
 * Format : un evenement JSON par ligne, avec l'heure en tete :
 *   {"ts":1765558273123,"up":81234,"t":"imu",...}
 *   ts = heure de la Pi en ms depuis 1970 (fausse tant que l'horloge n'est
 *        pas synchronisee : voir les lignes "session" et "horloge")
 *   up = ms depuis le demarrage de la Pi (toujours fiable, sert a recaler)
 *
 * Fichiers : <dossier>/boite_NNNNNN_AAAAMMJJ-HHMMSS.jsonl, un nouveau a
 * chaque demarrage puis toutes les heures ; les fichiers termines sont
 * compresses (gzip). NNNNNN croit toujours, meme si l'horloge est fausse.
 *
 * Carte SD menagee : ecriture groupee toutes les 2 s, mise en securite sur
 * la carte (fdatasync) toutes les 10 s ; une coupure de courant perd au
 * plus les 10 dernieres secondes. Les plus vieux fichiers sont effaces
 * quand la place manque. Aucune erreur (carte pleine, en lecture seule...)
 * n'arrete le tableau de bord : la boite noire se met en pause et reessaie.
 *
 * Fonctionne sur Linux seulement (fichiers, gzip lance en tache de fond). */
#ifndef BOITE_NOIRE_H
#define BOITE_NOIRE_H

#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#define BN_TAILLE_TAMPON 65536
#define BN_TAILLE_CHEMIN 256
#define BN_PERIODE_ECRITURE_MS 2000u
#define BN_PERIODE_SYNCHRO_MS 10000u
#define BN_PERIODE_MENAGE_MS 60000u
#define BN_DUREE_FICHIER_MS 3600000u
#define BN_TAILLE_MAX_FICHIER (20u * 1024u * 1024u)
#define BN_DELAI_REESSAI_MS 60000u

typedef void (*bn_journal_t)(void *ctx, const char *texte);

typedef struct {
    char dossier[BN_TAILLE_CHEMIN];
    char fichier[BN_TAILLE_CHEMIN];   /* fichier en cours (chemin complet), "" si aucun */
    int fd;
    uint32_t numero;                  /* NNNNNN du fichier en cours */
    char tampon[BN_TAILLE_TAMPON];
    size_t n;
    uint64_t octets_fichier;
    uint64_t debut_fichier_ms, dernier_vidage_ms, derniere_synchro_ms, dernier_menage_ms;
    uint64_t prochain_essai_ms;       /* fichier a (re)ouvrir a partir de cet instant */
    int actif;                        /* 0 : desactivee (pas de dossier) */
    int horloge_synchro;              /* -1 : pas encore regardee */
    int dans_journal;                 /* evite qu'un message de la boite noire s'enregistre en boucle */

    /* Reglages (modifiables apres bn_ouvrir, par les tests surtout) */
    int compresser;                   /* 1 : gzip des fichiers termines */
    uint64_t max_total;               /* octets gardes au plus pour tous les fichiers */
    uint64_t min_libre;               /* octets a laisser libres sur la carte */

    pid_t compression;                /* gzip en cours, 0 si aucun */
    uint64_t lignes, lignes_perdues;
    bn_journal_t journal;
    void *ctx;
} boite_noire_t;

/* Prepare la boite noire dans dossier (cree s'il manque) et ouvre le
 * premier fichier. dossier NULL ou vide : boite noire desactivee.
 * Retourne 0, ou -1 si le fichier n'a pas pu etre ouvert (nouvel essai
 * automatique dans bn_tick). */
int bn_ouvrir(boite_noire_t *bn, const char *dossier, uint64_t t_ms, bn_journal_t journal, void *ctx);

/* Enregistre un evenement JSON ("{...}") ; ignore tout autre texte. */
void bn_ecrire(boite_noire_t *bn, const char *json, uint64_t t_ms);

/* Enregistre {"t":sorte,"texte":"..."} (texte echappe). */
void bn_ecrire_texte(boite_noire_t *bn, const char *sorte, const char *texte, uint64_t t_ms);

/* A appeler souvent (boucle principale) : ecriture, synchro, nouveau
 * fichier toutes les heures, compression et menage. */
void bn_tick(boite_noire_t *bn, uint64_t t_ms);

/* Ecrit ce qui reste et ferme le fichier (arret du programme). */
void bn_fermer(boite_noire_t *bn);

#endif /* BOITE_NOIRE_H */
