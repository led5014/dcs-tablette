"""Les pages de kneeboard que la tablette peut afficher, lues dans les fichiers.

« Kneeboard de l'avion » rassemble les images que DCS met dans le kneeboard
de l'appareil piloté, de la plus propre au vol à la plus générale :

- la mission en cours : `KNEEBOARD/IMAGES/` et `KNEEBOARD/<appareil>/IMAGES/`
  du `.miz` — ou du `.trk` en multijoueur : vu dans dcs.log, DCS charge la
  mission du serveur depuis l'enregistrement de la partie ;
- celles livrées avec le module (`<cockpit>/KNEEBOARD/pages/`, deux pour
  l'A-10C), le chemin du cockpit et le nom de l'appareil lus dans le
  `make_flyable(…)` de son entry.lua, variables comprises ;
- celles du dossier commun de DCS (`KNEEBOARD/indicator/CUSTOM/<appareil>/`,
  puis `CUSTOM/`), vide d'ordinaire mais lu par DCS ;
- les tiennes : `Saved Games/DCS/Kneeboard/<appareil>/`, puis `Kneeboard/`.

« Cartes : <carte> » : les planches livrées avec la carte de la mission
(`Mods/terrains/<carte>/Kneeboard/`, 53 aérodromes et légendes pour le
Caucase). Puis les missions du dossier Missions, à feuilleter.

Dossiers et noms suivent `Scripts/Aircrafts/_Common/Cockpit/KNEEBOARD/
indicator/init.lua` de DCS (relu le 02/12/2026 : module, puis carte, CUSTOM et
Saved Games pour l'appareil, puis les mêmes sans lui). Les pages que DCS fabrique lui-même (fréquences,
points, carte de la mission) ne sont pas des fichiers : elles arrivent par la
capture du kneeboard de DCS (video.py), en tête de liste sur la tablette.

Chaque page a un titre, tiré du nom de son fichier (« 01_VAD_UG5X_Kobuleti »
→ « VAD UG5X Kobuleti »), et une provenance : le sommaire de la tablette s'en
sert, et les favoris retrouvent une page par son nom plutôt que par son rang.

Aucun chemin ne vient de la tablette : elle désigne un carnet par
l'identifiant qu'on lui a donné et une page par son rang, et l'on ne sert que
ce qu'on a soi-même listé.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple, Union

from PIL import Image

from .langues import Texte

EXTENSIONS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
# Lues par DCS, pas par les navigateurs : converties en PNG au passage.
CONVERTIES = {".dds", ".tga", ".bmp"}
MISSIONS_MAX = 30

# Une page de mission : le fichier .miz ou .trk et le nom de l'image dedans.
Page = Union[Path, Tuple[Path, str]]


# Provenance d'une page : la tablette la nomme (« Mission », « Module »…).
MISSION, MODULE, DCS_APPAREIL, PERSO_APPAREIL, DCS_COMMUN, PERSO, CARTE = (
    "mission", "module", "dcs-appareil", "perso-appareil", "dcs", "perso", "carte")

# Les pages que la tablette dépose elle-même dans Saved Games/DCS/Kneeboard
# (annotations.envoyer) : rangées dans leur propre carnet, pas en double dans
# « Kneeboard de l'avion ».
PREFIXE_ENVOYEE = "DCS-Tablette - "


@dataclass
class Carnet:
    id: str
    titre: str
    pages: List[Page] = field(default_factory=list)
    # Une par page, dans le même ordre ; une seule pour tout le carnet sinon.
    provenances: List[str] = field(default_factory=list)

    def provenance(self, rang: int) -> str:
        if rang < len(self.provenances):
            return self.provenances[rang]
        return self.provenances[0] if self.provenances else ""

    def nom(self, rang: int) -> str:
        """Le nom d'une page dans son carnet : sa provenance et son fichier.
        Deux dossiers d'un même carnet peuvent avoir chacun un « 1.png »."""
        return f"{self.provenance(rang)}:{nom_de_page(self.pages[rang])}"


def nom_de_page(page: Page) -> str:
    return page.name if isinstance(page, Path) else page[1]


