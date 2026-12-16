/* Donnees passees par la 4G depuis toujours (recues et envoyees), pour
 * suivre le forfait. Le noyau compte les octets de l'interface usb0 mais
 * repart de zero a chaque demarrage ou rebranchement du module : on ajoute
 * ici ce qui a bouge, et le total est garde sur le disque. */
#ifndef COMPTEUR_4G_H
#define COMPTEUR_4G_H

#include <stdint.h>

#define C4_PERIODE_MS 5000u
#define C4_PERIODE_DISQUE_MS 60000u   /* une ecriture par minute au plus */

typedef struct {
    const char *dossier_stats;   /* /sys/class/net/usb0/statistics (changeable : tests) */
    char fichier[256];           /* "" : total non garde */
    char demarrage[40];          /* identifiant du demarrage du systeme */
    uint64_t total;              /* octets */
    uint64_t brut;               /* derniere valeur du noyau */
    uint64_t garde;              /* total ecrit sur le disque */
    uint64_t derniere_lecture, derniere_ecriture;
} compteur_4g_t;

void c4_init(compteur_4g_t *c, const char *dossier, const char *dossier_stats, const char *fichier_demarrage);
void c4_tick(compteur_4g_t *c, uint64_t t);
void c4_fermer(compteur_4g_t *c);

#endif
