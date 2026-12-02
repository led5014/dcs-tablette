'use strict';

// DCS Tablette — les écrans du cockpit sous le doigt, et le kneeboard à côté.
//
// Tout se construit d'après le profil de l'appareil piloté (/api/profil) :
// les cadres et leurs boutons, les panneaux redessinés (UFC, IFEI, secours du
// Hornet ; ICP et DED du F-16), les dispositions proposées. Changer d'avion dans DCS reconstruit
// la page.
//
// Un bouton reste enfoncé dans le cockpit tant que le doigt est posé : la
// page envoie l'appui au contact, le relâchement au décollement.
//
// Les textes s'écrivent en français, la référence, et passent par tr() :
// /textes.js, chargé juste avant, donne la langue de cette tablette et la
// traduction de chaque phrase (src/tablette/anglais.py).

const $ = (sel) => document.querySelector(sel);
const attendre = (ms) => new Promise((fin) => setTimeout(fin, ms));

const PERIODE_ETAT_MS = 750;        // aussi le délai de la bascule sur le kneeboard
const PERIODE_IMAGE_MS = 33;        // au plus 30 images par seconde et par écran
const PERIODE_PLANCHE_MS = 100;     // UFC, IFEI, aiguilles : 10 fois par seconde
const ATTENTE_SANS_IMAGE_MS = 1500;
const RATES_AVANT_MESSAGE = 3;
const BORD = 0.62;                  // épaisseur de la couronne de boutons, en cases

// Largeur, en pixels CSS, sous laquelle un panneau devient pénible au doigt
// ou à l'œil (boutons d'un cadre sous ~28 px de haut, touches de l'UFC sous
// ~40 px, voyants illisibles). Une disposition à plusieurs panneaux n'est
// proposée que si chacun l'atteint sur l'écran où la page est ouverte.
const CONFORT = { cadre: 280, ufc: 290, icp: 300, ifei: 200, secours: 520, secoursEtroit: 330,
  instruments: 450 };

// --------------------------------------------------------------- langue
// La langue est décidée par le serveur (choix fait sur cette tablette, sinon
// celle du navigateur) : la page et l'API parlent forcément la même. Une
// phrase sans traduction reste en français. Les {valeurs} se remplissent
// après la traduction, qui peut les déplacer.

const LANGUE_PAGE = typeof LANGUE === 'string' ? LANGUE : 'fr';
const TRADUCTIONS = typeof TEXTES === 'object' && TEXTES ? TEXTES : {};

function tr(francais, valeurs = {}) {
  const texte = Object.prototype.hasOwnProperty.call(TRADUCTIONS, francais)
    ? TRADUCTIONS[francais] : francais;
  return texte.replace(/\{(\w+)\}/g, (tout, nom) => (nom in valeurs ? String(valeurs[nom]) : tout));
}

// Le HTML de la page : chaque élément marqué data-t (son texte), data-t-aria
// (son aria-label) ou data-t-alt (son alt) est traduit au chargement.
function traduirePage() {
  document.documentElement.lang = LANGUE_PAGE;
  for (const el of document.querySelectorAll('[data-t]')) {
    el.textContent = tr(el.textContent.trim().replace(/\s+/g, ' '));
  }
  for (const el of document.querySelectorAll('[data-t-aria]')) {
    el.setAttribute('aria-label', tr(el.getAttribute('aria-label')));
  }
  for (const el of document.querySelectorAll('[data-t-alt]')) el.alt = tr(el.alt);
}

// Le choix FR / EN, dans la barre du diagnostic. Retenu dans un cookie, comme
// l'appareil : chaque tablette garde le sien, et le serveur le lit. La page se
// recharge dans la nouvelle langue, le diagnostic rouvert.
const COOKIE_LANGUE = 'tablette_langue';

function brancherLangues() {
  for (const b of document.querySelectorAll('#langues button')) {
    b.classList.toggle('actif', b.dataset.langue === LANGUE_PAGE);
    b.addEventListener('click', () => {
      if (b.dataset.langue === LANGUE_PAGE) return;
      document.cookie = `${COOKIE_LANGUE}=${b.dataset.langue}; path=/; max-age=31536000; SameSite=Lax`;
      retenir('diagnostic.rouvrir', '1');
      toutRelacher();
      location.reload();
    });
  }
}

function element(balise, classe, texte) {
  const el = document.createElement(balise);
  if (classe) el.className = classe;
  if (texte !== undefined) el.textContent = texte;
  return el;
}

// --------------------------------------------------------------- mémoire
// Disposition, siège et page retrouvés à la réouverture, par appareil. Le
// stockage peut être refusé (navigation privée) : la page s'en passe.

function lire(cle, defaut) {
  try {
    const v = localStorage.getItem('tablette.' + cle);
    return v === null ? defaut : v;
  } catch { return defaut; }
}

function retenir(cle, valeur) {
  try { localStorage.setItem('tablette.' + cle, String(valeur)); } catch { /* sans mémoire */ }
}

// --------------------------------------------------------------- envoi
// Les ordres partent l'un après l'autre. Envoyés en parallèle, un appui bref
// pourrait voir son relâchement arriver AVANT l'appui : le bouton resterait
// alors tenu dans le cockpit jusqu'au garde-fou du script Lua.

let file = Promise.resolve();

async function poster(url, corps) {
  try {
    const r = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(corps),
    });
    // Refusé par le serveur (appareil choisi à la main ≠ appareil piloté…) :
    // sa raison, à montrer telle quelle.
    if (!r.ok) {
      try { return (await r.json()).detail || false; } catch { return false; }
    }
    return (await r.json()).envoye === true;
  } catch { return false; }
}

function enFile(url, corps) {
  const envoi = file.then(() => poster(url, corps));
  file = envoi;
  return envoi;
}

// Relâcheurs des boutons tenus en ce moment : si la page passe en arrière-plan
// (verrouillage de l'iPad, changement d'app), on relâche tout avant de partir.
const tenus = new Set();
const toutRelacher = () => [...tenus].forEach((relacher) => relacher());

function brancherAppui(el, envoyer) {
  let enfonce = false;
  const relacher = () => {
    if (!enfonce) return;
    enfonce = false;
    tenus.delete(relacher);
    el.classList.remove('enfonce');
    envoyer(false);
  };
  el.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    if (enfonce) return;
    enfonce = true;
    tenus.add(relacher);
    el.classList.add('enfonce');
    try { el.setPointerCapture(e.pointerId); } catch { /* pointeur déjà parti */ }
    envoyer(true);
  });
  el.addEventListener('pointerup', relacher);
  el.addEventListener('pointercancel', relacher);
  el.addEventListener('lostpointercapture', relacher);
  el.addEventListener('contextmenu', (e) => e.preventDefault());
}

// Un geste unique (cran de molette) : un seul envoi, et l'enfoncement visible
// le temps du doigt.
function brancherGeste(el, envoyer) {
  el.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    el.classList.add('enfonce');
    envoyer();
  });
  for (const fin of ['pointerup', 'pointercancel', 'pointerleave']) {
    el.addEventListener(fin, () => el.classList.remove('enfonce'));
  }
  el.addEventListener('contextmenu', (e) => e.preventDefault());
}

// Page cachée (iPad verrouillé, autre app) : rien ne doit rester enfoncé. De
// retour : elle a pu tourner entre-temps, on redispose.
document.addEventListener('visibilitychange', () => {
  if (document.hidden) toutRelacher();
  else redisposer();
  accorderKneeboardDcs();
});

// --------------------------------------------------------------- état

let profil = null;
let generation = 0;            // change à chaque reconstruction : les boucles d'avant s'arrêtent
let dispositions = [];
let disposition = null;
let siege = '';
let enKneeboard = false;
let cadrans = null;
const panneaux = new Map();    // id → élément, qui porte ses formes possibles (.formes)
const affiches = new Set();    // panneaux sur la scène en ce moment
const reserve = element('div');
reserve.id = 'reserve';
document.body.append(reserve);

// --------------------------------------------------------------- dispositions
// Une disposition est une liste ordonnée de panneaux. Où les mettre se décide
// à l'affichage, d'après la place réelle : un iPad en paysage aligne deux
// écrans, le même en portrait les empile, un téléphone en paysage les serre,
// un grand écran en montre plus. Aucune taille d'appareil n'est écrite ici.

// Libellés abrégés pour la barre : « DDI G », et en anglais « L DDI ».
const ABREVIATIONS = LANGUE_PAGE === 'en'
  ? [[/^Left /, 'L '], [/^Right /, 'R ']] : [[/ gauche$/, ' G'], [/ droit$/, ' D']];
const abrege = (libelle) => ABREVIATIONS.reduce((l, [motif, court]) => l.replace(motif, court), libelle);

function calculerDispositions(p) {
  const ids = p.ecrans.map((e) => e.id);
  const liste = [];
  const g = p.ecrans.find((e) => e.id.endsWith('gauche'));
  const d = p.ecrans.find((e) => e.id.endsWith('droit'));
  // « 2 DDI » : le mot commun aux deux libellés, où qu'il soit dans la langue.
  const commun = g && d ? g.libelle.split(' ').find((m) => d.libelle.split(' ').includes(m)) : null;
  if (g && d) liste.push({ id: 'deux', libelle: `2 ${commun || ''}`.trim(), ids: [g.id, d.id] });
  // `toujours` : proposée même à l'étroit (petit téléphone), plutôt que de
  // priver de l'écran ou du panneau ; les autres sont des regroupements.
  for (const e of p.ecrans) {
    liste.push({ id: e.id, libelle: abrege(e.libelle), ids: [e.id], toujours: true });
  }
  // Un seul écran (l'HDD du MiG-29) : à côté des instruments, la tête reste
  // dehors pour tout le reste.
  if (ids.length === 1) {
    liste.push({ id: 'avec-instruments', libelle: tr('{ecran} + instr.', { ecran: abrege(p.ecrans[0].libelle) }),
      ids: [ids[0], 'instruments'] });
  }
  if (p.panneaux.includes('ufc')) {
    liste.push({ id: 'ufc', libelle: 'UFC', ids: ['ufc', 'ifei'], toujours: true });
  }
  if (p.panneaux.includes('icp')) {
    liste.push({ id: 'icp', libelle: 'ICP', ids: ['icp'], toujours: true });
  }
  if (p.panneaux.includes('secours')) {
    liste.push({ id: 'secours', libelle: tr('Secours'), ids: ['secours'], toujours: true });
  }
  if (ids.length >= 3) liste.push({ id: 'tous', libelle: tr('{nombre} écrans', { nombre: ids.length }), ids });
  if (ids.length >= 2 && p.panneaux.length) {
    liste.push({ id: 'planche', libelle: tr('Planche'), ids: [...ids, ...p.panneaux] });
  }
  // Les instruments de base valent pour tout appareil : la disposition par
  // défaut de ceux qui n'ont pas d'écran (warbirds, hélicoptères à cadrans).
  liste.push({ id: 'instruments', libelle: tr('Instruments'), ids: ['instruments'], toujours: true });
  return liste;
}

// La place pour les panneaux : la zone sous la barre, moins ses marges (qui
// incluent encoches et barre d'accueil). Mesurée sur la scène ou, kneeboard
// ouvert, sur le kneeboard, qui occupe la même zone.
function espace() {
  const zone = (enKneeboard ? $('#kneeboard') : $('#scene')).getBoundingClientRect();
  const s = getComputedStyle($('#scene'));
  const marge = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--marge')) || 8;
  return {
    largeur: zone.width - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight),
    hauteur: zone.height - parseFloat(s.paddingTop) - parseFloat(s.paddingBottom),
    marge,
  };
}

// Toutes les façons de couper la liste en rangées (dans l'ordre), avec toutes
// les formes de chaque panneau. Chaque panneau est noté par sa largeur
// rapportée à sa largeur de confort. On préfère un agencement où tous sont
// confortables (note ≥ 1) ; entre ceux-là, celui où ils sont le plus grands
// dans l'ensemble (moyenne géométrique des notes) ; et s'il n'y en a aucun,
// celui où le moins bien servi l'est le mieux. Au plus 7 panneaux, soit 64
// découpages : instantané.
function meilleurAgencement(a, b) {
  if (!b) return true;
  const egal = (x, y) => Math.abs(x - y) <= 0.001 * Math.max(Math.abs(x), Math.abs(y), 1);
  if ((a.score >= 1) !== (b.score >= 1)) return a.score >= 1;
  const [va, vb] = a.score >= 1 ? [a.ensemble, b.ensemble] : [a.score, b.score];
  if (!egal(va, vb)) return va > vb;
  // À égalité, la première rangée la plus remplie : deux DDI en haut et
  // l'AMPCD dessous, comme dans le cockpit, plutôt que l'inverse.
  return a.rangees[0].length > b.rangees[0].length;
}

function agencer(ids, { largeur, hauteur, marge }) {
  const formes = ids.map((id) => panneaux.get(id).formes);
  const choix = formes.reduce((acc, f) => acc.flatMap((c) => f.map((x) => c.concat([x]))), [[]]);
  const n = ids.length;
  let meilleur = null;
  for (const c of choix) {
    for (let masque = 0; masque < 2 ** (n - 1); masque += 1) {
      const rangees = [[0]];
      for (let i = 1; i < n; i += 1) {
        if (masque & (1 << (i - 1))) rangees.push([i]);
        else rangees[rangees.length - 1].push(i);
      }
      // Hauteur de chaque rangée à pleine largeur, puis tout réduit d'un même
      // facteur si l'ensemble dépasse en hauteur.
      const naturelles = rangees.map((r) => (largeur - marge * (r.length - 1))
        / r.reduce((s, i) => s + c[i].ratio, 0));
      const libre = hauteur - marge * (rangees.length - 1);
      const k = Math.min(1, libre / naturelles.reduce((a, b) => a + b, 0));
      const h = naturelles.map((x) => Math.floor(x * k));
      let score = Infinity;
      let ensemble = 0;
      rangees.forEach((r, j) => r.forEach((i) => {
        const note = (h[j] * c[i].ratio) / c[i].confort;
        score = Math.min(score, note);
        ensemble += Math.log(Math.max(note, 1e-6));
      }));
      const candidat = {
        score,
        ensemble,
        rangees: rangees.map((r, j) => r.map((i) => ({
          id: ids[i], forme: c[i], hauteur: h[j], largeur: Math.floor(h[j] * c[i].ratio),
        }))),
      };
      if (meilleurAgencement(candidat, meilleur)) meilleur = candidat;
    }
  }
  return meilleur;
}

// Les dispositions qui tiennent sur cet écran, chacune avec son agencement.
function dispositionsPossibles() {
  const place = espace();
  if (place.largeur <= 0 || place.hauteur <= 0) return [];
  return dispositions
    .filter((d) => d.ids.every((id) => panneaux.has(id)))
    .map((d) => ({ d, agencement: agencer(d.ids, place) }))
    .filter(({ d, agencement }) => d.toujours || agencement.score >= 1);
}

function ecranAffiche(id) {
  if (document.hidden) return false;
  if (id === 'kneeboard') return enKneeboard && carnet !== null && carnet.direct === true;
  return !enKneeboard && affiches.has(id);
}

function appliquer() {
  document.body.classList.toggle('en-kneeboard', enKneeboard);
  $('#scene').hidden = enKneeboard;
  $('#kneeboard').hidden = !enKneeboard;
  accorderKneeboardDcs();
  const sansEcrans = dispositions.length === 0;
  $('#bascule').hidden = sansEcrans;
  $('#bascule').textContent = enKneeboard ? tr('Écrans') : tr('Kneeboard');

  const possibles = dispositionsPossibles();
  const courante = possibles.find((x) => x.d.id === disposition) || possibles[0] || null;
  const nav = $('#modes');
  nav.textContent = '';
  nav.hidden = sansEcrans;
  for (const { d } of possibles) {
    const b = element('button', !enKneeboard && courante && d.id === courante.d.id ? 'actif' : '', d.libelle);
    b.addEventListener('click', () => {
      disposition = d.id;
      retenir(`disposition.${profil.id}`, d.id);
      if (enKneeboard) toutRelacher();
      enKneeboard = false;
      appliquer();
    });
    nav.append(b);
  }
  // Barre trop étroite pour toutes les dispositions (téléphone) : celle en
  // cours reste en vue. À la main : scrollIntoView ferait défiler la page.
  const actif = nav.querySelector('.actif');
  if (actif && nav.scrollWidth > nav.clientWidth) {
    nav.scrollLeft = actif.offsetLeft - (nav.clientWidth - actif.offsetWidth) / 2;
  }

  const scene = $('#scene');
  for (const el of panneaux.values()) reserve.append(el);
  scene.textContent = '';
  affiches.clear();
  if (enKneeboard) return;
  if (!courante) {
    if (sansEcrans) {
      const appareil = profil ? profil.libelle : tr('Cet appareil');
      scene.append(element('p', 'vide-appareil',
        tr("{appareil} : pas d'écran à reprendre. Le kneeboard reste disponible.", { appareil })));
    }
    return;
  }
  for (const rangee of courante.agencement.rangees) {
    const r = element('div', 'rangee');
    for (const place of rangee) {
      const el = panneaux.get(place.id);
      el.style.width = `${place.largeur}px`;
      el.style.height = `${place.hauteur}px`;
      el.style.setProperty('--taille', `${place.largeur}px`);
      for (const f of el.formes) if (f.classe) el.classList.toggle(f.classe, f === place.forme);
      affiches.add(place.id);
      r.append(el);
    }
    scene.append(r);
  }
}

