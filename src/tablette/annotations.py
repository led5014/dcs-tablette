"""Ce qu'on écrit sur le kneeboard depuis la tablette : annotations, bloc-notes,
et pages renvoyées dans le kneeboard de DCS.

Demande d'un pilote sur le Discord (10/11/2026) : « faire des planchettes
éditables depuis l'application tout en étant en jeu ».

- **Annotations** : des traits (stylo, surligneur) posés sur une page, en
  coordonnées relatives à la page (0..1), donc justes à toute taille et à
  tout zoom. Gardées sur le PC, pour toutes les tablettes, une page = un
  fichier JSON. Une planche est retrouvée par son CONTENU (empreinte) : celle
  d'une mission garde ses notes d'un vol à l'autre, même jouée depuis une
  copie temporaire (tempMission.miz) ou depuis l'enregistrement d'une partie
  en ligne (.trk), qui changent de chemin à chaque fois.
- **Bloc-notes** : des pages à soi, blanches, quadrillées, lignées, ou
  l'instantané d'une page que DCS dessine lui-même (carte de la mission,
  points, fréquences), qui n'existe nulle part en fichier. Elles se
  retrouvent par leur numéro, pas par leur contenu : deux pages blanches
  sont identiques.
- **Envoyer dans DCS** : la page et ses traits assemblés en une image,
  déposée dans `Saved Games/DCS/Kneeboard/<appareil>`, le dossier que DCS
  lit au chargement du cockpit (KNEEBOARD/indicator/init.lua) : elle
  apparaît au prochain chargement de la mission ou changement de place, pas
  pendant le vol en cours.

Rien de tout cela ne touche aux fichiers de DCS lui-même : le contrôle
d'intégrité du multijoueur ne regarde pas Saved Games.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw

from .kneeboard import PREFIXE_ENVOYEE, Page, octets_de_page

OUTILS = ("stylo", "surligneur")
OPACITE_SURLIGNEUR = 0.35            # la même que la page (app.js)
TRAITS_MAX = 3000
POINTS_PAR_TRAIT_MAX = 4000
POINTS_MAX = 200_000
EPAISSEUR = (0.0005, 0.08)           # en largeur de page

# Bloc-notes : pages aux proportions du kneeboard de DCS (2:3).
FONDS = ("blanc", "quadrille", "lignes")
TAILLE_FEUILLE = (1024, 1536)
PAPIER = (250, 250, 246)
FEUILLES_MAX = 200
VIGNETTE = (200, 300)


class AnnotationInvalide(ValueError):
    pass


# --------------------------------------------------------------- empreintes

_empreintes: "OrderedDict[Tuple, str]" = OrderedDict()
_verrou = Lock()


def _signature(page: Page) -> Tuple:
    if isinstance(page, Path):
        etat = page.stat()
        return (str(page), etat.st_mtime_ns, etat.st_size)
    archive, nom = page
    etat = archive.stat()
    return (str(archive), nom, etat.st_mtime_ns, etat.st_size)


def empreinte(page: Page) -> str:
    """L'empreinte du contenu d'une page, relue seulement quand son fichier
    change. Lève OSError si la page a disparu."""
    signature = _signature(page)
    with _verrou:
        if signature in _empreintes:
            _empreintes.move_to_end(signature)
            return _empreintes[signature]
    valeur = hashlib.sha1(octets_de_page(page)).hexdigest()[:24]
    with _verrou:
        _empreintes[signature] = valeur
        while len(_empreintes) > 512:
            _empreintes.popitem(last=False)
    return valeur


# --------------------------------------------------------------- annotations

def valider(document) -> Dict:
    """Le document tel qu'il sera gardé, bornes vérifiées ; lève
    AnnotationInvalide sinon. Rien d'autre que des traits n'y entre."""
    if not isinstance(document, dict) or not isinstance(document.get("traits"), list):
        raise AnnotationInvalide("traits : une liste")
    traits = document["traits"]
    if len(traits) > TRAITS_MAX:
        raise AnnotationInvalide(f"au plus {TRAITS_MAX} traits par page")
    propres, total = [], 0
    for trait in traits:
        if not isinstance(trait, dict):
            raise AnnotationInvalide("trait illisible")
        outil = trait.get("outil")
        couleur = trait.get("couleur")
        epaisseur = trait.get("epaisseur")
        points = trait.get("points")
        if outil not in OUTILS:
            raise AnnotationInvalide("outil : stylo ou surligneur")
        if not isinstance(couleur, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", couleur):
            raise AnnotationInvalide("couleur : #rrvvbb")
        if (not isinstance(epaisseur, (int, float)) or isinstance(epaisseur, bool)
                or not EPAISSEUR[0] <= epaisseur <= EPAISSEUR[1]):
            raise AnnotationInvalide("épaisseur hors bornes")
        if not isinstance(points, list) or not 1 <= len(points) <= POINTS_PAR_TRAIT_MAX:
            raise AnnotationInvalide("points : de 1 à 4000 par trait")
        total += len(points)
        if total > POINTS_MAX:
            raise AnnotationInvalide("trop de points sur la page")
        propres_points = []
        for point in points:
            if (not isinstance(point, list) or len(point) != 2
                    or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                               for v in point)):
                raise AnnotationInvalide("point : [x, y]")
            x, y = point
            if not (-0.5 <= x <= 1.5 and -0.5 <= y <= 1.5):
                raise AnnotationInvalide("point hors de la page")
            propres_points.append([round(float(x), 4), round(float(y), 4)])
        propres.append({"outil": outil, "couleur": couleur.lower(),
                        "epaisseur": round(float(epaisseur), 5), "points": propres_points})
    return {"traits": propres}


class Carnets:
    """Ce que la tablette garde sur le PC, dans `racine`
    (%LOCALAPPDATA%/DCS-Tablette) : annotations/ et bloc-notes/."""

    def __init__(self, racine: Path):
        self.racine = racine
        self.dossier_annotations = racine / "annotations"
        self.dossier_bloc = racine / "bloc-notes"
        self._verrou = Lock()

    # ------------------------------------------------------------ annotations

    def cle(self, page: Page) -> str:
        """La clé des annotations d'une page : son numéro pour une page du
        bloc-notes, l'empreinte de son contenu sinon."""
        if isinstance(page, Path) and page.parent == self.dossier_bloc:
            return f"bloc-{page.stem}"
        return empreinte(page)

    def _fichier(self, cle: str) -> Path:
        if not re.fullmatch(r"[0-9a-z-]{1,40}", cle):
            raise AnnotationInvalide("clé de page")
        return self.dossier_annotations / f"{cle}.json"

    def lire(self, page: Page) -> Dict:
        try:
            document = json.loads(self._fichier(self.cle(page)).read_text(encoding="utf-8"))
            return valider(document)
        except (OSError, ValueError):
            return {"traits": []}

    def ecrire(self, page: Page, document) -> Dict:
        propre = valider(document)
        fichier = self._fichier(self.cle(page))
        with self._verrou:
            if not propre["traits"]:
                fichier.unlink(missing_ok=True)
                return propre
            fichier.parent.mkdir(parents=True, exist_ok=True)
            provisoire = fichier.with_suffix(".tmp")
            provisoire.write_text(json.dumps(propre, separators=(",", ":")), encoding="utf-8")
            provisoire.replace(fichier)
        return propre

    # ------------------------------------------------------------ bloc-notes

    def feuilles(self) -> List[Path]:
        """Les pages du bloc-notes, dans l'ordre où on les a ajoutées. Jamais
        vide : un bloc-notes a toujours une page où écrire."""
        pages = self._feuilles()
        if not pages:
            self.ajouter_fond("lignes")
            pages = self._feuilles()
        return pages

    def _feuilles(self) -> List[Path]:
        try:
            pages = [p for p in self.dossier_bloc.iterdir()
                     if p.is_file() and re.fullmatch(r"\d{1,6}\.(png|jpg)", p.name)]
        except OSError:
            return []
        return sorted(pages, key=lambda p: int(p.stem))

    def _suivante(self) -> Tuple[int, int]:
        pages = self._feuilles()
        if len(pages) >= FEUILLES_MAX:
            raise AnnotationInvalide(f"au plus {FEUILLES_MAX} pages dans le bloc-notes")
        return (int(pages[-1].stem) + 1 if pages else 1), len(pages)

    def ajouter_fond(self, fond: str) -> int:
        """Ajoute une page blanche, quadrillée ou lignée ; rend son rang."""
        if fond not in FONDS:
            raise AnnotationInvalide("fond : blanc, quadrille ou lignes")
        image = feuille(fond)
        with self._verrou:
            numero, rang = self._suivante()
            self.dossier_bloc.mkdir(parents=True, exist_ok=True)
            image.save(self.dossier_bloc / f"{numero:04d}.png", "PNG", optimize=True)
        return rang

    def ajouter_image(self, image: Image.Image) -> int:
        """Ajoute une page faite d'une image (l'instantané du kneeboard de
        DCS) ; rend son rang."""
        with self._verrou:
            numero, rang = self._suivante()
            self.dossier_bloc.mkdir(parents=True, exist_ok=True)
            image.convert("RGB").save(self.dossier_bloc / f"{numero:04d}.jpg", "JPEG",
                                      quality=92)
        return rang

    def retirer(self, rang: int) -> bool:
        """Retire une page du bloc-notes et ses annotations."""
        pages = self._feuilles()
        if not 0 <= rang < len(pages):
            return False
        page = pages[rang]
        with self._verrou:
            self._fichier(self.cle(page)).unlink(missing_ok=True)
            page.unlink(missing_ok=True)
        return True


