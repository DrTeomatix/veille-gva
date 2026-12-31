#!/usr/bin/env python3
"""Alertes Discord (ou Telegram) pour les avions speciaux attendus a Geneve (GVA/LSGG)."""
import csv, html, io, json, math, os, re, sys, time
import urllib.error, urllib.parse, urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ICI = os.path.dirname(os.path.abspath(__file__))
ETAT = os.path.join(ICI, "etat.json")
TZ, UTC = ZoneInfo("Europe/Zurich"), timezone.utc
LAT, LON = 46.2381, 6.1090
ADB = "https://aerodatabox.p.rapidapi.com"
AERO = "https://aeroapi.flightaware.com/aeroapi"
SOURCES_DIRECT = [   # essayees dans l'ordre ; la derniere qui a marche passe en premier
    ("airplanes.live", "https://api.airplanes.live/v2",
     {"point": "/point/{la}/{lo}/{r}", "callsign": "/callsign/{v}", "reg": "/reg/{v}", "mil": "/mil"}),
    ("adsb.lol", "https://api.adsb.lol/v2",
     {"point": "/point/{la}/{lo}/{r}", "callsign": "/callsign/{v}", "reg": "/reg/{v}", "mil": "/mil"}),
    ("adsb.fi", "https://opendata.adsb.fi/api/v2",
     {"point": "/lat/{la}/lon/{lo}/dist/{r}", "callsign": "/callsign/{v}", "reg": "/registration/{v}", "mil": "/mil"}),
]
BASE_AVIONS = "https://raw.githubusercontent.com/sdr-enthusiasts/plane-alert-db/main/plane-alert-db.csv"
CRENEAUX = [(6, 1), (12, 1), (18, 4)]   # heure locale, nombre de tranches de 12 h
MAX_UNITES_ADB = 380                    # offre gratuite : 400 unites/mois, 2 par appel
MAX_PAGES_AERO = 800                    # garde-fou mensuel FlightAware

# Avions de particuliers volontairement exclus : seuls ces groupes civils comptent.
CIV_OK = {"Historic", "Distinctive", "Da Comrade", "Ukraine", "Big Hello", "Aerobatic Teams",
          "Dictator Alert", "Governments", "Other Air Forces", "Special Forces", "USAF",
          "Hired Gun", "You came here in that thing?", "Perfectly Serviceable Aircraft"}
GOV_NON = {"Police Forces", "Papers Please", "Aerial Firefighter", "Flying Doctors", "Oxcart",
           "Dogs with Jobs", "Ptolemy would be proud", "Vanity Plate", "Bizjets", "UAV"}
TAGS_NON = {"Billionaire", "Bad Human", "Too Much Money"}
# Avions de ligne : un vol prive (indicatif = immatriculation) signale une version VIP (ACJ, BBJ...).
AVIONS_DE_LIGNE = {"A318", "A319", "A320", "A321", "A19N", "A20N", "A21N", "BCS1", "BCS3", "B737", "B738", "B739",
                   "B37M", "B38M", "B39M", "B752", "B762", "B763", "B764", "B772", "B77L", "B77W", "B788", "B789",
                   "B78X", "A332", "A333", "A338", "A339", "A342", "A343", "A346", "A359", "A35K", "B744", "B748",
                   "E190", "E195", "E290", "E295", "A388"}


# Registres utilises surtout pour les avions prives (Saint-Marin, Bermudes, Caimans, Ile de Man,
# Aruba, Guernesey) : un avion de ligne immatricule la est presque toujours un ACJ / BBJ prive.
REGISTRES_PRIVES = ("T7-", "VP-B", "VP-C", "VQ-B", "M-", "P4-", "2-")
MONOCOULOIRS = {"A318", "A319", "A320", "A321", "A19N", "A20N", "A21N", "BCS1", "BCS3", "B737", "B738",
                "B739", "B37M", "B38M", "B39M", "B752", "E190", "E195", "E290", "E295"}


class ErreurSource(Exception):
    pass


def http(url, headers=None, data=None):
    """Renvoie (code, octets). Ne leve que ErreurSource, sans URL (elle peut contenir un jeton)."""
    h = {"User-Agent": "veille-gva/1.0 (usage personnel, spotting)", "Accept": "*/*"}
    h.update(headers or {})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        raise ErreurSource(type(e).__name__)


def get_json(url, headers=None):
    code, corps = http(url, headers)
    if code == 204:
        return {}
    if code != 200:
        raise ErreurSource(f"code {code}")
    try:
        return json.loads(corps or b"{}")
    except ValueError:
        raise ErreurSource("reponse illisible")


def norm(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def temps(s):
    if not s:
        return None
    d = datetime.fromisoformat(s.strip().replace(" ", "T").replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=UTC)).astimezone(UTC)


def famille(modele):
    """Nom comparable, variante par variante (A320 et A321, 737-800 et 737 MAX sont differents)."""
    m = (modele or "").upper()
    if not m.strip():
        return None
    x = re.search(r"A-?3(18|19|20|21)", m)
    if x:
        return f"A3{x[1]}"
    x = re.search(r"A-?220[- ]?([13]00)?|CS-?([13])00|BD-?500", m)
    if x:
        v = x[1] or (x[2] and x[2] + "00")
        return "A220" + (f"-{v}" if v else "")
    x = re.search(r"A-?3([03458]0|10)(?:[- ]?(\d{3,4}))?", m)
    if x:
        return f"A3{x[1]}" + (f"-{x[2]}" if x[2] else "")
    if re.search(r"\b737", m):
        x = re.search(r"MAX[- ]?(\d+)?", m)
        if x:
            return "737 MAX" + (f" {x[1]}" if x[1] else "")
        x = re.search(r"737[- ]?(\d)\d{0,2}", m)
        return f"737-{x[1]}00" if x and x[1] != "M" else "737"
    x = re.search(r"\b7([0-24-8])7(?:[- ]?(\d{1,3}))?", m)
    if x:
        return f"7{x[1]}7" + (f"-{x[2]}" if x[2] else "")
    x = re.search(r"(?:EMBRAER|ERJ|\bE)[- ]?(1[79][05])", m)
    if x:
        return f"E{x[1]}"
    return re.sub(r"\s+", " ", m).strip()


def groupe(fam):
    """Grande famille d'avion : un A319 a la place d'un A320, ou un A220-100 a la place d'un
    A220-300, n'est PAS inhabituel. Un A350 a la place d'un A330, oui."""
    m = (fam or "").upper()
    if not m:
        return None
    regles = [(r"A3(18|19|20|21)|A2[01]N|A19N|A318|A319|A320|A321", "famille A320"),
              (r"A220|BCS|CS[13]00|BD-?500", "A220"), (r"A330|A33\d", "A330"), (r"A340|A34\d", "A340"),
              (r"A350|A35\w", "A350"), (r"A380|A388", "A380"), (r"A300|A306|A310", "A300/A310"),
              (r"737|B73\d|B3[89]M", "737"), (r"747|B74\d", "747"), (r"757|B75\d", "757"),
              (r"767|B76\d", "767"), (r"777|B77\w", "777"), (r"787|B78\w", "787"),
              (r"E1[79][05]|E-?JET|E[79]\d|EMBRAER 1[79]|E2", "Embraer E-Jet"),
              (r"CRJ|REGIONAL[ -]JET|CL-?600", "CRJ"), (r"ATR", "ATR"), (r"DASH ?8|DHC-?8|Q400", "Dash 8")]
    for motif, nom in regles:
        if re.search(motif, m):
            return nom
    return m


def meme(a, b):
    return a == b or a.startswith(b + "-") or b.startswith(a + "-")


# Aeroports proches de GVA : un avion qui vise plutot l'un d'eux n'est pas pour Geneve.
AEROPORTS = {"LSGG": (46.2381, 6.1090), "LFLL": (45.7256, 5.0811), "LFLY": (45.7272, 4.9444),
             "LFLP": (45.9308, 6.1064), "LFLB": (45.6381, 5.8803), "LSGS": (46.2196, 7.3268),
             "LSZB": (46.9141, 7.4971), "LFSB": (47.5896, 7.5291), "LFLS": (45.3629, 5.3294),
             "LIMC": (45.6306, 8.7231), "LIMF": (45.2008, 7.6497), "LSZH": (47.4647, 8.5492),
             "LSMP": (46.8432, 6.9151), "LIMJ": (44.4133, 8.8375), "LFMN": (43.6584, 7.2159)}


def distance(la, lo, la2=LAT, lo2=LON):
    p1, p2 = math.radians(la), math.radians(la2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo2 - lo) / 2) ** 2
    return 6880.1 * math.asin(math.sqrt(a))   # milles nautiques


def cap_vers_gva(la, lo, la2=LAT, lo2=LON):
    p1, p2, d = math.radians(la), math.radians(la2), math.radians(lo2 - lo)
    return math.degrees(math.atan2(math.sin(d) * math.cos(p2),
                                   math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(d))) % 360