def titre_de_page(page: Page) -> str:
    """Le titre lisible d'une page, d'après son fichier : numéros de
    rangement ôtés, soulignés changés en espaces."""
    base = Path(nom_de_page(page)).stem
    if base.startswith(PREFIXE_ENVOYEE):
        base = base[len(PREFIXE_ENVOYEE):]
    titre = base
    while True:
        reste = re.sub(r"^\d+[\s_.\-]+", "", titre, count=1)
        if reste == titre or not reste:
            break
        titre = reste
    return re.sub(r"_+", " ", titre).strip() or base


def _lisible(nom: str) -> bool:
    extension = Path(nom).suffix.lower()
    return extension in EXTENSIONS or extension in CONVERTIES


def _images(dossier: Optional[Path], envoyees: bool = False) -> List[Path]:
    """Les pages d'un dossier. `envoyees` : celles que la tablette y a
    déposées (PREFIXE_ENVOYEE) au lieu des autres."""
    if dossier is None or not dossier.is_dir():
        return []
    return sorted((p for p in dossier.iterdir() if p.is_file() and _lisible(p.name)
                   and p.name.startswith(PREFIXE_ENVOYEE) == envoyees),
                  key=lambda p: p.name.lower())


def _pages_de_mission(miz: Path, appareil: str) -> List[Tuple[Path, str]]:
    prefixes = ("KNEEBOARD/IMAGES/", f"KNEEBOARD/{appareil}/IMAGES/".upper())
    try:
        with zipfile.ZipFile(miz) as archive:
            noms = archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return []
    retenus = [n for n in noms if n.upper().startswith(prefixes) and _lisible(n)]
    return [(miz, n) for n in sorted(retenus, key=str.lower)]


LECTURE_JOURNAL = 2_000_000      # octets lus à la fin de dcs.log


def mission_en_cours(saved_games: Path) -> Optional[Path]:
    """Le fichier de la mission que DCS a chargée en dernier, d'après dcs.log.

    Vu en vrai : une mission lancée depuis l'éditeur ou une campagne est
    jouée depuis une copie temporaire (AppData/Local/Temp/DCS/tempMission.miz),
    et une mission multijoueur depuis l'enregistrement de la partie
    (Tracks/Multiplayer/<mission>-<date>.trk), hors du dossier Missions :
    sans le journal, leurs pages resteraient invisibles.
    """
    journal = saved_games / "Logs" / "dcs.log"
    try:
        with open(journal, "rb") as f:
            f.seek(max(0, journal.stat().st_size - LECTURE_JOURNAL))
            fin = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    chemins = re.findall(r"loadMission (.+?\.(?:miz|trk))\s*$", fin, re.M | re.I)
    if not chemins:
        return None
    chemin = Path(chemins[-1].strip())
    return chemin if chemin.is_file() else None


@lru_cache(maxsize=8)
def _carte(mission: str, _date: float) -> Optional[str]:
    try:
        with zipfile.ZipFile(mission) as archive:
            texte = archive.read("mission").decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    m = re.search(r'\["theatre"\]\s*=\s*"([^"]+)"', texte)
    return m.group(1) if m else None


def carte_de(mission: Path) -> Optional[str]:
    """La carte de la mission (« Caucasus », « Syria »…), lue une fois par fichier."""
    try:
        return _carte(str(mission), mission.stat().st_mtime)
    except OSError:
        return None


def _sans_commentaires(lua: str) -> str:
    lua = re.sub(r"--\[(=*)\[.*?\]\1\]", "", lua, flags=re.S)
    return re.sub(r"--[^\n]*", "", lua)


