/*
 * Tableau de bord : recoit les donnees de l'ESP32 sur l'UART et du module
 * 4G/GPS SIM7600 en USB, et les sert a un navigateur (page web + flux temps
 * reel "Server-Sent Events").
 *
 *   ./tableau_bord [--port /dev/serial0] [--vitesse N] [--http 8080]
 *                  [--ecoute 127.0.0.1] [--web DIR] [--sans-sim] ...
 *
 * Un seul processus, une seule boucle poll() : pas de thread, pas d'allocation
 * apres le demarrage. L'ESP32 et le SIM7600 sont independants : l'un peut
 * etre absent, debranche ou rebranche sans gener l'autre.
 *
 * Vitesse : filtre de Kalman (kalman_vitesse.c) qui fusionne la vitesse GPS
 * du SIM7600 et l'acceleration avant de l'IMU de l'ESP32.
 *
 * Securite :
 *   - n'ecoute que sur 127.0.0.1 par defaut (ecran de la Pi uniquement)
 *   - rien de ce que le navigateur envoie ne va a l'ESP ; seules ecritures
 *     possibles, avec l'en-tete X-Hydrovinci obligatoire (console du serveur
 *     sol) : POST /message (texte affiche au pilote, 300 octets au plus),
 *     POST /reseau (priorite Wi-Fi / 4G, corps "wifi" ou "4g") et POST /gps
 *     (positions par seconde, corps "1", "2", "5" ou "10")
 *   - seuls quelques fichiers fixes, charges en memoire au demarrage, sont
 *     servis : aucun chemin venant du navigateur ne touche le disque
 *   - requete limitee en taille et en temps, nombre de clients limite,
 *     un client trop lent est deconnecte (la memoire ne gonfle jamais)
 */
#define _GNU_SOURCE  /* accept4 */
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>  /* strncasecmp */
#include <sys/socket.h>
#include <stddef.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#include "boite_noire.h"
#include "carte_zones.h"
#include "compteur_4g.h"
#include "env.h"
#include "fichier.h"
#include "kalman_vitesse.h"
#include "reseau.h"
#include "protocole.h"
#include "sim7600.h"
#include "sms_commandes.h"
#include "trace.h"
#include "uart.h"

#define MAX_CLIENTS 16   /* l'ecran charge plusieurs tuiles de carte a la fois */
#define TAILLE_REQUETE 2048
#define TAILLE_MESSAGE_SOL 300  /* octets, UTF-8 */
#define TAILLE_SORTIE 16384
#define DELAI_REQUETE_MS 5000u
#define DELAI_ESP_PERDU_MS PROTO_TIMEOUT_LIAISON_MS
#define PERIODE_ETAT_MS 1000u
#define PERIODE_REOUVERTURE_UART_MS 2000u
#define TAILLE_MAX_FICHIER (512u * 1024u)
#define TAILLE_EVENEMENT 1600

/* ------------------------------------------------------------------ */
/* Fichiers servis (liste fermee)                                      */
/* ------------------------------------------------------------------ */

typedef struct {
    const char *url;
    const char *fichier;
    const char *type;
    char *data;
    size_t taille;
} fichier_t;

static fichier_t fichiers[] = {
    {"/", "index.html", "text/html; charset=utf-8", NULL, 0},
    {"/tableau.css", "tableau.css", "text/css; charset=utf-8", NULL, 0},
    {"/tableau.js", "tableau.js", "text/javascript; charset=utf-8", NULL, 0},
    {"/bateau.js", "bateau.js", "text/javascript; charset=utf-8", NULL, 0},
    {"/carte.js", "carte.js", "text/javascript; charset=utf-8", NULL, 0},
};
#define NB_FICHIERS (sizeof fichiers / sizeof fichiers[0])

/* ------------------------------------------------------------------ */
/* Clients HTTP                                                        */
/* ------------------------------------------------------------------ */

typedef enum { LIBRE, REQUETE, REPONSE, FLUX } etat_client_t;

typedef struct {
    int fd;
    etat_client_t etat;
    uint64_t debut_ms;
    int kiosque;                  /* page affichee sur l'ecran du bateau */
    char requete[TAILLE_REQUETE];
    size_t requete_len;
    char sortie[TAILLE_SORTIE];
    size_t sortie_debut, sortie_fin;
    const char *fichier;          /* corps de reponse, envoye sans copie */
    size_t fichier_pos, fichier_len;
} client_t;

static client_t clients[MAX_CLIENTS];
static int fd_ecoute = -1;

/* ------------------------------------------------------------------ */
/* Etat de la liaison ESP                                              */
/* ------------------------------------------------------------------ */

static int fd_uart = -1;
static const char *port_uart = "/dev/serial0";
static uint32_t vitesse_uart = PROTO_VITESSE_DEFAUT;
static proto_decodeur_t decodeur;
static uint64_t derniere_trame_ms;
static int esp_present;

/* Dernier evenement de chaque sorte, envoye a tout nouveau client */
enum {
    D_HELLO, D_HB, D_IMU, D_MOUV, D_BMS1, D_BMS2, D_POWER, D_TEMP, D_PILOT,
    D_CARTE, D_SIM, D_GPS, D_VITESSE, D_SMS, D_RESEAU, D_VERSION, NB_DERNIERS
};
static char derniers[NB_DERNIERS][TAILLE_EVENEMENT];

/* Derniers etats de l'ESP utiles aux reponses SMS */
static int soc_dixieme[2] = {-1, -1};
static long puissance_mw;
static uint64_t t_puissance;

/* ------------------------------------------------------------------ */
/* Module 4G / GPS et vitesse                                          */
/* ------------------------------------------------------------------ */

#define PERIODE_VITESSE_MS 200u
#define PAS_TRACE_M 3.0
/* Tampon propre a chaque client : trace GPS (TRACE_MAX points de 25
 * caracteres au plus) ou tuile de carte (32 ko apres reduction a 64 couleurs) */
#define TAILLE_TAMPON_CLIENT 65536
#define MAX_NUMEROS 8
#define MAX_RECTS_CARTE 64
#define MAX_ZONES_CARTE 8

static sim7600_t sim;
static reseau_t reseau;   /* Wi-Fi / 4G : lien actif et priorite */
#define PERIODE_RESEAU_MS 5000u
static compteur_4g_t compteur_4g;
static char fichier_cadence[256];   /* cadence du GPS choisie */
#define PERIODE_KALMAN_MS 200u      /* GPS a 10 Hz : mesures trop liees entre elles */
static int sim_actif = 1;
static kalman_vitesse_t kalman;
static trace_t trace;
static sim_gps_t dernier_gps;
static int gps_fix;
static char numeros[MAX_NUMEROS][SIM_TAILLE_NUMERO];  /* SIM_NUMEROS du .env */
static int nb_numeros;
static char tampon_client[MAX_CLIENTS][TAILLE_TAMPON_CLIENT];

/* Carte reelle : tuiles Plan IGN dans <dossier_carte>/tuiles/Z/X/Y.png */
static const char *dossier_carte = "carte";

static volatile sig_atomic_t arret;

static uint64_t maintenant_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000u + (uint64_t)t.tv_nsec / 1000000u;
}

static boite_noire_t boite;

__attribute__((format(printf, 1, 2)))
static void journal(const char *format, ...)
{
    char h[16];
    time_t t = time(NULL);
    strftime(h, sizeof h, "%H:%M:%S", localtime(&t));
    char texte[512];
    va_list a;
    va_start(a, format);
    vsnprintf(texte, sizeof texte, format, a);
    va_end(a);
    printf("%s %s\n", h, texte);
    fflush(stdout);
    bn_ecrire_texte(&boite, "journal", texte, maintenant_ms());
}

static void bn_journal(void *ctx, const char *texte)
{
    (void)ctx;
    journal("%s", texte);
}

static void rs_journal(void *ctx, const char *texte)
{
    (void)ctx;
    journal("%s", texte);
}