# ---------- STAR de Geneve (cartes Jeppesen 10-2 a 10-2K, coordonnees approchees) ----------
# Chaque point : (nom, latitude, longitude, altitude max attendue a ce point en pieds).
STAR_POINTS = {
    "BENOT": (47.058, 7.178, 25000), "NEMOS": (46.912, 6.910, 23000), "VADAR": (46.658, 6.755, 23000),
    "VEROX": (46.728, 6.590, 16000), "ULMES": (46.955, 7.310, 25000), "ESEVA": (46.800, 7.027, 23000),
    "FRIBU": (46.777, 7.240, 25000), "ROMOM": (46.682, 6.980, 20000), "GG514": (46.542, 6.347, 15000),
    "GG512": (46.398, 6.555, 15000), "SAPRE": (46.468, 6.465, 23000), "AKITO": (47.220, 6.640, 25000),
    "GG518": (46.910, 6.235, 20000), "BOLGI": (46.670, 5.927, 15000), "LIRKO": (46.577, 5.800, 12000),
    "DINIG": (46.493, 5.877, 24000), "SOVAD": (46.340, 6.048, 10000), "LUSAR": (46.677, 5.120, 22000),
    "SAUNI": (46.628, 5.440, 18000), "DJL": (47.289, 5.025, 25000), "GG517": (46.952, 5.396, 20000),
    "KINES": (45.367, 6.760, 25000), "GG519": (45.558, 6.820, 24000), "ROCCA": (45.764, 6.650, 24000),
    "GOLEB": (46.074, 6.582, 24000), "BANKO": (45.844, 7.075, 25000), "GG520": (45.971, 6.787, 20000),
    "BELUS": (45.698, 5.598, 18000), "RILTI": (45.780, 5.664, 18000), "CBY": (45.896, 5.761, 14000),
    "INDIS": (46.037, 5.800, 9000), "PITOM": (46.100, 6.100, 15000), "GEVEA": (46.258, 6.140, 15000),
    "VALBU": (46.098, 6.503, 14000), "SUVEL": (46.159, 6.364, 11000), "BIVLO": (46.200, 6.256, 10000),
}
STARS = {
    "BENOT": ["BENOT", "NEMOS", "VADAR", "GG512"], "BENOT 1N/2T": ["NEMOS", "VEROX", "SAPRE"],
    "BENOT 1N": ["NEMOS", "GG514", "SOVAD"], "ULMES": ["ULMES", "ESEVA", "VADAR", "SAPRE"],
    "ULMES 1N": ["VADAR", "GG514"], "FRIBU": ["FRIBU", "ROMOM", "SAPRE"], "FRIBU 2P": ["ROMOM", "GG512"],
    "AKITO": ["AKITO", "GG518", "BOLGI", "LIRKO", "DINIG", "SOVAD"], "LUSAR": ["LUSAR", "SAUNI", "LIRKO"],
    "DIJON": ["DJL", "GG517", "LIRKO"], "KINES": ["KINES", "GG519", "ROCCA", "GOLEB", "VALBU", "SUVEL", "BIVLO"],
    "BANKO": ["BANKO", "GG520", "GOLEB", "VALBU"], "BELUS": ["BELUS", "RILTI", "CBY", "INDIS", "GEVEA"],
}


def sur_star(a, p):
    """Nom de la STAR de Geneve que l'avion est en train de suivre, ou None : il doit etre a moins de
    4 NM d'un troncon (5 NM avant le point d'entree compris), suivre son cap a 20 degres pres, etre en
    descente ou en palier, et pas plus haut que l'altitude attendue au point suivant + 4000 ft."""
    if a.get("track") is None:
        return None
    vz = a.get("baro_rate", a.get("geom_rate")) or 0
    if vz > 500:
        return None
    for nom, points in STARS.items():
        for x, y in zip(points, points[1:]):
            la1, lo1, _ = STAR_POINTS[x]
            la2, lo2, alt2 = STAR_POINTS[y]
            cap = cap_vers_gva(la1, lo1, la2, lo2)
            if abs((a["track"] - cap + 180) % 360 - 180) > 20 or p["alt"] > alt2 + 4000:
                continue
            long_ = distance(la1, lo1, la2, lo2)
            d1 = distance(la1, lo1, p["la"], p["lo"])
            angle = math.radians(cap_vers_gva(la1, lo1, p["la"], p["lo"]) - cap)
            le_long, a_cote = d1 * math.cos(angle), abs(d1 * math.sin(angle))
            if -5 <= le_long <= long_ + 2 and a_cote <= 4:
                return f"{nom} (vers {y})"
    return None


