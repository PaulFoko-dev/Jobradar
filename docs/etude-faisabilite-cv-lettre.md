# Étude de faisabilité : documents de candidature et candidature assistée

> **Statut** : étude, rien n'est implémenté · **Version** : 5 · **Date** : 22 octobre 2026
>
> Périmètre : CV et lettre adaptés à chaque offre, profil candidat qui s'enrichit au fil des candidatures,
> choix du modèle de CV, candidature automatisée avec assistance de l'utilisateur, archivage pour les entretiens.

## Synthèse

| Volet | Faisabilité | Point clé |
|---|---|---|
| **A. Profil candidat évolutif** | ✅ Élevée | Alimenté par **un ou plusieurs CV et lettres de base** (au moins un document). C'est la fondation : chaque réponse de l'utilisateur (compétence connue, projet ajouté, formulation corrigée) y est conservée avec sa provenance. |
| **B. CV et lettre adaptés** | ✅ Élevée | L'IA sélectionne et reformule, sans jamais inventer : contrôle automatique et validation par l'utilisateur. **Exigence ATS** : chaque CV produit vise 100 % de lisibilité et 100 % des mots-clés de l'offre que le candidat possède, vérifiés par un contrôle automatique (section 3.1). |
| **C. Dialogue d'ajustement** | ✅ Élevée | Compétences manquantes (« je connais / notion / non ») et expériences peu pertinentes (« retirer / raccourcir / remplacer / ajouter ») : c'est surtout un travail d'interface. |
| **D. Modèle de CV au choix** | ✅ Modèles JobRadar · ✅ DOCX d'origine · 🟠 PDF Canva (reproduction approchée) · ✅ LaTeX (option) | Conserver le modèle d'origine est fiable en DOCX et LaTeX, approximatif pour un PDF graphique. |
| **E. Candidature manuelle ou assistée par IA** | ✅ Pages carrières (Greenhouse, Lever, SmartRecruiters…) · 🟠 Formulaires génériques · ⛔ assisté sur LinkedIn / Indeed | Bouton « Candidater » avec choix **Manuel** ou **Assisté par IA**. En mode assisté, JobRadar remplit **et envoie**. L'utilisateur n'est sollicité que si une action humaine (captcha, connexion, code de vérification) ou une information absente du profil est nécessaire. |
| **F. Archivage et entretiens** | ✅ Élevée | Offre figée, documents envoyés, réponses saisies dans le formulaire et preuve d'envoi, par candidature. |
| **0. Archivage local** | ✅ Élevée · **prérequis** | Un **dossier par candidature** dans `candidatures/` (exclu de git) : PDF et capture de la page de l'offre, texte et analyse, puis CV, lettres et preuves d'envoi. Lisible sans JobRadar, indépendant de la base, conservé dans le temps. Livrable en premier. |

**Effort** : environ **62 à 74 jours** de développement pour l'ensemble, améliorations de la section 13
comprises, découpés en **7 étapes livrables séparément**, des plus simples aux plus complexes (section 11).
Les étapes 1 et 2 (gains rapides puis archivage local, environ 8 à 10 jours) sont livrables tout de suite ;
l'étape 3 (profil et documents, environ 18 jours) apporte ensuite l'essentiel de la valeur.

**Nouvelle dépendance structurante** : Playwright, dès l'étape 2 (capture des offres). Il pilote le navigateur et peut utiliser **Chrome ou
Edge déjà installés**, donc sans téléchargement supplémentaire dans la plupart des cas.

---

## Principe directeur : le choix à chaque niveau

Rien n'est imposé. Chaque étape est **déclenchée à la demande** et propose ses options ; l'utilisateur
peut définir des **choix par défaut** pour ne pas répondre chaque fois.

| Niveau | Options | Par défaut |
|---|---|---|
| **Documents de base** | **Au moins un document** (CV ou lettre), **plusieurs possibles** : par exemple un CV « SOC », un CV « pentest », un CV en anglais, une lettre « stage », une lettre « alternance » | — |
| **CV** | Un des CV de base tel quel · CV adapté par l'IA (généré sur demande, à partir du CV de base choisi) · autre fichier fourni pour cette candidature | Le CV de base le plus proche de l'offre, suggéré par JobRadar |
| **Lettre de motivation** | Aucune · une des lettres de base · lettre adaptée par l'IA (générée sur demande) · autre fichier | Aucune ou la lettre de base la plus proche, au choix |
| **Format d'entrée** | DOCX, PDF graphique (Canva, Figma…) ou LaTeX ; l'utilisateur choisit librement | **DOCX (Word) prioritaire et proposé par défaut**, puis PDF graphique, puis LaTeX |
| **Langue** | Français ou anglais, au choix pour chaque document | **Langue du CV de base**, donc français par défaut ; l'utilisateur peut demander explicitement une version anglaise |
| **Modèle** | Modèle d'un des documents de base (DOCX, LaTeX) · modèle reproduit · modèles JobRadar | **Mise en page du CV de base conservée** autant que possible : police, tailles, disposition et couleurs. Les modèles JobRadar ne sont proposés que si l'utilisateur souhaite changer de modèle ou si un repli ATS est nécessaire. |
| **Candidature** | **Manuel** : JobRadar ouvre l'offre et le panneau d'aide, l'utilisateur postule · **Assisté par IA** : JobRadar remplit et envoie, et ne sollicite l'utilisateur que si nécessaire | Réglable ; « Manuel » forcé sur LinkedIn et Indeed |
| **Réponses rédigées par l'IA** (questions ouvertes du formulaire) | Envoyées directement · montrées avant envoi | **Montrées avant envoi pour les 5 premières candidatures assistées**, puis envoyées directement (JobRadar prévient au moment du changement ; réglable à tout moment). Toujours archivées et consultables ensuite. |

---

## 1. Parcours utilisateur cible

```mermaid
flowchart TD
    P0[Import d'un ou plusieurs<br>CV et lettres de base] --> P1[Profil candidat unifié<br>relu une fois]
    O[Offre analysée par JobRadar] --> G[« Préparer ma candidature »]
    P1 --> G
    G --> D{Dialogue d'ajustement}
    D -->|compétences absentes| D1[Je maîtrise · notion · je ne connais pas]
    D -->|expérience peu pertinente| D2[Retirer · raccourcir · remplacer · ajouter un projet]
    D1 --> P1
    D2 --> P1
    D --> V[Aperçu CV + lettre<br>différences · modèle au choix]
    V -->|validé| S[(Dossier de candidature)]
    O --> C
    S --> C{« Candidater »}
    C -->|Manuel| M[Offre ouverte + panneau d'aide<br>l'utilisateur postule]
    M --> Q[« As-tu envoyé ta candidature ? »]
    C -->|Assisté par IA| B[Navigateur piloté<br>remplissage automatique]
    B -->|action humaine ou information manquante| H[Sollicitation ciblée<br>notification]
    H --> B
    B --> K[Auto-vérification<br>puis envoi automatique]
    K --> S2[Preuve d'envoi archivée<br>statut « Candidature envoyée »]
    Q --> S2
```

