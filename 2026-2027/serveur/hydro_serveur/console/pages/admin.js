/*
 * Sections d'administration (Sorties, Balises, Imports, Messages, Membres, Sante, Journal) :
 * un point d'entree qui donne a la page, pour chaque section, `demarrer` et `arreter`
 * (quitter une section coupe ses minuteries et ses demandes).
 */
import { demarrerSorties, arreterSorties } from "./admin_sorties.js";
import { demarrerBalises, arreterBalises } from "./admin_balises.js";
import { demarrerImports, arreterImports } from "./admin_imports.js";
import { demarrerMessages, arreterMessages } from "./admin_messages.js";
import { demarrerMembres, arreterMembres } from "./admin_membres.js";
import { demarrerSante, arreterSante } from "./admin_sante.js";
import { demarrerJournal, arreterJournal } from "./admin_journal.js";

export const sectionsAdmin = {
  sorties: { demarrer: demarrerSorties, arreter: arreterSorties },
  balises: { demarrer: demarrerBalises, arreter: arreterBalises },
  imports: { demarrer: demarrerImports, arreter: arreterImports },
  messages: { demarrer: demarrerMessages, arreter: arreterMessages },
  membres: { demarrer: demarrerMembres, arreter: arreterMembres },
  sante: { demarrer: demarrerSante, arreter: arreterSante },
  journal: { demarrer: demarrerJournal, arreter: arreterJournal },
};