function construireSieges() {
  const nav = $('#sieges');
  nav.textContent = '';
  nav.hidden = !profil.sieges.length;
  const libelles = { pilote: tr('Pilote'), cpg: 'CPG' };
  for (const s of profil.sieges) {
    const b = element('button', s === siege ? 'actif' : '', libelles[s] || s);
    b.addEventListener('click', () => {
      toutRelacher();
      siege = s;
      retenir(`siege.${profil.id}`, s);
      construireSieges();
    });
    nav.append(b);
  }
}

// Rotation, fenêtre redimensionnée, barre du navigateur qui se replie : on
// redispose une fois la rafale d'évènements passée. Un délai plutôt que
// requestAnimationFrame, suspendu tant que la page n'est pas affichée : elle
// doit reprendre à la bonne taille, même tournée pendant qu'elle était cachée.
let redispositionPrevue = 0;
function redisposer() {
  if (!profil) return;
  clearTimeout(redispositionPrevue);
  redispositionPrevue = setTimeout(appliquer, 60);
}
window.addEventListener('resize', redisposer);
window.addEventListener('orientationchange', redisposer);
if (window.ResizeObserver) new ResizeObserver(redisposer).observe(document.body);

// --------------------------------------------------------------- images

// Safari d'avant iOS 15 n'a pas createImageBitmap : une <img> hors de la page
// décode aussi bien ; sa mémoire est rendue une fois l'image peinte (close).
async function decoder(blob) {
  if (window.createImageBitmap) return createImageBitmap(blob);
  const url = URL.createObjectURL(blob);
  const img = new Image();
  img.src = url;
  try {
    await (img.decode ? img.decode() : new Promise((ok, ko) => {
      img.onload = ok;
      img.onerror = ko;
    }));
  } catch (e) {
    URL.revokeObjectURL(url);
    throw e;
  }
  img.close = () => URL.revokeObjectURL(url);
  return img;
}

async function demanderImage(id) {
  let r;
  try {
    r = await fetch(`/api/video/${id}${parametresImage(id)}`, { cache: 'no-store' });
  } catch { return { raison: tr('Serveur injoignable') }; }
  if (!r.ok) {
    let raison = null;
    try { raison = (await r.json()).detail; } catch { /* corps illisible */ }
    return { raison: raison || tr("Pas d'image") };
  }
  const source = r.headers.get('X-Taille-Source');
  if (source) taillesSource.set(id, source.replace('x', ' × '));
  try {
    return { image: await decoder(await r.blob()) };
  } catch { return { raison: tr('Image illisible') }; }
}

// Une image n'est demandée qu'une fois la précédente affichée : le débit suit
// ce que l'iPad et le Wi-Fi absorbent, sans jamais accumuler de retard. Un
// écran caché (autre disposition, kneeboard, iPad en veille) ne demande rien.
//
// Contre le clignotement : l'image est décodée hors de l'écran puis peinte
// d'un coup sur la toile, jamais de cadre vide entre deux images ; et un raté
// isolé (DCS qui charge, Wi-Fi qui hoquette) laisse la dernière image en
// place au lieu de basculer image ↔ message à chaque fois.
async function boucleImage(id, conteneur, toile, msg, gen) {
  const ctx = toile.getContext('2d');
  let rates = 0;
  while (gen === null || gen === generation) {
    if (!ecranAffiche(id)) { await attendre(300); continue; }
    const debut = performance.now();
    const { image, raison } = await demanderImage(id);
    if (image) {
      if (toile.width !== image.width || toile.height !== image.height) {
        toile.width = image.width;
        toile.height = image.height;
      }
      ctx.drawImage(image, 0, 0);
      image.close();
      rates = 0;
      conteneur.classList.add('avec-image');
      const reste = PERIODE_IMAGE_MS - (performance.now() - debut);
      if (reste > 0) await attendre(reste);
      continue;
    }
    rates += 1;
    msg.textContent = raison;
    const durable = rates >= RATES_AVANT_MESSAGE;
    if (durable) conteneur.classList.remove('avec-image');
    await attendre(durable ? ATTENTE_SANS_IMAGE_MS : 200);
  }
}

// --------------------------------------------------------------- réglages des écrans
// Réglés écran par écran, par appareil, et retenus sur chaque tablette : le
// TGP du F-16 est sombre, un DDI en plein soleil trop pâle, des traits fins
// qu'on voudrait plus nets. Le PC les applique avant de compresser l'image
// (filtres.py) : luminosité, contraste, netteté, définition, filtre. La
// molette du coin bas gauche règle la luminosité au doigt ; touchée sans la
// tourner, elle ouvre tous les réglages de l'écran.

// Mêmes noms que les paramètres de /api/video, mêmes bornes que filtres.py.
const REGLAGES_DEFAUT = { lum: 0, contraste: 0, nettete: 0, definition: 1, filtre: '' };
const CRANS = [
  { cle: 'lum', titre: tr('Luminosité'), min: -4, max: 8, signe: true },
  { cle: 'contraste', titre: tr('Contraste'), min: -3, max: 5, signe: true },
  { cle: 'nettete', titre: tr('Netteté'), min: 0, max: 5, signe: false },
];
const DEFINITIONS = [tr('Économe'), tr('Normale'), tr('Fine'), tr('Très fine')];
const FILTRES = [['', tr('Aucun')], ['auto', tr('Niveaux auto')], ['nb', tr('Noir et blanc')],
  ['inverse', tr('Inversé')], ['vert', tr('Vert')], ['ambre', tr('Ambre')], ['rouge', tr('Rouge nuit')]];
const PAS_MOLETTE_PX = 26;          // glissement du doigt pour un cran
const ANGLE_CRAN = 30;              // la molette tourne de 30° par cran
const DEPLACEMENT_TOUCHER_PX = 8;   // en deçà, la molette a été touchée, pas tournée
const reglagesEcrans = new Map();
const taillesSource = new Map();    // taille de l'image que DCS dessine, par écran
const molettes = new Map();         // écran → redessiner sa molette

function cleReglages(id) { return `reglages.${profil ? profil.id : ''}.${id}`; }

function chargerReglages(id) {
  let r = null;
  try { r = JSON.parse(lire(cleReglages(id), 'null')); } catch { /* illisible : par défaut */ }
  // Jusqu'à la 1.6, seule la luminosité était retenue.
  if (!r) r = { lum: Number(lire(`luminosite.${profil ? profil.id : ''}.${id}`, 0)) || 0 };
  return { ...REGLAGES_DEFAUT, ...r };
}

function changerReglages(id, modif) {
  const r = { ...(reglagesEcrans.get(id) || REGLAGES_DEFAUT), ...modif };
  reglagesEcrans.set(id, r);
  retenir(cleReglages(id), JSON.stringify(r));
  if (molettes.has(id)) molettes.get(id)();
  return r;
}

// Seuls les réglages qui s'écartent du défaut partent : une image normale
// reste la même pour toutes les tablettes, et le PC ne la compresse qu'une fois.
function parametresImage(id) {
  const r = reglagesEcrans.get(id);
  if (!r) return '';
  const p = Object.keys(REGLAGES_DEFAUT).filter((k) => r[k] !== REGLAGES_DEFAUT[k])
    .map((k) => `${k}=${encodeURIComponent(r[k])}`);
  return p.length ? `?${p.join('&')}` : '';
}

const signe = (v) => (v > 0 ? `+${v}` : String(v));

// Un mot en bas de l'écran (refus d'un appui, cran de luminosité), effacé
// après DUREE_RETOUR_MS : rien ne doit rester sur l'image.
const DUREE_RETOUR_MS = 1800;
function dire(retour, texte, erreur) {
  retour.textContent = texte;
  retour.classList.toggle('erreur', erreur);
  clearTimeout(retour.effacement);
  retour.effacement = setTimeout(() => { retour.textContent = ''; }, DUREE_RETOUR_MS);
}

// Une molette ronde dans le coin bas gauche du cadre, là où un vrai MFD a sa
// commande BRT. On la tourne du doigt : glisser vers le haut ou la droite
// éclaircit, cran par cran ; la molette de la souris et les flèches aussi.
// Touchée sans la tourner (ou Entrée), elle ouvre tous les réglages.
function moletteLuminosite(cadre, e, ligneDuBas, retour) {
  const id = e.id;
  const lum = CRANS[0];
  reglagesEcrans.set(id, chargerReglages(id));
  const m = element('div', 'molette-lum');
  m.append(element('span', 'repere'));
  m.style.gridColumn = '1';
  m.style.gridRow = String(ligneDuBas);
  m.tabIndex = 0;
  m.setAttribute('role', 'slider');
  m.setAttribute('aria-label', tr('{ecran} : luminosité (toucher pour tous les réglages)',
    { ecran: e.libelle }));
  m.setAttribute('aria-valuemin', String(lum.min));
  m.setAttribute('aria-valuemax', String(lum.max));

  const dessiner = () => {
    const r = reglagesEcrans.get(id);
    m.style.setProperty('--angle', `${r.lum * ANGLE_CRAN}deg`);
    m.setAttribute('aria-valuenow', String(r.lum));
    // Un point ambre : d'autres réglages que la luminosité sont posés.
    m.classList.toggle('regle', Object.keys(REGLAGES_DEFAUT)
      .some((k) => k !== 'lum' && r[k] !== REGLAGES_DEFAUT[k]));
  };
  molettes.set(id, dessiner);
  const fixer = (niveau) => {
    niveau = Math.max(lum.min, Math.min(lum.max, niveau));
    if (niveau !== reglagesEcrans.get(id).lum) changerReglages(id, { lum: niveau });
    dire(retour, tr('Luminosité {niveau}', { niveau: signe(niveau) }), false);
  };

  let depart = null;
  m.addEventListener('pointerdown', (ev) => {
    ev.preventDefault();
    if (m.setPointerCapture) m.setPointerCapture(ev.pointerId);
    depart = { x: ev.clientX, y: ev.clientY, niveau: reglagesEcrans.get(id).lum, tourne: false };
    m.classList.add('tourne');
  });
  m.addEventListener('pointermove', (ev) => {
    if (!depart) return;
    const dx = ev.clientX - depart.x;
    const dy = ev.clientY - depart.y;
    if (!depart.tourne && Math.abs(dx) + Math.abs(dy) < DEPLACEMENT_TOUCHER_PX) return;
    depart.tourne = true;
    fixer(depart.niveau + Math.round((dx - dy) / PAS_MOLETTE_PX));
  });
  m.addEventListener('pointerup', () => {
    const touchee = depart && !depart.tourne;
    depart = null;
    m.classList.remove('tourne');
    if (touchee) ouvrirReglages(e, cadre);
  });
  m.addEventListener('pointercancel', () => { depart = null; m.classList.remove('tourne'); });
  m.addEventListener('wheel', (ev) => {
    ev.preventDefault();
    fixer(reglagesEcrans.get(id).lum + (ev.deltaY < 0 ? 1 : -1));
  }, { passive: false });
  m.addEventListener('keydown', (ev) => {
    const sens = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[ev.key];
    if (sens) { ev.preventDefault(); fixer(reglagesEcrans.get(id).lum + sens); }
    if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); ouvrirReglages(e, cadre); }
  });
  m.addEventListener('contextmenu', (ev) => ev.preventDefault());
  dessiner();
  cadre.append(m);
}

let reglagesOuverts = null;         // le voile du panneau de réglages, s'il est affiché

function fermerReglages() {
  if (!reglagesOuverts) return;
  reglagesOuverts.remove();
  reglagesOuverts = null;
}
document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') fermerReglages(); });

// Tous les réglages d'un écran, dans un panneau posé du côté opposé au cadre :
// on voit l'effet en réglant. Le voile transparent autour garde les doigts
// loin des boutons du cockpit : le toucher ferme le panneau, sans rien appuyer.
function ouvrirReglages(e, cadre) {
  fermerReglages();
  const id = e.id;
  const voile = element('div', 'reglages-voile');
  const p = element('div', 'reglages');
  p.setAttribute('role', 'dialog');
  p.setAttribute('aria-label', tr('Réglages de {ecran}', { ecran: e.libelle }));
  const fermer = element('button', 'reglages-fermer', '✕');
  fermer.setAttribute('aria-label', tr('Fermer'));
  fermer.addEventListener('click', fermerReglages);
  const tete = element('div', 'reglages-tete');
  tete.append(element('strong', '', e.libelle), fermer);
  p.append(tete);

  const majs = [];
  const maj = () => {
    const r = reglagesEcrans.get(id);
    for (const f of majs) f(r);
  };
  for (const c of CRANS) {
    const valeur = element('span', 'reglages-valeur');
    const moins = element('button', 'reglages-pas', '−');
    const plus = element('button', 'reglages-pas', '+');
    moins.setAttribute('aria-label', tr('{reglage} : moins', { reglage: c.titre }));
    plus.setAttribute('aria-label', tr('{reglage} : plus', { reglage: c.titre }));
    const pas = (s) => {
      const v = Math.max(c.min, Math.min(c.max, reglagesEcrans.get(id)[c.cle] + s));
      changerReglages(id, { [c.cle]: v });
      maj();
    };
    moins.addEventListener('click', () => pas(-1));
    plus.addEventListener('click', () => pas(1));
    const ligne = element('div', 'reglages-ligne');
    ligne.append(element('span', 'reglages-nom', c.titre), moins, valeur, plus);
    p.append(ligne);
    majs.push((r) => {
      valeur.textContent = c.signe ? signe(r[c.cle]) : String(r[c.cle]);
      moins.disabled = r[c.cle] <= c.min;
      plus.disabled = r[c.cle] >= c.max;
    });
  }
  const choix = (titre, options, cle) => {
    const groupe = element('div', 'reglages-choix');
    const boutons = options.map(([v, libelle]) => {
      const b = element('button', '', libelle);
      b.addEventListener('click', () => { changerReglages(id, { [cle]: v }); maj(); });
      groupe.append(b);
      return [v, b];
    });
    const bloc = element('div', 'reglages-bloc');
    bloc.append(element('span', 'reglages-nom', titre), groupe);
    p.append(bloc);
    majs.push((r) => { for (const [v, b] of boutons) b.classList.toggle('actif', r[cle] === v); });
  };
  choix(tr('Définition'), DEFINITIONS.map((d, i) => [i, d]), 'definition');
  choix(tr('Filtre'), FILTRES, 'filtre');

  const note = element('p', 'reglages-note');
  p.append(note);
  majs.push((r) => {
    const taille = taillesSource.get(id);
    const phrases = [taille ? tr('DCS dessine cet écran en {taille} px.', { taille }) : ''];
    if (r.definition >= 2) phrases.push(tr('Agrandi et affiné par le PC : plus net, plus lourd pour le Wi-Fi.'));
    if (r.definition === 0) phrases.push(tr('Image allégée, pour un Wi-Fi faible.'));
    if (r.filtre === 'auto') phrases.push(tr('Niveaux auto : le plus sombre au noir, le plus clair au blanc, image par image — pour un TGP ou un FLIR.'));
    if (r.filtre === 'inverse') phrases.push(tr('Inversé : noir chaud ↔ blanc chaud.'));
    note.textContent = phrases.filter(Boolean).join(' ');
  });

  const pied = element('div', 'reglages-pied');
  const defaut = element('button', '', tr('Par défaut'));
  defaut.addEventListener('click', () => { changerReglages(id, { ...REGLAGES_DEFAUT }); maj(); });
  pied.append(defaut);
  const autres = profil.ecrans.filter((x) => x.id !== id);
  if (autres.length) {
    const tous = element('button', '', tr('Pareil sur les autres écrans'));
    tous.addEventListener('click', () => {
      const r = reglagesEcrans.get(id);
      for (const x of autres) changerReglages(x.id, r);
      tous.textContent = tr('Copié sur {ecrans}', { ecrans: autres.map((x) => x.libelle).join(', ') });
    });
    pied.append(tous);
  }
  p.append(pied);
  maj();

  voile.append(p);
  voile.addEventListener('pointerdown', (ev) => {
    if (ev.target === voile) { ev.preventDefault(); fermerReglages(); }
  });
  const c = cadre.getBoundingClientRect();
  p.classList.add(c.left + c.width / 2 < window.innerWidth / 2 ? 'a-droite' : 'a-gauche');
  document.body.append(voile);
  reglagesOuverts = voile;
  fermer.focus();
}

// --------------------------------------------------------------- cadres

// Les pistes de la grille le long d'un côté du cadre. Sans repères : n cases
// égales. Avec : une case par bouton, centrée sur l'endroit où le module
// écrit son libellé (fraction de l'image, `reperes_x` / `reperes_y` du
// profil), et des vides entre elles — retour de vol : sur l'Apache, les
// libellés n'occupent pas toute la largeur, les boutons des bouts tombaient
// à côté. Le total reste n fr : le cadre garde sa taille. Rend le gabarit, la
// piste du bouton de chaque rang, et celle du bord d'en face.
const MARGE_ECRAN = 0.012;          // = margin de .ecran (style.css) : le verre dans sa case
function pistes(n, reperes) {
  if (!reperes || reperes.length !== n) {
    return { gabarit: `${BORD}fr repeat(${n}, 1fr) ${BORD}fr`, rang: (r) => 2 + r, fin: n + 2 };
  }
  const p = reperes.map((f) => MARGE_ECRAN + (1 - 2 * MARGE_ECRAN) * f);
  let c = 1 / n;                    // largeur d'une case, en fraction de l'écran
  for (let i = 1; i < n; i++) c = Math.min(c, p[i] - p[i - 1]);
  c = Math.min(c, 2 * p[0], 2 * (1 - p[n - 1]));
  const fr = (x) => `${Math.max(0, x * n).toFixed(4)}fr`;
  const t = [fr(p[0] - c / 2)];
  for (let i = 0; i < n; i++) {
    t.push(fr(c), fr((i < n - 1 ? p[i + 1] - c / 2 : 1) - p[i] - c / 2));
  }
  return { gabarit: `${BORD}fr ${t.join(' ')} ${BORD}fr`, rang: (r) => 3 + 2 * r, fin: 2 * n + 3 };
}

