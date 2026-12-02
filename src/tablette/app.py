"""API FastAPI de la tablette + service de sa page.

Tout passe par le profil de l'appareil piloté (appareils/) : il est choisi
d'après le nom que DCS annonce, et le dernier connu reste actif quand DCS se
tait — la page ne se vide pas entre deux missions.

Chaque tablette a sa langue (langues.py) : celle choisie sur sa page
(cookie), sinon celle de son navigateur. Ce que le serveur lui dit —
libellés, erreurs, diagnostic — part dans cette langue-là.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import socket
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

from fastapi import Body, Cookie, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from PIL import Image

from . import VERSION, annotations, appareils, ded, filtres, instruments, langues, planche
from .appareils import ROGNAGE, Profil, f16c
from .config import PAGE_ECRANS, Config
from .dcs import PontDCS
from .kneeboard import (Carnet, appareils_installes, dossiers_mal_nommes, lire_page,
                        lister_carnets, pages_envoyees, titre_de_page, trouver)
from .langues import Texte, dans, raison
from .miroir import AffichageKneeboard
from .video import KNEEBOARD, PasDImage, Video

WEB_DIR = Path(__file__).resolve().parent / "web"

# Chaque appui est écrit dans la fenêtre du serveur : c'est le seul endroit,
# côté PC, où l'on voit que la tablette a bien parlé.
journal = logging.getLogger("tablette")

# Même raison que pour DCS Debrief : servie en local, la page n'a rien à
# gagner au cache, et un app.js périmé face à un index.html à jour casse.
_SANS_CACHE = {"Cache-Control": "no-cache, must-revalidate"}

PAGE_SUIVANTE, PAGE_PRECEDENTE = 3001, 3002     # communes à tous les kneeboards
# Carnets de la tablette elle-même, à côté de ceux de DCS (kneeboard.py).
BLOC, ENVOYEES = "bloc", "envoyees"

# Cookie de la page : l'appareil choisi à la main dans son menu (absent :
# automatique). Un cookie plutôt qu'un réglage du serveur : chaque tablette ou
# téléphone garde le sien, et deux appareils ouverts ne se le disputent pas.
CHOIX = "tablette_appareil"

# La page Écrans déplace des écrans de Windows et écrit les réglages de DCS :
# seulement depuis le PC lui-même. « testclient » : le client des tests.
LOCAUX = {"127.0.0.1", "::1", "testclient"}


def langue_de(requete: Request) -> str:
    """La langue de la tablette qui demande."""
    return langues.de_la_tablette(requete.cookies.get(langues.COOKIE),
                                  requete.headers.get("accept-language"))


def refus(code: int, texte: Texte, langue: str) -> HTTPException:
    """Un refus, dit dans la langue de la tablette : la page le montre tel quel."""
    return HTTPException(status_code=code, detail=texte.dans(langue))


def hote_permis(hote: str) -> bool:
    """La tablette ouvre la page par l'adresse IP du PC (ou son nom). Un site
    piégé qui ferait pointer SON nom vers le PC (« DNS rebinding ») pour
    appuyer sur les boutons ou déplacer les écrans arrive avec ce nom-là dans
    l'en-tête Host : refusé."""
    nom = hote[1:hote.find("]")] if hote.startswith("[") else hote.rsplit(":", 1)[0]
    try:
        ipaddress.ip_address(nom)
        return True
    except ValueError:
        pc = socket.gethostname().lower()
        return nom.lower() in ("localhost", pc, f"{pc}.local")


def vu_par_la_tablette(description: Dict) -> Dict:
    """Les repères des libellés, en fraction de l'image que la tablette
    montre : celle de DCS rognée sur chaque bord du `rognage` de l'écran
    (video.py)."""
    for ecran in description["ecrans"]:
        r = ecran.get("rognage", ROGNAGE)
        for cle in ("reperes_x", "reperes_y"):
            if ecran.get(cle):
                ecran[cle] = [round((f - r) / (1 - 2 * r), 4) for f in ecran[cle]]
    return description


