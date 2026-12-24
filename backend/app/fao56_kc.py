"""Starting crop coefficients from FAO Irrigation and Drainage Paper 56.

Kc: Table 12 (https://www.fao.org/4/x0490e/x0490e0b.htm); root depth and
depletion fraction: Table 22 (https://www.fao.org/4/x0490e/x0490e0e.htm).
Root depth is the lower end of the published range. These are standard values
for a sub-humid climate, not local measurements.
"""

# Kc ini, Kc mid, Kc end, root depth (m), depletion fraction p
FAO_ROWS = {
    "Broccoli": (0.7, 1.05, 0.95, 0.4, 0.45),
    "Cabbage": (0.7, 1.05, 0.95, 0.5, 0.45),
    "Carrots": (0.7, 1.05, 0.95, 0.5, 0.35),
    "Cauliflower": (0.7, 1.05, 0.95, 0.4, 0.45),
    "Celery": (0.7, 1.05, 1.0, 0.3, 0.20),
    "Garlic": (0.7, 1.0, 0.7, 0.3, 0.30),
    "Lettuce": (0.7, 1.0, 0.95, 0.3, 0.30),
    "Onions - dry": (0.7, 1.05, 0.75, 0.3, 0.30),
    "Onions - green": (0.7, 1.0, 1.0, 0.3, 0.30),
    "Spinach": (0.7, 1.0, 0.95, 0.3, 0.20),
    "Radish": (0.7, 0.9, 0.85, 0.3, 0.30),
    "Egg Plant": (0.6, 1.05, 0.9, 0.7, 0.45),
    "Sweet Peppers": (0.6, 1.05, 0.9, 0.5, 0.30),
    "Tomato": (0.6, 1.15, 0.8, 0.7, 0.40),
    "Cucumber": (0.6, 1.0, 0.75, 0.7, 0.50),
    "Pumpkin": (0.5, 1.0, 0.8, 1.0, 0.35),
    "Squash, Zucchini": (0.5, 0.95, 0.75, 0.6, 0.50),
    "Beets, table": (0.5, 1.05, 0.95, 0.6, 0.50),
    "Potato": (0.5, 1.15, 0.75, 0.4, 0.35),
    "Turnip": (0.5, 1.10, 0.95, 0.5, 0.50),
    "Beans, green": (0.5, 1.05, 0.9, 0.5, 0.45),
    "Fababean - Fresh": (0.5, 1.15, 1.10, 0.5, 0.45),
    "Peas - Fresh": (0.5, 1.15, 1.10, 0.6, 0.35),
}
EXACT = {
    "Brokoli": "Broccoli", "Zelje": "Cabbage", "Korenje": "Carrots", "Cvetača": "Cauliflower",
    "Zelena": "Celery", "Česen": "Garlic", "Solata": "Lettuce", "Čebula": "Onions - dry",
    "Špinača": "Spinach", "Redkvica": "Radish", "Jajčevec": "Egg Plant", "Paprika": "Sweet Peppers",
    "Paradižnik": "Tomato", "Kumara": "Cucumber", "Buča": "Pumpkin", "Bučka": "Squash, Zucchini",
    "Rdeča pesa": "Beets, table", "Krompir": "Potato", "Repa": "Turnip", "Fižol": "Beans, green",
    "Bob": "Fababean - Fresh", "Grah": "Peas - Fresh",
}
# Closest published crop with a similar habit; shown to the user as approximate.
SIMILAR = {
    "Cabbage": ("Pekinško zelje", "Koleraba", "Kailan"),
    "Onions - green": ("Por",),
    "Lettuce": ("Endivija", "Radič", "Cikorija", "Regrat", "Motovilec", "Shungiku", "Salatni trpotec",
                "Baby leaf batavia", "Baby leaf endivija", "Baby leaf hrastov list", "Baby leaf listna solata",
                "Baby leaf radič", "Baby leaf regrat", "Baby leaf rimska solata", "Baby leaf mešanica"),
    "Spinach": ("Methi", "Koriander", "Malabarska špinača", "Metlika", "Redkev za liste", "Blitva", "Palak", "Listni amarant", "Mladi listi rdeče pese", "Rukola", "Divja rukola", "Pak Choi",
                "Tatsoi", "Komatsuna", "Choi Sum", "Mizuna", "Mibuna", "Azijska gorčica", "Baby leaf blitva",
                "Baby leaf špinača", "Baby leaf gorčica", "Baby leaf kitajsko zelje", "Baby leaf komatsuna",
                "Baby leaf mizuna", "Baby leaf ohrovt", "Baby leaf pak choi", "Baby leaf tatsoi"),
    "Turnip": ("Japonska repa", "Daikon"),
    "Egg Plant": ("Indijski jajčevec", "Bamija"),
    "Sweet Peppers": ("Feferon", "Indijski čili", "Nepalski zeleni čili"),
    "Cucumber": ("Karela", "Lauki", "Chichinda", "Tinda"),
    "Pumpkin": ("Voščena buča",),
    "Squash, Zucchini": ("Rebrasta bučka", "Gobasta bučka"),
    "Beans, green": ("Edamame",),
}
APPROXIMATE = {name: row for row, names in SIMILAR.items() for name in names}


def recommended_profile(crop_name: str) -> dict | None:
    row = EXACT.get(crop_name) or APPROXIMATE.get(crop_name)
    if row is None:
        return None
    initial, mid, late, depth, depletion = FAO_ROWS[row]
    basis = "" if crop_name in EXACT else ", približek po podobni kulturi"
    return {"kc_initial": initial, "kc_mid": mid, "kc_late": late, "root_depth_m": depth,
            "depletion_fraction": depletion, "source": f"FAO-56, tabeli 12 in 22: {row}{basis}. Izhodišče, prilagodi svojim razmeram."}