def feuille(fond: str) -> Image.Image:
    """Une page vierge du bloc-notes."""
    largeur, hauteur = TAILLE_FEUILLE
    image = Image.new("RGB", TAILLE_FEUILLE, PAPIER)
    d = ImageDraw.Draw(image)
    if fond == "quadrille":
        pas = 48
        for x in range(pas, largeur, pas):
            d.line([(x, 0), (x, hauteur)], fill=(206, 219, 232), width=1)
        for y in range(pas, hauteur, pas):
            d.line([(0, y), (largeur, y)], fill=(206, 219, 232), width=1)
    elif fond == "lignes":
        for y in range(128, hauteur - 40, 56):
            d.line([(0, y), (largeur, y)], fill=(190, 206, 226), width=2)
        d.line([(96, 0), (96, hauteur)], fill=(232, 160, 160), width=2)
    return image


# --------------------------------------------------------------- rendu

def _rvb(couleur: str) -> Tuple[int, int, int]:
    return tuple(int(couleur[i:i + 2], 16) for i in (1, 3, 5))


def rendre(contenu: bytes, document: Dict) -> bytes:
    """La page et ses traits en une seule image PNG, comme la tablette les
    dessine : traits arrondis, surligneur translucide."""
    fond = Image.open(io.BytesIO(contenu)).convert("RGBA")
    largeur, hauteur = fond.size
    for trait in valider(document)["traits"]:
        epaisseur = max(1, round(trait["epaisseur"] * largeur))
        points = [(x * largeur, y * hauteur) for x, y in trait["points"]]
        marge = epaisseur
        x0 = max(0, int(min(p[0] for p in points)) - marge)
        y0 = max(0, int(min(p[1] for p in points)) - marge)
        x1 = min(largeur, int(max(p[0] for p in points)) + marge + 1)
        y1 = min(hauteur, int(max(p[1] for p in points)) + marge + 1)
        if x1 <= x0 or y1 <= y0:
            continue
        # Chaque trait sur son propre calque, à la taille du trait : un
        # surligneur ne fonce pas là où il se croise lui-même.
        calque = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        d = ImageDraw.Draw(calque)
        alpha = 255 if trait["outil"] == "stylo" else round(255 * OPACITE_SURLIGNEUR)
        couleur = (*_rvb(trait["couleur"]), alpha)
        decales = [(x - x0, y - y0) for x, y in points]
        if len(decales) > 1:
            d.line(decales, fill=couleur, width=epaisseur, joint="curve")
        r = epaisseur / 2
        for x, y in (decales[0], decales[-1]):
            d.ellipse([x - r, y - r, x + r, y + r], fill=couleur)
        fond.alpha_composite(calque, dest=(x0, y0))
    tampon = io.BytesIO()
    fond.convert("RGB").save(tampon, "PNG", optimize=True)
    return tampon.getvalue()