/* Chien de garde systemd (sans bibliotheque) : READY=1 une fois pret, puis
 * WATCHDOG=1 chaque seconde depuis la boucle principale. Si la boucle se
 * fige (WatchdogSec dans tableau-bord.service), systemd relance le service.
 * Sans systemd (lancement a la main), ne fait rien. */
static void notifier_systemd(const char *message)
{
    const char *chemin = getenv("NOTIFY_SOCKET");
    struct sockaddr_un a;
    if (!chemin || (chemin[0] != '/' && chemin[0] != '@')) return;
    const size_t l = strlen(chemin);
    if (l >= sizeof a.sun_path) return;
    memset(&a, 0, sizeof a);
    a.sun_family = AF_UNIX;
    memcpy(a.sun_path, chemin, l);
    if (a.sun_path[0] == '@') a.sun_path[0] = '\0';  /* socket abstraite */
    const int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return;
    sendto(fd, message, strlen(message), MSG_NOSIGNAL, (struct sockaddr *)&a,
           (socklen_t)(offsetof(struct sockaddr_un, sun_path) + l));
    close(fd);
}

static void sur_signal(int sig)
{
    (void)sig;
    arret = 1;
}

/* ------------------------------------------------------------------ */
/* Sortie vers les clients                                             */
/* ------------------------------------------------------------------ */

static void fermer_client(client_t *c)
{
    if (c->etat != LIBRE) {
        close(c->fd);
        if (c->etat == FLUX) {
            journal("ecran deconnecte");
        }
    }
    c->etat = LIBRE;
    c->fd = -1;
}

/* Ajoute des octets a envoyer. Faux si le client ne suit pas. */
static int ajouter(client_t *c, const char *data, size_t len)
{
    if (c->sortie_fin + len > sizeof c->sortie && c->sortie_debut > 0) {
        memmove(c->sortie, c->sortie + c->sortie_debut, c->sortie_fin - c->sortie_debut);
        c->sortie_fin -= c->sortie_debut;
        c->sortie_debut = 0;
    }
    if (c->sortie_fin + len > sizeof c->sortie) {
        return 0;
    }
    memcpy(c->sortie + c->sortie_fin, data, len);
    c->sortie_fin += len;
    return 1;
}

/* Envoie ce qui peut l'etre sans bloquer. Faux si la connexion est morte. */
static int vider(client_t *c)
{
    while (c->sortie_debut < c->sortie_fin) {
        const ssize_t n = send(c->fd, c->sortie + c->sortie_debut, c->sortie_fin - c->sortie_debut,
                               MSG_NOSIGNAL | MSG_DONTWAIT);
        if (n < 0) {
            return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR;
        }
        c->sortie_debut += (size_t)n;
    }
    c->sortie_debut = c->sortie_fin = 0;

    while (c->fichier && c->fichier_pos < c->fichier_len) {
        const ssize_t n = send(c->fd, c->fichier + c->fichier_pos, c->fichier_len - c->fichier_pos,
                               MSG_NOSIGNAL | MSG_DONTWAIT);
        if (n < 0) {
            return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR;
        }
        c->fichier_pos += (size_t)n;
    }

    if (c->etat == REPONSE) {
        return 0;  /* reponse complete : on ferme (Connection: close) */
    }
    return 1;
}

static int a_envoyer(const client_t *c)
{
    return c->sortie_debut < c->sortie_fin || (c->fichier && c->fichier_pos < c->fichier_len);
}

/* Envoie un evenement "data: <json>\n\n" a tous les ecrans */
static void diffuser(const char *json)
{
    bn_ecrire(&boite, json, maintenant_ms());  /* tout ce qui est diffuse est enregistre */
    char ev[TAILLE_EVENEMENT + 16];
    const int n = snprintf(ev, sizeof ev, "data: %s\n\n", json);
    if (n <= 0 || (size_t)n >= sizeof ev) {
        return;
    }
    for (int i = 0; i < MAX_CLIENTS; ++i) {
        client_t *c = &clients[i];
        if (c->etat != FLUX) {
            continue;
        }
        if (!ajouter(c, ev, (size_t)n) || !vider(c)) {
            journal("ecran trop lent ou parti : deconnecte");
            fermer_client(c);
        }
    }
}

/* ------------------------------------------------------------------ */
/* Trames ESP -> JSON                                                  */
/* ------------------------------------------------------------------ */

/* Ecrivain JSON borne : un depassement donne une chaine vide */
typedef struct {
    char *p;
    size_t taille, pos;
    int erreur;
} json_t;

__attribute__((format(printf, 2, 3)))
static void j(json_t *s, const char *format, ...)
{
    if (s->erreur) {
        return;
    }
    va_list a;
    va_start(a, format);
    const int n = vsnprintf(s->p + s->pos, s->taille - s->pos, format, a);
    va_end(a);
    if (n < 0 || (size_t)n >= s->taille - s->pos) {
        s->erreur = 1;
        s->p[0] = '\0';
        return;
    }
    s->pos += (size_t)n;
}

/* Chaine JSON echappee. Les caracteres de controle sont toujours retires ;
 * utf8 = 0 : ASCII imprimable seulement (texte venant de l'ESP),
 * utf8 = 1 : accents permis (noms des sondes, fichier local). */
static void j_texte(json_t *s, const char *t, int utf8)
{
    j(s, "\"");
    for (; *t; ++t) {
        const unsigned char ch = (unsigned char)*t;
        if (ch == '"' || ch == '\\') {
            j(s, "\\%c", ch);
        } else if ((ch >= 0x20 && ch < 0x7F) || (utf8 && ch >= 0x80)) {
            j(s, "%c", ch);
        }
    }
    j(s, "\"");
}

/* ------------------------------------------------------------------ */
/* Noms des sondes (fichier optionnel, lu au demarrage)                */
/* ------------------------------------------------------------------ */

#define MAX_NOMS 32
#define TAILLE_NOM 32

static struct {
    uint8_t rom[8];
    char nom[TAILLE_NOM];
} noms[MAX_NOMS];
static int nb_noms;

static int hex(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* Lignes : "28DC9C9F110000AB Moteur". '#' = commentaire. */
static void charger_noms(const char *chemin)
{
    FILE *f = fopen(chemin, "r");
    if (!f) {
        journal("pas de fichier %s : sondes affichees par leur adresse", chemin);
        return;
    }
    char ligne[256];
    int numero = 0;
    while (fgets(ligne, sizeof ligne, f) && nb_noms < MAX_NOMS) {
        numero++;
        char *p = ligne;
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '#' || *p == '\n' || *p == '\r' || *p == '\0') continue;

        uint8_t rom[8];
        int ok = 1;
        for (int k = 0; k < 8 && ok; ++k) {
            const int h = hex(p[2 * k]), l = h < 0 ? -1 : hex(p[2 * k + 1]);
            ok = h >= 0 && l >= 0;
            rom[k] = (uint8_t)(h * 16 + l);
        }
        char *nom = p + 16;
        if (!ok || (*nom != ' ' && *nom != '\t')) {
            journal("%s ligne %d ignoree (attendu : adresse de 16 caracteres puis nom)", chemin, numero);
            continue;
        }
        while (*nom == ' ' || *nom == '\t') nom++;
        size_t n = strcspn(nom, "\r\n");
        while (n > 0 && (nom[n - 1] == ' ' || nom[n - 1] == '\t')) n--;
        if (n == 0) continue;
        if (n >= TAILLE_NOM) n = TAILLE_NOM - 1;
        memcpy(noms[nb_noms].rom, rom, 8);
        memcpy(noms[nb_noms].nom, nom, n);
        noms[nb_noms].nom[n] = '\0';
        nb_noms++;
    }
    fclose(f);
    journal("%d nom(s) de sonde lu(s) dans %s", nb_noms, chemin);
}

static const char *nom_sonde(const uint8_t rom[8])
{
    for (int i = 0; i < nb_noms; ++i) {
        if (memcmp(noms[i].rom, rom, 8) == 0) return noms[i].nom;
    }
    return NULL;
}

static void memoriser_et_diffuser(int sorte, const json_t *s)
{
    if (s->erreur) {
        return;
    }
    if (sorte >= 0) {
        memcpy(derniers[sorte], s->p, s->pos + 1);
    }
    diffuser(s->p);
}