1. **Au départ** : import d'**au moins un document** (CV ou lettre), autant que souhaité ensuite. Le profil
   extrait de l'ensemble est relu une fois ; chaque nouveau document importé plus tard vient l'enrichir.
2. **Sur une offre, si l'utilisateur le demande**, « Préparer ma candidature » (1 à 2 minutes) :
   - l'IA propose un CV et/ou une lettre adaptés ;
   - s'il manque des informations, JobRadar **pose des questions** au lieu de deviner (sections 3 et 4) ;
   - l'utilisateur choisit le modèle, consulte les différences avec son CV de base et valide.

   Cette étape est facultative : on peut candidater directement avec le CV de base.
3. **« Candidater »**, avec choix des documents à joindre et du mode :
   - **Manuel** : l'offre s'ouvre avec le panneau d'aide (données et fichiers prêts à copier ou à
     déposer). Au retour, JobRadar demande si la candidature est partie, comme aujourd'hui ;
   - **Assisté par IA** : JobRadar remplit le formulaire, dépose les documents, répond aux questions et
     **envoie**. L'utilisateur n'est sollicité que si c'est indispensable (section 6).
4. **Après** : la candidature passe en « Candidature envoyée », avec tout le dossier et la preuve d'envoi archivés.

---

## 2. Volet A : le profil candidat évolutif

C'est la pièce centrale. Le CV de base n'est qu'un **point de départ** : le profil devient une base de
connaissances sur le candidat, plus riche que n'importe quel CV, dans laquelle chaque CV puise.

### Plusieurs documents de base

L'utilisateur fournit **au moins un document** et peut en ajouter autant qu'il veut, à tout moment : un CV
par orientation (SOC, pentest, GRC), un CV en anglais, une lettre par type de contrat… Chaque document
garde un **nom** et des **étiquettes** (« stage », « anglais », « SOC ») choisis par l'utilisateur.

| Rôle | Fonctionnement |
|---|---|
| **Source du profil** | Tous les documents alimentent **un seul profil unifié**. Une même expérience présente dans trois CV n'y figure qu'une fois, avec ses différentes formulations conservées comme variantes. |
| **Conflits entre documents** | Dates, intitulés ou niveaux différents d'un CV à l'autre sont **signalés une fois** : l'utilisateur choisit la bonne version, et ce choix fait foi ensuite. |
| **Point de départ d'une adaptation** | Pour chaque offre, JobRadar **suggère le CV de base le plus proche** (orientation, langue, mots-clés) ; l'utilisateur peut en choisir un autre. L'IA part de ce CV (sélection, ordre, ton) et puise dans le profil complet pour le compléter. |
| **Modèle de mise en page** | Chaque CV ou lettre de base au format DOCX ou LaTeX peut servir de modèle (section 5). |
| **Lettres** | La lettre de base la plus proche (type de contrat, langue, secteur) sert de trame ; le style commun à toutes les lettres alimente les préférences de rédaction. |
| **Envoi tel quel** | Chaque document de base reste disponible pour être envoyé **sans modification**. |

**Minimum requis par fonction** : l'adaptation d'un CV demande au moins un CV de base. La génération d'une
lettre fonctionne avec un CV seul (le profil suffit), mais elle est nettement plus personnelle avec au
moins une lettre de base, qui donne le style. Si un seul type de document est fourni, JobRadar indique
ce que l'ajout de l'autre apporterait, sans le bloquer.

### Contenu

| Élément | Exemples d'attributs |
|---|---|
| **Identité et contact** | Nom, e-mail, téléphone, ville, liens (LinkedIn, GitHub, portfolio) · **jamais envoyés à l'IA** (section 9) |
| **Expériences** | Poste, structure, dates, contexte, réalisations (liste de puces), technologies, résultats chiffrés |
| **Projets** | Titre, cadre (école, perso, CTF…), objectifs, technologies, réalisations, lien |
| **Formations, certifications, langues** | Diplôme, établissement, dates, mention · certification, date · niveau CECRL |
| **Compétences** | Nom, **niveau** (notion · intermédiaire · avancé), **preuve** (expérience ou projet où elle a servi), provenance |
| **Compétences non maîtrisées** | Ce que l'utilisateur a déclaré ne pas connaître : ce n'est plus redemandé, mais c'est comptabilisé pour la section 8 |
| **Formulations validées** | Pour chaque élément, les variantes de puces déjà validées par l'utilisateur, classées par thème (« pentest », « gouvernance »…) |
| **Préférences de rédaction** | Ton, longueur de la lettre, mots à éviter, langue préférée |

### Traçabilité

Chaque information porte sa **provenance** (`cv_initial`, `ajout_utilisateur`, `déclaré pour la
candidature #42`) et une **date de validation**. Cela permet de :
- savoir d'où vient chaque ligne d'un CV généré ;
- signaler une information ancienne (« ton niveau Python date de 14 mois, toujours d'actualité ? ») ;
- revenir en arrière : le profil est versionné et chaque modification est réversible.

### Comment il s'enrichit

| Événement | Ce qui est enregistré |
|---|---|
| Réponse « je maîtrise Splunk (notion), vu en TP SOC » | Compétence + niveau + preuve liée au projet « TP SOC » |
| Réponse « je ne connais pas Kubernetes » | Ajout aux compétences non maîtrisées, plus jamais redemandé |
| Ajout d'un projet pour remplacer une expérience hors sujet | Nouveau projet structuré, réutilisable pour toutes les candidatures |
| Correction manuelle d'une puce générée | Nouvelle formulation validée pour cet élément, réutilisée en priorité ensuite |
| Correction d'une lettre | Mise à jour des préférences de rédaction si la correction est récurrente |

Résultat : les **CV suivants sont meilleurs et plus rapides** à produire, car l'IA part de formulations
déjà validées. Ils consomment aussi moins de quota.

---

## 3. Volet B : CV et lettre adaptés, sans invention

### Ce que fait l'IA
- **CV** : titre aligné sur le poste ; accroche réécrite ; expériences et projets **sélectionnés et
  ordonnés** par pertinence ; puces reformulées avec le vocabulaire de l'offre ; compétences regroupées et
  priorisées ; longueur adaptée (une page pour un stage).
- **Lettre** : part de la lettre type de l'utilisateur (structure, ton, tournures) ; cible l'entreprise,
  le poste et deux ou trois missions précises ; ne cite que des faits du profil ; conserve la langue du
  document de base (français par défaut), sauf demande explicite de l'utilisateur pour l'anglais.

### Garde-fous anti-invention (trois couches)
1. **Par construction** : chaque élément du profil a un identifiant. L'IA renvoie une **composition**
   (« élément `exp-2`, puces reformulées A et B »), pas un texte libre.
2. **Par contrôle automatique** : rejet de toute puce sans source, de toute compétence absente du profil,
   et de toute date, entreprise ou diplôme modifié. Contrôle supplémentaire sur les nombres : un résultat
   chiffré doit exister dans la source.
3. **Par validation humaine** : écran des différences, édition possible, rien n'est enregistré sans « Valider ».

### 3.1 Exigence ATS : 100 %, ou très proche

Un ATS (logiciel de recrutement : Workday, Taleo, Greenhouse, Lever…) fait deux choses avec un CV : il
**l'analyse** (il en extrait le texte et le découpe en champs : identité, expériences, dates,
compétences), puis il le **compare à l'offre** (mots-clés, intitulé, niveau). Un CV peut échouer sur
l'un ou l'autre.

