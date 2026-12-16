/* Petits reglages gardes sur le disque (une ligne de texte par fichier).
 * L'ecriture est complete ou n'a pas lieu : une coupure de courant laisse
 * l'ancienne valeur. */
#ifndef FICHIER_H
#define FICHIER_H

#include <stddef.h>

/* "dossier/nom" ; chaine vide (rien ne sera garde) si dossier est vide ou
 * le chemin trop long */
void fi_chemin(char *chemin, size_t taille, const char *dossier, const char *nom);
/* 0 si ecrit (ou chemin vide), -1 sinon */
int fi_ecrire(const char *chemin, const char *texte);
/* 1 si lu, 0 si absent ou vide (texte = "") */
int fi_lire(const char *chemin, char *texte, size_t taille);

#endif