function construireCadre(e) {
  const n = e.par_cote;
  const ny = e.par_cote_y || n;     // écran en portrait : plus de boutons sur les côtés
  const rangee = e.boutons.filter((b) => b.cote === 'rangee');
  const col = pistes(n, e.reperes_x);
  const lig = pistes(ny, e.reperes_y);
  const cadre = element('div', 'panneau cadre' + (e.reperes_x || e.reperes_y ? ' sur-reperes' : ''));
  cadre.style.gridTemplateColumns = col.gabarit;
  cadre.style.gridTemplateRows = lig.gabarit + (rangee.length ? ` ${BORD}fr` : '');
  // La forme du cadre donne au verre sa forme : n cases de large, ny de haut,
  // étirées pour que largeur / hauteur du verre vaille `aspect` (carré sinon).
  const aspect = e.aspect || n / ny;
  const lignes = ny + 2 * BORD + (rangee.length ? BORD : 0);
  const ratio = aspect * (ny / n) * (n + 2 * BORD) / lignes;
  cadre.formes = [{ ratio, classe: '', confort: CONFORT.cadre * Math.min(1, ratio) }];

  const ecran = element('div', 'ecran');
  ecran.style.gridColumn = `2 / ${col.fin}`;
  ecran.style.gridRow = `2 / ${lig.fin}`;
  if (typeof e.arrondi === 'number') ecran.style.setProperty('--arrondi', `${e.arrondi * 100}%`);
  const toile = element('canvas', 'video');
  const msg = element('div', 'ecran-msg', tr("En attente de l'image…"));
  const retour = element('div', 'ecran-retour');
  ecran.append(toile, element('div', 'ecran-nom', e.libelle.toUpperCase()), msg, retour);
  cadre.append(ecran);

  // Rangée de touches fixes sous le cadre, réparties sur toute sa largeur.
  const touchesFixes = element('div', 'touches-fixes');
  if (rangee.length) {
    touchesFixes.style.gridColumn = `1 / ${col.fin + 1}`;
    touchesFixes.style.gridRow = String(lig.fin + 1);
    cadre.append(touchesFixes);
  }
  for (const b of e.boutons) {
    const el = element('button', `pb cote-${b.cote}`, b.id);
    el.setAttribute('aria-label', `${e.libelle}, ${b.id}`);
    if (b.cote === 'rangee') {
      touchesFixes.append(el);
    } else {
      // La couronne de la grille porte les boutons, le centre l'écran.
      const place = {
        gauche: [1, lig.rang(b.rang)], droite: [col.fin, lig.rang(b.rang)],
        haut: [col.rang(b.rang), 1], bas: [col.rang(b.rang), lig.fin],
      }[b.cote];
      el.style.gridColumn = String(place[0]);
      el.style.gridRow = String(place[1]);
      cadre.append(el);
    }
    // Rien d'écrit quand l'appui passe : le texte masquait le bas de l'écran
    // (retour de vol). Seul un refus est dit, le temps de le lire.
    brancherAppui(el, (enfonce) => enFile('/api/bouton',
      { ecran: e.id, bouton: b.id, enfonce, siege }).then((ok) => {
      if (ok !== true) {
        dire(retour, tr('{bouton} : {raison}', { bouton: b.id,
          raison: typeof ok === 'string' ? ok : tr('non transmis') }), true);
      }
    }));
  }
  moletteLuminosite(cadre, e, lig.fin, retour);
  boucleImage(e.id, ecran, toile, msg, generation);
  return cadre;
}

// --------------------------------------------------------------- UFC

function toucheUfc(touche, libelle, classe = 'touche') {
  const el = element('button', classe, libelle);
  brancherAppui(el, (enfonce) => enFile('/api/ufc', { touche, enfonce }));
  return el;
}

function molette(touche, sens) {
  const el = element('button', 'touche', sens > 0 ? '+' : '−');
  el.setAttribute('aria-label', sens > 0 ? tr('{molette} : cran suivant', { molette: touche })
    : tr('{molette} : cran précédent', { molette: touche }));
  brancherGeste(el, () => enFile('/api/ufc', { touche, sens }));
  return el;
}

function construireUfc() {
  const p = element('div', 'panneau ufc');
  p.formes = [{ ratio: 1.08, classe: '', confort: CONFORT.ufc }];
  const bloc = element('div', 'lcd ufc-bloc');
  const champs = [element('span'), element('span'), element('span')];
  bloc.append(...champs);

  const clavier = element('div', 'ufc-clavier');
  for (const t of ['1', '2', '3', '4', '5', '6', '7', '8', '9', 'CLR', '0', 'ENT']) {
    clavier.append(toucheUfc(t, t));
  }
  const options = element('div', 'ufc-options');
  const fenetres = [];
  for (let i = 1; i <= 5; i += 1) {
    const el = toucheUfc(`OPT${i}`, '', 'touche option');
    const repere = element('span', 'repere');
    const texte = element('span', 'texte');
    el.append(repere, texte);
    fenetres.push({ repere, texte });
    options.append(el);
  }
  const milieu = element('div', 'ufc-milieu');
  milieu.append(clavier, options);

  const fonctions = element('div', 'ufc-fonctions');
  for (const [t, l] of [['AP', 'A/P'], ['IFF', 'IFF'], ['TCN', 'TCN'], ['ILS', 'ILS'],
    ['DL', 'D/L'], ['BCN', 'BCN'], ['ONOFF', 'ON/OFF']]) fonctions.append(toucheUfc(t, l));

  // Canaux COMM : le chiffre se tire (appui) ; − et + tournent la molette.
  const bas = element('div', 'ufc-bas');
  const canal1 = toucheUfc('COMM1_TIRER', '', 'touche canal');
  const canal2 = toucheUfc('COMM2_TIRER', '', 'touche canal');
  bas.append(molette('COMM1', -1), canal1, molette('COMM1', 1),
    toucheUfc('IP', 'I/P'), toucheUfc('EMCON', 'EMCON'),
    molette('COMM2', -1), canal2, molette('COMM2', 1));

  p.append(bloc, milieu, fonctions, bas);
  p.maj = (ufc) => {
    p.classList.toggle('sans-donnees', !ufc);
    if (!ufc) return;
    ufc.bloc.forEach((t, i) => { champs[i].textContent = t; });
    ufc.options.forEach((o, i) => {
      fenetres[i].repere.textContent = o.repere;
      fenetres[i].texte.textContent = o.texte;
    });
    canal1.textContent = ufc.comm1;
    canal2.textContent = ufc.comm2;
  };
  return p;
}

// --------------------------------------------------------------- ICP et DED (F-16)

function toucheIcp(touche, libelle, classe = 'touche', aria = null) {
  const el = element('button', classe, libelle);
  if (aria) el.setAttribute('aria-label', aria);
  brancherAppui(el, (enfonce) => enFile('/api/icp', { touche, enfonce }));
  return el;
}

// Le DED en haut, comme le bloc-notes de l'UFC ; dessous l'ICP : touches
// de priorité, clavier (chiffre et fonction de chaque touche), bascule ▲▼ du
// DED à gauche, « dobber » à droite (RTN, SEQ, UP, DN).
function construireIcp() {
  const p = element('div', 'panneau icp');
  p.formes = [{ ratio: 0.95, classe: '', confort: CONFORT.icp }];
  const ecranDed = element('div', 'lcd ded');
  const lignes = [];
  for (let i = 0; i < 5; i += 1) {
    lignes.push(element('div', 'ded-ligne'));
    ecranDed.append(lignes[i]);
  }
  const raison = element('div', 'ded-raison');
  ecranDed.append(raison);

  const haut = element('div', 'icp-haut');
  for (const [t, l] of [['COM1', 'COM1'], ['COM2', 'COM2'], ['IFF', 'IFF'], ['LIST', 'LIST'],
    ['AA', 'A-A'], ['AG', 'A-G']]) haut.append(toucheIcp(t, l));

  const clavier = element('div', 'icp-clavier');
  const place = (el, colonne, rangee) => {
    el.style.gridColumn = String(colonne);
    el.style.gridRow = String(rangee);
    clavier.append(el);
  };
  const fonctions = ['M-SEL', 'T-ILS', 'ALOW', '', 'STPT', 'CRUS', 'TIME', 'MARK', 'FIX', 'A-CAL'];
  const lettres = ['', '', 'N', '', 'W', '', 'E', '', 'S', ''];
  const chiffre = (n) => {
    const el = toucheIcp(String(n), '', 'touche chiffre', `${n} ${fonctions[n]}`.trim());
    const haut = element('span', 'haut', String(n));
    if (lettres[n]) haut.append(element('span', 'lettre', lettres[n]));
    el.append(haut, element('span', 'fonction', fonctions[n]));
    return el;
  };
  [1, 2, 3].forEach((n, i) => place(chiffre(n), 2 + i, 1));
  [4, 5, 6].forEach((n, i) => place(chiffre(n), 2 + i, 2));
  [7, 8, 9, 0].forEach((n, i) => place(chiffre(n), 2 + i, 3));
  place(toucheIcp('RCL', 'RCL'), 5, 1);
  place(toucheIcp('ENTR', 'ENTR'), 5, 2);
  place(toucheIcp('INC', '▲', 'touche bascule', tr('DED : incrément')), 1, 1);
  place(toucheIcp('DEC', '▼', 'touche bascule', tr('DED : décrément')), 1, 3);
  place(toucheIcp('UP', 'UP', 'touche dobber'), 8, 1);
  place(toucheIcp('RTN', 'RTN', 'touche dobber'), 7, 2);
  place(toucheIcp('SEQ', 'SEQ', 'touche dobber'), 9, 2);
  place(toucheIcp('DN', 'DN', 'touche dobber'), 8, 3);

  p.append(ecranDed, haut, clavier);
  // Le clavier marche sans le DED (table pas encore là, DCS muet) : seul
  // l'écran se grise, avec la raison.
  p.maj = (d) => {
    const ded = d && d.ded;
    ecranDed.classList.toggle('sans-donnees', !ded);
    raison.textContent = ded ? '' : (d && d.raison) || tr('Serveur injoignable');
    lignes.forEach((ligne, i) => {
      ligne.textContent = '';
      for (const [texte, inverse] of (ded ? ded.lignes[i] : [])) {
        ligne.append(inverse ? element('span', 'inverse', texte) : document.createTextNode(texte));
      }
    });
  };
  return p;
}

async function boucleDed(gen) {
  while (gen === generation) {
    if (!ecranAffiche('icp')) {
      await attendre(300);
      continue;
    }
    let d = null;
    try {
      const r = await fetch('/api/ded', { cache: 'no-store' });
      if (r.ok) d = await r.json();
    } catch { /* serveur injoignable : DED grisé */ }
    if (gen !== generation) return;
    if (panneaux.has('icp')) panneaux.get('icp').maj(d);
    await attendre(PERIODE_PLANCHE_MS);
  }
}

// --------------------------------------------------------------- IFEI

function construireIfei() {
  const p = element('div', 'panneau ifei lcd');
  p.formes = [{ ratio: 0.92, classe: '', confort: CONFORT.ifei }];
  const valeurs = {};
  const champ = (cle, classe) => {
    valeurs[cle] = element('span', classe);
    return valeurs[cle];
  };
  for (const [libelle, g, d] of [['RPM', 'rpm_g', 'rpm_d'], ['TEMP', 'temp_g', 'temp_d'],
    ['FF', 'ff_g', 'ff_d'], ['OIL', 'huile_g', 'huile_d']]) {
    p.append(champ(g, 'valeur'), element('span', 'libelle', libelle), champ(d, 'valeur'));
  }
  p.append(element('span', 'large'));
  p.append(champ('carburant_haut', 'large'), champ('carburant_bas', 'large'));
  const ligne1 = element('div', 'petite');
  ligne1.append(element('span', 'libelle', 'BINGO'), champ('bingo'), champ('codes'));
  const ligne2 = element('div', 'petite');
  ligne2.append(champ('horloge'), champ('chrono'));
  p.append(ligne1, ligne2);
  p.maj = (ifei) => {
    p.classList.toggle('sans-donnees', !ifei);
    if (!ifei) return;
    for (const [cle, el] of Object.entries(valeurs)) {
      if (cle in ifei) el.textContent = ifei[cle];
    }
    const heure = (h, m, s) => [h, m, s].filter((x) => x).join(':');
    valeurs.horloge.textContent = heure(ifei.horloge_h, ifei.horloge_m, ifei.horloge_s);
    valeurs.chrono.textContent = heure(ifei.chrono_h, ifei.chrono_m, ifei.chrono_s);
  };
  return p;
}

// --------------------------------------------------------------- secours

const SVG = 'http://www.w3.org/2000/svg';

function svg(balise, attributs = {}, parent = null) {
  const el = document.createElementNS(SVG, balise);
  for (const [k, v] of Object.entries(attributs)) el.setAttribute(k, v);
  if (parent) parent.append(el);
  return el;
}

const angleDe = (type, position) => cadrans.angles[type][0] + position * cadrans.angles[type][1];

// Un cadran rond : graduations placées par le serveur avec les mêmes tables
// que les aiguilles, une ou deux aiguilles, et une valeur lisible au centre.
// Une aiguille : sa couleur, ou { couleur, longueur } (petite aiguille de
// l'altimètre : longueur 0.6).
function cadran(def, aiguilles = ['#e8ecee']) {
  const s = svg('svg', { viewBox: '-100 -100 200 200' });
  svg('circle', { r: 96, fill: '#0c0e0f', stroke: '#3a4043', 'stroke-width': 3 }, s);
  for (const g of def.graduations) {
    const a = (g.angle - 90) * Math.PI / 180;
    svg('line', { x1: 80 * Math.cos(a), y1: 80 * Math.sin(a), x2: 92 * Math.cos(a),
      y2: 92 * Math.sin(a), stroke: '#c9d1d3', 'stroke-width': 3 }, s);
    const t = svg('text', { x: 66 * Math.cos(a), y: 66 * Math.sin(a) + 6, fill: '#c9d1d3',
      'font-size': 16, 'text-anchor': 'middle', 'font-family': 'sans-serif' }, s);
    t.textContent = g.texte;
  }
  const valeur = svg('text', { y: 44, fill: '#7cff9a', 'font-size': 18, 'text-anchor': 'middle',
    'font-family': 'monospace' }, s);
  const traits = aiguilles.map((a) => {
    const { couleur, longueur } = typeof a === 'string' ? { couleur: a, longueur: 1 } : a;
    const g = svg('g', {}, s);
    const l = Math.round(84 * longueur);
    svg('path', { d: `M -${longueur < 1 ? 6 : 4} 12 L 0 -${l} L ${longueur < 1 ? 6 : 4} 12 Z`,
      fill: couleur }, g);
    return g;
  });
  svg('circle', { r: 7, fill: '#3a4043' }, s);
  return {
    el: s,
    tourner: (i, angle) => traits[i].setAttribute('transform', `rotate(${angle})`),
    texte: (t) => { valeur.textContent = t; },
  };
}

function horizon() {
  const s = svg('svg', { viewBox: '-100 -100 200 200' });
  const id = `sai${Math.random().toString(36).slice(2)}`;
  const clip = svg('clipPath', { id }, svg('defs', {}, s));
  svg('circle', { r: 92 }, clip);
  const vue = svg('g', { 'clip-path': `url(#${id})` }, s);
  const sphere = svg('g', {}, vue);
  svg('rect', { x: -300, y: -300, width: 600, height: 300, fill: '#3c6fa8' }, sphere);
  svg('rect', { x: -300, y: 0, width: 600, height: 300, fill: '#6b4a2b' }, sphere);
  svg('line', { x1: -300, x2: 300, y1: 0, y2: 0, stroke: '#fff', 'stroke-width': 2 }, sphere);
  for (const p of [-20, -10, 10, 20]) {
    svg('line', { x1: -18, x2: 18, y1: -p * 2, y2: -p * 2, stroke: '#fff', 'stroke-width': 2 }, sphere);
  }
  svg('path', { d: 'M -50 0 H -14 L 0 12 L 14 0 H 50', fill: 'none', stroke: '#f0b43c',
    'stroke-width': 5 }, s);
  svg('circle', { r: 96, fill: 'none', stroke: '#3a4043', 'stroke-width': 6 }, s);
  return {
    el: s,
    // Assiette : 2 unités par degré ; inclinaison : la sphère tourne à l'envers.
    poser: (assiette, inclinaison) => sphere.setAttribute('transform',
      `rotate(${-inclinaison}) translate(0 ${assiette * 2})`),
  };
}

const VOYANTS_ROUGES = new Set(['FIRE G', 'FIRE D', 'APU FIRE', 'NO GO', 'ALT BASSE', 'SHOOT']);
const VOYANTS_VERTS = new Set(['NOSE', 'LEFT', 'RIGHT', 'GO', 'READY', 'A/A', 'A/G', 'HALF',
  'FULL', 'AOA CENTRE', 'APU READY', 'LOCK']);