static void traiter_trame(const proto_trame_t *t)
{
    char tampon[TAILLE_EVENEMENT];
    json_t s = {tampon, sizeof tampon, 0, 0};
    tampon[0] = '\0';

    switch (t->type) {
    case PROTO_T_HELLO: {
        proto_hello_t m;
        if (!proto_decoder_hello(t->payload, t->len, &m)) return;
        j(&s, "{\"t\":\"hello\",\"proto\":%u,\"carte\":%u,\"fw\":\"%u.%u.%u\"}", m.version, m.carte,
          m.fw[0], m.fw[1], m.fw[2]);
        memoriser_et_diffuser(D_HELLO, &s);
        break;
    }
    case PROTO_T_HB: {
        proto_hb_t m;
        if (!proto_decoder_hb(t->payload, t->len, &m)) return;
        j(&s, "{\"t\":\"hb\",\"uptime\":%lu}", (unsigned long)m.uptime_ms);
        memoriser_et_diffuser(D_HB, &s);
        break;
    }
    case PROTO_T_IMU: {
        proto_imu_t m;
        if (!proto_decoder_imu(t->payload, t->len, &m)) return;
        j(&s, "{\"t\":\"imu\",\"roulis\":%d,\"tangage\":%d,\"cap\":%u,\"precision\":%d,\"incertitude\":%d}",
          m.roulis_cdeg, m.tangage_cdeg, m.cap_cdeg,
          m.precision == PROTO_IMU_PRECISION_INCONNUE ? -1 : (int)m.precision,
          m.incertitude_cdeg == PROTO_IMU_INCERTITUDE_INCONNUE ? -1 : (int)m.incertitude_cdeg);
        memoriser_et_diffuser(D_IMU, &s);
        break;
    }
    case PROTO_T_MOUVEMENT: {
        proto_mouvement_t m;
        if (!proto_decoder_mouvement(t->payload, t->len, &m)) return;
        kv_acceleration(&kalman, m.acc_avant_cms2 / 100.0, maintenant_ms());
        j(&s, "{\"t\":\"mouv\",\"acc_avant\":%d,\"acc_lateral\":%d,\"acc_vertical\":%d,"
              "\"vit_roulis\":%d,\"vit_tangage\":%d,\"giration\":%d}",
          m.acc_avant_cms2, m.acc_lateral_cms2, m.acc_vertical_cms2, m.vit_roulis_ddps,
          m.vit_tangage_ddps, m.giration_ddps);
        memoriser_et_diffuser(D_MOUV, &s);
        break;
    }
    case PROTO_T_BMS: {
        static proto_bms_t m;  /* gros : hors de la pile */
        if (!proto_decoder_bms(t->payload, t->len, &m) || m.id < 1 || m.id > 2) return;
        soc_dixieme[m.id - 1] = m.ok ? (int)m.soc_dixieme : -1;
        j(&s, "{\"t\":\"bms\",\"id\":%u,\"ok\":%u,\"tension\":%u,\"courant\":%ld,\"soc\":%u,"
              "\"restant\":%u,\"cellules\":[",
          m.id, m.ok, m.tension_cv, (long)m.courant_ca, m.soc_dixieme, m.restant_cah);
        for (unsigned i = 0; i < m.nb_cellules; ++i) {
            j(&s, i ? ",%u" : "%u", m.cellules_mv[i]);
        }
        j(&s, "],\"temps\":[");
        for (unsigned i = 0; i < m.nb_temps; ++i) {
            j(&s, i ? ",%d" : "%d", m.temps_dixieme[i]);
        }
        j(&s, "]}");
        memoriser_et_diffuser(m.id == 1 ? D_BMS1 : D_BMS2, &s);
        break;
    }
    case PROTO_T_POWER: {
        proto_power_t m;
        if (!proto_decoder_power(t->payload, t->len, &m)) return;
        puissance_mw = (long)m.puissance_mw;
        t_puissance = maintenant_ms();
        j(&s, "{\"t\":\"power\",\"mv\":%u,\"ma\":%ld,\"mw\":%ld}", m.tension_mv, (long)m.courant_ma,
          (long)m.puissance_mw);
        memoriser_et_diffuser(D_POWER, &s);
        break;
    }
    case PROTO_T_TEMP: {
        static proto_temp_t m;
        if (!proto_decoder_temp(t->payload, t->len, &m)) return;
        j(&s, "{\"t\":\"temp\",\"sondes\":[");
        for (unsigned i = 0; i < m.nb; ++i) {
            j(&s, "%s{\"rom\":\"", i ? "," : "");
            for (int k = 0; k < 8; ++k) {
                j(&s, "%02X", m.sondes[i].rom[k]);
            }
            j(&s, "\",\"c\":%d", m.sondes[i].c_centieme);
            const char *nom = nom_sonde(m.sondes[i].rom);
            if (nom) {
                j(&s, ",\"nom\":");
                j_texte(&s, nom, 1);
            }
            j(&s, "}");
        }
        j(&s, "]}");
        memoriser_et_diffuser(D_TEMP, &s);
        break;
    }
    case PROTO_T_PILOT: {
        proto_pilot_t m;
        if (!proto_decoder_pilot(t->payload, t->len, &m)) return;
        j(&s, "{\"t\":\"pilot\",\"ok\":%u,\"boutons\":%u,\"voyants\":%u}", m.ok, m.boutons, m.voyants);
        memoriser_et_diffuser(D_PILOT, &s);
        break;
    }
    case PROTO_T_ALERT: {
        proto_alert_t m;
        if (!proto_decoder_alert(t->payload, t->len, &m)) return;
        j(&s, "{\"t\":\"alerte\",\"code\":%u,\"niveau\":%u,\"source\":%u,\"valeur\":%ld}", m.code,
          m.niveau, m.source, (long)m.valeur);
        memoriser_et_diffuser(-1, &s);
        break;
    }
    case PROTO_T_LOG: {
        char niveau, texte[256];
        if (!proto_decoder_log(t->payload, t->len, &niveau, texte, sizeof texte)) return;
        j(&s, "{\"t\":\"log\",\"niveau\":\"%c\",\"texte\":", (niveau >= 0x20 && niveau < 0x7F) ? niveau : '?');
        j_texte(&s, texte, 0);
        j(&s, "}");
        memoriser_et_diffuser(-1, &s);
        break;
    }
    default:
        break;  /* ACK, TEST... : rien a afficher */
    }
}

/* ------------------------------------------------------------------ */
/* SIM7600 : GPS, vitesse, SMS                                         */
/* ------------------------------------------------------------------ */

static void sur_gps(void *ctx, const sim_gps_t *g, int fix)
{
    (void)ctx;
    char tampon[TAILLE_EVENEMENT];
    json_t s = {tampon, sizeof tampon, 0, 0};
    tampon[0] = '\0';
    if (!fix || !g) {
        gps_fix = 0;
        j(&s, "{\"t\":\"gps\",\"fix\":0}");
        memoriser_et_diffuser(D_GPS, &s);
        return;
    }
    dernier_gps = *g;
    gps_fix = 1;
    static uint64_t dernier_kalman;
    const uint64_t t = maintenant_ms();
    if (t - dernier_kalman >= PERIODE_KALMAN_MS) {
        dernier_kalman = t;
        kv_gps(&kalman, g->vitesse_ms, t);
    }
    const int point = trace_ajouter(&trace, g->lat, g->lon);
    j(&s, "{\"t\":\"gps\",\"fix\":1,\"lat\":%.7f,\"lon\":%.7f,\"vit\":%.2f,\"cap\":%.1f,\"alt\":%.1f,\"heure\":",
      g->lat, g->lon, g->vitesse_ms, g->cap_valide ? g->cap_deg : -1.0, g->altitude_m);
    j_texte(&s, g->heure, 0);
    j(&s, ",\"pt\":%d}", point);
    memoriser_et_diffuser(D_GPS, &s);
}