class Veille:
    def __init__(self, now=None):
        self.now = now or datetime.now(UTC)
        self.cfg = json.load(open(os.path.join(ICI, "config.json"), encoding="utf-8"))
        lignes = [r for r in csv.DictReader(open(os.path.join(ICI, "livrees.csv"), encoding="utf-8")) if r["immat"]]
        self.livrees = {norm(r["immat"]): r["livree"] for r in lignes}
        self.immats_livrees = [r["immat"].strip().upper() for r in lignes]
        self.etat = json.load(open(ETAT, encoding="utf-8")) if os.path.exists(ETAT) else {}
        for k in ("suivis", "obs", "pannes", "compteurs", "creneaux", "evenements", "a_venir"):
            self.etat.setdefault(k, {})
        self.par_hex, self.par_immat = {}, {}
        self.echec_envoi = False
        self.bloques, self.reseaux, self.en_pause, self.tour_reseau = set(), [], {}, 0

    @property
    def local(self):
        return self.now.astimezone(TZ)

    # ---------- outils ----------
    def source(self, nom, f, *a):
        """Execute une source sans bloquer les autres ; previent apres 3 echecs de suite."""
        try:
            r = f(*a)
            if self.etat["pannes"].pop(nom, 0) >= 3:
                self.message(f"✅ {nom} fonctionne à nouveau.")
            return r
        except (ErreurSource, KeyError, TypeError, ValueError, AttributeError) as e:
            detail = str(e) if isinstance(e, ErreurSource) else f"format inattendu ({type(e).__name__})"
            if isinstance(e, ErreurSource) and all("429" in x or "en pause" in x for x in detail.split(", ")):
                print(f"{nom} : trop de requetes, on ralentit ({detail})")
                return None                   # simple limite de debit : pas une panne
            n = self.etat["pannes"][nom] = self.etat["pannes"].get(nom, 0) + 1
            print(f"{nom} : {detail}")
            if n == 3:
                self.message(f"⚠️ {nom} ne répond plus ({html.escape(detail)}). Des avions peuvent manquer.")
            return None

    def compter(self, nom, n, maxi):
        cle = f"{nom}-{self.local:%Y-%m}"
        if self.etat["compteurs"].get(cle, 0) + n > maxi:
            return False
        self.etat["compteurs"][cle] = self.etat["compteurs"].get(cle, 0) + n
        return True

    # ---------- base des avions speciaux ----------
    def charger_base(self):
        code, corps = http(BASE_AVIONS)
        if code != 200:
            raise ErreurSource(f"code {code}")
        for r in csv.DictReader(io.StringIO(corps.decode("utf-8-sig"))):
            grp, cat = r["#CMPG"], r["Category"]
            if TAGS_NON & {r["$Tag 1"], r["$#Tag 2"], r["$#Tag 3"]}:
                continue
            if grp == "Mil" and cat != "UAV":
                genre = "Militaire"
            elif grp == "Gov" and cat not in GOV_NON:
                genre = "État / VIP"
            elif grp == "Civ" and cat in CIV_OK:
                genre = "État / VIP" if cat in ("Dictator Alert", "Governments") else \
                    "Affrété (ONU, défense…)" if cat == "Hired Gun" else "Avion rare"
            else:
                continue
            f = {"genre": genre, "op": r["$Operator"], "type": r["$Type"], "icao": r["$ICAO Type"],
                 "immat": r["$Registration"]}
            self.par_hex[r["$ICAO"].upper()] = f
            if len(norm(f["immat"])) > 3:
                self.par_immat[norm(f["immat"])] = f

    # ---------- classement ----------
    def habitude(self, ev):
        """(inhabituel ?, texte). Inhabituel seulement si la compagnie n'amene presque jamais cette
        grande famille d'avion a GVA (moins de 3 %), et jamais sur ce numero de vol."""
        cie, grp = ev.get("cie_code"), groupe(famille(ev.get("type")))
        if not cie or not grp or ev.get("cargo"):
            return False, ""
        obs = [(k, o) for k, o in self.etat["obs"].items() if o[0] == cie and k != ev["id"]]
        if not self.appris(obs, self.cfg.get("apprentissage_min", 20)):
            connus = self.cfg["habitudes"].get(cie)     # habitudes saisies a la main, en attendant
            if connus and grp not in {groupe(c) for c in connus}:
                return True, " / ".join(connus)
            return False, ""
        groupes = [groupe(o[1]) for _, o in obs]
        if sum(g == grp for g in groupes) / len(groupes) >= self.cfg["seuil_inhabituel"]:
            return False, ""
        num = ev["id"].split("|")[0].removeprefix("D-")
        if any(groupe(o[1]) == grp for k, o in obs if k.split("|")[0].removeprefix("D-") == num):
            return False, ""
        top, n = Counter(groupes).most_common(1)[0]
        return True, f"{top} ({100 * n // len(groupes)} % du temps)"

    def appris(self, obs, mini):
        """Assez d'historique : au moins `mini` observations et `apprentissage_jours` jours."""
        if len(obs) < mini:
            return False
        debut = min(k.rsplit("|", 1)[1] for k, _ in obs)
        return debut <= (self.local - timedelta(days=self.cfg["apprentissage_jours"])).strftime("%Y-%m-%d")

    def compagnie_rare(self, ev):
        """Compagnie jamais vue a GVA depuis le debut de l'historique (au moins 14 jours)."""
        cie = ev.get("cie_code")
        if not cie or ev.get("cargo"):
            return None
        tous = list(self.etat["obs"].items())
        if not self.appris(tous, 200):
            return None
        if any(o[0] == cie and k != ev["id"] for k, o in tous):
            return None
        jours = (self.local.date() - datetime.strptime(min(k.rsplit("|", 1)[1] for k, _ in tous), "%Y-%m-%d").date()).days
        return f"{ev.get('cie') or cie} : jamais vue à GVA ces {jours} derniers jours"

    def raisons(self, ev):
        out, icao = [], (ev.get("icao") or "").upper()
        if icao in self.cfg["types_ignores_icao"]:
            return out
        f = self.par_hex.get((ev.get("hex") or "").upper()) or self.par_immat.get(norm(ev.get("immat")))
        if f and f["icao"] not in self.cfg["types_ignores_icao"]:
            out.append((f["genre"], f["op"]))
            ev["type"] = ev.get("type") or f["type"]
            ev["immat"] = ev.get("immat") or f["immat"]
        ind = re.match(r"([A-Z]{3,5})\d", norm(ev.get("indicatif")))
        if not any(g == "Militaire" for g, _ in out) and (
                ev.get("mil") or (ind and ind[1] in self.cfg["indicatifs_militaires"])):
            out.append(("Militaire", ev.get("indicatif") or ""))
        special = self.cfg.get("indicatifs_speciaux", {}).get(ind[1]) if ind else None
        if special and not any(g == special[0] for g, _ in out):
            out.append((special[0], f"{special[1]} ({ev.get('indicatif')})"))
        if norm(ev.get("immat")) in self.livrees:
            out.append(("Livrée spéciale", self.livrees[norm(ev["immat"])]))
        if icao in self.cfg["types_rares_icao"] or any(
                re.search(r"(?<![A-Za-z0-9])(?:" + p + r")(?![0-9])", ev.get("type") or "", re.I) for p in self.cfg["types_rares"]):
            out.append(("Modèle rare", ev.get("type") or icao))
        ind_n, reg_n = norm(ev.get("indicatif")), norm(ev.get("immat"))
        reg = (ev.get("immat") or "").strip().upper()
        compagnie = reg.startswith(tuple(self.cfg.get("immats_compagnies", [])))
        prive = reg_n and (reg.startswith(REGISTRES_PRIVES) or (reg.startswith("N") and icao in MONOCOULOIRS)
                           or (ind_n == reg_n and not compagnie and not ev.get("au_sol")))
        if not out and icao in AVIONS_DE_LIGNE and prive:
            out.append(("Avion de ligne privé / VIP", ev.get("type") or icao))
        rare = self.compagnie_rare(ev)
        if rare:
            out.append(("Compagnie rare à GVA", rare))
        etrange, normal = self.habitude(ev)
        if etrange:
            out.append(("Modèle inhabituel", f"d'habitude {normal}"))
        return out

    # ---------- sources ----------
    def lire_adb(self, debut, fin):
        q = urllib.parse.urlencode({"direction": "Both", "withLeg": "false", "withCancelled": "true",
                                    "withCodeshared": "false", "withCargo": "true", "withPrivate": "true"})
        j = get_json(f"{ADB}/flights/airports/iata/GVA/{debut:%Y-%m-%dT%H:%M}/{fin:%Y-%m-%dT%H:%M}?{q}",
                     {"X-RapidAPI-Key": os.environ["RAPIDAPI_KEY"], "X-RapidAPI-Host": "aerodatabox.p.rapidapi.com"})
        evs = []
        for sens, a in [("arrivee", x) for x in j.get("arrivals") or []] + \
                [("depart", x) for x in j.get("departures") or []]:
            mv, av, cie = a.get("movement") or {}, a.get("aircraft") or {}, a.get("airline") or {}
            prevu = temps((mv.get("scheduledTime") or {}).get("utc"))
            eta = temps((mv.get("revisedTime") or {}).get("utc")) or prevu
            if not eta:
                continue
            vol, num = a.get("number") or a.get("callSign") or "?", re.search(r"(\d+)\s*$", a.get("number") or "")
            ind = a.get("callSign") or (cie["icao"] + num[1] if cie.get("icao") and num else None)
            pre = "D-" if sens == "depart" else ""
            evs.append({"id": f"{pre}{norm(vol)}|{(prevu or eta).astimezone(TZ):%Y-%m-%d}", "src": "adb", "vol": vol,
                        "sens": sens, "dest": (mv.get("airport") or {}).get("name") if sens == "depart" else None,
                        "indicatif": ind, "immat": av.get("reg"), "hex": av.get("modeS"), "type": av.get("model"),
                        "cie": cie.get("name"), "cie_code": cie.get("iata") or cie.get("icao"),
                        "orig": (mv.get("airport") or {}).get("name") if sens == "arrivee" else None,
                        "eta": eta.isoformat(),
                        "cargo": bool(a.get("isCargo")),
                        "annule": str(a.get("status")) == "Canceled",
                        "arrive": str(a.get("status")) in ("Arrived", "Departed")})
        return evs

    def programme(self):
        """Programme des vols aux creneaux prevus (48 h le soir, 12 h le reste du jour)."""
        if not os.environ.get("RAPIDAPI_KEY"):
            return []
        jour, faits = f"{self.local:%Y-%m-%d}", self.etat["creneaux"]
        dus = [(h, n) for h, n in CRENEAUX if self.local.hour >= h and faits.get(f"{jour}-{h}", 0) < 2]
        premier = not faits
        if not premier and (not dus or dus[-1][0] != max(h for h, _ in CRENEAUX if self.local.hour >= h)):
            return []
        cles = [f"{jour}-{h}" for h, _ in CRENEAUX if self.local.hour >= h] or [f"{jour}-0"]
        tranches, evs, ok = 4 if premier else dus[-1][1], [], True
        debut = self.local.replace(tzinfo=None, second=0, microsecond=0)
        for i in range(tranches):
            if not self.compter("adb", 2, MAX_UNITES_ADB):
                print("Quota mensuel AeroDataBox atteint")
                break
            d = debut + timedelta(hours=12 * i)
            r = self.source("AeroDataBox (programme des vols)", self.lire_adb, d, d + timedelta(hours=12))
            if r is None:
                ok = False
                break
            evs += r
            time.sleep(1.2)
        for c in cles:                       # un seul nouvel essai en cas d'echec
            faits[c] = 2 if ok else faits.get(c, 0) + 1
        av = self.etat["a_venir"]
        for e in evs:
            if e["sens"] == "depart" or e["cargo"] or e["annule"] or not e.get("indicatif"):
                continue
            a = av.setdefault(e["id"], {})
            a.update({k: e.get(k) for k in ("indicatif", "vol", "cie", "cie_code", "orig", "eta", "type")})
            fam = famille(e["type"])
            if fam and e["cie_code"] and not a.get("vu"):
                self.etat["obs"][e["id"]] = [e["cie_code"], fam]
        return evs

    def decollages(self):
        """Pour chaque vol prevu dans les 13 h : immat et vrai modele des le decollage, meme
        pour un long-courrier parti des heures avant (reverifie toutes les 25 a 40 min)."""
        cand = []
        for k, a in self.etat["a_venir"].items():
            sv = self.etat["suivis"].get(k)
            if a.get("vu") or (sv and (sv.get("decolle") or sv.get("fini") or not sv.get("possible"))):
                continue
            eta, essai = temps(a["eta"]), temps(a.get("essai"))
            pause = timedelta(minutes=25 if eta - self.now <= timedelta(hours=4) else 40)
            if eta - self.now <= timedelta(hours=5) and self.fenetre_depart(a, eta):
                pause = timedelta(minutes=4)  # il decolle en ce moment : on regarde souvent
            if self.now - timedelta(minutes=20) <= eta <= self.now + timedelta(hours=13) and \
                    not (essai and self.now - essai < pause):
                cand.append((eta, k, a))
        evs = []
        for eta, k, a in sorted(cand)[:12]:
            a["essai"] = self.now.isoformat()
            time.sleep(1.1)
            trouve = None
            for x in self.direct("callsign", v=urllib.parse.quote(norm(a["indicatif"]))):
                p = self.position(x)
                if p and norm(x.get("flight")) == norm(a["indicatif"]):
                    trouve = (x, p)
                    break
            if not trouve:
                trouve = self.trouver_au_depart(a, eta)   # indicatif different (ex. AUA15L pour OS 151)
            if not trouve or not -120 <= (trouve[1]["eta"] - eta).total_seconds() / 60 <= 300:
                continue
            x, p = trouve
            reel = x.get("desc") or x.get("t")
            a.update(vu=True, immat=x.get("r"), type_reel=reel)
            fam = famille(reel)
            if fam and a.get("cie_code"):
                self.etat["obs"][k] = [a["cie_code"], fam]
            evs.append({"id": k, "src": "live", "vol": a.get("vol"), "indicatif": a["indicatif"], "immat": x.get("r"),
                        "hex": x.get("hex"), "icao": x.get("t"), "type": reel or a.get("type"), "cie": a.get("cie"),
                        "cie_code": a.get("cie_code"), "orig": a.get("orig"), "decolle": True,
                        "eta": (p["eta"] if p["alt"] > 20000 or p["dist"] < 150 else eta).isoformat(),
                        "alt": p["alt"], "dist": p["dist"], "gs": p["gs"]})
        return evs

    def fenetre_depart(self, a, eta):
        """Aeroport de depart (coordonnees) si le vol est en train de decoller, sinon None. L'heure de
        decollage est estimee d'apres l'heure d'arrivee et la distance."""
        o = self.route(a.get("indicatif"))
        if not o or not isinstance(o.get("la"), (int, float)):
            return None
        duree = timedelta(minutes=distance(o["la"], o["lo"]) / 430 * 60 + 25)
        if eta - duree - timedelta(minutes=15) <= self.now <= eta - duree + timedelta(minutes=75):
            return o
        return None

    def trouver_au_depart(self, a, eta):
        """Quand l'indicatif reel differe du numero de vol, cherche l'avion de la compagnie qui vient
        de decoller de l'aeroport de depart en direction de Geneve, a l'heure prevue."""
        o = self.fenetre_depart(a, eta)
        if not o:
            return None
        cie = norm(a["indicatif"])[:3]
        bons = []
        for x in self.direct("point", tous=True, la=o["la"], lo=o["lo"], r=80):
            p = self.position(x)
            ind = norm(x.get("flight"))
            if not p or not ind.startswith(cie) or ind == norm(a["indicatif"]):
                continue
            if distance(o["la"], o["lo"], p["la"], p["lo"]) > 80 or x.get("track") is None:
                continue
            ecart = abs((x["track"] - cap_vers_gva(p["la"], p["lo"]) + 180) % 360 - 180)
            arrivee = self.now + timedelta(minutes=p["dist"] / 440 * 60 + 15)   # a vitesse de croisiere
            if ecart > 35 or abs((arrivee - eta).total_seconds()) / 60 > 45:
                continue
            dest = self.destination(ind)
            if dest and dest != "LSGG":
                continue
            bons.append((dest == "LSGG", x, p))
        surs = [b for b in bons if b[0]]
        if len(surs) == 1 or (len(bons) == 1):
            _, x, p = (surs or bons)[0]
            return x, p
        return None                           # plusieurs possibles : on attend qu'ils se separent

    def lire_aero(self):
        q = urllib.parse.urlencode({"type": "General_Aviation", "max_pages": 3})
        j = get_json(f"{AERO}/airports/LSGG/flights/scheduled_arrivals?{q}", {"x-apikey": os.environ["AEROAPI_KEY"]})
        evs = []
        for a in j["scheduled_arrivals"]:
            eta = temps(a.get("estimated_on") or a.get("scheduled_on") or a.get("estimated_in"))
            if not eta:
                continue
            o = a.get("origin") or {}
            prevu = temps(a.get("scheduled_on")) or eta
            evs.append({"id": f"{norm(a.get('ident'))}|{prevu.astimezone(TZ):%Y-%m-%d}", "src": "aero",
                        "vol": a.get("ident"), "indicatif": a.get("ident_icao") or a.get("ident"),
                        "immat": a.get("registration"), "icao": a.get("aircraft_type"), "type": a.get("aircraft_type"),
                        "orig": o.get("city") or o.get("name") or o.get("code"), "eta": eta.isoformat(),
                        "annule": bool(a.get("cancelled")), "decolle": bool(a.get("actual_off"))})
        return evs

    def plans_de_vol(self):
        if not os.environ.get("AEROAPI_KEY") or not 5 <= self.local.hour <= 20:
            return []
        dernier = temps(self.etat.get("aero_dernier"))
        if dernier and self.now - dernier < timedelta(minutes=110):
            return []
        if not self.compter("aero", 3, MAX_PAGES_AERO):
            print("Garde-fou FlightAware atteint")
            return []
        self.etat["aero_dernier"] = self.now.isoformat()
        return self.source("FlightAware (plans de vol)", self.lire_aero) or []

    def position(self, a):
        """Position exploitable d'un avion en vol, sinon None."""
        alt = a.get("alt_baro")
        if "lat" not in a or "lon" not in a or not isinstance(alt, (int, float)) or (a.get("gs") or 0) < 100:
            return None
        d = distance(a["lat"], a["lon"])
        return {"alt": int(alt), "dist": round(d), "gs": round(a["gs"]), "la": a["lat"], "lo": a["lon"],
                "eta": self.now + timedelta(minutes=d / a["gs"] * 60 + 8)}

    def direct(self, quoi, tous=False, **champs):
        """Positions en direct. tous=True : combine tous les reseaux qui repondent (un avion vu
        par un seul reseau n'est pas perdu). Sinon : premier reseau qui voit l'avion cherche."""
        # Repartit les requetes entre les reseaux (chacun limite le nombre d'appels par minute).
        self.tour_reseau += 1
        ordre = SOURCES_DIRECT[self.tour_reseau % len(SOURCES_DIRECT):] + SOURCES_DIRECT[:self.tour_reseau % len(SOURCES_DIRECT)]
        erreurs, fusion, ok = [], {}, []
        maintenant = time.monotonic()
        for nom, base, chemins in ordre:
            if nom in self.bloques:
                continue
            if self.en_pause.get(nom, 0) > maintenant:
                erreurs.append(f"{nom} en pause")
                continue
            try:
                j = get_json(base + chemins[quoi].format(**champs))
            except ErreurSource as e:
                erreurs.append(f"{nom} {e}")
                if "403" in str(e) or "401" in str(e):
                    self.bloques.add(nom)          # refuse : on ne reessaie pas pendant ce passage
                elif "429" in str(e):
                    self.en_pause[nom] = maintenant + 90   # trop de requetes : on le laisse souffler 90 s
                continue
            ok.append(nom)
            ac = j.get("ac") or j.get("aircraft") or []
            if not tous and ac:
                self.etat["direct_ok"] = nom
                return ac
            for a in ac:
                h = (a.get("hex") or "").lower()
                if h and (h not in fusion or (a.get("seen_pos") or 99) < (fusion[h].get("seen_pos") or 99)):
                    fusion[h] = a
        if not ok:
            raise ErreurSource(", ".join(erreurs))
        self.etat["direct_ok"] = ok[0]
        if tous and quoi == "point":
            self.reseaux = ok
        return list(fusion.values())

    @staticmethod
    def vers_gva(a, p):
        """Avion qui semble arriver a GVA, virages d'approche compris."""
        if p["dist"] < 3 or a.get("category") == "A7" or a.get("track") is None:
            return False
        if p["dist"] <= 160 and sur_star(a, p):
            return True                       # il suit une arrivee publiee de Geneve
        vz = a.get("baro_rate") or a.get("geom_rate") or 0
        if vz > 300 or p["alt"] > 400 * p["dist"] + 6000:   # monte, ou trop haut pour se poser ici
            return False
        ecart = abs((a["track"] - cap_vers_gva(p["la"], p["lo"]) + 180) % 360 - 180)
        proche = p["dist"] <= 30
        if not proche and p["alt"] > 330 * p["dist"] + 2000:  # trop haut pour descendre jusqu'a GVA
            return False
        # Un autre aeroport nettement mieux aligne et compatible avec l'altitude : l'avion va plutot la-bas.
        if not (proche and (p["dist"] <= 12 or ecart <= 30)):
            lim, marge = (15, 30) if proche else (25, 10)
            for code, (la2, lo2) in AEROPORTS.items():
                if code == "LSGG":
                    continue
                d2 = distance(p["la"], p["lo"], la2, lo2)
                e2 = abs((a["track"] - cap_vers_gva(p["la"], p["lo"], la2, lo2) + 180) % 360 - 180)
                if e2 <= lim and e2 + marge < ecart and p["alt"] <= 330 * d2 + 2000:
                    return False
        if proche:                                            # approche finale et vent arriere
            return p["alt"] < 13000 and ecart <= 120
        if p["dist"] <= 70:                                   # arrivees (STAR) avec virages
            return ecart <= 60 and (vz < -300 or p["alt"] < 16000)
        return ecart <= 25 and vz < -300 and p["dist"] <= 160  # debut de descente

    @staticmethod
    def au_sol_gva(a):
        """'au sol' ou 'roulage' si l'avion est sur l'aeroport de GVA, sinon None."""
        if "lat" not in a or "lon" not in a or distance(a["lat"], a["lon"]) > 2.5:
            return None
        alt, gs = a.get("alt_baro"), a.get("gs") or 0
        if not (alt == "ground" or (isinstance(alt, (int, float)) and alt < 2000)) or gs > 50:
            return None
        return "roulage" if gs >= 4 else "au sol"

    def route(self, indicatif):
        """Route publiee pour cet indicatif (base adsbdb) : depart et arrivee, avec coordonnees.
        Gardee en memoire 1 jour. None si inconnue ou source indisponible."""
        ind = norm(indicatif)
        if not re.match(r"[A-Z]{3}[0-9]", ind):
            return None                       # vols prives ou militaires : pas de route publiee
        routes, jour = self.etat.setdefault("routes", {}), f"{self.local:%Y-%m-%d}"
        if ind in routes and routes[ind][1] == jour:
            v = routes[ind][0]
            return v if isinstance(v, dict) or v is None else {"dest": v}
        try:
            code, corps = http(f"https://api.adsbdb.com/v0/callsign/{ind}")
            fr = json.loads(corps or b"{}").get("response") if code == 200 else None
            fr = (fr or {}).get("flightroute") if isinstance(fr, dict) else None
        except (ErreurSource, ValueError, AttributeError):
            return None                       # source indisponible : on ne tranche pas
        if isinstance(fr, dict):
            o, d = fr.get("origin") or {}, fr.get("destination") or {}
            v = {"dest": d.get("icao_code"), "orig": o.get("icao_code"), "ville": o.get("municipality"),
                 "la": o.get("latitude"), "lo": o.get("longitude")}
        else:
            v = None
        routes[ind] = [v, jour]
        return v

    def destination(self, indicatif):
        """Destination OACI connue pour cet indicatif, ou None."""
        r = self.route(indicatif)
        return r.get("dest") if r else None

    def adsbx(self):
        """ADS-B Exchange (payant, via RapidAPI) : voit des avions que les reseaux gratuits ratent,
        surtout au sol a GVA. Interroge au plus toutes les 5 min, et jamais plus de `adsbx_par_jour`
        requetes par jour ni `adsbx_par_mois` par mois (garde-fou contre tout depassement)."""
        cle = os.environ.get("RAPIDAPI_KEY")
        if not cle or not self.cfg.get("adsbx", True):
            return []
        dernier = temps(self.etat.get("adsbx_dernier"))
        if dernier and self.now - dernier < timedelta(minutes=self.cfg.get("adsbx_minutes", 5)):
            return getattr(self, "adsbx_vus", [])
        jour = self.etat.get("adsbx_jour") or ["", 0]
        if jour[0] != f"{self.local:%Y-%m-%d}":
            jour = [f"{self.local:%Y-%m-%d}", 0]
        if jour[1] >= self.cfg.get("adsbx_par_jour", 280) or \
                not self.compter("adsbx", 1, self.cfg.get("adsbx_par_mois", 8500)):
            return []
        jour[1] += 1
        self.etat["adsbx_jour"], self.etat["adsbx_dernier"] = jour, self.now.isoformat()
        j = get_json(f"https://adsbexchange-com1.p.rapidapi.com/v2/lat/{LAT}/lon/{LON}/dist/250/",
                     {"X-RapidAPI-Key": cle, "X-RapidAPI-Host": "adsbexchange-com1.p.rapidapi.com"})
        self.adsbx_vus = j.get("ac") or []
        return self.adsbx_vus

    def prevu_pour(self, ind, eta):
        """Vol du programme officiel (arrivee a GVA) qui correspond a cet avion : meme indicatif, ou
        meme compagnie avec une heure d'arrivee a 40 min pres. (cle, vol) ou (None, None)."""
        n = norm(ind)
        if not re.match(r"[A-Z]{3}", n):
            return None, None
        meilleur = None
        for k, a in self.etat["a_venir"].items():
            if k.startswith("D-") or not a.get("indicatif"):
                continue
            ecart = abs((temps(a["eta"]) - eta).total_seconds()) / 60
            if norm(a["indicatif"]) == n and ecart <= 240:
                return k, a
            if norm(a["indicatif"])[:3] == n[:3] and ecart <= 40 and (not meilleur or ecart < meilleur[0]):
                meilleur = (ecart, k, a)
        return (meilleur[1], meilleur[2]) if meilleur else (None, None)

    def lire_autour(self):
        evs, self.sol = [], []
        self.vus = self.direct("point", tous=True, la=LAT, lo=LON, r=250)
        connus = {(a.get("hex") or "").lower() for a in self.vus}
        try:
            extra = self.adsbx()
        except ErreurSource as e:
            print("ADS-B Exchange :", e)
            extra = []
        self.vus += [a for a in extra if (a.get("hex") or "").lower() not in connus]
        for a in self.vus:
            statut = self.au_sol_gva(a)
            if statut:
                self.sol.append((a, statut))
                continue
            p = self.position(a)
            if p and self.vers_gva(a, p):
                self.noter_piste(a, p)
            if not p or not self.vers_gva(a, p):
                continue
            ind = (a.get("flight") or "").strip()
            dest = self.destination(ind) if ind else None
            if p["dist"] > 15 and dest and dest != "LSGG":
                continue                      # route connue vers un autre aeroport
            k, prevu = self.prevu_pour(ind, p["eta"])
            evs.append({"id": f"{a['hex'].upper()}|{p['eta'].astimezone(TZ):%Y-%m-%d}", "src": "live", "vol": ind or None,
                        "indicatif": ind or None, "immat": a.get("r"), "hex": a["hex"], "icao": a.get("t"),
                        "type": a.get("desc") or a.get("t"), "mil": bool(int(a.get("dbFlags") or 0) & 1),
                        "eta": p["eta"].isoformat(), "alt": p["alt"], "dist": p["dist"], "gs": p["gs"], "decolle": True,
                        "probable": not (prevu or dest == "LSGG"), "star": sur_star(a, p)})
            if prevu:                         # c'est un vol du programme : arrivee a GVA certaine
                evs[-1].update(id=k, vol=prevu.get("vol") or ind, cie=prevu.get("cie"),
                               cie_code=prevu.get("cie_code"), orig=prevu.get("orig"), programme=True)
        return evs

    def chasse_livrees(self, combien=4):
        """Cherche les avions en livree speciale partout dans le monde (quelques-uns a chaque minute,
        toute la liste en 15 min environ). Des qu'un de ces avions est la ou part un vol prevu pour
        GVA (au sol, ou en route vers cet aeroport), il est annonce sur ce vol, des heures avant."""
        liste = self.immats_livrees
        if not liste:
            return []
        ch = self.etat.setdefault("chasse", {"i": 0})
        i, evs = ch.get("i", 0) % len(liste), []
        ch["i"] = i + combien
        a_venir = [(k, a) for k, a in self.etat["a_venir"].items() if not k.startswith("D-")
                   and not a.get("vu") and a.get("indicatif")
                   and self.now + timedelta(minutes=30) < temps(a["eta"]) < self.now + timedelta(hours=16)]
        for reg in (liste[(i + j) % len(liste)] for j in range(min(combien, len(liste)))):
            time.sleep(0.4)
            try:
                trouves = [x for x in self.direct("reg", v=urllib.parse.quote(reg)) if norm(x.get("r")) == norm(reg)]
            except ErreurSource:
                continue
            if not trouves or "lat" not in trouves[0]:
                continue
            x = trouves[0]
            ind, p = (x.get("flight") or "").strip(), self.position(x)
            base = {"immat": x.get("r"), "hex": x.get("hex"), "icao": x.get("t"), "type": x.get("desc") or x.get("t")}
            rt = self.route(ind) if ind else None
            vol = self.vol_en_cours(x, p) if p else None
            if vol:                                                # il vole en ce moment vers GVA
                k, a = vol
                evs.append(dict(base, id=k, src="live", vol=a.get("vol") or ind, indicatif=a.get("indicatif") or ind,
                                cie=a.get("cie"), cie_code=a.get("cie_code"), orig=a.get("orig"), decolle=True,
                                programme=True, eta=p["eta"].isoformat() if p["alt"] > 20000 else a["eta"],
                                alt=p["alt"], dist=p["dist"], gs=p["gs"]))
                continue
            meilleur = None
            if not self.cfg.get("annonces_devinees", False):
                continue                      # seulement les vols reellement en route pour GVA
            grp = groupe(famille(base["type"]))
            for k, a in (a_venir if ind else []):
                if norm(a["indicatif"])[:3] != norm(ind)[:3]:
                    continue                                       # pas la meme compagnie
                if not a.get("type") or groupe(famille(a["type"])) != grp:
                    continue                                       # ce vol est prevu avec un autre type d'avion
                o = self.route(a["indicatif"])
                if not o or not isinstance(o.get("la"), (int, float)):
                    continue
                meme_depart = sum(1 for k2, a2 in a_venir if norm(a2["indicatif"])[:3] == norm(ind)[:3]
                                  and (self.route(a2["indicatif"]) or {}).get("orig") == o.get("orig"))
                if meme_depart >= 3:
                    continue                                       # base de la compagnie : trop d'avions possibles
                eta = temps(a["eta"])
                loin = distance(x["lat"], x["lon"], o["la"], o["lo"])
                sur_place = loin <= 8 and (not p or p["alt"] < 3000) and eta - self.now < timedelta(hours=12)
                en_route = p and rt and rt.get("dest") == o.get("orig") and \
                    self.now + timedelta(minutes=loin / max(p["gs"], 200) * 60 + 45) < eta
                if (sur_place or en_route) and (not meilleur or eta < temps(meilleur[1]["eta"])):
                    ville = o.get("ville") or a.get("orig") or o.get("orig")
                    meilleur = (k, a, f"il est à {ville}, d'où part ce vol" if sur_place
                                else f"il vole vers {ville}, d'où part ce vol")
            if meilleur:
                k, a, ou = meilleur
                evs.append(dict(base, id=k, src="prevision", vol=a.get("vol"), indicatif=a["indicatif"],
                                cie=a.get("cie"), cie_code=a.get("cie_code"), orig=a.get("orig"),
                                eta=a["eta"], possible=True, ou=ou))
        return evs

    def vol_en_cours(self, x, p):
        """Vol du programme pour GVA que cet avion est en train de faire, ou None. Sur a coup sur :
        meme compagnie, meme type d'avion, heure d'arrivee coherente (45 min pres), cap vers Geneve,
        et l'avion se trouve sur le trajet entre l'aeroport de depart de ce vol et Geneve."""
        ind = norm(x.get("flight"))
        if not re.match(r"[A-Z]{3}", ind) or x.get("track") is None:
            return None
        ecart = abs((x["track"] - cap_vers_gva(p["la"], p["lo"]) + 180) % 360 - 180)
        if ecart > 35:
            return None
        arrivee = self.now + timedelta(minutes=p["dist"] / 440 * 60 + 15)
        grp = groupe(famille(x.get("desc") or x.get("t")))
        bons = []
        for k, a in self.etat["a_venir"].items():
            if k.startswith("D-") or not a.get("indicatif") or norm(a["indicatif"])[:3] != ind[:3]:
                continue
            if abs((temps(a["eta"]) - arrivee).total_seconds()) / 60 > 45:
                continue
            if a.get("type") and grp and groupe(famille(a["type"])) != grp:
                continue
            if norm(a["indicatif"]) != ind:
                o = self.route(a["indicatif"])
                if not o or not isinstance(o.get("la"), (int, float)):
                    continue
                total = distance(o["la"], o["lo"])
                via = distance(o["la"], o["lo"], p["la"], p["lo"]) + p["dist"]
                if via > total * 1.15 + 20:
                    continue                  # pas sur le trajet de ce vol
            bons.append((k, a))
        return bons[0] if len(bons) == 1 else None

    def lire_loin(self):
        """Avions militaires (et speciaux jusqu'a 250 NM) qui volent droit vers GVA, jusqu'a
        `loin_max_nm` (550 NM, environ 1 h 15 avant l'arrivee). Pour eviter les parasites :
        - il doit etre en croisiere ou en montee (pas en descente vers un autre aeroport) ;
        - il doit garder le cap sur Geneve pendant au moins 8 min (3 positions qui se rapprochent) ;
        - des qu'il tourne ou commence a descendre loin de GVA : message ↪️ et fin du suivi."""
        avions = {(a.get("hex") or "").lower(): a for a in getattr(self, "vus", [])}
        try:
            for a in self.direct("mil", tous=True):
                avions.setdefault((a.get("hex") or "").lower(), a)
        except ErreurSource:
            if not avions:
                raise
        loin, evs = self.etat.setdefault("loin", {}), []
        lmax = self.cfg.get("loin_max_nm", 550)
        en_attente = {(s.get("hex") or "").lower(): s for s in self.etat["suivis"].values()
                      if s.get("lointain") and not s.get("confirme") and not s.get("fini")}
        for h, a in avions.items():
            p = self.position(a)
            if not h or not p or a.get("track") is None:
                continue
            ecart = abs((a["track"] - cap_vers_gva(p["la"], p["lo"]) + 180) % 360 - 180)
            vz = a.get("baro_rate", a.get("geom_rate")) or 0
            descend_ailleurs = vz < -800 and p["dist"] > 120 and p["alt"] < 30000
            if h in en_attente and p["dist"] > 30 and (ecart > 35 or descend_ailleurs):
                en_attente[h]["devie"] = True             # il tourne ou descend ailleurs : pas pour GVA
                loin.pop(h, None)
                continue
            cote = p["dist"] * math.sin(math.radians(min(ecart, 90)))
            if not 150 <= p["dist"] <= lmax or ecart > 15 or cote > 20 or descend_ailleurs \
                    or (p["alt"] < 15000 and vz < 500):
                loin.pop(h, None)
                continue
            ind = (a.get("flight") or "").strip()
            ev = {"id": f"{h.upper()}|{p['eta'].astimezone(TZ):%Y-%m-%d}", "src": "loin", "vol": ind or None,
                  "indicatif": ind or None, "immat": a.get("r"), "hex": h, "icao": a.get("t"),
                  "type": a.get("desc") or a.get("t"), "mil": bool(int(a.get("dbFlags") or 0) & 1),
                  "eta": p["eta"].isoformat(), "alt": p["alt"], "dist": p["dist"], "gs": p["gs"],
                  "decolle": True, "probable": True, "lointain": True}
            if not self.raisons(dict(ev)):
                continue
            vues = [v for v in loin.get(h, []) if isinstance(v, list)
                    and self.now - temps(v[1]) < timedelta(minutes=25)]
            if vues and vues[-1][0] - p["dist"] < 1:
                vues = []                                 # il ne se rapproche pas : on recommence
            vues.append([p["dist"], self.now.isoformat()])
            loin[h] = vues if len(vues) <= 6 else [vues[0]] + vues[-5:]
            if len(vues) < 3 or self.now - temps(vues[0][1]) < timedelta(minutes=8):
                continue                                  # attendre qu'il garde le cap au moins 8 min
            dest = self.destination(ind)
            if dest and dest != "LSGG":
                continue
            evs.append(ev)
        return evs

    def meteo(self):
        """Vent et piste en service a GVA (METAR), garde 20 min. Piste vue sur les atterrissages
        recents en priorite, sinon deduite du vent."""
        m = self.etat.get("meteo") or {}
        if not m or self.now - temps(m["quand"]) > timedelta(minutes=20):
            try:
                j = get_json("https://aviationweather.gov/api/data/metar?ids=LSGG&format=json")
                o = j[0] if isinstance(j, list) and j else {}
                m = {"quand": self.now.isoformat(), "wdir": o.get("wdir"), "wspd": o.get("wspd"),
                     "wgst": o.get("wgst"), "temp": o.get("temp"), "raw": o.get("rawOb")}
                self.etat["meteo"] = m
            except (ErreurSource, ValueError, KeyError, TypeError):
                if not m:
                    return None
        vue = self.etat.get("piste_vue")
        if vue and self.now - temps(vue[1]) < timedelta(minutes=40):
            piste, comment = vue[0], "vue sur les derniers atterrissages"
        elif isinstance(m.get("wdir"), (int, float)) and (m.get("wspd") or 0) >= 4:
            piste = "22" if math.cos(math.radians(m["wdir"] - 224)) >= 0 else "04"
            comment = "d'après le vent"
        else:
            piste, comment = "22", "probable, vent faible"
        vent = "calme" if not m.get("wspd") else (
            f"{'variable' if m.get('wdir') == 'VRB' else str(m.get('wdir')) + '°'} {m['wspd']} kt"
            + (f", rafales {m['wgst']} kt" if m.get("wgst") else ""))
        temp = f", {m['temp']:.0f} °C" if isinstance(m.get("temp"), (int, float)) else ""
        return f"🌬️ Piste {piste} ({comment}) · vent {vent}{temp}"

    def noter_piste(self, a, p):
        """Avion en finale sur GVA : memorise la piste utilisee."""
        if p["dist"] <= 8 and p["alt"] < 4500 and a.get("track") is not None:
            t = a["track"] % 360
            if abs((t - 44 + 180) % 360 - 180) <= 20:
                self.etat["piste_vue"] = ["04", self.now.isoformat()]
            elif abs((t - 224 + 180) % 360 - 180) <= 20:
                self.etat["piste_vue"] = ["22", self.now.isoformat()]

    def actualites(self):
        """Toutes les 2 h : articles recents sur des visites officielles et sommets a Geneve."""
        n = self.etat.setdefault("news", {"quand": "2000-01-01T00:00:00+00:00", "vus": {}})
        if self.now - temps(n["quand"]) < timedelta(hours=2):
            return
        n["quand"] = self.now.isoformat()
        mots = re.compile(self.cfg.get("actu_mots", r"visite|sommet|summit|délégation|chef d'État|président|premier ministre|roi |reine |prince|ministre|state visit|official visit"), re.I)
        nouveaux = []
        for q in self.cfg.get("actu_recherches", []):
            url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(q + " when:3d")
                   + "&hl=fr&gl=CH&ceid=CH:fr")
            try:
                code, corps = http(url)
                if code != 200:
                    continue
                import xml.etree.ElementTree as ET
                items = ET.fromstring(corps).iter("item")
            except (ErreurSource, Exception):
                continue
            for it in items:
                titre, lien = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
                cle = norm(titre)[:80]
                if not titre or cle in n["vus"] or not mots.search(titre) or not re.search(r"gen[eè]v|geneva|genf|ginevra", titre, re.I):
                    continue
                n["vus"][cle] = self.now.isoformat()
                nouveaux.append((titre, lien))
        for titre, lien in nouveaux[:5]:
            h = lambda x: html.escape(x, quote=False)
            self.message(f"<b>📰 À SURVEILLER À GENÈVE</b>\n{h(titre)}\n🔗 <a href=\"{h(lien)}\">Lire l'article</a>"
                         "\n<i>Une visite ou un sommet peut amener des avions d'État ou militaires.</i>")
        lim = (self.now - timedelta(days=10)).isoformat()
        n["vus"] = {k: v for k, v in n["vus"].items() if v >= lim}

    def suivre_en_vol(self):
        """Cherche en direct les vols deja signales."""
        proches = [s for s in self.etat["suivis"].values() if not s.get("fini") and s.get("sens") != "depart"
                   and temps(s["eta"]) - self.now < timedelta(hours=14)]
        trouves = {}
        for route, champ, cle in (("callsign", "indicatif", "flight"), ("reg", "immat", "r")):
            v = sorted({norm(s.get(champ)) if champ == "indicatif" else (s.get(champ) or "").strip().upper()
                        for s in proches} - {""})[:12]
            for x in v:
                time.sleep(1.1)
                for a in self.direct(route, v=urllib.parse.quote(x)):
                    p = self.position(a)
                    if p:
                        trouves[route, norm(a.get(cle))] = (a, p)
        for s in proches:
            par_ind = trouves.get(("callsign", norm(s.get("indicatif"))))
            a, p = par_ind or trouves.get(("reg", norm(s.get("immat"))), (None, None))
            if not p:
                continue
            decalage = (p["eta"] - temps(s["eta"])).total_seconds() / 60
            if not -90 <= decalage <= (240 if par_ind else 90):
                continue                      # c'est un autre vol du meme avion
            s.update(alt=p["alt"], dist=p["dist"], gs=p["gs"], decolle=True, vu=self.now.isoformat())
            s["immat"] = s.get("immat") or a.get("r")
            s["hex"] = s.get("hex") or a.get("hex")
            if p["alt"] > 20000 or p["dist"] < 150:
                s["eta"] = p["eta"].isoformat()

    # ---------- suivi et alertes ----------
    def retrouver(self, ev):
        if ev["id"] in self.etat["suivis"]:
            return ev["id"]
        for k, s in self.etat["suivis"].items():
            if s.get("sens") == ev.get("sens") and abs(temps(s["eta"]) - temps(ev["eta"])) < timedelta(hours=4) and any(
                    norm(ev.get(c)) and norm(ev.get(c)) == norm(s.get(c)) for c in ("immat", "indicatif", "hex")):
                return k
        return None

    def integrer(self, evs):
        for ev in evs:
            r, k = self.raisons(ev), self.retrouver(ev)
            s = self.etat["suivis"].get(k) if k else None
            if s is None:
                if r and not ev.get("annule") and not ev.get("arrive") and temps(ev["eta"]) > self.now:
                    ev.update(raisons=r, verif=self.now.isoformat())
                    self.etat["suivis"][ev["id"]] = ev
                continue
            if s.get("fini"):
                continue
            if s.get("possible") and ev["src"] == "live" and norm(ev.get("immat")):
                if norm(ev["immat"]) != norm(s.get("immat")):
                    s["autre"], s["raisons"] = True, r     # finalement un autre avion fait ce vol
                s["possible"] = False
            if ev["src"] == "prevision" and not s.get("decolle") and s.get("sens") != "depart":
                s["possible"], s["ou"] = True, ev.get("ou")
            if ev["src"] == "adb" and s["src"] == "adb" and s.get("envoi") and ev.get("type") and not r:
                s["type"], s["normal"] = ev["type"], True
            if ev.get("star"):
                s["star"] = ev["star"]
            if ev.get("programme") or (ev["src"] == "live" and ev.get("probable") is False):
                s["probable"] = False
                for c in ("vol", "cie", "cie_code", "orig"):
                    if ev.get(c):
                        s[c] = ev[c]
                s["programme"] = s.get("programme") or bool(ev.get("programme"))
            for c in ("immat", "hex", "type", "icao", "orig", "alt", "dist", "gs"):
                if ev.get(c) is not None and not (c == "type" and s.get("type") and ev["src"] != s["src"]):
                    s[c] = ev[c]
            s["annule"] = ev.get("annule", False)
            if ev["src"] == "live" and s.get("lointain"):
                s["confirme"] = True
            s["decolle"] = s.get("decolle") or ev.get("decolle", False)
            if not (ev["src"] == "adb" and s.get("vu")):
                s["eta"] = ev["eta"]
            s["verif"] = self.now.isoformat()
            if ev["src"] == s["src"] and not r and s.get("raisons") and not s.get("normal") and \
                    all(g == "Modèle inhabituel" for g, _ in s["raisons"]):
                s["fini"] = True                      # n'est plus considere comme inhabituel
                continue
            if ev["src"] == s["src"] and r:
                s["raisons"] = r
            else:
                genres = {g for g, _ in s["raisons"]}
                s["raisons"] += [x for x in r if x[0] not in genres]

    def revoir_suivis(self):
        """Fait taire les vols signales avec d'anciennes regles qui ne tiennent plus."""
        for k, s in self.etat["suivis"].items():
            if s.get("fini"):
                continue
            genres = {g for g, _ in s.get("raisons") or []}
            if genres == {"Modèle inhabituel"} and not s.get("normal") and \
                    not self.habitude(dict(s, id=s.get("id") or k))[0]:
                s["fini"] = True
            elif s.get("ou") and not self.cfg.get("annonces_devinees", False):
                s["fini"] = True                      # vient d'une ancienne devinette
            elif s.get("possible") and not s.get("decolle"):
                a = self.etat["a_venir"].get(k) or {}
                if not self.cfg.get("annonces_devinees", False) or not a.get("type") or groupe(famille(a["type"])) != groupe(famille(s.get("type"))):
                    s["fini"] = True

    def alerter(self):
        self.revoir_suivis()
        for s in self.etat["suivis"].values():
            if s.get("fini"):
                continue
            eta, titre = temps(s["eta"]), None
            depart = eta - timedelta(minutes=self.cfg["marge_minutes"])
            e = s.get("envoi")
            if e is None:
                titre = "🛫 DÉPART PRÉVU DE GVA" if s.get("sens") == "depart" else \
                    "🔭 SE DIRIGE VERS GVA (encore loin, à confirmer)" if s.get("lointain") else \
                    "🔮 AVION SPÉCIAL ANNONCÉ SUR CE VOL" if s.get("possible") else \
                    "🟢 EN VOL VERS GVA" if s.get("decolle") else "📅 PRÉVU À GVA"
                if eta <= self.now or s.get("annule"):
                    s["fini"] = True
                    continue
            elif s.get("annule"):
                titre = "❌ ANNULÉ"
            elif s.get("autre") and not e.get("autre"):
                titre = "↩️ FINALEMENT UN AUTRE AVION FAIT CE VOL" if not s.get("raisons") else "🔎 AUTRE AVION SPÉCIAL"
            elif s.get("devie") and not e.get("devie"):
                titre = "↪️ FINALEMENT PAS POUR GVA (il a changé de cap)"
            elif s.get("confirme") and not e.get("confirme"):
                titre = "🟢 CONFIRMÉ : EN APPROCHE DE GVA"
            elif s.get("normal"):
                titre = "↩️ PLUS SPÉCIAL : l'avion prévu a changé"
            elif eta < self.now - timedelta(minutes=30):
                s["fini"] = True
                continue
            elif s.get("sens") != "depart" and s.get("decolle") and not e["decolle"]:
                titre = "🟢 EN VOL VERS GVA"
            elif not s.get("probable") and abs(eta - temps(e["eta"])) >= timedelta(minutes=30):
                titre = "🕐 HORAIRE MODIFIÉ"
            elif norm(s.get("immat")) and norm(s.get("immat")) != norm(e["immat"]):
                titre = "🔎 IMMAT CONNUE"
            elif not e["rappel"] and depart - timedelta(minutes=45) <= self.now < depart and \
                    self.now - temps(e["quand"]) > timedelta(hours=3):
                titre = "🚗 BIENTÔT L'HEURE DE PARTIR"
            if not titre and e and s.get("sens") != "depart" and s.get("decolle") and s.get("alt") is not None \
                    and not (s.get("lointain") and not s.get("confirme")):
                reste = (eta - self.now).total_seconds() / 60
                faits = s.setdefault("points", [])
                dus = [x for x in (60, 30, 10) if reste <= x and x not in faits]
                if dus:
                    faits.extend(dus)
                    if self.now - temps(e["quand"]) > timedelta(minutes=8) and reste > 4:
                        titre = f"📍 ARRIVÉE DANS {int(reste)} MIN"
            if not titre:
                continue
            if self.envoyer(titre, s, eta, depart):
                s["fini"] = s.get("fini") or bool(s.get("devie"))
                s["envoi"] = {"eta": s["eta"], "immat": s.get("immat"), "decolle": bool(s.get("decolle")),
                              "confirme": bool(s.get("confirme")), "devie": bool(s.get("devie")),
                              "autre": bool(s.get("autre")),
                              "quand": self.now.isoformat(),
                              "rappel": bool(e and e["rappel"]) or depart - timedelta(minutes=45) <= self.now}
                if s.get("annule") or s.get("normal") or (s.get("autre") and not s.get("raisons")):
                    s["fini"] = True

    @staticmethod
    def liens(s):
        """Liens cliquables vers l'avion : Flightradar24 (immat ou vol) et ADS-B Exchange (position exacte)."""
        out = []
        immat, vol, hx = norm(s.get("immat")), norm(s.get("vol")), (s.get("hex") or "").lower()
        if s.get("immat") and len(immat) > 3:
            out.append(f'<a href="https://www.flightradar24.com/data/aircraft/{urllib.parse.quote(s["immat"].strip().lower())}">Flightradar24</a>')
        elif re.match(r"[A-Z0-9]{2}[0-9]+$", vol):
            out.append(f'<a href="https://www.flightradar24.com/data/flights/{vol.lower()}">Flightradar24</a>')
        if re.match(r"[0-9a-f]{6}$", hx):
            out.append(f'<a href="https://globe.adsbexchange.com/?icao={hx}">ADS-B Exchange</a>')
        return "🗺️ Voir l'avion : " + " · ".join(out) if out else None

    def quand(self, d):
        l = d.astimezone(TZ)
        ecart = (l.date() - self.local.date()).days
        return {0: "aujourd'hui", 1: "demain"}.get(ecart, f"{l:%d.%m}") + f" {l:%H:%M}"

    def texte(self, titre, s, eta, depart):
        h = lambda x: html.escape(str(x), quote=False)
        l = [f"<b>{titre}</b>"]
        l += [f"⭐ <b>{h(g)}</b>" + (f" : {h(d)}" if d else "") for g, d in s["raisons"]] if not s.get("normal") else []
        l += ["", f"✈️ {h(s.get('type') or 'modèle inconnu')}",
              f"🔖 Immat : <b>{h(s.get('immat') or 'pas encore connue')}</b>"]
        vol = " ".join(x for x in (s.get("cie"), s.get("vol")) if x)
        if vol:
            l.append(f"🎫 {h(vol)}")
        if s.get("orig"):
            l.append(f"🛫 Depuis {h(s['orig'])}")
        if s.get("dest"):
            l.append(f"🛬 Vers {h(s['dest'])}")
        if s.get("annule") or s.get("normal"):
            return "\n".join(l)
        dep = s.get("sens") == "depart"
        l.append((f"🕐 Départ de GVA : <b>{self.quand(eta)}</b>" if dep else f"🕐 ETA GVA : <b>{self.quand(eta)}</b>")
                 + (" (estimée)" if s.get("probable") else ""))
        if depart > self.now:
            l.append(f"🚗 Pars avant <b>{self.quand(depart)}</b>")
        else:
            l.append(f"🚗 <b>PARS MAINTENANT</b> : {'départ' if dep else 'arrivée'} "
                     f"dans {max(0, int((eta - self.now).total_seconds() // 60))} min")
        if eta - self.now < timedelta(hours=6):
            try:
                mt = self.meteo()
            except Exception:
                mt = None
            if mt:
                l.append(h(mt))
        lien = self.liens(s)
        if dep:
            if lien:
                l.append(lien)
            l.append(f"<i>Vérifié {self.quand(temps(s['verif']))}</i>")
            return "\n".join(l)
        l.append(f"📈 Altitude : {s['alt']:,} ft, à {s['dist']} NM, {s['gs']} kt".replace(",", "'", 1)
                 if s.get("alt") is not None else "📈 Altitude : pas encore de position reçue")
        if s.get("possible") and not s.get("decolle"):
            l.append(f"❔ Annoncé d'après la position de l'avion : {h(s.get('ou') or '')}. "
                     "Confirmation au décollage.")
        if s.get("programme") or (s.get("src") == "adb" and s.get("sens") != "depart"):
            l.append("✅ <b>Vol programmé pour Genève : arrivée certaine</b>")
        if s.get("star"):
            l.append(f"🛬 Sur une arrivée de Genève : STAR {h(s['star'])}")
        if s.get("programme") or s.get("src") == "adb" or s.get("star"):
            pass
        elif s.get("lointain") and not s.get("confirme"):
            l.append("❔ Destination devinée d'après son cap : il vole droit vers Genève")
        elif s.get("probable"):
            l.append("❔ Destination devinée d'après la trajectoire")
        if lien:
            l.append(lien)
        l.append(f"<i>Vérifié {self.quand(temps(s.get('vu') or s['verif']))}</i>")
        return "\n".join(l)

    def photo(self, s):
        immat, hx = s.get("immat"), s.get("hex")
        essais = [f"https://api.planespotters.net/pub/photos/reg/{urllib.parse.quote(immat)}"] if immat else []
        essais += [f"https://api.planespotters.net/pub/photos/hex/{hx}"] if hx else []
        for u in essais:
            try:
                p = get_json(u)["photos"][0]
                return p["thumbnail_large"]["src"], p["photographer"], p["link"]
            except (ErreurSource, KeyError, IndexError, TypeError):
                pass
        for q in ([f"r={urllib.parse.quote(immat)}"] if immat else []) + ([f"m={hx}"] if hx else []):
            try:
                p = get_json(f"https://airport-data.com/api/ac_thumb.json?{q}&n=1")["data"][0]
                return p["image"], p["photographer"], p["link"]
            except (ErreurSource, KeyError, IndexError, TypeError):
                pass
        return None

    def telegram(self, methode, **champs):
        try:
            code, corps = http(f"https://api.telegram.org/bot{os.environ.get('TELEGRAM_TOKEN', '')}/{methode}",
                               data=urllib.parse.urlencode({"chat_id": os.environ.get("TELEGRAM_CHAT_ID", ""),
                                                            "parse_mode": "HTML", **champs}).encode())
        except ErreurSource as e:
            code = str(e)
        if code != 200:
            print(f"Telegram {methode} : {code}")
        return code == 200

    def discord(self, texte, photo=None):
        """Titre en message (visible dans la notification), details et photo dans l'encadre."""
        t = re.sub(r'<a href="([^"]*)">(.*?)</a>', r"[\2](\1)", texte)
        t = html.unescape(re.sub(r"</?i>", "*", re.sub(r"</?b>", "**", t)))
        titre, _, reste = t.partition("\n")
        corps = {"content": titre[:2000], "allowed_mentions": {"parse": []}}
        if reste:
            lignes = reste.strip().split("\n")
            if titre.startswith("**") and lignes[0].startswith("⭐"):
                corps["content"] = f"{titre}\n{lignes[0]}"[:2000]
            corps["embeds"] = [{"description": reste.strip()[:4000], "color": 0xD52B1E}]
            if photo:
                corps["embeds"][0]["image"] = {"url": photo}
        for _ in range(2):
            try:
                code, rep = http(os.environ["DISCORD_WEBHOOK"].strip(), {"Content-Type": "application/json"},
                                 json.dumps(corps).encode())
            except (ErreurSource, ValueError) as e:
                code, rep = type(e).__name__, b""
            if code != 429:
                break
            try:
                time.sleep(min(float(json.loads(rep)["retry_after"]) + 0.5, 30))
            except (ValueError, KeyError, TypeError):
                time.sleep(5)
        if code not in (200, 204):
            print(f"Discord : {code}")
        return code in (200, 204)

    def message(self, texte):
        if os.environ.get("DISCORD_WEBHOOK"):
            ok = self.discord(texte)
            self.echec_envoi |= not ok
            return ok
        ok = self.telegram("sendMessage", text=texte, disable_web_page_preview="true")
        self.echec_envoi |= not ok
        return ok

    def envoyer(self, titre, s, eta, depart):
        return self.envoyer_texte(self.texte(titre, s, eta, depart), s, not s.get("annule") and not s.get("normal"))

    def envoyer_texte(self, t, s, avec_photo=True):
        p = self.photo(s) if avec_photo else None
        if p:
            credit = f"\n📷 <a href=\"{html.escape(p[2], quote=True)}\">{html.escape(p[1])}</a>"
            if os.environ.get("DISCORD_WEBHOOK"):
                if self.discord(t + credit, p[0]):
                    return True
            elif self.telegram("sendPhoto", photo=p[0], caption=t + credit):
                return True
        return self.message(t)

    def traiter_sol(self):
        """Avions speciaux au sol ou au roulage a GVA (transpondeur allume)."""
        sol = self.etat.setdefault("sol", {})
        for a, statut in getattr(self, "sol", []):
            ind = (a.get("flight") or "").strip()
            ev = {"id": f"S-{a['hex'].upper()}", "src": "sol", "vol": ind or None, "indicatif": ind or None,
                  "immat": a.get("r"), "hex": a["hex"], "icao": a.get("t"), "type": a.get("desc") or a.get("t"),
                  "eta": self.now.isoformat(), "au_sol": True}
            r = self.raisons(ev)
            if not r:
                continue
            cle = f"{a['hex'].upper()}|{self.local:%Y-%m-%d}"
            e = sol.setdefault(cle, {})
            meme = lambda x: any(norm(ev.get(c)) and norm(ev.get(c)) == norm(x.get(c)) for c in ("immat", "hex"))
            vient_d_arriver = any(x.get("sens") != "depart" and meme(x) and
                                  self.now - timedelta(minutes=45) <= temps(x["eta"]) <= self.now + timedelta(minutes=20)
                                  for x in self.etat["suivis"].values())
            depart = next((x for x in self.etat["suivis"].values() if x.get("sens") == "depart" and meme(x) and
                           abs(temps(x["eta"]) - self.now) < timedelta(hours=3)), None)
            titre = None
            arrive = next((x for x in self.etat["suivis"].values() if x.get("sens") != "depart" and meme(x) and
                           x.get("envoi") and not x.get("atterri") and
                           self.now - timedelta(minutes=90) <= temps(x["eta"]) <= self.now + timedelta(minutes=60)), None)
            if arrive and statut in ("au sol", "roulage"):
                arrive["atterri"] = e["sol"] = True       # l'avion suivi vient de se poser a GVA
                titre = "🛬 A ATTERRI À GVA"
            elif statut == "au sol" and not e.get("sol"):
                e["sol"] = True
                titre = None if vient_d_arriver else "🅿️ AU SOL À GVA"
            elif statut == "roulage" and not vient_d_arriver and \
                    (not e.get("roulage") or self.now - temps(e["roulage"]) > timedelta(hours=3)):
                e["roulage"] = self.now.isoformat()
                titre = "🚕 AU ROULAGE À GVA"
            if statut == "roulage" and vient_d_arriver:
                e["sol"] = True
            if not titre:
                continue
            h = lambda x: html.escape(str(x), quote=False)
            l = [f"<b>{titre}</b>"] + [f"⭐ <b>{h(g)}</b>" + (f" : {h(d)}" if d else "") for g, d in r]
            l += ["", f"✈️ {h(ev['type'] or 'modèle inconnu')}", f"🔖 Immat : <b>{h(ev['immat'] or 'inconnue')}</b>"]
            if ind:
                l.append(f"🎫 {h(ind)}")
            if depart:
                l.append(f"🛬 Vers {h(depart.get('dest') or '?')}, départ prévu {self.quand(temps(depart['eta']))}")
            l.append("📍 Vient de se poser à Genève" if arrive else
                     "📍 En mouvement sur l'aéroport : décollage probable bientôt" if statut == "roulage"
                     else "📍 Stationné, transpondeur allumé")
            if self.liens(ev):
                l.append(self.liens(ev))
            l.append(f"<i>Vérifié {self.quand(self.now)}</i>")
            self.envoyer_texte("\n".join(l), ev)

    def evenements(self):
        for ev in self.cfg["evenements"]:
            d, f = (datetime.strptime(ev[c], "%Y-%m-%d").date() for c in ("debut", "fin"))
            reste = (d - self.local.date()).days
            for seuil in (10, 2):
                cle = f"{ev['nom']}-{d}-{seuil}"
                if (2 if seuil == 10 else -1) < reste <= seuil and cle not in self.etat["evenements"] and self.local.hour >= 8:
                    if self.message(f"📣 <b>{html.escape(ev['nom'])}</b> du {d:%d.%m} au {f:%d.%m} : "
                                    "trafic VIP et d'État probable, y compris la veille et le lendemain."):
                        self.etat["evenements"][cle] = 1

    def nettoyer(self):
        vieux = (self.local - timedelta(days=self.cfg["historique_jours"])).strftime("%Y-%m-%d")
        self.etat["obs"] = {k: v for k, v in self.etat["obs"].items()
                            if k.rsplit("|", 1)[1] >= vieux and not v[1].startswith(("famille ", "Embraer E-Jet"))}
        self.etat["suivis"] = {k: s for k, s in self.etat["suivis"].items()
                               if temps(s["eta"]) > self.now - timedelta(hours=36)}
        jour = f"{self.local:%Y-%m-%d}"
        self.etat["sol"] = {k: v for k, v in self.etat.get("sol", {}).items() if k.endswith(jour)}
        self.etat["a_venir"] = {k: a for k, a in self.etat["a_venir"].items()
                                if temps(a["eta"]) > self.now - timedelta(hours=12)}
        lim = (self.local - timedelta(days=3)).strftime("%Y-%m-%d")
        self.etat["creneaux"] = {k: v for k, v in self.etat["creneaux"].items() if k[:10] >= lim}
        self.etat["routes"] = {k: v for k, v in self.etat.get("routes", {}).items() if v[1] == f"{self.local:%Y-%m-%d}"}
        self.etat["loin"] = {k: v for k, v in self.etat.get("loin", {}).items()
                             if v and isinstance(v[-1], list) and temps(v[-1][1]) > self.now - timedelta(hours=1)}
        if self.etat.get("piste_vue") and self.now - temps(self.etat["piste_vue"][1]) > timedelta(hours=6):
            self.etat.pop("piste_vue")
        mois = f"{self.local:%Y-%m}"
        self.etat["compteurs"] = {k: v for k, v in self.etat["compteurs"].items() if k.endswith(mois)}

    def sauver(self):
        with open(ETAT + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self.etat, f, ensure_ascii=False)
        os.replace(ETAT + ".tmp", ETAT)

    def tourner(self):
        try:
            self.source("Base des avions spéciaux", self.charger_base)
            self.nettoyer()
            self.integrer(self.programme())
            self.integrer(self.plans_de_vol())
            self.integrer(self.source("Positions en direct", self.lire_autour) or [])
            self.integrer(self.source("Militaires en Europe", self.lire_loin) or [])
            self.integrer(self.source("Livrées spéciales (monde)", self.chasse_livrees) or [])
            self.source("Positions en direct (suivi)", self.suivre_en_vol)
            self.integrer(self.source("Positions en direct (décollages)", self.decollages) or [])
            self.alerter()
            self.traiter_sol()
            self.evenements()
            self.source("Actualités", self.actualites)
            actifs = sum(not s.get("fini") for s in self.etat["suivis"].values())
            print(f"Terminé : {actifs} vol(s) suivi(s), {len(self.etat['obs'])} arrivées en mémoire")
        finally:
            self.sauver()
        return not self.echec_envoi

    def rapide(self, avec_decollages, avec_loin=True):
        """Passage court entre deux tours complets : positions en direct seulement."""
        self.now = datetime.now(UTC)
        try:
            self.integrer(self.source("Positions en direct", self.lire_autour) or [])
            if avec_loin:
                self.integrer(self.source("Militaires en Europe", self.lire_loin) or [])
            self.integrer(self.source("Livrées spéciales (monde)", self.chasse_livrees) or [])
            self.source("Positions en direct (suivi)", self.suivre_en_vol)
            if avec_decollages:
                self.integrer(self.source("Positions en direct (décollages)", self.decollages) or [])
            self.alerter()
            self.traiter_sol()
        finally:
            self.sauver()

    def sol_rapide(self):
        """Toutes les 10 s : avions qui s'allument ou roulent sur l'aeroport de GVA."""
        self.now = datetime.now(UTC)
        try:
            avions = self.direct("point", la=LAT, lo=LON, r=3)
        except ErreurSource:
            return
        self.sol = [(a, st) for a in avions for st in [self.au_sol_gva(a)] if st]
        if self.sol:
            self.traiter_sol()
            self.sauver()

    def boucle(self, minutes):
        """Tour complet, puis : le ciel toutes les minutes, l'aeroport toutes les 10 secondes."""
        fin = time.monotonic() + minutes * 60
        ok = self.tourner()
        n, prochain = 0, time.monotonic() + 60
        while time.monotonic() + 15 < fin:
            time.sleep(10)
            if time.monotonic() >= prochain:
                n += 1
                prochain += 60
                self.rapide(n % 5 == 0, True)
            else:
                self.sol_rapide()
            ok = ok and not self.echec_envoi
        return ok

    def essai(self):
        """Controle chaque source et envoie le resultat."""
        l = ["<b>Test de la veille GVA</b>"]

        def voir(nom, f):
            try:
                l.append(f"✅ {nom} : {f()}")
            except Exception as e:
                l.append(f"❌ {nom} : {html.escape(str(e) if isinstance(e, ErreurSource) else type(e).__name__)}")
        voir("Base des avions", lambda: (self.charger_base(), f"{len(self.par_hex)} avions")[1])
        voir("Militaires en vol (monde)", lambda: f"{len(self.direct('mil', tous=True))} avions")
        voir("Météo GVA", lambda: self.meteo() or "pas de données")
        voir("ADS-B Exchange (payant)", lambda: f"{len(self.adsbx())} avions autour de GVA, "
             f"{(self.etat.get('adsbx_jour') or ['', 0])[1]} requêtes aujourd'hui"
             if os.environ.get("RAPIDAPI_KEY") else "clé absente")
        voir("Direct", lambda: f"{len(self.direct('point', tous=True, la=LAT, lo=LON, r=250))} avions autour de GVA, via {' + '.join(self.reseaux)}")
        if os.environ.get("RAPIDAPI_KEY"):
            def adb():
                self.compter("adb", 2, 10**6)
                d = self.local.replace(tzinfo=None) + timedelta(hours=24)
                v = self.lire_adb(d, d + timedelta(hours=12))
                arr = [e for e in v if e["sens"] == "arrivee"]
                return (f"{len(arr)} arrivées et {len(v) - len(arr)} départs demain, modèle connu pour "
                        f"{sum(bool(e['type']) for e in v)}, immat pour {sum(bool(e['immat']) for e in v)}")
            voir("Programme des vols", adb)
        else:
            l.append("❌ Programme des vols : clé RAPIDAPI_KEY absente")
        if os.environ.get("AEROAPI_KEY"):
            voir("Plans de vol", lambda: (self.compter("aero", 3, 10**6), f"{len(self.lire_aero())} vols privés ou d'État prévus")[1])
        else:
            l.append("➖ Plans de vol : FlightAware non configuré (facultatif)")
        ok = self.message("\n".join(l))
        eta = self.now + timedelta(hours=26)
        s = {"raisons": [("Livrée spéciale", "SWISS Star Alliance")], "type": "Airbus A320", "immat": "HB-IJN",
             "vol": "EXEMPLE", "cie": "SWISS", "verif": self.now.isoformat()}
        ok = self.envoyer("🧪 EXEMPLE (vol fictif)", s, eta, eta - timedelta(minutes=self.cfg["marge_minutes"])) and ok
        self.sauver()
        return ok


if __name__ == "__main__":
    v = Veille()
    mode = sys.argv[1] if len(sys.argv) > 1 else "normal"
    if mode == "test":
        ok = v.essai()
    elif mode == "boucle":
        ok = v.boucle(int(sys.argv[2]) if len(sys.argv) > 2 else 27)
    else:
        ok = v.tourner()
    sys.exit(0 if ok else 1)