function construireSecours() {
  const p = element('div', 'panneau secours');
  // En largeur (4 instruments par rangée) ou en hauteur (3) : la page prend
  // celle qui laisse les instruments les plus grands sur l'écran du moment.
  p.formes = [{ ratio: 1.45, classe: '', confort: CONFORT.secours },
    { ratio: 0.76, classe: 'etroit', confort: CONFORT.secoursEtroit }];
  const case_ = (titre, contenu) => {
    const c = element('div', 'instrument');
    c.append(contenu, element('span', 'titre', titre));
    p.append(c);
  };
  const badin = cadran(cadrans.badin);
  const alti = cadran(cadrans.altimetre);
  const sai = horizon();
  const vario = cadran(cadrans.vario);
  const sonde = cadran(cadrans.sonde);
  const hyd = cadran(cadrans.pression, ['#7cc7ff', '#ffb36b']);
  const frein = cadran(cadrans.pression);
  case_(tr('VITESSE {unite}', { unite: 'kt' }), badin.el);
  case_(tr('ALTITUDE {unite}', { unite: 'ft' }), alti.el);
  case_(tr('HORIZON'), sai.el);
  case_(tr('VARIO {unite}', { unite: '×1000 ft/min' }), vario.el);
  case_(tr('SONDE ft'), sonde.el);
  case_(tr('HYD G / D ×1000 psi'), hyd.el);
  case_(tr('FREIN ×1000 psi'), frein.el);
  const calage = element('div', 'instrument lcd');
  calage.style.alignItems = 'center';
  calage.style.justifyContent = 'center';
  p.append(calage);

  const voyants = element('div', 'voyants');
  const lampes = new Map();
  p.append(voyants);

  p.maj = (instr, etats) => {
    p.classList.toggle('sans-donnees', !instr);
    if (instr) {
      badin.tourner(0, angleDe('tour', instr.badin.position));
      badin.texte(Math.round(instr.badin.valeur));
      alti.tourner(0, angleDe('tour', instr.altimetre.position));
      alti.texte(instr.altimetre.valeur);
      sai.poser(instr.sai.assiette, instr.sai.inclinaison);
      vario.tourner(0, angleDe('vario', instr.vario.position));
      vario.texte(Math.round(instr.vario.valeur));
      sonde.tourner(0, angleDe('tour', instr.sonde.position));
      sonde.texte(Math.round(instr.sonde.valeur));
      hyd.tourner(0, angleDe('pression', instr.hydraulique.gauche.position));
      hyd.tourner(1, angleDe('pression', instr.hydraulique.droite.position));
      hyd.texte(`${Math.round(instr.hydraulique.gauche.valeur)} / ${Math.round(instr.hydraulique.droite.valeur)}`);
      frein.tourner(0, angleDe('pression', instr.frein.position));
      frein.texte(Math.round(instr.frein.valeur));
      calage.textContent = `${instr.altimetre.calage.toFixed(2)} inHg`;
    }
    if (!etats) return;
    for (const [nom, allume] of Object.entries(etats)) {
      if (!lampes.has(nom)) {
        const couleur = VOYANTS_ROUGES.has(nom) ? ' rouge' : VOYANTS_VERTS.has(nom) ? ' vert' : '';
        const l = element('div', `voyant${couleur}`, tr(nom));
        lampes.set(nom, l);
        voyants.append(l);
      }
      lampes.get(nom).classList.toggle('allume', allume);
    }
  };
  return p;
}

// --------------------------------------------------------------- instruments
// Les instruments de base, pour tout appareil (warbird, hélicoptère, jet) :
// redessinés d'après les données de vol de DCS (instruments.py), dans les
// unités du cockpit. Disposés en T, comme au tableau de bord : badin,
// horizon, altimètre en haut ; virage, cap, vario dessous ; G et régime au
// bout ; les valeurs en chiffres dans un bandeau.

// La rose du conservateur de cap : elle tourne, le repère reste en haut.
function compas() {
  const s = svg('svg', { viewBox: '-100 -100 200 200' });
  svg('circle', { r: 96, fill: '#0c0e0f', stroke: '#3a4043', 'stroke-width': 3 }, s);
  const rose = svg('g', {}, s);
  for (let d = 0; d < 360; d += 5) {
    const a = (d - 90) * Math.PI / 180;
    const long = d % 30 === 0 ? 14 : d % 10 === 0 ? 9 : 5;
    svg('line', { x1: 90 * Math.cos(a), y1: 90 * Math.sin(a), x2: (90 - long) * Math.cos(a),
      y2: (90 - long) * Math.sin(a), stroke: '#c9d1d3', 'stroke-width': d % 30 === 0 ? 3 : 1.5 }, rose);
    if (d % 30 === 0) {
      const t = svg('text', { x: 0, y: -62, fill: d % 90 === 0 ? '#f0b43c' : '#c9d1d3',
        'font-size': d % 90 === 0 ? 20 : 16, 'text-anchor': 'middle', 'font-family': 'sans-serif',
        transform: `rotate(${d})` }, rose);
      t.textContent = { 0: 'N', 90: 'E', 180: 'S', 270: 'W' }[d] || String(d / 10);
    }
  }
  // L'avion au centre et le repère de cap, fixes.
  svg('path', { d: 'M 0 -26 L 5 -8 L 22 2 L 22 7 L 5 2 L 3 18 L 9 23 L 9 27 L 0 24 L -9 27 '
    + 'L -9 23 L -3 18 L -5 2 L -22 7 L -22 2 L -5 -8 Z', fill: '#f0b43c' }, s);
  svg('path', { d: 'M -7 -98 L 7 -98 L 0 -84 Z', fill: '#f0b43c' }, s);
  const valeur = svg('text', { y: 52, fill: '#7cff9a', 'font-size': 18, 'text-anchor': 'middle',
    'font-family': 'monospace' }, s);
  return {
    el: s,
    poser: (cap, texte) => { rose.setAttribute('transform', `rotate(${-cap})`); valeur.textContent = texte; },
  };
}

// L'indicateur de virage et la bille : l'aiguille penche au taux de virage
// (repères au taux standard, 3°/s), la bille glisse dans son tube.
function indicateurVirage() {
  const s = svg('svg', { viewBox: '-100 -100 200 200' });
  svg('circle', { r: 96, fill: '#0c0e0f', stroke: '#3a4043', 'stroke-width': 3 }, s);
  for (const a of [-20, 0, 20]) {
    const r = (a - 90) * Math.PI / 180;
    svg('line', { x1: 74 * Math.cos(r), y1: 74 * Math.sin(r), x2: 90 * Math.cos(r),
      y2: 90 * Math.sin(r), stroke: a ? '#7cff9a' : '#c9d1d3', 'stroke-width': 5 }, s);
  }
  // G et D : l'initiale de « gauche » et « droite » dans la langue de la page.
  for (const [x, t] of [[-58, tr('gauche')[0].toUpperCase()], [58, tr('droite')[0].toUpperCase()]]) {
    svg('text', { x, y: -54, fill: '#7d878b', 'font-size': 15, 'text-anchor': 'middle',
      'font-family': 'sans-serif' }, s).textContent = t;
  }
  const aiguille = svg('g', {}, s);
  svg('path', { d: 'M -4 8 L 0 -72 L 4 8 Z', fill: '#e8ecee' }, aiguille);
  svg('circle', { r: 7, fill: '#3a4043' }, s);
  // Le tube de la bille, et ses deux repères.
  svg('rect', { x: -48, y: 34, width: 96, height: 22, rx: 11, fill: '#1d2224', stroke: '#565c60',
    'stroke-width': 2 }, s);
  for (const x of [-13, 13]) svg('line', { x1: x, x2: x, y1: 34, y2: 56, stroke: '#c9d1d3', 'stroke-width': 2 }, s);
  const bille = svg('circle', { cx: 0, cy: 45, r: 9, fill: '#e8ecee' }, s);
  const valeur = svg('text', { y: 80, fill: '#7cff9a', 'font-size': 15, 'text-anchor': 'middle',
    'font-family': 'monospace' }, s);
  return {
    el: s,
    poser: (angle, position, texte) => {
      aiguille.setAttribute('transform', `rotate(${angle})`);
      bille.setAttribute('cx', String(position * 37));
      valeur.textContent = texte;
    },
  };
}

function construireInstruments(c) {
  const p = element('div', 'panneau instruments');
  // En largeur (4 cadrans par rangée), carré (3) ou en hauteur (2) : la page
  // prend celle qui laisse les cadrans les plus grands sur cet écran.
  p.formes = [{ ratio: 4 / 2.4, classe: 'large', confort: CONFORT.instruments * 4 / 3 },
    { ratio: 3 / 3.1, classe: '', confort: CONFORT.instruments },
    { ratio: 2 / 4.5, classe: 'etroit', confort: CONFORT.instruments * 2 / 3 }];
  const u = c.unites;
  const case_ = (titre, contenu, classe = '') => {
    const k = element('div', `instrument ${classe}`);
    k.append(contenu, element('span', 'titre', titre));
    p.append(k);
  };
  const badin = cadran({ graduations: c.badin });
  const sai = horizon();
  const alti = cadran({ graduations: c.altimetre },
    ['#e8ecee', { couleur: '#f0b43c', longueur: 0.6 }]);
  const virage = indicateurVirage();
  const cap = compas();
  const vario = cadran({ graduations: c.vario });
  const g = cadran({ graduations: c.g });
  const regime = cadran({ graduations: c.regime }, c.moteurs > 1 ? ['#7cc7ff', '#ffb36b'] : ['#e8ecee']);
  case_(tr('VITESSE {unite}', { unite: u.vitesse }), badin.el, 'badin');
  case_(tr('HORIZON'), sai.el, 'sai');
  case_(tr('ALTITUDE {unite}', { unite: u.altitude }), alti.el, 'alti');
  case_('G', g.el, 'g');
  case_(tr('VIRAGE'), virage.el, 'virage');
  case_(tr('CAP'), cap.el, 'cap');
  case_(tr('VARIO {unite}', { unite: u.vario }), vario.el, 'vario');
  case_(c.moteurs > 1 ? tr('RÉGIME % G / D') : tr('RÉGIME %'), regime.el, 'regime');
  const bandeau = element('div', 'bandeau');
  const message = element('p', 'message-vol', tr('En attente des données de vol (DCS en mission).'));
  p.append(bandeau, message);
  p.cle = c.cle;

  p.maj = (d) => {
    const v = d && d.instruments;
    p.classList.toggle('sans-donnees', !v);
    message.hidden = !!v;
    message.textContent = d && d.interdit
      ? tr('Données de vol coupées par le serveur multijoueur : il interdit l\'export de son appareil.')
      : tr('En attente des données de vol (DCS en mission).');
    if (!v) return;
    if (v.badin) { badin.tourner(0, v.badin.angle); badin.texte(v.badin.texte); }
    if (v.horizon) sai.poser(v.horizon.assiette, v.horizon.inclinaison);
    if (v.altimetre) {
      alti.tourner(0, v.altimetre.angles[0]);
      alti.tourner(1, v.altimetre.angles[1]);
      alti.texte(v.altimetre.texte);
    }
    if (v.virage) virage.poser(v.virage.angle, v.virage.bille, v.virage.texte);
    if (v.cap) cap.poser(v.cap.cap, v.cap.texte);
    if (v.vario) { vario.tourner(0, v.vario.angle); vario.texte(v.vario.texte); }
    if (v.g) { g.tourner(0, v.g.angle); g.texte(v.g.texte); }
    if (v.regime) {
      v.regime.angles.forEach((a, i) => regime.tourner(i, a));
      regime.texte(v.regime.texte);
    }
    bandeau.textContent = '';
    for (const b of v.bandeau) {
      const item = element('div', `lecture ${b.etat || ''}`);
      item.append(element('span', 'titre', b.titre), element('span', 'valeur', b.texte));
      bandeau.append(item);
    }
  };
  return p;
}

async function boucleInstruments(gen) {
  while (gen === generation) {
    if (!ecranAffiche('instruments')) {
      await attendre(300);
      continue;
    }
    let d = null;
    try {
      const r = await fetch('/api/instruments', { cache: 'no-store' });
      if (r.ok) d = await r.json();
    } catch { /* serveur injoignable : instruments grisés */ }
    if (gen !== generation) return;
    const p = panneaux.get('instruments');
    // Unités changées dans les options de DCS (MiG-29, L-39) : autres cadrans.
    if (p && d && d.cle !== p.cle) {
      chargerProfil();
      return;
    }
    if (p) p.maj(d);
    await attendre(PERIODE_PLANCHE_MS);
  }
}

async function bouclePlanche(gen) {
  while (gen === generation) {
    if (!['ufc', 'ifei', 'secours'].some((id) => ecranAffiche(id))) {
      await attendre(300);
      continue;
    }
    let d = null;
    try {
      const r = await fetch('/api/planche', { cache: 'no-store' });
      if (r.ok) d = await r.json();
    } catch { /* serveur injoignable : panneaux grisés */ }
    if (gen !== generation) return;
    if (panneaux.has('ufc')) panneaux.get('ufc').maj(d && d.ufc);
    if (panneaux.has('ifei')) panneaux.get('ifei').maj(d && d.ifei);
    if (panneaux.has('secours')) panneaux.get('secours').maj(d && d.instruments, d && d.voyants);
    await attendre(PERIODE_PLANCHE_MS);
  }
}

// --------------------------------------------------------------- profil

async function chargerProfil() {
  let p;
  let cadransVol;
  try {
    p = await (await fetch('/api/profil', { cache: 'no-store' })).json();
    if (p.panneaux.includes('secours') && !cadrans) {
      cadrans = await (await fetch('/api/planche/cadrans', { cache: 'no-store' })).json();
    }
    // Ceux de cet appareil : unités et échelles changent d'un avion à l'autre.
    cadransVol = await (await fetch('/api/instruments/cadrans', { cache: 'no-store' })).json();
  } catch {
    setTimeout(chargerProfil, 2000);
    return;
  }
  generation += 1;
  toutRelacher();
  fermerReglages();
  molettes.clear();
  profil = p;
  dispositions = calculerDispositions(p);
  disposition = lire(`disposition.${p.id}`, dispositions.length ? dispositions[0].id : null);
  siege = p.sieges.length ? lire(`siege.${p.id}`, p.sieges[0]) : '';
  if (!p.sieges.includes(siege)) siege = p.sieges.length ? p.sieges[0] : '';

  panneaux.clear();
  reserve.textContent = '';
  for (const e of p.ecrans) panneaux.set(e.id, construireCadre(e));
  if (p.panneaux.includes('ufc')) panneaux.set('ufc', construireUfc());
  if (p.panneaux.includes('ifei')) panneaux.set('ifei', construireIfei());
  if (p.panneaux.includes('secours')) panneaux.set('secours', construireSecours());
  if (['ufc', 'ifei', 'secours'].some((id) => p.panneaux.includes(id))) bouclePlanche(generation);
  if (p.panneaux.includes('icp')) {
    panneaux.set('icp', construireIcp());
    boucleDed(generation);
  }
  panneaux.set('instruments', construireInstruments(cadransVol));
  boucleInstruments(generation);

  // Appareil sans écran repris : le kneeboard est tout ce qu'on peut offrir.
  if (!dispositions.length && !enKneeboard) {
    enKneeboard = true;
    chargerCarnets();
  }
  construireSieges();
  appliquer();
}

// --------------------------------------------------------------- état DCS

let versionServeur = null;

async function rafraichirEtat() {
  const el = $('#etat');
  let classe = 'inconnu';
  let detecte;                    // ce que DCS dit, pour l'option « Auto »
  let titre;
  let ailleurs = null;
  try {
    const e = await (await fetch(`/api/etat?kneeboard=${kneeboardSur}`, { cache: 'no-store' })).json();
    // Serveur mis à jour pendant que la page restait ouverte (iPad en veille,
    // icône d'écran d'accueil sans bouton pour recharger) : on se recharge,
    // sinon la vieille page continue de tourner sur le nouveau serveur.
    if (versionServeur === null) {
      versionServeur = e.version;
      document.title = `DCS Tablette ${e.version}`;
    } else if (e.version && e.version !== versionServeur) {
      toutRelacher();
      location.reload();
      return;
    }
    suivreKneeboardDcs(e.kneeboard);
    // DCS change d'appareil (Su-27 → Su-33 : même profil, autre kneeboard) :
    // les carnets ouverts suivent.
    if (e.appareil !== appareilEtat) {
      const avant = appareilEtat;
      appareilEtat = e.appareil;
      if (avant !== null && enKneeboard) chargerCarnets({ garder: true });
    }
    majBadgeDiagnostic(e.problemes || 0);
    const d = e.dcs;
    ailleurs = e.ailleurs;
    if (!d.connecte) {
      detecte = tr('DCS : pas de signal');
    } else if (!d.appareil) {
      detecte = tr('DCS : pas dans un appareil');
    } else if (ailleurs) {
      detecte = tr('DCS : {appareil}', { appareil: ailleurs });
    } else if (e.profil === 'generique') {
      classe = 'autre';
      detecte = tr('{appareil} (pas de profil, kneeboard seul)', { appareil: d.appareil });
    } else {
      classe = 'ok';
      detecte = e.choisi ? tr('DCS : {appareil}', { appareil: e.libelle }) : e.libelle;
    }
    titre = detecte;
    if (ailleurs) {
      classe = 'autre';
      titre = tr('Tablette réglée sur {choisi}, DCS pilote {pilote} : boutons coupés',
        { choisi: e.libelle, pilote: ailleurs });
    }
    if (profil && e.profil !== profil.id) chargerProfil();
  } catch {
    classe = 'erreur';
    detecte = tr('serveur injoignable');
    titre = tr('Serveur de la tablette injoignable');
  }
  el.className = 'etat ' + classe;
  el.title = titre;
  el.setAttribute('aria-label', titre);
  majMenuAppareil(detecte, ailleurs);
}