static void diffuser_vitesse(uint64_t t)
{
    kv_estimation_t e;
    kv_estimer(&kalman, t, &e);
    char tampon[160];
    json_t s = {tampon, sizeof tampon, 0, 0};
    tampon[0] = '\0';
    if (e.source == KV_INCONNUE) {
        j(&s, "{\"t\":\"vitesse\",\"src\":\"aucune\"}");
    } else {
        j(&s, "{\"t\":\"vitesse\",\"src\":\"%s\",\"ms\":%.3f,\"sigma\":%.3f}", kv_nom_source(e.source), e.v_ms,
          e.sigma_ms);
    }
    memoriser_et_diffuser(D_VITESSE, &s);
}

static void remplir_contexte(sms_contexte_t *c, uint64_t t)
{
    memset(c, 0, sizeof *c);
    c->gps_fix = gps_fix;
    c->lat = dernier_gps.lat;
    c->lon = dernier_gps.lon;
    snprintf(c->heure_utc, sizeof c->heure_utc, "%s", dernier_gps.heure);
    kv_estimation_t e;
    kv_estimer(&kalman, t, &e);
    c->vitesse_connue = e.source != KV_INCONNUE;
    c->vitesse_ms = e.v_ms;
    c->cap_connu = gps_fix && dernier_gps.cap_valide;
    c->cap_deg = dernier_gps.cap_deg;
    c->esp_present = esp_present;
    c->soc_dixieme[0] = soc_dixieme[0];
    c->soc_dixieme[1] = soc_dixieme[1];
    c->puissance_connue = t_puissance && t - t_puissance < 5000u;
    c->puissance_mw = puissance_mw;
    c->signal_rssi = sim.moteur.rssi;
}

static void afficher_message(const char *de, const char *texte);

/* SMS recu : commande -> reponse ; autre texte -> affiche au pilote.
 * Les numeros absents de SIM_NUMEROS sont ignores (rien a l'ecran). */
static void sur_sms(void *ctx, const char *numero, const char *texte, const char *horodatage)
{
    (void)ctx;
    (void)horodatage;
    char masque[16];
    sim_masquer_numero(numero, masque, sizeof masque);
    if (!sms_numero_autorise(numero, &numeros[0][0], SIM_TAILLE_NUMERO, nb_numeros)) {
        journal("SMS de %s ignore : numero absent de SIM_NUMEROS (.env)", masque);
        return;
    }
    const uint64_t t = maintenant_ms();
    sms_contexte_t c;
    remplir_contexte(&c, t);
    char reponse[200];
    if (sms_commandes_traiter(texte, &c, reponse, sizeof reponse) == SMS_REPONDRE) {
        journal("commande SMS de %s", masque);
        if (sim_moteur_envoyer_sms(&sim.moteur, numero, reponse, t) != 0) {
            journal("reponse SMS impossible : numero invalide ou file d'envoi pleine");
        }
        return;
    }
    afficher_message(masque, texte);
}

/* Message pour le pilote (SMS ou station au sol) : bandeau 30 s a l'ecran.
 * de = numero masque, ou "sol" */
static void afficher_message(const char *de, const char *texte)
{
    /* Sauts de ligne -> espaces ; les autres caracteres de controle sont
     * retires par j_texte */
    char propre[SIM_TAILLE_TEXTE_RECU];
    size_t n = 0;
    for (const char *p = texte; *p && n + 1 < sizeof propre; ++p) {
        propre[n++] = (*p == '\n' || *p == '\r' || *p == '\t') ? ' ' : *p;
    }
    if (texte[n]) {
        /* Texte coupe : ne pas laisser un caractere UTF-8 a moitie */
        while (n > 0 && ((unsigned char)propre[n - 1] & 0xC0) == 0x80) --n;
        if (n > 0 && (unsigned char)propre[n - 1] >= 0xC0) --n;
    }
    propre[n] = '\0';
    char heure[8];
    const time_t maintenant = time(NULL);
    strftime(heure, sizeof heure, "%H:%M", localtime(&maintenant));

    /* Diffuse en direct ("ancien":0, bandeau a l'ecran) ; un ecran qui se
     * connecte plus tard recoit la version "ancien":1 (pas de bandeau) */
    for (int ancien = 1; ancien >= 0; --ancien) {
        char tampon[TAILLE_EVENEMENT];
        json_t s = {tampon, sizeof tampon, 0, 0};
        tampon[0] = '\0';
        j(&s, "{\"t\":\"sms\",\"ancien\":%d,\"de\":\"%s\",\"heure\":\"%s\",\"texte\":", ancien, de, heure);
        j_texte(&s, propre, 1);
        j(&s, "}");
        if (s.erreur) return;
        if (ancien) memcpy(derniers[D_SMS], tampon, s.pos + 1);
        else diffuser(tampon);
    }
    journal("message de %s affiche a l'ecran", de);
}

/* Envoie un SMS a tous les numeros de SIM_NUMEROS. Pret pour la suite
 * (bouton du pilote, alerte critique...) : appeler depuis traiter_trame(). */
__attribute__((unused))
static void envoyer_sms_equipe(const char *texte)
{
    for (int i = 0; i < nb_numeros; ++i) {
        if (sim_moteur_envoyer_sms(&sim.moteur, numeros[i], texte, maintenant_ms()) != 0) {
            journal("SMS a l'equipe : file d'envoi pleine");
            return;
        }
    }
}

static void sim_journal(void *ctx, const char *texte)
{
    (void)ctx;
    journal("%s", texte);
}

static void diffuser_sim(void)
{
    static const char *const cartes[] = {"inconnue", "prete", "pin", "bloquee", "absente"};
    const sim_moteur_t *m = &sim.moteur;
    char tampon[400];
    json_t s = {tampon, sizeof tampon, 0, 0};
    tampon[0] = '\0';
    j(&s, "{\"t\":\"sim\",\"actif\":%d,\"present\":%d,\"carte\":\"%s\",\"reseau\":%d,\"signal\":%d,"
          "\"techno\":\"%s\",\"operateur\":",
      sim_actif, m->modem == SIM_MODEM_PRET, cartes[m->carte], m->reseau, m->rssi, sa_techno(m->techno));
    j_texte(&s, m->operateur, 0);
    j(&s, ",\"gps\":%d,\"gps_hz\":%d,\"fix\":%d,\"sats\":%d,\"sats_db\":%d,\"attente\":%d,\"envoyes\":%lu,\"recus\":%lu}", m->gps_actif, m->gps_hz,
      m->gps_fix, sat_captes(&sim.satellites, maintenant_ms()), sat_force(&sim.satellites, maintenant_ms()), m->nb_file, (unsigned long)m->sms_envoyes, (unsigned long)m->sms_recus);
    memoriser_et_diffuser(D_SIM, &s);
}

static void diffuser_reseau(void)
{
    char tampon[256];
    json_t s = {tampon, sizeof tampon, 0, 0};
    s.pos = rs_json(&reseau, tampon, sizeof tampon);
    s.erreur = s.pos == 0;
    if (s.pos) {
        s.pos--;  /* avant l'accolade finale */
        j(&s, ",\"octets_4g\":%llu}", (unsigned long long)compteur_4g.total);
    }
    memoriser_et_diffuser(D_RESEAU, &s);
}

/* ------------------------------------------------------------------ */
/* Carte reelle (carte/zones.conf et carte/tuiles)                     */
/* ------------------------------------------------------------------ */

/* Annonce aux ecrans les zones dont la carte est stockee (rectangles de
 * meme nom reunis) et les zooms disponibles. Sans zones.conf : grille. */