« 100 % ATS » n'a pas de définition universelle : chaque ATS et chaque outil de score (Jobscan et
autres) utilise son propre algorithme. JobRadar se fixe donc une **cible mesurable**, sur deux scores
affichés pour chaque CV :

| Score | Définition | Cible |
|---|---|---|
| **Lisibilité** | Part des informations du CV correctement retrouvées après une extraction de type ATS (identité, coordonnées, chaque expérience avec poste, structure et dates, formations, compétences), dans le bon ordre et sous le bon titre de section | **100 %**. En dessous de 95 %, le statut « prêt à envoyer » est bloqué jusqu'à ce que la lisibilité soit corrigée. |
| **Mots-clés** | Part des mots-clés de l'offre **que le candidat possède** (selon son profil) présents dans le CV, avec la formulation exacte de l'offre | **100 %**. Les mots-clés que le candidat ne possède pas sont listés à part : ils ne sont **jamais ajoutés** (règle anti-invention) et ne comptent pas comme une erreur du CV. |

Exemple d'affichage : *Lisibilité 100 % · Mots-clés 14/14 que tu possèdes (3 autres demandés par l'offre :
EBIOS RM, Azure Sentinel, Kubernetes)*.

#### Comment c'est vérifié
- **Simulation d'analyse ATS en local** : le PDF (et le DOCX) produit est relu comme le ferait un ATS
  (extraction du texte avec deux moteurs différents, reconstruction des sections et des champs). Le
  résultat est comparé champ par champ aux données sources du CV. Toute perte (date illisible, intitulé
  collé à une autre ligne, section mal reconnue) est signalée précisément.
- **Correction automatique d'abord** : la plupart des écarts viennent de la mise en page (ordre de
  lecture, coupure de ligne). JobRadar ajuste le rendu et revérifie avant de solliciter l'utilisateur.
- **Tests automatisés** : chaque modèle JobRadar est vérifié sur un jeu de CV de référence à chaque
  évolution. Un modèle qui passe sous 100 % de lisibilité bloque la mise à jour.

#### Règles de rédaction et de mise en page appliquées par défaut

| Domaine | Règle |
|---|---|
| **Structure** | Une seule colonne ; ordre de lecture identique à l'ordre visuel ; pas de tableau de mise en page, de zone de texte ni d'en-tête ou pied de page pour des informations importantes (les coordonnées sont dans le corps du document) |
| **Titres de section** | Intitulés standards, reconnus par les ATS : « Expérience professionnelle », « Formation », « Compétences », « Projets », « Certifications », « Langues » ; leurs équivalents anglais sont utilisés seulement pour un CV explicitement demandé en anglais |
| **Texte** | Texte réel et sélectionnable, jamais d'image de texte ; polices standard intégrées au PDF ; puces simples ; pas d'icône seule à la place d'un mot (« Tél. » écrit, pas seulement un pictogramme) |
| **Niveaux** | Écrits en toutes lettres (« Python : avancé ») plutôt qu'en barres, étoiles ou jauges, que les ATS ne lisent pas |
| **Dates** | Format homogène (« 09/2024 – 02/2025 ») ; « Aujourd'hui » pour un poste en cours |
| **Mots-clés** | Intitulé du poste de l'offre repris dans le titre du CV ; formulation exacte de l'offre ; sigle et forme longue la première fois (« SIEM (Security Information and Event Management) ») ; mots-clés utilisés **en contexte** dans les puces, pas seulement listés ; pas de bourrage de mots-clés, car le CV est aussi lu par un humain |
| **Fichier** | PDF textuel avec titre et auteur renseignés, et **DOCX également produit**, car certains ATS et formulaires l'exigent ou l'analysent mieux ; nom de fichier explicite (`Prenom_Nom_CV_Intrinsec.pdf`) |
| **Longueur** | Une page pour un stage ou une alternance, deux au maximum sinon |
| **Photo** | Facultative (usage français), placée de façon à ne pas perturber l'extraction |

#### La lettre de motivation
Les ATS analysent peu les lettres, mais elles passent par les mêmes formulaires. Elle est donc produite
en texte simple, sans mise en page complexe, en PDF et DOCX, et reprend naturellement deux ou trois
mots-clés clés de l'offre.

### 3.2 Qualité mesurée, pas supposée
- **Scores ATS** (section 3.1) calculés et affichés pour chaque CV, avant et après adaptation.
- **Jeu de tests** : quelques couples CV/offre de référence rejoués à chaque évolution des prompts, avec
  Claude Code et Codex, pour éviter les régressions.

---

## 4. Volet C : le dialogue d'ajustement

Le dialogue intervient **entre la proposition de l'IA et l'aperçu**. Il ne pose que les questions utiles,
et seulement **une fois par sujet** grâce au profil.

### Compétences demandées mais absentes du profil

> **L'offre demande : Splunk, MITRE ATT&CK, EBIOS RM**
>
> | Compétence | Ta réponse | Où l'as-tu utilisée ? |
> |---|---|---|
> | Splunk | ● Je maîtrise ○ **Notion** ○ Je ne connais pas | *TP SOC (projet)* ▾ |
> | MITRE ATT&CK | ○ Je maîtrise ● Notion ○ Je ne connais pas | *Cours M2* ▾ |
> | EBIOS RM | ○ Je maîtrise ○ Notion ● **Je ne connais pas** | — |

Règles d'utilisation dans le CV :

| Réponse | Effet |
|---|---|
| **Je maîtrise** | Compétence affichée ; peut apparaître dans une puce d'expérience **si** elle est rattachée à cette expérience |
| **Notion** | Affichée dans une rubrique « Notions » ou avec un niveau explicite, **jamais** présentée comme une expertise |
| **Je ne connais pas** | Jamais affichée ; la lettre peut mentionner une volonté d'apprendre si l'utilisateur l'accepte |

