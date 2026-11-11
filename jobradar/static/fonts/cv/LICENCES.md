# Polices embarquées pour reproduire les CV

Ces polices servent uniquement au rendu des CV dans la mise en page d'un document de base (PDF imprimé par
Chromium, DOCX où elles sont intégrées). Elles sont chargées depuis ce dossier, jamais depuis le réseau.

| Police | Fichiers | Licence | Source |
|---|---|---|---|
| Roboto | `roboto-*` | SIL Open Font License 1.1 | Google Fonts, paquet `@fontsource/roboto` 5.1.0 |
| Open Sans | `open-sans-*` | SIL Open Font License 1.1 | Google Fonts, paquet `@fontsource/open-sans` |
| Lato | `lato-*` | SIL Open Font License 1.1 | Google Fonts, paquet `@fontsource/lato` |
| Montserrat | `montserrat-*` | SIL Open Font License 1.1 | Google Fonts, paquet `@fontsource/montserrat` |
| Poppins | `poppins-*` | SIL Open Font License 1.1 | Google Fonts, paquet `@fontsource/poppins` |

Les fichiers `.woff2` (sous-ensembles `latin` et `latin-ext`) servent au rendu HTML. Les fichiers `.ttf` sont
le sous-ensemble `latin` converti tel quel (fontTools), pour l'intégration dans les DOCX. Texte de la licence :
https://openfontlicense.org