static void charger_carte(void)
{
    char chemin[512];
    snprintf(chemin, sizeof chemin, "%s/zones.conf", dossier_carte);
    static char texte[16384];
    static cz_rect_t rects[MAX_RECTS_CARTE];
    int nb = 0, invalides = 0;
    FILE *f = fopen(chemin, "r");
    if (f) {
        texte[fread(texte, 1, sizeof texte - 1, f)] = '\0';
        fclose(f);
        nb = cz_lire(texte, rects, MAX_RECTS_CARTE, &invalides);
        if (invalides) journal("%s : %d ligne(s) invalide(s) ignoree(s)", chemin, invalides);
    } else {
        journal("pas de fichier %s : carte sans fond (grille)", chemin);
    }

    cz_rect_t zones[MAX_ZONES_CARTE];
    int nb_zones = 0;
    for (int i = 0; i < nb; ++i) {
        const cz_rect_t *r = &rects[i];
        int k = 0;
        while (k < nb_zones && strcmp(zones[k].nom, r->nom) != 0) k++;
        if (k == nb_zones) {
            if (nb_zones < MAX_ZONES_CARTE) zones[nb_zones++] = *r;
            continue;
        }
        cz_rect_t *z = &zones[k];
        if (r->sud < z->sud) z->sud = r->sud;
        if (r->nord > z->nord) z->nord = r->nord;
        if (r->ouest < z->ouest) z->ouest = r->ouest;
        if (r->est > z->est) z->est = r->est;
        if (r->zmin < z->zmin) z->zmin = r->zmin;
        if (r->zmax > z->zmax) z->zmax = r->zmax;
    }

    char tampon[TAILLE_EVENEMENT];
    json_t s = {tampon, sizeof tampon, 0, 0};
    tampon[0] = '\0';
    j(&s, "{\"t\":\"carte\",\"zones\":[");
    for (int k = 0; k < nb_zones; ++k) {
        j(&s, "%s{\"nom\":", k ? "," : "");
        j_texte(&s, zones[k].nom, 0);
        j(&s, ",\"s\":%.5f,\"n\":%.5f,\"o\":%.5f,\"e\":%.5f,\"zmin\":%d,\"zmax\":%d}", zones[k].sud, zones[k].nord,
          zones[k].ouest, zones[k].est, zones[k].zmin, zones[k].zmax);
    }
    j(&s, "]}");
    memoriser_et_diffuser(D_CARTE, &s);
    for (int k = 0; k < nb_zones; ++k) {
        journal("carte : zone %s, zoom %d a %d", zones[k].nom, zones[k].zmin, zones[k].zmax);
    }
}

static void repondre_donnees_cache(client_t *c, const char *type, const char *data, size_t taille,
                                   const char *cache);
/* Tuiles de carte : gardees un jour par le navigateur (economise la 4G a distance) */
#define CACHE_TUILES "Cache-Control: private, max-age=86400\r\n"

/* Tuile Z/X/Y lue sur la carte SD dans le tampon du client.
 * Faux si absente ou trop grosse. */
static int servir_tuile(client_t *c, int z, int x, int y)
{
    char fichier[512];
    snprintf(fichier, sizeof fichier, "%s/tuiles/%d/%d/%d.png", dossier_carte, z, x, y);
    FILE *f = fopen(fichier, "rb");
    if (!f) return 0;
    char *tampon = tampon_client[c - clients];
    const size_t n = fread(tampon, 1, TAILLE_TAMPON_CLIENT, f);
    const int complet = n > 0 && n < TAILLE_TAMPON_CLIENT && feof(f);
    fclose(f);
    if (!complet) return 0;
    repondre_donnees_cache(c, "image/png", tampon, n, CACHE_TUILES);
    return 1;
}

/* SIM_NUMEROS et SIM_PIN du .env */
static void charger_env(const char *chemin)
{
    char valeur[512];
    if (!env_lire(chemin, "SIM_NUMEROS", valeur, sizeof valeur) || !valeur[0]) {
        journal("SIM_NUMEROS absent de %s : les SMS recus seront ignores", chemin);
    } else {
        char lus[MAX_NUMEROS][SIM_TAILLE_NUMERO];
        const int n = env_decouper_liste(valeur, &lus[0][0], SIM_TAILLE_NUMERO, MAX_NUMEROS);
        for (int i = 0; i < n; ++i) {
            /* "+33 6 12 34 56 78" ou "06.12.34.56.78" -> chiffres seuls */
            size_t k = 0;
            for (const char *p = lus[i]; *p; ++p) {
                if (*p != ' ' && *p != '.' && *p != '-') lus[i][k++] = *p;
            }
            lus[i][k] = '\0';
            if (sa_numero_valide(lus[i])) {
                memcpy(numeros[nb_numeros++], lus[i], SIM_TAILLE_NUMERO);
            } else {
                journal("SIM_NUMEROS : element %d ignore (attendu +33612345678 ou 0612345678)", i + 1);
            }
        }
        journal("%d numero(s) autorise(s) pour les SMS", nb_numeros);
    }
    if (env_lire(chemin, "SIM_PIN", valeur, sizeof valeur) && valeur[0]) {
        sim_moteur_definir_pin(&sim.moteur, valeur);
    }
    memset(valeur, 0, sizeof valeur);
}

/* Ecran branche en HDMI : "1920x1080" (mode prefere), "" si aucun */
static void lire_ecran(char *mode, size_t taille)
{
    mode[0] = '\0';
    for (int carte = 0; carte < 3 && !mode[0]; ++carte) {
        char chemin[80], etat[16];
        snprintf(chemin, sizeof chemin, "/sys/class/drm/card%d-HDMI-A-1/status", carte);
        if (!fi_lire(chemin, etat, sizeof etat) || strncmp(etat, "connected", 9) != 0) continue;
        snprintf(chemin, sizeof chemin, "/sys/class/drm/card%d-HDMI-A-1/modes", carte);
        fi_lire(chemin, mode, taille);
        mode[strspn(mode, "0123456789x")] = '\0';
    }
}

static void diffuser_etat(void)
{
    char tampon[256], ecran[24];
    lire_ecran(ecran, sizeof ecran);
    int affichage = 0;
    for (int i = 0; i < MAX_CLIENTS; ++i) affichage |= clients[i].etat == FLUX && clients[i].kiosque;
    const uint64_t age = derniere_trame_ms ? maintenant_ms() - derniere_trame_ms : 0;
    snprintf(tampon, sizeof tampon,
             "{\"t\":\"etat\",\"esp\":%d,\"uart\":%d,\"trames\":%lu,\"crc\":%lu,\"age\":%llu,"
             "\"ecran\":\"%s\",\"affichage\":%d}",
             esp_present, fd_uart >= 0, (unsigned long)decodeur.trames_ok,
             (unsigned long)decodeur.erreurs_crc, (unsigned long long)age, ecran, affichage);
    diffuser(tampon);
}

/* ------------------------------------------------------------------ */
/* UART                                                                */
/* ------------------------------------------------------------------ */

static void ouvrir_uart(void)
{
    fd_uart = uart_ouvrir(port_uart, vitesse_uart);
    if (fd_uart >= 0) {
        uart_vider_reception(fd_uart);
        proto_decodeur_init(&decodeur);
        journal("UART %s ouvert a %lu bauds", port_uart, (unsigned long)vitesse_uart);
    }
}

static void lire_uart(void)
{
    uint8_t tampon[4096];
    const ssize_t n = read(fd_uart, tampon, sizeof tampon);
    if (n < 0) {
        if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR) {
            return;
        }
        journal("UART en erreur (%s) : nouvelle tentative dans 2 s", strerror(errno));
        uart_fermer(fd_uart);
        fd_uart = -1;
        return;
    }
    size_t pos = 0;
    while (pos < (size_t)n) {
        pos += proto_decodeur_ajouter(&decodeur, tampon + pos, (size_t)n - pos);
        proto_trame_t t;
        while (proto_decodeur_suivante(&decodeur, &t)) {
            derniere_trame_ms = maintenant_ms();
            if (!esp_present) {
                esp_present = 1;
                journal("ESP32 present");
                diffuser_etat();
            }
            traiter_trame(&t);
        }
    }
}

/* ------------------------------------------------------------------ */
/* HTTP                                                                */
/* ------------------------------------------------------------------ */

#define ENTETES_SECURITE "Cache-Control: no-store\r\n" ENTETES_PROTECTION
#define ENTETES_PROTECTION                                                                       \
    "X-Content-Type-Options: nosniff\r\n"                                                        \
    "X-Frame-Options: DENY\r\n"                                                                  \
    "Referrer-Policy: no-referrer\r\n"                                                           \
    "Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; "         \
    "connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; "                  \
    "frame-ancestors 'none'\r\n"

