/* Petits reglages gardes sur le disque. Voir fichier.h. */
#include "fichier.h"

#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

void fi_chemin(char *chemin, size_t taille, const char *dossier, const char *nom)
{
    chemin[0] = '\0';
    if (!dossier || !dossier[0]) return;
    const int k = snprintf(chemin, taille, "%s/%s", dossier, nom);
    if (k < 0 || (size_t)k >= taille) chemin[0] = '\0';
}

int fi_ecrire(const char *chemin, const char *texte)
{
    if (!chemin[0]) return 0;
    char provisoire[280];
    const int k = snprintf(provisoire, sizeof provisoire, "%s.tmp", chemin);
    if (k < 0 || (size_t)k >= sizeof provisoire) return -1;
    const int fd = open(provisoire, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0640);
    if (fd < 0) return -1;
    const size_t n = strlen(texte);
    const int ok = write(fd, texte, n) == (ssize_t)n && fsync(fd) == 0;
    close(fd);
    if (!ok || rename(provisoire, chemin) != 0) {
        unlink(provisoire);
        return -1;
    }
    return 0;
}

int fi_lire(const char *chemin, char *texte, size_t taille)
{
    texte[0] = '\0';
    if (!chemin[0]) return 0;
    const int fd = open(chemin, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    const ssize_t n = read(fd, texte, taille - 1);
    close(fd);
    texte[n > 0 ? n : 0] = '\0';
    return n > 0;
}