### Expériences et projets peu pertinents

L'IA évalue la pertinence de chaque élément pour l'offre et signale les points faibles :

> ⚠️ **« Équipier polyvalent, McDonald's (2022) »** apporte peu pour un stage d'analyste SOC.
>
> [Retirer de ce CV] · [Garder en une ligne] · [Remplacer par un autre élément du profil ▾] · [Ajouter un nouveau projet]
>
> 💡 *L'offre valorise la détection d'incidents : as-tu un projet ou un CTF qui le montre ?*

- **Ajouter un nouveau projet** ouvre un mini-formulaire guidé. L'IA pose ensuite **deux ou trois
  questions de relance** (« combien d'alertes ? quel outil ? quel résultat ? ») pour obtenir des puces
  concrètes et chiffrées. Elle n'invente pas les réponses : elle aide à les formuler.
- Le **choix fait est mémorisé** par type de poste : un élément retiré pour les postes SOC n'est plus
  proposé pour les suivants.
- **Signalement inverse** : si un élément pertinent du profil n'a pas été retenu, il est proposé.

---

## 5. Volet D : le modèle de CV

| Source du CV de base | Option « conserver mon modèle » | Fiabilité | Technique |
|---|---|---|---|
| **DOCX (Word, LibreOffice, Google Docs exporté)** | ✅ Modification du document d'origine | Bonne | `python-docx` : une **cartographie** des sections, faite une fois et validée par l'utilisateur, puis remplacement du texte en conservant les styles. Les zones de texte flottantes sont détectées et signalées. |
| **LaTeX (Overleaf)** | ✅ Modification du `.tex` d'origine | Bonne | Remplacement du contenu des commandes (`\cventry`, `\item`…) ; compilation avec **Tectonic**, un binaire unique qui télécharge seulement les paquets nécessaires, sans installation TeX complète. |
| **PDF graphique (Canva, Figma…)** | 🟠 Modèle **reproduit** en HTML/CSS | Approchée | Le PDF ne se modifie pas. L'IA recrée une mise en page proche à partir d'une image de la première page, **en respectant les règles ATS** (une colonne, texte réel), l'utilisateur ajuste une fois, puis le modèle est réutilisé. |
| **Tous** | ✅ **Modèles JobRadar** (« Sobre ATS », « Moderne ATS », « Technique/Projets ») | Excellente | HTML/CSS, **100 % de lisibilité vérifiée** par les tests, aperçu avec les vraies données de l'utilisateur. Ces modèles ne sont proposés que si l'utilisateur souhaite remplacer celui de son CV de base ou lorsqu'un repli ATS est nécessaire. |

- **Le choix se fait par candidature**, avec un modèle par défaut. L'aperçu se met à jour en direct.
- **Ordre de prise en charge** : DOCX d'abord, puis PDF graphique (Canva, Figma…), puis LaTeX. Cet ordre
  guide le développement et les suggestions de l'interface, sans retirer à l'utilisateur le choix du format.
- **Conservation visuelle par défaut** : JobRadar garde le modèle du CV de base — police, tailles,
  disposition et couleurs — tant qu'il respecte les exigences ATS. Le choix d'un modèle JobRadar est
  une action volontaire de l'utilisateur, pas une question imposée à chaque candidature.
- **ATS d'abord** : à l'import, chaque modèle d'origine reçoit son score de lisibilité. S'il est sous la
  cible (deux colonnes, zones de texte, jauges de niveau, coordonnées en en-tête), JobRadar le dit et
  propose une **« version ATS » du même modèle** : mêmes couleurs, polices et esprit, mais en une colonne
  et en texte réel. **Par défaut, c'est la version ATS qui est utilisée.** Le modèle d'origine reste
  disponible, avec son score affiché, conformément au principe du choix à chaque niveau.
- **Sorties** : PDF et DOCX pour les modèles JobRadar et les versions ATS ; DOCX d'origine en plus si le modèle d'origine est un DOCX. La conversion DOCX
  vers PDF passe par LibreOffice s'il est installé, sinon l'utilisateur exporte lui-même : c'est la
  principale limite pratique de cette option.
- **La lettre** suit la même logique : modèle d'origine (DOCX) ou modèle JobRadar.

---

## 6. Volet E : la candidature, manuelle ou assistée par IA

### Le bouton « Candidater »

Un seul bouton, sur la carte d'une offre et dans le suivi, qui ouvre un court panneau :

> **Candidater chez Intrinsec — Stage Analyste CERT**
>
> CV : ● CV adapté (validé le 23/10) ○ CV de base ○ Autre fichier…
> Lettre : ● Lettre adaptée ○ Lettre de base ○ Aucune ○ Autre fichier…
>
> [ Postuler manuellement ]   [ ✨ Candidature assistée par IA ]
>
> ☐ Retenir ces choix par défaut

Plusieurs candidatures assistées peuvent être lancées à la suite : elles sont placées dans une **file
d'attente** et traitées une par une, à un rythme humain.

### Mode manuel

JobRadar ouvre l'offre et affiche le **panneau d'aide** : identité, liens, réponses types et documents
prêts à copier ou à glisser dans le formulaire. Au retour sur JobRadar, la question « As-tu envoyé ta
candidature ? » met le statut à jour, comme dans le suivi actuel.

### Mode assisté par IA : de bout en bout, sollicitation seulement si nécessaire

JobRadar pilote un navigateur avec Playwright et un **profil de navigateur dédié et persistant** : les
connexions restent ouvertes d'une fois sur l'autre. La fenêtre reste **en arrière-plan** ; elle ne passe
au premier plan que lorsqu'une intervention est requise. Le mode sans fenêtre (headless) est évité, car
il est plus souvent bloqué par les protections anti-robots.

**Déroulé** : ouverture de l'offre → accès au formulaire → remplissage des champs → dépôt des documents
→ réponses aux questions → **auto-vérification** → **envoi** → détection de la confirmation → archivage.

#### Quand l'utilisateur est-il sollicité ?

Uniquement dans les cas suivants, avec une **notification de bureau** et un message dans JobRadar qui dit
précisément quoi faire :

| Cas | Pourquoi l'IA ne peut pas le faire seule | Ce qui est demandé |
|---|---|---|
| **Captcha** | Conçu pour exiger un humain | Le résoudre dans la fenêtre ; la suite reprend automatiquement |
| **Connexion, création de compte, code reçu par e-mail ou SMS** | Aucun mot de passe n'est stocké ; les codes arrivent hors de JobRadar | Se connecter ou saisir le code ; la session est mémorisée pour les fois suivantes |
| **Information absente du profil** (date de disponibilité, prétentions salariales, permis, autorisation de travail…) | L'IA ne doit pas l'inventer | Y répondre **une fois** : la réponse rejoint les **réponses types** du profil et ne sera plus demandée |
| **Champ obligatoire ambigu** (menu dont aucune option ne correspond clairement, libellé incompris) | Confiance insuffisante pour choisir à la place de l'utilisateur | Choisir l'option ; le choix est mémorisé pour ce site |
| **Question sensible obligatoire** (handicap, situation personnelle, antécédents…) | Relève de la décision personnelle | Y répondre, ou définir une réponse type. Les questions sensibles **facultatives** sont laissées vides. |
| **Consentements juridiques** (politique de confidentialité, conditions) | Engagement au nom de l'utilisateur | **Une autorisation donnée une fois** dans les réglages (« cocher les consentements standard des formulaires de candidature ») ; sans elle, demande à chaque fois |
| **Situation imprévue** (page d'erreur, dépôt de fichier refusé, formulaire inconnu, confirmation non détectée) | Rien ne garantit que la candidature est partie correctement | Vérifier dans la fenêtre ; JobRadar reprend ou bascule en mode manuel |

#### Réponses types : chaque sollicitation sert une seule fois

Les informations demandées pendant une candidature sont enregistrées dans le profil, dans une rubrique
**« Réponses types »** (disponibilité, mobilité, prétentions, permis, nationalité ou autorisation de
travail, source « Comment nous avez-vous connus ? »…). Elles restent modifiables. Plus le profil est
complet, moins JobRadar sollicite l'utilisateur.

#### Garde-fous avant l'envoi automatique

Dans la fenêtre « Candidater », l'utilisateur choisit une politique de validation : **relire les cinq
premières candidatures assistées** (défaut), **toujours relire**, ou **envoyer après les contrôles
automatiques**. Ce choix est enregistré sur la tentative elle-même : une modification ultérieure des
préférences ne peut pas changer silencieusement une candidature déjà placée dans la file. Les informations
manquantes, questions sensibles, captchas, erreurs et confirmations non reconnues demandent toujours une
intervention, même lorsque la relecture systématique est désactivée.

L'envoi n'a lieu que si **toutes** les conditions suivantes sont vérifiées par le code :
- tous les champs obligatoires sont remplis, avec une confiance suffisante sur chaque correspondance ;
- les documents choisis sont bien déposés (nom de fichier visible dans la page) ;
- la page n'affiche aucune erreur de validation ;
- les réponses rédigées par l'IA respectent les règles anti-invention (section 3) ;
- l'offre est toujours en ligne et il n'existe pas déjà une candidature envoyée pour elle.

Si une condition manque, ce n'est pas un échec silencieux : c'est l'un des cas de sollicitation ci-dessus.

#### Couverture par type de site

| Site | Mode assisté | Détail |
|---|---|---|
| **Greenhouse, Lever, SmartRecruiters** | ✅ **De bout en bout — prioritaires** | Premiers adaptateurs développés : formulaires publics et standardisés, sans compte, donc envoi automatique plus fiable. |
| **Welcome to the Jungle, HelloWork** | ✅ Après une connexion | L'utilisateur se connecte **une fois** dans la fenêtre JobRadar (aucun mot de passe stocké), puis tout est automatique. |
| **Sites carrières « maison »** | 🟠 **Remplissage générique par IA** | Le code lit les champs (libellés, types, options), l'IA les associe au profil. Envoi automatique si la confiance est suffisante sur tous les champs obligatoires, sinon sollicitation ciblée. |
| **Workday** | 🟠 **Quatrième priorité**, assisté avec sollicitations probables | Création de compte et formulaires en plusieurs étapes : JobRadar avance étape par étape et demande ce qu'il ne peut pas faire. |
| **Ashby, Teamtailor, Taleo, SuccessFactors** | 🟠 Priorité ultérieure | Pris en charge après les quatre plateformes prioritaires, d'abord par le remplissage générique puis, si nécessaire, par des adaptateurs dédiés. |
| **LinkedIn, Indeed** | ⛔ **Manuel uniquement** | Automatisation interdite par leurs conditions et activement détectée : un compte banni coûte bien plus qu'une candidature. Le bouton « assisté » y est désactivé, avec l'explication. |

### Après l'envoi
- **Détection de l'envoi** : page de confirmation reconnue (URL, texte « merci », « candidature reçue »).
  Si la confirmation n'est pas reconnue, l'utilisateur est sollicité (dernier cas du tableau).
- **Notification** : « Candidature envoyée à Intrinsec », avec un lien vers le dossier.
- **Preuve archivée** : capture du formulaire rempli juste avant l'envoi, capture de la confirmation,
  toutes les réponses saisies. Utile pour l'entretien : « qu'avais-je répondu à "pourquoi nous ?" ».
- **Statut** mis à jour automatiquement en « Candidature envoyée », avec la date et le mode utilisé.

---

## 7. Volet F : archivage local et préparation des entretiens

### 7.1 Principe : un dossier par candidature, lisible sans JobRadar

Les candidatures doivent rester consultables **des mois ou des années plus tard**, même si l'annonce est
retirée, la recherche supprimée, la base de données perdue ou JobRadar désinstallé. L'archive repose donc
sur des **dossiers de fichiers ordinaires**, rangés dans le projet, et non sur la base SQLite :

- **Les fichiers font foi.** La base ne garde que le chemin du dossier et le statut. Chaque dossier contient
  un `candidature.json` qui permet à JobRadar de **reconstruire son suivi** à partir des dossiers (« Réindexer
  les archives »).
- **Formats durables et universels** : PDF, PNG, Markdown, JSON. Tout s'ouvre sans JobRadar, sur n'importe
  quel système.
- **Noms lisibles** : `2026-10-23_Intrinsec_Stage-Analyste-CERT`, sans caractères interdits sous Windows et
  avec une longueur limitée.
- **Emplacement** : `candidatures/` à la racine du projet, **exclu de git**, séparé de `data/` (base,
  configuration, navigateur). Il est configurable, par exemple vers un dossier synchronisé (OneDrive,
  Nextcloud, Google Drive) pour avoir une sauvegarde automatique.
- **Jamais de suppression automatique** : retirer une candidature du suivi déplace son dossier dans `_retirees/`.

```
candidatures/                              # exclu de git
├── INDEX.md                               # récapitulatif régénéré : date, entreprise, poste, statut, lien vers le dossier
├── 2026-10-23_Intrinsec_Stage-Analyste-CERT/
│   ├── LISEZMOI.md                        # fiche : poste, entreprise, liens, dates, statut, historique, notes
│   ├── candidature.json                   # données structurées (réindexation)
│   ├── offre/
│   │   ├── offre.pdf                      # impression PDF de la page d'origine
│   │   ├── offre.png                      # capture pleine page
│   │   ├── offre.md                       # texte complet + analyse JobRadar (toujours présent)
│   │   └── offre.json                     # données structurées de l'offre
│   ├── documents/
│   │   ├── 2026-10-23_v1/                 # CV_Intrinsec.pdf · CV_Intrinsec.docx · Lettre_Intrinsec.pdf · Lettre_Intrinsec.md
│   │   ├── 2026-10-24_v2/
│   │   └── envoye/                        # copie exacte des fichiers réellement envoyés
│   ├── envoi/
│   │   ├── reponses.md                    # réponses saisies dans le formulaire
│   │   ├── avant-envoi.png                # formulaire rempli juste avant l'envoi
│   │   └── confirmation.png               # page de confirmation
│   └── entretien/
│       └── preparation.md                 # fiche « Préparer l'entretien » (étape 4)
└── _retirees/                             # candidatures retirées du suivi, conservées
```

Les données techniques restent dans `data/` (déjà exclu de git) :

```
data/
├── jobradar.db             # base : index, statuts, chemins des dossiers
├── profil/                 # documents de base (un ou plusieurs CV et lettres), profil.json versionné, modèles
└── navigateur/             # profil de navigateur dédié (sessions) — sensible, jamais partagé
```

### 7.2 Capture de l'offre : toujours au moins une copie

La capture a lieu **dès que l'offre entre dans le suivi** (« Voir l'offre et candidater », bouton
« Candidater » ou ajout manuel avec un lien), en arrière-plan, sans bloquer l'interface. Trois niveaux
garantissent qu'il reste **toujours** une copie :

| Niveau | Ce qui est produit | Quand |
|---|---|---|
| **1. Page d'origine** | `offre.pdf` (impression de la page) et `offre.png` (capture pleine page), après chargement complet et fermeture des bandeaux cookies quand c'est possible | Cas normal (pages carrières, WTTJ, HelloWork, France Travail…) |
| **2. Page d'origine, navigateur dédié** | Les mêmes fichiers, via le navigateur avec sessions et fenêtre visible | Page protégée ou réservée aux membres (anti-robot Indeed, mur de connexion LinkedIn) |
| **3. Copie reconstituée** | `offre.pdf` mis en page par JobRadar à partir du texte stocké et de l'analyse | Page déjà retirée, inaccessible, ou échec des niveaux 1 et 2 |

- `offre.md` (texte complet et analyse) est **toujours** écrit, quel que soit le niveau atteint.
- Le niveau obtenu est indiqué dans `LISEZMOI.md` (« copie de la page d'origine » ou « copie reconstituée »).
- Tant que l'annonce est en ligne, un bouton **« Recapturer »** permet de refaire la copie. On peut aussi
  **joindre sa propre capture** (glisser un PDF ou une image dans la fiche).
- Si la description stockée est incomplète (cas LinkedIn), elle est relue sur la page au moment de la capture.

**Taille** : environ 1 à 4 Mo par candidature (PDF et capture compressée), soit 100 à 400 Mo pour 100
candidatures.

### 7.3 Dans l'interface

- La fiche d'une candidature affiche un onglet **« Offre »** (aperçu du PDF ou de la capture, texte,
  analyse) et un onglet **« Documents »** (versions, version envoyée).
- Un bouton **« Ouvrir le dossier »** ouvre le dossier dans l'explorateur de fichiers (Windows, Linux, macOS).
- Le badge **« Annonce retirée »** apparaît quand le lien d'origine ne répond plus (vérifié au plus une fois
  par jour) : la copie archivée prend alors le relais.