static void repondre_erreur(client_t *c, const char *statut)
{
    char r[1024];
    const int n = snprintf(r, sizeof r,
                           "HTTP/1.1 %s\r\nContent-Type: text/plain\r\nContent-Length: %zu\r\n"
                           ENTETES_SECURITE "Connection: close\r\n\r\n%s\n",
                           statut, strlen(statut) + 1, statut);
    c->etat = REPONSE;
    c->fichier = NULL;
    if (n > 0 && (size_t)n < sizeof r) {
        ajouter(c, r, (size_t)n);
    }
}

/* Reponse 200 dont le corps est envoye sans copie (il doit rester valide
 * jusqu'a la fermeture du client) */
static void repondre_donnees_cache(client_t *c, const char *type, const char *data, size_t taille,
                                   const char *cache)
{
    char e[1024];
    const int n = snprintf(e, sizeof e,
                           "HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %zu\r\n"
                           "%s" ENTETES_PROTECTION "Connection: close\r\n\r\n",
                           type, taille, cache);
    c->etat = REPONSE;
    if (n > 0 && (size_t)n < sizeof e) {
        ajouter(c, e, (size_t)n);
    }
    c->fichier = data;
    c->fichier_pos = 0;
    c->fichier_len = taille;
}

static void repondre_donnees(client_t *c, const char *type, const char *data, size_t taille)
{
    repondre_donnees_cache(c, type, data, taille, "Cache-Control: no-store\r\n");
}

static void commencer_flux(client_t *c)
{
    static const char entete[] =
        "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n" ENTETES_SECURITE
        "Connection: keep-alive\r\n\r\nretry: 1000\n\n";
    c->etat = FLUX;
    ajouter(c, entete, sizeof entete - 1);
    journal("ecran connecte");

    /* Photo de l'etat courant pour que l'ecran s'affiche tout de suite */
    char ev[TAILLE_EVENEMENT + 16];
    for (int i = 0; i < NB_DERNIERS; ++i) {
        if (derniers[i][0]) {
            const int n = snprintf(ev, sizeof ev, "data: %s\n\n", derniers[i]);
            if (n > 0 && (size_t)n < sizeof ev) {
                ajouter(c, ev, (size_t)n);
            }
        }
    }
}

/* Valeur d'un en-tete HTTP (nom sans ':', casse ignoree), NULL si absent.
 * p pointe sur le debut de la requete (ou la fin de la premiere ligne). */
static const char *entete(const char *p, const char *nom)
{
    const size_t l = strlen(nom);
    const char *fin = strstr(p, "\r\n\r\n");
    while ((p = strchr(p, '\n')) != NULL && (!fin || p < fin + 2)) {
        ++p;
        if (strncasecmp(p, nom, l) == 0 && p[l] == ':') {
            p += l + 1;
            while (*p == ' ' || *p == '\t') ++p;
            return p;
        }
    }
    return NULL;
}

/* Longueur annoncee du corps : -1 si absente ou invalide */
static long longueur_corps(const char *requete)
{
    const char *v = entete(requete, "Content-Length");
    if (!v || *v < '0' || *v > '9') return -1;
    char *fin;
    const long n = strtol(v, &fin, 10);
    return (*fin == '\r' && n >= 0) ? n : -1;
}

/* POST /message : texte de la station au sol, affiche au pilote.
 * L'en-tete X-Hydrovinci oblige le navigateur a une requete "preflight"
 * que le serveur refuse : une autre page web ouverte au sol ne peut donc
 * pas ecrire sur l'ecran du pilote. */
static void recevoir_message(client_t *c, const char *entetes)
{
    if (!entete(entetes, "X-Hydrovinci")) {
        repondre_erreur(c, "403 Forbidden");
        return;
    }
    char *corps = strstr(entetes, "\r\n\r\n");
    const long n = longueur_corps(entetes);
    if (!corps || n <= 0) {
        repondre_erreur(c, "400 Bad Request");
        return;
    }
    corps += 4;
    corps[n] = '\0';  /* lire_client a garanti que le corps entier est la */
    afficher_message("sol", corps);
    repondre_erreur(c, "200 OK");
}

/* Corps d'un reglage court (meme protection que /message) ; NULL si refuse,
 * la reponse est alors deja faite */
static const char *corps_reglage(client_t *c, const char *entetes)
{
    if (!entete(entetes, "X-Hydrovinci")) {
        repondre_erreur(c, "403 Forbidden");
        return NULL;
    }
    char *corps = strstr(entetes, "\r\n\r\n");
    const long n = longueur_corps(entetes);
    if (!corps || n <= 0) {
        repondre_erreur(c, "400 Bad Request");
        return NULL;
    }
    corps += 4;
    corps[n] = '\0';
    return corps;
}

/* POST /gps : positions par seconde. Garde pour les demarrages suivants. */
static void recevoir_cadence(client_t *c, const char *entetes)
{
    const char *corps = corps_reglage(c, entetes);
    if (!corps) return;
    const int hz = atoi(corps);
    char texte[16];
    snprintf(texte, sizeof texte, "%d", hz);
    if (strcmp(texte, corps) != 0 || sim_moteur_definir_cadence(&sim.moteur, hz) != 0) {
        repondre_erreur(c, "400 Bad Request");
        return;
    }
    if (fi_ecrire(fichier_cadence, texte) != 0) journal("cadence du GPS non enregistree (%s)", fichier_cadence);
    diffuser_sim();
    repondre_erreur(c, "200 OK");
}

/* POST /reseau : priorite "wifi" ou "4g" */
static void recevoir_priorite(client_t *c, const char *entetes)
{
    const char *corps = corps_reglage(c, entetes);
    if (!corps) return;
    if (rs_definir_priorite(&reseau, rs_lire_priorite(corps), maintenant_ms()) != 0) {
        repondre_erreur(c, "400 Bad Request");
        return;
    }
    diffuser_reseau();
    repondre_erreur(c, "200 OK");
}

static void traiter_requete(client_t *c)
{
    char *fin_ligne = strstr(c->requete, "\r\n");
    if (!fin_ligne) {
        repondre_erreur(c, "400 Bad Request");
        return;
    }
    *fin_ligne = '\0';
    const char *entetes = fin_ligne + 1;  /* "\n" puis les en-tetes */

    /* "GET /chemin HTTP/1.1" */
    char *methode = c->requete;
    char *chemin = strchr(methode, ' ');
    if (!chemin) {
        repondre_erreur(c, "400 Bad Request");
        return;
    }
    *chemin++ = '\0';
    char *version = strchr(chemin, ' ');
    if (!version || strncmp(version + 1, "HTTP/1.", 7) != 0) {
        repondre_erreur(c, "400 Bad Request");
        return;
    }
    *version = '\0';
    char *requete_param = strchr(chemin, '?');
    if (requete_param) {
        *requete_param = '\0';
    }
    if (strcmp(methode, "POST") == 0 && strcmp(chemin, "/message") == 0) {
        recevoir_message(c, entetes);
        return;
    }
    if (strcmp(methode, "POST") == 0 && strcmp(chemin, "/reseau") == 0) {
        recevoir_priorite(c, entetes);
        return;
    }
    if (strcmp(methode, "POST") == 0 && strcmp(chemin, "/gps") == 0) {
        recevoir_cadence(c, entetes);
        return;
    }
    if (strcmp(methode, "GET") != 0) {
        repondre_erreur(c, "405 Method Not Allowed");
        return;
    }

    if (strcmp(chemin, "/flux") == 0) {
        c->kiosque = requete_param && strcmp(requete_param + 1, "kiosque") == 0;
        commencer_flux(c);
        return;
    }
    if (strcmp(chemin, "/trace") == 0) {
        /* Trace GPS complete, pour un ecran qui (re)demarre ; tampon propre au client */
        char *tampon = tampon_client[c - clients];
        const size_t n = trace_json(&trace, tampon, TAILLE_TAMPON_CLIENT);
        if (n == 0) {
            repondre_erreur(c, "500 Internal Server Error");
        } else {
            repondre_donnees(c, "application/json", tampon, n);
        }
        return;
    }
    int tz, tx, ty;
    if (cz_analyser_url(chemin, &tz, &tx, &ty)) {
        if (!servir_tuile(c, tz, tx, ty)) {
            repondre_erreur(c, "404 Not Found");  /* hors des zones telechargees */
        }
        return;
    }
    for (size_t i = 0; i < NB_FICHIERS; ++i) {
        if (strcmp(chemin, fichiers[i].url) == 0) {
            repondre_donnees(c, fichiers[i].type, fichiers[i].data, fichiers[i].taille);
            return;
        }
    }
    repondre_erreur(c, "404 Not Found");
}

