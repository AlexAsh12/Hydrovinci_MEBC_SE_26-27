/* Reseau de la Pi : par ou passe Internet (Wi-Fi ou 4G), et lequel passe
 * en premier.
 *
 * Les deux liens restent toujours connectes ; seule la priorite change
 * (metrique de la route par defaut de la 4G). Tout le systeme (Tailscale,
 * station au sol, SMS...) marche donc aussi bien par l'un que par l'autre.
 *
 *   priorite Wi-Fi (defaut) : Wi-Fi devant ; la 4G prend le relais si le
 *                             Wi-Fi n'a plus Internet
 *   priorite 4G             : 4G devant ; le Wi-Fi prend le relais si la 4G
 *                             n'a plus Internet (antenne, couverture...)
 *
 * Internet est teste sur chaque lien separement toutes les 20 s (ouverture
 * d'une connexion TCP vers 1.1.1.1 / 9.9.9.9 / 8.8.8.8 port 443, forcee
 * par l'interface : ~500 octets par test). Deux echecs de suite = lien sans
 * Internet ; deux reussites de suite = lien revenu. Un Wi-Fi sans Internet
 * est reteste toutes les 5 s.
 *
 * La bascule passe par NetworkManager (nmcli device modify usb0 ...),
 * autorisee pour l'utilisateur du service par une regle polkit posee par
 * kiosque/installer.sh. Elle ne touche pas au profil enregistre : apres un
 * redemarrage du module 4G, la priorite est reappliquee en quelques
 * secondes. Le choix de priorite est garde dans <dossier>/priorite_reseau. */
#ifndef RESEAU_H
#define RESEAU_H

#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

enum { RS_WIFI = 0, RS_4G = 1, RS_NB = 2 };

/* Etat d'un lien */
#define RS_ABSENT  (-1)  /* pas de route par defaut sur cette interface */
#define RS_COUPE   0     /* route presente mais pas d'Internet */
#define RS_OK      1
#define RS_INCONNU 2     /* pas encore teste */

#define RS_PERIODE_TEST_MS 20000u
#define RS_PERIODE_RETOUR_MS 5000u   /* Wi-Fi sans Internet : teste plus souvent */
#define RS_DELAI_TEST_MS 5000u
#define RS_PERIODE_ROUTES_MS 1000u
#define RS_DELAI_BASCULE_MS 10000u   /* entre deux tentatives de bascule */
#define RS_ECHECS_POUR_CHANGER 2

/* Metriques de la route par defaut de la 4G (Wi-Fi : 600 en IPv4, 1024 en IPv6) */
#define RS_METRIQUE_4G_DEVANT 500
#define RS_METRIQUE_4G_DERRIERE 700
#define RS_METRIQUE6_4G_DEVANT 500
#define RS_METRIQUE6_4G_DERRIERE 2000

typedef void (*rs_journal_t)(void *ctx, const char *texte);

typedef struct {
    const char *iface[RS_NB];      /* "wlan0", "usb0" */
    char fichier_priorite[256];    /* "" : choix non garde */
    int priorite;                  /* RS_WIFI ou RS_4G */

    int etat[RS_NB];
    int compteur[RS_NB];           /* resultats contraires a l'etat, de suite */
    int fd_test[RS_NB];
    uint64_t debut_test[RS_NB];
    uint64_t prochain_test, prochain_complet, derniere_lecture, derniere_bascule;
    unsigned cible;                /* adresse testee, a tour de role */

    char actif[16];                /* interface de la route par defaut, "" si aucune */
    long metrique_4g;              /* route par defaut de la 4G, -1 si absente */
    int devant_4g;                 /* choix courant : 4G devant le Wi-Fi */
    pid_t bascule;                 /* nmcli en cours, 0 si aucun */
    int bascule_ratee;             /* dernier nmcli en echec (droits ?) */

    rs_journal_t journal;
    void *ctx;
    const char *fichier_routes;    /* /proc/net/route (changeable pour les tests) */
    int bascule_active;            /* 0 : n'appelle jamais nmcli (tests) */
} reseau_t;

/* dossier : ou garder le choix de priorite (NULL : pas garde) */
void rs_init(reseau_t *r, const char *dossier, rs_journal_t journal, void *ctx);
/* A appeler a chaque tour de boucle. Renvoie 1 si l'etat affiche a change. */
int rs_tick(reseau_t *r, uint64_t t);
/* RS_WIFI ou RS_4G ; renvoie 0, -1 si valeur invalide. Le choix est garde. */
int rs_definir_priorite(reseau_t *r, int priorite, uint64_t t);
/* {"t":"reseau",...} ; renvoie la longueur, 0 si le tampon est trop petit */
size_t rs_json(const reseau_t *r, char *tampon, size_t taille);
void rs_fermer(reseau_t *r);

/* ---- Fonctions pures (testees seules) ---- */

/* Lit le contenu de /proc/net/route : interface de la route par defaut de
 * plus petite metrique (actif, "" si aucune), et metrique de la route par
 * defaut de chaque interface de ifaces[] (-1 si absente). */
void rs_lire_routes(const char *texte, const char *const ifaces[RS_NB], char *actif, size_t taille,
                    long metriques[RS_NB]);
/* "wifi", "4g", "filaire", "autre" ou "aucun" selon le nom d'interface */
const char *rs_sorte(const char *iface);
/* 1 si la 4G doit passer devant le Wi-Fi */
int rs_4g_devant(int priorite, int etat_wifi, int etat_4g);
/* "4g" / "wifi" (casse et espaces ignores) -> RS_4G / RS_WIFI, -1 sinon */
int rs_lire_priorite(const char *texte);
/* Nouvel etat d'un lien apres un resultat (RS_OK, RS_COUPE ou RS_ABSENT) */
int rs_nouvel_etat(int etat, int *compteur, int resultat);

#endif