- Supprimer une recherche, nettoyer la base ou mettre à jour JobRadar **ne touche jamais** au dossier
  `candidatures/`.

### 7.4 Préparation des entretiens

**Fiche « Préparer l'entretien »** (`entretien/preparation.md`), générée depuis l'offre archivée et les
documents **réellement envoyés** :
- questions probables, techniques et comportementales, liées aux missions de l'offre ;
- points du CV à savoir défendre, notamment les compétences déclarées en « notion » ;
- rappel des réponses données dans le formulaire ;
- questions à poser au recruteur.

---

## 8. Bénéfice induit : le tableau de progression

Comme le profil enregistre les compétences demandées que l'utilisateur ne maîtrise pas, JobRadar peut
afficher, sur l'ensemble des offres de sa recherche :

> **Compétences les plus demandées que tu n'as pas encore** : EBIOS RM (14 offres) · Kubernetes (9) · Azure Sentinel (7)

C'est une aide concrète pour choisir quoi apprendre, ou quoi mettre en avant dès qu'une compétence passe
de « je ne connais pas » à « notion ».

---

## 9. Sécurité et vie privée

| Sujet | Mesure |
|---|---|
| **Coordonnées personnelles** | Jamais envoyées à l'IA : marqueurs `{{NOM}}`, `{{EMAIL}}`… remplacés localement à la mise en page et au remplissage |
| **Mots de passe** | Jamais stockés par JobRadar : connexion manuelle dans la fenêtre, session conservée par le navigateur dédié |
| **Profil de navigateur** | Dossier `data/navigateur/` exclu de git, à ne pas partager (il contient des sessions ouvertes) |
| **Archives de candidatures** | Dossier `candidatures/` exclu de git : il contient CV, lettres et réponses personnelles. À sauvegarder, mais pas à publier. |
| **Contenu des offres et des pages** | Traité comme de la donnée : IA sans outils, sorties contraintes par schéma, contrôles anti-invention |
| **Actions irréversibles** | L'envoi automatique n'a lieu qu'en mode assisté **choisi par l'utilisateur**, après les garde-fous de la section 6. Jamais de création de compte ni de mot de passe saisi par JobRadar. Consentements juridiques cochés seulement avec une autorisation explicite donnée une fois. |
| **Rythme** | File d'attente traitée une candidature à la fois, avec des pauses à rythme humain ; aucune candidature en double pour la même offre |
| **Traçabilité** | Chaque candidature conserve exactement ce qui a été envoyé |