def cockpits(entree: str) -> List[Tuple[str, Optional[str]]]:
    """(appareil, chemin du cockpit relatif au module) de chaque
    make_flyable(…) d'un entry.lua. Le nom peut être une chaîne ou une
    variable locale (`local flyable_ID = "AH-64D_BLK_II"` : l'Apache, le
    MiG-29) ; le chemin, `current_mod_path..'/Cockpit/Scripts/'` le plus
    souvent, None quand il n'est pas écrit ainsi."""
    lua = _sans_commentaires(entree)
    variables = {nom: valeur for nom, _, valeur in
                 re.findall(r"\blocal\s+(\w+)\s*=\s*(['\"])([^'\"\n]*)\2", lua)}
    trouves = []
    for m in re.finditer(r"\bmake_flyable\(\s*(?:(['\"])([^'\"]+)\1|(\w+))\s*,\s*([^,)]*)", lua):
        appareil = m.group(2) or variables.get(m.group(3))
        if not appareil:
            continue
        chemin = re.fullmatch(r"\s*current_mod_path\s*\.\.\s*(['\"])([^'\"]*)\1\s*", m.group(4))
        trouves.append((appareil, chemin.group(2).strip("/\\") if chemin else None))
    return trouves


@lru_cache(maxsize=4)
def _modules(dcs: str) -> Dict[str, Path]:
    """Appareil → dossier des scripts de son cockpit, d'après les
    make_flyable(…) des entry.lua : le dossier ne porte pas le nom de
    l'appareil (FA-18C pour FA-18C_hornet)."""
    modules = {}
    for entree in sorted((Path(dcs) / "Mods" / "aircraft").glob("*/entry.lua")):
        try:
            texte = entree.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for appareil, chemin in cockpits(texte):
            modules.setdefault(appareil, entree.parent / (chemin or "Cockpit/Scripts"))
    return modules


def appareils_installes(dcs: Path) -> List[str]:
    """Les noms DCS des appareils dont un module est installé."""
    return sorted(_modules(str(dcs)))


def dossier_commun(dcs: Path) -> Path:
    """Le dossier de pages que DCS ajoute à tous les kneeboards (CUSTOM)."""
    return (dcs / "Scripts" / "Aircrafts" / "_Common" / "Cockpit" / "KNEEBOARD"
            / "indicator" / "CUSTOM")


@lru_cache(maxsize=4)
def _cartes(dcs: str) -> Dict[str, Path]:
    """Carte → dossier de ses planches, d'après le `local self_ID = "…"` des
    entry.lua des cartes : l'identifiant n'est pas toujours le nom du dossier
    (SinaiMap pour Sinai, MarianaIslandsWWII pour MarianasWWII)."""
    cartes = {}
    for entree in sorted((Path(dcs) / "Mods" / "terrains").glob("*/entry.lua")):
        try:
            texte = entree.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        planches = next((d for d in entree.parent.iterdir()
                         if d.is_dir() and d.name.lower() == "kneeboard"), None)
        for identifiant in re.findall(r'\bself_ID\s*=\s*"([^"]+)"', texte):
            if planches is not None:
                cartes.setdefault(identifiant, planches)
    return cartes