// --------------------------------------------------------------- appareil
// Le menu Appareil : « Auto » suit ce que DCS annonce ; un appareil choisi à
// la main prépare la page avant la mission, ou rattrape un DCS muet. Le
// choix voyage dans un cookie : chaque tablette garde le sien, et le serveur
// coupe les boutons si l'appareil choisi n'est pas celui que DCS pilote.

const COOKIE_APPAREIL = 'tablette_appareil';

function choixAppareil() {
  const m = document.cookie.match(/(?:^|; )tablette_appareil=([^;]*)/);
  return m ? decodeURIComponent(m[1]) : 'auto';
}

function retenirAppareil(valeur) {
  document.cookie = valeur === 'auto'
    ? `${COOKIE_APPAREIL}=; path=/; max-age=0; SameSite=Lax`
    : `${COOKIE_APPAREIL}=${encodeURIComponent(valeur)}; path=/; max-age=31536000; SameSite=Lax`;
}

async function construireMenuAppareil() {
  const select = $('#appareil');
  let liste = [];
  try {
    liste = await (await fetch('/api/profils', { cache: 'no-store' })).json();
  } catch {
    setTimeout(construireMenuAppareil, 2000);
    return;
  }
  const auto = select.options[0];
  select.textContent = '';
  select.append(auto);
  for (const p of liste) {
    // Un profil commun à plusieurs appareils (FC3, Mirage F1…) : chacun sous
    // son nom DCS, pour avoir son kneeboard à lui (Kneeboard\Su-27).
    const variantes = p.variantes || [];
    const groupe = variantes.length ? element('optgroup') : select;
    if (variantes.length) groupe.label = p.libelle;
    for (const v of variantes.length ? variantes : [p]) {
      const opt = element('option', '', v.libelle);
      opt.value = v.id;
      opt.dataset.libelle = variantes.length ? `${p.libelle} · ${v.libelle}` : p.libelle;
      groupe.append(opt);
    }
    if (variantes.length) select.append(groupe);
  }
  // Un ancien choix d'un profil commun (« fc3 ») : sa première variante.
  const choix = choixAppareil();
  select.value = choix;
  if (select.selectedIndex < 0 && !choix.includes(':')) {
    const premiere = [...select.options].find((o) => o.value.startsWith(choix + ':'));
    if (premiere) select.value = premiere.value;
  }
  if (select.selectedIndex < 0) select.value = 'auto';
}

// Appelée à chaque état (750 ms) : n'écrit que ce qui change. Le moindre
// texte réécrit, même identique, fait redessiner la liste ouverte par Chrome
// sur Android : elle sautait et clignotait sous le doigt.
function majMenuAppareil(detecte, ailleurs) {
  const select = $('#appareil');
  const ecrire = (opt, texte) => { if (opt.textContent !== texte) opt.textContent = texte; };
  ecrire(select.options[0], `Auto · ${detecte}`);
  for (const opt of select.options) {
    if (!opt.dataset.libelle) continue;
    ecrire(opt, opt.selected && ailleurs
      ? tr('{appareil} — DCS : {pilote}', { appareil: opt.dataset.libelle, pilote: ailleurs })
      : opt.dataset.libelle);
  }
  const titre = select.selectedOptions.length ? select.selectedOptions[0].textContent : '';
  if (select.title !== titre) select.title = titre;
}

$('#appareil').addEventListener('change', (e) => {
  toutRelacher();                 // les boutons sous le doigt vont changer
  retenirAppareil(e.target.value);
  chargerProfil();
  if (enKneeboard) chargerCarnets();
  rafraichirEtat();
});

// --------------------------------------------------------------- kneeboard

// En tête, le kneeboard de DCS lui-même, capturé en direct : les pages que
// DCS fabrique (carte, points, fréquences) n'existent nulle part en fichier.
// Ses flèches tournent les pages DANS DCS, comme les touches [ et ].
// Puis les fichiers, lus tels quels, nets à toute taille : « Kneeboard de
// l'avion » (mission, module, pages perso), le bloc-notes de la tablette,
// les pages renvoyées dans DCS, les cartes, les autres missions.
const KNEEBOARD_DCS = { id: 'dcs', titre: tr('Kneeboard DCS (en direct)'), direct: true };

// D'où vient une page (kneeboard.py), dit sous sa vignette.
const PROVENANCES = {
  mission: tr('Mission'), module: tr('Module'), 'dcs-appareil': tr('DCS'), dcs: tr('DCS'),
  'perso-appareil': tr('Tes pages'), perso: tr('Tes pages'), carte: tr('Carte'),
  bloc: tr('Bloc-notes'), envoyees: tr('Envoyée à DCS'),
};
const PERIODE_CARNETS_MS = 15000;   // nouvelle mission, page déposée : relu à ce rythme

let carnets = [];
let carnet = null;
let page = 0;
let appareilEtat = null;            // l'appareil que l'état annonce (/api/etat)
let signatureCarnets = '';
let rangement = null;               // où mettre ses pages (/api/kneeboard/rangement)
let malNommesSignales = '';

// `impose` : carnet choisi par la page elle-même (bascule à l'ouverture dans
// DCS, page ajoutée au bloc-notes), qui ne remplace pas forcément celui que
// l'on a choisi à la main ; `rang` : la page à y ouvrir. `garder` : relecture
// de fond, la page affichée reste si elle existe toujours.
async function chargerCarnets({ impose = null, rang = 0, memoriser = false, garder = false } = {}) {
  let fichiers = [];
  try {
    fichiers = await (await fetch('/api/kneeboard', { cache: 'no-store' })).json();
  } catch { fichiers = []; }
  appliquerCarnets(fichiers, { impose, rang, memoriser, garder });
  chargerRangement();
}

function signature(fichiers) {
  return JSON.stringify(fichiers.map((c) => [c.id, c.pages, (c.details || []).map((d) => d.nom)]));
}

function nomDePage(c, rang) {
  if (!c || !c.details || !c.details[rang]) return '';
  return c.details[rang].nom;
}

function rangParNom(c, nom, rang) {
  if (nom && c.details) {
    const i = c.details.findIndex((d) => d.nom === nom);
    if (i >= 0) return i;
  }
  return Math.max(0, Math.min(rang, c.pages - 1));
}

function appliquerCarnets(fichiers, { impose, rang, memoriser, garder }) {
  const avant = garder && carnet ? { id: carnet.id, nom: nomDePage(carnet, page), page } : null;
  signatureCarnets = signature(fichiers);
  const favoris = carnetFavoris(fichiers);
  carnets = [KNEEBOARD_DCS, ...(favoris ? [favoris] : []), ...fichiers];
  const select = $('#kb-carnet');
  select.textContent = '';
  for (const c of carnets) {
    const opt = element('option', '', c.direct ? c.titre : `${c.titre} (${c.pages})`);
    opt.value = c.id;
    select.append(opt);
  }
  if (avant) {
    const meme = carnets.find((c) => c.id === avant.id);
    carnet = meme || carnets.find((c) => c.id === 'avion') || carnets[0];
    const nouveau = meme ? rangParNom(carnet, avant.nom, avant.page) : 0;
    select.value = carnet.id;
    // Même page, même fichier : rien ne bouge sous le doigt (zoom, traits).
    if (meme && nouveau === avant.page && nomDePage(carnet, nouveau) === avant.nom) {
      majNumero();
      return;
    }
    page = nouveau;
    afficherPage(false);
    return;
  }
  const voulu = impose || lire('carnet', '');
  carnet = carnets.find((c) => c.id === voulu) || carnets.find((c) => c.id === 'avion') || carnets[0];
  if (impose && carnet.id === impose) page = rang;
  else if (carnet.id === voulu) page = rangParNom(carnet, lire('page.nom', ''), Number(lire('page', '0')) || 0);
  else page = 0;
  select.value = carnet.id;
  afficherPage(memoriser || !impose);
}

async function chargerRangement() {
  try {
    rangement = await (await fetch('/api/kneeboard/rangement', { cache: 'no-store' })).json();
  } catch { rangement = null; }
  if (!rangement) return;
  $('#kb-vide-dossier').textContent = rangement.dossier;
  // Un dossier qui ressemble à l'appareil sans porter son nom : dit une fois
  // par appareil et par visite, DCS ne le lit pas.
  const cle = `${rangement.appareil}|${rangement.mal_nommes.join('|')}`;
  if (rangement.mal_nommes.length && cle !== malNommesSignales && enKneeboard) {
    malNommesSignales = cle;
    avis(texteMalNommes());
  }
}

function texteMalNommes() {
  return tr('DCS ne lit pas Kneeboard\\{dossiers} pour {appareil} : renomme-le {nom}.', {
    dossiers: rangement.mal_nommes.join(', Kneeboard\\'), appareil: rangement.appareil,
    nom: rangement.appareil });
}

// Nouvelle mission chargée, page déposée dans le dossier, envoyée dans DCS :
// relu en fond, la page affichée reste.
async function rafraichirCarnets() {
  if (!enKneeboard || document.hidden || !$('#kb-sommaire').hidden || geste) return;
  let fichiers;
  try {
    fichiers = await (await fetch('/api/kneeboard', { cache: 'no-store' })).json();
  } catch { return; }
  if (signature(fichiers) !== signatureCarnets) appliquerCarnets(fichiers, { garder: true });
}

function choisirCarnet(id, memoriser) {
  carnet = carnets.find((c) => c.id === id) || carnet;
  page = 0;
  $('#kb-carnet').value = carnet.id;
  afficherPage(memoriser);
}

function majNumero() {
  const num = $('#kb-num');
  if (carnet.direct) {
    num.textContent = 'DCS';
    num.disabled = true;
    return;
  }
  num.disabled = carnet.pages === 0;
  num.textContent = carnet.pages ? `${page + 1} / ${carnet.pages}` : '';
  const d = carnet.details && carnet.details[page];
  num.title = d ? d.titre : '';
}

function afficherPage(memoriser = true) {
  const vueEl = $('#kb-vue');
  const direct = carnet.direct === true;
  vueEl.classList.toggle('direct', direct);
  accorderKneeboardDcs();
  if (memoriser) retenir('carnet', carnet.id);
  enregistrerTraits();               // celles de la page qu'on quitte
  remettreVue(false);
  const vide = !direct && carnet.pages === 0;
  $('#kb-feuille').hidden = direct || vide;
  $('#kb-vide').hidden = !vide;
  majNumero();
  majBoutonsKb();
  if (direct) {
    const tournable = !profil || profil.kneeboard;
    $('#kb-prec').disabled = $('#kb-suiv').disabled = !tournable;
    chargerTraits(null);
    return;
  }
  if (vide) {
    $('#kb-prec').disabled = $('#kb-suiv').disabled = true;
    chargerTraits(null);
    return;
  }
  page = Math.max(0, Math.min(page, carnet.pages - 1));
  chargerFeuille(adressePage(carnet, page), imagePage(carnet, page));
  $('#kb-prec').disabled = page === 0;
  $('#kb-suiv').disabled = page === carnet.pages - 1;
  majNumero();
  if (page + 1 < carnet.pages) new Image().src = imagePage(carnet, page + 1);
  if (memoriser) {
    retenir('page', page);
    retenir('page.nom', nomDePage(carnet, page));
  }
  majFavori();
}

// Ce que la barre propose selon le carnet : on n'annote ni ne tourne le
// kneeboard en direct (son instantané, si), on ajoute des pages au seul
// bloc-notes, et une page déjà renvoyée dans DCS ne s'y renvoie pas.
function majBoutonsKb() {
  const direct = carnet.direct === true;
  const avecPage = !direct && carnet.pages > 0;
  $('#kb-annoter').hidden = !avecPage || carnet.id === 'envoyees';
  $('#kb-tourner').hidden = !avecPage;
  $('#kb-instantane').hidden = !direct;
  $('#kb-ajouter').hidden = carnet.id !== 'bloc';
  if (!avecPage) $('#kb-favori').hidden = true;
  if (encre.actif && $('#kb-annoter').hidden) quitterEncre();
}

// --------------------------------------------------------------- favoris
// Une page marquée ★ se retrouve dans le carnet « Favoris », juste après le
// kneeboard de DCS, d'où qu'elle vienne (avion, carte, mission). Demande d'un
// pilote, 10/11/2026. Retenus sur chaque tablette (mémoire du navigateur) :
// le carnet et le NOM de la page (son rang décalait tous les favoris dès
// qu'une page s'ajoutait au dossier), et son titre pour s'y retrouver. Les
// favoris d'avant la 2.1, au rang, restent lus.

function lireFavoris() {
  try {
    const liste = JSON.parse(lire('kneeboard.favoris', '[]'));
    return Array.isArray(liste)
      ? liste.filter((f) => f && f.carnet && (typeof f.nom === 'string' || Number.isInteger(f.rang)))
      : [];
  } catch { return []; }
}

// Un favori retrouvé dans les carnets du moment ; absent (autre mission,
// fichier retiré), il est gardé mais pas montré.
function resoudreFavori(f, fichiers) {
  const c = fichiers.find((x) => x.id === f.carnet);
  if (!c) return null;
  let rang = -1;
  if (typeof f.nom === 'string' && c.details) rang = c.details.findIndex((d) => d.nom === f.nom);
  else if (Number.isInteger(f.rang) && f.rang < c.pages) rang = f.rang;
  if (rang < 0) return null;
  const d = (c.details && c.details[rang]) || {};
  return { carnet: c.id, url: c.url, rang, nom: d.nom || '', titre: d.titre || f.titre || '',
    source: d.source || '', ancien: typeof f.nom !== 'string' };
}

function carnetFavoris(fichiers) {
  const favoris = lireFavoris().map((f) => resoudreFavori(f, fichiers)).filter(Boolean);
  if (!favoris.length) return null;
  return { id: 'favoris', titre: tr('★ Favoris'), pages: favoris.length, favoris,
    details: favoris.map((f) => ({ nom: `${f.carnet}|${f.nom}`, titre: f.titre, source: f.source })) };
}

function adressePage(c, rang) {
  if (c.favoris) {
    const f = c.favoris[rang];
    return `${f.url}/${f.rang}`;
  }
  return `${c.url}/${rang}`;
}

// L'image d'une page : son adresse, plus son nom. Une page retirée du
// bloc-notes décale les suivantes, et la même adresse désignerait une autre
// image que le navigateur croirait déjà avoir.
function imagePage(c, rang, vignette = false) {
  return `${adressePage(c, rang)}?${vignette ? 'vignette=1&' : ''}v=${encodeURIComponent(nomDePage(c, rang))}`;
}

// La page affichée, telle qu'un favori la désigne.
function pageAffichee() {
  if (!carnet || carnet.direct || !carnet.pages) return null;
  if (carnet.favoris) return carnet.favoris[page];
  const d = (carnet.details && carnet.details[page]) || {};
  return { carnet: carnet.id, rang: page, nom: d.nom || '', titre: `${carnet.titre} · ${d.titre || page + 1}` };
}

function memeFavori(f, p) {
  return f.carnet === p.carnet && (typeof f.nom === 'string' ? f.nom === p.nom : f.rang === p.rang);
}

function majFavori() {
  const b = $('#kb-favori');
  const p = pageAffichee();
  b.hidden = !p;
  if (!p) return;
  const marque = lireFavoris().some((f) => memeFavori(f, p));
  b.textContent = marque ? '★' : '☆';
  b.classList.toggle('actif', marque);
}

function basculerFavori() {
  const p = pageAffichee();
  if (!p) return;
  const favoris = lireFavoris();
  const i = favoris.findIndex((f) => memeFavori(f, p));
  if (i >= 0) favoris.splice(i, 1);
  else favoris.push({ carnet: p.carnet, nom: p.nom, titre: p.titre });
  retenir('kneeboard.favoris', JSON.stringify(favoris));
  // Le carnet des favoris change : la liste est refaite, la page reste.
  const ici = carnet.id;
  if (ici === 'favoris') page = Math.min(page, Math.max(0, favoris.length - 1));
  retenir('carnet', favoris.length || ici !== 'favoris' ? ici : 'avion');
  retenir('page', page);
  retenir('page.nom', nomDePage(carnet, page));
  chargerCarnets();
}

// --------------------------------------------------------------- la feuille
// La page se manipule comme une feuille : pincer pour zoomer (×6 au plus),
// glisser pour s'y déplacer une fois zoomée, double appui au milieu pour
// zoomer là où l'on touche (n'importe où, zoomée, pour revenir à la page
// entière), molette ou pincement du pavé tactile sur un PC. Tournée par
// quart de tour (planches d'approche en paysage), retenue pour chaque page.
// Page entière, le balayage et les tiers gauche / droit tournent la page
// comme avant ; zoomée, le doigt la déplace. Le kneeboard de DCS en direct se
// zoome de même, sans rotation.

const ZOOM_MAX = 6;
const ZOOM_DOUBLE_APPUI = 2.5;
const MARGE_FEUILLE = 8;            // = --marge
const vue = { s: 1, tx: 0, ty: 0, rot: 0 };
const feuille = { w: 0, h: 0, nw: 0, nh: 0, cle: '' };

function borne(x, min, max) { return Math.min(max, Math.max(min, x)); }

function rectVue() { return $('#kb-vue').getBoundingClientRect(); }

function chargerFeuille(adresse, image) {
  const img = $('#kb-image');
  feuille.cle = cleVue();
  vue.rot = lireRotation(feuille.cle);
  const pret = () => {
    feuille.nw = img.naturalWidth || 1;
    feuille.nh = img.naturalHeight || 1;
    ajusterFeuille();
  };
  img.onload = pret;
  if (img.getAttribute('src') === image && img.complete && img.naturalWidth) pret();
  else img.src = image;
  chargerTraits(adresse);
}

