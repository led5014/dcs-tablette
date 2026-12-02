"""Tests de la tablette : profils d'appareil, lien UDP avec DCS, capture, kneeboards.

Le lien avec DCS est exercé avec de vraies sockets sur la boucle locale :
un faux script Lua reçoit les ordres et envoie les annonces, comme le ferait
`DCS-Tablette-Export.lua`. Les numéros des profils sont recoupés avec les
scripts des modules installés (ou leur copie dans le dépôt) quand ils sont là.
"""
import io
import os
import re
import socket
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tablette import appareils, planche  # noqa: E402
from tablette.appareils import a10c, ah64d, fa18c, oh58d  # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
DCS = Path("C:/Program Files (x86)/Steam/steamapps/common/DCSWorld")
SCRIPT_LUA = RACINE / "dcs_export" / "DCS-Tablette-Export.lua"
LUA_APPAREILS = RACINE / "dcs_export" / "DCS-Tablette-Appareils.lua"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
       b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f"
       b"\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def scripts_du_module(dossier: str):
    """Scripts cockpit du module installé, ou de sa copie dans le dépôt."""
    for chemin in (DCS / "Mods" / "aircraft" / dossier / "Cockpit" / "Scripts",
                   RACINE / dossier / "Cockpit" / "Scripts"):
        if chemin.is_dir():
            return chemin
    return None


def lire(chemin: Path) -> str:
    return chemin.read_text(encoding="utf-8", errors="replace")


def identifiants(scripts: Path, *noms):
    """Identifiants d'appareil : rang de déclaration dans devices.lua."""
    ordre = re.findall(r'devices\["(\w+)"\]\s*=\s*counter\(\)', lire(scripts / "devices.lua"))
    return {nom: ordre.index(nom) + 1 if nom in ordre else None for nom in noms}


def commandes(scripts: Path, table: str):
    """Numéros d'une table de command_defs.lua remise à start_command."""
    texte = lire(scripts / "command_defs.lua")
    debut = int(re.search(r"start_command\s*=\s*(\d+)", texte).group(1))
    avant, apres = texte.split(f"{table} =", 1)
    assert re.findall(r"count\s*=\s*([^\n]+)", avant)[-1].strip() == "start_command"
    noms = re.findall(r"(\w+)\s*=\s*counter\(\)", apres.split("}", 1)[0])
    return {nom: debut + i + 1 for i, nom in enumerate(noms)}


class TestProfils(unittest.TestCase):
    def test_ddi_du_hornet_dans_le_sens_horaire_depuis_le_bas_a_gauche(self):
        ddi = fa18c.PROFIL.ecran("ddi_gauche")
        attendu = {"1": ("gauche", 4), "5": ("gauche", 0), "6": ("haut", 0),
                   "10": ("haut", 4), "11": ("droite", 0), "15": ("droite", 4),
                   "16": ("bas", 4), "18": ("bas", 2), "20": ("bas", 0)}
        for id_, place in attendu.items():
            b = ddi.bouton(id_)
            self.assertEqual((b.cote, b.rang), place, id_)
        self.assertEqual((ddi.bouton("1").commande, ddi.bouton("20").commande), (3011, 3030))

    def test_mfcd_et_mfd_dans_le_sens_horaire_depuis_le_haut_a_gauche(self):
        for profil in (a10c.PROFIL, appareils.profil_pour("F-16C_50")):
            ecran = profil.ecrans[0]
            places = {b.id: (b.cote, b.rang) for b in ecran.boutons}
            self.assertEqual((places["1"], places["6"], places["11"], places["16"]),
                             (("haut", 0), ("droite", 0), ("bas", 4), ("gauche", 4)), profil.id)
            self.assertEqual(ecran.bouton("20").commande, 3020)

    def test_mpd_de_l_apache(self):
        mpd = ah64d.PROFIL.ecran("mpd_gauche")
        self.assertEqual((mpd.bouton("B1").cote, mpd.bouton("B1").rang), ("bas", 0))
        self.assertEqual((mpd.bouton("L1").cote, mpd.bouton("L1").rang), ("gauche", 0))
        self.assertEqual([mpd.bouton(i).commande for i in ("T1", "R6", "B6", "B1", "L6", "L1")],
                         [3001, 3012, 3013, 3018, 3019, 3024])
        self.assertEqual((mpd.appareil("pilote"), mpd.appareil("cpg")), (42, 44))

    def test_chaque_bouton_a_sa_place_et_son_nom(self):
        for profil in appareils.PROFILS:
            for ecran in profil.ecrans:
                places = [(b.cote, b.rang) for b in ecran.boutons]
                self.assertEqual(len(places), len(set(places)), (profil.id, ecran.id))
                ids = [b.id for b in ecran.boutons]
                self.assertEqual(len(ids), len(set(ids)), (profil.id, ecran.id))
                for b in ecran.boutons:
                    if b.cote != "rangee":
                        self.assertIn(b.cote, appareils.COTES)
                        cote = (ecran.par_cote_y or ecran.par_cote
                                if b.cote in ("gauche", "droite") else ecran.par_cote)
                        self.assertLess(b.rang, cote, (profil.id, b))

    def test_un_appareil_partage_entre_ecrans_sans_numero_commun(self):
        """JF-17 : un seul appareil MFCD pour les trois écrans ; un numéro
        commun appuierait sur deux écrans à la fois."""
        for profil in appareils.PROFILS:
            vus = {}
            for ecran in profil.ecrans:
                for appareil in set(ecran.appareils.values()):
                    commandes = {b.commande for b in ecran.boutons}
                    self.assertEqual(len(commandes), len(ecran.boutons), (profil.id, ecran.id))
                    deja = vus.setdefault(appareil, {})
                    for c in commandes:
                        self.assertNotIn(c, deja, (profil.id, ecran.id, c, deja.get(c)))
                        deja[c] = ecran.id
            if profil.id == "f15e":       # même numérotation, trois appareils : permis
                self.assertEqual(len(vus), 3)

    def test_mpd_du_f15e_dans_le_sens_antihoraire_depuis_le_haut_a_gauche(self):
        mpd = appareils.profil_pour("F-15ESE").ecran("mpd_gauche")
        attendu = {"1": ("gauche", 0), "5": ("gauche", 4), "6": ("bas", 0), "10": ("bas", 4),
                   "11": ("droite", 4), "15": ("droite", 0), "16": ("haut", 4),
                   "20": ("haut", 0)}
        for id_, place in attendu.items():
            self.assertEqual((mpd.bouton(id_).cote, mpd.bouton(id_).rang), place, id_)
        self.assertEqual((mpd.bouton("1").commande, mpd.bouton("20").commande), (3061, 3080))

    def test_mpcd_du_harrier_numerotes_comme_le_hornet(self):
        av8b = appareils.profil_pour("AV8BNA")
        gauche, droit = av8b.ecran("mpcd_gauche"), av8b.ecran("mpcd_droit")
        self.assertEqual((gauche.bouton("1").cote, gauche.bouton("1").rang), ("gauche", 4))
        self.assertEqual((gauche.bouton("20").cote, gauche.bouton("20").rang), ("bas", 0))
        self.assertEqual((gauche.bouton("1").commande, droit.bouton("20").commande), (3200, 3243))
        self.assertEqual((gauche.appareil(""), droit.appareil("")), (26, 27))

    def test_mfcd_du_jf17_en_portrait(self):
        jf17 = appareils.profil_pour("JF-17")
        for ecran in jf17.ecrans:
            self.assertEqual((ecran.par_cote, ecran.par_cote_y), (5, 8))
            self.assertLess(ecran.aspect, 1)
            self.assertEqual(len(ecran.boutons), 26)
            self.assertEqual(ecran.appareil(""), 47)
        gauche = jf17.ecran("mfcd_gauche")
        self.assertEqual([gauche.bouton(i).commande for i in ("U1", "L1", "L8", "R1", "D5")],
                         [3238, 3244, 3251, 3252, 3266])
        d = jf17.description()["ecrans"][0]
        self.assertEqual((d["par_cote"], d["par_cote_y"]), (5, 8))

    def test_abris_du_ka50_et_shkval_sans_bouton(self):
        ka50 = appareils.profil_pour("Ka-50_3")
        self.assertIs(ka50, appareils.profil_pour("Ka-50"))
        self.assertEqual(ka50.ecran("shkval").boutons, ())
        abris = ka50.ecran("abris")
        self.assertEqual([(b.cote, b.commande) for b in abris.boutons],
                         [("rangee", 3001 + i) for i in range(5)])
        lua = appareils.lua_appareils().split('["Ka-50"]')[1].split('\n  },')[0]
        self.assertIn("[9] = { [3001] = true", lua)
        self.assertNotIn("[8] = {", lua)                    # le Shkval n'a rien à recevoir

    def test_c130j(self):
        """Trois HDD en image, sans bouton : seules les pages du kneeboard
        passent la liste blanche."""
        c130 = appareils.profil_pour("C-130J-30")
        self.assertEqual([(e.viewport, e.boutons) for e in c130.ecrans],
                         [("LEFT_MFCD", ()), ("CENTER_MFCD", ()), ("RIGHT_MFCD", ())])
        lua = appareils.lua_appareils().split('["C-130J-30"]')[1].split('\n  },')[0]
        self.assertIn("boutons = {\n    },", lua)
        self.assertIn("pages = { [95] = { [3001] = true, [3002] = true } },", lua)

    def test_profil_choisi_d_apres_le_nom_annonce_par_dcs(self):
        attendu = {"FA-18C_hornet": "fa18c", "F-16C_50": "f16c", "AH-64D_BLK_II": "ah64d",
                   "OH58D": "oh58d", "Mi-24P": "mi24p", "SA342M": "sa342", "SA342Mistral": "sa342",
                   "A-10C_2": "a10c", "MiG-29 Fulcrum": "mig29", "Su-25T": "fc3",
                   "MiG-29G": "fc3_otan", "AV8BNA": "av8b", "F-15ESE": "f15e", "JF-17": "jf17",
                   "Ka-50_3": "ka50", "CH-47Fbl1": "ch47f", "C-130J-30": "c130j",
                   "Bf-109K-4": "bf109",
                   "P-51D": "p51d", "P-51D-30-NA": "p51d", "F-86F Sabre": "f86",
                   "MiG-21Bis": "mig21", "Mi-8MT": "mi8", "F-14B": "f14", "L-39ZA": "l39",
                   "Christen Eagle II": "generique", None: "generique"}
        for nom, id_ in attendu.items():
            self.assertEqual(appareils.profil_pour(nom).id, id_, nom)
        noms = [n for p in appareils.PROFILS for n in p.noms_dcs]
        self.assertEqual(len(noms), len(set(noms)))
        ids = [p.id for p in appareils.PROFILS]
        self.assertEqual(len(ids), len(set(ids)))

    def test_zones_d_export_toutes_dans_la_configuration(self):
        from tablette.ecrans_dcs import EXPORTS
        self.assertLessEqual(set(appareils.viewports()), set(EXPORTS))

    def test_le_lua_genere_est_a_jour(self):
        self.assertEqual(lire(LUA_APPAREILS), appareils.lua_appareils(),
                         "relancer scripts/generer_lua_appareils.py")

    def test_la_liste_blanche_ne_mele_pas_les_appareils(self):
        lua = appareils.lua_appareils()
        hornet = lua.split('["FA-18C_hornet"]')[1].split('\n  },')[0]
        apache = lua.split('["AH-64D_BLK_II"]')[1].split('\n  },')[0]
        self.assertIn("[35] = {", hornet)
        self.assertIn("[25] = {", hornet)                     # l'UFC
        self.assertNotIn("[42] = {", hornet)
        self.assertIn("[42] = {", apache)
        self.assertIn("[44] = {", apache)                     # MPD du CPG
        self.assertNotIn("[35] = {", apache)
        self.assertIn("pages = { [68]", hornet)
        f16 = lua.split('["F-16C_50"]')[1].split('\n  },')[0]
        self.assertIn("pages = { }", f16)                     # kneeboard non relevé
        self.assertIn('TABLETTE_APPAREILS', lire(SCRIPT_LUA))
        self.assertIn('DCS-Tablette-Appareils.lua', lire(SCRIPT_LUA))


class TestContreLesScriptsDesModules(unittest.TestCase):
    """Une mise à jour de DCS qui décalerait les listes doit se voir ici."""

    def module(self, dossier):
        scripts = scripts_du_module(dossier)
        if scripts is None:
            self.skipTest(f"module {dossier} absent")
        return scripts

    def nombre(self, texte, nom):
        return float(re.search(rf"\b{nom}\s*=\s*(-?[\d.]+)", texte).group(1))

    def test_reperes_des_libelles_de_l_apache(self):
        s = self.module("AH-64D")
        defs = lire(s / "Displays" / "MFD" / "indicator" / "MFD_PB_Defs.lua")
        self.assertEqual(self.nombre(lire(s / "Displays" / "MFD" / "indicator"
                                          / "MFD_Page_Defs.lua"), "display_size_pix"), 1024)
        self.assertEqual(ah64d.REPERES_X, appareils.reperes(
            self.nombre(defs, "TDXLeftPos"), self.nombre(defs, "TDXRightPos"), 6, 512))
        self.assertEqual(ah64d.REPERES_Y, appareils.reperes(
            self.nombre(defs, "LRYTopPos"), self.nombre(defs, "LRYBottomPos"), 6, 512,
            vers_le_bas=True))

    def test_reperes_des_libelles_du_hornet(self):
        s = self.module("FA-18C")
        dossier = s / "Multipurpose_Display_Group" / "Common" / "indicator"
        defs = lire(dossier / "MPD_PB_defs.lua")
        self.assertEqual(self.nombre(lire(dossier / "MDG_units.lua"), "UnitsPerSide"), 1024)
        x0, pas_x = self.nombre(defs, "TDXLeftPos"), self.nombre(defs, "PB_TextDistBetweenWordsInRow")
        y0 = self.nombre(defs, "LRYLeftPos")
        pas_y = self.nombre(defs, "PB_TextDistBetweenWordsInColumn")
        self.assertEqual(fa18c.REPERES_X, appareils.reperes(x0, x0 + 4 * pas_x, 5, 512))
        self.assertEqual(fa18c.REPERES_Y, appareils.reperes(y0, y0 - 4 * pas_y, 5, 512,
                                                            vers_le_bas=True))

    def test_reperes_des_libelles_de_l_a10c(self):
        from tablette.appareils import a10c
        s = self.module("A-10C_2")
        dossier = s / "MFCD" / "indicator"
        tailles = lire(dossier / "MFCD_sizes.lua")
        self.assertEqual((self.nombre(tailles, "max_pixels_count"),
                          self.nombre(tailles, "size_k")), (569, 0.97))
        osb = lire(dossier / "MFCD_useful_definitions.lua").split("OSB_positions", 1)[1]
        self.assertRegex(osb, r"\[1\]\s*=\s*\{110\s*,")
        self.assertRegex(osb, r"\[2\]\s*=\s*\{110 \+ 87\.25\s*,")
        self.assertRegex(osb, r"\[6\]\s*=\s*\{[^,]+,\s*max_pixels_count - 100\s*\}")
        self.assertRegex(osb, r"\[7\]\s*=\s*\{[^,]+,\s*max_pixels_count - 100 -\s+82\.5\}")
        self.assertAlmostEqual(a10c.REPERES_X[1] - a10c.REPERES_X[0], 87.25 * 0.97 / 569,
                               places=3)

    def test_reperes_sur_l_image_rognee_de_la_tablette(self):
        from tablette.app import vu_par_la_tablette
        from tablette.video import ROGNAGE
        d = vu_par_la_tablette(ah64d.PROFIL.description())
        mpd = d["ecrans"][0]
        self.assertAlmostEqual(mpd["reperes_x"][0],
                               (ah64d.REPERES_X[0] - ROGNAGE) / (1 - 2 * ROGNAGE), places=3)
        self.assertIsNone(d["ecrans"][2]["reperes_x"])                  # TEDAC : pas de boutons
        self.assertEqual(ah64d.PROFIL.description()["ecrans"][0]["reperes_x"],
                         list(ah64d.REPERES_X))                          # le profil n'est pas touché
        # Libellés plus serrés que les boutons répartis : c'est ce qui décalait.
        self.assertGreater(ah64d.REPERES_X[0], 1 / 12 + 0.05)

    def test_cadre_des_mfd_du_kiowa(self):
        """Retour de vol (1.11.1) : verre carré, et B1–B4 répartis également
        alors que le module écrit leurs onglets deux à gauche, deux à droite
        (B3 tombait sous le vide, B4 sous MMS)."""
        for ecran in oh58d.PROFIL.ecrans:
            self.assertAlmostEqual(ecran.aspect, 4 / 3)
            bas = sorted((b.rang, b.id) for b in ecran.boutons if b.cote == "bas")
            self.assertEqual(bas, [(0, "B1"), (1, "B2"), (2, "B3"), (3, "B4")])
            x = ecran.reperes_x
            self.assertTrue(x[1] < 0.4 < 0.6 < x[2], x)                 # deux et deux
            self.assertEqual(len(ecran.reperes_y), 5)
            for cote in ("gauche", "droite"):
                self.assertEqual(sorted(b.rang for b in ecran.boutons if b.cote == cote),
                                 list(range(5)))
            self.assertEqual(ecran.rognage, 0)          # le module écrit jusqu'au bord
        # Image entière : les repères arrivent à la page tels quels.
        from tablette.app import vu_par_la_tablette
        mfd = vu_par_la_tablette(oh58d.PROFIL.description())["ecrans"][0]
        self.assertEqual(mfd["reperes_x"], list(oh58d.PROFIL.ecrans[0].reperes_x))

    def test_reperes_a_la_mesure_des_cadres(self):
        """Un repère par case du cadre : la page ignore sinon les repères."""
        for profil in appareils.PROFILS:
            for ecran in profil.ecrans:
                for reperes, n in ((ecran.reperes_x, ecran.par_cote),
                                   (ecran.reperes_y, ecran.par_cote_y or ecran.par_cote)):
                    if reperes:
                        self.assertEqual(len(reperes), n, (profil.id, ecran.id))
                        self.assertEqual(list(reperes), sorted(reperes), (profil.id, ecran.id))
                for b in ecran.boutons:
                    if b.cote in ("haut", "bas"):
                        self.assertLess(b.rang, ecran.par_cote, (profil.id, b.id))
                    elif b.cote in ("gauche", "droite"):
                        self.assertLess(b.rang, ecran.par_cote_y or ecran.par_cote,
                                        (profil.id, b.id))

    def test_hornet(self):
        s = self.module("FA-18C")
        self.assertEqual(identifiants(s, "MDI_LEFT", "MDI_RIGHT", "AMPCD", "KNEEBOARD", "UFC"),
                         {"MDI_LEFT": 35, "MDI_RIGHT": 36, "AMPCD": 37,
                          "KNEEBOARD": fa18c.PROFIL.kneeboard, "UFC": planche.UFC})
        ufc = commandes(s, "UFC_commands")
        self.assertEqual(ufc["KbdSwENT"], planche.TOUCHES_UFC["ENT"])
        self.assertEqual(ufc["FuncSwAP"], planche.TOUCHES_UFC["AP"])
        self.assertEqual(ufc["Comm1Ch"], planche.MOLETTES_UFC["COMM1"])
        texte = lire(s / "command_defs.lua").split("MDI/AMPCD Pushbuttons")[1][:400]
        self.assertRegex(texte, r"count = start_command \+ 10")
        # Les tables des aiguilles, telles que mainpanel_init.lua les déclare.
        panneau = lire(s / "mainpanel_init.lua")
        bloc = panneau.split("Airspeed.arg_number")[1][:400]
        self.assertIn(f"= {planche.BADIN[0]}", bloc.split("\n")[0])
        lampes = lire(s / "MainPanel" / "lamps.lua")
        for nom, lampe in (("MASTER CAUTION", "MASTER_CAUTION"), ("FIRE G", "FIRE_LEFT"),
                           ("NOSE", "NOSE_GEAR"), ("HOOK", "HOOK")):
            motif = rf"create_caution_lamp\({planche.VOYANTS[nom]},\s*CautionLights\.CPT_LTS_{lampe}\)"
            self.assertTrue(re.search(motif, lampes), nom)

    def test_apache(self):
        s = self.module("AH-64D")
        self.assertEqual(identifiants(s, "MFD_PLT_LEFT", "MFD_PLT_RIGHT", "MFD_CPG_LEFT",
                                      "MFD_CPG_RIGHT", "KNEEBOARD"),
                         {"MFD_PLT_LEFT": 42, "MFD_PLT_RIGHT": 43, "MFD_CPG_LEFT": 44,
                          "MFD_CPG_RIGHT": 45, "KNEEBOARD": ah64d.PROFIL.kneeboard})
        mpd = commandes(s, "mpd_commands")
        ecran = ah64d.PROFIL.ecran("mpd_gauche")
        for nom, id_ in (("T1", "T1"), ("B1", "B1"), ("L6", "L6"), ("AC", "A/C"),
                         ("Asterisk", "*"), ("FCR", "FCR")):
            self.assertEqual(mpd[nom], ecran.bouton(id_).commande, nom)

    def test_a10c(self):
        s = self.module("A-10C_2")
        self.assertEqual(identifiants(s, "MFCD_LEFT", "MFCD_RIGHT", "KNEEBOARD"),
                         {"MFCD_LEFT": 2, "MFCD_RIGHT": 3, "KNEEBOARD": None})
        self.assertRegex(lire(s / "command_defs.lua"), r"Button_1\s*=\s*start_command \+ 1;")
        commun = DCS / "Scripts" / "Aircrafts" / "_Common" / "Cockpit" / "KNEEBOARD"
        self.assertIn("devices.KNEEBOARD or 100", lire(commun / "declare_kneeboard_device.lua"))
        self.assertEqual(a10c.PROFIL.kneeboard, 100)

    def test_appareils_sans_ecran(self):
        for dossier, nom in (("MiG-29-Fulcrum", "MiG-29 Fulcrum"), ("TF-51D", "TF-51D"),
                             ("FW-190D9", "FW-190D9")):
            s = scripts_du_module(dossier)
            if s is None:
                continue
            self.assertEqual(identifiants(s, "KNEEBOARD")["KNEEBOARD"],
                             appareils.profil_pour(nom).kneeboard, dossier)

    def test_commandes_de_page_communes(self):
        texte = DCS / "Config" / "Input" / "Aircrafts" / "common_keyboard_binding.lua"
        if not texte.exists():
            self.skipTest("DCS absent")
        texte = lire(texte)
        self.assertRegex(texte, r"down = 3001,\s*cockpit_device_id = kneeboard_id.*Next Page")
        self.assertRegex(texte, r"down = 3002,\s*cockpit_device_id = kneeboard_id.*Previous Page")
        self.assertIn("local kneeboard_id = 100", texte)


class TestPlanche(unittest.TestCase):
    TEXTE_UFC = ("-----------------------------------------\nUFC_MainDummy\n\n"
                 "-----------------------------------------\nUFC_mask\n\n"
                 "-----------------------------------------\nUFC_ScratchPadString1Display\nC\n"
                 "-----------------------------------------\nUFC_ScratchPadNumberDisplay\n"
                 "  127.500\n"
                 "-----------------------------------------\nUFC_OptionCueing1\n:\n"
                 "-----------------------------------------\nUFC_OptionDisplay1\nTR  \n"
                 "-----------------------------------------\nUFC_Comm1Display\n`1\n"
                 "children are {\n}\n")

    def test_texte_des_ecrans_lu_par_champ(self):
        champs = planche.lire_indication(self.TEXTE_UFC)
        self.assertEqual(champs["UFC_ScratchPadNumberDisplay"], "  127.500")
        self.assertEqual(champs["UFC_Comm1Display"], "`1")
        ufc = planche.ufc(champs)
        self.assertEqual(ufc["bloc"], ["C", "", "  127.500"])
        self.assertEqual(ufc["options"][0], {"repere": ":", "texte": "TR"})
        self.assertEqual(ufc["comm1"], "`1")
        self.assertEqual(planche.lire_indication("MENU_1__id:1\nMENU\n"), {"MENU_1": "MENU"})

    def test_aiguilles_lues_avec_les_tables_du_cockpit(self):
        args = {217: 0.586, 225: 0.22, 218: 0.5, 219: 0.3, 220: 1 / 9, 205: 0.5, 206: -0.5,
                242: 0.636, 310: 0.6, 311: 0.6, 13: 1.0, 10: 0.0}
        instr = planche.instruments(args)
        self.assertEqual(instr["badin"]["valeur"], 200.0)
        self.assertEqual(instr["vario"]["valeur"], 500.0)
        self.assertEqual(instr["altimetre"]["valeur"], 13500)
        self.assertEqual((instr["sai"]["assiette"], instr["sai"]["inclinaison"]), (45.0, -90.0))
        self.assertEqual(instr["frein"]["valeur"], 3000.0)
        voyants = planche.voyants(args)
        self.assertTrue(voyants["MASTER CAUTION"])
        self.assertFalse(voyants["FIRE G"])
        self.assertIsNone(planche.instruments({}))

    def test_graduations_placees_avec_les_memes_tables(self):
        cadrans = planche.cadrans()
        badin = {g["texte"]: g["angle"] for g in cadrans["badin"]["graduations"]}
        self.assertAlmostEqual(badin["200"], 0.586 * 360, places=0)
        vario = {g["angle"] for g in cadrans["vario"]["graduations"] if g["texte"] == "0"}
        self.assertEqual(vario, {270.0})