---

## 10. Risques et parades

| Risque | Gravité | Parade |
|---|---|---|
| L'IA présente une compétence non maîtrisée | 🔴 | Composition par identifiants, contrôle automatique, niveaux explicites, validation humaine |
| Mauvaise réponse saisie puis envoyée automatiquement | 🔴 | Seuil de confiance par champ obligatoire, réponses types validées par l'utilisateur, auto-vérification avant envoi, sollicitation au moindre doute, option « montrer les réponses de l'IA avant envoi », preuve archivée pour pouvoir corriger auprès du recruteur |
| Candidature envoyée en double | 🟠 | Vérification par offre et par entreprise avant envoi ; la file d'attente refuse les doublons |
| Blocage ou bannissement d'un compte | 🔴 | Mode assisté désactivé sur LinkedIn et Indeed, navigateur visible plutôt que headless, une candidature à la fois, rythme humain |
| Mise en page DOCX abîmée | 🟠 | Cartographie validée une fois, aperçu obligatoire, repli sur un modèle JobRadar |
| Reproduction d'un PDF Canva imparfaite | 🟠 | Présentée comme « modèle inspiré », ajustable ; modèles JobRadar recommandés |
| Formulaires qui changent (mise à jour d'un ATS) | 🟠 | Adaptateurs testés sur des pages enregistrées ; repli automatique sur le remplissage générique, puis sur le panneau d'aide |
| Lettre perçue comme « générée » | 🟠 | Basée sur la lettre et le style de l'utilisateur, faits concrets, formulations validées réutilisées |
| Quota IA | 🟡 | Tout est **à la demande**, jamais en lot ; formulations validées réutilisées ; environ 3 à 6 appels par candidature |
| Différences entre systèmes | 🟡 | Playwright identique sous Windows, Linux et macOS ; Chrome ou Edge déjà installés utilisés en priorité |

---

## 11. Plan de réalisation

Le plan va **des étapes les plus simples aux plus complexes**. Les améliorations de la section 13 y sont
intégrées : les plus simples au début et au milieu, les plus complexes ou sensibles à la fin. L'ordre
respecte les dépendances (par exemple, les statistiques par CV de base viennent après les CV adaptés).

Chaque étape est **livrable et utile seule**. Elle comprend ses tests automatisés, sa documentation et
une vérification sous Linux et Windows : c'est ce qui sépare un travail fini d'un prototype.

| Étape | Complexité | Contenu | Effort |
|---|---|---|---|
| **1. Gains rapides et qualité du dépôt** | 🟢 Simple | Qualité du dépôt (tests automatiques GitHub Actions, licence, guide de contribution, modèle de rapport de bug) · date limite et fraîcheur des offres (tri « à faire en priorité », badges) · règles par entreprise (favorites, exclues, « déjà postulé ici ») · alertes immédiates pour les offres ≥ 85 · relances guidées avec brouillon rédigé par l'IA · export `.ics` des entretiens avec rappel la veille | **4,5 à 5,5 j** |
| **2. Archivage local** | 🟢 Simple | Dossiers `candidatures/` (structure, noms compatibles Windows, `LISEZMOI.md`, `INDEX.md`, `candidature.json`), capture de l'offre en trois niveaux (PDF et capture via Playwright, navigateur dédié, copie reconstituée), onglets « Offre » et « Documents », « Ouvrir le dossier », badge « Annonce retirée », réindexation, migration des candidatures déjà suivies, emplacement configurable, `.gitignore` · sauvegarde ZIP et export CSV du suivi | **3,5 à 4,5 j** |
| **3. Profil et documents** | 🟠 Moyenne | Import d'un ou plusieurs CV et lettres (PDF, DOCX, texte) avec noms et étiquettes, profil unifié avec résolution des conflits et provenance, suggestion du document de base le plus proche, dialogue d'ajustement (compétences, expériences, ajout guidé de projets), CV et lettre adaptés avec garde-fous anti-invention, contrôle ATS (simulation d'analyse, scores, correction automatique, tests des modèles), 3 modèles JobRadar en PDF et DOCX, **conservation du modèle DOCX d'origine (cartographie, remplissage, aperçu, score ATS et « version ATS » du modèle)** — remontée de l'étape 6, car la décision 6 fait du modèle du CV de base le comportement par défaut —, versions dans le dossier de candidature | **21 à 24 j** |
| **4. Entretiens et progression — ✅ terminée** | 🟠 Moyenne | Fiche « Préparer l'entretien » · simulation d'entretien avec retour de l'IA · contacts par candidature avec brouillon de prise de contact · tableau des compétences les plus demandées · statistiques de candidature (taux de réponse par source, CV de base, modèle et mode) | **7 à 8 j** |
| **5. Candidature manuelle ou assistée — ✅ terminée** | 🔴 Complexe | Bouton « Candidater » (choix des documents et du mode, réglages par défaut), panneau d'aide du mode manuel, navigateur piloté avec profil persistant, adaptateurs prioritaires Greenhouse, Lever et SmartRecruiters, puis prise en charge assistée de Workday, remplissage générique par IA avec seuils de confiance, sollicitations ciblées et notifications, réponses types, réponses de l'IA montrées avant envoi pour les 5 premières candidatures, auto-vérification et envoi automatique, file d'attente, détection de l'envoi, preuves dans le dossier de candidature | **13,5 à 16,5 j** |
| **6. Modèle personnel — ✅ terminée** | 🔴 Complexe | Reproduction approchée d'un PDF graphique (Canva, Figma…) en PDF et DOCX éditable, puis modèle LaTeX avec Tectonic exécuté hors réseau et en mode non fiable, chacun soumis au contrôle ATS ; repli Sobre ATS explicite si Tectonic est absent (le DOCX d'origine est traité dès l'étape 3) | **3,5 à 4,5 j** |
| **7. Ouverture et confort avancé** | 🔴 Complexe ou sensible | Installateur en un clic (Windows, macOS) et bouton « Mettre à jour JobRadar » · interface en anglais · brief entreprise avec recherche web autorisée pour cette seule tâche · temps de trajet depuis le domicile (après validation d'un service d'itinéraire gratuit et fiable) · mise à jour du statut depuis les e-mails, sur autorisation explicite | **9 à 12 j** |
| **Transverse** | — | Jeu de tests de référence pour les prompts (Claude Code et Codex), tests des adaptateurs sur pages enregistrées, sécurité, README | **inclus** dans chaque étape |
| **Sources complémentaires — ✅ intégré** | 🟢 Simple | La Bonne Alternance (API officielle, clé utilisateur, usage non commercial), Arbeitnow et Remote OK (flux publics avec attribution), filtrage local, dédoublonnage et panne isolée par source | **inclus avant l'étape 6** |
| **Total** | | | **≈ 62 à 74 j** |

**Jalons** :
- **Après l'étape 2** (environ 8 à 10 j) : JobRadar actuel plus fiable et plus confortable, et des
  candidatures archivées durablement.
- **Après l'étape 4** (environ 32 à 38 j) : CV et lettres adaptés, conformes ATS, et préparation des entretiens.
- **Après l'étape 5** (environ 46 à 54 j) : candidature assistée de bout en bout.
- **Après l'étape 7** : l'outil est prêt à être diffusé largement.

> 💡 Si tu veux partager JobRadar avec tes camarades **avant** la fin, l'installateur en un clic (étape 7,
> 2 à 3 j) peut être avancé sans dépendre du reste.

---

## 12. Décisions à prendre avant de commencer

1. ~~Ordre~~ **Décidé** : du plus simple au plus complexe, en 7 étapes (section 11).
2. ~~Envoi final~~ **Décidé** : bouton « Candidater » avec choix Manuel ou Assisté par IA ; en mode
   assisté, envoi automatique et sollicitation de l'utilisateur uniquement si nécessaire. Réponses
   rédigées par l'IA **montrées avant envoi pour les 5 premières candidatures assistées**, puis envoyées
   directement (réglable à tout moment).
3. ~~Sites prioritaires pour l'étape 5~~ **Décidé** : Greenhouse, Lever et SmartRecruiters en premier,
   puis Workday. LinkedIn et Indeed restent exclusivement manuels.
4. ~~Formats d'entrée majoritaires~~ **Décidé** : l'utilisateur peut choisir son format ; l'ordre de
   prise en charge est DOCX (Word) par défaut, puis PDF graphique (Canva, Figma…), puis LaTeX.
5. ~~Langue~~ **Décidé** : conserver la langue du CV ou de la lettre de base, avec le français comme
   défaut. Une version anglaise est produite seulement si l'utilisateur la demande explicitement.
6. ~~Modèles JobRadar~~ **Décidé** : « Sobre ATS », « Moderne ATS » et « Technique/Projets ». JobRadar
   conserve par défaut le modèle du CV de base — police, tailles, disposition et couleurs — et ne demande
   de choisir un modèle JobRadar que si l'utilisateur souhaite en changer ou si un repli ATS est nécessaire.
7. ~~Seuil ATS~~ **Décidé** : bloquer le statut « prêt à envoyer » sous 95 % de lisibilité. Le CV doit
   d'abord être corrigé et contrôlé de nouveau ; un simple avertissement ne permet pas de contourner ce seuil.

---

## 13. Autres pistes d'amélioration

Idées complémentaires, classées par rapport valeur / effort, et **toutes intégrées au plan** (colonne
« Étape »). Elles s'appuient sur les mêmes briques (profil, dossiers de candidature, IA locale).

| # | Idée | Ce que ça apporte | Effort | Étape | Remarques |
|---|---|---|---|---|---|
| 1 | **Relances guidées** | Rappel après X jours sans réponse (réglable, 10 jours par défaut), brouillon de relance rédigé par l'IA, envoyé par l'utilisateur | 1 j | 1 | Les relances augmentent nettement le taux de réponse ; s'appuie sur le suivi existant |
| 2 | **Alertes pour les offres très pertinentes** | Notification immédiate (bureau, dans l'application et par e-mail vers l'adresse de l'utilisateur) pour une offre ≥ 85 avec ses trois points forts, à chaque actualisation (quotidienne automatique ou manuelle) | 1 j | 1 | Postuler dans les premiers jours d'une publication compte beaucoup |
| 3 | **Date limite et fraîcheur** | Extraction de la date limite de candidature, tri « à faire en priorité », badge « publiée il y a 2 j » / « bientôt close » | 0,5 à 1 j | 1 | L'IA extrait déjà les dates de début ; même mécanisme |
| 4 | **Règles par entreprise** | Liste d'entreprises favorites ou exclues ; alerte « tu as déjà postulé chez cette entreprise il y a 3 semaines » | 0,5 à 1 j | 1 | Évite les doublons de candidature par entreprise, pas seulement par offre |
| 5 | **Statistiques de candidature** | Taux de réponse par source, par CV de base, par modèle et par mode (manuel ou assisté) ; délai moyen de réponse | 1,5 j | 4 | Permet de voir quel CV de base obtient le plus d'entretiens et d'en tirer les leçons |
| 6 | **Mise à jour du statut depuis les e-mails** | Lecture locale de la boîte mail (IMAP, ou Gmail et Outlook en option) pour repérer « convocation », « refus », « accusé de réception » et proposer le changement de statut | 3 à 4 j | 7 | Fort gain de confort ; **sur autorisation explicite**, analyse limitée aux e-mails des entreprises suivies, rien n'est stocké hors du dossier de candidature |
| 7 | **Entretiens dans l'agenda** | Export `.ics` d'un entretien, rappel la veille avec la fiche de préparation | 0,5 j | 1 | Simple ; la fiche de préparation s'y ajoute à l'étape 4 |
| 8 | **Simulation d'entretien** | Questions posées une par une dans JobRadar, retour de l'IA sur chaque réponse (clarté, structure STAR, lien avec l'offre) | 2 j | 4 | S'appuie sur la fiche « Préparer l'entretien » |
| 9 | **Brief entreprise** | Fiche de l'entreprise avant l'entretien (activité, actualités récentes, culture) | 1 à 1,5 j | 7 | Nécessite d'autoriser la recherche web pour cette seule tâche (Claude Code et Codex le permettent) ; sources citées |
| 10 | **Contacts par candidature** | Recruteur, personne rencontrée sur un salon, ancien de l'école ; brouillon de message de prise de contact | 1 j | 4 | Saisie manuelle, aucune collecte automatique sur LinkedIn |
| 11 | **Temps de trajet** | Durée en transports depuis le domicile affichée sur chaque offre, et filtre « moins de 45 min » | 1,5 à 2 j | 7 | Pertinent en Île-de-France ; dépend d'un service de calcul d'itinéraire gratuit et fiable, à valider |
| 12 | **Installation simplifiée et mises à jour** | Installateur en un clic (Windows et macOS), bouton « Mettre à jour JobRadar » (récupération de la dernière version du dépôt) | 2 à 3 j | 7 | Important pour partager l'outil avec des camarades peu à l'aise avec le terminal |
| 13 | **Qualité du dépôt** | Tests automatiques sur GitHub (GitHub Actions), guide de contribution, licence, modèle de rapport de bug | 1 j | 1 | Indispensable dès que d'autres personnes utilisent et modifient l'outil |
| 14 | **Sauvegarde et export** | Archive ZIP de `candidatures/` et du profil en un clic, export CSV du suivi | 0,5 j | 2 | Complète l'archivage local (section 7) |
| 15 | **Interface en anglais** | Traduction de l'interface | 1,5 j | 7 | Utile si l'outil circule au-delà de camarades francophones |

**Répartition** : 6 idées simples dès l'étape 1, la sauvegarde avec l'archivage (étape 2), 4 idées liées
aux entretiens et aux données de candidature à l'étape 4, et les 5 plus complexes ou sensibles
(installateur, anglais, brief entreprise, temps de trajet, lecture des e-mails) en dernier, à l'étape 7.