// Rotation retenue par page, d'où qu'on l'ouvre (favori ou carnet).
function cleVue() {
  const p = pageAffichee();
  return p ? `${p.carnet}|${p.nom || p.rang}` : '';
}

function lireRotation(cle) {
  try {
    const r = JSON.parse(lire('kneeboard.rotations', '{}'))[cle];
    return [0, 90, 180, 270].includes(r) ? r : 0;
  } catch { return 0; }
}

function retenirRotation(cle, rot) {
  let toutes = {};
  try { toutes = JSON.parse(lire('kneeboard.rotations', '{}')) || {}; } catch { toutes = {}; }
  delete toutes[cle];
  if (rot) toutes[cle] = rot;
  const cles = Object.keys(toutes);
  for (const vieille of cles.slice(0, Math.max(0, cles.length - 300))) delete toutes[vieille];
  retenir('kneeboard.rotations', JSON.stringify(toutes));
}

function tournerQuart() {
  if (!carnet || carnet.direct || !feuille.nw) return;
  vue.rot = (vue.rot + 90) % 360;
  retenirRotation(feuille.cle, vue.rot);
  remettreVue(false);
  ajusterFeuille();
}

// La feuille à la plus grande taille qui tienne, tournée comprise.
function ajusterFeuille() {
  if (!feuille.nw || $('#kb-feuille').hidden) return;
  const r = rectVue();
  const lv = Math.max(40, r.width - 2 * MARGE_FEUILLE);
  const hv = Math.max(40, r.height - 2 * MARGE_FEUILLE);
  const a = feuille.nw / feuille.nh;
  const couchee = vue.rot % 180 !== 0;
  feuille.w = couchee ? Math.min(hv, lv * a) : Math.min(lv, hv * a);
  feuille.h = feuille.w / a;
  const f = $('#kb-feuille');
  f.style.width = `${feuille.w}px`;
  f.style.height = `${feuille.h}px`;
  dimensionnerTraits();
  borner();
  appliquerVue();
}

// Zoomée, la page ne peut pas sortir de la vue : ses bords s'arrêtent aux
// bords de la vue.
function borner() {
  const r = rectVue();
  const direct = carnet && carnet.direct;
  const [lp, hp] = direct ? [r.width, r.height]
    : (vue.rot % 180 ? [feuille.h, feuille.w] : [feuille.w, feuille.h]);
  const mx = Math.max(0, (vue.s * lp - (r.width - 2 * MARGE_FEUILLE)) / 2);
  const my = Math.max(0, (vue.s * hp - (r.height - 2 * MARGE_FEUILLE)) / 2);
  vue.tx = borne(vue.tx, -mx, mx);
  vue.ty = borne(vue.ty, -my, my);
}

function appliquerVue() {
  const r = rectVue();
  if (carnet && carnet.direct) {
    $('#kb-direct').style.transform = vue.s > 1
      ? `translate(${vue.tx}px, ${vue.ty}px) scale(${vue.s})` : '';
  } else {
    $('#kb-feuille').style.transform = `translate(${r.width / 2 + vue.tx}px, ${r.height / 2 + vue.ty}px) `
      + `rotate(${vue.rot}deg) scale(${vue.s}) translate(${-feuille.w / 2}px, ${-feuille.h / 2}px)`;
  }
  const b = $('#kb-ajuster');
  b.hidden = vue.s < 1.02;
  b.textContent = `${Math.round(vue.s * 100)} %`;
  planifierNettete();
}

function remettreVue(anime) {
  vue.s = 1;
  vue.tx = 0;
  vue.ty = 0;
  if (anime) animerVue();
  appliquerVue();
}

// Le double appui glisse jusqu'au zoom voulu au lieu d'y sauter.
function animerVue() {
  for (const el of [$('#kb-feuille'), $('#kb-direct')]) {
    el.classList.add('anime');
    setTimeout(() => el.classList.remove('anime'), 220);
  }
}

// Zoom autour d'un point de la vue (x, y), qui reste sous le doigt.
function zoomerAutour(x, y, s) {
  const r = rectVue();
  s = borne(s, 1, ZOOM_MAX);
  const k = s / vue.s;
  vue.tx = x - r.width / 2 - k * (x - r.width / 2 - vue.tx);
  vue.ty = y - r.height / 2 - k * (y - r.height / 2 - vue.ty);
  vue.s = s;
  if (s === 1) { vue.tx = 0; vue.ty = 0; }
  borner();
  appliquerVue();
}

// Un point de l'écran, en coordonnées de la page (0..1), zoom et rotation
// défaits : le trait suit la page, quelle que soit la façon de la regarder.
function versPage(clientX, clientY) {
  const r = rectVue();
  const qx = clientX - r.left - r.width / 2 - vue.tx;
  const qy = clientY - r.top - r.height / 2 - vue.ty;
  const a = (-vue.rot * Math.PI) / 180;
  const x = qx * Math.cos(a) - qy * Math.sin(a);
  const y = qx * Math.sin(a) + qy * Math.cos(a);
  return [(x / vue.s + feuille.w / 2) / feuille.w, (y / vue.s + feuille.h / 2) / feuille.h];
}

// --------------------------------------------------------------- annotations
// Demande d'un pilote, 10/11/2026 : « des planchettes éditables depuis
// l'application tout en étant en jeu ». ✎ passe la page en annotation :
// stylo, surligneur, gomme (le trait entier), trois épaisseurs, six
// couleurs. Un doigt écrit, deux doigts zooment et déplacent ; au stylet
// (Apple Pencil…), le doigt ne fait plus que déplacer, la paume posée
// n'écrit pas. Les traits sont gardés sur le PC (annotations.py), en
// coordonnées de page : justes à tout zoom, sur toute tablette.

const OPACITE_SURLIGNEUR = 0.35;    // la même que le PC (annotations.py)
const EPAISSEURS = { fin: 0.003, moyen: 0.006, epais: 0.012 };       // en largeur de page
const EPAISSEURS_SURLIGNEUR = { fin: 0.016, moyen: 0.03, epais: 0.05 };
const ANNULATIONS_MAX = 100;
const RAYON_GOMME_PX = 14;

const encre = {
  actif: false, outil: 'stylo', couleur: lire('encre.couleur', '#d62828'),
  epaisseur: lire('encre.epaisseur', 'moyen'), traits: [], adresse: null,
  annuler: [], retablir: [], sale: false, jeton: 0, qualite: 1,
};
let sauvegardePrevue = null;
let stylet = false;                 // un stylet vu : le doigt ne dessine plus

function annotable() {
  return carnet && !carnet.direct && carnet.pages > 0 && carnet.id !== 'envoyees';
}

function entrerEncre() {
  if (!annotable()) return;
  encre.actif = true;
  $('#kb-encre').hidden = false;
  $('#kb-annoter').classList.add('actif');
  $('#kb-vue').classList.add('encre');
  majBoutonsEncre();
  if (lire('encre.aide', '') !== '1') {
    retenir('encre.aide', '1');
    avis(tr('Un doigt écrit, deux doigts zooment et déplacent la page. Au stylet, le doigt ne fait que déplacer.'));
  }
  // La barre d'outils prend de la hauteur : la feuille se réajuste.
  requestAnimationFrame(ajusterFeuille);
}

function quitterEncre() {
  encre.actif = false;
  $('#kb-encre').hidden = true;
  $('#kb-annoter').classList.remove('actif');
  $('#kb-vue').classList.remove('encre');
  enregistrerTraits();
  requestAnimationFrame(ajusterFeuille);
}

function majBoutonsEncre() {
  for (const b of document.querySelectorAll('#kb-outils button')) {
    b.classList.toggle('actif', b.dataset.outil === encre.outil);
  }
  for (const b of document.querySelectorAll('#kb-couleurs button')) {
    b.classList.toggle('actif', b.dataset.couleur === encre.couleur);
  }
  for (const b of document.querySelectorAll('#kb-epaisseurs button')) {
    b.classList.toggle('actif', b.dataset.epaisseur === encre.epaisseur);
  }
  $('#kb-annuler').disabled = !encre.annuler.length;
  $('#kb-retablir').disabled = !encre.retablir.length;
  $('#kb-effacer').disabled = !encre.traits.length;
}

function epaisseurActuelle() {
  const table = encre.outil === 'surligneur' ? EPAISSEURS_SURLIGNEUR : EPAISSEURS;
  return table[encre.epaisseur] || table.moyen;
}

async function chargerTraits(adresse) {
  const jeton = ++encre.jeton;
  encre.adresse = adresse;
  encre.traits = [];
  encre.annuler = [];
  encre.retablir = [];
  encre.sale = false;
  redessinerTraits();
  majBoutonsEncre();
  if (!adresse) return;
  try {
    const r = await fetch(`${adresse}/annotations`, { cache: 'no-store' });
    if (!r.ok) return;
    const d = await r.json();
    if (jeton !== encre.jeton || !Array.isArray(d.traits)) return;
    // Déjà écrit pendant le chargement : rien ne se perd.
    encre.traits = d.traits.concat(encre.traits);
    redessinerTraits();
    majBoutonsEncre();
  } catch { /* pas d'annotations lues : la page nue */ }
}

function planifierSauvegarde() {
  encre.sale = true;
  clearTimeout(sauvegardePrevue);
  sauvegardePrevue = setTimeout(enregistrerTraits, 600);
  majBoutonsEncre();
}

// Les traits de la page partent en entier, quelques instants après le
// dernier : toute tablette les retrouve, la dernière à écrire a raison.
async function enregistrerTraits() {
  clearTimeout(sauvegardePrevue);
  sauvegardePrevue = null;
  if (!encre.sale || !encre.adresse) return true;
  const adresse = encre.adresse;
  const traits = encre.traits;
  encre.sale = false;
  try {
    const r = await fetch(`${adresse}/annotations`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ traits }),
    });
    if (r.ok) return true;
    let raison = '';
    try { raison = (await r.json()).detail || ''; } catch { /* sans détail */ }
    avis(tr('Annotations non enregistrées : {raison}', { raison: raison || r.status }));
  } catch {
    avis(tr('Annotations non enregistrées : serveur injoignable'));
  }
  if (adresse === encre.adresse) encre.sale = true;
  return false;
}

// Les toiles des traits à la définition de l'écran, zoom compris (×4 au
// plus) : un trait reste net quand on zoome dessus. Refaites une fois le
// geste fini, pas à chaque image.
function definitionTraits() {
  const dpr = window.devicePixelRatio || 1;
  const k = dpr * borne(vue.s, 1, 4);
  return Math.min(k, 4096 / Math.max(1, feuille.w, feuille.h));
}

function dimensionnerTraits() {
  const k = definitionTraits();
  encre.qualite = k;
  for (const t of [$('#kb-traits'), $('#kb-cours')]) {
    const l = Math.max(1, Math.round(feuille.w * k));
    const h = Math.max(1, Math.round(feuille.h * k));
    if (t.width !== l || t.height !== h) {
      t.width = l;
      t.height = h;
    }
  }
  redessinerTraits();
}

let nettetePrevue = null;
function planifierNettete() {
  clearTimeout(nettetePrevue);
  nettetePrevue = setTimeout(() => {
    if (Math.abs(definitionTraits() / encre.qualite - 1) > 0.15) dimensionnerTraits();
  }, 180);
}

function tracer(ctx, trait) {
  const l = ctx.canvas.width;
  const h = ctx.canvas.height;
  const pts = trait.points;
  ctx.save();
  ctx.globalAlpha = trait.outil === 'surligneur' ? OPACITE_SURLIGNEUR : 1;
  ctx.strokeStyle = trait.couleur;
  ctx.fillStyle = trait.couleur;
  ctx.lineWidth = Math.max(1, trait.epaisseur * l);
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.beginPath();
  if (pts.length === 1) {
    ctx.arc(pts[0][0] * l, pts[0][1] * h, ctx.lineWidth / 2, 0, 2 * Math.PI);
    ctx.fill();
  } else {
    // Courbe passant par le milieu de chaque segment : un trait lissé.
    ctx.moveTo(pts[0][0] * l, pts[0][1] * h);
    for (let i = 1; i < pts.length - 1; i += 1) {
      const mx = ((pts[i][0] + pts[i + 1][0]) / 2) * l;
      const my = ((pts[i][1] + pts[i + 1][1]) / 2) * h;
      ctx.quadraticCurveTo(pts[i][0] * l, pts[i][1] * h, mx, my);
    }
    const fin = pts[pts.length - 1];
    ctx.lineTo(fin[0] * l, fin[1] * h);
    ctx.stroke();
  }
  ctx.restore();
}

function redessinerTraits() {
  const t = $('#kb-traits');
  const ctx = t.getContext('2d');
  ctx.clearRect(0, 0, t.width, t.height);
  for (const trait of encre.traits) tracer(ctx, trait);
}

// Le trait en cours sur sa propre toile, redessiné en entier à chaque image :
// le surligneur ne fonce pas là où il repasse.
let coursPrevu = false;
function dessinerCours() {
  if (coursPrevu) return;
  coursPrevu = true;
  requestAnimationFrame(() => {
    coursPrevu = false;
    const t = $('#kb-cours');
    const ctx = t.getContext('2d');
    ctx.clearRect(0, 0, t.width, t.height);
    if (geste && geste.type === 'tracer' && geste.trait) tracer(ctx, geste.trait);
  });
}

function effacerCours() {
  const t = $('#kb-cours');
  t.getContext('2d').clearRect(0, 0, t.width, t.height);
}

function memoriserPourAnnuler() {
  encre.annuler.push(encre.traits.slice());
  if (encre.annuler.length > ANNULATIONS_MAX) encre.annuler.shift();
  encre.retablir = [];
}

function annulerTrait() {
  if (!encre.annuler.length) return;
  encre.retablir.push(encre.traits);
  encre.traits = encre.annuler.pop();
  redessinerTraits();
  planifierSauvegarde();
}

function retablirTrait() {
  if (!encre.retablir.length) return;
  encre.annuler.push(encre.traits);
  encre.traits = encre.retablir.pop();
  redessinerTraits();
  planifierSauvegarde();
}

function effacerPage() {
  if (!encre.traits.length) return;
  memoriserPourAnnuler();
  encre.traits = [];
  redessinerTraits();
  planifierSauvegarde();
}

const r4 = (x) => Math.round(x * 10000) / 10000;

function commencerTrait(e) {
  const [u, v] = versPage(e.clientX, e.clientY);
  if (encre.outil === 'gomme') {
    geste = { type: 'tracer', id: e.pointerId, gomme: true, memorise: false };
    gommer(u, v);
    return;
  }
  geste = { type: 'tracer', id: e.pointerId, debut: performance.now(),
    trait: { outil: encre.outil, couleur: encre.couleur, epaisseur: epaisseurActuelle(),
      points: [[r4(u), r4(v)]] } };
  dessinerCours();
}

function prolongerTrait(e) {
  const evenements = (e.getCoalescedEvents && e.getCoalescedEvents()) || [];
  for (const ev of evenements.length ? evenements : [e]) {
    const [u, v] = versPage(ev.clientX, ev.clientY);
    if (geste.gomme) { gommer(u, v); continue; }
    const pts = geste.trait.points;
    const d = pts[pts.length - 1];
    // Moins d'un pixel et demi à l'écran : le point n'apporte rien.
    if (Math.hypot((u - d[0]) * feuille.w * vue.s, (v - d[1]) * feuille.h * vue.s) < 1.5) continue;
    if (pts.length < 4000) pts.push([r4(u), r4(v)]);
  }
  if (!geste.gomme) dessinerCours();
}

function finirTrait(annule) {
  const g = geste;
  geste = null;
  effacerCours();
  if (annule || g.gomme) return;
  memoriserPourAnnuler();
  encre.traits.push(g.trait);
  tracer($('#kb-traits').getContext('2d'), g.trait);
  planifierSauvegarde();
}