class TestConfigurationEcransDCS(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.saved = Path(self.tmp.name)
        (self.saved / "Config" / "MonitorSetup").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def options(self, choix, largeur=2560, hauteur=1440):
        (self.saved / "Config" / "options.lua").write_text(
            'options = {\n\t["graphics"] = {\n'
            f'\t\t["aspect"] = {largeur / hauteur:.14g},\n'
            f'\t\t["fullScreen"] = false,\n\t\t["height"] = {hauteur},\n'
            f'\t\t["multiMonitorSetup"] = "{choix}",\n\t\t["width"] = {largeur},\n'
            '\t},\n}\n', encoding="utf-8")

    def test_le_fichier_genere_se_relit_a_l_identique(self):
        from tablette.ecrans_dcs import (disposition_essai, disposition_second_ecran,
                                         generer, lire_zones)
        for vue, zones in (((0, 0, 2560, 1440), disposition_essai(2560, 1440)),
                           ((0, 0, 2560, 1440),
                            disposition_second_ecran(2560, 1440, 1920, 1080))):
            texte = generer(vue, zones, "test")
            texte.encode("ascii")
            self.assertEqual(lire_zones(texte, 4480, 1440), zones)

    def test_apostrophe_echappee_dans_les_chaines_lua(self):
        from tablette.ecrans_dcs import generer
        texte = generer((0, 0, 100, 100), {}, "Vue sur l'ecran principal")
        self.assertIn(r"Description = 'Vue sur l\'ecran principal'", texte)
        # Chaque ligne a un nombre pair d'apostrophes non échappées.
        for ligne in texte.splitlines():
            self.assertEqual(ligne.replace(r"\'", "").count("'") % 2, 0, ligne)

    def test_dispositions(self):
        from tablette.ecrans_dcs import disposition_essai, disposition_second_ecran
        self.assertEqual(disposition_essai(2560, 1440),
                         {"LEFT_MFCD": (0, 960, 480, 480), "CENTER_MFCD": (800, 960, 480, 480),
                          "TEDAC": (1280, 960, 480, 480), "RIGHT_MFCD": (2080, 960, 480, 480)})
        # Écran virtuel 2560 × 1440 : gauche et droit en haut, central et TEDAC
        # dessous, coin bas droit laissé au kneeboard.
        self.assertEqual(disposition_second_ecran(2560, 1440, 2560, 1440),
                         {"LEFT_MFCD": (2560, 0, 720, 720), "RIGHT_MFCD": (3280, 0, 720, 720),
                          "CENTER_MFCD": (2560, 720, 720, 720), "TEDAC": (3280, 720, 720, 720)})

    def test_zones_a_la_forme_des_ecrans_de_chaque_appareil(self):
        """Retour de vol (1.11.1) : dans une zone carrée, DCS étire les MFD 4:3
        du Kiowa et en coupe le haut. Ils ont leurs zones, l'un sous l'autre et
        plus grands ; les autres appareils gardent leurs carrés."""
        from tablette.ecrans_dcs import (a_leur_forme, disposition_essai,
                                         disposition_second_ecran, generer, lire_zones)
        formes = appareils.formes()
        self.assertEqual(formes["OH58D"], {"LEFT_MFCD": 4 / 3, "RIGHT_MFCD": 4 / 3})
        carres = disposition_second_ecran(2560, 1440, 2560, 1440)
        kiowa = disposition_second_ecran(2560, 1440, 2560, 1440, formes["OH58D"])
        self.assertEqual(kiowa, {"LEFT_MFCD": (2800, 0, 960, 720),
                                 "RIGHT_MFCD": (2800, 720, 960, 720)})
        for nom, (x, y, l, h) in disposition_second_ecran(2560, 1440, 2560, 1440,
                                                          formes["JF-17"]).items():
            self.assertAlmostEqual(l / h, 422 / 563, places=2)       # en portrait
            self.assertTrue(carres[nom][0] <= x and x + l <= carres[nom][0] + 720, nom)
        texte = generer((0, 0, 2560, 1440), carres, "test", {
            nom: disposition_second_ecran(2560, 1440, 2560, 1440, f) for nom, f in formes.items()})
        texte.encode("ascii")
        self.assertEqual(lire_zones(texte, 5120, 1440, "OH58D"), kiowa)
        self.assertEqual(lire_zones(texte, 5120, 1440, "FA-18C_hornet"), carres)
        self.assertEqual(lire_zones(texte, 5120, 1440), carres)
        self.assertTrue(a_leur_forme(texte, 5120, 1440, formes))
        self.assertFalse(a_leur_forme(generer((0, 0, 2560, 1440), carres, "test"),
                                      5120, 1440, formes))
        # Essai : chacun dans son carré, en bas de la vue.
        self.assertEqual(disposition_essai(2560, 1440, formes["OH58D"]),
                         {"LEFT_MFCD": (0, 1020, 480, 360), "RIGHT_MFCD": (2080, 1020, 480, 360)})

    def test_zones_par_appareil_ecrites_par_helios_ou_a_la_main(self):
        """Helios écrit des blocs « if … or false then … return end », le forum
        des if / elseif / else : relus comme DCS les rejoue pour l'appareil."""
        from tablette.ecrans_dcs import lire_zones
        helios = ("_  = function(p) return p end\nname = _('Helios')\n\n"
                  "function reconfigure_for_unit(unit_type)\n"
                  "  LEFT_MFCD = {\n    x = 0,\n    y = 0,\n    width = 600,\n"
                  "    height = 600\n  }\n"
                  '  if  unit_type == "OH58D" or false then\n'
                  "    LEFT_MFCD = {\n      x = 100,\n      y = 0,\n      width = 800,\n"
                  "      height = 600\n    }\n    return\n  end -- OH58D\n"
                  '  if  unit_type == "FA-18C_hornet" or false then\n'
                  "    RIGHT_MFCD = { x = 700, y = 0, width = 500, height = 500 }\n"
                  "    return\n  end -- FA-18C_hornet\nend -- reconfigure_for_unit()\n\n"
                  "Viewports = {\n  Center = {\n    x = 0,\n    y = 0,\n    width = 2560,\n"
                  "    height = 1440\n  }\n}\n")
        self.assertEqual(lire_zones(helios, 2560, 1440, "OH58D"),
                         {"LEFT_MFCD": (100, 0, 800, 600)})
        self.assertEqual(lire_zones(helios, 2560, 1440, "FA-18C_hornet"),
                         {"LEFT_MFCD": (0, 0, 600, 600), "RIGHT_MFCD": (700, 0, 500, 500)})
        self.assertEqual(lire_zones(helios, 2560, 1440), {"LEFT_MFCD": (0, 0, 600, 600)})
        forum = ("RIGHT_MFCD = { x = 1; y = 1; width = 9; height = 9; }\n"
                 "--[[ comme dans 3Cameras.lua :\nfunction reconfigure_for_unit(unit_type)\n"
                 "     RIGHT_MFCD = nil\nend\n--]]\n"
                 "function reconfigure_for_unit(unit_type)\n"
                 'if unit_type == "A-10C" or unit_type == "A-10C_2" then\n'
                 "LEFT_MFCD = { x = 10; y = 0; width = 825; height = 825; }\n"
                 'elseif unit_type == "AH-64D_BLK_II" then\n'
                 "TEDAC = { x = 2560; y = 280; width = 1620; height = 1400; }\n"
                 "RIGHT_MFCD = nil\nelse\nCENTER_MFCD = RIGHT_MFCD\nend\nend\n")
        self.assertEqual(lire_zones(forum, 4000, 1440, "A-10C_2"),
                         {"LEFT_MFCD": (10, 0, 825, 825), "RIGHT_MFCD": (1, 1, 9, 9)})
        self.assertEqual(lire_zones(forum, 4000, 1440, "AH-64D_BLK_II"),
                         {"TEDAC": (2560, 280, 1620, 1400)})
        self.assertEqual(lire_zones(forum, 4000, 1440, "F-16C_50"),
                         {"RIGHT_MFCD": (1, 1, 9, 9), "CENTER_MFCD": (1, 1, 9, 9)})

    def test_dcs_regle_dans_options_lua_avec_une_copie(self):
        from tablette.ecrans_dcs import regler_options
        self.options("1camera")
        copie = regler_options(self.saved, 5120, 1440)
        texte = lire(self.saved / "Config" / "options.lua")
        for attendu in ('["multiMonitorSetup"] = "tablette",', '["width"] = 5120,',
                        '["height"] = 1440,', '["fullScreen"] = false,',
                        '["aspect"] = 3.5555555555556,'):
            self.assertIn(attendu, texte)
        self.assertIn('"1camera"', lire(copie))

    def test_le_kneeboard_ne_recouvre_aucun_ecran(self):
        """Mesuré en vrai le 25/10/2026 en 5120 × 1440 : cadre du kneeboard de
        x = 4368 à 5120 et de y = 356 à 1440, page 720 × 1080."""
        from tablette.ecrans_dcs import (BANDEAU_KNEEBOARD, disposition_second_ecran,
                                         zone_kneeboard)
        self.assertEqual(zone_kneeboard(5120, 1440), (4400, 356, 720, 1084))
        self.assertEqual(zone_kneeboard(2560, 1440), (1840, 356, 720, 1084))
        for principal, second in (((2560, 1440), (2560, 1440)), ((2560, 1440), (1920, 1080)),
                                  ((1920, 1080), (1920, 1080))):
            largeur_totale = principal[0] + second[0]
            kx, ky, kl, kh = zone_kneeboard(largeur_totale, max(principal[1], second[1]))
            cadre = (kx - BANDEAU_KNEEBOARD, ky, kl + BANDEAU_KNEEBOARD, kh)
            for forme in [None] + list(appareils.formes().values()):
                for nom, (x, y, l, h) in disposition_second_ecran(*principal, *second,
                                                                  forme).items():
                    separes = (x + l <= cadre[0] or cadre[0] + cadre[2] <= x
                               or y + h <= cadre[1] or cadre[1] + cadre[3] <= y)
                    self.assertTrue(separes, (principal, second, nom, forme))
                    self.assertGreaterEqual(x, principal[0], nom)        # sur le second
                    self.assertLessEqual(x + l, largeur_totale, nom)


    def test_expressions_des_fichiers_livres_avec_dcs(self):
        from tablette.ecrans_dcs import lire_zones
        texte = ("LEFT_MFCD =\n{\n     x = 0;\n     y = 0;\n     width = screen.width / 3;\n"
                 "     height = screen.height;\n}\nRIGHT_MFCD =\n{\n"
                 "     x = screen.width *(2 / 3);\n     y = 0;\n"
                 "     width = screen.width / 3;\n     height = screen.height;\n}\n")
        self.assertEqual(lire_zones(texte, 3840, 1080),
                         {"LEFT_MFCD": (0, 0, 1280, 1080), "RIGHT_MFCD": (2560, 0, 1280, 1080)})
        self.assertEqual(lire_zones("LEFT_MFCD = { x = os.exit(); y = 0; width = 1; "
                                    "height = 1; }", 100, 100), {})

    def test_configuration_choisie_dans_dcs(self):
        from tablette.ecrans_dcs import (NOM_FICHIER, PasDExport, disposition_essai,
                                         generer, zones_actives)
        zones = disposition_essai(2560, 1440)
        (self.saved / "Config" / "MonitorSetup" / NOM_FICHIER).write_text(
            generer((0, 0, 2560, 1440), zones, "test"), encoding="ascii")
        self.options("tablette")
        self.assertEqual(zones_actives(self.saved), zones)
        self.options("Tablette DCS")       # désignée par son nom affiché
        self.assertEqual(zones_actives(self.saved), zones)
        self.options("1camera")
        with self.assertRaises(PasDExport) as e:
            zones_actives(self.saved)
        self.assertIn("Tablette DCS", str(e.exception))

    def test_la_copie_d_origine_survit_a_une_seconde_installation(self):
        from tablette.ecrans_dcs import regler_options, retablir_options
        self.options("1camera", 1920, 1080)
        regler_options(self.saved, 5120, 1440)
        copie = regler_options(self.saved, 4480, 1440)
        self.assertIn('"1camera"', lire(copie))
        # Un réglage changé depuis reste ; l'affichage revient seul.
        options = self.saved / "Config" / "options.lua"
        options.write_text(lire(options).replace('["graphics"] = {',
                                                 '["graphics"] = {\n\t\t["vsync"] = true,'),
                           encoding="utf-8")
        retablir_options(self.saved)
        texte = lire(options)
        for attendu in ('["multiMonitorSetup"] = "1camera",', '["width"] = 1920,',
                        '["height"] = 1080,', '["vsync"] = true,'):
            self.assertIn(attendu, texte)


class TestInstallation(unittest.TestCase):
    """Ce que fait `DCS-Tablette.exe installer` / `desinstaller`, dans un faux
    Saved Games/DCS : jamais celui du poste."""

    PRINCIPAL = (0, 0, 2560, 1440, True)
    VIRTUEL = (2560, 0, 2560, 1440, False)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.saved = Path(self.tmp.name)
        (self.saved / "Scripts").mkdir()
        (self.saved / "Config").mkdir()
        (self.saved / "Config" / "options.lua").write_text(
            'options = {\n\t["graphics"] = {\n\t\t["aspect"] = 1.7777777777778,\n'
            '\t\t["fullScreen"] = true,\n\t\t["height"] = 1440,\n'
            '\t\t["multiMonitorSetup"] = "1camera",\n\t\t["width"] = 2560,\n\t},\n}\n',
            encoding="utf-8")
        self.export = self.saved / "Scripts" / "Export.lua"
        # Un Export.lua d'un autre outil, pas en UTF-8 et sans fin de ligne.
        self.export.write_bytes(b"dofile(lfs.writedir()..'Scripts/TacviewGameExport.lua') -- \xe9")

    def tearDown(self):
        self.tmp.cleanup()

    def test_scripts_installes_une_fois_puis_retires(self):
        from tablette.installation import (LIGNE, SCRIPTS, desinstaller_scripts, est_installe,
                                           installer_scripts)
        origine = self.export.read_bytes()
        self.assertFalse(est_installe(self.saved))
        installer_scripts(self.saved)
        lignes = installer_scripts(self.saved)
        self.assertIn("Export.lua charge déjà la tablette.", lignes)
        self.assertTrue(est_installe(self.saved))
        texte = self.export.read_bytes()
        self.assertTrue(texte.startswith(origine + b"\n"))
        self.assertEqual(texte.count(LIGNE.encode()), 1)
        for nom in SCRIPTS:
            self.assertEqual((self.saved / "Scripts" / nom).read_bytes(),
                             (RACINE / "dcs_export" / nom).read_bytes())
        self.assertEqual(len(list((self.saved / "Scripts").glob("Export.lua.avant-tablette-*"))), 1)

        desinstaller_scripts(self.saved)
        self.assertEqual(self.export.read_bytes(), origine + b"\n")
        self.assertFalse(est_installe(self.saved))
        for nom in SCRIPTS:
            self.assertFalse((self.saved / "Scripts" / nom).exists())

    def test_ecrans_sur_l_ecran_virtuel_puis_retires(self):
        from tablette.ecrans_dcs import NOM_FICHIER, options_affichage, zones_actives
        from tablette.installation import configurer_ecrans, retirer_ecrans
        complet, _ = configurer_ecrans(self.saved, ecrans=[self.PRINCIPAL, self.VIRTUEL],
                                       ouvert=lambda: False)
        self.assertTrue(complet)
        self.assertEqual(options_affichage(self.saved), ("tablette", 5120, 1440))
        self.assertEqual(zones_actives(self.saved)["LEFT_MFCD"], (2560, 0, 720, 720))

        self.assertIn("DCS est ouvert", retirer_ecrans(self.saved, ouvert=lambda: True)[0])
        retirer_ecrans(self.saved, ouvert=lambda: False)
        self.assertEqual(options_affichage(self.saved), ("1camera", 2560, 1440))
        self.assertIn('["fullScreen"] = true,', lire(self.saved / "Config" / "options.lua"))
        self.assertFalse((self.saved / "Config" / "MonitorSetup" / NOM_FICHIER).exists())

    def test_sans_second_ecran_rien_n_est_ecrit(self):
        from tablette.installation import configurer_ecrans
        # Un écran à gauche du principal ne convient pas : DCS s'étend vers la droite.
        a_gauche = (-1920, 0, 1920, 1080, False)
        for ecrans in ([self.PRINCIPAL], [self.PRINCIPAL, a_gauche]):
            complet, lignes = configurer_ecrans(self.saved, ecrans=ecrans, ouvert=lambda: False)
            self.assertFalse(complet)
            self.assertIn("Virtual Display Driver", "\n".join(lignes))
        self.assertFalse((self.saved / "Config" / "MonitorSetup").exists())
        self.assertIn('"1camera"', lire(self.saved / "Config" / "options.lua"))

    @unittest.skipUnless(sys.platform == "win32", "raccourci Windows")
    def test_raccourci_vers_l_executable(self):
        from tablette.installation import RACCOURCI, creer_raccourci
        lien = creer_raccourci(Path(sys.executable), self.saved)
        self.assertEqual(lien, self.saved / RACCOURCI)
        self.assertTrue(lien.read_bytes().startswith(b"L\x00\x00\x00"))   # en-tête d'un .lnk

    def test_mise_a_jour_dcs_ouvert_configuration_identique_intacte(self):
        """Réécrite DCS ouvert, la configuration paraîtrait changée depuis son
        lancement et la tablette ne capturerait plus rien."""
        from tablette.ecrans_dcs import NOM_FICHIER
        from tablette.installation import configurer_ecrans
        ecrans = [self.PRINCIPAL, self.VIRTUEL]
        configurer_ecrans(self.saved, ecrans=ecrans, ouvert=lambda: False)
        fichier = self.saved / "Config" / "MonitorSetup" / NOM_FICHIER
        avant = fichier.stat().st_mtime_ns
        complet, lignes = configurer_ecrans(self.saved, ecrans=ecrans, ouvert=lambda: True)
        self.assertTrue(complet)
        self.assertTrue(lignes[0].startswith("Inchangé"))
        self.assertTrue(lignes[-1].startswith("DCS déjà réglé"))   # pas de « relance DCS »
        self.assertEqual(fichier.stat().st_mtime_ns, avant)
        self.assertFalse(fichier.with_suffix(".lua.precedent").exists())

    def test_dcs_ouvert_options_lua_intact(self):
        from tablette.installation import configurer_ecrans
        avant = lire(self.saved / "Config" / "options.lua")
        complet, lignes = configurer_ecrans(self.saved, ecrans=[self.PRINCIPAL, self.VIRTUEL],
                                            ouvert=lambda: True)
        self.assertTrue(complet)
        self.assertEqual(lire(self.saved / "Config" / "options.lua"), avant)
        self.assertIn("5120×1440", "\n".join(lignes))

    def installer(self, reponses, ouvert, pret=True, autres=(), refus_principal=None):
        """`installer` sans console ni écrans réels : réponses et état de DCS
        joués d'avance, `autres` écrans en plus du principal et de l'écran
        virtuel, `refus_principal` ce que Windows répond quand on change
        d'écran principal. Rend le code de sortie et ce qui s'est affiché."""
        import contextlib
        import io
        from unittest import mock

        from tablette import installation
        reponses = list(reponses)
        sortie = io.StringIO()
        self.chemin_choix = self.saved / "installation.json"

        def demander(question):
            print(question)
            return reponses.pop(0)

        ecrans = [ecran("\\\\.\\DISPLAY1", "AMD Radeon", "PCI", 0, 0, principal=True), ecran(),
                  *autres]
        with mock.patch("tablette.ecran_virtuel.preparer", return_value=pret) as preparer, \
                mock.patch("tablette.ecran_virtuel.ranger", return_value=None) as ranger, \
                mock.patch("tablette.ecran_virtuel.rendre_principal",
                           return_value=refus_principal) as rendre_principal, \
                contextlib.redirect_stdout(sortie):
            code = installation.installer(self.saved, demander=demander, ouvert=ouvert,
                                          lister_ecrans=lambda: ecrans,
                                          chemin_choix=self.chemin_choix)
        self.preparer_appele = preparer.called
        self.ranger_appele = ranger.called
        self.nouveau_principal = [appel.args[0] for appel in rendre_principal.call_args_list]
        self.sans_reponse = reponses                       # réponses pas demandées
        return code, sortie.getvalue()

    def choix(self):
        from tablette.installation import lire_choix
        return lire_choix(self.chemin_choix)

    def test_installer_attend_que_dcs_soit_ferme(self):
        etats = [True, True, False, False]
        code, sortie = self.installer(["", ""], lambda: etats.pop(0))
        self.assertEqual(code, 0)
        self.assertEqual(etats, [])                 # deux fois ouvert, puis fermé
        self.assertEqual(sortie.count("DCS est ouvert"), 2)
        self.assertIn('"tablette"', lire(self.saved / "Config" / "options.lua"))
        self.assertEqual(self.choix(), {"mode": "second_ecran", "physique": False})

    def test_installer_montre_les_ecrans_et_dcs_avant_tout(self):
        _, sortie = self.installer([], lambda: False)
        self.assertIn("Vos écrans :", sortie)
        self.assertIn("— virtuel — à droite du principal", sortie)
        self.assertIn("DCS : configuration « 1camera », 2560×1440, plein écran", sortie)

    def test_installer_dcs_laisse_ouvert_dit_quoi_regler(self):
        avant = lire(self.saved / "Config" / "options.lua")
        code, sortie = self.installer(["p"], lambda: True)
        self.assertEqual(code, 0)
        self.assertEqual(lire(self.saved / "Config" / "options.lua"), avant)
        self.assertIn("Options → Système → Moniteurs", sortie)

    def test_installer_sans_ecran_virtuel_ne_touche_pas_a_dcs(self):
        avant = lire(self.saved / "Config" / "options.lua")
        code, sortie = self.installer(["n"], lambda: False, pret=None)
        self.assertEqual(code, 1)
        self.assertTrue((self.saved / "Scripts" / "DCS-Tablette-Export.lua").exists())
        self.assertEqual(lire(self.saved / "Config" / "options.lua"), avant)
        self.assertIn("À la main", sortie)

    def test_installer_sans_ecran_propose_le_mode_essai(self):
        from tablette.ecrans_dcs import zones_actives
        code, sortie = self.installer(["o"], lambda: False, pret=None)
        self.assertEqual(code, 0)
        self.assertEqual(self.choix()["mode"], "essai")
        for x, y, l, h in zones_actives(self.saved).values():
            self.assertLessEqual(x + l, 2560)        # sur l'écran principal

    def test_installer_garde_la_configuration_du_pilote(self):
        """Ses vrais MFD (ou Helios) exportent déjà : on ne remplace rien."""
        options = self.saved / "Config" / "options.lua"
        options.write_text(lire(options).replace('"1camera"', '"Mes MFD"'), encoding="utf-8")
        (self.saved / "Config" / "MonitorSetup").mkdir()
        (self.saved / "Config" / "MonitorSetup" / "mesmfd.lua").write_text(
            "_ = function(p) return p; end;\nname = _('Mes MFD');\n"
            "LEFT_MFCD =\n{\n     x = 2560;\n     y = 0;\n     width = 600;\n     height = 600;\n}\n",
            encoding="utf-8")
        avant = lire(options)
        code, sortie = self.installer([""], lambda: False)
        self.assertEqual(code, 0)
        self.assertIn("votre configuration « Mes MFD » : LEFT_MFCD", sortie)
        self.assertFalse(self.preparer_appele)
        self.assertEqual(lire(options), avant)
        self.assertEqual(self.choix(), {"mode": "existante", "configuration": "Mes MFD"})
        self.assertFalse((self.saved / "Config" / "MonitorSetup" / "tablette.lua").exists())

    def test_installer_ecran_reel_donne_par_le_pilote(self):
        self.installer([""], lambda: False, pret="physique")
        self.assertEqual(self.choix(), {"mode": "second_ecran", "physique": True})

    # Retour d'un pilote, le 05/11/2026 : DCS et DCS.openbeta dans ses Parties
    # enregistrées, son DCS se servait du second, la tablette s'installait
    # dans le premier.
    def deux_dossiers(self) -> Path:
        """Parties enregistrées avec DCS et DCS.openbeta, chacun une copie du
        faux Saved Games/DCS. Rend leur dossier."""
        import shutil
        racine = Path(self.tmp.name) / "Parties enregistrees"
        for nom in ("DCS", "DCS.openbeta"):
            for sous in ("Scripts", "Config"):
                shutil.copytree(self.saved / sous, racine / nom / sous)
        return racine

    @staticmethod
    def lance_le(dossier: Path, heure: float) -> None:
        """DCS s'est servi de `dossier` jusqu'à `heure` : son dcs.log en date."""
        journal = dossier / "Logs" / "dcs.log"
        journal.parent.mkdir(exist_ok=True)
        journal.write_text("=== Log opened UTC\n", encoding="utf-8")
        os.utime(journal, (heure, heure))

    def test_dossier_de_dcs_celui_dont_dcs_s_est_servi_en_dernier(self):
        import json
        import shutil

        from tablette.config import dossier_saved_games
        racine = self.deux_dossiers()
        dcs, beta = racine / "DCS", racine / "DCS.openbeta"
        choix = self.saved / "installation.json"              # pas encore écrit
        self.assertEqual(dossier_saved_games(racine, choix), dcs)      # sans dcs.log : DCS
        self.lance_le(dcs, 1_700_000_000)
        self.lance_le(beta, 1_800_000_000)
        self.assertEqual(dossier_saved_games(racine, choix), beta)
        self.lance_le(dcs, 1_900_000_000)
        self.assertEqual(dossier_saved_games(racine, choix), dcs)
        # Choisi à l'installation : il l'emporte, tant qu'il existe.
        choix.write_text(json.dumps({"mode": "second_ecran", "saved_games": str(beta)}),
                         encoding="utf-8")
        self.assertEqual(dossier_saved_games(racine, choix), beta)
        shutil.rmtree(beta)
        self.assertEqual(dossier_saved_games(racine, choix), dcs)
        shutil.rmtree(dcs)
        self.assertEqual(dossier_saved_games(racine, choix), racine / "DCS")

    def test_installer_demande_lequel_des_deux_dossiers(self):
        import contextlib

        from tablette.installation import choisir_dossier
        racine = self.deux_dossiers()
        dcs, beta = racine / "DCS", racine / "DCS.openbeta"
        self.lance_le(beta, time.time())
        self.saved = beta                   # celui que donne dossier_saved_games
        # Une faute de frappe redemande ; le pilote prend l'autre.
        code, sortie = self.installer(["x", "1"], lambda: False)
        self.assertEqual(code, 0)
        self.assertIn(f"1. {dcs} — aucun lancement de DCS relevé", sortie)
        self.assertIn(f"2. {beta} — dernier lancement de DCS : ", sortie)
        self.assertIn("Lequel est celui de votre DCS ? [2]", sortie)
        self.assertIn("Le numéro d'un des dossiers : 1, 2.", sortie)
        self.assertIn(f"Dossier de DCS : {dcs}", sortie)
        self.assertTrue((dcs / "Scripts" / "DCS-Tablette-Export.lua").exists())
        self.assertFalse((beta / "Scripts" / "DCS-Tablette-Export.lua").exists())
        self.assertEqual(self.choix()["saved_games"], str(dcs))
        # Entrée : celui proposé, retenu lui aussi.
        self.installer([""], lambda: False)
        self.assertTrue((beta / "Scripts" / "DCS-Tablette-Export.lua").exists())
        self.assertEqual(self.choix()["saved_games"], str(beta))
        # Personne pour répondre : celui proposé, rien de retenu.
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(choisir_dossier(beta, lambda question: None), (beta, False))
        # Un seul dossier de DCS : pas de question.
        self.assertEqual(choisir_dossier(self.saved.parent / "ailleurs", lambda q: 1 / 0),
                         (self.saved.parent / "ailleurs", False))

    # Photo d'un pilote, 01/11/2026 : « Identifier » montrait son écran 2 à
    # gauche du principal, un peu plus bas, l'écran virtuel 3 à droite ; DCS
    # partait du 2. Essayé avec lui le 02/11 : débranché, ou remonté bords du
    # haut alignés, DCS revenu sur le principal ; redescendu, DCS reparti.
    PILOTE = ((0, 0, 2560, 1440, True, False), (2560, 0, 2560, 1440, False, True),
              (-1920, 420, 1920, 1080, False, False))

    def test_un_ecran_de_gauche_decale_est_aligne_en_haut(self):
        from tablette.installation import genants, rangement
        principal, virtuel, gauche = self.PILOTE
        self.assertEqual(rangement(self.PILOTE), [(gauche, -1920, 0)])
        # Aligné en haut, il ne gêne pas : la disposition qui a marché en vrai.
        aligne = (-1920, 0, 1920, 1080, False, False)
        self.assertEqual(genants([principal, virtuel, aligne]), [])
        # Au-dessus du principal : à gauche, aligné en haut.
        dessus = (0, -1080, 1920, 1080, False, False)
        self.assertEqual(genants([principal, virtuel, dessus]), [dessus])
        self.assertEqual(rangement([principal, virtuel, dessus]), [(dessus, -1920, 0)])
        # Sous le principal, rien ne prouve qu'il gêne : on n'y touche pas.
        self.assertEqual(genants([principal, virtuel, (0, 1440, 1920, 1080, False, False)]), [])
        # Un écran virtuel mal placé n'est pas à aligner : remettre s'en charge.
        self.assertEqual(rangement([principal, (-2560, 420, 2560, 1440, False, True)]), [])
        self.assertEqual(rangement([principal, virtuel]), [])

    def test_plusieurs_ecrans_alignes_sans_se_chevaucher_ni_changer_d_ordre(self):
        """À gauche, collés au principal ou aux écrans déjà alignés, dans le
        même ordre ; à droite de la fenêtre de DCS pour un écran qui y était."""
        from tablette.installation import rangement
        principal, virtuel = (0, 0, 2560, 1440, True, False), (2560, 0, 2560, 1440, False, True)
        proche, loin = (-1920, 0, 1920, 1080, False, False), (-3840, 300, 1920, 1080, False, False)
        self.assertEqual(rangement([principal, virtuel, proche, loin]), [(loin, -3840, 0)])
        bas = (-1920, 200, 1920, 1080, False, False)
        self.assertEqual(rangement([principal, virtuel, loin, bas]),
                         [(bas, -1920, 0), (loin, -3840, 0)])
        droite = (5120, -200, 1920, 1080, False, False)
        self.assertEqual(rangement([principal, virtuel, droite]), [(droite, 5120, 0)])

    def test_installer_propose_d_aligner_l_ecran_de_gauche(self):
        gauche = ecran("\\\\.\\DISPLAY3", "NVIDIA", "PCI", -1920, 420, 1920, 1080, 60)
        # Écran de DCS ? Entrée (le principal) ; aligner maintenant ? Entrée (oui).
        code, sortie = self.installer(["", ""], lambda: False, autres=[gauche])
        self.assertIn("3. « NVIDIA » (1920×1080, 60 Hz) — à gauche du principal, décalé en "
                      "hauteur", sortie)
        self.assertIn("aujourd'hui le n° 1 de la liste", sortie)
        self.assertIn("aligner leur bord du haut", sortie)
        self.assertTrue(self.ranger_appele)
        self.assertEqual(self.nouveau_principal, [])
        self.assertEqual(self.sans_reponse, [])            # les deux questions posées
        self.assertEqual(self.choix(), {"mode": "second_ecran", "physique": False, "ranger": True})
        # Non : rien ne bouge, la marche à suivre, et rien de retenu.
        code, sortie = self.installer(["", "n"], lambda: False, autres=[gauche])
        self.assertFalse(self.ranger_appele)
        self.assertIn("À la main", sortie)
        self.assertNotIn("ranger", self.choix())
        # Déjà aligné en haut : rien à demander.
        aligne = ecran("\\\\.\\DISPLAY3", "NVIDIA", "PCI", -1920, 0, 1920, 1080, 60)
        code, sortie = self.installer([""], lambda: False, autres=[aligne])
        self.assertNotIn("Aligner maintenant", sortie)
        self.assertEqual(self.sans_reponse, [])

    def test_installer_fait_de_l_ecran_choisi_l_ecran_principal(self):
        """Le pilote choisit l'écran de DCS par son numéro dans « Vos écrans » :
        celui de l'écran virtuel ou une faute de frappe redemandent ; un autre
        que le principal en devient le principal."""
        droite = ecran("\\\\.\\DISPLAY3", "NVIDIA", "PCI", 5120, 0, 1920, 1080, 60)
        code, sortie = self.installer(["2", "x", "3"], lambda: False, autres=[droite])
        self.assertEqual(code, 0)
        self.assertEqual(sortie.count("Le numéro d'un de vos écrans : 1, 3."), 2)
        self.assertEqual(self.nouveau_principal, [droite])
        self.assertIn("Écran principal : « NVIDIA » (1920×1080, 60 Hz).", sortie)
        self.assertTrue(self.preparer_appele)

    def test_installer_s_arrete_si_windows_refuse_l_ecran_choisi(self):
        droite = ecran("\\\\.\\DISPLAY3", "NVIDIA", "PCI", 5120, 0, 1920, 1080, 60)
        code, sortie = self.installer(["3"], lambda: False, autres=[droite],
                                      refus_principal="Windows refuse ce réglage (code -1)")
        self.assertEqual(code, 1)
        self.assertIn("Écran principal inchangé : Windows refuse ce réglage (code -1).", sortie)
        self.assertIn("En faire mon écran principal", sortie)
        self.assertFalse(self.preparer_appele)
        self.assertFalse(self.chemin_choix.exists())

    def test_l_ecran_virtuel_en_principal_fait_choisir_un_vrai_ecran(self):
        """L'écran virtuel principal, un seul écran réel : sans Entrée par
        défaut, le pilote donne le numéro du sien."""
        import contextlib

        from tablette.installation import ecran_de_dcs
        virtuel = ecran(principal=True, x=0)
        reel = ecran("\\\\.\\DISPLAY1", "AMD Radeon", "PCI", -2560, 0)
        questions, changes = [], []
        reponses = ["", "2"]
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertTrue(ecran_de_dcs([virtuel, reel],
                                         lambda q: questions.append(q) or reponses.pop(0),
                                         lambda e: changes.append(e)))
        self.assertEqual(changes, [reel])
        self.assertIn("(son numéro)", questions[0])
        self.assertIn("aujourd'hui l'écran virtuel", sortie.getvalue())


def ecran(nom="\\\\.\\DISPLAY2", carte="Virtual Display Driver",
          ident="Root\\MttVDD MONITOR\\MTT1337\\{4d36e96e}\\0000", x=2560, y=0, largeur=2560,
          hauteur=1440, frequence=240, principal=False, actif=True, modes=()):
    from tablette.ecran_virtuel import Ecran
    return Ecran(nom, carte, ident, x, y, largeur, hauteur, frequence, principal, actif,
                 tuple(modes))


# Relevés sur le poste de développement le 30/10/2026 (EnumDisplayDevices).
PRINCIPAL = ecran("\\\\.\\DISPLAY1", "AMD Radeon RX 9070 XT",
                  "PCI\\VEN_1002&DEV_7550 MONITOR\\CND3CFA\\{4d36e96e}", 0, 0, principal=True)
MODES_VDD = ((1920, 1080, 60), (1920, 1080, 240), (2560, 1440, 60), (2560, 1440, 240),
             (3840, 2160, 60))


class TestEcranVirtuel(unittest.TestCase):
    """Trouver, installer et placer l'écran virtuel, sur des écrans décrits :
    jamais ceux du poste, rien n'est installé ni déplacé."""

    def test_l_ecran_virtuel_est_reconnu_et_pas_la_carte_graphique(self):
        self.assertTrue(ecran().virtuel)
        # Virtual Desktop (VR), Parsec : écrans du pilote, jamais pris pour le nôtre.
        self.assertFalse(ecran(carte="Parsec Virtual Display Adapter", ident="").virtuel)
        self.assertFalse(ecran(carte="Virtual Desktop Monitor", ident="ROOT\\VDM").virtuel)
        self.assertFalse(PRINCIPAL.virtuel)
        self.assertFalse(ecran(carte="Generic PnP Monitor", ident="PCI\\VEN_10DE").virtuel)

    def test_ecran_virtuel_mal_place_va_a_droite_aligne_en_haut(self):
        from tablette.ecran_virtuel import planifier
        for x, y in ((-1920, 300), (2560, 200), (0, 1440)):
            p, lignes = planifier([PRINCIPAL, ecran(x=x, y=y, largeur=1920, hauteur=1080,
                                                    frequence=60, modes=MODES_VDD)])
            self.assertEqual((p.x, p.y, p.largeur, p.hauteur, p.frequence),
                             (2560, 0, 2560, 1440, 240), (x, y))
            self.assertTrue(p.a_faire)
            self.assertEqual(lignes, [])

    def test_ecran_virtuel_deja_en_place(self):
        from tablette.ecran_virtuel import planifier
        p, _ = planifier([PRINCIPAL, ecran(modes=MODES_VDD)])
        self.assertFalse(p.a_faire)
        p, _ = planifier([PRINCIPAL, ecran(actif=False, modes=MODES_VDD)])
        self.assertTrue(p.a_faire)                 # dupliqué : à remettre sur le bureau

    def test_mode_le_plus_proche_de_l_ecran_principal(self):
        from tablette.ecran_virtuel import choisir_mode
        self.assertEqual(choisir_mode(MODES_VDD, 2560, 1440, 240), (2560, 1440, 240))
        self.assertEqual(choisir_mode(MODES_VDD, 2560, 1440, 144), (2560, 1440, 240))
        # Écran large absent : même hauteur d'abord.
        self.assertEqual(choisir_mode(MODES_VDD, 3440, 1440, 60), (2560, 1440, 60))
        # Hauteur absente : moins haut plutôt que plus haut, jamais dessiné.
        self.assertEqual(choisir_mode(MODES_VDD, 2560, 1600, 60), (2560, 1440, 60))
        self.assertIsNone(choisir_mode((), 2560, 1440, 60))

    def test_un_ecran_reel_a_droite_l_ecran_virtuel_va_dessous(self):
        """Le cas courant de deux vrais écrans côte à côte."""
        from tablette.ecran_virtuel import planifier
        physique = ecran("\\\\.\\DISPLAY3", "Generic PnP Monitor", "PCI\\VEN_1002", 2560, 0,
                         1920, 1080, 60)
        p, lignes = planifier([PRINCIPAL, physique, ecran(x=-2560, modes=MODES_VDD)])
        self.assertEqual((p.x, p.y, p.largeur, p.hauteur, p.cote),
                         (0, 1440, 2560, 1440, "dessous"), lignes)
        # À gauche ou au-dessus, il ne gêne pas : l'écran virtuel va à droite.
        for x, y in ((-1920, 0), (0, -1080)):
            p, _ = planifier([PRINCIPAL, ecran(x=x, y=y, largeur=1920, hauteur=1080,
                                               carte="Generic PnP Monitor", ident="PCI"),
                              ecran(x=0, y=1440, modes=MODES_VDD)])
            self.assertEqual((p.x, p.y, p.cote), (2560, 0, "droite"))

    def test_droite_et_dessous_pris_on_dit_lesquels(self):
        from tablette.ecran_virtuel import planifier
        droite = ecran("\\\\.\\DISPLAY3", "Dell", "PCI", 2560, 0, 1920, 1080, 60)
        dessous = ecran("\\\\.\\DISPLAY4", "Tactile", "PCI", 0, 1440, 1920, 1080, 60)
        p, lignes = planifier([PRINCIPAL, droite, dessous, ecran(x=-2560, modes=MODES_VDD)])
        self.assertIsNone(p)
        texte = " ".join(lignes)
        self.assertIn("Dell", texte)
        self.assertIn("Tactile", texte)
        self.assertIn("--essai", texte)

    def test_la_fenetre_de_dcs_ne_couvre_jamais_un_autre_ecran(self):
        """Un écran réel sous le principal ET un écran virtuel plus haut que le
        principal à droite : la fenêtre de DCS (5120 × 1600) mordrait sur le
        réel ; le virtuel est ramené à la hauteur du principal."""
        from tablette.ecran_virtuel import planifier
        dessous = ecran("\\\\.\\DISPLAY4", "Tactile", "PCI", 0, 1440, 1920, 1080, 60)
        p, _ = planifier([PRINCIPAL, dessous,
                          ecran(largeur=2560, hauteur=1600, modes=MODES_VDD + ((2560, 1600, 60),))])
        self.assertEqual((p.x, p.y, p.hauteur), (2560, 0, 1440))

    def test_dessous_la_largeur_compte(self):
        """Principal 3440 × 1440 et écran virtuel sans ce mode : dessous, on
        garde la largeur (une fenêtre plus large qu'eux tomberait à côté)."""
        from tablette.ecran_virtuel import choisir_mode
        modes = ((2560, 1440, 60), (3440, 1080, 60), (3840, 2160, 60))
        self.assertEqual(choisir_mode(modes, 3440, 1440, 60, "droite"), (2560, 1440, 60))
        self.assertEqual(choisir_mode(modes, 3440, 1440, 60, "dessous"), (3440, 1080, 60))

    def test_remis_dessous_dit_ou(self):
        from tablette.ecran_virtuel import remettre
        reel = ecran("\\\\.\\DISPLAY3", "Dell", "PCI", 2560, 0, 1920, 1080, 60)
        listes = [[PRINCIPAL, reel, ecran(x=-2560, modes=MODES_VDD)]] * 2 + [
            [PRINCIPAL, reel, ecran(x=0, y=1440, modes=MODES_VDD)]]
        etat, detail, _ = remettre(True, lister=lambda: listes.pop(0) if len(listes) > 1
                                   else listes[0], etendre=lambda: True,
                                   appliquer=lambda p: None, attendre=lambda s: None)
        self.assertEqual(etat, "repare")
        self.assertIn("placé", detail)
        self.assertIn("sous le principal", detail)

    def test_supports_jamais_un_ecran_reel_sans_accord(self):
        from tablette.installation import supports, support_ecrans
        principal = (0, 0, 2560, 1440, True, False)
        reel_droite = (2560, 0, 1920, 1080, False, False)
        virtuel_dessous = (0, 1440, 2560, 1440, False, True)
        self.assertEqual([t[1] for t in supports([principal, reel_droite], physique=False)], [])
        self.assertEqual([t[1] for t in supports([principal, reel_droite], physique=True)],
                         ["droite"])
        self.assertEqual(support_ecrans([principal, reel_droite, virtuel_dessous], False, False),
                         ((0, 1440, 2560, 1440), (2560, 2880)))
        # Inconnu (relevé sans le savoir, versions d'avant) : pris, comme avant.
        self.assertEqual(support_ecrans([principal[:5], reel_droite[:5]], False),
                         ((2560, 0, 1920, 1080), (4480, 1440)))

    def test_ecrans_du_cockpit_sous_le_principal(self):
        from tablette.ecrans_dcs import zone_kneeboard
        from tablette.installation import configurer_ecrans
        from tablette.ecrans_dcs import options_affichage, zones_actives
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        saved = Path(tmp.name)
        (saved / "Config").mkdir()
        (saved / "Config" / "options.lua").write_text(
            '\t\t["aspect"] = 1.7777777777778,\n\t\t["fullScreen"] = true,\n'
            '\t\t["height"] = 1440,\n\t\t["multiMonitorSetup"] = "1camera",\n'
            '\t\t["width"] = 2560,\n', encoding="utf-8")
        ecrans = [(0, 0, 2560, 1440, True, False), (2560, 0, 1920, 1080, False, False),
                  (0, 1440, 2560, 1440, False, True)]
        complet, lignes = configurer_ecrans(saved, ecrans=ecrans, ouvert=lambda: False,
                                            physique=False)
        self.assertTrue(complet, lignes)
        self.assertEqual(options_affichage(saved), ("tablette", 2560, 2880))
        kx, ky, kl, kh = zone_kneeboard(2560, 2880)
        for nom, (x, y, l, h) in zones_actives(saved).items():
            self.assertTrue(y >= 1440 and y + h <= 2880 and x + l <= 2560, nom)   # sur le virtuel
            self.assertLessEqual(x + l, kx - 32, nom)                           # pas sous le kneeboard

    def test_ecran_principal_virtuel(self):
        from tablette.ecran_virtuel import planifier
        p, lignes = planifier([ecran(x=0, principal=True),
                               ecran("\\\\.\\DISPLAY1", "AMD Radeon RX 9070 XT", "PCI", 2560, 0)])
        self.assertIsNone(p)
        self.assertIn("En faire mon écran principal", "\n".join(lignes))

    def test_reglages_du_pilote_completes_sans_rien_retirer(self):
        from xml.etree import ElementTree

        from tablette.ecran_virtuel import reglages_vdd
        livre = ("<?xml version='1.0' encoding='utf-8'?>\n<vdd_settings>\n"
                 "<monitors><count>1</count></monitors>\n<global>\n"
                 "<!--refresh rates-->\n<g_refresh_rate>60</g_refresh_rate>\n"
                 "<g_refresh_rate>244</g_refresh_rate>\n</global>\n<resolutions>\n"
                 "<resolution><width>2560</width><height>1440</height>"
                 "<refresh_rate>30</refresh_rate></resolution>\n</resolutions>\n"
                 "<options><HardwareCursor>true</HardwareCursor></options>\n</vdd_settings>\n")
        texte = reglages_vdd(livre, 3440, 1440, 240)
        racine = ElementTree.fromstring(texte)
        self.assertEqual([g.text for g in racine.iter("g_refresh_rate")], ["60", "244", "240"])
        self.assertEqual([(r.findtext("width"), r.findtext("height"))
                          for r in racine.iter("resolution")],
                         [("2560", "1440"), ("3440", "1440")])
        self.assertEqual(racine.findtext("monitors/count"), "1")
        self.assertEqual(racine.findtext("options/HardwareCursor"), "true")
        self.assertIn("<!--refresh rates-->", texte)
        self.assertEqual(reglages_vdd(texte, 3440, 1440, 240), texte)      # une seule fois
        self.assertEqual(reglages_vdd(livre, 2560, 1440, 60).count("<resolution>"), 1)

    def preparer(self, listes, reponse="", code=0, refus=None):
        """`preparer` avec des écrans joués d'avance : `listes` est ce que
        Windows rend à chaque relevé, la dernière se répète."""
        from tablette.ecran_virtuel import preparer
        listes, appels = list(listes), {"installer": [], "appliquer": [], "etendre": 0}
        lignes = []

        def lister():
            return listes.pop(0) if len(listes) > 1 else listes[0]

        def installer(mode):
            appels["installer"].append(mode)
            return code, ["journal du pilote"]

        def appliquer(p):
            appels["appliquer"].append((p.x, p.y, p.largeur, p.hauteur, p.frequence))
            return refus

        def etendre():
            appels["etendre"] += 1
            return True

        pret = preparer(lignes.append, lambda q: reponse, lister=lister, etendre=etendre,
                        appliquer=appliquer, installer=installer, attendre=lambda s: None)
        return pret, appels, "\n".join(lignes)

    def test_sans_ecran_virtuel_et_sans_accord_rien_n_est_installe(self):
        for reponse in ("n", None):                 # refus, ou pas de console
            pret, appels, texte = self.preparer([[PRINCIPAL]], reponse=reponse)
            self.assertFalse(pret)
            self.assertEqual(appels["installer"], [])
            self.assertIn("Virtual Display Driver", texte)
            self.assertIn("À la main", texte)

    def test_installe_puis_place_au_mode_du_principal(self):
        place = ecran(modes=MODES_VDD)
        pret, appels, texte = self.preparer(
            [[PRINCIPAL], [PRINCIPAL], [PRINCIPAL, ecran(x=-1920, largeur=1920, hauteur=1080,
                                                         frequence=60, modes=MODES_VDD)],
             [PRINCIPAL, place]])
        self.assertTrue(pret, texte)
        self.assertEqual(appels["installer"], [(2560, 1440, 240)])
        self.assertEqual(appels["appliquer"], [(2560, 0, 2560, 1440, 240)])
        self.assertIn("journal du pilote", texte)
        self.assertIn("placé", texte)

    def test_installation_ratee_dit_quoi_faire_a_la_main(self):
        from tablette.ecran_virtuel import REFUS_UAC
        pret, appels, texte = self.preparer([[PRINCIPAL]], code=REFUS_UAC)
        self.assertFalse(pret)
        self.assertEqual(appels["appliquer"], [])
        self.assertIn("À la main", texte)

    def test_pilote_installe_mais_pas_d_ecran(self):
        pret, _, texte = self.preparer([[PRINCIPAL]])
        self.assertFalse(pret)
        self.assertIn("Redémarrer le PC", texte)

    def test_ecran_duplique_remis_en_etendu(self):
        pret, appels, _ = self.preparer(
            [[PRINCIPAL, ecran(actif=False, x=0, y=0, largeur=0, hauteur=0, modes=MODES_VDD)],
             [PRINCIPAL, ecran(x=-2560, modes=MODES_VDD)], [PRINCIPAL, ecran(modes=MODES_VDD)]])
        self.assertTrue(pret)
        self.assertEqual(appels["etendre"], 1)
        self.assertEqual(appels["appliquer"], [(2560, 0, 2560, 1440, 240)])

    def test_deja_en_place_rien_ne_bouge(self):
        pret, appels, texte = self.preparer([[PRINCIPAL, ecran(modes=MODES_VDD)]])
        self.assertTrue(pret)
        self.assertEqual((appels["installer"], appels["appliquer"], appels["etendre"]),
                         ([], [], 0))
        self.assertIn("déjà en place", texte)

    def test_un_ecran_reel_a_droite_n_est_pris_qu_avec_l_accord_du_pilote(self):
        factice = ecran(carte="Generic PnP Monitor", ident="PCI\\VEN_1002", largeur=1920,
                        hauteur=1080, frequence=60)
        pret, appels, texte = self.preparer([[PRINCIPAL, factice]], reponse="o")
        self.assertEqual(pret, "physique")
        self.assertEqual(appels["installer"], [])
        self.assertIn("personne ne le regarde", texte)
        # Entrée seule : c'est non, l'écran reste au pilote et on propose l'écran virtuel.
        pret, appels, texte = self.preparer([[PRINCIPAL, factice]], reponse="")
        self.assertEqual(appels["installer"], [(2560, 1440, 240)])
        self.assertIn("Cet écran reste à vous", texte)

    def test_windows_refuse_le_placement(self):
        pret, _, texte = self.preparer([[PRINCIPAL, ecran(x=-2560, modes=MODES_VDD)]],
                                       refus="Windows refuse ce réglage (code -2)")
        self.assertFalse(pret)
        self.assertIn("Paramètres → Système → Écran", texte)

    def test_placement_non_garde_par_windows(self):
        pret, _, texte = self.preparer([[PRINCIPAL, ecran(x=-2560, modes=MODES_VDD)]])
        self.assertFalse(pret)
        self.assertIn("pas gardé", texte)


class TestVideo(unittest.TestCase):
    """La capture est remplacée par une fausse : on vérifie ce qu'on en fait."""

    def setUp(self):
        from PIL import Image

        from tablette.ecrans_dcs import NOM_FICHIER, disposition_essai, generer

        self.Image = Image
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.saved = Path(self.tmp.name)
        (self.saved / "Config" / "MonitorSetup").mkdir(parents=True)
        (self.saved / "Config" / "MonitorSetup" / NOM_FICHIER).write_text(
            generer((0, 0, 2560, 1440), disposition_essai(2560, 1440), "test"),
            encoding="ascii")
        (self.saved / "Config" / "options.lua").write_text(
            '["height"] = 1440,\n["multiMonitorSetup"] = "tablette",\n'
            '["width"] = 2560,\n', encoding="utf-8")
        self.taille = (2560, 1440)
        self.absente = False
        self.captures = 0
        self.couleur = (40, 200, 60)      # le fond de l'écran exporté
        self.cockpit = (150, 150, 150)    # le liseré que DCS laisse autour
        self.vue = (90, 90, 90)           # le reste de la fenêtre
        self.instant = 0.0
        self.lancement = None             # DCS « lancé » : heure, ou None
        self.appareil = None              # celui que DCS pilote

    def tearDown(self):
        self.tmp.cleanup()

    def video(self):
        from PIL import ImageDraw

        from tablette.copie import decouper
        from tablette.ecrans_dcs import disposition_essai
        from tablette.video import Video

        def capturer(zones):
            self.captures += 1
            self.dernieres = set(zones)
            if self.absente:
                return None
            fenetre = self.Image.new("RGB", self.taille, self.vue)
            dessin = ImageDraw.Draw(fenetre)
            for x, y, l, h in disposition_essai(2560, 1440).values():
                dessin.rectangle((x, y, x + l - 1, y + h - 1), fill=self.couleur,
                                 outline=self.cockpit, width=4)
            return decouper(fenetre, zones)

        return Video(self.saved, capturer=capturer, lancement=lambda: self.lancement,
                     horloge=lambda: self.instant, appareil=lambda: self.appareil)

    def decoder(self, donnees):
        import io
        self.assertEqual(donnees[:3], b"\xff\xd8\xff")
        return self.Image.open(io.BytesIO(donnees)).convert("RGB")

    def test_zones_de_l_appareil_pilote(self):
        """Le Kiowa a ses zones 4:3 (reconfigure_for_unit) : la capture prend
        celles de l'appareil que DCS pilote, et suit quand il change. Image
        du Kiowa entière : photo en 1.12.0, rognée, elle perdait la première
        lettre de ses libellés et le haut de sa ligne du haut."""
        from tablette.ecrans_dcs import NOM_FICHIER, disposition_essai, generer
        from tablette.video import PasDImage
        forme = appareils.formes()["OH58D"]
        (self.saved / "Config" / "MonitorSetup" / NOM_FICHIER).write_text(
            generer((0, 0, 2560, 1440), disposition_essai(2560, 1440), "test",
                    {"OH58D": disposition_essai(2560, 1440, forme)}), encoding="ascii")
        video = self.video()
        self.assertEqual(self.decoder(video.image("LEFT_MFCD")).size, (468, 468))
        self.appareil, self.instant = "OH58D", 1.0
        self.assertEqual(self.decoder(video.image("LEFT_MFCD")).size, (480, 360))
        with self.assertRaises(PasDImage):
            video.image("CENTER_MFCD")                 # le Kiowa n'en a pas
        self.appareil, self.instant = "FA-18C_hornet", 2.0
        self.assertEqual(self.decoder(video.image("LEFT_MFCD")).size, (468, 468))

    def test_ecran_decoupe_sans_le_liseré_du_cockpit(self):
        image = self.decoder(self.video().image("LEFT_MFCD"))
        self.assertEqual(image.size, (468, 468))          # 6 px rognés par bord
        for coin in ((0, 0), (467, 0), (0, 467), (467, 467)):
            r, v, b = image.getpixel(coin)
            self.assertLess(abs(v - 200) + abs(r - 40), 40, coin)

    def test_une_copie_sert_tous_les_ecrans_affiches(self):
        video = self.video()
        for viewport in ("LEFT_MFCD", "RIGHT_MFCD", "CENTER_MFCD"):
            video.image(viewport)              # la page démarre : chacun se présente
        self.instant += 0.1
        self.captures = 0
        for viewport in ("LEFT_MFCD", "RIGHT_MFCD", "CENTER_MFCD", "LEFT_MFCD"):
            video.image(viewport)
        self.assertEqual(self.captures, 1)

    def test_seuls_les_ecrans_affiches_sont_copies(self):
        video = self.video()
        video.image("CENTER_MFCD")             # l'AMPCD, affiché un moment…
        for _ in range(3):                     # …puis la page passe aux deux DDI
            self.instant += 0.6
            video.image("LEFT_MFCD")
            video.image("RIGHT_MFCD")
        self.assertEqual(self.dernieres, {"LEFT_MFCD", "RIGHT_MFCD"})

    def test_temoin_copie_seulement_pour_un_ecran_noir(self):
        video = self.video()
        video.image("LEFT_MFCD")
        self.assertEqual(self.captures, 1)
        self.couleur = self.cockpit = (0, 0, 0)
        self.instant += 0.1
        video.image("LEFT_MFCD")
        self.assertEqual(self.captures, 3)     # la copie, puis le témoin
        self.assertEqual(self.dernieres, {"TEMOIN"})

    def test_ecran_eteint_servi_mais_capture_aveugle_signalee(self):
        from tablette.video import PasDImage
        self.couleur = self.cockpit = (0, 0, 0)
        self.decoder(self.video().image("CENTER_MFCD"))
        self.vue = (0, 0, 0)
        with self.assertRaises(PasDImage) as e:
            self.video().image("CENTER_MFCD")
        self.assertIn("Plein écran", str(e.exception))

    def test_raisons_sans_image(self):
        from tablette.video import PasDImage
        self.absente = True
        with self.assertRaises(PasDImage) as e:
            self.video().image("LEFT_MFCD")
        self.assertIn("pas lancé", str(e.exception))
        self.absente = False
        # Configuration d'écrans qui ne correspond plus à la fenêtre.
        from tablette.ecrans_dcs import NOM_FICHIER, generer
        (self.saved / "Config" / "MonitorSetup" / NOM_FICHIER).write_text(
            generer((0, 0, 2560, 1440), {"RIGHT_MFCD": (0, 1440, 800, 800)}, "test"),
            encoding="ascii")
        with self.assertRaises(PasDImage) as e:
            self.video().image("RIGHT_MFCD")
        self.assertIn("sort de la fenêtre", str(e.exception))

    def test_configuration_reecrite_apres_le_lancement_de_dcs(self):
        """Vu en vrai : réécrite pendant que DCS tournait, la configuration ne
        disait plus où DCS dessinait, et l'iPad montrait n'importe quoi."""
        import os

        from tablette.ecrans_dcs import NOM_FICHIER
        from tablette.video import PasDImage
        fichier = self.saved / "Config" / "MonitorSetup" / NOM_FICHIER
        os.utime(fichier, (1_000_000, 1_000_000))
        self.lancement = 2_000_000.0                    # DCS lancé après : bon
        self.video().image("LEFT_MFCD")
        self.lancement = 500_000.0                      # DCS lancé avant : non
        with self.assertRaises(PasDImage) as e:
            self.video().image("LEFT_MFCD")
        self.assertIn("relance DCS", str(e.exception))

    def test_fenetre_plus_petite_que_la_resolution_reglee(self):
        """Vu en vrai : DCS réglé en 2560 × 2240 sur un écran de 1440 de haut
        garde une fenêtre de 2560 × 1440 ; le dire tel quel."""
        from tablette.video import PasDImage
        (self.saved / "Config" / "options.lua").write_text(
            '["height"] = 2240,\n["multiMonitorSetup"] = "tablette",\n'
            '["width"] = 2560,\n', encoding="utf-8")
        from tablette.ecrans_dcs import NOM_FICHIER, generer
        (self.saved / "Config" / "MonitorSetup" / NOM_FICHIER).write_text(
            generer((0, 0, 2560, 1440), {"LEFT_MFCD": (0, 1440, 800, 800)}, "test"),
            encoding="ascii")
        with self.assertRaises(PasDImage) as e:
            self.video().image("LEFT_MFCD")
        self.assertIn("réglé en 2560 × 2240 mais sa fenêtre ne fait que 2560 × 1440",
                      str(e.exception))


class TestKneeboardDCS(unittest.TestCase):
    """Écran virtuel à droite : DCS ouvre le kneeboard sur lui, on le capture."""

    def setUp(self):
        from PIL import Image

        from tablette.ecrans_dcs import NOM_FICHIER, disposition_second_ecran, generer

        self.Image = Image
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.saved = Path(self.tmp.name)
        (self.saved / "Config" / "MonitorSetup").mkdir(parents=True)
        self.zones = disposition_second_ecran(2560, 1440, 2560, 1440)
        (self.saved / "Config" / "MonitorSetup" / NOM_FICHIER).write_text(
            generer((0, 0, 2560, 1440), self.zones, "test"), encoding="ascii")
        (self.saved / "Config" / "options.lua").write_text(
            '["height"] = 1440,\n["multiMonitorSetup"] = "tablette",\n'
            '["width"] = 5120,\n', encoding="utf-8")
        self.ouvert = True

    def tearDown(self):
        self.tmp.cleanup()

    def video(self):
        from PIL import ImageDraw

        from tablette.copie import decouper
        from tablette.ecrans_dcs import zone_kneeboard
        from tablette.video import Video

        def capturer(zones):
            fenetre = self.Image.new("RGB", (5120, 1440), (0, 0, 0))
            dessin = ImageDraw.Draw(fenetre)
            dessin.rectangle((0, 0, 2559, 1439), fill=(90, 90, 90))      # la vue
            for x, y, l, h in self.zones.values():
                dessin.rectangle((x, y, x + l - 1, y + h - 1), fill=(40, 200, 60))
            if self.ouvert:
                x, y, l, h = zone_kneeboard(5120, 1440)
                dessin.rectangle((x, y, x + l - 1, y + h - 1), fill=(250, 240, 150))
            return decouper(fenetre, zones)

        return Video(self.saved, capturer=capturer, lancement=lambda: None)

    def test_page_ouverte_capturee_entiere(self):
        page = self.video().kneeboard()
        self.assertEqual(page.size, (720, 1084))
        self.assertEqual(page.getpixel((360, 540)), (250, 240, 150))

    def test_kneeboard_ferme_dit_comment_l_ouvrir(self):
        from tablette.video import PasDImage
        self.ouvert = False
        with self.assertRaises(PasDImage) as e:
            self.video().image("KNEEBOARD")
        self.assertIn("RShift+K", str(e.exception))

    def test_ecran_debordant_ne_fait_pas_croire_le_kneeboard_ouvert(self):
        """Vu en vrai : avec l'ancienne disposition encore chargée par DCS, le
        DDI droit couvrait le haut de la zone ; le miroir montrait ce DDI."""
        from tablette.video import PasDImage
        self.ouvert = False
        self.zones["RIGHT_MFCD"] = (4266, 0, 853, 853)
        with self.assertRaises(PasDImage):
            self.video().kneeboard()

    def test_les_ddi_restent_intacts_kneeboard_ouvert(self):
        import io
        image = self.Image.open(io.BytesIO(self.video().image("RIGHT_MFCD")))
        r, v, b = image.convert("RGB").getpixel((image.width - 2, image.height - 2))
        self.assertLess(abs(v - 200) + abs(r - 40), 40)


class TestMiroir(unittest.TestCase):
    def test_miroir_seulement_si_le_kneeboard_quitte_l_ecran_principal(self):
        from tablette.ecrans_dcs import zone_kneeboard
        from tablette.miroir import sort_de_l_ecran_principal
        principal = (0, 0, 2560, 1440)
        self.assertTrue(sort_de_l_ecran_principal(zone_kneeboard(5120, 1440), principal))
        self.assertFalse(sort_de_l_ecran_principal(zone_kneeboard(2560, 1440), principal))
        # Écran virtuel dessous : à cheval sur les deux, le miroir aussi.
        self.assertTrue(sort_de_l_ecran_principal(zone_kneeboard(2560, 2880), principal))

    def test_temoin_dans_la_vue_principale_quel_que_soit_le_cote(self):
        from tablette.copie import zone_temoin
        for taille, principal in (((5120, 1440), (0, 0, 2560, 1440)),
                                  ((2560, 2880), (0, 0, 2560, 1440)),
                                  ((2560, 1440), (0, 0, 2560, 1440))):
            x, y, l, h = zone_temoin(taille)
            px, py, pl, ph = principal
            self.assertTrue(px <= x and x + l <= px + pl and py <= y and y + h <= py + ph, taille)

    def test_place_la_ou_dcs_l_aurait_mis_sur_un_ecran_unique(self):
        from tablette.ecrans_dcs import zone_kneeboard
        from tablette.miroir import place_miroir
        self.assertEqual(place_miroir((0, 0, 2560, 1440), (720, 1084)),
                         zone_kneeboard(2560, 1440))
        # Barre des tâches de 48 px en bas : le miroir se pose au-dessus.
        self.assertEqual(place_miroir((0, 0, 2560, 1392), (720, 1084)),
                         (1840, 308, 720, 1084))

    def test_kneeboard_rendu_au_pc_quand_la_tablette_se_tait(self):
        from tablette.miroir import AffichageKneeboard, Miroir
        maintenant = [100.0]
        affichage = AffichageKneeboard(horloge=lambda: maintenant[0])
        miroir = Miroir(video=None, saved_games=Path("."), affichage=affichage)
        self.assertTrue(miroir._sur_pc())
        affichage.choisir("tablette")
        self.assertFalse(miroir._sur_pc())
        maintenant[0] += 9
        self.assertEqual(affichage.effectif(), "tablette")
        maintenant[0] += 2                  # 11 s sans nouvelles de la tablette
        self.assertEqual(affichage.effectif(), "pc")
        affichage.choisir("ailleurs")       # ignoré
        self.assertEqual(affichage.effectif(), "pc")


class FauxLua:
    """Joue le rôle de DCS-Tablette-Export.lua sur des ports éphémères."""

    def __init__(self):
        self.ecoute = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.ecoute.bind(("127.0.0.1", 0))
        self.ecoute.settimeout(2)
        self.port = self.ecoute.getsockname()[1]

    def recevoir(self) -> str:
        return self.ecoute.recvfrom(64)[0].decode("ascii")

    def annoncer(self, port_etat: int, nom: str) -> None:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(f"etat {nom}".encode(), ("127.0.0.1", port_etat))
        s.close()

    def fermer(self):
        self.ecoute.close()


class TestApiTablette(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        from tablette.dcs import PontDCS

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.saved = Path(self.tmp.name)
        self.lua = FauxLua()
        self.pont = PontDCS(port_ordres=self.lua.port, port_etat=0)
        self.pont.demarrer()
        # Annotations et bloc-notes : dans le dossier du test, jamais dans le
        # vrai %LOCALAPPDATA%.
        cfg = Config(saved_games=self.saved, donnees=self.saved / "DCS-Tablette")
        self.dossier_dcs = None             # le DCS du poste n'entre pas dans les tests
        self.client = TestClient(create_app(cfg, self.pont,
                                            dossier_dcs=lambda: self.dossier_dcs))

    def tearDown(self):
        self.pont.arreter()
        self.lua.fermer()
        self.tmp.cleanup()

    def bouton(self, ecran, bouton, enfonce=True, **autres):
        return self.client.post("/api/bouton", json={"ecran": ecran, "bouton": bouton,
                                                     "enfonce": enfonce, **autres})

    def piloter(self, nom):
        """Fait annoncer `nom` par le faux script, et attend que le serveur suive."""
        self.lua.annoncer(self.pont.port_etat, nom)
        for _ in range(100):
            if self.client.get("/api/etat").json()["dcs"]["appareil"] == nom:
                return
            time.sleep(0.02)
        self.fail(f"{nom} jamais annoncé")

    def silence(self):
        self.lua.ecoute.settimeout(0.3)
        with self.assertRaises(socket.timeout):
            self.lua.recevoir()

    def test_appareil_choisi_a_la_main_et_garde_fou(self):
        """Le menu de la tablette (cookie) prépare la page avant la mission ;
        mais rien ne part vers un DCS qui pilote autre chose : l'OSB 1 du MFD
        droit du F-16 y serait l'A/P de l'UFC du Hornet."""
        self.assertIn("ah64d", [p["id"] for p in self.client.get("/api/profils").json()])
        self.client.cookies.set("tablette_appareil", "ah64d")
        self.assertEqual(self.client.get("/api/profil").json()["id"], "ah64d")
        e = self.client.get("/api/etat").json()
        self.assertEqual((e["profil"], e["choisi"], e["ailleurs"]), ("ah64d", True, None))

        self.piloter("FA-18C_hornet")
        e = self.client.get("/api/etat").json()
        self.assertEqual((e["profil"], e["ailleurs"]), ("ah64d", "F/A-18C Hornet"))
        r = self.bouton("mpd_gauche", "T1")
        self.assertEqual(r.status_code, 409)
        self.assertIn("boutons coupés", r.json()["detail"])
        self.silence()

        self.piloter("AH-64D_BLK_II")
        self.assertEqual(self.bouton("mpd_gauche", "T1").json(), {"envoye": True})
        self.assertEqual(self.lua.recevoir(), "42 3001 1")

        # Hornet choisi, F-16 piloté : l'UFC non plus ne part pas.
        self.client.cookies.set("tablette_appareil", "fa18c")
        self.piloter("F-16C_50")
        self.assertEqual(self.client.post("/api/ufc", json={"touche": "AP", "enfonce": True})
                         .status_code, 409)
        self.silence()
        # Auto : la page suit de nouveau DCS.
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/api/profil").json()["id"], "f16c")

    def test_chaque_appareil_d_un_profil_commun_dans_le_menu(self):
        """Retour d'un pilote, 10/11/2026 : « Appareil FC3 » choisi à la main
        chargeait toujours le Su-25T, et le Mirage F1 le seul F1CE ; le
        kneeboard du Su-27 ou du F1EE restait inaccessible sans DCS."""
        profils = {p["id"]: p for p in self.client.get("/api/profils").json()}
        fc3 = [v["id"] for v in profils["fc3"]["variantes"]]
        self.assertIn("fc3:Su-27", fc3)
        self.assertIn("fc3:J-11A", fc3)
        self.assertIn("mirage_f1:Mirage-F1EE", [v["id"] for v in profils["mirage_f1"]["variantes"]])
        self.assertEqual(profils["fa18c"]["variantes"], [])        # un seul appareil
        self.client.cookies.set("tablette_appareil", "fc3:Su-27")
        e = self.client.get("/api/etat").json()
        self.assertEqual((e["profil"], e["appareil"], e["choisi"]), ("fc3", "Su-27", True))
        # Le kneeboard de l'avion : celui du Su-27, pas du Su-25T.
        (self.saved / "Kneeboard" / "Su-27").mkdir(parents=True)
        (self.saved / "Kneeboard" / "Su-27" / "carte.png").write_bytes(PNG)
        carnets = self.client.get("/api/kneeboard").json()
        self.assertEqual([(c["id"], c["pages"]) for c in carnets], [("avion", 1), ("bloc", 1)])
        # Un ancien choix (« fc3 », avant les variantes) : le premier, comme avant.
        self.client.cookies.set("tablette_appareil", "fc3")
        self.assertEqual(self.client.get("/api/etat").json()["appareil"], "Su-25T")
        # Une variante inconnue : le premier aussi, jamais une erreur.
        self.client.cookies.set("tablette_appareil", "fc3:Su-99")
        self.assertEqual(self.client.get("/api/etat").json()["appareil"], "Su-25T")

    def test_coins_des_ecrans_selon_l_appareil(self):
        """Arrondis mesurés sur le Hornet seulement ; l'Apache est quasi carré."""
        hornet = appareils.profil_par_id("fa18c").description()["ecrans"]
        apache = appareils.profil_par_id("ah64d").description()["ecrans"]
        self.assertEqual({e["arrondi"] for e in hornet}, {0.17})
        self.assertTrue(all(e["arrondi"] <= 0.02 for e in apache))

    def test_page_installable_sur_l_ecran_d_accueil(self):
        """Android lit le manifeste, iOS l'icône 180 : nom, icône, plein écran."""
        page = self.client.get("/").text
        self.assertIn('href="/manifest.webmanifest"', page)
        self.assertIn('href="/icone-180.png"', page)
        manifeste = self.client.get("/manifest.webmanifest").json()
        self.assertEqual(manifeste["display"], "fullscreen")
        for icone in manifeste["icons"] + [{"src": "/icone-180.png"}]:
            r = self.client.get(icone["src"])
            self.assertEqual(r.status_code, 200, icone["src"])
            self.assertTrue(r.content.startswith(b"\x89PNG"), icone["src"])
        self.assertEqual(self.client.get("/icone-64.png").status_code, 404)

    def test_appui_puis_relachement_arrivent_au_script(self):
        self.assertEqual(self.bouton("ddi_gauche", "18").json(), {"envoye": True})
        self.assertEqual(self.lua.recevoir(), "35 3028 1")
        self.bouton("ddi_gauche", "18", enfonce=False)
        self.assertEqual(self.lua.recevoir(), "35 3028 0")

    def test_chaque_appui_est_ecrit_dans_le_journal(self):
        with self.assertLogs("tablette", level="INFO") as journal:
            self.bouton("ddi_droit", "7")
        self.lua.recevoir()
        self.assertEqual(len(journal.output), 1)
        # Sans annonce du script, l'ordre part mais personne ne l'écoute.
        self.assertIn("DDI droit 7 enfoncé — DCS ne répond pas", journal.output[0])

    def test_ampcd_et_ddi_droit(self):
        self.bouton("ampcd", "1")
        self.assertEqual(self.lua.recevoir(), "37 3011 1")
        self.bouton("ddi_droit", "20")
        self.assertEqual(self.lua.recevoir(), "36 3030 1")

    def test_ordres_invalides_refuses_sans_rien_envoyer(self):
        self.assertEqual(self.bouton("hud", "1").status_code, 404)
        for b in ("0", "21", "x", None):
            self.assertEqual(self.bouton("ddi_gauche", b).status_code, 422, b)
        self.silence()

    def test_le_profil_suit_l_appareil_et_le_siege(self):
        self.assertEqual(self.client.get("/api/profil").json()["id"], "fa18c")
        self.piloter("AH-64D_BLK_II")
        profil = self.client.get("/api/profil").json()
        self.assertEqual((profil["id"], profil["sieges"]), ("ah64d", ["pilote", "cpg"]))
        self.assertEqual([e["id"] for e in profil["ecrans"]], ["mpd_gauche", "mpd_droit", "tedac"])
        self.bouton("mpd_gauche", "T1", siege="cpg")
        self.assertEqual(self.lua.recevoir(), "44 3001 1")
        self.bouton("mpd_droit", "M", siege="pilote")       # « M » est B1
        self.bouton("mpd_droit", "B1", siege="pilote")
        self.assertEqual(self.lua.recevoir(), "43 3018 1")
        # Les écrans du Hornet n'existent plus : rien ne part.
        self.assertEqual(self.bouton("ddi_gauche", "18").status_code, 404)
        self.assertEqual(self.client.get("/api/planche").status_code, 404)
        self.client.post("/api/kneeboard/dcs/page", json={"sens": 1})
        self.assertEqual(self.lua.recevoir(), "84 3001 1")
        # Le dernier profil reste quand DCS se tait.
        self.lua.annoncer(self.pont.port_etat, "-")
        time.sleep(0.1)
        self.assertEqual(self.client.get("/api/profil").json()["id"], "ah64d")

    def test_appareil_sans_page_de_kneeboard_sure(self):
        self.piloter("F-16C_50")
        r = self.client.post("/api/kneeboard/dcs/page", json={"sens": 1})
        self.assertEqual(r.status_code, 409)
        self.silence()
        self.piloter("Christen Eagle II")
        profil = self.client.get("/api/profil").json()
        self.assertEqual((profil["id"], profil["ecrans"]), ("generique", []))

    def test_planche_du_hornet(self):
        self.lua.annoncer(self.pont.port_etat, "FA-18C_hornet")
        envoi = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        envoi.sendto(("ind 6\n" + TestPlanche.TEXTE_UFC).encode(),
                     ("127.0.0.1", self.pont.port_etat))
        envoi.sendto(b"arg 217=0.586 13=1.0", ("127.0.0.1", self.pont.port_etat))
        envoi.close()
        for _ in range(100):
            d = self.client.get("/api/planche").json()
            if d["ufc"] and d["instruments"]:
                break
            time.sleep(0.02)
        self.assertEqual(d["ufc"]["bloc"][2], "  127.500")
        self.assertEqual(d["instruments"]["badin"]["valeur"], 200.0)
        self.assertTrue(d["voyants"]["MASTER CAUTION"])
        self.assertIsNone(d["ifei"])                      # rien reçu : rien inventé

    def test_touches_et_molettes_de_l_ufc(self):
        self.client.post("/api/ufc", json={"touche": "ENT", "enfonce": True})
        self.assertEqual(self.lua.recevoir(), "25 3029 1")
        self.client.post("/api/ufc", json={"touche": "COMM1", "sens": -1})
        self.assertEqual(self.lua.recevoir(), "25 3033 -0.2")
        self.assertEqual(self.client.post("/api/ufc", json={"touche": "HUD"}).status_code, 404)
        self.assertEqual(self.client.post("/api/ufc", json={"touche": "COMM2", "sens": 3}
                                          ).status_code, 422)
        self.silence()

    def test_etat_suit_les_annonces_du_script(self):
        self.assertEqual(self.client.get("/api/etat").json()["dcs"],
                         {"connecte": False, "appareil": None})
        self.lua.annoncer(self.pont.port_etat, "FA-18C_hornet")
        for _ in range(50):
            dcs = self.client.get("/api/etat").json()["dcs"]
            if dcs["connecte"]:
                break
            time.sleep(0.02)
        self.assertEqual(dcs, {"connecte": True, "appareil": "FA-18C_hornet"})
        self.lua.annoncer(self.pont.port_etat, "-")
        for _ in range(50):
            dcs = self.client.get("/api/etat").json()["dcs"]
            if dcs["appareil"] is None:
                break
            time.sleep(0.02)
        self.assertEqual(dcs, {"connecte": True, "appareil": None})

    def test_ecrans_decrits_pour_la_page(self):
        profil = self.client.get("/api/profil").json()
        self.assertEqual([e["id"] for e in profil["ecrans"]], ["ddi_gauche", "ddi_droit", "ampcd"])
        self.assertEqual(len(profil["ecrans"][0]["boutons"]), 20)
        self.assertEqual(profil["panneaux"], ["ufc", "ifei", "secours"])

    def test_kneeboard_dossier_et_mission(self):
        (self.saved / "Kneeboard" / "FA-18C_hornet").mkdir(parents=True)
        (self.saved / "Kneeboard" / "commune.png").write_bytes(PNG)
        (self.saved / "Kneeboard" / "FA-18C_hornet" / "hornet.png").write_bytes(PNG)
        (self.saved / "Kneeboard" / "notes.txt").write_text("pas une page")
        (self.saved / "Missions").mkdir()
        with zipfile.ZipFile(self.saved / "Missions" / "Vol test.miz", "w") as z:
            z.writestr("mission", "x")
            z.writestr("KNEEBOARD/IMAGES/briefing.png", PNG)
        with zipfile.ZipFile(self.saved / "Missions" / "Sans pages.miz", "w") as z:
            z.writestr("mission", "x")

        carnets = self.client.get("/api/kneeboard").json()
        # Le bloc-notes de la tablette suit le kneeboard de l'avion, avec sa
        # première page lignée.
        self.assertEqual([(c["id"], c["pages"]) for c in carnets],
                         [("avion", 2), ("bloc", 1), ("miz:Vol test.miz", 1)])
        for c in (c for c in carnets if c["id"] != "bloc"):
            r = self.client.get(c["url"] + "/0")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers["content-type"], "image/png")
            self.assertEqual(r.content, PNG)
        self.assertEqual(self.client.get(carnets[0]["url"] + "/2").status_code, 404)
        self.assertEqual(self.client.get("/api/kneeboard/inconnu/0").status_code, 404)

    def test_mission_en_cours_retrouvee_dans_le_journal_de_dcs(self):
        """Vu en vrai : une mission jouée depuis une copie temporaire, hors du
        dossier Missions ; seul dcs.log dit laquelle."""
        temporaire = self.saved / "Temp" / "tempMission.miz"
        temporaire.parent.mkdir()
        with zipfile.ZipFile(temporaire, "w") as z:
            z.writestr("mission", "x")
            z.writestr("KNEEBOARD/FA-18C_hornet/IMAGES/carte.png", PNG)
        (self.saved / "Logs").mkdir()
        (self.saved / "Logs" / "dcs.log").write_text(
            "2026-10-25 16:28:22.965 INFO    Dispatcher (Main): loadMission "
            f"{temporaire}\r\n"
            "2026-10-25 16:28:37.552 INFO    Dispatcher (Main): loadMission Done: "
            "Control passed to the player\r\n", encoding="utf-8")
        carnets = self.client.get("/api/kneeboard").json()
        self.assertEqual((carnets[0]["id"], carnets[0]["titre"], carnets[0]["pages"]),
                         ("avion", "Kneeboard de l'avion", 1))
        self.assertEqual(self.client.get(carnets[0]["url"] + "/0").content, PNG)

    def test_kneeboard_de_l_avion_en_multijoueur(self):
        """Vu dans dcs.log : en multijoueur, DCS charge la mission du serveur
        depuis l'enregistrement de la partie (.trk). Kneeboard de l'avion :
        mission, puis module, puis pages perso ; cartes à part."""
        import io

        from PIL import Image

        from tablette.kneeboard import lister_carnets
        trk = self.saved / "Tracks" / "Multiplayer" / "Op-20261026-211500.trk"
        trk.parent.mkdir(parents=True)
        with zipfile.ZipFile(trk, "w") as z:
            z.writestr("mission", 'mission = {\n\t["theatre"] = "Caucasus",\n}\n')
            z.writestr("KNEEBOARD/IMAGES/freq.png", PNG)
            z.writestr("KNEEBOARD/FA-18C_hornet/IMAGES/carte.png", PNG)
            z.writestr("KNEEBOARD/F-16C_50/IMAGES/viper.png", PNG)       # pas pour nous
        (self.saved / "Logs").mkdir()
        (self.saved / "Logs" / "dcs.log").write_text(
            f"2026-10-26 21:15:00.000 INFO    Dispatcher (Main): loadMission {trk}\r\n",
            encoding="utf-8")
        (self.saved / "Kneeboard" / "FA-18C_hornet").mkdir(parents=True)
        (self.saved / "Kneeboard" / "FA-18C_hornet" / "perso.png").write_bytes(PNG)
        (self.saved / "Kneeboard" / "commune.png").write_bytes(PNG)

        # Un dossier DCS : le module (dossier « FA-18C », appareil
        # « FA-18C_hornet ») et la carte (planches, dont une en BMP).
        dcs = self.saved / "DCSWorld"
        module = dcs / "Mods" / "aircraft" / "FA-18C"
        (module / "Cockpit" / "Scripts" / "KNEEBOARD" / "pages").mkdir(parents=True)
        (module / "entry.lua").write_text(
            "make_flyable('FA-18C_hornet', current_mod_path..'/Cockpit/Scripts/', nil)")
        (module / "Cockpit" / "Scripts" / "KNEEBOARD" / "pages" / "1.png").write_bytes(PNG)
        (module / "Cockpit" / "Scripts" / "KNEEBOARD" / "pages" / "1.lua").write_text("--")
        terrain = dcs / "Mods" / "terrains" / "Caucasus"
        (terrain / "Kneeboard").mkdir(parents=True)
        (terrain / "entry.lua").write_text('local self_ID = "Caucasus";\n')   # tel quel
        (terrain / "Kneeboard" / "00_map.png").write_bytes(PNG)
        tampon = io.BytesIO()
        Image.new("RGB", (4, 6), "white").save(tampon, "BMP")
        (terrain / "Kneeboard" / "01_kobuleti.bmp").write_bytes(tampon.getvalue())
        # Une autre carte installée : ses planches aussi, après celles de la
        # mission (retour d'un pilote, 10/11/2026 : les aérodromes sans mission).
        syrie = dcs / "Mods" / "terrains" / "Syria"
        (syrie / "Kneeboard").mkdir(parents=True)
        (syrie / "entry.lua").write_text('local self_ID = "Syria";\n')
        (syrie / "Kneeboard" / "incirlik.png").write_bytes(PNG)

        carnets = lister_carnets(self.saved, "FA-18C_hornet", dcs)
        noms = {c.id: [p.name if isinstance(p, Path) else p[1] for p in c.pages] for c in carnets}
        self.assertEqual(noms["avion"], [
            "KNEEBOARD/FA-18C_hornet/IMAGES/carte.png", "KNEEBOARD/IMAGES/freq.png",
            "1.png", "perso.png", "commune.png"])
        self.assertEqual(noms["carte:Caucasus"], ["00_map.png", "01_kobuleti.bmp"])
        self.assertEqual([c.titre for c in carnets][:3], ["Kneeboard de l'avion", "Cartes : Caucasus",
                                                          "Cartes : Syria"])

        # Par l'API, DCS une fois connu : la planche BMP arrive en PNG.
        self.dossier_dcs = dcs
        r = self.client.get("/api/kneeboard/carte%3ACaucasus/1")
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/png"))
        self.assertEqual(Image.open(io.BytesIO(r.content)).size, (4, 6))
        self.dossier_dcs = None             # DCS fermé : le dernier dossier connu sert
        self.assertEqual(self.client.get("/api/kneeboard").json()[2]["id"], "carte:Caucasus")

    def test_le_dossier_de_dcs_retenu_quand_dcs_est_ferme(self):
        """Sans lui, cartes et pages des modules n'apparaissaient qu'une fois
        DCS lancé pendant que le serveur tournait."""
        from tablette.capture import dossier_dcs_retenu
        fichier = self.saved / "DCS-Tablette" / "dossier_dcs.txt"
        dcs = self.saved / "DCSWorld"
        dcs.mkdir()
        self.assertIsNone(dossier_dcs_retenu(fichier, vu=lambda: None))
        self.assertEqual(dossier_dcs_retenu(fichier, vu=lambda: dcs), dcs)
        self.assertEqual(dossier_dcs_retenu(fichier, vu=lambda: None), dcs)      # DCS fermé
        dcs.rmdir()                                                             # désinstallé
        self.assertIsNone(dossier_dcs_retenu(fichier, vu=lambda: None))

    def test_kneeboard_de_dcs_sur_pc_ou_tablette(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config

        class FausseVideo:
            def kneeboard_ouvert(self):
                return True

        client = TestClient(create_app(Config(saved_games=self.saved), self.pont,
                                       FausseVideo(), dossier_dcs=lambda: None))
        self.assertEqual(client.get("/api/etat").json()["kneeboard"],
                         {"sur": "pc", "ouvert": None})
        # DCS muet : la tablette prend le kneeboard, sans savoir s'il est ouvert.
        self.assertEqual(client.get("/api/etat?kneeboard=tablette").json()["kneeboard"],
                         {"sur": "tablette", "ouvert": None})
        self.lua.annoncer(self.pont.port_etat, "FA-18C_hornet")
        for _ in range(100):
            if client.get("/api/etat").json()["dcs"]["connecte"]:
                break
            time.sleep(0.02)
        self.assertEqual(client.get("/api/etat?kneeboard=tablette").json()["kneeboard"],
                         {"sur": "tablette", "ouvert": True})
        self.assertEqual(client.get("/api/etat?kneeboard=pc").json()["kneeboard"],
                         {"sur": "pc", "ouvert": None})

    def test_kneeboard_de_dcs_affiche_depuis_la_tablette(self):
        """Le coup d'œil (K) : +1 l'affiche, -1 le cache ; rien d'autre."""
        self.client.post("/api/kneeboard/dcs/affichage", json={"ouvert": True})
        self.assertEqual(self.lua.recevoir(), "kneeboard 1")
        self.client.post("/api/kneeboard/dcs/affichage", json={"ouvert": False})
        self.assertEqual(self.lua.recevoir(), "kneeboard -1")
        for valeur in (1, "true", None):
            r = self.client.post("/api/kneeboard/dcs/affichage", json={"ouvert": valeur})
            self.assertEqual(r.status_code, 422, valeur)
        self.silence()

    def test_version_dans_l_etat(self):
        """La page se recharge quand le serveur change de version."""
        from tablette import VERSION
        self.assertEqual(self.client.get("/api/etat").json()["version"], VERSION)

    def test_pages_du_kneeboard_de_dcs(self):
        self.client.post("/api/kneeboard/dcs/page", json={"sens": 1})
        self.assertEqual(self.lua.recevoir(), "68 3001 1")
        self.client.post("/api/kneeboard/dcs/page", json={"sens": -1})
        self.assertEqual(self.lua.recevoir(), "68 3002 1")
        for sens in (0, 2, "1", None):
            r = self.client.post("/api/kneeboard/dcs/page", json={"sens": sens})
            self.assertEqual(r.status_code, 422, sens)

    def test_image_servie_ou_raison_donnee(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        from tablette.video import PasDImage

        class FausseVideo:
            def image(self, viewport, luminosite=0):
                if viewport == "CENTER_MFCD":
                    raise PasDImage("CENTER_MFCD non exporté")
                return b"\xff\xd8\xff" + viewport.encode()

        client = TestClient(create_app(Config(saved_games=self.saved), self.pont,
                                       FausseVideo()))
        r = client.get("/api/video/ddi_droit")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "image/jpeg")
        self.assertEqual(r.content, b"\xff\xd8\xffRIGHT_MFCD")
        r = client.get("/api/video/ampcd")
        self.assertEqual((r.status_code, r.json()["detail"]), (503, "CENTER_MFCD non exporté"))
        self.assertEqual(client.get("/api/video/kneeboard").content, b"\xff\xd8\xffKNEEBOARD")
        self.assertEqual(client.get("/api/video/hud").status_code, 404)

    def test_page_servie(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("DCS Tablette", r.text)


class TestKneeboardAnnote(unittest.TestCase):
    """Les planches selon l'appareil, annotées, le bloc-notes, et les pages
    renvoyées dans DCS (retour d'un pilote, 10/11/2026 : « des planchettes
    éditables depuis l'application tout en étant en jeu »)."""

    def setUp(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        from tablette.video import PasDImage

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.saved = Path(self.tmp.name) / "DCS"
        self.saved.mkdir()
        self.donnees = Path(self.tmp.name) / "DCS-Tablette"
        self.dossier_dcs = None
        self.instantane = None              # l'image du kneeboard de DCS, ou rien
        essai = self

        class FausseVideo:
            def kneeboard(self):
                if essai.instantane is None:
                    raise PasDImage("Kneeboard fermé dans DCS")
                return essai.instantane

            def kneeboard_ouvert(self):
                return essai.instantane is not None

        cfg = Config(saved_games=self.saved, donnees=self.donnees)
        self.client = TestClient(create_app(cfg, FauxPont(), FausseVideo(),
                                            dossier_dcs=lambda: self.dossier_dcs))
        self.client.cookies.set("tablette_appareil", "fa18c")

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def image(largeur=40, hauteur=60, couleur="white", format_="PNG") -> bytes:
        from PIL import Image
        tampon = io.BytesIO()
        Image.new("RGB", (largeur, hauteur), couleur).save(tampon, format_)
        return tampon.getvalue()

    def page_perso(self, nom="carte.png", appareil="FA-18C_hornet", contenu=None) -> Path:
        dossier = self.saved / "Kneeboard" / appareil
        dossier.mkdir(parents=True, exist_ok=True)
        (dossier / nom).write_bytes(contenu or self.image())
        return dossier / nom

    def carnets(self):
        return {c["id"]: c for c in self.client.get("/api/kneeboard").json()}

    TRAIT = {"outil": "stylo", "couleur": "#D62828", "epaisseur": 0.01,
             "points": [[0.1, 0.5], [0.9, 0.512345]]}

    # ------------------------------------------------------------ bonnes pages

    def test_appareil_lu_dans_entry_lua_meme_par_une_variable(self):
        """L'Apache et le MiG-29 nomment l'appareil par une variable : leurs
        pages de module manquaient."""
        from tablette.kneeboard import cockpits
        self.assertEqual(cockpits(
            'local flyable_ID = "AH-64D_BLK_II"\n'
            "make_flyable(flyable_ID, current_mod_path..'/Cockpit/Scripts/', {nil, old = 6})"),
            [("AH-64D_BLK_II", "Cockpit/Scripts")])
        self.assertEqual(cockpits(
            "-- make_flyable('Faux', current_mod_path..'/x/', nil)\n"
            "--[[ make_flyable('Bloc', current_mod_path..'/y/', nil) ]]\n"
            'make_flyable("MiG-29 Fulcrum", current_mod_path .. "/Cockpit/MiG29/", nil)\n'
            "make_flyable('Su-27', chemin_du_cockpit, nil)\n"
            "make_flyable(inconnue, current_mod_path..'/z/', nil)"),
            [("MiG-29 Fulcrum", "Cockpit/MiG29"), ("Su-27", None)])

    def test_titres_des_pages(self):
        from tablette.kneeboard import titre_de_page
        cas = {Path("01_VAD_UG5X_Kobuleti.png"): "VAD UG5X Kobuleti",
               Path("DCS-Tablette - Batumi.png"): "Batumi",
               Path("12.png"): "12",
               Path("03 - 2 - Freq.jpg"): "Freq",
               (Path("m.miz"), "KNEEBOARD/IMAGES/02_ILS_Batumi.png"): "ILS Batumi"}
        for page, titre in cas.items():
            self.assertEqual(titre_de_page(page), titre, page)

    def test_toutes_les_sources_de_l_appareil_dans_l_ordre_de_dcs(self):
        """Module (nom par une variable), dossier commun CUSTOM de DCS, pages
        à soi : comme init.lua du kneeboard de DCS, chacune nommée."""
        dcs = Path(self.tmp.name) / "DCSWorld"
        module = dcs / "Mods" / "aircraft" / "AH-64D"
        (module / "Cockpit" / "Scripts" / "KNEEBOARD" / "pages").mkdir(parents=True)
        (module / "entry.lua").write_text(
            'local flyable_ID = "AH-64D_BLK_II"\n'
            "make_flyable(flyable_ID, current_mod_path..'/Cockpit/Scripts/', nil)\n")
        (module / "Cockpit" / "Scripts" / "KNEEBOARD" / "pages" / "1.png").write_bytes(PNG)
        custom = dcs / "Scripts" / "Aircrafts" / "_Common" / "Cockpit" / "KNEEBOARD" / "indicator" / "CUSTOM"
        (custom / "AH-64D_BLK_II").mkdir(parents=True)
        (custom / "AH-64D_BLK_II" / "1.png").write_bytes(PNG)
        (custom / "commun.png").write_bytes(PNG)
        self.page_perso("02_Fréquences.png", appareil="AH-64D_BLK_II")
        (self.saved / "Kneeboard" / "toutes.png").write_bytes(PNG)
        self.dossier_dcs = dcs
        self.client.cookies.set("tablette_appareil", "ah64d")

        avion = self.carnets()["avion"]
        self.assertEqual([(d["source"], d["titre"]) for d in avion["details"]], [
            ("module", "1"), ("dcs-appareil", "1"), ("perso-appareil", "Fréquences"),
            ("dcs", "commun"), ("perso", "toutes")])
        # Deux « 1.png » : des noms distincts pour les favoris.
        noms = [d["nom"] for d in avion["details"]]
        self.assertEqual(len(set(noms)), 5)
        self.assertEqual(noms[0], "module:1.png")

    def test_dossier_mal_nomme_signale(self):
        """DCS ne lit que Kneeboard/<nom DCS de l'appareil> : un dossier
        « F-18 » ou « Hornet » y reste invisible."""
        for nom in ("F-18", "FA-18C", "Hornet", "F-16C_50", "Divers"):
            (self.saved / "Kneeboard" / nom).mkdir(parents=True)
        r = self.client.get("/api/kneeboard/rangement").json()
        self.assertEqual(r["appareil"], "FA-18C_hornet")
        self.assertTrue(r["dossier"].endswith("DCS\\Kneeboard\\FA-18C_hornet"), r["dossier"])
        self.assertEqual(r["mal_nommes"], ["F-18", "FA-18C", "Hornet"])
        # Le bon dossier créé : plus rien à redire sur lui.
        self.page_perso()
        self.assertNotIn("FA-18C_hornet", self.client.get("/api/kneeboard/rangement")
                         .json()["mal_nommes"])

    # ------------------------------------------------------------ annotations

    def test_annotations_enregistrees_relues_et_verifiees(self):
        self.page_perso()
        adresse = "/api/kneeboard/avion/0/annotations"
        self.assertEqual(self.client.get(adresse).json(), {"traits": []})
        r = self.client.put(adresse, json={"traits": [self.TRAIT]})
        self.assertEqual(r.json(), {"enregistre": True, "traits": 1})
        trait = self.client.get(adresse).json()["traits"][0]
        self.assertEqual((trait["couleur"], trait["points"][1]), ("#d62828", [0.9, 0.5123]))
        self.assertEqual(len(list((self.donnees / "annotations").glob("*.json"))), 1)

        mauvais = [{"traits": "x"}, [self.TRAIT],
                   {"traits": [dict(self.TRAIT, outil="pinceau")]},
                   {"traits": [dict(self.TRAIT, couleur="red")]},
                   {"traits": [dict(self.TRAIT, epaisseur=1)]},
                   {"traits": [dict(self.TRAIT, epaisseur=True)]},
                   {"traits": [dict(self.TRAIT, points=[])]},
                   {"traits": [dict(self.TRAIT, points=[[3, 3]])]},
                   {"traits": [dict(self.TRAIT, points=[[0.1, "0.2"]])]}]
        for document in mauvais:
            self.assertEqual(self.client.put(adresse, json=document).status_code, 422, document)
        self.assertEqual(len(self.client.get(adresse).json()["traits"]), 1)     # intactes
        self.assertEqual(self.client.put("/api/kneeboard/avion/5/annotations",
                                         json={"traits": []}).status_code, 404)
        # Tout effacé : plus de fichier.
        self.client.put(adresse, json={"traits": []})
        self.assertEqual(list((self.donnees / "annotations").glob("*.json")), [])

    def test_annotations_suivent_la_planche_d_une_copie_de_mission_a_l_autre(self):
        """DCS joue la mission depuis tempMission.miz, ou un .trk en ligne :
        un autre chemin à chaque vol, la même planche."""
        def voler(dossier):
            miz = self.saved / dossier / "tempMission.miz"
            miz.parent.mkdir(parents=True)
            with zipfile.ZipFile(miz, "w") as z:
                z.writestr("mission", "x")
                z.writestr("KNEEBOARD/IMAGES/briefing.png", self.image(couleur="gray"))
            (self.saved / "Logs").mkdir(exist_ok=True)
            (self.saved / "Logs" / "dcs.log").write_text(
                f"2026-12-02 20:00:00.000 INFO    Dispatcher (Main): loadMission {miz}\r\n",
                encoding="utf-8")

        voler("Temp1")
        self.page_perso()
        self.client.put("/api/kneeboard/avion/0/annotations", json={"traits": [self.TRAIT]})
        voler("Temp2")
        self.assertEqual(self.carnets()["avion"]["details"][0]["source"], "mission")
        self.assertEqual(len(self.client.get("/api/kneeboard/avion/0/annotations")
                             .json()["traits"]), 1)
        # L'autre page du carnet (carte.png) a ses propres notes : aucune.
        self.assertEqual(self.client.get("/api/kneeboard/avion/1/annotations").json(),
                         {"traits": []})

    def test_vignette_pour_le_sommaire(self):
        from PIL import Image
        self.page_perso(contenu=self.image(800, 1200))
        r = self.client.get("/api/kneeboard/avion/0?vignette=1")
        self.assertEqual(r.headers["content-type"], "image/jpeg")
        self.assertEqual(Image.open(io.BytesIO(r.content)).size, (200, 300))

    # ------------------------------------------------------------ bloc-notes

    def test_bloc_notes(self):
        from PIL import Image
        bloc = self.carnets()["bloc"]
        self.assertEqual(bloc["pages"], 1)                   # une page lignée d'office
        self.assertEqual(bloc["details"][0]["titre"], "Notes 1")
        self.assertEqual(self.client.post("/api/bloc-notes", json={"fond": "quadrille"}).json(),
                         {"rang": 1})
        self.assertEqual(self.client.post("/api/bloc-notes", json={"fond": "blanc"}).json(),
                         {"rang": 2})
        for corps in ({"fond": "papier"}, {}):
            self.assertEqual(self.client.post("/api/bloc-notes", json=corps).status_code, 422)
        # Sans corps JSON (un formulaire d'une autre page) : rien d'ajouté.
        self.assertEqual(self.client.post("/api/bloc-notes").status_code, 422)
        self.assertEqual(self.client.post("/api/bloc-notes", data={"fond": "blanc"}).status_code,
                         422)
        r = self.client.get("/api/kneeboard/bloc/1")
        self.assertEqual(Image.open(io.BytesIO(r.content)).size, (1024, 1536))

        # Les notes d'une page restent les siennes quand on retire celle d'avant.
        self.client.put("/api/kneeboard/bloc/2/annotations", json={"traits": [self.TRAIT]})
        self.client.put("/api/kneeboard/bloc/1/annotations", json={"traits": [self.TRAIT] * 2})
        self.assertEqual(self.client.delete("/api/bloc-notes/1").json(), {"retire": True})
        self.assertEqual(self.carnets()["bloc"]["pages"], 2)
        self.assertEqual(len(self.client.get("/api/kneeboard/bloc/1/annotations")
                             .json()["traits"]), 1)
        self.assertEqual(len(list((self.donnees / "annotations").glob("*.json"))), 1)
        self.assertEqual(self.client.delete("/api/bloc-notes/9").status_code, 404)

    def test_instantane_du_kneeboard_de_dcs_dans_le_bloc_notes(self):
        """La carte de la mission, les points : des pages que DCS dessine
        lui-même et qui n'existent pas en fichier."""
        from PIL import Image
        r = self.client.post("/api/bloc-notes", json={"fond": "instantane"})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "Kneeboard fermé dans DCS"))
        self.instantane = Image.new("RGB", (30, 45), "red")
        self.assertEqual(self.carnets()["bloc"]["pages"], 1)          # la page lignée
        self.assertEqual(self.client.post("/api/bloc-notes", json={"fond": "instantane"}).json(),
                         {"rang": 1})
        r = self.client.get("/api/kneeboard/bloc/1")
        self.assertEqual(r.headers["content-type"], "image/jpeg")
        self.assertEqual(Image.open(io.BytesIO(r.content)).size, (30, 45))

    # ------------------------------------------------------------ vers DCS

    def test_page_annotee_envoyee_dans_dcs_puis_retiree(self):
        from PIL import Image
        originale = self.page_perso("01_Batumi.png", contenu=self.image(100, 150))
        trait = dict(self.TRAIT, epaisseur=0.06, points=[[0.1, 0.5], [0.9, 0.5]])
        self.client.put("/api/kneeboard/avion/0/annotations", json={"traits": [trait]})
        adresse = "/api/kneeboard/avion/0/dcs"
        # Sans corps JSON : refusé, rien d'écrit.
        self.assertEqual(self.client.post(adresse).status_code, 422)
        with self.assertLogs("tablette", level="INFO") as journal:
            r = self.client.post(adresse, json={})
        self.assertEqual(r.json(), {"envoye": True, "fichier": "DCS-Tablette - Batumi.png"})
        self.assertIn("Kneeboard : DCS-Tablette - Batumi.png envoyée dans DCS (FA-18C_hornet)",
                      journal.output[0])
        envoyee = originale.parent / "DCS-Tablette - Batumi.png"
        image = Image.open(envoyee).convert("RGB")
        self.assertEqual(image.size, (100, 150))
        self.assertEqual(image.getpixel((50, 75)), (214, 40, 40))        # le trait
        self.assertEqual(image.getpixel((50, 20)), (255, 255, 255))      # la page

        # Rangée à part, pas en double dans le kneeboard de l'avion ; renvoyée,
        # elle remplace la précédente.
        self.client.post(adresse, json={})
        carnets = self.client.get("/api/kneeboard").json()
        self.assertEqual([(c["id"], c["pages"]) for c in carnets],
                         [("avion", 1), ("bloc", 1), ("envoyees", 1)])
        self.assertEqual(carnets[2]["titre"], "Envoyées à DCS")
        self.assertEqual(self.client.post("/api/kneeboard/envoyees/0/dcs", json={}).status_code,
                         409)
        # Une page du bloc-notes aussi.
        self.assertEqual(self.client.post("/api/kneeboard/bloc/0/dcs", json={}).json()["fichier"],
                         "DCS-Tablette - Notes 1.png")

        self.assertEqual(self.client.delete("/api/kneeboard/envoyees/0").json(), {"retire": True})
        self.assertEqual(self.client.delete("/api/kneeboard/envoyees/0").json(), {"retire": True})
        self.assertEqual(self.client.delete("/api/kneeboard/envoyees/0").status_code, 404)
        self.assertNotIn("envoyees", self.carnets())
        self.assertTrue(originale.exists())                  # jamais les autres pages

    def test_rendu_du_stylo_et_du_surligneur(self):
        from PIL import Image

        from tablette import annotations
        document = {"traits": [
            {"outil": "stylo", "couleur": "#111111", "epaisseur": 0.08, "points": [[0.25, 0.5]]},
            {"outil": "surligneur", "couleur": "#f5c400", "epaisseur": 0.08,
             "points": [[0.6, 0.2], [0.6, 0.8], [0.6, 0.2]]}]}
        image = Image.open(io.BytesIO(annotations.rendre(self.image(100, 100), document)))
        self.assertEqual(image.getpixel((25, 50)), (17, 17, 17))       # un point de stylo
        r, v, b = image.getpixel((60, 50))
        # Translucide (35 %), et pas plus foncé là où le trait repasse sur
        # lui-même : (245, 196, 0) sur du blanc.
        for mesure, attendu in zip((r, v, b), (251.5, 234.4, 165.8)):
            self.assertAlmostEqual(mesure, attendu, delta=2)
        self.assertEqual(image.getpixel((90, 50)), (255, 255, 255))

    def test_nom_de_fichier_et_dossier_surs(self):
        from tablette import annotations
        self.assertEqual(annotations.nom_envoye('a/b:c*?"<>|'), "DCS-Tablette - abc.png")
        self.assertEqual(annotations.nom_envoye("..."), "DCS-Tablette - Page.png")
        for appareil in ("..", "../x", "a\\b", ""):
            with self.assertRaises(annotations.AnnotationInvalide):
                annotations.envoyer(self.saved, appareil, "t", PNG)
        self.assertFalse((self.saved / "Kneeboard").exists())


class TestMiseAJour(unittest.TestCase):
    """Mise à jour depuis GitHub, simulée : rien n'est téléchargé ni remplacé."""

    def reponse(self, donnees: bytes):
        import contextlib
        return contextlib.nullcontext(io.BytesIO(donnees))

    def publication(self, version="9.0.0", digest=True, corps=None):
        import json
        zip_ = {"name": f"DCS-Tablette-{version}.zip", "size": 24_000_000,
                "browser_download_url": f"https://exemple/{version}.zip"}
        if digest:
            zip_["digest"] = "sha256:" + "a" * 64
        corps = corps if corps is not None else (
            "## Nouveau\n\n- **Une nouveauté.** Expliquée.\n- Une autre.\n\n## Mettre à jour\n\n"
            f"SHA-256 de `DCS-Tablette-{version}.zip` :\n```\n{'b' * 64}\n```\n")
        return json.dumps({"tag_name": f"v{version}", "assets": [zip_], "body": corps}).encode()

    def test_derniere_version_et_son_empreinte(self):
        from tablette.mise_a_jour import derniere_version
        lire = lambda donnees: (lambda requete, timeout: self.reponse(donnees))  # noqa: E731
        publiee = derniere_version(lire(self.publication()))
        self.assertEqual((publiee["version"], publiee["empreinte"]), ("9.0.0", "a" * 64))
        # GitHub sans empreinte : celle des notes de version.
        self.assertEqual(derniere_version(lire(self.publication(digest=False)))["empreinte"],
                         "b" * 64)
        # Ni l'une ni l'autre : on ne propose rien qu'on ne puisse vérifier.
        self.assertIsNone(derniere_version(lire(self.publication(digest=False, corps=""))))

        def hors_ligne(requete, timeout):
            raise OSError("pas de réseau")
        self.assertIsNone(derniere_version(hors_ligne))

    def test_comparaison_des_versions(self):
        from tablette.mise_a_jour import numero, plus_recente
        self.assertGreater(numero("v1.10.0"), numero("1.9.9"))       # pas l'ordre du texte
        self.assertTrue(plus_recente({"version": "1.5.0"}, "1.4.0"))
        self.assertFalse(plus_recente({"version": "1.4.0"}, "1.4.0"))
        self.assertFalse(plus_recente(None, "1.4.0"))

    def test_nouveautes_des_notes(self):
        import json

        from tablette.mise_a_jour import nouveautes
        corps = json.loads(self.publication())["body"]
        self.assertEqual(nouveautes(corps), ["Une nouveauté. Expliquée.", "Une autre."])

    def zip_publie(self, avec_exe=True):
        tampon = io.BytesIO()
        with zipfile.ZipFile(tampon, "w") as z:
            z.writestr("DCS-Tablette/LISEZ-MOI.txt", "lisez")
            if avec_exe:
                z.writestr("DCS-Tablette/DCS-Tablette.exe", "MZ")
        return tampon.getvalue()

    def test_telechargement_verifie_avant_tout(self):
        import hashlib

        from tablette.mise_a_jour import telecharger
        donnees = self.zip_publie()
        ouvrir = lambda url, timeout: self.reponse(donnees)        # noqa: E731
        with tempfile.TemporaryDirectory() as dossier:
            publiee = {"version": "9.0.0", "url": "u",
                       "empreinte": hashlib.sha256(donnees).hexdigest()}
            source = telecharger(publiee, Path(dossier), ouvrir)
            self.assertTrue((source / "DCS-Tablette.exe").exists())
        with tempfile.TemporaryDirectory() as dossier:
            with self.assertRaises(OSError):                       # empreinte différente
                telecharger(dict(publiee, empreinte="0" * 64), Path(dossier), ouvrir)
            self.assertFalse((Path(dossier) / "extrait").exists())  # rien d'extrait
        sans_exe = self.zip_publie(avec_exe=False)
        with tempfile.TemporaryDirectory() as dossier, self.assertRaises(OSError):
            telecharger(dict(publiee, empreinte=hashlib.sha256(sans_exe).hexdigest()),
                        Path(dossier), lambda url, timeout: self.reponse(sans_exe))

    def appliquer(self, publiee, telecharger=None):
        from unittest import mock

        from tablette import mise_a_jour
        lignes, lances = [], []
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(mise_a_jour.tempfile, "mkdtemp", lambda prefix: temp.name), \
                mock.patch.object(mise_a_jour, "telecharger", telecharger or (
                    lambda p, d: d / "extrait" / "DCS-Tablette")), \
                mock.patch.object(mise_a_jour, "lancer_remplacement",
                                  lambda *a: lances.append(a)):
            relance = mise_a_jour.appliquer(lignes.append, publiee)
        return relance, lances, "\n".join(lignes)

    def test_installee_sans_rien_demander(self):
        """Demande du 31/10/2026 : la mise à jour la plus simple possible.
        Jusqu'à la 1.8.0, la question O/n passait souvent sans réponse."""
        from tablette.mise_a_jour import derniere_version
        publiee = derniere_version(lambda r, timeout: self.reponse(self.publication()))
        relance, lances, texte = self.appliquer(publiee)
        self.assertTrue(relance)
        self.assertEqual(len(lances), 1)
        self.assertIn("9.0.0", texte)
        self.assertIn("Une nouveauté", texte)
        self.assertNotIn("[O/n]", texte)
        a_jour = dict(publiee, version="0.1")
        self.assertEqual(self.appliquer(a_jour)[:2], (False, []))
        self.assertEqual(self.appliquer(None)[:2], (False, []))       # GitHub muet

    def test_telechargement_rate_on_demarre_quand_meme(self):
        from tablette.mise_a_jour import derniere_version
        publiee = derniere_version(lambda r, timeout: self.reponse(self.publication()))

        def rate(p, d):
            raise OSError("empreinte différente")
        relance, lances, texte = self.appliquer(publiee, rate)
        self.assertEqual((relance, lances), (False, []))
        self.assertIn("On continue avec la", texte)

    def test_le_script_de_remplacement_passe_tout_par_l_environnement(self):
        from tablette.mise_a_jour import REMPLACER
        self.assertTrue(REMPLACER.isascii())          # lu par cmd tel quel
        for variable in ("%DT_PID%", "%DT_SOURCE%", "%DT_CIBLE%", "%DT_ZIP%"):
            self.assertIn(variable, REMPLACER)
        self.assertIn("Robocopy.exe", REMPLACER)
        self.assertIn("if errorlevel 8", REMPLACER)   # robocopy : 8 et plus = échec
        self.assertNotIn("(\n", REMPLACER)             # aucun bloc qu'un « ) » refermerait

    @unittest.skipUnless(sys.platform == "win32", "cmd et robocopy")
    def test_le_script_de_remplacement_avec_un_chemin_retors(self):
        """Exécuté pour de vrai par cmd : chemin avec espaces, ( ), & et
        accents, comme « DCS-Tablette (1) » d'un zip téléchargé deux fois.
        La relance de l'exe est remplacée par une trace."""
        import subprocess

        from tablette.mise_a_jour import REMPLACER, commande, environnement_remplacement
        with tempfile.TemporaryDirectory() as racine:
            racine = Path(racine) / "Pilote & Co (1) – été"
            temp = racine / "temp"
            source, cible = temp / "extrait" / "DCS-Tablette", racine / "DCS-Tablette (1)"
            (source / "_internal").mkdir(parents=True)
            (source / "DCS-Tablette.exe").write_text("nouveau")
            (source / "_internal" / "lib.dll").write_text("nouvelle")
            cible.mkdir()
            (cible / "DCS-Tablette.exe").write_text("ancien")
            (cible / "garde.txt").write_text("a moi")
            script = racine / "remplacer.bat"
            texte = REMPLACER.replace('start "" "%DT_CIBLE%\\DCS-Tablette.exe"',
                                      'echo relance>"%DT_CIBLE%\\relance.txt"')
            self.assertNotEqual(texte, REMPLACER)
            script.write_text(texte.replace("\n", "\r\n"), encoding="ascii")
            env = environnement_remplacement(source, cible, temp, temp / "x.zip")
            env["DT_PID"] = "999999"                   # déjà fermé
            sortie = subprocess.run(commande(script), env=env, capture_output=True, timeout=60)
            self.assertEqual(sortie.returncode, 0, sortie.stdout + sortie.stderr)
            self.assertEqual((cible / "DCS-Tablette.exe").read_text(), "nouveau")
            self.assertEqual((cible / "_internal" / "lib.dll").read_text(), "nouvelle")
            self.assertEqual((cible / "garde.txt").read_text(), "a moi")
            self.assertTrue((cible / "relance.txt").exists())
            self.assertFalse(temp.exists())            # ménage fait

    def test_derniere_version_ne_leve_jamais(self):
        import http.client

        from tablette.mise_a_jour import derniere_version
        for panne in (http.client.IncompleteRead(b""), http.client.BadStatusLine("x"),
                      ValueError("json"), RuntimeError("?")):
            def ouvrir(requete, timeout, panne=panne):
                raise panne
            self.assertIsNone(derniere_version(ouvrir))
        self.assertIsNone(derniere_version(lambda r, timeout: self.reponse(b"[1, 2]")))
        self.assertIsNone(derniere_version(lambda r, timeout: self.reponse(b'{"tag_name": 5}')))

    def test_derniere_version_bornee_dans_le_temps(self):
        from unittest import mock

        from tablette import mise_a_jour

        def lent(requete, timeout):
            time.sleep(5)
            return self.reponse(self.publication())
        debut = time.monotonic()
        with mock.patch.object(mise_a_jour, "DELAI_S", 0.2):
            self.assertIsNone(mise_a_jour.derniere_version(lent))
        self.assertLess(time.monotonic() - debut, 2)

    def test_point_version_du_diagnostic(self):
        from tablette.diagnostic import Diagnostic
        from tablette import VERSION
        reglages = dict(ouvert=lambda: False, ecrans=lambda: [], virtuel=lambda *a: ("ok", "", []),
                        lancement=lambda: None, reseaux=lambda: [], choix=lambda: {})
        with tempfile.TemporaryDirectory() as dossier:
            points = {p.titre: p for p in Diagnostic(
                Path(dossier), publiee={"version": "99.0.0"}, **reglages).verifier()}
            self.assertIn("99.0.0 disponible", points["Version"].detail)
            points = {p.titre: p for p in Diagnostic(
                Path(dossier), publiee={"version": VERSION}, **reglages).verifier()}
            self.assertEqual(points["Version"].detail, f"{VERSION}, à jour")


class TestReseauLocal(unittest.TestCase):
    """Le serveur écoute tout le réseau local : un site piégé ne doit pas
    pouvoir appuyer sur les boutons ni déplacer les écrans."""

    def test_seuls_l_adresse_ip_et_le_nom_du_pc_passent(self):
        from tablette.app import hote_permis
        for hote in ("192.168.1.7:8320", "127.0.0.1:8320", "[fe80::1]:8320", "localhost:8320",
                     f"{socket.gethostname()}:8320", "192.168.1.7"):
            self.assertTrue(hote_permis(hote), hote)
        for hote in ("piege.example:8320", "piege.example", "", "192.168.1.7.nip.io:8320"):
            self.assertFalse(hote_permis(hote), hote)

    def test_un_nom_inconnu_est_refuse_par_le_serveur(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        app = create_app(Config(saved_games=Path(".")), FauxPont(), dossier_dcs=lambda: None,
                         controle_hote=True)
        self.assertEqual(TestClient(app, base_url="http://192.168.1.7:8320")
                         .get("/api/etat").status_code, 200)
        self.assertEqual(TestClient(app, base_url="http://piege.example:8320")
                         .get("/api/etat").status_code, 400)


class TestDesinstallation(unittest.TestCase):
    def test_attend_que_le_serveur_soit_ferme(self):
        import contextlib
        from unittest import mock

        from tablette import installation
        ouverts, questions = [1, 1, 0], []
        with tempfile.TemporaryDirectory() as dossier, \
                mock.patch.object(installation, "dossier_bureau", lambda: Path(dossier)), \
                mock.patch.object(installation, "dossier_menu", lambda: Path(dossier)), \
                mock.patch.object(installation, "dossier_demarrage", lambda: Path(dossier)), \
                mock.patch.object(installation, "fichier_choix",
                                  lambda: Path(dossier) / "installation.json"), \
                mock.patch.object(installation, "fichier_langue",
                                  lambda: Path(dossier) / "langue.txt"), \
                contextlib.redirect_stdout(io.StringIO()):
            installation.desinstaller(Path(dossier), demander=lambda q: questions.append(q) or "",
                                      autres=lambda: ouverts.pop(0))
        self.assertEqual(ouverts, [])
        self.assertEqual(len(questions), 2)
        self.assertIn("encore ouvert", questions[0])

    def test_depuis_windows_efface_le_programme_et_son_entree(self):
        """Paramètres → Applications installées → Désinstaller : tout part,
        programme compris, et la fenêtre attend qu'on l'ait lue."""
        import contextlib
        from unittest import mock

        from tablette import installation
        effaces, questions = [], []
        sortie = io.StringIO()
        with tempfile.TemporaryDirectory() as dossier:
            dossier = Path(dossier)
            programme = dossier / "Programs" / "DCS-Tablette"
            programme.mkdir(parents=True)
            (dossier / installation.RACCOURCI).write_bytes(b"L")
            (dossier / installation.RACCOURCI_ECRANS).write_bytes(b"L")
            (dossier / installation.RACCOURCI_PAGE).write_bytes(b"L")
            (dossier / "ecrans.log").write_text("ouverture de Windows")
            (dossier / "langue.txt").write_text("en")       # --langue en, retenu
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "executable", str(programme / installation.EXE)), \
                    mock.patch.object(installation, "dossier_bureau", lambda: dossier), \
                    mock.patch.object(installation, "dossier_menu", lambda: dossier), \
                    mock.patch.object(installation, "dossier_demarrage", lambda: dossier), \
                    mock.patch.object(installation, "fichier_choix",
                                      lambda: dossier / "installation.json"), \
                    mock.patch.object(installation, "fichier_langue",
                                      lambda: dossier / "langue.txt"), \
                    mock.patch.object(installation, "oublier", lambda: True), \
                    mock.patch.object(installation, "effacer_programme_apres", effaces.append), \
                    contextlib.redirect_stdout(sortie):
                installation.desinstaller(dossier, demander=questions.append,
                                          autres=lambda: 0, attendre=True)
            self.assertFalse((dossier / installation.RACCOURCI).exists())
            self.assertFalse((dossier / installation.RACCOURCI_ECRANS).exists())
            self.assertFalse((dossier / installation.RACCOURCI_PAGE).exists())
            self.assertFalse((dossier / "ecrans.log").exists())
            self.assertFalse((dossier / "langue.txt").exists())
        self.assertEqual(effaces, [programme])
        self.assertIn("Applications installées", sortie.getvalue())
        self.assertIn("Entrée pour fermer", questions[-1])


class TestProgramme(unittest.TestCase):
    """Le programme à sa place (%LOCALAPPDATA%\\Programs\\DCS-Tablette), ses
    raccourcis, son entrée dans Windows : tout dans des dossiers temporaires,
    jamais ceux du poste ni le registre."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.racine = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def zip_extrait(self, dossier: Path) -> Path:
        from tablette.installation import LIVRES
        (dossier / "_internal").mkdir(parents=True)
        (dossier / "_internal" / "python312.dll").write_text("dll")
        for nom in LIVRES:
            if "." in nom:
                (dossier / nom).write_text(nom)
        return dossier

    def test_installe_pour_l_utilisateur_seul(self):
        from unittest import mock

        from tablette.installation import dossier_programme
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.racine)}):
            self.assertEqual(dossier_programme(), self.racine / "Programs" / "DCS-Tablette")

    def test_copie_ce_que_le_zip_a_pose_et_rien_d_autre(self):
        from tablette.installation import LIVRES, copier_programme
        source = self.zip_extrait(self.racine / "Téléchargements" / "DCS-Tablette (1)")
        (source / "notes à moi.txt").write_text("perso")
        cible = self.racine / "Programs" / "DCS-Tablette"
        self.assertTrue(copier_programme(source, cible))
        self.assertEqual(sorted(p.name for p in cible.iterdir()), sorted(LIVRES))
        self.assertEqual((cible / "_internal" / "python312.dll").read_text(), "dll")
        self.assertFalse(copier_programme(cible, cible))          # déjà à sa place

    def test_le_dossier_extrait_demarre_l_installe(self):
        from tablette.installation import EXE, exe_installe
        extrait = self.zip_extrait(self.racine / "extrait") / EXE
        programme = self.racine / "Programs" / "DCS-Tablette"
        self.assertIsNone(exe_installe(extrait, programme))       # pas encore installé
        self.zip_extrait(programme)
        self.assertEqual(exe_installe(extrait, programme), programme / EXE)
        self.assertIsNone(exe_installe(programme / EXE, programme))   # c'est lui qui tourne

    def test_installation_copie_pose_les_raccourcis_et_l_entree(self):
        import contextlib
        from unittest import mock

        from tablette import installation
        extrait = self.zip_extrait(self.racine / "extrait")
        programme = self.racine / "Programs" / "DCS-Tablette"
        raccourcis, entrees = [], []
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "executable", str(extrait / installation.EXE)), \
                mock.patch.object(installation, "dossier_programme", lambda: programme), \
                mock.patch.object(installation, "dossier_bureau", lambda: self.racine / "Bureau"), \
                mock.patch.object(installation, "dossier_menu", lambda: self.racine / "Menu"), \
                mock.patch.object(installation, "dossier_demarrage",
                                  lambda: self.racine / "Démarrage"), \
                mock.patch.object(installation, "creer_raccourci",
                                  lambda cible, dossier, *_: raccourcis.append((cible, dossier))), \
                mock.patch.object(installation, "enregistrer", entrees.append), \
                contextlib.redirect_stdout(io.StringIO()):
            exe = installation.installer_programme(lambda q: "", lambda: 0)
        self.assertEqual(exe, programme / installation.EXE)
        self.assertTrue(exe.exists())
        # Et la remise en place des écrans, sans fenêtre, à chaque ouverture de Windows.
        # Plus la page Écrans du PC, dans le menu Démarrer.
        self.assertEqual(raccourcis, [(exe, self.racine / "Bureau"), (exe, self.racine / "Menu"),
                                      (exe, self.racine / "Menu"),
                                      (programme / installation.EXE_ECRANS,
                                       self.racine / "Démarrage")])
        self.assertEqual(entrees, [programme])

    def test_entree_des_applications_installees(self):
        from tablette import VERSION
        from tablette.installation import valeurs_windows
        valeurs = valeurs_windows(Path("C:/Users/Jean & Marie/Programs/DCS-Tablette"))
        self.assertEqual(valeurs["DisplayVersion"], VERSION)
        self.assertEqual(valeurs["UninstallString"],
                         f'"{Path("C:/Users/Jean & Marie/Programs/DCS-Tablette/DCS-Tablette.exe")}"'
                         " desinstaller --attendre")
        self.assertEqual((valeurs["NoModify"], valeurs["NoRepair"]), (1, 1))

    def test_entree_ecrite_sous_hkcu(self):
        """Un faux winreg : le vrai registre du poste n'est jamais touché."""
        import contextlib
        import types
        from unittest import mock

        from tablette import installation
        ecrites, cles = {}, []
        faux = types.SimpleNamespace(
            HKEY_CURRENT_USER="HKCU", KEY_SET_VALUE=2, REG_SZ=1, REG_DWORD=4,
            CreateKeyEx=lambda racine, cle, reserve, acces: cles.append((racine, cle))
            or contextlib.nullcontext("cle"),
            SetValueEx=lambda cle, nom, reserve, type_, valeur: ecrites.update(
                {nom: (type_, valeur)}))
        programme = self.zip_extrait(self.racine / "DCS-Tablette")
        with mock.patch.dict(sys.modules, {"winreg": faux}):
            installation.enregistrer(programme)
        self.assertEqual(cles, [("HKCU", installation.CLE_WINDOWS)])
        self.assertEqual(ecrites["DisplayName"], (1, "DCS Tablette"))
        self.assertEqual(ecrites["NoRepair"], (4, 1))
        self.assertEqual(ecrites["EstimatedSize"][0], 4)

    def test_menu_demarrer_complete_au_lancement(self):
        """Installé avant la 1.9.0 : le raccourci du menu Démarrer arrive au
        lancement suivant, l'entrée de Windows suit la version."""
        from unittest import mock

        from tablette import installation
        menu, demarrage, poses, entrees = self.racine / "Menu", self.racine / "Démarrage", [], []
        menu.mkdir()
        demarrage.mkdir()
        exe = self.zip_extrait(self.racine / "DCS-Tablette") / installation.EXE
        with mock.patch.object(installation, "dossier_menu", lambda: menu), \
                mock.patch.object(installation, "dossier_demarrage", lambda: demarrage), \
                mock.patch.object(installation, "fichier_choix",
                                  lambda: self.racine / "installation.json"), \
                mock.patch.object(installation, "enregistrer", entrees.append), \
                mock.patch.object(installation, "creer_raccourci",
                                  lambda cible, dossier, nom=installation.RACCOURCI, *_:
                                  poses.append(cible) or (dossier / nom).write_bytes(b"L")):
            lignes = "".join(installation.tenir_a_jour(exe))
            self.assertIn("menu Démarrer", lignes)
            self.assertIn("ouverture de Windows", lignes)
            self.assertEqual(installation.tenir_a_jour(exe), [])       # déjà là
            # Retiré du dossier Démarrage par le pilote : il ne revient pas.
            (demarrage / installation.RACCOURCI_ECRANS).unlink()
            self.assertEqual(installation.tenir_a_jour(exe), [])
        self.assertEqual(poses, [exe, exe, exe.parent / installation.EXE_ECRANS])
        self.assertTrue((menu / installation.RACCOURCI_PAGE).exists())
        self.assertEqual(entrees, [exe.parent] * 3)

    @unittest.skipUnless(sys.platform == "win32", "cmd")
    def test_le_script_d_effacement_ne_prend_que_le_programme(self):
        """Exécuté pour de vrai par cmd, dans un dossier au nom retors : les
        fichiers du zip partent, ce que le pilote y a mis reste, et le
        dossier ne part que vide."""
        import subprocess

        from tablette.installation import EFFACER
        from tablette.mise_a_jour import commande
        self.assertTrue(EFFACER.isascii())
        programme = self.zip_extrait(self.racine / "Pilote & Co (1) – été" / "DCS-Tablette")
        (programme / "garde.txt").write_text("à moi")

        def effacer():
            script = self.racine / "effacer.bat"
            script.write_text(EFFACER.replace("\n", "\r\n"), encoding="ascii")
            env = dict(os.environ, DT_PID="999999", DT_DOSSIER=str(programme))    # déjà fermé
            sortie = subprocess.run(commande(script), env=env, capture_output=True, timeout=60)
            self.assertEqual(sortie.returncode, 0, sortie.stdout + sortie.stderr)
            self.assertFalse(script.exists())                       # il s'efface aussi

        effacer()
        self.assertEqual([p.name for p in programme.iterdir()], ["garde.txt"])
        (programme / "garde.txt").unlink()
        effacer()
        self.assertFalse(programme.exists())


class TestCaptures(unittest.TestCase):
    """Les captures de DCS recadrées sur l'écran principal, dans un faux
    Saved Games et de faux dossiers de captures."""

    def setUp(self):
        from tablette.ecrans_dcs import NOM_FICHIER, disposition_second_ecran, generer
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.saved = Path(self.tmp.name) / "DCS"
        (self.saved / "Config" / "MonitorSetup").mkdir(parents=True)
        self.options(5120)
        (self.saved / "Config" / "MonitorSetup" / NOM_FICHIER).write_text(
            generer((0, 0, 2560, 1440), disposition_second_ecran(2560, 1440, 2560, 1440),
                    "essai"), encoding="ascii")
        self.steam = Path(self.tmp.name) / "Steam" / "223750" / "screenshots"
        (self.steam / "thumbnails").mkdir(parents=True)
        self.maintenant = time.time()

    def tearDown(self):
        self.tmp.cleanup()

    def options(self, largeur, choix="tablette"):
        (self.saved / "Config" / "options.lua").write_text(
            f'["multiMonitorSetup"] = "{choix}",\n["width"] = {largeur},\n'
            '["height"] = 1440,\n', encoding="utf-8")

    def capture(self, nom, taille=(5120, 1440), age=5.0, format_="JPEG", dossier=None):
        """La vue en rouge, l'écran virtuel en bleu."""
        from PIL import Image, ImageDraw
        image = Image.new("RGB", taille, (200, 20, 20))
        if taille[0] > 2560:
            ImageDraw.Draw(image).rectangle((2560, 0, taille[0], taille[1]), fill=(20, 20, 200))
        chemin = (dossier or self.steam) / nom
        image.save(chemin, format_, **({"quality": 90} if format_ == "JPEG" else {}))
        os.utime(chemin, (self.maintenant - age, self.maintenant - age))
        return chemin

    def captures(self, *dossiers, depuis=None):
        from tablette.captures import Captures
        return Captures(self.saved, lambda: list(dossiers) or [self.steam],
                        depuis=self.maintenant - 60 if depuis is None else depuis)

    def test_vue_principale_seulement_avec_l_ecran_virtuel(self):
        from tablette.captures import vue_a_rogner
        from tablette.ecrans_dcs import NOM_FICHIER, disposition_essai, generer
        self.assertEqual(vue_a_rogner(self.saved), ((0, 0, 2560, 1440), (5120, 1440)))
        self.options(2560, "1camera")                        # configuration de DCS
        self.assertIsNone(vue_a_rogner(self.saved))
        self.options(2560)                                   # mode essai : rien à couper
        (self.saved / "Config" / "MonitorSetup" / NOM_FICHIER).write_text(
            generer((0, 0, 2560, 1440), disposition_essai(2560, 1440), "Essai"), encoding="ascii")
        self.assertIsNone(vue_a_rogner(self.saved))

    def test_capture_steam_recadree_a_la_meme_qualite(self):
        """Vu le 31/10/2026 : F12 de Steam en 5120 × 1440, moitié droite noire."""
        from PIL import Image
        chemin = self.capture("20261031153051_1.jpg")
        Image.new("RGB", (200, 56)).save(self.steam / "thumbnails" / chemin.name)
        with Image.open(chemin) as avant:
            tables = avant.quantization
        self.assertEqual(self.captures().tour(self.maintenant), [chemin])
        with Image.open(chemin) as apres:
            self.assertEqual(apres.size, (2560, 1440))
            self.assertEqual(apres.quantization, tables)
            r, g, b = apres.getpixel((2550, 700))
            self.assertGreater(r, 150)                       # la vue, pas l'écran virtuel
        self.assertAlmostEqual(chemin.stat().st_mtime, self.maintenant - 5, delta=0.01)
        with Image.open(self.steam / "thumbnails" / chemin.name) as vignette:
            self.assertEqual(vignette.size, (200, 112))     # comme celles de Steam en 16:9
        self.assertEqual(sorted(p.name for p in self.steam.iterdir()),
                         [chemin.name, "thumbnails"])        # aucun fichier temporaire

    def test_seulement_les_nouvelles_a_la_taille_de_dcs(self):
        from PIL import Image
        ancienne = self.capture("ancienne.jpg", age=3600)
        zone = self.capture("zone.png", taille=(800, 600), format_="PNG")
        bureau = self.capture("Capture d'écran.png", format_="PNG")
        captures = self.captures()
        self.assertEqual(captures.tour(self.maintenant), [bureau])
        for chemin, taille in ((ancienne, (5120, 1440)), (zone, (800, 600)),
                               (bureau, (2560, 1440))):
            with Image.open(chemin) as image:
                self.assertEqual(image.size, taille, chemin.name)
        self.assertEqual(captures.tour(self.maintenant), [])        # une fois chacune

    def test_capture_en_cours_d_ecriture_reprise_plus_tard(self):
        chemin = self.capture("en_cours.jpg")
        entiere = chemin.read_bytes()
        chemin.write_bytes(entiere[:len(entiere) // 3])
        os.utime(chemin, (self.maintenant - 5, self.maintenant - 5))
        captures = self.captures()
        self.assertEqual(captures.tour(self.maintenant), [])
        trop_jeune = self.capture("trop_jeune.jpg", age=0.2)
        self.assertEqual(captures.tour(self.maintenant), [])
        chemin.write_bytes(entiere)
        os.utime(chemin, (self.maintenant - 5, self.maintenant - 5))
        self.assertEqual(sorted(captures.tour(self.maintenant + 2)), sorted([chemin, trop_jeune]))

    def test_rien_en_mode_essai(self):
        from PIL import Image
        self.options(2560, "1camera")
        chemin = self.capture("essai.jpg")
        self.assertEqual(self.captures().tour(self.maintenant), [])
        with Image.open(chemin) as image:
            self.assertEqual(image.size, (5120, 1440))


LUA_DCS = Path("C:/Program Files (x86)/Steam/steamapps/common/DCSWorld/bin/lua.dll")


def executer_lua(prelude: str, script: Path, apres: str) -> str:
    """Exécute `script` dans le moteur Lua de DCS (son lua.dll), après
    `prelude` (un faux DCS) ; rend la valeur de RESULTAT laissée par `apres`.
    Le script de la tablette tourne pour de vrai, rien de DCS n'est appelé."""
    import ctypes
    dll = ctypes.CDLL(str(LUA_DCS))
    dll.luaL_newstate.restype = ctypes.c_void_p
    for f in ("luaL_openlibs", "lua_close"):
        getattr(dll, f).argtypes = [ctypes.c_void_p]
    dll.luaL_loadbuffer.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t,
                                    ctypes.c_char_p]
    dll.lua_pcall.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    dll.lua_tolstring.restype = ctypes.c_char_p
    dll.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    dll.lua_getfield.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p]
    etat = dll.luaL_newstate()
    dll.luaL_openlibs(etat)
    try:
        for code, nom in ((prelude.encode(), b"=faux_dcs"), (script.read_bytes(), b"=script"),
                          (apres.encode(), b"=essai")):
            if dll.luaL_loadbuffer(etat, code, len(code), nom) or dll.lua_pcall(etat, 0, 0, 0):
                raise AssertionError(dll.lua_tolstring(etat, -1, None).decode(errors="replace"))
        dll.lua_getfield(etat, -10002, b"RESULTAT")          # LUA_GLOBALSINDEX (Lua 5.1)
        return (dll.lua_tolstring(etat, -1, None) or b"").decode()
    finally:
        dll.lua_close(etat)


FAUX_DCS = r'''
ENVOYES = {}
HORLOGE = 0
log = { INFO = 1, ERROR = 2, write = function() end }
package.preload["lfs"] = function() return { writedir = function() return "Z:/rien/" end,
                                             currentdir = function() return "Z:/rien" end } end
package.preload["socket"] = function()
  return { gettime = function() return HORLOGE end, udp = function()
    return { settimeout = function() end, setsockname = function() return 1 end,
             receive = function() return nil end, close = function() end,
             sendto = function(_, m) ENVOYES[#ENVOYES + 1] = m end } end }
end
EXPORT_PERMIS = true
function LoIsOwnshipExportAllowed() return EXPORT_PERMIS end
function LoGetSelfData() return { Name = "Christen Eagle II" } end
function LoGetIndicatedAirSpeed() return 100 end
function LoGetAltitudeAboveSeaLevel() return 1500 end
function LoGetVerticalVelocity() return -5 end
function LoGetADIPitchBankYaw() return 0.1, -0.2, 1.0 end
function LoGetMagneticYaw() return 1.5 end
function LoGetAccelerationUnits() return { x = 0, y = 1.5, z = 0 } end
function LoGetEngineInfo() return { RPM = { left = 75, right = 0 }, fuel_internal = 300 } end
function LoGetMechInfo() return { gear = { value = 1 }, flaps = { value = 0.5 } } end
'''


class TestInstrumentsDeVol(unittest.TestCase):
    """Les instruments de base, pour tout appareil (instruments.py)."""

    VOL = {"vi": 100.0, "alt": 1500.0, "vz": -5.0, "tang": 0.1, "roul": -0.2, "cap": 1.5,
           "g": 1.5, "rpm1": 75.0, "carb": 300.0, "train": 1.0, "volets": 0.5, "taux": 3.0}

    def test_unites_du_cockpit(self):
        from tablette.instruments import OTAN, WARBIRD_METRIQUE, WARBIRD_US, lecture
        self.assertEqual(lecture(self.VOL, OTAN)["badin"]["texte"], "194")            # kt
        self.assertEqual(lecture(self.VOL, WARBIRD_US)["badin"]["texte"], "224")      # mph
        self.assertEqual(lecture(self.VOL, WARBIRD_METRIQUE)["badin"]["texte"], "360")  # km/h
        self.assertEqual(lecture(self.VOL, OTAN)["altimetre"]["texte"], "4\u202f921")  # ft
        self.assertEqual(lecture(self.VOL, WARBIRD_METRIQUE)["altimetre"]["texte"], "1\u202f500")
        self.assertEqual(lecture(self.VOL, OTAN)["vario"]["texte"], "-980")          # ft/min
        self.assertEqual(lecture(self.VOL, WARBIRD_METRIQUE)["vario"]["texte"], "-5.0")
        bandeau = {b["titre"]: b["texte"] for b in lecture(self.VOL, OTAN)["bandeau"]}
        self.assertEqual(bandeau["CARBURANT"], "661 lb")
        self.assertEqual(bandeau["TRAIN"], "SORTI")
        self.assertIsNone(lecture(None, OTAN))
        self.assertIsNone(lecture({}, OTAN))

    def test_aiguilles_et_chiffres_d_accord(self):
        """L'aiguille tombe sur son chiffre : mêmes fonctions des deux côtés."""
        from tablette.instruments import (OTAN, WARBIRD_US, angle_badin, angle_vario, cadrans,
                                          lecture)
        for inst in (OTAN, WARBIRD_US):
            c = cadrans(inst)
            for g in c["badin"]:
                self.assertEqual(g["angle"], round(angle_badin(float(g["texte"]), inst), 1))
            self.assertIn("0", [g["texte"] for g in c["vario"]])
            self.assertEqual(next(g for g in c["vario"] if g["texte"] == "0")["angle"], 270.0)
        self.assertEqual(lecture({"vz": 0.0}, OTAN)["vario"]["angle"], 270.0)
        self.assertEqual(angle_vario(99999, OTAN), 270.0 + 170.0)               # butée
        self.assertEqual(lecture({"vi": 999.0}, WARBIRD_US)["badin"]["angle"], 320.0)
        # Altimètre : 5 241 ft → grande aiguille sur 2,4 ; petite sur 5,2.
        alti = lecture({"alt": 5241 * 0.3048}, OTAN)["altimetre"]["angles"]
        self.assertAlmostEqual(alti[0], 0.241 * 360, delta=0.2)
        self.assertAlmostEqual(alti[1], 0.5241 * 360, delta=0.2)
        self.assertEqual([g["texte"] for g in c["g"]], ["-4", "-2", "0", "2", "4", "6", "8"])

    def test_taux_de_virage_tire_du_cap(self):
        from tablette.instruments import TauxDeVirage
        heure = [0.0]
        virage = TauxDeVirage(lambda: heure[0])
        for i in range(100):                    # 3°/s à droite, en passant par le nord
            heure[0] = i * 0.05
            taux = virage.mesurer((350 + 3 * heure[0]) % 360)
        self.assertAlmostEqual(taux, 3.0, places=2)
        heure[0] += 5                           # plus de nouvelles : on repart de zéro
        self.assertEqual(virage.mesurer(10.0), 0.0)

    def test_message_vol_recu_et_interdit(self):
        from tablette.dcs import PontDCS
        pont = PontDCS(0, 0)
        self.assertEqual(pont.vol(), (None, False))
        pont._recevoir("vol vi=100.0000 alt=1500.0000 cap=0.5 inconnu=x")
        vol, interdit = pont.vol()
        self.assertEqual((vol["vi"], vol["alt"], interdit), (100.0, 1500.0, False))
        self.assertIn("taux", vol)
        pont._recevoir("vol -")
        self.assertEqual(pont.vol(), (None, True))

    def test_tous_les_profils_ont_des_instruments(self):
        from tablette.instruments import ALTITUDES, MASSES, VARIOS, VITESSES, cadrans
        for profil in appareils.PROFILS + (appareils.GENERIQUE,):
            i = profil.instruments
            self.assertIn(i.vitesse, VITESSES, profil.id)
            self.assertIn(i.altitude, ALTITUDES, profil.id)
            self.assertIn(i.vario, VARIOS, profil.id)
            self.assertIn(i.carburant, MASSES, profil.id)
            self.assertLess(i.g_min, 0, profil.id)
            for nom in ("badin", "vario"):               # pas de chiffre hors du cadran
                c = cadrans(i)[nom]
                self.assertLessEqual(max(float(g["texte"]) for g in c),
                                     i.vitesse_max if nom == "badin" else i.vario_max, profil.id)
        self.assertEqual(appareils.profil_pour("TF-51D").instruments.vitesse, "mph")
        self.assertEqual(appareils.profil_pour("F4U-1D").instruments.vitesse, "kt")
        self.assertEqual(appareils.profil_pour("Bf-109K-4").instruments.altitude, "m")
        self.assertEqual([g["texte"] for g in cadrans(appareils.profil_pour("Bf-109K-4")
                                                      .instruments)["badin"]][-1], "700")

    def test_unites_reglees_dans_les_options_de_dcs(self):
        """MiG-29 « Avionics Units » sur Imperial, L-39 en anglais : nœuds et
        pieds. Lignes telles que DCS les écrit dans options.lua."""
        mig29, l39 = appareils.profil_pour("MiG-29 Fulcrum"), appareils.profil_pour("L-39C")
        imperial = '\t\t["MiG-29-Fulcrum"] = {\n\t\t\t["MiG29AvionicsUnits"] = 1,\n'
        metrique = '\t\t["MiG-29-Fulcrum"] = {\n\t\t\t["MiG29AvionicsUnits"] = 0,\n'
        self.assertEqual(mig29.instruments_selon(imperial).vitesse, "kt")
        self.assertEqual(mig29.instruments_selon(metrique).vitesse, "km/h")
        self.assertEqual(mig29.instruments_selon("").vitesse, "km/h")
        self.assertEqual(mig29.instruments_selon(imperial).moteurs, 2)
        self.assertEqual(l39.instruments_selon('\t\t["avionicsLanguage"] = "english",').altitude,
                         "ft")
        self.assertEqual(l39.instruments_selon('\t\t["avionicsLanguage"] = "native",').altitude,
                         "m")
        # Une option d'un autre module ne touche pas les autres appareils.
        self.assertEqual(appareils.profil_pour("Su-27").instruments_selon(imperial).vitesse,
                         "km/h")

    def test_api(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        pont = FauxPont(connecte=True, appareil="TF-51D")
        pont.vol = lambda: ({"vi": 100.0}, False)
        client = TestClient(create_app(Config(saved_games=Path(".")), pont,
                                       dossier_dcs=lambda: None))
        d = client.get("/api/instruments").json()
        self.assertEqual((d["interdit"], d["instruments"]["badin"]["texte"]), (False, "224"))
        c = client.get("/api/instruments/cadrans").json()
        self.assertEqual(c["unites"]["vitesse"], "mph")
        self.assertEqual(d["cle"], c["cle"])       # la page garde ses cadrans
        pont.vol = lambda: (None, True)
        self.assertEqual(client.get("/api/instruments").json(),
                         {"interdit": True, "cle": c["cle"], "instruments": None})

    def test_api_suit_les_options_de_dcs(self):
        """Unités du MiG-29 changées dans DCS : la clé change, la page
        redemande ses cadrans."""
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        with tempfile.TemporaryDirectory() as dossier:
            options = Path(dossier) / "Config" / "options.lua"
            options.parent.mkdir()
            options.write_text('["MiG29AvionicsUnits"] = 0,', encoding="utf-8")
            pont = FauxPont(connecte=True, appareil="MiG-29 Fulcrum")
            pont.vol = lambda: ({"vi": 100.0}, False)
            client = TestClient(create_app(Config(saved_games=Path(dossier)), pont,
                                           dossier_dcs=lambda: None))
            avant = client.get("/api/instruments").json()
            self.assertEqual(avant["instruments"]["badin"]["texte"], "360")       # km/h
            options.write_text('["MiG29AvionicsUnits"] = 1,', encoding="utf-8")
            os.utime(options, (time.time() + 10, time.time() + 10))     # DCS l'a réécrit
            apres = client.get("/api/instruments").json()
            self.assertEqual(apres["instruments"]["badin"]["texte"], "194")       # kt
            self.assertNotEqual(apres["cle"], avant["cle"])
            self.assertEqual(client.get("/api/instruments/cadrans").json()["cle"], apres["cle"])

    @unittest.skipUnless(LUA_DCS.exists(), "moteur Lua de DCS absent")
    def test_le_script_lua_envoie_les_donnees_de_vol(self):
        """Le vrai script, dans le moteur Lua de DCS, avec un faux DCS : un
        Christen Eagle II, sans profil, envoie quand même ses données de vol."""
        resultat = executer_lua(FAUX_DCS, SCRIPT_LUA,
                                "LuaExportStart(); LuaExportBeforeNextFrame(); "
                                "HORLOGE = 1; EXPORT_PERMIS = false; LuaExportBeforeNextFrame(); "
                                "RESULTAT = table.concat(ENVOYES, ' | ')")
        messages = resultat.split(" | ")
        self.assertEqual(messages[0], "etat Christen Eagle II")
        vol = dict(m.split("=") for m in messages[1].split()[1:])
        self.assertEqual((vol["vi"], vol["alt"], vol["rpm1"], vol["carb"], vol["train"]),
                         ("100.0000", "1500.0000", "75.0000", "300.0000", "1.0000"))
        self.assertNotIn("vv", vol)              # fonction absente : rien plutôt que zéro
        self.assertIn("vol -", messages)         # serveur qui interdit l'export


class TestHddDuMig29(unittest.TestCase):
    """L'HDD du MiG-29A, qui recopie son HUD, et son interrupteur SOURCE."""

    def setUp(self):
        self.mig29 = appareils.profil_pour("MiG-29 Fulcrum")
        self.hdd = self.mig29.ecran("hdd")

    def test_contre_les_scripts_du_module(self):
        s = scripts_du_module("MiG-29-Fulcrum")
        if s is None:
            self.skipTest("module MiG-29-Fulcrum absent")
        self.assertEqual(identifiants(s, "HDD")["HDD"], self.hdd.appareil(""))
        source = self.hdd.boutons[0]
        self.assertEqual(commandes(s, "hdd_commands")["SOURCE_KNOB"], source.commande)
        self.assertRegex(lire(s / "clickabledata.lua"),
                         rf"HDD SOURCE Switch.*devices\.HDD,\s*hdd_commands\.SOURCE_KNOB,"
                         rf"\s*{source.bascule}\)")
        # L'HDD va de lui-même dans RIGHT_MFCD, faute de zone « HDD ».
        init = lire(s / "Displays" / "HDD" / "indicator" / "BAKE" / "HDD_init.lua")
        self.assertRegex(init, r'find_viewport\("HDD"\)\s*or\s*find_viewport\("RIGHT_MFCD"\)')
        self.assertEqual(self.hdd.viewport, "RIGHT_MFCD")

    def test_liste_blanche_interrupteur_pose_jamais_tenu(self):
        lua = appareils.lua_appareils().split('["MiG-29 Fulcrum"]')[1].split('\n  },')[0]
        self.assertIn("[50] = { [3002] = { [0] = true, [1] = true } }", lua)
        self.assertNotIn("[50] = { [3002] = true", lua)      # pas parmi les boutons tenus
        self.assertIn("arguments = { 869 }", lua)              # sa position revient

    def test_api_bascule_d_apres_la_position_lue(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        pont = FauxPont(connecte=True, appareil="MiG-29 Fulcrum")
        poses, args = [], {}
        pont.arguments = lambda: dict(args)
        pont.poser = lambda a, c, p: poses.append((a, c, p)) or True
        pont.appuyer = lambda *_: self.fail("un interrupteur ne s'enfonce pas")
        client = TestClient(create_app(Config(saved_games=Path(".")), pont,
                                       dossier_dcs=lambda: None))
        appui = {"ecran": "hdd", "bouton": "TACT / DUBL", "enfonce": True}
        self.assertEqual(client.post("/api/bouton", json=appui).status_code, 409)  # inconnue
        args[869] = 1.0
        client.post("/api/bouton", json=appui)
        client.post("/api/bouton", json={**appui, "enfonce": False})   # relâché : rien
        args[869] = 0.0
        client.post("/api/bouton", json=appui)
        self.assertEqual(poses, [(50, 3002, 0), (50, 3002, 1)])
        d = client.get("/api/profil").json()["ecrans"][0]
        self.assertEqual((d["id"], d["boutons"][0]["bascule"]), ("hdd", True))

    @unittest.skipUnless(LUA_DCS.exists(), "moteur Lua de DCS absent")
    def test_le_script_lua_pose_l_interrupteur_sans_le_relacher(self):
        prelude = FAUX_DCS.replace('Name = "Christen Eagle II"', 'Name = "MiG-29 Fulcrum"') + r'''
RECUS = { "50 3002 1", "50 3002 0.5", "50 3001 1", "50 3002 0" }
JOUES = {}
package.preload["socket"] = function()
  return { gettime = function() return HORLOGE end, udp = function()
    return { settimeout = function() end, setsockname = function() return 1 end,
             receive = function() return table.remove(RECUS, 1) end, close = function() end,
             sendto = function(_, m) ENVOYES[#ENVOYES + 1] = m end } end }
end
function GetDevice(n)
  return { performClickableAction = function(_, c, v) JOUES[#JOUES + 1] = n .. " " .. c .. " " .. v end,
           get_argument_value = function() return 0 end }
end
''' + appareils.lua_appareils()
        resultat = executer_lua(prelude, SCRIPT_LUA,
                                "LuaExportStart(); LuaExportBeforeNextFrame(); "
                                "HORLOGE = 10; LuaExportBeforeNextFrame(); "
                                "RESULTAT = table.concat(JOUES, ' | ')")
        # 0.5 et la commande hors liste refusés ; rien de relâché 10 s après.
        self.assertEqual(resultat, "50 3002 1 | 50 3002 0")


class TestIcpEtDedDuF16(unittest.TestCase):
    """L'ICP du F-16 et son DED, refait d'après la table de DCS-BIOS — ici une
    table écrite pour le test, dans la même forme : la vraie n'est pas livrée
    (GPL), et le test ne va pas sur internet."""

    TABLE = '''module("F_16C_DED", package.seeall)

--- @type { [string]: TextDisplayItem[] }
local F_16C_DED = {
	["STPT LABEL"] = {
		{ alignment = "LFT", pages = { "STPT" }, id = "STPT LABEL", x = 7, y = 1 },
	},
	["STPT NUMBER"] = {
		{ alignment = "LFT", pages = { "STPT" }, id = "STPT NUMBER", x = 13, y = 1 },
	},
	["STPT NUMBER_inv"] = {
		{ alignment = "LFT", color = "i", pages = { "STPT" }, id = "STPT NUMBER_inv", x = 13, y = 1 },
	},
	-- Le même morceau à deux places, selon la page.
	["Value"] = {
		{ alignment = "LFT", pages = { "STPT" }, id = "Value", x = 9, y = 2 },
		{ alignment = "RGHT", pages = { "CRUS", "TIME" }, id = "Value", x = 24, y = 3 },
	},
	["CRUS LABEL"] = {
		{ pages = { "CRUS" }, id = "CRUS LABEL", x = 1, y = 1 },
	},
	["Hors ecran"] = {
		{ pages = { "STPT" }, id = "Hors ecran", x = 23, y = 6, flag = true },
	},
}

return F_16C_DED
'''

    def setUp(self):
        from tablette import ded
        self.ded = ded
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.fichier = Path(self.tmp.name) / "F_16C_DED-test.lua"
        self.empreinte = __import__("hashlib").sha256(self.TABLE.encode()).hexdigest()

    def tearDown(self):
        self.tmp.cleanup()

    def texte(self, lignes):
        return "".join("".join(t for t, _ in l) for l in lignes)

    # ------------------------------------------------------------ la table

    def test_table_lua_lue_sans_rien_executer(self):
        t = self.ded.table_lua('-- { pas ici\nx = { a = 1, ["b c"] = "d\\"e", { 2, true }, '
                               '[3] = nil; f = -1.5 }')
        self.assertEqual(t, {"a": 1, "b c": 'd"e', 1: [2, True], 3: None, "f": -1.5})
        for illisible in ('x = { os.exit() }', 'x = { a = 1', 'rien'):
            with self.assertRaises(ValueError):
                self.ded.table_lua(illisible)

    def test_le_ded_place_chaque_morceau(self):
        g = self.ded.Gabarit.lire(self.TABLE)
        self.assertEqual(len(g.places), 6)
        stpt = g.ecran({"STPT LABEL": "STPT", "STPT NUMBER_inv": "  5", "Value": "N 41",
                        "Hors ecran": "X", "Inconnu": "?"})
        self.assertEqual(stpt["page"], "STPT")
        lignes = stpt["lignes"]
        self.assertEqual([len(self.texte([l])) for l in lignes], [24] * 5)
        # Vidéo inverse sur tout le morceau, espaces compris.
        self.assertEqual(lignes[0], [["      STPT  ", False], ["  5", True], [" " * 9, False]])
        self.assertEqual(self.texte([lignes[1]]), "        N 41            ")
        # Une autre page : « Value » change de place, aligné à droite.
        crus = g.ecran({"CRUS LABEL": "CRUS", "Value": "250KT"})
        self.assertEqual(crus["page"], "CRUS")
        self.assertEqual(self.texte([crus["lignes"][2]]), " " * 19 + "250KT")
        # Un espace n'efface pas ce qu'un autre morceau a écrit.
        recouvert = g.ecran({"STPT NUMBER": "9", "STPT LABEL": "STPT      "})
        self.assertEqual(self.texte([recouvert["lignes"][0]]), "      STPT  9           ")
        self.assertEqual(g.ecran({})["page"], None)

    # ------------------------------------------------------------ le téléchargement

    def ouvrir(self, contenu, appels):
        class Reponse(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        def ouvrir(requete, timeout):
            appels.append(requete.full_url)
            if isinstance(contenu, Exception):
                raise contenu
            return Reponse(contenu)
        return ouvrir

    def attendre(self, table):
        for _ in range(200):
            g = table.gabarit()
            if g is not None or not table._fil.is_alive() and table._erreur:
                return g
            time.sleep(0.01)
        self.fail("chargement jamais fini")

    def test_telechargee_une_fois_verifiee_puis_gardee(self):
        from unittest import mock
        appels = []
        with mock.patch.object(self.ded, "EMPREINTE", self.empreinte):
            table = self.ded.TableDED(self.fichier, self.ouvrir(self.TABLE.encode(), appels))
            self.assertIsNone(table.gabarit())              # la page n'attend pas
            self.assertIn("téléchargement", str(table.raison()))
            self.assertIsNotNone(self.attendre(table))
            self.assertEqual(appels, [self.ded.URL])
            self.assertEqual(self.fichier.read_text(encoding="utf-8"), self.TABLE)
            # Relancé : le fichier gardé suffit.
            ailleurs = self.ded.TableDED(self.fichier, self.ouvrir(b"", appels))
            self.assertIsNotNone(self.attendre(ailleurs))
            self.assertEqual(len(appels), 1)
        # Une version fixée : celle d'un commit, pas d'une branche qui bouge.
        self.assertTrue(self.ded.URL.startswith(
            f"https://raw.githubusercontent.com/DCS-Skunkworks/dcs-bios/{self.ded._COMMIT}/"))

    def test_une_autre_table_est_refusee_et_rien_n_est_garde(self):
        appels = []
        table = self.ded.TableDED(self.fichier, self.ouvrir(self.TABLE.encode(), appels))
        self.assertIsNone(self.attendre(table))         # empreinte de la vraie table
        self.assertIn("empreinte différente", str(table.raison()))
        self.assertFalse(self.fichier.exists())
        # Pas un essai par image : le suivant attend une minute.
        table.gabarit()
        time.sleep(0.05)
        self.assertEqual(len(appels), 1)

    def test_hors_ligne_le_ded_dit_pourquoi(self):
        table = self.ded.TableDED(self.fichier, self.ouvrir(OSError("pas de réseau"), []))
        self.assertIsNone(self.attendre(table))
        self.assertIn("pas de réseau", str(table.raison()))
        self.assertIn("le clavier marche", str(table.raison()))

    def test_la_vraie_table_si_elle_est_deja_la(self):
        """Celle que le serveur a téléchargée sur ce PC : la forme de la
        version fixée, et la page STPT bien placée."""
        fichier = self.ded.fichier_table()
        if not fichier.exists():
            self.skipTest("table du DED pas encore téléchargée sur ce poste")
        donnees = fichier.read_bytes()
        self.assertEqual(__import__("hashlib").sha256(donnees).hexdigest(), self.ded.EMPREINTE)
        g = self.ded.Gabarit.lire(donnees.decode("utf-8"))
        self.assertGreater(len(g.places), 900)
        e = g.ecran({"STEERPOINT LABEL": "STPT", "STEERPOINT NUMBER": "  1",
                     "STEERPOINT Latitude": "LAT", "STEERPOINT Latitude Value": "N 41"})
        self.assertEqual(e["page"], "STPT")
        self.assertEqual(self.texte([e["lignes"][0]]).rstrip(), "      STPT    1")
        self.assertEqual(self.texte([e["lignes"][1]]).rstrip(), "   LAT  N 41")

    # ------------------------------------------------------------ l'ICP

    def test_liste_blanche_touches_et_ressorts(self):
        from tablette.appareils import f16c
        lua = appareils.lua_appareils().split('["F-16C_50"]')[1].split('\n  },')[0]
        self.assertIn("[17] = { [3002] = true", lua)
        self.assertIn("[17] = { [3030] = 1, [3031] = -1, [3032] = -1, [3033] = 1, [3034] = 1, "
                      "[3035] = -1 }", lua)
        self.assertIn("textes = { 6 }", lua)
        self.assertEqual(sorted(f16c.TOUCHES_ICP.values()), list(range(3002, 3020)))
        hornet = appareils.lua_appareils().split('["FA-18C_hornet"]')[1].split('\n  },')[0]
        self.assertNotIn("[17] = {", hornet)

    def client(self, appareil="F-16C_50", texte=None, table=None):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        pont = FauxPont(connecte=True, appareil=appareil)
        self.envois = []
        pont.appuyer = lambda *a: self.envois.append(a) or True
        pont.texte = lambda n: texte if n == 6 else None
        table = table or self.ded.TableDED(self.fichier, self.ouvrir(OSError("hors ligne"), []))
        return TestClient(create_app(Config(saved_games=Path(self.tmp.name)), pont,
                                     dossier_dcs=lambda: None, table_ded=table))

    def test_api_touches_et_cotes_du_dobber(self):
        c = self.client()
        self.assertEqual(c.get("/api/profil").json()["panneaux"], ["icp"])
        c.post("/api/icp", json={"touche": "ENTR", "enfonce": True})
        c.post("/api/icp", json={"touche": "RTN", "enfonce": True})
        c.post("/api/icp", json={"touche": "RTN", "enfonce": False})
        c.post("/api/icp", json={"touche": "INC", "enfonce": True})
        self.assertEqual(self.envois, [(17, 3016, True, 1), (17, 3032, True, -1),
                                       (17, 3032, False, -1), (17, 3030, True, 1)])
        self.assertEqual(c.post("/api/icp", json={"touche": "WX"}).status_code, 404)
        # Hornet piloté, F-16 choisi à la main : rien ne part.
        c = self.client("FA-18C_hornet")
        c.cookies.set("tablette_appareil", "f16c")
        self.assertEqual(c.post("/api/icp", json={"touche": "1", "enfonce": True})
                         .status_code, 409)
        c.cookies.clear()
        self.assertEqual(c.get("/api/ded").status_code, 404)        # pas de DED au Hornet
        self.assertEqual(self.envois, [])

    def test_api_ded(self):
        from unittest import mock
        texte = ("-----------------------------------------\nSTPT LABEL\nSTPT\n"
                 "-----------------------------------------\nSTPT NUMBER\n  1\n")
        with mock.patch.object(self.ded, "EMPREINTE", self.empreinte):
            self.fichier.write_bytes(self.TABLE.encode())
            table = self.ded.TableDED(self.fichier, self.ouvrir(OSError("hors ligne"), []))
            self.attendre(table)
            d = self.client(texte=texte, table=table).get("/api/ded").json()
            self.assertEqual(self.texte(d["ded"]["lignes"]).rstrip(), "      STPT    1")
            self.assertIsNone(d["raison"])
            muet = self.client(texte=None, table=table).get("/api/ded").json()
            self.assertEqual((muet["ded"], muet["raison"]),
                             (None, "DED : en attente de DCS (F-16 en vol)."))
        # Table absente : le DED dit pourquoi.
        sans = self.client(texte=texte).get("/api/ded").json()
        self.assertIsNone(sans["ded"])
        self.assertIn("DCS-BIOS", sans["raison"])

    @unittest.skipUnless(LUA_DCS.exists(), "moteur Lua de DCS absent")
    def test_le_script_lua_tient_le_dobber_de_son_cote(self):
        prelude = FAUX_DCS.replace('Name = "Christen Eagle II"', 'Name = "F-16C_50"') + r'''
RECUS = { "17 3032 1", "17 3032 -1", "17 3016 -1", "17 3016 1", "17 3033 1" }
JOUES = {}
package.preload["socket"] = function()
  return { gettime = function() return HORLOGE end, udp = function()
    return { settimeout = function() end, setsockname = function() return 1 end,
             receive = function() return table.remove(RECUS, 1) end, close = function() end,
             sendto = function(_, m) ENVOYES[#ENVOYES + 1] = m end } end }
end
function GetDevice(n)
  return { performClickableAction = function(_, c, v) JOUES[#JOUES + 1] = n .. " " .. c .. " " .. v end,
           get_argument_value = function() return 0 end }
end
''' + appareils.lua_appareils()
        resultat = executer_lua(prelude, SCRIPT_LUA,
                                "LuaExportStart(); LuaExportBeforeNextFrame(); "
                                "HORLOGE = 10; LuaExportBeforeNextFrame(); "
                                "RESULTAT = table.concat(JOUES, ' | ')")
        # RTN à +1 et ENTR à -1 refusés ; tenus plus de 5 s, tous relâchés.
        joues = resultat.split(" | ")
        self.assertEqual(joues[:3], ["17 3032 -1", "17 3016 1", "17 3033 1"])
        self.assertEqual(sorted(joues[3:]), ["17 3016 0", "17 3032 0", "17 3033 0"])


class TestReglagesDesEcrans(unittest.TestCase):
    """Luminosité, contraste, netteté, définition et filtres réglés écran par
    écran sur la tablette, appliqués par le PC avant la compression."""

    def setUp(self):
        from PIL import Image, ImageDraw
        self.Image = Image
        # Un TGP de nuit : gris sombre, un trait un peu plus clair au milieu.
        self.tgp = Image.new("RGB", (480, 480), (40, 40, 40))
        ImageDraw.Draw(self.tgp).rectangle((200, 100, 230, 380), fill=(70, 70, 70))

    def stats(self, image):
        from PIL import ImageStat
        return ImageStat.Stat(image.convert("L"))

    def test_courbe_eclaircit_les_gris_sans_toucher_noir_ni_blanc(self):
        from tablette.filtres import LUMINOSITE, table_tons
        for niveau in range(1, LUMINOSITE[1] + 1):
            table = table_tons(niveau)
            self.assertEqual((table[0], table[255]), (0, 255))
            self.assertGreater(table[60], 60)
            self.assertEqual(list(table), sorted(table))     # jamais d'inversion
        self.assertLess(table_tons(-2)[128], 128)
        self.assertEqual(table_tons(0), tuple(range(256)))
        self.assertGreater(table_tons(4)[40], 2 * 40)          # un TGP sombre ressort
        plus, moins = table_tons(0, 3), table_tons(0, -3)
        self.assertLess(plus[80], 80)                          # contraste : les tons s'écartent
        self.assertGreater(plus[180], 180)
        self.assertGreater(moins[0], 0)                        # ou se rapprochent
        self.assertEqual(list(plus), sorted(plus))

    def test_reglages_bornes_et_filtre_connu(self):
        from tablette.filtres import CONTRASTE, LUMINOSITE, Reglages, reglages
        self.assertEqual(reglages(99, -99, 99, 99, "vert"),
                         Reglages(LUMINOSITE[1], CONTRASTE[0], 5, 3, "vert"))
        self.assertEqual(reglages(), Reglages())
        with self.assertRaises(ValueError):
            reglages(filtre="sepia")

    def test_filtres(self):
        from tablette.filtres import Reglages, traiter
        original = self.tgp.copy()
        auto = traiter(self.tgp, Reglages(filtre="auto"))
        self.assertEqual(self.stats(auto).extrema[0], (0, 255))      # tout l'éventail
        self.assertEqual(traiter(self.tgp, Reglages(filtre="nb")).mode, "L")
        inverse = traiter(self.tgp, Reglages(filtre="inverse"))
        self.assertEqual(inverse.getpixel((0, 0)), (215, 215, 215))
        vert = traiter(self.tgp, Reglages(filtre="vert", luminosite=4)).getpixel((210, 200))
        self.assertGreater(vert[1], 2 * vert[0])                     # teinté vert
        rouge = traiter(self.tgp, Reglages(filtre="rouge")).getpixel((210, 200))
        self.assertGreater(rouge[0], 3 * rouge[2])
        self.assertEqual(self.tgp.tobytes(), original.tobytes())    # l'image copiée intacte

    def test_definition_et_nettete(self):
        from tablette.filtres import COTE_MAX, Reglages, traiter
        self.assertEqual(traiter(self.tgp, Reglages()).size, (480, 480))
        self.assertEqual(traiter(self.tgp, Reglages(definition=0)).size, (360, 360))
        self.assertEqual(traiter(self.tgp, Reglages(definition=2)).size, (720, 720))
        self.assertEqual(traiter(self.tgp, Reglages(definition=3)).size, (960, 960))
        grand = self.Image.new("RGB", (1500, 1000))
        self.assertEqual(traiter(grand, Reglages()).size, (COTE_MAX, 733))   # comme avant
        self.assertEqual(traiter(grand, Reglages(definition=3)).size, (2 * COTE_MAX, 1467))
        # Netteté : le bord du trait ressort davantage.
        bord = lambda im: im.getpixel((199, 240))[0]                 # noqa: E731
        self.assertLess(bord(traiter(self.tgp, Reglages(nettete=5))), bord(self.tgp))

    def video(self):
        from tablette.copie import Copie
        from tablette.ecrans_dcs import NOM_FICHIER, disposition_essai, generer
        from tablette.video import Video
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        saved = Path(tmp.name)
        (saved / "Config" / "MonitorSetup").mkdir(parents=True)
        (saved / "Config" / "MonitorSetup" / NOM_FICHIER).write_text(
            generer((0, 0, 2560, 1440), disposition_essai(2560, 1440), "test"), encoding="ascii")
        (saved / "Config" / "options.lua").write_text(
            '["multiMonitorSetup"] = "tablette",\n["width"] = 2560,\n["height"] = 1440,\n',
            encoding="utf-8")
        self.heure = [0.0]
        return Video(saved, capturer=lambda zones: Copie((2560, 1440),
                                                         {n: self.tgp for n in zones}),
                     lancement=lambda: None, horloge=lambda: self.heure[0])

    def test_image_reglee_avant_compression_et_par_reglage(self):
        from tablette.filtres import Reglages
        video = self.video()

        def ouvrir(donnees):
            return self.Image.open(io.BytesIO(donnees))
        normal, clair = video.image("LEFT_MFCD"), video.image("LEFT_MFCD", Reglages(luminosite=3))
        self.assertAlmostEqual(self.stats(ouvrir(normal)).mean[0], 44, delta=4)
        self.assertGreater(self.stats(ouvrir(clair)).mean[0], 90)
        self.assertNotEqual(video.image("LEFT_MFCD"), clair)    # chaque réglage son image
        self.assertEqual(ouvrir(normal).size, (480, 480))
        self.assertEqual(ouvrir(video.image("LEFT_MFCD", Reglages(definition=3))).size,
                         (960, 960))
        self.assertEqual(video.tailles["LEFT_MFCD"], (480, 480))
        # Un réglage quitté n'encombre pas la mémoire.
        self.heure[0] = 10.0
        video.image("LEFT_MFCD")
        self.assertEqual(list(video._jpeg), [("LEFT_MFCD", Reglages())])

    def test_api_transmet_les_reglages(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        from tablette.filtres import Reglages
        demandes = []

        class FausseVideo:
            tailles = {"LEFT_MFCD": (720, 720)}

            def image(self, viewport, reglages):
                demandes.append(reglages)
                return b"\xff\xd8\xff"
        client = TestClient(create_app(Config(saved_games=Path(".")), FauxPont(),
                                       FausseVideo(), dossier_dcs=lambda: None))
        client.cookies.set("tablette_appareil", "fa18c")
        r = client.get("/api/video/ddi_gauche?lum=3&contraste=-1&nettete=2&definition=3"
                       "&filtre=auto")
        self.assertEqual(r.headers["X-Taille-Source"], "720x720")
        client.get("/api/video/ddi_gauche")
        client.get("/api/video/ddi_gauche?lum=99")
        self.assertEqual(demandes, [Reglages(3, -1, 2, 3, "auto"), Reglages(), Reglages(8)])
        self.assertEqual(client.get("/api/video/ddi_gauche?filtre=sepia").status_code, 422)


class FauxPont:
    """L'état du lien avec DCS, réglé à la main."""

    def __init__(self, a_l_ecoute=True, connecte=False, appareil=None):
        self.a_l_ecoute, self.port_etat = a_l_ecoute, 7791
        self._etat = {"connecte": connecte, "appareil": appareil}

    def etat(self):
        return dict(self._etat)

    def dernier_appareil(self):
        return self._etat["appareil"]


class TestDiagnostic(unittest.TestCase):
    """La console de diagnostic, sur un faux Saved Games/DCS et des écrans
    décrits : rien du poste n'est lu, réparé ni déplacé."""

    PRINCIPAL = TestInstallation.PRINCIPAL
    VIRTUEL = TestInstallation.VIRTUEL

    def setUp(self):
        from tablette.installation import configurer_ecrans, installer_scripts
        TestInstallation.setUp(self)
        installer_scripts(self.saved)
        configurer_ecrans(self.saved, ecrans=[self.PRINCIPAL, self.VIRTUEL],
                          ouvert=lambda: False)
        self.ecrans = [self.PRINCIPAL, self.VIRTUEL]
        self.lance = False
        self.reseaux = [("Maison", "Private")]
        self.virtuel = ("ok", "« Virtual Display Driver » (2560×1440, 240 Hz)", [])
        self.reparer = []
        self.choix = {}

    def tearDown(self):
        self.tmp.cleanup()

    def test_configuration_du_pilote_gardee_jamais_remplacee(self):
        options = self.saved / "Config" / "options.lua"
        options.write_text(lire(options).replace('"tablette"', '"Mes MFD"'), encoding="utf-8")
        (self.saved / "Config" / "MonitorSetup" / "mesmfd.lua").write_text(
            "name = _('Mes MFD');\nLEFT_MFCD =\n{\n x = 2560;\n y = 0;\n width = 600;\n"
            " height = 600;\n}\n", encoding="utf-8")
        avant = lire(options)
        self.choix = {"mode": "existante", "configuration": "Mes MFD"}
        points = self.points()
        self.assertEqual(points["Écrans de DCS"].etat, "ok")
        self.assertIn("Mes MFD", points["Écran virtuel"].detail)
        self.assertEqual(self.reparer, [])                  # l'écran virtuel n'est pas touché
        self.assertEqual(lire(options), avant)
        options.write_text(avant.replace('"Mes MFD"', '"1camera"'), encoding="utf-8")
        point = self.points()["Écrans de DCS"]
        self.assertEqual(point.etat, "a_faire")
        self.assertIn("1camera", lire(options))             # dit, pas remis d'office

    def test_desinstallation_jamais_annulee_par_le_diagnostic(self):
        """Désinstallé pendant que DCS Tablette tournait : rien n'est remis."""
        from tablette.installation import desinstaller_scripts, retirer_ecrans
        desinstaller_scripts(self.saved)
        retirer_ecrans(self.saved, ouvert=lambda: False)
        options = lire(self.saved / "Config" / "options.lua")
        points = self.points()
        self.assertEqual(points["Installation"].etat, "a_faire")
        self.assertNotIn("Scripts dans DCS", points)
        self.assertEqual(self.reparer, [])
        self.assertFalse((self.saved / "Scripts" / "DCS-Tablette-Export.lua").exists())
        self.assertFalse((self.saved / "Config" / "MonitorSetup" / "tablette.lua").exists())
        self.assertEqual(lire(self.saved / "Config" / "options.lua"), options)
        # La copie d'origine a servi : supprimée, une future installation en prendra une neuve.
        self.assertFalse((self.saved / "Config" / "options.lua.avant-tablette").exists())

    def test_dcs_ouvert_rien_ne_bouge(self):
        """En vol, un écran qui s'endort ne doit pas faire perdre la tablette."""
        fichier = self.saved / "Config" / "MonitorSetup" / "tablette.lua"
        avant = lire(fichier)
        self.lance = True
        self.ecrans = [self.PRINCIPAL, (2560, 0, 1920, 1080, False)]
        point = self.points()["Écrans de DCS"]
        self.assertEqual(point.etat, "a_faire")
        self.assertEqual(point.detail, "« Tablette DCS » ne tombe plus sur les écrans : les "
                                       "écrans du cockpit sortent du second écran (1920×1080)")
        self.assertIn("Quitter DCS", point.solution[0])
        self.assertEqual(lire(fichier), avant)
        self.assertEqual(self.reparer, [False])              # écran virtuel : constaté, pas déplacé

    def test_dcs_deborde_sur_un_ecran_du_pilote(self):
        """Photo d'un pilote, le 01/11/2026 : l'écran virtuel est repassé à une
        définition plus petite, Windows a rapproché l'écran vertical, et DCS,
        toujours à la largeur d'avant, déborde dessus. On dit les deux."""
        from tablette.langues import dans
        self.lance = True
        self.ecrans = [(0, 0, 2560, 1440, True, False), (2560, 0, 1920, 1080, False, True),
                       (4480, 0, 1080, 1920, False, False)]
        point = self.points()["Écrans de DCS"]
        self.assertEqual(point.etat, "a_faire")
        self.assertEqual(point.detail, "« Tablette DCS » ne tombe plus sur les écrans : les "
                                       "écrans du cockpit sortent de l'écran virtuel (1920×1080), "
                                       "et la fenêtre de DCS (5120×1440) recouvre votre écran "
                                       "1080×1920")
        self.assertEqual(dans(point.detail, "en"),
                         '"Tablette DCS" no longer fits the displays: the cockpit displays fall '
                         'outside the virtual display (1920×1080), and the DCS window '
                         '(5120×1440) covers your 1080×1920 display')

    def test_ecran_virtuel_parti_dcs_recouvre_l_ecran_qui_a_pris_sa_place(self):
        """Paramètres → Écran d'un pilote, le 01/11/2026 : l'écran virtuel est
        repassé en 1920×1080 à gauche, son écran réel a pris sa place à droite,
        et DCS, toujours en 5120×1440, le recouvre. « En attente » ne suffit
        pas : c'est à régler, et on dit quel écran DCS recouvre."""
        self.choix = {"mode": "second_ecran", "physique": False}
        self.lance = True
        self.ecrans = [(0, 0, 2560, 1440, True, False), (2560, 0, 2560, 1440, False, False),
                       (-1920, 420, 1920, 1080, False, True)]
        point = self.points()["Écrans de DCS"]
        self.assertEqual((point.etat, point.detail),
                         ("a_faire", "en attente de l'écran virtuel, et la fenêtre de DCS "
                                     "(5120×1440) recouvre votre écran 2560×1440"))
        self.assertIn("Quitter DCS", point.solution[0])
        self.lance = False
        self.virtuel = ("manque", "non placé", [])
        point = self.points()["Écrans de DCS"]
        self.assertEqual(point.etat, "a_faire")
        self.assertIn("Remettre d'abord l'écran virtuel", point.solution[0])
        # Ailleurs que sous la fenêtre de DCS, un écran réel ne gêne pas : on attend.
        self.ecrans = [(0, 0, 2560, 1440, True, False), (-2560, 0, 2560, 1440, False, False)]
        self.assertEqual(self.points()["Écrans de DCS"].etat, "attente")

    def test_un_ecran_de_gauche_decale_est_signale_puis_aligne(self):
        """Pilote du 01/11/2026 : son écran 2 à gauche du principal, un peu plus
        bas, et DCS parti dessus. Signalé ; aligné tout seul DCS fermé s'il l'a
        accepté à l'installation, pas en boucle après un refus de Windows."""
        titre = "Écrans de Windows"
        self.ecrans = list(TestInstallation.PILOTE)
        self.lance = True
        point = self.points()[titre]
        self.assertEqual((point.etat, point.detail),
                         ("a_faire", "votre écran 1920×1080 décalés en hauteur par rapport à "
                                     "l'écran principal : DCS ouvre sa fenêtre à partir d'eux"))
        self.assertIn("Installer.bat", point.solution[0])
        self.choix = {"mode": "second_ecran", "physique": False, "ranger": True}
        rangements = []
        self.assertIn("Vérifier", self.points(self.diagnostic(
            ranger=lambda: rangements.append(1)), forcer=True)[titre].solution[0])
        self.assertEqual(rangements, [])                  # DCS ouvert : on ne touche à rien
        self.lance = False
        # Entre deux vérifications demandées, rien ne bouge : on le dit.
        point = self.points(self.diagnostic(ranger=lambda: rangements.append(1)))[titre]
        self.assertEqual((point.etat, rangements), ("a_faire", []))
        point = self.points(self.diagnostic(ranger=lambda: rangements.append(1)), forcer=True)[titre]
        self.assertEqual((point.etat, rangements), ("repare", [1]))
        refus = self.diagnostic(ranger=lambda: rangements.append(2) or "refusé")
        self.assertEqual(self.points(refus, forcer=True)[titre].etat, "manque")
        self.assertEqual(self.points(refus)[titre].etat, "a_faire")      # pas tout seul
        self.assertEqual(self.points(refus, forcer=True)[titre].etat, "manque")  # « Vérifier »
        self.assertEqual(rangements, [1, 2, 2])
        self.ecrans = [self.PRINCIPAL, self.VIRTUEL]
        self.assertEqual(self.points()[titre].etat, "ok")

    def remettre_au_demarrage(self, choix, ecrans_vus):
        from tablette.diagnostic import remettre_au_demarrage
        attentes, affiche = [], []
        journal = self.saved / "DCS-Tablette" / "ecrans.log"
        code = remettre_au_demarrage(self.saved, journal, self.diagnostic(),
                                     ecrans=lambda: ecrans_vus.pop(0) if ecrans_vus
                                     else self.ecrans, choix=lambda: choix,
                                     attendre=attentes.append, afficher=affiche.append)
        return code, attentes, journal.read_text(encoding="utf-8"), affiche

    def test_ouverture_de_windows_attend_l_ecran_virtuel_puis_repare(self):
        """Lancé sans fenêtre à l'ouverture de Windows : l'écran virtuel arrive
        après la session, on l'attend ; puis les réparations du diagnostic,
        forcées, et ce qui a été vu dans un journal."""
        from tablette.diagnostic import POSE_DES_ECRANS_S
        self.ecrans = [(0, 0, 2560, 1440, True, False), (2560, 0, 2560, 1440, False, True)]
        sans_virtuel = [(0, 0, 2560, 1440, True, False)]
        code, attentes, journal, affiche = self.remettre_au_demarrage(
            {"mode": "second_ecran", "physique": False}, [sans_virtuel, sans_virtuel])
        self.assertEqual(code, 0)
        self.assertEqual(attentes, [2, 2, POSE_DES_ECRANS_S])
        self.assertEqual(self.reparer, [True])           # forcé : DCS fermé, on remet
        self.assertIn("ouverture de Windows", journal.splitlines()[0])
        self.assertIn("Écrans de DCS : « Tablette DCS » : 4 écrans sur le second écran",
                      journal)
        self.assertEqual(journal.splitlines(), [str(l) for l in affiche])

    def test_ouverture_de_windows_dit_ce_qui_reste_a_regler(self):
        """L'écran virtuel parti, un écran du pilote sous la fenêtre de DCS : à
        régler, et dit dans le journal. Sans écran virtuel voulu (écran réel
        donné, mode essai), rien à attendre."""
        self.lance = False
        self.choix = {"mode": "second_ecran", "physique": False}
        self.virtuel = ("manque", "non placé : Windows n'a pas gardé la position demandée", [])
        self.ecrans = [(0, 0, 2560, 1440, True, False), (2560, 0, 2560, 1440, False, False),
                       (-1920, 420, 1920, 1080, False, True)]
        code, attentes, journal, _ = self.remettre_au_demarrage(
            {"mode": "second_ecran", "physique": False}, [])
        self.assertEqual(code, 1)
        self.assertIn("recouvre votre écran 2560×1440", journal)
        for choix in ({"mode": "second_ecran", "physique": True}, {"mode": "essai"}):
            self.assertNotIn(2, self.remettre_au_demarrage(choix, [])[1])

    def test_ecran_reel_pris_seulement_s_il_a_ete_donne(self):
        self.choix = {"mode": "second_ecran", "physique": False}
        self.ecrans = [(0, 0, 2560, 1440, True, False), (2560, 0, 2560, 1440, False, False)]
        self.virtuel = ("manque", "aucun : les écrans du cockpit iraient sur la vue", [])
        point = self.points()["Écrans de DCS"]
        # Pas pris pour les écrans du cockpit ; mais sous la fenêtre de DCS,
        # réglée pour l'écran virtuel d'avant : c'est à régler.
        self.assertTrue(point.detail.startswith("en attente de l'écran virtuel"), point.detail)
        self.assertEqual(point.etat, "a_faire")
        self.assertEqual(self.reparer[-1:], [False])
        self.points(forcer=True)
        self.assertEqual(self.reparer[-1:], [True])

    def diagnostic(self, **autres):
        from tablette.diagnostic import Diagnostic

        def virtuel(reparer, physique=False):
            self.reparer.append(reparer)
            return self.virtuel
        def ecrire(choix):
            self.choix = dict(choix)
        reglages = dict(ouvert=lambda: self.lance, ecrans=lambda: self.ecrans,
                        virtuel=virtuel, lancement=lambda: None,
                        reseaux=lambda: self.reseaux, choix=lambda: self.choix, ecrire=ecrire)
        reglages.update(autres)
        return Diagnostic(self.saved, **reglages)

    def points(self, diagnostic=None, forcer=False):
        diagnostic = diagnostic or self.diagnostic()
        return {p.titre: p for p in diagnostic.verifier(forcer)}

    def test_tout_en_place_rien_a_regler(self):
        d = self.diagnostic()
        points = self.points(d)
        self.assertEqual({p.etat for p in points.values()}, {"ok", "attente"},
                         {t: (p.etat, p.detail) for t, p in points.items()})
        self.assertEqual(points["Écrans de DCS"].detail,
                         "« Tablette DCS » : 4 écrans sur le second écran")
        self.assertEqual(d.etat()["problemes"], 0)
        self.assertEqual(d.etat()["journal"], [])

    def test_scripts_d_une_ancienne_version_recopies(self):
        from tablette.installation import scripts_a_jour
        (self.saved / "Scripts" / "DCS-Tablette-Export.lua").write_text("-- 1.2.1")
        d = self.diagnostic()
        self.assertEqual(self.points(d)["Scripts dans DCS"].etat, "repare")
        self.assertTrue(scripts_a_jour(self.saved))
        self.assertEqual(d.etat()["journal"][0]["titre"], "Scripts dans DCS")
        self.assertEqual(self.points(d)["Scripts dans DCS"].etat, "ok")

    def plein_ecran(self):
        options = self.saved / "Config" / "options.lua"
        options.write_text(lire(options).replace('["fullScreen"] = false', '["fullScreen"] = true')
                           .replace('"tablette"', '"1camera"'), encoding="utf-8")
        return options

    def test_dcs_repasse_en_plein_ecran_remis_dcs_ferme(self):
        options = self.plein_ecran()
        point = self.points()["Réglages de DCS"]
        self.assertEqual(point.etat, "repare")
        self.assertIn("1camera", point.detail)
        self.assertIn('["fullScreen"] = false', lire(options))
        self.assertIn('"tablette"', lire(options))

    def test_dcs_ouvert_ses_reglages_ne_sont_pas_touches(self):
        options = self.plein_ecran()
        avant = lire(options)
        self.lance = True
        point = self.points()["Réglages de DCS"]
        self.assertEqual(point.etat, "a_faire")
        self.assertIn("Quitter DCS", point.solution[0])
        self.assertEqual(lire(options), avant)

    def test_ecran_virtuel_change_configuration_reecrite(self):
        from tablette.ecrans_dcs import zones_actives
        self.ecrans = [self.PRINCIPAL, (2560, 0, 1920, 1080, False)]
        point = self.points()["Écrans de DCS"]
        self.assertEqual(point.etat, "repare")
        for x, y, l, h in zones_actives(self.saved).values():
            self.assertTrue(2560 <= x and x + l <= 4480 and y + h <= 1080)

    def test_configuration_d_avant_les_ecrans_du_kiowa_recrite(self):
        """Écrite par la 1.11.1, tout en carrés : le Kiowa y est étiré et
        coupé. Dit DCS ouvert, récrite DCS fermé, puis laissée en paix."""
        from tablette.ecrans_dcs import a_leur_forme, disposition_second_ecran, generer
        fichier = self.saved / "Config" / "MonitorSetup" / "tablette.lua"
        ancienne = generer((0, 0, 2560, 1440), disposition_second_ecran(2560, 1440, 2560, 1440),
                           "Vue sur l'ecran principal, ecrans exportes sur le second")
        fichier.write_text(ancienne, encoding="ascii")
        self.lance = True
        point = self.points()["Écrans de DCS"]
        self.assertEqual(point.etat, "a_faire")
        self.assertIn("Kiowa", point.detail)
        self.assertIn("Quitter DCS", point.solution[0])
        self.assertEqual(lire(fichier), ancienne)
        self.lance = False
        self.assertEqual(self.points()["Écrans de DCS"].etat, "repare")
        self.assertTrue(a_leur_forme(lire(fichier), 5120, 1440, appareils.formes()))
        self.assertEqual(self.points()["Écrans de DCS"].etat, "ok")

    def test_configuration_retouchee_a_la_main_gardee(self):
        fichier = self.saved / "Config" / "MonitorSetup" / "tablette.lua"
        retouche = lire(fichier).replace("width = 720;", "width = 700;")
        fichier.write_text(retouche, encoding="ascii")
        self.assertEqual(self.points()["Écrans de DCS"].etat, "ok")
        self.assertEqual(lire(fichier), retouche)

    def test_reseau_public_dit_comment_le_passer_en_prive(self):
        self.reseaux = [("ORBI46 2", "Public")]
        point = self.points()["Réseau du PC"]
        self.assertEqual(point.etat, "a_faire")
        self.assertIn("Privé", point.solution[0])

    def test_reseau_public_ou_la_tablette_se_connecte_n_est_plus_signale(self):
        """Retour d'un pilote, 08/11/2026 : en réseau Public, tout marche ;
        l'alerte ne doit pas rester. Une tablette connectée le prouve, et le
        réseau est retenu ; « Ne plus le signaler » l'accepte aussi."""
        self.reseaux = [("ORBI46 2", "Public")]
        d = self.diagnostic()
        self.assertEqual(self.points(d)["Réseau du PC"].etat, "a_faire")
        d.tablette_vue("192.168.1.20")
        point = self.points(d)["Réseau du PC"]
        self.assertEqual((point.etat, point.detail),
                         ("ok", "« ORBI46 2 » en réseau Public, mais la tablette s'y connecte : "
                                "rien à régler"))
        self.assertEqual(self.choix["reseaux_publics"], ["ORBI46 2"])
        # Retenu : un autre lancement, sans tablette, ne le redit pas.
        self.assertEqual(self.points()["Réseau du PC"].etat, "ok")
        # Un autre réseau public, acquitté à la main.
        self.reseaux = [("Hotel", "Public")]
        d = self.diagnostic()
        self.assertEqual(self.points(d)["Réseau du PC"].etat, "a_faire")
        d.ignorer_reseau()
        self.assertEqual(self.points(d)["Réseau du PC"].etat, "ok")
        self.assertEqual(self.choix["reseaux_publics"], ["ORBI46 2", "Hotel"])

    def test_ecran_virtuel_remis_seulement_quand_on_le_demande(self):
        """Retour d'un pilote, 09/11/2026 : il déplaçait son écran virtuel, la
        tablette le remettait aussitôt. Plus de remise toute seule entre deux
        vérifications : au lancement, à l'ouverture de Windows et sur
        « Vérifier » seulement."""
        self.virtuel = ("manque", "Écran virtuel non placé : Windows refuse", ["À la main"])
        d = self.diagnostic()
        self.points(d)
        self.points(d)
        self.points(d, forcer=True)
        self.assertEqual(self.reparer, [False, False, True])

    def test_ecrans_a_ma_main_rien_n_est_deplace_ni_reecrit(self):
        """« À ma main » : l'écran virtuel où le pilote l'a mis (760×760 sous le
        principal, une configuration à lui), rien de déplacé ni de réécrit,
        même sur « Vérifier » ; seulement ce qui cloche, dit."""
        from tablette.ecrans_dcs import generer, regler_options
        fichier = self.saved / "Config" / "MonitorSetup" / "tablette.lua"
        fichier.write_text(generer((0, 0, 3440, 1440), {"CENTER_MFCD": (0, 1440, 760, 760)},
                                   "A ma main"), encoding="ascii")
        regler_options(self.saved, 3440, 2520)
        avant = (lire(fichier), lire(self.saved / "Config" / "options.lua"))
        self.choix = {"mode": "second_ecran", "physique": False, "a_la_main": True}
        self.ecrans = [(0, 0, 3440, 1440, True, False), (760, 1440, 1920, 1080, False, False),
                       (0, 1440, 760, 760, False, True)]
        points = self.points(forcer=True)
        self.assertEqual(self.reparer, [])
        self.assertEqual((lire(fichier), lire(self.saved / "Config" / "options.lua")), avant)
        self.assertEqual((points["Écran virtuel"].etat, points["Écran virtuel"].detail),
                         ("ok", "à votre main : 760×760 en (0, 1440)"))
        # L'écran réel du dessous est sous la fenêtre de DCS sans recevoir de zone :
        # il resterait noir. Dit, avec la page où le régler.
        point = points["Écrans de DCS"]
        self.assertEqual(point.etat, "a_faire")
        self.assertIn("il restera noir", point.detail)
        self.assertIn("/ecrans", point.solution[0])
        fichier.write_text(generer((0, 0, 3440, 1440), {"CENTER_MFCD": (0, 1440, 760, 760),
                                                        "LEFT_MFCD": (900, 1500, 700, 700)},
                                   "A ma main"), encoding="ascii")
        point = self.points()["Écrans de DCS"]
        self.assertEqual((point.etat, point.detail),
                         ("ok", "« Tablette DCS » : 2 écrans, à votre main"))
        self.assertEqual(self.points()["Réglages de DCS"].detail, "3440×2520, fenêtré")

    def test_signal_de_dcs(self):
        logs = self.saved / "Logs"
        logs.mkdir()
        (logs / "dcs.log").write_text(
            "2026-10-30 21:00:00.000 INFO    DCS-TABLETTE (Main): charge (LuaSocket : oui)\n"
            "2026-10-30 21:00:01.000 ERROR   DCS-TABLETTE (Main): port 7790 deja pris\n",
            encoding="utf-8")
        titre = "Script de la tablette dans DCS"
        self.assertEqual(self.points(self.diagnostic(pont=FauxPont(a_l_ecoute=False)))[titre]
                         .etat, "manque")
        self.assertEqual(self.points(self.diagnostic(pont=FauxPont()))[titre].etat, "attente")
        self.lance = True
        point = self.points(self.diagnostic(pont=FauxPont()))[titre]
        self.assertEqual(point.etat, "a_faire")
        self.assertIn("port 7790 deja pris", point.detail)
        point = self.points(self.diagnostic(pont=FauxPont(connecte=True, appareil="FA-18C_hornet")))[titre]
        self.assertEqual((point.etat, point.detail),
                         ("ok", "DCS parle à la tablette : FA-18C_hornet"))

    def test_au_menu_de_dcs_le_script_n_est_pas_a_regler(self):
        """Photo d'un pilote, le 01/11/2026 : « à régler » au menu de DCS, où le
        script ne peut encore rien dire — Export.lua est lu au début d'une
        mission. Une mission chargée et toujours rien : là, c'est à régler."""
        titre = "Script de la tablette dans DCS"
        self.lance = True
        self.assertEqual(self.points(self.diagnostic(pont=FauxPont()))[titre].etat, "a_faire")
        (self.saved / "Logs").mkdir()
        journal = self.saved / "Logs" / "dcs.log"
        journal.write_text("2026-10-31 21:39:28.347 INFO    Dispatcher (Main): //=== END OF "
                           "INIT ======================================//\n", encoding="utf-8")
        point = self.points(self.diagnostic(pont=FauxPont()))[titre]
        self.assertEqual((point.etat, point.detail),
                         ("attente", "pas encore de mission : le script démarre avec elle"))
        with open(journal, "a", encoding="utf-8") as f:
            f.write("2026-10-31 21:40:37.425 INFO    Dispatcher (Main): loadMission C:\\Users\\"
                    "pilote\\Saved Games\\DCS\\Tracks\\Multiplayer\\Foothold.trk\n")
        point = self.points(self.diagnostic(pont=FauxPont()))[titre]
        self.assertEqual(point.etat, "a_faire")
        self.assertIn("rien sous DCS-TABLETTE", point.detail)

    def test_une_verification_qui_plante_ne_bloque_rien(self):
        def panne():
            raise OSError("EnumDisplayMonitors")
        points = self.points(self.diagnostic(ecrans=panne))
        self.assertIn("non vérifié", points["Écrans de DCS"].detail)
        self.assertEqual(points["Réseau du PC"].etat, "ok")

    def test_premiere_fois_sans_dossier_de_dcs(self):
        (self.saved / "Config" / "options.lua").unlink()
        points = self.points()
        self.assertEqual(points["Dossier de DCS"].etat, "manque")
        self.assertNotIn("Scripts dans DCS", points)

    def test_dcs_et_dcs_openbeta_le_dossier_pris_est_dit(self):
        """Les deux dossiers côte à côte : lequel a été pris, et s'il faut
        réinstaller parce que DCS s'est lancé depuis avec l'autre."""
        racine = TestInstallation.deux_dossiers(self)
        dcs, beta = racine / "DCS", racine / "DCS.openbeta"
        TestInstallation.lance_le(dcs, 1_700_000_000)
        TestInstallation.lance_le(beta, 1_800_000_000)
        self.saved = beta
        point = self.points()["Dossier de DCS"]
        self.assertEqual(point.etat, "ok")
        self.assertEqual(point.detail,
                         f"{beta} (celui du dernier lancement de DCS ; DCS existe aussi)")
        TestInstallation.lance_le(dcs, 1_900_000_000)
        point = self.points()["Dossier de DCS"]
        self.assertEqual(point.etat, "a_faire")
        self.assertEqual(point.detail, f"{beta}, mais DCS s'est lancé plus récemment avec DCS")
        self.assertIn("Relancer Installer.bat", point.solution[0])

    def test_la_tablette_vue_par_l_api(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        self.reseaux = [("Maison", "Private")]
        self.ecrans = [self.PRINCIPAL, (2560, 0, 1920, 1080, False)]      # à réécrire
        self.lance = True
        d = self.diagnostic()
        d.verifier()
        client = TestClient(create_app(Config(saved_games=self.saved), FauxPont(),
                                       dossier_dcs=lambda: None, diagnostic=d))
        self.assertEqual(client.get("/api/etat").json()["problemes"], 1)
        self.assertEqual(client.post("/api/diagnostic").status_code, 422)    # POST vide
        corps = client.post("/api/diagnostic", json={"verifier": True}).json()
        tablette = next(p for p in corps["points"] if p["titre"] == "Tablette")
        self.assertEqual(tablette["etat"], "ok")
        self.assertEqual(corps["problemes"], 1)
        self.assertEqual(client.get("/api/diagnostic").json()["points"], corps["points"])
        # « Ne plus le signaler », pour le réseau public seulement.
        self.assertEqual(client.post("/api/diagnostic/ignorer", json={"point": "autre"})
                         .status_code, 422)
        self.reseaux = [("Hotel", "Public")]
        d._reseau = None
        d.verifier()
        corps = client.post("/api/diagnostic/ignorer", json={"point": "reseau"}).json()
        reseau = next(p for p in corps["points"] if p["titre"] == "Réseau du PC")
        self.assertEqual(reseau["etat"], "ok")
        self.assertEqual(self.choix["reseaux_publics"], ["Hotel"])

    def test_derniere_ligne_du_script_dans_dcs_log(self):
        from tablette.diagnostic import derniere_ligne_tablette
        self.assertIsNone(derniere_ligne_tablette(self.saved))
        (self.saved / "Logs").mkdir()
        (self.saved / "Logs" / "dcs.log").write_text(
            "2026-10-30 21:00:00.000 INFO    DCS-TABLETTE (Main): pret : appuis ecoutes\n"
            "2026-10-30 21:00:02.000 INFO    EDCORE (Main): autre chose\n", encoding="utf-8")
        self.assertEqual(derniere_ligne_tablette(self.saved), (False, "pret : appuis ecoutes"))

    def test_tout_se_traduit_pour_une_tablette_en_anglais(self):
        """Quel que soit l'état, aucune phrase ne reste en français sur une
        tablette anglaise, et la fenêtre du PC garde le français."""
        from tablette import langues
        from tablette.ecran_virtuel import remettre
        langues.manquants.clear()
        self.reseaux = [("Maison", "Public")]
        self.virtuel = remettre(False, lister=lambda: [PRINCIPAL, ecran(x=-2560)])
        options = self.saved / "Config" / "options.lua"
        options.write_text(lire(options).replace('"tablette"', '"1camera"'), encoding="utf-8")
        textes = []
        for lance, pont in ((False, None), (True, FauxPont()), (True, FauxPont(a_l_ecoute=False))):
            self.lance = lance
            d = self.diagnostic(pont=pont)
            d.verifier()
            d.tablette_vue("192.168.1.20")
            d.verifier()
            textes.append(langues.dans(d.etat(), "en"))
        self.assertEqual(langues.manquants, set())
        titres = {p["titre"] for etat in textes for p in etat["points"]}
        self.assertTrue({"DCS folder", "Virtual display", "DCS settings", "PC network",
                         "Tablet script in DCS"} <= titres, titres)
        self.assertEqual(d.etat()["points"][0]["titre"], "Dossier de DCS")


class TestRangerEcrans(unittest.TestCase):
    """Les écrans réels décalés à gauche du principal, alignés avec l'accord
    du pilote, et l'écran principal qu'il choisit : sur des écrans décrits,
    rien du poste n'est déplacé."""

    def test_l_ecran_de_gauche_est_aligne_en_haut_et_c_est_verifie(self):
        from dataclasses import replace

        from tablette.ecran_virtuel import ranger
        gauche = ecran("\\\\.\\DISPLAY2", "NVIDIA", "PCI", -1920, 420, 1920, 1080, 60)
        avant = [PRINCIPAL, ecran("\\\\.\\DISPLAY3"), gauche]
        apres = [PRINCIPAL, ecran("\\\\.\\DISPLAY3"), replace(gauche, y=0)]
        demandes = []
        listes = [avant, apres]
        self.assertIsNone(ranger(lister=lambda: listes.pop(0),
                                 deplacer=lambda places: demandes.extend(
                                     (e.nom, x, y) for e, x, y in places),
                                 attendre=lambda s: None))
        self.assertEqual(demandes, [("\\\\.\\DISPLAY2", -1920, 0)])
        # Windows ne garde pas la place : on le dit.
        self.assertIn("pas gardé", ranger(lister=lambda: avant, deplacer=lambda places: None,
                                          attendre=lambda s: None))
        # Déjà aligné : rien à déplacer.
        self.assertIsNone(ranger(lister=lambda: apres, deplacer=lambda places: 1 / 0))

    def test_l_ecran_choisi_devient_le_principal_sans_changer_la_disposition(self):
        """Windows veut le principal en (0, 0) : tous les écrans sont décalés
        d'autant, lui d'abord, et on vérifie qu'il l'est devenu."""
        from dataclasses import replace

        from tablette.ecran_virtuel import rendre_principal
        gauche = ecran("\\\\.\\DISPLAY2", "NVIDIA", "PCI", -1920, 0, 1920, 1080, 60)
        avant = [PRINCIPAL, ecran("\\\\.\\DISPLAY3"), gauche]
        apres = [replace(PRINCIPAL, x=1920, principal=False),
                 ecran("\\\\.\\DISPLAY3", x=4480), replace(gauche, x=0, principal=True)]
        demandes = []

        def deplacer(places, principal=None):
            demandes.append(([(e.nom, x, y) for e, x, y in places], principal.nom))
        listes = [avant, apres]
        self.assertIsNone(rendre_principal(gauche, lister=lambda: listes.pop(0),
                                           deplacer=deplacer, attendre=lambda s: None))
        self.assertEqual(demandes, [([("\\\\.\\DISPLAY2", 0, 0), ("\\\\.\\DISPLAY1", 1920, 0),
                                      ("\\\\.\\DISPLAY3", 4480, 0)], "\\\\.\\DISPLAY2")])
        # Windows n'en fait rien : on le dit.
        self.assertIn("pas changé", rendre_principal(gauche, lister=lambda: avant,
                                                     deplacer=deplacer, attendre=lambda s: None))
        # Déjà le principal, ou débranché entre-temps : rien à déplacer.
        self.assertIsNone(rendre_principal(PRINCIPAL, lister=lambda: avant,
                                           deplacer=lambda *a, **k: 1 / 0))
        self.assertIn("plus sur le bureau", rendre_principal(
            gauche, lister=lambda: [PRINCIPAL], deplacer=lambda *a, **k: 1 / 0))

    def test_un_ecran_reel_se_nomme_par_son_modele(self):
        """Deux écrans d'une même carte se distinguent par leur modèle ;
        l'écran virtuel garde le nom de son pilote."""
        from dataclasses import replace
        self.assertEqual(str(replace(PRINCIPAL, modele="MAG 274Q X24").texte),
                         "« MAG 274Q X24 » (2560×1440, 240 Hz)")
        self.assertEqual(str(replace(ecran(), modele="VDD by MTT").texte),
                         "« Virtual Display Driver » (2560×1440, 240 Hz)")
        self.assertEqual(str(PRINCIPAL.texte), "« AMD Radeon RX 9070 XT » (2560×1440, 240 Hz)")


class TestRemettreEcranVirtuel(unittest.TestCase):
    def remettre(self, listes, reparer=True, refus=None):
        from tablette.ecran_virtuel import remettre
        listes = list(listes)
        appels = []

        def appliquer(p):
            appels.append((p.x, p.y))
            return refus
        etat = remettre(reparer, lister=lambda: listes.pop(0) if len(listes) > 1 else listes[0],
                        etendre=lambda: True, appliquer=appliquer, attendre=lambda s: None)
        return etat, appels

    def test_en_place(self):
        (etat, detail, _), appels = self.remettre([[PRINCIPAL, ecran(modes=MODES_VDD)]])
        self.assertEqual((etat, appels), ("ok", []))
        self.assertIn("Virtual Display Driver", detail)

    def test_deplace_remis(self):
        (etat, detail, _), appels = self.remettre(
            [[PRINCIPAL, ecran(x=-2560, modes=MODES_VDD)], [PRINCIPAL, ecran(x=-2560, modes=MODES_VDD)],
             [PRINCIPAL, ecran(modes=MODES_VDD)]])
        self.assertEqual((etat, appels), ("repare", [(2560, 0)]))

    def test_deplace_sans_reparer(self):
        (etat, _, solution), appels = self.remettre([[PRINCIPAL, ecran(x=-2560, modes=MODES_VDD)]],
                                                    reparer=False)
        self.assertEqual((etat, appels), ("a_faire", []))
        self.assertIn("Vérifier", solution[0])

    def test_absent_rien_n_est_installe(self):
        (etat, _, solution), appels = self.remettre([[PRINCIPAL]])
        self.assertEqual((etat, appels), ("manque", []))
        self.assertIn("Installer.bat", solution[0])

    def test_refuse_par_windows(self):
        (etat, detail, solution), _ = self.remettre(
            [[PRINCIPAL, ecran(x=-2560, modes=MODES_VDD)]], refus="Windows refuse ce réglage")
        self.assertEqual(etat, "manque")
        self.assertIn("Windows refuse", detail)
        self.assertIn("Paramètres", solution[0])


class TestDisposition(unittest.TestCase):
    """L'aperçu de la disposition des écrans (apercu.py, /api/disposition),
    sur des écrans décrits et un faux Saved Games/DCS réglé comme le ferait
    Installer.bat : rien du poste n'est lu, et rien n'est écrit."""

    def setUp(self):
        TestInstallation.setUp(self)

    def tearDown(self):
        self.tmp.cleanup()

    def installer(self, *ecrans, essai=False):
        """« Tablette DCS » écrite pour ces écrans et choisie dans options.lua."""
        from tablette.installation import configurer_ecrans
        complet, lignes = configurer_ecrans(
            self.saved, essai, [(e.x, e.y, e.largeur, e.hauteur, e.principal, e.virtuel)
                                for e in ecrans], ouvert=lambda: False)
        self.assertTrue(complet, lignes)

    def apercu(self, ecrans, appareil=None):
        from tablette.apercu import apercu
        return apercu(ecrans, self.saved, appareil)

    @staticmethod
    def rect(o):
        return (o["x"], o["y"], o["largeur"], o["hauteur"])

    def problemes(self, d):
        """Ce qui gêne, par nom, en français."""
        trouves = {e["nom"]: e["problemes"] for e in d["ecrans"] if e["problemes"]}
        trouves.update({z["nom"]: z["problemes"] for z in d["zones"] if z["problemes"]})
        if d["kneeboard"] and d["kneeboard"]["problemes"]:
            trouves["KNEEBOARD"] = d["kneeboard"]["problemes"]
        self.assertEqual(d["problemes"], sum(len(p) for p in trouves.values()))
        return {nom: [str(p) for p in liste] for nom, liste in trouves.items()}

    def test_ecran_virtuel_a_droite(self):
        """La disposition d'Installer.bat : tout sur l'écran virtuel, le
        kneeboard en bas à droite de la fenêtre, rien qui gêne."""
        virtuel = ecran()
        self.installer(PRINCIPAL, virtuel)
        d = self.apercu([PRINCIPAL, virtuel])
        self.assertEqual(d["configuration"], "Tablette DCS")
        self.assertIsNone(d["raison"])
        self.assertEqual(self.rect(d["fenetre"]), (0, 0, 5120, 1440))
        self.assertEqual(self.rect(d["cadre"]), (0, 0, 5120, 1440))
        self.assertEqual([(e["nom"], e["principal"], e["virtuel"]) for e in d["ecrans"]],
                         [("Écran 1", True, False), ("Virtual Display Driver", False, True)])
        self.assertEqual({z["nom"]: self.rect(z) for z in d["zones"]},
                         {"LEFT_MFCD": (2560, 0, 720, 720), "RIGHT_MFCD": (3280, 0, 720, 720),
                          "CENTER_MFCD": (2560, 720, 720, 720), "TEDAC": (3280, 720, 720, 720)})
        # Mesuré en vrai en 5120 × 1440 : x = 4368 à 5120, bandeau compris.
        self.assertEqual(self.rect(d["kneeboard"]), (4368, 356, 752, 1084))
        self.assertEqual(self.problemes(d), {})
        # L'appareil piloté : les écrans 4:3 du Kiowa, là où DCS les lui donne.
        kiowa = {z["nom"]: z for z in self.apercu([PRINCIPAL, virtuel], "OH58D")["zones"]}
        self.assertAlmostEqual(kiowa["LEFT_MFCD"]["largeur"] / kiowa["LEFT_MFCD"]["hauteur"],
                               4 / 3, places=2)

    def test_ecran_virtuel_dessous(self):
        """Un écran réel à droite : l'écran virtuel va dessous, la fenêtre de
        DCS s'étend vers le bas sans couvrir l'écran de droite."""
        from dataclasses import replace
        droite = replace(ecran("\\\\.\\DISPLAY3", "NVIDIA", "PCI\\VEN_10DE MONITOR\\GSM5BBF",
                               2560, 0, 1920, 1080, 144), modele="LG ULTRAGEAR")
        dessous = ecran(x=0, y=1440)
        self.installer(PRINCIPAL, droite, dessous)
        d = self.apercu([PRINCIPAL, droite, dessous])
        self.assertEqual(self.rect(d["fenetre"]), (0, 0, 2560, 2880))
        self.assertEqual(self.rect(d["cadre"]), (0, 0, 4480, 2880))
        self.assertTrue(all(z["y"] >= 1440 for z in d["zones"]), d["zones"])
        self.assertEqual(len(d["zones"]), 4)
        self.assertIn("LG ULTRAGEAR", [e["nom"] for e in d["ecrans"]])
        # À cheval sur le principal et l'écran virtuel : sur des écrans, c'est DCS qui le place.
        kx, ky, kl, kh = self.rect(d["kneeboard"])
        self.assertLess(ky, 1440)
        self.assertEqual((kx + kl, ky + kh), (2560, 2880))
        self.assertEqual(self.problemes(d), {})

    def test_ecran_de_gauche(self):
        """Un écran à gauche du principal, bords du haut alignés : hors de la
        fenêtre de DCS, rien à dire. Décalé en hauteur, DCS partirait de lui."""
        from dataclasses import replace
        gauche = replace(ecran("\\\\.\\DISPLAY3", "NVIDIA", "PCI\\VEN_10DE MONITOR\\DEL4321",
                               -1920, 0, 1920, 1080, 60), modele="DELL U2419H")
        virtuel = ecran()
        self.installer(PRINCIPAL, gauche, virtuel)
        d = self.apercu([PRINCIPAL, gauche, virtuel])
        self.assertEqual(self.rect(d["fenetre"]), (0, 0, 5120, 1440))
        self.assertEqual(self.rect(d["cadre"]), (-1920, 0, 7040, 1440))
        self.assertEqual(self.problemes(d), {})
        decale = replace(gauche, y=300)
        self.assertEqual(self.problemes(self.apercu([PRINCIPAL, decale, virtuel])),
                         {"DELL U2419H": ["décalé en hauteur : DCS ouvrirait sa fenêtre à "
                                          "partir de lui"]})

    def test_zone_hors_ecran(self):
        """Photo d'un pilote, le 01/11/2026 : l'écran virtuel repassé en
        1920 × 1080, son écran vertical à sa place, DCS toujours réglé pour
        l'ancienne disposition. Le schéma montre ce qui ne tombe plus sur un
        écran, et l'écran que DCS couvre de noir."""
        from dataclasses import replace
        self.installer(PRINCIPAL, ecran())
        petit = ecran(largeur=1920, hauteur=1080)
        vertical = replace(ecran("\\\\.\\DISPLAY3", "NVIDIA", "PCI\\VEN_10DE MONITOR\\GSM5BBF",
                                 4480, 0, 1080, 1920, 60), modele="LG ULTRAGEAR")
        d = self.apercu([PRINCIPAL, petit, vertical])
        self.assertEqual(self.problemes(d), {
            "CENTER_MFCD": ["en partie hors des écrans"],
            "TEDAC": ["en partie hors des écrans"],
            "KNEEBOARD": ["en partie hors des écrans"],
            "LG ULTRAGEAR": ["sous la fenêtre de DCS : il restera noir en vol"]})
        # L'écran virtuel débranché : plus rien n'est sur un écran.
        seul = self.problemes(self.apercu([PRINCIPAL]))
        self.assertEqual(set(seul), {"LEFT_MFCD", "RIGHT_MFCD", "CENTER_MFCD", "TEDAC",
                                     "KNEEBOARD"})
        self.assertEqual(seul["TEDAC"], ["hors de tout écran"])
        # DCS remis sur un seul écran : les zones restent sur l'écran
        # virtuel, mais hors de sa fenêtre, où il ne dessine rien.
        options = self.saved / "Config" / "options.lua"
        options.write_text(lire(options).replace("5120", "2560"), encoding="utf-8")
        d = self.apercu([PRINCIPAL, ecran()])
        self.assertEqual(self.rect(d["fenetre"]), (0, 0, 2560, 1440))
        self.assertEqual(self.problemes(d)["LEFT_MFCD"],
                         ["hors de la fenêtre de DCS : elle n'y est pas dessinée"])

    def test_zone_sous_le_kneeboard(self):
        """Mode essai : le kneeboard ouvert cache l'écran de droite, en bas de
        la vue. C'est le prix de l'essai, et le schéma le montre."""
        self.installer(PRINCIPAL, essai=True)
        d = self.apercu([PRINCIPAL])
        self.assertEqual(self.problemes(d),
                         {"RIGHT_MFCD": ["sous le kneeboard : cachée quand il est ouvert"]})

    def test_sans_configuration_qui_exporte(self):
        """DCS sur « 1camera » : les écrans et la fenêtre, pas de zone, et pourquoi."""
        d = self.apercu([PRINCIPAL, ecran()])
        self.assertEqual(d["configuration"], "1camera")
        self.assertEqual(d["zones"], [])
        self.assertEqual(self.rect(d["fenetre"]), (0, 0, 2560, 1440))
        self.assertIn("1camera", d["raison"])
        (self.saved / "Config" / "options.lua").unlink()
        d = self.apercu([PRINCIPAL, ecran()])
        self.assertEqual((d["fenetre"], d["kneeboard"], d["zones"]), (None, None, []))
        self.assertEqual(len(d["ecrans"]), 2)
        self.assertIn("options.lua", d["raison"])

    def test_api_en_lecture_seule_et_dans_la_langue_de_la_tablette(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        virtuel = ecran()
        self.installer(PRINCIPAL, virtuel)
        fichiers = [self.saved / "Config" / "options.lua",
                    self.saved / "Config" / "MonitorSetup" / "tablette.lua"]
        avant = [(f.read_bytes(), f.stat().st_mtime_ns) for f in fichiers]
        listes = [[PRINCIPAL, virtuel]]

        def client(pont):
            return TestClient(create_app(Config(saved_games=self.saved), pont,
                                         dossier_dcs=lambda: None, ecrans=lambda: listes[0]))
        hornet = client(FauxPont(connecte=True, appareil="FA-18C_hornet"))
        anglaise = {"Accept-Language": "en-US,en;q=0.9"}
        d = hornet.get("/api/disposition", headers=anglaise).json()
        self.assertEqual(d["appareil"], "F/A-18C Hornet")
        self.assertEqual({z["nom"]: z["libelle"] for z in d["zones"]},
                         {"LEFT_MFCD": "Left DDI", "RIGHT_MFCD": "Right DDI",
                          "CENTER_MFCD": "AMPCD", "TEDAC": "TEDAC"})
        self.assertEqual(d["ecrans"][0]["nom"], "Display 1")
        self.assertEqual(d["problemes"], 0)
        # Les écrans ont bougé : la raison, dans la langue de la tablette.
        listes[0] = [PRINCIPAL, ecran(largeur=1920, hauteur=1080)]
        d = hornet.get("/api/disposition", headers=anglaise).json()
        self.assertEqual([z["problemes"] for z in d["zones"] if z["nom"] == "TEDAC"],
                         [["partly outside the displays"]])
        francaise = hornet.get("/api/disposition", headers={"Accept-Language": "fr-FR"}).json()
        self.assertEqual(francaise["kneeboard"]["problemes"], ["en partie hors des écrans"])
        # Aucun appareil connu : les zones de tous.
        d = client(FauxPont()).get("/api/disposition", headers=anglaise).json()
        self.assertEqual(d["appareil"], "all aircraft")
        self.assertEqual(d["zones"][0]["libelle"], "LEFT_MFCD")
        # Windows muet : on le dit, rien ne casse.
        listes[0] = []
        d = hornet.get("/api/disposition").json()
        self.assertEqual(d["raison"], "Écran principal introuvable.")
        # Un aperçu : lu, jamais écrit, et rien d'autre qu'une lecture.
        self.assertEqual([(f.read_bytes(), f.stat().st_mtime_ns) for f in fichiers], avant)
        self.assertEqual(hornet.post("/api/disposition", json={}).status_code, 405)


# Les voyants du Hornet dont le nom, montré tel quel en français, se traduit.
class TestReglageEcrans(unittest.TestCase):
    """La page Écrans du PC (reglage_ecrans.py, calage.py) : sur des écrans
    décrits et un faux Saved Games/DCS ; rien du poste n'est lu, déplacé ni
    rechargé. Le cas d'un pilote (Discord, 20/11/2026) : un petit écran
    virtuel carré de 760 × 760 sous le principal, pour le seul MPCD."""

    def setUp(self):
        from tablette.installation import configurer_ecrans
        TestInstallation.setUp(self)
        configurer_ecrans(self.saved, ecrans=[TestInstallation.PRINCIPAL,
                                              TestInstallation.VIRTUEL], ouvert=lambda: False)
        self.ecrans = [PRINCIPAL, ecran(modes=MODES_VDD)]
        self.choix = {"mode": "second_ecran", "physique": False}
        self.poses, self.modes, self.minuteurs, self.commandes = [], [], [], []
        self.lance = False

    def tearDown(self):
        self.tmp.cleanup()

    def reglage(self, **autres):
        from tablette.reglage_ecrans import ReglageEcrans

        def disposer(places):
            self.poses.append([(p.ecran.nom, p.x, p.y, p.largeur, p.hauteur) for p in places])
            from dataclasses import replace
            par_nom = {p.ecran.nom: p for p in places}
            self.ecrans = [replace(e, x=par_nom[e.nom].x, y=par_nom[e.nom].y,
                                   largeur=par_nom[e.nom].largeur or e.largeur,
                                   hauteur=par_nom[e.nom].hauteur or e.hauteur)
                           if e.nom in par_nom else e for e in self.ecrans]

        def modes(voulus, frequence, commande=None):
            self.modes.append((list(voulus), frequence))
            return True

        def ecrire(choix):
            self.choix = dict(choix)
        reglages = dict(lister=lambda: list(self.ecrans), disposer=disposer,
                        ouvert=lambda: self.lance, commande=self.commandes.append, modes=modes,
                        nombre_virtuels=lambda: 1, choix=lambda: dict(self.choix), ecrire=ecrire,
                        attendre=lambda s: None,
                        minuteur=lambda s, action: self.minuteurs.append((s, action)))
        reglages.update(autres)
        return ReglageEcrans(self.saved, **reglages)

    PROPOSITION = {
        "ecrans": [{"id": "\\\\.\\DISPLAY1", "x": 0, "y": 0},
                   {"id": "\\\\.\\DISPLAY2", "x": 0, "y": 1440, "largeur": 760, "hauteur": 760}],
        "fenetre": {"largeur": 2560, "hauteur": 2200},
        "zones": {"CENTER_MFCD": {"x": 0, "y": 1440, "largeur": 760, "hauteur": 760}},
    }

    def test_l_etat_relu_tel_quel(self):
        etat = self.reglage().etat()
        self.assertEqual([(e["id"], e["virtuel"]) for e in etat["ecrans"]],
                         [("\\\\.\\DISPLAY1", False), ("\\\\.\\DISPLAY2", True)])
        self.assertEqual(etat["fenetre"], {"largeur": 5120, "hauteur": 1440})
        self.assertTrue(etat["tablette"])
        self.assertEqual(sorted(etat["zones"]), sorted(["LEFT_MFCD", "RIGHT_MFCD", "CENTER_MFCD",
                                                        "TEDAC"]))
        self.assertIn("OH58D", etat["par_appareil"])              # le Kiowa en 4:3, à part
        self.assertIn([760, 760], [list(m) for m in etat["ecrans"][1]["modes"]])
        self.assertFalse(etat["a_la_main"])
        self.assertEqual(etat["apercu"]["problemes"], 0)
        hornet = next(p for p in etat["profils"] if p["id"] == "fa18c")
        ddi = next(z for z in hornet["zones"] if z["zone"] == "LEFT_MFCD")
        self.assertEqual(len(ddi["reperes"]["haut"]), 5)

    def test_ce_qui_va_changer_dit_avant_sans_rien_ecrire(self):
        fichiers = [self.saved / "Config" / "MonitorSetup" / "tablette.lua",
                    self.saved / "Config" / "options.lua"]
        avant = [lire(f) for f in fichiers]
        resultat = self.reglage().apercu(self.PROPOSITION)
        textes = [str(t) for t in resultat["changements"]]
        self.assertEqual(resultat["erreurs"], [])
        self.assertIn("Écran virtuel Virtual Display Driver : 2560×1440 → 760×760", textes)
        self.assertTrue(any("rechargé" in t for t in textes), textes)
        self.assertIn("Écran Virtual Display Driver : de (2560, 0) à (0, 1440)", textes)
        self.assertTrue(any("remis comme avant dans 20 s" in t for t in textes))
        self.assertTrue(any(t.startswith("DCS : configuration « Tablette DCS », fenêtre "
                                         "2560×2200") for t in textes), textes)
        self.assertIn("Écran central : x=0 y=1440 760×760", textes)
        self.assertIn("Écran gauche : plus exporté (l'écran reste dans le cockpit)", textes)
        self.assertTrue(textes[-1].startswith("Écrans à votre main"))
        self.assertEqual([lire(f) for f in fichiers], avant)
        self.assertEqual(self.poses, [])
        # Le schéma proposé : l'écran virtuel sous le principal, et sa zone dedans.
        zones = resultat["apercu"]["zones"]
        self.assertEqual([(z["nom"], z["problemes"]) for z in zones], [("CENTER_MFCD", [])])

    def test_ce_qui_ne_peut_pas_marcher_est_refuse(self):
        from tablette.reglage_ecrans import Refus
        r = self.reglage()
        for ecrans, mot in (([{"id": "\\\\.\\DISPLAY1", "x": 100, "y": 0}], "(0, 0)"),
                            ([{"id": "\\\\.\\DISPLAY2", "x": 1000, "y": 0}], "chevauchent"),
                            ([{"id": "\\\\.\\DISPLAY9", "x": 0, "y": 0}], "inconnu"),
                            ([{"id": "\\\\.\\DISPLAY2", "x": 2560, "y": 0, "largeur": 100,
                               "hauteur": 100}], "entre")):
            with self.subTest(mot):
                erreurs = r.apercu(dict(self.PROPOSITION, ecrans=ecrans))["erreurs"]
                self.assertIn(mot, str(erreurs[0]))
                with self.assertRaises(Refus):
                    r.appliquer(dict(self.PROPOSITION, ecrans=ecrans))
        self.lance = True                    # DCS ouvert : dit, et rien d'enregistré
        self.assertIn("DCS est ouvert", str(r.apercu(self.PROPOSITION)["erreurs"][0]))
        with self.assertRaises(Refus):
            r.appliquer(self.PROPOSITION)
        self.assertEqual(self.poses, [])

    def test_enregistrer_puis_sans_confirmation_les_ecrans_reviennent(self):
        from tablette.ecrans_dcs import lire_zones, options_affichage
        r = self.reglage()
        resultat = r.appliquer(self.PROPOSITION)
        self.assertEqual(resultat["a_confirmer"], 20)
        self.assertEqual(self.modes, [([(760, 760)], 240)])       # le pilote l'apprend
        self.assertEqual(self.poses, [[("\\\\.\\DISPLAY2", 0, 1440, 760, 760)]])
        self.assertEqual(options_affichage(self.saved), ("tablette", 2560, 2200))
        texte = lire(self.saved / "Config" / "MonitorSetup" / "tablette.lua")
        self.assertEqual(lire_zones(texte, 2560, 2200), {"CENTER_MFCD": (0, 1440, 760, 760)})
        self.assertTrue(self.choix["a_la_main"])
        self.assertTrue(r.en_attente())
        # Pas confirmé à temps : l'écran virtuel reprend sa place et sa définition.
        (secondes, expire), = self.minuteurs
        self.assertEqual(secondes, 20)
        expire()
        self.assertEqual(self.poses[-1], [("\\\\.\\DISPLAY2", 2560, 0, 2560, 1440)])
        self.assertFalse(r.en_attente())

    def test_pilote_recharge_l_ecran_renomme_revient_a_sa_place_d_origine(self):
        """Rechargé pour apprendre 760 × 760, le pilote rend un écran virtuel
        renommé (DISPLAY11 → 12, vu sur le poste de développement) et
        que Windows a pu poser ailleurs : sans confirmation, il revient à sa
        place et à sa définition D'AVANT le rechargement."""
        from dataclasses import replace

        def modes(voulus, frequence, commande=None):
            # Après le rechargement : renommé, et posé ailleurs en 1920 × 1080.
            self.ecrans = [PRINCIPAL, replace(self.ecrans[1], nom="\\\\.\\DISPLAY12",
                                              x=-1920, largeur=1920, hauteur=1080)]
            return True
        r = self.reglage(modes=modes)
        r.appliquer(self.PROPOSITION)
        self.assertEqual(self.poses[0], [("\\\\.\\DISPLAY12", 0, 1440, 760, 760)])
        (_, expire), = self.minuteurs
        expire()
        self.assertEqual(self.poses[-1], [("\\\\.\\DISPLAY12", 2560, 0, 2560, 1440)])

    def test_enregistrer_puis_garder(self):
        r = self.reglage()
        r.appliquer(self.PROPOSITION)
        r.garder()
        self.assertFalse(r.en_attente())
        self.assertEqual(len(self.poses), 1)
        # Revenir après avoir gardé : plus rien à remettre.
        self.assertIsNone(r.annuler())
        self.assertEqual(len(self.poses), 1)

    def test_sans_toucher_aux_ecrans_rien_a_confirmer(self):
        proposition = dict(self.PROPOSITION, ecrans=[], fenetre={"largeur": 5120,
                                                                  "hauteur": 1440},
                           zones={"CENTER_MFCD": {"x": 2560, "y": 0, "largeur": 760,
                                                  "hauteur": 760}})
        resultat = self.reglage().appliquer(proposition)
        self.assertEqual((resultat["a_confirmer"], self.poses, self.minuteurs), (0, [], []))

    def test_automatique_rend_la_main(self):
        appels = []

        def remettre(reparer, physique):
            appels.append(("remettre", reparer))
            return "ok", "en place", []

        def configurer(saved_games, essai, moniteurs, ouvert, physique=True):
            appels.append(("configurer", essai, len(moniteurs)))
            return True, ["Écrit"]
        self.choix["a_la_main"] = True
        lignes = self.reglage(remettre=remettre, configurer=configurer).automatique()
        self.assertNotIn("a_la_main", self.choix)
        self.assertEqual(appels, [("remettre", True), ("configurer", False, 2)])
        self.assertEqual([str(l) for l in lignes], ["Écran virtuel : en place", "Écrit"])

    def test_nombre_d_ecrans_virtuels(self):
        from tablette.reglage_ecrans import Refus
        r = self.reglage()
        r.nombre_virtuels(2)
        self.assertEqual(self.commandes, ["SETDISPLAYCOUNT 2"])
        with self.assertRaises(Refus):
            r.nombre_virtuels(9)

    def test_l_api_de_la_page_sur_le_pc_seulement(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        montres = []

        class FauxCalage:
            def montrer(self, cadres):
                montres.append(cadres)
                return len(cadres)

            def cacher(self):
                montres.append([])
        app = create_app(Config(saved_games=self.saved), FauxPont(), dossier_dcs=lambda: None,
                         reglage=self.reglage(), calage=FauxCalage())
        pc = TestClient(app)
        self.assertEqual(pc.get("/ecrans").status_code, 200)
        self.assertEqual(pc.get("/api/ecrans").json()["fenetre"]["largeur"], 5120)
        apercu = pc.post("/api/ecrans/apercu", json=self.PROPOSITION).json()
        self.assertEqual(apercu["erreurs"], [])
        cadre = {"zone": "CENTER_MFCD", "titre": "MPCD", "x": 0, "y": 1440, "largeur": 760,
                 "hauteur": 760}
        self.assertEqual(pc.post("/api/ecrans/montrer", json={"cadres": [cadre]}).json(),
                         {"montres": 1})
        self.assertEqual(pc.post("/api/ecrans/montrer", json={"cadres": []}).json(),
                         {"montres": 0})
        refus = pc.post("/api/ecrans/enregistrer",
                        json=dict(self.PROPOSITION, fenetre={"largeur": 10, "hauteur": 10}))
        self.assertEqual(refus.status_code, 409)
        self.assertIn("Fenêtre de DCS", refus.json()["detail"])
        self.assertEqual(pc.post("/api/ecrans/enregistrer", json=self.PROPOSITION).json()
                         ["a_confirmer"], 20)
        self.assertEqual(pc.post("/api/ecrans/garder", json={}).status_code, 200)
        # Une tablette du Wi-Fi : ni la page, ni rien qui déplace un écran.
        tablette = TestClient(app, client=("192.168.1.20", 50000))
        for methode, adresse in (("get", "/ecrans"), ("get", "/api/ecrans"),
                                 ("post", "/api/ecrans/enregistrer"),
                                 ("post", "/api/ecrans/montrer")):
            with self.subTest(adresse):
                reponse = getattr(tablette, methode)(adresse, **(
                    {"json": self.PROPOSITION} if methode == "post" else {}))
                self.assertEqual(reponse.status_code, 403)
        self.assertEqual(tablette.get("/api/etat").status_code, 200)

    def test_les_reperes_des_boutons_pour_le_calage(self):
        from tablette.calage import cadres_valides, geometrie, reperes_d_ecran
        ddi = appareils.fa18c.PROFIL.ecrans[0]
        reperes = reperes_d_ecran(ddi)
        self.assertEqual(sorted(reperes), ["bas", "droite", "gauche", "haut"])
        self.assertEqual(reperes["haut"], [round(f, 4) for f in ddi.reperes_x])
        # Sans source, également répartis.
        f16 = reperes_d_ecran(appareils.f16c.PROFIL.ecrans[0])
        self.assertEqual(f16["haut"], [round((i + 1) / 6, 4) for i in range(5)])
        self.assertEqual(geometrie({"x": -1920, "y": 1440, "largeur": 760, "hauteur": 760}),
                         "760x760+-1920+1440")
        propres = cadres_valides([{"x": 0, "y": 0, "largeur": 760, "hauteur": 760,
                                   "zone": "CENTER_MFCD", "reperes": {"haut": [0.2, 7]}},
                                  {"x": "a", "y": 0, "largeur": 10, "hauteur": 10},
                                  {"x": 0, "y": 0, "largeur": 5, "hauteur": 760}])
        self.assertEqual(len(propres), 1)
        self.assertEqual(propres[0]["reperes"]["haut"], [0.2])
        self.assertEqual(propres[0]["couleur"], "#81c784")

    def test_le_raccourci_ouvre_la_page_et_demarre_le_serveur_s_il_le_faut(self):
        import contextlib
        from tablette.__main__ import ouvrir_page_ecrans
        reponses, demarrages, ouvertes = [False, False, True], [], []
        with contextlib.redirect_stdout(io.StringIO()):
            code = ouvrir_page_ecrans(repond=lambda: reponses.pop(0), demarrer=lambda:
                                      demarrages.append(1), ouvrir=ouvertes.append,
                                      attendre=lambda s: None)
        self.assertEqual((code, demarrages, ouvertes),
                         (0, [1], ["http://127.0.0.1:8320/ecrans"]))
        # Déjà lancé : la page seulement. Jamais lancé : on le dit, rien d'ouvert.
        ouvertes.clear()
        self.assertEqual(ouvrir_page_ecrans(repond=lambda: True, demarrer=lambda: 1 / 0,
                                            ouvrir=ouvertes.append), 0)
        self.assertEqual(len(ouvertes), 1)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ouvrir_page_ecrans(repond=lambda: False, demarrer=lambda: None,
                                                ouvrir=ouvertes.append, attendre=lambda s: None,
                                                delai=3), 1)
        self.assertEqual(len(ouvertes), 1)

    def test_l_ecran_virtuel_apprend_une_definition(self):
        from tablette.ecran_virtuel import nombre_de_virtuels, proposer_modes
        dossier = self.saved / "VDD"
        dossier.mkdir()
        fichier = dossier / "vdd_settings.xml"
        fichier.write_text("<vdd_settings><monitors><count>2</count></monitors><resolutions>"
                           "<resolution><width>2560</width><height>1440</height>"
                           "<refresh_rate>60</refresh_rate></resolution></resolutions>"
                           "</vdd_settings>", encoding="utf-8")
        commandes = []
        self.assertTrue(proposer_modes([(760, 760)], 60, dossier, commandes.append))
        self.assertEqual(commandes, ["RELOAD_DRIVER"])
        self.assertIn("<width>760</width>", lire(fichier))
        self.assertFalse(proposer_modes([(760, 760), (2560, 1440)], 60, dossier,
                                        commandes.append))
        self.assertEqual(commandes, ["RELOAD_DRIVER"])            # rien de neuf : pas rechargé
        self.assertEqual(nombre_de_virtuels(lire(fichier)), 2)


VOYANTS_FRANCAIS = ("FIRE G", "FIRE D", "TRAIN", "AOA HAUT", "AOA CENTRE", "AOA BAS", "ALT BASSE")


class TestLangues(unittest.TestCase):
    """Français ou anglais, au choix de chaque tablette et du PC. Le français
    fait référence ; l'anglais ne doit manquer aucun texte, ni en garder un
    qui ne sert plus. Rien n'est écrit dans le vrai %LOCALAPPDATA%."""

    def setUp(self):
        from tablette import langues
        self.langues = langues
        langues.manquants.clear()
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dossier = Path(self.tmp.name)

    def tearDown(self):
        self.langues.regler_pc("fr")            # les autres tests lisent du français
        self.tmp.cleanup()

    # ------------------------------------------------------------ le catalogue

    @staticmethod
    def cles_du_serveur():
        """Toutes les phrases données à Texte() ou à traduire() dans le code."""
        import ast
        cles = set()
        for f in [*(RACINE / "src" / "tablette").rglob("*.py"),
                  RACINE / "scripts" / "dcs_tablette_entry.py"]:
            for n in ast.walk(ast.parse(lire(f))):
                if (isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant)
                        and isinstance(n.args[0].value, str)
                        and getattr(n.func, "id", getattr(n.func, "attr", ""))
                        in ("Texte", "traduire")):
                    cles.add(n.args[0].value)
        return cles

    @staticmethod
    def lignes_du_script():
        """Les lignes title et echo du script de mise à jour qui ont des mots."""
        from tablette.mise_a_jour import REMPLACER
        lignes = set()
        for ligne in REMPLACER.splitlines():
            commande, _, texte = ligne.partition(" ")
            if commande in ("title", "echo") and re.search(r"[a-z]{3}",
                                                            re.sub(r"%\w+%", "", texte)):
                lignes.add(texte)
        return lignes

    @staticmethod
    def cles_de_la_page():
        """Les phrases de app.js et ecrans.js données à tr(), celles de
        index.html et ecrans.html marquées data-t (texte), data-t-aria
        (aria-label), data-t-alt (alt), et les voyants au nom français."""
        from html.parser import HTMLParser
        web = RACINE / "src" / "tablette" / "web"
        cles = {re.sub(r"\\(.)", r"\1", m.group(1)[1:-1]) for script in ("app.js", "ecrans.js")
                for m in re.finditer(r"""\btr\(\s*('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")""",
                                     lire(web / script))}
        vides = ("br", "img", "meta", "link", "input")

        class Lecteur(HTMLParser):
            pile = []

            def handle_starttag(self, balise, attributs):
                a = dict(attributs)
                for marque, attribut in (("data-t-aria", "aria-label"), ("data-t-alt", "alt")):
                    if marque in a:
                        cles.add(a[attribut])
                if balise not in vides:
                    self.pile.append(["data-t" in a, ""])

            def handle_endtag(self, balise):
                if balise not in vides:
                    marque, texte = self.pile.pop()
                    if marque:
                        cles.add(" ".join(texte.split()))

            def handle_data(self, donnees):
                for niveau in self.pile:
                    niveau[1] += donnees
        for page in ("index.html", "ecrans.html"):
            Lecteur().feed(lire(web / page))
        return cles | set(VOYANTS_FRANCAIS)

    def test_aucun_texte_du_serveur_sans_anglais(self):
        from tablette.anglais import SERVEUR
        self.assertEqual(sorted(self.cles_du_serveur() - set(SERVEUR)), [])
        self.assertEqual(sorted(self.lignes_du_script() - set(SERVEUR)), [])

    def test_aucun_texte_de_la_page_sans_anglais(self):
        from tablette.anglais import PAGE
        self.assertTrue(set(VOYANTS_FRANCAIS) <= set(planche.VOYANTS))
        self.assertEqual(sorted(self.cles_de_la_page() - set(PAGE)), [])

    def test_rien_en_trop_dans_le_catalogue(self):
        """Une phrase changée dans le code laisse l'ancienne ici : à retirer."""
        from tablette.anglais import PAGE, SERVEUR
        self.assertEqual(sorted(set(SERVEUR) - self.cles_du_serveur() - self.lignes_du_script()),
                         [])
        self.assertEqual(sorted(set(PAGE) - self.cles_de_la_page()), [])

    def test_chaque_traduction_garde_ses_valeurs_et_sa_forme(self):
        from tablette.anglais import PAGE, SERVEUR
        for francais, anglais in [*SERVEUR.items(), *PAGE.items()]:
            with self.subTest(francais):
                self.assertEqual(set(re.findall(r"\{(\w+)\}", francais)),
                                 set(re.findall(r"\{(\w+)\}", anglais)))
                # Retrait de la console, et espace après une question posée.
                self.assertEqual(len(francais) - len(francais.lstrip()),
                                 len(anglais) - len(anglais.lstrip()))
                self.assertEqual(francais.endswith(" "), anglais.endswith(" "))

    def test_une_phrase_de_la_page_et_du_serveur_se_traduit_pareil(self):
        from tablette.anglais import PAGE, SERVEUR
        for cle in set(PAGE) & set(SERVEUR):
            self.assertEqual(PAGE[cle], SERVEUR[cle], cle)

    # ------------------------------------------------------------ Texte

    def test_un_texte_garde_son_francais_et_se_traduit_au_dernier_moment(self):
        from dataclasses import asdict

        from tablette.diagnostic import Point
        from tablette.langues import Texte, dans
        point = Point(Texte("Réseau du PC"), "ok", Texte("{reseaux} en privé", reseaux=[
            Texte("« {nom} »", nom="Maison"), "Bureau"]))
        self.assertEqual(point.titre, "Réseau du PC")        # la langue du PC
        self.assertEqual(point.detail, "« Maison », Bureau en privé")
        copie = asdict(point)                                # comme /api/diagnostic
        self.assertEqual(dans(copie, "en"), {"titre": "PC network", "etat": "ok",
                                             "detail": '"Maison", Bureau set to Private',
                                             "solution": (), "action": ""})
        self.assertEqual(dans(copie, "fr")["detail"], "« Maison », Bureau en privé")
        # Des nombres dans une liste de valeurs : écrits tels quels.
        self.assertEqual(Texte("{reseaux} en privé", reseaux=["Maison", 2]).dans("en"),
                         "Maison, 2 set to Private")

    def test_sans_traduction_le_francais_plutot_que_rien(self):
        from tablette.langues import Texte
        self.assertEqual(Texte("Une phrase oubliée ({n})", n=3).dans("en"),
                         "Une phrase oubliée (3)")
        self.assertIn("Une phrase oubliée ({n})", self.langues.manquants)

    def test_la_langue_du_pc_au_lancement(self):
        from tablette.langues import Texte
        self.langues.regler_pc("en")
        self.assertEqual(Texte("Vos écrans :"), "Your displays:")
        self.langues.regler_pc("de")                          # inconnue : la référence
        self.assertEqual(Texte("Vos écrans :"), "Vos écrans :")

    # ------------------------------------------------------------ laquelle

    def test_langue_du_navigateur(self):
        du_navigateur = self.langues.du_navigateur
        self.assertEqual(du_navigateur("fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7"), "fr")
        self.assertEqual(du_navigateur("en-GB,en;q=0.9"), "en")
        self.assertEqual(du_navigateur("en;q=0.5, fr-CA;q=0.8"), "fr")     # par préférence
        self.assertEqual(du_navigateur("de-DE,de;q=0.9,fr;q=0.8"), "fr")   # la première parlée
        self.assertEqual(du_navigateur("de-DE,de;q=0.9"), "en")            # aucune : l'anglais
        self.assertEqual(du_navigateur(""), "fr")                          # rien : la référence
        self.assertEqual(du_navigateur(None), "fr")
        self.assertEqual(du_navigateur("*"), "fr")
        self.assertEqual(self.langues.de_la_tablette("en", "fr-FR"), "en")  # choix de la page
        self.assertEqual(self.langues.de_la_tablette("xx", "en-US"), "en")  # cookie tordu

    def test_langue_du_pc_retenue_sinon_celle_de_windows(self):
        chemin = self.dossier / "DCS-Tablette" / "langue.txt"
        du_pc = self.langues.du_pc
        self.assertEqual(du_pc(chemin, windows=lambda: "en"), "en")
        self.assertEqual(du_pc(chemin, windows=lambda: None), "fr")       # hors de Windows
        self.langues.retenir("fr", chemin)
        self.assertEqual(du_pc(chemin, windows=lambda: "en"), "fr")
        self.langues.retenir("auto", chemin)
        self.assertFalse(chemin.exists())
        self.assertEqual(du_pc(chemin, windows=lambda: "en"), "en")

    def test_option_langue_ou_qu_elle_soit(self):
        """`Installer.bat --langue en` la passe après `installer` : lue quand
        même, retenue, et retirée des arguments. Pas retenue par le pilote
        de l'écran virtuel, lancé en administrateur."""
        from unittest import mock

        from tablette.__main__ import regler_langue
        fichier = self.dossier / "DCS-Tablette" / "langue.txt"
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.dossier)}):
            self.assertEqual(regler_langue(["installer", "--langue", "en", "--essai"]),
                             ["installer", "--essai"])
            self.assertEqual((self.langues.pc(), lire(fichier).strip()), ("en", "en"))
            self.assertEqual(regler_langue([]), [])
            self.assertEqual(self.langues.pc(), "en")                     # retenue
            regler_langue(["--langue", "auto"])
            self.assertFalse(fichier.exists())
            regler_langue(["--langue", "fr", "pilote-ecran-virtuel", "--mode", "1x1@60",
                           "--journal", "j"])
            self.assertEqual(self.langues.pc(), "fr")
            self.assertFalse(fichier.exists())

    # ------------------------------------------------------------ partout

    def test_console_du_pc_en_anglais(self):
        from tablette.diagnostic import Point, lignes_console
        from tablette.installation import configurer_ecrans
        from tablette.langues import Texte
        self.langues.regler_pc("en")
        self.assertEqual(lignes_console([Point(Texte("Réseau du PC"), "repare",
                                               Texte("non vérifié"),
                                               (Texte("Relancer Installer.bat."),))]),
                         ["  FIXED    PC network: not checked",
                          "           → Run Installer.bat again."])
        complet, lignes = configurer_ecrans(self.dossier, ecrans=[(0, 0, 2560, 1440, True)],
                                            ouvert=lambda: False)
        self.assertFalse(complet)
        self.assertEqual(lignes[0], "No free display right next to or below the main display.")
        self.assertEqual(lignes[0].dans("fr"),
                         "Pas d'écran libre collé à droite ou sous l'écran principal.")

    def test_script_de_mise_a_jour_en_anglais(self):
        from tablette.mise_a_jour import REMPLACER, script_dans
        anglais = script_dans(REMPLACER, "en")
        self.assertTrue(anglais.isascii())                     # lu par cmd tel quel
        self.assertIn("echo Updating DCS Tablette: waiting for it to close...", anglais)
        self.assertIn('echo into "%DT_CIBLE%"', anglais)
        self.assertNotIn("Mise a jour", anglais)
        self.assertEqual(script_dans(REMPLACER, "fr"), REMPLACER)
        # Le reste du script ne bouge pas.
        self.assertEqual([l for l in anglais.splitlines() if not l.startswith(("echo ", "title "))],
                         [l for l in REMPLACER.splitlines()
                          if not l.startswith(("echo ", "title "))])

    def test_notes_de_version_en_anglais_si_elles_en_ont(self):
        from tablette.mise_a_jour import nouveautes
        notes = "## Nouveau\n\n- Une nouveauté.\n\n## New\n\n- Something new.\n\n## Mettre à jour\n"
        self.assertEqual(nouveautes(notes, langue="en"), ["Something new."])
        self.assertEqual(nouveautes(notes, langue="fr"), ["Une nouveauté."])
        self.assertEqual(nouveautes("## Nouveau\n\n- Seulement.\n", langue="en"), ["Seulement."])

    def test_libelles_des_appareils_et_des_ecrans(self):
        for profil in (*appareils.PROFILS, appareils.GENERIQUE):
            d = profil.description("en")
            texte = " ".join([d["libelle"], *(e["libelle"] for e in d["ecrans"])])
            self.assertNotRegex(texte, r"\b(gauche|droit|centre|Appareil|Autre|OTAN)\b")
        ecrans = {e["libelle"] for e in fa18c.PROFIL.description("en")["ecrans"]}
        self.assertEqual(ecrans, {"Left DDI", "Right DDI", "AMPCD"})
        self.assertEqual(fa18c.PROFIL.description()["ecrans"][0]["libelle"], "DDI gauche")

    def test_bandeau_des_instruments_en_anglais(self):
        from tablette.instruments import OTAN, lecture
        vol = {"carb": 300, "train": 1.0, "aerofreins": 0.5, "inc": 0.07}
        bandeau = {b["titre"]: b["texte"] for b in lecture(vol, OTAN, "en")["bandeau"]}
        self.assertEqual(set(bandeau), {"AOA", "FUEL", "GEAR", "SPEED BRAKE"})
        self.assertEqual(bandeau["GEAR"], "DOWN")

    def test_l_api_parle_la_langue_de_chaque_tablette(self):
        from fastapi.testclient import TestClient

        from tablette.app import create_app
        from tablette.config import Config
        app = create_app(Config(saved_games=Path(".")),
                         FauxPont(connecte=True, appareil="FA-18C_hornet"),
                         dossier_dcs=lambda: None)
        anglaise, francaise = {"Accept-Language": "en-US,en;q=0.9"}, {"Accept-Language": "fr-FR"}
        client = TestClient(app)
        self.assertEqual(client.get("/api/profil", headers=anglaise).json()["ecrans"][0]["libelle"],
                         "Left DDI")
        self.assertEqual(client.get("/api/profil", headers=francaise).json()["ecrans"][0]["libelle"],
                         "DDI gauche")
        self.assertEqual(client.post("/api/bouton", json={"ecran": "?"}, headers=anglaise).json(),
                         {"detail": "unknown display"})
        self.assertIn("FC3 aircraft", [p["libelle"] for p in
                                       client.get("/api/profils", headers=anglaise).json()])
        self.assertEqual(client.get("/api/etat", headers=anglaise).json()["langue"], "en")
        textes = client.get("/textes.js", headers=anglaise)
        self.assertTrue(textes.text.startswith('const LANGUE = "en";'))
        self.assertIn('"Vérifier": "Check"', textes.text)
        self.assertIn("Cookie", textes.headers["Vary"])
        self.assertIn("const TEXTES = {}", client.get("/textes.js", headers=francaise).text)
        # Choisie sur la page : elle l'emporte sur le navigateur.
        choisie = TestClient(app, cookies={"tablette_langue": "fr"})
        self.assertEqual(choisie.get("/api/profil", headers=anglaise).json()["ecrans"][0]["libelle"],
                         "DDI gauche")
        self.assertTrue(choisie.get("/textes.js", headers=anglaise).text
                        .startswith('const LANGUE = "fr";'))

    def test_page_chargee_avec_ses_textes(self):
        index = lire(RACINE / "src" / "tablette" / "web" / "index.html")
        self.assertLess(index.index('src="/textes.js"'), index.index('src="/app.js"'))
        self.assertIn('data-langue="en"', index)

    def test_documentation_dans_les_deux_langues(self):
        from tablette.installation import LIVRES
        zip_ = RACINE / "distribution" / "tablette" / "zip"
        self.assertTrue((zip_ / "README.txt").is_file())
        # Tout ce que le zip livre est copié à l'installation, et effacé à la désinstallation.
        self.assertLessEqual({f.name for f in zip_.iterdir()}, set(LIVRES))
        self.assertIn("README.en.md", lire(RACINE / "README.md"))
        self.assertIn("README.md", lire(RACINE / "README.en.md"))


if __name__ == "__main__":
    unittest.main()