static void lire_client(client_t *c)
{
    if (c->etat != REQUETE) {
        /* Un ecran n'a rien a nous dire : on jette, et on detecte la fermeture */
        char poubelle[256];
        const ssize_t n = recv(c->fd, poubelle, sizeof poubelle, MSG_DONTWAIT);
        if (n == 0 || (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
            fermer_client(c);
        }
        return;
    }

    const ssize_t n = recv(c->fd, c->requete + c->requete_len, sizeof c->requete - 1 - c->requete_len,
                           MSG_DONTWAIT);
    if (n == 0 || (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
        fermer_client(c);
        return;
    }
    if (n < 0) {
        return;
    }
    c->requete_len += (size_t)n;
    c->requete[c->requete_len] = '\0';

    const char *fin_entetes = strstr(c->requete, "\r\n\r\n");
    if (fin_entetes && strncmp(c->requete, "POST ", 5) == 0) {
        /* Attendre le corps entier (petit : un message au pilote) */
        const long n = longueur_corps(c->requete);
        const size_t debut = (size_t)(fin_entetes + 4 - c->requete);
        if (n < 0) {
            repondre_erreur(c, "411 Length Required");
        } else if (n > TAILLE_MESSAGE_SOL || debut + (size_t)n >= sizeof c->requete) {
            repondre_erreur(c, "413 Payload Too Large");
        } else if (c->requete_len < debut + (size_t)n) {
            return;
        } else {
            traiter_requete(c);
        }
    } else if (fin_entetes) {
        traiter_requete(c);
    } else if (c->requete_len >= sizeof c->requete - 1) {
        repondre_erreur(c, "431 Request Header Fields Too Large");
    } else {
        return;
    }
    if (!vider(c)) {
        fermer_client(c);
    }
}

static void accepter(void)
{
    for (;;) {
        const int fd = accept4(fd_ecoute, NULL, NULL, SOCK_NONBLOCK | SOCK_CLOEXEC);
        if (fd < 0) {
            return;
        }
        client_t *libre = NULL;
        for (int i = 0; i < MAX_CLIENTS && !libre; ++i) {
            if (clients[i].etat == LIBRE) {
                libre = &clients[i];
            }
        }
        if (!libre) {
            close(fd);  /* trop de clients */
            continue;
        }
        memset(libre, 0, sizeof *libre);
        libre->fd = fd;
        libre->etat = REQUETE;
        libre->debut_ms = maintenant_ms();
    }
}

static int ouvrir_ecoute(const char *adresse, int port)
{
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, adresse, &a.sin_addr) != 1) {
        fprintf(stderr, "Adresse d'ecoute invalide : %s\n", adresse);
        return -1;
    }
    const int fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0) {
        perror("socket");
        return -1;
    }
    const int un = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &un, sizeof un);
    if (bind(fd, (struct sockaddr *)&a, sizeof a) < 0 || listen(fd, 16) < 0) {
        fprintf(stderr, "Impossible d'ecouter sur %s:%d : %s\n", adresse, port, strerror(errno));
        close(fd);
        return -1;
    }
    return fd;
}

/* ------------------------------------------------------------------ */
/* Demarrage                                                           */
/* ------------------------------------------------------------------ */

static int charger_fichiers(const char *dossier)
{
    for (size_t i = 0; i < NB_FICHIERS; ++i) {
        char chemin[512];
        snprintf(chemin, sizeof chemin, "%s/%s", dossier, fichiers[i].fichier);
        FILE *f = fopen(chemin, "rb");
        struct stat st;
        if (!f || fstat(fileno(f), &st) != 0 || st.st_size <= 0 ||
            (size_t)st.st_size > TAILLE_MAX_FICHIER) {
            fprintf(stderr, "Fichier web manquant ou invalide : %s\n", chemin);
            if (f) fclose(f);
            return -1;
        }
        fichiers[i].taille = (size_t)st.st_size;
        fichiers[i].data = malloc(fichiers[i].taille);
        if (!fichiers[i].data || fread(fichiers[i].data, 1, fichiers[i].taille, f) != fichiers[i].taille) {
            fprintf(stderr, "Lecture impossible : %s\n", chemin);
            fclose(f);
            return -1;
        }
        fclose(f);
    }
    /* Empreinte des pages servies, envoyee a chaque ecran qui se connecte :
     * apres une mise a jour et un redemarrage du service, un ecran ouvert
     * depuis longtemps (HDMI) voit qu'elle a change et recharge la page */
    uint64_t h = 1469598103934665603ull;  /* FNV-1a 64 bits */
    for (size_t i = 0; i < NB_FICHIERS; ++i) {
        for (size_t k = 0; k < fichiers[i].taille; ++k) {
            h = (h ^ (unsigned char)fichiers[i].data[k]) * 1099511628211ull;
        }
    }
    snprintf(derniers[D_VERSION], sizeof derniers[D_VERSION], "{\"t\":\"version\",\"web\":\"%016llx\"}",
             (unsigned long long)h);
    return 0;
}

static void usage(const char *nom)
{
    printf("Usage : %s [options]\n"
           "  --port CHEMIN     port serie de l'ESP32 (defaut /dev/serial0)\n"
           "  --vitesse N       vitesse UART (defaut %lu)\n"
           "  --http N          port HTTP (defaut 8080)\n"
           "  --ecoute ADRESSE  adresse d'ecoute (defaut 127.0.0.1 = ecran local seulement,\n"
           "                    0.0.0.0 = accessible depuis le reseau)\n"
           "  --web DOSSIER     dossier des pages (defaut ./web)\n"
           "  --sondes FICHIER  noms des sondes de temperature (defaut ./sondes.conf, optionnel)\n"
           "  --carte DOSSIER   carte reelle : zones.conf et tuiles/ (defaut ./carte)\n"
           "  --env FICHIER     secrets : SIM_NUMEROS, SIM_PIN (defaut ../../.env)\n"
           "  --sim-port CHEMIN port AT du SIM7600 (defaut : recherche automatique)\n"
           "  --sans-sim        ne pas utiliser le module 4G/GPS\n"
           "  --boite-noire DOSSIER  enregistrements (defaut $STATE_DIRECTORY donne par\n"
           "                    systemd, sinon ./boite_noire)\n"
           "  --sans-boite-noire     ne rien enregistrer\n"
           "  --sans-bascule    affiche le lien Wi-Fi / 4G sans jamais changer la priorite\n"
           "                    (pour une 2e instance d'essai a cote du service)\n",
           nom, (unsigned long)PROTO_VITESSE_DEFAUT);
}