// Distance d'un point à un segment, en pixels de la feuille.
function distanceSegment(px, py, a, b) {
  const ax = a[0] * feuille.w; const ay = a[1] * feuille.h;
  const bx = b[0] * feuille.w; const by = b[1] * feuille.h;
  const dx = bx - ax; const dy = by - ay;
  const l2 = dx * dx + dy * dy;
  const t = l2 ? borne(((px - ax) * dx + (py - ay) * dy) / l2, 0, 1) : 0;
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

// La gomme retire les traits entiers qu'elle touche.
function gommer(u, v) {
  const px = u * feuille.w;
  const py = v * feuille.h;
  const rayon = RAYON_GOMME_PX / vue.s;
  const touches = (trait) => {
    const marge = rayon + (trait.epaisseur * feuille.w) / 2;
    const pts = trait.points;
    if (pts.length === 1) return distanceSegment(px, py, pts[0], pts[0]) <= marge;
    for (let i = 1; i < pts.length; i += 1) {
      if (distanceSegment(px, py, pts[i - 1], pts[i]) <= marge) return true;
    }
    return false;
  };
  const restants = encre.traits.filter((t) => !touches(t));
  if (restants.length === encre.traits.length) return;
  if (!geste.memorise) { memoriserPourAnnuler(); geste.memorise = true; }
  encre.traits = restants;
  redessinerTraits();
  planifierSauvegarde();
}

// --------------------------------------------------------------- gestes
// Un seul jeu d'écouteurs pour tout : écrire, gommer, pincer, déplacer,
// balayer, toucher. Les doigts posés sont suivis un par un.

const pointeurs = new Map();        // pointerId → { x, y, type }
let geste = null;
let dernierAppui = null;            // pour reconnaître le double appui

// Les doigts (et la souris) posés : un stylet ne pince pas.
function doigts() {
  return [...pointeurs.entries()].filter(([, p]) => p.type !== 'pen');
}

function commencerPincement(deux) {
  if (geste && geste.type === 'tracer') finirTrait(true);
  const [a, b] = deux.map(([, p]) => p);
  const r = rectVue();
  geste = { type: 'pincer', ids: deux.map(([id]) => id), d0: Math.hypot(a.x - b.x, a.y - b.y) || 1,
    m0: [(a.x + b.x) / 2 - r.left, (a.y + b.y) / 2 - r.top], s0: vue.s, tx0: vue.tx, ty0: vue.ty };
}

function suivrePincement() {
  const [a, b] = geste.ids.map((id) => pointeurs.get(id));
  if (!a || !b) return;
  const r = rectVue();
  const m = [(a.x + b.x) / 2 - r.left, (a.y + b.y) / 2 - r.top];
  const s = borne((geste.s0 * Math.hypot(a.x - b.x, a.y - b.y)) / geste.d0, 1, ZOOM_MAX);
  const k = s / geste.s0;
  vue.s = s;
  vue.tx = m[0] - r.width / 2 - k * (geste.m0[0] - r.width / 2 - geste.tx0);
  vue.ty = m[1] - r.height / 2 - k * (geste.m0[1] - r.height / 2 - geste.ty0);
  borner();
  appliquerVue();
}

function appuiSimple(e) {
  const r = rectVue();
  const x = e.clientX - r.left;
  const y = e.clientY - r.top;
  const maintenant = performance.now();
  const double = dernierAppui && maintenant - dernierAppui.t < 320
    && Math.hypot(e.clientX - dernierAppui.x, e.clientY - dernierAppui.y) < 40;
  dernierAppui = double ? null : { t: maintenant, x: e.clientX, y: e.clientY };
  if (vue.s > 1.02) {
    if (double) remettreVue(true);
    return;
  }
  // En annotation (doigt qui ne dessine pas, au stylet) : pas de page
  // tournée par mégarde, seulement le zoom.
  if (encre.actif) {
    if (double) {
      animerVue();
      zoomerAutour(x, y, ZOOM_DOUBLE_APPUI);
    }
    return;
  }
  if (x < r.width / 3) tourner(-1);
  else if (x > (2 * r.width) / 3) tourner(1);
  else if (double) {
    animerVue();
    zoomerAutour(x, y, ZOOM_DOUBLE_APPUI);
  }
}

function brancherGestesKneeboard() {
  const vueEl = $('#kb-vue');
  vueEl.addEventListener('pointerdown', (e) => {
    if (e.target.closest('button')) return;
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    if (e.pointerType === 'pen') stylet = true;
    try { vueEl.setPointerCapture(e.pointerId); } catch { /* déjà relâché */ }
    pointeurs.set(e.pointerId, { x: e.clientX, y: e.clientY, type: e.pointerType });
    // Le stylet écrit toujours, paume posée ou pas.
    if (e.pointerType === 'pen' && encre.actif && annotable()) {
      if (geste && geste.type === 'tracer') finirTrait(false);
      commencerTrait(e);
      return;
    }
    // Le stylet écrit : la paume qui se pose ne fait rien.
    if (geste && geste.type === 'tracer' && (pointeurs.get(geste.id) || {}).type === 'pen') return;
    const poses = doigts();
    if (poses.length === 2) { commencerPincement(poses); return; }
    if (poses.length > 2) return;
    // Un doigt n'écrit que tant qu'aucun stylet n'a été vu.
    const ecrit = encre.actif && annotable() && (e.pointerType !== 'touch' || !stylet);
    if (ecrit) { commencerTrait(e); return; }
    geste = { type: 'un', id: e.pointerId, x0: e.clientX, y0: e.clientY, tx0: vue.tx, ty0: vue.ty };
  });
  vueEl.addEventListener('pointermove', (e) => {
    const p = pointeurs.get(e.pointerId);
    if (!p) return;
    p.x = e.clientX;
    p.y = e.clientY;
    if (!geste) return;
    if (geste.type === 'pincer') suivrePincement();
    else if (geste.type === 'tracer' && geste.id === e.pointerId) prolongerTrait(e);
    else if (geste.type === 'un' && geste.id === e.pointerId && vue.s > 1.02) {
      vue.tx = geste.tx0 + e.clientX - geste.x0;
      vue.ty = geste.ty0 + e.clientY - geste.y0;
      borner();
      appliquerVue();
    }
  });
  const relacher = (e, annule) => {
    if (!pointeurs.has(e.pointerId)) return;
    pointeurs.delete(e.pointerId);
    if (!geste) return;
    if (geste.type === 'pincer') {
      // Un doigt levé : l'autre ne fait plus rien jusqu'à ce qu'il se lève.
      if (geste.ids.includes(e.pointerId)) geste = doigts().length ? { type: 'fini' } : null;
      return;
    }
    if (geste.type === 'fini') {
      if (!doigts().length) geste = null;
      return;
    }
    if (geste.type === 'tracer') {
      if (geste.id === e.pointerId) finirTrait(annule);
      return;
    }
    if (geste.type !== 'un' || geste.id !== e.pointerId) return;
    const g = geste;
    geste = null;
    if (annule) return;
    const dx = e.clientX - g.x0;
    const dy = e.clientY - g.y0;
    if (vue.s <= 1.02 && !encre.actif && Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy)) {
      tourner(dx < 0 ? 1 : -1);
    } else if (Math.abs(dx) < 10 && Math.abs(dy) < 10) {
      appuiSimple(e);
    }
  };
  vueEl.addEventListener('pointerup', (e) => relacher(e, false));
  vueEl.addEventListener('pointercancel', (e) => relacher(e, true));
  vueEl.addEventListener('wheel', (e) => {
    if (!carnet || (!carnet.direct && !feuille.nw)) return;
    e.preventDefault();
    const r = rectVue();
    zoomerAutour(e.clientX - r.left, e.clientY - r.top,
      vue.s * Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)));
  }, { passive: false });
  vueEl.addEventListener('contextmenu', (e) => e.preventDefault());
}

// --------------------------------------------------------------- sommaire
// Le numéro de page ouvre le carnet en vignettes ; la recherche cherche
// dans tous les carnets à la fois, par titre ou provenance, accents ou pas.

function sansAccents(texte) {
  return texte.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
}

function ouvrirSommaire() {
  if (!carnet || carnet.direct) return;
  enregistrerTraits();
  $('#kb-chercher').value = '';
  $('#kb-sommaire').hidden = false;
  remplirSommaire();
}

function fermerSommaire() {
  $('#kb-sommaire').hidden = true;
  $('#kb-som-liste').textContent = '';
}

function remplirSommaire() {
  const recherche = sansAccents($('#kb-chercher').value.trim());
  const liste = $('#kb-som-liste');
  liste.textContent = '';
  const groupes = recherche ? carnets.filter((c) => !c.direct && c.id !== 'favoris') : [carnet];
  let n = 0;
  for (const c of groupes) {
    const pages = (c.details || []).map((d, i) => ({ d, i })).filter(({ d }) => !recherche
      || sansAccents(`${d.titre} ${PROVENANCES[d.source] || ''}`).includes(recherche));
    if (!pages.length) continue;
    if (recherche) liste.append(element('li', 'kb-som-groupe', c.titre));
    for (const { d, i } of pages) {
      if (n >= 300) break;
      n += 1;
      liste.append(vignetteSommaire(c, i, d));
    }
  }
  if (!n) liste.append(element('li', 'kb-som-rien', tr('Aucune page ne correspond.')));
  $('#kb-som-bloc').hidden = recherche !== '' || carnet.id !== 'bloc';
  const info = $('#kb-som-info');
  info.textContent = '';
  if (rangement) {
    info.append(tr('Tes pages pour cet appareil : '), element('code', '', rangement.dossier));
    if (rangement.mal_nommes.length) info.append(element('span', 'kb-som-alerte', ` ${texteMalNommes()}`));
  }
}

function vignetteSommaire(c, i, d) {
  const li = element('li', `kb-som-page${c === carnet && i === page ? ' actuelle' : ''}`);
  const aller = element('button', 'kb-som-aller');
  const img = element('img');
  img.loading = 'lazy';
  img.alt = '';
  img.draggable = false;
  img.src = imagePage(c, i, true);
  aller.append(img, element('span', 'kb-som-titre', d.titre || String(i + 1)),
    element('span', 'kb-som-source', PROVENANCES[d.source] || ''));
  aller.addEventListener('click', () => {
    fermerSommaire();
    carnet = c;
    page = i;
    $('#kb-carnet').value = c.id;
    afficherPage();
  });
  li.append(aller);
  if (c.id === 'bloc' || c.id === 'envoyees') {
    const retirer = element('button', 'kb-som-retirer', '✕');
    retirer.setAttribute('aria-label', c.id === 'bloc' ? tr('Retirer la page du bloc-notes')
      : tr('Retirer la page de DCS'));
    confirmer(retirer, () => retirerPage(c, i));
    li.append(retirer);
  }
  return li;
}

async function retirerPage(c, i) {
  const url = c.id === 'bloc' ? `/api/bloc-notes/${i}` : `/api/kneeboard/envoyees/${i}`;
  try {
    const r = await fetch(url, { method: 'DELETE' });
    if (!r.ok) throw new Error(String(r.status));
  } catch {
    avis(tr('Page non retirée : serveur injoignable'));
    return;
  }
  if (c === carnet && page >= i) page = Math.max(0, page - (page > i ? 1 : 0));
  await chargerCarnets({ impose: c.id, rang: Math.min(page, Math.max(0, c.pages - 2)), memoriser: true });
  if (!$('#kb-sommaire').hidden) remplirSommaire();
}

// --------------------------------------------------------------- bloc-notes

async function ajouterAuBloc(fond) {
  let reponse;
  try {
    const r = await fetch('/api/bloc-notes', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ fond }),
    });
    reponse = await r.json();
    if (!r.ok) { avis(String(reponse.detail || r.status)); return; }
  } catch {
    avis(tr('Page non ajoutée : serveur injoignable'));
    return;
  }
  fermerSommaire();
  if (fond === 'instantane') avis(tr('Instantané ajouté au bloc-notes : ✎ pour l\'annoter.'));
  await chargerCarnets({ impose: 'bloc', rang: reponse.rang, memoriser: true });
}

// La page et ses traits, envoyées dans le kneeboard de DCS (annotations.py).
async function envoyerDansDcs() {
  if (!annotable()) return;
  await enregistrerTraits();
  const bouton = $('#kb-dcs');
  bouton.disabled = true;
  try {
    const r = await fetch(`${adressePage(carnet, page)}/dcs`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
    });
    const d = await r.json();
    if (!r.ok) { avis(String(d.detail || r.status)); return; }
    avis(tr('Envoyée dans le kneeboard de DCS : visible au prochain chargement de la mission (ou changement de place).'));
    rafraichirCarnets();
  } catch {
    avis(tr('Envoi impossible : serveur injoignable'));
  } finally {
    bouton.disabled = false;
  }
}

// --------------------------------------------------------------- petits outils

let avisPrevu = null;
function avis(texte) {
  const a = $('#kb-avis');
  a.textContent = texte;
  a.hidden = false;
  clearTimeout(avisPrevu);
  avisPrevu = setTimeout(() => { a.hidden = true; }, 5000);
}

// Deux appuis pour ce qui ne se rattrape pas : pas de fenêtre de
// confirmation, qui bloquerait la page en plein vol.
function confirmer(bouton, action) {
  let arme = null;
  const original = bouton.textContent;
  bouton.addEventListener('click', (e) => {
    e.stopPropagation();
    if (arme) {
      clearTimeout(arme);
      arme = null;
      bouton.classList.remove('a-confirmer');
      bouton.textContent = original;
      action();
      return;
    }
    bouton.classList.add('a-confirmer');
    bouton.textContent = tr('Sûr ?');
    arme = setTimeout(() => {
      arme = null;
      bouton.classList.remove('a-confirmer');
      bouton.textContent = original;
    }, 3000);
  });
}

// --------------------------------------------------------------- mode nuit
// Page assombrie aux couleurs inversées : le blanc d'une planche n'éblouit
// plus en vol de nuit. Retenu sur chaque tablette.

function appliquerNuit() {
  const nuit = lire('kneeboard.nuit', '') === '1';
  $('#kb-vue').classList.toggle('nuit', nuit);
  $('#kb-nuit').classList.toggle('actif', nuit);
}

// --------------------------------------------------------------- kneeboard de DCS
// Où va le kneeboard quand on l'ouvre dans DCS (RShift+K, K) : sur le PC,
// par le miroir, comme d'habitude ; ou ici. La page redit ce choix au
// serveur à chaque demande d'état ; muette plus de 10 s, il revient au PC.
// Sur la tablette, l'ouvrir dans DCS amène la page sur le kneeboard en
// direct ; le refermer la ramène là où elle était.

let kneeboardSur = lire('kneeboard.sur', 'pc') === 'tablette' ? 'tablette' : 'pc';
let ouvertDansDcs = false;
let avantOuverture = null;      // { enKneeboard, carnet } quand DCS l'a ouvert
let afficheParLaTablette = false;

// Sur la tablette, regarder le kneeboard de DCS en direct suffit à l'ouvrir
// dans DCS (DCS ne le dessine qu'ouvert) ; passer à autre chose le referme.
// Rien ne s'affiche sur le PC : en mode tablette, le miroir est coupé.
function accorderKneeboardDcs() {
  const voulu = kneeboardSur === 'tablette' && enKneeboard && !document.hidden
    && carnet !== null && carnet.direct === true;
  if (voulu === afficheParLaTablette) return;
  afficheParLaTablette = voulu;
  poster('/api/kneeboard/dcs/affichage', { ouvert: voulu });
}

function construireKneeboardSur() {
  for (const b of document.querySelectorAll('#kb-sur button')) {
    b.classList.toggle('actif', b.dataset.sur === kneeboardSur);
  }
}

async function suivreKneeboardDcs(kb) {
  const ouvert = Boolean(kb && kb.sur === 'tablette' && kb.ouvert === true);
  if (ouvert === ouvertDansDcs) return;
  ouvertDansDcs = ouvert;
  if (ouvert) {
    avantOuverture = { enKneeboard, carnet: carnet ? carnet.id : null };
    if (!enKneeboard) {
      toutRelacher();               // les écrans vont disparaître sous le doigt
      enKneeboard = true;
      appliquer();
      await chargerCarnets({ impose: KNEEBOARD_DCS.id });
    } else if (!carnet || !carnet.direct) {
      choisirCarnet(KNEEBOARD_DCS.id, false);
    }
    return;
  }
  const avant = avantOuverture;
  avantOuverture = null;
  // Revenu ailleurs à la main entre-temps : on n'y touche pas.
  if (!avant || !enKneeboard || !carnet || !carnet.direct) return;
  if (!avant.enKneeboard) {
    enKneeboard = false;
    appliquer();
  } else if (avant.carnet) {
    choisirCarnet(avant.carnet, false);
  }
}

function tourner(sens) {
  if (!carnet) return;
  if (carnet.direct) {
    if (profil && profil.kneeboard) poster('/api/kneeboard/dcs/page', { sens });
    return;
  }
  const suivante = page + sens;
  if (suivante < 0 || suivante >= carnet.pages) return;
  page = suivante;
  afficherPage();
}