def lister_carnets(saved_games: Path, appareil: str,
                   dcs: Optional[Path] = None) -> List[Carnet]:
    """Les carnets de l'appareil piloté. `dcs` : dossier d'installation de DCS
    (pages du module et de la carte), inconnu tant qu'il n'a pas tourné."""
    carnets = []
    en_cours = mission_en_cours(saved_games)
    scripts = _modules(str(dcs)).get(appareil) if dcs else None
    commun = dossier_commun(dcs) if dcs else None
    racine = saved_games / "Kneeboard"
    sources = [
        (MISSION, _pages_de_mission(en_cours, appareil) if en_cours else []),
        (MODULE, _images(scripts / "KNEEBOARD" / "pages" if scripts else None)),
        (DCS_APPAREIL, _images(commun / appareil if commun else None)),
        (PERSO_APPAREIL, _images(racine / appareil)),
        (DCS_COMMUN, _images(commun)),
        (PERSO, _images(racine)),
    ]
    avion = [(source, page) for source, pages in sources for page in pages]
    if avion:
        carnets.append(Carnet("avion", Texte("Kneeboard de l'avion"),
                              [p for _, p in avion], [s for s, _ in avion]))

    # Les planches de la carte de la mission d'abord, puis celles de toutes
    # les cartes installées (demande d'un pilote, 10/11/2026 : « accéder aux
    # planchettes des airports depuis la tablette », même sans mission).
    carte = carte_de(en_cours) if en_cours else None
    toutes = _cartes(str(dcs)) if dcs else {}
    for nom in ([carte] if carte in toutes else []) + sorted(c for c in toutes if c != carte):
        planches = toutes[nom]
        pages = _images(planches / appareil) + _images(planches)
        if pages:
            carnets.append(Carnet(f"carte:{nom}", Texte("Cartes : {carte}", carte=nom),
                                  list(pages), [CARTE]))

    dossier_missions = saved_games / "Missions"
    if dossier_missions.is_dir():
        missions = sorted(dossier_missions.glob("*.miz"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
        for miz in missions[:MISSIONS_MAX]:
            if en_cours is not None and miz == en_cours:
                continue                # déjà en tête du kneeboard de l'avion
            pages = _pages_de_mission(miz, appareil)
            if pages:
                carnets.append(Carnet(f"miz:{miz.name}", miz.stem, list(pages), [MISSION]))
    return carnets


def pages_envoyees(saved_games: Path, appareil: str) -> List[Path]:
    """Les pages que la tablette a déposées dans le kneeboard de DCS pour cet
    appareil (annotations.envoyer)."""
    return _images(saved_games / "Kneeboard" / appareil, envoyees=True)


def dossiers_mal_nommes(saved_games: Path, appareil: str,
                        connus: Iterable[str]) -> List[str]:
    """Les sous-dossiers de Saved Games/DCS/Kneeboard qui ressemblent à
    l'appareil sans porter son nom exact : DCS ne lit que
    `Kneeboard/<nom DCS de l'appareil>` (FA-18C_hornet, pas F-18 ni FA-18C).
    `connus` : les noms DCS de tous les appareils, dont les dossiers sont
    justes, même pour un autre avion."""
    racine = saved_games / "Kneeboard"
    try:
        dossiers = [d.name for d in racine.iterdir() if d.is_dir()]
    except OSError:
        return []
    connus = {c.lower() for c in connus} | {appareil.lower()}

    def cle(nom: str) -> str:
        return re.sub(r"[^a-z0-9]", "", nom.lower())

    def type_(nom: str) -> str:
        """Première lettre et numéro du type : « f18 » pour FA-18C_hornet comme
        pour F-18, « a64 » pour AH-64D_BLK_II."""
        m = re.search(r"\d+", nom)
        return cle(nom)[:1] + m.group(0) if m else ""

    voulu = cle(appareil)
    trouves = []
    for nom in sorted(dossiers, key=str.lower):
        if nom.lower() in connus:
            continue
        c = cle(nom)
        if (type_(nom) and type_(nom) == type_(appareil)) or (len(c) >= 4 and c in voulu):
            trouves.append(nom)
    return trouves


def trouver(carnets: List[Carnet], carnet_id: str) -> Optional[Carnet]:
    return next((c for c in carnets if c.id == carnet_id), None)


def octets_de_page(page: Page) -> bytes:
    """Le fichier de la page tel quel. Lève OSError s'il a disparu."""
    if isinstance(page, Path):
        return page.read_bytes()
    miz, nom = page
    try:
        with zipfile.ZipFile(miz) as archive:
            return archive.read(nom)
    except (KeyError, zipfile.BadZipFile) as e:
        raise OSError(str(e)) from e


def lire_page(page: Page) -> Tuple[bytes, str]:
    """Contenu et type MIME d'une page. Lève OSError si elle a disparu ou ne
    se lit pas."""
    nom, donnees = nom_de_page(page), octets_de_page(page)
    extension = Path(nom).suffix.lower()
    if extension in EXTENSIONS:
        return donnees, EXTENSIONS[extension]
    try:
        image = Image.open(io.BytesIO(donnees))
        tampon = io.BytesIO()
        image.convert("RGBA" if "A" in image.getbands() else "RGB").save(tampon, "PNG")
    except (OSError, ValueError) as e:
        raise OSError(f"{nom} illisible : {e}") from e
    return tampon.getvalue(), "image/png"