int main(int argc, char **argv)
{
    const char *adresse = "127.0.0.1";
    const char *dossier_web = "web";
    const char *fichier_noms = "sondes.conf";
    const char *fichier_env = "../../.env";
    const char *port_sim = NULL;
    const char *dossier_boite = getenv("STATE_DIRECTORY");  /* StateDirectory= du service */
    if (!dossier_boite || !dossier_boite[0] || strchr(dossier_boite, ':')) dossier_boite = "boite_noire";
    int port_http = 8080;
    int bascule = 1;

    for (int i = 1; i < argc; ++i) {
        const int reste = i + 1 < argc;
        if (!strcmp(argv[i], "--port") && reste) {
            port_uart = argv[++i];
        } else if (!strcmp(argv[i], "--vitesse") && reste) {
            vitesse_uart = (uint32_t)strtoul(argv[++i], NULL, 10);
        } else if (!strcmp(argv[i], "--http") && reste) {
            port_http = atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--ecoute") && reste) {
            adresse = argv[++i];
        } else if (!strcmp(argv[i], "--web") && reste) {
            dossier_web = argv[++i];
        } else if (!strcmp(argv[i], "--sondes") && reste) {
            fichier_noms = argv[++i];
        } else if (!strcmp(argv[i], "--carte") && reste) {
            dossier_carte = argv[++i];
        } else if (!strcmp(argv[i], "--env") && reste) {
            fichier_env = argv[++i];
        } else if (!strcmp(argv[i], "--sim-port") && reste) {
            port_sim = argv[++i];
        } else if (!strcmp(argv[i], "--sans-sim")) {
            sim_actif = 0;
        } else if (!strcmp(argv[i], "--boite-noire") && reste) {
            dossier_boite = argv[++i];
        } else if (!strcmp(argv[i], "--sans-boite-noire")) {
            dossier_boite = NULL;
        } else if (!strcmp(argv[i], "--sans-bascule")) {
            bascule = 0;
        } else {
            usage(argv[0]);
            return strcmp(argv[i], "--aide") == 0 ? 0 : 2;
        }
    }
    if (port_http <= 0 || port_http > 65535 || !proto_vitesse_valide(vitesse_uart)) {
        usage(argv[0]);
        return 2;
    }

    bn_ouvrir(&boite, dossier_boite, maintenant_ms(), bn_journal, NULL);
    if (charger_fichiers(dossier_web) != 0) {
        bn_fermer(&boite);
        return 1;
    }
    charger_noms(fichier_noms);
    charger_carte();
    /* Priorite gardee a cote de la boite noire (seul dossier inscriptible) */
    rs_init(&reseau, dossier_boite, rs_journal, NULL);
    reseau.bascule_active = bascule;
    c4_init(&compteur_4g, dossier_boite, "/sys/class/net/usb0/statistics", "/proc/sys/kernel/random/boot_id");
    fi_chemin(fichier_cadence, sizeof fichier_cadence, dossier_boite, "cadence_gps");

    kv_init(&kalman);
    trace_init(&trace, PAS_TRACE_M);
    const sim_rappels_t rappels = {NULL, NULL, sur_gps, sur_sms, sim_journal};
    sim7600_init(&sim, port_sim, &rappels);
    if (sim_actif) {
        charger_env(fichier_env);
        char cadence[8];
        if (fi_lire(fichier_cadence, cadence, sizeof cadence)) sim_moteur_definir_cadence(&sim.moteur, atoi(cadence));
    } else {
        journal("module 4G/GPS desactive (--sans-sim)");
    }

    fd_ecoute = ouvrir_ecoute(adresse, port_http);
    if (fd_ecoute < 0) {
        bn_fermer(&boite);
        return 1;
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = sur_signal;
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGTERM, &sa, NULL);
    signal(SIGPIPE, SIG_IGN);

    for (int i = 0; i < MAX_CLIENTS; ++i) {
        clients[i].fd = -1;
    }
    proto_decodeur_init(&decodeur);
    ouvrir_uart();
    journal("tableau de bord sur http://%s:%d/", adresse, port_http);
    notifier_systemd("READY=1");

    uint64_t dernier_etat = 0, derniere_vitesse = 0, dernier_reseau = 0, derniere_tentative_uart = maintenant_ms();

    while (!arret) {
        struct pollfd pf[3 + MAX_CLIENTS];
        int idx_client[MAX_CLIENTS];
        nfds_t n = 0;

        pf[n].fd = fd_ecoute;
        pf[n].events = POLLIN;
        ++n;
        const nfds_t idx_uart = n;
        pf[n].fd = fd_uart;  /* -1 : ignore par poll */
        pf[n].events = POLLIN;
        ++n;
        const nfds_t idx_sim = n;
        const int fd_sim = sim_actif ? sim7600_fd(&sim) : -1;
        pf[n].fd = fd_sim;
        pf[n].events = POLLIN;
        ++n;
        for (int i = 0; i < MAX_CLIENTS; ++i) {
            idx_client[i] = -1;
            if (clients[i].etat == LIBRE) continue;
            idx_client[i] = (int)n;
            pf[n].fd = clients[i].fd;
            pf[n].events = (short)(POLLIN | (a_envoyer(&clients[i]) ? POLLOUT : 0));
            ++n;
        }

        /* GPS rapide : le module doit etre interroge jusqu'a 10 fois par seconde */
        if (poll(pf, n, sim.moteur.gps_hz > 2 ? 20 : 100) < 0 && errno != EINTR) {
            perror("poll");
            break;
        }
        const uint64_t t = maintenant_ms();
        bn_tick(&boite, t);
        c4_tick(&compteur_4g, t);

        if (pf[0].revents & POLLIN) {
            accepter();
        }
        if (fd_uart >= 0 && (pf[idx_uart].revents & (POLLIN | POLLERR | POLLHUP))) {
            lire_uart();
        }
        if (sim_actif) {
            if (fd_sim >= 0 && (pf[idx_sim].revents & (POLLIN | POLLERR | POLLHUP | POLLNVAL))) {
                sim7600_lire(&sim, pf[idx_sim].revents, t);
            }
            sim7600_tick(&sim, t);
        }
        for (int i = 0; i < MAX_CLIENTS; ++i) {
            client_t *c = &clients[i];
            const int k = idx_client[i];
            if (k < 0 || c->etat == LIBRE) continue;
            if (pf[k].revents & (POLLERR | POLLHUP | POLLNVAL)) {
                fermer_client(c);
                continue;
            }
            if (pf[k].revents & POLLIN) {
                lire_client(c);
            }
            if (c->etat != LIBRE && (pf[k].revents & POLLOUT) && !vider(c)) {
                fermer_client(c);
            }
            if (c->etat == REQUETE && t - c->debut_ms > DELAI_REQUETE_MS) {
                fermer_client(c);  /* requete trop lente */
            }
        }

        if (fd_uart < 0 && t - derniere_tentative_uart >= PERIODE_REOUVERTURE_UART_MS) {
            derniere_tentative_uart = t;
            ouvrir_uart();
        }
        /* derniere_trame_ms peut etre posterieure a t (lue apres poll) */
        if (esp_present && t > derniere_trame_ms && t - derniere_trame_ms > DELAI_ESP_PERDU_MS) {
            esp_present = 0;
            journal("ESP32 perdu (plus rien depuis %u ms)", (unsigned)DELAI_ESP_PERDU_MS);
            /* Un ecran qui se connecte ne doit pas recevoir d'anciennes mesures */
            for (int k = D_HELLO; k <= D_PILOT; ++k) derniers[k][0] = '\0';
            soc_dixieme[0] = soc_dixieme[1] = -1;
            t_puissance = 0;
            diffuser_etat();
        }
        if (t - dernier_etat >= PERIODE_ETAT_MS) {
            dernier_etat = t;
            diffuser_etat();  /* sert aussi de battement de coeur pour les ecrans */
            notifier_systemd("WATCHDOG=1");
            diffuser_sim();
        }
        if (rs_tick(&reseau, t) || t - dernier_reseau >= PERIODE_RESEAU_MS) {
            dernier_reseau = t;
            diffuser_reseau();
        }
        if (t - derniere_vitesse >= PERIODE_VITESSE_MS) {
            derniere_vitesse = t;
            diffuser_vitesse(maintenant_ms());
        }
    }

    journal("arret");
    for (int i = 0; i < MAX_CLIENTS; ++i) {
        fermer_client(&clients[i]);
    }
    sim7600_fermer(&sim);
    rs_fermer(&reseau);
    c4_fermer(&compteur_4g);
    close(fd_ecoute);
    if (fd_uart >= 0) {
        uart_fermer(fd_uart);
    }
    bn_fermer(&boite);
    return 0;
}