function brancherKneeboard() {
  $('#kb-carnet').addEventListener('change', (e) => {
    carnet = carnets.find((c) => c.id === e.target.value) || carnet;
    page = 0;
    afficherPage();
  });
  $('#kb-prec').addEventListener('click', () => tourner(-1));
  $('#kb-suiv').addEventListener('click', () => tourner(1));
  $('#kb-num').addEventListener('click', ouvrirSommaire);
  $('#kb-favori').addEventListener('click', basculerFavori);
  $('#kb-annoter').addEventListener('click', () => (encre.actif ? quitterEncre() : entrerEncre()));
  $('#kb-tourner').addEventListener('click', tournerQuart);
  $('#kb-nuit').addEventListener('click', () => {
    retenir('kneeboard.nuit', lire('kneeboard.nuit', '') === '1' ? '' : '1');
    appliquerNuit();
  });
  $('#kb-ajouter').addEventListener('click', () => ajouterAuBloc('lignes'));
  $('#kb-instantane').addEventListener('click', () => ajouterAuBloc('instantane'));
  $('#kb-ajuster').addEventListener('click', () => remettreVue(true));
  for (const b of document.querySelectorAll('#kb-sur button')) {
    b.addEventListener('click', () => {
      kneeboardSur = b.dataset.sur;
      retenir('kneeboard.sur', kneeboardSur);
      construireKneeboardSur();
      accorderKneeboardDcs();
      rafraichirEtat();             // le PC le sait tout de suite
    });
  }
  construireKneeboardSur();
  appliquerNuit();

  // Outils d'annotation.
  for (const b of document.querySelectorAll('#kb-outils button')) {
    b.addEventListener('click', () => { encre.outil = b.dataset.outil; majBoutonsEncre(); });
  }
  for (const b of document.querySelectorAll('#kb-couleurs button')) {
    b.style.setProperty('--teinte', b.dataset.couleur);
    b.addEventListener('click', () => {
      encre.couleur = b.dataset.couleur;
      if (encre.outil === 'gomme') encre.outil = 'stylo';
      retenir('encre.couleur', encre.couleur);
      majBoutonsEncre();
    });
  }
  for (const b of document.querySelectorAll('#kb-epaisseurs button')) {
    b.addEventListener('click', () => {
      encre.epaisseur = b.dataset.epaisseur;
      retenir('encre.epaisseur', encre.epaisseur);
      majBoutonsEncre();
    });
  }
  $('#kb-annuler').addEventListener('click', annulerTrait);
  $('#kb-retablir').addEventListener('click', retablirTrait);
  confirmer($('#kb-effacer'), effacerPage);
  $('#kb-dcs').addEventListener('click', envoyerDansDcs);
  $('#kb-fini').addEventListener('click', quitterEncre);

  // Sommaire.
  $('#kb-chercher').placeholder = tr('Chercher une page');
  $('#kb-chercher').addEventListener('input', remplirSommaire);
  $('#kb-som-fermer').addEventListener('click', fermerSommaire);
  for (const b of document.querySelectorAll('#kb-som-bloc button')) {
    b.addEventListener('click', () => ajouterAuBloc(b.dataset.fond));
  }

  brancherGestesKneeboard();
  window.addEventListener('resize', () => { if (enKneeboard) ajusterFeuille(); });
  setInterval(rafraichirCarnets, PERIODE_CARNETS_MS);

  // Au clavier, sur un PC : flèches pour tourner, Échap pour refermer,
  // Ctrl+Z / Ctrl+Y pour annuler et rétablir un trait.
  document.addEventListener('keydown', (e) => {
    if (!enKneeboard || e.target.closest('input, select, textarea')) return;
    if (e.key === 'Escape') {
      if (!$('#kb-sommaire').hidden) fermerSommaire();
      else if (encre.actif) quitterEncre();
      else if (vue.s > 1) remettreVue(true);
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
      e.preventDefault();
      if (e.shiftKey) retablirTrait(); else annulerTrait();
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') {
      e.preventDefault();
      retablirTrait();
    } else if (e.key === 'ArrowLeft' && $('#kb-sommaire').hidden) {
      tourner(-1);
    } else if (e.key === 'ArrowRight' && $('#kb-sommaire').hidden) {
      tourner(1);
    }
  });

  // Un seul geste pour jeter un œil au kneeboard et revenir aux écrans.
  $('#bascule').addEventListener('click', () => {
    // Les écrans vont disparaître : rien ne doit y rester enfoncé.
    if (!enKneeboard) toutRelacher();
    enKneeboard = !enKneeboard;
    if (enKneeboard) chargerCarnets();
    else {
      quitterEncre();
      fermerSommaire();
    }
    appliquer();
  });
}

// --------------------------------------------------------------- diagnostic
// Ce que la fenêtre de DCS Tablette vérifie sur le PC (diagnostic.py), point
// par point : OK, réparé tout seul, en attente (DCS pas lancé…), ou à régler,
// avec la marche à suivre. Ouvert en touchant la pastille, ou le badge
// « ⚠ n » qui apparaît quand il y a quelque chose à régler.

const MARQUES = { ok: '✓', repare: '✓', attente: '…', a_faire: '!', manque: '✕' };
const LIBELLES = { ok: '', repare: tr('réparé'), attente: tr('en attente'), a_faire: tr('à régler'),
                   manque: tr('manque') };
const PERIODE_DIAGNOSTIC_MS = 2000;
let diagnosticOuvert = false;

function majBadgeDiagnostic(n) {
  const badge = $('#diag');
  badge.hidden = !n;
  badge.textContent = `⚠ ${n}`;
  badge.setAttribute('aria-label', n > 1 ? tr('Diagnostic : {nombre} points à régler', { nombre: n })
    : tr('Diagnostic : {nombre} point à régler', { nombre: n }));
}

function afficherDiagnostic(d) {
  $('#diag-heure').textContent = d.heure ? tr('vérifié à {heure}', { heure: d.heure })
    : tr('pas encore vérifié');
  const liste = $('#diag-points');
  liste.textContent = '';
  for (const p of d.points) {
    const li = element('li', p.etat);
    li.append(element('span', 'marque', MARQUES[p.etat] || '?'));
    const titre = element('div', 'point-titre', p.titre);
    if (LIBELLES[p.etat]) titre.append(element('em', '', LIBELLES[p.etat]));
    li.append(titre, element('div', 'point-detail', p.detail));
    if (p.solution.length) {
      const etapes = element('ol', 'point-solution');
      for (const s of p.solution) etapes.append(element('li', '', s));
      li.append(etapes);
    }
    if (p.action === 'ignorer_reseau') {
      // Réseau en Public où la tablette passe quand même (pare-feu autorisé) :
      // l'alerte s'acquitte pour de bon.
      const bouton = element('button', 'point-action', tr('Ne plus le signaler'));
      bouton.type = 'button';
      bouton.addEventListener('click', async () => {
        bouton.disabled = true;
        try {
          const r = await fetch('/api/diagnostic/ignorer', {
            method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ point: 'reseau' }) });
          if (r.ok) afficherDiagnostic(await r.json());
        } catch { bouton.disabled = false; }
      });
      li.append(bouton);
    }
    liste.append(li);
  }
  const journal = $('#diag-journal');
  journal.textContent = '';
  $('#diag-titre-journal').hidden = d.journal.length === 0;
  for (const j of d.journal) {
    const li = element('li', j.etat);
    li.append(element('span', 'heure', j.heure), tr('{titre} : {detail}', j));
    journal.append(li);
  }
  majBadgeDiagnostic(d.problemes);
  // Le PC a revérifié (toutes les 10 s, ou « Vérifier ») : les écrans ont pu
  // bouger, la disposition est relue.
  if (d.heure !== heureApercu) {
    heureApercu = d.heure;
    chargerApercu();
  }
}

async function chargerDiagnostic(verifier = false) {
  try {
    // POST en JSON : le serveur refuse un POST vide, qu'une page d'un autre
    // site pourrait envoyer sans que le navigateur s'y oppose.
    const r = await fetch('/api/diagnostic', verifier
      ? { method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ verifier: true }) }
      : { cache: 'no-store' });
    afficherDiagnostic(await r.json());
  } catch {
    $('#diag-heure').textContent =
      tr('PC injoignable : la fenêtre DCS Tablette est-elle ouverte, et le PC sur le même Wi-Fi ?');
  }
}

function ouvrirDiagnostic(ouvrir) {
  diagnosticOuvert = ouvrir;
  $('#diagnostic').hidden = !ouvrir;
  if (ouvrir) {
    heureApercu = null;            // relue à chaque ouverture
    chargerDiagnostic();
  }
}

function brancherDiagnostic() {
  const etat = $('#etat');
  etat.addEventListener('click', () => ouvrirDiagnostic(!diagnosticOuvert));
  etat.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') ouvrirDiagnostic(!diagnosticOuvert);
  });
  $('#diag').addEventListener('click', () => ouvrirDiagnostic(true));
  $('#diag-fermer').addEventListener('click', () => ouvrirDiagnostic(false));
  $('#diag-verifier').addEventListener('click', async () => {
    const bouton = $('#diag-verifier');
    bouton.disabled = true;
    $('#diag-heure').textContent = tr('vérification…');
    await chargerDiagnostic(true);
    bouton.disabled = false;
  });
  setInterval(() => { if (diagnosticOuvert && !document.hidden) chargerDiagnostic(); },
              PERIODE_DIAGNOSTIC_MS);
  brancherLangues();
  // Rechargée par un changement de langue : le diagnostic, d'où on l'a
  // changée, se rouvre.
  if (lire('diagnostic.rouvrir', '') === '1') {
    retenir('diagnostic.rouvrir', '');
    ouvrirDiagnostic(true);
  }
}

// --------------------------------------------------------------- disposition des écrans
// Le schéma du diagnostic (/api/disposition, apercu.py) : les écrans de
// Windows, la fenêtre de DCS, les zones exportées et le kneeboard, à
// l'échelle ; ce qui pose problème en rouge, la raison dessous. Relu à
// l'ouverture du diagnostic et à chaque vérification du PC, redessiné à la
// rotation. Le schéma est en pixels du bureau de Windows : épaisseurs et
// textes y sont convertis depuis des pixels de la page (`u`). « Aperçu »
// dans le code : `disposition` est déjà celle des panneaux de la page.

let apercu = null;              // le dernier lu : redessiné sans le relire
let heureApercu = null;         // l'heure de la vérification qui l'a fait relire
let apercuPrevu = 0;

async function chargerApercu() {
  try {
    const r = await fetch('/api/disposition', { cache: 'no-store' });
    apercu = r.ok ? await r.json() : null;
  } catch { apercu = null; }
  dessinerApercu();
}

// Un texte du schéma, le plus grand possible jusqu'à `taille` sans sortir de
// `place` ; trop petit pour être lu, il n'est pas écrit (la liste dessous
// nomme ce qui gêne). Rend sa taille, 0 s'il n'est pas écrit.
function etiquette(parent, texte, x, y, place, taille, classe, centre = false) {
  const fs = Math.min(taille, place / (Math.max(texte.length, 1) * 0.62));
  if (fs < taille * 0.65) return 0;
  const t = svg('text', { x, y: centre ? y + fs * 0.35 : y + fs, 'font-size': fs,
    'stroke-width': fs / 4, 'text-anchor': centre ? 'middle' : 'start', class: classe }, parent);
  t.textContent = texte;
  return fs;
}

function dessinerApercu() {
  const boite = $('#dispo-schema');
  const resume = $('#dispo-resume');
  const liste = $('#dispo-legende');
  boite.textContent = '';
  liste.textContent = '';
  const d = apercu;
  if (!d) {
    resume.textContent = tr('Disposition des écrans : PC injoignable.');
    return;
  }
  resume.textContent = [
    d.configuration && d.fenetre ? tr('Configuration « {nom} », fenêtre de DCS {largeur}×{hauteur}.',
      { nom: d.configuration, largeur: d.fenetre.largeur, hauteur: d.fenetre.hauteur }) : '',
    d.zones.length ? tr('Écrans exportés pour : {appareil}.', d) : '',
  ].filter(Boolean).join(' ');
  if (d.raison) resume.append(element('span', 'raison', d.raison));
  const c = d.cadre;
  if (!c) return;

  // À la largeur du panneau, sans dépasser la moitié de la hauteur.
  const largeurPx = Math.max(240, boite.clientWidth || 600);
  const hauteurMax = Math.max(180, window.innerHeight * 0.45);
  const echelle = Math.min((largeurPx - 16) / c.largeur, (hauteurMax - 16) / c.hauteur);
  const u = 1 / echelle;                  // unités du schéma par pixel de la page
  const m = 8 * u;
  const s = svg('svg', { viewBox: `${c.x - m} ${c.y - m} ${c.largeur + 2 * m} ${c.hauteur + 2 * m}`,
    width: Math.round(c.largeur * echelle + 16), height: Math.round(c.hauteur * echelle + 16),
    class: 'dispo', role: 'img', 'aria-label': tr('Disposition des écrans') }, boite);
  const gene = (o) => (o.problemes.length ? ' probleme' : '');
  const cadre = (r, classe, autres = {}) => svg('rect', Object.assign({ x: r.x, y: r.y,
    width: r.largeur, height: r.hauteur, class: classe, 'stroke-width': 1.5 * u }, autres), s);

  for (const e of d.ecrans) {
    cadre(e, 'dispo-ecran' + (e.principal ? ' principal' : '') + (e.virtuel ? ' virtuel' : '') + gene(e),
      e.virtuel ? { 'stroke-dasharray': `${5 * u} ${4 * u}` } : {});
  }
  for (const z of d.zones) cadre(z, 'dispo-zone' + gene(z));
  if (d.kneeboard) cadre(d.kneeboard, 'dispo-kneeboard' + gene(d.kneeboard));
  if (d.fenetre) {
    cadre(d.fenetre, 'dispo-fenetre', { 'stroke-width': 2 * u, 'stroke-dasharray': `${8 * u} ${5 * u}` });
  }

  // Les textes par-dessus tous les cadres, cernés de noir pour rester lisibles.
  // Même calcul de taille qu'etiquette() : de quoi savoir où ils tombent.
  const taille = 12 * u;
  const marge = 6 * u;
  const tailleDe = (texte, place, max) => Math.min(max, place / (Math.max(texte.length, 1) * 0.62));
  const k = d.kneeboard;
  const f = d.fenetre;
  for (const z of d.zones) {
    etiquette(s, z.libelle, z.x + z.largeur / 2, z.y + z.hauteur / 2, z.largeur - 2 * marge, taille,
      'dispo-texte' + gene(z), true);
  }
  if (k) {
    etiquette(s, tr('Kneeboard'), k.x + k.largeur / 2, k.y + k.hauteur / 2, k.largeur - 2 * marge, taille,
      'dispo-texte' + gene(k), true);
  }
  const obstacles = d.zones.concat(k ? [k] : []).map((r) => [r.x, r.y, r.x + r.largeur, r.y + r.hauteur]);
  if (f) {
    const texte = `${tr('Fenêtre de DCS')} ${f.largeur}×${f.hauteur}`;
    const fs = etiquette(s, texte, f.x + marge, f.y + f.hauteur - marge - taille, f.largeur / 2, taille,
      'dispo-texte fenetre');
    if (fs) {
      obstacles.push([f.x, f.y + f.hauteur - marge - taille, f.x + marge + texte.length * 0.62 * fs,
        f.y + f.hauteur]);
    }
  }
  // Le nom de chaque écran et sa définition dans le premier de ses coins que
  // rien ne couvre, en haut à gauche d'abord ; aucun : en haut à gauche, le
  // nom seul (le Kiowa sur un téléphone).
  const libre = (b) => !obstacles.some((o) => b[0] < o[2] && o[0] < b[2] && b[1] < o[3] && o[1] < b[3]);
  for (const e of d.ecrans) {
    const place = e.largeur - 2 * marge;
    const detail = `${e.largeur}×${e.hauteur}`
      + (e.principal ? ` · ${tr('principal')}` : e.virtuel ? ` · ${tr('virtuel')}` : '');
    const fs1 = tailleDe(e.nom, place, taille);
    const fs2 = tailleDe(detail, place, taille * 0.9);
    const l = Math.max(e.nom.length * fs1, detail.length * fs2) * 0.62;
    const h = fs1 * 1.3 + fs2 * 1.15;
    const gauche = e.x + marge;
    const droite = e.x + e.largeur - marge - l;
    const coins = [[gauche, e.y + marge], [droite, e.y + marge],
      [gauche, e.y + e.hauteur - marge - h], [droite, e.y + e.hauteur - marge - h]];
    const coin = coins.find(([x, y]) => libre([x, y, x + l, y + h]));
    const [x, y] = coin || coins[0];
    const fs = etiquette(s, e.nom, x, y, place, taille, 'dispo-texte' + gene(e));
    if (fs && coin) etiquette(s, detail, x, y + fs * 1.3, place, taille * 0.9, 'dispo-texte discret');
  }

  // La légende, puis ce qui gêne, en toutes lettres.
  const cles = element('li', 'dispo-cles');
  for (const [classe, texte] of [['ecran', tr('Écran')], ['virtuel', tr('Écran virtuel')],
    ['fenetre', tr('Fenêtre de DCS')], ['zone', tr('Écran exporté')], ['kneeboard', tr('Kneeboard')],
    ['probleme', tr('Problème')]]) {
    const cle = element('span', '');
    cle.append(element('i', 'cle ' + classe), texte);
    cles.append(cle);
  }
  liste.append(cles);
  const genants = [...d.ecrans.map((e) => [e.nom, e.problemes]),
    ...d.zones.map((z) => [z.libelle, z.problemes]),
    ...(k ? [[tr('Kneeboard'), k.problemes]] : [])].filter(([, p]) => p.length);
  for (const [nom, problemes] of genants) {
    liste.append(element('li', 'probleme', tr('{titre} : {detail}', { titre: nom, detail: problemes.join(' ; ') })));
  }
  if (!genants.length && d.zones.length) {
    liste.append(element('li', 'ok', tr('Aucun problème de disposition.')));
  }
}

function redessinerApercu() {
  if (!diagnosticOuvert || !apercu) return;
  clearTimeout(apercuPrevu);
  apercuPrevu = setTimeout(dessinerApercu, 120);
}
window.addEventListener('resize', redessinerApercu);
window.addEventListener('orientationchange', redessinerApercu);

// --------------------------------------------------------------- plein écran
// Android, navigateur du PC : un bouton cache la barre du navigateur. Masqué
// quand la page est ouverte depuis l'écran d'accueil (déjà plein écran) et
// sur iPhone, où Safari ne le permet pas.

function brancherPleinEcran() {
  const racine = document.documentElement;
  const demander = racine.requestFullscreen || racine.webkitRequestFullscreen;
  const quitter = document.exitFullscreen || document.webkitExitFullscreen;
  const actuel = () => document.fullscreenElement || document.webkitFullscreenElement;
  const autonome = navigator.standalone === true || (window.matchMedia
    && window.matchMedia('(display-mode: standalone), (display-mode: fullscreen)').matches);
  const permis = document.fullscreenEnabled || document.webkitFullscreenEnabled;
  const bouton = $('#plein');
  bouton.hidden = !demander || !permis || autonome;
  bouton.addEventListener('click', () => {
    try {
      const r = actuel() ? quitter.call(document) : demander.call(racine);
      if (r && r.catch) r.catch(() => {});
    } catch { /* refusé : la page reste dans sa fenêtre */ }
  });
}

// --------------------------------------------------------------- démarrage

traduirePage();
brancherPleinEcran();
brancherDiagnostic();
construireMenuAppareil();
brancherKneeboard();
chargerProfil();
boucleImage('kneeboard', $('#kb-vue'), $('#kb-direct'), $('#kb-msg'), null);
rafraichirEtat();
setInterval(rafraichirEtat, PERIODE_ETAT_MS);