def vignette(contenu: bytes) -> bytes:
    """Une page réduite pour le sommaire de la tablette (JPEG)."""
    image = Image.open(io.BytesIO(contenu))
    image.draft("RGB", VIGNETTE)
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        blanc = Image.new("RGBA", image.size, (255, 255, 255, 255))
        blanc.alpha_composite(image)
        image = blanc
    image = image.convert("RGB")
    image.thumbnail(VIGNETTE)
    tampon = io.BytesIO()
    image.save(tampon, "JPEG", quality=80)
    return tampon.getvalue()


# --------------------------------------------------------------- vers DCS

def nom_envoye(titre: str) -> str:
    """Le nom du fichier déposé dans le kneeboard de DCS : préfixé, pour le
    reconnaître et ne retirer que les siens."""
    propre = re.sub(r"[^\w\s\-.()]", "", titre, flags=re.U).strip(" .")[:60].strip()
    return f"{PREFIXE_ENVOYEE}{propre or 'Page'}.png"


def envoyer(saved_games: Path, appareil: str, titre: str, png: bytes) -> Path:
    """Dépose la page dans Saved Games/DCS/Kneeboard/<appareil> ; envoyée de
    nouveau, elle remplace la précédente du même titre."""
    if not appareil or re.search(r"[\\/:*?\"<>|]", appareil) or appareil in (".", ".."):
        raise AnnotationInvalide("appareil inconnu")
    dossier = saved_games / "Kneeboard" / appareil
    dossier.mkdir(parents=True, exist_ok=True)
    fichier = dossier / nom_envoye(titre)
    provisoire = fichier.with_suffix(".tmp")
    provisoire.write_bytes(png)
    provisoire.replace(fichier)
    return fichier