def create_app(cfg: Optional[Config] = None, pont: Optional[PontDCS] = None,
               video: Optional[Video] = None,
               affichage: Optional[AffichageKneeboard] = None,
               dossier_dcs: Optional[Callable[[], Optional[Path]]] = None,
               diagnostic=None, controle_hote: bool = False,
               table_ded: Optional[ded.TableDED] = None,
               ecrans: Optional[Callable[[], list]] = None,
               reglage=None, calage=None) -> FastAPI:
    """`affichage` : partagé avec le miroir du kneeboard sur le PC.
    `dossier_dcs` : où DCS est installé (pages des modules et des cartes).
    `diagnostic` : la console de diagnostic (diagnostic.py), lancée à côté.
    `controle_hote` : refuser les noms d'hôte inconnus (voir `hote_permis`) ;
    le serveur le met, les tests parlent à « testserver ».
    `table_ded` : la table du DED du F-16, téléchargée au premier besoin.
    `ecrans` : les écrans de Windows (ecran_virtuel.lister), pour l'aperçu
    de leur disposition.
    `reglage` : la page Écrans du PC (reglage_ecrans.ReglageEcrans) ;
    `calage` : ses cadres sur les vrais écrans (calage.Calage). Créés à la
    première demande."""
    cfg = cfg or Config()
    pont = pont or PontDCS(cfg.port_ordres, cfg.port_etat)
    video = video or Video(cfg.saved_games, appareil=pont.dernier_appareil)
    affichage = affichage or AffichageKneeboard()
    table_ded = table_ded or ded.TableDED()
    papiers = annotations.Carnets(cfg.dossier_donnees())
    if dossier_dcs is None:
        # Windows seulement : chargé à la demande. Le dernier vu, même DCS fermé.
        from .capture import dossier_dcs_retenu as dossier_dcs
    if ecrans is None:
        from .ecran_virtuel import lister as ecrans     # Windows seulement, lui aussi
    app = FastAPI(title="DCS Tablette")

    if controle_hote:
        @app.middleware("http")
        async def filtrer_hote(requete: Request, suite):
            if not hote_permis(requete.headers.get("host", "")):
                return PlainTextResponse(
                    Texte("Hôte refusé : ouvrir la page par l'adresse IP du PC.").dans(
                        langue_de(requete)), status_code=400)
            return await suite(requete)
    memoire = {"profil": appareils.PAR_DEFAUT, "nom": appareils.PAR_DEFAUT.noms_dcs[0],
               "dcs": None, "options": (None, "")}

    def options_dcs() -> str:
        """Config/options.lua, relu seulement quand DCS l'a réécrit : les
        unités de certains cockpits y sont réglées (Profil.imperial)."""
        chemin = cfg.saved_games / "Config" / "options.lua"
        try:
            date = chemin.stat().st_mtime
            if memoire["options"][0] != date:
                memoire["options"] = (date, chemin.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            memoire["options"] = (None, "")
        return memoire["options"][1]

    def instruments_actifs(choix: Optional[str]) -> instruments.Instruments:
        return actif(choix)[0].instruments_selon(options_dcs())

    def dcs() -> Optional[Path]:
        """Dossier de DCS, d'après le jeu qui tourne ; le dernier connu sinon."""
        memoire["dcs"] = dossier_dcs() or memoire["dcs"]
        return memoire["dcs"]

    def actif(choix: Optional[str] = None) -> Tuple[Profil, str]:
        """Profil de l'appareil annoncé ; le dernier connu si DCS se tait.
        `choix` : celui que la tablette a choisi à la main, qui l'emporte —
        pour préparer la page avant même de lancer la mission."""
        dcs = pont.etat()
        if dcs["connecte"] and dcs["appareil"]:
            memoire["profil"] = appareils.profil_pour(dcs["appareil"])
            memoire["nom"] = dcs["appareil"]
        force = appareils.choix_manuel(choix)
        if force is not None:
            return force
        return memoire["profil"], memoire["nom"]

    def pilote_ailleurs(profil: Profil) -> Optional[str]:
        """L'appareil que DCS pilote, quand ce n'est pas `profil` ; None sinon.
        Un `Texte` quand son libellé a des mots à traduire (« Appareil FC3 »)."""
        dcs = pont.etat()
        if dcs["connecte"] and dcs["appareil"]:
            reel = appareils.profil_pour(dcs["appareil"])
            if reel.id != profil.id:
                return reel.libelle if reel is not appareils.GENERIQUE else dcs["appareil"]
        return None

    def garde_fou(profil: Profil, langue: str) -> None:
        """Rien ne part vers DCS pour un appareil choisi à la main qui n'est pas
        celui qu'il pilote : le même numéro y désigne autre chose (l'OSB 1 du
        MFD droit du F-16 est l'A/P de l'UFC du Hornet), et la liste blanche du
        script Lua, qui suit l'appareil piloté, le laisserait passer."""
        ailleurs = pilote_ailleurs(profil)
        if ailleurs:
            raise refus(409, Texte("Tablette réglée sur {choisi}, DCS pilote {pilote} : "
                                   "boutons coupés", choisi=profil.libelle, pilote=ailleurs),
                        langue)

    def avec_panneau(nom: str, choix: Optional[str], langue: str) -> Profil:
        profil, _ = actif(choix)
        if nom not in profil.panneaux:
            raise refus(404, Texte("pas de {panneau} sur {appareil}", panneau=nom,
                                   appareil=profil.libelle), langue)
        return profil

    @app.get("/api/etat")
    def etat(requete: Request, kneeboard: Optional[str] = None,
             choix: Optional[str] = Cookie(None, alias=CHOIX),
             langue: str = Depends(langue_de)) -> Dict:
        """État de DCS et profil actif. `kneeboard` (pc ou tablette) : où la
        tablette veut le kneeboard de DCS ; elle le redit à chaque appel. Sur
        la tablette, on dit en plus s'il est ouvert dans DCS, pour qu'elle
        bascule dessus d'elle-même. `choisi` : profil pris dans le menu de la
        tablette ; `ailleurs` : l'appareil que DCS pilote s'il diffère."""
        if kneeboard:
            affichage.choisir(kneeboard)
        if diagnostic is not None and requete.client:
            diagnostic.tablette_vue(requete.client.host)
        profil, nom = actif(choix)
        dcs_etat = pont.etat()
        sur = affichage.effectif()
        ouvert = (video.kneeboard_ouvert()
                  if sur == AffichageKneeboard.TABLETTE and dcs_etat["connecte"] else None)
        return {"version": VERSION, "langue": langue,
                "dcs": dcs_etat, "profil": profil.id, "libelle": dans(profil.libelle, langue),
                "appareil": nom, "choisi": appareils.choix_manuel(choix) is not None,
                "ailleurs": dans(pilote_ailleurs(profil), langue),
                "kneeboard": {"sur": sur, "ouvert": ouvert},
                "problemes": diagnostic.etat()["problemes"] if diagnostic else 0}

    @app.get("/api/diagnostic")
    def lire_diagnostic(langue: str = Depends(langue_de)) -> Dict:
        """Le dernier résultat de la console de diagnostic, sans revérifier,
        dans la langue de la tablette."""
        if diagnostic is None:
            return {"heure": "", "points": [], "problemes": 0, "journal": []}
        return dans(diagnostic.etat(), langue)

    @app.post("/api/diagnostic")
    def verifier_diagnostic(corps: Dict = Body(...),
                            langue: str = Depends(langue_de)) -> Dict:
        """Bouton « Vérifier » : tout revérifier maintenant, et réessayer ce
        qu'on avait renoncé à réparer tout seul. Corps JSON exigé : une page
        d'un autre site ne peut pas en envoyer sans que le navigateur le
        bloque, alors qu'un POST vide passerait — et ceci déplace des écrans."""
        if diagnostic is None:
            return lire_diagnostic(langue)
        diagnostic.verifier(forcer=True)
        return dans(diagnostic.etat(), langue)

    @app.post("/api/diagnostic/ignorer")
    def ignorer_diagnostic(corps: Dict = Body(...), langue: str = Depends(langue_de)) -> Dict:
        """« Ne plus le signaler » : seul le réseau en Public s'acquitte ainsi
        (la tablette s'y connecte peut-être très bien : pare-feu autorisé)."""
        if corps.get("point") != "reseau":
            raise refus(422, Texte("seul le réseau du PC s'acquitte"), langue)
        if diagnostic is None:
            return lire_diagnostic(langue)
        diagnostic.ignorer_reseau()
        diagnostic.verifier()
        return dans(diagnostic.etat(), langue)

    @app.get("/api/disposition")
    def disposition_ecrans(choix: Optional[str] = Cookie(None, alias=CHOIX),
                           langue: str = Depends(langue_de)) -> Dict:
        """Le schéma du diagnostic : écrans de Windows, fenêtre de DCS, zones
        exportées et kneeboard, à l'échelle, ce qui pose problème marqué
        (apercu.py). Les zones de l'appareil piloté, ou choisi sur la
        tablette ; sans l'un ni l'autre, celles de tout appareil. Lu,
        jamais modifié."""
        from . import apercu
        profil, nom = actif(choix)
        connu = (appareils.choix_manuel(choix) is not None
                 or pont.dernier_appareil() is not None)
        libelles = {}
        for e in profil.ecrans if connu else ():
            libelles.setdefault(e.viewport, e.libelle)
        try:
            liste = ecrans()
        except (OSError, AttributeError):        # Windows muet : « principal introuvable »
            liste = []
        resultat = apercu.apercu(liste, cfg.saved_games, nom if connu else None, libelles)
        resultat["appareil"] = (Texte("tous les appareils") if not connu
                                else nom if profil is appareils.GENERIQUE else profil.libelle)
        return dans(resultat, langue)

    # ------------------------------------------------------------ page Écrans du PC

    outils = {"reglage": reglage, "calage": calage}

    def sur_le_pc(requete: Request, langue: str = Depends(langue_de)) -> str:
        """La page Écrans et son API, depuis le PC seulement : une tablette
        du Wi-Fi ne déplace pas les écrans de Windows."""
        if not requete.client or requete.client.host not in LOCAUX:
            raise refus(403, Texte("Page réservée au PC où tourne DCS Tablette : l'ouvrir sur "
                                   "lui, à l'adresse {adresse}.", adresse=PAGE_ECRANS), langue)
        return langue

    def le_reglage():
        if outils["reglage"] is None:
            from .reglage_ecrans import ReglageEcrans
            outils["reglage"] = ReglageEcrans(cfg.saved_games)
        return outils["reglage"]

    def le_calage():
        if outils["calage"] is None:
            from .calage import Calage
            outils["calage"] = Calage()
        return outils["calage"]

    def reglage_sur(action: Callable[[], Dict], langue: str) -> Dict:
        """Une action de la page : son résultat, ou son refus dit en clair."""
        from .reglage_ecrans import Refus
        try:
            return dans(action(), langue)
        except Refus as e:
            raise refus(409, e.args[0] if isinstance(e.args[0], Texte)
                        else Texte("{erreur}", erreur=e.args[0]), langue)

    @app.get("/ecrans")
    def page_ecrans(langue: str = Depends(sur_le_pc)):
        return FileResponse(WEB_DIR / "ecrans.html", headers=_SANS_CACHE)

    @app.get("/ecrans.js")
    def ecrans_js(langue: str = Depends(sur_le_pc)):
        return FileResponse(WEB_DIR / "ecrans.js", media_type="application/javascript",
                            headers=_SANS_CACHE)

    @app.get("/api/ecrans")
    def etat_ecrans(langue: str = Depends(sur_le_pc)) -> Dict:
        """Les écrans, la fenêtre de DCS, les zones, le mode : tout relu."""
        return reglage_sur(lambda: le_reglage().etat(langue), langue)

    @app.post("/api/ecrans/apercu")
    def apercu_ecrans(corps: Dict = Body(...), langue: str = Depends(sur_le_pc)) -> Dict:
        """Ce que l'enregistrement changerait, et le schéma proposé : rien
        n'est modifié."""
        return reglage_sur(lambda: le_reglage().apercu(corps), langue)

    @app.post("/api/ecrans/enregistrer")
    def enregistrer_ecrans(corps: Dict = Body(...), langue: str = Depends(sur_le_pc)) -> Dict:
        return reglage_sur(lambda: le_reglage().appliquer(corps), langue)

    @app.post("/api/ecrans/garder")
    def garder_ecrans(corps: Dict = Body(...), langue: str = Depends(sur_le_pc)) -> Dict:
        """Confirmation des écrans posés ; `revenir` : les remettre tout de suite."""
        def faire():
            if corps.get("revenir"):
                erreur = le_reglage().annuler()
                return {"lignes": [erreur or Texte("Écrans remis comme avant.")]}
            le_reglage().garder()
            return {"lignes": [Texte("Écrans gardés.")]}
        return reglage_sur(faire, langue)

    @app.post("/api/ecrans/virtuels")
    def virtuels_ecrans(corps: Dict = Body(...), langue: str = Depends(sur_le_pc)) -> Dict:
        return reglage_sur(lambda: {"lignes": le_reglage().nombre_virtuels(
            corps.get("nombre"))}, langue)

    @app.post("/api/ecrans/automatique")
    def automatique_ecrans(corps: Dict = Body(...), langue: str = Depends(sur_le_pc)) -> Dict:
        resultat = reglage_sur(lambda: {"lignes": le_reglage().automatique()}, langue)
        if diagnostic is not None:
            diagnostic.relancer()
        return resultat

    @app.post("/api/ecrans/montrer")
    def montrer_ecrans(corps: Dict = Body(...), langue: str = Depends(sur_le_pc)) -> Dict:
        """Les zones sur les vrais écrans (calage.py), ou plus rien."""
        cadres = corps.get("cadres") or []
        if not cadres:
            if outils["calage"] is not None:
                outils["calage"].cacher()
            return {"montres": 0}
        return {"montres": le_calage().montrer(cadres)}

    @app.get("/api/profils")
    def profils(langue: str = Depends(langue_de)) -> List[Dict]:
        """Les appareils du menu de la tablette, par ordre alphabétique. Un
        profil commun à plusieurs appareils (FC3, Mirage F1, A-10C…) donne
        aussi chacun d'eux, sous son nom DCS : `variantes`."""
        liste = [{"id": p.id, "libelle": dans(p.libelle, langue),
                  "variantes": [{"id": f"{p.id}:{nom}", "libelle": nom} for nom in p.noms_dcs]
                  if len(p.noms_dcs) > 1 else []}
                 for p in appareils.PROFILS]
        return sorted(liste, key=lambda p: p["libelle"].casefold())

    @app.get("/api/profil")
    def description_profil(choix: Optional[str] = Cookie(None, alias=CHOIX),
                           langue: str = Depends(langue_de)) -> Dict:
        return vu_par_la_tablette(actif(choix)[0].description(langue))

    @app.post("/api/bouton")
    def bouton(corps: Optional[Dict] = None,
               choix: Optional[str] = Cookie(None, alias=CHOIX),
               langue: str = Depends(langue_de)) -> Dict:
        """Un appui ou un relâchement sur le cadre d'un écran. La page envoie
        les deux : le bouton reste enfoncé dans le cockpit tant que le doigt
        est posé. `siege` choisit l'appareil des modules à deux places."""
        corps = corps or {}
        profil, _ = actif(choix)
        ecran = profil.ecran(str(corps.get("ecran")))
        if ecran is None:
            raise refus(404, Texte("écran inconnu"), langue)
        bouton_ = ecran.bouton(str(corps.get("bouton")))
        appareil = ecran.appareil(str(corps.get("siege") or ""))
        if bouton_ is None or appareil is None:
            raise refus(422, Texte("bouton inconnu sur cet écran"), langue)
        garde_fou(profil, langue)
        enfonce = bool(corps.get("enfonce"))
        if bouton_.bascule is not None:
            # Interrupteur : l'appui le pose sur l'autre position, lue dans le
            # cockpit ; le relâchement ne fait rien.
            if not enfonce:
                return {"envoye": True}
            position = pont.arguments().get(bouton_.bascule)
            if position is None:
                raise refus(409, Texte("position inconnue : DCS ne l'a pas encore envoyée"),
                            langue)
            vers = 0 if position >= 0.5 else 1
            envoye = pont.poser(appareil, bouton_.commande, vers)
            action = Texte("basculé ({position})", position=vers)
        else:
            envoye = pont.appuyer(appareil, bouton_.commande, enfonce)
            action = Texte("enfoncé") if enfonce else Texte("relâché")
        if not envoye:
            suite = " — " + Texte("envoi impossible")
        elif not pont.etat()["connecte"]:
            suite = " — " + Texte("DCS ne répond pas, ordre perdu")
        else:
            suite = ""
        journal.info("%s %s %s%s", ecran.libelle, bouton_.id, action, suite)
        return {"envoye": envoye}

    @app.get("/api/video/{ecran_id}")
    def image_ecran(ecran_id: str, lum: int = 0, contraste: int = 0, nettete: int = 0,
                    definition: int = filtres.DEFINITION_NORMALE, filtre: str = "",
                    choix: Optional[str] = Cookie(None, alias=CHOIX),
                    langue: str = Depends(langue_de)) -> Response:
        """Dernière image de l'écran. La page en redemande une dès qu'elle a
        affiché la précédente : le débit suit ce que l'iPad absorbe, sans
        file d'images en retard. Les autres paramètres : réglages de la
        tablette pour cet écran (filtres.py), bornés. L'en-tête
        X-Taille-Source donne la taille de l'image que DCS dessine."""
        try:
            reglages = filtres.reglages(lum, contraste, nettete, definition, filtre)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        if ecran_id == "kneeboard":
            nom = KNEEBOARD
        else:
            ecran = actif(choix)[0].ecran(ecran_id)
            if ecran is None:
                raise refus(404, Texte("écran inconnu"), langue)
            nom = ecran.viewport
        try:
            contenu = video.image(nom, reglages)
        except PasDImage as e:
            raise HTTPException(status_code=503, detail=raison(e, langue))
        entetes = {"Cache-Control": "no-store"}
        taille = getattr(video, "tailles", {}).get(nom)
        if taille:
            entetes["X-Taille-Source"] = f"{taille[0]}x{taille[1]}"
        return Response(contenu, media_type="image/jpeg", headers=entetes)

    @app.get("/api/planche")
    def lecture_planche(choix: Optional[str] = Cookie(None, alias=CHOIX),
                        langue: str = Depends(langue_de)) -> Dict:
        """UFC, IFEI, instruments et voyants tels que DCS les montre ; None
        pour ce que DCS n'a pas envoyé depuis quelques secondes."""
        avec_panneau("ufc", choix, langue)
        texte_ufc, texte_ifei = pont.texte(planche.IND_UFC), pont.texte(planche.IND_IFEI)
        args = pont.arguments()
        return {
            "ufc": planche.ufc(planche.lire_indication(texte_ufc)) if texte_ufc else None,
            "ifei": planche.ifei(planche.lire_indication(texte_ifei)) if texte_ifei else None,
            "instruments": planche.instruments(args),
            "voyants": planche.voyants(args),
        }

    @app.get("/api/planche/cadrans")
    def cadrans() -> Dict:
        return planche.cadrans()

    @app.get("/api/instruments")
    def lire_instruments(choix: Optional[str] = Cookie(None, alias=CHOIX),
                         langue: str = Depends(langue_de)) -> Dict:
        """Les instruments analogiques, pour tout appareil (instruments.py).
        `interdit` : le serveur multijoueur coupe l'export de son appareil."""
        vol, interdit = pont.vol()
        inst = instruments_actifs(choix)
        return {"interdit": interdit, "cle": instruments.cle(inst),
                "instruments": instruments.lecture(vol, inst, langue)}

    @app.get("/api/instruments/cadrans")
    def cadrans_instruments(choix: Optional[str] = Cookie(None, alias=CHOIX)) -> Dict:
        return instruments.cadrans(instruments_actifs(choix))

    @app.post("/api/ufc")
    def touche_ufc(corps: Optional[Dict] = None,
                   choix: Optional[str] = Cookie(None, alias=CHOIX),
                   langue: str = Depends(langue_de)) -> Dict:
        """Une touche de l'UFC (appui puis relâchement, comme les écrans), ou
        un cran de molette de canal COMM : {"touche": "COMM1", "sens": ±1}."""
        garde_fou(avec_panneau("ufc", choix, langue), langue)
        corps = corps or {}
        touche = str(corps.get("touche"))
        if touche in planche.MOLETTES_UFC:
            sens = corps.get("sens")
            if sens not in (1, -1):
                raise refus(422, Texte("sens : 1 ou -1"), langue)
            envoye = pont.tourner(planche.UFC, planche.MOLETTES_UFC[touche],
                                  sens * planche.CRAN_MOLETTE)
            journal.info("UFC %s %s", touche, "+" if sens == 1 else "−")
            return {"envoye": envoye}
        if touche not in planche.TOUCHES_UFC:
            raise refus(404, Texte("touche inconnue"), langue)
        enfonce = bool(corps.get("enfonce"))
        envoye = pont.appuyer(planche.UFC, planche.TOUCHES_UFC[touche], enfonce)
        if enfonce:
            journal.info("UFC %s", touche)
        return {"envoye": envoye}

    @app.get("/api/ded")
    def lecture_ded(choix: Optional[str] = Cookie(None, alias=CHOIX),
                    langue: str = Depends(langue_de)) -> Dict:
        """Le DED du F-16 tel que DCS le montre. `ded` None tant qu'il ne
        peut pas l'être, et `raison` le dit : table pas encore téléchargée
        (la première demande la fait venir), ou DCS muet."""
        avec_panneau("icp", choix, langue)
        gabarit = table_ded.gabarit()
        if gabarit is None:
            return {"ded": None, "raison": table_ded.raison().dans(langue)}
        texte = pont.texte(ded.IND_DED)
        if texte is None:
            return {"ded": None, "raison": Texte("DED : en attente de DCS (F-16 en vol).").dans(
                langue)}
        return {"ded": gabarit.ecran(planche.lire_indication(texte)), "raison": None}

    @app.post("/api/icp")
    def touche_icp(corps: Optional[Dict] = None,
                   choix: Optional[str] = Cookie(None, alias=CHOIX),
                   langue: str = Depends(langue_de)) -> Dict:
        """Une touche de l'ICP du F-16, ou un côté d'un de ses commutateurs à
        ressort (RTN, SEQ, UP, DN, ▲▼ du DED) : enfoncé puis relâché, comme
        les écrans."""
        garde_fou(avec_panneau("icp", choix, langue), langue)
        corps = corps or {}
        touche = str(corps.get("touche"))
        if touche in f16c.TOUCHES_ICP:
            commande, sens = f16c.TOUCHES_ICP[touche], 1
        elif touche in f16c.RESSORTS_ICP:
            commande, sens = f16c.RESSORTS_ICP[touche]
        else:
            raise refus(404, Texte("touche inconnue"), langue)
        enfonce = bool(corps.get("enfonce"))
        envoye = pont.appuyer(f16c.ICP, commande, enfonce, sens)
        if enfonce:
            journal.info("ICP %s", touche)
        return {"envoye": envoye}

    @app.post("/api/kneeboard/dcs/page")
    def page_kneeboard_dcs(corps: Optional[Dict] = None,
                           choix: Optional[str] = Cookie(None, alias=CHOIX),
                           langue: str = Depends(langue_de)) -> Dict:
        """Tourne la page du kneeboard dans DCS, comme les touches [ et ]."""
        sens = (corps or {}).get("sens")
        if sens not in (1, -1):
            raise refus(422, Texte("sens : 1 ou -1"), langue)
        profil, _ = actif(choix)
        if profil.kneeboard is None:
            raise refus(409, Texte("{appareil} : pages à tourner dans DCS ([ et ])",
                                   appareil=profil.libelle), langue)
        garde_fou(profil, langue)
        commande = PAGE_SUIVANTE if sens == 1 else PAGE_PRECEDENTE
        envoye = pont.appuyer(profil.kneeboard, commande, True)
        journal.info("%s%s", Texte("Kneeboard : page suivante") if sens == 1
                     else Texte("Kneeboard : page précédente"),
                     "" if envoye else " — " + Texte("envoi impossible"))
        return {"envoye": envoye}

    @app.post("/api/kneeboard/dcs/affichage")
    def affichage_kneeboard_dcs(corps: Optional[Dict] = None,
                                langue: str = Depends(langue_de)) -> Dict:
        """Affiche ou cache le kneeboard dans DCS, comme le coup d'œil (K) :
        en mode tablette, le regarder ici en direct l'ouvre dans DCS, sans
        toucher au clavier. Commun à tous les appareils."""
        ouvert = (corps or {}).get("ouvert")
        if not isinstance(ouvert, bool):
            raise refus(422, Texte("ouvert : true ou false"), langue)
        envoye = pont.kneeboard(ouvert)
        journal.info("%s%s", Texte("Kneeboard affiché dans DCS") if ouvert
                     else Texte("Kneeboard caché dans DCS"),
                     "" if envoye else " — " + Texte("envoi impossible"))
        return {"envoye": envoye}

    # ------------------------------------------------------------ kneeboard
    # Les carnets de l'appareil (kneeboard.py), puis le bloc-notes et les
    # pages renvoyées dans DCS (annotations.py).

    def tous_les_carnets(appareil: str) -> List[Carnet]:
        carnets = lister_carnets(cfg.saved_games, appareil, dcs())
        bloc = Carnet(BLOC, Texte("Bloc-notes"), list(papiers.feuilles()), [BLOC])
        carnets.insert(1 if carnets and carnets[0].id == "avion" else 0, bloc)
        envoyees = pages_envoyees(cfg.saved_games, appareil)
        if envoyees:
            carnets.insert(2 if carnets[0].id == "avion" else 1,
                           Carnet(ENVOYEES, Texte("Envoyées à DCS"), envoyees, [ENVOYEES]))
        return carnets

    def page_de(carnet_id: str, rang: int, choix: Optional[str],
                langue: str) -> Tuple[Carnet, str]:
        """Le carnet et l'appareil d'une page qui existe ; 404 sinon."""
        appareil = actif(choix)[1]
        carnet = trouver(tous_les_carnets(appareil), carnet_id)
        if carnet is None or not 0 <= rang < len(carnet.pages):
            raise refus(404, Texte("page introuvable"), langue)
        return carnet, appareil

    def titre_pour(carnet: Carnet, rang: int) -> str:
        if carnet.id == BLOC:
            return f"Notes {rang + 1}"
        return titre_de_page(carnet.pages[rang])

    @app.get("/api/kneeboard")
    def kneeboard(choix: Optional[str] = Cookie(None, alias=CHOIX),
                  langue: str = Depends(langue_de)) -> List[Dict]:
        carnets = tous_les_carnets(actif(choix)[1])
        return [{"id": c.id, "titre": dans(c.titre, langue), "pages": len(c.pages),
                 "url": f"/api/kneeboard/{quote(c.id, safe='')}",
                 "details": [{"nom": c.nom(i), "titre": titre_pour(c, i),
                              "source": c.provenance(i)} for i in range(len(c.pages))]}
                for c in carnets]

    @app.get("/api/kneeboard/rangement")
    def rangement(choix: Optional[str] = Cookie(None, alias=CHOIX)) -> Dict:
        """Où mettre ses propres pages pour cet appareil, et les dossiers qui
        y ressemblent sans porter le nom que DCS lit."""
        appareil = actif(choix)[1]
        connus = {n for p in appareils.PROFILS for n in p.noms_dcs}
        if dcs():
            connus |= set(appareils_installes(dcs()))
        saved = cfg.saved_games
        return {"appareil": appareil,
                "dossier": "\\".join((saved.parent.name, saved.name, "Kneeboard", appareil)),
                "mal_nommes": dossiers_mal_nommes(saved, appareil, connus)}

    @app.get("/api/kneeboard/{carnet_id}/{rang}")
    def page_kneeboard(carnet_id: str, rang: int, vignette: int = 0,
                       choix: Optional[str] = Cookie(None, alias=CHOIX),
                       langue: str = Depends(langue_de)) -> Response:
        """La page ; `vignette=1` : réduite pour le sommaire (JPEG), gardée
        en mémoire tant que son fichier ne change pas."""
        carnet, _ = page_de(carnet_id, rang, choix, langue)
        page = carnet.pages[rang]
        try:
            if vignette:
                return Response(vignette_de(page), media_type="image/jpeg",
                                headers={"Cache-Control": "no-cache"})
            contenu, media = lire_page(page)
        except OSError:
            raise refus(404, Texte("page disparue"), langue)
        return Response(contenu, media_type=media, headers=_SANS_CACHE)

    vignettes: Dict[str, bytes] = {}

    def vignette_de(page) -> bytes:
        cle = papiers.cle(page)
        if cle not in vignettes:
            try:
                vignettes[cle] = annotations.vignette(lire_page(page)[0])
            except (ValueError, Image.DecompressionBombError) as e:
                raise OSError(str(e)) from e
            while len(vignettes) > 400:
                vignettes.pop(next(iter(vignettes)))
        return vignettes[cle]

    @app.get("/api/kneeboard/{carnet_id}/{rang}/annotations")
    def lire_annotations(carnet_id: str, rang: int,
                         choix: Optional[str] = Cookie(None, alias=CHOIX),
                         langue: str = Depends(langue_de)) -> Dict:
        carnet, _ = page_de(carnet_id, rang, choix, langue)
        try:
            return papiers.lire(carnet.pages[rang])
        except OSError:
            raise refus(404, Texte("page disparue"), langue)

    @app.put("/api/kneeboard/{carnet_id}/{rang}/annotations")
    def ecrire_annotations(carnet_id: str, rang: int, corps: Dict = Body(...),
                           choix: Optional[str] = Cookie(None, alias=CHOIX),
                           langue: str = Depends(langue_de)) -> Dict:
        """Les traits de la page, en entier : chaque tablette renvoie tout ce
        qu'elle voit, la dernière a raison."""
        carnet, _ = page_de(carnet_id, rang, choix, langue)
        try:
            propre = papiers.ecrire(carnet.pages[rang], corps)
        except annotations.AnnotationInvalide as e:
            raise HTTPException(status_code=422, detail=str(e))
        except OSError:
            raise refus(404, Texte("page disparue"), langue)
        return {"enregistre": True, "traits": len(propre["traits"])}

    @app.post("/api/kneeboard/{carnet_id}/{rang}/dcs")
    def envoyer_dans_dcs(carnet_id: str, rang: int, corps: Dict = Body(...),
                         choix: Optional[str] = Cookie(None, alias=CHOIX),
                         langue: str = Depends(langue_de)) -> Dict:
        """La page et ses traits, assemblés en une image, déposés dans le
        kneeboard de DCS de l'appareil : DCS la montre au prochain
        chargement du cockpit. Le corps JSON (vide) est exigé comme pour le
        diagnostic : un formulaire d'une autre page ne peut pas l'envoyer."""
        carnet, appareil = page_de(carnet_id, rang, choix, langue)
        if carnet.id == ENVOYEES:
            raise refus(409, Texte("page déjà dans DCS"), langue)
        page = carnet.pages[rang]
        try:
            image = annotations.rendre(lire_page(page)[0], papiers.lire(page))
            fichier = annotations.envoyer(cfg.saved_games, appareil, titre_pour(carnet, rang),
                                          image)
        except annotations.AnnotationInvalide as e:
            raise HTTPException(status_code=422, detail=str(e))
        except (OSError, ValueError) as e:
            raise refus(500, Texte("envoi impossible : {raison}", raison=str(e)), langue)
        journal.info("%s", Texte("Kneeboard : {page} envoyée dans DCS ({appareil})",
                                 page=fichier.name, appareil=appareil))
        return {"envoye": True, "fichier": fichier.name}

    @app.delete("/api/kneeboard/envoyees/{rang}")
    def retirer_de_dcs(rang: int, choix: Optional[str] = Cookie(None, alias=CHOIX),
                       langue: str = Depends(langue_de)) -> Dict:
        """Retire une page que la tablette avait déposée dans DCS ; les
        autres pages du dossier ne sont jamais touchées."""
        pages = pages_envoyees(cfg.saved_games, actif(choix)[1])
        if not 0 <= rang < len(pages):
            raise refus(404, Texte("page introuvable"), langue)
        pages[rang].unlink(missing_ok=True)
        journal.info("%s", Texte("Kneeboard : {page} retirée de DCS", page=pages[rang].name))
        return {"retire": True}

    @app.post("/api/bloc-notes")
    def ajouter_au_bloc(corps: Dict = Body(...),
                        langue: str = Depends(langue_de)) -> Dict:
        """Une page de plus dans le bloc-notes : blanche, quadrillée, lignée,
        ou l'instantané du kneeboard de DCS tel qu'il est affiché."""
        fond = corps.get("fond")
        try:
            if fond == "instantane":
                try:
                    image = video.kneeboard()
                except PasDImage as e:
                    raise HTTPException(status_code=409, detail=raison(e, langue))
                rang = papiers.ajouter_image(image)
            else:
                rang = papiers.ajouter_fond(fond)
        except annotations.AnnotationInvalide as e:
            raise HTTPException(status_code=422, detail=str(e))
        return {"rang": rang}

    @app.delete("/api/bloc-notes/{rang}")
    def retirer_du_bloc(rang: int, langue: str = Depends(langue_de)) -> Dict:
        if not papiers.retirer(rang):
            raise refus(404, Texte("page introuvable"), langue)
        return {"retire": True}

    @app.get("/")
    def index():
        return FileResponse(WEB_DIR / "index.html", headers=_SANS_CACHE)

    @app.get("/app.js")
    def app_js():
        return FileResponse(WEB_DIR / "app.js", media_type="application/javascript",
                            headers=_SANS_CACHE)

    @app.get("/textes.js")
    def textes_js(langue: str = Depends(langue_de)):
        """La langue de cette tablette et les textes de sa page, chargés avant
        app.js. Décidée ici, comme pour l'API : la page et le serveur parlent
        forcément la même."""
        textes = json.dumps(langues.CATALOGUES_PAGE[langue], ensure_ascii=False, indent=0)
        return Response(f"const LANGUE = {json.dumps(langue)};\nconst TEXTES = {textes};\n",
                        media_type="application/javascript",
                        headers={**_SANS_CACHE, "Vary": "Cookie, Accept-Language"})

    @app.get("/style.css")
    def style_css():
        return FileResponse(WEB_DIR / "style.css", media_type="text/css",
                            headers=_SANS_CACHE)

    # Ajoutée à l'écran d'accueil (Android, iPad, iPhone) : nom, icône, et
    # ouverture en plein écran, sans la barre du navigateur.
    @app.get("/manifest.webmanifest")
    def manifeste():
        return JSONResponse({
            "name": "DCS Tablette", "short_name": "DCS Tablette", "start_url": "/",
            "display": "fullscreen", "orientation": "any",
            "background_color": "#0b0d0e", "theme_color": "#0b0d0e",
            "icons": [{"src": f"/icone-{c}.png", "sizes": f"{c}x{c}", "type": "image/png"}
                      for c in (192, 512)],
        }, media_type="application/manifest+json")

    @app.get("/icone-{cote}.png")
    def icone(cote: int):
        if cote not in (180, 192, 512):
            raise HTTPException(404, "pas d'icône à cette taille")
        return FileResponse(WEB_DIR / f"icone-{cote}.png", media_type="image/png")

    return app
