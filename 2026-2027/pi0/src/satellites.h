/* Satellites captes par le recepteur GPS, meme quand il n'a pas encore de
 * position : lus dans les phrases NMEA "GSV" de son port NMEA.
 * Aucune entree/sortie ici (teste sur PC) : le port est dans sim7600.c.
 *
 *   $GPGSV,2,1,07,10,17,049,25,32,35,073,22,01,59,291,,02,79,004,,1*61
 *     2 phrases, n. 1, 7 satellites annonces, puis par satellite : numero,
 *     hauteur, azimut, force du signal (vide : annonce mais pas capte) */
#ifndef SATELLITES_H
#define SATELLITES_H

#include <stddef.h>
#include <stdint.h>

#define SAT_NB_SYSTEMES 8           /* GPS, GLONASS, Galileo, BeiDou... */
#define SAT_PERIME_MS 5000u         /* plus de phrase depuis : compte oublie */
#define SAT_POUR_POSITION 4         /* il en faut 4 pour calculer une position */

typedef struct {
    char ligne[128];
    size_t n;
    int trop_longue;
    struct {
        char code[2];               /* "GP", "GL"... ; vide : case libre */
        int attendue;               /* prochaine phrase de la serie, 0 : aucune en cours */
        int en_cours, captes;       /* satellites captes : serie en cours, derniere complete */
        /* les plus forts de chacune, du plus fort au plus faible, en dB-Hz (0 : aucun) */
        unsigned char forts_en_cours[SAT_POUR_POSITION], forts[SAT_POUR_POSITION];
        uint64_t vu;                /* fin de la derniere serie complete */
    } sys[SAT_NB_SYSTEMES];
    uint64_t derniere_phrase;       /* derniere phrase NMEA correcte, quelle qu'elle soit */
    int entendu;                    /* il y en a eu au moins une */
} satellites_t;

void sat_init(satellites_t *s);
void sat_recevoir(satellites_t *s, const char *data, size_t n, uint64_t t);
/* Nombre de satellites captes, -1 si le recepteur ne dit rien */
int sat_captes(const satellites_t *s, uint64_t t);
/* Force du signal en dB-Hz : moyenne des 4 satellites les plus forts (de ceux
 * qu'il y a s'ils sont moins), -1 si aucun n'est capte. Environ 40 a ciel
 * ouvert ; sous 30, le recepteur a du mal a trouver sa position. */
int sat_force(const satellites_t *s, uint64_t t);

#endif /* SATELLITES_H */
